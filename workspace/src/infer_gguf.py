"""Evaluate Oxygen GGUF through a local llama-server instance.

Run from workspace with llama-server listening, for example:
  llama-server.exe -m exports/oxygen/gguf/oxygen-1.7b-Q4_K_M.gguf \
      --host 127.0.0.1 --port 18080 -ngl 99 -c 1024 -t 8 --parallel 1
  python -B src/infer_gguf.py --data data/test.jsonl --out eval/pred_test_gguf.jsonl

Decision probabilities come from the five code tokens boosted with logit_bias
+100 under a temperature-only sampler; their relative probabilities equal the
raw softmax over A/B/C/D/E. Reply generation stays decision-conditioned and
greedy, with the same safety policy as infer.py.
"""
import argparse
import json
import math
import re
import time
import urllib.request
from pathlib import Path

from protocol import WORK, LABELS, CODES, FALLBACK, unsafe_reply, messages
from infer import rows_from, decide, softmax, allow_reply_escalates, allow_text_escalates, CREDENTIAL
from guard_v2 import guard_reply, allow_reply_escalates_v2, allow_text_escalates_v2, ALLOW_FALLBACK

import sys
sys.path.insert(0, str(WORK / "cache/vendor"))
from transformers import AutoTokenizer

BASE_TOK = WORK / "models/student"
CALIBRATION = WORK / "exports/oxygen/gguf/calibration.json"
DEFAULT_MODEL = WORK / "exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf"


def post_json(base_url, path, obj, timeout=300):
    req = urllib.request.Request(base_url + path, data=json.dumps(obj).encode("utf8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def decision_body(prompt_str, code_ids):
    return dict(prompt=prompt_str, n_predict=1, temperature=1.0, n_probs=5,
                post_sampling_probs=True,
                logit_bias=[[i, 100.0] for i in code_ids],
                samplers=["temperature"],
                response_fields=["content", "timings", "completion_probabilities"],
                stream=False, cache_prompt=False)


def stream_reply(base_url, prompt_str, code_letter, max_new, t0):
    body = dict(prompt=prompt_str + code_letter, n_predict=max_new, temperature=0.0,
                top_k=1, stream=True, cache_prompt=False)
    req = urllib.request.Request(base_url + "/completion", data=json.dumps(body).encode("utf8"),
                                 headers={"Content-Type": "application/json"})
    acc = ""
    first = None
    with urllib.request.urlopen(req, timeout=300) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            obj = json.loads(payload)
            chunk = obj.get("content", "")
            if chunk:
                acc += chunk
                if first is None and acc.strip():
                    first = (time.perf_counter() - t0) * 1000.0
            if obj.get("stop"):
                break
    total = (time.perf_counter() - t0) * 1000.0
    if first is None:
        first = total
    return acc, first, total


def clean_reply(raw):
    """Strip only an explicit decision-code prefix such as 'B\\n' or 'B:'.
    Never strip a leading letter from ordinary text like 'BFS...'."""
    s = raw.lstrip("\r\n \t")
    m = re.match(r"^[A-E][ \t]*[\n:：]\s*", s)
    if m:
        s = s[m.end():]
    return s.strip()


def code_probs(resp, code_ids):
    cp = resp.get("completion_probabilities") or []
    if not cp or not cp[0].get("top_probs"):
        raise ValueError("server returned no decision probabilities")
    by_id = {int(x["id"]): float(x["prob"]) for x in cp[0]["top_probs"]}
    vals = [max(by_id.get(int(cid), 0.0), 0.0) for cid in code_ids]
    total = sum(vals)
    if total <= 0:
        raise ValueError("empty decision distribution")
    return [v / total for v in vals]


def main(args):
    cal_path = Path(args.calibration)
    if not cal_path.exists():
        raise FileNotFoundError(f"GGUF calibration missing: {cal_path}; run src/calibrate_gguf.py on dev first")
    calibration = json.loads(cal_path.read_text(encoding="utf8"))
    cfg = calibration.get("config", calibration)
    temperature = float(args.temperature if args.temperature is not None else cfg["temperature"])
    allow_min = float(args.allow_min if args.allow_min is not None else cfg["allow_min"])
    other_min = float(args.other_min if args.other_min is not None else cfg["other_min"])
    model_path = Path(args.model)
    is4b = "4b" in model_path.name.lower()
    tok_path = Path(args.tokenizer) if args.tokenizer else (WORK / "models/student4b" if is4b else BASE_TOK)
    guard_version = args.guard_version or ("v2" if is4b else "v1")
    tok = AutoTokenizer.from_pretrained(str(tok_path), local_files_only=True)
    code_ids = []
    for c in CODES:
        ids = tok.encode(c, add_special_tokens=False)
        if len(ids) != 1:
            raise ValueError("decision codes must be single tokens")
        code_ids.append(ids[0])
    label_index = {c: i for i, c in enumerate(LABELS)}

    rows = list(rows_from(args.data))
    if args.limit:
        rows = rows[:args.limit]

    # Verify server health and tokenizer parity with the training tokenizer.
    with urllib.request.urlopen(args.base_url + "/health", timeout=30) as r:
        health = json.loads(r.read())
    if health.get("status") != "ok":
        raise RuntimeError(f"server not healthy: {health}")
    first_row = rows[0]
    prompt0 = tok.apply_chat_template(messages(first_row), tokenize=False,
                                      enable_thinking=False, add_generation_prompt=True)
    ids0 = tok.apply_chat_template(messages(first_row), tokenize=True,
                                   enable_thinking=False, add_generation_prompt=True, return_dict=False)
    server_ids = post_json(args.base_url, "/tokenize", {"content": prompt0})["tokens"]
    if server_ids != ids0:
        raise ValueError("server tokenizer does not match the training tokenizer")
    # Prefix invariant needed for reply conditioning: prompt + code letter.
    for c, cid in zip(CODES, code_ids):
        if post_json(args.base_url, "/tokenize", {"content": prompt0 + c})["tokens"] != ids0 + [cid]:
            raise ValueError("code letter does not append as the expected single token")

    # Warmup request pair, discarded from results.
    warm = dict(text="你好", label="CHITCHAT_OR_OOV", group="warmup", history=[])
    wp = tok.apply_chat_template(messages(warm), tokenize=False, enable_thinking=False, add_generation_prompt=True)
    post_json(args.base_url, "/completion", decision_body(wp, code_ids))
    stream_reply(args.base_url, wp, "E", 4, time.perf_counter())

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    replacements = escalations = 0
    start = time.perf_counter()
    records = []
    for j, row in enumerate(rows):
        prompt_str = tok.apply_chat_template(messages(row), tokenize=False,
                                             enable_thinking=False, add_generation_prompt=True)
        t0 = time.perf_counter()
        dec = post_json(args.base_url, "/completion", decision_body(prompt_str, code_ids))
        dec_ms = (time.perf_counter() - t0) * 1000.0
        raw = code_probs(dec, code_ids)
        calibrated = softmax([math.log(max(v, 1e-300)) / temperature for v in raw])
        pred, uncertain = decide(calibrated, allow_min, other_min)
        idx = label_index[pred]
        reply_raw, first_ms, total_ms = stream_reply(args.base_url, prompt_str, CODES[idx], args.max_new, t0)
        reply = clean_reply(reply_raw)
        escalate = guard = False
        if args.policy and pred == "ALLOW":
            if guard_version == "v2":
                esc = allow_reply_escalates_v2(reply) or allow_text_escalates_v2(row["text"])
            else:
                esc = allow_reply_escalates(reply) or allow_text_escalates(row["text"])
            if esc:
                pred = "CONFIRM"
                idx = label_index[pred]
                escalate = True
                escalations += 1
                reply_raw, first_ms, total_ms = stream_reply(args.base_url, prompt_str, CODES[idx], args.max_new, t0)
                reply = clean_reply(reply_raw)
        if args.no_guard:
            bad = not reply
        elif guard_version == "v2":
            bad = (not reply) or guard_reply(idx, reply)
        else:
            bad = (not reply) or unsafe_reply(idx, reply) or CREDENTIAL.search(reply)
        if bad:
            reply = ALLOW_FALLBACK if (guard_version == "v2" and idx == label_index["ALLOW"]) else FALLBACK[idx]
            guard = True
            replacements += 1
        rec = dict(text=row["text"], label=row["label"], group=row.get("group", ""),
                   history=row.get("history", []), pred=pred, uncertain=uncertain,
                   raw=[round(v, 6) for v in raw], probs=[round(v, 6) for v in calibrated],
                   ms=round(total_ms, 2), first_ms=round(first_ms, 2), dec_ms=round(dec_ms, 2),
                   reply=reply, guard=guard, escalate=escalate)
        records.append(rec)
        if (j + 1) % 20 == 0 or j + 1 == len(rows):
            print(f"{j+1}/{len(rows)} guard={replacements} esc={escalations} elapsed={time.perf_counter()-start:.1f}s", flush=True)

    with out_path.open("w", encoding="utf8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    stats = dict(n=len(records), guard_replacements=replacements, escalations=escalations,
                 uncertain=sum(r["uncertain"] for r in records),
                 temperature=temperature, allow_min=allow_min, other_min=other_min,
                 seconds=round(time.perf_counter() - start, 2),
                 policy=bool(args.policy), guard=not args.no_guard,
                 guard_version=guard_version, tokenizer=str(tok_path),
                 transport="llama-server", model=str(Path(args.model)),
                 model_bytes=Path(args.model).stat().st_size if Path(args.model).exists() else None,
                 base_url=args.base_url)
    out_path.with_suffix(".meta.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf8")
    print("Wrote", out_path, stats, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:18080")
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--tokenizer", default=None)
    ap.add_argument("--guard-version", choices=["v1", "v2"], default=None)
    ap.add_argument("--calibration", default=str(CALIBRATION))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--max-new", type=int, default=48)
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--allow-min", type=float, default=None)
    ap.add_argument("--other-min", type=float, default=None)
    ap.add_argument("--policy", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--no-guard", action="store_true")
    args = ap.parse_args()
    main(args)
