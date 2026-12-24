"""Deterministic regression tests for Oxygen office parsing and export."""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
sys.path.insert(0, str(BASE / "cache" / "vendor"))

import office_tools as OT


class ParseSpecTests(unittest.TestCase):
    def test_html_missing_colon_and_opening_quote(self):
        raw = (
            '说明文字\n{"type":"html","filename":"报名页","title":"活动",'
            '"html"<!DOCTYPE html>\n<html><body><h1>活动报名</h1></body></html>"}'
        )
        spec = OT.parse_spec(raw, allowed_type="html")
        self.assertEqual(spec["type"], "html")
        self.assertIn("活动报名", spec["html"])

    def test_html_missing_closing_quote(self):
        raw = (
            '{"type":"html","filename":"报名页","title":"活动",'
            '"html"<!DOCTYPE html>\n<html><body><h1>活动</h1></body></html>\n}'
        )
        spec = OT.parse_spec(raw)
        self.assertEqual(spec["type"], "html")

    def test_html_missing_closing_quote_and_root_brace(self):
        raw = (
            '{"type":"html","filename":"报名页","title":"活动",'
            '"html"<!DOCTYPE html>\n<html><body><h1>活动</h1></body></html>'
        )
        spec = OT.parse_spec(raw)
        self.assertEqual(spec["type"], "html")

    def test_duplicate_files_keys_are_merged(self):
        raw = (
            '{"type":"zip","filename":"资料包","files":[{"name":"a.md","md":"A"}],'
            '"files":[{"name":"b.html","html":"<h1>B</h1>"}]}'
        )
        spec = OT.parse_spec(raw)
        self.assertEqual([f["name"] for f in spec["files"]], ["a.md", "b.html"])

    def test_broken_zip_envelope_salvages_complete_files(self):
        raw = (
            '{"type":"zip","filename":"资料包","files":[{"name":"a.md","md":"A"}],'
            ' "files": [\n{"name":"b.html","html":"<h1>B</h1>"}\n]}'
        )
        spec = OT.parse_spec(raw)
        self.assertEqual([f["name"] for f in spec["files"]], ["a.md", "b.html"])

    def test_nested_json_in_prose_does_not_hijack_root(self):
        raw = '代码片段 {"foo": 1}，最终结果：\n{"type":"md","filename":"说明","title":"说明","content":"# 标题"}'
        spec = OT.parse_spec(raw)
        self.assertEqual(spec["type"], "md")
        self.assertEqual(spec["content"], "# 标题")

    def test_only_nested_spec_less_object_is_rejected(self):
        raw = '{"name":"a.md","md":"A"}'
        with self.assertRaises(ValueError):
            OT.parse_spec(raw)

    def test_allowed_type_mismatch_is_rejected(self):
        raw = '{"type":"md","filename":"说明","title":"说明","content":"# 标题"}'
        with self.assertRaises(ValueError):
            OT.parse_spec(raw, allowed_type="html")


class ExportTests(unittest.TestCase):
    def test_md_html_zip_export_and_sanitization(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            md = OT.parse_spec('{"type":"md","filename":"接口说明","title":"接口说明","content":"# 接口说明\\n\\n## 登录"}')
            meta_md = OT.export_spec(md, outdir=out)
            self.assertEqual(meta_md["type"], "md")
            self.assertIn("# 接口说明", (out / meta_md["name"]).read_text(encoding="utf8"))

            html = OT.parse_spec(json.dumps(dict(
                type="html", filename="活动页", title="<script>x</script>活动页",
                html='<h1 onclick="startGame()">活动报名</h1>'
                     '<script>function startGame(){ return true; }</script>'
                     '<iframe src="https://example.com"></iframe>'
                     '<meta http-equiv="refresh" content="0;url=https://example.com">'
                     '<p>周六下午</p>',
            ), ensure_ascii=False))
            meta_html = OT.export_spec(html, outdir=out)
            page = (out / meta_html["name"]).read_text(encoding="utf8")
            self.assertIn("活动报名", page)
            # Generated games/pages need their JavaScript and inline handlers intact.
            self.assertIn("<script", page.lower())
            self.assertIn("startgame", page.lower())
            self.assertIn("onclick=", page.lower())
            # Frames and auto-refresh are still stripped; title HTML is escaped.
            self.assertNotIn("<iframe", page.lower())
            self.assertNotIn('http-equiv="refresh"', page.lower())
            self.assertNotIn("<script>x</script>", page.lower())
            self.assertIn("&lt;script&gt;", page.lower())

            pkg = OT.parse_spec(json.dumps(dict(
                type="zip", filename="资料包",
                files=[
                    dict(name="说明.md", md="# 说明\n内容"),
                    dict(name="../页面.html", html="<h2>页面</h2>"),
                ],
            ), ensure_ascii=False))
            meta_zip = OT.export_spec(pkg, outdir=out)
            with zipfile.ZipFile(out / meta_zip["name"]) as zf:
                names = zf.namelist()
                self.assertEqual(names, ["说明.md", "页面.html"])
                self.assertIn("# 说明", zf.read("说明.md").decode("utf8"))
                self.assertIn("页面", zf.read("页面.html").decode("utf8"))

    def test_docx_pptx_xlsx_still_export(self):
        specs = [
            dict(type="docx", filename="方案", title="方案",
                 sections=[dict(heading="背景", paragraphs=["内容"], bullets=["要点"])]),
            dict(type="pptx", filename="汇报", title="汇报",
                 slides=[dict(title=f"第{i}页", bullets=["要点一", "要点二"]) for i in range(1, 3)]),
            dict(type="xlsx", filename="台账", title="台账",
                 sheets=[dict(name="明细", headers=["项目", "金额"], rows=[["差旅", 1200], ["餐饮", 300]])]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            for raw in specs:
                meta = OT.export_spec(OT.normalize_spec(raw), outdir=out)
                self.assertTrue((out / meta["name"]).is_file())
                self.assertGreater(meta["size"], 1000)


if __name__ == "__main__":
    unittest.main()
