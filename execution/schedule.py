#!/usr/bin/env -S /opt/homebrew/bin/uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Run a directive on a timer through launchd (schedule add-on).

Use when: a directive should run on a timer (daily report, weekly review).
Run: python3 execution/schedule.py add <slug> --at 09:00 --notify
Takes: seconds to install; a run takes as long as its directive

    python3 execution/schedule.py add daily_briefing --at 09:00 [--at 17:00] [--days mon-fri]
                                  [--tools drive_search,gmail_draft] [--notify]
    python3 execution/schedule.py list
    python3 execution/schedule.py kick daily_briefing      # run it now, under launchd
    python3 execution/schedule.py remove daily_briefing
    python3 execution/schedule.py run daily_briefing       # what launchd calls
    python3 execution/schedule.py add evals-nightly --at 03:30 --script "python3 execution/evals/run.py --nightly"

Modelled on social-media-manager's daily briefing (its Discord bot runs one
`claude -p` a day inside the workspace, Default output style, and posts the
text). Here each job is its own LaunchAgent with StartCalendarInterval, which
also catches up once after the Mac wakes from sleep. Jobs are recorded in
state/schedule.json, so `run` reads the current tools and notify flag every
time and editing them needs no reinstall. Output goes to .tmp/runs/<slug>/ and
~/Library/Logs/<workspace>/<slug>.log; --notify posts it to DISCORD_WEBHOOK_URL
or SLACK_WEBHOOK_URL from .env.

launchd calls this with uv by absolute path, so no venv and no PATH lookup.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402

STATE = config.ROOT / "state" / "schedule.json"
AGENTS = Path.home() / "Library" / "LaunchAgents"
LOG_DIR = Path.home() / "Library" / "Logs" / config.workspace_slug()
DAYS = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
PATH = f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def label(slug: str) -> str:
    return f"{config.LAUNCHD_LABEL}.{slug.replace('_', '-')}"


def plist_path(slug: str) -> Path:
    return AGENTS / f"{label(slug)}.plist"


def load() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"jobs": {}}


def save(state: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def parse_days(spec: str) -> list[int] | None:
    spec = spec.lower().strip()
    if spec in ("", "daily", "all"):
        return None
    if spec == "weekdays":
        spec = "mon-fri"
    out: list[int] = []
    for part in spec.split(","):
        if "-" in part:
            a, b = (DAYS[x.strip()[:3]] for x in part.split("-"))
            out += list(range(a, b + 1)) if a <= b else list(range(a, 7)) + list(range(0, b + 1))
        else:
            out.append(DAYS[part.strip()[:3]])
    return sorted(set(out))


def calendar(times: list[str], days: list[int] | None) -> list[dict]:
    entries = []
    for t in times:
        hh, mm = (int(x) for x in t.split(":"))
        if not (0 <= hh < 24 and 0 <= mm < 60):
            raise ValueError(f"bad time {t!r}; use HH:MM")
        for d in (days if days is not None else [None]):
            e = {"Hour": hh, "Minute": mm}
            if d is not None:
                e["Weekday"] = d
            entries.append(e)
    return entries


def build_plist(slug: str, job: dict) -> dict:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = str(LOG_DIR / f"{slug}.log")
    return {
        "Label": label(slug),
        "ProgramArguments": [config.UV, "run", "--quiet", "--script",
                             str(config.EXECUTION_DIR / "schedule.py"), "run", slug],
        "WorkingDirectory": str(config.ROOT),
        "EnvironmentVariables": {"PATH": PATH, "HOME": str(Path.home())},
        "StartCalendarInterval": calendar(job["at"], job.get("days")),
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "ProcessType": "Background",
    }


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install(slug: str, job: dict) -> None:
    domain = f"gui/{os.getuid()}"
    path = plist_path(slug)
    launchctl("bootout", f"{domain}/{label(slug)}")
    for _ in range(50):  # bootout is asynchronous
        if launchctl("print", f"{domain}/{label(slug)}").returncode != 0:
            break
        time.sleep(0.1)
    AGENTS.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        plistlib.dump(build_plist(slug, job), fh)
    r = launchctl("bootstrap", domain, str(path))
    if r.returncode != 0:
        raise RuntimeError(f"launchctl bootstrap failed: {r.stderr.strip()}")


def cmd_add(args) -> int:
    if not args.script and not (config.DIRECTIVES_DIR / f"{args.slug}.md").exists():
        print(f"✗ no directive at directives/{args.slug}.md (or pass --script for a plain command)", file=sys.stderr)
        return 2
    job = {"at": args.at, "days": parse_days(args.days),
           "tools": [t for t in args.tools.split(",") if t], "notify": args.notify}
    if args.script:
        job["script"] = args.script
    calendar(job["at"], job["days"])  # validate before touching launchd
    if args.dry_run:
        print(plistlib.dumps(build_plist(args.slug, job)).decode())
        return 0
    state = load()
    state["jobs"][args.slug] = job
    save(state)
    install(args.slug, job)
    print(f"scheduled {args.slug} at {', '.join(args.at)} ({args.days or 'daily'}) as {label(args.slug)}")
    print(f"log: {LOG_DIR / (args.slug + '.log')}")
    return 0


def cmd_remove(args) -> int:
    state = load()
    launchctl("bootout", f"gui/{os.getuid()}/{label(args.slug)}")
    plist_path(args.slug).unlink(missing_ok=True)
    existed = state["jobs"].pop(args.slug, None) is not None
    save(state)
    print(f"removed {args.slug}" if existed else f"{args.slug} was not scheduled (plist cleared anyway)")
    return 0


def cmd_list(_args) -> int:
    jobs = load()["jobs"]
    if not jobs:
        print("no scheduled directives")
    for slug, job in jobs.items():
        loaded = launchctl("print", f"gui/{os.getuid()}/{label(slug)}").returncode == 0
        print(f"{'✅' if loaded else '❌'} {slug:<24} {', '.join(job['at'])} "
              f"days={job.get('days') or 'daily'} tools={','.join(job['tools']) or '-'} "
              f"notify={job.get('notify')}")
    return 0


def cmd_kick(args) -> int:
    r = launchctl("kickstart", f"gui/{os.getuid()}/{label(args.slug)}")
    print("started; watch the log:" if r.returncode == 0 else f"✗ {r.stderr.strip()}",
          LOG_DIR / f"{args.slug}.log")
    return r.returncode


def cmd_run(args) -> int:
    import fcntl

    import run_directive
    from lib import notify

    job = load()["jobs"].get(args.slug, {"tools": [], "notify": False})
    runs = config.TMP_DIR / "runs" / args.slug
    runs.mkdir(parents=True, exist_ok=True)
    lock = open(runs / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"{datetime.now():%F %T} {args.slug}: previous run still going, skipped")
        return 0
    print(f"{datetime.now():%F %T} {args.slug}: start")
    if job.get("script"):
        # A plain command (the nightly eval), no model call of its own.
        from lib.childenv import build_child_env
        t0 = time.time()
        p = subprocess.run(job["script"], shell=True, cwd=config.ROOT, env=build_child_env({}),
                           capture_output=True, text=True, timeout=6 * 3600)
        result = {"ok": p.returncode == 0, "output": (p.stdout + p.stderr)[-4000:],
                  "returncode": p.returncode, "duration_s": round(time.time() - t0, 1)}
    else:
        result = run_directive.run(args.slug, None, job.get("tools") or [])
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
    body = result.get("output") or result.get("error") or ""
    (runs / f"{stamp}.md").write_text(body + "\n", encoding="utf-8")
    status = "ok" if result.get("ok") else f"FAILED ({result.get('error') or result.get('returncode')})"
    print(f"{datetime.now():%F %T} {args.slug}: {status} in {result.get('duration_s')}s -> {runs / (stamp + '.md')}")
    if not result.get("ok") and result.get("stderr"):
        print(result["stderr"][-2000:])
    if job.get("notify"):
        notify.post(f"**{args.slug}**{'' if result.get('ok') else ' (failed)'}\n{body}")
    return 0 if result.get("ok") else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("slug")
    a.add_argument("--at", action="append", required=True, help="HH:MM, repeatable")
    a.add_argument("--days", default="daily", help="daily | weekdays | mon-fri | mon,wed,fri")
    a.add_argument("--tools", default="", help="comma-separated grant, see run_directive.py")
    a.add_argument("--notify", action="store_true", help="post the result to Discord/Slack")
    a.add_argument("--dry-run", action="store_true", help="print the plist, install nothing")
    a.add_argument("--script", help="run this shell command instead of a directive (e.g. the nightly eval)")
    for name in ("remove", "kick", "run"):
        sub.add_parser(name).add_argument("slug")
    sub.add_parser("list")
    args = ap.parse_args()
    if sys.platform != "darwin" and args.cmd != "run":
        print("schedule uses launchd and runs on the Mac mini only.", file=sys.stderr)
        return 2
    return {"add": cmd_add, "remove": cmd_remove, "list": cmd_list,
            "kick": cmd_kick, "run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
