# -*- coding: utf-8 -*-
import base64
import io
import sys
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import multimodal as MM


def make_test_image(lines=None):
    lines = lines or ["OXYGEN OCR 2026", "def add(a, b):", "    return a + b"]
    img = Image.new("RGB", (760, 260), "white")
    draw = ImageDraw.Draw(img)
    font = None
    for candidate in (r"C:/Windows/Fonts/arialbd.ttf", r"C:/Windows/Fonts/arial.ttf",
                      r"C:/Windows/Fonts/msyhbd.ttc", r"C:/Windows/Fonts/msyh.ttc"):
        try:
            font = ImageFont.truetype(candidate, 34)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    y = 24
    for line in lines:
        draw.text((28, y), line, fill=(10, 10, 10), font=font)
        y += 66
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return img, buf.getvalue(), "data:image/png;base64," + b64


class MultimodalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.img, cls.raw, cls.data_url = make_test_image()

    def test_rejects_bad_data_url(self):
        with self.assertRaises(ValueError):
            MM.save_image_data_url("not-a-data-url", "x.png")
        with self.assertRaises(ValueError):
            MM.save_image_data_url("data:image/svg+xml;base64,PHN2Zz4=", "x.svg")

    def test_upload_stores_image_metadata_and_ocr(self):
        item = MM.save_image_data_url(self.data_url, "测试 截图.png")
        self.assertTrue(item["id"])
        self.assertEqual((item["width"], item["height"]), (760, 260))
        self.assertEqual(item["format"], "PNG")
        self.assertTrue(item["url"].startswith("/api/uploads/"))
        self.assertEqual(item["name"], "测试 截图.png")
        self.assertTrue(item["size_bytes"] > 100)
        self.assertIn("summary", item)
        fp = MM.upload_path(item["url"].split("/api/uploads/")[-1])
        self.assertIsNotNone(fp)
        self.assertEqual(fp.read_bytes(), self.raw)
        meta = MM.get_attachment(item["id"])
        self.assertIsNotNone(meta)
        self.assertEqual(meta["id"], item["id"])
        # OCR runs locally; when the engine is available, it must read the text.
        if not item.get("ocr_error"):
            up = (item.get("ocr_text") or "").upper()
            self.assertTrue(any(k in up for k in ("OXYGEN", "OCR", "2026")), item.get("ocr_text"))
            self.assertGreaterEqual(item.get("ocr_lines", 0), 1)

    def test_multimodal_context_and_lookup(self):
        item = MM.save_image_data_url(self.data_url, "code.png")
        found = MM.attachments_by_ids([item["id"], item["id"], "missing"])
        self.assertEqual(len(found), 1)
        ctx = MM.multimodal_context(found)
        self.assertIn("图片1", ctx)
        self.assertIn("code.png", ctx)
        self.assertIn("760×260", ctx)
        if item.get("ocr_text"):
            self.assertIn("识别到的文字", ctx)
        self.assertLessEqual(len(ctx), 4200)
        self.assertEqual(MM.attachments_by_ids("bad"), [])
        self.assertEqual(MM.multimodal_context([]), "")

    def test_clean_attachments_drops_unsafe(self):
        item = MM.save_image_data_url(self.data_url, "a.png")
        dirty = dict(item, extra="drop", url="javascript:alert(1)")
        cleaned = MM.clean_attachments([dirty, "bad", {"id": "x"}])
        self.assertEqual(len(cleaned), 0)
        cleaned2 = MM.clean_attachments([item])
        self.assertEqual(len(cleaned2), 1)
        self.assertNotIn("extra", cleaned2[0])
        self.assertTrue(cleaned2[0]["url"].startswith("/api/uploads/"))

    def test_upload_path_blocks_traversal(self):
        self.assertIsNone(MM.upload_path("../src/webapp.py"))
        self.assertIsNone(MM.upload_path("..\\src\\webapp.py"))
        self.assertIsNone(MM.upload_path("meta.json"))
        self.assertIsNone(MM.upload_path(""))

    def test_sanitize_history_keeps_attachments(self):
        from webapp import sanitize_history
        item = MM.save_image_data_url(self.data_url, "hist.png")
        msgs = [
            {"role": "user", "content": "看看这张图", "attachments": [item]},
            {"role": "assistant", "content": "图片里是代码。"},
        ]
        clean = sanitize_history(msgs)
        self.assertEqual(len(clean), 2)
        self.assertEqual(clean[0]["attachments"][0]["id"], item["id"])
        self.assertEqual(clean[0]["content"], "看看这张图")


if __name__ == "__main__":
    unittest.main()
