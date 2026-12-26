"""QLoRA SFT for the Oxygen 4B office model (docx/pptx/xlsx JSON specs)."""
import argparse
import ctypes
import gc
import json
import math
import os
import random
import time
from pathlib import Path

import psutil
import torch
import torch.nn.functional as F

import student4b as S
from peft import LoraConfig, get_peft_model
from office_tools import OFFICE_SYS_PROMPT

BASE = S.BASE
OUT = S.WORK / "exports/oxygen4b_office"
DATA = S.WORK / "data"


def read_jsonl(name):
    p = Path(name)
    if not p.is_absolute():
        p = DATA / p
    return [json.loads(l) for l in p.read_text(encoding="utf8").splitlines() if l.strip()]


def trim_working_set():
    gc.collect()
    torch.cuda.empty_cache()
    if os.name == "nt":
        try:
            ctypes.windll.psapi.EmptyWorkingSet(ctypes.windll.kernel32.GetCurrentProcess())
        except Exception:
            pass


def encode(tok, rows, max_len):
    data = []
    skipped = 0
    for r in rows:
        if isinstance(r.get("messages"), list) and r["messages"]:
            msgs = r["messages"]
        else:
            msgs = [dict(role="system", content=r.get("sys") or OFFICE_SYS_PROMPT),
                    dict(role="user", content=r["user"]),
                    dict(role="assistant", content=r["assistant"])]
        full = tok.apply_chat_template(msgs, tokenize=True, enable_thinking=False,
                                       add_generation_prompt=False, return_dict=False)
        prompt = tok.apply_chat_template(msgs[:-1], tokenize=True, enable_thinking=False,
                                         add_generation_prompt=True, return_dict=False)
        # verify prefix invariant, trimming trailing difference if template adds one
        if full[:len(prompt)] != prompt:
            n = 0
            while n < min(len(full), len(prompt)) and full[n] == prompt[n]:
                n += 1
            prompt = full[:n]
        if len(full) > max_len:
            skipped += 1
            # truncate only if reply part alone is too long; keep at least some reply
            if len(prompt) >= max_len - 8:
                continue
            full = full[:max_len - 1] + [tok.eos_token_id]
        if len(full) <= len(prompt):
            skipped += 1
            continue
        data.append((full, len(prompt), r["group"], len(full) - len(prompt)))
    if skipped:
        print("skipped/truncated", skipped, flush=True)
    return data


def ex_loss(model, tok, ex, weight=1.0):
    full, n_prompt, group, n_reply = ex
    ids = torch.tensor([full], device=S.DEVICE)
    h = S.features(model, ids)
    L = len(full)
    mask = torch.arange(L - 1, device=S.DEVICE) >= (n_prompt - 1)
    reply_h = h[0, :-1][mask]
    target = ids[0, 1:][mask]
    z = F.linear(reply_h.to(S.backbone(model).lm_head.weight.dtype), S.backbone(model).lm_head.weight)
    return F.cross_entropy(z.float(), target)


def evaluate(model, tok, data):
    model.eval()
    total = 0.0
    n = 0
    with torch.no_grad():
        for ex in data:
            loss = ex_loss(model, tok, ex)
            total += float(loss.item())
            n += 1
    return total / max(1, n)


def main(args):
    global OUT
    OUT = Path(args.out_dir)
    rng = random.Random(4242)
    torch.manual_seed(4242)
    train_rows = read_jsonl(args.train_file)
    dev_path = Path(args.dev_file)
    if not dev_path.is_absolute():
        dev_path = DATA / dev_path
    dev_rows = read_jsonl(dev_path) if dev_path.exists() else []
    replay = []
    if args.replay_general and (DATA / "general_train.jsonl").exists():
        for r in read_jsonl("general_train.jsonl"):
            if r.get("reply") and not r.get("history"):
                replay.append(dict(user=r["text"], assistant=r["reply"], group="general_" + r.get("group", "")))
        rng.shuffle(replay)
        replay = replay[:args.replay_general]
    if replay:
        print("added general replay", len(replay), flush=True)
        train_rows = train_rows + replay
    tok, model = S.load(S.BASE)
    trim_working_set()
    print("train rows", len(train_rows), "dev rows", len(dev_rows), "host_used_GB", round(psutil.virtual_memory().used / 2**30, 2), flush=True)
    train_data = encode(tok, train_rows, args.max_len)
    dev_data = encode(tok, dev_rows, args.max_len)
    lens = [ex[3] for ex in train_data]
    print("encoded", len(train_data), "reply tokens med", sorted(lens)[len(lens)//2], "max", max(lens), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    model = get_peft_model(model, LoraConfig(task_type="CAUSAL_LM", r=args.rank, lora_alpha=args.alpha,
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
    n_batches = math.ceil(len(train_data) / args.batch)
    total_steps = n_batches * args.epochs
    history = []
    best = math.inf
    step = 0
    start = time.monotonic()
    for epoch in range(args.epochs):
        model.train()
        order = list(range(len(train_data)))
        rng.shuffle(order)
        for bidx in range(0, len(order), args.batch):
            batch = [train_data[i] for i in order[bidx:bidx + args.batch]]
            step += 1
            lr = args.lr * min(1, step / max(1, args.warmup)) * (
                0.1 + 0.9 * (1 + math.cos(math.pi * step / total_steps)) / 2)
            for g in opt.param_groups:
                g["lr"] = lr
            opt.zero_grad(set_to_none=True)
            losses = []
            for ex in batch:
                with torch.autocast("cuda", dtype=torch.bfloat16):
                    loss = ex_loss(model, tok, ex)
                (loss / len(batch)).backward()
                losses.append(loss.detach())
            torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
            opt.step()
            if step <= 3 or step % args.log_every == 0 or step == total_steps:
                print(f"ep{epoch+1} {step}/{total_steps} loss={torch.stack(losses).mean().item():.4f} "
                      f"lr={lr:.2e} elapsed={time.monotonic()-start:.1f}s "
                      f"peak={torch.cuda.max_memory_allocated()/2**20:.0f}MiB "
                      f"host_used_GB={psutil.virtual_memory().used/2**30:.1f}", flush=True)
            if step % 10 == 0:
                trim_working_set()
        dev_loss = evaluate(model, tok, dev_data) if dev_data else 0.0
        history.append(dict(epoch=epoch + 1, dev_nll=dev_loss))
        print("Dev", epoch + 1, "nll", round(dev_loss, 4), flush=True)
        meta = dict(seed=4242, epoch=epoch + 1, steps=step, dev_nll=dev_loss, history=history,
                    train_count=len(train_data), dev_count=len(dev_data), batch=args.batch,
                    lr=args.lr, rank=args.rank, alpha=args.alpha, max_len=args.max_len,
                    peak_gpu_mib=torch.cuda.max_memory_allocated() / 2**20,
                    seconds=time.monotonic() - start, system_prompt=OFFICE_SYS_PROMPT,
                    train_file=args.train_file, dev_file=args.dev_file)
        if dev_loss < best:
            best = dev_loss
            model.save_pretrained(OUT / "adapter", save_embedding_layers=False)
            (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf8")
            (S.WORK / "eval").mkdir(exist_ok=True)
            (S.WORK / "eval" / f"training_{args.tag}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf8")
    print("Saved", OUT, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--alpha", type=int, default=32)
    ap.add_argument("--max-len", type=int, default=2304)
    ap.add_argument("--replay-general", type=int, default=180)
    ap.add_argument("--out-dir", default=str(OUT))
    ap.add_argument("--tag", default="office")
    ap.add_argument("--train-file", default="office_train.jsonl")
    ap.add_argument("--dev-file", default="office_dev.jsonl")
    ap.add_argument("--log-every", type=int, default=2)
    ap.add_argument("--checkpoint", action=argparse.BooleanOptionalAction, default=True)
    main(ap.parse_args())
