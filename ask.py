"""Ask a question about the memory: a lean Claude agent that only searches and reads it.

    python ask.py "when did I last talk to Sarah?"          answer (from ~/.day-recorder: data + memory)
    python ask.py "..." --data ~/.day-recorder-sim/x/data    another data folder (a simulation); its memory is ../memory
    python ask.py "..." --stats                              also print steps, tokens and cost

The agent gets only what it needs: Sonnet, the Bash and Read tools, no MCP servers, skills or plugins, and a
short system prompt made of the memory guide (memory_template/AGENTS.md, always the app's own copy, so every
memory folder, real or simulated, is searched with the same instructions) and the exact search command.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUIDE = HERE / "memory_template" / "AGENTS.md"
MODEL = os.environ.get("DAY_RECORDER_ASK_MODEL", "sonnet")


def system_prompt(data, memory):
    search = f"cd {HERE} && DAY_RECORDER_DATA={data} {sys.executable} search.py"
    return (f"You answer questions about one person's recorded computer activity from this memory only. "
            f"Be brief: answer with times and ids. Search first; read as little as possible. Never modify anything.\n"
            f"The memory folder is {memory} (the current directory).\n"
            f"Wherever the guide says `search.py <arguments>`, run exactly: {search} <arguments>\n\n"
            + GUIDE.read_text())


def ask(question, data=None, stats=False):
    data = Path(data or os.environ.get("DAY_RECORDER_DATA") or Path.home() / ".day-recorder" / "data").expanduser()
    memory = data.parent / "memory"
    from describe import CLAUDE_BIN
    cmd = [CLAUDE_BIN, "-p", question, "--model", MODEL, "--tools", "Bash,Read", "--allowed-tools", "Bash", "Read",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--disable-slash-commands",
           "--no-session-persistence", "--system-prompt", system_prompt(data, memory), "--output-format", "json"]
    r = subprocess.run(cmd, cwd=memory, capture_output=True, text=True, timeout=600)
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"answer": "", "error": (r.stderr or r.stdout)[-2000:]}
    u = out.get("usage", {})
    tokens = sum(u.get(k, 0) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))
    return {"answer": out.get("result", ""), "steps": out.get("num_turns"), "tokens": tokens,
            "cost_usd": out.get("total_cost_usd"), "seconds": round(out.get("duration_ms", 0) / 1000)}


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0].startswith("--"):
        sys.exit(__doc__)
    data = args[args.index("--data") + 1] if "--data" in args else None
    res = ask(args[0], data, "--stats" in args)
    if res.get("error"):
        sys.exit(f"ask failed: {res['error']}")
    print(res["answer"])
    if "--stats" in args:
        print(f"\n[{res['steps']} steps · {res['tokens']:,} tokens · ${res['cost_usd'] or 0:.3f} · {res['seconds']}s]")
