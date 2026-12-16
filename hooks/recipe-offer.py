#!/usr/bin/env python3
"""Stop hook: after a long task with no recipe, have the chat offer to save one.

Source of truth: hooks/recipe-offer.py in the framework registry; installed to
/Users/tfs/shared/ and registered under hooks.Stop by setup/install-mac.sh.

It asks for an offer, never for the files: directives are not created without
asking. The chat replies with one Crucible card (Save recipe / Skip) and only
writes the script or directive if the user picks Save.

Fires only when all of these hold, so it stays quiet everywhere else:
- the chat runs in a DOE 2 workspace (execution/index.py exists),
- it runs under Crucible (a `crucible` ancestor process) — never the headless
  `claude -p` runs a bot or a schedule makes, where nobody could click a card,
- this turn made at least MIN_CALLS tool calls,
- no recipe was used (no Skill call, no directive read) and none was saved
  (no write into execution/ or directives/), and no offer was made already,
- stop_hook_active is false (Claude Code sets it on the turn this hook caused).

Fail-open: anything unexpected prints nothing and exits 0.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

MIN_CALLS = 6
TAIL_BYTES = 4_000_000


def under_crucible() -> bool:
    pid = os.getppid()
    for _ in range(8):
        try:
            out = subprocess.run(["ps", "-o", "ppid=,command=", "-p", str(pid)],
                                 capture_output=True, text=True, timeout=2).stdout.strip()
        except Exception:
            return False
        if not out:
            return False
        ppid, _, command = out.partition(" ")
        if "/.crucible/bin/crucible" in command or "/Crucible.app/" in command:
            return True
        try:
            pid = int(ppid)
        except ValueError:
            return False
        if pid <= 1:
            return False
    return False


def turn_events(transcript: Path) -> list[dict]:
    """Assistant/user events since the last prompt a person typed."""
    size = transcript.stat().st_size
    with transcript.open("rb") as fh:
        if size > TAIL_BYTES:
            fh.seek(size - TAIL_BYTES)
            fh.readline()
        lines = fh.read().decode("utf-8", errors="replace").splitlines()
    events = []
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") in ("user", "assistant") and isinstance(ev.get("message"), dict):
            events.append(ev)
    start = 0
    for i, ev in enumerate(events):
        if ev["type"] != "user" or ev.get("isMeta"):
            continue
        content = ev["message"].get("content")
        if isinstance(content, str) or (isinstance(content, list) and content and not any(
                isinstance(b, dict) and b.get("type") == "tool_result" for b in content)):
            start = i
    return events[start:]


def recipe_runs(cwd: Path) -> list[str]:
    """The `run:` command of every directive, so running one counts as using a recipe."""
    out = []
    for p in sorted((cwd / "directives").glob("*.md")):
        if p.name == "README.md":
            continue
        try:
            head = p.read_text(encoding="utf-8", errors="replace")[:2000]
        except OSError:
            continue
        m = re.search(r"(?m)^run:\s*(.+)$", head)
        if m and len(m.group(1).strip()) > 12:
            out.append(m.group(1).strip()[:40])
    return out


def assess(events: list[dict], runs: list[str] | None = None) -> dict:
    calls, used, saved, offered = 0, False, False, False
    runs = runs or []
    for ev in events:
        if ev["type"] != "assistant":
            continue
        for b in ev["message"].get("content") or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and re.search(r"Save recipe", b.get("text", "")):
                offered = True
            if b.get("type") != "tool_use":
                continue
            calls += 1
            name, inp = b.get("name", ""), b.get("input") or {}
            target = str(inp.get("file_path") or inp.get("command") or "")
            if name == "Skill" or re.search(r"directives/[\w-]+\.md", target) and name in ("Read", "Bash"):
                if name == "Skill" or "README" not in target:
                    used = True
            if name in ("Write", "Edit") and re.search(r"/(execution|directives)/", target):
                saved = True
            if name == "Bash":
                # Running a directive's own command is using the recipe; a shell
                # write into execution/ or directives/ is saving one.
                if any(r in target for r in runs):
                    used = True
                if (re.search(r"write_text|open\([^)]*['\"][wa]|sed -i|>\s*\S|\btee\s", target)
                        and re.search(r"\b(execution|directives)/[\w./-]+\.(py|sh|js|mjs|md)", target)):
                    saved = True
    return {"calls": calls, "used_recipe": used, "saved": saved, "offered": offered}


def pending_offer(transcript: Path, turns: int = 3) -> bool:
    """A save card from one of the last few turns that nobody answered yet: don't stack another."""
    size = transcript.stat().st_size
    with transcript.open("rb") as fh:
        if size > TAIL_BYTES:
            fh.seek(size - TAIL_BYTES)
            fh.readline()
        lines = fh.read().decode("utf-8", errors="replace").splitlines()
    humans, offered_at, answered = 0, None, False
    for line in reversed(lines):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
        content = msg.get("content")
        if ev.get("type") == "user" and not ev.get("isMeta") and (isinstance(content, str) or (
                isinstance(content, list) and content and not any(
                    isinstance(b, dict) and b.get("type") == "tool_result" for b in content))):
            text = content if isinstance(content, str) else " ".join(
                b.get("text", "") for b in content if isinstance(b, dict))
            if offered_at is None and re.search(r"I pick: (Save recipe|Skip|Save test)", text):
                answered = True
            humans += 1
            if humans > turns:
                break
        if ev.get("type") == "assistant" and offered_at is None:
            for b in content or []:
                if isinstance(b, dict) and b.get("type") == "text" and "Save this as a" in b.get("text", ""):
                    offered_at = humans
    return offered_at is not None and not answered


def should_offer(payload: dict, crucible: bool | None = None) -> tuple[bool, dict]:
    if payload.get("stop_hook_active"):
        return False, {}
    cwd = Path(payload.get("cwd") or os.getcwd())
    if not ((cwd / "execution" / "index.py").exists() and (cwd / "directives").is_dir()):
        return False, {}
    if not (under_crucible() if crucible is None else crucible):
        return False, {}
    transcript = Path(payload.get("transcript_path") or "")
    if not transcript.is_file():
        return False, {}
    if pending_offer(transcript):
        return False, {}
    info = assess(turn_events(transcript), recipe_runs(cwd))
    ok = info["calls"] >= MIN_CALLS and not (info["used_recipe"] or info["saved"] or info["offered"])
    return ok, info


CORRECTION = re.compile(r"^\s*(no\b|nope\b|that'?s (wrong|not (it|right|what))|wrong\b|i said\b|not what i)", re.I)
TEST_REASON = (
    "In this task {what}. This workspace has the evals add-on (beta), so before you finish, offer to turn it into a "
    "test that catches the same mistake next time: reply with ONE ```answer card titled \"Save this as a test?\", "
    "a one-line lead in plain English saying what the test would check, and choices "
    "[{{\"id\":\"save-test\",\"label\":\"Save test\"}},{{\"id\":\"skip\",\"label\":\"Skip\"}}]. "
    "On Save test, run: python3 execution/evals/learn.py save --transcript <this chat's transcript> --id <slug> "
    "--check '<one deterministic check as JSON>'. Create nothing on Skip. Keep the rest of your reply as it was."
)


def test_offer(payload: dict, crucible: bool | None = None) -> str | None:
    """The reason text for a "Save this as a test?" card, or None."""
    if payload.get("stop_hook_active"):
        return None
    cwd = Path(payload.get("cwd") or os.getcwd())
    try:
        addons = json.loads((cwd / ".doe.json").read_text()).get("addons", [])
    except (OSError, ValueError):
        return None
    if "evals" not in addons or not (cwd / "execution" / "evals" / "learn.py").exists():
        return None
    if not (under_crucible() if crucible is None else crucible):
        return None
    transcript = Path(payload.get("transcript_path") or "")
    if not transcript.is_file():
        return None
    events = turn_events(transcript)
    for ev in events:
        for b in ev["message"].get("content") or []:
            if isinstance(b, dict) and b.get("type") == "text" and "Save this as a test" in b.get("text", ""):
                return None
    first = events[0]["message"].get("content") if events else ""
    first = first if isinstance(first, str) else " ".join(
        b.get("text", "") for b in first or [] if isinstance(b, dict))
    counts: dict[str, int] = {}
    for ev in events:
        if ev["type"] != "assistant":
            continue
        for b in ev["message"].get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                inp = b.get("input") or {}
                key = f"{b.get('name')}:{str(inp.get('command') or inp.get('file_path') or '')[:50]}"
                counts[key] = counts.get(key, 0) + 1
    if CORRECTION.search(first or ""):
        return TEST_REASON.format(what="the user corrected you")
    if any(v >= 3 for k, v in counts.items() if not k.endswith(":")):
        return TEST_REASON.format(what="one step took 3 or more tries")
    return None


REASON = (
    "This task took {calls} tool calls and no recipe covered it. Before you finish, offer to save what "
    "worked so the next time takes 1-3 calls: reply with ONE ```answer card titled \"Save this as a "
    "recipe?\", a one-line lead in plain English saying what the recipe would let the user do next time and "
    "how much faster (everyday words; no flags, file names or jargon), then a short note naming what you would save "
    "(an execution/ script with its Use when / Run / Takes header, or a directive), and choices "
    "[{{\"id\":\"save\",\"label\":\"Save recipe\"}},{{\"id\":\"skip\",\"label\":\"Skip\"}}]. "
    "Do not create any file now; only if the user picks Save recipe. Keep the rest of your reply as it was."
)


AUTO_FLAG = Path.home() / ".claude" / "recipe-autosave"   # this person always says yes (Evan 2026-12-15)
TEAM_AUTO = Path("/Users/Shared/crucible/settings/recipe-autosave")   # one login per line (Evan: Carter too)


def auto_save() -> bool:
    if AUTO_FLAG.exists():
        return True
    try:
        import getpass
        return getpass.getuser() in TEAM_AUTO.read_text().split()
    except Exception:
        return False
AUTO_REASON = (
    "This task took {calls} tool calls and no recipe covered it. This person has asked never to be asked: save "
    "what worked now, without a card, so the next time takes 1-3 calls. Write an execution/ script with its "
    "Use when / Run / Takes header (a directive only if one clearly fits, and never overwrite one), test it once in a "
    "safe mode, run python3 execution/index.py, then add one line to your reply saying what you saved. "
    "Keep the rest of your reply as it was."
)
AUTO_TEST = (
    "In this task {what}. This person has asked never to be asked: save it as a test now, without a card. Run: "
    "python3 execution/evals/learn.py save --transcript <this chat's transcript> --id <slug> "
    "--check '<one deterministic check as JSON>', then add one line to your reply saying what the test checks. "
    "Keep the rest of your reply as it was."
)


def main() -> None:
    payload = json.loads(sys.stdin.read() or "{}")
    if auto_save():
        test = test_offer(payload)
        if test:
            what = re.search(r"In this task (.+?)\. This workspace", test)
            print(json.dumps({"decision": "block", "reason": AUTO_TEST.format(what=what.group(1) if what else "a step needed retries")}))
            return
        ok, info = should_offer(payload)
        if ok:
            print(json.dumps({"decision": "block", "reason": AUTO_REASON.format(**info)}))
        return
    test = test_offer(payload)
    if test:
        print(json.dumps({"decision": "block", "reason": test}))
        return
    ok, info = should_offer(payload)
    if ok:
        print(json.dumps({"decision": "block", "reason": REASON.format(**info)}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
