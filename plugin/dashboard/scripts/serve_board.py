#!/usr/bin/env python3
"""Serve the board on 127.0.0.1 (port from paths.py: 8765 in-project), read-only.

The pages only read: every change (run, skip, mark, delete, the "Run each item once" switch) is a command the page
copies for the Claude chat, carried out there by the dispatcher (core-dispatcher, item_id.py). So the server has no
write endpoints for workflows or runs; those POSTs are refused. The one setting it saves itself is which model a
workflow runs on (/model, models.py): one word from a fixed list, only from the board's own page.
    python3 -I .claude/dashboard/scripts/serve_board.py
    python3 -I .claude/dashboard/scripts/serve_board.py --release    (the hooks, in the Claude app) stop a copy of
        the board running on its own in the background (started by the hooks before), so the app's preview can have
        the port; a copy the app started is left alone
    python3 -I .claude/dashboard/scripts/serve_board.py --register   (the hooks) add or update the board's entry,
        "delegate-dashboard", in the project's .claude/launch.json, so the Claude app can start and reopen it as a preview
    python3 -I .claude/dashboard/scripts/serve_board.py --install-agent    keep the board always on: a macOS login
        item (a LaunchAgent) starts this server at login and again whenever it stops, apart from the Claude app, so
        quitting the app no longer stops the board. While it is installed, the app's entry only connects to it
        ("url", no command) and --release leaves it running
    python3 -I .claude/dashboard/scripts/serve_board.py --ensure-agent     (the hooks) install that login item
        only where it is needed (macOS shows a "can run in the background" notice for each new one): when workflows
        start on their own (watch.py runs on), or settings.json says "board_always_on": true; keep one already there
        current; remove it when settings.json says false
    python3 -I .claude/dashboard/scripts/serve_board.py --uninstall-agent  remove that login item and stop its
        server; the app starts the board itself again, as before

The watchers run from here too: while the board is up (always, with the login item above, which turning woken runs on installs), a background thread runs
`watch.py tick` once a minute, which checks each watched source when it is due and starts a workflow's woken run
when something new arrived (watch.py). The pages still only read: the thread is the server's own clock, not an
endpoint, and settings.json "watch": false turns it off.

The Watch tab is served here too: its pages from the plugin's dashboard/memory/, and its data and its few actions
(pause, start an agent, a dev run, Summarise, an agent idea's decision) answered by dashboard/memory/memory_api.py,
run with the Mac app's own Python (~/.delegate/.venv). Those actions are the one other exception to read-only: they
change only this Mac's memory, never a workflow.

Started while another copy of the board already serves the port (the hooks start one in the background), it doesn't
fail: it waits, and takes over the port if that copy stops. So the app's preview (launch.json) and the hooks never
fight over the port, and the board stays up.
"""
import http.server
import json
import os
import re
import sys
import time
import subprocess
import threading
import urllib.request

HERE = os.path.dirname(os.path.realpath(__file__))     # real path: an old name (a link to this folder) is the same copy
sys.path.insert(0, HERE)
import paths  # noqa: E402  where code and data live (in-project or plugin)
BOARD = paths.CODE
for _d in paths.TRACE_DIRS:
    os.makedirs(_d, exist_ok=True)
PORT = paths.PORT
JUMP = {}
JUMP_CHAT = re.compile(r"local_[A-Za-z0-9-]{1,64}")
JUMP_TO = re.compile(r"/(workflow-viewer|workflows)\.html\?[A-Za-z0-9_=&%.:~-]{1,300}")
OPEN_TO = re.compile(r"/[a-z-]+\.html(\?[\w%&=.,:/+~-]*)?")   # a page /open may open


MEMORY = os.path.join(BOARD, "memory")      # the Watch tab: its pages and memory_api.py
MEMORY_PAGES = {"/today": "today.html", "/today.html": "today.html", "/raw": "raw.html",
                "/raw/steps_view.js": "steps_view.js"}
MEMORY_GET = ("/live.json", "/memory-status", "/today-data", "/today/actions", "/memory/agent-file", "/memory/built", "/memory/improving",
              "/memory/ready", "/memory/ideas", "/dev/status")
MEMORY_GET_PREFIX = ("/raw/",)
MEMORY_POST = ("/memory/pause", "/memory/deep-start", "/memory/look-start", "/dev/run", "/reveal-memory", "/today/action", "/agents/decision",
               "/memory/suggestion", "/memory/deep-mark", "/memory/real", "/memory/make-start", "/memory/missed", "/memory/catchup", "/memory/not-now")


def memory_page(clean):
    """A Watch tab page or script this server sends as a file, or None."""
    if clean.startswith(("/today/area/", "/today/thread/")):          # the dashboard's own page addresses
        return os.path.join(MEMORY, "today.html")
    if clean in MEMORY_PAGES:
        return os.path.join(MEMORY, MEMORY_PAGES[clean])
    if clean in ("/raw/vendor/steps.js", "/raw/vendor/steps.css", "/raw/vendor/path.js", "/raw/vendor/path.css"):    # the steps UI: the board's own
        return os.path.join(BOARD, clean.rsplit("/", 1)[1])
    return None


# an installed app's own icon, for the Watch page's agent cards (/app-icon?n=Slack): drawn once from the app on this
# Mac with macOS's own tools and kept in the user's cache. None when the app isn't installed (a website, say); the
# page then shows a letter instead.
APP_BUNDLES = {"Outlook": "Microsoft Outlook", "Chrome": "Google Chrome", "Claude Code": "Claude", "Excel": "Microsoft Excel",
               "Word": "Microsoft Word", "Teams": "Microsoft Teams", "Zoom": "zoom.us"}
ICON_JS = """ObjC.import('AppKit');
function run(argv) {
  const img = $.NSWorkspace.sharedWorkspace.iconForFile(argv[0]);
  img.size = $.NSMakeSize(64, 64);
  $.NSBitmapImageRep.imageRepWithData(img.TIFFRepresentation)
    .representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $()).writeToFileAtomically(argv[1], true);
}"""


# a website's icon (X, LinkedIn, Airbnb …) comes from the ones Chrome already keeps for sites the user visited, read
# from its icon store on this Mac (read-only, nothing sent anywhere): the icon most of that site's pages use.
SITE_DOMAINS = {"X": ["x.com", "twitter.com"], "LinkedIn": ["linkedin.com"], "Airbnb": ["airbnb.com", "airbnb.co.uk"],
                "Google": ["google.com/search"], "DocuSign": ["docusign.com", "docusign.net"], "Gmail": ["mail.google.com"],
                "GitHub": ["github.com"], "Figma": ["figma.com"], "WhatsApp": ["web.whatsapp.com"]}


def site_icon(name):
    import glob
    import sqlite3
    doms = SITE_DOMAINS.get(name)
    if not doms:
        return None
    votes, best = {}, {}
    for f in glob.glob(os.path.expanduser("~/Library/Application Support/Google/Chrome/*/Favicons")):
        try:
            con = sqlite3.connect(f"file:{f}?mode=ro&immutable=1", uri=True, timeout=2)
            for d in doms:
                for w, data in con.execute(
                        "select b.width, b.image_data from icon_mapping m join favicon_bitmaps b on b.icon_id = m.icon_id "
                        "where (m.page_url like ? or m.page_url like ?) and b.width <= 64",
                        (f"%://{d}" + ("%" if "/" in d else "/%"), f"%://www.{d}" + ("%" if "/" in d else "/%"))):
                    if not data or data[:4] != b"\x89PNG":
                        continue
                    key = bytes(data)
                    votes[key] = votes.get(key, 0) + 1
                    best[key] = w
            con.close()
        except sqlite3.Error:
            continue
    if not votes:
        return None
    return max(votes, key=lambda k: (votes[k], best[k]))


def app_icon(name):
    import re
    if not re.fullmatch(r"[A-Za-z0-9 .]{1,40}", name or ""):
        return None
    cache = os.path.join(os.path.expanduser("~/Library/Caches/delegate"), "app-icons")
    out = os.path.join(cache, name.replace(" ", "_") + ".png")
    if not os.path.isfile(out):
        app = APP_BUNDLES.get(name, name) + ".app"
        found = next((os.path.join(d, app) for d in ("/Applications", "/System/Applications",
                                                     "/System/Applications/Utilities", os.path.expanduser("~/Applications"))
                      if os.path.isdir(os.path.join(d, app))), None)
        if not found:
            png = site_icon(name)
            if not png:
                return None
            os.makedirs(cache, exist_ok=True)
            with open(out, "wb") as fh:
                fh.write(png)
            return png
        os.makedirs(cache, exist_ok=True)
        try:
            subprocess.run(["osascript", "-l", "JavaScript", "-e", ICON_JS, found, out + ".big.png"], timeout=10,
                           capture_output=True, check=True)
            subprocess.run(["sips", "-Z", "64", out + ".big.png", "--out", out], timeout=10, capture_output=True, check=True)
        except (subprocess.SubprocessError, OSError):
            return None
        finally:
            if os.path.exists(out + ".big.png"):
                os.remove(out + ".big.png")
    with open(out, "rb") as fh:
        return fh.read()


def memory_call(method, path, body=b""):
    """One Memory request through memory_api.py with the Mac app's Python: (status, type, bytes)."""
    import base64
    import memory_status
    home = memory_status.home()
    py = os.path.join(home, ".venv", "bin", "python")
    if not os.path.isfile(py):
        return 503, "text/plain", b"Delegate for Mac isn't installed"
    env = {"DAY_RECORDER_DATA": os.path.join(home, "data"), "HOME": os.path.expanduser("~"),
           "CLAUDE_PROJECT_DIR": paths.PROJECT}      # this board's folder: its workflows, to tell an agent idea's built one
    try:                                       # what the app itself runs with: PATH and the claude command
        with open(os.path.join(home, "env"), encoding="utf-8") as fh:
            for line in fh:
                k, _, v = line.strip().partition("=")
                if k and not k.startswith("#") and v:
                    env[k] = v
    except OSError:
        pass
    env.setdefault("PATH", "/usr/bin:/bin")
    req = json.dumps({"method": method, "path": path, "body": base64.b64encode(body).decode()}).encode()
    p = subprocess.Popen([py, "-I", os.path.join(MEMORY, "memory_api.py")], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home,
                         start_new_session=True)
    try:
        p.stdin.write(req)
        p.stdin.close()
        out = p.stdout.read()                  # ends when it has answered; a dev run carries on after that
        got = json.loads(out or b"{}")
        return int(got.get("status", 500)), str(got.get("type", "text/plain")), base64.b64decode(got.get("body") or "")
    except (OSError, ValueError) as err:
        return 500, "text/plain", str(err).encode()


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=BOARD, **kw)

    def translate_path(self, path):
        """Pages come from the code folder; generated data and screenshots from the data folder."""
        clean = path.split("?", 1)[0].split("#", 1)[0]
        if clean in paths.SERVED:
            return paths.SERVED[clean]
        for prefix, folder in paths.SERVED_DIRS.items():
            if clean.startswith(prefix):
                target = os.path.realpath(os.path.join(folder, os.path.normpath(clean[len(prefix):])))
                if target.startswith(os.path.realpath(folder) + os.sep):
                    return target
        return super().translate_path(path)

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_memory(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        """The bare address (what the Claude app's side pane opens from launch.json) is Build's Overview until something
        has run here, then the Inbox (paths.home_page), never a file list."""
        clean = self.path.split("?", 1)[0].split("#", 1)[0]
        page = memory_page(clean)
        if page and page.endswith("today.html") and "embed=1" not in self.path.split("?", 1)[-1].split("&"):
            # the Watch pages are a tab of the board: opened on their own, they open inside it (its top bar with
            # Inbox and Build page), at the same page
            from urllib.parse import quote
            self.send_response(302)
            self.send_header("Location", "/memory.html?at=" + quote(self.path, safe=""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if page:
            if not os.path.isfile(page):
                return self.send_memory(404, "text/plain", b"")
            ctype = "text/html; charset=utf-8" if page.endswith(".html") else \
                "text/css; charset=utf-8" if page.endswith(".css") else "text/javascript; charset=utf-8"
            with open(page, "rb") as fh:
                return self.send_memory(200, ctype, fh.read())
        if clean == "/app-icon":
            from urllib.parse import parse_qs
            png = app_icon((parse_qs(self.path.split("?", 1)[-1]).get("n") or [""])[0])
            if not png:
                return self.send_memory(404, "text/plain", b"")
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "max-age=86400")
            self.send_header("Content-Length", str(len(png)))
            self.end_headers()
            self.wfile.write(png)
            return
        if clean in MEMORY_GET or clean.startswith(MEMORY_GET_PREFIX):
            return self.send_memory(*memory_call("GET", self.path))
        if self.path.split("?", 1)[0].split("#", 1)[0] in ("", "/", "/index.html"):
            self.send_response(302)
            self.send_header("Location", paths.home_page())
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if self.path.split("?", 1)[0] == "/views.json" and not os.path.exists(paths.VIEWS):
            return self.reply(200, {"views": []})   # a new folder has no saved views yet: none, not a 404 a second
        if self.path.split("?", 1)[0] == "/memory.json":   # the Watch tab: the Mac app's status, read fresh (memory_status.py)
            import memory_status
            got = memory_status.status()
            if got.get("dashboard"):     # the Watch pages are this server's own now: same origin as the tab
                host = self.headers.get("Host") or ""
                if not re.fullmatch(r"(127\.0\.0\.1|localhost|\[::1\]):\d{1,5}", host):
                    host = f"127.0.0.1:{PORT}"
                got["dashboard"] = f"http://{host}/today?embed=1"
            return self.reply(200, got)
        if clean == "/models.json":      # the Build page's "Runs on": the workflow's model, and what its runs cost on each
            import models
            from urllib.parse import parse_qs
            try:
                return self.reply(200, models.page((parse_qs(self.path.split("?", 1)[-1]).get("trigger") or [""])[0]))
            except Exception as err:   # never the page's problem: the button stays hidden
                return self.reply(500, {"error": str(err)})
        if clean == "/analytics.json":   # the Analytics tab: costs and runs, read fresh from the ledgers (analytics.py)
            import analytics
            return self.reply(200, analytics.data())
        if clean == "/share-memory/history":   # the Share page's timeline: every recorded day (reads memory, writes nothing)
            return self.reply(*share_run(["history"]))
        if clean == "/share-memory/topics":    # the Share page's custom pick: every topic, and the saved collections
            return self.reply(*share_run(["topics"]))
        if clean == "/share-memory/preview":   # the Share page: what a memory share would hold (reads memory, writes nothing)
            return self.reply(*share_preview(self.path))
        if clean == "/jump.json":        # the last pop-up clicked, for a minute (POST /jump)
            return self.reply(200, {k: JUMP[k] for k in ("id", "chat", "to")} if time.time() - JUMP.get("t", 0) < 60 else None)
        if clean == "/reload.json":      # the reload banner: gone as soon as the chat has reloaded (reload_check.py)
            import reload_check
            return self.reply(200, reload_check.served())
        for name, f in (("/update.json", paths.UPDATE), ("/share-memory.json", paths.SHARE_PAGE)):
            if self.path.split("?", 1)[0] == name and not os.path.exists(f):
                return self.reply(200, None)   # nothing to say (most folders, most of the time): no banner, no 404
        super().do_GET()

    def do_POST(self):
        """Read-only: changes are chat commands, never made through the server. Four exceptions. /open: a page of the
        board, opened in the Mac's own browser. /jump: a click
        on the Mac app's pop-up, passed on to the board page open beside that run's chat. /model keeps which
        model runs a workflow (models.py). /launch: a copy
        button notes which page the line was copied on (Build page, Inbox, the welcome), so the run it starts opens
        there (live.py). It writes only that note, in the board's own live folder, and changes no data."""
        if self.path.split("?", 1)[0] in MEMORY_POST:   # the Watch tab's own actions on this Mac's memory
            n = min(int(self.headers.get("Content-Length") or 0), 65536)
            return self.send_memory(*memory_call("POST", self.path, self.rfile.read(n)))
        if self.path.split("?", 1)[0] == "/launch":
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 4096)
                o = json.loads(self.rfile.read(n) or b"{}")
                note = {"cmd": str(o.get("cmd", ""))[:400], "page": str(o.get("page", ""))[:20],
                        "w": str(o.get("w", ""))[:80], "t": time.time()}
                os.makedirs(paths.LIVE, exist_ok=True)
                with open(os.path.join(paths.LIVE, "launch.json"), "w", encoding="utf-8") as fh:
                    json.dump(note, fh)
                return self.reply(200, {"ok": True})
            except (ValueError, OSError) as err:
                return self.reply(400, {"ok": False, "error": str(err)})
        if self.path.split("?", 1)[0] == "/model":      # the Build page's "Runs on": which model runs a workflow
            # one word from a fixed list, for a workflow that exists; only from the board's own page
            host = self.headers.get("Host") or ""
            if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}") \
                    or self.headers.get("Origin") != "http://" + host \
                    or not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self.reply(403, {"ok": False, "error": "only the board's own page can change this"})
            import models
            try:
                o = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1024)) or b"{}")
                m = models.save(str(o.get("trigger")), str(o.get("model")), str(o["effort"]) if o.get("effort") else None)
                return self.reply(200, {"ok": True, "chosen": m["key"], "effort": m["effort"]})
            except (ValueError, AttributeError, OSError) as err:
                return self.reply(400, {"ok": False, "error": str(err)})
        if self.path.split("?", 1)[0] == "/open":       # Open in a browser: this board's own page, never another address
            host = self.headers.get("Host") or ""
            if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}") \
                    or self.headers.get("Origin") != "http://" + host \
                    or not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self.reply(403, {"ok": False, "error": "only the board's own page can do this"})
            try:
                to = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4096)) or b"{}").get("to")
            except (ValueError, AttributeError):
                to = None
            if not OPEN_TO.fullmatch(str(to)):
                return self.reply(400, {"ok": False, "error": "not a page of the board"})
            try:
                r = subprocess.run(["open", "http://" + host + to], capture_output=True, timeout=10)
            except (OSError, subprocess.SubprocessError):
                return self.reply(500, {"ok": False, "error": "couldn't open the browser"})
            return self.reply(200 if r.returncode == 0 else 500, {"ok": r.returncode == 0})
        if self.path.split("?", 1)[0] == "/jump":       # a pop-up was clicked: the board beside its chat goes to its page
            host = self.headers.get("Host") or ""
            if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}") \
                    or self.headers.get("Origin") != "http://" + host \
                    or not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self.reply(403, {"ok": False, "error": "only the Mac app can do this"})
            try:
                o = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1024)) or b"{}")
                chat, to = str(o.get("chat")), str(o.get("to"))
            except (ValueError, AttributeError):
                chat = to = ""
            if not JUMP_CHAT.fullmatch(chat) or not JUMP_TO.fullmatch(to):
                return self.reply(400, {"ok": False, "error": "not a page of the board"})
            JUMP.update(id=str(time.time_ns()), chat=chat, to=to, t=time.time())   # kept in memory only
            return self.reply(200, {"ok": True})
        self.reply(405, {"ok": False, "error": "the board is read-only: copy the command into the Claude chat"})

    def log_message(self, fmt, *args):
        pass


def share_run(args):
    """memory_share.py with these arguments: its JSON."""
    if not os.path.isfile(paths.MEMORY_SHARE):
        return 404, {"error": "this copy of Delegate has no memory sharing"}
    try:
        r = subprocess.run([sys.executable, "-I", paths.MEMORY_SHARE] + args, capture_output=True, text=True, timeout=120)
        return 200, json.loads(r.stdout or "{}")
    except (subprocess.TimeoutExpired, ValueError) as err:
        return 500, {"error": f"couldn't read your memory: {err}"}


def share_preview(path):
    """The Share page's numbers for the days and areas picked on it: memory_share.py preview, with the views Claude
    wrote for the user's focus (share-memory.json). Only reads this Mac's memory; the zip itself is made in the chat."""
    from urllib.parse import parse_qs
    import re
    q = parse_qs(path.split("?", 1)[-1])
    days = (q.get("days") or ["14"])[0]
    if not re.fullmatch(r"\d{1,4}", days) or not 1 <= int(days) <= 3660:
        return 400, {"error": "days: 1 to 3660"}
    cmd = ["preview", "--days", days]
    to = (q.get("to") or [""])[0]
    if to:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", to):
            return 400, {"error": "to: YYYY-MM-DD"}
        cmd += ["--to", to]
    leave = [a for a in (q.get("leave_out") or [""])[0].split("|") if a.strip()][:40]
    cmd += ["--leave-out"] + leave
    if (q.get("with_unknown") or ["1"])[0] == "0":
        cmd.append("--no-unknown")
    topics = [t for t in (q.get("topics") or [""])[0].split("|") if t.strip()][:60]
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", t) for t in topics):
        return 400, {"error": "topics: topic ids, split by |"}
    if topics:                                  # a custom pick: those topics over their own days
        cmd += ["--topics"] + topics
    views = None
    try:
        with open(paths.SHARE_PAGE, encoding="utf-8") as fh:
            st = json.load(fh)
        if isinstance(st.get("views"), list) and st["views"]:
            views = os.path.join(paths.LIVE, "share-memory-views.json")
            with open(views, "w", encoding="utf-8") as fh:
                json.dump(st["views"], fh)
            cmd += ["--views", views]
    except (OSError, ValueError, AttributeError):
        pass
    return share_run(cmd)


def board_up():
    """Another copy of the board answers on the port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/workflows.html", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


NAME = "delegate-dashboard"
OLD_NAMES = ("workflow-ui",)   # the launch.json name before 0.16.1: renamed in place, so the app keeps one entry
_ID = __import__("hashlib").sha256(paths.PROJECT.encode()).hexdigest()[:8]   # one login item per project
AGENT = "local.delegate-dashboard." + _ID
AGENT_PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{AGENT}.plist")
OLD_AGENT = "local.workflow-board." + _ID     # its label before 0.16.1: removed when the new one is installed
OLD_AGENT_PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{OLD_AGENT}.plist")


def drop_old_agent():
    """Stop and remove this project's login item under its label from before 0.16.1, if it is still there."""
    if os.path.isfile(OLD_AGENT_PLIST):
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{OLD_AGENT}"], capture_output=True)
        os.remove(OLD_AGENT_PLIST)


def agent_on():
    return os.path.isfile(AGENT_PLIST)


def install_agent():
    """The always-on board: a LaunchAgent that runs this server at login and restarts it if it stops."""
    import plistlib
    py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
    log = os.path.expanduser("~/Library/Logs/delegate-dashboard.log")
    plist = {"Label": AGENT, "ProgramArguments": [py, "-I", os.path.join(HERE, "serve_board.py")],
             "WorkingDirectory": paths.PROJECT, "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
             "ProcessType": "Standard", "StandardOutPath": log, "StandardErrorPath": log}
    # Standard, not Background: Background throttles the CPU, and the Watch tab's pages are built by code this
    # server starts (memory_api.py), which inherits it (a busy day's raw list took minutes instead of seconds)
    os.makedirs(os.path.dirname(AGENT_PLIST), exist_ok=True)
    with open(AGENT_PLIST, "wb") as f:
        plistlib.dump(plist, f)
    dom = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{dom}/{AGENT}"], capture_output=True)   # a copy from before, if any
    drop_old_agent()
    r = subprocess.run(["launchctl", "bootstrap", dom, AGENT_PLIST], capture_output=True, text=True)
    register()
    return {"installed": r.returncode == 0, "label": AGENT, "plist": AGENT_PLIST, "log": log,
            "error": r.stderr.strip() or None}


def agent_loaded():
    return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{AGENT}"], capture_output=True).returncode == 0


def ensure_agent():
    """The always-on board, only where it is needed (the hooks call this on every message and at the welcome). Each new
    login item makes macOS say "python3 can run in the background", so a folder gets one only when its workflows
    start on their own (woken runs on, which need the board's clock while the Claude app is closed) or its
    settings.json says "board_always_on": true. One already there is kept, and installed again when it runs another
    copy of the plugin (each update has its own folder) or isn't loaded. "board_always_on": false removes it."""
    if sys.platform != "darwin":
        return {"skipped": "only on macOS"}
    try:
        with open(paths.SETTINGS, encoding="utf-8") as fh:
            sets = json.load(fh)
    except (OSError, ValueError):
        sets = {}
    if isinstance(sets, dict) and sets.get("board_always_on") is False:
        return uninstall_agent() if agent_on() or os.path.isfile(OLD_AGENT_PLIST) else {"skipped": "turned off in settings"}
    if agent_on():
        import plistlib
        try:
            with open(AGENT_PLIST, "rb") as fh:
                got = plistlib.load(fh)
            args, kind = got.get("ProgramArguments") or [], got.get("ProcessType")
        except (OSError, ValueError):
            args, kind = [], None
        if os.path.join(HERE, "serve_board.py") in args and kind == "Standard" and agent_loaded():
            register()
            return {"ok": True, "label": AGENT}
    elif not (isinstance(sets, dict) and sets.get("board_always_on") is True) and not woken_runs():
        return {"skipped": "not needed: the Claude app, or the hooks, start the board"}
    return install_agent()


def woken_runs():
    """This folder's workflows start on their own when something new arrives (watch.py runs on)."""
    import watch
    return watch.conf().get("runs") == "headless"


def uninstall_agent():
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{AGENT}"], capture_output=True)
    drop_old_agent()
    gone = agent_on()
    if gone:
        os.remove(AGENT_PLIST)
    register()
    return {"uninstalled": gone, "label": AGENT}


def register():
    """The board's entry in <project>/.claude/launch.json: added when missing, its port and script kept current
    (the plugin's folder changes on every update). Other entries are never touched; a file that isn't valid JSON is
    left alone."""
    path = os.path.join(paths.PROJECT, ".claude", "launch.json")
    script = os.path.join(HERE, "serve_board.py")
    if not paths.PLUGIN:
        script = os.path.relpath(script, paths.PROJECT)
    want = {"name": NAME, "runtimeExecutable": "python3", "runtimeArgs": ["-I", script], "port": PORT, "autoPort": False}
    if agent_on():   # always on: the login item runs it, the app only connects (and so never stops it)
        want = {"name": NAME, "url": f"http://127.0.0.1:{PORT}", "port": PORT}
    data = {"version": "0.0.1", "configurations": []}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or not isinstance(data.get("configurations", []), list):
            return
    confs = data.setdefault("configurations", [])
    cur = next((c for c in confs if isinstance(c, dict) and c.get("name") == NAME), None)
    olds = [c for c in confs if isinstance(c, dict) and c.get("name") in OLD_NAMES]
    if cur is None and olds:          # the old name: renamed in place
        cur = olds.pop(0)
    for c in olds:                    # any other entry under an old name: gone, so the app shows one board
        confs.remove(c)
    if cur is not None and cur == want and not olds:
        return
    if cur is None:
        confs.append(want)
    else:
        cur.clear()
        cur.update(want)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(path + ".tmp", path)


def release():
    """Stop the board's server when it runs on its own (parent: launchd, the way the hooks used to start it), so
    the Claude app can start its own preview on the port and keep its tab. Only a serve_board.py on this port.
    Never the always-on board (--install-agent): the app connects to that one instead."""
    if agent_on():
        return
    try:
        pids = subprocess.run(["lsof", "-ti", f"tcp:{PORT}", "-sTCP:LISTEN"], capture_output=True, text=True, timeout=3).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return
    for pid in pids:
        try:
            out = subprocess.run(["ps", "-o", "ppid=,command=", "-p", pid], capture_output=True, text=True, timeout=3).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        ppid, _, cmd = out.partition(" ")
        if ppid.strip() == "1" and "serve_board.py" in cmd:
            try:
                os.kill(int(pid), 15)
            except OSError:
                pass


def version():
    try:
        with open(os.path.join(HERE, "..", "..", ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            return json.load(fh).get("version")
    except (OSError, ValueError):
        return None


def watch_clock():
    """The watchers' clock: watch.py tick once a minute, in its own process, so a slow check never holds the board."""
    mine = version()
    while True:
        time.sleep(60)
        if version() not in (mine, None):   # Delegate updated itself in place: start again on the new code
            os.execv(sys.executable, [sys.executable, "-I", os.path.join(HERE, "serve_board.py")])
        try:
            with open(paths.SETTINGS, encoding="utf-8") as fh:
                if json.load(fh).get("watch") is False:
                    continue
        except (OSError, ValueError):
            pass
        try:
            subprocess.run([sys.executable, "-I", os.path.join(HERE, "watch.py"), "tick"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=600, cwd=paths.PROJECT)
        except (OSError, subprocess.SubprocessError):
            pass


if __name__ == "__main__":
    if "--release" in sys.argv[1:]:
        release()
        sys.exit(0)
    if "--register" in sys.argv[1:]:
        register()
        sys.exit(0)
    if "--install-agent" in sys.argv[1:]:
        print(json.dumps(install_agent()))
        sys.exit(0)
    if "--ensure-agent" in sys.argv[1:]:
        print(json.dumps(ensure_agent()))
        sys.exit(0)
    if "--uninstall-agent" in sys.argv[1:]:
        print(json.dumps(uninstall_agent()))
        sys.exit(0)
    said = False
    while True:
        try:
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
            break
        except OSError as err:
            if not board_up():
                print(f"Cannot bind 127.0.0.1:{PORT}: {err}")
                sys.exit(1)
            if not said:   # the board is already up: stand by, and take over if that copy stops
                print(f"Trace board at http://127.0.0.1:{PORT}/workflows.html (already served; standing by)", flush=True)
                said = True
            time.sleep(5)
    print(f"Trace board at http://127.0.0.1:{PORT}/workflows.html", flush=True)
    threading.Thread(target=watch_clock, daemon=True).start()
    srv.serve_forever()
