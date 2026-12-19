import io
import os
from pathlib import Path
import tempfile

import img2pdf
from PIL import Image

from . import config


def _resolve_paper_mm(
    paper_size: str = config.DEFAULT_PAPER_SIZE,
    orientation: str = config.DEFAULT_ORIENTATION,
) -> tuple[float, float] | None:
    if paper_size not in config.PAPER_SIZES_MM:
        raise ValueError(f"Unknown paper size: {paper_size!r}")
    dims = config.PAPER_SIZES_MM[paper_size]
    if dims is None:
        return None
    if orientation not in ("landscape", "portrait"):
        raise ValueError(f"Unknown orientation: {orientation!r} (expected 'landscape' or 'portrait').")
    w_mm, h_mm = dims
    if orientation == "landscape" and w_mm < h_mm:
        w_mm, h_mm = h_mm, w_mm
    elif orientation == "portrait" and w_mm > h_mm:
        w_mm, h_mm = h_mm, w_mm
    return (float(w_mm), float(h_mm))


def get_printable_aspect_ratio(
    paper_size: str = config.DEFAULT_PAPER_SIZE,
    orientation: str = config.DEFAULT_ORIENTATION,
    margin_mm: float = config.DEFAULT_MARGIN_MM,
) -> float | None:
    dims = _resolve_paper_mm(paper_size, orientation)
    if dims is None:
        return None
    w_mm, h_mm = dims
    m = max(0.0, float(margin_mm))
    inner_w = w_mm - 2.0 * m
    inner_h = h_mm - 2.0 * m
    if inner_w <= 0 or inner_h <= 0:
        raise ValueError(f"Margin {margin_mm} mm is too large for {paper_size} {orientation}.")
    return inner_w / inner_h


def get_paper_layout_fun(
    paper_size: str = config.DEFAULT_PAPER_SIZE,
    orientation: str = config.DEFAULT_ORIENTATION,
    margin_mm: float = config.DEFAULT_MARGIN_MM,
):
    dims = _resolve_paper_mm(paper_size, orientation)
    if dims is None:
        return None
    w_mm, h_mm = dims
    kwargs: dict = {}
    m = float(margin_mm)
    if m > 0:
        m_pt = img2pdf.mm_to_pt(m)
        kwargs["border"] = (m_pt, m_pt)
    return img2pdf.get_layout_fun(
        (img2pdf.mm_to_pt(w_mm), img2pdf.mm_to_pt(h_mm)),
        **kwargs,
    )


def _write_atomic(dest_path: Path, pdf_bytes: bytes) -> None:
    tmp_path = dest_path.with_name(f".{dest_path.name}.tmp")
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(pdf_bytes)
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


def _png_to_rgb_bytes(png_path: Path) -> bytes:
    with Image.open(png_path) as img:
        rgb = img.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="PNG")
        return buf.getvalue()


def _has_alpha(png_path: Path) -> bool:
    with Image.open(png_path) as img:
        return img.mode in ("RGBA", "LA", "PA") or (
            img.mode == "P" and "transparency" in img.info
        )


def ensure_no_pdf_collision(
    target_dir: str | os.PathLike[str],
    base_name: str,
    merged_path: str | os.PathLike[str] | None = None,
) -> None:
    target = Path(target_dir)
    if target.exists():
        prefix = f"{base_name}_"
        for entry in target.iterdir():
            if (
                entry.is_file()
                and entry.name.startswith(prefix)
                and entry.name.lower().endswith(".pdf")
            ):
                raise FileExistsError(
                    f"PDF collision detected: '{entry.name}' already exists in '{target}'."
                )
    if merged_path is not None:
        mp = Path(merged_path)
        if mp.exists():
            raise FileExistsError(
                f"Merged PDF collision detected: '{mp}' already exists."
            )


def build_sequential_pdfs(
    frame_files: list[str | os.PathLike[str]],
    pages_dir: str | os.PathLike[str],
    base_name: str,
    paper_size: str = config.DEFAULT_PAPER_SIZE,
    orientation: str = config.DEFAULT_ORIENTATION,
    margin_mm: float = config.DEFAULT_MARGIN_MM,
    fit_a4: bool | None = None,
) -> list[str]:
    out_dir = Path(pages_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ensure_no_pdf_collision(out_dir, base_name)

    kwargs: dict = {}
    layout_fun = None if fit_a4 is False else get_paper_layout_fun(paper_size, orientation, margin_mm)
    if layout_fun is not None:
        kwargs["layout_fun"] = layout_fun

    page_pdfs: list[str] = []
    for idx, frame in enumerate(frame_files, start=1):
        png_path = Path(frame)
        dest_path = out_dir / f"{base_name}_{idx:03d}.pdf"
        try:
            pdf_bytes = img2pdf.convert(str(png_path), **kwargs)
        except img2pdf.AlphaChannelError:
            pdf_bytes = img2pdf.convert(_png_to_rgb_bytes(png_path), **kwargs)
        _write_atomic(dest_path, pdf_bytes)
        page_pdfs.append(str(dest_path))

    return page_pdfs


def build_merged_pdf(
    frame_files: list[str | os.PathLike[str]],
    merged_path: str | os.PathLike[str],
    reverse_chronological: bool = True,
    fit_a4: bool | None = None,
    paper_size: str = config.DEFAULT_PAPER_SIZE,
    orientation: str = config.DEFAULT_ORIENTATION,
    margin_mm: float = config.DEFAULT_MARGIN_MM,
) -> str:
    dest_path = Path(merged_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        raise FileExistsError(f"Merged PDF collision detected: '{dest_path}' already exists.")

    ordered = [Path(f) for f in (reversed(frame_files) if reverse_chronological else frame_files)]
    kwargs: dict = {}
    layout_fun = None if fit_a4 is False else get_paper_layout_fun(paper_size, orientation, margin_mm)
    if layout_fun is not None:
        kwargs["layout_fun"] = layout_fun

    try:
        pdf_bytes = img2pdf.convert([str(p) for p in ordered], **kwargs)
    except img2pdf.AlphaChannelError:
        with tempfile.TemporaryDirectory(prefix="pnp_rgb_") as tmp_dir:
            sanitized_paths: list[str] = []
            for idx, src_path in enumerate(ordered, start=1):
                if _has_alpha(src_path):
                    tmp_png = Path(tmp_dir) / f"frame_{idx:05d}.png"
                    with Image.open(src_path) as img:
                        img.convert("RGB").save(tmp_png, format="PNG")
                    sanitized_paths.append(str(tmp_png))
                else:
                    sanitized_paths.append(str(src_path))
            pdf_bytes = img2pdf.convert(sanitized_paths, **kwargs)

    _write_atomic(dest_path, pdf_bytes)
    return str(dest_path)


def export_pdfs(
    frame_files: list[str | os.PathLike[str]],
    session_dir: str | os.PathLike[str],
    base_name: str,
    flat: bool = False,
    make_merged: bool = True,
    reverse_chronological: bool = True,
    fit_a4: bool | None = None,
    paper_size: str = config.DEFAULT_PAPER_SIZE,
    orientation: str = config.DEFAULT_ORIENTATION,
    margin_mm: float = config.DEFAULT_MARGIN_MM,
) -> dict:
    sess = Path(session_dir)
    pages_dir = sess if flat else (sess / "pages")
    merged_path = (sess / f"{base_name}_MERGED.pdf") if make_merged else None

    ensure_no_pdf_collision(pages_dir, base_name, merged_path=merged_path)
    page_pdfs = build_sequential_pdfs(
        frame_files,
        pages_dir,
        base_name,
        paper_size=paper_size,
        orientation=orientation,
        margin_mm=margin_mm,
        fit_a4=fit_a4,
    )
    merged_out: str | None = None
    if make_merged and merged_path is not None:
        merged_out = build_merged_pdf(
            frame_files,
            merged_path,
            reverse_chronological=reverse_chronological,
            fit_a4=fit_a4,
            paper_size=paper_size,
            orientation=orientation,
            margin_mm=margin_mm,
        )

    return {
        "pages_dir": str(pages_dir),
        "page_pdfs": page_pdfs,
        "merged_pdf": merged_out,
        "page_count": len(page_pdfs),
    }
