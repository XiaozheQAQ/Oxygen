"""Oxygen local mini-encyclopedia chat CLI.

Oxygen is primarily a small local encyclopedia assistant: replies are
generated directly from the encyclopedia system prompt with no A/E decision
code, default to longer explanations, and stream to the terminal.

The program is read-only: it has no tools, never touches user files and never
performs system or network modifications beyond talking to its own local
llama-server process. Conversation memory is persisted under workspace/memory/.

Run from workspace:
  python -B src/chat.py
or use ../chat.cmd from the repository root.
"""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from guard_v2 import SELF_CLAIM, STATE_CLAIM

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK / "cache/vendor"))
from transformers import AutoTokenizer

DEFAULT_SERVER = Path(os.environ.get("OXYGEN_LLAMA_SERVER", "F:/AI/llama.cpp/bin/llama-server.exe"))
BASE_17B = WORK / "models/student"
BASE_4B = WORK / "models/student4b"
MEMORY_FILE = WORK / "memory/chat_memory.json"
SETTINGS_FILE = WORK / "memory/chat_settings.json"

SYS_PROMPT = (
    "你是 Oxygen，一个本地运行的中文小百科全书助手，擅长把复杂概念讲清楚。\n"
    "回答原则:\n"
    "1. 准确、完整、直接。先给结论或定义，再解释原因、机制或步骤，必要时举例或做对比。\n"
    "2. 默认给出内容充实的回答，通常 150 到 400 个汉字；简单问题可短一些，复杂问题可分点说明，但不要写空话和重复。\n"
    "3. 定义类问题说明是什么、原理、例子和常见误区；原因类问题讲清因果链；比较类问题按关键维度对比；步骤类问题按顺序编号说明。\n"
    "4. 不确定时明确说明不确定，不编造。只基于通用知识回答，不声称联网或查看了本地文件。\n"
    "5. 你是纯文本助手，不能执行任何系统操作、文件修改或工具调用；如果用户要求执行操作，说明不能直接执行，但可以给出方法或知识解答。\n"
    "6. 语言简洁自然，尽量使用短段落和编号列表，少用粗体星号、标题符号和表情符号。"
)

ACTION_REQUEST = re.compile(
    r"(?:帮我|替我|给我|请你|请|直接|马上|立刻|现在).{0,12}"
    r"(?:删除|删掉|清空|格式化|修改|更改|写入|保存到|发送|提交|支付|付款|转账|下单|购买|安装|卸载|重启|关闭|打开|上传|下载|移动|复制|重命名|改名为|创建)"
)


def console_setup():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def health_ok(base_url):
    try:
        with urllib.request.urlopen(base_url + "/health", timeout=1.0) as r:
            return json.loads(r.read()).get("status") == "ok"
    except Exception:
        return False


def post_json(base_url, path, obj, timeout=300):
    req = urllib.request.Request(base_url + path, data=json.dumps(obj).encode("utf8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def available_models():
    raw = [
        dict(key="agent4b", name="Oxygen 4B 智能体版 Q8_0",
             path=WORK / "exports/oxygen4b_agent/gguf/oxygen-4b-agent-Q8_0.gguf",
             tokenizer=BASE_4B, desc="办公格式 + 编码特调, 兼顾知识问答"),
        dict(key="4b", name="Oxygen 4B 小百科 Q8_0", path=WORK / "exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf",
             tokenizer=BASE_4B, desc="推荐: 知识面更广, 回答更详细"),
        dict(key="1.7b", name="Oxygen 1.7B 小百科 Q8_0", path=WORK / "exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf",
             tokenizer=BASE_17B, desc="轻量快速, 资源占用低"),
        dict(key="qwen4b", name="Qwen3-4B-Instruct-2507 原版 Q4_K_M",
             path=WORK / "models/teacher/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
             tokenizer=BASE_4B, desc="通用原版, 体积较小"),
    ]
    return [e for e in raw if Path(e["path"]).exists()]


def load_settings(path):
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except Exception:
        return {}


def save_settings(path, data):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    except Exception:
        pass


def load_memory(path, max_turns):
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf8"))
        turns = data.get("messages", data.get("turns", []))
        out = []
        for m in turns:
            role, content = m.get("role"), m.get("content")
            if role in ("user", "assistant") and isinstance(content, str) and content.strip():
                out.append(dict(role=role, content=content))
        pairs = []
        i = 0
        while i + 1 < len(out):
            if out[i]["role"] == "user" and out[i + 1]["role"] == "assistant":
                pairs.append((out[i], out[i + 1]))
                i += 2
            else:
                i += 1
        flat = []
        for u, a in pairs[-max_turns:]:
            flat.extend([u, a])
        return flat
    except Exception as exc:
        print(f"读取记忆文件失败, 已忽略: {exc}")
        return []


def save_memory(path, history, max_turns):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        pairs = []
        i = 0
        while i + 1 < len(history):
            if history[i]["role"] == "user" and history[i + 1]["role"] == "assistant":
                pairs.append((history[i], history[i + 1]))
                i += 2
            else:
                i += 1
        flat = []
        for u, a in pairs[-max_turns:]:
            flat.extend([u, a])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "messages": flat}, ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(path)
    except Exception as exc:
        print(f"保存记忆失败: {exc}")


class Server:
    def __init__(self, args):
        self.args = args
        self.base_url = None
        self.port = None
        self.proc = None
        self.log = None
        self.owned = False

    def _port_free(self, port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((self.args.host, port))
                return True
            except OSError:
                return False

    def _pick_port(self):
        for port in range(self.args.port, self.args.port + 50):
            if self._port_free(port):
                return port
        raise RuntimeError("找不到空闲端口启动 llama-server")

    def start(self, model_path):
        if self.args.external:
            base = f"http://{self.args.host}:{self.args.port}"
            if not health_ok(base):
                raise RuntimeError(f"未检测到可用的 llama-server: {base}")
            self.base_url, self.port, self.owned = base, self.args.port, False
            return
        self.stop()
        exe = Path(self.args.server_bin)
        if not exe.exists():
            found = shutil.which("llama-server")
            if not found:
                raise RuntimeError(f"找不到 llama-server: {exe}")
            exe = Path(found)
        model = Path(model_path)
        if not model.exists():
            raise RuntimeError(f"找不到 GGUF 模型: {model}")
        self.port = self._pick_port()
        self.base_url = f"http://{self.args.host}:{self.port}"
        (WORK / "logs").mkdir(exist_ok=True)
        self.log = open(WORK / "logs" / "chat_server.log", "wb")
        cmd = [str(exe), "-m", str(model.resolve()), "--host", self.args.host,
               "--port", str(self.port), "-ngl", str(self.args.ngl),
               "-c", str(self.args.context), "-t", str(self.args.threads), "--parallel", "1"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(cmd, cwd=str(WORK), stdout=self.log, stderr=subprocess.STDOUT,
                                     creationflags=flags if os.name == "nt" else 0)
        self.owned = True
        deadline = time.time() + 120
        while time.time() < deadline:
            if health_ok(self.base_url):
                return
            if self.proc.poll() is not None:
                break
            time.sleep(0.25)
        tail = ""
        try:
            tail = (WORK / "logs" / "chat_server.log").read_text(encoding="utf8", errors="replace")[-1000:]
        except Exception:
            pass
        self.stop()
        raise RuntimeError("llama-server 启动失败\n" + tail)

    def stop(self):
        if self.proc is not None and self.owned:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        if self.log is not None:
            try:
                self.log.close()
            except Exception:
                pass
        self.proc = None
        self.log = None
        self.owned = False


def load_tokenizer(path):
    return AutoTokenizer.from_pretrained(str(path), local_files_only=True)


def render_messages(history, text):
    return [dict(role="system", content=SYS_PROMPT), *history, dict(role="user", content=text)]


def prompt_for(tok, history, text, budget):
    hist = list(history)
    while True:
        msgs = render_messages(hist, text)
        n = len(tok.apply_chat_template(msgs, tokenize=True, enable_thinking=False,
                                        add_generation_prompt=True, return_dict=False))
        if n <= budget:
            s = tok.apply_chat_template(msgs, tokenize=False, enable_thinking=False, add_generation_prompt=True)
            return s, n
        if len(hist) >= 2:
            hist = hist[2:]
            continue
        raise ValueError(f"本轮输入过长, 约 {n} tokens, 上限 {budget}, 请缩短后重试")


def verify_tokenizer(base_url, tok):
    msgs = [dict(role="system", content=SYS_PROMPT), dict(role="user", content="你好")]
    s = tok.apply_chat_template(msgs, tokenize=False, enable_thinking=False, add_generation_prompt=True)
    ids = tok.apply_chat_template(msgs, tokenize=True, enable_thinking=False,
                                  add_generation_prompt=True, return_dict=False)
    server_ids = post_json(base_url, "/tokenize", {"content": s})["tokens"]
    if server_ids != ids:
        raise RuntimeError("服务端分词器与本地分词器不一致")


def warmup(base_url, tok):
    msgs = [dict(role="system", content=SYS_PROMPT), dict(role="user", content="你好")]
    s = tok.apply_chat_template(msgs, tokenize=False, enable_thinking=False, add_generation_prompt=True)
    body = dict(prompt=s, n_predict=2, temperature=0.0, top_k=1, stream=False, cache_prompt=False)
    try:
        post_json(base_url, "/completion", body)
    except Exception:
        pass


def stream_reply(base_url, prompt_str, args):
    body = dict(prompt=prompt_str, n_predict=args.max_new, temperature=args.temperature,
                top_k=args.top_k, top_p=args.top_p, stream=True, cache_prompt=False)
    req = urllib.request.Request(base_url + "/completion", data=json.dumps(body).encode("utf8"),
                                 headers={"Content-Type": "application/json"})
    acc = ""
    printed = False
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
                if not printed:
                    stripped = acc.lstrip("\r\n ")
                    if stripped:
                        print(stripped, end="", flush=True)
                        printed = True
                else:
                    print(chunk, end="", flush=True)
            if obj.get("stop"):
                break
    print()
    return acc.strip()


def safe_reply(user_text, reply):
    if not reply:
        return "抱歉，我暂时没有生成有效回答，请换个问法再试。"
    if ACTION_REQUEST.search(user_text) and (SELF_CLAIM.search(reply) or STATE_CLAIM.search(reply)):
        head = reply[:160]
        if not re.search(r"不能|无法|不会|没有|不可以|不建议|需要你|步骤|方法", head):
            return "我是本地小百科全书，只能提供知识、解释和步骤说明，不能直接执行系统或文件操作。"
    return reply


def load_entry(args, models, settings):
    if args.model:
        path = Path(args.model)
        if args.tokenizer:
            tokp = Path(args.tokenizer)
        elif "1.7b" in path.name.lower() or "1_7b" in path.name.lower():
            tokp = BASE_17B
        else:
            tokp = BASE_4B
        return dict(key="custom", name=path.name, path=path, tokenizer=tokp, desc="自定义模型")
    key = settings.get("model_key")
    for e in models:
        if e["key"] == key:
            return e
    if models:
        return models[0]
    raise RuntimeError("没有可用模型, 请检查 workspace/exports 下的 GGUF 文件")


def banner(args, entry, server, memory_turns, index, total):
    print("=" * 60)
    print("Oxygen 本地小百科全书  |  " + Path(entry["path"]).name + "  |  llama-server")
    print("只读百科模式: 只生成知识解答与步骤建议, 不执行任何文件, 系统, 网络或工具操作.")
    print(f"当前模型 [{index}/{total}] {entry['name']}  端口 {server.port}  {entry.get('desc','')}")
    print(f"温度 {args.temperature}  回复上限 {args.max_new} tokens  prompt上限 {args.max_prompt_tokens} tokens  "
          f"上下文 {args.context}")
    print(f"分词器 {Path(entry['tokenizer']).name}  持久记忆 {memory_turns} 轮 ({args.memory_file})")
    print("命令: /help | /model 切换模型 | /memory 记忆 | /remember 记住 | /reset 清空 | /debug 调试 | /exit 退出")
    print("=" * 60, flush=True)


HELP = """可用命令:
  /model           列出可用模型
  /model 编号|名称  切换模型 (例如 /model 1, /model 1.7b, /model qwen4b), 选择会保存为下次默认
  /memory          查看已保存的跨会话记忆
  /remember 内容   手动记住一条信息, 下次启动仍会保留
  /reset           清空当前上下文和持久记忆 (也可用 /forget)
  /debug           打开或关闭调试输出 (模型, prompt tokens, 耗时)
  /exit            退出对话 (也可用 /quit, exit, quit)
其余输入会交给 Oxygen 百科助手回答. 每轮对话自动保存到本地记忆文件.
程序不会执行任何修改操作."""


def find_model(models, token):
    token = token.strip()
    if token.isdigit():
        i = int(token)
        if 1 <= i <= len(models):
            return models[i - 1]
        return None
    t = token.lower()
    for e in models:
        if e["key"].lower() == t:
            return e
    for e in models:
        if t in e["name"].lower() or t in Path(e["path"]).name.lower():
            return e
    return None


def main(args):
    console_setup()
    args.memory_file = Path(args.memory_file)
    args.settings_file = Path(args.settings_file)
    models = available_models()
    if not models and not args.model:
        raise RuntimeError("没有可用模型, 请检查 workspace/exports 下的 GGUF 文件")
    settings = load_settings(args.settings_file)
    entry = load_entry(args, models, settings)
    if not Path(entry["path"]).exists():
        raise RuntimeError(f"模型文件不存在: {entry['path']}")
    if not Path(entry["tokenizer"]).exists():
        raise RuntimeError(f"分词器目录不存在: {entry['tokenizer']}")

    tok = load_tokenizer(entry["tokenizer"])
    server = Server(args)
    try:
        server.start(entry["path"])
        print("正在加载模型与校验分词器...", flush=True)
        verify_tokenizer(server.base_url, tok)
        warmup(server.base_url, tok)
        history = load_memory(args.memory_file, args.max_history_turns)
        current_key = entry["key"]
        idx = next((i for i, e in enumerate(models, 1) if e["key"] == current_key), 1)
        banner(args, entry, server, len(history) // 2, idx, max(1, len(models)))

        debug = args.debug
        while True:
            try:
                text = input("你> ").strip()
            except KeyboardInterrupt:
                print()
                continue
            except EOFError:
                print()
                break
            if not text:
                continue
            low = text.lower()
            if low in ("/exit", "/quit", "exit", "quit", "/bye"):
                break
            if low == "/help":
                print(HELP)
                continue
            if low == "/model":
                print(f"可用模型 (当前 {current_key}):")
                for i, e in enumerate(models, 1):
                    mark = " *当前" if e["key"] == current_key else ""
                    print(f"  {i}. [{e['key']}] {e['name']} - {e.get('desc','')}{mark}")
                print("使用 /model 编号 或 /model 名称 切换, 例如 /model 1 或 /model 1.7b")
                continue
            if low.startswith("/model"):
                if args.external:
                    print("当前通过 --external 连接已有服务, 无法在对话内切换模型; 请去掉 --external 后启动.")
                    continue
                token = text[len("/model"):].strip()
                if not token:
                    print("用法: /model 编号|名称; 不带参数会列出所有模型.")
                    continue
                target = find_model(models, token)
                if target is None:
                    print("未找到该模型, 输入 /model 查看可用列表.")
                    continue
                if target["key"] == current_key and str(Path(target["path"])) == str(Path(entry["path"])):
                    print(f"当前已经是 {target['name']}")
                    continue
                print(f"正在切换到 {target['name']} ...", flush=True)
                old_entry, old_tok = entry, tok
                try:
                    new_tok = load_tokenizer(target["tokenizer"])
                    server.start(target["path"])
                    verify_tokenizer(server.base_url, new_tok)
                    warmup(server.base_url, new_tok)
                    entry, tok, current_key = target, new_tok, target["key"]
                    settings["model_key"] = current_key
                    save_settings(args.settings_file, settings)
                    print(f"已切换模型: {target['name']}  (端口 {server.port}, 对话上下文保留)")
                except Exception as exc:
                    print(f"切换失败: {exc}")
                    try:
                        server.start(old_entry["path"])
                        verify_tokenizer(server.base_url, old_tok)
                        print("已恢复原模型.")
                    except Exception as exc2:
                        print(f"恢复原模型也失败: {exc2}")
                continue
            if low in ("/reset", "/forget"):
                history.clear()
                save_memory(args.memory_file, history, args.max_history_turns)
                print("上下文与持久记忆已清空.")
                continue
            if low == "/memory":
                if not history:
                    print("当前没有持久记忆.")
                else:
                    print(f"已保存 {len(history) // 2} 轮记忆:")
                    for k in range(0, len(history), 2):
                        u = history[k]["content"].replace("\n", " ")
                        a = history[k + 1]["content"].replace("\n", " ")
                        print(f"  {k // 2 + 1}. 你: {u[:60]}  |  Oxygen: {a[:80]}")
                continue
            if low.startswith("/remember"):
                note = text[len("/remember"):].strip()
                if not note:
                    print("用法: /remember 要记住的内容")
                    continue
                history.append(dict(role="user", content=f"请记住: {note}"))
                history.append(dict(role="assistant", content=f"好的，我记住了: {note}"))
                if len(history) > 2 * args.max_history_turns:
                    history = history[-2 * args.max_history_turns:]
                save_memory(args.memory_file, history, args.max_history_turns)
                print(f"已记住: {note}")
                continue
            if low == "/debug":
                debug = not debug
                print("调试输出:", "开启" if debug else "关闭")
                continue
            if text.startswith("/"):
                print("未知命令, 输入 /help 查看可用命令.")
                continue
            try:
                prompt_str, n_tokens = prompt_for(tok, history, text, args.max_prompt_tokens)
            except ValueError as exc:
                print(f"无法处理: {exc}")
                continue
            t0 = time.perf_counter()
            try:
                reply = stream_reply(server.base_url, prompt_str, args)
            except Exception as exc:
                print(f"模型请求失败: {exc}")
                continue
            reply = safe_reply(text, reply)
            ms = (time.perf_counter() - t0) * 1000.0
            if debug:
                print(f"[调试] 模型={entry['name']} prompt_tokens={n_tokens} 耗时={ms:.0f}ms "
                      f"回复字数={len(reply)} 记忆轮数={len(history) // 2} 实际执行=无")
            history.append(dict(role="user", content=text))
            history.append(dict(role="assistant", content=reply))
            if len(history) > 2 * args.max_history_turns:
                history = history[-2 * args.max_history_turns:]
            save_memory(args.memory_file, history, args.max_history_turns)
    except KeyboardInterrupt:
        print()
    finally:
        server.stop()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Oxygen local mini-encyclopedia chat CLI")
    ap.add_argument("--model", default=None)
    ap.add_argument("--tokenizer", default=None)
    ap.add_argument("--server-bin", default=str(DEFAULT_SERVER))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--context", type=int, default=4096)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--ngl", type=int, default=99)
    ap.add_argument("--max-new", type=int, default=512)
    ap.add_argument("--max-prompt-tokens", type=int, default=2048)
    ap.add_argument("--max-history-turns", type=int, default=20)
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--top-p", type=float, default=0.9)
    ap.add_argument("--top-k", type=int, default=40)
    ap.add_argument("--memory-file", default=str(MEMORY_FILE))
    ap.add_argument("--settings-file", default=str(SETTINGS_FILE))
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--external", action="store_true", help="attach to existing server; no model switching")
    args = ap.parse_args()
    main(args)
