"""A held-back try of a workflow on one case, written as a dispatcher test in one call: the request, the item's ID,
the run (and its loop's run, for a workflow with a loop), test mode on and off, every step line, the case file's
update (written nothing, in a test), the ends and the run card.

For a try whose reads are faked or replayed (a test: nothing read live, nothing saved or sent), where the chat has
already worked out what each step does on the case. A try that reads live, step by step, logs as it goes through
run_item.py instead (the board times each step as it is logged).

    python3 -I try_case.py '<json>'      (or @file.json)
    {"skill": "<workflow skill>", "entry"?: "<start id; default its main trigger>",
     "label": "<short name>", "key": "<sender · subject · time, its fingerprint>", "found": "<one plain line>",
     "input": {<the item's fields>}, "expect"?: "<the path it should take>", "path": "<the path it took: one of the start's path labels, word for
     word, e.g. "If: a new case of a known kind"; a wrong one stops with the list>",
     "steps": [{"step": "<a step's title, exactly>", "result": "…", "type"?: "…", "as"?: "…", "because"?: "…",
                "io"?: {…}, "status"?: "done"}, …],
     "case_file"?: {"file": "<path>", "cases": [{…}]},
     "verdict": "<one line>", "summary": "<two lines>", "flow"?: ["…"], "sumup"?: "<the combine step's line>",
     "request"?: "<the request in words>"}
Prints {"ok", "request", "run", "warnings": [steps that matched no workflow step], "card": "<the run card>"}.
"""
import datetime as dt
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402
import path_check  # noqa: E402

ITEM_ID = os.path.join(HERE, "..", "..", "skills", "core-dispatcher", "item_id.py")


def call(script, *args):
    r = subprocess.run([sys.executable, "-I", script if os.path.isabs(script) else os.path.join(HERE, script), *args],
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(json.dumps({"ok": False, "why": f"{os.path.basename(script)} {args[:1]}: "
                                     + (r.stderr or r.stdout).strip()[-300:]}))
    out = r.stdout.strip()
    try:
        return json.loads(out) if out.startswith("{") else out
    except ValueError:
        return out


def new_request(text, workflow, trigger):
    os.makedirs(paths.REQUESTS, exist_ok=True)
    rid = "dispatch-" + dt.datetime.now().strftime("%H%M")
    n = 2
    while os.path.exists(os.path.join(paths.REQUESTS, rid + ".jsonl")):
        rid = "dispatch-" + dt.datetime.now().strftime("%H%M") + f"-{n}"
        n += 1
    hdr = {"header": True, "run": rid, "label": "Dispatcher run", "request": text[:80],
           "started": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": "trigger",
           "skip_done": True, "auto_approve": True, "lean_reads": True, "workflow": workflow, "watch": True,
           "trigger": trigger}
    with open(os.path.join(paths.REQUESTS, rid + ".jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps(hdr, ensure_ascii=False) + "\n")
    return rid


def main(arg):
    T = json.load(open(arg[1:], encoding="utf-8")) if arg.startswith("@") else json.loads(arg)
    sk = T["skill"]
    W = path_check.load_defs() or {}
    full = next((w for w in W.get("workflows", []) if (w.get("match") or {}).get("skill") == sk), None)
    if not full:
        raise SystemExit(json.dumps({"ok": False, "why": f"no workflow {sk} on the board"}))
    entry = T.get("entry") or (full.get("starts") or [None])[0] or full.get("trigger") or "direct"
    d = path_check.find_def(W, sk, entry)
    titles = {s.get("title") for s in d.get("steps", [])}
    loop = next(iter(d.get("loops") or []), None)
    in_loop = {k for k in (loop or {}).get("steps") or []}
    combine = next((s["title"] for s in d.get("steps", []) if loop and s.get("key") not in in_loop
                    and s.get("tag") == "Combine"), None)
    labels = [p.get("label") for p in d.get("simulated") or [] if p.get("label")]
    for k in ("path", "expect"):
        if T.get(k) and labels and T[k] not in labels:
            raise SystemExit(json.dumps({"ok": False, "why": f"{k} {T[k]!r} is not one of its paths: {labels}"}))
    rid = new_request(T.get("request") or f"test workflow {full['id']} on {T['label']}", full["id"], entry)
    call("run_item.py", "line", rid, json.dumps({"entry_match": None, "candidates": [entry],
                                                  "why": "a held-back try on one case; test mode on"}))
    ids = call(ITEM_ID, "check", "direct", f"{full['id']}:{T['key']}", "--fingerprint")
    wf, att, item = ids["wf"], ids.get("attempt", 1), ids["item"]
    case = f"{sk}/item"
    warns = []
    batch = call("run_item.py", "batch", rid, "--entry", entry, "--skill", sk, "--label", T["label"], "--test")["run"] \
        if loop else None
    run = f"{wf}-a{att}"
    call("test_mode.py", "on", "--run", batch or run, "--case", case)
    try:
        inp = json.dumps(T.get("input") or {}, ensure_ascii=False)
        call("run_item.py", "queue", rid, "--entry", entry, "--skill", sk, "--test",
             "--items", json.dumps([{"wf": wf, "item": item, "label": T["label"], "input": T.get("input") or {}}], ensure_ascii=False))
        start = ["start", rid, "--wf", wf, "--attempt", str(att), "--entry", entry, "--item", item, "--label", T["label"],
                 "--skill", sk, "--input", inp, "--found", T.get("found") or T["label"], "--test", "--case", case,
                 "--expect", T.get("expect") or T["path"]]
        call("run_item.py", *(start + (["--batch", batch] if batch else [])))
        for s in T.get("steps") or []:
            line = {"type": s.get("type") or "Checked", "step": s["step"], "result": s.get("result", ""),
                    "status": s.get("status") or "done", **{k: s[k] for k in ("as", "because", "io") if s.get(k)}}
            o = call("run_item.py", "line", run, json.dumps(line, ensure_ascii=False))
            if s["step"] not in titles or (isinstance(o, dict) and o.get("warning")):
                warns.append(s["step"])
        cf = T.get("case_file")
        if cf:
            call("case_file.py", "update", cf["file"], "--run", run, "--cases", json.dumps(cf["cases"], ensure_ascii=False))
        end = {"end": True, "verdict": T["verdict"], "summary": T["summary"], "flow": T.get("flow") or [], "attention": "none"}
        call("run_item.py", "end", run, "--status", "done", "--result", "pass", "--path", T["path"], json.dumps(end, ensure_ascii=False))
        if batch:
            if combine:
                call("run_item.py", "line", batch, json.dumps({"type": "Summed Up", "step": combine, "status": "done",
                                                                "result": T.get("sumup") or T["verdict"]}, ensure_ascii=False))
            call("run_item.py", "end", batch, "--status", "done", json.dumps(dict(end, next="A test: not counted as done"), ensure_ascii=False))
    finally:
        call("test_mode.py", "off")
    call("run_item.py", "line", rid, json.dumps({"end": True, "verdict": T["verdict"], "summary": "A test; nothing saved or sent.",
                                                  "attention": "none"}, ensure_ascii=False))
    card = call("run_card.py", batch or run)
    print(json.dumps({"ok": not warns, "request": rid, "run": batch or run, "warnings": warns, "card": card},
                     indent=1, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
