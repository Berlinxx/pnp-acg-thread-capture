from typing import Optional

from PIL import Image, ImageChops, ImageFilter, ImageStat

from . import checkpoint


def detect_chat_viewport(
    before_img: Image.Image,
    after_img: Image.Image,
    diff_threshold: int = 12,
    min_active_ratio: float = 0.01,
) -> Optional[tuple[int, int, int, int]]:
    g_before = before_img if before_img.mode == "L" else before_img.convert("L")
    g_after = after_img if after_img.mode == "L" else after_img.convert("L")
    if g_before.size != g_after.size:
        g_after = g_after.resize(g_before.size, Image.Resampling.BILINEAR)

    diff = ImageChops.difference(g_before, g_after)
    mask = diff.point(lambda v: 255 if v > diff_threshold else 0)
    # Morphological open to strip isolated 1px noise specs
    cleaned = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))

    active_ratio = ImageStat.Stat(cleaned).mean[0] / 255.0
    if active_ratio < min_active_ratio:
        return None

    bbox = cleaned.getbbox()
    if bbox is None:
        return None
    x1, y1, x2, y2 = bbox
    if (x2 - x1) < 200 or (y2 - y1) < 200:
        return None
    return (int(x1), int(y1), int(x2), int(y2))


def compute_safe_rect(
    chat_rect: tuple[int, int, int, int],
    top_inset: int = 8,
    bottom_inset: int = 12,
    left_inset: int = 8,
    right_inset: int = 22,
) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = (int(v) for v in chat_rect)
    sx1 = x1 + left_inset
    sy1 = y1 + top_inset
    sx2 = x2 - right_inset
    sy2 = y2 - bottom_inset

    if sx2 <= sx1:
        mid_x = (x1 + x2) // 2
        sx1, sx2 = mid_x, mid_x + 1
    if sy2 <= sy1:
        mid_y = (y1 + y2) // 2
        sy1, sy2 = mid_y, mid_y + 1
    return (sx1, sy1, sx2, sy2)


def mask_center_overlay(
    gray_img: Image.Image,
    box_w_ratio: float = 0.22,
    box_h: int = 72,
    fill: int = 128,
) -> Image.Image:
    gray = (gray_img if gray_img.mode == "L" else gray_img.convert("L")).copy()
    w, h = gray.size
    if w <= 0 or h <= 0 or box_w_ratio <= 0 or box_h <= 0:
        return gray
    x1 = int(round(w * (0.5 - box_w_ratio * 0.5)))
    x2 = int(round(w * (0.5 + box_w_ratio * 0.5)))
    y1 = max(0, h - int(box_h))
    gray.paste(fill, (x1, y1, x2, h))
    return gray


def compute_gutter_anchor(
    chat_rect: tuple[int, int, int, int],
    right_offset: int = 18,
) -> tuple[int, int]:
    x1, y1, x2, y2 = (int(v) for v in chat_rect)
    cx = max(x1 + 1, min(x2 - 2, x2 - right_offset))
    cy = (y1 + y2) // 2
    return (cx, cy)


def estimate_px_per_tick(
    before_safe_img: Image.Image,
    after_safe_img: Image.Image,
    probe_ticks: int,
    direction: str = "down",
) -> Optional[float]:
    gray = before_safe_img if before_safe_img.mode == "L" else before_safe_img.convert("L")
    w, h = gray.size
    if w <= 0 or h < 80:
        return None

    # Use a strip from the middle so a small probe scroll keeps it inside viewport
    strip_h = min(100, max(48, h // 5))
    mid_top = max(0, (h - strip_h) // 2)
    crop = gray.crop((0, mid_top, w, mid_top + strip_h))
    strip = checkpoint.CheckpointStrip(
        y_src=mid_top,
        height=strip_h,
        template=crop,
        edge_energy=checkpoint.edge_energy(crop),
        low_texture=False,
    )
    res = checkpoint.find_checkpoint(after_safe_img, strip, expand_retry_img=gray)
    if not res.found or res.y_found is None:
        return None
    shift_px = abs(res.y_found - strip.y_src)
    if shift_px == 0:
        return None
    return shift_px / max(1, abs(int(probe_ticks)))
