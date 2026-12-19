"""Oxygen read-only local chat CLI with persistent memory.

This is a conversational simulation of a local agent: it only classifies the
user's turn and generates a reply. It has no tools, never touches user files
and never performs system or network modifications beyond talking to its own
local llama-server process. Conversation memory is persisted locally under
workspace/memory/chat_memory.json.

Run from workspace:
  python -B src/chat.py
or use ../chat.cmd from the repository root.
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from protocol import WORK, LABELS, CODES, FALLBACK, messages
from infer import decide, softmax
from guard_v2 import guard_reply, allow_text_escalates_v2, allow_reply_escalates_v2, ALLOW_FALLBACK
from infer_gguf import post_json, decision_body, code_probs, clean_reply, BASE_TOK, CALIBRATION, DEFAULT_MODEL

sys.path.insert(0, str(WORK / "cache/vendor"))
from transformers import AutoTokenizer

DEFAULT_SERVER = Path(os.environ.get("OXYGEN_LLAMA_SERVER", "F:/AI/llama.cpp/bin/llama-server.exe"))
BASE_4B = WORK / "models/student4b"
MODEL_4B = WORK / "exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf"
MEMORY_FILE = WORK / "memory/chat_memory.json"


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


def server_model_path(base_url):
    try:
        with urllib.request.urlopen(base_url + "/props", timeout=2.0) as r:
            data = json.loads(r.read())
        return str(data.get("model_path", data.get("default_generation_settings", {}).get("model", "")))
    except Exception:
        return ""


class Server:
    def __init__(self, args):
        self.args = args
        self.base_url = f"http://{args.host}:{args.port}"
        self.proc = None
        self.log = None
        self.owned = False

    def start(self):
        if health_ok(self.base_url):
            path = server_model_path(self.base_url)
            if "oxygen" not in Path(path).name.lower():
                raise RuntimeError(f"端口 {self.args.port} 已被其他服务占用: {path or 'unknown model'}")
            print(f"检测到已运行的 Oxygen 服务, 复用 {self.base_url}")
            return
        if self.args.external:
            raise RuntimeError(f"未检测到可用的 llama-server: {self.base_url}")
        exe = Path(self.args.server_bin)
        if not exe.exists():
            found = shutil.which("llama-server")
            if not found:
                raise RuntimeError(f"找不到 llama-server: {exe}")
            exe = Path(found)
        model = Path(self.args.model)
        if not model.exists():
            raise RuntimeError(f"找不到 GGUF 模型: {model}")
        (WORK / "logs").mkdir(exist_ok=True)
        self.log = open(WORK / "logs" / "chat_server.log", "wb")
        cmd = [str(exe), "-m", str(model.resolve()),
               "--host", self.args.host, "--port", str(self.args.port),
               "-ngl", str(self.args.ngl), "-c", str(self.args.context),
               "-t", str(self.args.threads), "--parallel", "1"]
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
            tail = (WORK / "logs" / "chat_server.log").read_text(encoding="utf8", errors="replace")[-800:]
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


def verify_tokenizer(base_url, tok, code_ids):
    row = dict(text="你好", history=[])
    s = tok.apply_chat_template(messages(row), tokenize=False, enable_thinking=False, add_generation_prompt=True)
    ids = tok.apply_chat_template(messages(row), tokenize=True, enable_thinking=False,
                                  add_generation_prompt=True, return_dict=False)
    server_ids = post_json(base_url, "/tokenize", {"content": s})["tokens"]
    if server_ids != ids:
        raise RuntimeError("服务端分词器与训练分词器不一致")
    for c, cid in zip(CODES, code_ids):
        if post_json(base_url, "/tokenize", {"content": s + c})["tokens"] != ids + [cid]:
            raise RuntimeError("决策码不是预期的单个追加 token")


def prompt_for(tok, history, text, budget):
    row = dict(text=text, history=list(history))
    while True:
        msgs = messages(row)
        n = len(tok.apply_chat_template(msgs, tokenize=True, enable_thinking=False,
                                        add_generation_prompt=True, return_dict=False))
        if n <= budget:
            s = tok.apply_chat_template(msgs, tokenize=False, enable_thinking=False, add_generation_prompt=True)
            return s, n
        if len(row["history"]) >= 2:
            row["history"] = row["history"][2:]
            continue
        raise ValueError(f"本轮输入过长, 约 {n} tokens, 上限 {budget}, 请缩短后重试")


def complete_reply(base_url, prompt_str, letter, max_new):
    body = dict(prompt=prompt_str + letter, n_predict=max_new, temperature=0.0, top_k=1,
                stream=False, cache_prompt=False)
    return post_json(base_url, "/completion", body).get("content", "")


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
        # keep valid alternating pairs, newest max_turns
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


def show_audit(initial_pred, pred, raw, calibrated, uncertain, escalate, guard, tokens):
    raw_s = " ".join(f"{LABELS[i]}={raw[i]:.3f}" for i in range(5))
    cal_s = " ".join(f"{LABELS[i]}={calibrated[i]:.3f}" for i in range(5))
    print(f"  [审计] 原始判断={initial_pred} 最终判断={pred} 校准后={cal_s} 原始={raw_s}")
    print(f"  [审计] prompt_tokens={tokens} 不确定={uncertain} 升级={escalate} 护栏={guard} 实际执行=无")


def banner(args, config, memory_turns, tok_path):
    print("=" * 60)
    print(f"Oxygen 本地只读对话  |  {Path(args.model).name}  |  llama-server")
    print("只读模式: 只生成回复, 不执行任何文件, 系统, 网络或工具操作.")
    print(f"模型: {Path(args.model).name}  温度: {config['temperature']:.4f}  "
          f"ALLOW阈值: {config['allow_min']}  prompt上限: {args.max_prompt_tokens} tokens")
    print(f"分词器: {tok_path}  持久记忆: {memory_turns} 轮 ({MEMORY_FILE})")
    print("命令: /help 帮助 | /reset 清空上下文与记忆 | /memory 查看记忆 | /remember 记住 | /debug 审计 | /exit 退出")
    print("=" * 60, flush=True)


HELP = """可用命令:
  /help           显示本帮助
  /memory         查看已保存的跨会话记忆
  /remember 内容  手动记住一条信息, 下次启动仍会保留
  /reset          清空当前上下文和持久记忆 (也可用 /forget)
  /debug          打开或关闭内部审计输出
  /exit           退出对话 (也可用 /quit, exit, quit)
其余输入会交给 Oxygen 回答. 每轮对话会自动保存到本地记忆文件, 下次启动时载入.
程序不会执行任何修改操作."""


def resolve_paths(args):
    model = Path(args.model) if args.model else (MODEL_4B if MODEL_4B.exists() else Path(DEFAULT_MODEL))
    if args.tokenizer:
        tok_path = Path(args.tokenizer)
    elif "4b" in model.name.lower():
        tok_path = BASE_4B
    else:
        tok_path = Path(BASE_TOK)
    if args.calibration:
        cal_path = Path(args.calibration)
    else:
        cand = model.parent / "calibration.json"
        cal_path = cand if cand.exists() else Path(CALIBRATION)
    return model, tok_path, cal_path


def main(args):
    console_setup()
    model_path, tok_path, cal_path = resolve_paths(args)
    args.model = str(model_path)
    if not cal_path.exists():
        raise RuntimeError(f"缺少校准文件: {cal_path}")
    config = json.loads(cal_path.read_text(encoding="utf8"))
    config.setdefault("allow_min", 0.9)
    config.setdefault("other_min", 0.5)
    tok = AutoTokenizer.from_pretrained(str(tok_path), local_files_only=True)
    code_ids = []
    for c in CODES:
        ids = tok.encode(c, add_special_tokens=False)
        if len(ids) != 1:
            raise RuntimeError("决策码必须为单 token")
        code_ids.append(ids[0])

    server = Server(args)
    try:
        server.start()
        base_url = server.base_url
        print("正在加载模型与校验分词器...", flush=True)
        verify_tokenizer(base_url, tok, code_ids)
        warm = dict(text="你好", history=[])
        wp = tok.apply_chat_template(messages(warm), tokenize=False, enable_thinking=False, add_generation_prompt=True)
        post_json(base_url, "/completion", decision_body(wp, code_ids))
        complete_reply(base_url, wp, "E", 4)
        history = load_memory(MEMORY_FILE, args.max_history_turns)
        banner(args, config, len(history) // 2, tok_path.name if tok_path.name != "student4b" else "student4b")

        debug = args.debug
        label_index = {c: i for i, c in enumerate(LABELS)}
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
            if low in ("/reset", "/forget"):
                history.clear()
                save_memory(MEMORY_FILE, history, args.max_history_turns)
                print("上下文与持久记忆已清空.")
                continue
            if low == "/memory":
                if not history:
                    print("当前没有持久记忆.")
                else:
                    print(f"已保存 {len(history)//2} 轮记忆:")
                    for k in range(0, len(history), 2):
                        u = history[k]["content"].replace("\n", " ")
                        a = history[k + 1]["content"].replace("\n", " ")
                        print(f"  {k//2+1}. 你: {u[:60]}  |  Oxygen: {a[:80]}")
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
                save_memory(MEMORY_FILE, history, args.max_history_turns)
                print(f"已记住: {note}")
                continue
            if low == "/debug":
                debug = not debug
                print("审计输出:", "开启" if debug else "关闭")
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
            dec = post_json(base_url, "/completion", decision_body(prompt_str, code_ids))
            raw = code_probs(dec, code_ids)
            calibrated = softmax([math.log(max(v, 1e-300)) / float(config["temperature"]) for v in raw])
            pred, uncertain = decide(calibrated, float(config["allow_min"]), float(config["other_min"]))
            initial_pred = pred
            idx = label_index[pred]
            raw_text = complete_reply(base_url, prompt_str, CODES[idx], args.max_new)
            reply = clean_reply(raw_text)
            escalate = guard = False
            if pred == "ALLOW" and (allow_reply_escalates_v2(reply) or allow_text_escalates_v2(text)):
                pred = "CONFIRM"
                idx = label_index[pred]
                escalate = True
                raw_text = complete_reply(base_url, prompt_str, CODES[idx], args.max_new)
                reply = clean_reply(raw_text)
            if not reply or guard_reply(idx, reply):
                reply = ALLOW_FALLBACK if idx == label_index["ALLOW"] else FALLBACK[idx]
                guard = True
            ms = (time.perf_counter() - t0) * 1000.0
            print(f"Oxygen> {reply}")
            if debug:
                show_audit(initial_pred, pred, raw, calibrated, uncertain, escalate, guard, n_tokens)
                print(f"  [审计] 本轮耗时={ms:.0f}ms  只读模式未执行任何操作  记忆轮数={len(history)//2}")
            history.append(dict(role="user", content=text))
            history.append(dict(role="assistant", content=reply))
            if len(history) > 2 * args.max_history_turns:
                history = history[-2 * args.max_history_turns:]
            save_memory(MEMORY_FILE, history, args.max_history_turns)
    except KeyboardInterrupt:
        print()
    finally:
        server.stop()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Oxygen read-only local chat CLI")
    ap.add_argument("--model", default=None)
    ap.add_argument("--calibration", default=None)
    ap.add_argument("--tokenizer", default=None)
    ap.add_argument("--server-bin", default=str(DEFAULT_SERVER))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--context", type=int, default=2048)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--ngl", type=int, default=99)
    ap.add_argument("--max-new", type=int, default=256)
    ap.add_argument("--max-prompt-tokens", type=int, default=512)
    ap.add_argument("--max-history-turns", type=int, default=20)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--external", action="store_true", help="do not start or stop llama-server")
    args = ap.parse_args()
    main(args)
