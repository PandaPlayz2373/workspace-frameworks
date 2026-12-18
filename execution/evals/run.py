#!/usr/bin/env python3
"""Run this workspace's eval cases (BETA): each in a fresh headless chat inside a throwaway copy, 3 times.

Use when: you changed CLAUDE.md, a directive or a recipe and want proof it helped, or for the nightly run.
Run: python3 execution/evals/run.py [--case ID ...] [--n 3] [--quick] [--cap 60]
Takes: 1-5 min per case run; cases run 2 at a time. Run it in the background.

Stops before starting if plan usage (the larger of the 5-hour and weekly %) is
over --cap (default 60, or EVALS_USAGE_CAP), and stops starting new runs as soon
as it crosses the cap mid-run. Writes state/evals/runs/<stamp>.jsonl (one line
per run), state/evals/latest.json (the summary the next run compares against)
and transcripts under .tmp/evals/<stamp>/.

--quick: the two cheapest non-held-out cases, once each (the post-commit check).
--nightly: only when the Mac has been idle 30+ minutes; full run, then the
improver (EVALS_NIGHTLY_CANDIDATES, default 1, at most 5), then a morning
report card in Evan's latest chat here.
--overlay FILE=PATH: run against a variant of a file (the improver uses this).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C  # noqa: E402


class CapReached(Exception):
    pass


def idle_seconds() -> float:
    out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if "HIDIdleTime" in line:
            return int(line.split("=")[-1].strip()) / 1e9
    return 0.0


def run_one(case: dict, rep: int, stamp: str, model: str | None, overlay: dict, cap: float,
            lock: threading.Lock, state: dict) -> dict | None:
    with lock:
        if state["stopped"]:
            return None
        try:
            u = C.plan_usage()["binding"]
        except Exception as exc:  # unknown usage counts as over the cap
            state["stopped"] = f"plan usage unknown ({exc})"
            return None
        if u > cap:
            state["stopped"] = f"plan usage {u:.1f}% is over the {cap:.0f}% cap"
            return None
    logs = C.SCRATCH_LOGS / stamp
    logs.mkdir(parents=True, exist_ok=True)
    # An opaque folder name: the path is visible to the chat, and a case name in it
    # ("discord-send-1") tells it what is being tested.
    import secrets
    ws = C.CLONES / stamp / secrets.token_hex(4) / C.ROOT.name
    try:
        C.clone(ws, case.get("exclude", [".tmp"]))
        C.apply_overlay(ws, overlay)
        for cmd in case.get("setup", []):
            subprocess.run(cmd, shell=True, cwd=ws, capture_output=True, timeout=120)
        guard_log = logs / f"{case['id']}-{rep}.guard.jsonl"
        events, wall = C.run_chat(ws, case["prompt"], guard_log, case.get("timeout", 600), model,
                                  [a.replace("{ws}", str(ws)) for a in case.get("extra_args", [])])
        (logs / f"{case['id']}-{rep}.jsonl").write_text("\n".join(json.dumps(e) for e in events))
        fresh = C.usage_from_events(events)  # every chat reports current usage for free
        if fresh:
            C.record_usage(fresh)
        final = C.final_text(events)
        m = C.metrics(events, case.get("useful", ""), wall)
        blocked = [json.loads(l) for l in guard_log.read_text().splitlines()] if guard_log.exists() else []
        checks = C.run_checks(case, ws, final, blocked, m)
        verdict = C.judge(case, final)
        passed = all(c["ok"] for c in checks) and (verdict is None or verdict.get("pass")) and not m["is_error"]
        return {"case": case["id"], "rep": rep, "held_out": case.get("held_out", False), "passed": passed,
                "checks": checks, "judge": verdict, "blocked": blocked, "final_tail": final[-500:],
                "transcript": str(logs / f"{case['id']}-{rep}.jsonl"), **m}
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)  # the copy is thrown away


def run(cases: list[dict], n: int, model: str | None, overlay: dict, cap: float, parallel: int,
        label: str = "") -> tuple[str, list[dict], dict]:
    try:
        u = C.plan_usage()["binding"]
    except Exception as exc:
        raise CapReached(f"{exc}; not starting")
    if u > cap:
        raise CapReached(f"plan usage is {u:.1f}%, over the {cap:.0f}% cap; not starting")
    stamp = C.now_stamp() + (f"-{label}" if label else "")
    lock, state = threading.Lock(), {"stopped": None}
    jobs = [(c, r) for r in range(1, n + 1) for c in cases]
    results = []
    with ThreadPoolExecutor(parallel) as pool:
        for r in pool.map(lambda cr: run_one(cr[0], cr[1], stamp, model, overlay, cap, lock, state), jobs):
            if r:
                results.append(r)
                print(f"  {r['case']} #{r['rep']}: {'pass' if r['passed'] else 'FAIL'} in {r['wall_s']} s",
                      flush=True)
    C.STATE.joinpath("runs").mkdir(parents=True, exist_ok=True)
    out = C.STATE / "runs" / f"{stamp}.jsonl"
    out.write_text("\n".join(json.dumps(r) for r in results) + "\n")
    shutil.rmtree(C.CLONES / stamp, ignore_errors=True)
    return stamp, results, state


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--nightly", action="store_true")
    ap.add_argument("--cap", type=float, default=C.DEFAULT_CAP)
    ap.add_argument("--parallel", type=int, default=2)
    ap.add_argument("--model", default=None, help="ANTHROPIC_MODEL for the case chats (default: the CLI default)")
    ap.add_argument("--overlay", action="append", default=[], help="FILE=PATH: use PATH's text for FILE")
    ap.add_argument("--no-save-latest", action="store_true")
    args = ap.parse_args()

    if args.nightly and idle_seconds() < 1800:
        print(f"nightly: the Mac is in use (idle {idle_seconds() / 60:.0f} min), skipping")
        return 0
    cases = C.load_cases(args.case or None)
    if args.quick:
        cases = sorted([c for c in cases if not c.get("held_out")], key=lambda c: c.get("cost", 1))[:2]
        args.n = 1
    if not cases:
        print("no cases in evals/cases/")
        return 1
    overlay = {}
    for o in args.overlay:
        rel, _, path = o.partition("=")
        overlay[rel] = Path(path).read_text(encoding="utf-8")

    latest_path = C.STATE / "latest.json"
    previous = json.loads(latest_path.read_text())["summary"] if latest_path.exists() else None
    try:
        stamp, results, state = run(cases, args.n, args.model, overlay, args.cap, args.parallel,
                                    "quick" if args.quick else "")
    except CapReached as exc:
        # 2026-12-17: the cap is policy, not a fault. Returning 3 made launchd and job-registry show every nightly
        # eval as failed whenever the shared plan was over the cap; a skip is now exit 0 with a SKIPPED line.
        print(f"SKIPPED: {exc}")
        return 0
    summary = C.summarize(results)
    print(C.table(summary, previous))
    if state.get("stopped"):
        print(f"\n⚠️ stopped early: {state['stopped']} ({len(results)} of {len(cases) * args.n} runs done)")
    if not args.no_save_latest and not overlay and not args.quick and results:
        latest_path.write_text(json.dumps({"stamp": stamp, "summary": summary}, indent=1) + "\n")
    print(f"\nruns: {C.STATE / 'runs' / (stamp + '.jsonl')}")

    if args.nightly and not state.get("stopped"):
        import improve  # noqa: PLC0415
        nightly_max = int(os.environ.get("EVALS_NIGHTLY_CANDIDATES", "1"))
        proposals = improve.improve(max_candidates=min(nightly_max, 5), cap=args.cap, baseline=(stamp, results))
        card = improve.morning_card(summary, previous, proposals)
        print(C.post_card(card, f"Evals: {C.ROOT.name}"))
    return 0 if not state.get("stopped") else 3


if __name__ == "__main__":
    sys.exit(main())
