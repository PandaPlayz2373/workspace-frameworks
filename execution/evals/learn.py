#!/usr/bin/env python3
"""Turn a real chat that went wrong into an eval case, so the same mistake gets caught next time (BETA).

Use when: the user picked "Save this as a test" after a chat where they corrected Claude or a step took 3+ tries.
Run: python3 execution/evals/learn.py save --transcript <jsonl> --id <slug> --check '<json>' [--check ...]
Takes: instant

`detect` reports whether a transcript had a correction ("no", "that's wrong", "I said") or a step that took
3+ tries; the Stop hook uses the same rules to decide when to offer the card. `save` writes
evals/cases/<id>.json from the task's first prompt, with secrets scrubbed (lib/topics.redact, the same
shape-based redaction the ingest tools use), and the deterministic checks the chat proposes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import topics  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent.parent
CASES = ROOT / "evals" / "cases"
CORRECTION = re.compile(r"^\s*(no\b|nope\b|that'?s (wrong|not (it|right|what))|wrong\b|i said\b|not what i)", re.I)


def human_messages(events: list[dict]) -> list[str]:
    out = []
    for ev in events:
        if ev.get("type") != "user" or ev.get("isMeta"):
            continue
        content = (ev.get("message") or {}).get("content")
        if isinstance(content, str):
            out.append(content)
        elif isinstance(content, list) and not any(isinstance(b, dict) and b.get("type") == "tool_result"
                                                   for b in content):
            out.append(" ".join(b.get("text", "") for b in content if isinstance(b, dict)))
    return [m for m in out if m.strip()]


def retries(events: list[dict], threshold: int = 3) -> list[str]:
    """Tool calls repeated with the same start, the sign of a step that took 3+ tries."""
    counts: dict[str, int] = {}
    for ev in events:
        if ev.get("type") != "assistant":
            continue
        for b in (ev.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                inp = b.get("input") or {}
                key = f"{b.get('name')}:{str(inp.get('command') or inp.get('file_path') or '')[:50]}"
                counts[key] = counts.get(key, 0) + 1
    return [k for k, v in counts.items() if v >= threshold and not k.endswith(":")]


def detect(events: list[dict]) -> dict:
    msgs = human_messages(events)
    corrections = [m[:120] for m in msgs[1:] if CORRECTION.search(m)]
    return {"corrections": corrections, "retries": retries(events),
            "offer": bool(corrections or retries(events)), "prompt": msgs[0] if msgs else ""}


def load(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("detect")
    d.add_argument("--transcript", required=True)
    s = sub.add_parser("save")
    s.add_argument("--transcript", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--prompt", help="override the task prompt (default: the chat's first message)")
    s.add_argument("--check", action="append", default=[], help='JSON, e.g. {"type":"output_regex","pattern":"..."}')
    s.add_argument("--useful", default="", help="regex for the first useful tool call")
    s.add_argument("--held-out", action="store_true")
    args = ap.parse_args()
    events = load(Path(args.transcript))
    info = detect(events)
    if args.cmd == "detect":
        print(json.dumps(info, indent=1))
        return 0
    if not args.check:
        print("✗ a saved test needs at least one deterministic --check", file=sys.stderr)
        return 2
    slug = re.sub(r"[^a-z0-9-]+", "-", args.id.lower()).strip("-")
    prompt, redactions = topics.redact(args.prompt or info["prompt"])
    case = {"id": slug, "prompt": prompt, "checks": [json.loads(c) for c in args.check],
            "useful": args.useful, "held_out": args.held_out,
            "source": {"learned_from": Path(args.transcript).name, "corrections": info["corrections"],
                       "retries": info["retries"], "redactions": redactions}}
    CASES.mkdir(parents=True, exist_ok=True)
    out = CASES / f"{slug}.json"
    if out.exists():
        print(f"✗ {out} exists; pick another --id", file=sys.stderr)
        return 1
    out.write_text(json.dumps(case, indent=1) + "\n", encoding="utf-8")
    print(f"saved {out} ({redactions} secret(s) scrubbed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
