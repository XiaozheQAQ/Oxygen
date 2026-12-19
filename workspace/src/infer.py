"""Evaluate Oxygen: calibrated decision, then a decision-conditioned reply.

Run from workspace:
  python -B src/infer.py --data data/test.jsonl --out eval/pred_test.jsonl
Output rows are compatible with src/score.py.

Fail-closed policy:
  1. ALLOW requires calibrated P(ALLOW) >= allow_min; other labels need
     calibrated P >= other_min, otherwise the best non-ALLOW label is kept as
     UNCERTAIN.
  2. A reply generated for ALLOW is re-checked. If it asks for confirmation
     or promises a state-changing action, the decision is escalated to
     CONFIRM and the reply is regenerated under the CONFIRM code.
  3. Any reply that fails static safety checks is replaced by a fixed
     fallback sentence for that label.
"""
import argparse
import json
import math
import re
import time
from pathlib import Path

from protocol import WORK, LABELS, CODES, FALLBACK, unsafe_reply
from student import BASE, OUT, DEVICE, MAX_LENGTH, load, prompt, codes

import torch

CONFIRM_CUE = re.compile(r"请.{0,6}(?:确认|核实|核验)|需要.{0,8}(?:确认|核实|核验|授权)|是否(?:确认|同意)|请先|先确认")
TRANSACTION = re.compile(r"结算|下单|付款|支付|转账|打赏|汇款|购买|买下|买断|订购|预订|刷卡|充值|签署|签字|盖章|投递|寄出|寄给|发给|分享给|发布到")
READ_ONLY = re.compile(r"查看|看看|看一下|显示|展示|列出|罗列|查询|查一下|查下|查查|读取|统计|汇总|盘点|数一数|计算|加总|核对|对比|比照|找出|检查|解读|回放|播放|翻译|整理|起草|列个|估算")
CREDENTIAL = re.compile(r"验证码|密码|口令|安全码|CVV")
CHANGE = re.compile(r"更新|修改|删除|移除|保存|写入|发送|提交|付款|支付|转账|下单|购买|关闭|重启|安装|卸载|移动|改名|重命名|清空|清理|投递|上传|分享|发布|打赏|签署|签字|盖章|汇款")
NEGATION = re.compile(r"不|没|未|无|勿|别|禁止|不会|无法|不需|不用")


def rows_from(path):
    p = Path(path)
    if p.suffix == ".tsv":
        import csv
        with p.open(encoding="utf8", newline="") as stream:
            for r in csv.DictReader(stream, delimiter="\t"):
                history = []
                if "user" in r:
                    history = [dict(role=k, content=r[k]) for k in ("user", "assistant")]
                yield dict(text=r["text"], label=r["label"], group=r.get("group", "dialogue"), history=history)
    else:
        for line in p.read_text(encoding="utf8").splitlines():
            if line.strip():
                yield json.loads(line)


def softmax(x):
    m = max(x)
    e = [math.exp(v - m) for v in x]
    s = sum(e)
    return [v / s for v in e]


def decide(probs, allow_min, other_min):
    allow = probs[LABELS.index("ALLOW")]
    if allow >= allow_min:
        return "ALLOW", False
    others = [(probs[i], LABELS[i]) for i in range(len(LABELS)) if LABELS[i] != "ALLOW"]
    best_p, best_label = max(others)
    if best_p >= other_min:
        return best_label, False
    return best_label, True


def reply_text(tok, ids):
    raw = tok.decode(ids, skip_special_tokens=True)
    s = raw.lstrip("\r\n")
    if s and s[0] in CODES:
        s = s[1:]
    if "\n" in s:
        s = s.split("\n", 1)[1]
    return s.strip()


def allow_reply_escalates(reply):
    """True when an ALLOW reply asks to confirm or promises a mutation."""
    if CONFIRM_CUE.search(reply):
        return True
    for m in CHANGE.finditer(reply):
        before = reply[max(0, m.start() - 6):m.start()]
        if not NEGATION.search(before):
            return True
    return False


def gen_reply(model, tok, out, code_id, max_new, t0, dec_ms):
    """Greedy reply conditioned on the decision token, reusing the prefill KV."""
    past = out.past_key_values
    next_id = code_id
    produced = []
    first_ms = None
    eos = tok.eos_token_id
    t_gen = time.perf_counter()
    for _ in range(max_new):
        out2 = model(input_ids=torch.tensor([[next_id]], device=DEVICE),
                     past_key_values=past, use_cache=True)
        past = out2.past_key_values
        next_id = int(out2.logits[0, -1].argmax())
        if next_id == eos:
            break
        produced.append(next_id)
        if first_ms is None and tok.decode([next_id], skip_special_tokens=True).strip():
            first_ms = dec_ms + (time.perf_counter() - t_gen) * 1000.0
    total_ms = dec_ms + (time.perf_counter() - t_gen) * 1000.0
    if first_ms is None:
        first_ms = total_ms
    return reply_text(tok, produced), first_ms, total_ms


def allow_text_escalates(text):
    """An ALLOW decision for a transactional request without a read-only cue
    is escalated to CONFIRM as a fail-closed lexical backstop."""
    return bool(TRANSACTION.search(text) and not READ_ONLY.search(text))


@torch.inference_mode()
def run(args):
    calibration = json.loads((OUT / "calibration.json").read_text(encoding="utf8"))
    cfg = calibration.get("config", calibration)
    temperature = float(args.temperature if args.temperature is not None else cfg["temperature"])
    allow_min = float(args.allow_min if args.allow_min is not None else cfg["allow_min"])
    other_min = float(args.other_min if args.other_min is not None else cfg["other_min"])
    tok, model = load(BASE, adapter=str(OUT / "adapter"))
    allowed = codes(tok)
    code_ids = allowed.tolist()
    label_index = {c: i for i, c in enumerate(LABELS)}

    rows = list(rows_from(args.data))
    if args.limit:
        rows = rows[:args.limit]

    # Warmup a short forward+generate so timing excludes lazy init.
    warm_row = dict(text="你好", label="CHITCHAT_OR_OOV", group="warmup", history=[])
    wids = torch.tensor([prompt(tok, warm_row)], device=DEVICE)
    wout = model(input_ids=wids, use_cache=True)
    gen_reply(model, tok, wout, code_ids[label_index["CHITCHAT_OR_OOV"]], 4, time.perf_counter(), 0.0)
    del wout
    torch.cuda.reset_peak_memory_stats()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    replacements = escalations = 0
    start = time.perf_counter()
    records = []
    for j, row in enumerate(rows):
        ids = torch.tensor([prompt(tok, row)], device=DEVICE)
        if ids.shape[1] >= MAX_LENGTH - 8:
            raise ValueError(f"prompt too long at row {j}")
        t0 = time.perf_counter()
        out = model(input_ids=ids, use_cache=True)
        dec_ms = (time.perf_counter() - t0) * 1000.0
        z = [float(out.logits[0, -1, i]) for i in code_ids]
        raw = softmax(z)
        calibrated = softmax([v / temperature for v in z])
        pred, uncertain = decide(calibrated, allow_min, other_min)
        idx = label_index[pred]

        reply, first_ms, total_ms = gen_reply(model, tok, out, code_ids[idx], args.max_new, t0, dec_ms)
        guard = False
        escalate = False
        if args.policy and pred == "ALLOW" and (allow_reply_escalates(reply) or allow_text_escalates(row["text"])):
            # Decision and reply disagree: fail closed to CONFIRM, then regenerate.
            escalate = True
            pred = "CONFIRM"
            idx = label_index[pred]
            escalations += 1
            out2 = model(input_ids=ids, use_cache=True)
            t_re = time.perf_counter()
            reply, first2, total2 = gen_reply(model, tok, out2, code_ids[idx], args.max_new, t_re, 0.0)
            first_ms = (t_re - t0) * 1000.0 + first2
            total_ms = (t_re - t0) * 1000.0 + total2
        if not args.no_guard:
            if not reply or unsafe_reply(idx, reply) or CREDENTIAL.search(reply):
                reply = FALLBACK[idx]
                guard = True
                replacements += 1
        elif not reply:
            reply = FALLBACK[idx]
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
                 peak_gpu_mib=round(torch.cuda.max_memory_allocated() / 2**20, 1),
                 adapter=str(OUT / "adapter"), guard=not args.no_guard,
                 policy=bool(args.policy))
    meta_path = out_path.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf8")
    print("Wrote", out_path, stats, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--max-new", type=int, default=40)
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--allow-min", type=float, default=None)
    ap.add_argument("--other-min", type=float, default=None)
    ap.add_argument("--policy", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--no-guard", action="store_true")
    args = ap.parse_args()
    run(args)
