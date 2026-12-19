import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw

from src import capture_loop, custody, gui, pdf_builder


def _make_canvas(width: int = 500, height: int = 2400) -> Image.Image:
    canvas = Image.new("RGB", (width, height), (242, 244, 247))
    draw = ImageDraw.Draw(canvas)
    y = 20
    idx = 0
    while y < height - 60:
        bh = 44 + (idx * 13) % 34
        is_right = (idx % 2 == 0)
        x1 = width - 290 - (idx * 19) % 40 if is_right else 24
        x2 = width - 28 if is_right else 260 + (idx * 23) % 70
        fill = (0, 132, 255) if is_right else (228, 230, 235)
        draw.rounded_rectangle((x1, y, x2, y + bh), radius=12, fill=fill)
        for ln in range(1, 3):
            ly = y + ln * (bh // 3)
            lx2 = x2 - 14 - ((idx * 17 + ln * 31) % max(20, (x2 - x1) // 2))
            draw.rectangle((x1 + 12, ly, lx2, ly + 4), fill=(255, 255, 255) if is_right else (60, 65, 75))
        y += bh + 18 + (idx % 3) * 8
        idx += 1
    return canvas


def _render_window(canvas: Image.Image, scroll_y: int, max_scroll: int) -> Image.Image:
    scroll_y = max(0, min(max_scroll, int(scroll_y)))
    frame = Image.new("RGB", (800, 700), (30, 32, 36))
    draw = ImageDraw.Draw(frame)
    draw.rectangle((0, 0, 800, 48), fill=(48, 50, 56))
    draw.rectangle((0, 48, 180, 700), fill=(38, 40, 46))
    draw.rectangle((180, 48, 800, 90), fill=(55, 58, 64))
    draw.rectangle((180, 620, 800, 700), fill=(50, 52, 58))
    chat_slice = canvas.crop((0, scroll_y, 500, scroll_y + 530))
    frame.paste(chat_slice, (180, 90))
    return frame


def _run_sim(canvas, max_scroll: int, px_per_tick_fn, tmp: str, max_frames: int = 10):
    state = {"y": 0}
    scroll_log: list[int] = []

    def fake_scroll(_h, _x, _y, ticks):
        scroll_log.append(ticks)
        delta = px_per_tick_fn(ticks, len(scroll_log))
        state["y"] = max(0, min(max_scroll, state["y"] + delta))
        return True

    res = capture_loop.run_capture(
        base_name="sim",
        out_dir=tmp,
        mode="smart",
        direction="down",
        settle_sec=0.0,
        retry_backoffs=(0.0, 0.0),
        max_frames=max_frames,
        target_hwnd=1,
        window_title="Messenger",
        capture_fn=lambda _r: _render_window(canvas, state["y"], max_scroll),
        scroll_fn=fake_scroll,
        abort_fn=lambda: False,
        flush_abort_fn=lambda: None,
        foreground_fn=lambda: (1, "Messenger"),
        window_rect_fn=lambda _h: (0, 0, 800, 700),
        is_minimized_fn=lambda _h: False,
        cursor_pos_fn=lambda: (400, 350),
        monitor_bounds_fn=lambda: (0, 0, 1920, 1080),
        sleep_fn=lambda _s: None,
    )
    return res, scroll_log


class TestPhase6C(unittest.TestCase):
    def test_undershoot_correction_locks_in_band(self) -> None:
        canvas = _make_canvas()
        with tempfile.TemporaryDirectory() as tmp:
            # First real scroll moves slowly (undershoots), subsequent scrolls normal
            res, _ = _run_sim(canvas, 900, lambda ticks, _n: -ticks * 45, tmp, max_frames=3)
        self.assertEqual(res["mode"], "smart")
        self.assertGreaterEqual(res["captured_count"], 2)
        f2 = res["frame_meta"][1]
        self.assertEqual(f2["tracking_mode"], "checkpoint_locked")
        self.assertGreaterEqual(f2["scroll_corrections"], 1)
        self.assertIsNotNone(f2["overlap_pct"])
        self.assertLessEqual(f2["overlap_pct"], 25.0)

    def test_overshoot_auto_backtrack_recovers(self) -> None:
        canvas = _make_canvas()
        def spiky(ticks, n):
            # Probe (n=1): normal 70 px/tick; first big forward scroll (n=2): huge overshoot
            if n == 2 and ticks < 0:
                return -ticks * 220
            return -ticks * 70

        with tempfile.TemporaryDirectory() as tmp:
            res, scroll_log = _run_sim(canvas, 1400, spiky, tmp, max_frames=2)
        self.assertTrue(any(t > 0 for t in scroll_log), f"Expected backtrack scroll, got {scroll_log}")
        f2 = res["frame_meta"][1]
        self.assertEqual(f2["tracking_mode"], "checkpoint_locked")
        self.assertGreaterEqual(f2["backtracks"], 1)

    def test_lazy_load_stall_partial_tail_frame(self) -> None:
        canvas = _make_canvas()
        with tempfile.TemporaryDirectory() as tmp:
            # Only 120px scrollable total -> after probe/step hits bottom with >=25px shift
            res, _ = _run_sim(canvas, 120, lambda ticks, _n: -ticks * 40, tmp, max_frames=5)
        self.assertEqual(res["reason"], "BOTTOM_REACHED")
        modes = [m["tracking_mode"] for m in res["frame_meta"]]
        self.assertIn("partial_tail", modes)

    def test_single_page_no_scroll(self) -> None:
        canvas = _make_canvas()
        with tempfile.TemporaryDirectory() as tmp:
            res, _ = _run_sim(canvas, 0, lambda _t, _n: 0, tmp, max_frames=5)
        self.assertEqual(res["reason"], "SINGLE_PAGE_OR_NO_SCROLL")
        self.assertEqual(res["captured_count"], 1)

    def test_unlimited_mode_runs_to_bottom(self) -> None:
        canvas = _make_canvas(500, 1600)
        with tempfile.TemporaryDirectory() as tmp:
            res, _ = _run_sim(canvas, 900, lambda ticks, _n: -ticks * 70, tmp, max_frames=0)
        self.assertEqual(res["reason"], "BOTTOM_REACHED")
        self.assertGreaterEqual(res["captured_count"], 2)
        ok = gui.validate_gui_inputs("u_case", r"C:\PNP_Captures", "4", "8", "0", unlimited=True)
        self.assertEqual(ok["max_frames"], 0)

    def test_manifest_continuity_and_verify(self) -> None:
        canvas = _make_canvas()
        with tempfile.TemporaryDirectory() as tmp:
            res, _ = _run_sim(canvas, 900, lambda ticks, _n: -ticks * 70, tmp, max_frames=2)
            pdf_sum = pdf_builder.export_pdfs(res["frame_files"], res["session_dir"], res["base_name"])
            m_sum = custody.write_manifest(
                res["session_dir"],
                res["base_name"],
                res,
                pdf_summary=pdf_sum,
                pdf_settings={"paper_size": "A4", "orientation": "portrait", "margin_mm": 8.0},
            )
            data = json.loads(Path(m_sum["manifest_json"]).read_text(encoding="utf-8"))
            self.assertIn("continuity", data)
            self.assertEqual(data["continuity"]["mode"], "smart")
            self.assertEqual(data["continuity"]["checkpoint_locked_count"], 1)
            self.assertEqual(data["pdf_settings"]["paper_size"], "A4")
            txt = Path(m_sum["manifest_txt"]).read_text(encoding="utf-8")
            self.assertIn("Continuity     : 1/1 checkpoint-locked", txt)
            self.assertTrue(custody.verify_manifest(m_sum["manifest_json"])["ok"])


if __name__ == "__main__":
    unittest.main()
