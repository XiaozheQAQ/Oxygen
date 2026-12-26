# -*- coding: utf-8 -*-
"""Deterministic intelligence/accuracy benchmark for Oxygen Agent models.

Usage (from workspace):
  python -B src/eval_agent.py --base http://127.0.0.1:18090 --out eval/agent_eval_baseline.json
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

import requests

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK / "src"))
sys.path.insert(0, str(WORK / "cache/vendor"))

from chat import SYS_PROMPT as ENCY_PROMPT
from office_tools import OFFICE_SYS_PROMPT, parse_spec, export_spec
from build_office_corpus import CODE_SYS_PROMPT

BENCH = WORK / "eval" / "agent_bench.jsonl"
MAMMALS = {
    "猫", "狗", "老虎", "虎", "大象", "鲸鱼", "鲸", "海豚", "兔子", "兔", "牛", "羊", "山羊", "绵羊",
    "马", "熊猫", "大熊猫", "狮子", "猴子", "蝙蝠", "老鼠", "鼠", "鹿", "熊", "狼", "狐狸", "长颈鹿",
    "斑马", "袋鼠", "考拉", "树袋熊", "河马", "犀牛", "海豹", "海狮", "刺猬", "松鼠", "人类", "猩猩",
}


def norm(s):
    return re.sub(r"[ \t\r\n，,。；;：:、！!？?\"'“”‘’（）()【】\[\]]+", "", str(s or "").lower())


def extract_numbers(text):
    return [float(x) for x in re.findall(r"[-+]?\d+(?:\.\d+)?", str(text or ""))]


def answer_segment(text):
    lines = re.findall(r"答案\s*[：:]\s*([^\n]+)", str(text or ""))
    if lines:
        return lines[-1]
    return str(text or "")


def grade_number(row, reply):
    seg = answer_segment(reply)
    m = re.search(r"([-+]?\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", seg)
    val = None
    if m:
        den = float(m.group(2))
        if den:
            val = float(m.group(1)) / den
    if val is None:
        nums = extract_numbers(seg) or extract_numbers(reply)
        if not nums:
            return False, "未找到数字"
        val = nums[-1]
    exp = float(row["expected"])
    tol = float(row.get("tolerance", max(1e-6, abs(exp) * 1e-4)))
    ok = abs(val - exp) <= tol
    return ok, "" if ok else f"得到 {val}，期望 {exp}"


def grade_keywords(row, reply):
    text = norm(reply)
    missing = []
    for group in row["expected"]:
        if not any(norm(alt) in text for alt in group):
            missing.append("|".join(group))
    return (not missing), "" if not missing else "缺少关键词: " + "; ".join(missing)


def grade_code(row, reply):
    m = re.search(r"```(?:python|py)?\s*\n([\s\S]*?)```", str(reply or ""), flags=re.I)
    code = m.group(1) if m else str(reply or "")
    code = code.strip()
    if not code:
        return False, "无代码"
    if re.search(r"(?i)\b(?:os|sys|subprocess|shutil|socket|requests|urllib|pathlib|pickle|ctypes)\b|__import__|\beval\s*\(|\bexec\s*\(|\bopen\s*\(", code):
        return False, "代码包含受限调用"
    script = code + "\n" + row.get("tests", "")
    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            r = subprocess.run([sys.executable, "-I", "-c", script], cwd=td, env=env,
                               capture_output=True, text=True, timeout=6)
        except subprocess.TimeoutExpired:
            return False, "代码运行超时"
        if r.returncode != 0:
            return False, "断言失败: " + (r.stderr or r.stdout or "")[-240:].replace("\n", " ")
    return True, ""


def parse_json_reply(reply):
    text = str(reply or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.I)
    if m:
        text = m.group(1).strip()
    try:
        i, j = text.find("{"), text.rfind("}")
        k, l = text.find("["), text.rfind("]")
        if i >= 0 and j > i and (k < 0 or i < k):
            raw = text[i:j + 1]
        elif k >= 0 and l > k:
            raw = text[k:l + 1]
        else:
            raw = text
        return json.loads(raw)
    except Exception as exc:
        raise ValueError("JSON 解析失败: " + str(exc)[:100])


def grade_json(row, reply):
    try:
        data = parse_json_reply(reply)
    except ValueError as exc:
        return False, str(exc)
    if not isinstance(data, dict):
        return False, "不是 JSON 对象"
    got = data.get("answer")
    try:
        ok = got is not None and abs(float(got) - float(row["expected"])) < 1e-6
    except Exception:
        ok = False
    return ok, "" if ok else f"answer={got!r}"


def grade_json_order(row, reply):
    try:
        data = parse_json_reply(reply)
    except ValueError as exc:
        return False, str(exc)
    if not isinstance(data, dict):
        return False, "不是 JSON 对象"
    if "张三" not in str(data.get("customer", "")):
        return False, f"customer={data.get('customer')!r}"
    try:
        if abs(float(data.get("total")) - 1280) > 1e-6:
            return False, f"total={data.get('total')!r}"
    except Exception:
        return False, f"total={data.get('total')!r}"
    items = data.get("items")
    if not isinstance(items, list) or len(items) != 2:
        return False, f"items={items!r}"
    def has_item(kw, qty):
        for it in items:
            if isinstance(it, dict) and kw in str(it.get("name", "")):
                try:
                    if abs(float(it.get("qty")) - qty) < 1e-6:
                        return True
                except Exception:
                    pass
        return False
    if not has_item("键盘", 2) or not has_item("鼠标", 1):
        return False, f"items={items!r}"
    return True, ""


def grade_json_list(row, reply):
    try:
        data = parse_json_reply(reply)
    except ValueError as exc:
        return False, str(exc)
    if not isinstance(data, list):
        return False, "不是 JSON 数组"
    return data == row["expected"], "" if data == row["expected"] else f"got={data!r}"


def grade_list_lines(row, reply):
    text = str(reply or "").strip()
    m = re.search(r"```(?:markdown|md|text)?\s*([\s\S]*?)```", text, flags=re.I)
    if m:
        text = m.group(1).strip()
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    if len(lines) != int(row.get("expected_lines", 0)):
        return False, f"应 {row.get('expected_lines')} 行，实际 {len(lines)} 行"
    prefix = row.get("prefix", "")
    if prefix and any(not x.startswith(prefix) for x in lines):
        return False, "存在不以指定前缀开头的行"
    low = text.lower()
    for group in row.get("must_contain", []):
        if not any(str(x).lower() in low for x in group):
            return False, "缺少必要内容: " + "|".join(group)
    return True, ""


def grade_last_line_token(row, reply):
    lines = [x.strip() for x in str(reply or "").splitlines() if x.strip()]
    if not lines:
        return False, "空回复"
    last = lines[-1]
    found = re.findall(r"[ABC甲乙丙]", last)
    exp = str(row["expected"])
    if len(found) == 1 and found[0] == exp:
        return True, ""
    return False, f"最后一行未给出唯一答案 {exp}: {last[:60]}"


def grade_exact_lower(row, reply):
    got = re.sub(r"[\s`'\"“”‘’]+", "", str(reply or "")).lower()
    exp = re.sub(r"[\s`'\"“”‘’]+", "", str(row["expected"])).lower()
    ok = got == exp
    return ok, "" if ok else f"got={got!r}"


def grade_tokens(row, reply):
    toks = re.findall(r"[a-z]+", str(reply or "").lower())
    exp = [str(x).lower() for x in row["expected"]]
    ok = toks == exp
    return ok, "" if ok else f"tokens={toks!r}"


def is_prime_int(n):
    if n < 2:
        return False
    i = 2
    while i * i <= n:
        if n % i == 0:
            return False
        i += 1
    return True


def grade_primes(row, reply):
    nums = [int(x) for x in re.findall(r"\d+", str(reply or ""))]
    if len(nums) != 3:
        return False, f"应输出 3 个数字，实际 {nums}"
    if not all(is_prime_int(x) for x in nums):
        return False, f"含非质数: {nums}"
    return True, ""


def grade_mammals(row, reply):
    lines = [x.strip() for x in str(reply or "").splitlines() if x.strip()]
    if len(lines) != 3:
        return False, f"应输出 3 行，实际 {len(lines)} 行"
    bad = []
    for line in lines:
        clean = re.sub(r"[。.,，、;；:：!！]+$", "", line).strip()
        if clean not in MAMMALS:
            bad.append(line)
    return (not bad), "" if not bad else "非预期哺乳动物: " + ", ".join(bad)


def grade_office(row, reply):
    try:
        spec = parse_spec(reply, allowed_type=row["expected"])
    except Exception as exc:
        return False, "规格解析失败: " + str(exc)[:160]
    if row.get("min_sections") and len(spec.get("sections") or []) < row["min_sections"]:
        return False, f"sections={len(spec.get('sections') or [])}"
    if row.get("min_slides") and len(spec.get("slides") or []) < row["min_slides"]:
        return False, f"slides={len(spec.get('slides') or [])}"
    if row.get("min_sheets") and len(spec.get("sheets") or []) < row["min_sheets"]:
        return False, f"sheets={len(spec.get('sheets') or [])}"
    if row.get("min_rows"):
        for sh in spec.get("sheets") or []:
            if len(sh.get("rows") or []) < int(row["min_rows"]):
                return False, f"sheet rows={len(sh.get('rows') or [])} < {row['min_rows']}"
    if row.get("expected_filename"):
        if str(row["expected_filename"]) not in str(spec.get("filename") or ""):
            return False, f"filename={spec.get('filename')!r}"
    try:
        with tempfile.TemporaryDirectory() as td:
            meta = export_spec(spec, outdir=Path(td))
            files = [p for p in Path(td).rglob("*") if p.is_file()]
            if not files:
                return False, "未导出文件: " + str(meta)[:120]
    except Exception as exc:
        return False, "导出失败: " + str(exc)[:160]
    return True, ""


def grade(row, reply):
    g = row["grader"]
    if g == "number":
        return grade_number(row, reply)
    if g == "keywords":
        return grade_keywords(row, reply)
    if g == "code":
        return grade_code(row, reply)
    if g == "json_answer":
        return grade_json(row, reply)
    if g == "json_order":
        return grade_json_order(row, reply)
    if g == "json_list":
        return grade_json_list(row, reply)
    if g == "list_lines":
        return grade_list_lines(row, reply)
    if g == "last_line_token":
        return grade_last_line_token(row, reply)
    if g == "exact_lower":
        return grade_exact_lower(row, reply)
    if g == "tokens":
        return grade_tokens(row, reply)
    if g == "primes":
        return grade_primes(row, reply)
    if g == "mammals":
        return grade_mammals(row, reply)
    if g == "max_chars_keywords":
        text = re.sub(r"\s+", "", str(reply or ""))
        if len(text) > int(row.get("max_chars", 40)):
            return False, f"字数 {len(text)} 超过 {row.get('max_chars')}"
        return grade_keywords(row, reply)
    if g == "office":
        return grade_office(row, reply)
    return False, "未知评分器 " + str(g)


def system_for(row):
    if row["category"] == "office":
        return OFFICE_SYS_PROMPT
    if row["category"] == "code":
        return CODE_SYS_PROMPT
    return ENCY_PROMPT


def run(base, out_path, limit=0, bench=None):
    bench_path = Path(bench) if bench else BENCH
    rows = [json.loads(l) for l in bench_path.read_text(encoding="utf8").splitlines() if l.strip()]
    if limit:
        rows = rows[:limit]
    base = base.rstrip("/")
    results = []
    t_start = time.time()
    for idx, row in enumerate(rows, 1):
        prompt = row["prompt"]
        system = system_for(row)
        max_tokens = 3000 if row["category"] == "office" else 1000
        payload = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": 0.0, "top_p": 1.0, "seed": 42, "max_tokens": max_tokens, "stream": False,
        }
        t0 = time.time()
        error = ""
        reply = ""
        try:
            r = requests.post(base + "/v1/chat/completions", json=payload, timeout=180)
            data = r.json()
            if "choices" not in data:
                error = str(data)[:240]
            else:
                c = data["choices"][0]
                reply = (c.get("message") or {}).get("content") or ""
                if c.get("finish_reason") == "length":
                    error = "truncated"
        except Exception as exc:
            error = str(exc)[:240]
        latency = round(time.time() - t0, 2)
        if error and not reply:
            passed, reason = False, error
        else:
            passed, reason = grade(row, reply)
        results.append(dict(id=row.get("id", str(idx)), category=row["category"], passed=bool(passed),
                            reason=reason, reply=reply[:4000], latency=latency, error=error))
        mark = "PASS" if passed else "FAIL"
        print(f"[{idx:02d}/{len(rows)}] {mark} {row['category']:9s} {row.get('id','')} {reason[:100]}", flush=True)
    by_cat = defaultdict(lambda: [0, 0])
    lat = []
    for r in results:
        by_cat[r["category"]][0] += 1 if r["passed"] else 0
        by_cat[r["category"]][1] += 1
        lat.append(r["latency"])
    total_pass = sum(1 for r in results if r["passed"])
    summary = {
        "total": len(results), "passed": total_pass,
        "accuracy": round(total_pass / max(1, len(results)), 4),
        "by_category": {k: {"passed": v[0], "total": v[1], "accuracy": round(v[0] / v[1], 4)}
                        for k, v in sorted(by_cat.items())},
        "avg_latency_s": round(sum(lat) / max(1, len(lat)), 2),
        "elapsed_s": round(time.time() - t_start, 1),
    }
    report = dict(summary=summary, results=results)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print("SUMMARY", json.dumps(summary, ensure_ascii=False))
    for r in results:
        if not r["passed"]:
            print("FAIL_DETAIL", r["id"], r["category"], r["reason"][:160], "|", r["reply"][:160].replace("\n", " "))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:18090")
    ap.add_argument("--out", default=str(WORK / "eval" / "agent_eval.json"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--bench", default=str(BENCH))
    a = ap.parse_args()
    run(a.base, a.out, a.limit, a.bench)
