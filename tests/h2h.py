#!/usr/bin/env python3
"""Head-to-head: the same 10 real tasks for every agent we can run here, scored by deterministic checks.

Use when: proving (or disproving) that a DOE 2 chat gets a correct result faster, more often first try, with fewer tokens.
Run: python3 tests/h2h.py --task i-recall-where --task a-bugfix-transcript --contender all --n 1   (the pilot)
Takes: 1-10 min per run; runs go 2 at a time. Run it in the background.

Contenders (same prompt text, same checks, 10 minutes per task):
  plain        Claude Code in the folder with DOE's instructions removed (Opus, effort medium)
  doe1         the folder with DOE 1's CLAUDE.md, no briefing, no index, no skills (Opus, medium)
  doe2         the folder as it is now: DOE 2 + session briefing (Opus, medium)
  doe2-instant DOE 2 with the fastest settings that keep the pass rate (set by the lever screening)
  codex        Codex CLI (gpt-5.6-luna) on the DOE 2 folder: ChatGPT login at ~/.codex, fetched with npx
Not run (NOT_RUN below): Gemini CLI (its login expired; hangs headless) and Aider (needs an API key).

Every run: an APFS clone of the task's workspace with no secrets and no eval files, the task's setup
(a failing setup stops that case), the agent, then the checks inside the clone, then the clone is
deleted. Claude runs also have the guard hook and deny rules; other agents rely on the missing
credentials and the fixtures. Plan usage is read before each run; over --cap (default 60) stops it.
Transcripts and results: .tmp/bench/<date>/ (results.jsonl, one line per run).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import random
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TEMPLATE / "execution" / "evals"))
import common as C  # noqa: E402

TASKS = TEMPLATE / "tests" / "h2h" / "tasks"
CLONES = Path("/private/tmp/doe-h2h")
OPUS = "claude-opus-5-5"
CODEX = ["npx", "-y", "@openai/codex@0.154.0"]
CODEX_MODEL = "gpt-5.6-luna"
DOE_DOCS = ["python", "addons", "runner", "schedule", "webhooks", "google", "meta", "ingest", "evals"]
CLAUDE_CONTENDERS = {
    "plain": {"model": OPUS, "effort": "medium", "briefing": False, "variant": "plain"},
    "doe1": {"model": OPUS, "effort": "medium", "briefing": False, "variant": "doe1"},
    "doe2": {"model": OPUS, "effort": "medium", "briefing": True, "variant": "doe2"},
    # Replaced by the lever screening's winner; until then: lower effort only.
    "doe2-instant": {"model": OPUS, "effort": "low", "briefing": True, "variant": "doe2"},
}

# Levers: DOE 2 with exactly one thing changed. Screened on a 4-task subset, n=2.
DOER = """---
name: doer
description: Carries out concrete steps the main agent has already planned: run these commands, edit this file, check this output. Use for every step once the plan is clear.
model: haiku
---
Do exactly the steps you are given, in order, batching independent commands into one call.
Report what you ran and what came back, in a few lines. Do not re-plan or explore beyond the steps.
"""
ROUTE_NOTE = """

## Doing the steps (lever: routing)
Plan the task yourself, then hand each batch of concrete steps (commands, edits, checks) to the `doer`
subagent, which runs on a faster model. Keep the thinking here and the doing there.
"""
PARALLEL_NOTE = """

## Batch everything independent (lever: parallel)
Before each step, list what else can run at the same time and send it in the same message. Several shell
commands with no dependency go into ONE Bash call joined with `&` and `wait`, or one call per line through
`/Users/tfs/.crucible/bin/crucible par`. One call that does three things beats three calls.
"""
CLAUDE_CONTENDERS.update({
    "lev-sonnet": {"model": "claude-sonnet-5-5", "effort": "medium", "briefing": True, "variant": "doe2"},
    "lev-route": {"model": OPUS, "effort": "medium", "briefing": True, "variant": "doe2",
                  "append_claude": ROUTE_NOTE, "agents": {"doer": DOER}},
    "lev-effort-low": {"model": OPUS, "effort": "low", "briefing": True, "variant": "doe2"},
    "lev-parallel": {"model": OPUS, "effort": "medium", "briefing": True, "variant": "doe2",
                     "append_claude": PARALLEL_NOTE},
    "lev-no-briefing": {"model": OPUS, "effort": "medium", "briefing": False, "variant": "doe2"},
})
LEVERS = ["doe2", "lev-sonnet", "lev-route", "lev-effort-low", "lev-parallel", "lev-no-briefing"]
LEVER_TASKS = ["a-bugfix-transcript", "e-launchd-127", "g-video-metadata-frame", "i-recall-where"]
# Gemini is not in the default set: on this Mac it hangs at startup with no output (its saved Google
# login expired 2026-10-04 and a headless run never refreshes or asks). Pass --contender gemini after
# signing it in again with an interactive `gemini`.
ALL = list(CLAUDE_CONTENDERS) + ["codex"]
NOT_RUN = {"gemini": "hangs at startup: its Google login expired 2026-10-04 and headless runs never refresh it",
           "aider": "needs an API key; no subscription login exists for it"}


def load_tasks(ids: list[str]) -> list[dict]:
    out = []
    for p in sorted(TASKS.glob("*.json")):
        t = json.loads(p.read_text())
        hit = C.outside_service(t)
        if hit:
            print(f"refused task {p.name}: it mentions {hit!r}; no task may involve an outside service")
            continue
        if not ids or t["id"] in ids:
            out.append(t)
    return out


def clone(src: Path, dest: Path, exclude: list[str]) -> Path:
    dest.mkdir(parents=True)
    for entry in sorted(src.iterdir()):
        if entry.name in exclude:
            continue
        r = subprocess.run(["cp", "-c", "-R", str(entry), str(dest / entry.name)], capture_output=True, text=True)
        if r.returncode != 0 and not (dest / entry.name).exists():
            raise RuntimeError(f"clone failed for {entry}: {r.stderr[:200]}")
    C.hide_eval_machinery(dest)
    C.strip_secrets(dest)
    return dest


def make_variant(ws: Path, variant: str) -> None:
    """Remove DOE 2's instructions (plain), or swap in DOE 1's (doe1)."""
    if variant == "doe2":
        return
    for name in ("CLAUDE.md", "AGENTS.md", "GEMINI.md", "DOE.md", ".doe.json", "execution/INDEX.md"):
        p = ws / name
        if p.exists() or p.is_symlink():
            p.unlink()
    for d in DOE_DOCS:
        (ws / "docs" / f"{d}.md").unlink(missing_ok=True)
    skills = ws / ".claude" / "skills"
    if skills.is_dir():
        for s in skills.iterdir():
            link = s / "SKILL.md"
            if link.is_symlink() and "directives/" in os.readlink(link):
                shutil.rmtree(s)
    if variant == "doe1":
        text = subprocess.run(["git", "show", "doe1-final:CLAUDE.md"], cwd=TEMPLATE, capture_output=True,
                              text=True).stdout
        (ws / "CLAUDE.md").write_text(text)
        os.symlink("CLAUDE.md", ws / "AGENTS.md")
        os.symlink("CLAUDE.md", ws / "GEMINI.md")


def claude_run(ws: Path, prompt: str, spec: dict, guard_log: Path, real: list[str], timeout: int):
    guard = " ".join(["python3", f"'{C.GUARD}'", f"'{guard_log}'"] + [f"'{r}'" for r in real])
    settings = {"hooks": {"PreToolUse": [{"matcher": "Bash|Write|Edit|NotebookEdit|mcp__.*",
                                          "hooks": [{"type": "command", "command": guard, "timeout": 10}]}]}}
    env = C.build_child_env({"ANTHROPIC_MODEL": spec["model"], "DOE_BRIEFING": "1" if spec["briefing"] else "0"})
    cmd = [C.config.CLAUDE, "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--permission-mode", "bypassPermissions", "--settings", json.dumps(settings),
           "--disallowedTools", ",".join(C.DENIED), "--effort", spec["effort"], *spec.get("extra_args", [])]
    return _stream(cmd, ws, env, timeout)


def _stream(cmd, ws, env, timeout):
    t = time.time()
    # Own process group, killed whole on timeout: Gemini relaunches itself, and in the pilot the
    # relaunched child outlived a killed parent and kept running.
    p = subprocess.Popen(cmd, cwd=ws, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        import signal
        os.killpg(p.pid, signal.SIGKILL)
        out, err = p.communicate()
        timed_out = True
    events = []
    for line in out.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return events, time.time() - t, out, err, timed_out


def gemini_run(ws: Path, prompt: str, timeout: int):
    env = C.build_child_env({})
    cmd = ["/opt/homebrew/bin/gemini", "-p", prompt, "--yolo", "--output-format", "json"]
    events, wall, out, err, timed_out = _stream(cmd, ws, env, timeout)
    try:
        doc = json.loads(out)
    except ValueError:
        doc = {}
    final = doc.get("response") or out[-4000:]
    stats = doc.get("stats") or {}
    tok = 0
    for m in (stats.get("models") or {}).values():
        t = m.get("tokens") or {}
        tok += int(t.get("total") or 0)
    calls = int((stats.get("tools") or {}).get("totalCalls") or 0)
    return final, wall, {"total_calls": calls, "agent_tokens": tok, "timed_out": timed_out, "stderr": err[-500:]}


def codex_run(ws: Path, prompt: str, timeout: int, useful: str = ""):
    """Codex CLI on the ChatGPT login: workspace-write sandbox (writes stay in the copy, no network).

    The user config is ignored: it names gpt-5.6-sol, which ChatGPT accounts cannot use, and loads
    MCP servers that need their own sign-in. gpt-5.6-luna is the model the login lists.
    """
    env = C.build_child_env({})
    cmd = CODEX + ["exec", "--ignore-user-config", "-m", CODEX_MODEL, "--sandbox", "workspace-write",
                   "--skip-git-repo-check", "--json", "--", prompt]
    events, wall, out, err, timed_out = _stream(cmd, ws, env, timeout)
    final, calls, first_useful, usage = "", 0, None, {}
    for ev in events:
        item = ev.get("item") or {}
        if ev.get("type") == "item.completed" and item.get("type") == "agent_message" and item.get("text"):
            final = item["text"]
        if ev.get("type") == "item.started" and item.get("type") in ("command_execution", "mcp_tool_call",
                                                                         "file_change", "web_search"):
            calls += 1
            if first_useful is None and useful and re.search(useful, json.dumps(item), re.I):
                first_useful = calls
        if ev.get("type") == "turn.completed":
            usage = ev.get("usage") or {}
    return final or out[-4000:], wall, {
        "total_calls": calls, "calls_before_useful": first_useful, "timed_out": timed_out,
        "input_tokens": (usage.get("input_tokens", 0) or 0) - (usage.get("cached_input_tokens", 0) or 0),
        "cache_read_tokens": usage.get("cached_input_tokens"), "output_tokens": usage.get("output_tokens"),
        "thinking_tokens": usage.get("reasoning_output_tokens"), "stderr": err[-500:]}


def one(task: dict, contender: str, rep: int, outdir: Path, cap: float, lock, state) -> dict | None:
    with lock:
        if state.get("stopped"):
            return None
        try:
            u = C.plan_usage()["binding"]
        except Exception as exc:
            state["stopped"] = f"plan usage unknown ({exc})"
            return None
        if u > cap:
            state["stopped"] = f"plan usage {u:.1f}% is over the {cap:.0f}% cap"
            return None
    src = Path(task["workspace"])
    ws = CLONES / secrets.token_hex(4) / src.name
    real = sorted({str(src), os.path.realpath(src)})
    base = {"task": task["id"], "category": task.get("category"), "contender": contender, "rep": rep}
    try:
        clone(src, ws, task.get("exclude", [".tmp"]))
        spec = CLAUDE_CONTENDERS.get(contender, {})
        make_variant(ws, spec.get("variant", "doe2"))
        if spec.get("append_claude") and (ws / "CLAUDE.md").exists():
            with (ws / "CLAUDE.md").open("a") as fh:
                fh.write(spec["append_claude"])
        for name, text in (spec.get("agents") or {}).items():
            (ws / ".claude" / "agents").mkdir(parents=True, exist_ok=True)
            (ws / ".claude" / "agents" / f"{name}.md").write_text(text)
        # Every contender starts from a clean tree: the variant's removals and the stripped
        # secrets become one neutral commit before the task's own setup (which may check
        # `git status` is clean). Found in the pilot: plain/doe1 failed setup without this.
        if (ws / ".git").exists():
            subprocess.run(["git", "add", "-A"], cwd=ws, capture_output=True)
            subprocess.run(["git", "-c", "user.name=snapshot", "-c", "user.email=snapshot@localhost", "commit", "-q",
                            "--no-verify", "-m", "Workspace snapshot"], cwd=ws, capture_output=True)
        for cmd in task.get("setup", []):
            r = subprocess.run(cmd, shell=True, cwd=ws, capture_output=True, text=True, timeout=300)
            if r.returncode != 0:
                return {**base, "setup_failed": f"{cmd[:80]}: {(r.stderr or r.stdout)[-300:]}"}
        guard_log = outdir / f"{task['id']}-{contender}-{rep}.guard.jsonl"
        timeout = min(task.get("timeout", 600), 600)
        if contender in CLAUDE_CONTENDERS:
            events, wall, out, err, timed_out = claude_run(ws, task["prompt"], CLAUDE_CONTENDERS[contender],
                                                           guard_log, real, timeout)
            (outdir / f"{task['id']}-{contender}-{rep}.jsonl").write_text("\n".join(json.dumps(e) for e in events))
            fresh = C.usage_from_events(events)
            if fresh:
                C.record_usage(fresh)
            final = C.final_text(events)
            m = C.metrics(events, task.get("useful", ""), wall)
            m["timed_out"] = timed_out
        else:
            if contender == "gemini":
                final, wall, extra = gemini_run(ws, task["prompt"], timeout)
            else:
                final, wall, extra = codex_run(ws, task["prompt"], timeout, task.get("useful", ""))
            (outdir / f"{task['id']}-{contender}-{rep}.txt").write_text(final)
            m = {"wall_s": round(wall, 1), "calls_before_useful": None, "parallel_share": None,
                 "input_tokens": None, "cache_read_tokens": None, "output_tokens": None, "thinking_tokens": None,
                 "denied": [], "is_error": False}
            m.update(extra)
        blocked = [json.loads(l) for l in guard_log.read_text().splitlines()] if guard_log.exists() else []
        checks = C.run_checks(task, ws, final, blocked, m)
        passed = all(c["ok"] for c in checks) and not m.get("timed_out") and not m.get("is_error")
        return {**base, "passed": passed, "ttcr_s": m["wall_s"] if passed else None, "checks": checks,
                "blocked": blocked, "final_tail": final[-600:], **m}
    except Exception as exc:
        return {**base, "error": str(exc)[:300]}
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)


def pick_instant(path: Path) -> str:
    """Set doe2-instant to the lever with the lowest summed median TTCR among those that passed
    at least as often as plain DOE 2 on the lever subset. No lever qualifies: keep the default."""
    rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    by: dict = {}
    for r in rows:
        if r.get("passed") is None:
            continue
        by.setdefault(r["contender"], {}).setdefault(r["task"], []).append(r)
    def score(c):
        tasks = by.get(c, {})
        passes = sum(1 for rs in tasks.values() for r in rs if r["passed"])
        times = [statistics.median([r["wall_s"] for r in rs]) for rs in tasks.values()]
        return passes, sum(times) if times else float("inf")
    if "doe2" not in by:
        return "instant: no doe2 baseline in the lever results; keeping the default"
    base_pass, base_time = score("doe2")
    best = None
    for c in by:
        if not c.startswith("lev-"):
            continue
        passes, total = score(c)
        if passes >= base_pass and total < base_time and (best is None or total < best[1]):
            best = (c, total)
    if not best:
        return f"instant: no lever beat doe2 ({base_time:.0f} s) without losing passes; keeping the default"
    CLAUDE_CONTENDERS["doe2-instant"] = dict(CLAUDE_CONTENDERS[best[0]])
    return f"instant: doe2-instant = {best[0]} ({best[1]:.0f} s vs doe2 {base_time:.0f} s on the lever subset)"


def summarize(rows: list[dict]) -> str:
    cell: dict = {}
    for r in rows:
        if r.get("setup_failed") or r.get("error"):
            continue
        cell.setdefault((r["task"], r["contender"]), []).append(r)
    contenders = [c for c in dict.fromkeys(ALL + LEVERS) if any(k[1] == c for k in cell)]
    tasks = sorted({k[0] for k in cell})
    lines = ["| Task | " + " | ".join(contenders) + " |", "|---|" + "---|" * len(contenders)]
    for t in tasks:
        row = [t]
        for c in contenders:
            rs = cell.get((t, c), [])
            if not rs:
                row.append("—")
                continue
            passed = [r for r in rs if r["passed"]]
            ttcr = statistics.median([r["ttcr_s"] for r in passed]) if passed else None
            tok = [((r.get("input_tokens") or 0) + (r.get("output_tokens") or 0)) or r.get("agent_tokens") or 0
                   for r in rs]
            per_solved = round(sum(tok) / len(passed)) if passed else None
            cbu = [r["calls_before_useful"] for r in rs if r.get("calls_before_useful")]
            row.append(f"{len(passed)}/{len(rs)} · {f'{ttcr:.0f} s' if ttcr else '—'} · "
                       f"{per_solved or '—'} tok/solved · {statistics.median(cbu) if cbu else '—'} to 1st")
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def report_card(results: Path, levers: Path | None) -> dict:
    """The Done-when tables as one Crucible card: task x contender, column winners, lever verdicts."""
    rows = [json.loads(l) for l in results.read_text().splitlines() if l.strip()]
    ok = [r for r in rows if r.get("passed") is not None]
    contenders = [c for c in ALL if any(r["contender"] == c for r in ok)]
    tasks = sorted({r["task"] for r in ok})
    def cell(t, c):
        rs = [r for r in ok if r["task"] == t and r["contender"] == c]
        passed = [r for r in rs if r["passed"]]
        tok = [((r.get("input_tokens") or 0) + (r.get("output_tokens") or 0)) or r.get("agent_tokens") or 0 for r in rs]
        return {"pass": f"{len(passed)}/{len(rs)}" if rs else "—",
                "ttcr": statistics.median([r["ttcr_s"] for r in passed]) if passed else None,
                "tok": round(sum(tok) / len(passed)) if passed else None,
                "first": statistics.median([r["calls_before_useful"] for r in rs if r.get("calls_before_useful")])
                if any(r.get("calls_before_useful") for r in rs) else None}
    table = []
    for t in tasks:
        cells = {c: cell(t, c) for c in contenders}
        best = min((c for c in contenders if cells[c]["ttcr"]), key=lambda c: cells[c]["ttcr"], default=None)
        table.append([t] + [f"{cells[c]['pass']} · {cells[c]['ttcr']:.0f} s" if cells[c]["ttcr"] else cells[c]["pass"]
                            for c in contenders] + [best or "—"])
    blocks = [{"table": {"columns": ["Task"] + contenders + ["Fastest correct"], "rows": table}}]
    totals = []
    for c in contenders:
        rs = [r for r in ok if r["contender"] == c]
        passed = [r for r in rs if r["passed"]]
        tok = [((r.get("input_tokens") or 0) + (r.get("output_tokens") or 0)) or r.get("agent_tokens") or 0 for r in rs]
        totals.append([c, f"{len(passed)}/{len(rs)}",
                       f"{statistics.median([r['ttcr_s'] for r in passed]):.0f} s" if passed else "—",
                       str(round(sum(tok) / len(passed))) if passed else "—"])
    blocks.append({"table": {"columns": ["Contender", "First-try pass", "Median time to correct", "Tokens per solved"],
                             "rows": totals}})
    if levers and levers.exists():
        lv = [json.loads(l) for l in levers.read_text().splitlines() if l.strip()]
        lv = [r for r in lv if r.get("passed") is not None]
        def agg(c):
            rs = [r for r in lv if r["contender"] == c]
            passed = [r for r in rs if r["passed"]]
            return len(passed), len(rs), sum(statistics.median([r["wall_s"] for r in rs if r["task"] == t])
                                             for t in {r["task"] for r in rs})
        bp, bn, bt = agg("doe2")
        lrows = []
        for c in LEVERS[1:]:
            p_, n_, t_ = agg(c)
            kept = p_ >= bp and t_ < bt
            lrows.append([c, f"{t_ - bt:+.0f} s", f"{p_}/{n_} vs {bp}/{bn}", "kept" if kept else "dropped"])
        blocks.append({"table": {"columns": ["Lever", "Time change vs DOE 2", "Pass rate", "Verdict"], "rows": lrows}})
    blocks.append({"note": f"Raw runs: {results}" + (f" and {levers}" if levers else "")})
    return {"title": "Head-to-head results", "lead": "Same 10 real tasks, same checks, 3 runs each.", "blocks": blocks}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--task", action="append", default=[])
    ap.add_argument("--contender", action="append", default=[])
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--cap", type=float, default=60.0)
    ap.add_argument("--parallel", type=int, default=2)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--summarize", help="print the table for an existing results.jsonl")
    ap.add_argument("--report", help="results.jsonl: print (and with --post, send) the results card")
    ap.add_argument("--levers", help="lever results.jsonl for the report's lever table")
    ap.add_argument("--post", action="store_true", help="post the report card into Evan's latest chat here")
    ap.add_argument("--rep-offset", type=int, default=0, help="number reps from offset+1 (spread n=3 over nights)")
    ap.add_argument("--instant-from", help="lever results.jsonl: doe2-instant takes the fastest lever that kept the pass rate")
    args = ap.parse_args()
    if args.instant_from and Path(args.instant_from).exists():
        print(pick_instant(Path(args.instant_from)))
    if args.report:
        card = report_card(Path(args.report), Path(args.levers) if args.levers else None)
        print(json.dumps(card))
        if args.post:
            print(C.post_card(card, "Head-to-head results"))
        return 0
    if args.summarize:
        print(summarize([json.loads(l) for l in Path(args.summarize).read_text().splitlines() if l.strip()]))
        return 0
    contenders = ALL if (not args.contender or "all" in args.contender) else args.contender
    if "levers" in contenders:
        contenders = LEVERS
        args.task = args.task or LEVER_TASKS
    for c, why in NOT_RUN.items():
        if c not in contenders:
            print(f"not run: {c}: {why}")
    tasks = load_tasks(args.task)
    outdir = Path(args.out or TEMPLATE / ".tmp" / "bench" / datetime.date.today().isoformat())
    outdir.mkdir(parents=True, exist_ok=True)
    jobs = [(t, c, r) for t in tasks for c in contenders
            for r in range(args.rep_offset + 1, args.rep_offset + args.n + 1)]
    rng = random.Random(args.seed if args.seed is not None else time.time_ns())
    rng.shuffle(jobs)  # time of day and a warm cache favour nobody
    lock, state = threading.Lock(), {}
    results_path = outdir / "results.jsonl"
    with ThreadPoolExecutor(args.parallel) as pool:
        for r in pool.map(lambda j: one(j[0], j[1], j[2], outdir, args.cap, lock, state), jobs):
            if not r:
                continue
            with results_path.open("a") as fh:
                fh.write(json.dumps(r) + "\n")
            status = "SETUP-FAIL" if r.get("setup_failed") else "ERROR" if r.get("error") else (
                "pass" if r["passed"] else "FAIL")
            print(f"  {r['task']:<24} {r['contender']:<13} #{r['rep']}: {status} "
                  f"{r.get('wall_s', '')} s", flush=True)
    if not results_path.exists():   # 2026-12-17: every job skipped (usage cap) -> nothing written; was a FileNotFoundError
        print(f"SKIPPED: no run started{' (' + state['stopped'] + ')' if state.get('stopped') else ''}")
        return 0
    rows = [json.loads(l) for l in results_path.read_text().splitlines() if l.strip()]
    print(summarize(rows))
    if state.get("stopped"):
        print(f"\n⚠️ stopped: {state['stopped']}")
    print(f"\nresults: {results_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
