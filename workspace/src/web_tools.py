"""Local web search, safe page reading, CDN resolution and code validation.

Used by the Oxygen Web Agent. No third-party dependencies.
"""
import html as html_lib
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
CACHE_DIR = BASE / "cache"
CDN_CACHE = CACHE_DIR / "cdn_cache.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
MAX_PAGE_BYTES = 700 * 1024


def clean_text(value, limit=500):
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _validate_public_url(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("仅支持公开 http/https 地址")
    host = parsed.hostname
    if host.lower() in ("localhost", "localhost.localdomain"):
        raise ValueError("禁止访问本机地址")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"域名解析失败: {host}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or
                ip.is_reserved or ip.is_unspecified):
            raise ValueError("禁止访问内网或本机地址")
    return parsed


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        _validate_public_url(target)
        return super().redirect_request(req, fp, code, msg, headers, target)


def _open_url(url, timeout=8, method="GET"):
    _validate_public_url(url)
    req = urllib.request.Request(url, method=method, headers={
        "User-Agent": UA,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
        "Accept": "text/html,application/xhtml+xml,application/xml,text/plain,*/*;q=0.5",
    })
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    return opener.open(req, timeout=timeout)


class _PageParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "head"}
    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "br"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.title = []
        self.in_title = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "title":
            self.in_title = True
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK and not self.skip:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self.in_title = False
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK and not self.skip:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if not self.skip:
            self.parts.append(data)

    def text(self):
        raw = "".join(self.parts)
        lines = [re.sub(r"\s+", " ", line).strip() for line in raw.splitlines()]
        lines = [line for line in lines if len(line) > 1]
        out, seen = [], set()
        for line in lines:
            if line not in seen:
                seen.add(line)
                out.append(line)
        return "\n".join(out)


def _decode_page(data, content_type=""):
    charset = ""
    m = re.search(r"charset=([\w-]+)", content_type or "", flags=re.I)
    if m:
        charset = m.group(1)
    if not charset:
        m = re.search(rb"charset=[\"']?([\w-]+)", data[:3000], flags=re.I)
        if m:
            charset = m.group(1).decode("ascii", "ignore")
    for enc in (charset, "utf-8", "gb18030"):
        if not enc:
            continue
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", "replace")


def fetch_page(url, timeout=7, max_chars=3200):
    """Fetch a public web page and return cleaned visible text."""
    try:
        with _open_url(url, timeout=timeout) as resp:
            final_url = resp.geturl()
            _validate_public_url(final_url)
            ctype = resp.headers.get("Content-Type", "")
            if ctype and not re.search(r"text/|html|xml|json", ctype, flags=re.I):
                raise ValueError("非文本网页")
            data = resp.read(MAX_PAGE_BYTES + 1)[:MAX_PAGE_BYTES]
            page = _decode_page(data, ctype)
    except Exception as exc:
        return dict(url=url, title="", text="", error=str(exc))
    parser = _PageParser()
    try:
        parser.feed(page)
        parser.close()
    except Exception:
        pass
    title = re.sub(r"\s+", " ", "".join(parser.title)).strip()
    text = parser.text()
    if len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0]
    return dict(url=final_url, title=clean_text(title, 160), text=text, error="")


def _decode_ddg_link(href):
    href = html_lib.unescape(str(href or "").strip())
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("uddg"):
            return urllib.parse.unquote(qs["uddg"][0])
    return href


def _search_ddg(query, max_results=6, timeout=9):
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    with _open_url(url, timeout=timeout) as resp:
        page = resp.read(MAX_PAGE_BYTES).decode("utf-8", "replace")
    out, seen = [], set()
    chunks = page.split('class="links_main links_deep result__body"')[1:]
    for chunk in chunks:
        a = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', chunk, flags=re.S | re.I)
        if not a:
            continue
        link = _decode_ddg_link(a.group(1))
        if not link.startswith(("http://", "https://")) or link in seen:
            continue
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', chunk, flags=re.S | re.I)
        if not sn:
            sn = re.search(r'class="result__snippet"[^>]*>(.*?)</div>', chunk, flags=re.S | re.I)
        title = clean_text(a.group(2), 160)
        snippet = clean_text(sn.group(1) if sn else "", 420)
        if not title:
            continue
        seen.add(link)
        out.append(dict(title=title, url=link, snippet=snippet, source="duckduckgo"))
        if len(out) >= max_results:
            break
    return out


def _search_bing_rss(query, max_results=6, timeout=9):
    url = ("https://www.bing.com/search?format=rss&setlang=zh-CN&cc=cn&q=" +
           urllib.parse.quote(query))
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(MAX_PAGE_BYTES)
    root = ET.fromstring(data)
    out, seen = [], set()
    for item in root.findall(".//item"):
        link = (item.findtext("link") or "").strip()
        if not link.startswith(("http://", "https://")) or link in seen:
            continue
        title = clean_text(item.findtext("title"), 160)
        if not title:
            continue
        seen.add(link)
        out.append(dict(title=title, url=link,
                        snippet=clean_text(item.findtext("description"), 420),
                        source="bing"))
        if len(out) >= max_results:
            break
    return out


def search_web(query, max_results=6, timeout=9):
    query = re.sub(r"\s+", " ", str(query or "")).strip()
    if not query:
        return []
    for fn in (_search_ddg, _search_bing_rss):
        try:
            results = fn(query, max_results=max_results, timeout=timeout)
            if results:
                return results
        except Exception:
            continue
    return []


def search_and_read(query, max_results=5, read_top=2, timeout=9):
    results = search_web(query, max_results=max_results, timeout=timeout)
    if not results or read_top <= 0:
        return results
    targets = results[:read_top]

    def _read(item):
        page = fetch_page(item["url"], timeout=6)
        return page

    with ThreadPoolExecutor(max_workers=min(2, len(targets))) as pool:
        pages = list(pool.map(_read, targets))
    for item, page in zip(targets, pages):
        if page.get("text"):
            item["content"] = page["text"][:2200]
        if not item.get("snippet") and page.get("text"):
            item["snippet"] = page["text"][:420]
    return results


def format_sources(sources, max_chars=3600):
    parts, total = [], 0
    for i, s in enumerate(sources or [], 1):
        block = f"[{i}] {s.get('title', '')}\nURL: {s.get('url', '')}\n摘要: {s.get('snippet', '')}"
        content = (s.get("content") or "").strip()
        if content:
            block += "\n正文摘录: " + content[:1100]
        if total + len(block) > max_chars:
            remaining = max(0, max_chars - total)
            if remaining > 120:
                parts.append(block[:remaining])
            break
        parts.append(block)
        total += len(block)
    return "\n\n".join(parts)


def compact_sources(sources, limit=6):
    out = []
    for s in (sources or [])[:limit]:
        out.append(dict(title=str(s.get("title") or "")[:160],
                        url=str(s.get("url") or "")[:500],
                        snippet=str(s.get("snippet") or "")[:360],
                        source=str(s.get("source") or "web")))
    return out


# ---------- CDN resolution ----------
CDN_SPECS = {
    "layui": dict(pkg="layui", aliases=("layui",), css=("dist/css/layui.css",), js=("dist/layui.js",)),
    "bootstrap": dict(pkg="bootstrap", aliases=("bootstrap",),
                      css=("dist/css/bootstrap.min.css",), js=("dist/js/bootstrap.bundle.min.js",)),
    "vue": dict(pkg="vue", aliases=("vue", "vue3", "vue.js"), js=("dist/vue.global.prod.js",)),
    "echarts": dict(pkg="echarts", aliases=("echarts",), js=("dist/echarts.min.js",)),
    "jquery": dict(pkg="jquery", aliases=("jquery", "jq"), js=("dist/jquery.min.js",)),
    "element-plus": dict(pkg="element-plus", aliases=("element-plus", "elementplus", "element ui", "elementui"),
                         css=("dist/index.css",), js=("dist/index.full.min.js",)),
    "font-awesome": dict(pkg="@fortawesome/fontawesome-free", aliases=("font-awesome", "fontawesome", "font awesome"),
                         css=("css/all.min.css",)),
}
CDN_SPECIAL = {
    "tailwindcss": dict(version="cdn", js=("https://cdn.tailwindcss.com",)),
}


def detect_libraries(message):
    text = str(message or "").lower()
    found = []
    for key, spec in CDN_SPECS.items():
        for alias in spec["aliases"]:
            if alias.isascii():
                pat = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
                ok = re.search(pat, text)
            else:
                ok = alias in text
            if ok:
                found.append(key)
                break
    if re.search(r"tailwind", text):
        found.append("tailwindcss")
    return list(dict.fromkeys(found))


def _cdn_cache_load():
    try:
        data = json.loads(CDN_CACHE.read_text(encoding="utf8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _cdn_cache_save(data):
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        CDN_CACHE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    except Exception:
        pass


def _head_ok(url, timeout=6):
    try:
        with _open_url(url, timeout=timeout, method="HEAD") as resp:
            return 200 <= resp.status < 400
    except Exception:
        return False


def resolve_cdn(library):
    key = str(library or "").lower()
    if key not in CDN_SPECS and key not in CDN_SPECIAL:
        return None
    cache = _cdn_cache_load()
    hit = cache.get(key)
    if hit and time.time() - float(hit.get("checked", 0)) < 86400:
        return hit.get("info")
    if key in CDN_SPECIAL:
        spec = CDN_SPECIAL[key]
        info = dict(name=key, package=key, version=spec["version"],
                    css=[], js=list(spec["js"]), urls=list(spec["js"]))
        cache[key] = dict(checked=time.time(), info=info)
        _cdn_cache_save(cache)
        return info
    spec = CDN_SPECS[key]
    pkg = spec["pkg"]
    version = ""
    try:
        api = "https://data.jsdelivr.com/v1/package/npm/" + urllib.parse.quote(pkg, safe="@/")
        req = urllib.request.Request(api, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read())
        version = (data.get("tags") or {}).get("latest") or ""
    except Exception:
        version = ""
    if not version:
        return None
    base = f"https://cdn.jsdelivr.net/npm/{pkg}@{version}/"
    css = [base + p for p in spec.get("css", ())]
    js = [base + p for p in spec.get("js", ())]
    verified_css = [u for u in css if _head_ok(u)]
    verified_js = [u for u in js if _head_ok(u)]
    if not verified_css and not verified_js:
        return None
    info = dict(name=key, package=pkg, version=version,
                css=verified_css, js=verified_js, urls=verified_css + verified_js)
    cache[key] = dict(checked=time.time(), info=info)
    _cdn_cache_save(cache)
    return info


def cdn_context(infos):
    lines = []
    for info in infos or []:
        if not info:
            continue
        lines.append(f"- {info['name']} {info['version']} (npm: {info['package']})")
        for u in info.get("css", []):
            lines.append(f"  CSS: {u}")
        for u in info.get("js", []):
            lines.append(f"  JS: {u}")
    return "\n".join(lines)


def _has_external_asset(html, pkg):
    pkg = re.escape(pkg)
    pat = rf"<(?:script|link)\b[^>]*(?:src|href)\s*=\s*[\"']https?://[^\"']*{pkg}[^\"']*[\"']"
    return bool(re.search(pat, html, flags=re.I))


def _insert_before(html, pattern, snippet):
    m = re.search(pattern, html, flags=re.I)
    if m:
        return html[:m.start()] + snippet + "\n" + html[m.start():]
    return html + "\n" + snippet


def ensure_cdn_in_html(html, infos):
    if not isinstance(html, str) or not infos:
        return html
    text = html
    for info in infos:
        if not info:
            continue
        pkg = info.get("package") or info.get("name")
        if _has_external_asset(text, pkg):
            continue
        css_tags = "".join(
            f'<link rel="stylesheet" href="{u}">\n' for u in info.get("css", []))
        js_tags = "".join(f'<script src="{u}"></script>\n' for u in info.get("js", []))
        if css_tags:
            if re.search(r"</head\s*>", text, flags=re.I):
                text = _insert_before(text, r"</head\s*>", css_tags.rstrip())
            else:
                text = css_tags + text
        if js_tags:
            if re.search(r"<script\b", text, flags=re.I):
                text = _insert_before(text, r"<script\b", js_tags.rstrip())
            elif re.search(r"</body\s*>", text, flags=re.I):
                text = _insert_before(text, r"</body\s*>", js_tags.rstrip())
            else:
                text = text + "\n" + js_tags
    return text


def ensure_cdn_in_code_reply(reply, infos):
    if not isinstance(reply, str) or not infos:
        return reply
    pattern = re.compile(r"(```(?:html|HTML)?\s*\n)(.*?)(```)", flags=re.S)

    def repl(m):
        body = ensure_cdn_in_html(m.group(2), infos)
        return m.group(1) + body + m.group(3)

    if pattern.search(reply):
        return pattern.sub(repl, reply, count=1)
    if re.search(r"<html\b", reply, flags=re.I):
        return ensure_cdn_in_html(reply, infos)
    return reply


# ---------- code validation ----------
def extract_code_blocks(reply):
    blocks = []
    for m in re.finditer(r"```([\w+#.-]*)[ \t]*\r?\n(.*?)```", str(reply or ""), flags=re.S):
        lang = (m.group(1) or "").lower().strip()
        code = m.group(2)
        if code.strip():
            blocks.append((lang, code))
    return blocks


def _check_python(code):
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf8") as f:
        f.write(code)
        path = f.name
    try:
        import py_compile
        py_compile.compile(path, doraise=True)
        return ""
    except Exception as exc:
        return clean_text(str(exc), 260)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _check_js(code):
    node = shutil_which("node")
    if not node:
        return ""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf8") as f:
        f.write(code)
        path = f.name
    try:
        proc = subprocess.run([node, "--check", path], capture_output=True, text=True, timeout=12)
        if proc.returncode == 0:
            return ""
        msg = (proc.stderr or proc.stdout or "JavaScript 语法错误").strip()
        return clean_text(msg, 260)
    except Exception as exc:
        return clean_text(str(exc), 260)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def shutil_which(name):
    for p in os.environ.get("PATH", "").split(os.pathsep):
        cand = Path(p) / (name + (".exe" if os.name == "nt" else ""))
        if cand.is_file():
            return str(cand)
    return None


GAME_HINT = re.compile(r"游戏|贪吃蛇|snake|俄罗斯方块|tetris|打砖块|breakout|迷宫|maze|flappy|扫雷|minesweeper|2048|五子棋|gomoku", re.I)
SNAKE_HINT = re.compile(r"贪吃蛇|snake", re.I)


def looks_like_game(message):
    return bool(GAME_HINT.search(str(message or "")))


def is_snake_request(message):
    return bool(SNAKE_HINT.search(str(message or "")))


def validate_game_html(html):
    """Check a generated HTML game for the elements a playable game needs."""
    if not isinstance(html, str) or not html.strip():
        return ["HTML 内容为空"]
    low = html.lower()
    issues = []
    if "<canvas" not in low:
        issues.append("缺少 <canvas> 画布元素")
    if not re.search(r"requestanimationframe|setinterval", low):
        issues.append("缺少游戏主循环（requestAnimationFrame 或 setInterval）")
    if "keydown" not in low:
        issues.append("缺少键盘控制（keydown 监听）")
    if not re.search(r"arrowup|arrowleft|['\"]w['\"]\s*[:,]|['\"]a['\"]\s*[:,]", low):
        issues.append("缺少方向键或 WASD 方向控制")
    if not re.search(r"food|食物", low):
        issues.append("缺少食物生成逻辑")
    if not re.search(r"score|得分|分数", low):
        issues.append("缺少得分显示")
    if not re.search(r"gameover|game[- _]?over|游戏结束", low):
        issues.append("缺少游戏结束处理")
    if not re.search(r"restart|再来一局|重新开始|开始游戏|startbtn", low):
        issues.append("缺少开始/重新开始机制")
    return issues


_SNAKE_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{TITLE}</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;background:#10141c;color:#eef3fb;font-family:'Microsoft YaHei','PingFang SC',sans-serif}}
  h1{{font-size:22px;margin:8px 0 6px;letter-spacing:1px}}
  #hud{{display:flex;gap:22px;font-size:15px;margin-bottom:10px}}
  #hud b{{color:#7aa7ff;font-size:17px}}
  #wrap{{position:relative}}
  canvas{{background:#151a24;border:2px solid #2a3550;border-radius:10px;display:block}}
  #overlay{{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;background:rgba(16,20,28,.85);border-radius:10px;gap:12px}}
  #overlay.hidden{{display:none}}
  #overlay p{{margin:0;font-size:18px}}
  button{{padding:10px 26px;border:0;border-radius:9px;background:#0b57d0;color:#fff;font-size:15px;cursor:pointer;transition:background .15s}}
  button:hover{{background:#2f75e6}}
  #tips{{color:#8a97ad;font-size:12.5px;margin-top:12px;text-align:center;line-height:1.8}}
</style>
</head>
<body>
<h1>{TITLE}</h1>
<div id="hud"><span>得分 <b id="score">0</b></span><span>最高 <b id="best">0</b></span></div>
<div id="wrap">
  <canvas id="game" width="480" height="480"></canvas>
  <div id="overlay"><p id="msg">按"开始游戏"或空格键开始</p><button id="startBtn">开始游戏</button></div>
</div>
<div id="tips">方向键 / WASD 控制 · 空格 开始 / 暂停 / 继续 · 撞墙或撞到自己结束</div>
<script>
(function () {{
  'use strict';
  var canvas = document.getElementById('game');
  var ctx = canvas.getContext('2d');
  var scoreEl = document.getElementById('score');
  var bestEl = document.getElementById('best');
  var overlay = document.getElementById('overlay');
  var msgEl = document.getElementById('msg');
  var startBtn = document.getElementById('startBtn');
  var CELL = 24, COLS = canvas.width / CELL, ROWS = canvas.height / CELL;
  var snake, dir, nextDir, food, score, timer = null, speed, paused = false, running = false;
  var best = 0;
  try {{ best = parseInt(localStorage.getItem('oxygenSnakeBest') || '0', 10) || 0; }} catch (e) {{}}
  bestEl.textContent = best;

  function reset() {{
    snake = [{{x: 8, y: 12}}, {{x: 7, y: 12}}, {{x: 6, y: 12}}];
    dir = {{x: 1, y: 0}}; nextDir = dir;
    score = 0; speed = 150; paused = false;
    scoreEl.textContent = '0';
    spawnFood();
  }}

  function spawnFood() {{
    var f;
    do {{
      f = {{x: Math.floor(Math.random() * COLS), y: Math.floor(Math.random() * ROWS)}};
    }} while (snake.some(function (s) {{ return s.x === f.x && s.y === f.y; }}));
    food = f;
  }}

  function restartTimer() {{
    if (timer) clearInterval(timer);
    timer = setInterval(function () {{ if (running && !paused) step(); }}, speed);
  }}

  function step() {{
    dir = nextDir;
    var head = {{x: snake[0].x + dir.x, y: snake[0].y + dir.y}};
    var hitWall = head.x < 0 || head.y < 0 || head.x >= COLS || head.y >= ROWS;
    var hitSelf = snake.some(function (s) {{ return s.x === head.x && s.y === head.y; }});
    if (hitWall || hitSelf) {{ gameOver(); return; }}
    snake.unshift(head);
    if (head.x === food.x && head.y === food.y) {{
      score += 10;
      scoreEl.textContent = score;
      if (score > best) {{
        best = score;
        bestEl.textContent = best;
        try {{ localStorage.setItem('oxygenSnakeBest', String(best)); }} catch (e) {{}}
      }}
      if (speed > 70) {{ speed -= 4; restartTimer(); }}
      spawnFood();
    }} else {{
      snake.pop();
    }}
    draw();
  }}

  function draw() {{
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.strokeStyle = 'rgba(255,255,255,0.04)';
    for (var i = 0; i <= COLS; i++) {{
      ctx.beginPath(); ctx.moveTo(i * CELL, 0); ctx.lineTo(i * CELL, canvas.height); ctx.stroke();
    }}
    for (var j = 0; j <= ROWS; j++) {{
      ctx.beginPath(); ctx.moveTo(0, j * CELL); ctx.lineTo(canvas.width, j * CELL); ctx.stroke();
    }}
    ctx.fillStyle = '#ff6b6b';
    ctx.beginPath();
    ctx.arc(food.x * CELL + CELL / 2, food.y * CELL + CELL / 2, CELL / 2 - 4, 0, Math.PI * 2);
    ctx.fill();
    snake.forEach(function (s, idx) {{
      ctx.fillStyle = idx === 0 ? '#7aa7ff' : '#4d7fea';
      ctx.fillRect(s.x * CELL + 1, s.y * CELL + 1, CELL - 2, CELL - 2);
    }});
    if (running && paused) {{
      ctx.fillStyle = 'rgba(238,243,251,.85)';
      ctx.font = '20px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('已暂停 - 按空格继续', canvas.width / 2, canvas.height / 2);
    }}
  }}

  function start() {{
    reset();
    running = true; paused = false;
    overlay.classList.add('hidden');
    restartTimer();
    draw();
  }}

  function gameOver() {{
    running = false;
    if (timer) {{ clearInterval(timer); timer = null; }}
    msgEl.textContent = '游戏结束 · 得分 ' + score;
    startBtn.textContent = '再来一局';
    overlay.classList.remove('hidden');
  }}

  var KEY_DIRS = {{
    ArrowUp: {{x: 0, y: -1}}, ArrowDown: {{x: 0, y: 1}}, ArrowLeft: {{x: -1, y: 0}}, ArrowRight: {{x: 1, y: 0}},
    w: {{x: 0, y: -1}}, s: {{x: 0, y: 1}}, a: {{x: -1, y: 0}}, d: {{x: 1, y: 0}},
    W: {{x: 0, y: -1}}, S: {{x: 0, y: 1}}, A: {{x: -1, y: 0}}, D: {{x: 1, y: 0}}
  }};

  document.addEventListener('keydown', function (e) {{
    if (e.key === ' ') {{
      e.preventDefault();
      if (!running) {{ start(); return; }}
      paused = !paused;
      draw();
      return;
    }}
    var d = KEY_DIRS[e.key];
    if (!d || !running) return;
    e.preventDefault();
    if (d.x === -dir.x && d.y === -dir.y) return;
    nextDir = d;
  }});

  startBtn.addEventListener('click', start);
  reset();
  draw();
}})();
</script>
</body>
</html>
"""


def snake_game_html(title="贪吃蛇"):
    safe_title = clean_text(title, 40) or "贪吃蛇"
    return _SNAKE_TEMPLATE.replace("{TITLE}", html_lib.escape(safe_title))


def validate_code_reply(reply):
    issues, checked = [], []
    for lang, code in extract_code_blocks(reply):
        if lang in ("python", "py", "python3"):
            checked.append("python")
            err = _check_python(code)
            if err:
                issues.append("Python: " + err)
        elif lang in ("js", "javascript", "mjs", "node"):
            checked.append("javascript")
            err = _check_js(code)
            if err:
                issues.append("JavaScript: " + err)
        elif lang in ("html", "htm"):
            checked.append("html")
            low = code.lower()
            if "<html" in low and "</html>" not in low:
                issues.append("HTML: 缺少 </html> 结束标签")
            for script in re.finditer(r"<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script>", code, flags=re.S | re.I):
                js = script.group(1).strip()
                if js:
                    err = _check_js(js)
                    if err:
                        issues.append("HTML 内联 JavaScript: " + err)
                        break
        elif lang == "json":
            checked.append("json")
            try:
                json.loads(code)
            except Exception as exc:
                issues.append("JSON: " + str(exc))
    return dict(ok=not issues, issues=issues[:4], checked=list(dict.fromkeys(checked)))
