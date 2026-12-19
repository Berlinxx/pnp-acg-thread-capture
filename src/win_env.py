import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

from .config import (
    CLOUD_PATH_MARKERS,
    MAX_FIT_LOGICAL_WIDTH,
    MIN_FIT_LOGICAL_WIDTH,
    MIN_FREE_BYTES,
    SCROLL_NOTCH_DELAY_SEC,
)

DWMWA_EXTENDED_FRAME_BOUNDS = 9
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120
VK_ESCAPE = 0x1B
VK_F9 = 0x78
MONITOR_DEFAULTTONEAREST = 2
SW_RESTORE = 9
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT),
    ]

_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

_user32 = ctypes.windll.user32
_dwmapi = ctypes.windll.dwmapi

_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
_user32.GetCursorPos.restype = wintypes.BOOL
_user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
_user32.SetCursorPos.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.IsZoomed.argtypes = [wintypes.HWND]
_user32.IsZoomed.restype = wintypes.BOOL
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
_user32.SetWindowPos.restype = wintypes.BOOL
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.MonitorFromWindow.restype = wintypes.HMONITOR
_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
_user32.GetMonitorInfoW.restype = wintypes.BOOL
_user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WINDOWPLACEMENT)]
_user32.GetWindowPlacement.restype = wintypes.BOOL
_user32.SetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WINDOWPLACEMENT)]
_user32.SetWindowPlacement.restype = wintypes.BOOL
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetWindowRect.restype = wintypes.BOOL
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = ctypes.c_short
_user32.mouse_event.argtypes = [
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_size_t,
]
_user32.mouse_event.restype = None


def enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            _user32.SetProcessDPIAware()
        except Exception:
            pass


def get_foreground_window() -> tuple[int, str]:
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return 0, ""
    length = _user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buf, length + 1)
    return int(hwnd), buf.value


def get_cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    if not _user32.GetCursorPos(ctypes.byref(pt)):
        return 0, 0
    return int(pt.x), int(pt.y)


def is_window_minimized(hwnd: int) -> bool:
    if not hwnd:
        return True
    return bool(_user32.IsIconic(hwnd))


def get_monitor_work_area(hwnd: int) -> tuple[int, int, int, int]:
    hmon = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    if hmon and _user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
        rc = info.rcWork
        return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    # Primary screen fallback
    return (0, 0, int(_user32.GetSystemMetrics(0)), int(_user32.GetSystemMetrics(1)))


def get_window_dpi(hwnd: int) -> int:
    try:
        fn = getattr(_user32, "GetDpiForWindow", None)
        if fn is not None and hwnd:
            dpi = int(fn(wintypes.HWND(hwnd)))
            if dpi > 0:
                return dpi
    except Exception:
        pass
    return 96


def save_window_placement(hwnd: int) -> _WINDOWPLACEMENT | None:
    if not hwnd:
        return None
    wp = _WINDOWPLACEMENT()
    wp.length = ctypes.sizeof(_WINDOWPLACEMENT)
    if _user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
        return wp
    return None


def restore_window_placement(hwnd: int, placement: _WINDOWPLACEMENT | None) -> bool:
    if not hwnd or placement is None:
        return False
    return bool(_user32.SetWindowPlacement(hwnd, ctypes.byref(placement)))


def compute_fitted_rect(
    work_area: tuple[int, int, int, int],
    dpi: int,
    aspect_ratio: float,
    min_logical_w: int = MIN_FIT_LOGICAL_WIDTH,
    max_logical_w: int = MAX_FIT_LOGICAL_WIDTH,
) -> tuple[int, int, int, int]:
    wl, wt, wr, wb = (int(v) for v in work_area)
    work_w = max(1, wr - wl)
    work_h = max(1, wb - wt)
    scale = max(0.5, (dpi or 96) / 96.0)
    ar = float(aspect_ratio)
    if ar <= 0:
        raise ValueError("aspect_ratio must be positive.")

    min_w_px = min(work_w, max(1, int(round(min_logical_w * scale))))
    max_w_px = min(work_w, max(min_w_px, int(round(max_logical_w * scale))))

    # Start from ~92% work height, derive width from printable aspect ratio,
    # strictly capped to [min_w_px, max_w_px] so Messenger's Chats sidebar collapses.
    tall_h = max(1, int(round(work_h * 0.92)))
    target_w = int(round(tall_h * ar))
    target_w = max(min_w_px, min(max_w_px, target_w))
    target_h = int(round(target_w / ar))

    if target_h > work_h:
        target_h = work_h
        target_w = max(min_w_px, min(max_w_px, int(round(target_h * ar))))
    if target_w > max_w_px:
        target_w = max_w_px
        target_h = min(work_h, max(1, int(round(target_w / ar))))

    target_w = max(min_w_px, min(max_w_px, target_w))
    target_h = max(1, min(work_h, target_h))
    return (wl, wt, wl + target_w, wt + target_h)


def fit_window_to_aspect(
    hwnd: int,
    aspect_ratio: float,
    min_logical_w: int = MIN_FIT_LOGICAL_WIDTH,
    max_logical_w: int = MAX_FIT_LOGICAL_WIDTH,
) -> dict:
    placement = save_window_placement(hwnd)
    if _user32.IsZoomed(hwnd) or _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.2)

    work_area = get_monitor_work_area(hwnd)
    dpi = get_window_dpi(hwnd)
    target_rect = compute_fitted_rect(
        work_area,
        dpi,
        aspect_ratio,
        min_logical_w=min_logical_w,
        max_logical_w=max_logical_w,
    )
    tl, tt, tr, tb = target_rect
    _user32.SetWindowPos(hwnd, 0, tl, tt, tr - tl, tb - tt, SWP_NOZORDER | SWP_NOACTIVATE)
    time.sleep(0.15)
    actual_rect = get_window_rect(hwnd)
    return {
        "hwnd": int(hwnd),
        "work_area": work_area,
        "dpi": dpi,
        "target_rect": target_rect,
        "actual_rect": actual_rect,
        "placement": placement,
    }


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not hwnd or is_window_minimized(hwnd):
        return None
    rect = wintypes.RECT()
    hr = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if hr != 0:
        if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
    left, top, right, bottom = (
        int(rect.left),
        int(rect.top),
        int(rect.right),
        int(rect.bottom),
    )
    if right <= left or bottom <= top:
        return None
    return (left, top, right, bottom)


def clamp_rect_to_bounds(
    rect: tuple[int, int, int, int],
    bounds: tuple[int, int, int, int] | dict[str, int],
) -> tuple[int, int, int, int] | None:
    if isinstance(bounds, dict):
        bl = int(bounds["left"])
        bt = int(bounds["top"])
        br = bl + int(bounds["width"])
        bb = bt + int(bounds["height"])
    else:
        bl, bt, br, bb = (int(v) for v in bounds)
    left = max(int(rect[0]), bl)
    top = max(int(rect[1]), bt)
    right = min(int(rect[2]), br)
    bottom = min(int(rect[3]), bb)
    if right <= left or bottom <= top:
        return None
    return (left, top, right, bottom)


def move_cursor_neutral(
    hwnd: int,
    rect: tuple[int, int, int, int],
    settle_sec: float = 0.20,
) -> bool:
    fg_hwnd, _ = get_foreground_window()
    if not hwnd or fg_hwnd != hwnd or is_window_minimized(hwnd):
        return False
    left, top, right, bottom = (int(v) for v in rect)
    if right <= left or bottom <= top:
        return False
    tx = max(left, min(left + 12, right - 1))
    ty = max(top, min(top + 12, bottom - 1))
    _user32.SetCursorPos(tx, ty)
    if settle_sec > 0:
        time.sleep(settle_sec)
    return True


def scroll_at(
    hwnd: int,
    x: int,
    y: int,
    ticks: int,
    notch_delay: float = SCROLL_NOTCH_DELAY_SEC,
) -> bool:
    notch_count = abs(int(ticks))
    if not hwnd or notch_count == 0:
        return False
    fg_hwnd, _ = get_foreground_window()
    if fg_hwnd != hwnd or is_window_minimized(hwnd):
        return False
    rect = get_window_rect(hwnd)
    if rect is None:
        return False
    left, top, right, bottom = rect
    tx = max(left, min(int(x), right - 1))
    ty = max(top, min(int(y), bottom - 1))
    _user32.SetCursorPos(tx, ty)
    step_delta = (WHEEL_DELTA if int(ticks) > 0 else -WHEEL_DELTA) & 0xFFFFFFFF
    fired = False
    for i in range(notch_count):
        fg_now, _ = get_foreground_window()
        if fg_now != hwnd or is_window_minimized(hwnd):
            break
        _user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, step_delta, 0)
        fired = True
        if notch_delay > 0 and i < notch_count - 1:
            time.sleep(notch_delay)
    return fired


def flush_abort_keys() -> None:
    _user32.GetAsyncKeyState(VK_ESCAPE)
    _user32.GetAsyncKeyState(VK_F9)


def is_abort_pressed() -> bool:
    return bool(
        (_user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
        or (_user32.GetAsyncKeyState(VK_F9) & 0x8000)
    )


def sanitize_base_name(raw: str) -> str:
    if raw is None:
        raise ValueError("Base name cannot be empty.")
    cleaned = _ILLEGAL_CHARS_RE.sub("", str(raw))
    cleaned = cleaned.strip().rstrip(". ")
    cleaned = cleaned[:64].rstrip(". ")
    if not cleaned:
        raise ValueError("Base name is empty after sanitization.")
    stem = cleaned.split(".", 1)[0].strip().upper()
    if stem in _RESERVED_NAMES:
        raise ValueError(f"Reserved Windows device name not allowed: {cleaned}")
    return cleaned


def check_output_dir(path: str | os.PathLike[str]) -> dict:
    resolved = str(Path(path).expanduser().resolve())
    lowered = resolved.lower()
    cloud_marker = next((m for m in CLOUD_PATH_MARKERS if m in lowered), None)
    is_cloud = cloud_marker is not None
    warnings: list[str] = []
    if is_cloud:
        warnings.append(
            f"Output path appears to be inside cloud-synced storage ('{cloud_marker}')."
        )

    writable = False
    free_bytes = 0
    error: str | None = None
    try:
        os.makedirs(resolved, exist_ok=True)
        fd, probe_path = tempfile.mkstemp(prefix=".pnp_probe_", dir=resolved)
        os.close(fd)
        os.unlink(probe_path)
        writable = True
        free_bytes = shutil.disk_usage(resolved).free
        if free_bytes < MIN_FREE_BYTES:
            warnings.append(
                f"Low disk space: {free_bytes // (1024 * 1024)} MB free "
                f"(recommended >= {MIN_FREE_BYTES // (1024 * 1024)} MB)."
            )
    except OSError as exc:
        error = str(exc)

    return {
        "path": resolved,
        "is_cloud": is_cloud,
        "cloud_marker": cloud_marker,
        "writable": writable,
        "free_bytes": free_bytes,
        "warnings": warnings,
        "error": error,
    }


def ensure_no_collision(target_dir: str | os.PathLike[str], base_name: str) -> None:
    target = Path(target_dir)
    if not target.exists():
        return
    prefix = f"{base_name}_"
    for entry in target.iterdir():
        if entry.is_file() and entry.name.startswith(prefix) and entry.name.lower().endswith(".png"):
            raise FileExistsError(
                f"Collision detected: '{entry.name}' already exists in '{target}'."
            )
