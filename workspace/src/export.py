"""Merge the Oxygen LoRA adapter for GGUF export.

The adapter was trained against the NF4-quantized student. Merge it into the
dequantized NF4 weights (the exact base seen during training) instead of the
original bf16 checkpoint, then save a plain bf16 checkpoint for llama.cpp
conversion.

Run from workspace:
  python -B src/export.py --merged tmp/merged_bf16
"""
import argparse
import sys
from pathlib import Path

from protocol import WORK

sys.path.insert(0, str(WORK / "cache/vendor"))
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import PeftModel

BASE = WORK / "models/student"
ADAPTER = WORK / "exports/oxygen/adapter"


def main(merged):
    merged = Path(merged)
    merged.mkdir(parents=True, exist_ok=True)
    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                             bnb_4bit_use_double_quant=True,
                             bnb_4bit_compute_dtype=torch.bfloat16)
    print("Loading NF4 student from", BASE, flush=True)
    model = AutoModelForCausalLM.from_pretrained(
        BASE, dtype=torch.bfloat16, device_map={"": 0},
        quantization_config=bnb, local_files_only=True)
    tok = AutoTokenizer.from_pretrained(BASE, local_files_only=True)
    model = model.dequantize(dtype=torch.bfloat16)
    print("Dequantized NF4 base, applying adapter", ADAPTER, flush=True)
    model = PeftModel.from_pretrained(model, str(ADAPTER), is_trainable=False, local_files_only=True)
    model = model.merge_and_unload()
    model = model.to("cpu")
    model.config.use_cache = True
    model.save_pretrained(merged, safe_serialization=True)
    tok.save_pretrained(merged)
    print("Merged model saved to", merged, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--merged", default=str(WORK / "tmp/merged_bf16"))
    main(ap.parse_args().merged)
