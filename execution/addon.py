#!/usr/bin/env python3
"""Add or remove a DOE add-on in a workspace (schedule, webhooks, google, meta, ingest).

Use when: a workspace needs schedule, webhooks, google, meta or ingest.
Run: python3 /Users/tfs/directive-runner/execution/addon.py add <name>
Takes: ~1 s

    python3 /Users/tfs/directive-runner/execution/addon.py list
    python3 /Users/tfs/directive-runner/execution/addon.py add schedule
    python3 /Users/tfs/directive-runner/execution/addon.py remove webhooks
    ... --path <workspace>      (default: the current folder)

Windows: `frame addon add google` runs this from the registry checkout.

An add-on brings its scripts, its doc (docs/<name>.md) and its .env keys.
Adding never overwrites a file someone edited. Removing deletes only files that
still match a version the template shipped; edited ones stay and are listed.
Removing refuses while the add-on has something running (a schedule job, an
installed receiver). The hidden `runner` add-on comes and goes with whichever
of schedule, webhooks or ingest needs it.

Template-only: lives in the registry, never copied into a workspace.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import doe_template as T  # noqa: E402


def reindex(ws: Path) -> None:
    if (ws / "execution" / "index.py").exists():
        subprocess.run([sys.executable, str(T.TEMPLATE / "execution" / "index.py"), "--path", str(ws)],
                       capture_output=True)


def copy_google_oauth(ws: Path) -> str:
    files = ("credentials.json", "token.json")
    if all((ws / f).exists() for f in files):
        return "Google OAuth files already present"
    donors = [d for d in sorted(ws.parent.iterdir())
              if d.is_dir() and d != ws and all((d / f).is_file() for f in files)]
    if not donors and all((T.TEMPLATE / f).is_file() for f in files):
        donors = [T.TEMPLATE]
    if len(donors) != 1:
        return ("no single workspace to copy Google OAuth from; run "
                "`uv run execution/setup_google_auth.py --check`")
    for f in files:
        if not (ws / f).exists():
            shutil.copy2(donors[0] / f, ws / f)
            (ws / f).chmod(0o600)
    return f"copied credentials.json + token.json from {donors[0].name} (no new consent needed)"


def busy(ws: Path, name: str) -> str | None:
    """Why this add-on cannot be removed right now, if anything is running."""
    if name == "schedule":
        p = ws / "state" / "schedule.json"
        jobs = json.loads(p.read_text()).get("jobs", {}) if p.exists() else {}
        if jobs:
            return f"{len(jobs)} job(s) scheduled; run `python3 execution/schedule.py remove <slug>` for each first"
    if name == "webhooks" and sys.platform == "darwin":
        slug = "".join(c if c.isalnum() or c == "-" else "-" for c in ws.name.lower()).strip("-")
        plist = Path.home() / "Library" / "LaunchAgents" / f"com.trifactor.{slug}.plist"
        if plist.exists():
            return f"the receiver is installed ({plist.name}); run `python3 execution/install_agent.py --uninstall` first"
    return None


HOOK_MARK = "# --- DOE evals quick check (managed by addon.py) ---"
HOOK_BLOCK = HOOK_MARK + """
# After a commit that changes CLAUDE.md, a directive or a skill, run the quick eval subset in the background.
# Instructions only: busy repos commit scripts all day, and each quick run costs two chats. At most once an hour.
if git diff-tree --no-commit-id --name-only -r HEAD | grep -qE '^(CLAUDE.md|AGENTS.md|directives/|\\.claude/skills/)'; then
  mkdir -p .tmp/evals
  last=.tmp/evals/.last-quick
  if [ ! -f "$last" ] || [ $(( $(date +%s) - $(stat -f %m "$last") )) -gt 3600 ]; then
    touch "$last"
    nohup python3 execution/evals/run.py --quick > .tmp/evals/quick-$(date +%Y%m%d-%H%M%S).log 2>&1 &
  fi
fi
# --- end DOE evals ---
"""


def is_dev() -> bool:
    import getpass
    try:
        users = json.loads((T.ADDONS_DIR / "devs.json").read_text())["users"]
    except (OSError, ValueError, KeyError):
        return False
    return (os.environ.get("DOE_USER") or getpass.getuser()) in users


def install_evals_hook(ws: Path, on: bool) -> str:
    hooks = ws / ".git" / "hooks"
    if not hooks.is_dir():
        return "no git repo, so no post-commit quick check (run it by hand)"
    hook = hooks / "post-commit"
    text = hook.read_text() if hook.exists() else "#!/bin/sh\n"
    start, end = text.find(HOOK_MARK), text.find("# --- end DOE evals ---")
    if start >= 0 and end >= 0:
        text = text[:start] + text[end + len("# --- end DOE evals ---\n"):]
    if on:
        text = text.rstrip("\n") + "\n" + HOOK_BLOCK
    hook.write_text(text)
    hook.chmod(0o755)
    return "post-commit quick check " + ("installed" if on else "removed")


def enabled(ws: Path) -> list[str]:
    return [n for n in T.addon_names(include_hidden=True) if T.addon_present(ws, n)]


def cmd_list(ws: Path) -> int:
    on = enabled(ws)
    dev = is_dev()
    for n in T.addon_names():
        spec = T.addon(n)
        if spec.get("beta") and not dev:
            continue  # beta add-ons are for dev accounts only
        tag = " (BETA)" if spec.get("beta") else ""
        print(f"  {'✅ on ' if n in on else '   off'}  {n + tag:<16} {spec['description']}")
    print("\nAdd:    python3 /Users/tfs/directive-runner/execution/addon.py add <name>")
    return 0


def cmd_add(ws: Path, name: str, dry: bool) -> int:
    spec = T.addon(name)
    if spec.get("dev_only") and not is_dev():
        print(f"✗ {name} is a beta add-on, available to dev accounts only.", file=sys.stderr)
        return 1
    if spec.get("platform") and spec["platform"] != sys.platform:
        print(f"note: {name} needs launchd, so it only runs on the Mac mini. Adding the files anyway.")
    blobs = T.past_blobs()
    names = T.with_requires([name])
    rows = []
    for n in names:
        for dst, src in T.addon_paths(n).items():
            action = T.plan_install(ws, dst, src, blobs)
            rows.append((n, dst, src, action))
    for n, dst, src, action in rows:
        if action in ("add", "replace", "edited"):
            print(f"  {action:<8} {dst}" + ("  (you edited it; left alone)" if action == "edited" else ""))
    if dry:
        return 0
    for n, dst, src, action in rows:
        T.do_install(ws, dst, src, action)
    for n in names:
        added = T.ensure_env(ws, T.addon(n).get("env", {}))
        if added:
            print(f"  .env     + {', '.join(added)}")
        if T.addon(n).get("post_add") == "google_oauth":
            print(f"  google   {copy_google_oauth(ws)}")
        if T.addon(n).get("post_add") == "evals_hooks" and not dry:
            print(f"  evals    {install_evals_hook(ws, True)}")
    T.write_state(ws, enabled(ws) + names)
    reindex(ws)
    print(f"\n{name} is on. Doc: docs/{name}.md\nNext: {spec.get('next', '')}")
    return 0


def cmd_remove(ws: Path, name: str, dry: bool) -> int:
    on = enabled(ws)
    dependents = [n for n in on if n != name and name in T.addon(n).get("requires", [])]
    if dependents:
        print(f"✗ {name} is needed by {', '.join(dependents)}; remove those first.", file=sys.stderr)
        return 1
    reason = busy(ws, name)
    if reason:
        print(f"✗ not removing {name}: {reason}.", file=sys.stderr)
        return 1
    blobs = T.past_blobs()
    targets = [name]
    # Drop a required add-on nothing else still uses.
    for dep in T.addon(name).get("requires", []):
        still = [n for n in on if n not in (name, dep) and dep in T.addon(n).get("requires", [])]
        if not still:
            targets.append(dep)
    keep_files = set(T.core_paths())
    for n in on:
        if n not in targets:
            keep_files |= set(T.addon_paths(n))
    kept = []
    for n in targets:
        for rel in T.addon_paths(n):
            if rel in keep_files:
                continue
            action = T.plan_remove(ws, rel, blobs)
            if action == "remove":
                print(f"  remove   {rel}")
                if not dry:
                    T.do_remove(ws, rel)
            elif action == "edited":
                kept.append(rel)
                print(f"  kept     {rel}  (edited; delete it yourself if you mean to)")
    if dry:
        return 0
    if "evals" in targets:
        print(f"  evals    {install_evals_hook(ws, False)}")
    T.write_state(ws, [n for n in on if n not in targets])
    reindex(ws)
    print(f"\n{' + '.join(targets)} off. .env values were left as they are.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=["list", "add", "remove"])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--path", default=os.getcwd())
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)
    ws = Path(args.path).expanduser().resolve()
    if not T.is_doe(ws):
        print(f"✗ {ws} is not a DOE workspace (no directives/ + execution/config.py). "
              f"Apply DOE first: python3 {T.TEMPLATE / 'execution' / 'init_here.py'}", file=sys.stderr)
        return 1
    if ws == T.TEMPLATE:
        print("✗ that is the template itself; its add-on files are the sources.", file=sys.stderr)
        return 1
    if args.action == "list":
        return cmd_list(ws)
    if not args.name:
        ap.error(f"name required: one of {', '.join(T.addon_names())}")
    try:
        T.addon(args.name)
    except KeyError:
        print(f"✗ no add-on {args.name!r}. Available: {', '.join(T.addon_names())}", file=sys.stderr)
        return 1
    return (cmd_add if args.action == "add" else cmd_remove)(ws, args.name, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
