import time
import unittest

from PIL import Image, ImageDraw

from src import checkpoint, viewport


def _draw_textured_chat_canvas(width: int = 500, height: int = 2000) -> Image.Image:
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
        # Distinct inner line pattern for high edge energy and uniqueness
        for ln in range(1, 3):
            ly = y + ln * (bh // 3)
            lx2 = x2 - 14 - ((idx * 17 + ln * 31) % max(20, (x2 - x1) // 2))
            draw.rectangle((x1 + 12, ly, lx2, ly + 4), fill=(255, 255, 255) if is_right else (60, 65, 75))
        y += bh + 18 + (idx % 3) * 8
        idx += 1
    return canvas


def _compose_messenger_frame(canvas: Image.Image, scroll_y: int) -> Image.Image:
    # Full 900x700 window: static chrome + scrolling chat column (x=220..700, y=90..620)
    frame = Image.new("RGB", (900, 700), (30, 32, 36))
    draw = ImageDraw.Draw(frame)
    draw.rectangle((0, 0, 900, 48), fill=(48, 50, 56))     # address bar
    draw.rectangle((0, 48, 220, 700), fill=(38, 40, 46))  # left sidebar
    draw.rectangle((220, 48, 900, 90), fill=(55, 58, 64)) # chat header
    draw.rectangle((220, 620, 900, 700), fill=(50, 52, 58)) # input box
    chat_slice = canvas.crop((0, scroll_y, 500, scroll_y + 530))
    frame.paste(chat_slice, (220, 90))
    return frame


class TestPhase6B(unittest.TestCase):
    def test_detect_chat_viewport_rejects_static_chrome(self) -> None:
        canvas = _draw_textured_chat_canvas(500, 1600)
        f1 = _compose_messenger_frame(canvas, 0)
        f2 = _compose_messenger_frame(canvas, 220)
        # Add 1px isolated noise spec in static sidebar
        f2.putpixel((50, 300), (255, 255, 255))

        rect = viewport.detect_chat_viewport(f1, f2)
        self.assertIsNotNone(rect)
        x1, y1, x2, y2 = rect
        self.assertGreaterEqual(x1, 218)
        self.assertLessEqual(x2, 722)
        self.assertGreaterEqual(y1, 88)
        self.assertLessEqual(y2, 622)

    def test_safe_rect_and_gutter_anchor(self) -> None:
        chat_rect = (220, 90, 720, 620)
        safe = viewport.compute_safe_rect(chat_rect, top_inset=48, bottom_inset=76, left_inset=8, right_inset=24)
        self.assertEqual(safe, (228, 138, 696, 544))
        default_safe = viewport.compute_safe_rect(chat_rect)
        self.assertEqual(default_safe, (228, 98, 698, 608))
        ax, ay = viewport.compute_gutter_anchor(chat_rect, right_offset=18)
        self.assertTrue(chat_rect[0] < ax < chat_rect[2])
        self.assertTrue(chat_rect[1] < ay < chat_rect[3])
        self.assertEqual(ax, 702)

    def test_exact_shift_recovery(self) -> None:
        canvas = _draw_textured_chat_canvas(600, 2000)
        before = canvas.crop((0, 0, 600, 700))
        cp = checkpoint.pick_checkpoint(before, direction="down")
        self.assertFalse(cp.low_texture)

        for shift in (180, 310, 420):
            after = canvas.crop((0, shift, 600, shift + 700))
            res = checkpoint.find_checkpoint(after, cp, expand_retry_img=before)
            expected_y = cp.y_src - shift
            with self.subTest(shift=shift):
                self.assertTrue(res.found, f"Failed for shift={shift}: {res}")
                self.assertIsNotNone(res.y_found)
                self.assertLessEqual(abs(res.y_found - expected_y), 2)
                self.assertGreaterEqual(res.confidence, 0.96)

    def test_repetitive_bubbles_safety_or_expand_retry(self) -> None:
        canvas = Image.new("RGB", (500, 1200), (242, 244, 247))
        draw = ImageDraw.Draw(canvas)
        for i in range(18):
            y = 20 + i * 60
            draw.rounded_rectangle((320, y, 470, y + 36), radius=10, fill=(0, 132, 255))
            draw.rectangle((345, y + 14, 445, y + 22), fill=(255, 255, 255))
        before = canvas.crop((0, 0, 500, 650))
        after = canvas.crop((0, 120, 500, 770))
        cp = checkpoint.pick_checkpoint(before, direction="down", min_h=72, max_h=80)
        res = checkpoint.find_checkpoint(after, cp, expand_retry_img=before)
        # Either safely rejected as ambiguous OR locked onto the right shift
        if res.found:
            # Periodic identical bubbles spaced 60px apart are mathematically indistinguishable modulo 60px
            self.assertEqual(abs(res.y_found - (cp.y_src - 120)) % 60, 0)
        else:
            self.assertLess(res.margin, 0.15)

    def test_low_texture_solid_frame(self) -> None:
        solid = Image.new("RGB", (400, 500), (0, 0, 0))
        cp = checkpoint.pick_checkpoint(solid, direction="down")
        self.assertTrue(cp.low_texture)

    def test_estimate_px_per_tick(self) -> None:
        canvas = _draw_textured_chat_canvas(500, 1400)
        before = canvas.crop((0, 0, 500, 650))
        after = canvas.crop((0, 160, 500, 810))  # 2 ticks * 80 px/tick
        ppt = viewport.estimate_px_per_tick(before, after, probe_ticks=2, direction="down")
        self.assertIsNotNone(ppt)
        self.assertAlmostEqual(ppt, 80.0, delta=2.0)

    def test_bottom_message_next_to_jump_button_matches(self) -> None:
        canvas = _draw_textured_chat_canvas(500, 1400)
        before = canvas.crop((0, 0, 500, 620))
        # Draw a floating circular jump-to-bottom overlay at bottom-center of `before`
        draw = ImageDraw.Draw(before)
        draw.ellipse((230, 560, 270, 600), fill=(255, 255, 255), outline=(120, 120, 120), width=3)
        cp = checkpoint.pick_checkpoint(before, direction="down")
        self.assertTrue(cp.mask_center)
        self.assertFalse(cp.low_texture)

        # In `after`, real canvas scrolled up by 320px (no jump button over the old position!)
        after = canvas.crop((0, 320, 500, 940))
        res = checkpoint.find_checkpoint(after, cp, expand_retry_img=before)
        expected_y = cp.y_src - 320
        self.assertTrue(res.found, f"Jump button poisoned match: {res}")
        self.assertLessEqual(abs(res.y_found - expected_y), 2)

    def test_blue_to_purple_gradient_shift(self) -> None:
        # Simulate Messenger outgoing bubble shifting from bright blue (#0084FF) to deep purple (#A033FF)
        def _draw_bubble_frame(scroll_y: int, bubble_color: tuple[int, int, int]) -> Image.Image:
            img = Image.new("RGB", (500, 620), (242, 244, 247))
            d = ImageDraw.Draw(img)
            # Distinct white-on-color outgoing bubble
            by = 510 - scroll_y
            d.rounded_rectangle((200, by, 470, by + 68), radius=16, fill=bubble_color)
            d.rectangle((222, by + 16, 445, by + 24), fill=(255, 255, 255))
            d.rectangle((222, by + 32, 390, by + 40), fill=(255, 255, 255))
            d.rectangle((222, by + 48, 420, by + 54), fill=(255, 255, 255))
            # Add unrelated noise bubble in middle
            oy = 200
            d.rounded_rectangle((24, oy, 220, oy + 46), radius=12, fill=(228, 230, 235))
            d.rectangle((40, oy + 18, 170, oy + 26), fill=(60, 65, 75))
            return img

        before = _draw_bubble_frame(0, (0, 132, 255))       # #0084FF bright blue at bottom
        after = _draw_bubble_frame(490, (160, 51, 255))     # #A033FF deep purple at top
        cp = checkpoint.pick_checkpoint(before, direction="down")
        self.assertFalse(cp.low_texture)

        t0 = time.perf_counter()
        res = checkpoint.find_checkpoint(after, cp, expand_retry_img=before)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"BLUE_PURPLE_MATCH_MS={elapsed_ms:.1f} ERR={res.error:.4f} MARGIN={res.margin:.4f}")
        expected_y = cp.y_src - 490
        self.assertTrue(res.found, f"Blue->Purple match failed: {res}")
        self.assertLessEqual(abs(res.y_found - expected_y), 2)

    def test_performance_700x900(self) -> None:
        canvas = _draw_textured_chat_canvas(700, 1600)
        before = canvas.crop((0, 0, 700, 900))
        after = canvas.crop((0, 260, 700, 1160))
        cp = checkpoint.pick_checkpoint(before, direction="down")

        t0 = time.perf_counter()
        res = checkpoint.find_checkpoint(after, cp, expand_retry_img=before)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"MATCHER_700x900_MS={elapsed_ms:.1f}")
        self.assertTrue(res.found)
        self.assertLess(elapsed_ms, 500.0)


if __name__ == "__main__":
    unittest.main()
