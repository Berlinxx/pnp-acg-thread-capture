from PIL import Image, ImageChops, ImageStat

from .config import DIFF_THRESHOLD


def make_thumb(pil_img: Image.Image, width: int = 320) -> Image.Image:
    gray = pil_img.convert("L")
    w, h = gray.size
    if w <= 0 or h <= 0:
        raise ValueError("Image must have non-zero dimensions.")
    target_h = max(1, round(h * width / w))
    return gray.resize((width, target_h), Image.Resampling.BILINEAR)


def mean_diff_ratio(thumb_a: Image.Image, thumb_b: Image.Image) -> float:
    if thumb_b.size != thumb_a.size:
        thumb_b = thumb_b.resize(thumb_a.size, Image.Resampling.BILINEAR)
    diff = ImageChops.difference(thumb_a, thumb_b)
    return ImageStat.Stat(diff).mean[0] / 255.0


def is_duplicate(
    thumb_a: Image.Image,
    thumb_b: Image.Image,
    threshold: float = DIFF_THRESHOLD,
) -> bool:
    return mean_diff_ratio(thumb_a, thumb_b) < threshold
