import argparse
import json
import sys
import time

from . import config, custody, pdf_builder, win_env
from .capture_loop import run_capture


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Automated Messenger thread capture (Phase 1 CLI)."
    )
    parser.add_argument("--gui", action="store_true", help="Launch always-on-top tkinter GUI.")
    parser.add_argument("--name", help="Base filename for captured PNGs.")
    parser.add_argument("--out", help=f"Output directory (default hint: {config.DEFAULT_OUTPUT_ROOT}).")
    parser.add_argument("--flat", action="store_true", help="Save PNGs directly inside --out.")
    parser.add_argument(
        "--ack-cloud",
        action="store_true",
        help="Skip interactive warning prompt when output path looks cloud-synced.",
    )
    parser.add_argument("--delay", type=int, default=4, help="Countdown seconds before capture.")
    parser.add_argument(
        "--mode",
        choices=("smart", "fixed"),
        default="smart",
        help="Capture mode: 'smart' (checkpoint servo) or 'fixed' (legacy fixed ticks).",
    )
    parser.add_argument(
        "--direction",
        choices=("down", "up"),
        default=config.DEFAULT_DIRECTION,
        help="Scroll direction: 'down' (start->bottom) or 'up' (bottom->start).",
    )
    parser.add_argument("--ticks", type=int, default=config.DEFAULT_SCROLL_TICKS, help="Scroll notch magnitude per step.")
    parser.add_argument("--settle", type=float, default=config.DEFAULT_SETTLE_SEC, help="Settle wait after scroll.")
    parser.add_argument("--max-frames", type=int, default=config.MAX_FRAMES, help="Maximum frames to capture (0 = unlimited).")
    parser.add_argument("--no-keep-png", action="store_true", help="Delete raw PNG frames after PDF export succeeds.")
    parser.add_argument("--no-pdf", action="store_true", help="Skip PDF generation.")
    parser.add_argument("--no-merged", action="store_true", help="Generate sequential PDFs only.")
    parser.add_argument("--no-reverse", action="store_true", help="Keep raw capture order in merged PDF.")
    parser.add_argument(
        "--paper-size",
        choices=tuple(config.PAPER_SIZES_MM.keys()),
        default=config.DEFAULT_PAPER_SIZE,
        help="PDF paper size (or 'Original' for raw pixel dimensions).",
    )
    parser.add_argument(
        "--orientation",
        choices=("landscape", "portrait"),
        default=config.DEFAULT_ORIENTATION,
        help="PDF page orientation (ignored when --paper-size Original).",
    )
    parser.add_argument(
        "--margin-mm",
        type=float,
        default=config.DEFAULT_MARGIN_MM,
        help="Printable margin in mm applied to PDF pages.",
    )
    parser.add_argument("--no-manifest", action="store_true", help="Skip SHA-256 chain-of-custody manifest.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    if argv is None and len(sys.argv) == 1:
        from .gui import launch_gui

        launch_gui()
        return 0

    args = _parse_args(argv)
    if args.gui:
        from .gui import launch_gui

        launch_gui()
        return 0

    if args.no_keep_png and args.no_pdf:
        print("ERROR: Cannot combine --no-keep-png with --no-pdf (no output format selected).", file=sys.stderr)
        return 1

    raw_name = args.name if args.name is not None else input("Base name for captures: ").strip()
    try:
        base_name = win_env.sanitize_base_name(raw_name)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    raw_out = args.out
    if raw_out is None:
        entered = input(f"Output folder [{config.DEFAULT_OUTPUT_ROOT}]: ").strip()
        raw_out = entered or config.DEFAULT_OUTPUT_ROOT

    out_check = win_env.check_output_dir(raw_out)
    for warn in out_check["warnings"]:
        print(f"WARNING: {warn}", file=sys.stderr)

    if not out_check["writable"]:
        print(f"ERROR: Output directory not writable: {out_check['error']}", file=sys.stderr)
        return 1

    if out_check["is_cloud"] and not args.ack_cloud:
        reply = input("Proceed anyway? [y/N]: ").strip().lower()
        if reply not in ("y", "yes"):
            print("Aborted by user.", file=sys.stderr)
            return 1

    win_env.enable_dpi_awareness()

    print("Click inside the Messenger chat bubbles.", file=sys.stderr)
    for sec in range(max(0, args.delay), 0, -1):
        print(f"Starting in {sec}...", file=sys.stderr)
        time.sleep(1)

    started_at_pht = custody.now_pht_iso()
    try:
        summary = run_capture(
            base_name=base_name,
            out_dir=out_check["path"],
            flat=args.flat,
            mode=args.mode,
            direction=args.direction,
            scroll_ticks=args.ticks,
            settle_sec=args.settle,
            max_frames=args.max_frames,
        )
    except FileExistsError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    pdf_summary = None
    if summary["frame_files"] and not args.no_pdf:
        reverse_chronological = (args.direction == "up") and (not args.no_reverse)
        try:
            pdf_summary = pdf_builder.export_pdfs(
                frame_files=summary["frame_files"],
                session_dir=summary["session_dir"],
                base_name=summary["base_name"],
                flat=args.flat,
                make_merged=not args.no_merged,
                reverse_chronological=reverse_chronological,
                paper_size=args.paper_size,
                orientation=args.orientation,
                margin_mm=args.margin_mm,
            )
            summary.update(pdf_summary)
        except FileExistsError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    if summary["frame_files"] and args.no_keep_png:
        custody.cleanup_raw_pngs(summary["frame_files"], summary["session_dir"], flat=args.flat)

    ended_at_pht = custody.now_pht_iso()
    if summary["frame_files"] and not args.no_manifest:
        try:
            summary["manifest"] = custody.write_manifest(
                session_dir=summary["session_dir"],
                base_name=summary["base_name"],
                capture_summary=summary,
                pdf_summary=pdf_summary,
                started_at_pht=started_at_pht,
                ended_at_pht=ended_at_pht,
                flat=args.flat,
                keep_png=not args.no_keep_png,
                pdf_settings={
                    "paper_size": args.paper_size,
                    "orientation": args.orientation,
                    "margin_mm": args.margin_mm,
                },
            )
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
