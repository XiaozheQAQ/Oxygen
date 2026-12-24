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
import json
import mimetypes
import os
import re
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

WEB_DIR = WORK / "web"
OUTPUT_DIR = WORK / "outputs"
MEMORY_DIR = WORK / "memory"
HISTORY_FILE = MEMORY_DIR / "web_history.json"
SETTINGS_FILE = MEMORY_DIR / "web_settings.json"
BASE_4B = WORK / "models/student4b"
BASE_17B = WORK / "models/student"
DEFAULT_OFFICE_MODEL = WORK / "exports/oxygen4b_office/gguf/oxygen-4b-office-Q8_0.gguf"


def available_web_models():
    raw = [
        dict(key="office4b", name="Oxygen 4B 办公版 Q8_0",
             path=DEFAULT_OFFICE_MODEL, tokenizer=BASE_4B,
             desc="精调: Word/PPT/Excel 文档生成, 兼顾知识问答", badge="办公"),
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
        out.append(item)
    return out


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
    sheets = len(spec["sheets"])
    rows = sum(len(s.get("rows") or []) for s in spec["sheets"])
    return f"已生成 Excel 表格《{meta['title'] or meta['name']}》, 共 {sheets} 个工作表, {rows} 行数据. 点击下方卡片下载."


def office_type_hint(text):
    t = text.lower()
    if re.search(r"ppt|幻灯片|演示|课件|路演|述职|汇报", t):
        return "pptx"
    if re.search(r"excel|xlsx|表格|台账|报表|统计表|预算表|排期|清单|明细", t):
        return "xlsx"
    if re.search(r"word|docx|文档|报告|通知|方案|纪要|合同|总结|周报|日志|简历|文案", t):
        return "docx"
    return "auto"


def is_file_request(message, office_type):
    if office_type in ("docx", "pptx", "xlsx"):
        return True
    msg = message.strip()
    if re.search(r"怎么|如何|为什么|是什么|有哪些|注意什么|技巧|建议|区别|吗[?？]?$", msg):
        return False
    hint = office_type_hint(msg)
    if hint == "auto":
        return False
    if re.search(r"帮我|请|麻烦|给我|做|制作|生成|创建|写|设计|整理|输出|导出|准备|列一", msg):
        return True
    return False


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
            outputs=[], version="2.1")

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

    def emit_error(self, emit, message):
        emit("error", {"message": message})

    def handle_chat(self, body, emit):
        message = (body.get("message") or "").strip()
        mode = body.get("mode") if body.get("mode") in ("office", "encyclopedia") else "office"
        office_type = body.get("office_type") if body.get("office_type") in ("auto", "docx", "pptx", "xlsx") else "auto"
        if not message:
            raise ValueError("消息不能为空")
        if len(message) > 4000:
            raise ValueError("消息过长, 请控制在 4000 字以内")
        with self.lock:
            if not self.ready:
                raise RuntimeError("模型服务尚未就绪: " + (self.last_error or "启动失败"))
            self.busy = True
            try:
                if mode == "office":
                    self._chat_office(message, office_type, emit)
                else:
                    self._chat_encyclopedia(message, emit)
            finally:
                self.busy = False

    def _append_turn(self, user_text, assistant_text, files=None, kind="chat"):
        msg = dict(role="assistant", content=assistant_text, kind=kind)
        if files:
            msg["files"] = files
        self.history.append(dict(role="user", content=user_text))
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

    def _chat_office(self, message, office_type, emit):
        explicit = office_type if office_type in ("docx", "pptx", "xlsx") else None
        user_prompt = message
        if explicit:
            labels = {"docx": "Word 文档", "pptx": "PPT 演示文稿", "xlsx": "Excel 表格"}
            user_prompt = message + f"\n\n请生成一份{labels[explicit]}, 只输出 type 为 {explicit} 的 JSON."
        try:
            prompt, n = build_prompt(self.tok, OT.OFFICE_SYS_PROMPT, self.history, user_prompt,
                                     min(self.args.max_prompt_tokens, 1800))
        except ValueError as exc:
            self.emit_error(emit, str(exc))
            return
        emit("meta", dict(model=self.entry["name"], mode="office", prompt_tokens=n,
                          office_type=office_type))
        emit("status", dict(text="正在生成办公内容...", progress=True))

        def gen(p, max_new, temp):
            state = {"last": 0, "chars": 0}

            def on_chunk(chunk, total):
                state["chars"] = total
                if total - state["last"] >= 60:
                    state["last"] = total
                    emit("progress", dict(chars=total))

            return stream_model(self.server.base_url, p, max_new, temp, 0.9, 40, on_chunk)

        try:
            raw = gen(prompt, self.args.office_max_new, self.args.office_temperature)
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
        try:
            spec = OT.parse_spec(raw, allowed_type=explicit)
        except Exception as exc:
            parse_err = str(exc)

        wants_file = bool(explicit) or is_file_request(message, office_type)
        if spec is None and (explicit or looks_json or wants_file):
            # one stricter retry without history; small models follow JSON rules more reliably fresh
            emit("status", dict(text="正在校正办公文档格式并重试...", progress=True))
            retry_type = explicit or office_type_hint(message)
            labels = {"docx": "Word 文档", "pptx": "PPT 演示文稿", "xlsx": "Excel 表格"}
            if retry_type in labels:
                retry_user = message + f"\n\n请生成一份{labels[retry_type]}, 只输出 type 为 {retry_type} 的 JSON 对象, 不要代码块或解释."
            else:
                retry_user = message + "\n\n请只输出一个合法的 docx/pptx/xlsx JSON 对象, 不要代码块或解释."
            try:
                retry_prompt, n2 = build_prompt(self.tok, OT.OFFICE_SYS_PROMPT, [], retry_user, 1800)
                raw_retry = gen(retry_prompt, self.args.office_max_new, 0.1)
                spec = OT.parse_spec(raw_retry, allowed_type=explicit or (retry_type if retry_type in labels else None))
                if spec is not None:
                    raw = raw_retry
                elif raw.strip() and not looks_json and not explicit:
                    # original prose answer was an advice reply; keep it for plain-chat fallback below
                    pass
            except Exception as exc:
                parse_err = str(exc)

        if spec is not None:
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
                                         file_type=meta["type"], chars=len(raw))))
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
    server_version = "OxygenWeb/2.1"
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
        if n <= 0 or n > 100000:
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
                self._serve_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
                return
            if path.startswith("/static/"):
                rel = urllib.parse.unquote(path[len("/static/"):])
                if "/" in rel or "\\" in rel or ".." in rel:
                    self.send_error(404); return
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
                if fp.suffix.lower() not in (".docx", ".pptx", ".xlsx"):
                    self.send_error(404); return
                self._serve_file(fp, "application/octet-stream", download=True, name=fp.name)
                return
            if path == "/api/state":
                self._json(state.state_dict()); return
            if path == "/api/history":
                self._json(dict(messages=state.history)); return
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
        if not message:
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
    ap.add_argument("--context", type=int, default=4096)
    ap.add_argument("--max-new", type=int, default=512)
    ap.add_argument("--office-max-new", type=int, default=1800)
    ap.add_argument("--max-prompt-tokens", type=int, default=2048)
    ap.add_argument("--max-history-turns", type=int, default=20)
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--office-temperature", type=float, default=0.25)
    ap.add_argument("--top-p", type=float, default=0.9)
    ap.add_argument("--top-k", type=int, default=40)
    ap.add_argument("--outputs", default=None)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    main(args)
