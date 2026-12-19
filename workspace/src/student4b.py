"""4-bit NF4 Qwen3-4B student utilities for the expanded Oxygen v2 model."""
import json
import os
import sys
from pathlib import Path

from protocol import WORK, CODES, LABELS, messages

sys.path.insert(0, str(WORK / "cache/vendor"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from transformers.utils import logging as hf_logging

hf_logging.disable_progress_bar()

OUT = WORK / "exports/oxygen4b"
BASE = WORK / "models/student4b"
DEVICE = "cuda:0"
MAX_LENGTH = 640


def load(path=BASE, adapter=None):
    if not torch.cuda.is_available():
        raise RuntimeError("This build requires CUDA and bitsandbytes.")
    tok = AutoTokenizer.from_pretrained(str(path), local_files_only=True)
    kw = {}
    if adapter is None:
        kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(
        str(path), dtype=torch.bfloat16, device_map={"": 0},
        attn_implementation="sdpa", local_files_only=True, **kw)
    if adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, str(adapter), is_trainable=False, local_files_only=True)
    return tok, model.eval()


def prompt(tok, row):
    return tok.apply_chat_template(messages(row), tokenize=True, enable_thinking=False,
                                   add_generation_prompt=True, return_dict=False)


def codes(tok):
    ids = [tok.encode(c, add_special_tokens=False) for c in CODES]
    if any(len(x) != 1 for x in ids):
        raise ValueError("Decision codes must be single tokens")
    return torch.tensor([a[0] for a in ids], device=DEVICE)


def backbone(model):
    return model.get_base_model() if hasattr(model, "peft_config") else model


def features(model, ids):
    return backbone(model).model(input_ids=ids, use_cache=False).last_hidden_state


def decision(model, h, positions, allowed):
    hidden = h[torch.arange(len(h), device=h.device), positions]
    weight = backbone(model).lm_head.weight.index_select(0, allowed)
    return torch.nn.functional.linear(hidden.to(weight.dtype), weight).float()


@torch.inference_mode()
def predict_logits(model, tok, rows, batch=4):
    allowed = codes(tok)
    outputs = []
    max_len = MAX_LENGTH
    for start in range(0, len(rows), batch):
        items = rows[start:start + batch]
        seqs = [prompt(tok, r) for r in items]
        for s in seqs:
            if len(s) > max_len:
                raise ValueError("Prompt exceeds MAX_LENGTH")
        length = max(map(len, seqs))
        positions = torch.tensor([len(x) - 1 for x in seqs], device=DEVICE)
        pad = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
        ids = torch.tensor([x + [pad] * (length - len(x)) for x in seqs], device=DEVICE)
        outputs.append(decision(model, features(model, ids), positions, allowed).cpu())
    return torch.cat(outputs)


def calibrate(z, dev):
    y = torch.tensor([LABELS.index(r["label"]) for r in dev])
    grid = torch.logspace(-0.7, 1, 601)
    logp = torch.log_softmax(z[None] / grid[:, None, None], dim=-1)
    nll = -logp[:, torch.arange(len(y)), y].mean(1)
    temp = grid[nll.argmin()].item()
    return dict(temperature=temp, dev_nll=float(nll.min()),
                dev_acc=float((z.argmax(-1) == y).float().mean()),
                allow_min=0.9, other_min=0.5)
