from pathlib import Path
import re
import tempfile
import unittest

from PIL import Image

from src import pdf_builder


def _save_png(path: Path, color: tuple[int, ...], size: tuple[int, int] = (200, 150), mode: str = "RGB") -> Path:
    img = Image.new(mode, size, color)
    img.save(path, format="PNG")
    return path


def _pdf_page_count(pdf_path: Path) -> int:
    data = pdf_path.read_bytes()
    return len(re.findall(rb"/Type\s*/Page\b(?!s)", data))


class TestPdfBuilder(unittest.TestCase):
    def test_sequential_pdfs_and_header(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            raw = t / "raw"
            raw.mkdir()
            frames = [
                _save_png(raw / "case_001.png", (255, 0, 0)),
                _save_png(raw / "case_002.png", (0, 255, 0)),
                _save_png(raw / "case_003.png", (0, 0, 255)),
            ]
            pages = t / "pages"
            out = pdf_builder.build_sequential_pdfs(frames, pages, "case")
            self.assertEqual([Path(p).name for p in out], ["case_001.pdf", "case_002.pdf", "case_003.pdf"])
            for p in out:
                fp = Path(p)
                self.assertTrue(fp.read_bytes().startswith(b"%PDF-"))
                self.assertGreater(fp.stat().st_size, 100)

    def test_merged_pdf_reverse_vs_forward(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            # Distinct dimensions make page order observable in raw PDF MediaBox/XObject Width/Height
            frames = [
                _save_png(t / "f_001.png", (10, 10, 10), size=(111, 200)),
                _save_png(t / "f_002.png", (20, 20, 20), size=(222, 200)),
                _save_png(t / "f_003.png", (30, 30, 30), size=(333, 200)),
            ]
            rev_pdf = Path(pdf_builder.build_merged_pdf(frames, t / "rev.pdf", reverse_chronological=True))
            fwd_pdf = Path(pdf_builder.build_merged_pdf(frames, t / "fwd.pdf", reverse_chronological=False))

            self.assertEqual(_pdf_page_count(rev_pdf), 3)
            self.assertEqual(_pdf_page_count(fwd_pdf), 3)

            rev_widths = [int(m) for m in re.findall(rb"/Width\s+(\d+)", rev_pdf.read_bytes())]
            fwd_widths = [int(m) for m in re.findall(rb"/Width\s+(\d+)", fwd_pdf.read_bytes())]
            self.assertEqual(rev_widths, [333, 222, 111])
            self.assertEqual(fwd_widths, [111, 222, 333])

    def test_alpha_channel_fallback_preserves_raw(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rgba_path = _save_png(t / "alpha_001.png", (120, 80, 40, 180), mode="RGBA")
            before_bytes = rgba_path.read_bytes()

            res = pdf_builder.export_pdfs([rgba_path], t / "sess", "alpha", flat=False, make_merged=True)
            self.assertEqual(res["page_count"], 1)
            self.assertTrue(Path(res["page_pdfs"][0]).read_bytes().startswith(b"%PDF-"))
            self.assertTrue(Path(res["merged_pdf"]).read_bytes().startswith(b"%PDF-"))
            self.assertEqual(rgba_path.read_bytes(), before_bytes)

    def test_flat_vs_non_flat_placement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            f = _save_png(t / "src_001.png", (50, 50, 50))

            sess_nested = t / "nested"
            r_nested = pdf_builder.export_pdfs([f], sess_nested, "n", flat=False, make_merged=True)
            self.assertEqual(Path(r_nested["pages_dir"]), sess_nested / "pages")
            self.assertTrue((sess_nested / "pages" / "n_001.pdf").is_file())
            self.assertTrue((sess_nested / "n_MERGED.pdf").is_file())

            sess_flat = t / "flat"
            r_flat = pdf_builder.export_pdfs([f], sess_flat, "fl", flat=True, make_merged=True)
            self.assertEqual(Path(r_flat["pages_dir"]), sess_flat)
            self.assertTrue((sess_flat / "fl_001.pdf").is_file())
            self.assertTrue((sess_flat / "fl_MERGED.pdf").is_file())

    def test_collision_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "case_001.pdf").write_bytes(b"%PDF-1.4")
            with self.assertRaises(FileExistsError):
                pdf_builder.ensure_no_pdf_collision(t, "case")

    def test_100_frames_streaming(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            raw = t / "raw"
            raw.mkdir()
            frames = [_save_png(raw / f"b_{i:03d}.png", (i % 255, 100, 50), size=(64, 48)) for i in range(1, 101)]
            res = pdf_builder.export_pdfs(frames, t / "sess", "b", flat=False, make_merged=True)
            self.assertEqual(res["page_count"], 100)
            self.assertEqual(len(res["page_pdfs"]), 100)
            merged = Path(res["merged_pdf"])
            self.assertTrue(merged.is_file())
            self.assertEqual(_pdf_page_count(merged), 100)

    def test_paper_sizes_and_orientations_applied_to_seq_and_merged(self) -> None:
        self.assertIsNone(pdf_builder.get_paper_layout_fun("Original", "landscape"))
        cases = (
            ("A4", "landscape", 841.89, 595.28),
            ("Letter", "portrait", 612.0, 792.0),
            ("Folio (PH Long)", "landscape", 936.0, 612.0),
        )
        mbox_re = re.compile(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            f = _save_png(t / "src_001.png", (70, 80, 90), size=(300, 200))
            for idx, (paper, orient, exp_w, exp_h) in enumerate(cases):
                res = pdf_builder.export_pdfs(
                    [f],
                    t / f"sess_{idx}",
                    f"p{idx}",
                    paper_size=paper,
                    orientation=orient,
                )
                for pdf_file in (Path(res["page_pdfs"][0]), Path(res["merged_pdf"])):
                    m = mbox_re.search(pdf_file.read_bytes())
                    self.assertIsNotNone(m, f"No MediaBox in {pdf_file}")
                    w, h = float(m.group(1)), float(m.group(2))
                    self.assertAlmostEqual(w, exp_w, delta=2.0)
                    self.assertAlmostEqual(h, exp_h, delta=2.0)


if __name__ == "__main__":
    unittest.main()
