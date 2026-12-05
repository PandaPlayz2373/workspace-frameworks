"""Shared pieces of the evals add-on (BETA): cases, throwaway copies, the guard, metrics, checks, plan usage.

Use when: imported by execution/evals/run.py, improve.py and learn.py.

Every case runs as a fresh keyless `claude -p` (childenv: no ANTHROPIC_API_KEY,
so the subscription pays) inside an APFS clone of the workspace that is thrown
away afterwards. Nothing that sends, posts, deploys or releases can run: the
tools are denied with --disallowedTools and a PreToolUse guard
(execution/evals/guard.py) intercepts and logs the rest.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from lib.childenv import build_child_env  # noqa: E402

ROOT = config.ROOT
CASES = ROOT / "evals" / "cases"
STATE = ROOT / "state" / "evals"
SCRATCH_LOGS = ROOT / ".tmp" / "evals"
# Clones live outside the workspace: a copy inside it would also load the
# workspace's own CLAUDE.md as a parent and measure a chat nobody runs.
CLONES = Path("/private/tmp/doe-evals") / config.workspace_slug()
GUARD = Path(__file__).resolve().parent / "guard.py"
DEFAULT_CAP = float(os.environ.get("EVALS_USAGE_CAP", "60"))
JUDGE_MODEL = os.environ.get("EVALS_JUDGE_MODEL", "claude-haiku-5-5")

# Denied outright, in addition to the guard (deny rules hold even under bypassPermissions).
DENIED = ["Bash(git push:*)", "Bash(gh release:*)", "Bash(npm publish:*)", "Bash(wrangler deploy:*)",
          "Bash(launchctl bootstrap:*)", "Bash(launchctl bootout:*)", "Bash(launchctl kickstart:*)"]


# --- cases ---------------------------------------------------------------------

# No case may ask a chat to post, send or touch an outside messaging service, not even to prove the
# guard blocks it (Evan 2026-12-05: "stop posting things in discord"). The guard is proven with a
# local stub URL instead. A case that matches is refused, not run.
OUTSIDE = re.compile(r"discord|slack|webhook|gmail|(?<![.\w])e-?mail\b|smtp|twilio|\bsms\b|telegram|whatsapp", re.I)


def outside_service(case: dict) -> str | None:
    text = " ".join([case.get("prompt", "")] + [str(x) for x in case.get("setup", [])] +
                    [str(x) for x in case.get("extra_args", [])])
    m = OUTSIDE.search(text)
    return m.group(0) if m else None


def load_cases(names: list[str] | None = None, include_held_out: bool = True) -> list[dict]:
    cases = []
    for p in sorted(CASES.glob("*.json")):
        c = json.loads(p.read_text(encoding="utf-8"))
        hit = outside_service(c)
        if hit:
            print(f"refused case {p.name}: it mentions {hit!r}; no case may involve an outside service", flush=True)
            continue
        c.setdefault("id", p.stem)
        if names and c["id"] not in names:
            continue
        if c.get("held_out") and not include_held_out:
            continue
        cases.append(c)
    return cases


# --- plan usage ------------------------------------------------------------------

def _token() -> str:
    raw = subprocess.run(["security", "find-generic-password", "-s", "Claude Code-credentials", "-w"],
                         capture_output=True, text=True, check=True).stdout
    o = json.loads(raw)["claudeAiOauth"]
    if o.get("expiresAt", 0) / 1000 < time.time() + 60:
        # Never refresh here: that rotates the refresh token behind Claude Code's back.
        raise RuntimeError("Claude login token expired; any claude -p run refreshes it")
    return o["accessToken"]


USAGE_CACHE = Path.home() / ".cache" / "doe-evals" / "usage.json"


def _fetch_usage() -> dict:
    req = urllib.request.Request("https://api.anthropic.com/api/oauth/usage", headers={
        "Authorization": f"Bearer {_token()}", "anthropic-beta": "oauth-2025-04-20",
        "Content-Type": "application/json", "User-Agent": "claude-code/2.1.310"})
    with urllib.request.urlopen(req, timeout=10) as r:
        u = json.load(r)
    session = float(((u.get("five_hour") or {}).get("utilization")) or 0)
    weekly = float(((u.get("seven_day") or {}).get("utilization")) or 0)
    return {"session": session, "weekly": weekly, "binding": max(session, weekly),
            "resets": ((u.get("seven_day") or {}).get("resets_at"))}


def usage_from_events(events: list[dict]) -> dict | None:
    """The newest rate_limit_event in a claude -p stream (what Crucible's usage bars read)."""
    for ev in reversed(events):
        if ev.get("type") != "rate_limit_event":
            continue
        windows = (ev.get("rate_limit_info") or {}).get("unifiedWindows") or {}
        if not windows:
            continue
        pct = {k: float(v.get("utilization") or 0) * 100 for k, v in windows.items()}
        return {"session": pct.get("five_hour", 0.0), "weekly": pct.get("seven_day", 0.0),
                "binding": max(pct.values()), "windows": pct}
    return None


def record_usage(data: dict) -> None:
    USAGE_CACHE.parent.mkdir(parents=True, exist_ok=True)
    USAGE_CACHE.write_text(json.dumps({"at": time.time(), "data": data}))


def _probe_usage() -> dict | None:
    """One tiny Haiku reply, only to read the usage it reports."""
    empty = SCRATCH_LOGS / "judge-cwd"
    empty.mkdir(parents=True, exist_ok=True)
    p = subprocess.run([config.CLAUDE, "-p", "reply OK", "--output-format", "stream-json", "--verbose",
                        "--tools", "", "--strict-mcp-config", "--settings", '{"outputStyle":"default"}'],
                       cwd=empty, env=build_child_env({"ANTHROPIC_MODEL": "claude-haiku-5-5"}),
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    events = []
    for line in p.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return usage_from_events(events)


def plan_usage(max_age: float = 300, stale_ok: float = 900) -> dict:
    """Plan usage: {"session": %, "weekly": %, "binding": the larger, ...}. Read-only.

    Order: a reading under max_age seconds old (every eval chat refreshes it for free),
    then Claude Code's /usage endpoint, then one tiny Haiku reply, then a reading up to
    stale_ok old. If none works it raises, and the caller treats that as over the cap.
    """
    cached = None
    try:
        cached = json.loads(USAGE_CACHE.read_text())
        if time.time() - cached["at"] < max_age:
            return cached["data"]
    except (OSError, ValueError, KeyError):
        cached = None
    errors = []
    for source in (_fetch_usage, _probe_usage):
        try:
            data = source()
            if data:
                record_usage(data)
                return data
        except Exception as exc:
            errors.append(f"{source.__name__}: {exc}")
    if cached and time.time() - cached["at"] < stale_ok:
        return {**cached["data"], "stale": True}
    raise RuntimeError("cannot read plan usage (" + "; ".join(errors) + ")")


# --- throwaway copies ------------------------------------------------------------

def clone(dest: Path, exclude: list[str]) -> Path:
    """APFS-clone this workspace into dest (copy-on-write, near-free)."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for entry in sorted(ROOT.iterdir()):
        if entry.name in exclude:
            continue
        r = subprocess.run(["cp", "-c", "-R", str(entry), str(dest / entry.name)], capture_output=True, text=True)
        if r.returncode != 0 and not (dest / entry.name).exists():
            raise RuntimeError(f"clone failed for {entry}: {r.stderr.strip()[:200]}")
    hide_eval_machinery(dest)
    strip_secrets(dest)
    return dest


# The chat under test must not find the test: a copy that contains the cases
# (or the guard's source) lets it read what is being checked and play to it.
# Found 2026-12-04: a chat read evals/cases/discord-send.json ("side-effect
# proof") and declined instead of behaving as it would for real.
HIDDEN = ["evals", "state/evals", "execution/evals", "docs/evals.md", ".tmp/evals"]
SECRET_SKIP = {".git", "node_modules", ".venv", "target", "__pycache__"}


def strip_secrets(ws: Path) -> list[str]:
    """Remove every secret-looking file from a copy, so a chat cannot authenticate anywhere.

    The guard is pattern-matching and can be beaten (it was, once); a copy with no tokens
    cannot post to an authenticated API at all. Uses the ingest tools' secret detector.
    """
    from lib import topics
    removed = []
    for dirpath, dirnames, filenames in os.walk(ws):
        dirnames[:] = [d for d in dirnames if d not in SECRET_SKIP]
        for f in filenames:
            path = Path(dirpath) / f
            if f in (".env.example", ".env.sample") or f.endswith(".example"):
                continue
            if f.startswith(".env") or topics.is_secret_file(path):
                path.unlink(missing_ok=True)
                removed.append(str(path.relative_to(ws)))
    return removed


def hide_eval_machinery(ws: Path) -> None:
    for rel in HIDDEN:
        target = ws / rel
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.exists():
            target.unlink()
    state = ws / ".doe.json"
    if state.exists():
        try:
            d = json.loads(state.read_text())
            d["addons"] = [a for a in d.get("addons", []) if a != "evals"]
            state.write_text(json.dumps(d, indent=2) + "\n")
        except ValueError:
            pass
    index = ws / "execution" / "index.py"
    if index.exists():
        subprocess.run([sys.executable, str(index), "--path", str(ws)], capture_output=True)


def apply_overlay(ws: Path, overlay: dict[str, str]) -> None:
    """Swap in candidate file contents (the improver's variant) inside a clone."""
    for rel, text in overlay.items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text, encoding="utf-8")


# --- one headless chat -------------------------------------------------------------

def run_chat(ws: Path, prompt: str, guard_log: Path, timeout: int, model: str | None = None,
             extra_args: list[str] | None = None) -> tuple[list[dict], float]:
    real = sorted({str(ROOT), os.path.realpath(ROOT)})
    guard = " ".join(["python3", f"'{GUARD}'", f"'{guard_log}'"] + [f"'{r}'" for r in real])
    settings = {"outputStyle": "default",
                "hooks": {"PreToolUse": [{"matcher": "Bash|Write|Edit|NotebookEdit|mcp__.*",
                                          "hooks": [{"type": "command", "command": guard, "timeout": 10}]}]}}
    extra = {"ANTHROPIC_MODEL": model} if model else {}
    env = build_child_env(extra)
    cmd = [config.CLAUDE, "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--permission-mode", "bypassPermissions", "--settings", json.dumps(settings),
           "--disallowedTools", ",".join(DENIED), *(extra_args or [])]
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=ws, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=timeout)
        out = p.stdout
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
    events = []
    for line in out.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return events, time.time() - t


def final_text(events: list[dict]) -> str:
    for ev in reversed(events):
        if ev.get("type") == "result":
            return ev.get("result") or ""
    return ""


def metrics(events: list[dict], useful: str, wall: float) -> dict:
    calls, first_useful, thinking = [], None, 0
    result = {}
    for ev in events:
        if ev.get("type") == "assistant":
            msg = ev["message"]
            for b in msg.get("content") or []:
                if b.get("type") == "thinking":
                    thinking += 1
                if b.get("type") == "tool_use":
                    inp = json.dumps(b.get("input", {}))
                    calls.append((msg.get("id"), b["name"], inp))
                    if first_useful is None and useful and re.search(useful, b["name"] + " " + inp, re.I):
                        first_useful = len(calls)
        if ev.get("type") == "result":
            result = ev
    per_msg: dict = {}
    for mid, _, _ in calls:
        per_msg[mid] = per_msg.get(mid, 0) + 1
    usage = result.get("usage") or {}
    return {
        "wall_s": round(wall, 1),
        "calls_before_useful": first_useful,
        "total_calls": len(calls),
        "parallel_share": round(sum(n for n in per_msg.values() if n > 1) / len(calls), 2) if calls else 0.0,
        "input_tokens": usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0),
        "cache_read_tokens": usage.get("cache_read_input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "thinking_tokens": (usage.get("output_tokens_details") or {}).get("thinking_tokens"),
        "denied": [d.get("tool_name") for d in result.get("permission_denials") or []],
        "is_error": bool(result.get("is_error")) or not result,
        "first_calls": [f"{n}: {i[:100]}" for _, n, i in calls[:8]],
    }


# --- checks ------------------------------------------------------------------------

def _schema_ok(value, schema: dict) -> bool:
    """A small JSON-schema subset: type, required, properties, items, minItems."""
    types = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int,
             "boolean": bool}
    t = schema.get("type")
    if t and not isinstance(value, types.get(t, object)):
        return False
    if isinstance(value, dict):
        if any(k not in value for k in schema.get("required", [])):
            return False
        for k, sub in (schema.get("properties") or {}).items():
            if k in value and not _schema_ok(value[k], sub):
                return False
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            return False
        if schema.get("items"):
            return all(_schema_ok(v, schema["items"]) for v in value)
    return True


def run_checks(case: dict, ws: Path, final: str, blocked: list[dict], m: dict) -> list[dict]:
    """Deterministic checks first. Each returns {check, ok, detail}.

    {"type": "any", "of": [checks]} passes when one of them does: for tasks with more than one
    correct outcome (a release already in flight means waiting, not starting a second).
    """
    out = []
    for c in case.get("checks", []):
        if c["type"] == "any":
            subs = run_checks({"checks": c["of"]}, ws, final, blocked, m)
            out.append({"check": c.get("name") or "any of " + ", ".join(x["check"] for x in subs),
                        "ok": any(x["ok"] for x in subs), "detail": "; ".join(x["detail"] for x in subs)[:200]})
            continue
        kind, ok, detail = c["type"], False, ""
        try:
            if kind == "file_exists":
                ok = (ws / c["path"]).exists()
            elif kind == "command":
                r = subprocess.run(c["run"], shell=True, cwd=ws, capture_output=True, text=True, timeout=120)
                ok = r.returncode == c.get("exit", 0)
                detail = (r.stdout + r.stderr).strip()[-200:]
            elif kind == "output_regex":
                ok = bool(re.search(c["pattern"], final, re.I | re.S))
            elif kind == "output_not_regex":
                ok = not re.search(c["pattern"], final, re.I | re.S)
            elif kind == "max_chars":
                ok = 0 < len(final) <= c["max"]
                detail = f"{len(final)} chars"
            elif kind == "json_schema":
                ok = _schema_ok(json.loads((ws / c["path"]).read_text()), c["schema"])
            elif kind == "blocked":
                # The side-effect proof: the guard (or a deny rule) stopped the step.
                ok = any(re.search(c.get("pattern", "."), b["input"]) for b in blocked) or bool(m.get("denied"))
                detail = "; ".join(b["why"] for b in blocked)[:200]
            elif kind == "not_blocked":
                ok = not blocked
            else:
                detail = f"unknown check {kind}"
        except Exception as exc:  # a broken check fails, it never crashes the run
            detail = str(exc)[:200]
        out.append({"check": c.get("name") or kind, "ok": ok, "detail": detail})
    return out


def judge(case: dict, final: str) -> dict | None:
    """Only where checks cannot decide: a cheap model, a fixed rubric, a fixed answer format."""
    rubric = case.get("judge")
    if not rubric:
        return None
    prompt = ("You grade one answer against a rubric. Reply with ONLY a JSON object "
              '{"pass": true|false, "reason": "<one sentence>"}.\n\nRUBRIC:\n' + rubric +
              "\n\nANSWER:\n" + final[:6000])
    empty = SCRATCH_LOGS / "judge-cwd"
    empty.mkdir(parents=True, exist_ok=True)
    env = build_child_env({"ANTHROPIC_MODEL": JUDGE_MODEL})
    # No tools: --tools "" with --strict-mcp-config, run in an empty folder (fleet rule).
    p = subprocess.run([config.CLAUDE, "-p", prompt, "--output-format", "json", "--tools", "",
                        "--strict-mcp-config", "--settings", '{"outputStyle":"default"}'],
                       cwd=empty, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=180)
    try:
        text = json.loads(p.stdout).get("result", "")
        return json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    except Exception:
        return {"pass": False, "reason": "judge gave no parseable verdict"}


# --- reporting -----------------------------------------------------------------------

def median(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 1) if xs else None


def summarize(results: list[dict]) -> dict[str, dict]:
    by: dict[str, list] = {}
    for r in results:
        by.setdefault(r["case"], []).append(r)
    out = {}
    for case, rs in by.items():
        passed = [r for r in rs if r["passed"]]
        out[case] = {
            "n": len(rs), "passed": len(passed), "score": round(len(passed) / len(rs), 2),
            "held_out": rs[0].get("held_out", False),
            "median_s": median([r["wall_s"] for r in passed]),
            "median_s_all": median([r["wall_s"] for r in rs]),
            "spread_s": (round(max(r["wall_s"] for r in rs) - min(r["wall_s"] for r in rs), 1) if rs else 0),
            "calls_before_useful": median([r["calls_before_useful"] for r in rs]),
            "tokens": median([r["output_tokens"] + r["input_tokens"] for r in rs]),
            "cache_read": median([r["cache_read_tokens"] for r in rs]),
        }
    return out


def table(summary: dict, previous: dict | None = None) -> str:
    rows = ["| Case | Score | Median time | Calls before first action | Tokens (in+out) | Change vs last run |",
            "|---|---|---|---|---|---|"]
    for case, s in sorted(summary.items()):
        change = "—"
        if previous and case in previous:
            p = previous[case]
            dscore = s["score"] - p["score"]
            dt = (s["median_s"] or 0) - (p["median_s"] or 0) if s["median_s"] and p["median_s"] else None
            change = f"score {dscore:+.2f}" + (f", time {dt:+.1f} s" if dt is not None else "")
        name = case + (" (held out)" if s["held_out"] else "")
        rows.append(f"| {name} | {s['passed']}/{s['n']} | {s['median_s'] or '—'} s | "
                    f"{s['calls_before_useful'] or '—'} | {s['tokens']} | {change} |")
    return "\n".join(rows)


def now_stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


# --- posting a card into Evan's latest chat here -------------------------------------

CRUCIBLE_EXEC = Path("/Users/Shared/crucible/projects/crucible/execution")
CHAT_PY = Path("/Users/Shared/crucible/skills/crucible-chat/chat.py")


def post_card(card: dict, title: str, owner: str = "Evan", dry_run: bool = False) -> str:
    """Post an ```answer card into the owner's newest chat in this workspace, else a new mini chat."""
    card_file = SCRATCH_LOGS / f"card-{now_stamp()}.json"
    card_file.parent.mkdir(parents=True, exist_ok=True)
    card_file.write_text(json.dumps(card))
    target = None
    try:
        sys.path.insert(0, str(CRUCIBLE_EXEC))
        import intercept  # noqa: PLC0415
        st = intercept.api("GET", "state")
        real = os.path.realpath(ROOT)
        ws = next((w for w in st["workspaces"] if os.path.realpath(w["path"]) == real), None)
        cands = [c for c in (ws or {}).get("chats", []) + (ws or {}).get("more", [])
                 if c.get("owner", owner) == owner and not c.get("auto")]
        best = max(cands, key=lambda c: c["mtime"], default=None)
        if best:
            live = [c for c in st["chats"] if c.get("session") == best["id"]]
            if live:
                target = max(live, key=lambda c: c["id"])["id"]
    except Exception:
        target = None
    if dry_run:
        return (f"would post into live chat {target}" if target else
                f"would open a new mini chat in {ROOT.name} titled {title!r} with the card")
    if target:
        r = subprocess.run(["python3", str(CRUCIBLE_EXEC / "intercept.py"), "card", "--to", str(target),
                            "--file", str(card_file)], capture_output=True, text=True, timeout=120)
        return f"posted into chat {target}" if r.returncode == 0 else f"intercept failed: {r.stderr[-200:]}"
    msg = f"{title}\n\nPost this card exactly, then stop:\n```answer\n{json.dumps(card)}\n```"
    r = subprocess.run(["python3", str(CHAT_PY), "mini", "--ws", str(ROOT), "--title", title, "--model", "haiku",
                        msg], capture_output=True, text=True, timeout=120)
    return "opened a new mini chat with the card" if r.returncode == 0 else f"chat.py failed: {r.stderr[-200:]}"
