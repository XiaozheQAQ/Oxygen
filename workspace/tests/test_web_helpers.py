"""Unit tests for natural-language office routing and artifact recovery."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
sys.path.insert(0, str(BASE / "cache" / "vendor"))

import webapp as W


class FollowupTests(unittest.TestCase):
    def test_followup_phrases_reuse_previous_file(self):
        for text in ("游戏呢)", "游戏呢", "文件呢？", "在哪下载", "刚才那个文件给我",
                     "直接给我文件", "把刚才的代码发我", "导出成文件", "给我文件",
                     "卡片呢", "文件卡片呢"):
            self.assertTrue(W.wants_previous_file(text), text)

    def test_workspace_file_requests(self):
        self.assertTrue(W.wants_workspace_file("在工作区里新建一个网页"))
        self.assertTrue(W.wants_workspace_file("在本地文件夹新建一个页面"))
        self.assertTrue(W.wants_workspace_file("把说明文档保存到工作目录"))
        self.assertTrue(W.wants_workspace_file("在工作区写"))
        self.assertFalse(W.wants_workspace_file("新建一个网页"))
        self.assertFalse(W.wants_workspace_file("工作区是什么意思"))

    def test_move_to_workspace_followup(self):
        self.assertTrue(W.wants_previous_file("放到工作目录里"))
        self.assertTrue(W.wants_previous_file("移到工作区"))
        self.assertTrue(W.wants_previous_file("保存到工作目录"))
        self.assertEqual(W.route_chat_mode("放到工作目录里"), "office")

    def test_new_requests_are_not_treated_as_followups(self):
        for text in ("写一个贪吃蛇游戏", "游戏行业分析报告怎么写", "帮我做一个新的游戏",
                     "写个python脚本，发个http get请求"):
            self.assertFalse(W.wants_previous_file(text), text)

    def test_unified_auto_router(self):
        cases = {
            "写一个简单的贪吃蛇游戏（html）": "office",
            "基于Layui写一个登录页面": "office",
            "帮我做一份季度总结 Word 文档": "office",
            "用 Python 写一个函数，统计单词": "code",
            "Layui 最新版 CDN 怎么引入？": "search",
            "搜索一下最新的前端框架": "search",
            "为什么 BFS 能保证最短路径": "encyclopedia",
            "Python 和 JavaScript 有什么区别": "encyclopedia",
            "游戏呢)": "office",
            "直接给我文件": "office",
            "把刚才的代码发我": "office",
            "在工作区里新建一个网页": "office",
            "卡片呢": "office",
            "文件卡片呢": "office",
        }
        for text, expected in cases.items():
            self.assertEqual(W.route_chat_mode(text), expected, text)

    def test_file_capability_question(self):
        self.assertTrue(W.FILE_CAPABILITY_RE.match("能改文件吗"))
        self.assertTrue(W.FILE_CAPABILITY_RE.match("你能修改本地文件吗？"))
        self.assertFalse(W.FILE_CAPABILITY_RE.match("帮我写一个文件"))

    def test_natural_language_type_hints(self):
        self.assertEqual(W.office_type_hint("写一个简单的贪吃蛇游戏"), "html")
        self.assertEqual(W.office_type_hint("帮我做一个计算器"), "html")
        self.assertEqual(W.office_type_hint("游戏行业分析报告"), "docx")
        self.assertTrue(W.is_file_request("写一个简单的贪吃蛇游戏", "auto"))
        self.assertFalse(W.is_file_request("游戏行业分析报告怎么写", "auto"))

    def test_html_code_block_recovery(self):
        raw = (
            "抱歉，我无法直接提供游戏文件。\n```html\n<!DOCTYPE html>\n"
            "<html><body><h1>贪吃蛇</h1><script>alert(1)</script></body></html>\n```"
        )
        spec = W.spec_from_html_code("写一个简单的贪吃蛇游戏（html）", raw, None)
        self.assertIsNotNone(spec)
        self.assertEqual(spec["type"], "html")
        self.assertEqual(spec["title"], "贪吃蛇游戏")
        self.assertIn("贪吃蛇", spec["html"])
        self.assertIsNone(W.spec_from_html_code("写一份工作总结", raw, None))

    def test_requested_zip_filenames_are_detected(self):
        msg = "请生成一个项目资料包 zip，包含 README.md、接口说明.md 和 index.html。"
        self.assertEqual(W.requested_filenames(msg), ["README.md", "接口说明.md", "index.html"])
        partial = {"type": "zip", "files": [{"name": "README.md", "md": "# A"}]}
        self.assertEqual(W.missing_requested_files(msg, partial), ["接口说明.md", "index.html"])
        self.assertEqual(W.missing_requested_files(msg, {"type": "md", "content": "x"}), [])

    def test_markdown_code_block_recovery(self):
        raw = "```markdown\n# 接口说明\n\n## 参数\n| 名称 | 类型 |\n|---|---|\n| id | string |\n```"
        spec = W.spec_from_markdown_code("请生成一份接口说明 Markdown 文档", raw, None)
        self.assertIsNotNone(spec)
        self.assertEqual(spec["type"], "md")
        self.assertIn("# 接口说明", spec["content"])
        self.assertIsNone(W.spec_from_markdown_code("写一份工作总结 Word 文档", raw, None))

    def test_extract_html_requires_complete_document(self):
        self.assertEqual(W.extract_html_code_block("```html\n<!DOCTYPE html><html>"), "")
        raw = "说明\n```html\n<html><body>ok</body></html>\n```"
        self.assertIn("</html>", W.extract_html_code_block(raw))

    def test_last_artifact_files_skips_missing_and_outside_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "demo.html").write_text("<html>ok</html>", encoding="utf8")
            history = [
                dict(role="assistant", content="old", files=[dict(name="missing.html", type="html")]),
                dict(role="assistant", content="new", files=[
                    dict(name="../demo.html", type="html", title="演示"),
                    dict(name="demo.html", type="html", title="演示", size=1),
                ]),
            ]
            with mock.patch.object(W, "OUTPUT_DIR", root):
                files = W.last_artifact_files(history)
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0]["name"], "demo.html")
            self.assertEqual(files[0]["title"], "演示")
            self.assertEqual(files[0]["url"], "/outputs/demo.html")
            self.assertGreater(files[0]["size"], 1)

    def test_last_artifact_files_searches_work_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_root = Path(tmp) / "out"
            work_root = Path(tmp) / "work"
            out_root.mkdir(); work_root.mkdir()
            (work_root / "index.html").write_text("<html>hi</html>", encoding="utf8")
            history = [dict(role="assistant", content="made", files=[
                dict(name="index.html", type="html", title="我的网页",
                     url="/api/work/download?path=index.html"),
            ])]
            with mock.patch.object(W, "OUTPUT_DIR", out_root):
                files = W.last_artifact_files(history, work_root)
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0]["url"], "/api/work/download?path=index.html")
            self.assertGreater(files[0]["size"], 0)

    def test_code_artifact_from_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = [
                dict(role="user", content="写个python脚本"),
                dict(role="assistant", content="```python\nimport requests\n\ndef ping():\n    return requests.get('https://example.com')\n```"),
            ]
            with mock.patch.object(W, "OUTPUT_DIR", root):
                files = W.code_artifact_from_history(history)
            self.assertEqual(len(files), 1)
            item = files[0]
            self.assertEqual(item["type"], "py")
            self.assertTrue(item["name"].endswith(".py"))
            self.assertTrue(item["url"].startswith("/outputs/"))
            path = root / item["name"]
            self.assertTrue(path.is_file())
            self.assertIn("def ping", path.read_text(encoding="utf8"))
            with mock.patch.object(W, "OUTPUT_DIR", root):
                self.assertEqual(W.code_artifact_from_history([dict(role="assistant", content="没有代码")]), [])


if __name__ == "__main__":
    unittest.main()
