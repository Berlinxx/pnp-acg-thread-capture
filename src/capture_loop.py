from datetime import datetime
from pathlib import Path
import threading
import time
from typing import Callable

import mss
from PIL import Image

from . import config, dedup, win_env

CaptureFn = Callable[[tuple[int, int, int, int]], Image.Image]
ScrollFn = Callable[[int, int, int, int], bool]
AbortFn = Callable[[], bool]
ProgressFn = Callable[[dict], None]


def _default_capture(sct: mss.mss, rect: tuple[int, int, int, int]) -> Image.Image:
    left, top, right, bottom = rect
    monitor = {
        "left": left,
        "top": top,
        "width": right - left,
        "height": bottom - top,
    }
    shot = sct.grab(monitor)
    return Image.frombytes("RGB", shot.size, shot.rgb)


def _point_in_rect(pt: tuple[int, int], rect: tuple[int, int, int, int]) -> bool:
    x, y = pt
    left, top, right, bottom = rect
    return left <= x < right and top <= y < bottom


def _choose_scroll_anchor(
    cursor_pt: tuple[int, int],
    rect: tuple[int, int, int, int],
) -> tuple[int, int]:
    if _point_in_rect(cursor_pt, rect):
        return cursor_pt
    left, top, right, bottom = rect
    return ((left + right) // 2, (top + bottom) // 2)


def _wait_for_ready(
    target_hwnd: int,
    foreground_fn: Callable[[], tuple[int, str]],
    is_minimized_fn: Callable[[int], bool],
    should_stop_fn: AbortFn,
    pause_event: threading.Event | None,
    sleep_fn: Callable[[float], None],
    emit_fn: Callable[[str, str], None],
) -> bool:
    paused_reason: str | None = None
    while True:
        if should_stop_fn():
            return False
        if pause_event is not None and pause_event.is_set():
            if paused_reason != "manual":
                emit_fn("paused", "Paused by user. Click Resume to continue.")
                paused_reason = "manual"
            sleep_fn(0.2)
            continue
        fg_hwnd, _ = foreground_fn()
        if fg_hwnd != target_hwnd or is_minimized_fn(target_hwnd):
            if paused_reason != "focus":
                emit_fn("paused", "Target window lost focus or is minimized. Pausing (ESC/F9 to abort)...")
                paused_reason = "focus"
            sleep_fn(0.2)
            continue
        if paused_reason is not None:
            emit_fn("running", "Resuming capture.")
        return True


def run_capture(
    base_name: str,
    out_dir: str | Path,
    *,
    flat: bool = False,
    direction: str = config.DEFAULT_DIRECTION,
    scroll_ticks: int = config.DEFAULT_SCROLL_TICKS,
    settle_sec: float = config.DEFAULT_SETTLE_SEC,
    retry_backoffs: tuple[float, ...] = config.RETRY_BACKOFFS,
    diff_threshold: float = config.DIFF_THRESHOLD,
    max_identical_before_stop: int = config.MAX_IDENTICAL_BEFORE_STOP,
    max_frames: int = config.MAX_FRAMES,
    target_hwnd: int | None = None,
    window_title: str | None = None,
    capture_fn: CaptureFn | None = None,
    scroll_fn: ScrollFn | None = None,
    abort_fn: AbortFn | None = None,
    flush_abort_fn: Callable[[], None] | None = None,
    foreground_fn: Callable[[], tuple[int, str]] | None = None,
    window_rect_fn: Callable[[int], tuple[int, int, int, int] | None] | None = None,
    is_minimized_fn: Callable[[int], bool] | None = None,
    cursor_pos_fn: Callable[[], tuple[int, int]] | None = None,
    monitor_bounds_fn: Callable[[], tuple[int, int, int, int] | dict[str, int]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    stop_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_progress: ProgressFn | None = None,
) -> dict:
    clean_name = win_env.sanitize_base_name(base_name)
    if direction not in ("down", "up"):
        raise ValueError(f"Invalid scroll direction: {direction!r} (expected 'down' or 'up').")
    signed_ticks = -abs(int(scroll_ticks)) if direction == "down" else abs(int(scroll_ticks))
    nudge_back, nudge_fwd = (1, -2) if direction == "down" else (-1, 2)
    end_reason = "BOTTOM_REACHED" if direction == "down" else "TOP_REACHED"
    out_path = Path(out_dir).expanduser().resolve()
    if flat:
        session_dir = out_path
        raw_dir = out_path
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = out_path / f"{clean_name}_{stamp}"
        raw_dir = session_dir / "raw"

    raw_dir.mkdir(parents=True, exist_ok=True)
    win_env.ensure_no_collision(raw_dir, clean_name)

    foreground_fn = foreground_fn or win_env.get_foreground_window
    window_rect_fn = window_rect_fn or win_env.get_window_rect
    is_minimized_fn = is_minimized_fn or win_env.is_window_minimized
    cursor_pos_fn = cursor_pos_fn or win_env.get_cursor_pos
    scroll_fn = scroll_fn or win_env.scroll_at
    abort_fn = abort_fn or win_env.is_abort_pressed
    flush_abort_fn = flush_abort_fn or win_env.flush_abort_keys

    sct_ctx = None
    if capture_fn is None or monitor_bounds_fn is None:
        sct_ctx = mss.mss()

    try:
        if capture_fn is None:
            capture_fn = lambda r: _default_capture(sct_ctx, r)
        if monitor_bounds_fn is None:
            monitor_bounds_fn = lambda: sct_ctx.monitors[0]

        if target_hwnd is None:
            target_hwnd, detected_title = foreground_fn()
            if window_title is None:
                window_title = detected_title
        elif window_title is None:
            window_title = ""

        raw_rect = window_rect_fn(target_hwnd)
        if raw_rect is None:
            raise RuntimeError("Target window rect is invalid or minimized.")

        bounds = monitor_bounds_fn()
        rect = win_env.clamp_rect_to_bounds(raw_rect, bounds)
        if rect is None:
            raise RuntimeError("Target window is outside virtual monitor bounds.")

        scroll_anchor = _choose_scroll_anchor(cursor_pos_fn(), rect)
        flush_abort_fn()

        frame_files: list[str] = []
        skipped_duplicates = 0
        identical_streak = 0
        reason = "MAX_FRAMES_REACHED"

        def _should_stop() -> bool:
            return bool(abort_fn() or (stop_event is not None and stop_event.is_set()))

        def _emit(status: str, message: str) -> None:
            if on_progress is not None:
                on_progress(
                    {
                        "status": status,
                        "captured_count": len(frame_files),
                        "skipped_duplicates": skipped_duplicates,
                        "message": message,
                    }
                )

        def _save_frame(img: Image.Image) -> str:
            idx = len(frame_files) + 1
            path = raw_dir / f"{clean_name}_{idx:03d}.png"
            img.save(path, format="PNG")
            frame_files.append(str(path))
            _emit("running", f"Captured frame {idx}.")
            return str(path)

        # Save Frame 1 BEFORE first scroll
        first_img = capture_fn(rect)
        prev_thumb = dedup.make_thumb(first_img)
        _save_frame(first_img)

        while len(frame_files) < max_frames:
            if _should_stop():
                reason = "ABORTED_BY_USER"
                break

            if not _wait_for_ready(
                target_hwnd,
                foreground_fn,
                is_minimized_fn,
                _should_stop,
                pause_event,
                sleep_fn,
                _emit,
            ):
                reason = "ABORTED_BY_USER"
                break

            scrolled = scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], signed_ticks)
            if not scrolled:
                continue

            sleep_fn(settle_sec)
            if _should_stop():
                reason = "ABORTED_BY_USER"
                break

            candidate = capture_fn(rect)
            cand_thumb = dedup.make_thumb(candidate)

            if not dedup.is_duplicate(prev_thumb, cand_thumb, threshold=diff_threshold):
                identical_streak = 0
                prev_thumb = cand_thumb
                _save_frame(candidate)
                continue

            # Duplicate detected -> retry with backoff & micro-nudge
            accepted = False
            aborted = False
            for attempt_idx, backoff in enumerate(retry_backoffs):
                if _should_stop():
                    aborted = True
                    break
                if not _wait_for_ready(
                    target_hwnd,
                    foreground_fn,
                    is_minimized_fn,
                    _should_stop,
                    pause_event,
                    sleep_fn,
                    _emit,
                ):
                    aborted = True
                    break
                if attempt_idx >= 1:
                    scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], nudge_back)
                    sleep_fn(0.25)
                    scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], nudge_fwd)
                sleep_fn(backoff)
                if _should_stop():
                    aborted = True
                    break
                retry_img = capture_fn(rect)
                retry_thumb = dedup.make_thumb(retry_img)
                if not dedup.is_duplicate(prev_thumb, retry_thumb, threshold=diff_threshold):
                    identical_streak = 0
                    prev_thumb = retry_thumb
                    _save_frame(retry_img)
                    accepted = True
                    break

            if aborted:
                reason = "ABORTED_BY_USER"
                break

            if not accepted:
                skipped_duplicates += 1
                identical_streak += 1
                _emit("running", f"Duplicate frame skipped ({identical_streak}/{max_identical_before_stop}).")
                if identical_streak >= max_identical_before_stop:
                    reason = end_reason
                    break

        _emit("done", f"Capture complete ({reason}).")
        return {
            "session_dir": str(session_dir),
            "raw_dir": str(raw_dir),
            "base_name": clean_name,
            "direction": direction,
            "window_title": window_title,
            "rect": list(rect),
            "scroll_anchor": list(scroll_anchor),
            "captured_count": len(frame_files),
            "skipped_duplicates": skipped_duplicates,
            "reason": reason,
            "frame_files": frame_files,
        }
    finally:
        if sct_ctx is not None:
            sct_ctx.close()
