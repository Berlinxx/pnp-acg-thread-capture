import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import config, custody, pdf_builder, win_env
from .capture_loop import run_capture

BG = "#1e2024"
FG = "#f0f2f5"
MUTED = "#a6adb8"
ENTRY_BG = "#2b2e35"
ACCENT = "#2563eb"
DANGER = "#dc2626"
WARN = "#d97706"


def validate_gui_inputs(
    raw_name: str,
    raw_out: str,
    delay_str: str,
    ticks_str: str,
    max_frames_str: str,
    keep_png: bool = True,
    export_page_pdfs: bool = True,
    export_merged_pdf: bool = True,
    unlimited: bool = False,
) -> dict:
    if not (keep_png or export_page_pdfs or export_merged_pdf):
        raise ValueError("Select at least one output format (PNG, PDF per frame, or Merged PDF).")

    base_name = win_env.sanitize_base_name(raw_name)
    out_dir = str(raw_out).strip()
    if not out_dir:
        raise ValueError("Output folder is required.")

    try:
        delay = int(str(delay_str).strip())
    except ValueError as exc:
        raise ValueError("Delay must be a whole number of seconds.") from exc
    if delay < 0:
        raise ValueError("Delay cannot be negative.")

    try:
        ticks = int(str(ticks_str).strip())
    except ValueError as exc:
        raise ValueError("Scroll ticks must be an integer.") from exc
    if ticks == 0:
        raise ValueError("Scroll ticks cannot be zero.")

    if unlimited:
        max_frames = 0
    else:
        try:
            max_frames = int(str(max_frames_str).strip())
        except ValueError as exc:
            raise ValueError("Max frames must be an integer.") from exc
        if max_frames < 1:
            raise ValueError("Max frames must be at least 1.")

    return {
        "base_name": base_name,
        "out_dir": out_dir,
        "delay": delay,
        "ticks": ticks,
        "max_frames": max_frames,
    }


def launch_gui() -> None:
    win_env.enable_dpi_awareness()

    root = tk.Tk()
    root.title("PNP-ACG Thread Capture")
    root.configure(bg=BG)
    root.resizable(False, False)
    root.attributes("-topmost", True)

    event_q: queue.Queue[tuple[str, dict]] = queue.Queue()
    stop_event = threading.Event()
    pause_event = threading.Event()
    minimized_event = threading.Event()
    state: dict = {
        "running": False,
        "session_dir": None,
        "manifest_json": None,
        "fitted_info": None,
    }

    name_var = tk.StringVar(value="")
    preview_var = tk.StringVar(value="Preview: (required)")
    out_var = tk.StringVar(value=config.DEFAULT_OUTPUT_ROOT)
    flat_var = tk.BooleanVar(value=False)
    keep_png_var = tk.BooleanVar(value=True)
    seq_pdf_var = tk.BooleanVar(value=True)
    merged_pdf_var = tk.BooleanVar(value=True)
    manifest_var = tk.BooleanVar(value=True)
    mode_var = tk.StringVar(value="Smart Checkpoint (Auto Overlap)")
    direction_var = tk.StringVar(value=config.DEFAULT_DIRECTION)
    paper_var = tk.StringVar(value=config.DEFAULT_PAPER_SIZE)
    orient_var = tk.StringVar(value=config.DEFAULT_ORIENTATION)
    fit_status_var = tk.StringVar(value="Not fitted yet.")
    delay_var = tk.StringVar(value="4")
    ticks_var = tk.StringVar(value=str(config.DEFAULT_SCROLL_TICKS))
    max_frames_var = tk.StringVar(value=str(config.MAX_FRAMES))
    unlimited_var = tk.BooleanVar(value=False)

    status_var = tk.StringVar(value="Idle")
    frames_var = tk.StringVar(value="0")
    skipped_var = tk.StringVar(value="0")
    msg_var = tk.StringVar(value="Ready.")

    def _update_preview(*_args) -> None:
        raw = name_var.get()
        if not raw.strip():
            preview_var.set("Preview: (required)")
            return
        try:
            clean = win_env.sanitize_base_name(raw)
            preview_var.set(f"Preview: {clean}_001.png")
        except ValueError as exc:
            preview_var.set(f"Invalid: {exc}")

    name_var.trace_add("write", _update_preview)

    pad = {"padx": 10, "pady": 4}
    frame = tk.Frame(root, bg=BG, padx=12, pady=10)
    frame.pack(fill="both", expand=True)

    def _lbl(parent, text, row, col=0, fg=FG, **kw):
        w = tk.Label(parent, text=text, bg=BG, fg=fg, anchor="w", **kw)
        w.grid(row=row, column=col, sticky="w", **pad)
        return w

    _lbl(frame, "Base Name:", 0, 0)
    name_entry = tk.Entry(frame, textvariable=name_var, width=36, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat")
    name_entry.grid(row=0, column=1, columnspan=2, sticky="ew", **pad)

    preview_lbl = tk.Label(frame, textvariable=preview_var, bg=BG, fg=MUTED, anchor="w", font=("Segoe UI", 8))
    preview_lbl.grid(row=1, column=1, columnspan=2, sticky="w", padx=10, pady=(0, 4))

    _lbl(frame, "Output Folder:", 2, 0)
    out_entry = tk.Entry(frame, textvariable=out_var, width=28, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat")
    out_entry.grid(row=2, column=1, sticky="ew", **pad)

    def _browse() -> None:
        chosen = filedialog.askdirectory(initialdir=out_var.get() or config.DEFAULT_OUTPUT_ROOT)
        if chosen:
            out_var.set(chosen)

    browse_btn = tk.Button(frame, text="Browse...", command=_browse, bg=ENTRY_BG, fg=FG, relief="flat", padx=8)
    browse_btn.grid(row=2, column=2, sticky="e", **pad)

    chk_frame = tk.Frame(frame, bg=BG)
    chk_frame.grid(row=3, column=0, columnspan=3, sticky="w", padx=8, pady=4)
    chk_kw = dict(bg=BG, fg=FG, selectcolor=ENTRY_BG, activebackground=BG, activeforeground=FG)
    keep_png_chk = tk.Checkbutton(chk_frame, text="Keep raw PNG images per frame", variable=keep_png_var, **chk_kw)
    seq_chk = tk.Checkbutton(chk_frame, text="Export PDF per frame", variable=seq_pdf_var, **chk_kw)
    merged_chk = tk.Checkbutton(chk_frame, text="Compile all frames into one merged PDF", variable=merged_pdf_var, **chk_kw)
    manifest_chk = tk.Checkbutton(chk_frame, text="Generate SHA-256 manifest", variable=manifest_var, **chk_kw)
    flat_chk = tk.Checkbutton(chk_frame, text="Save directly in selected folder (flat)", variable=flat_var, **chk_kw)
    keep_png_chk.grid(row=0, column=0, sticky="w")
    seq_chk.grid(row=1, column=0, sticky="w")
    merged_chk.grid(row=0, column=1, sticky="w", padx=(14, 0))
    manifest_chk.grid(row=1, column=1, sticky="w", padx=(14, 0))
    flat_chk.grid(row=2, column=0, columnspan=2, sticky="w")

    num_frame = tk.Frame(frame, bg=BG)
    num_frame.grid(row=4, column=0, columnspan=3, sticky="ew", padx=8, pady=4)
    _MODE_LABELS = {
        "Smart Checkpoint (Auto Overlap)": "smart",
        "Fixed Ticks (Manual Fallback)": "fixed",
    }

    def _current_mode() -> str:
        return _MODE_LABELS.get(mode_var.get(), "smart")

    mode_frame = tk.Frame(num_frame, bg=BG)
    mode_frame.pack(fill="x", pady=(0, 4))
    tk.Label(mode_frame, text="Capture Mode:", bg=BG, fg=FG).pack(side="left")
    mode_combo = ttk.Combobox(
        mode_frame,
        textvariable=mode_var,
        values=tuple(_MODE_LABELS.keys()),
        state="readonly",
        width=30,
    )
    mode_combo.pack(side="left", padx=(4, 0))

    dir_frame = tk.Frame(num_frame, bg=BG)
    dir_frame.pack(fill="x", pady=(0, 4))
    tk.Label(dir_frame, text="Direction:", bg=BG, fg=FG).pack(side="left")
    rb_kw = dict(bg=BG, fg=FG, selectcolor=ENTRY_BG, activebackground=BG, activeforeground=FG)
    dir_down_rb = tk.Radiobutton(dir_frame, text="Down (Start -> Bottom)", value="down", variable=direction_var, **rb_kw)
    dir_up_rb = tk.Radiobutton(dir_frame, text="Up (Bottom -> Start)", value="up", variable=direction_var, **rb_kw)
    dir_down_rb.pack(side="left", padx=(6, 10))
    dir_up_rb.pack(side="left")

    vals_frame = tk.Frame(num_frame, bg=BG)
    vals_frame.pack(fill="x", pady=(0, 4))
    tk.Label(vals_frame, text="Delay (sec):", bg=BG, fg=FG).pack(side="left")
    delay_entry = tk.Entry(vals_frame, textvariable=delay_var, width=5, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat")
    delay_entry.pack(side="left", padx=(4, 12))
    tk.Label(vals_frame, text="Scroll ticks:", bg=BG, fg=FG).pack(side="left")
    ticks_entry = tk.Entry(vals_frame, textvariable=ticks_var, width=5, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat")
    ticks_entry.pack(side="left", padx=(4, 12))
    tk.Label(vals_frame, text="Max frames:", bg=BG, fg=FG).pack(side="left")
    max_entry = tk.Entry(vals_frame, textvariable=max_frames_var, width=6, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat")
    max_entry.pack(side="left", padx=(4, 8))
    unlimited_chk = tk.Checkbutton(vals_frame, text="Unlimited (Stop at End)", variable=unlimited_var, **chk_kw)
    unlimited_chk.pack(side="left")

    paper_frame = tk.Frame(num_frame, bg=BG)
    paper_frame.pack(fill="x")
    tk.Label(paper_frame, text="Paper Size:", bg=BG, fg=FG).pack(side="left")
    paper_combo = ttk.Combobox(
        paper_frame,
        textvariable=paper_var,
        values=tuple(config.PAPER_SIZES_MM.keys()),
        state="readonly",
        width=16,
    )
    paper_combo.pack(side="left", padx=(4, 12))
    tk.Label(paper_frame, text="Orientation:", bg=BG, fg=FG).pack(side="left")
    orient_combo = ttk.Combobox(
        paper_frame,
        textvariable=orient_var,
        values=("landscape", "portrait"),
        state="readonly",
        width=10,
    )
    orient_combo.pack(side="left", padx=(4, 0))

    def _sync_orient_state(*_args) -> None:
        if state["running"]:
            return
        any_pdf = bool(seq_pdf_var.get() or merged_pdf_var.get())
        paper_combo.configure(state="readonly" if any_pdf else "disabled")
        orient_combo.configure(
            state=("disabled" if (not any_pdf or paper_var.get() == "Original") else "readonly")
        )

    def _sync_mode_state(*_args) -> None:
        if state["running"]:
            return
        ticks_entry.configure(state="normal" if _current_mode() == "fixed" else "disabled")
        max_entry.configure(state="disabled" if unlimited_var.get() else "normal")

    paper_var.trace_add("write", _sync_orient_state)
    seq_pdf_var.trace_add("write", _sync_orient_state)
    merged_pdf_var.trace_add("write", _sync_orient_state)
    mode_var.trace_add("write", _sync_mode_state)
    unlimited_var.trace_add("write", _sync_mode_state)
    ticks_entry.configure(state="disabled")

    fit_lbl = tk.Label(num_frame, textvariable=fit_status_var, bg=BG, fg="#22c55e", anchor="w", font=("Segoe UI", 8))
    fit_lbl.pack(fill="x", pady=(4, 0))

    btn_frame = tk.Frame(frame, bg=BG)
    btn_frame.grid(row=5, column=0, columnspan=3, sticky="ew", padx=8, pady=(8, 4))

    input_widgets = [name_entry, out_entry, browse_btn, keep_png_chk, flat_chk, seq_chk, merged_chk, manifest_chk, dir_down_rb, dir_up_rb, delay_entry, unlimited_chk]

    def _set_inputs_enabled(enabled: bool) -> None:
        st = "normal" if enabled else "disabled"
        for w in input_widgets:
            w.configure(state=st)
        ticks_entry.configure(state=("normal" if (enabled and _current_mode() == "fixed") else "disabled"))
        max_entry.configure(state=("normal" if (enabled and not unlimited_var.get()) else "disabled"))
        mode_combo.configure(state="readonly" if enabled else "disabled")
        any_pdf = bool(seq_pdf_var.get() or merged_pdf_var.get())
        paper_combo.configure(state="readonly" if (enabled and any_pdf) else "disabled")
        orient_combo.configure(
            state=("disabled" if (not enabled or not any_pdf or paper_var.get() == "Original") else "readonly")
        )
        fit_btn.configure(state=st)
        start_btn.configure(state=st)
        pause_btn.configure(state="disabled" if enabled else "normal")
        stop_btn.configure(state="disabled" if enabled else "normal")

    def _toggle_pause() -> None:
        if not state["running"]:
            return
        if pause_event.is_set():
            pause_event.clear()
            pause_btn.configure(text="Pause")
        else:
            pause_event.set()
            pause_btn.configure(text="Resume")

    def _stop() -> None:
        if state["running"]:
            stop_event.set()
            msg_var.set("Stopping...")

    def _open_folder() -> None:
        target = state.get("session_dir")
        if target and Path(target).exists():
            os.startfile(target)

    def _verify() -> None:
        mj = state.get("manifest_json")
        if not mj or not Path(mj).is_file():
            messagebox.showinfo("Verify Manifest", "No manifest file available for this session.", parent=root)
            return
        try:
            res = custody.verify_manifest(mj)
        except Exception as exc:
            messagebox.showerror("Verify Manifest", f"Verification error:\n{exc}", parent=root)
            return
        if res["ok"]:
            messagebox.showinfo(
                "Verify Manifest - PASS",
                f"PASS: {res['checked']} file(s) verified with matching SHA-256.",
                parent=root,
            )
        else:
            messagebox.showwarning(
                "Verify Manifest - TAMPERED",
                f"TAMPERED!\nMissing: {len(res['missing'])}\n"
                f"Mismatched: {len(res['mismatched'])}\n"
                f"Invalid paths: {len(res['invalid_paths'])}",
                parent=root,
            )

    def _worker(cfg: dict, out_path: str, opts: dict) -> None:
        try:
            for sec in range(cfg["delay"], 0, -1):
                if stop_event.is_set() or win_env.is_abort_pressed():
                    event_q.put(("done", {"aborted_early": True}))
                    return
                event_q.put(
                    (
                        "progress",
                        {
                            "status": f"Starting in {sec}s",
                            "captured_count": 0,
                            "skipped_duplicates": 0,
                            "message": "Click inside the Messenger chat bubbles.",
                        },
                    )
                )
                time.sleep(1.0)

            # Auto-minimize GUI on main thread before Frame 1 so it is never captured
            minimized_event.clear()
            event_q.put(("minimize", {}))
            minimized_event.wait(timeout=1.5)
            time.sleep(0.35)

            started_at_pht = custody.now_pht_iso()

            def _on_progress(p: dict) -> None:
                event_q.put(("progress", p))

            summary = run_capture(
                base_name=cfg["base_name"],
                out_dir=out_path,
                flat=opts["flat"],
                mode=opts["mode"],
                direction=opts["direction"],
                scroll_ticks=cfg["ticks"],
                max_frames=cfg["max_frames"],
                stop_event=stop_event,
                pause_event=pause_event,
                on_progress=_on_progress,
            )

            pdf_summary = None
            want_any_pdf = opts["seq_pdf"] or opts["merged_pdf"]
            if summary["frame_files"] and want_any_pdf:
                event_q.put(
                    (
                        "progress",
                        {
                            "status": "Exporting PDFs",
                            "captured_count": summary["captured_count"],
                            "skipped_duplicates": summary["skipped_duplicates"],
                            "message": "Writing PDFs...",
                        },
                    )
                )
                sess = Path(summary["session_dir"])
                pages_dir = sess if opts["flat"] else (sess / "pages")
                merged_path = (sess / f"{cfg['base_name']}_MERGED.pdf") if opts["merged_pdf"] else None
                pdf_builder.ensure_no_pdf_collision(pages_dir, cfg["base_name"], merged_path=merged_path)
                page_pdfs = (
                    pdf_builder.build_sequential_pdfs(
                        summary["frame_files"],
                        pages_dir,
                        cfg["base_name"],
                        paper_size=opts["paper_size"],
                        orientation=opts["orientation"],
                    )
                    if opts["seq_pdf"]
                    else []
                )
                merged_out = (
                    pdf_builder.build_merged_pdf(
                        summary["frame_files"],
                        merged_path,
                        reverse_chronological=(opts["direction"] == "up"),
                        paper_size=opts["paper_size"],
                        orientation=opts["orientation"],
                    )
                    if opts["merged_pdf"] and merged_path is not None
                    else None
                )
                pdf_summary = {
                    "pages_dir": str(pages_dir),
                    "page_pdfs": page_pdfs,
                    "merged_pdf": merged_out,
                    "page_count": len(page_pdfs) + (1 if merged_out else 0),
                }
                summary.update(pdf_summary)

            if summary["frame_files"] and not opts["keep_png"]:
                custody.cleanup_raw_pngs(summary["frame_files"], summary["session_dir"], flat=opts["flat"])

            ended_at_pht = custody.now_pht_iso()
            if summary["frame_files"] and opts["manifest"]:
                event_q.put(
                    (
                        "progress",
                        {
                            "status": "Hashing",
                            "captured_count": summary["captured_count"],
                            "skipped_duplicates": summary["skipped_duplicates"],
                            "message": "Writing SHA-256 manifest...",
                        },
                    )
                )
                summary["manifest"] = custody.write_manifest(
                    session_dir=summary["session_dir"],
                    base_name=summary["base_name"],
                    capture_summary=summary,
                    pdf_summary=pdf_summary,
                    started_at_pht=started_at_pht,
                    ended_at_pht=ended_at_pht,
                    flat=opts["flat"],
                    keep_png=opts["keep_png"],
                    pdf_settings={
                        "paper_size": opts["paper_size"],
                        "orientation": opts["orientation"],
                        "margin_mm": config.DEFAULT_MARGIN_MM,
                        "fitted_rect": (
                            list(state["fitted_info"]["actual_rect"])
                            if state.get("fitted_info") and state["fitted_info"].get("actual_rect")
                            else None
                        ),
                    },
                )

            event_q.put(("done", summary))
        except Exception as exc:
            event_q.put(("error", {"error": str(exc)}))

    def _start() -> None:
        try:
            cfg = validate_gui_inputs(
                name_var.get(),
                out_var.get(),
                delay_var.get(),
                ticks_var.get(),
                max_frames_var.get(),
                keep_png=bool(keep_png_var.get()),
                export_page_pdfs=bool(seq_pdf_var.get()),
                export_merged_pdf=bool(merged_pdf_var.get()),
                unlimited=bool(unlimited_var.get()),
            )
        except ValueError as exc:
            messagebox.showerror("Invalid Input", str(exc), parent=root)
            return

        out_check = win_env.check_output_dir(cfg["out_dir"])
        if not out_check["writable"]:
            messagebox.showerror(
                "Output Folder Error",
                f"Output folder is not writable:\n{out_check['error']}",
                parent=root,
            )
            return

        if out_check["is_cloud"]:
            proceed = messagebox.askyesno(
                "Cloud-Synced Folder Warning",
                f"The selected folder appears to be inside cloud-synced storage ({out_check['cloud_marker']}).\n\n"
                "Cloud sync may lock or duplicate evidence files.\nProceed anyway?",
                parent=root,
            )
            if not proceed:
                return

        opts = {
            "flat": bool(flat_var.get()),
            "keep_png": bool(keep_png_var.get()),
            "seq_pdf": bool(seq_pdf_var.get()),
            "merged_pdf": bool(merged_pdf_var.get()),
            "manifest": bool(manifest_var.get()),
            "mode": _current_mode(),
            "direction": direction_var.get(),
            "paper_size": paper_var.get(),
            "orientation": orient_var.get(),
        }

        if opts["flat"]:
            try:
                win_env.ensure_no_collision(out_check["path"], cfg["base_name"])
                if opts["seq_pdf"] or opts["merged_pdf"]:
                    merged_p = (
                        Path(out_check["path"]) / f"{cfg['base_name']}_MERGED.pdf"
                        if opts["merged_pdf"]
                        else None
                    )
                    pdf_builder.ensure_no_pdf_collision(out_check["path"], cfg["base_name"], merged_path=merged_p)
            except FileExistsError as exc:
                messagebox.showerror("File Collision", str(exc), parent=root)
                return

        stop_event.clear()
        pause_event.clear()
        pause_btn.configure(text="Pause")
        state["running"] = True
        state["session_dir"] = None
        state["manifest_json"] = None
        open_btn.configure(state="disabled")
        verify_btn.configure(state="disabled")
        _set_inputs_enabled(False)
        status_var.set("Starting")
        frames_var.set("0")
        skipped_var.set("0")
        msg_var.set("Click inside the Messenger chat bubbles.")

        t = threading.Thread(target=_worker, args=(cfg, out_check["path"], opts), daemon=True)
        t.start()

    def _fit_worker(paper_size: str, orientation: str) -> None:
        try:
            ar = pdf_builder.get_printable_aspect_ratio(paper_size, orientation, config.DEFAULT_MARGIN_MM)
            if ar is None:
                event_q.put(("fit_done", {"error": "Cannot fit window when Paper Size is 'Original'."}))
                return
            for sec in range(3, 0, -1):
                event_q.put(
                    (
                        "progress",
                        {
                            "status": f"Fit in {sec}s",
                            "captured_count": 0,
                            "skipped_duplicates": 0,
                            "message": "Click the Messenger browser window to fit it.",
                        },
                    )
                )
                time.sleep(1.0)
            hwnd, _ = win_env.get_foreground_window()
            if not hwnd:
                event_q.put(("fit_done", {"error": "No active foreground window detected."}))
                return
            info = win_env.fit_window_to_aspect(hwnd, ar)
            info["paper_size"] = paper_size
            info["orientation"] = orientation
            event_q.put(("fit_done", {"info": info}))
        except Exception as exc:
            event_q.put(("fit_done", {"error": str(exc)}))

    def _fit_window() -> None:
        if state["running"]:
            return
        fit_btn.configure(state="disabled")
        start_btn.configure(state="disabled")
        threading.Thread(target=_fit_worker, args=(paper_var.get(), orient_var.get()), daemon=True).start()

    def _restore_window() -> None:
        info = state.get("fitted_info")
        if not info:
            return
        win_env.restore_window_placement(info["hwnd"], info.get("placement"))
        restore_btn.configure(state="disabled")
        fit_status_var.set("Window restored.")

    fit_btn = tk.Button(btn_frame, text="1. Fit Browser Window", command=_fit_window, bg="#0f766e", fg=FG, relief="flat", padx=10, pady=4)
    fit_btn.pack(side="left", padx=(0, 6))
    start_btn = tk.Button(btn_frame, text="2. Start Capture", command=_start, bg=ACCENT, fg=FG, relief="flat", padx=10, pady=4)
    start_btn.pack(side="left", padx=(0, 6))
    pause_btn = tk.Button(btn_frame, text="Pause", command=_toggle_pause, bg=WARN, fg=FG, relief="flat", padx=8, pady=4, state="disabled")
    pause_btn.pack(side="left", padx=(0, 6))
    stop_btn = tk.Button(btn_frame, text="Stop [ESC / F9]", command=_stop, bg=DANGER, fg=FG, relief="flat", padx=8, pady=4, state="disabled")
    stop_btn.pack(side="left")

    sep = ttk.Separator(frame, orient="horizontal")
    sep.grid(row=6, column=0, columnspan=3, sticky="ew", pady=8)

    stat_frame = tk.Frame(frame, bg=BG)
    stat_frame.grid(row=7, column=0, columnspan=3, sticky="ew", padx=8)
    tk.Label(stat_frame, text="Status:", bg=BG, fg=MUTED).pack(side="left")
    tk.Label(stat_frame, textvariable=status_var, bg=BG, fg=FG, width=15, anchor="w").pack(side="left", padx=(4, 10))
    tk.Label(stat_frame, text="Frames:", bg=BG, fg=MUTED).pack(side="left")
    tk.Label(stat_frame, textvariable=frames_var, bg=BG, fg=FG, width=5, anchor="w").pack(side="left", padx=(4, 10))
    tk.Label(stat_frame, text="Skipped:", bg=BG, fg=MUTED).pack(side="left")
    tk.Label(stat_frame, textvariable=skipped_var, bg=BG, fg=FG, width=4, anchor="w").pack(side="left", padx=(4, 0))

    msg_lbl = tk.Label(frame, textvariable=msg_var, bg=BG, fg=MUTED, anchor="w", wraplength=420, justify="left")
    msg_lbl.grid(row=8, column=0, columnspan=3, sticky="w", padx=10, pady=(4, 6))

    post_frame = tk.Frame(frame, bg=BG)
    post_frame.grid(row=9, column=0, columnspan=3, sticky="w", padx=8, pady=(2, 0))
    open_btn = tk.Button(post_frame, text="Open Output Folder", command=_open_folder, bg=ENTRY_BG, fg=FG, relief="flat", padx=10, pady=3, state="disabled")
    open_btn.pack(side="left", padx=(0, 6))
    verify_btn = tk.Button(post_frame, text="Verify Manifest", command=_verify, bg=ENTRY_BG, fg=FG, relief="flat", padx=10, pady=3, state="disabled")
    verify_btn.pack(side="left", padx=(0, 6))
    restore_btn = tk.Button(post_frame, text="Restore Window", command=_restore_window, bg=ENTRY_BG, fg=FG, relief="flat", padx=10, pady=3, state="disabled")
    restore_btn.pack(side="left")

    def _drain_queue() -> None:
        while True:
            try:
                kind, payload = event_q.get_nowait()
            except queue.Empty:
                break
            if kind == "minimize":
                root.iconify()
                root.update_idletasks()
                minimized_event.set()
            elif kind == "fit_done":
                fit_btn.configure(state="normal")
                start_btn.configure(state="normal")
                if payload.get("error"):
                    status_var.set("Fit failed")
                    msg_var.set(payload["error"])
                else:
                    info = payload["info"]
                    state["fitted_info"] = info
                    ar = info.get("actual_rect") or info["target_rect"]
                    w, h = ar[2] - ar[0], ar[3] - ar[1]
                    fit_status_var.set(f"Fitted: {w}x{h} ({info['paper_size']} {info['orientation']})")
                    status_var.set("Fitted")
                    msg_var.set("Check browser text size & start position, then click 2. Start Capture.")
                    restore_btn.configure(state="normal")
            elif kind == "progress":
                status_var.set(str(payload.get("status", "")).capitalize())
                frames_var.set(str(payload.get("captured_count", 0)))
                skipped_var.set(str(payload.get("skipped_duplicates", 0)))
                msg_var.set(str(payload.get("message", "")))
            elif kind == "done":
                root.deiconify()
                root.lift()
                state["running"] = False
                _set_inputs_enabled(True)
                pause_btn.configure(text="Pause")
                if payload.get("aborted_early"):
                    status_var.set("Aborted")
                    msg_var.set("Capture aborted before start.")
                else:
                    state["session_dir"] = payload.get("session_dir")
                    m = payload.get("manifest") or {}
                    state["manifest_json"] = m.get("manifest_json")
                    status_var.set("Complete")
                    frames_var.set(str(payload.get("captured_count", 0)))
                    skipped_var.set(str(payload.get("skipped_duplicates", 0)))
                    pdf_cnt = payload.get("page_count", 0)
                    m_info = Path(m["manifest_json"]).name if m.get("manifest_json") else "none"
                    msg_var.set(
                        f"Done ({payload.get('reason')}) | Frames: {payload.get('captured_count')} | "
                        f"PDFs: {pdf_cnt} | Manifest: {m_info}"
                    )
                    if state["session_dir"]:
                        open_btn.configure(state="normal")
                    if state["manifest_json"]:
                        verify_btn.configure(state="normal")
            elif kind == "error":
                root.deiconify()
                root.lift()
                state["running"] = False
                _set_inputs_enabled(True)
                pause_btn.configure(text="Pause")
                status_var.set("Error")
                err = payload.get("error", "Unknown error")
                msg_var.set(err)
                messagebox.showerror("Capture Error", err, parent=root)

        root.after(100, _drain_queue)

    root.after(100, _drain_queue)
    root.mainloop()
