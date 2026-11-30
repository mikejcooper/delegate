"""Threads: which piece of work each step belongs to, across areas and across days.

Runs over a day's steps in 15-minute slices, in order, the way it would run live. Per slice:
  narrow (code)  rank open threads (last 14 days) by shared names/titles with the slice, and
                 recency; the top ones go to Haiku. Code never decides.
  decide (Haiku) every step → an existing thread, a new thread, or none; and a short update
                 (latest, status, people, places) for threads it touched
Threads are identified by a PROFILE, not unique keys: who (people, organisations), about (what
it is), where (subject lines, documents, pages, channels), latest (last thing that happened).

Writes, no AI: threads/<id>.json, threads/INDEX.tsv, <day>/step_threads.tsv, <day>/blocks.tsv
(visits: consecutive steps on one thread). Simulated days only see their own simulation's threads.

  python workthreads.py test 2026-11-27 11:00 4     dry run: 4 slices from 11:00, prints, writes nothing
"""
import datetime as dt
import json
import re

import memory_build as M
from workflows import claude

TH = M.MEMORY_DIR / "threads"
INDEX = TH / "INDEX.tsv"
MODEL = "haiku"
LOOKBACK_DAYS = 14
SLICE_MIN = 15
MARK = "SIMULATED.json"

PROMPT = """You sort one person's computer work into THREADS as they work. A thread is one piece of \
work with its own goal that they keep coming back to, across minutes, hours and days: a customer case, an \
email conversation, a feature they are building, a document or page they are writing, a decision, a chore. \
Recurring routines are threads too ("Morning inbox", "Daily standup", "Personal browsing"), reused each day.

Below: their AREAS OF WORK, the most likely OPEN THREADS (id | title | who | about | where | latest | last \
seen), and the NEW STEPS of the last 15 minutes (number. time | app | what | why).

How to tell threads apart:
- Several threads are usually interleaved minute by minute, often in the SAME app or chat session. The app \
or window is not evidence of the thread; the subject is.
- Same person or company alone is weak evidence: one person can be part of several threads. Same subject, \
document, page or request → same thread. Same person but a new subject → a new thread.
- Prefer an existing thread when the subject continues, even days later. Never make two threads for one thing.
- A new thread is for a distinct piece of work with its own goal, not for a single action. "none" is only for \
a few seconds' unrelated glance.

Reply with ONLY a JSON object:
{"steps": {"1": "<thread id> | new:1 | none", ...every step...},
 "new": [{"ref": "new:1", "title": "short, names the specific thing", "area": "one of their areas, or a new broad one",
          "kind": "case|email|feature|document|decision|project|chore|routine|personal",
          "who": ["people and organisations involved, as named on screen"], "about": "one line: what it is and its goal",
          "where": ["subject lines, document/page titles, channels where it happens"]}],
 "updates": [{"id": "<thread id>", "latest": "one line: what just happened", "status": "short, only if it changed",
              "add_who": [], "add_where": []}]}"""


# ---- storage ---------------------------------------------------------------------
def load_all():
    out = {}
    for p in TH.glob("*.json"):
        try:
            out[p.stem] = json.loads(p.read_text())
        except Exception:
            pass
    return out


def save(t):
    TH.mkdir(parents=True, exist_ok=True)
    (TH / f"{t['id']}.json").write_text(json.dumps(t, indent=1, ensure_ascii=False))


def write_index(threads):
    TH.mkdir(parents=True, exist_ok=True)
    rows = sorted(threads.values(), key=lambda t: t.get("last_seen", ""), reverse=True)
    INDEX.write_text("# Threads · id ⇥ title ⇥ area ⇥ kind ⇥ status ⇥ who and where ⇥ first seen ⇥ last seen ⇥ minutes ⇥ sim\n" + "".join(
        f"{t['id']}\t{t['title']}\t{t.get('area', '')}\t{t.get('kind', '')}\t{t.get('status', '')}\t{', '.join(t.get('who', []) + t.get('where', []))}\t"
        f"{t.get('first_seen', '')}\t{t.get('last_seen', '')}\t{sum(v[2] - v[1] for v in t.get('visits', []))}\t{t.get('sim') or ''}\n"
        for t in rows))


def scope_of(day):
    mk = M.day_dir(day) / MARK
    if not mk.exists():
        return None
    try:
        return json.loads(mk.read_text()).get("sim") or "simulated"
    except Exception:
        return "simulated"


def areas_for(day, scope, types):
    """The area list Haiku may choose from: your labels on real days, the simulation's own on simulated days."""
    if scope:
        try:
            got = json.loads((M.day_dir(day) / MARK).read_text()).get("areas")
            if got:
                return list(got)
        except Exception:
            pass
    return [a["name"] for a in types["areas"]]


def new_id(title, threads):
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "thread"
    i, tid = 2, base
    while tid in threads:
        tid, i = f"{base}-{i}", i + 1
    return tid


# ---- steps ----------------------------------------------------------------------
def span(t):
    a, _, b = t.replace("-", "–").partition("–")
    hm = lambda x: int(x[:2]) * 60 + int(x[3:5])
    s = hm(a.strip())
    e = hm(b.strip()) if b.strip()[:2].isdigit() else s + 1
    return s, max(s + 1, e)


def read_steps(day):
    p = M.day_dir(day) / "steps.tsv"
    if not p.exists():
        return []
    # STEP_COLS order
    return [tuple(s[k] for k in M.STEP_COLS) for s in M.read_steps_tsv(p)]


def clean_label(x):
    return re.sub(r"^new:\s*", "", (x or "").strip()) or "Other"


# ---- narrowing (code): which open threads Haiku should see ---------------------------
TOP = 15
WORD = re.compile(r"[A-Za-z][\w'&.-]{2,}")
STOP = {"the", "and", "for", "with", "from", "into", "that", "this", "then", "their", "about", "page", "opened",
        "read", "reads", "checked", "asked", "typed", "scrolled", "reviewed", "claude", "chrome", "google", "iterm2",
        "code", "canary", "microsoft", "outlook", "slack", "safari", "window", "tab", "view", "new"}


def words(text):
    return {w.lower().strip(".'") for w in WORD.findall(text or "")} - STOP


def profile_words(t):
    return words(" ".join([t.get("title", ""), t.get("about", "")] + t.get("who", []) + t.get("where", [])))


def candidates(threads, day, scope, slice_steps):
    """Open threads of the last 14 days (same world), best first: shared words with the slice, then recency."""
    since = (day - dt.timedelta(days=LOOKBACK_DAYS)).isoformat()
    pool = [t for t in threads.values() if t.get("sim") == scope and t.get("first_seen", "") <= day.isoformat()
            and t.get("last_seen", "")[:10] >= since and t.get("status") != "closed"]
    text = words(" ".join(" ".join(s[1:4]) for s in slice_steps))
    def score(t):
        return (len(profile_words(t) & text) * 2 + (3 if t.get("last_seen", "")[:10] == day.isoformat() else 0),
                t.get("last_seen", ""))
    return sorted(pool, key=score, reverse=True)[:TOP]


def line_of(t):
    return (f"{t['id']} | {t['title']} | {', '.join(t.get('who', [])[:6]) or '-'} | {t.get('about', '') or '-'} | "
            f"{'; '.join(t.get('where', [])[:4]) or '-'} | {t.get('latest', '') or '-'} | last {t.get('last_seen', '')}")


def add_unique(xs, more, cap):
    for x in more or []:
        x = (x or "").strip()
        if x and x.lower() not in {y.lower() for y in xs}:
            xs.append(x)
    return xs[:cap]


def thread_slice(sl_steps, threads, d, scope, areas, day):
    """One 15-minute slice: narrow, ask Haiku, apply. Returns (thread id or None per step, cost, new areas, touched ids)."""
    cands = candidates(threads, day, scope, sl_steps)
    body = ("AREAS OF WORK:\n" + "\n".join(f"- {a}" for a in areas)
            + "\n\nOPEN THREADS:\n" + ("\n".join(line_of(t) for t in cands) or "(none yet)")
            + "\n\nNEW STEPS:\n" + "\n".join(f"{n}. {s[0]} | {s[1]} | {s[2]} | {s[4] or '-'}" for n, s in enumerate(sl_steps, 1)))
    text, _, _, cost = claude(MODEL, PROMPT, body)
    r = json.loads(text[text.find("{"): text.rfind("}") + 1])
    refs, new_areas, touched = {}, [], set()
    for nt in r.get("new", []):
        if not nt.get("title"):
            continue
        tid = new_id(nt["title"], threads)
        area = clean_label(nt.get("area"))
        if area not in areas:
            areas.append(area)
            new_areas.append(area)
        threads[tid] = {"id": tid, "title": nt["title"].strip(), "area": area, "kind": nt.get("kind", ""),
                        "who": add_unique([], nt.get("who"), 12), "about": (nt.get("about") or "").strip(),
                        "where": add_unique([], nt.get("where"), 12), "latest": "", "status": "",
                        "first_seen": d, "last_seen": f"{d} {sl_steps[0][0][:5]}", "visits": [], "sim": scope}
        refs[nt.get("ref", "")] = tid
    assign = [None] * len(sl_steps)
    for n, v in (r.get("steps") or {}).items():
        try:
            k = int(n) - 1
            assert 0 <= k < len(sl_steps)
        except (ValueError, AssertionError):
            continue
        v = (v or "").strip()
        assign[k] = v if v in threads else refs.get(v)
    for u in r.get("updates", []):
        t = threads.get(u.get("id")) or threads.get(refs.get(u.get("id", ""), ""))
        if t:
            if u.get("latest"):
                t["latest"] = u["latest"].strip()[:160]
            if u.get("status"):
                t["status"] = u["status"].strip()[:60]
            t["who"] = add_unique(t.get("who", []), u.get("add_who"), 12)
            t["where"] = add_unique(t.get("where", []), u.get("add_where"), 12)
            touched.add(t["id"])
    return assign, cost, new_areas, touched, cands


# ---- the day ---------------------------------------------------------------------
def run_day(day, log=print):
    """Thread every step of the day, in 15-minute slices. Re-running a day replaces its assignments."""
    scope = scope_of(day)
    steps = read_steps(day)
    if not steps:
        log(f"{day} · no steps")
        return 0.0
    threads = load_all()
    d = day.isoformat()
    for t in list(threads.values()):                       # forget this day's earlier run
        if t.get("sim") == scope and any(v[0] == d for v in t.get("visits", [])):
            t["visits"] = [v for v in t["visits"] if v[0] != d]
            if not t["visits"]:
                (TH / f"{t['id']}.json").unlink(missing_ok=True)
                del threads[t["id"]]
            else:
                t["last_seen"] = max(f"{v[0]} {v[1] // 60:02d}:{v[1] % 60:02d}" for v in t["visits"])
                save(t)

    types = M.load_types()
    areas = areas_for(day, scope, types)
    order = sorted(range(len(steps)), key=lambda i: span(steps[i][0])[0])
    slices = {}
    for i in order:
        slices.setdefault(span(steps[i][0])[0] // SLICE_MIN, []).append(i)

    assign, cost, calls = [None] * len(steps), 0.0, 0
    touched, added_areas = set(), []
    for _, sl in sorted(slices.items()):
        try:
            got, c, na, tch, _ = thread_slice([steps[i] for i in sl], threads, d, scope, areas, day)
        except (ValueError, RuntimeError) as ex:
            log(f"{day} · slice at {steps[sl[0]][0][:5]} skipped: {str(ex)[:80]}")
            continue
        cost, calls = cost + c, calls + 1
        added_areas += na
        touched |= tch
        for k, i in enumerate(sl):
            assign[i] = got[k]
        for i in sl:                                          # visits: merge with the last one if within 10 min
            tid = assign[i]
            if not tid:
                continue
            t, (s, e) = threads[tid], span(steps[i][0])
            v = t.setdefault("visits", [])
            if v and v[-1][0] == d and s - v[-1][2] <= 10:
                v[-1][2] = max(v[-1][2], e)
            else:
                v.append([d, s, e])
            t["last_seen"] = max(t.get("last_seen", ""), f"{d} {e // 60:02d}:{e % 60:02d}")
            touched.add(tid)

    for tid in touched:
        if tid in threads:
            save(threads[tid])
    write_index(threads)
    if added_areas and not scope:                          # simulated days keep their areas to themselves
        types["areas"] += [{"name": a, "description": "", "first_seen": d} for a in added_areas]
        M.save_types(types)
        if scope:
            mp = M.day_dir(day) / MARK
            mk = json.loads(mp.read_text())
            mk["labels"] = sorted(set(mk.get("labels", [])) | set(added_areas))
            mp.write_text(json.dumps(mk, indent=1))

    ddir = M.day_dir(day)
    (ddir / "step_threads.tsv").write_text("".join(f"{s[0]}\t{s[5]}\t{assign[i] or ''}\n" for i, s in enumerate(steps)))
    # blocks = visits: consecutive steps on the same thread (or, unthreaded, the same area), ≤10 min apart
    runs = []
    for i in order:
        s, tid = steps[i], assign[i]
        a, b = span(s[0])
        t = threads.get(tid) if tid else None
        area = t["area"] if t else clean_label(s[1].split(" · ")[0])     # unthreaded: group by app
        caps = (s[5] or "0-0").partition("-")
        key = tid or ("area:" + area)
        if runs and runs[-1]["key"] == key and a - runs[-1]["end"] <= 10:
            r = runs[-1]
            r["end"], r["last"] = max(r["end"], b), caps[2] or caps[0]
            r["what"].append(s[2])
        else:
            runs.append({"key": key, "start": a, "end": b, "area": area, "tid": tid or "",
                         "activity": (t.get("kind") or "") if t else "",
                         "first": caps[0], "last": caps[2] or caps[0], "what": [s[2]]})
    # (blocks.tsv belongs to review.py now: this dev tool no longer writes it)

    n_thr = len({a for a in assign if a})
    log(f"{day} · {len(steps)} steps → {n_thr} threads · "
        f"{sum(a is None for a in assign)} unthreaded · {calls} Haiku call(s) · ${cost:.3f}")
    return cost


def remove_sim(name):
    gone = 0
    for t in load_all().values():
        if t.get("sim") == name:
            (TH / f"{t['id']}.json").unlink(missing_ok=True)
            gone += 1
    write_index(load_all())
    return gone


def test(day, start, n, log=print):
    """Dry run: thread n slices from start (HH:MM) of a day against the threads already in memory. Writes nothing."""
    import copy
    day = dt.date.fromisoformat(day)
    scope = scope_of(day)
    threads = {k: v for k, v in copy.deepcopy(load_all()).items() if v.get("first_seen", "") < day.isoformat()}
    steps = sorted(read_steps(day), key=lambda s: span(s[0])[0])
    s0 = int(start[:2]) * 60 + int(start[3:5])
    areas = areas_for(day, scope, M.load_types())
    total = 0.0
    for k in range(n):
        lo = s0 + k * SLICE_MIN
        sl = [s for s in steps if lo <= span(s[0])[0] < lo + SLICE_MIN]
        if not sl:
            continue
        before = set(threads)
        got, c, _, touched, cands = thread_slice(sl, threads, day.isoformat(), scope, areas, day)
        total += c
        log(f"\n━━ {lo // 60:02d}:{lo % 60:02d}–{(lo + SLICE_MIN) // 60:02d}:{(lo + SLICE_MIN) % 60:02d} · {len(sl)} steps · "
            f"{len(cands)} candidate threads shown · ${c:.4f}")
        for s, tid in zip(sl, got):
            mark = "NEW " if tid and tid not in before else "    "
            log(f"  {s[0][:11]:11s} {mark}{(threads[tid]['title'] if tid else '— none')[:44]:44s} │ {s[2][:90]}")
        for tid in sorted(touched | (set(threads) - before)):
            t = threads[tid]
            log(f"  ▸ {t['title']} · who: {', '.join(t.get('who', [])[:5])} · where: {'; '.join(t.get('where', [])[:3])}"
                f" · latest: {t.get('latest', '')[:80]}")
    log(f"\n{n} slices · ${total:.4f} · nothing written")


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == "test":
        test(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "09:00", int(sys.argv[4]) if len(sys.argv) > 4 else 4)
