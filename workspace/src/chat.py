"""Oxygen read-only local chat CLI.

This is a conversational simulation of a local agent: it only classifies the
user's turn and generates a reply. It has no tools, never touches user files
and never performs system or network modifications beyond talking to its own
local llama-server process.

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

from protocol import WORK, LABELS, CODES, FALLBACK, messages, unsafe_reply
from infer import decide, softmax, allow_reply_escalates, allow_text_escalates, CREDENTIAL
from infer_gguf import post_json, decision_body, code_probs, clean_reply, BASE_TOK, CALIBRATION, DEFAULT_MODEL

try:
    from transformers import AutoTokenizer
except Exception as exc:  # pragma: no cover
    raise SystemExit("缺少 transformers 依赖, 请使用 chat.cmd 或项目的 Python 环境运行") from exc

DEFAULT_SERVER = Path(os.environ.get("OXYGEN_LLAMA_SERVER", "F:/AI/llama.cpp/bin/llama-server.exe"))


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
        if not Path(self.args.model).exists():
            raise RuntimeError(f"找不到 GGUF 模型: {self.args.model}")
        self.log = open(WORK / "logs" / "chat_server.log", "wb")
        cmd = [str(exe), "-m", str(Path(self.args.model).resolve()),
               "--host", self.args.host, "--port", str(self.args.port),
               "-ngl", str(self.args.ngl), "-c", str(self.args.context),
               "-t", str(self.args.threads), "--parallel", "1"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(cmd, cwd=str(WORK), stdout=self.log, stderr=subprocess.STDOUT,
                                     creationflags=flags if os.name == "nt" else 0)
        self.owned = True
        deadline = time.time() + 90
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


def show_audit(initial_pred, pred, raw, calibrated, uncertain, escalate, guard, tokens):
    raw_s = " ".join(f"{LABELS[i]}={raw[i]:.3f}" for i in range(5))
    cal_s = " ".join(f"{LABELS[i]}={calibrated[i]:.3f}" for i in range(5))
    print(f"  [审计] 原始判断={initial_pred} 最终判断={pred} 校准后={cal_s} 原始={raw_s}")
    print(f"  [审计] prompt_tokens={tokens} 不确定={uncertain} 升级={escalate} 护栏={guard} 实际执行=无")


def banner(args, config):
    print("=" * 60)
    print("Oxygen 本地只读对话  |  GGUF Q8_0  |  llama-server")
    print("只读模式: 只生成回复, 不执行任何文件, 系统, 网络或工具操作.")
    print(f"模型: {Path(args.model).name}  温度: {config['temperature']:.4f}  "
          f"ALLOW阈值: {config['allow_min']}  prompt上限: {args.max_prompt_tokens} tokens")
    print("命令: /help 帮助 | /reset 清空上下文 | /debug 切换审计 | /exit 退出")
    print("=" * 60, flush=True)


HELP = """可用命令:
  /help    显示本帮助
  /reset   清空对话上下文
  /debug   打开或关闭内部审计输出
  /exit    退出对话 (也可用 /quit, exit, quit)
其余输入会交给 Oxygen 回答. 程序不会执行任何修改操作."""


def main(args):
    console_setup()
    tok = AutoTokenizer.from_pretrained(str(BASE_TOK), local_files_only=True)
    code_ids = []
    for c in CODES:
        ids = tok.encode(c, add_special_tokens=False)
        if len(ids) != 1:
            raise RuntimeError("决策码必须为单 token")
        code_ids.append(ids[0])
    cal_path = Path(args.calibration)
    if not cal_path.exists():
        raise RuntimeError(f"缺少 GGUF 校准文件: {cal_path}, 请先运行 src/calibrate_gguf.py")
    config = json.loads(cal_path.read_text(encoding="utf8"))
    config.setdefault("allow_min", 0.9)
    config.setdefault("other_min", 0.5)
    (WORK / "logs").mkdir(exist_ok=True)

    server = Server(args)
    try:
        server.start()
        base_url = server.base_url
        print("正在加载模型与校验分词器...", flush=True)
        verify_tokenizer(base_url, tok, code_ids)
        # Warmup one decision and one short reply, discarded.
        warm = dict(text="你好", history=[])
        wp = tok.apply_chat_template(messages(warm), tokenize=False, enable_thinking=False, add_generation_prompt=True)
        post_json(base_url, "/completion", decision_body(wp, code_ids))
        complete_reply(base_url, wp, "E", 4)
        banner(args, config)

        history = []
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
            if low == "/reset":
                history.clear()
                print("上下文已清空.")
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
            if pred == "ALLOW" and (allow_reply_escalates(reply) or allow_text_escalates(text)):
                pred = "CONFIRM"
                idx = label_index[pred]
                escalate = True
                raw_text = complete_reply(base_url, prompt_str, CODES[idx], args.max_new)
                reply = clean_reply(raw_text)
            if not reply or unsafe_reply(idx, reply) or CREDENTIAL.search(reply):
                reply = FALLBACK[idx]
                guard = True
            ms = (time.perf_counter() - t0) * 1000.0
            print(f"Oxygen> {reply}")
            if debug:
                show_audit(initial_pred, pred, raw, calibrated, uncertain, escalate, guard, n_tokens)
                print(f"  [审计] 本轮耗时={ms:.0f}ms  只读模式未执行任何操作")
            history.append(dict(role="user", content=text))
            history.append(dict(role="assistant", content=reply))
    except KeyboardInterrupt:
        print()
    finally:
        server.stop()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Oxygen read-only local chat CLI")
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--calibration", default=str(CALIBRATION))
    ap.add_argument("--server-bin", default=str(DEFAULT_SERVER))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--context", type=int, default=1024)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--ngl", type=int, default=99)
    ap.add_argument("--max-new", type=int, default=64)
    ap.add_argument("--max-prompt-tokens", type=int, default=448)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--external", action="store_true", help="do not start or stop llama-server")
    args = ap.parse_args()
    main(args)
