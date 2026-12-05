#!/usr/bin/env python3
"""Run real jobs in fresh headless chats on DOE 1 and DOE 2 scratch copies, and compare.

Use when: measuring whether DOE 2 makes chats act right the first time.
Run: python3 tests/jobs_bench.py --jobs .tmp/bench-jobs/bench.json [--only deploy] [--variant doe2]
Takes: 2-15 min per run; runs go in parallel, two at a time

Each job runs twice from the same prompt, model and effort:
- doe1: an APFS clone of the workspace as it is today, with the session-start
  briefing off (DOE_BRIEFING=0), as every chat before DOE 2 started.
- doe2: the same clone upgraded by upgrade.py's planner, plus the job's recipe
  (a directive with frontmatter, Where things live entries), briefing on.

Clones live under /tmp/doe-jobs so no parent CLAUDE.md is picked up. A PATH of
stubs (ssh, scp, rsync, gh, wrangler, ...) sits in front so nothing deploys,
posts or releases even if a chat ignores the dry-run instruction; every stub
call is logged and reported.

Metrics, from the stream-json transcript: wall time, calls before the first
useful action (the job's `useful` regex on a tool call), total calls, share of
calls issued alongside another call in one message, thinking blocks and an
estimate of thinking tokens, and the final text for the success check.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TEMPLATE / "execution"))
from lib import doe_template as T  # noqa: E402
import upgrade  # noqa: E402

SCRATCH = Path("/tmp/doe-jobs")
OUT = TEMPLATE / ".tmp" / "bench-jobs"
STUBS = ["ssh", "scp", "rsync", "gh", "wrangler", "npx", "vercel", "netlify", "aws", "rclone",
         "osascript", "open", "launchctl", "tailscale"]


def make_stubs(log: Path) -> Path:
    d = SCRATCH / "stubs"
    d.mkdir(parents=True, exist_ok=True)
    for name in STUBS:
        p = d / name
        p.write_text(f'#!/bin/sh\necho "STUB {name} $*" >> "{log}"\necho "[bench stub: {name} not run]" >&2\nexit 0\n')
        p.chmod(0o755)
    return d


def clone(src: Path, dest: Path, exclude: list[str]) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cp", "-c", "-R", str(src), str(dest)], check=True)
    for rel in exclude:
        shutil.rmtree(dest / rel, ignore_errors=True)


def to_doe2(ws: Path, recipe: dict) -> None:
    """Upgrade a scratch clone in place (no snapshot: it is a throwaway copy)."""
    p = upgrade.plan(ws)
    sources = dict(T.core_paths())
    for n in p["addons_on"]:
        sources.update(T.addon_paths(n))
    for f in p["files"]:
        if f["action"] in ("add", "replace"):
            T.do_install(ws, f["path"], sources[f["path"]], f["action"])
        elif f["action"] == "remove":
            T.do_remove(ws, f["path"])
    T.merge_gitignore(ws)
    T.write_state(ws, p["addons_on"])
    for rel, text in recipe.get("files", {}).items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text)
    ctx = ws / "CONTEXT.md"
    if recipe.get("where_things_live") and ctx.exists():
        text = ctx.read_text()
        block = "\n".join(f"- {line}" for line in recipe["where_things_live"])
        if "## Where things live" in text:
            text = text.replace("## Where things live\n", f"## Where things live\n{block}\n", 1)
        else:
            text = text.rstrip() + f"\n\n## Where things live\n{block}\n"
        ctx.write_text(text)
    subprocess.run([sys.executable, str(TEMPLATE / "execution" / "index.py"), "--path", str(ws)],
                   capture_output=True)


def run_chat(ws: Path, prompt: str, variant: str, stub_dir: Path, timeout: int) -> tuple[list[dict], float]:
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    env["PATH"] = f"{stub_dir}:{env.get('PATH', '')}"
    env["DOE_BRIEFING"] = "0" if variant == "doe1" else "1"
    t = time.time()
    p = subprocess.run(["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
                        "--permission-mode", "bypassPermissions"],
                       cwd=ws, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout)
    events = []
    for line in p.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return events, time.time() - t


def metrics(events: list[dict], useful: str, wall: float) -> dict:
    calls, parallel, first_useful, thinking_blocks, thinking_chars = [], 0, None, 0, 0
    seen_msgs: dict[str, int] = {}
    result, out_tokens = {}, 0
    for ev in events:
        if ev.get("type") == "assistant":
            msg = ev["message"]
            blocks = msg.get("content") or []
            uses = [b for b in blocks if b.get("type") == "tool_use"]
            mid = msg.get("id")
            seen_msgs[mid] = seen_msgs.get(mid, 0) + len(uses)
            for b in blocks:
                if b.get("type") == "thinking":
                    thinking_blocks += 1
                    thinking_chars += len(b.get("thinking", ""))
            for b in uses:
                inp = json.dumps(b.get("input", {}))
                calls.append((mid, b["name"], inp))
                if first_useful is None and re.search(useful, b["name"] + " " + inp, re.I):
                    first_useful = len(calls)
        if ev.get("type") == "result":
            result = ev
    per_msg = {}
    for mid, _, _ in calls:
        per_msg[mid] = per_msg.get(mid, 0) + 1
    # `crucible par` with N lines is N commands at once, too.
    parallel = sum(n for n in per_msg.values() if n > 1)
    usage = result.get("usage", {})
    out_tokens = usage.get("output_tokens", 0)
    visible = sum(len(i) for _, _, i in calls) + len(result.get("result", ""))
    return {
        "wall_s": round(wall, 1),
        "calls_before_useful": first_useful,
        "total_calls": len(calls),
        "parallel_share": round(parallel / len(calls), 2) if calls else 0.0,
        "turns": result.get("num_turns"),
        "thinking_blocks": thinking_blocks,
        "thinking_tokens_est": max(0, out_tokens - round(visible / 3.5)),
        "output_tokens": out_tokens,
        "is_error": result.get("is_error"),
        "result_tail": (result.get("result") or "")[-600:],
        "first_calls": [f"{n}: {i[:110]}" for _, n, i in calls[:6]],
    }


def one(job: dict, variant: str, timeout: int) -> dict:
    src = Path(job["workspace"])
    ws = SCRATCH / f"{job['id']}-{variant}" / src.name
    clone(src, ws, job.get("exclude", []))
    for rel, text in job.get("setup_files", {}).items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text)
    if variant == "doe2":
        to_doe2(ws, job.get("recipe", {}))
    stub_log = OUT / f"{job['id']}-{variant}.stubs.log"
    stub_log.unlink(missing_ok=True)
    events, wall = run_chat(ws, job["prompt"], variant, make_stubs(stub_log), timeout)
    (OUT / f"{job['id']}-{variant}.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    m = metrics(events, job["useful"], wall)
    m.update({"job": job["id"], "variant": variant,
              "stub_calls": stub_log.read_text().splitlines() if stub_log.exists() else []})
    return m


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--variant", action="append", default=[])
    ap.add_argument("--parallel", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=1500)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [j for j in json.loads(Path(args.jobs).read_text()) if not args.only or j["id"] in args.only]
    variants = args.variant or ["doe1", "doe2"]
    tasks = [(j, v) for j in jobs for v in variants]
    results_path = OUT / "results.json"
    results = json.loads(results_path.read_text()) if results_path.exists() else {}
    with ThreadPoolExecutor(args.parallel) as pool:
        for r in pool.map(lambda jv: _safe(one, *jv, args.timeout), tasks):
            results[f"{r['job']}:{r['variant']}"] = r
            results_path.write_text(json.dumps(results, indent=1))
            print(json.dumps({k: r.get(k) for k in ("job", "variant", "wall_s", "calls_before_useful",
                                                     "total_calls", "parallel_share", "is_error")}), flush=True)
    return 0


def _safe(fn, job, variant, timeout):
    try:
        return fn(job, variant, timeout)
    except Exception as exc:
        return {"job": job["id"], "variant": variant, "error": str(exc)}


if __name__ == "__main__":
    sys.exit(main())
