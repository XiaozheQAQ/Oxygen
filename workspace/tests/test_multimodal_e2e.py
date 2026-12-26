# -*- coding: utf-8 -*-
import base64
import io
import json
import sys
import time
import urllib.error
import urllib.request

from PIL import Image, ImageDraw, ImageFont

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8765"


def post_json(path, payload, timeout=180):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode("utf8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf8")


def sse_chat(payload, timeout=240):
    req = urllib.request.Request(
        BASE + "/api/chat",
        data=json.dumps(payload).encode("utf8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    events = {"delta": "", "done": None, "error": "", "status": []}
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        buf = ""
        while True:
            raw = r.readline()
            if not raw:
                break
            line = raw.decode("utf8", "replace").rstrip("\r\n")
            if line.startswith("event:"):
                buf = line[6:].strip()
            elif line.startswith("data:"):
                try:
                    data = json.loads(line[5:].strip())
                except Exception:
                    continue
                if buf == "delta":
                    events["delta"] += data.get("text") or ""
                elif buf == "done":
                    events["done"] = data
                elif buf == "error":
                    events["error"] = data.get("message") or str(data)
                elif buf == "status":
                    events["status"].append(data)
    events["elapsed"] = round(time.time() - t0, 1)
    return events


def make_image():
    img = Image.new("RGB", (900, 420), "white")
    d = ImageDraw.Draw(img)
    font_path = r"C:/Windows/Fonts/msyhbd.ttc"
    if not __import__("os").path.exists(font_path):
        font_path = r"C:/Windows/Fonts/msyh.ttc"
    f = ImageFont.truetype(font_path, 42)
    lines = ["订单金额：1280 元", "客户：星河科技", "日期：2026-12-26"]
    y = 35
    for line in lines:
        d.text((36, y), line, fill=(15, 15, 15), font=f)
        y += 115
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    return raw, "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def main():
    raw, data_url = make_image()
    print("1) upload image ...")
    code, body = post_json("/api/uploads", {"name": "订单截图.png", "data_url": data_url}, timeout=90)
    print("   status", code)
    data = json.loads(body)
    if code != 200 or not data.get("ok"):
        raise SystemExit("upload failed: " + body[:500])
    item = data["item"]
    print("   id", item["id"], "size", item["width"], "x", item["height"])
    print("   ocr_lines", item.get("ocr_lines"), "ocr_error", item.get("ocr_error"))
    print("   ocr_text", repr((item.get("ocr_text") or "")[:240]))
    if "1280" not in (item.get("ocr_text") or ""):
        raise SystemExit("OCR did not capture 1280: " + repr(item.get("ocr_text")))
    if "星河" not in (item.get("ocr_text") or ""):
        print("   WARN: 星河 not in OCR, continuing")

    print("2) fetch uploaded image ...")
    with urllib.request.urlopen(BASE + item["url"], timeout=20) as r:
        got = r.read()
        ctype = r.headers.get("Content-Type")
    if got != raw:
        raise SystemExit("served image bytes differ")
    print("   ok", len(got), ctype)

    print("3) chat with image attachment ...")
    events = sse_chat({
        "message": "图片里的订单金额是多少元？只回答数字，不要解释。",
        "mode": "auto",
        "attachments": [item["id"]],
    })
    print("   elapsed", events["elapsed"], "s; status:", events["status"])
    if events["error"]:
        raise SystemExit("chat error: " + events["error"])
    reply = (events["done"] or {}).get("message", {}).get("content", "") or events["delta"]
    print("   reply:", repr(reply[:300]))
    if "1280" not in reply:
        raise SystemExit("model reply did not use image OCR content: " + repr(reply[:400]))

    print("4) history check ...")
    with urllib.request.urlopen(BASE + "/api/history", timeout=20) as r:
        hist = json.loads(r.read().decode("utf8"))
    msgs = hist.get("messages") or []
    user = msgs[-2] if len(msgs) >= 2 else {}
    print("   last user:", repr(user.get("content")), "attachments:", len(user.get("attachments") or []))
    if not user.get("attachments"):
        raise SystemExit("history missing attachments")
    if user.get("content") != "图片里的订单金额是多少元？只回答数字，不要解释。":
        raise SystemExit("history user content polluted with OCR context: " + repr(user.get("content")))
    if "1280" not in (user["attachments"][0].get("ocr_text") or ""):
        raise SystemExit("history attachment missing OCR text")
    print("MULTIMODAL_E2E_OK")


if __name__ == "__main__":
    main()
