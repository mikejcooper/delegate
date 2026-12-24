"""The Watch tab's requests: its data (today, raw captures, the agent folders, the live strip) and its few actions
(pause, start an agent, a dev run, Summarise / Draft a standup, an agent idea's decision). One answer per request.

The board (scripts/serve_board.py) serves the Watch tab's pages itself and sends every other Memory request here,
run with the Mac app's own Python (~/.delegate/.venv: the app's code needs Pillow and Apple's frameworks), so the
board stays the only server the tab talks to. The app's code (plugin/mac) is on the path next to this folder.

    handle(method, path, body) -> (status, content type, bytes)       path with its query string; body for POST
    python memory_api.py        reads {"method", "path", "body"} (body base64) on stdin, writes
                                {"status", "type", "body"} (body base64) on stdout: how the board calls it
"""
import base64
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
if HERE.parent.name == "dashboard":              # in the plugin: the Mac app's code is in plugin/mac (installed: one folder)
    for p in (HERE.parent.parent / "mac", HERE):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

JSON = "application/json"


def _json(obj):
    return 200, JSON, json.dumps(obj, ensure_ascii=False).encode()


def _empty():
    return 204, "text/plain", b""


def get(path, query):
    """GET routes. None: not a Memory route."""
    q = parse_qs(query)
    if path == "/live.json":                            # the board's Memory strip: counts and app names only
        import live_status
        return _json(live_status.live())
    if path == "/memory-status":
        import memory_build
        f = memory_build.STATUS
        return (200, JSON, f.read_bytes()) if f.exists() else (404, "text/plain", b"")
    if path == "/today/actions":                        # saved action results for a period
        import datetime as dt
        import today
        try:
            s, e = dt.date.fromisoformat(q["start"][0]), dt.date.fromisoformat(q["end"][0])
        except (KeyError, ValueError):
            return 400, "text/plain", b""
        return _json(today.cached_actions(s, e))
    if path == "/memory/agent-file":                    # the Build page's "Files behind it" (an older agent's folder)
        import today
        try:
            text = today.agent_file(q.get("src", [""])[0], q["idea"][0], q["f"][0])
        except (KeyError, OSError):
            return 404, "text/plain", b""
        return 200, "text/plain; charset=utf-8", text.encode()
    if path.startswith("/raw/"):                        # raw-data page: each capture's screen, rebuilt
        import raw_view
        if path == "/raw/sources":
            return _json(raw_view.sources())
        try:
            ctx = raw_view.source((q.get("src") or [""])[0])
            ctx.__enter__()
        except FileNotFoundError:
            return 404, "text/plain", b""
        try:
            if path == "/raw/days":
                return _json(raw_view.days())
            if path == "/raw/list" and "day" in q:
                return _json(raw_view.day_list(q["day"][0]))
            if path == "/raw/agents":
                return _json(raw_view.agents())
            if path == "/raw/calls":
                return _json({**raw_view.calls(), **raw_view.trial()})
            if path == "/raw/call" and "kind" in q:
                return _json(raw_view.call_example(q["kind"][0]))
            if path == "/raw/goals":
                return _json(raw_view.goals())
            if path == "/raw/topics":
                return _json(raw_view.topics((q.get("src") or [""])[0]))
            if path == "/raw/topic" and "t" in q:
                return _json(raw_view.topic_blocks(q["t"][0]))
            if path == "/raw/summary" and "day" in q:
                return _json(raw_view.summary(q["day"][0]))
            if path in ("/raw/threads", "/raw/paths") and "day" in q:
                return _json(raw_view.threads(q["day"][0]))
            if path == "/raw/blocks" and "day" in q:
                return _json(raw_view.blocks(q["day"][0]))
            if path == "/raw/hsteps" and "day" in q:
                return _json(raw_view.hsteps(q["day"][0]))
            if path == "/raw/capture" and "id" in q:
                c = raw_view.capture(int(q["id"][0]))
                return _json(c) if c else (404, "text/plain", b"")
            m = re.fullmatch(r"/raw/shot/(\d+)\.jpg", path)
            if m:
                b = raw_view.shot_jpeg(int(m.group(1)), marked="plain" not in q)
                return (200, "image/jpeg", b) if b else (404, "text/plain", b"")
        finally:
            ctx.__exit__(None, None, None)
        return 404, "text/plain", b""
    if path == "/memory/built":                         # the Build page's Versions tab: how a workflow's agent was built
        import today
        try:
            return _json(today.built_story((q.get("src") or [""])[0], q["agent"][0]) or {})
        except (KeyError, FileNotFoundError):
            return 404, "text/plain", b""
    if path == "/memory/improving":                     # the Build page's Overview: agent ideas that change this workflow
        import today
        try:
            src = (q.get("src") or [""])[0]
            return _json({"ideas": today.improving(src, q["skill"][0]), "missed": today.missed(src, q["skill"][0]),
                          "past": today.past_changes(src, q["skill"][0])})
        except (KeyError, FileNotFoundError):
            return _json({"ideas": []})
    if path == "/memory/ideas":                         # the Build page's Ideas: each suggested agent's page there
        import today
        try:
            return _json({"ideas": today.builder_ideas((q.get("src") or [""])[0])})
        except FileNotFoundError:
            return _json({"ideas": []})
    if path == "/memory/ready":                         # + Build's From your memory: ideas ready to build
        import today
        try:
            return _json({"ideas": today.ready_to_build((q.get("src") or [""])[0])})
        except FileNotFoundError:
            return _json({"ideas": []})
    if path == "/dev/status":                           # Watch tab dev footer: the running pipeline job
        import devtools
        return _json(devtools.status())
    if path == "/today-data":
        import today
        try:
            return _json(today.view((q.get("src") or [""])[0]))
        except FileNotFoundError:
            return 404, "text/plain", b""
    return None


def post(path, body):
    """POST routes: the Watch tab's own actions on this Mac's memory. None: not a Memory route."""
    try:
        d = json.loads(body or b"{}")
    except ValueError:
        return 400, "text/plain", b""
    if path == "/memory/catchup":                       # Catch up now, when memory is behind
        import today
        if d.get("what") == "agents":                   # Suggested agents' Run now
            return _json(today.request_find())
        return _json(today.request_catchup())
    if path == "/memory/pause":                         # {"paused": bool, "minutes": n | null (until resumed)}
        import today
        m = d.get("minutes")
        if "paused" not in d or not (m is None or (isinstance(m, int) and 0 < m <= 7 * 24 * 60)):
            return 400, "text/plain", b""
        today.set_paused(bool(d["paused"]), m)
        return _empty()
    if path == "/memory/deep-start":                    # an agent idea's Chat about this agent / Start the deep dive / Start over
        import today
        try:
            m = d.get("mode") if d.get("mode") in ("deep", "reset") else "chat"
            skip = [str(x)[:300] for x in (d.get("skip") or [])][:10]
            return _json(today.deep_start(d.get("src", ""), d["name"], str(d.get("note") or "")[:2000], m,
                                          str(d.get("goal") or "")[:500], skip, bool(d.get("again"))))
        except (KeyError, ValueError, FileNotFoundError):
            return 400, "text/plain", b""
    if path == "/memory/make-start":                    # an update's Make: the changes ticked, into make.json
        import today
        try:
            if d.get("implement"):                       # What I'd change's Implement: the changes unticked come out first
                return _json(today.implement_start(d.get("src", ""), d["name"], [str(x)[:300] for x in (d.get("off") or [])][:20]))
            picks = "reset" if d.get("reset") else {str(k)[:4]: v for k, v in (d.get("picks") or {}).items() if v in ("tick", "cross")}
            return _json(today.make_start(d.get("src", ""), d["name"], picks, str(d.get("note") or "")[:2000]))
        except (KeyError, ValueError, FileNotFoundError):
            return 400, "text/plain", b""
    if path == "/memory/real":                          # It's real, on work the agent finder left out as a test
        import today
        try:
            return _json(today.mark_real(d.get("src", ""), str(d["what"])[:300], str(d.get("when") or "")[:100],
                                         bool(d.get("on", True))))
        except (KeyError, ValueError, FileNotFoundError):
            return 400, "text/plain", b""
    if path == "/memory/not-now":                       # Not now on a suggested agent, or Bring back
        import today
        try:
            return _json(today.set_not_now(d.get("src", ""), str(d["name"])[:200], bool(d.get("on", True))))
        except (KeyError, ValueError, FileNotFoundError):
            return 400, "text/plain", b""
    if path == "/memory/missed":                        # You missed this, on a workflow's page: for the next finder run
        import today
        try:
            return _json(today.mark_missed(d.get("src", ""), str(d["skill"])[:120], str(d["text"])[:400], bool(d.get("remove"))))
        except (KeyError, ValueError, FileNotFoundError):
            return 400, "text/plain", b""
    if path == "/memory/look-start":                    # Look into it, on a goal or pattern with no agent
        import today
        try:
            return _json(today.look_start(d.get("src", ""), d["kind"], str(d["text"])[:500], bool(d.get("stop"))))
        except (KeyError, StopIteration, ValueError, FileNotFoundError):
            return 400, "text/plain", b""
    if path == "/memory/deep-mark":                     # the Steps page: Fine on a choice, No on a suggested step
        import today
        try:
            return _json(today.deep_mark(d.get("src", ""), d["name"], d["kind"], int(d["i"]), bool(d.get("on", True))))
        except (KeyError, ValueError, TypeError, FileNotFoundError):
            return 400, "text/plain", b""
    if path == "/memory/suggestion":                    # the Build page: dismiss a suggested change, say why, or bring it back
        import today
        try:
            if d.get("skill"):                           # a change the agent finder suggests, by its wording
                return _json(today.set_change(d.get("src", ""), str(d["skill"])[:120], str(d["what"])[:400],
                                              d.get("status", "dismissed"), str(d.get("why") or "")[:300], str(d.get("where") or "")[:200]))
            return _json(today.set_suggestion(d.get("src", ""), d["agent"], d["id"], d.get("status", "dismissed"),
                                              str(d.get("why") or "")))
        except (KeyError, ValueError, FileNotFoundError):
            return 400, "text/plain", b""
    if path == "/dev/run":                              # Watch tab dev footer: run one pipeline step on days
        import devtools
        try:
            return _json(devtools.start(d["step"], d["days"]))
        except (KeyError, ValueError) as ex:
            return _json({"error": str(ex) or "bad request"})
    if path == "/reveal-memory":                        # "Show folder" opens the memory in Finder
        import subprocess
        import memory_build
        subprocess.run(["open", str(memory_build.MEMORY_DIR)], check=False)
        return _empty()
    if path == "/today/action":                         # Summarise / Draft a standup (Sonnet)
        import datetime as dt
        import today
        try:
            s, e = dt.date.fromisoformat(d["start"]), dt.date.fromisoformat(d["end"])
            return _json(today.run_action(d["action"], s, e, str(d.get("label", ""))[:80]))
        except (AssertionError, KeyError, ValueError) as ex:
            return _json({"error": str(ex) or "bad request"})
        except Exception as ex:   # noqa: BLE001
            return _json({"error": "Claude call failed: " + str(ex)[:200]})
    if path == "/agents/decision":                      # an agent idea's Set it up / Keep watching / Not useful
        import today
        try:
            assert re.fullmatch(r"((idea|job):)?[\w-]+", d["id"])
            today.set_decision(d["id"], d["choice"])
        except Exception:   # noqa: BLE001
            return 400, "text/plain", b""
        return _empty()
    return None


def handle(method, path, body=b""):
    u = urlparse(path)
    got = get(u.path, u.query) if method == "GET" else post(u.path, body) if method == "POST" else None
    return got or (404, "text/plain", b"")


if __name__ == "__main__":
    req = json.loads(sys.stdin.read() or "{}")
    try:
        code, ctype, out = handle(req.get("method", "GET"), req.get("path", "/"),
                                  base64.b64decode(req.get("body") or ""))
    except Exception as ex:   # noqa: BLE001
        code, ctype, out = 500, "text/plain", f"{type(ex).__name__}: {ex}".encode()[:500]
    sys.stdout.write(json.dumps({"status": code, "type": ctype, "body": base64.b64encode(out).decode()}))
    sys.stdout.flush()
    os.close(1)          # the answer is complete: the board stops reading here, while a dev run (a thread) carries on
