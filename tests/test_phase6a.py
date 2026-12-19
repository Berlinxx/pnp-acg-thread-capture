from pathlib import Path
import re
import tempfile
import unittest

from PIL import Image

from src import config, pdf_builder, win_env


class TestPhase6A(unittest.TestCase):
    def test_compute_fitted_rect_realistic_setups(self) -> None:
        ar = pdf_builder.get_printable_aspect_ratio("A4", "portrait", margin_mm=8.0)
        self.assertIsNotNone(ar)
        setups = (
            # (name, work_area, dpi)
            ("1366x768_96", (0, 0, 1366, 728), 96),
            ("1920x1080_96", (0, 0, 1920, 1040), 96),
            ("1920x1080_125pct", (0, 0, 1920, 1040), 120),
            ("2560x1440_100pct", (0, 0, 2560, 1400), 96),
            ("3840x2160_4k_150pct", (0, 0, 3840, 2100), 144),
            ("secondary_monitor", (1920, 0, 3840, 1040), 96),
        )
        for name, work_area, dpi in setups:
            l, t, r, b = win_env.compute_fitted_rect(work_area, dpi, ar)
            wl, wt, wr, wb = work_area
            w, h = r - l, b - t
            scale = dpi / 96.0
            with self.subTest(name=name):
                self.assertEqual(l, wl)
                self.assertEqual(t, wt)
                self.assertLessEqual(r, wr)
                self.assertLessEqual(b, wb)
                self.assertGreaterEqual(w, int(round(config.MIN_FIT_LOGICAL_WIDTH * scale)) - 1)
                self.assertLessEqual(w, int(round(config.MAX_FIT_LOGICAL_WIDTH * scale)) + 1)
                self.assertGreater(h, 0)

        # Explicitly verify 1440p (100%) caps at 720px and 4K (150%) caps at 1080px
        l_qhd, _, r_qhd, _ = win_env.compute_fitted_rect((0, 0, 2560, 1400), 96, ar)
        self.assertLessEqual(r_qhd - l_qhd, 720)
        l, t, r, b = win_env.compute_fitted_rect((0, 0, 3840, 2100), 144, ar)
        self.assertLessEqual(r - l, int(round(720 * 1.5)) + 1)
        # Secondary monitor docked to x=1920
        l2, t2, _, _ = win_env.compute_fitted_rect((1920, 0, 3840, 1040), 96, ar)
        self.assertEqual((l2, t2), (1920, 0))

    def test_printable_aspect_ratio_a4_portrait_8mm(self) -> None:
        self.assertIsNone(pdf_builder.get_printable_aspect_ratio("Original", "portrait", 8.0))
        ar = pdf_builder.get_printable_aspect_ratio("A4", "portrait", margin_mm=8.0)
        self.assertAlmostEqual(ar, 194.0 / 281.0, places=6)

    def test_default_portrait_a4_mediabox_with_margin(self) -> None:
        mbox_re = re.compile(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            png = t / "p_001.png"
            Image.new("RGB", (500, 720), (40, 80, 120)).save(png, format="PNG")
            res = pdf_builder.export_pdfs([png], t / "sess", "p", margin_mm=8.0)
            for pdf_file in (Path(res["page_pdfs"][0]), Path(res["merged_pdf"])):
                m = mbox_re.search(pdf_file.read_bytes())
                self.assertIsNotNone(m)
                w, h = float(m.group(1)), float(m.group(2))
                self.assertAlmostEqual(w, 595.28, delta=2.0)
                self.assertAlmostEqual(h, 841.89, delta=2.0)


if __name__ == "__main__":
    unittest.main()
