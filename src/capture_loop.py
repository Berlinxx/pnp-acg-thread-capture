from datetime import datetime
from pathlib import Path
import threading
import time
from typing import Callable

import mss
from PIL import Image

from . import checkpoint, config, dedup, viewport, win_env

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
    mode: str = "smart",
    direction: str = config.DEFAULT_DIRECTION,
    scroll_ticks: int = config.DEFAULT_SCROLL_TICKS,
    settle_sec: float = config.DEFAULT_SETTLE_SEC,
    retry_backoffs: tuple[float, ...] = config.RETRY_BACKOFFS,
    diff_threshold: float = config.DIFF_THRESHOLD,
    max_identical_before_stop: int = config.MAX_IDENTICAL_BEFORE_STOP,
    max_frames: int | None = config.MAX_FRAMES,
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
    on_frame_saved: Callable[[str, dict], None] | None = None,
    neutral_cursor_fn: Callable[[int, tuple[int, int, int, int]], bool] | None = None,
) -> dict:
    clean_name = win_env.sanitize_base_name(base_name)
    if mode not in ("smart", "fixed"):
        raise ValueError(f"Invalid capture mode: {mode!r} (expected 'smart' or 'fixed').")
    if direction not in ("down", "up"):
        raise ValueError(f"Invalid scroll direction: {direction!r} (expected 'down' or 'up').")
    signed_ticks = -abs(int(scroll_ticks)) if direction == "down" else abs(int(scroll_ticks))
    nudge_back, nudge_fwd = (1, -2) if direction == "down" else (-1, 2)
    end_reason = "BOTTOM_REACHED" if direction == "down" else "TOP_REACHED"
    frame_limit: int | None = None if (max_frames is None or int(max_frames) <= 0) else int(max_frames)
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
    using_real_scroll = scroll_fn is None
    scroll_fn = scroll_fn or win_env.scroll_at
    if neutral_cursor_fn is None and using_real_scroll:
        neutral_cursor_fn = win_env.move_cursor_neutral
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

        def _save_frame(img: Image.Image, meta: dict | None = None) -> str:
            idx = len(frame_files) + 1
            path = raw_dir / f"{clean_name}_{idx:03d}.png"
            img.save(path, format="PNG")
            frame_files.append(str(path))
            if meta is not None:
                meta["frame_idx"] = idx
                frame_meta.append(meta)
            if on_frame_saved is not None:
                on_frame_saved(str(path), meta or {"frame_idx": idx})
            _emit("running", f"Captured frame {idx}.")
            return str(path)

        frame_meta: list[dict] = []
        chat_rect: tuple[int, int, int, int] | None = None
        safe_rect: tuple[int, int, int, int] | None = None
        px_per_tick: float | None = None

        def _grab_clean() -> Image.Image:
            if neutral_cursor_fn is not None:
                neutral_cursor_fn(target_hwnd, rect)
            return capture_fn(rect)

        # Save Frame 1 BEFORE first scroll
        first_img = _grab_clean()
        prev_thumb = dedup.make_thumb(first_img)
        _save_frame(
            first_img,
            {
                "tracking_mode": "anchor_start" if mode == "smart" else "fixed",
                "checkpoint_confidence": 1.0 if mode == "smart" else None,
                "overlap_px": None,
                "overlap_pct": None,
                "scroll_corrections": 0,
                "backtracks": 0,
            },
        )

        if mode == "smart":
            dir_sign = -1 if direction == "down" else 1
            probe_ticks = 2
            px_per_tick = 80.0
            probe_img: Image.Image | None = None

            if not _wait_for_ready(
                target_hwnd, foreground_fn, is_minimized_fn, _should_stop, pause_event, sleep_fn, _emit
            ):
                reason = "ABORTED_BY_USER"
            else:
                # Primary 2-tick probe in requested direction
                scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], dir_sign * probe_ticks)
                sleep_fn(settle_sec)
                probe_img = _grab_clean()
                chat_rect = viewport.detect_chat_viewport(first_img, probe_img)

                if chat_rect is None and not _should_stop():
                    # Opposite 2-tick probe fallback
                    scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], -dir_sign * probe_ticks)
                    sleep_fn(settle_sec)
                    probe_img_alt = _grab_clean()
                    chat_rect = viewport.detect_chat_viewport(probe_img, probe_img_alt)
                    if chat_rect is not None:
                        probe_img = probe_img_alt

                if chat_rect is None:
                    reason = "SINGLE_PAGE_OR_NO_SCROLL"
                else:
                    safe_rect = viewport.compute_safe_rect(chat_rect)
                    gx, gy = viewport.compute_gutter_anchor(chat_rect)
                    scroll_anchor = (rect[0] + gx, rect[1] + gy)

                    first_safe = first_img.crop(safe_rect)
                    probe_safe = probe_img.crop(safe_rect)
                    est = viewport.estimate_px_per_tick(
                        first_safe, probe_safe, probe_ticks=probe_ticks, direction=direction
                    )
                    if est is not None and est > 5.0:
                        px_per_tick = est

                    safe_h = safe_rect[3] - safe_rect[1]
                    prev_img = first_img
                    pending_img: Image.Image | None = probe_img
                    pending_ticks = probe_ticks

                    while frame_limit is None or len(frame_files) < frame_limit:
                        if _should_stop():
                            reason = "ABORTED_BY_USER"
                            break
                        if not _wait_for_ready(
                            target_hwnd, foreground_fn, is_minimized_fn, _should_stop, pause_event, sleep_fn, _emit
                        ):
                            reason = "ABORTED_BY_USER"
                            break

                        prev_safe = prev_img.crop(safe_rect)
                        cp = checkpoint.pick_checkpoint(prev_safe, direction=direction)

                        if cp.low_texture:
                            max_step = max(1, int((safe_h * 0.72) / max(1.0, px_per_tick)))
                            fb_ticks = min(max_step, max(1, round((safe_h * 0.72) / max(1.0, px_per_tick))))
                            scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], dir_sign * fb_ticks)
                            sleep_fn(settle_sec)
                            if _should_stop():
                                reason = "ABORTED_BY_USER"
                                break
                            cand_img = _grab_clean()
                            cand_thumb = dedup.make_thumb(cand_img)
                            if dedup.is_duplicate(prev_thumb, cand_thumb, threshold=diff_threshold):
                                skipped_duplicates += 1
                                identical_streak += 1
                                if identical_streak >= max_identical_before_stop:
                                    reason = end_reason
                                    break
                                continue
                            identical_streak = 0
                            prev_thumb = cand_thumb
                            prev_img = cand_img
                            pending_img = None
                            _save_frame(
                                cand_img,
                                {
                                    "tracking_mode": "calibrated_fallback",
                                    "checkpoint_confidence": 0.0,
                                    "overlap_px": None,
                                    "overlap_pct": None,
                                    "scroll_corrections": 0,
                                    "backtracks": 0,
                                },
                            )
                            continue

                        if direction == "down":
                            y_target_min = 6
                            y_target_ideal = 18
                            y_target_max = min(68, max(24, int(safe_h * 0.10)))
                        else:
                            y_target_max = max(0, safe_h - cp.height - 6)
                            y_target_ideal = max(0, safe_h - cp.height - 18)
                            y_target_min = max(0, safe_h - cp.height - min(68, max(24, int(safe_h * 0.10))))

                        max_step_ticks = max(1, int((safe_h * 0.72) / max(1.0, px_per_tick)))
                        if pending_img is not None:
                            cand_img = pending_img
                            total_ticks = pending_ticks
                            pending_img = None
                            pending_ticks = 0
                        else:
                            est_dist = abs(cp.y_src - y_target_ideal)
                            first_ticks = min(max_step_ticks, max(1, int((est_dist / max(1.0, px_per_tick)) * 0.85)))
                            scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], dir_sign * first_ticks)
                            sleep_fn(settle_sec)
                            if _should_stop():
                                reason = "ABORTED_BY_USER"
                                break
                            cand_img = _grab_clean()
                            total_ticks = first_ticks

                        corrections = 0
                        backtracks = 0
                        last_y: int | None = None
                        done_session = False

                        while True:
                            if _should_stop():
                                reason = "ABORTED_BY_USER"
                                done_session = True
                                break

                            cand_safe = cand_img.crop(safe_rect)
                            match = checkpoint.find_checkpoint(cand_safe, cp, expand_retry_img=prev_safe)

                            if match.found and match.y_found is not None:
                                y_f = match.y_found
                                in_band = y_target_min <= y_f <= y_target_max
                                is_undershot = (y_f > y_target_max) if direction == "down" else (y_f < y_target_min)

                                if in_band or (
                                    backtracks >= 1
                                    and is_undershot
                                    and abs(y_f - y_target_ideal) <= max(1.0, px_per_tick)
                                ) or (
                                    # Slightly above y_target_min but checkpoint still visible -> accept cleanly
                                    not is_undershot
                                    and y_f >= 0
                                    and (y_f < y_target_min if direction == "down" else y_f > y_target_max)
                                ):
                                    shift_px = abs(y_f - cp.y_src)
                                    if total_ticks > 0 and shift_px >= 20 and match.confidence >= 0.90:
                                        obs_ppt = shift_px / total_ticks
                                        if obs_ppt > 5.0:
                                            px_per_tick = 0.7 * px_per_tick + 0.3 * obs_ppt
                                    overlap_px = max(
                                        0,
                                        (y_f + cp.height) if direction == "down" else (safe_h - y_f),
                                    )
                                    overlap_pct = round(100.0 * overlap_px / max(1, safe_h), 1)
                                    identical_streak = 0
                                    prev_thumb = dedup.make_thumb(cand_img)
                                    prev_img = cand_img
                                    _save_frame(
                                        cand_img,
                                        {
                                            "tracking_mode": "checkpoint_locked",
                                            "checkpoint_confidence": round(match.confidence, 4),
                                            "overlap_px": overlap_px,
                                            "overlap_pct": overlap_pct,
                                            "scroll_corrections": corrections,
                                            "backtracks": backtracks,
                                        },
                                    )
                                    break

                                if is_undershot:
                                    stuck = last_y is not None and abs(y_f - last_y) < 5
                                    if stuck:
                                        # Retry backoffs + direction-aware micro-nudge
                                        recovered = False
                                        for attempt_idx, backoff in enumerate(retry_backoffs):
                                            if _should_stop():
                                                reason = "ABORTED_BY_USER"
                                                done_session = True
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
                                                done_session = True
                                                break
                                            if attempt_idx >= 1:
                                                scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], nudge_back)
                                                sleep_fn(0.25)
                                                scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], nudge_fwd)
                                            else:
                                                scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], dir_sign * 2)
                                            sleep_fn(backoff)
                                            if _should_stop():
                                                reason = "ABORTED_BY_USER"
                                                done_session = True
                                                break
                                            retry_img = _grab_clean()
                                            retry_match = checkpoint.find_checkpoint(
                                                retry_img.crop(safe_rect), cp, expand_retry_img=prev_safe
                                            )
                                            if (
                                                retry_match.found
                                                and retry_match.y_found is not None
                                                and abs(retry_match.y_found - y_f) >= 5
                                            ):
                                                cand_img = retry_img
                                                last_y = y_f
                                                recovered = True
                                                break
                                        if done_session:
                                            break
                                        if recovered:
                                            continue
                                        # Partial Tail-Frame Rule
                                        total_shift = abs(y_f - cp.y_src)
                                        if total_shift >= 25:
                                            overlap_px = max(
                                                0,
                                                (y_f + cp.height) if direction == "down" else (safe_h - y_f),
                                            )
                                            overlap_pct = round(100.0 * overlap_px / max(1, safe_h), 1)
                                            _save_frame(
                                                cand_img,
                                                {
                                                    "tracking_mode": "partial_tail",
                                                    "checkpoint_confidence": round(match.confidence, 4),
                                                    "overlap_px": overlap_px,
                                                    "overlap_pct": overlap_pct,
                                                    "scroll_corrections": corrections,
                                                    "backtracks": backtracks,
                                                },
                                            )
                                        reason = end_reason
                                        done_session = True
                                        break

                                    if corrections >= 10:
                                        total_shift = abs(y_f - cp.y_src)
                                        if total_shift >= 5:
                                            overlap_px = max(
                                                0,
                                                (y_f + cp.height) if direction == "down" else (safe_h - y_f),
                                            )
                                            overlap_pct = round(100.0 * overlap_px / max(1, safe_h), 1)
                                            prev_thumb = dedup.make_thumb(cand_img)
                                            prev_img = cand_img
                                            _save_frame(
                                                cand_img,
                                                {
                                                    "tracking_mode": "calibrated_fallback",
                                                    "checkpoint_confidence": round(match.confidence, 4),
                                                    "overlap_px": overlap_px,
                                                    "overlap_pct": overlap_pct,
                                                    "scroll_corrections": corrections,
                                                    "backtracks": backtracks,
                                                },
                                            )
                                        break

                                    last_y = y_f
                                    rem_px = abs(y_f - y_target_ideal)
                                    if backtracks >= 1 or rem_px <= 2.0 * max(1.0, px_per_tick):
                                        step_ticks = 1
                                    else:
                                        step_ticks = min(max_step_ticks, max(1, int(round(rem_px / max(1.0, px_per_tick)))))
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
                                        done_session = True
                                        break
                                    scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], dir_sign * step_ticks)
                                    total_ticks += step_ticks
                                    corrections += 1
                                    sleep_fn(settle_sec)
                                    cand_img = _grab_clean()
                                    continue

                                # Past target edge (slightly overshot with match still visible)
                                if backtracks < 8:
                                    bt_ticks = 1
                                    scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], -dir_sign * bt_ticks)
                                    total_ticks = max(0, total_ticks - bt_ticks)
                                    backtracks += 1
                                    last_y = None
                                    px_per_tick = min(200.0, px_per_tick * 1.15)
                                    sleep_fn(settle_sec)
                                    cand_img = _grab_clean()
                                    continue

                            # Checkpoint missing (overshot) -> Auto-Backtrack
                            if backtracks < 8:
                                bt_ticks = max(2, min(4, max(1, abs(total_ticks)) // 2))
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
                                    done_session = True
                                    break
                                scroll_fn(target_hwnd, scroll_anchor[0], scroll_anchor[1], -dir_sign * bt_ticks)
                                total_ticks = max(0, total_ticks - bt_ticks)
                                backtracks += 1
                                last_y = None
                                px_per_tick = min(200.0, px_per_tick * 1.15)
                                sleep_fn(settle_sec)
                                cand_img = _grab_clean()
                                continue

                            # Backtracks exhausted -> fallback save if distinct
                            cand_thumb = dedup.make_thumb(cand_img)
                            if not dedup.is_duplicate(prev_thumb, cand_thumb, threshold=diff_threshold):
                                prev_thumb = cand_thumb
                                prev_img = cand_img
                                _save_frame(
                                    cand_img,
                                    {
                                        "tracking_mode": "calibrated_fallback",
                                        "checkpoint_confidence": round(match.confidence, 4),
                                        "overlap_px": None,
                                        "overlap_pct": None,
                                        "scroll_corrections": corrections,
                                        "backtracks": backtracks,
                                    },
                                )
                            break

                        if done_session:
                            break
        else:
            # Fixed-tick legacy mode
            while frame_limit is None or len(frame_files) < frame_limit:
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

                candidate = _grab_clean()
                cand_thumb = dedup.make_thumb(candidate)

                if not dedup.is_duplicate(prev_thumb, cand_thumb, threshold=diff_threshold):
                    identical_streak = 0
                    prev_thumb = cand_thumb
                    _save_frame(
                        candidate,
                        {
                            "tracking_mode": "fixed",
                            "checkpoint_confidence": None,
                            "overlap_px": None,
                            "overlap_pct": None,
                            "scroll_corrections": 0,
                            "backtracks": 0,
                        },
                    )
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
                    retry_img = _grab_clean()
                    retry_thumb = dedup.make_thumb(retry_img)
                    if not dedup.is_duplicate(prev_thumb, retry_thumb, threshold=diff_threshold):
                        identical_streak = 0
                        prev_thumb = retry_thumb
                        _save_frame(
                            retry_img,
                            {
                                "tracking_mode": "fixed",
                                "checkpoint_confidence": None,
                                "overlap_px": None,
                                "overlap_pct": None,
                                "scroll_corrections": 0,
                                "backtracks": 0,
                            },
                        )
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
            "mode": mode,
            "direction": direction,
            "window_title": window_title,
            "rect": list(rect),
            "chat_rect": list(chat_rect) if chat_rect is not None else None,
            "safe_rect": list(safe_rect) if safe_rect is not None else None,
            "scroll_anchor": list(scroll_anchor),
            "px_per_tick": round(px_per_tick, 2) if px_per_tick is not None else None,
            "captured_count": len(frame_files),
            "skipped_duplicates": skipped_duplicates,
            "reason": reason,
            "frame_files": frame_files,
            "frame_meta": frame_meta,
        }
    finally:
        if sct_ctx is not None:
            sct_ctx.close()
