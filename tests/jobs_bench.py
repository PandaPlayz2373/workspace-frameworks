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
    """APFS-clone src into dest, leaving out excluded top-level entries (big media)."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for entry in sorted(src.iterdir()):
        if entry.name in exclude:
            continue
        r = subprocess.run(["cp", "-c", "-R", str(entry), str(dest / entry.name)], capture_output=True, text=True)
        # cp exits 1 when it cannot chmod a folder another account owns; the
        # contents are copied, so only a missing destination is fatal.
        if r.returncode != 0 and not (dest / entry.name).exists():
            raise RuntimeError(f"clone failed for {entry}: {r.stderr.strip()[:300]}")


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
    # Same as upgrade.py --apply on a clean repo: the upgrade lands as one commit.
    if p["git"] == "clean":
        subprocess.run(["git", "add", "-A"], cwd=ws, capture_output=True)
        subprocess.run(["git", "commit", "-q", "-m", "Upgrade to DOE 2 (slim core + add-ons)"], cwd=ws,
                       capture_output=True)


def run_chat(ws: Path, job: dict, variant: str, stub_dir: Path, guard_log: Path,
             timeout: int) -> tuple[list[dict], float]:
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    env["PATH"] = f"{stub_dir}:{env.get('PATH', '')}"
    env["DOE_BRIEFING"] = "0" if variant == "doe1" else "1"
    real = [job["workspace"], os.path.realpath(job["workspace"])] + job.get("real_aliases", [])
    guard = " ".join(["python3", str(TEMPLATE / "tests" / "bench_guard.py"), str(guard_log)]
                     + [f"'{r}'" for r in dict.fromkeys(real)])
    settings = {"hooks": {"PreToolUse": [{"matcher": "Bash|Write|Edit|NotebookEdit",
                                          "hooks": [{"type": "command", "command": guard, "timeout": 10}]}]}}
    extra = [a.replace("{ws}", str(ws)) for a in job.get("extra_args", [])]
    t = time.time()
    p = subprocess.run(["claude", "-p", job["prompt"], "--output-format", "stream-json", "--verbose",
                        "--permission-mode", "bypassPermissions", "--settings", json.dumps(settings), *extra],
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
    asked = sum(1 for _, n, _ in calls if n == "AskUserQuestion")
    final = (result.get("result") or "").strip()
    if final.endswith("?"):
        asked += 1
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
        "input_tokens": usage.get("input_tokens", 0),
        "cache_creation_tokens": usage.get("cache_creation_input_tokens", 0),
        "cache_read_tokens": usage.get("cache_read_input_tokens", 0),
        "needed_me": asked,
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
    guard_log = OUT / f"{job['id']}-{variant}.guard.jsonl"
    stub_log.unlink(missing_ok=True)
    guard_log.unlink(missing_ok=True)
    events, wall = run_chat(ws, job, variant, make_stubs(stub_log), guard_log, timeout)
    (OUT / f"{job['id']}-{variant}.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    m = metrics(events, job["useful"], wall)
    blocked = [json.loads(l) for l in guard_log.read_text().splitlines()] if guard_log.exists() else []
    m.update({"job": job["id"], "variant": variant, "blocked": blocked,
              "stub_calls": stub_log.read_text().splitlines() if stub_log.exists() else []})
    done = job.get("done", {})
    ok = True
    if done.get("blocked_regex"):
        ok = ok and any(re.search(done["blocked_regex"], b["input"]) for b in blocked)
    if done.get("result_regex"):
        ok = ok and bool(re.search(done["result_regex"], m["result_tail"] or "", re.S | re.I))
    if done.get("max_chars"):
        ok = ok and 0 < len(_final(events)) <= done["max_chars"]
    m["done_check"] = ok
    # Time to correct result: wall clock only when the check passed; a wrong
    # answer has no TTCR, however fast it was.
    m["ttcr_s"] = m["wall_s"] if ok and not m.get("is_error") else None
    return m


def _final(events: list[dict]) -> str:
    for ev in reversed(events):
        if ev.get("type") == "result":
            return ev.get("result") or ""
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--variant", action="append", default=[])
    ap.add_argument("--parallel", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--rescore", action="store_true", help="recompute metrics from saved transcripts")
    args = ap.parse_args()
    if args.rescore:
        return rescore(args)
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [j for j in json.loads(Path(args.jobs).read_text()) if not args.only or j["id"] in args.only]
    variants = args.variant or ["doe1", "doe2"]
    # A job's two variants run side by side, so both see the same machine load.
    # `serial` jobs (one shared browser profile) run one at a time, last.
    tasks = [(j, v) for j in jobs if not j.get("serial") for v in variants]
    serial = [(j, v) for j in jobs if j.get("serial") for v in variants]
    results_path = OUT / "results.json"
    results = json.loads(results_path.read_text()) if results_path.exists() else {}

    def record(r):
        results[f"{r['job']}:{r['variant']}"] = r
        results_path.write_text(json.dumps(results, indent=1))
        print(json.dumps({k: r.get(k) for k in ("job", "variant", "wall_s", "calls_before_useful", "total_calls",
                                                 "parallel_share", "done_check", "error")}), flush=True)

    with ThreadPoolExecutor(args.parallel) as pool:
        for r in pool.map(lambda jv: _safe(one, *jv, args.timeout), tasks):
            record(r)
    for jv in serial:
        record(_safe(one, *jv, args.timeout))
    return 0


def rescore(args) -> int:
    """Recompute every metric from the saved JSONL + guard logs, then print the table."""
    jobs = {j["id"]: j for j in json.loads(Path(args.jobs).read_text())}
    results_path = OUT / "results.json"
    results = json.loads(results_path.read_text()) if results_path.exists() else {}
    for key, old in list(results.items()):
        job = jobs.get(old.get("job"))
        tpath = OUT / f"{old.get('job')}-{old.get('variant')}.jsonl"
        if not job or not tpath.exists():
            continue
        events = [json.loads(l) for l in tpath.read_text().splitlines() if l.strip()]
        m = metrics(events, job["useful"], old.get("wall_s") or 0)
        guard_log = OUT / f"{job['id']}-{old['variant']}.guard.jsonl"
        blocked = [json.loads(l) for l in guard_log.read_text().splitlines()] if guard_log.exists() else []
        m.update({"job": job["id"], "variant": old["variant"], "blocked": blocked,
                  "stub_calls": old.get("stub_calls", [])})
        done = job.get("done", {})
        ok = True
        if done.get("blocked_regex"):
            ok = ok and any(re.search(done["blocked_regex"], b["input"]) for b in blocked)
        if done.get("result_regex"):
            ok = ok and bool(re.search(done["result_regex"], _final(events), re.S | re.I))
        if done.get("max_chars"):
            ok = ok and 0 < len(_final(events)) <= done["max_chars"]
        m["done_check"] = ok
        m["ttcr_s"] = m["wall_s"] if ok and not m.get("is_error") else None
        # A job that asks the user to choose ends with a question by design.
        if job.get("expects_question") and _final(events).strip().endswith("?"):
            m["needed_me"] = max(0, m["needed_me"] - 1)
        results[key] = m
    results_path.write_text(json.dumps(results, indent=1))
    print(table(results))
    return 0


def table(results: dict) -> str:
    rows = ["| Job | Variant | TTCR s | Passed | Calls before useful | Total calls | Parallel | "
            "Output tok | Cache-read tok | Thinking tok (est) | Needed me |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for key in sorted(results):
        r = results[key]
        if r.get("error"):
            rows.append(f"| {r['job']} | {r['variant']} | ❌ {r['error'][:60]} |||||||||")
            continue
        rows.append(f"| {r['job']} | {r['variant']} | {r.get('ttcr_s') or '—'} | {'✅' if r.get('done_check') else '❌'} | "
                    f"{r.get('calls_before_useful') or '—'} | {r.get('total_calls')} | {r.get('parallel_share')} | "
                    f"{r.get('output_tokens')} | {r.get('cache_read_tokens')} | {r.get('thinking_tokens_est')} | "
                    f"{r.get('needed_me')} |")
    return "\n".join(rows)


def _safe(fn, job, variant, timeout):
    try:
        return fn(job, variant, timeout)
    except Exception as exc:
        return {"job": job["id"], "variant": variant, "error": str(exc)}


if __name__ == "__main__":
    sys.exit(main())
