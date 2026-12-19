import tempfile
import threading
import time
import unittest

from PIL import Image, ImageDraw

from src import capture_loop, gui


def _make_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (200, 150), (idx * 30 % 255, 40, 80))
    draw = ImageDraw.Draw(img)
    draw.rectangle((10, (idx * 25) % 100, 180, (idx * 25) % 100 + 30), fill=(255, 255, 255))
    return img


class TestPhase4(unittest.TestCase):
    def test_stop_event_aborts_cleanly(self) -> None:
        stop_ev = threading.Event()
        events: list[dict] = []

        def on_prog(p: dict) -> None:
            events.append(p)
            if p["captured_count"] >= 2:
                stop_ev.set()

        state = {"i": 0}

        def fake_cap(_r):
            state["i"] += 1
            return _make_img(state["i"])

        with tempfile.TemporaryDirectory() as tmp:
            res = capture_loop.run_capture(
                base_name="stopcase",
                out_dir=tmp,
                mode="fixed",
                settle_sec=0.0,
                target_hwnd=1,
                window_title="Messenger",
                capture_fn=fake_cap,
                scroll_fn=lambda _h, _x, _y, _t: True,
                abort_fn=lambda: False,
                flush_abort_fn=lambda: None,
                foreground_fn=lambda: (1, "Messenger"),
                window_rect_fn=lambda _h: (0, 0, 200, 150),
                is_minimized_fn=lambda _h: False,
                cursor_pos_fn=lambda: (100, 75),
                monitor_bounds_fn=lambda: (0, 0, 1920, 1080),
                sleep_fn=lambda _s: None,
                stop_event=stop_ev,
                on_progress=on_prog,
            )

        self.assertEqual(res["reason"], "ABORTED_BY_USER")
        self.assertEqual(res["captured_count"], 2)
        self.assertTrue(any(e["status"] == "running" and e["captured_count"] == 1 for e in events))
        self.assertEqual(events[-1]["status"], "done")

    def test_pause_event_blocks_scroll_until_resumed(self) -> None:
        pause_ev = threading.Event()
        stop_ev = threading.Event()
        pause_ev.set()
        scroll_count = {"n": 0}
        state = {"i": 0}

        def fake_cap(_r):
            state["i"] += 1
            return _make_img(state["i"])

        def fake_scroll(_h, _x, _y, _t):
            scroll_count["n"] += 1
            stop_ev.set()
            return True

        result_holder: dict = {}

        def runner() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                result_holder["res"] = capture_loop.run_capture(
                    base_name="pausecase",
                    out_dir=tmp,
                    mode="fixed",
                    settle_sec=0.0,
                    target_hwnd=1,
                    window_title="Messenger",
                    capture_fn=fake_cap,
                    scroll_fn=fake_scroll,
                    abort_fn=lambda: False,
                    flush_abort_fn=lambda: None,
                    foreground_fn=lambda: (1, "Messenger"),
                    window_rect_fn=lambda _h: (0, 0, 200, 150),
                    is_minimized_fn=lambda _h: False,
                    cursor_pos_fn=lambda: (100, 75),
                    monitor_bounds_fn=lambda: (0, 0, 1920, 1080),
                    sleep_fn=lambda _s: time.sleep(0.02),
                    stop_event=stop_ev,
                    pause_event=pause_ev,
                )

        t = threading.Thread(target=runner)
        t.start()
        time.sleep(0.12)
        # While paused, Frame 1 is captured but zero scrolls may fire
        self.assertEqual(scroll_count["n"], 0)
        pause_ev.clear()
        t.join(timeout=3.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(scroll_count["n"], 1)
        self.assertEqual(result_holder["res"]["reason"], "ABORTED_BY_USER")

    def test_validate_gui_inputs(self) -> None:
        ok = gui.validate_gui_inputs("case_01", r"C:\PNP_Captures", "4", "6", "2000")
        self.assertEqual(ok["base_name"], "case_01")
        self.assertEqual(ok["delay"], 4)
        self.assertEqual(ok["ticks"], 6)
        self.assertEqual(ok["max_frames"], 2000)

        for bad in (
            ("", r"C:\PNP_Captures", "4", "6", "2000"),
            ("CON", r"C:\PNP_Captures", "4", "6", "2000"),
            ("case_01", "", "4", "6", "2000"),
            ("case_01", r"C:\PNP_Captures", "-1", "6", "2000"),
            ("case_01", r"C:\PNP_Captures", "4", "0", "2000"),
            ("case_01", r"C:\PNP_Captures", "4", "6", "0"),
        ):
            with self.assertRaises(ValueError):
                gui.validate_gui_inputs(*bad)


if __name__ == "__main__":
    unittest.main()
