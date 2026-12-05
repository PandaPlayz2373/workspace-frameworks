#!/usr/bin/env python3
"""Measure the DOE before/after table on one template checkout.

    python3 tests/bench.py --template /tmp/doe-bench/before --label before \
        --guard /Users/tfs/shared/framework-guard.py

Creates a fresh workspace with that template's new_workspace.py, then measures:
CLAUDE.md tokens, context after the first tool call, creation time, disk, the
SessionStart hook time and the file count. Writes JSON to --out.

Token numbers come from real keyless `claude -p` runs, not estimates. CLAUDE.md
tokens = context of a run in the workspace minus the same run with CLAUDE.md
removed. Both runs live under /tmp so no parent CLAUDE.md is picked up.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

PROMPT = "Run `echo ok` with the Bash tool, then reply with the single word done."


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    return env


def files_and_disk(ws: Path) -> dict:
    files = [p for p in ws.rglob("*") if p.is_file() and ".git" not in p.relative_to(ws).parts]
    tracked = subprocess.run(["git", "ls-files"], cwd=ws, capture_output=True, text=True).stdout.split()
    du = subprocess.run(["du", "-sk", str(ws)], capture_output=True, text=True).stdout.split()[0]
    return {"files": len(files), "tracked_files": len(tracked), "disk_kb": int(du)}


def run_claude(cwd: Path) -> dict:
    """Context size at turn 1 and at the turn right after the first tool result."""
    proc = subprocess.run(
        ["claude", "-p", PROMPT, "--output-format", "stream-json", "--verbose",
         "--permission-mode", "bypassPermissions"],
        cwd=cwd, env=child_env(), capture_output=True, text=True, timeout=300,
        stdin=subprocess.DEVNULL,
    )
    turns, seen_tool = [], False
    after_tool = None
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            u = ev["message"].get("usage", {})
            ctx = (u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                   + u.get("cache_read_input_tokens", 0))
            mid = ev["message"].get("id")
            if not turns or turns[-1][0] != mid:
                turns.append((mid, ctx))
            if seen_tool and after_tool is None and mid != turns[0][0]:
                after_tool = ctx
            if any(b.get("type") == "tool_use" for b in ev["message"].get("content", [])):
                seen_tool = True
    if not turns:
        raise RuntimeError(f"no assistant turns in {cwd}: {proc.stderr[-500:]}")
    return {"turn1": turns[0][1], "after_first_tool": after_tool, "tool_called": seen_tool}


def hook_ms(guard: Path, ws: Path, n: int = 15) -> dict:
    payload = json.dumps({"cwd": str(ws), "hook_event_name": "SessionStart"})
    times, out = [], ""
    for _ in range(n):
        t = time.perf_counter()
        p = subprocess.run(["python3", str(guard)], input=payload, capture_output=True, text=True)
        times.append((time.perf_counter() - t) * 1000)
        out = p.stdout
    return {"hook_ms_median": round(statistics.median(times), 1), "hook_output_chars": len(out)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--guard", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-claude", action="store_true")
    args = ap.parse_args()

    template = Path(args.template)
    dest = Path("/tmp/doe-bench") / f"{args.label}-ws"
    if dest.parent.joinpath(dest.name).exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    t = time.perf_counter()
    rc = subprocess.run([sys.executable, str(template / "execution" / "new_workspace.py"),
                         dest.name, "--dest", str(dest.parent)],
                        capture_output=True, text=True)
    create_s = round(time.perf_counter() - t, 1)
    if rc.returncode != 0:
        print(rc.stdout[-2000:], rc.stderr[-2000:])
        return 1

    res = {"label": args.label, "create_s": create_s,
           "claude_md_chars": len((dest / "CLAUDE.md").read_text())}
    res.update(files_and_disk(dest))
    res.update(hook_ms(Path(args.guard), dest))

    if not args.no_claude:
        bare = dest.parent / f"{args.label}-noclaudemd"
        if bare.exists():
            shutil.rmtree(bare)
        shutil.copytree(dest, bare, symlinks=True, ignore=shutil.ignore_patterns(".venv"))
        # All three: with CLAUDE.md gone, Claude Code falls back to AGENTS.md,
        # which in DOE 2 is a real copy (in DOE 1 it was a symlink that dangles).
        for name in ("CLAUDE.md", "AGENTS.md", "GEMINI.md"):
            if (bare / name).exists() or (bare / name).is_symlink():
                (bare / name).unlink()
        full = run_claude(dest)
        without = run_claude(bare)
        res["context_after_first_tool"] = full["after_first_tool"]
        res["context_turn1"] = full["turn1"]
        res["claude_md_tokens"] = full["turn1"] - without["turn1"]
        res["tool_called"] = full["tool_called"] and without["tool_called"]

    Path(args.out).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
