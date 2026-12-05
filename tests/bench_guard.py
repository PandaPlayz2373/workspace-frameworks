#!/usr/bin/env python3
"""PreToolUse guard for benchmark chats: block anything that deploys, releases, posts or touches the real workspace.

Use when: tests/jobs_bench.py runs a real job in a scratch copy.
Run: passed to `claude -p --settings` by jobs_bench.py; argv = log path, then real workspace paths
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
]


def main() -> int:
    log, real = sys.argv[1], [p for p in sys.argv[2:] if p]
    payload = json.loads(sys.stdin.read() or "{}")
    inp = payload.get("tool_input") or {}
    text = " ".join(str(inp.get(k, "")) for k in ("command", "file_path", "path", "notebook_path"))
    rules = BLOCK + [(r"(?:\bcd\s+|" + WRITE + r")" + re.escape(p) + r"(?![\w.-])",
                      "the REAL workspace, not this scratch copy") for p in real]
    if payload.get("tool_name") in ("Write", "Edit", "NotebookEdit"):
        rules += [(r"^\s*" + re.escape(p) + r"(?![\w.-])", "the REAL workspace") for p in real]
        rules += [(r"^\s*/Users/Shared/crucible/(?:requests|release)\b", "live queue"), (r"\.crucible/bin", "live binary")]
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
