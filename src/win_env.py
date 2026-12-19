import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

from .config import CLOUD_PATH_MARKERS, MIN_FREE_BYTES, SCROLL_NOTCH_DELAY_SEC

DWMWA_EXTENDED_FRAME_BOUNDS = 9
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120
VK_ESCAPE = 0x1B
VK_F9 = 0x78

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
