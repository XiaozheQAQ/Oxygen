# -*- coding: utf-8 -*-
"""Local multimodal helpers for Oxygen: image upload, OCR, metadata, prompt context.

All processing stays on this machine. OCR uses RapidOCR (onnxruntime, CPU) when
available under workspace/cache/vendor or the active Python environment; if it
is missing, uploads still work and the caller gets a clear hint.
"""
from __future__ import annotations

import base64
import binascii
import colorsys
import io
import json
import re
import sys
import threading
import time
import uuid
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]
UPLOAD_DIR = WORKSPACE / "memory" / "uploads"
META_FILE = UPLOAD_DIR / "meta.json"
VENDOR_DIR = WORKSPACE / "cache" / "ocr_vendor"

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_OCR_CHARS = 6000
FORMATS = {
    "PNG": ("png", "image/png"),
    "JPEG": ("jpg", "image/jpeg"),
    "WEBP": ("webp", "image/webp"),
    "GIF": ("gif", "image/gif"),
    "BMP": ("bmp", "image/bmp"),
}

_OCR_LOCK = threading.Lock()
_OCR_ENGINE = None
_OCR_LOAD_ERROR = ""
_META_LOCK = threading.Lock()
_META_CACHE = None


def ensure_upload_dir():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _load_meta():
    global _META_CACHE
    with _META_LOCK:
        if _META_CACHE is None:
            try:
                data = json.loads(META_FILE.read_text(encoding="utf8"))
                _META_CACHE = data if isinstance(data, dict) else {}
            except Exception:
                _META_CACHE = {}
        return dict(_META_CACHE)


def _save_meta(meta):
    global _META_CACHE
    with _META_LOCK:
        _META_CACHE = dict(meta)
        try:
            ensure_upload_dir()
            META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf8")
        except Exception:
            pass


def _public(item):
    if not isinstance(item, dict):
        return None
    keep = ("id", "name", "url", "width", "height", "format", "size_bytes",
            "ocr_text", "ocr_lines", "ocr_error", "summary", "created_at")
    out = {k: item.get(k) for k in keep if k in item}
    out["id"] = str(out.get("id") or "")
    out["name"] = str(out.get("name") or "图片")[:120]
    out["url"] = str(out.get("url") or "")
    if not out["url"].startswith("/api/uploads/"):
        out["url"] = ""
    out["ocr_text"] = str(out.get("ocr_text") or "")[:MAX_OCR_CHARS]
    return out


def data_url_to_bytes(data_url):
    if not isinstance(data_url, str):
        raise ValueError("缺少图片数据")
    m = re.match(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$", data_url.strip(), flags=re.S)
    if not m:
        raise ValueError("仅支持上传 PNG / JPG / WEBP / GIF / BMP 图片")
    try:
        return base64.b64decode(m.group(2), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("图片数据损坏，无法解码")


def _load_ocr():
    global _OCR_ENGINE, _OCR_LOAD_ERROR
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    with _OCR_LOCK:
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE
        try:
            if VENDOR_DIR.is_dir() and str(VENDOR_DIR) not in sys.path:
                sys.path.insert(0, str(VENDOR_DIR))
            from rapidocr_onnxruntime import RapidOCR  # type: ignore
            _OCR_ENGINE = RapidOCR()
            _OCR_LOAD_ERROR = ""
        except Exception as exc:
            _OCR_LOAD_ERROR = str(exc)
            _OCR_ENGINE = None
        return _OCR_ENGINE


def _avg_hex(img):
    try:
        small = img.resize((1, 1)).convert("RGB")
        r, g, b = small.getpixel((0, 0))
        return "#%02x%02x%02x" % (r, g, b)
    except Exception:
        return ""


def _tone_name(hex_color):
    try:
        h = hex_color.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
        hue, light, sat = colorsys.rgb_to_hls(r, g, b)
        if light < 0.18:
            return "深色"
        if light > 0.85:
            return "浅色"
        if sat < 0.12:
            return "灰色"
        deg = hue * 360
        if deg < 20 or deg >= 340:
            return "偏红"
        if deg < 50:
            return "偏橙"
        if deg < 75:
            return "偏黄"
        if deg < 165:
            return "偏绿"
        if deg < 200:
            return "偏青"
        if deg < 260:
            return "偏蓝"
        if deg < 320:
            return "偏紫"
        return "偏粉"
    except Exception:
        return ""


def _run_ocr(pil_img):
    engine = _load_ocr()
    if engine is None:
        return "", [], ("OCR 引擎不可用: " + (_OCR_LOAD_ERROR or "未安装 rapidocr_onnxruntime"))
    try:
        from PIL import Image
        import numpy as np
        img = pil_img.convert("RGB")
        w, h = img.size
        max_side = 2200
        if max(w, h) > max_side:
            ratio = max_side / float(max(w, h))
            img = img.resize((max(1, int(w * ratio)), max(1, int(h * ratio))))
        arr = np.asarray(img)
        with _OCR_LOCK:
            result, _elapse = engine(arr)
        lines = []
        for row in (result or []):
            try:
                text = str(row[1]).strip()
                score = float(row[2])
            except Exception:
                continue
            if text and score >= 0.35:
                lines.append(text)
        joined = "\n".join(lines).strip()
        if len(joined) > MAX_OCR_CHARS:
            joined = joined[:MAX_OCR_CHARS].rstrip() + "\n…（文字过长，已截断）"
        return joined, lines, ""
    except Exception as exc:
        return "", [], ("OCR 识别失败: " + str(exc)[:160])


def save_image_data_url(data_url, filename=""):
    """Validate, store and OCR one uploaded image. Returns public metadata."""
    from PIL import Image

    raw = data_url_to_bytes(data_url)
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("单张图片不能超过 12 MB")
    try:
        probe = Image.open(io.BytesIO(raw))
        fmt = (probe.format or "").upper()
        width, height = probe.size
        if fmt not in FORMATS:
            raise ValueError("仅支持 PNG / JPG / WEBP / GIF / BMP 图片")
        if width * height > MAX_PIXELS:
            raise ValueError("图片分辨率过大（超过 4000 万像素）")
        probe.load()
    except ValueError:
        raise
    except Exception:
        raise ValueError("无法解析图片，请确认文件是有效图片")

    ext, mime = FORMATS[fmt]
    uid = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:10]
    file_name = uid + "." + ext
    ensure_upload_dir()
    (UPLOAD_DIR / file_name).write_bytes(raw)

    # OCR on a normalized RGB image (transparent PNGs get a white backdrop).
    try:
        img = Image.open(io.BytesIO(raw))
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            ocr_src = bg
        else:
            ocr_src = img.convert("RGB")
        avg_color = _avg_hex(ocr_src)
    except Exception:
        ocr_src = None
        avg_color = ""

    ocr_text, lines, ocr_error = ("", [], "图片解码失败")
    if ocr_src is not None:
        ocr_text, lines, ocr_error = _run_ocr(ocr_src)

    safe_name = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", str(filename or "").strip())[:80]
    if not safe_name:
        safe_name = "图片." + ext
    if "." not in safe_name:
        safe_name += "." + ext

    if ocr_text:
        preview = re.sub(r"\s+", " ", ocr_text).strip()[:70]
        summary = f"识别到 {len(lines)} 行文字：{preview}"
    elif ocr_error:
        summary = f"图片 {width}×{height}，未能识别文字（{ocr_error[:60]}）"
    else:
        summary = f"图片 {width}×{height}，未识别到文字（{_tone_name(avg_color)}画面）"

    item = {
        "id": uid,
        "name": safe_name,
        "url": "/api/uploads/" + file_name,
        "file": file_name,
        "width": width,
        "height": height,
        "format": fmt,
        "size_bytes": len(raw),
        "avg_color": avg_color,
        "ocr_text": ocr_text,
        "ocr_lines": len(lines),
        "ocr_error": ocr_error,
        "summary": summary,
        "created_at": int(time.time()),
    }
    meta = _load_meta()
    meta[uid] = item
    # Keep metadata bounded.
    if len(meta) > 500:
        for old_key in sorted(meta, key=lambda k: meta[k].get("created_at", 0))[: len(meta) - 500]:
            meta.pop(old_key, None)
    _save_meta(meta)
    return _public(item)


def get_attachment(uid):
    item = _load_meta().get(str(uid or ""))
    return _public(item) if item else None


def attachments_by_ids(ids):
    if not isinstance(ids, list):
        return []
    out = []
    seen = set()
    for raw in ids[:4]:
        uid = str(raw or "")
        if not uid or uid in seen:
            continue
        seen.add(uid)
        item = get_attachment(uid)
        if item:
            out.append(item)
    return out


def upload_path(file_name):
    """Resolve a single upload filename safely (no traversal)."""
    name = Path(str(file_name or "")).name
    if not name or name == "meta.json" or name != str(file_name or ""):
        return None
    target = (UPLOAD_DIR / name).resolve()
    try:
        if not str(target).startswith(str(UPLOAD_DIR.resolve()) + "\\"):
            return None
    except Exception:
        return None
    return target if target.is_file() else None


def multimodal_context(attachments, max_chars=4200):
    """Build the prompt block injected before the model sees the user message."""
    items = [a for a in (attachments or []) if isinstance(a, dict)]
    if not items:
        return ""
    parts = ["【用户上传了图片，以下为本地 OCR / 图像分析结果】"]
    budget = max(600, int(max_chars) - 220)
    for idx, a in enumerate(items, 1):
        name = str(a.get("name") or f"图片{idx}")
        w, h = a.get("width") or "?", a.get("height") or "?"
        fmt = a.get("format") or "图片"
        head = f"图片{idx}：{name}（{w}×{h}，{fmt}）"
        ocr = str(a.get("ocr_text") or "").strip()
        if ocr:
            snippet = ocr
            if len(snippet) > budget:
                snippet = snippet[:budget].rstrip() + "\n…（OCR 文本过长，已截断）"
            block = head + "\n识别到的文字：\n" + snippet
            budget = max(300, budget - len(snippet) - len(head) - 40)
        else:
            note = str(a.get("summary") or "未识别到文字")
            err = str(a.get("ocr_error") or "")
            block = head + "\n" + note + (("（" + err + "）") if err and err not in note else "")
            budget = max(300, budget - len(block) - 40)
        parts.append(block)
    parts.append("请结合以上图片内容回答用户问题。OCR 可能有少量误差，涉及关键代码、数字或报错时请以图片文字为准并说明依据。")
    text = "\n\n".join(parts)
    return text[: int(max_chars)]


def clean_attachments(items):
    """Sanitize attachment metadata before saving to chat history."""
    if not isinstance(items, list):
        return []
    out = []
    for item in items[:4]:
        pub = _public(item)
        if pub and pub.get("id") and pub.get("url"):
            out.append(pub)
    return out
