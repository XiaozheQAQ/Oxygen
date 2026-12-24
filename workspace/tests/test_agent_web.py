"""Live end-to-end checks for the Oxygen Web Agent.

Start the Web Agent first (chat.bat or `python -B src/webapp.py` in workspace),
then run from workspace:
    python tests/test_agent_web.py [http://127.0.0.1:8765]
"""
import io
import json
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8765"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import web_tools as WT


def get(path, timeout=60):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def post(path, obj, timeout=60):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(obj, ensure_ascii=False).encode("utf8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def sse(body):
    req = urllib.request.Request(
        BASE + "/api/chat",
        data=json.dumps(body, ensure_ascii=False).encode("utf8"),
        headers={"Content-Type": "application/json"},
    )
    events, event, data = [], "message", []
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            line = raw.decode("utf8", "replace").strip()
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
            elif line == "" and data:
                try:
                    events.append((event, json.loads("\n".join(data))))
                except Exception as exc:
                    events.append((event, {"raw": "\n".join(data), "err": str(exc)}))
                event, data = "message", []
    return events, time.time() - t0


def final(events):
    done = [d for k, d in events if k == "done"]
    assert done, f"no done event: {events[-2:]}"
    return done[-1]


def main():
    workers = base = None

    status, raw, headers = get("/api/health")
    assert status == 200 and json.loads(raw)["status"] == "ok", raw
    status, raw, _ = get("/api/state")
    state = json.loads(raw)
    assert status == 200 and state["current"] == "agent4b", state.get("current")
    assert state["ready"], state

    status, html, headers = get("/")
    assert status == 200 and b"<html" in html.lower()
    assert get("/static/app.js")[0] == 200 and get("/static/style.css")[0] == 200
    print("page/static OK")

    post("/api/reset", {})

    events, secs = sse(dict(message="用 Python 写一个函数，统计字符串中每个单词出现的次数并按次数排序。", mode="auto"))
    msg = final(events).get("message") or {}
    assert msg.get("kind") == "code" and "```" in msg.get("content", ""), msg
    print("code OK", round(secs, 1), "s", len(msg.get("content", "")), "chars")

    checks = [
        ("md", "请生成一份接口说明 Markdown 文档，包含接口说明、参数表和返回示例。"),
        ("html", "写一个简单的贪吃蛇游戏（html）"),
        ("zip", "请生成一个项目资料包 zip，包含 README.md、接口说明.md 和 index.html。"),
    ]
    for typ, prompt in checks:
        # Unified C-end entry: route and artifact type both come from natural language.
        events, secs = sse(dict(message=prompt, mode="auto"))
        msg = final(events).get("message") or {}
        files = msg.get("files") or []
        assert msg.get("kind") == "office" and len(files) == 1, msg
        item = files[0]
        st, data, _ = get(item["url"])
        assert st == 200 and len(data) == item["size"] and data, (typ, st, len(data), item)
        if typ == "md":
            assert "#" in data.decode("utf8")
        elif typ == "html":
            page = data.decode("utf8")
            assert "<html" in page.lower() and "<script" in page.lower(), "generated HTML game must keep JavaScript"
            assert len(page) > 500, len(page)
            # The generated game must be playable: all core elements present.
            game_issues = WT.validate_game_html(page)
            assert not game_issues, game_issues
            html_url = item["url"]
            # The immediate short follow-up must reuse the file just generated.
            f_events, f_secs = sse(dict(message="游戏呢)", mode="auto"))
            f_done = final(f_events)
            f_msg = f_done.get("message") or {}
            f_files = f_msg.get("files") or []
            assert f_done.get("stats", {}).get("reused") is True, f_done
            assert f_msg.get("kind") == "office" and f_files and f_files[0]["url"] == html_url, f_msg
            print("followup reuse OK", round(f_secs, 2), "s", f_files[0]["name"])
        else:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = zf.namelist()
                assert len(names) >= 2 and any(n.endswith(".md") for n in names) and any(n.endswith(".html") for n in names), names
                for name in names:
                    assert zf.read(name), name
        print("office", typ, "OK", round(secs, 1), "s", item["name"], item["size"], "bytes")

    events, secs = sse(dict(message="Layui 最新版 CDN 怎么引入？", mode="auto"))
    done = final(events)
    msg = done.get("message") or {}
    assert msg.get("kind") == "search" and msg.get("sources"), msg
    assert "cdn.jsdelivr.net/npm/layui" in (msg.get("content") or ""), msg
    print("auto search OK", round(secs, 1), "s", len(msg.get("sources")), "sources")

    state = json.loads(get("/api/state")[1])
    root = Path(state["work_root"])
    test_name = f"_verify_{int(time.time())}_{os_pid()}"
    test_dir = root / test_name
    try:
        st, info = post("/api/work/mkdir", {"path": test_name})
        assert st == 200 and info["ok"], info
        st, info = post("/api/work/write", {"path": test_name + "/note.md", "content": "# hello\n",
                                            "overwrite": False, "confirm": False})
        assert st == 200 and info["ok"], info
        st, info, _ = get("/api/work/read?path=" + urllib.parse.quote(test_name + "/note.md", safe=""))
        assert st == 200 and json.loads(info)["content"] == "# hello\n"
        st, info = post("/api/work/write", {"path": test_name + "/note.md", "content": "blocked",
                                            "overwrite": True, "confirm": False})
        assert st == 400 and not info["ok"], info
        st, info = post("/api/work/write", {"path": test_name + "/note.md", "content": "# changed\n",
                                            "overwrite": True, "confirm": True})
        assert st == 200 and info["ok"] and info["file"]["backup"], info
        st, info, _ = get("/api/work/read?path=" + urllib.parse.quote(test_name + "/note.md", safe=""))
        assert st == 200 and json.loads(info)["content"] == "# changed\n"
        st, info, _ = get("/api/work/list?path=" + urllib.parse.quote(test_name, safe=""))
        assert st == 200 and "note.md" in [e["name"] for e in json.loads(info)["entries"]]
        st, info, _ = get("/api/work/download?path=" + urllib.parse.quote(test_name + "/note.md", safe=""))
        assert st == 200 and info == b"# changed\n"
        st, info, _ = get("/api/work/read?path=" + urllib.parse.quote("../escape.md", safe=""))
        assert st == 400, (st, info)
        print("work API OK", test_name)
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)
        post("/api/reset", {})

    print("DONE")


def os_pid():
    import os
    return os.getpid()


if __name__ == "__main__":
    main()
