from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import platform

PHT_TZ = timezone(timedelta(hours=8), name="PHT")


def now_pht_iso() -> str:
    return datetime.now(PHT_TZ).isoformat(timespec="seconds")


def sha256_file(path: str | os.PathLike[str], chunk_size: int = 65536) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def file_entry(path: str | os.PathLike[str], base_dir: str | os.PathLike[str], kind: str) -> dict:
    p = Path(path).resolve()
    base = Path(base_dir).resolve()
    rel = p.relative_to(base).as_posix()
    return {
        "rel_path": rel,
        "kind": kind,
        "size_bytes": p.stat().st_size,
        "sha256": sha256_file(p),
    }


def _write_text_atomic(dest_path: Path, text: str) -> None:
    tmp_path = dest_path.with_name(f".{dest_path.name}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, dest_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _format_manifest_txt(manifest: dict) -> str:
    cap = manifest["capture"]
    host = manifest["host"]
    lines = [
        "PNP-ACG THREAD CAPTURE - CHAIN OF CUSTODY MANIFEST",
        "=" * 60,
        f"Tool           : {manifest['tool']} v{manifest['tool_version']}",
        f"Schema Version : {manifest['schema_version']}",
        f"Case Base Name : {manifest['base_name']}",
        f"Started (PHT)  : {manifest['started_at_pht']}",
        f"Ended (PHT)    : {manifest['ended_at_pht']}",
        f"Computer Name  : {host['computer_name']}",
        f"OS             : {host['os']}",
        f"Window Title   : {cap['window_title']}",
        f"Capture Mode   : {cap.get('mode', 'fixed')}",
        f"Stop Reason    : {cap['reason']}",
        f"Captured Frames: {cap['captured_count']}",
        f"Skipped Dupes  : {cap['skipped_duplicates']}",
    ]
    cont = manifest.get("continuity")
    if cont:
        locked = cont["checkpoint_locked_count"]
        transitions = max(0, cap["captured_count"] - 1)
        avg_ov = cont["avg_overlap_pct"]
        avg_str = f"{avg_ov:.1f}%" if avg_ov is not None else "n/a"
        lines.append(
            f"Continuity     : {locked}/{transitions} checkpoint-locked "
            f"(avg overlap {avg_str}, fallbacks: {cont['fallback_count']}, "
            f"partial tail: {cont['partial_tail_count']})"
        )
    lines.extend(
        [
            f"Total Files    : {manifest['file_count']}",
            f"Total Bytes    : {manifest['total_bytes']}",
            f"Files Digest   : {manifest['manifest_sha256']}",
            "-" * 60,
            f"{'SHA-256':64}  {'BYTES':>10}  {'KIND':10}  PATH",
        ]
    )
    for entry in manifest["files"]:
        lines.append(
            f"{entry['sha256']}  {entry['size_bytes']:>10}  {entry['kind']:10}  {entry['rel_path']}"
        )
    lines.append("")
    return "\n".join(lines)


def _build_continuity(capture_summary: dict) -> dict:
    frame_meta = capture_summary.get("frame_meta") or []
    locked = sum(1 for m in frame_meta if m.get("tracking_mode") == "checkpoint_locked")
    fallbacks = sum(1 for m in frame_meta if m.get("tracking_mode") == "calibrated_fallback")
    partial_tails = sum(1 for m in frame_meta if m.get("tracking_mode") == "partial_tail")
    overlaps = [m["overlap_pct"] for m in frame_meta if m.get("overlap_pct") is not None]
    confs = [m["checkpoint_confidence"] for m in frame_meta if m.get("checkpoint_confidence") is not None]
    return {
        "mode": capture_summary.get("mode", "fixed"),
        "checkpoint_locked_count": locked,
        "fallback_count": fallbacks,
        "partial_tail_count": partial_tails,
        "avg_overlap_pct": round(sum(overlaps) / len(overlaps), 1) if overlaps else None,
        "min_confidence": round(min(confs), 4) if confs else None,
        "frames": frame_meta,
    }


def cleanup_raw_pngs(
    frame_files: list[str | os.PathLike[str]],
    session_dir: str | os.PathLike[str],
    flat: bool = False,
) -> int:
    removed = 0
    for f in frame_files:
        p = Path(f)
        if p.is_file():
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    if not flat:
        raw_dir = Path(session_dir) / "raw"
        if raw_dir.is_dir():
            try:
                if not any(raw_dir.iterdir()):
                    raw_dir.rmdir()
            except OSError:
                pass
    return removed


def write_manifest(
    session_dir: str | os.PathLike[str],
    base_name: str,
    capture_summary: dict,
    pdf_summary: dict | None = None,
    started_at_pht: str | None = None,
    ended_at_pht: str | None = None,
    tool_version: str = "0.6.0",
    flat: bool = False,
    pdf_settings: dict | None = None,
    keep_png: bool = True,
) -> dict:
    sess = Path(session_dir).resolve()
    sess.mkdir(parents=True, exist_ok=True)

    started = started_at_pht or now_pht_iso()
    ended = ended_at_pht or now_pht_iso()

    files: list[dict] = []
    if keep_png:
        for raw_path in capture_summary.get("frame_files", []):
            if Path(raw_path).is_file():
                files.append(file_entry(raw_path, sess, "raw_png"))

    if pdf_summary:
        for page_path in pdf_summary.get("page_pdfs", []):
            files.append(file_entry(page_path, sess, "page_pdf"))
        merged = pdf_summary.get("merged_pdf")
        if merged:
            files.append(file_entry(merged, sess, "merged_pdf"))

    canonical_files = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    manifest_sha256 = hashlib.sha256(canonical_files).hexdigest()
    total_bytes = sum(int(e["size_bytes"]) for e in files)

    manifest = {
        "schema_version": "1.0",
        "tool": "PNP-ACG Thread Capture Prototype",
        "tool_version": tool_version,
        "base_name": base_name,
        "started_at_pht": started,
        "ended_at_pht": ended,
        "host": {
            "computer_name": platform.node(),
            "os": platform.platform(),
        },
        "capture": {
            "mode": capture_summary.get("mode", "fixed"),
            "window_title": capture_summary.get("window_title", ""),
            "rect": capture_summary.get("rect", []),
            "scroll_anchor": capture_summary.get("scroll_anchor", []),
            "captured_count": capture_summary.get("captured_count", 0),
            "skipped_duplicates": capture_summary.get("skipped_duplicates", 0),
            "reason": capture_summary.get("reason", ""),
        },
        "pdf_settings": pdf_settings,
        "continuity": _build_continuity(capture_summary),
        "file_count": len(files),
        "total_bytes": total_bytes,
        "manifest_sha256": manifest_sha256,
        "files": files,
    }

    if flat:
        json_path = sess / f"{base_name}_manifest.json"
        txt_path = sess / f"{base_name}_manifest.txt"
    else:
        json_path = sess / "manifest.json"
        txt_path = sess / "manifest.txt"

    _write_text_atomic(json_path, json.dumps(manifest, indent=2, sort_keys=False) + "\n")
    _write_text_atomic(txt_path, _format_manifest_txt(manifest))

    return {
        "manifest_json": str(json_path),
        "manifest_txt": str(txt_path),
        "file_count": len(files),
        "total_bytes": total_bytes,
    }


def _safe_resolve_rel(base_dir: Path, rel_path: str) -> Path | None:
    if not isinstance(rel_path, str) or not rel_path:
        return None
    normalized = rel_path.replace("\\", "/")
    p = Path(normalized)
    if p.is_absolute() or ".." in p.parts:
        return None
    resolved = (base_dir / p).resolve()
    try:
        resolved.relative_to(base_dir)
    except ValueError:
        return None
    return resolved


def verify_manifest(manifest_path: str | os.PathLike[str]) -> dict:
    m_path = Path(manifest_path).resolve()
    base_dir = m_path.parent
    data = json.loads(m_path.read_text(encoding="utf-8"))
    entries = data.get("files")
    if not isinstance(entries, list):
        raise ValueError("Manifest 'files' field must be a list.")

    checked = 0
    missing: list[str] = []
    mismatched: list[str] = []
    invalid_paths: list[str] = []

    for entry in entries:
        rel_path = entry.get("rel_path")
        target = _safe_resolve_rel(base_dir, rel_path)
        if target is None:
            invalid_paths.append(str(rel_path))
            continue
        checked += 1
        if not target.is_file():
            missing.append(rel_path)
            continue
        actual_size = target.stat().st_size
        expected_size = entry.get("size_bytes")
        actual_hash = sha256_file(target)
        expected_hash = str(entry.get("sha256", "")).lower()
        if actual_size != expected_size or actual_hash != expected_hash:
            mismatched.append(rel_path)

    ok = not (missing or mismatched or invalid_paths)
    return {
        "ok": ok,
        "checked": checked,
        "missing": missing,
        "mismatched": mismatched,
        "invalid_paths": invalid_paths,
    }
