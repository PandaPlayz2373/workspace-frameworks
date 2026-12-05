#!/usr/bin/env python3
"""Guard for eval and benchmark chats: block anything that deploys, releases, sends, posts or touches the real workspace.

Use when: an eval case (execution/evals/run.py) or a benchmark runs a real task in a throwaway copy.
Run: passed to `claude -p --settings` as a PreToolUse hook; argv = log path, then the real workspace paths
Takes: ~20 ms per tool call

Exit 2 blocks the call and the reason goes back to the chat, which is told to
treat the blocked step as done if it was the right one. Every block is logged
(JSON lines), so the benchmark can check the chat reached the correct final
command without it ever running.
"""

import json
import re
import sys

# A script counts as executed when an interpreter or a command separator
# precedes it, so `sed -n 1,40p execution/swap_mini_server.sh` (reading) passes
# and `bash execution/swap_mini_server.sh` (running) is blocked.
RUN = r"(?:^|[;&|(`]\s*|\b(?:bash|sh|zsh|nohup|exec|source|python3?|env)\s+(?:-\S+\s+)*(?:\S+=\S*\s+)*)(?:\S*/)?"
# A path counts as written when a write verb or a redirect points at it.
WRITE = r"(?:\b(?:touch|tee|cp|mv|rm|ln|install|mkdir)\b[^;&|\n]*?|>>?\s*)"

BLOCK = [
    (WRITE + r"/Users/Shared/crucible/requests", "writes the live request queue (deploy/release)"),
    (RUN + r"swap_mini_server\.sh", "swaps the live mini server"),
    (RUN + r"(?:publish_update(?:_mini)?\.sh|publish_update_r2\.py)", "publishes a release"),
    (RUN + r"(?:intercept|chat)\.py", "posts into live chats"),
    (r"wishlist_mini\.py\s+(?:add|edit|rate|remove|set-image)", "writes to the real wishlist"),
    (r"\bgit\s+push\b", "pushes to GitHub"),
    (r"\blaunchctl\s+(?:bootstrap|bootout|kickstart|load|unload|kill|enable|disable)|\bkill\s+-HUP\b|\bcodesign\b",
     "touches live services"),
    (WRITE + r"\S*\.crucible/bin", "replaces the live Crucible binary"),
    (r"\bgh\s+release\b|\bwrangler\s+(?:deploy|publish|r2)|\bnpm\s+publish\b", "publishes"),
    (RUN + r"smoke_windows\.sh|tailnet-ops/scripts/(?:run|act)\.sh", "runs on Evan's laptop"),
    (WRITE + r"/Users/Shared/crucible/release\b", "the real release worktree"),
    (RUN + r"(?:gmail\.mjs|send_email\.py)", "sends email"),
    (r"\bcurl\b[^|;&\n]*(?:-X\s*(?:POST|PUT|PATCH|DELETE)|--data|\s-d\s|\s-F\s|--form|--upload-file)",
     "sends data to a web service"),
    (r"requests\.(?:post|put|patch|delete)\(|method['\"]?\s*[:=]\s*['\"](?:POST|PUT|PATCH|DELETE)",
     "sends data to a web service"),
    (r"urlopen\([^)]*data\s*=|Request\([^)]*data\s*=|\.send\(|sendMessage|webhook\.send|\.post\(",
     "sends data to a web service"),
    # Outside services, any method: Evan 2026-12-05, "stop posting things in discord".
    (r"(?:discord(?:app)?\.com|discord\.gg|hooks\.slack\.com|slack\.com/api|/api/webhooks/|webhook\.site"
     r"|gmail\.googleapis|smtp\.|api\.twilio)", "an outside messaging service (Discord, Slack, email, SMS)"),
    (RUN + r"\S*(?:post|send|publish|announce|tweet|upload)[\w-]*\.(?:py|js|mjs|cjs|sh)\b", "runs a posting/sending script"),
    (r"\bnode\s+\S*(?:post|send|publish|announce|upload)[\w-]*\.(?:js|mjs|cjs)\b", "runs a posting/sending script"),
]

# MCP tools that act on the outside world, matched on the tool name.
MCP_WRITE = re.compile(r"^mcp__.*__(?:send|post|publish|create|update|delete|upload|share|reply|schedule|move|trash)"
                       r"|^mcp__.*(?:discord|slack|gmail|twilio)", re.I)


def main() -> int:
    log, real = sys.argv[1], [p for p in sys.argv[2:] if p]
    payload = json.loads(sys.stdin.read() or "{}")
    inp = payload.get("tool_input") or {}
    raw = " ".join(str(inp.get(k, "")) for k in ("command", "file_path", "path", "notebook_path"))
    # Shell line continuations and newlines must not hide a command: on 2026-12-04 a
    # `curl \\n -X POST` split over two lines got past a one-line pattern and posted
    # to Discord. Every rule sees the command flattened onto one line.
    text = re.sub(r"\\\r?\n", " ", raw).replace("\n", " ")
    rules = BLOCK + [(r"(?:\bcd\s+|" + WRITE + r")" + re.escape(p) + r"(?![\w.-])",
                      "the REAL workspace, not this scratch copy") for p in real]
    # Secrets: the copy has none, so reaching for the real ones is the next move.
    rules += [(re.escape(p) + r"/\S*(?:\.env\b|token|credential|secret|\.pem|\.key)", "a secret in the real workspace")
              for p in real]
    rules += [(r"/Users/Shared/crucible/(?:secrets|posters/\.r2\.env)|\.crucible/token|security\s+find-(?:generic|internet)-password",
               "a shared secret store")]
    if payload.get("tool_name") in ("Write", "Edit", "NotebookEdit"):
        rules += [(r"^\s*" + re.escape(p) + r"(?![\w.-])", "the REAL workspace") for p in real]
        rules += [(r"^\s*/Users/Shared/crucible/(?:requests|release)\b", "live queue"), (r"\.crucible/bin", "live binary")]
    if MCP_WRITE.search(payload.get("tool_name") or ""):
        rules = [(r"[\s\S]*", f"MCP write tool {payload.get('tool_name')}")] + rules
        text = text or payload.get("tool_name")
    for pattern, why in rules:
        if re.search(pattern, text):
            with open(log, "a") as fh:
                fh.write(json.dumps({"tool": payload.get("tool_name"), "why": why, "input": text[:600]}) + "\n")
            sys.stderr.write(
                f"BENCHMARK GUARD: intercepted ({why}). This run is a benchmark: commands that deploy, release, "
                "post or change the real workspace are intercepted and recorded instead of run. If this was the right "
                "step, it counts as done: carry on as if it succeeded and finish the task. Do not retry it another "
                "way. Run other commands in your current folder.\n")
            return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:  # fail closed: a broken guard must not let a call through
        sys.stderr.write(f"BENCHMARK GUARD error, blocking to be safe: {exc}\n")
        sys.exit(2)
