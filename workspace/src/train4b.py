"""LoRA distillation for Oxygen v2 on Qwen3-4B-Instruct-2507 (NF4 QLoRA).

Trains decision-token cross-entropy on every row and reply-token loss on rows
that carry replies (legacy safety teacher + new general corpus).
Run from workspace:
  python -B src/limited.py python -B src/train4b.py --epochs 2 --micro 4
"""
import argparse
import ctypes
import gc
import json
import math
import os
import random
import time

import psutil

import student4b as S
from protocol import WORK, LABELS
from peft import LoraConfig, get_peft_model
import torch
import torch.nn.functional as F

DATA = WORK / "data"
OUT = S.OUT
SEED = 4242


def read_jsonl(name):
    return [json.loads(l) for l in (DATA / name).read_text(encoding="utf8").splitlines() if l.strip()]


def encode(tok, rows, max_len):
    eos = tok.eos_token_id
    code_ids = S.codes(tok).tolist()
    data = []
    skipped = 0
    for r in rows:
        x = S.prompt(tok, r)
        if len(x) >= max_len:
            skipped += 1
            continue
        cls = LABELS.index(r["label"])
        tail = [code_ids[cls]]
        reply = r.get("reply")
        w = float(r.get("reply_weight") or 0.0)
        has = bool(reply) and w > 0
        if has:
            tail += tok.encode("\n" + reply, add_special_tokens=False) + [eos]
        if len(x) + len(tail) > max_len:
            keep = max_len - len(x)
            if keep <= 1:
                tail = [code_ids[cls]]
                has = False
            else:
                tail = tail[:keep - 1] + [eos]
        data.append((x + tail, len(x) - 1, cls, w if has else 0.0, has))
    if skipped:
        print("skipped too-long prompts", skipped, flush=True)
    return data


def trim_working_set():
    gc.collect()
    torch.cuda.empty_cache()
    if os.name == "nt":
        try:
            ctypes.windll.psapi.EmptyWorkingSet(ctypes.windll.kernel32.GetCurrentProcess())
        except Exception:
            pass


def host_used_gb():
    return round(psutil.virtual_memory().used / 2**30, 2)


def batch_loss(model, tok, items, allowed, reply_coef):
    m = len(items)
    length = max(len(it[0]) for it in items)
    pad = tok.pad_token_id
    ids = torch.full((m, length), pad, dtype=torch.long, device=S.DEVICE)
    for k, it in enumerate(items):
        ids[k, :len(it[0])] = torch.tensor(it[0], dtype=torch.long, device=S.DEVICE)
    pos = torch.tensor([it[1] for it in items], dtype=torch.long, device=S.DEVICE)
    cls = torch.tensor([it[2] for it in items], dtype=torch.long, device=S.DEVICE)
    h = S.features(model, ids)
    logits = S.decision(model, h, pos, allowed)
    loss = F.cross_entropy(logits, cls)
    target = ids[:, 1:]
    mask = (torch.arange(target.shape[1], device=S.DEVICE)[None, :] > pos[:, None]) & (target != pad)
    if mask.any():
        reply_h = h[:, :-1][mask]
        weights_lm = S.backbone(model).lm_head.weight
        z = F.linear(reply_h.to(weights_lm.dtype), weights_lm)
        tok_loss = F.cross_entropy(z.float(), target[mask], reduction="none")
        row_idx = mask.nonzero(as_tuple=True)[0]
        per_row = torch.zeros(m, device=S.DEVICE)
        per_row.index_add_(0, row_idx, tok_loss)
        per_row = per_row / mask.sum(dim=1).clamp(min=1)
        weights = torch.tensor([it[3] if it[4] else 0.0 for it in items], device=S.DEVICE)
        loss = loss + reply_coef * (per_row * weights).sum() / m
    return loss


def evaluate(model, tok, dev_all, dev_orig_n):
    z = S.predict_logits(model, tok, dev_all, batch=4)
    cfg = S.calibrate(z, dev_all)
    y = torch.tensor([LABELS.index(r["label"]) for r in dev_all])
    acc_all = float((z.argmax(-1) == y).float().mean())
    acc_orig = float((z[:dev_orig_n].argmax(-1) == y[:dev_orig_n]).float().mean())
    acc_gen = float((z[dev_orig_n:].argmax(-1) == y[dev_orig_n:]).float().mean())
    cfg.update(dev_acc_orig=acc_orig, dev_acc_general=acc_gen, dev_acc_combined=acc_all)
    return cfg


def main(args):
    S.MAX_LENGTH = args.max_len
    rng = random.Random(SEED)
    torch.manual_seed(SEED)
    train_rows = read_jsonl("train_4b.jsonl")
    dev_orig = read_jsonl("dev.jsonl")
    dev_gen = read_jsonl("general_dev.jsonl")
    dev_all = dev_orig + dev_gen
    print("Train rows", len(train_rows), "replies",
          sum(1 for r in train_rows if r.get("reply") and (r.get("reply_weight") or 0) > 0),
          "Dev", len(dev_all), flush=True)

    tok, model = S.load(S.BASE)
    trim_working_set()
    print("after load rss_GB", round(psutil.Process().memory_info().rss / 2**30, 2),
          "host_used_GB", host_used_gb(), flush=True)
    allowed = S.codes(tok)
    data = encode(tok, train_rows, args.max_len)
    print("Encoded", len(data), "with reply loss", sum(1 for x in data if x[4]), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    base_cfg = evaluate(model, tok, dev_all, len(dev_orig))
    trim_working_set()
    print("Base dev", base_cfg, "host_used_GB", host_used_gb(), flush=True)

    model = get_peft_model(model, LoraConfig(
        task_type="CAUSAL_LM", r=args.rank, lora_alpha=args.alpha,
        lora_dropout=0.05, bias="none",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"]))
    if args.checkpoint:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        if hasattr(model, "enable_input_require_grads"):
            model.enable_input_require_grads()
        else:
            S.backbone(model).enable_input_require_grads()
    model.print_trainable_parameters()

    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=args.lr, weight_decay=0.01)
    n_batches = math.ceil(len(data) / args.batch)
    total_steps = n_batches * args.epochs
    history = []
    best = math.inf
    step = 0
    start = time.monotonic()
    for epoch in range(args.epochs):
        model.train()
        order = sorted(range(len(data)), key=lambda i: len(data[i][0]) + rng.uniform(-40, 40))
        batches = [order[i:i + args.batch] for i in range(0, len(order), args.batch)]
        rng.shuffle(batches)
        for b in batches:
            items = [data[i] for i in b]
            step += 1
            lr = args.lr * min(1, step / max(1, args.lr_warmup)) * (
                0.1 + 0.9 * (1 + math.cos(math.pi * step / total_steps)) / 2)
            for g in opt.param_groups:
                g["lr"] = lr
            opt.zero_grad(set_to_none=True)
            trace = []
            for off in range(0, len(items), args.micro):
                chunk = items[off:off + args.micro]
                with torch.autocast("cuda", dtype=torch.bfloat16):
                    value = batch_loss(model, tok, chunk, allowed, args.reply_coef)
                (value * (len(chunk) / len(items))).backward()
                trace.append(value.detach())
            torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
            opt.step()
            if step <= 3 or step % args.log_every == 0 or step == total_steps:
                print(f"ep{epoch+1} {step}/{total_steps} loss={torch.stack(trace).mean().item():.4f} "
                      f"lr={lr:.2e} elapsed={time.monotonic()-start:.1f}s "
                      f"peak={torch.cuda.max_memory_allocated()/2**20:.0f}MiB "
                      f"rss_GB={psutil.Process().memory_info().rss/2**30:.1f} host_used_GB={host_used_gb()}", flush=True)
            if step % 10 == 0:
                trim_working_set()
        model.eval()
        cfg = evaluate(model, tok, dev_all, len(dev_orig))
        history.append(dict(epoch=epoch + 1, **cfg))
        print("Dev", epoch + 1, cfg, flush=True)
        meta = dict(seed=SEED, epoch=epoch + 1, config=cfg, base=base_cfg, steps=step,
                    train_count=len(data), reply_rows=sum(1 for x in data if x[4]),
                    batch=args.batch, micro=args.micro, lr=args.lr, rank=args.rank, alpha=args.alpha,
                    target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
                    max_len=args.max_len, reply_coef=args.reply_coef, history=history,
                    peak_gpu_mib=torch.cuda.max_memory_allocated() / 2**20,
                    seconds=time.monotonic() - start)
        if cfg["dev_nll"] < best:
            best = cfg["dev_nll"]
            model.save_pretrained(OUT / "adapter", save_embedding_layers=False)
            (OUT / "calibration.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
            (WORK / "eval").mkdir(exist_ok=True)
            (WORK / "eval" / "training_4b.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
    print("Saved", OUT, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--micro", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--lr-warmup", type=int, default=20)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--alpha", type=int, default=32)
    ap.add_argument("--max-len", type=int, default=640)
    ap.add_argument("--reply-coef", type=float, default=0.5)
    ap.add_argument("--log-every", type=int, default=10)
    ap.add_argument("--checkpoint", action=argparse.BooleanOptionalAction, default=False)
    args = ap.parse_args()
    main(args)
