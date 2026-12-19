"""Fit a temperature for a GGUF deployment on the development split.

Run from workspace with the Q8_0 server listening:
  python -B src/calibrate_gguf.py --data data/dev.jsonl \
      --model exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf \
      --out exports/oxygen/gguf/calibration.json
Uses raw five-code probabilities only; no labels from test are read.
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np

from protocol import WORK, LABELS, CODES, messages
from infer import rows_from, softmax
from infer_gguf import post_json, decision_body, code_probs, BASE_TOK
from transformers import AutoTokenizer


def main(args):
    mp = Path(args.model)
    tok_path = Path(args.tokenizer) if args.tokenizer else (
        WORK / "models/student4b" if "4b" in mp.name.lower() else BASE_TOK)
    tok = AutoTokenizer.from_pretrained(str(tok_path), local_files_only=True)
    code_ids = [tok.encode(c, add_special_tokens=False)[0] for c in CODES]
    rows = list(rows_from(args.data))
    raws, gold = [], []
    for i, row in enumerate(rows):
        p = tok.apply_chat_template(messages(row), tokenize=False, enable_thinking=False, add_generation_prompt=True)
        resp = post_json(args.base_url, "/completion", decision_body(p, code_ids))
        raws.append(code_probs(resp, code_ids))
        gold.append(LABELS.index(row["label"]))
        if (i + 1) % 50 == 0 or i + 1 == len(rows):
            print(f"{i+1}/{len(rows)}", flush=True)
    raw = np.asarray(raws, dtype=np.float64)
    y = np.asarray(gold, dtype=np.int64)
    logp = np.log(np.clip(raw, 1e-300, None))
    grid = np.logspace(-0.7, 1, 601)
    best = None
    for t in grid:
        z = logp / t
        z -= z.max(axis=1, keepdims=True)
        lse = np.log(np.exp(z).sum(axis=1))
        nll = float(-(z[np.arange(len(y)), y] - lse).mean())
        if best is None or nll < best[0]:
            best = (nll, float(t))
    nll, temp = best
    out = dict(temperature=temp, dev_nll=nll, dev_acc=float((raw.argmax(1) == y).mean()),
               dev_n=len(rows), allow_min=0.9, other_min=0.5,
               fit_data=args.data, model=str(Path(args.model)),
               note="temperature fitted on development raw five-code probabilities")
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/dev.jsonl")
    ap.add_argument("--model", default="exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf")
    ap.add_argument("--tokenizer", default=None)
    ap.add_argument("--out", default="exports/oxygen/gguf/calibration.json")
    ap.add_argument("--base-url", default="http://127.0.0.1:18080")
    args = ap.parse_args()
    main(args)
