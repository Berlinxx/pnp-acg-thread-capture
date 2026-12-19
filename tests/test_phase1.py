from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageDraw

from src import capture_loop, config, dedup, main, win_env


def _make_img(color: tuple[int, int, int], box: tuple[int, int, int, int] | None = None) -> Image.Image:
    img = Image.new("RGB", (400, 300), color)
    if box is not None:
        draw = ImageDraw.Draw(img)
        draw.rectangle(box, fill=(255, 255, 255))
    return img


class TestSanitizeBaseName(unittest.TestCase):
    def test_strips_illegal_and_control_chars(self) -> None:
        self.assertEqual(win_env.sanitize_base_name('case<>:"/\\|?*\x01_01'), "case_01")

    def test_trims_whitespace_and_trailing_dots(self) -> None:
        self.assertEqual(win_env.sanitize_base_name("  thread_alpha...  "), "thread_alpha")

    def test_rejects_reserved_names(self) -> None:
        for bad in ("CON", "con", "nul.txt", "COM1", "lpt9.png"):
            with self.assertRaises(ValueError):
                win_env.sanitize_base_name(bad)

    def test_rejects_empty(self) -> None:
        for bad in ("", "   ", "...", '<>:"/\\|?*'):
            with self.assertRaises(ValueError):
                win_env.sanitize_base_name(bad)

    def test_caps_at_64_chars(self) -> None:
        result = win_env.sanitize_base_name("a" * 80)
        self.assertEqual(len(result), 64)


class TestOutputChecks(unittest.TestCase):
    def test_check_output_dir_writable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = win_env.check_output_dir(tmp)
            self.assertTrue(res["writable"])
            self.assertIsNone(res["error"])
            self.assertGreater(res["free_bytes"], 0)
            self.assertFalse(any(p.name.startswith(".pnp_probe_") for p in Path(tmp).iterdir()))

    def test_check_output_dir_cloud_warns_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cloud_dir = Path(tmp) / "OneDrive" / "case"
            res = win_env.check_output_dir(cloud_dir)
            self.assertTrue(res["writable"])
            self.assertTrue(res["is_cloud"])
            self.assertEqual(res["cloud_marker"], "onedrive")
            self.assertTrue(res["warnings"])

    def test_ensure_no_collision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "caseA_001.png"
            existing.write_bytes(b"png")
            with self.assertRaises(FileExistsError):
                win_env.ensure_no_collision(tmp, "caseA")
            # Different base name should not collide
            win_env.ensure_no_collision(tmp, "caseB")


class TestDedup(unittest.TestCase):
    def test_identical_and_distinct(self) -> None:
        a = dedup.make_thumb(_make_img((20, 20, 20)))
        b = dedup.make_thumb(_make_img((20, 20, 20)))
        c = dedup.make_thumb(_make_img((20, 20, 20), (40, 40, 360, 260)))

        self.assertAlmostEqual(dedup.mean_diff_ratio(a, b), 0.0, places=6)
        self.assertTrue(dedup.is_duplicate(a, b))
        self.assertGreater(dedup.mean_diff_ratio(a, c), config.DIFF_THRESHOLD)
        self.assertFalse(dedup.is_duplicate(a, c))


class TestCaptureLoop(unittest.TestCase):
    def test_frame1_before_scroll_and_top_reached(self) -> None:
        events: list[str] = []
        frames = [
            _make_img((10, 10, 10)),
            _make_img((10, 10, 10), (20, 20, 380, 120)),
            _make_img((10, 10, 10), (20, 120, 380, 260)),
        ]
        state = {"cap_idx": 0}

        def fake_capture(_rect):
            events.append("capture")
            idx = min(state["cap_idx"], len(frames) - 1)
            state["cap_idx"] += 1
            return frames[idx]

        def fake_scroll(_hwnd, _x, _y, ticks):
            events.append(f"scroll:{ticks}")
            return True

        with tempfile.TemporaryDirectory() as tmp:
            res = capture_loop.run_capture(
                base_name="thread1",
                out_dir=tmp,
                flat=False,
                mode="fixed",
                direction="up",
                retry_backoffs=(0.0, 0.0),
                settle_sec=0.0,
                max_identical_before_stop=2,
                target_hwnd=101,
                window_title="Messenger",
                capture_fn=fake_capture,
                scroll_fn=fake_scroll,
                abort_fn=lambda: False,
                flush_abort_fn=lambda: None,
                foreground_fn=lambda: (101, "Messenger"),
                window_rect_fn=lambda _h: (0, 0, 400, 300),
                is_minimized_fn=lambda _h: False,
                cursor_pos_fn=lambda: (200, 150),
                monitor_bounds_fn=lambda: (0, 0, 1920, 1080),
                sleep_fn=lambda _s: None,
            )

            self.assertEqual(events[0], "capture")
            self.assertEqual(events[1], f"scroll:{config.DEFAULT_SCROLL_TICKS}")
            self.assertEqual(res["reason"], "TOP_REACHED")
            self.assertEqual(res["direction"], "up")
            self.assertEqual(res["captured_count"], 3)
            self.assertEqual(res["skipped_duplicates"], 2)
            names = [Path(p).name for p in res["frame_files"]]
            self.assertEqual(names, ["thread1_001.png", "thread1_002.png", "thread1_003.png"])
            for p in res["frame_files"]:
                self.assertTrue(Path(p).is_file())

    def test_direction_down_default_and_nudge(self) -> None:
        scroll_ticks_seen: list[int] = []
        static_img = _make_img((15, 15, 15))
        with tempfile.TemporaryDirectory() as tmp:
            res = capture_loop.run_capture(
                base_name="downcase",
                out_dir=tmp,
                mode="fixed",
                retry_backoffs=(0.0, 0.0),
                settle_sec=0.0,
                max_identical_before_stop=1,
                target_hwnd=101,
                window_title="Messenger",
                capture_fn=lambda _r: static_img,
                scroll_fn=lambda _h, _x, _y, t: (scroll_ticks_seen.append(t) or True),
                abort_fn=lambda: False,
                flush_abort_fn=lambda: None,
                foreground_fn=lambda: (101, "Messenger"),
                window_rect_fn=lambda _h: (0, 0, 400, 300),
                is_minimized_fn=lambda _h: False,
                cursor_pos_fn=lambda: (200, 150),
                monitor_bounds_fn=lambda: (0, 0, 1920, 1080),
                sleep_fn=lambda _s: None,
            )
        self.assertEqual(res["direction"], "down")
        self.assertEqual(res["reason"], "BOTTOM_REACHED")
        self.assertEqual(scroll_ticks_seen, [-config.DEFAULT_SCROLL_TICKS, 1, -2])

    def test_scroll_at_discrete_notches(self) -> None:
        deltas: list[int] = []
        with (
            mock.patch.object(win_env, "get_foreground_window", return_value=(42, "Edge")),
            mock.patch.object(win_env, "is_window_minimized", return_value=False),
            mock.patch.object(win_env, "get_window_rect", return_value=(0, 0, 800, 600)),
            mock.patch.object(win_env._user32, "SetCursorPos"),
            mock.patch.object(win_env._user32, "mouse_event", side_effect=lambda _f, _dx, _dy, d, _e: deltas.append(d)),
            mock.patch.object(win_env.time, "sleep"),
        ):
            self.assertTrue(win_env.scroll_at(42, 100, 100, -4, notch_delay=0.01))
            self.assertEqual(deltas, [(-120) & 0xFFFFFFFF] * 4)
            deltas.clear()
            self.assertTrue(win_env.scroll_at(42, 100, 100, 3, notch_delay=0.01))
            self.assertEqual(deltas, [120] * 3)

    def test_cli_direction_controls_reverse_chronological(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_frame = str(Path(tmp) / "c_001.png")
            _make_img((10, 10, 10)).save(fake_frame)
            fake_cap = {
                "session_dir": tmp,
                "raw_dir": tmp,
                "base_name": "c",
                "direction": "down",
                "window_title": "M",
                "rect": [0, 0, 10, 10],
                "scroll_anchor": [5, 5],
                "captured_count": 1,
                "skipped_duplicates": 0,
                "reason": "BOTTOM_REACHED",
                "frame_files": [fake_frame],
            }
            for direction, expected_rev in (("down", False), ("up", True)):
                with (
                    mock.patch.object(main.win_env, "enable_dpi_awareness"),
                    mock.patch.object(main, "run_capture", return_value=fake_cap),
                    mock.patch.object(main.pdf_builder, "export_pdfs", return_value={"pages_dir": tmp, "page_pdfs": [], "merged_pdf": None, "page_count": 0}) as exp_mock,
                    mock.patch("builtins.print"),
                ):
                    rc = main.main(["--name", "c", "--out", tmp, "--delay", "0", "--direction", direction, "--no-manifest"])
                    self.assertEqual(rc, 0)
                    self.assertEqual(exp_mock.call_args.kwargs["reverse_chronological"], expected_rev)

    def test_esc_abort_and_flat_mode(self) -> None:
        calls = {"abort": 0}

        def fake_abort():
            calls["abort"] += 1
            return calls["abort"] >= 1

        with tempfile.TemporaryDirectory() as tmp:
            res = capture_loop.run_capture(
                base_name="flatcase",
                out_dir=tmp,
                flat=True,
                mode="fixed",
                settle_sec=0.0,
                target_hwnd=202,
                window_title="Messenger",
                capture_fn=lambda _r: _make_img((30, 30, 30)),
                scroll_fn=lambda _h, _x, _y, _t: True,
                abort_fn=fake_abort,
                flush_abort_fn=lambda: None,
                foreground_fn=lambda: (202, "Messenger"),
                window_rect_fn=lambda _h: (0, 0, 400, 300),
                is_minimized_fn=lambda _h: False,
                cursor_pos_fn=lambda: (9999, 9999),
                monitor_bounds_fn=lambda: (0, 0, 1920, 1080),
                sleep_fn=lambda _s: None,
            )

            self.assertEqual(res["reason"], "ABORTED_BY_USER")
            self.assertEqual(res["captured_count"], 1)
            self.assertEqual(Path(res["raw_dir"]), Path(tmp).resolve())
            self.assertEqual(res["scroll_anchor"], [200, 150])
            self.assertTrue((Path(tmp) / "flatcase_001.png").is_file())


if __name__ == "__main__":
    unittest.main()
