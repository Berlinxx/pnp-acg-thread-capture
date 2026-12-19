import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from src import custody, pdf_builder, verify_manifest


def _make_session(base_dir: Path, base_name: str = "case01", flat: bool = False):
    sess = base_dir / ("flat" if flat else "sess")
    raw = sess if flat else (sess / "raw")
    raw.mkdir(parents=True, exist_ok=True)
    frames = []
    for i in range(1, 3):
        p = raw / f"{base_name}_{i:03d}.png"
        Image.new("RGB", (120, 90), (i * 80, 40, 20)).save(p, format="PNG")
        frames.append(str(p))

    cap_summary = {
        "window_title": "Messenger",
        "rect": [0, 0, 120, 90],
        "scroll_anchor": [60, 45],
        "captured_count": len(frames),
        "skipped_duplicates": 1,
        "reason": "TOP_REACHED",
        "frame_files": frames,
    }
    pdf_summary = pdf_builder.export_pdfs(frames, sess, base_name, flat=flat, make_merged=True)
    m_summary = custody.write_manifest(
        sess,
        base_name,
        cap_summary,
        pdf_summary=pdf_summary,
        started_at_pht="2026-12-19T14:00:00+08:00",
        ended_at_pht="2026-12-19T14:01:00+08:00",
        flat=flat,
    )
    return sess, m_summary, frames, pdf_summary


class TestCustody(unittest.TestCase):
    def test_sha256_multichunk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = os.urandom(65536 * 3 + 137)
            fp = Path(tmp) / "blob.bin"
            fp.write_bytes(data)
            self.assertEqual(custody.sha256_file(fp), hashlib.sha256(data).hexdigest())

    def test_write_manifest_and_verify_after_move(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sess, m_summary, _, _ = _make_session(root, "case01", flat=False)
            mj = Path(m_summary["manifest_json"])
            mt = Path(m_summary["manifest_txt"])
            self.assertEqual(mj.name, "manifest.json")
            self.assertEqual(mt.name, "manifest.txt")

            data = json.loads(mj.read_text(encoding="utf-8"))
            self.assertTrue(data["started_at_pht"].endswith("+08:00"))
            self.assertTrue(data["ended_at_pht"].endswith("+08:00"))
            self.assertEqual(data["file_count"], 5)  # 2 png + 2 page pdf + 1 merged pdf
            self.assertTrue(all("\\" not in f["rel_path"] for f in data["files"]))
            self.assertIn("PNP-ACG THREAD CAPTURE", mt.read_text(encoding="utf-8"))

            moved = root / "usb_archive_copy"
            shutil.move(str(sess), str(moved))
            res = custody.verify_manifest(moved / "manifest.json")
            self.assertTrue(res["ok"])
            self.assertEqual(res["checked"], 5)
            self.assertEqual(verify_manifest.main([str(moved)]), 0)

    def test_tampered_byte_detected_and_cli_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess, m_summary, frames, _ = _make_session(Path(tmp), "case02", flat=False)
            target = Path(frames[0])
            buf = bytearray(target.read_bytes())
            buf[-1] ^= 0xFF
            target.write_bytes(buf)

            res = custody.verify_manifest(m_summary["manifest_json"])
            self.assertFalse(res["ok"])
            self.assertEqual(res["mismatched"], ["raw/case02_001.png"])
            self.assertEqual(verify_manifest.main([str(m_summary["manifest_json"])]), 1)

    def test_missing_file_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, m_summary, _, pdf_summary = _make_session(Path(tmp), "case03", flat=False)
            Path(pdf_summary["merged_pdf"]).unlink()

            res = custody.verify_manifest(m_summary["manifest_json"])
            self.assertFalse(res["ok"])
            self.assertEqual(res["missing"], ["case03_MERGED.pdf"])

    def test_path_traversal_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            evil = Path(tmp) / "manifest.json"
            evil.write_text(
                json.dumps(
                    {
                        "files": [
                            {"rel_path": "../evil.txt", "kind": "raw_png", "size_bytes": 1, "sha256": "0" * 64}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            res = custody.verify_manifest(evil)
            self.assertFalse(res["ok"])
            self.assertEqual(res["invalid_paths"], ["../evil.txt"])
            self.assertEqual(verify_manifest.main([str(evil)]), 1)

    def test_flat_manifest_naming(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess, m_summary, _, _ = _make_session(Path(tmp), "flatcase", flat=True)
            self.assertEqual(Path(m_summary["manifest_json"]), sess / "flatcase_manifest.json")
            self.assertEqual(Path(m_summary["manifest_txt"]), sess / "flatcase_manifest.txt")
            self.assertTrue(custody.verify_manifest(m_summary["manifest_json"])["ok"])
            self.assertEqual(verify_manifest.main([str(sess)]), 0)


if __name__ == "__main__":
    unittest.main()
