#!/usr/bin/env python3
"""SessionStart hook: brief a DOE workspace, or say so when a folder has no framework.

Source of truth: hooks/framework-guard.py in the framework registry
(PandaPlayz2373/workspace-frameworks). The copy at /Users/tfs/shared/ is
installed from it by setup/install-mac.sh — edit the repo, not the copy.

In a DOE workspace it prints CONTEXT.md's "Where we are", "Next steps" and
"Where things live" plus execution/INDEX.md, capped at BUDGET characters
(measured under 1,500 tokens). In a workspace upgraded to DOE 2 (it has
execution/index.py and execution/context_check.py) it also refreshes a stale
INDEX.md and moves old CONTEXT.md items to CONTEXT-history.md once the file
passes 4 KB. Both use the registry's own modules, never the workspace's code.
Older DOE workspaces only get the read-only briefing.

Anywhere else it behaves as before:

The rule (~/.claude/CLAUDE.md) says every new workspace is built from a template
rather than by a bare `mkdir`. Nothing enforced it, so it only worked when
someone remembered it — and on 2026-08-27 a session with that rule loaded still
created /Users/tfs/tailnet-ops by hand. This prints one line when a session
starts in a folder with no framework, which Claude Code injects as session
context, so the offer arrives on its own.

It NEVER creates or modifies anything. Opening a repo to read it must stay
clean, so this only ever emits a sentence.

Silence it in a given folder with a `.no-framework` file (`.no-doe` also
works — it predates the rename). Established codebases are
skipped automatically — the target is a bare new folder, not every repo you
open.

Stdlib-only and fail-open, matching who-is-connected.py: a hook that breaks a
session is worse than a rule that goes unenforced.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# The template, where the framework registry lives. Missing is fine — the
# built-in fallback below covers it, because a guard must never depend on
# another folder existing.
# The framework registry checkout on this machine.
TEMPLATE = Path("/Users/tfs/directive-runner")

# Marker sets that mean "a framework is applied here". Both entries of a set
# must be present: `directives/` alone is too weak — plenty of repos have a
# directory by that name — and config.py is the file every DOE tool imports.
BUILTIN_FRAMEWORKS = {
    "doe": ("directives", "execution/config.py"),
    "iae": ("sources", "findings", "check_iae.py"),
}

# One line each, for the offer. Overridden by `blurb` in a framework.json when
# there is one, so this map never has to be edited for a new framework.
BUILTIN_BLURBS = {
    "doe": "structures work (automations, scripts, steps to run)",
    "iae": "structures thinking (reading sources, reaching a defensible conclusion)",
}

# A folder carrying one of these is somebody's existing project. Converting it
# is a deliberate act, not something to nag about on every single session.
ESTABLISHED = (
    "package.json", "pyproject.toml", "Cargo.toml", "go.mod", "pom.xml",
    "Gemfile", "composer.json", "CMakeLists.txt", "setup.py", "requirements.txt",
)

# Below this, a git repo is new enough that it is still being set up.
ESTABLISHED_COMMITS = 5

# Hard cap on what a DOE briefing injects. Markdown here measures ~2.7
# characters per token, so 3,800 characters stays under 1,500 tokens.
BUDGET = 3800
SECTION_CAPS = {"where we are": 1300, "next steps": 900, "where things live": 800}
INDEX_CAP = 1500


def session_cwd() -> Path:
    """The folder this session opened in.

    Claude Code hands the hook a JSON payload on stdin carrying `cwd`. Falling
    back to os.getcwd() keeps this usable when run by hand.
    """
    try:
        if not sys.stdin.isatty():
            payload = json.loads(sys.stdin.read() or "{}")
            if isinstance(payload, dict) and payload.get("cwd"):
                return Path(payload["cwd"])
    except Exception:
        pass
    return Path(os.getcwd())


def frameworks() -> dict:
    """The registry, read from the template when it is there.

    Falls back to the built-in map so this keeps working on a machine that has
    no template checkout — the guard must never depend on another folder.
    """
    found = dict(BUILTIN_FRAMEWORKS)
    blurbs = dict(BUILTIN_BLURBS)
    fw_dir = TEMPLATE / "frameworks"
    try:
        for entry in fw_dir.iterdir():
            manifest = entry / "framework.json"
            if manifest.is_file():
                spec = json.loads(manifest.read_text(encoding="utf-8"))
                if spec.get("name") and spec.get("markers"):
                    found[spec["name"]] = tuple(spec["markers"])
                    blurb = spec.get("blurb") or spec.get("description", "")
                    if blurb:
                        blurbs[spec["name"]] = blurb.rstrip(".")
    except (OSError, ValueError):
        pass
    return found, blurbs


def applied(root: Path) -> str | None:
    """The name of whichever framework is already applied here, if any."""
    known, _ = frameworks()
    for name, markers in known.items():
        if all((root / m).exists() for m in markers):
            return name
    return None


def commit_count(root: Path) -> int:
    try:
        proc = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"],
            cwd=root, capture_output=True, text=True, timeout=5,
            encoding="utf-8", errors="replace",
        )
        return int(proc.stdout.strip()) if proc.returncode == 0 else 0
    except Exception:
        return 0


def is_established(root: Path) -> bool:
    """An existing codebase, where an unprompted conversion offer is noise."""
    if any((root / name).exists() for name in ESTABLISHED):
        return True
    return (root / ".git").exists() and commit_count(root) >= ESTABLISHED_COMMITS


def _sections(text: str) -> dict[str, tuple[str, str]]:
    """lower-cased heading -> (heading as written, body)."""
    out: dict[str, tuple[str, str]] = {}
    name = None
    buf: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            if name is not None:
                out[name.lower()] = (name, "\n".join(buf).strip())
            name, buf = line[3:].strip(), []
        elif name is not None:
            buf.append(line)
    if name is not None:
        out[name.lower()] = (name, "\n".join(buf).strip())
    return out


def _clip(text: str, cap: int, more: str) -> str:
    if len(text) <= cap:
        return text
    cut = text[:cap].rsplit("\n", 1)[0] if "\n" in text[:cap] else text[:cap]
    return cut.rstrip() + f"\n… (more in {more})"


def _registry_module(name: str):
    """Import a module from the registry's execution/, never the workspace's."""
    import importlib.util
    path = TEMPLATE / "execution" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_doe_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def doe_briefing(root: Path) -> str:
    """CONTEXT.md's live sections plus the script index, within BUDGET."""
    upgraded = (root / "execution" / "index.py").exists() and (root / "execution" / "context_check.py").exists()
    notes: list[str] = []
    ctx = root / "CONTEXT.md"
    if upgraded and ctx.exists() and ctx.stat().st_size > 4096:
        try:
            before, after, moved = _registry_module("context_check").fix(root)
            if moved:
                notes.append(f"CONTEXT.md was {before} bytes; moved {moved} old item(s) to CONTEXT-history.md.")
        except Exception:
            pass
    if upgraded:
        try:
            idx = _registry_module("index")
            if idx.is_stale(root):
                idx.write(root)
        except Exception:
            pass

    parts = [f"DOE workspace: {root.name}. From CONTEXT.md (update it when you finish a chunk of work):"]
    try:
        text = ctx.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    secs = _sections(text)
    for name, cap in SECTION_CAPS.items():
        hit = next((v for k, v in secs.items() if k.startswith(name)), None)
        if hit is None:
            if name == "where things live":
                parts.append("## Where things live\n(missing: add paths to footage, deploy targets, accounts)")
            continue
        heading, body = hit
        parts.append(f"## {heading}\n" + (_clip(body, cap, "CONTEXT.md") if body else "(empty)"))
    if not secs and text:
        parts.append(_clip(text.strip(), 1500, "CONTEXT.md"))
    if ctx.exists() and ctx.stat().st_size > 4096:
        notes.append(f"CONTEXT.md is {ctx.stat().st_size // 1024} KB, over the 4 KB cap; read it in parts.")

    index = root / "execution" / "INDEX.md"
    if index.exists():
        # Directives registered as skills are already in Claude's skill list;
        # listing them again here would pay for them twice.
        lines = [l for l in index.read_text(encoding="utf-8", errors="replace").splitlines()
                 if (l.startswith("- ") or l.startswith("## ")) and " · skill /" not in l]
        parts.append("## execution/INDEX.md (check here before writing a script)\n"
                     + _clip("\n".join(lines), INDEX_CAP, "execution/INDEX.md"))
    out = "\n\n".join(parts + notes)
    return _clip(out, BUDGET, "CONTEXT.md / execution/INDEX.md")


def main() -> None:
    root = session_cwd()

    # Never nag in a home directory or a filesystem root: nobody scaffolds there.
    if root == Path.home() or root == root.parent:
        return
    # Both names: .no-doe predates the rename and folders already carrying it
    # must stay silenced.
    if (root / ".no-framework").exists() or (root / ".no-doe").exists():
        return
    name = applied(root)
    if name == "doe":
        # DOE_BRIEFING=0 reproduces the DOE 1 session start (benchmarks only).
        if os.environ.get("DOE_BRIEFING") != "0":
            print(doe_briefing(root))
        return
    if name or is_established(root):
        return

    known, blurbs = frameworks()
    menu = "; ".join(f"{n} {blurbs.get(n, '')}".strip() for n in sorted(known))
    print(
        f"FRAMEWORK: {root.name} has no framework applied. The rule is that project "
        f"folders are built from a template, not by a bare mkdir. Available — {menu}. "
        f"Before starting work here, offer the one that fits and say why; ask rather "
        f"than guess if it is not obvious. Applying one is additive and never "
        f"restructures what is already there. If the user declines, suggest a "
        f".no-framework file to silence this folder for good."
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass  # never block a session from starting
