"""Oxygen local web agent: office documents + encyclopedia chat UI.

Run from workspace:
  python -B src/webapp.py
or use ../chat.bat from the repository root.

Architecture:
  browser  <->  localhost HTTP/SSE (this file, stdlib ThreadingHTTPServer)
           <->  llama-server subprocess (GGUF model, owned by this process)
           ->   office_tools exporters (docx / pptx / xlsx into workspace/outputs)
No external network access, no tools beyond local model inference and document
creation requested by the user.
"""
import argparse
import hashlib
import json
import mimetypes
import os
import re
import shutil
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK / "cache/vendor"))
sys.path.insert(0, str(WORK / "src"))

from chat import Server, load_tokenizer, SYS_PROMPT as ENCY_PROMPT
import office_tools as OT
import web_tools as WT
import multimodal as MM

WEB_DIR = WORK / "web"
DIST_DIR = WEB_DIR / "dist"
OUTPUT_DIR = WORK / "outputs"
MEMORY_DIR = WORK / "memory"
HISTORY_FILE = MEMORY_DIR / "web_history.json"
SETTINGS_FILE = MEMORY_DIR / "web_settings.json"
BASE_4B = WORK / "models/student4b"
BASE_17B = WORK / "models/student"
DEFAULT_OFFICE_MODEL = WORK / "exports/oxygen4b_office/gguf/oxygen-4b-office-Q8_0.gguf"
DEFAULT_AGENT_MODEL = WORK / "exports/oxygen4b_agent/gguf/oxygen-4b-agent-Q8_0.gguf"
WORK_DIR = WORK / "work"

CODE_PROMPT = (
    "你是 Oxygen 编码助手，目标是尽量一次给出可运行、可验证的完整代码。\n"
    "回答原则:\n"
    "1. 先用一两句话说明思路，再给出完整代码，代码放在 Markdown 代码块中并标注语言。\n"
    "2. 单文件 HTML 游戏或页面必须包含完整 <!DOCTYPE html>、CSS 和 JavaScript，实现初始化、事件处理、游戏循环、计分和重开，不要只给片段、TODO 或占位符。\n"
    "3. 使用第三方库、框架或 CDN 时，必须把检索到的准确链接真正写进 <link> 或 <script> 标签，不能只在文字里声称使用了某个库。\n"
    "4. 代码要处理边界情况，变量命名清晰，必要时补充简短的使用示例；不确定时说明假设，不编造 API。\n"
    "5. 只输出文字和代码，不执行任何系统或文件操作，不要声称已经执行或修改了用户文件。"
)

SEARCH_PROMPT = (
    "你是 Oxygen 联网搜索助手。请根据提供的网页搜索结果回答用户问题。\n"
    "规则:\n"
    "1. 优先使用搜索结果中的事实，引用来源时在句末标注 [1]、[2] 等编号。\n"
    "2. 不要编造来源或链接；结果不足时明确说明，不要假装已经验证。\n"
    "3. 回答结构清晰、具体，必要时分点说明。\n"
    "4. 使用简体中文回答。"
)
TEXT_EXTENSIONS = {".txt", ".md", ".py", ".js", ".ts", ".html", ".css", ".json", ".csv",
                   ".xml", ".yaml", ".yml", ".ini", ".log", ".bat", ".cmd", ".ps1",
                   ".sql", ".toml", ".sh", ".go", ".java", ".c", ".cpp", ".h", ".hpp",
                   ".rs", ".php", ".rb", ".kt"}
SYSTEM_ROOTS = {"c:\\", "c:\\windows", "c:\\program files", "c:\\program files (x86)",
                "c:\\users\\all users", "c:\\users\\default", "c:\\users\\public\\desktop"}
BLOCKED_ROOTS = {"c:\\windows", "c:\\program files", "c:\\program files (x86)",
                 "c:\\programdata", "c:\\system volume information", "c:\\$recycle.bin"}


def available_web_models():
    raw = [
        dict(key="agent4b", name="Oxygen 4B 智能体版 Q8_0",
             path=DEFAULT_AGENT_MODEL, tokenizer=BASE_4B,
             desc="办公文件 + Markdown/HTML/ZIP + 编码特调, 兼顾知识问答", badge="推荐"),
        dict(key="office4b", name="Oxygen 4B 办公版 Q8_0",
             path=DEFAULT_OFFICE_MODEL, tokenizer=BASE_4B,
             desc="上一版办公精调模型", badge="办公"),
        dict(key="4b", name="Oxygen 4B 小百科 Q8_0",
             path=WORK / "exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf", tokenizer=BASE_4B,
             desc="通用知识问答, 长回复", badge="百科"),
        dict(key="1.7b", name="Oxygen 1.7B 小百科 Q8_0",
             path=WORK / "exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf", tokenizer=BASE_17B,
             desc="轻量快速", badge="轻量"),
        dict(key="qwen4b", name="Qwen3-4B-Instruct-2507 原版 Q4_K_M",
             path=WORK / "models/teacher/Qwen3-4B-Instruct-2507-Q4_K_M.gguf", tokenizer=BASE_4B,
             desc="通用原版, 体积较小", badge="原版"),
    ]
    return [e for e in raw if Path(e["path"]).exists()]


def load_json(path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf8"))
    except Exception:
        pass
    return default


def save_json(path, data):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(path)
    except Exception:
        pass


def health_ok(base):
    try:
        with urllib.request.urlopen(base + "/health", timeout=1.0) as r:
            return json.loads(r.read()).get("status") == "ok"
    except Exception:
        return False


def post_json(base, path, obj, timeout=300):
    req = urllib.request.Request(base + path, data=json.dumps(obj).encode("utf8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def verify_tokenizer(base, tok, sys_prompt):
    msgs = [dict(role="system", content=sys_prompt), dict(role="user", content="你好")]
    s = tok.apply_chat_template(msgs, tokenize=False, enable_thinking=False, add_generation_prompt=True)
    ids = tok.apply_chat_template(msgs, tokenize=True, enable_thinking=False,
                                  add_generation_prompt=True, return_dict=False)
    srv = post_json(base, "/tokenize", {"content": s})["tokens"]
    if srv != ids:
        raise RuntimeError("服务端分词器与本地分词器不一致")


def warmup(base, tok, sys_prompt):
    msgs = [dict(role="system", content=sys_prompt), dict(role="user", content="你好")]
    s = tok.apply_chat_template(msgs, tokenize=False, enable_thinking=False, add_generation_prompt=True)
    try:
        post_json(base, "/completion", dict(prompt=s, n_predict=2, temperature=0.0, top_k=1,
                                           stream=False, cache_prompt=False))
    except Exception:
        pass


def build_prompt(tok, sys_prompt, history_msgs, user_text, budget):
    hist = [(m["role"], m["content"]) for m in history_msgs if m.get("role") in ("user", "assistant")]
    hist = list(hist)
    while True:
        msgs = [dict(role="system", content=sys_prompt)]
        msgs += [dict(role=r, content=c) for r, c in hist]
        msgs.append(dict(role="user", content=user_text))
        n = len(tok.apply_chat_template(msgs, tokenize=True, enable_thinking=False,
                                        add_generation_prompt=True, return_dict=False))
        if n <= budget:
            s = tok.apply_chat_template(msgs, tokenize=False, enable_thinking=False, add_generation_prompt=True)
            return s, n
        if len(hist) >= 2:
            hist = hist[2:]
            continue
        raise ValueError(f"输入过长, 约 {n} tokens, 上限 {budget}, 请缩短后重试")


def stream_model(base, prompt_str, max_new, temperature, top_p, top_k, on_chunk=None):
    body = dict(prompt=prompt_str, n_predict=max_new, temperature=temperature,
                top_p=top_p, top_k=top_k, stream=True, cache_prompt=False)
    req = urllib.request.Request(base + "/completion", data=json.dumps(body).encode("utf8"),
                                 headers={"Content-Type": "application/json"})
    acc = ""
    with urllib.request.urlopen(req, timeout=600) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            obj = json.loads(payload)
            if obj.get("error"):
                raise RuntimeError(str(obj.get("error")))
            chunk = obj.get("content", "")
            if chunk:
                acc += chunk
                if on_chunk:
                    on_chunk(chunk, len(acc))
            if obj.get("stop"):
                break
    return acc.strip()


def sanitize_history(messages):
    out = []
    if not isinstance(messages, list):
        return out
    for m in messages:
        if not isinstance(m, dict):
            continue
        role, content = m.get("role"), m.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str) or not content.strip():
            continue
        item = dict(role=role, content=content[:12000] if role == "assistant" else content[:8000])
        attachments = m.get("attachments")
        if role == "user" and isinstance(attachments, list):
            clean_atts = MM.clean_attachments(attachments)
            if clean_atts:
                item["attachments"] = clean_atts
        files = m.get("files")
        if role == "assistant" and isinstance(files, list):
            clean_files = []
            for f in files:
                if isinstance(f, dict) and isinstance(f.get("name"), str) and isinstance(f.get("url"), str):
                    clean_files.append(dict(name=f["name"][:160], url=f["url"][:260],
                                            type=str(f.get("type", "file"))[:10],
                                            size=int(f.get("size") or 0), title=str(f.get("title") or "")[:200]))
            if clean_files:
                item["files"] = clean_files
        if m.get("kind"):
            item["kind"] = str(m["kind"])[:20]
        sources = m.get("sources")
        if role == "assistant" and isinstance(sources, list):
            clean_sources = []
            for s in sources:
                if isinstance(s, dict) and isinstance(s.get("url"), str):
                    clean_sources.append(dict(title=str(s.get("title") or "")[:160],
                                              url=s["url"][:500],
                                              snippet=str(s.get("snippet") or "")[:360],
                                              source=str(s.get("source") or "web")[:30]))
            if clean_sources:
                item["sources"] = clean_sources
        out.append(item)
    return out


def _is_blocked_root(path):
    p = str(Path(path).resolve()).lower().rstrip("\\/")
    for blocked in BLOCKED_ROOTS:
        b = blocked.lower().rstrip("\\/")
        if p == b or p.startswith(b + "\\") or p.startswith(b + "/"):
            return True
    return p in {"c:", "c:\\", "/", "\\"}


def _safe_join(root, rel):
    root = Path(root).resolve()
    rel = (rel or "").strip().replace("\\", "/")
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        raise ValueError("路径必须是工作目录内的相对路径")
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise ValueError("路径越出工作目录")
    cur = target
    while True:
        if cur.is_symlink():
            raise ValueError("不允许访问符号链接")
        if cur == root or cur.parent == cur:
            break
        cur = cur.parent
    if root.is_symlink():
        raise ValueError("工作目录不能是符号链接")
    return target


def _rel(path, root):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except Exception:
        return "."


def office_summary(spec, meta):
    typ = meta["type"]
    if typ == "docx":
        secs = len(spec["sections"])
        tables = sum(1 for s in spec["sections"] if s.get("table"))
        extra = f", 含 {tables} 个表格" if tables else ""
        return f"已生成 Word 文档《{spec['title'] or meta['name']}》, 共 {secs} 个章节{extra}. 点击下方卡片下载."
    if typ == "pptx":
        n = len(spec["slides"])
        return f"已生成 PPT《{spec['title'] or meta['name']}》, 共 {n} 页. 点击下方卡片下载."
    if typ == "md":
        return f"已生成 Markdown 文档《{spec['title'] or meta['name']}》, 共 {len(spec['content'])} 字. 点击下方卡片下载."
    if typ == "html":
        return f"已生成 HTML 页面《{spec['title'] or meta['name']}》. 点击下方卡片下载."
    if typ == "zip":
        n = len(spec["files"])
        return f"已生成压缩包《{meta['name']}》, 内含 {n} 个文件. 点击下方卡片下载."
    sheets = len(spec["sheets"])
    rows = sum(len(s.get("rows") or []) for s in spec["sheets"])
    return f"已生成 Excel 表格《{meta['title'] or meta['name']}》, 共 {sheets} 个工作表, {rows} 行数据. 点击下方卡片下载."


def office_type_hint(text):
    t = text.lower()
    if re.search(r"zip|压缩包|资料包|打包", t):
        return "zip"
    if re.search(r"markdown|\bmd\b|readme|笔记", t):
        return "md"
    if re.search(r"html|网页|页面|单页|网站", t):
        return "html"
    if re.search(r"ppt|幻灯片|演示|课件|路演|述职|汇报", t):
        return "pptx"
    if re.search(r"excel|xlsx|表格|台账|报表|统计表|预算表|排期|清单|明细", t):
        return "xlsx"
    if re.search(r"word|docx|文档|报告|通知|方案|纪要|合同|总结|周报|日志|简历|文案", t):
        return "docx"
    if re.search(r"游戏|贪吃蛇|计算器|时钟|画板|待办|番茄钟|小工具|互动|canvas", t):
        return "html"
    return "auto"


def is_file_request(message, office_type):
    if office_type in ("docx", "pptx", "xlsx", "md", "html", "zip"):
        return True
    msg = message.strip()
    if re.search(r"怎么|如何|为什么|是什么|有哪些|注意什么|技巧|建议|区别|吗[?？]?$", msg):
        return False
    hint = office_type_hint(msg)
    if hint == "auto":
        return False
    if re.search(r"帮我|请|麻烦|给我|做|制作|生成|创建|新建|写|设计|实现|开发|整理|输出|导出|准备|列一|来一个|来个|弄一个|建一个|建个", msg):
        return True
    return False


FILE_CAPABILITY_RE = re.compile(
    r"^(?:请问)?(?:你)?(?:能|可以|会|支持)(?:帮我)?(?:不能)?(?:改|修改|编辑|读写|操作|访问)(?:本地|我的|电脑上的)?文件(?:吗|么|嘛)?[?？]?$"
)
MOVE_TO_WORK_RE = re.compile(
    r"(?:放到|移到|移动到|放进|放入|拷贝到|复制到|保存到|存到|存进)(?:工作目录|工作区|本地文件夹|项目里|work目录)"
)


def wants_workspace_file(message):
    """Detect requests to create a file inside the local workspace/work directory."""
    msg = str(message or "")
    if not re.search(r"工作区|工作目录|workspace|work目录|work文件夹|本地文件夹|本地目录", msg, re.I):
        return False
    return bool(re.search(r"新建|创建|写|做|生成|保存|放到|放在|存到|建一个|建个|添加", msg))


def route_chat_mode(message):
    """Unified C-end router: one chat box, automatic capability selection."""
    msg = str(message or "").strip()
    if not msg:
        return "encyclopedia"
    low = msg.lower()
    if re.match(r"^(?:请|帮我|麻烦|给我)?\s*(?:搜索|搜一下|查一下|查查|联网|上网查)", msg):
        return "search"
    if wants_previous_file(msg):
        return "office"
    if wants_workspace_file(msg):
        return "office"
    has_file_word = re.search(r"html|网页|页面|文件|文档|表格|ppt|excel|word|zip|压缩包|资料包", low, flags=re.I)
    if (re.search(r"\b(?:python|javascript|typescript|java|c\+\+|golang|rust|sql|react|vue|node)", low)
            and re.search(r"写|实现|生成|代码|脚本|函数|程序|游戏|算法|组件", msg)
            and not has_file_word):
        return "code"
    if is_file_request(msg, "auto"):
        return "office"
    code_patterns = (
        r"(?:写|实现|生成|修复|调试|优化|给|来).{0,16}(?:代码|函数|脚本|程序|类|组件|算法|接口)",
        r"(?:python|javascript|typescript|java|c\+\+|golang|rust|sql|react|vue|node|css|html|js)\b.{0,24}(?:代码|函数|脚本|实现|怎么写|报错|错误|bug|调试)",
        r"bug|traceback|exception|报错|调试|算法题|正则",
    )
    if any(re.search(p, low, flags=re.I) for p in code_patterns):
        return "code"
    if re.search(r"搜索|搜一下|查一下|查查|联网|上网查|最新|实时|今天|今日|现在|新闻|天气|股价|价格|官网|发布|版本|怎么引入|cdn", low, flags=re.I):
        return "search"
    return "encyclopedia"


def wants_previous_file(message):
    """Detect short follow-ups such as '游戏呢)' or '直接给我文件'."""
    msg = re.sub(r"\s+", "", str(message or "")).lower()
    if not msg or len(msg) > 40:
        return False
    tail = r"[?？!！。.()（）~～]*"
    if re.fullmatch(rf"(?:下载|打开|给我|发我|发一下|给我看看|怎么下载|怎么打开|在哪里?下载|在哪里?打开|在哪里?看){tail}", msg):
        return True
    # "直接给我文件" / "把刚才的代码发我" / "导出成文件" / "打包成文件"
    if re.search(r"(?:给我|发我|发一下|发过来|发出来|导出|下载|打包|转成|保存成|存成|生成|变成|弄成).{0,8}(?:文件|脚本|源码|代码文件|下载链接)", msg):
        if not re.search(r"写|做|生成.*(?:网页|游戏|文档|表格|ppt|excel|word|zip)", msg) or re.search(r"刚才|之前|上面|直接|把|这个|那个|代码|脚本|文件", msg):
            return True
    if re.search(r"(?:文件|脚本|源码|代码|卡片|链接).{0,6}(?:给我|发我|发一下|发过来|导出|下载|打包)", msg):
        return True
    if MOVE_TO_WORK_RE.search(msg):
        return True
    obj = r"(?:游戏|文件|文档|表格|页面|网页|结果|成品|压缩包|资料包|它|html|ppt|word|excel|zip|代码|脚本|卡片|文件卡片|下载卡片|下载链接|链接)"
    ask = r"(?:呢|在哪里?|在哪|给我|发我|发一下|打开|下载|看看|看一下|怎么下载|怎么打开|再发|来一份|给我看看)"
    if re.fullmatch(rf"(?:那|这个|那个|刚才的?|之前的?|上面的?|直接)?(?:把)?{obj}{ask}{tail}", msg):
        return True
    return bool(re.search(r"(?:刚才|之前|上面|刚刚|直接)", msg) and re.search(obj, msg) and
                re.search(r"在哪|下载|打开|给我|发我|看看|呢|文件", msg))


def last_artifact_files(history, work_root=None):
    """Return the newest still-existing generated files from outputs or the work root."""
    out_root = OUTPUT_DIR.resolve()
    work_root_p = Path(work_root).resolve() if work_root else None
    for msg in reversed(history or []):
        if msg.get("role") != "assistant" or not msg.get("files"):
            continue
        files = []
        for f in msg.get("files") or []:
            if not isinstance(f, dict):
                continue
            raw_name = str(f.get("name") or "")
            name = Path(raw_name).name
            if not name or raw_name != name or "/" in raw_name or "\\" in raw_name or ".." in raw_name:
                continue
            out_cand = (out_root, "/outputs/" + urllib.parse.quote(name))
            work_cand = ((work_root_p, "/api/work/download?path=" + urllib.parse.quote(name))
                         if work_root_p else None)
            prefer_work = str(f.get("url") or "").startswith("/api/work/download")
            candidates = [work_cand, out_cand] if prefer_work and work_cand else [out_cand] + ([work_cand] if work_cand else [])
            found = None
            for root, url in candidates:
                path = (root / name).resolve()
                if path.parent == root and path.is_file():
                    found = (path, url)
                    break
            if not found:
                continue
            path, url = found
            item = dict(f)
            item["name"] = name
            item["size"] = path.stat().st_size
            item["url"] = url
            files.append(item)
        if files:
            return files
    return []


CODE_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)```")
CODE_EXT_BY_LANG = {
    "python": "py", "py": "py", "javascript": "js", "js": "js", "typescript": "ts", "ts": "ts",
    "html": "html", "css": "css", "json": "json", "sql": "sql", "bash": "sh", "sh": "sh",
    "shell": "sh", "c": "c", "cpp": "cpp", "c++": "cpp", "java": "java", "go": "go",
    "rust": "rs", "rs": "rs", "markdown": "md", "md": "md", "yaml": "yaml", "yml": "yaml",
    "xml": "xml",
}
CODE_LABELS = {"py": "Python", "js": "JavaScript", "ts": "TypeScript", "html": "HTML", "css": "CSS",
               "json": "JSON", "sql": "SQL", "sh": "Shell", "c": "C", "cpp": "C++", "java": "Java",
               "go": "Go", "rs": "Rust", "md": "Markdown", "yaml": "YAML", "xml": "XML", "txt": "文本"}


def code_artifact_from_history(history):
    """Turn the latest fenced code block in chat history into a downloadable file."""
    for msg in reversed(history or []):
        if msg.get("role") != "assistant":
            continue
        content = str(msg.get("content") or "")
        blocks = CODE_FENCE_RE.findall(content)
        if not blocks:
            continue
        lang, code = blocks[-1]
        lang = (lang or "").strip().lower()
        code = code.strip("\n")
        if not code.strip():
            continue
        ext = CODE_EXT_BY_LANG.get(lang, "txt")
        digest = hashlib.sha1((lang + ":" + code).encode("utf8")).hexdigest()[:8]
        name = f"oxygen_{ext}_{digest}.{ext}"
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = (OUTPUT_DIR / name).resolve()
        if path.parent != OUTPUT_DIR.resolve():
            continue
        if not path.exists():
            path.write_text(code + ("" if code.endswith("\n") else "\n"), encoding="utf8")
        label = CODE_LABELS.get(ext, ext.upper())
        return [dict(name=name, url="/outputs/" + urllib.parse.quote(name), type=ext,
                     size=path.stat().st_size, title=label + " 代码")]
    return []


def extract_html_code_block(text):
    """Extract a complete HTML document from a fenced block or raw prose."""
    if not isinstance(text, str):
        return ""
    for block in re.findall(r"```(?:html5?|HTML5?)?[ \t]*\r?\n?(.*?)```", text, flags=re.S):
        body = block.strip()
        if re.search(r"<!doctype\s+html|<html\b", body, flags=re.I) and "</html>" in body.lower():
            return body
    m = re.search(r"(?is)(<!doctype\s+html.*?</html>|<html\b.*?</html>)", text)
    return m.group(1).strip() if m else ""


def html_title_from_message(message):
    t = str(message or "").strip()
    t = re.sub(r"^(?:请|帮我|麻烦|给我)?\s*(?:写|做|制作|生成|创建|设计|实现|开发|来|弄)\s*(?:一个|一份|个|份)?\s*(?:简单的?|基础的?|好看的?|小的?)?\s*", "", t, flags=re.I)
    t = re.sub(r"[（(]\s*(?:html5?|网页)\s*[）)]\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*(?:html5?|网页)\s*$", "", t, flags=re.I)
    t = re.sub(r"[。.!！?？]+$", "", t).strip()
    return t[:30] or "HTML 页面"


def spec_from_html_code(message, text, explicit=None):
    """Turn a complete HTML code block from an office reply into a file spec."""
    if not (explicit == "html" or (explicit is None and office_type_hint(message) == "html")):
        return None
    html_code = extract_html_code_block(text)
    if not html_code:
        return None
    title = html_title_from_message(message)
    try:
        return OT.normalize_spec(dict(type="html", filename=title, title=title, html=html_code))
    except Exception:
        return None


def extract_markdown_code_block(text):
    t = str(text or "").strip()
    m = re.match(r"^```(?:markdown|md)?[ \t]*\r?\n(.*)\r?\n```\s*$", t, flags=re.S | re.I)
    if m:
        return m.group(1).strip()
    if re.search(r"^#{1,3}\s+\S", t, flags=re.M) and "{" not in t[:20]:
        return t
    return ""


def markdown_title_from_message(message):
    t = str(message or "").strip()
    t = re.sub(r"^(?:请|帮我|麻烦|给我)?\s*(?:生成|写|做|制作|创建|整理)?\s*(?:一份|一个|份)?\s*", "", t, flags=re.I)
    t = re.split(r"[，。,.;；]", t)[0].strip()
    t = re.sub(r"\s*(?:markdown|md)?\s*(?:文档|文件)?\s*$", "", t, flags=re.I)
    return t[:30] or "Markdown 文档"


def spec_from_markdown_code(message, text, explicit=None):
    if not (explicit == "md" or (explicit is None and office_type_hint(message) == "md")):
        return None
    content = extract_markdown_code_block(text)
    if not content:
        return None
    title = markdown_title_from_message(message)
    try:
        return OT.normalize_spec(dict(type="md", filename=title, title=title, content=content))
    except Exception:
        return None


def requested_filenames(message):
    names = re.findall(r"[A-Za-z0-9_\-\u4e00-\u9fff]+\.(?:md|html?|csv|txt|json|js|css|py)", str(message or ""), flags=re.I)
    out, seen = [], set()
    for name in names:
        if name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def missing_requested_files(message, spec):
    if not isinstance(spec, dict) or spec.get("type") != "zip":
        return []
    have = {str(f.get("name") or "").lower() for f in spec.get("files", []) if isinstance(f, dict)}
    return [name for name in requested_filenames(message) if name.lower() not in have]


class AppState:
    def __init__(self, args):
        self.args = args
        self.lock = threading.RLock()
        self.models = available_web_models()
        if not self.models:
            raise RuntimeError("没有可用模型")
        settings = load_json(SETTINGS_FILE, {})
        key = args.model or settings.get("model_key")
        entry = next((m for m in self.models if m["key"] == key), None) or self.models[0]
        self.current_key = entry["key"]
        self.entry = entry
        self.tok = None
        self.ready = False
        self.last_error = ""
        self.busy = False
        ns = SimpleNamespace(host="127.0.0.1", port=args.llama_port, external=False,
                             server_bin=args.server_bin, ngl=args.ngl, context=args.context,
                             threads=args.threads)
        self.server = Server(ns)
        self.history = sanitize_history(load_json(HISTORY_FILE, {}).get("messages", []))
        self.trim_history()
        self.work_root = WORK_DIR.resolve()
        self.work_root.mkdir(parents=True, exist_ok=True)
        saved_root = settings.get("work_root")
        if saved_root:
            try:
                candidate = Path(saved_root).expanduser().resolve()
                if candidate.is_dir() and not _is_blocked_root(candidate):
                    self.work_root = candidate
            except Exception:
                pass

    def trim_history(self):
        limit = self.args.max_history_turns * 2
        if len(self.history) > limit:
            self.history = self.history[-limit:]

    def save_history(self):
        self.trim_history()
        save_json(HISTORY_FILE, {"version": 1, "messages": self.history})

    def start_current(self):
        entry = self.entry
        tok = load_tokenizer(entry["tokenizer"])
        self.server.start(entry["path"])
        verify_tokenizer(self.server.base_url, tok, ENCY_PROMPT)
        verify_tokenizer(self.server.base_url, tok, OT.OFFICE_SYS_PROMPT)
        warmup(self.server.base_url, tok, ENCY_PROMPT)
        warmup(self.server.base_url, tok, OT.OFFICE_SYS_PROMPT)
        self.tok = tok
        self.ready = True
        self.last_error = ""
        save_json(SETTINGS_FILE, {"model_key": self.current_key})
        print(f"[web] llama-server ready on {self.server.base_url} model={entry['name']}", flush=True)

    def state_dict(self):
        return dict(
            models=[dict(key=m["key"], name=m["name"], desc=m.get("desc", ""), badge=m.get("badge", ""),
                         active=m["key"] == self.current_key) for m in self.models],
            current=self.current_key, current_name=self.entry["name"], ready=self.ready,
            error=self.last_error, busy=self.busy, llm_port=self.server.port,
            context=self.args.context, max_new=self.args.max_new,
            memory_count=len(self.history) // 2,
            work_root=str(self.work_root),
            work_project=bool(self._inside_project_work()),
            outputs=[], version="2.2")

    def switch_model(self, key):
        with self.lock:
            target = next((m for m in self.models if m["key"] == key), None)
            if target is None:
                raise ValueError("未知模型")
            if target["key"] == self.current_key and self.ready:
                return self.state_dict()
            if self.busy:
                raise RuntimeError("当前正在生成回复, 请稍后再切换")
            old_entry, old_tok = self.entry, self.tok
            self.ready = False
            try:
                self.entry = target
                self.current_key = target["key"]
                self.start_current()
            except Exception as exc:
                self.last_error = str(exc)
                try:
                    self.entry, self.tok = old_entry, old_tok
                    self.current_key = old_entry["key"]
                    self.start_current()
                except Exception:
                    self.ready = False
                raise
            return self.state_dict()

    def reset(self):
        with self.lock:
            self.history = []
            self.save_history()
            return self.state_dict()

    def _is_project_path(self, path):
        project = WORK.resolve()
        path = Path(path).resolve()
        return path == project or project in path.parents

    def _inside_project_work(self):
        return self._is_project_path(self.work_root)

    def set_work_root(self, path, confirm=False):
        p = Path(str(path)).expanduser()
        if not p.exists() or not p.is_dir():
            raise ValueError("目录不存在")
        rp = p.resolve()
        if _is_blocked_root(rp):
            raise ValueError("系统目录不能作为工作目录")
        if not self._is_project_path(rp) and not confirm:
            raise ValueError("该目录不在项目内, 需要明确确认后才能使用")
        self.work_root = rp
        settings = load_json(SETTINGS_FILE, {})
        settings["work_root"] = str(rp)
        save_json(SETTINGS_FILE, settings)
        return dict(root=str(rp), project=self._is_project_path(rp))

    def work_list(self, rel=""):
        target = _safe_join(self.work_root, rel)
        if not target.exists():
            raise FileNotFoundError("目录不存在")
        if not target.is_dir():
            raise ValueError("目标不是目录")
        entries = []
        try:
            with os.scandir(target) as it:
                for e in it:
                    if e.is_symlink():
                        continue
                    try:
                        st = e.stat(follow_symlinks=False)
                        is_dir = e.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    entries.append(dict(name=e.name, path=_rel(target / e.name, self.work_root),
                                        dir=bool(is_dir), size=0 if is_dir else int(st.st_size),
                                        mtime=int(st.st_mtime), ext=Path(e.name).suffix.lower()))
        except PermissionError as exc:
            raise ValueError("没有权限读取该目录") from exc
        entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
        return dict(root=str(self.work_root), path=_rel(target, self.work_root),
                    parent=_rel(target.parent, self.work_root) if target != self.work_root else "",
                    entries=entries[:500], truncated=len(entries) > 500)

    def work_read(self, rel):
        target = _safe_join(self.work_root, rel)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError("文件不存在")
        size = target.stat().st_size
        if size > 512 * 1024:
            raise ValueError("文件超过 512 KB, 不提供在线编辑")
        data = target.read_bytes()
        if b"\x00" in data:
            raise ValueError("二进制文件不支持在线编辑")
        try:
            content = data.decode("utf8")
        except UnicodeDecodeError:
            content = data.decode("utf8", errors="replace")
        return dict(path=_rel(target, self.work_root), size=size, content=content,
                    editable=target.suffix.lower() in TEXT_EXTENSIONS)

    def work_write(self, rel, content, overwrite=False, confirm=False):
        target = _safe_join(self.work_root, rel)
        if not isinstance(content, str):
            raise ValueError("内容必须是文本")
        if len(content.encode("utf8")) > 2 * 1024 * 1024:
            raise ValueError("内容超过 2 MB")
        if not target.parent.exists() or not target.parent.is_dir():
            raise ValueError("父目录不存在, 请先创建目录")
        backup = None
        if target.exists():
            if target.is_dir():
                raise ValueError("目标是目录, 不能写入")
            if not overwrite:
                raise ValueError("文件已存在, 需要明确选择覆盖")
            if not confirm:
                raise ValueError("覆盖已有文件需要确认")
            backup = target.with_name(target.name + ".bak-" + time.strftime("%Y%m%d%H%M%S"))
            shutil.copy2(target, backup)
        else:
            if target.suffix.lower() not in TEXT_EXTENSIONS:
                raise ValueError("只允许创建文本类文件")
            if not self._is_project_path(self.work_root) and not confirm:
                raise ValueError("工作目录在项目外, 创建文件需要确认")
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(content.encode("utf8"))
        os.replace(tmp, target)
        return dict(path=_rel(target, self.work_root), size=target.stat().st_size,
                    backup=str(backup) if backup else None)

    def work_mkdir(self, rel):
        target = _safe_join(self.work_root, rel)
        if target.exists():
            raise ValueError("路径已存在")
        if not target.parent.exists() or not target.parent.is_dir():
            raise ValueError("父目录不存在")
        target.mkdir()
        return dict(path=_rel(target, self.work_root))

    def work_download(self, rel):
        target = _safe_join(self.work_root, rel)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError("文件不存在")
        if target.stat().st_size > 20 * 1024 * 1024:
            raise ValueError("文件超过 20 MB, 不提供下载")
        return target

    def emit_error(self, emit, message):
        emit("error", {"message": message})

    def handle_chat(self, body, emit):
        raw_message = (body.get("message") or "").strip()
        attachments = MM.attachments_by_ids(body.get("attachments"))
        message = raw_message
        self._turn_display = None
        self._turn_attachments = None
        requested_mode = body.get("mode")
        mode = requested_mode if requested_mode in ("auto", "office", "encyclopedia", "code", "search") else "auto"
        office_type = body.get("office_type") if body.get("office_type") in (
            "auto", "docx", "pptx", "xlsx", "md", "html", "zip") else "auto"
        if not message and not attachments:
            raise ValueError("消息不能为空")
        if len(raw_message) > 4000:
            raise ValueError("消息过长, 请控制在 4000 字以内")
        if not message:
            message = "请识别并说明这张图片的内容。"
        if attachments:
            mm_ctx = MM.multimodal_context(attachments)
            self._turn_display = message
            self._turn_attachments = attachments
            message = (message + "\n\n" + mm_ctx).strip()
            if len(message) > 12000:
                message = message[:12000]
        route_text = raw_message or "图片识别"
        if mode == "auto":
            mode = route_chat_mode(route_text)
        with self.lock:
            if not self.ready:
                raise RuntimeError("模型服务尚未就绪: " + (self.last_error or "启动失败"))
            self.busy = True
            try:
                if mode == "encyclopedia" and FILE_CAPABILITY_RE.match(raw_message or message):
                    self._chat_capability(message, emit)
                elif mode == "office":
                    self._chat_office(message, office_type, emit)
                elif mode == "code":
                    self._chat_code(message, emit)
                elif mode == "search":
                    self._chat_search(message, emit)
                else:
                    self._chat_encyclopedia(message, emit)
            finally:
                self.busy = False

    def _append_turn(self, user_text, assistant_text, files=None, kind="chat", sources=None):
        msg = dict(role="assistant", content=assistant_text, kind=kind)
        if files:
            msg["files"] = files
        if sources:
            msg["sources"] = WT.compact_sources(sources)
        user_msg = dict(role="user", content=getattr(self, "_turn_display", None) or user_text)
        pending_atts = getattr(self, "_turn_attachments", None)
        if pending_atts:
            user_msg["attachments"] = MM.clean_attachments(pending_atts)
        self._turn_display = None
        self._turn_attachments = None
        self.history.append(user_msg)
        self.history.append(msg)
        self.save_history()

    def _chat_encyclopedia(self, message, emit):
        try:
            prompt, n = build_prompt(self.tok, ENCY_PROMPT, self.history, message, self.args.max_prompt_tokens)
        except ValueError as exc:
            self.emit_error(emit, str(exc))
            return
        emit("meta", dict(model=self.entry["name"], mode="encyclopedia", prompt_tokens=n))
        emit("status", dict(text="正在思考...", progress=False))

        def on_chunk(chunk, total):
            emit("delta", dict(text=chunk))

        try:
            raw = stream_model(self.server.base_url, prompt, self.args.max_new,
                               self.args.temperature, self.args.top_p, self.args.top_k, on_chunk)
        except Exception as exc:
            self.emit_error(emit, f"模型请求失败: {exc}")
            return
        reply = raw.strip()
        if not reply:
            reply = "抱歉, 这个问题我暂时没有生成有效回答, 请换个问法再试."
            emit("delta", dict(text=reply))
        self._append_turn(message, reply, kind="chat")
        emit("done", dict(message=dict(role="assistant", content=reply, kind="chat"),
                          stats=dict(model=self.entry["name"], mode="encyclopedia", prompt_tokens=n,
                                     chars=len(reply))))

    def _chat_search(self, message, emit):
        emit("meta", dict(model=self.entry["name"], mode="search", prompt_tokens=0))
        emit("status", dict(text="正在联网搜索...", progress=False))
        try:
            sources = WT.search_and_read(message, max_results=5, read_top=2)
        except Exception:
            sources = []
        libs = WT.detect_libraries(message)
        cdn_infos = []
        if libs:
            emit("status", dict(text="正在核验最新官方 CDN 信息...", progress=False))
            for lib in libs:
                info = WT.resolve_cdn(lib)
                if info:
                    cdn_infos.append(info)
        verified_sources = []
        for info in cdn_infos:
            verified_sources.append(dict(
                title=f"{info['name']} {info['version']} · jsDelivr 官方 CDN",
                url=f"https://www.jsdelivr.com/package/npm/{info['package']}",
                snippet=" ".join(info.get("urls") or []),
                source="jsdelivr",
            ))
        if verified_sources:
            sources = verified_sources + list(sources)
        clean_sources = WT.compact_sources(sources, limit=6)
        if not sources:
            reply = "没有检索到公开网页结果，请检查网络连接或换一个更具体的关键词。"
            emit("delta", dict(text=reply))
            self._append_turn(message, reply, kind="search", sources=[])
            emit("done", dict(message=dict(role="assistant", content=reply, kind="search", sources=[]),
                              stats=dict(model=self.entry["name"], mode="search", prompt_tokens=0,
                                         chars=len(reply), source_count=0)))
            return
        emit("status", dict(text=f"已找到 {len(sources)} 个来源，正在整理答案...", progress=False))
        verified_note = ""
        if cdn_infos:
            verified_note = ("\n\n已核验的最新官方 CDN 信息（优先采用；若与搜索摘要冲突，以这里为准）：\n" +
                             WT.cdn_context(cdn_infos))
        user_content = (f"用户问题：{message}\n\n联网搜索结果：\n" +
                        WT.format_sources(sources, max_chars=3000) + verified_note +
                        "\n\n请基于以上结果回答用户，并在引用处标注 [编号]。")
        try:
            prompt, n = build_prompt(self.tok, SEARCH_PROMPT, [], user_content, min(self.args.max_prompt_tokens, 1800))
        except ValueError:
            user_content = (f"用户问题：{message}\n\n联网搜索结果：\n" +
                            WT.format_sources(sources, max_chars=1700) +
                            "\n\n请基于以上结果回答，并标注 [编号]。")
            try:
                prompt, n = build_prompt(self.tok, SEARCH_PROMPT, [], user_content, 1800)
            except Exception as exc:
                self.emit_error(emit, str(exc))
                return
        def on_chunk(chunk, total):
            emit("delta", dict(text=chunk))

        max_new = max(768, min(1600, self.args.context - n - 64))
        try:
            raw = stream_model(self.server.base_url, prompt, max_new,
                               self.args.temperature, self.args.top_p, self.args.top_k, on_chunk)
        except Exception as exc:
            self.emit_error(emit, f"模型请求失败: {exc}")
            return
        reply = raw.strip() or "抱歉，未能根据搜索结果生成有效回答，请重试。"
        if not raw.strip():
            emit("delta", dict(text=reply))
        self._append_turn(message, reply, kind="search", sources=clean_sources)
        emit("done", dict(message=dict(role="assistant", content=reply, kind="search", sources=clean_sources),
                          stats=dict(model=self.entry["name"], mode="search", prompt_tokens=n,
                                     chars=len(reply), source_count=len(clean_sources))))

    def _chat_code(self, message, emit):
        emit("meta", dict(model=self.entry["name"], mode="code", prompt_tokens=0))
        libs = WT.detect_libraries(message)
        cdn_infos, sources, context_parts = [], [], []
        if libs:
            emit("status", dict(text="正在核验官方 CDN 与文档...", progress=False))
            for lib in libs:
                info = WT.resolve_cdn(lib)
                if info:
                    cdn_infos.append(info)
        if libs or re.search(r"官方文档|文档|api|cdn|版本|用法|报错|错误|安装|依赖|框架|库", message, flags=re.I):
            emit("status", dict(text="正在检索相关文档...", progress=False))
            q = (" ".join(libs) + " 官方文档 示例") if libs else (message[:160] + " 官方文档")
            try:
                sources = WT.search_web(q, max_results=4)
            except Exception:
                sources = []
        if cdn_infos:
            context_parts.append("已核验的官方 CDN 资源（必须原样写进 <link>/<script>，不能只口头声称使用）：\n" +
                                 WT.cdn_context(cdn_infos))
        if sources:
            context_parts.append("联网检索到的文档摘要：\n" + WT.format_sources(sources, max_chars=1700))
        user_content = message + (("\n\n" + "\n\n".join(context_parts)) if context_parts else "")
        try:
            prompt, n = build_prompt(self.tok, CODE_PROMPT, self.history, user_content,
                                     min(self.args.max_prompt_tokens, 1800))
        except ValueError as exc:
            self.emit_error(emit, str(exc))
            return
        emit("meta", dict(model=self.entry["name"], mode="code", prompt_tokens=n))
        emit("status", dict(text="正在编写并校验代码...", progress=False))

        def on_chunk(chunk, total):
            emit("delta", dict(text=chunk))

        max_new = max(1024, min(3200, self.args.context - n - 64))
        try:
            raw = stream_model(self.server.base_url, prompt, max_new,
                               self.args.temperature, self.args.top_p, self.args.top_k, on_chunk)
        except Exception as exc:
            self.emit_error(emit, f"模型请求失败: {exc}")
            return
        reply = raw.strip() or "抱歉, 本次没有生成有效代码, 请换个问法再试."
        if not raw.strip():
            emit("delta", dict(text=reply))
        if cdn_infos:
            fixed = WT.ensure_cdn_in_code_reply(reply, cdn_infos)
            if fixed != reply:
                reply = fixed
                emit("replace", dict(text=reply))
        check = WT.validate_code_reply(reply)
        repaired = False
        if not check["ok"]:
            emit("status", dict(text="检测到代码语法问题，正在自动修复...", progress=False))
            repair_user = ("以下回答中的代码存在语法或结构问题，请修复并输出完整修复后的回答。\n"
                           "需要修复的问题：\n" + "\n".join("- " + x for x in check["issues"]) +
                           "\n\n原回答：\n" + reply[-6500:])
            try:
                rprompt, rn = build_prompt(self.tok, CODE_PROMPT, [], repair_user, 1800)
                rmax = max(1024, min(3200, self.args.context - rn - 64))
                fixed_raw = stream_model(self.server.base_url, rprompt, rmax, 0.1,
                                         self.args.top_p, self.args.top_k, None)
                fixed = fixed_raw.strip()
                if fixed:
                    if cdn_infos:
                        fixed = WT.ensure_cdn_in_code_reply(fixed, cdn_infos)
                    check2 = WT.validate_code_reply(fixed)
                    if check2["ok"] or len(check2["issues"]) < len(check["issues"]):
                        reply, check, repaired = fixed, check2, True
                        emit("replace", dict(text=reply))
            except Exception:
                pass
        clean_sources = WT.compact_sources(sources, limit=4)
        self._append_turn(message, reply, kind="code", sources=clean_sources)
        emit("done", dict(message=dict(role="assistant", content=reply, kind="code", sources=clean_sources),
                          stats=dict(model=self.entry["name"], mode="code", prompt_tokens=n,
                                     chars=len(reply), checked=check.get("checked", []),
                                     repaired=repaired, issues=check.get("issues", []))))

    def _chat_capability(self, message, emit):
        reply = (
            "可以，分两种方式：\n"
            "1. 对话中生成文件：文档、表格、PPT、网页、压缩包或代码文件都可以生成，点击消息下方的文件卡片即可下载；"
            "如果上一轮是代码，直接说“直接给我文件”即可保存为 .py、.js 等文件。\n"
            "2. 修改本地文件：点击右上角文件夹按钮进入本地文件面板，可以读取、编辑、新建和保存 workspace/work 下的文本文件"
            "（覆盖前会自动生成 .bak 备份），不提供删除或任意路径操作。"
        )
        emit("meta", dict(model=self.entry["name"], mode="encyclopedia", prompt_tokens=0))
        emit("delta", dict(text=reply))
        self._append_turn(message, reply, kind="chat")
        emit("done", dict(message=dict(role="assistant", content=reply, kind="chat"),
                          stats=dict(model=self.entry["name"], mode="encyclopedia", prompt_tokens=0,
                                     chars=len(reply))))

    def _write_spec_to_workspace(self, spec, message=""):
        typ = spec.get("type")
        if typ == "html":
            content = OT._html_document(spec.get("title", ""), spec.get("html", ""))
        elif typ == "md":
            content = spec.get("content", "")
        else:
            raise ValueError("该文件类型不支持直接写入工作区")
        base = Path(spec.get("filename") or ("index.html" if typ == "html" else "note.md")).name
        stem = Path(base).stem
        # The model sometimes echoes the user prompt as the filename; prefer a clean default.
        if message and (stem in message or len(stem) < 2):
            base = ("index.html" if typ == "html" else "note.md")
        rel = base
        target = (self.work_root / rel).resolve()
        if target.exists():
            stem, suffix = Path(rel).stem, Path(rel).suffix
            for i in range(1, 1000):
                cand = f"{stem}_{i}{suffix}"
                if not (self.work_root / cand).exists():
                    rel = cand
                    break
        info = self.work_write(rel, content, overwrite=False, confirm=True)
        return dict(name=Path(info["path"]).name,
                    url="/api/work/download?path=" + urllib.parse.quote(info["path"]),
                    type=typ, size=info["size"],
                    title=spec.get("title") or Path(info["path"]).stem, path=info["path"])

    def _place_artifact_in_workspace(self, item):
        """Copy a previously generated (text) artifact into workspace/work."""
        name = Path(str(item.get("name") or "")).name
        url = str(item.get("url") or "")
        typ = str(item.get("type") or "file")
        suffix = Path(name).suffix.lower()
        if suffix not in TEXT_EXTENSIONS:
            return None
        src = None
        if url.startswith("/outputs/"):
            cand = (OUTPUT_DIR / name).resolve()
            if cand.parent == OUTPUT_DIR.resolve() and cand.is_file():
                src = cand
        if src is None:
            cand = (self.work_root / name).resolve()
            if cand.parent == self.work_root.resolve() and cand.is_file():
                return dict(item, url="/api/work/download?path=" + urllib.parse.quote(name))
        if src is None:
            return None
        try:
            content = src.read_text(encoding="utf8")
        except Exception:
            return None
        try:
            info = self.work_write(name, content, overwrite=True, confirm=True)
        except Exception:
            return None
        return dict(name=Path(info["path"]).name,
                    url="/api/work/download?path=" + urllib.parse.quote(info["path"]),
                    type=typ, size=info["size"],
                    title=item.get("title") or Path(info["path"]).stem,
                    path=info["path"])

    def _chat_office(self, message, office_type, emit):
        explicit = office_type if office_type in ("docx", "pptx", "xlsx", "md", "html", "zip") else None
        move_intent = bool(MOVE_TO_WORK_RE.search(message)) and not re.search(r"新建|创建|生成|写一|写个|做个|做一个", message)
        if wants_previous_file(message) or move_intent:
            files = last_artifact_files(self.history, self.work_root)
            if not files:
                files = code_artifact_from_history(self.history)
            if files:
                placed = None
                if move_intent or wants_workspace_file(message):
                    placed = self._place_artifact_in_workspace(files[0])
                if placed is not None:
                    summary = (f"已放入工作目录：workspace/work/{placed['name']}。"
                               "可在右上角文件夹的本地文件面板中编辑（覆盖会自动备份），点击下方卡片也可下载。")
                    files = [placed]
                else:
                    typ = files[0].get("type") or "file"
                    label = {"docx": "Word 文档", "pptx": "PPT 演示文稿", "xlsx": "Excel 表格",
                             "md": "Markdown 文档", "html": "HTML 页面", "zip": "ZIP 压缩包"}.get(typ, "代码文件")
                    title = files[0].get("title") or files[0].get("name") or "文件"
                    summary = f"刚才生成的{label}《{title}》在这里，点击下方卡片即可下载。"
                emit("meta", dict(model=self.entry["name"], mode="office", prompt_tokens=0,
                                  office_type=files[0].get("type") or typ))
                emit("status", dict(text="已找到刚才生成的文件", progress=False))
                emit("delta", dict(text=summary))
                self._append_turn(message, summary, files=files, kind="office")
                emit("done", dict(message=dict(role="assistant", content=summary, files=files, kind="office"),
                                  stats=dict(model=self.entry["name"], mode="office", prompt_tokens=0,
                                             file_type=files[0].get("type") or "file", chars=len(summary),
                                             reused=True, workspace_file=placed is not None)))
                return
            summary = "目前还没有可下载的文件。请先让我写一段代码或生成文档，再说“直接给我文件”即可下载。"
            emit("meta", dict(model=self.entry["name"], mode="office", prompt_tokens=0))
            emit("delta", dict(text=summary))
            self._append_turn(message, summary, kind="chat")
            emit("done", dict(message=dict(role="assistant", content=summary, kind="chat"),
                              stats=dict(model=self.entry["name"], mode="office", prompt_tokens=0,
                                         chars=len(summary), reused=False)))
            return
        if wants_workspace_file(message) and len(message.strip()) <= 8 and not re.search(r"网页|页面|html|文档|markdown|md|文件名|：|:", message, re.I):
            guidance = ("好的。请告诉我要在工作区创建的内容与文件类型，例如：\n"
                        "- “在工作区写一个自我介绍网页”\n- “在工作区写一份笔记 markdown”\n"
                        "我会生成文件并保存到 workspace/work，消息下方会出现文件卡片。")
            emit("meta", dict(model=self.entry["name"], mode="office", prompt_tokens=0))
            emit("delta", dict(text=guidance))
            self._append_turn(message, guidance, kind="chat")
            emit("done", dict(message=dict(role="assistant", content=guidance, kind="chat"),
                              stats=dict(model=self.entry["name"], mode="office", prompt_tokens=0,
                                         chars=len(guidance))))
            return
        libs = WT.detect_libraries(message)
        cdn_infos = []
        if libs:
            emit("meta", dict(model=self.entry["name"], mode="office", prompt_tokens=0, office_type=office_type))
            emit("status", dict(text="正在核验官方 CDN 资源...", progress=False))
            for lib in libs:
                info = WT.resolve_cdn(lib)
                if info:
                    cdn_infos.append(info)
        user_prompt = message
        if explicit:
            labels = {"docx": "Word 文档", "pptx": "PPT 演示文稿", "xlsx": "Excel 表格",
                      "md": "Markdown 文档", "html": "HTML 页面", "zip": "ZIP 压缩包"}
            user_prompt = message + f"\n\n请生成一份{labels[explicit]}, 只输出 type 为 {explicit} 的 JSON."
        if cdn_infos:
            user_prompt += ("\n\n已核验的官方 CDN 资源（必须在 HTML 的 <link>/<script> 中实际引入，"
                            "不能只在文字中声称使用）：\n" + WT.cdn_context(cdn_infos))
            try:
                doc_results = WT.search_web(" ".join(libs) + " 表单 登录 示例 官方文档", max_results=3)
                if doc_results:
                    user_prompt += "\n\n联网检索摘要：\n" + WT.format_sources(doc_results, max_chars=1300)
            except Exception:
                pass
        try:
            prompt, n = build_prompt(self.tok, OT.OFFICE_SYS_PROMPT, self.history, user_prompt,
                                     min(self.args.max_prompt_tokens, 1800))
        except ValueError as exc:
            self.emit_error(emit, str(exc))
            return
        emit("meta", dict(model=self.entry["name"], mode="office", prompt_tokens=n,
                          office_type=office_type))
        emit("status", dict(text="正在生成办公内容...", progress=True))

        def context_cap(prompt_tokens, want):
            # Leave a small margin for the template's closing tokens.
            return max(512, min(want, self.args.context - prompt_tokens - 64))

        def gen(p, max_new, temp):
            state = {"last": 0, "chars": 0}

            def on_chunk(chunk, total):
                state["chars"] = total
                if total - state["last"] >= 60:
                    state["last"] = total
                    emit("progress", dict(chars=total))

            return stream_model(self.server.base_url, p, max_new, temp, 0.9, 40, on_chunk)

        wants_file = bool(explicit) or is_file_request(message, office_type)

        def code_html_spec(text):
            return spec_from_html_code(message, text, explicit) or spec_from_markdown_code(message, text, explicit)

        try:
            raw = gen(prompt, context_cap(n, self.args.office_max_new), self.args.office_temperature)
        except Exception as exc:
            self.emit_error(emit, f"模型请求失败: {exc}")
            return
        if not raw:
            msg = "抱歉, 本次没有生成有效内容, 请重试."
            emit("delta", dict(text=msg))
            self._append_turn(message, msg, kind="error")
            emit("done", dict(message=dict(role="assistant", content=msg, kind="error"), stats=dict(chars=len(msg))))
            return

        looks_json = raw.lstrip().startswith("{") or raw.lstrip().startswith("```")
        spec = None
        parse_err = None
        recovered_from_code = False
        try:
            spec = OT.parse_spec(raw, allowed_type=explicit)
        except Exception as exc:
            parse_err = str(exc)
        if spec is None:
            spec = code_html_spec(raw)
            if spec is not None:
                recovered_from_code = True

        missing_files = missing_requested_files(message, spec) if spec is not None else []
        if (spec is None and (explicit or looks_json or wants_file)) or missing_files:
            # one stricter retry without history; small models follow JSON rules more reliably fresh
            emit("status", dict(text="正在校正办公文档格式并重试...", progress=True))
            retry_type = explicit or office_type_hint(message)
            labels = {"docx": "Word 文档", "pptx": "PPT 演示文稿", "xlsx": "Excel 表格",
                      "md": "Markdown 文档", "html": "HTML 页面", "zip": "ZIP 压缩包"}
            if retry_type in labels:
                retry_user = message + f"\n\n请生成一份{labels[retry_type]}, 只输出 type 为 {retry_type} 的合法 JSON 对象, 不要代码块或解释."
                if retry_type == "html":
                    retry_user += " 页面保持简洁, 控制在约 120 行 HTML/CSS 内."
                if retry_type == "zip":
                    if missing_files:
                        retry_user += " files 必须包含这些文件名: " + "、".join(missing_files) + "，每个文件正文简洁完整。"
                    retry_user += " 确保 files 数组完整闭合。"
            else:
                retry_user = message + "\n\n请只输出一个合法的 docx/pptx/xlsx/md/html/zip JSON 对象, 不要代码块或解释."
            try:
                retry_prompt, n2 = build_prompt(self.tok, OT.OFFICE_SYS_PROMPT, [], retry_user, 1800)
                raw_retry = gen(retry_prompt, context_cap(n2, self.args.office_max_new), 0.05)
                retry_spec = OT.parse_spec(raw_retry, allowed_type=explicit or (retry_type if retry_type in labels else None))
                retry_recovered = False
                if retry_spec is None:
                    retry_spec = code_html_spec(raw_retry)
                    retry_recovered = retry_spec is not None
                if retry_spec is not None:
                    retry_missing = missing_requested_files(message, retry_spec)
                    if spec is None or len(retry_missing) < len(missing_files):
                        spec = retry_spec
                        raw = raw_retry
                        recovered_from_code = retry_recovered
                        missing_files = retry_missing
            except Exception as exc:
                parse_err = str(exc)

        if spec is not None:
            if spec.get("type") == "html" and cdn_infos:
                spec["html"] = WT.ensure_cdn_in_html(spec.get("html", ""), cdn_infos)
            game_fallback = False
            if spec.get("type") == "html" and WT.looks_like_game(message):
                issues = WT.validate_game_html(spec.get("html", ""))
                if issues:
                    emit("status", dict(text="正在完善游戏交互逻辑...", progress=True))
                    g_user = (message + "\n\n你上一版生成的 HTML 游戏存在以下问题，请重新生成完整单文件游戏并修复全部问题（仍只输出 type 为 html 的合法 JSON，格式与之前一致）：\n"
                              + "\n".join("- " + x for x in issues)
                              + "\n\n硬性要求：单文件完整实现，包含初始化、主循环、键盘控制、得分、游戏结束和重新开始，不要只给片段。")
                    try:
                        gp, gn = build_prompt(self.tok, OT.OFFICE_SYS_PROMPT, [], g_user, min(self.args.max_prompt_tokens, 2600))
                        graw = gen(gp, context_cap(gn, self.args.office_max_new), 0.05)
                        gspec = OT.parse_spec(graw, allowed_type="html")
                        if gspec is None:
                            gspec = code_html_spec(graw)
                        if gspec is not None:
                            if cdn_infos:
                                gspec["html"] = WT.ensure_cdn_in_html(gspec.get("html", ""), cdn_infos)
                            g2 = WT.validate_game_html(gspec.get("html", ""))
                            if len(g2) < len(issues):
                                spec = gspec
                                raw = graw
                                issues = g2
                    except Exception:
                        pass
                if issues and WT.is_snake_request(message):
                    emit("status", dict(text="已切换到内置验证版贪吃蛇引擎...", progress=False))
                    spec["html"] = WT.snake_game_html(spec.get("title") or html_title_from_message(message))
                    game_fallback = True
            if wants_workspace_file(message) and spec.get("type") in ("html", "md"):
                try:
                    wmeta = self._write_spec_to_workspace(spec, message)
                except Exception as exc:
                    msg = "抱歉, 工作区文件写入失败: " + str(exc)[:160]
                    emit("delta", dict(text=msg))
                    self._append_turn(message, msg, kind="error")
                    emit("done", dict(message=dict(role="assistant", content=msg, kind="error"), stats=dict(chars=len(msg))))
                    return
                label = "网页" if spec.get("type") == "html" else "Markdown 文档"
                summary = f"已在工作区创建{label}文件 {wmeta['path']}，点击下方卡片即可下载，或点击右上角文件夹在本地文件面板中打开编辑。"
                files = [wmeta]
                emit("delta", dict(text=summary))
                self._append_turn(message, summary, files=files, kind="office")
                emit("done", dict(message=dict(role="assistant", content=summary, files=files, kind="office"),
                                  stats=dict(model=self.entry["name"], mode="office", prompt_tokens=n,
                                             file_type=wmeta["type"], chars=len(raw),
                                             recovered_from_code=recovered_from_code,
                                             game_fallback=game_fallback, workspace_file=True)))
                return
            try:
                meta = OT.export_spec(spec, outdir=OUTPUT_DIR)
            except Exception as exc:
                msg = "抱歉, 文档文件生成失败, 请检查内容后重试. 原因: " + str(exc)[:120]
                emit("delta", dict(text=msg))
                self._append_turn(message, msg, kind="error")
                emit("done", dict(message=dict(role="assistant", content=msg, kind="error"), stats=dict(chars=len(msg))))
                return
            summary = office_summary(spec, meta)
            files = [meta]
            emit("delta", dict(text=summary))
            self._append_turn(message, summary, files=files, kind="office")
            emit("done", dict(message=dict(role="assistant", content=summary, files=files, kind="office"),
                              stats=dict(model=self.entry["name"], mode="office", prompt_tokens=n,
                                         file_type=meta["type"], chars=len(raw),
                                         recovered_from_code=recovered_from_code,
                                         game_fallback=game_fallback)))
            return

        # not valid JSON: if it looks like plain advice / chat, return it as text
        if not looks_json:
            reply = raw.strip()
            emit("delta", dict(text=reply))
            self._append_turn(message, reply, kind="chat")
            emit("done", dict(message=dict(role="assistant", content=reply, kind="chat"),
                              stats=dict(model=self.entry["name"], mode="office", prompt_tokens=n, chars=len(reply))))
            return

        # broken JSON: surface a concise error with option to inspect raw
        detail = (parse_err or "JSON 格式错误")[:180]
        msg = ("抱歉, 本次未能生成有效的文档文件. 模型输出的 JSON 格式有误, 可以重试或把需求写得更具体.\n\n"
               f"错误信息: {detail}")
        snippet = raw.strip()[:1200]
        emit("delta", dict(text=msg))
        self._append_turn(message, msg, kind="error")
        emit("done", dict(message=dict(role="assistant", content=msg, kind="error", raw_snippet=snippet),
                          stats=dict(model=self.entry["name"], mode="office", prompt_tokens=n, chars=len(raw))))

    def close(self):
        try:
            self.server.stop()
        except Exception:
            pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "OxygenWeb/2.2"
    state = None

    def log_message(self, fmt, *args):
        if getattr(self.server, "verbose", False):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---- helpers ----
    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _serve_file(self, path, ctype=None, download=False, name=None):
        try:
            data = path.read_bytes()
        except OSError:
            self.send_error(404 if not path.exists() else 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if download:
            fn = name or path.name
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(fn))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 20_000_000:
            raise ValueError("invalid body")
        return json.loads(self.rfile.read(n).decode("utf8"))

    def _sse_start(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    # ---- routes ----
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        state = self.state
        try:
            if path in ("/", "/index.html"):
                dist_index = DIST_DIR / "index.html"
                if dist_index.is_file():
                    self._serve_file(dist_index, "text/html; charset=utf-8")
                else:
                    self._serve_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
                return
            if path == "/classic":
                self._serve_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
                return
            if path.startswith("/static/"):
                rel = urllib.parse.unquote(path[len("/static/"):])
                if ".." in rel:
                    self.send_error(404); return
                dist_fp = (DIST_DIR / rel).resolve()
                if dist_fp.is_file() and str(dist_fp).startswith(str(DIST_DIR.resolve())):
                    self._serve_file(dist_fp)
                    return
                fp = (WEB_DIR / rel).resolve()
                if not str(fp).startswith(str(WEB_DIR.resolve())) or not fp.is_file():
                    self.send_error(404); return
                self._serve_file(fp)
                return
            if path.startswith("/outputs/"):
                rel = urllib.parse.unquote(path[len("/outputs/"):])
                if "/" in rel or "\\" in rel or ".." in rel:
                    self.send_error(404); return
                fp = (OUTPUT_DIR / rel).resolve()
                if not str(fp).startswith(str(OUTPUT_DIR.resolve())) or not fp.is_file():
                    self.send_error(404); return
                if fp.suffix.lower() not in (".docx", ".pptx", ".xlsx", ".md", ".html", ".zip",
                                             ".py", ".js", ".ts", ".css", ".json", ".sql", ".sh",
                                             ".txt", ".c", ".cpp", ".java", ".go", ".rs", ".yaml", ".xml"):
                    self.send_error(404); return
                self._serve_file(fp, "application/octet-stream", download=True, name=fp.name)
                return
            if path == "/api/state":
                self._json(state.state_dict()); return
            if path == "/api/history":
                self._json(dict(messages=state.history)); return
            if path in ("/api/work/list", "/api/work/read", "/api/work/download"):
                rel = urllib.parse.parse_qs(parsed.query).get("path", [""])[0]
                try:
                    if path == "/api/work/list":
                        self._json(state.work_list(rel)); return
                    if path == "/api/work/read":
                        self._json(state.work_read(rel)); return
                    fp = state.work_download(rel)
                    self._serve_file(fp, "application/octet-stream", download=True, name=fp.name); return
                except FileNotFoundError as exc:
                    self._json(dict(error=str(exc)), 404); return
                except (ValueError, PermissionError) as exc:
                    self._json(dict(error=str(exc)), 400); return
            if path.startswith("/api/uploads/"):
                fname = urllib.parse.unquote(path[len("/api/uploads/"):])
                fp = MM.upload_path(fname)
                if fp is None:
                    self.send_error(404); return
                self._serve_file(fp, mimetypes.guess_type(fp.name)[0] or "application/octet-stream")
                return
            if path == "/api/health":
                self._json(dict(status="ok" if state.ready else "loading", error=state.last_error)); return
            if path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return
            self.send_error(404)
        except BrokenPipeError:
            pass
        except Exception as exc:
            try:
                self._json(dict(error=str(exc)), 500)
            except Exception:
                pass

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        state = self.state
        try:
            body = self._read_json()
        except Exception as exc:
            self._json(dict(error="请求格式错误"), 400); return
        try:
            if path == "/api/chat":
                self._chat(state, body)
                return
            if path == "/api/uploads":
                try:
                    item = MM.save_image_data_url(body.get("data_url"), body.get("name") or "")
                    self._json(dict(ok=True, item=item))
                except Exception as exc:
                    self._json(dict(ok=False, error=str(exc)), 400)
                return
            if path == "/api/model":
                key = str(body.get("key") or "")
                try:
                    info = state.switch_model(key)
                    self._json(dict(ok=True, state=info))
                except Exception as exc:
                    self._json(dict(ok=False, error=str(exc), state=state.state_dict()), 400)
                return
            if path == "/api/reset":
                info = state.reset()
                self._json(dict(ok=True, state=info)); return
            if path == "/api/memory/note":
                note = str(body.get("note") or "").strip()[:2000]
                if note:
                    with state.lock:
                        state.history.append(dict(role="user", content="请记住: " + note))
                        state.history.append(dict(role="assistant", content="好的, 我记住了: " + note))
                        state.save_history()
                self._json(dict(ok=True, state=state.state_dict())); return
            if path == "/api/work/root":
                try:
                    info = state.set_work_root(body.get("path") or str(WORK_DIR), bool(body.get("confirm")))
                    self._json(dict(ok=True, work=info, state=state.state_dict()))
                except Exception as exc:
                    self._json(dict(ok=False, error=str(exc)), 400)
                return
            if path == "/api/work/write":
                try:
                    info = state.work_write(str(body.get("path") or ""), body.get("content") or "",
                                            bool(body.get("overwrite")), bool(body.get("confirm")))
                    self._json(dict(ok=True, file=info))
                except Exception as exc:
                    self._json(dict(ok=False, error=str(exc)), 400)
                return
            if path == "/api/work/mkdir":
                try:
                    info = state.work_mkdir(str(body.get("path") or ""))
                    self._json(dict(ok=True, dir=info))
                except Exception as exc:
                    self._json(dict(ok=False, error=str(exc)), 400)
                return
            self.send_error(404)
        except BrokenPipeError:
            pass
        except Exception as exc:
            try:
                self._json(dict(error=str(exc)), 500)
            except Exception:
                pass

    def _chat(self, state, body):
        message = str(body.get("message") or "").strip()
        if not message and not body.get("attachments"):
            self._json(dict(error="消息不能为空"), 400); return
        self._sse_start()
        closed = threading.Event()

        def emit(event, data):
            if closed.is_set():
                return
            try:
                payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                self.wfile.write(payload.encode("utf8"))
                self.wfile.flush()
            except Exception:
                closed.set()

        try:
            emit("start", dict(ok=True))
            state.handle_chat(body, emit)
        except Exception as exc:
            emit("error", dict(message=str(exc)))
            try:
                emit("done", dict(message=None, stats={}))
            except Exception:
                pass
        closed.set()


def find_port(host, start, tries=20):
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    raise RuntimeError("找不到空闲端口")


def main(args):
    global OUTPUT_DIR, HISTORY_FILE, SETTINGS_FILE
    if args.outputs:
        OUTPUT_DIR = Path(args.outputs)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    state = AppState(args)
    print("Oxygen Web Agent 正在启动...", flush=True)
    try:
        state.start_current()
    except Exception as exc:
        state.last_error = str(exc)
        print("[web] 模型启动失败:", exc, flush=True)
    port = find_port(args.host, args.port)
    web_url = f"http://{args.host}:{port}"
    try:
        httpd = ThreadingHTTPServer((args.host, port), Handler)
    except OSError as exc:
        state.close()
        raise SystemExit(f"无法启动 Web 服务端口 {port}: {exc}")
    httpd.daemon_threads = True
    httpd.verbose = args.verbose
    Handler.state = state
    print("=" * 62, flush=True)
    print(f"Oxygen 本地办公智能体 Web 版已启动: {web_url}", flush=True)
    print(f"模型: {state.entry['name']}  llama-server: {state.server.base_url or '未启动'}", flush=True)
    print("浏览器会自动打开. 按 Ctrl+C 停止 Web 服务与模型进程.", flush=True)
    print("=" * 62, flush=True)
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(0.6), webbrowser.open(web_url)), daemon=True).start()
    try:
        httpd.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\n正在关闭...", flush=True)
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
        state.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Oxygen local web agent")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--llama-port", type=int, default=18090)
    ap.add_argument("--model", default=None)
    ap.add_argument("--server-bin", default=os.environ.get("OXYGEN_LLAMA_SERVER", "F:/AI/llama.cpp/bin/llama-server.exe"))
    ap.add_argument("--ngl", type=int, default=99)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--context", type=int, default=8192)
    ap.add_argument("--max-new", type=int, default=1024)
    ap.add_argument("--office-max-new", type=int, default=3000)
    ap.add_argument("--max-prompt-tokens", type=int, default=3072)
    ap.add_argument("--max-history-turns", type=int, default=20)
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--office-temperature", type=float, default=0.2)
    ap.add_argument("--top-p", type=float, default=0.9)
    ap.add_argument("--top-k", type=int, default=40)
    ap.add_argument("--outputs", default=None)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    main(args)
