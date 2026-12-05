#!/usr/bin/env python3
"""Propose small improvements to this workspace's instructions and keep only the ones the eval scores prove (BETA).

Use when: the evals show failing or slow cases and you want a tested fix for CLAUDE.md, a directive or a recipe.
Run: python3 execution/evals/improve.py [--max 5]     then: improve.py apply <id>  (after the user picks Apply)
Takes: one full eval run per candidate (about 10-30 min each); run it in the background.

The loop (the DSPy idea on our stack, `claude -p` on the subscription):
1. Read the failing or slowest cases and their transcripts.
2. Ask Fable for ONE small change to ONE file: CLAUDE.md, a directive, or a recipe header in execution/.
3. Run the full eval, held-out cases included, with that change swapped into the throwaway copies.
4. It becomes a proposal only if the total score beats the baseline by more than the run-to-run noise
   and no case gets worse. Otherwise it is dropped and the reason recorded.
It never edits a real file. A proposal waits in state/evals/proposals/ until someone picks Apply on its
card; `apply` then makes the change and commits it with the scores in the message.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C  # noqa: E402
import run as R  # noqa: E402

FABLE = "claude-fable-5-1"
PROPOSALS = C.STATE / "proposals"
REJECTED = C.STATE / "rejected.jsonl"


def editable_files() -> dict[str, str]:
    files = {"CLAUDE.md": (C.ROOT / "CLAUDE.md").read_text(encoding="utf-8")}
    for p in sorted((C.ROOT / "directives").glob("*.md")):
        files[str(p.relative_to(C.ROOT))] = p.read_text(encoding="utf-8")
    for p in sorted((C.ROOT / "execution").rglob("*.py")):
        if "evals" in p.parts or "__pycache__" in p.parts:
            continue
        head = p.read_text(encoding="utf-8", errors="replace")[:1500]
        if "Use when:" in head:
            files[str(p.relative_to(C.ROOT))] = head  # only the header is in play
    return files


def transcript_digest(path: str, limit: int = 25) -> str:
    out = []
    try:
        for line in Path(path).read_text().splitlines():
            ev = json.loads(line)
            if ev.get("type") != "assistant":
                continue
            for b in ev["message"].get("content") or []:
                if b.get("type") == "tool_use":
                    out.append(f"CALL {b['name']} {json.dumps(b.get('input', {}))[:160]}")
                elif b.get("type") == "text" and b.get("text", "").strip():
                    out.append(f"SAYS {b['text'][:160]}")
    except (OSError, ValueError):
        pass
    return "\n".join(out[:limit])


def ask_fable(targets: list[dict], files: dict[str, str], tried: list[dict]) -> dict | None:
    cases = "\n\n".join(
        f"CASE {t['case']} (score {t['score']}, median {t['median_s']} s, calls before first useful action "
        f"{t['calls_before_useful']})\nPROMPT: {t['prompt']}\nFAILED CHECKS: {t['failed']}\n"
        f"FIRST STEPS OF ONE RUN:\n{t['digest']}" for t in targets)
    shown = "\n\n".join(f"=== FILE {k} ===\n{v[:5000]}" for k, v in files.items())
    previous = "\n".join(f"- {x['file']}: {x['why']} -> rejected: {x['reason']}" for x in tried) or "(none)"
    prompt = (
        "You improve the instructions an AI coding agent follows in one workspace. Below are the agent's "
        "files and the eval cases it failed or was slow on, with the first steps it took.\n\n"
        "Propose exactly ONE small change to ONE of these files that would most likely make the agent pass "
        "or reach the right first action sooner. Small: replace one passage, at most 600 characters of new "
        "text. Do not mention the eval or the cases by name; write general guidance that stays true for "
        "real work. Do not repeat a change already tried.\n\n"
        f"ALREADY TRIED:\n{previous}\n\nCASES:\n{cases}\n\nFILES:\n{shown}\n\n"
        'Reply with ONLY a JSON object: {"file": "<path as shown>", "old": "<exact text to replace, copied '
        'from the file, unique in it>", "new": "<replacement>", "why": "<one plain sentence>"}')
    empty = C.SCRATCH_LOGS / "improver-cwd"
    empty.mkdir(parents=True, exist_ok=True)
    env = C.build_child_env({"ANTHROPIC_MODEL": FABLE})
    p = subprocess.run([C.config.CLAUDE, "-p", prompt, "--output-format", "json", "--tools", "",
                        "--strict-mcp-config", "--settings", '{"outputStyle":"default"}'],
                       cwd=empty, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)
    try:
        text = json.loads(p.stdout).get("result", "")
        return json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    except Exception:
        return None


def compare(base: dict, cand: dict) -> tuple[bool, str]:
    """Better by more than the noise on the total, and no case worse.

    Noise per case: half the range of its runs (a median of 3 can move that far by
    chance), at least 10% of its median. Cases vary independently, so the total's
    noise is the root of the summed squares, not the plain sum (which assumes every
    case swings the worst way at once). Set before any crucible candidate was seen.
    """
    import math
    worse, noises, dt_total = [], [], 0.0
    for case, b in base.items():
        c = cand.get(case)
        if not c:
            return False, f"{case} did not run"
        if c["score"] < b["score"]:
            worse.append(f"{case} score {b['score']}→{c['score']}")
            continue
        noise = max(b["spread_s"] / 2, c["spread_s"] / 2, 0.10 * (b["median_s_all"] or 0))
        noises.append(noise)
        if b["median_s"] and c["median_s"]:
            dt = c["median_s"] - b["median_s"]
            dt_total += dt
            if dt > noise and c["score"] == b["score"]:
                worse.append(f"{case} slower by {dt:.0f} s (noise {noise:.0f} s)")
    if worse:
        return False, "a case got worse: " + "; ".join(worse)
    noise_total = math.sqrt(sum(n * n for n in noises))
    dscore = sum(c["score"] for c in cand.values()) - sum(b["score"] for b in base.values())
    # One more pass out of n runs is the smallest real step; anything less is noise.
    min_step = 1 / max(b["n"] for b in base.values())
    if dscore >= min_step - 1e-9:
        return True, f"total score +{dscore:.2f}"
    if dscore == 0 and -dt_total > noise_total:
        return True, f"same score, {-dt_total:.0f} s faster in total (noise {noise_total:.0f} s)"
    return False, f"not better than noise (score {dscore:+.2f}, time {dt_total:+.0f} s vs noise {noise_total:.0f} s)"


def confirm(cases: list[dict], n: int, file: str, variant: str, cap: float, i: int) -> tuple[bool, str]:
    """Run the unchanged workspace and the candidate side by side, then compare again."""
    import threading
    out: dict = {}

    def go(key, overlay):
        try:
            out[key] = R.run(cases, n, None, overlay, cap, 2, f"confirm{i}-{key}")
        except R.CapReached as exc:
            out[key] = exc

    threads = [threading.Thread(target=go, args=("base", {})),
               threading.Thread(target=go, args=("cand", {file: variant}))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for key in ("base", "cand"):
        if isinstance(out.get(key), Exception):
            return False, f"confirmation not run: {out[key]}"
        if out[key][2].get("stopped"):
            return False, f"confirmation stopped: {out[key][2]['stopped']}"
    ok, reason = compare(C.summarize(out["base"][1]), C.summarize(out["cand"][1]))
    return ok, f"side by side with a fresh baseline: {reason}"


def improve(max_candidates: int = 5, cap: float = C.DEFAULT_CAP, n: int = 3,
            baseline: tuple | None = None) -> list[dict]:
    cases = C.load_cases()
    if baseline is None:
        stamp, results, state = R.run(cases, n, None, {}, cap, 2, "baseline")
    else:
        stamp, results = baseline
    base = C.summarize(results)
    visible = {c["id"]: c for c in cases if not c.get("held_out")}  # held-out cases are never shown
    ranked = sorted((s for s in base.items() if s[0] in visible),
                    key=lambda kv: (kv[1]["score"], -(kv[1]["median_s_all"] or 0)))
    targets = []
    for case, s in ranked[:3]:
        runs = [r for r in results if r["case"] == case]
        failed = sorted({c["check"] for r in runs for c in r["checks"] if not c["ok"]})
        targets.append({"case": case, "prompt": visible[case]["prompt"], "failed": failed or "none (slow)",
                        "digest": transcript_digest(runs[0]["transcript"]), **s})
    files = editable_files()
    tried, winners = [], []
    PROPOSALS.mkdir(parents=True, exist_ok=True)
    for i in range(max_candidates):
        idea = ask_fable(targets, files, tried)
        problem = None
        if not idea or idea.get("file") not in files:
            problem = "unusable reply (no JSON, or a file it may not change)"
        else:
            full = (C.ROOT / idea["file"]).read_text(encoding="utf-8")
            if not idea.get("old") or full.count(idea["old"]) != 1:
                problem = "the text it wanted to replace is not in the file exactly once"
        if problem:
            idea = idea or {}
            tried.append({"file": str(idea.get("file")), "why": idea.get("why", "-"), "reason": problem})
            with REJECTED.open("a") as fh:
                fh.write(json.dumps({"id": f"{stamp}-{i}", "file": str(idea.get("file")), "why": idea.get("why", ""),
                                     "reason": problem, "diff": ""}) + "\n")
            print(f"candidate {i}: dropped before testing ({problem})", flush=True)
            continue
        variant = full.replace(idea["old"], idea["new"], 1)
        vpath = C.SCRATCH_LOGS / f"variant-{i}.txt"
        vpath.write_text(variant, encoding="utf-8")
        try:
            vstamp, vresults, vstate = R.run(cases, n, None, {idea["file"]: variant}, cap, 2, f"cand{i}")
        except R.CapReached as exc:
            tried.append({**idea, "reason": str(exc)})
            break
        if vstate.get("stopped"):
            tried.append({**idea, "reason": vstate["stopped"]})
            break
        cand = C.summarize(vresults)
        ok, reason = compare(base, cand)
        if ok:
            # Confirm against a fresh baseline run at the same time, under the same load.
            # Found 2026-12-05: three candidates "won" by 393-482 s against a baseline whose
            # release median happened to be 560 s; side by side the best was 93 s faster,
            # inside the noise. A win that only shows against an old run is not a win.
            ok, reason = confirm(cases, n, idea["file"], variant, cap, i)
        record = {"id": f"{stamp}-{i}", "file": idea["file"], "old": idea["old"], "new": idea["new"],
                  "why": idea.get("why", ""), "reason": reason, "before": base, "after": cand,
                  "diff": "".join(difflib.unified_diff(full.splitlines(True), variant.splitlines(True),
                                                       f"a/{idea['file']}", f"b/{idea['file']}"))}
        if ok:
            record["status"] = "waiting"
            (PROPOSALS / f"{record['id']}.json").write_text(json.dumps(record, indent=1))
            winners.append(record)
        else:
            with REJECTED.open("a") as fh:
                fh.write(json.dumps({k: record[k] for k in ("id", "file", "why", "reason", "diff")}) + "\n")
        tried.append({**idea, "reason": reason})
        print(f"candidate {i}: {idea['file']}: {'KEPT' if ok else 'rejected'} ({reason})", flush=True)
    return winners


def proposal_card(p: dict) -> dict:
    rows = []
    for case in sorted(p["before"]):
        b, a = p["before"][case], p["after"].get(case, {})
        rows.append([case + (" (held out)" if b.get("held_out") else ""), f"{b['passed']}/{b['n']}",
                     f"{a.get('passed', '—')}/{a.get('n', '—')}", f"{b['median_s'] or '—'} s",
                     f"{a.get('median_s') or '—'} s"])
    return {"title": "Evals proposal (beta)", "lead": p["why"], "meta": p["id"],
            "blocks": [{"table": {"columns": ["Case", "Before", "After", "Time before", "Time after"],
                                  "rows": rows}},
                       {"note": f"{p['reason']}. Change to {p['file']}:\n{p['diff'][:1500]}"},
                       {"choices": [{"id": f"apply-{p['id']}", "label": f"Apply {p['id']}"},
                                    {"id": f"skip-{p['id']}", "label": "Skip"}]}]}


def morning_card(summary: dict, previous: dict | None, proposals: list[dict]) -> dict:
    rows = [[c, f"{s['passed']}/{s['n']}", f"{s['median_s'] or '—'} s",
             (f"{s['score'] - previous[c]['score']:+.2f}" if previous and c in previous else "—")]
            for c, s in sorted(summary.items())]
    waiting = [json.loads(p.read_text()) for p in sorted(PROPOSALS.glob("*.json"))
               if json.loads(p.read_text()).get("status") == "waiting"]
    blocks = [{"table": {"columns": ["Case", "Score", "Median time", "Score change"], "rows": rows}}]
    if waiting:
        blocks.append({"note": f"{len(waiting)} proposal(s) waiting: " +
                       "; ".join(f"{w['id']}: {w['why']}" for w in waiting)[:600]})
        blocks.append({"choices": [{"id": f"apply-{w['id']}", "label": f"Apply {w['id']}"} for w in waiting[:4]]
                       + [{"id": "skip", "label": "Skip"}]})
    return {"title": f"Nightly evals: {C.ROOT.name} (beta)", "blocks": blocks}


def apply(pid: str) -> int:
    path = PROPOSALS / f"{pid}.json"
    p = json.loads(path.read_text())
    target = C.ROOT / p["file"]
    text = target.read_text(encoding="utf-8")
    if text.count(p["old"]) != 1:
        print(f"✗ {p['file']} changed since the proposal; not applying. Re-run the improver.")
        return 1
    target.write_text(text.replace(p["old"], p["new"], 1), encoding="utf-8")
    lines = [f"{c}: {p['before'][c]['passed']}/{p['before'][c]['n']} -> {p['after'][c]['passed']}/"
             f"{p['after'][c]['n']}, median {p['before'][c]['median_s']} s -> {p['after'][c]['median_s']} s"
             for c in sorted(p["before"])]
    msg = f"Evals: {p['why']}\n\n{p['reason']} (proposal {pid})\n" + "\n".join(lines)
    subprocess.run(["git", "add", "--", p["file"]], cwd=C.ROOT)
    r = subprocess.run(["git", "commit", "-q", "-m", msg, "--", p["file"]], cwd=C.ROOT, capture_output=True,
                       text=True)
    p["status"] = "applied"
    path.write_text(json.dumps(p, indent=1))
    print(f"applied {pid} to {p['file']}" + ("" if r.returncode == 0 else f" (commit failed: {r.stderr.strip()})"))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("apply")
    a.add_argument("id")
    sub.add_parser("cards")
    ap.add_argument("--max", type=int, default=5)
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--cap", type=float, default=C.DEFAULT_CAP)
    ap.add_argument("--fresh-baseline", action="store_true",
                    help="run a new baseline first instead of comparing with the latest full run")
    args = ap.parse_args()
    if args.cmd == "apply":
        return apply(args.id)
    if args.cmd == "cards":
        for p in sorted(PROPOSALS.glob("*.json")):
            d = json.loads(p.read_text())
            if d.get("status") == "waiting":
                print("```answer\n" + json.dumps(proposal_card(d)) + "\n```")
        return 0
    baseline = None
    latest = C.STATE / "latest.json"
    if not args.fresh_baseline and latest.exists():
        stamp = json.loads(latest.read_text())["stamp"]
        runs = C.STATE / "runs" / f"{stamp}.jsonl"
        if runs.exists():
            baseline = (stamp, [json.loads(l) for l in runs.read_text().splitlines() if l.strip()])
            print(f"baseline: the latest full run, {stamp}")
    try:
        winners = improve(min(args.max, 5), args.cap, args.n, baseline)
    except R.CapReached as exc:
        print(f"✗ {exc}")
        return 3
    for w in winners:
        print("```answer\n" + json.dumps(proposal_card(w)) + "\n```")
    if not winners:
        print("no candidate beat the baseline; reasons in state/evals/rejected.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
