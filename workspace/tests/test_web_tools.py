"""Unit tests for web search, CDN resolution and code validation helpers."""
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))

import web_tools as WT


class WebToolsTests(unittest.TestCase):
    def test_detect_libraries(self):
        self.assertEqual(WT.detect_libraries("做一个基于layui (cdn)的登录页"), ["layui"])
        self.assertEqual(WT.detect_libraries("用 Bootstrap 5 和 ECharts"), ["bootstrap", "echarts"])
        self.assertEqual(WT.detect_libraries("写一个纯 HTML 贪吃蛇"), [])

    def test_public_url_guard_blocks_local_and_private(self):
        for url in ("http://localhost:8765/", "http://127.0.0.1/", "http://10.0.0.1/",
                    "http://192.168.1.1/", "file:///C:/Windows/win.ini"):
            with self.assertRaises(ValueError):
                WT._validate_public_url(url)

    def test_public_url_guard_allows_public_ip(self):
        fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        with mock.patch.object(WT.socket, "getaddrinfo", return_value=fake):
            parsed = WT._validate_public_url("https://example.com/path")
        self.assertEqual(parsed.hostname, "example.com")

    def test_decode_ddg_link(self):
        raw = ("//duckduckgo.com/l/?uddg=https%3A%2F%2Flayui.dev%2Fdocs%2F"
               "&rut=abc")
        self.assertEqual(WT._decode_ddg_link(raw), "https://layui.dev/docs/")

    def test_cdn_context_and_injection(self):
        info = dict(name="layui", package="layui", version="2.13.9",
                    css=["https://cdn.jsdelivr.net/npm/layui@2.13.9/dist/css/layui.css"],
                    js=["https://cdn.jsdelivr.net/npm/layui@2.13.9/dist/layui.js"],
                    urls=["https://cdn.jsdelivr.net/npm/layui@2.13.9/dist/css/layui.css",
                          "https://cdn.jsdelivr.net/npm/layui@2.13.9/dist/layui.js"])
        ctx = WT.cdn_context([info])
        self.assertIn("2.13.9", ctx)
        self.assertIn("dist/layui.js", ctx)

        html = ("<!DOCTYPE html><html><head></head><body>"
                '<div class="layui-form"></div>'
                "<script>layui.use(function(){});</script></body></html>")
        fixed = WT.ensure_cdn_in_html(html, [info])
        self.assertIn("layui@2.13.9/dist/css/layui.css", fixed)
        self.assertIn("layui@2.13.9/dist/layui.js", fixed)
        self.assertLess(fixed.index("layui@2.13.9/dist/layui.js"), fixed.index("<script>layui.use"))
        # Existing external CDN tag is not duplicated.
        again = WT.ensure_cdn_in_html(fixed, [info])
        self.assertEqual(again, fixed)

        reply = "说明\n```html\n<!DOCTYPE html><html><head></head><body><script>x()</script></body></html>\n```"
        wrapped = WT.ensure_cdn_in_code_reply(reply, [info])
        self.assertIn("cdn.jsdelivr.net/npm/layui", wrapped)

    def test_search_and_read_uses_search_results(self):
        fake_results = [dict(title="Layui", url="https://layui.dev/docs/", snippet="", source="ddg")]
        with mock.patch.object(WT, "search_web", return_value=fake_results), \
                mock.patch.object(WT, "fetch_page", return_value=dict(
                    url="https://layui.dev/docs/", title="Layui", text="Layui 文档正文", error="")):
            out = WT.search_and_read("layui cdn", max_results=3, read_top=1)
        self.assertEqual(out[0]["content"], "Layui 文档正文")
        self.assertTrue(out[0]["snippet"])

    def test_validate_game_html(self):
        ok = WT.validate_game_html(WT.snake_game_html("贪吃蛇"))
        self.assertEqual(ok, [])
        broken = WT.validate_game_html("<html><body><h1>游戏</h1></body></html>")
        self.assertGreaterEqual(len(broken), 5)
        self.assertTrue(any("canvas" in x for x in broken))
        self.assertTrue(any("keydown" in x for x in broken))

    def test_snake_template_is_complete_and_safe(self):
        html = WT.snake_game_html("我的贪吃蛇<script>x</script>")
        self.assertIn("<canvas", html)
        self.assertIn("keydown", html)
        self.assertIn("setInterval", html)
        self.assertIn("游戏结束", html)
        self.assertIn("再来一局", html)
        self.assertIn("food", html)
        self.assertIn("score", html)
        self.assertNotIn("<script>x</script>", html)
        self.assertIn("我的贪吃蛇", html)

    def test_game_detection(self):
        self.assertTrue(WT.looks_like_game("写一个贪吃蛇游戏"))
        self.assertTrue(WT.looks_like_game("帮我做个俄罗斯方块"))
        self.assertFalse(WT.looks_like_game("写一份季度工作总结"))
        self.assertTrue(WT.is_snake_request("贪吃蛇（html）"))
        self.assertFalse(WT.is_snake_request("俄罗斯方块"))

    def test_validate_code_reply(self):
        good_py = WT.validate_code_reply("```python\ndef add(a, b):\n    return a + b\n```")
        self.assertTrue(good_py["ok"])
        self.assertIn("python", good_py["checked"])

        bad_py = WT.validate_code_reply("```python\ndef add(a, b:\n    return a + b\n```")
        self.assertFalse(bad_py["ok"])
        self.assertIn("Python", bad_py["issues"][0])

        if WT.shutil_which("node"):
            good_js = WT.validate_code_reply("```javascript\nfunction add(a, b) { return a + b; }\n```")
            self.assertTrue(good_js["ok"])
            bad_js = WT.validate_code_reply("```javascript\nfunction add(a, b {\n```")
            self.assertFalse(bad_js["ok"])
            self.assertIn("JavaScript", bad_js["issues"][0])

        bad_html = WT.validate_code_reply("```html\n<html><body>hi</body>\n```")
        self.assertFalse(bad_html["ok"])
        self.assertIn("HTML", bad_html["issues"][0])


if __name__ == "__main__":
    unittest.main()
