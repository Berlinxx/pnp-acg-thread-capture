from dataclasses import dataclass
from typing import Optional

from PIL import Image, ImageChops, ImageFilter, ImageStat


@dataclass
class CheckpointStrip:
    y_src: int
    height: int
    template: Image.Image
    edge_energy: float
    low_texture: bool
    mask_center: bool = False
    edge_template: Optional[Image.Image] = None

    def __post_init__(self) -> None:
        if self.edge_template is None and self.template is not None:
            self.edge_template = to_edge_map(self.template)


@dataclass
class MatchResult:
    found: bool
    y_found: Optional[int]
    error: float
    confidence: float
    second_best_error: float
    margin: float
    strip_height: int


def to_edge_map(gray_img: Image.Image) -> Image.Image:
    gray = gray_img if gray_img.mode == "L" else gray_img.convert("L")
    edges = gray.filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 64 else v * 4)
    return edges.filter(ImageFilter.GaussianBlur(radius=2.0))


def edge_energy(gray_img: Image.Image) -> float:
    return ImageStat.Stat(to_edge_map(gray_img)).mean[0] / 255.0


def _mask_strip_center(gray_crop: Image.Image, box_w_ratio: float = 0.22, fill: int = 128) -> Image.Image:
    out = gray_crop.copy()
    w, h = out.size
    x1 = int(round(w * (0.5 - box_w_ratio * 0.5)))
    x2 = int(round(w * (0.5 + box_w_ratio * 0.5)))
    out.paste(fill, (x1, 0, x2, h))
    return out


def pick_checkpoint(
    safe_img: Image.Image,
    direction: str = "down",
    min_energy: float = 0.04,
    search_fraction: float = 0.22,
    min_h: int = 60,
    max_h: int = 92,
) -> CheckpointStrip:
    gray = safe_img if safe_img.mode == "L" else safe_img.convert("L")
    w, h = gray.size
    if w <= 0 or h <= 0:
        raise ValueError("safe_img must have non-zero dimensions.")

    strip_h = min(h, max(min_h, min(max_h, int(h * 0.12))))
    step = max(8, strip_h // 6)
    search_span = max(strip_h, int(h * search_fraction))

    if direction == "down":
        start_y = h - strip_h
        min_y = max(0, h - search_span)
        candidates = list(range(start_y, min_y - 1, -step))
        if candidates and candidates[-1] != min_y:
            candidates.append(min_y)
        fallback_y = start_y
    elif direction == "up":
        max_y = max(0, min(h - strip_h, search_span - strip_h))
        candidates = list(range(0, max_y + 1, step))
        if candidates and candidates[-1] != max_y:
            candidates.append(max_y)
        fallback_y = 0
    else:
        raise ValueError(f"Invalid direction: {direction!r}")

    overlay_top = max(0, h - 72)
    for y in candidates:
        crop = gray.crop((0, y, w, y + strip_h))
        overlaps_jump_btn = direction == "down" and (y + strip_h) > overlay_top
        energy_img = _mask_strip_center(crop) if overlaps_jump_btn else crop
        energy = edge_energy(energy_img)
        if energy >= min_energy:
            return CheckpointStrip(
                y_src=y,
                height=strip_h,
                template=crop,
                edge_energy=energy,
                low_texture=False,
                mask_center=overlaps_jump_btn,
            )

    fallback = gray.crop((0, fallback_y, w, fallback_y + strip_h))
    overlaps_jump_btn = direction == "down" and (fallback_y + strip_h) > overlay_top
    energy_img = _mask_strip_center(fallback) if overlaps_jump_btn else fallback
    return CheckpointStrip(
        y_src=fallback_y,
        height=strip_h,
        template=fallback,
        edge_energy=edge_energy(energy_img),
        low_texture=True,
        mask_center=overlaps_jump_btn,
    )


def _mean_abs_diff(
    a: Image.Image,
    b: Image.Image,
    mask_center: bool = False,
    box_w_ratio: float = 0.22,
    norm_denom: float = 1.0,
) -> float:
    denom_scale = max(0.01, norm_denom)
    if not mask_center:
        return (ImageStat.Stat(ImageChops.difference(a, b)).mean[0] / 255.0) / denom_scale
    w, h = a.size
    x1 = int(round(w * (0.5 - box_w_ratio * 0.5)))
    x2 = int(round(w * (0.5 + box_w_ratio * 0.5)))
    left_w = max(0, x1)
    right_w = max(0, w - x2)
    area = left_w + right_w
    if area <= 0:
        return (ImageStat.Stat(ImageChops.difference(a, b)).mean[0] / 255.0) / denom_scale
    diff = ImageChops.difference(a, b)
    total = 0.0
    if left_w > 0:
        total += ImageStat.Stat(diff.crop((0, 0, x1, h))).mean[0] * left_w
    if right_w > 0:
        total += ImageStat.Stat(diff.crop((x2, 0, w, h))).mean[0] * right_w
    return ((total / area) / 255.0) / denom_scale


def find_checkpoint(
    safe_img: Image.Image,
    checkpoint: CheckpointStrip,
    max_error: float = 0.55,
    min_margin: float = 0.15,
    coarse_width: int = 160,
    fine_width: int = 320,
    expand_retry_img: Optional[Image.Image] = None,
) -> MatchResult:
    gray = safe_img if safe_img.mode == "L" else safe_img.convert("L")
    edge_img = to_edge_map(gray)
    edge_tmpl = checkpoint.edge_template if checkpoint.edge_template is not None else to_edge_map(checkpoint.template)
    src_w, src_h = edge_img.size
    tmpl_w, tmpl_h = edge_tmpl.size

    if tmpl_h > src_h or src_w <= 0 or tmpl_w <= 0:
        return MatchResult(
            found=False,
            y_found=None,
            error=1.0,
            confidence=0.0,
            second_best_error=1.0,
            margin=0.0,
            strip_height=checkpoint.height,
        )

    # Stage 1: coarse vertical scan on gradient-invariant normalized edge maps
    c_w = max(16, min(coarse_width, src_w))
    c_scale = c_w / src_w
    c_h = max(1, round(src_h * c_scale))
    c_th = max(1, min(c_h, round(tmpl_h * c_scale)))

    c_img = edge_img.resize((c_w, c_h), Image.Resampling.BILINEAR)
    c_tmpl = edge_tmpl.resize((c_w, c_th), Image.Resampling.BILINEAR)
    c_norm = max(0.01, ImageStat.Stat(c_tmpl).mean[0] / 255.0)

    coarse_step = 2
    coarse_scores: list[tuple[float, int]] = []
    max_cy = c_h - c_th
    mc = checkpoint.mask_center
    for cy in range(0, max_cy + 1, coarse_step):
        err = _mean_abs_diff(c_img.crop((0, cy, c_w, cy + c_th)), c_tmpl, mask_center=mc, norm_denom=c_norm)
        coarse_scores.append((err, cy))
    if max_cy % coarse_step != 0:
        err = _mean_abs_diff(c_img.crop((0, max_cy, c_w, max_cy + c_th)), c_tmpl, mask_center=mc, norm_denom=c_norm)
        coarse_scores.append((err, max_cy))

    coarse_scores.sort(key=lambda t: t[0])

    # Keep top well-separated coarse peaks for fine-scale refinement
    top_peaks: list[int] = []
    for _err, cy in coarse_scores:
        if all(abs(cy - p) >= max(4, c_th // 2) for p in top_peaks):
            top_peaks.append(cy)
            if len(top_peaks) >= 4:
                break

    # Stage 2: fine vertical scan around top coarse peaks
    f_w = max(c_w, min(fine_width, src_w))
    f_scale = f_w / src_w
    f_h = max(1, round(src_h * f_scale))
    f_th = max(1, min(f_h, round(tmpl_h * f_scale)))

    f_img = edge_img.resize((f_w, f_h), Image.Resampling.BILINEAR)
    f_tmpl = edge_tmpl.resize((f_w, f_th), Image.Resampling.BILINEAR)
    f_norm = max(0.01, ImageStat.Stat(f_tmpl).mean[0] / 255.0)

    best_err = 10.0
    best_fy = 0
    peak_results: list[tuple[float, int]] = []
    for c_peak in top_peaks:
        center_fy = round(c_peak * (f_h / c_h))
        lo_fy = max(0, center_fy - 12)
        hi_fy = min(f_h - f_th, center_fy + 12)
        local_best_err = 10.0
        local_best_fy = center_fy
        for fy in range(lo_fy, hi_fy + 1):
            err = _mean_abs_diff(f_img.crop((0, fy, f_w, fy + f_th)), f_tmpl, mask_center=mc, norm_denom=f_norm)
            if err < local_best_err:
                local_best_err = err
                local_best_fy = fy
        peak_results.append((local_best_err, local_best_fy))
        if local_best_err < best_err:
            best_err = local_best_err
            best_fy = local_best_fy

    # Compute second-best error strictly at fine scale (excluding +/- f_th of best_fy)
    second_err = 10.0
    for err, fy in peak_results:
        if abs(fy - best_fy) >= f_th and err < second_err:
            second_err = err
    if second_err >= 10.0:
        for err, cy in coarse_scores:
            fy_est = round(cy * (f_h / c_h))
            if abs(fy_est - best_fy) >= f_th:
                s_lo = max(0, fy_est - 6)
                s_hi = min(f_h - f_th, fy_est + 6)
                for fy in range(s_lo, s_hi + 1):
                    if abs(fy - best_fy) >= f_th:
                        e = _mean_abs_diff(f_img.crop((0, fy, f_w, fy + f_th)), f_tmpl, mask_center=mc, norm_denom=f_norm)
                        if e < second_err:
                            second_err = e
                break

    margin = second_err - best_err
    found = (best_err <= max_error) and (margin >= min_margin)
    y_found = max(0, min(src_h - tmpl_h, round(best_fy / f_scale)))
    confidence = max(0.0, min(1.0, 1.0 - (best_err * f_norm)))

    res = MatchResult(
        found=found,
        y_found=y_found,
        error=best_err,
        confidence=confidence,
        second_best_error=second_err,
        margin=margin,
        strip_height=checkpoint.height,
    )

    if not found and expand_retry_img is not None:
        exp_gray = expand_retry_img if expand_retry_img.mode == "L" else expand_retry_img.convert("L")
        ew, eh = exp_gray.size
        new_h = min(int(checkpoint.height * 1.6), eh // 2)
        if new_h > checkpoint.height:
            # Anchor at same trailing edge
            bottom_edge = checkpoint.y_src + checkpoint.height
            if checkpoint.y_src > (eh - bottom_edge):
                new_y = max(0, bottom_edge - new_h)
            else:
                new_y = min(eh - new_h, checkpoint.y_src)
            exp_crop = exp_gray.crop((0, new_y, ew, new_y + new_h))
            exp_strip = CheckpointStrip(
                y_src=new_y,
                height=new_h,
                template=exp_crop,
                edge_energy=edge_energy(_mask_strip_center(exp_crop) if mc else exp_crop),
                low_texture=checkpoint.low_texture,
                mask_center=mc,
            )
            exp_res = find_checkpoint(
                gray,
                exp_strip,
                max_error=max_error,
                min_margin=min_margin,
                coarse_width=coarse_width,
                fine_width=fine_width,
                expand_retry_img=None,
            )
            if exp_res.y_found is not None:
                # Map expanded-strip match coordinate back to original checkpoint.y_src reference
                mapped_y = exp_res.y_found + (checkpoint.y_src - new_y)
                exp_res.y_found = max(0, min(src_h - tmpl_h, mapped_y))
            return exp_res

    return res
