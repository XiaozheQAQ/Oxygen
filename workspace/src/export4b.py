"""Merge the Oxygen v2 LoRA adapter for GGUF export on a memory-limited host.

The 4B adapter was trained against the NF4 student. Dequantize each NF4 layer
and move it to CPU immediately, so peak GPU memory stays small, then merge the
adapter on CPU and save a plain bf16 checkpoint for llama.cpp conversion.

Run from workspace:
  python -B src/limited.py python -B src/export4b.py --merged tmp/merged4b_bf16
"""
import argparse
import gc
import sys
from pathlib import Path

from protocol import WORK

sys.path.insert(0, str(WORK / "cache/vendor"))
import torch
import bitsandbytes as bnb
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import PeftModel

BASE = WORK / "models/student4b"
ADAPTER = WORK / "exports/oxygen4b/adapter"


def replace_linear4bit(module):
    for name, child in list(module.named_children()):
        if isinstance(child, bnb.nn.Linear4bit):
            w = bnb.functional.dequantize_4bit(child.weight.data, child.weight.quant_state)
            lin = torch.nn.Linear(child.in_features, child.out_features,
                                  bias=child.bias is not None, device="cpu", dtype=torch.bfloat16)
            lin.weight.data.copy_(w.to(device="cpu", dtype=torch.bfloat16))
            if child.bias is not None:
                lin.bias.data.copy_(child.bias.data.to(device="cpu", dtype=torch.bfloat16))
            setattr(module, name, lin)
            del child, w
            gc.collect()
            torch.cuda.empty_cache()
        else:
            replace_linear4bit(child)


def main(merged, adapter=ADAPTER):
    merged = Path(merged)
    adapter = Path(adapter)
    merged.mkdir(parents=True, exist_ok=True)
    bnb_cfg = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                 bnb_4bit_use_double_quant=True,
                                 bnb_4bit_compute_dtype=torch.bfloat16)
    print("Loading NF4 4B base", BASE, flush=True)
    model = AutoModelForCausalLM.from_pretrained(
        str(BASE), dtype=torch.bfloat16, device_map={"": 0},
        quantization_config=bnb_cfg, local_files_only=True)
    tok = AutoTokenizer.from_pretrained(str(BASE), local_files_only=True)
    print("Dequantizing layers to CPU one at a time", flush=True)
    replace_linear4bit(model)
    model = model.to("cpu")
    try:
        del model.hf_quantizer
    except Exception:
        pass
    try:
        model.config.quantization_config = None
    except Exception:
        pass
    if hasattr(model.config, "torch_dtype"):
        try:
            model.config.torch_dtype = torch.bfloat16
        except Exception:
            pass
    torch.cuda.empty_cache()
    print("GPU peak after dequant MiB", round(torch.cuda.max_memory_allocated() / 2**20), flush=True)
    print("Applying adapter", adapter, flush=True)
    model = PeftModel.from_pretrained(model, str(adapter), is_trainable=False, local_files_only=True)
    model = model.merge_and_unload()
    model = model.to("cpu")
    model.config.use_cache = True
    model.save_pretrained(merged, safe_serialization=True)
    tok.save_pretrained(merged)
    # ensure saved config never carries a quantization block
    cfg_path = merged / "config.json"
    import json
    cfg = json.loads(cfg_path.read_text(encoding="utf8"))
    cfg.pop("quantization_config", None)
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf8")
    print("Merged model saved to", merged, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--merged", default=str(WORK / "tmp/merged4b_bf16"))
    ap.add_argument("--adapter", default=str(ADAPTER))
    a = ap.parse_args()
    main(a.merged, a.adapter)
