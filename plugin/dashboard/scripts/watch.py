#!/usr/bin/env python3
"""Watching: a workflow runs when something new arrives, without paying a run to look.

Each source a watched workflow reads has one watcher, shared by every workflow that reads it. A check is that
source's cheapest "what's new since <time>" read, then code decides, for free, what is new (not seen before and
not in the done list), whose it is (each workflow's `watch filter`) and whether it is due (each workflow's
`how soon`). Only then does a workflow run: a headless dispatcher run, "(woken: since <time> …)", which reads its
own trigger from that time, so nothing is missed even when a check saw only the first page.
A workflow that reads several systems (`reads: Outlook · …; Kestrel Slack · …`) is a sub of each one's watcher:
whichever finds something new first wakes it (one pending wake, from the earliest window), and its woken run reads
every system. Each must be watchable, or the workflow isn't watched and says which one stops it.

Where each part is written (core-architect rules 17, 19, 30):
  a workflow's Definition   how soon: as soon as it arrives · <why>     (or once a day 08:30 · once a week mon
                            08:30 · at set times); the architect's recommendation
                            watch filter: revolut + approve, savills   optional: what its items' sender or
                            subject must hold: any of the comma-separated groups, each word of a group joined by
                            "+"; the rest of `takes` is judged in the run
                            watch: <url> · keys <regex> · first 5      only for a public page (reads: web)
  a connection's Definition watch:                                     the cheap read, by the way it is reached
                              connector: <full tool name> <JSON args, with {since}, {since_day} or {since_ts}> · items <key
                                field> · from <field> · subject <field> · page <n>   (a source that answers in
                                plain text: · keys <regex, one group: each item's key> in place of items)
                              chrome: <url> · keys <regex over the page's links> · first <n>
  the data folder           config/watch.json: {"budget": 1.0, "runs": "off" (the default)|"headless", "max_runs_a_day": 24,
                            "workflows": {"<trigger id>": "<how soon>"}}: the user's choice per workflow, over
                            the skill's; system/watch/: state.json, status.json (the board's), runs/<log>

How a source is read, cheapest first: a public page by plain code ($0); a connector by one headless Haiku turn
that makes exactly the read's call (its raw result goes to code, never back to the model); a page in the user's
Chrome by one Haiku run in its own new tab. Claude's built-in browser can't run headless: not watchable.

When a source is checked: as often as its keenest workflow needs. As soon as it arrives: every 15 min 08:00-18:00
on weekdays, hourly until 23:00, 4 times a day at weekends, never at night; spending ahead of the monthly budget
makes that 4 times slower. A workflow that runs once a day or week only needs a check just before its time.
The window: from the last good check, 10 minutes early, rounded down to the hour, so a failed or missed check
loses nothing and the request stays the same for an hour (cached, so it costs less).

    watch.py tick                 what the board server runs every minute: checks what's due, starts woken runs
    watch.py check [<source>]     check now (every watched source, or one), and start what's due
    watch.py status               the watchers, their workflows and the month's spend, as the board shows them
    watch.py set <workflow> "<how soon>"   as soon as it arrives | once a day 08:30 | once a week mon 08:30 |
                                  at set times | off  (the user's choice; "recommended" goes back to the skill's)
    watch.py runs on|off          whether a woken workflow runs (headless) or waits on the Inbox
    watch.py budget <usd>         the monthly budget for the checks
    watch.py every <min>|off      testing only: check this often at any hour, instead of the normal pace
    watch.py sweep <workflow>     testing only: run its sweep (the full check) at the next tick
    watch.py rule <workflow> "<rule>" [--check]   add a learned watch rule (a word, or words joined by +): a backtest
                                  over the emails seen first, then kept in config/watch.json "rules"; --check only tests

The sweep: every watched workflow's own trigger also runs for real over everything since its last sweep, at 18:00
(config "sweep_at"): every day for 2 weeks after it starts watching (learning), then every Monday (settled). Run each
item once links what the watcher already caught; anything else it runs is a miss: shown with the smallest rule that
would have caught it ("watch.py rule" adds it), and the sweep goes back to daily for 2 weeks.
Prints JSON.
"""
import calendar
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402
import entries  # noqa: E402

CONF = os.path.join(paths.CONFIG, "watch.json")
DIR = os.path.join(paths.SYSTEM, "watch")
STATE = os.path.join(DIR, "state.json")
STATUS = os.path.join(DIR, "status.json")
RUNS = os.path.join(DIR, "runs")
LOCK = os.path.join(DIR, "tick.lock")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MARGIN = dt.timedelta(minutes=10)
WEEKEND_HOURS = (9, 13, 17, 21)
# MCP servers a connector check keeps out of the Haiku turn, so their tool lists aren't sent (cheaper, nothing else
# callable). One not listed only costs a few tokens; the check is still limited to its one allowed tool.
SERVERS = ["mcp__claude_ai_Microsoft_365", "mcp__claude_ai_Gmail", "mcp__claude_ai_Notion", "mcp__claude_ai_Slack",
           "mcp__claude_ai_Xero", "mcp__claude_ai_Google_Calendar", "mcp__claude_ai_Google_Drive",
           "mcp__claude_ai_Claude_Docs", "mcp__plugin_productivity_slack", "mcp__plugin_productivity_atlassian",
           "mcp__plugin_productivity_clickup", "mcp__plugin_productivity_linear", "mcp__plugin_productivity_monday",
           "mcp__plugin_productivity_notion", "mcp__plugin_productivity_asana", "mcp__chrome-devtools",
           "mcp__claude-in-chrome", "mcp__Claude_Browser", "mcp__computer-use", "mcp__Apify"]


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def parse(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def load(p, default):
    try:
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def dump(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def conf():
    c = load(CONF, {})
    c.setdefault("budget", 1.0)
    c.setdefault("runs", "off")     # woken runs are opt-in: "watch.py runs on"
    c.setdefault("max_runs_a_day", 24)
    c.setdefault("workflows", {})
    return c


def claude_bin():
    for p in (os.environ.get("CLAUDE_BIN"), shutil.which("claude"), os.path.expanduser("~/.local/bin/claude"),
              "/opt/homebrew/bin/claude", "/usr/local/bin/claude", os.path.expanduser("~/.claude/local/claude")):
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


# ---------------------------------------------------------------- how soon
def how_soon(text):
    """'as soon as it arrives · why' -> {"mode": "now"}; 'once a day 08:30' -> {"mode": "day", "at": "08:30"};
    'once a week mon 08:30' -> {"mode": "week", "day": 0, "at": "08:30"}; anything else (at set times, off) -> None."""
    t = (text or "").split("·")[0].strip().lower()
    if t.startswith("as soon"):
        return {"mode": "now"}
    m = re.match(r"once a day(?: at)?\s+(\d{1,2}):(\d\d)", t)
    if m:
        return {"mode": "day", "at": "%02d:%s" % (int(m.group(1)), m.group(2))}
    m = re.match(r"once a week(?: on)?\s+([a-z]{3})[a-z]*(?: at)?\s+(\d{1,2}):(\d\d)", t)
    if m and m.group(1) in DAYS:
        return {"mode": "week", "day": DAYS.index(m.group(1)), "at": "%02d:%s" % (int(m.group(2)), m.group(3))}
    return None


def slot(soon, now_local):
    """The latest time a day/week workflow was due at or before now (local), or None."""
    hh, mm = map(int, soon["at"].split(":"))
    t = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if soon["mode"] == "day":
        return t if t <= now_local else t - dt.timedelta(days=1)
    back = (now_local.weekday() - soon["day"]) % 7
    t -= dt.timedelta(days=back)
    return t if t <= now_local else t - dt.timedelta(days=7)


# ---------------------------------------------------------------- what is watched
def _one(field):
    return field if isinstance(field, str) else None


def read_spec(text):
    """'<what> · items id · from sender · page 25' -> ("<what>", {"items": "id", "from": "sender", "page": "25"})."""
    parts = [p.strip() for p in text.split(" · ")]
    opts = {}
    for p in parts[1:]:
        k, _, v = p.partition(" ")
        opts[k.strip()] = v.strip()
    return parts[0], opts


def sources():
    """({source key: source}, [unwatched rows]): every workflow with a how soon, grouped by the read it needs."""
    c = conf()
    srcs, skipped = {}, []
    for e in entries.load():
        if not e.get("inside") or e.get("start_of"):
            continue
        tid, skill = e["id"], e.get("workflow") or e.get("skill")
        defn = entries.definition(skill) or {}
        chosen = c["workflows"].get(tid)
        text = chosen if chosen not in (None, "recommended") else _one(defn.get("how soon"))
        if not text:
            continue
        soon = how_soon(text)
        if (skill or "").startswith("workflow-new-"):
            skipped.append({"trigger": tid, "workflow": skill, "how_soon": text.split("·")[0].strip(),
                            "why_not": "it isn't published yet: nothing runs on its own until it is"})
            continue
        row = {"trigger": tid, "workflow": skill, "how_soon": text.split("·")[0].strip(),
               "why": text.split("·", 1)[1].strip() if "·" in text else "", "chosen": chosen not in (None, "recommended"),
               "recommended": _one(defn.get("how soon"))}
        if not soon:
            continue          # at set times, or off: the schedule runs it, not a watcher
        row["soon"] = soon
        row["filter"] = [w.strip().lower() for w in (_one(defn.get("watch filter")) or "").split(",") if w.strip()]
        row["learned"] = [r for r in c.get("rules", {}).get(tid, []) if r not in row["filter"]]
        if row["filter"]:      # no filter already wakes for anything: a learned rule only adds to a filter
            row["filter"] += row["learned"]
        # a workflow that reads several systems ("Outlook · …; Kestrel Slack · …") is watched on each: whichever finds
        # something new first wakes it, and the woken run reads its whole trigger, every system, from that time
        systems = systems_of(e.get("reads"))
        # one that can't be watched never stops the others: it is named in the row ("not_watched") and read by each run
        got, why = [], []
        for system in systems:
            r = source_of(system, defn)
            if isinstance(r, str):
                why.append(r)
            else:
                got.append(r)
        if not got:
            skipped.append(dict(row, why_not="; ".join(why) or "it reads nothing a watcher can check"))
            continue
        if why:
            row["not_watched"] = why
        row["connection"] = got[0][1].get("connection")
        row["sources"] = [src["label"] for _, src in got]
        for key, src in got:
            s = srcs.setdefault(key, dict(src, key=key, subs=[]))
            s["subs"].append(row)
    return srcs, skipped


def systems_of(reads):
    """The systems a workflow's `reads` names, in order: "Outlook · …; Kestrel Slack · …" -> ["Outlook", "Kestrel Slack"]."""
    out = []
    for part in re.split(r";\s*", reads or ""):
        name = part.split("·")[0].strip()
        out += [x.strip() for x in re.split(r",|\band\b", name) if x.strip()]
    return uniq(out)


def source_of(system, defn):
    """(key, source) for one system a workflow reads, or why it can't be watched (a string)."""
    conn = system.lower()
    if conn == "web":
        spec = _one(defn.get("watch"))
        if not spec:
            return "its Definition has no watch: line for the page it reads"
        what, opts = read_spec(spec)
        return "web " + what, {"kind": "web", "url": what, "opts": opts, "label": re.sub(r"^https?://(www\.)?", "", what).split("/")[0]}
    name = re.sub(r"\s+", "-", conn.replace("connection-", ""))
    cdef = entries.definition("connection-" + name) or {}
    status = load(os.path.join(paths.CONNECTIONS, name + ".json"), {})
    method = status.get("method") or "connector"
    spec = cdef.get("watch")
    spec = spec.get(method) if isinstance(spec, dict) else (spec if method == "connector" else None)
    label = cdef.get("system") or system
    if not status:
        return "%s isn't set up yet (delegate set up connection %s)" % (label, name)
    if status.get("status") not in ("ok", None):
        return "%s isn't connected (%s)" % (label, status.get("why") or status.get("status"))
    if method == "browser":
        return "%s is reached through Claude's built-in browser, which can't run on its own" % label
    if not spec:
        return "%s has no watch read for its %s yet" % (label, method)
    what, opts = read_spec(spec)
    if method == "chrome":
        what = what.split(None, 1)[-1] if what.startswith("chrome ") else what
        return "chrome " + what, {"kind": "chrome", "url": what, "opts": opts, "label": label, "connection": name}
    tool, _, args = what.partition(" ")
    return name, {"kind": "connector", "tool": tool, "args": args.strip(), "opts": opts, "label": label, "connection": name}


# ---------------------------------------------------------------- when
def interval(now, st, budget):
    """Minutes between checks for an as-soon source right now, or None (night). Slower when spending runs ahead.
    config/watch.json "every_min": <n> overrides it at any hour, for testing ("watch.py every 2"; "watch.py every off")."""
    test = conf().get("every_min")
    if test:
        return int(test)
    loc = now.astimezone()
    h, weekend = loc.hour, loc.weekday() >= 5
    if weekend:
        mins = 240 if 9 <= h < 22 else None
    elif 8 <= h < 18:
        mins = 15
    elif 18 <= h < 23:
        mins = 60
    else:
        mins = None
    if mins and ahead_of_budget(now, st, budget):
        mins *= 4
    return mins


def month_key(now):
    return now.astimezone().strftime("%Y-%m")


def ahead_of_budget(now, st, budget):
    loc = now.astimezone()
    days = calendar.monthrange(loc.year, loc.month)[1]
    spent = st.get("spend", {}).get(month_key(now), 0)
    return spent > budget * (loc.day / days) * 1.2


def due(src, st, now, budget):
    """Why the source is due for a check now, or None."""
    s = st["sources"].get(src["key"], {})
    last_try, last_ok = parse(s.get("tried")), parse(s.get("ok"))
    loc = now.astimezone()
    for sub in src["subs"]:
        soon = sub["soon"]
        if soon["mode"] == "now":
            mins = interval(now, st, budget)
            if mins and (not last_try or now - last_try >= dt.timedelta(minutes=mins) - dt.timedelta(seconds=30)):
                return "every %d min" % mins
        else:
            at = slot(soon, loc)
            if at and (not last_ok or last_ok < at) and (not last_try or now - last_try >= dt.timedelta(minutes=10)):
                return "%s's %s" % (sub["trigger"], soon["at"])
    return None


def window(st, key, now):
    ok = parse(st["sources"].get(key, {}).get("ok"))
    t = (ok - MARGIN) if ok else now - dt.timedelta(hours=24)
    return t.replace(minute=0, second=0, microsecond=0)


# ---------------------------------------------------------------- reads
def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-GB"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "replace")


def uniq(xs):
    seen, out = set(), []
    for x in xs:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def keys_by_regex(text, opts):
    """The keys a regex finds in a plain text or a page. With a `body` option (a connector that answers in plain text, like
    Slack's), the text after each key up to the next one is what the item says, so a watch filter has words to match;
    `skip` leaves out items that say it (what Claude posted itself never wakes a run)."""
    rx = re.compile(opts.get("keys") or r"(.+)")
    hits = [(m.group(1) if m.groups() else m.group(0), m) for m in rx.finditer(text)]
    out, seen, n = [], set(), int(opts.get("first") or 0)
    for j, (k, m) in enumerate(hits):
        if not k or k in seen:
            continue
        seen.add(k)
        item = {"key": k}
        if "body" in opts:
            says = text[m.end():hits[j + 1][1].start() if j + 1 < len(hits) else len(text)]
            says = re.sub(r"\s+", " ", " ".join(x.lstrip("> ") for x in says.splitlines() if not x.startswith("==="))).strip()
            if opts.get("skip") and opts["skip"].lower() in says.lower():
                continue
            item["subject"] = says[:400]
        out.append(item)
    return out[:n] if n else out


def plugin_servers(tools):
    """--mcp-config for the plugin connectors among these tools. A headless run loads claude.ai's connectors but not a
    plugin's (e.g. the productivity plugin's Slack): named exactly as the app names it ("plugin:<plugin>:<server>"),
    it connects with the sign-in the app already holds. Found from the plugin's own .mcp.json."""
    want = {}
    for t in tools:
        m = re.match(r"mcp__plugin_(.+?)__", t)
        if m:
            want[m.group(1)] = t
    if not want:
        return None
    import glob
    found = {}
    for mcp in glob.glob(os.path.expanduser("~/.claude/plugins/**/.mcp.json"), recursive=True):
        try:
            with open(os.path.join(os.path.dirname(mcp), ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
                pname = json.load(fh).get("name")
            with open(mcp, encoding="utf-8") as fh:
                servers = json.load(fh).get("mcpServers", {})
        except (OSError, ValueError):
            continue
        for sname, cfg in servers.items():
            key = "%s_%s" % (pname, sname)
            if key in want and "plugin:%s:%s" % (pname, sname) not in found:
                found["plugin:%s:%s" % (pname, sname)] = cfg
    if not found:
        return None
    # The same server also added as a claude.ai connector (e.g. Slack) wins in a headless run and drops the plugin's,
    # signed in or not: the connection named the plugin's, so the claude.ai copy is set aside for this check.
    deny = [{"serverName": "claude.ai " + n.split(":")[-1].title()} for n in found]
    return json.dumps({"mcpServers": found}), json.dumps({"deniedMcpServers": deny})


def prefix_of(server):
    """A server's tool prefix: "claude.ai Microsoft 365" -> mcp__claude_ai_Microsoft_365__, "plugin:p:s" ->
    mcp__plugin_p_s__, "jobspy" -> mcp__jobspy__."""
    if server.startswith("claude.ai "):
        return "mcp__claude_ai_%s__" % re.sub(r"[^A-Za-z0-9]", "_", server[len("claude.ai "):])
    return "mcp__%s__" % re.sub(r"[^A-Za-z0-9_-]", "_", server.replace(":", "_"))


TOOLS = os.path.join(DIR, "tools.json")   # each connector's tool names, so the ones a check doesn't use are hidden


def haiku(system, prompt, allowed, disallowed=(), chrome=False, turns=1):
    """One headless Haiku run. Returns ({tool name: [raw result]}, cost, seconds, error)."""
    exe = claude_bin()
    if not exe:
        return {}, 0, 0, "the claude command isn't installed where the watcher can find it"
    cmd = [exe, "-p", "--model", "haiku", "--output-format", "stream-json", "--verbose", "--no-session-persistence",
           "--disable-slash-commands", "--max-turns", str(turns), "--system-prompt", system, "--tools", ""]
    # Only what the check needs reaches Haiku (a check costs ~40% less): no project or user settings (their hooks,
    # instructions and plugins), no claude.ai connector it doesn't read (their tools and instructions), and none of
    # the other tools of a connector it does read. The names come from earlier checks (TOOLS).
    known = load(TOOLS, {})
    servers = {re.match(r"(mcp__.+?__)", t).group(1) for t in allowed if re.match(r"mcp__.+?__", t)}
    extra = None if chrome else plugin_servers(allowed)
    if chrome:
        cmd += ["--chrome", "--strict-mcp-config"]
    else:
        deny = json.loads(extra[1])["deniedMcpServers"] if extra else []
        deny += [{"serverName": n} for n in known.get("_servers", known.get("_claude_ai", []))
                 if prefix_of(n) not in servers and not (extra and n in json.loads(extra[0])["mcpServers"])]
        cmd += ["--setting-sources", "", "--settings", json.dumps({"deniedMcpServers": deny})]
        if extra:   # a plugin's connector, read in the same turn as claude.ai's
            cmd += ["--mcp-config", extra[0]]
    siblings = [t for sv in servers for t in known.get(sv, []) if t not in allowed]
    if disallowed or siblings:
        cmd += ["--disallowedTools", *disallowed, *siblings]
    cmd += ["--allowedTools", ",".join(allowed), "--", prompt]
    t = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=240, cwd=paths.PROJECT,
                           env=dict(os.environ, MAX_THINKING_TOKENS="0",
                                                                  # wait for claude.ai's connectors before the turn:
                                                                  # without it -p starts without them (Claude Code 2.1.35x)
                                                                  MCP_CONNECTION_NONBLOCKING="false"))
    except subprocess.TimeoutExpired:
        return {}, 0, 240, "the check took over 4 minutes"
    names, results, fin = {}, {}, {}
    for line in r.stdout.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        m = e.get("message") or {}
        if e.get("type") == "system" and e.get("subtype") == "init":
            seen = {}
            for tool in e.get("tools", []):
                sv = re.match(r"(mcp__.+?__)", tool)
                if sv and sv.group(1) in servers:
                    seen.setdefault(sv.group(1), []).append(tool)
            names_now = {m["name"] for m in e.get("mcp_servers", []) if m.get("name")}
            ai = sorted(set(known.get("_claude_ai", [])) | {n for n in names_now if n.startswith("claude.ai ")})
            alls = sorted(set(known.get("_servers", [])) | names_now)
            if seen or ai != known.get("_claude_ai", []) or alls != known.get("_servers", []):
                for sv, ts in seen.items():
                    known[sv] = sorted(set(known.get(sv, [])) | set(ts))
                known["_claude_ai"], known["_servers"] = ai, alls
                dump(TOOLS, known)
        if e.get("type") == "assistant":
            for c in m.get("content", []):
                if c.get("type") == "tool_use":
                    names[c["id"]] = c["name"]
        if e.get("type") == "user" and isinstance(m.get("content"), list):
            for c in m["content"]:
                if c.get("type") == "tool_result":
                    results.setdefault(names.get(c.get("tool_use_id"), "?"), []).append(c.get("content"))
        if e.get("type") == "result":
            fin = e
    err = None if results else (fin.get("result") or r.stderr.strip()[-200:] or "no result")
    return results, fin.get("total_cost_usd") or 0, round(time.time() - t, 1), err


def text_of(content):
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    return str(content or "")


def plain(raw):
    """A connector's text with its line breaks: some wrap it in JSON, where they are written \\n."""
    return raw.replace("\\n", "\n").replace('\\"', '"')


def blocks(content):
    """A tool result's content blocks, each parsed as JSON where it is (a connector may return one block per record)."""
    out = []
    for b in (content if isinstance(content, list) else [content]):
        t = b.get("text", "") if isinstance(b, dict) else str(b or "")
        try:
            out.append(json.loads(t))
        except ValueError:
            out.append(t)
    return out


def items_in(content, opts):
    """The records in a connector's raw result: the first list of objects that carry the key field."""
    kf = opts.get("items") or "id"
    parsed = blocks(content)
    if not any(isinstance(x, (dict, list)) for x in parsed):
        raw = "\n".join(map(str, parsed))
        return [{"key": k} for k in uniq(re.findall(r'"%s"\s*:\s*"([^"]+)"' % re.escape(kf), raw))]
    stack = [[x for x in parsed if isinstance(x, dict) and kf in x] or parsed]
    while stack:
        x = stack.pop(0)
        if isinstance(x, list):
            if x and all(isinstance(m, dict) for m in x) and any(kf in m for m in x):
                return [{"key": str(m.get(kf)), "from": str(m.get(opts.get("from") or "from") or "")[:120],
                         "subject": str(m.get(opts.get("subject") or "subject") or "")[:200]} for m in x if m.get(kf)]
            stack += x
        elif isinstance(x, dict):
            stack += list(x.values())
    return []


def read_connectors(group, since):
    """Every connector source due now, in ONE Haiku turn: {key: (items, full page?)}, cost, seconds, {key: error}."""
    calls, allowed = [], []
    for s in group:
        args = (s["args"].replace("{since}", iso(since)).replace("{since_day}", since.astimezone().strftime("%Y/%m/%d"))
                .replace("{since_ts}", "%d" % since.timestamp()))
        calls.append("%s %s" % (s["tool"].split("__")[-1], args))
        allowed.append(s["tool"])
    keep = {t.rsplit("__", 1)[0] for t in allowed}
    block = [x for x in SERVERS if x not in keep]
    system = ("Make exactly these tool calls, all at once in this one turn, with exactly these arguments, and nothing "
              "else." if len(calls) > 1 else "Make exactly this one tool call, with exactly these arguments, and nothing else.")
    res, usd, secs, err = haiku(system, "\n".join(calls), allowed, block)
    out, errs = {}, {}
    for s in group:
        got = res.get(s["tool"])
        if not got:
            errs[s["key"]] = err or "the read didn't run"
            continue
        raw = text_of(got[0])
        its = keys_by_regex(plain(raw), s["opts"]) if s["opts"].get("keys") else items_in(got[0], s["opts"])
        if not its and re.search(r"error|unauthori[sz]ed|not connected", raw[:300], re.I):
            errs[s["key"]] = raw[:160]
            continue
        page = int(s["opts"].get("page") or 0)
        out[s["key"]] = (its, bool(page and len(its) >= page))
    return out, usd, secs, errs


LINKS_JS = ("for(let i=0;i<24&&document.querySelectorAll('a[href]').length<20;i++){await new Promise(r=>setTimeout(r,250))};"
            "await new Promise(r=>setTimeout(r,1500));JSON.stringify([...document.querySelectorAll('a[href]')].map(a=>a.href))")


def read_chrome(group):
    """Every Chrome source due now, in ONE Haiku run: its own new tab, one batch that opens each page, reads its
    links and closes the tab. Returns {key: (items, False)}, cost, seconds, {key: error}."""
    acts = []
    for s in group:
        acts += ['{"name":"navigate","input":{"tabId":<id>,"url":"%s"}}' % s["url"],
                 '{"name":"javascript_tool","input":{"tabId":<id>,"action":"javascript_exec","text":%s}}' % json.dumps(LINKS_JS)]
    acts.append('{"name":"tabs_close_mcp","input":{"tabId":<id>}}')
    system = ("You read pages through the Claude in Chrome tools for a program, read only, in exactly two turns and "
              "never anything else. Turn 1: tabs_context_mcp with createIfEmpty true; it makes a new group with one empty "
              "tab that is yours. Turn 2: ONE browser_batch call on that tab's id with exactly the actions given, in order, "
              "<id> replaced by the tab id. No text replies.")
    allowed = ["mcp__claude-in-chrome__" + t for t in ("tabs_context_mcp", "browser_batch", "navigate",
                                                       "javascript_tool", "tabs_close_mcp")]
    res, usd, secs, err = haiku(system, "Actions: [" + ", ".join(acts) + "]", allowed, chrome=True, turns=2)
    raw = text_of((res.get("mcp__claude-in-chrome__browser_batch") or [""])[0])
    found = [line.split("] ", 1)[1] for line in raw.splitlines() if line.startswith("[javascript_tool") and "] " in line]
    out, errs = {}, {}
    for i, s in enumerate(group):
        try:
            v = json.loads(found[i])
            links = json.loads(v) if isinstance(v, str) else v
            out[s["key"]] = (keys_by_regex("\n".join(links), s["opts"]), False)
        except (IndexError, ValueError, TypeError):
            errs[s["key"]] = err or "the page didn't give its links"
    return out, usd, secs, errs


# ---------------------------------------------------------------- the check and the wake
def is_new(trigger, key):
    sys.path.insert(0, os.path.join(paths.SKILLS, "core-dispatcher"))
    import argparse
    import contextlib
    import io
    import item_id
    with contextlib.redirect_stdout(io.StringIO()):
        r = item_id.cmd_check(argparse.Namespace(entry=trigger, source=key, fingerprint=False))
    return (r or {}).get("action") == "run"


def rule_of(sub, item):
    """The watch filter group this item matched ("bid deadline", "revolut + approve"), "any" with no filter, or None."""
    if not sub["filter"]:
        return "any"
    text = (item.get("from", "") + " " + item.get("subject", "")).lower()
    for g in sub["filter"]:      # "-application": never for one that says it, whatever else matches
        if g.startswith("-") and g[1:].strip() and g[1:].strip() in text:
            return None
    for g in sub["filter"]:
        if g.startswith("-"):
            continue
        words = [w.strip() for w in g.split("+") if w.strip()]
        if words and all(w in text for w in words):
            return " + ".join(words)
    return None


def brief(i):
    return {"subject": (i.get("subject") or "")[:90], "from": (i.get("from") or "")[:60]}


def check(srcs, st, now, only=None, force=False):
    c = conf()
    todo = {k: s for k, s in srcs.items() if (only in (None, k) and (force or due(s, st, now, c["budget"])))}
    if not todo:
        return []
    got, cost, log = {}, [], []
    groups = [(k, [s for s in todo.values() if s["kind"] == k]) for k in ("web", "connector", "chrome")]
    for kind, group in groups:
        if not group:
            continue
        if kind == "web":
            for s in group:
                t0 = time.time()
                try:
                    got[s["key"]] = (keys_by_regex(fetch(s["url"]), s["opts"]), False)
                except Exception as e:  # noqa: BLE001
                    got[s["key"]] = e
                cost.append((s["key"], 0, round(time.time() - t0, 1)))
        else:
            since = min(window(st, s["key"], now) for s in group)
            out, usd, secs, errs = (read_connectors(group, since) if kind == "connector" else read_chrome(group))
            got.update(out)
            got.update({k: RuntimeError(v) for k, v in errs.items()})
            for s in group:
                cost.append((s["key"], usd / len(group), secs))
    month = month_key(now)
    for key, usd, secs in cost:
        st.setdefault("spend", {})[month] = round(st.get("spend", {}).get(month, 0) + usd, 6)
        s, src = st["sources"].setdefault(key, {}), todo[key]
        s["tried"] = iso(now)
        r = got.get(key)
        if isinstance(r, Exception) or r is None:
            s["fails"] = s.get("fails", 0) + 1
            s["error"] = str(r)[:200]
            log.append({"at": iso(now), "source": key, "ok": False, "why": s["error"], "usd": round(usd, 5)})
            continue
        items, full = r
        since = window(st, key, now)
        seen = set(s.get("seen", []))
        fresh = [i for i in items if i["key"] not in seen]
        woke, matches, hit = [], {}, set()
        cache = s.setdefault("items", {})
        for i in fresh:       # what each item was, so a miss the sweep finds later can be told apart and explained
            if i.get("from") or i.get("subject"):
                cache[i["key"]] = dict(brief(i), at=iso(now))
        if len(cache) > 400:
            for k in sorted(cache, key=lambda k: cache[k].get("at") or "")[:len(cache) - 400]:
                cache.pop(k)
        for sub in src["subs"]:
            mine = [(i, rule_of(sub, i)) for i in fresh]
            mine = [(i, r) for i, r in mine if r]
            hit.update(i["key"] for i, _ in mine)
            mine = [(i, r) for i, r in mine if is_new(sub["trigger"], i["key"])]
            if mine:
                mk = st.setdefault("matched", {}).setdefault(sub["trigger"], [])
                mk[:0] = [i["key"] for i, _ in mine]
                del mk[500:]
                matches[sub["trigger"]] = [dict(brief(i), rule=r) for i, r in mine[:3]]
            if mine or (full and not sub["filter"]):
                p = st["pending"].setdefault(sub["trigger"], {"since": iso(since), "n": 0, "first": "", "source": src["label"]})
                if parse(p["since"]) and since < parse(p["since"]):
                    p["since"] = iso(since)       # a workflow on several sources: from the earliest window
                if src["label"] not in p["source"].split(" + "):
                    p["source"] += " + " + src["label"]
                p["n"] += len(mine)
                p["keys"] = uniq(p.get("keys", []) + [i["key"] for i, _ in mine])
                if mine and not p["first"]:
                    p["first"] = (mine[0][0].get("subject") or mine[0][0]["key"])[:80]
                    p["rule"] = mine[0][1]
                p["full"] = p.get("full") or full
                woke.append(sub["trigger"])
        s.update({"ok": iso(now), "fails": 0, "error": None, "seen": uniq([i["key"] for i in items] + s.get("seen", []))[:1000],
                  "last": {"items": len(items), "new": len(fresh), "woke": woke, "full": full}})
        log.append({"at": iso(now), "source": key, "ok": True, "items": len(items), "new": len(fresh), "woke": woke,
                    "matches": matches, "unmatched": [brief(i) for i in fresh if i["key"] not in hit][:3],
                    "n_unmatched": len([i for i in fresh if i["key"] not in hit]), "usd": round(usd, 5), "secs": secs})
    st["log"] = (log + st.get("log", []))[:200]
    return log


def running(st):
    r = st.get("running")
    if r:
        try:
            os.kill(r["pid"], 0)
            return r
        except (OSError, KeyError, TypeError):
            st["running"] = None
    return None


def already_run(tid, p):
    """Every new item of this wake is on the done list since: the run that was going when it came read it too. An item
    is matched by its own ID in the source, as the item's key or among the details it was handed over with (a case
    workflow's key is its case). Not sure of one (a full page, a sweep, no IDs kept): the wake stands."""
    keys = p.get("keys") or []
    if not keys or len(keys) < p["n"] or p.get("full") or p.get("sweep") or not load(paths.SETTINGS, {}).get("skip_done", True):
        return False
    ran, ended = {}, set()
    try:
        with open(paths.DONE_LIST, encoding="utf-8") as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("entry") != tid:
                    continue
                vals = [str(e.get("item") or "").split(tid + ":", 1)[-1]]
                vals += [v for v in (e.get("input") or {}).values() if isinstance(v, str)] if isinstance(e.get("input"), dict) else []
                ran.setdefault(e.get("wf"), set()).update(vals)
                (ended.discard if e.get("status") in ("queued", "started") else ended.add)(e.get("wf"))
    except OSError:
        return False
    done = set().union(*[ran[w] for w in ended if w in ran]) if ended else set()
    return all(k in done for k in keys)


def deliver(srcs, st, now):
    """Start the woken run of each workflow whose new items are due, one at a time."""
    c = conf()
    subs = {sub["trigger"]: sub for s in srcs.values() for sub in s["subs"]}
    started = []
    today = now.astimezone().strftime("%Y-%m-%d")
    for tid, p in list(st["pending"].items()):
        sub = subs.get(tid)
        if not sub:
            st["pending"].pop(tid)      # no longer watched
            continue
        soon = sub["soon"]
        if p.get("sweep") and not load(paths.SETTINGS, {}).get("skip_done", True):
            p["waits"] = "the sweep needs Run each item once on, or it would run everything again"
            continue
        if soon["mode"] != "now" and not p.get("sweep"):
            at = slot(soon, now.astimezone())
            last = parse(st.get("delivered", {}).get(tid))
            if not at or (last and last >= at):
                p["waits"] = "until %s" % soon["at"]
                continue
        if c["runs"] != "headless":
            p["waits"] = "woken runs are off: run it from the Inbox"
            continue
        if running(st):
            p["waits"] = "after the run that's going"
            continue
        if already_run(tid, p):
            st["pending"].pop(tid)      # the run that was going read them too
            continue
        day = st.setdefault("runs_by_day", {})
        if day.get(today, 0) >= c["max_runs_a_day"]:
            p["waits"] = "today's %d woken runs are used up" % c["max_runs_a_day"]
            continue
        r = wake(tid, p, sub)
        if r.get("error"):
            p["waits"] = r["error"]
            continue
        if p.get("sweep"):
            r["sweep"] = True
            sweep_of(st, tid, now)["last"] = iso(now)
        st["running"] = r
        if not p.get("sweep"):
            st.setdefault("delivered", {})[tid] = iso(now)
        st["woken"] = ([dict(r, n=p["n"], first=p["first"], source=p["source"], rule=p.get("rule"))] + st.get("woken", []))[:100]
        day[today] = day.get(today, 0) + 1
        st["pending"].pop(tid)
        started.append(tid)
    return started


def server_status(max_age=6 * 3600):
    """Every MCP server's status as a headless run sees it ({name: connected|needs-auth|failed}), read from one tiny
    Haiku turn with nothing denied, kept in tools.json for a few hours."""
    known = load(TOOLS, {})
    if known.get("_status") and time.time() - known.get("_status_t", 0) < max_age:
        return known["_status"]
    exe = claude_bin()
    if not exe:
        return known.get("_status", {})
    try:
        out = subprocess.run([exe, "-p", "ok", "--model", "haiku", "--max-turns", "1", "--output-format", "stream-json",
                              "--verbose"], capture_output=True, text=True, timeout=180, cwd=paths.PROJECT,
                             env=dict(os.environ, MCP_CONNECTION_NONBLOCKING="false")).stdout
    except (OSError, subprocess.TimeoutExpired):
        return known.get("_status", {})
    for l in out.splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if e.get("type") == "system" and e.get("subtype") == "init":
            known["_status"] = {m["name"]: m.get("status") for m in e.get("mcp_servers", []) if m.get("name")}
            known["_status_t"] = time.time()
            dump(TOOLS, known)
            break
    return known.get("_status", {})


def plugin_twin_names():
    """The MCP servers installed plugins bring, by name (lower case)."""
    import glob
    names = set()
    for mcp in glob.glob(os.path.expanduser("~/.claude/plugins/**/.mcp.json"), recursive=True):
        try:
            with open(mcp, encoding="utf-8") as fh:
                names |= {n.lower() for n in json.load(fh).get("mcpServers", {})}
        except (OSError, ValueError, AttributeError):
            continue
    return names


def signed_out_twins():
    """claude.ai connectors that need signing in again while a plugin brings its own copy of the same server (e.g.
    Slack): in a headless run the claude.ai copy wins and hides the plugin's, so a woken run would find no tools.
    Only those copies are set aside; a claude.ai connector that is connected, or has no twin, is left alone."""
    st = server_status()
    twins = plugin_twin_names()
    return sorted(n for n, v in st.items()
                  if n.startswith("claude.ai ") and v == "needs-auth" and n[len("claude.ai "):].lower() in twins)

def wake(tid, p, sub):
    exe = claude_bin()
    if not exe:
        return {"error": "the claude command isn't installed where the watcher can find it"}
    if p.get("sweep"):
        what = "a full check of everything since the last sweep"
    elif p["n"] and p.get("first"):
        what = '%d new: "%s"%s' % (p["n"], p["first"].replace('"', "'"), " and more" if p["n"] > 1 else "") + (
            ', matched "%s"' % p["rule"] if p.get("rule") else "")
    else:
        what = "%d new" % p["n"] if p["n"] else "a full page"
    by = "the daily sweep" if p.get("sweep") else p["source"]
    import models   # the model picked for this workflow on the Build page
    mo = models.chosen(tid)
    line = "delegate run triggers %s: (woken: since %s, by %s's watcher, %s)" % (tid, p["since"], by, what)
    os.makedirs(RUNS, exist_ok=True)
    log = os.path.join(RUNS, "%s-%s.log" % (time.strftime("%Y%m%d-%H%M%S"), tid))
    cmd = [exe, "-p", line, "--model", mo["id"], "--effort", mo["effort"], "--permission-mode", "auto", "--output-format", "text",
           "--append-system-prompt", 'This run is on %s. Put "ran_on": "%s" on its Woken line. '
           "Name only what this workflow is about: an unrelated message you come across is never described, in the chat, a "
           "step or a summary." % ((models.words(mo),) * 2)]
    deny = signed_out_twins()
    if deny:
        cmd += ["--settings", json.dumps({"deniedMcpServers": [{"serverName": n} for n in deny]})]
    if any((load(os.path.join(paths.CONNECTIONS, n + ".json"), {}).get("method") == "chrome")
           for n in (sub.get("connection"),) if n):
        cmd.append("--chrome")
    env = dict(os.environ, PATH=os.path.dirname(exe) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
               MCP_CONNECTION_NONBLOCKING="false")    # its connectors loaded before it starts, as in a check
    with open(log, "w") as out:
        out.write(line + "\n\n")
        out.flush()
        pr = subprocess.Popen(cmd, cwd=paths.PROJECT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              env=env, start_new_session=True)
    return {"pid": pr.pid, "trigger": tid, "started": iso(utcnow()), "line": line, "log": os.path.basename(log)}


# ---------------------------------------------------------------- the sweep: the full check that catches misses
LEARN_DAYS = 14


def today_local(now):
    return now.astimezone().date()


def sweep_of(st, tid, now):
    """A watched workflow's sweep: learning (every day, for 2 weeks after it starts or after a miss), then settled
    (every Monday). The watcher's glance is cheap but only sees sender and subject; the sweep is the workflow's own
    trigger, run for real over everything since the last sweep, so what the glance missed still runs, a few hours
    late, and the miss is shown with a rule that would have caught it."""
    sw = st.setdefault("sweeps", {}).get(tid)
    if not sw:
        d = today_local(now)
        sw = st["sweeps"][tid] = {"phase": "learning", "began": d.isoformat(),
                                  "until": (d + dt.timedelta(days=LEARN_DAYS)).isoformat(), "last": iso(now),
                                  "sweeps": 0, "misses": 0, "found": []}
    return sw


def sweep_when(sw):
    at = conf().get("sweep_at", "18:00")
    return {"mode": "day", "at": at} if sw["phase"] == "learning" else {"mode": "week", "day": 0, "at": at}


def sweep_next(sw, now):
    soon, loc = sweep_when(sw), now.astimezone()
    last = slot(soon, loc)
    step = dt.timedelta(days=1 if soon["mode"] == "day" else 7)
    nxt = last if (parse(sw.get("last")) or loc) < last else last + step
    return nxt


def plan_sweeps(srcs, st, now):
    """Queue the sweep of each watched workflow whose time has come (it runs through the woken-run path)."""
    queued = []
    for s in srcs.values():
        for sub in s["subs"]:
            tid = sub["trigger"]
            sw = sweep_of(st, tid, now)
            at = slot(sweep_when(sw), now.astimezone())
            last = parse(sw.get("last"))
            if not at or (last and last >= at) or sw.get("queued") == iso(at):
                continue
            good = parse(sw.get("good")) or last      # back to the last sweep that ran, past any that failed
            since = (good - MARGIN) if good else now - dt.timedelta(hours=24)
            p = st["pending"].get(tid) or {"n": 0, "first": "", "source": s["label"]}
            p.update({"since": iso(min(since, parse(p["since"])) if p.get("since") else since), "sweep": True})
            st["pending"][tid] = p
            sw["queued"] = iso(at)
            queued.append(tid)
    return queued


def done_since(tid, t0, t1):
    """The items this trigger ran between t0 and t1, from the done list: {wf: last line}."""
    out = {}
    try:
        with open(paths.DONE_LIST, encoding="utf-8") as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("entry") == tid and t0 <= (e.get("t") or "") <= t1:
                    out[e["wf"]] = e
    except OSError:
        pass
    return out


def suggest(info):
    """The smallest watch filter that would have caught this item: its sender's domain, else None."""
    m = re.search(r"@([a-z0-9-]+)\.", (info.get("from") or "").lower())
    if m and m.group(1) not in ("gmail", "outlook", "hotmail", "yahoo", "icloud", "live", "me"):
        return m.group(1)
    return None


# ---------------------------------------------------------------- did a woken run happen? (its trace says so)
def traces_of(tid, since):
    """When the dispatcher ran this trigger, from its request traces: [(started, was it woken)], since a time."""
    out = []
    try:
        names = os.listdir(paths.REQUESTS)
    except OSError:
        return out
    floor = parse(since).timestamp() - 5
    for n in names:
        p = os.path.join(paths.REQUESTS, n)
        try:
            if not n.endswith(".jsonl") or os.path.getmtime(p) < floor:
                continue
            with open(p, encoding="utf-8") as fh:
                rows = [json.loads(l) for l in fh if l.strip()]
        except (OSError, ValueError):
            continue
        rows = [x for x in rows if isinstance(x, dict)]
        t = next((x.get("started") for x in rows if x.get("header")), None)
        if t and parse(t).timestamp() >= floor and any(x.get("entry_match") == tid for x in rows):
            out.append((t, any(x.get("type") == "Woken" for x in rows)))
    return sorted(out)


def why_failed(name):
    """Why a run that left no trace didn't happen, in a few words, from its log."""
    try:
        with open(os.path.join(RUNS, name or ""), encoding="utf-8", errors="replace") as fh:
            text = fh.read(20000).split("\n\n", 1)[-1].lower()
    except OSError:
        text = ""
    if re.search(r"unknown skill|core-dispatcher.{0,60}(isn.t|not) (available|loaded|found)|delegate.{0,40}(isn.t|not|wasn.t) "
                 r"(loaded|installed|available|enabled)|delegate (is|was) (switched off|turned off|unlinked|disabled)", text):
        return "Delegate wasn\u2019t loaded in this folder"
    if re.search(r"not logged in|please run /login|invalid api key|authentication_error", text):
        return "Claude was signed out"
    if re.search(r"usage limit|rate limit|limit reached|credit balance", text):
        return "the usage limit was reached"
    return "it stopped before it started the workflow"


def judge(st, now):
    """Mark each woken run that has ended as run (ok) or failed: a run that happened leaves a request trace with a
    Woken line, one that didn't leaves none. Runs from before this was kept are judged the same way, once."""
    woken, going = st.get("woken", []), (st.get("running") or {}).get("started")
    for i, w in enumerate(woken):
        if "ok" in w or w.get("started") == going or not w.get("started"):
            continue
        later = [x["started"] for x in woken[:i] if x.get("trigger") == w["trigger"] and x.get("started")]
        until = min(later) if later else iso(now)
        w["ok"] = any(k and t < until for t, k in traces_of(w["trigger"], w["started"]))
        if not w["ok"]:
            w["why"] = why_failed(w.get("log"))
    for tid, sw in st.get("sweeps", {}).items():
        if "good" in sw:
            continue
        mine = [w for w in woken if w.get("trigger") == tid and w.get("sweep") and "ok" in w]
        good = next((w["started"] for w in mine if w["ok"]), None)
        if mine and not mine[0]["ok"] and good:
            sw["good"] = good      # the last full check that happened: the next one goes back to it
            sw["result"] = "failed"


def failures(st, tid):
    """This workflow's automatic runs that failed since it last ran (woken, or by hand): None when there are none."""
    bad = []
    for w in st.get("woken", []):
        if w.get("trigger") != tid or "ok" not in w:
            continue
        if w["ok"]:
            break
        bad.append(w)
    if not bad:
        return None
    ran = traces_of(tid, bad[-1]["started"])
    if ran:
        bad = [w for w in bad if w["started"] > ran[-1][0]]
    if not bad:
        return None
    since = [m.group(1) for m in (re.search(r"since (\S+?),", w.get("line", "")) for w in bad) if m]
    return {"n": len(bad), "last": bad[0]["started"], "first": bad[-1]["started"], "why": why_failed(bad[0].get("log")),
            "since": min(since) if since else bad[-1]["started"],
            "items": uniq([w["first"] for w in bad if w.get("first")])[:3]}


def finish_sweep(st, r, now):
    """A sweep run has ended: what it ran that the watcher never matched is a miss."""
    tid = r["trigger"]
    sw = sweep_of(st, tid, now)
    if r.get("ok") is False:     # it never ran: nothing was checked, so its window stays open for the next one
        sw.pop("queued", None)
        sw["result"] = "failed"
        return []
    sw["good"] = r["started"]
    ran = done_since(tid, r["started"], iso(now))
    matched = set(st.get("matched", {}).get(tid, []))
    cache = {k: v for src in st.get("sources", {}).values() for k, v in src.get("items", {}).items()}
    misses = []
    for wf, e in ran.items():
        key = (e.get("item") or "").split(":", 1)[-1]
        if e.get("status") in ("started", "linked") or key in matched:
            continue
        info = cache.get(key, {})
        misses.append({"at": iso(now), "run": wf, "label": (e.get("label") or info.get("subject") or "")[:90],
                       "from": info.get("from", ""), "subject": info.get("subject", ""), "rule": suggest(info)})
    d = today_local(now)
    sw["sweeps"] = sw.get("sweeps", 0) + 1
    sw["ran"] = len(ran)
    sw.pop("queued", None)
    if misses:
        sw.update(phase="learning", until=(d + dt.timedelta(days=LEARN_DAYS)).isoformat(),
                  misses=sw.get("misses", 0) + len(misses), found=(misses + sw.get("found", []))[:20])
        sw.pop("settled", None)
    elif sw["phase"] == "learning" and d.isoformat() >= sw["until"]:
        sw.update(phase="settled", settled=d.isoformat())
    sw["result"] = "%d missed" % len(misses) if misses else ("nothing missed" if ran else "nothing new")
    return misses


# ---------------------------------------------------------------- what the board shows
def planned(srcs):
    """Checks planned this month and their cost, from the pace and each source's measured cost."""
    st = load(STATE, {})
    cost = {}
    for e in st.get("log", []):
        if e.get("ok") and e.get("usd") is not None:
            cost.setdefault(e["source"], []).append(e["usd"])
    keen = any(sub["soon"]["mode"] == "now" for s in srcs.values() for sub in s["subs"])
    checks_now = (5 * (40 + 5) + 2 * 4) * 52 / 12 if keen else 0      # weekdays 40 + 5, weekends 4: ~1,010 a month
    usd = 0
    for k, s in srcs.items():
        avg = sum(cost.get(k, [0.001])) / max(1, len(cost.get(k, [0.001])))
        n = checks_now if any(sub["soon"]["mode"] == "now" for sub in s["subs"]) else 31
        usd += avg * n if s["kind"] != "web" else 0
    return round(usd, 2)


def sweep_view(st, tid, now):
    sw = st.get("sweeps", {}).get(tid)
    if not sw:
        return None
    left = (dt.date.fromisoformat(sw["until"]) - today_local(now)).days if sw["phase"] == "learning" else 0
    return {k: sw.get(k) for k in ("phase", "began", "until", "settled", "last", "sweeps", "misses", "found", "result")} | {
        "when": ("every day " if sw["phase"] == "learning" else "every Monday ") + sweep_when(sw)["at"],
        "next": iso(sweep_next(sw, now)), "days_left": max(0, left), "day": LEARN_DAYS - max(0, left)}


def _unwatched(name):
    """A workflow with a watch filter that isn't watched yet (not published), as a sub for add_rule's --check."""
    for e in entries.load():
        if not e.get("inside") or e.get("start_of"):
            continue
        tid, skill = e["id"], e.get("workflow") or e.get("skill") or ""
        if name not in (tid, skill, skill.replace("workflow-", "", 1)) and not skill.endswith("-" + name):
            continue
        f = [w.strip().lower() for w in (_one((entries.definition(skill) or {}).get("watch filter")) or "").split(",") if w.strip()]
        if f:
            return {"trigger": tid, "workflow": skill, "filter": f}
    return None


def add_rule(name, rule, check_only=False):
    """Add a learned watch rule to one watched workflow (a run setting in config/watch.json, like how soon: no draft).
    First a backtest over the emails the watcher has seen: what the rule would have woken it for, and whether it
    catches each miss its sweep found. --check prints that and changes nothing."""
    rule = " + ".join(w.strip().lower() for w in rule.split("+") if w.strip())
    if not rule or "," in rule:
        return {"error": "one rule at a time: a word, or words joined by +"}
    srcs, _ = sources()
    subs = [(x, b) for x in srcs.values() for b in x["subs"]
            if name in (b["trigger"], b["workflow"], b["workflow"].replace("workflow-", "", 1)) or b["workflow"].endswith("-" + name)]
    st = load(STATE, {})
    if len(subs) != 1 and check_only:   # not watched yet (a new workflow's draft): test it on every email seen
        sub = _unwatched(name)
        if not sub:
            return {"error": "no single workflow with a watch filter is called %r" % name}
        items = {k: v for x in st.get("sources", {}).values() for k, v in (x.get("items") or {}).items()}
    elif len(subs) != 1:
        return {"error": "no single watched workflow is called %r" % name}
    else:
        src, sub = subs[0]
        items = st.get("sources", {}).get(src["key"], {}).get("items", {})
    probe = dict(sub, filter=[rule])
    would = [v for v in items.values() if rule_of(probe, v)]
    already = [v for v in would if rule_of(dict(sub, filter=sub["filter"] or ["\0"]), v)]
    found = (st.get("sweeps", {}).get(sub["trigger"]) or {}).get("found", [])
    caught = [f for f in found if rule_of(probe, f)]
    out = {"workflow": sub["workflow"], "trigger": sub["trigger"], "rule": rule,
           "backtest": {"seen": len(items), "would_wake": len(would), "new_wakes": len(would) - len(already),
                        "examples": [v.get("subject") for v in would[:5]],
                        "new_examples": [v.get("subject") for v in would if v not in already][:5],
                        "misses_caught": len(caught), "misses": len(found)}}
    if not sub["filter"]:
        out["note"] = "it has no watch filter, so it already wakes for anything new: nothing to add"
        return out
    if rule in sub["filter"] or rule in conf().get("rules", {}).get(sub["trigger"], []):
        out["note"] = "it already has this rule"
        return out
    if check_only:
        out["note"] = "nothing changed (--check)"
        return out
    c = conf()
    c.setdefault("rules", {}).setdefault(sub["trigger"], []).append(rule)
    dump(CONF, c)
    for f in found:          # the misses this rule now catches are dealt with
        if rule_of(probe, f):
            f["fixed"] = rule
    if found:
        dump(STATE, st)
    status()
    out["added"] = True
    return out


def status(srcs=None, skipped=None):
    if srcs is None:
        srcs, skipped = sources()
    st = load(STATE, {})
    c = conf()
    now = utcnow()
    rows = []
    for k, s in sorted(srcs.items(), key=lambda kv: kv[1]["label"].lower()):
        ss = st.get("sources", {}).get(k, {})
        rows.append({"key": k, "label": s["label"], "kind": s["kind"], "connection": s.get("connection"),
                     "how": {"web": "read by plain code, free", "connector": "one exact call by Haiku",
                             "chrome": "one batch in its own Chrome tab, by Haiku"}[s["kind"]],
                     "last_ok": ss.get("ok"), "last_try": ss.get("tried"), "fails": ss.get("fails", 0),
                     "error": ss.get("error"), "last": ss.get("last"), "due": due(s, st if st.get("sources") else
                                                                                    {"sources": {}}, now, c["budget"]),
                     "subs": [{k2: v for k2, v in sub.items() if k2 != "soon"} | {"pending": st.get("pending", {}).get(sub["trigger"]),
                               "sweep": sweep_view(st, sub["trigger"], now), "failed": failures(st, sub["trigger"]),
                               "last_woken": next((w for w in st.get("woken", []) if w.get("trigger") == sub["trigger"]), None)}
                              for sub in s["subs"]]})
    mk = month_key(now)
    out = {"at": iso(now), "budget": c["budget"], "runs": c["runs"], "spent": round(st.get("spend", {}).get(mk, 0), 4),
           "planned": planned(srcs), "slowed": ahead_of_budget(now, st, c["budget"]) if st else False,
           "pace": interval(now, st or {}, c["budget"]), "sources": rows,
           "unwatched": [{k2: v for k2, v in r.items() if k2 != "soon"} for r in (skipped or [])],
           "running": st.get("running"), "woken": st.get("woken", [])[:20], "log": st.get("log", [])[:30],
           "board_server": True}
    dump(STATUS, out)
    return out


# ---------------------------------------------------------------- commands
def tick(force=False, only=None):
    os.makedirs(DIR, exist_ok=True)
    with open(LOCK, "w") as lk:
        try:
            fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"skipped": "another check is going"}
        srcs, skipped = sources()
        st = load(STATE, {})
        st.setdefault("sources", {})
        st.setdefault("pending", {})
        was = st.get("running")
        now = utcnow()
        ended = bool(was) and not running(st)
        judge(st, now)
        if ended and was.get("sweep"):
            w = next((x for x in st.get("woken", []) if x.get("started") == was.get("started")), {})
            finish_sweep(st, dict(was, ok=w.get("ok")), now)
        log = check(srcs, st, now, only=only, force=force)
        plan_sweeps(srcs, st, now)
        started = deliver(srcs, st, now)
        dump(STATE, st)
        out = status(srcs, skipped)
        return {"checked": log, "woke": started, "spent": out["spent"], "watched": len(srcs)}


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "tick":
        print(json.dumps(tick()))
    elif cmd == "check":
        print(json.dumps(tick(force=True, only=argv[1] if len(argv) > 1 else None), indent=1))
    elif cmd == "status":
        print(json.dumps(status(), indent=1, ensure_ascii=False))
    elif cmd == "set" and len(argv) >= 3:
        c, name, text = conf(), argv[1], argv[2].strip()
        inside = [e for e in entries.load() if e.get("inside") and not e.get("start_of")]
        hits = [e for e in inside if name in (e["id"], e.get("workflow"), (e.get("workflow") or "").replace("workflow-", "", 1))]
        hits = hits or [e for e in inside if (e.get("workflow") or "").endswith("-" + name)]
        if len(hits) != 1:
            print(json.dumps({"error": "no single workflow with a trigger is called %r" % name}))
            return 1
        tid = hits[0]["id"]
        if text.lower() not in ("recommended", "off", "at set times") and not how_soon(text):
            print(json.dumps({"error": "say: as soon as it arrives, once a day 08:30, once a week mon 08:30, at set times, off or recommended"}))
            return 1
        if text.lower() == "recommended":
            c["workflows"].pop(tid, None)
        else:
            c["workflows"][tid] = text
        dump(CONF, c)
        print(json.dumps({"trigger": tid, "how_soon": text, "status": status()["at"]}))
    elif cmd == "sweep" and len(argv) == 2:
        srcs, _ = sources()
        subs = [sub for x in srcs.values() for sub in x["subs"] if argv[1] in (sub["trigger"], sub["workflow"])]
        if not subs:
            print(json.dumps({"error": "no watched workflow is called %r" % argv[1]}))
            return 1
        st = load(STATE, {})
        st.setdefault("pending", {})
        sw = sweep_of(st, subs[0]["trigger"], utcnow())
        sw["last"] = iso(utcnow() - dt.timedelta(days=2))     # due at its latest slot: the next tick starts it
        sw.pop("queued", None)
        dump(STATE, st)
        print(json.dumps({"trigger": subs[0]["trigger"], "note": "its sweep starts at the next tick (within a minute) when woken runs are on"}))
    elif cmd == "rule" and len(argv) >= 3:
        print(json.dumps(add_rule(argv[1], argv[2], check_only="--check" in argv), indent=1, ensure_ascii=False))
    elif cmd == "runs" and len(argv) == 2 and argv[1] in ("on", "off"):
        c = conf()
        c["runs"] = "headless" if argv[1] == "on" else "off"
        dump(CONF, c)
        print(json.dumps({"runs": c["runs"]}))
    elif cmd == "every" and len(argv) == 2:
        c = conf()
        if argv[1] == "off":
            c.pop("every_min", None)
        else:
            c["every_min"] = int(argv[1])
        dump(CONF, c)
        print(json.dumps({"every_min": c.get("every_min"), "note": "testing pace: checks this often at any hour" if c.get("every_min") else "back to the normal pace"}))
    elif cmd == "budget" and len(argv) == 2:
        c = conf()
        c["budget"] = float(argv[1])
        dump(CONF, c)
        print(json.dumps({"budget": c["budget"]}))
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
