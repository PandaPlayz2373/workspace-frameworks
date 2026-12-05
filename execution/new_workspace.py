#!/usr/bin/env python3
"""Create a new DOE workspace from this template.

Use when: starting a new project folder.
Run: python3 /Users/tfs/directive-runner/execution/new_workspace.py "<Name>"
Takes: ~1 s

    python3 execution/new_workspace.py acme-onboarding
    python3 execution/new_workspace.py "Acme Onboarding" --open
    python3 execution/new_workspace.py client-x --dest ~/somewhere --addon schedule --addon google

DOE 2: copies the slim core (addons/core.json) into a new folder, runs
`git init` and makes one commit. No venv, nothing to install, so it takes
about a second. Add-ons come later, one command each (`execution/addon.py`).

The default destination is /Users/Shared/crucible/projects, where Crucible
lists every folder for the whole team, when that exists; otherwise the folder
next to this template. Updates come from `execution/upgrade.py`, which
replaces only files nobody edited, rather than from `git pull`.

Stdlib only.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent
SHARED_PROJECTS = Path("/Users/Shared/crucible/projects")
DEFAULT_DEST = SHARED_PROJECTS if SHARED_PROJECTS.is_dir() else TEMPLATE.parent


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    return re.sub(r"-{2,}", "-", slug)


def git(*args: str, cwd: Path = TEMPLATE) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )


def warn_if_dirty() -> None:
    """A clone copies committed state only. Say so before the surprise."""
    dirty = git("status", "--porcelain").stdout.strip()
    if not dirty:
        return
    # Untracked files count too: a clone copies committed state, so anything
    # modified *or* never committed is left behind. Ignored files (.env, .venv,
    # credentials) are absent from this list and handled by bootstrap instead.
    files = [line[3:] for line in dirty.splitlines()]
    print(
        f"  note: {len(files)} uncommitted/untracked file(s) will NOT be copied — "
        f"a clone takes committed state only.\n"
        f"        ({', '.join(files[:4])}{'...' if len(files) > 4 else ''})\n"
        f"        Commit them first if the new workspace should have them."
    )


def open_in_editor(dest: Path) -> None:
    """Open the new workspace in a new VS Code window.

    Inside a VS Code terminal or task, `code` is a shim that talks back to the
    VS Code client — so over Remote-SSH the window opens on the laptop driving
    the session, not on this machine, and the folder opens with the correct
    remote authority. That is why this runs `code` rather than anything local
    like `open`: it follows the session, not the filesystem.

    `-n` forces a new window instead of reusing the current one.
    """
    # Resolve to the full path rather than passing the bare name: on Windows
    # `code` is `code.cmd`, and CreateProcess does not apply PATHEXT, so a bare
    # "code" raises FileNotFoundError even where `which` just found it.
    code = shutil.which("code")
    if not code:
        print(
            "\n  note: no `code` on PATH, so nothing was opened.\n"
            "        Run this from a VS Code terminal or task and the new\n"
            "        workspace opens on whichever machine is driving the session.\n"
            f"        Otherwise open it yourself: {dest}"
        )
        return

    proc = subprocess.run(
        [code, "-n", str(dest)], capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    if proc.returncode == 0:
        print(f"\n  opened {dest.name} in a new VS Code window")
    else:
        print(f"\n  could not open VS Code ({proc.stderr.strip() or 'unknown error'}); "
              f"open it manually: {dest}")


def create(name: str, dest_dir: Path, addons: list[str], open_editor: bool) -> int:
    slug = slugify(name)
    if not slug:
        print(f"'{name}' has no usable characters for a folder name.", file=sys.stderr)
        return 1
    if slug != name:
        print(f"  using folder name: {slug}")
    dest = dest_dir.expanduser().resolve() / slug
    if dest.exists():
        print(f"✗ {dest} already exists. Pick another name.", file=sys.stderr)
        return 1
    sys.path.insert(0, str(TEMPLATE / "execution"))
    from lib import doe_template  # noqa: PLC0415

    print(f"\n\033[1m==>\033[0m Creating {dest}")
    warn_if_dirty()
    dest.mkdir(parents=True)
    rows = doe_template.apply_core(dest)
    print(f"  {sum(1 for a, _ in rows if a == 'add')} core files")
    for addon in addons:
        rc = subprocess.run([sys.executable, str(TEMPLATE / "execution" / "addon.py"), "add", addon,
                             "--path", str(dest)]).returncode
        if rc != 0:
            return rc
    if shutil.which("git"):
        git("init", "-q", cwd=dest)
        git("add", "-A", cwd=dest)
        sha = doe_template.head_sha()[:12]
        # A machine with no git identity still gets its first commit.
        ident = [] if git("config", "user.name", cwd=dest).stdout.strip() else [
            "-c", "user.name=DOE", "-c", "user.email=doe@localhost"]
        r = git(*ident, "commit", "-q", "-m", f"New DOE workspace (template {sha})", cwd=dest)
        print("  git repo initialised, first commit made" if r.returncode == 0 else
              f"  note: git commit failed ({r.stderr.strip()}); files are in place")
    if open_editor:
        open_in_editor(dest)
    print(f"\n{'=' * 60}\n{slug} is ready at:\n  {dest}\n")
    print("Put the mission in a directive (directives/<slug>.md), not in CLAUDE.md.")
    print(f"Add-ons when needed:  python3 {TEMPLATE / 'execution' / 'addon.py'} list --path {dest}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("name", help="workspace name (spaces are fine, they become dashes)")
    ap.add_argument("--dest", default=str(DEFAULT_DEST),
                    help=f"where to create it (default: {DEFAULT_DEST})")
    ap.add_argument("--addon", action="append", default=[],
                    help="add-on to switch on at creation (repeatable): schedule, webhooks, google, meta, ingest")
    ap.add_argument("--no-google", action="store_true",
                    help="ignored; Google is an add-on now (--addon google)")
    ap.add_argument("--open", dest="open_editor", action="store_true",
                    help="open the new workspace in VS Code")
    args = ap.parse_args()

    # Line-buffer our own output. Child processes write to this same stream
    # unbuffered, so block buffering would interleave their output ahead of
    # ours and make the transcript read out of order.
    sys.stdout.reconfigure(line_buffering=True)

    return create(args.name, Path(args.dest), args.addon, args.open_editor)


if __name__ == "__main__":
    sys.exit(main())
