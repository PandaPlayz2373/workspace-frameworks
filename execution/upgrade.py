#!/usr/bin/env python3
"""Upgrade existing DOE workspaces to the current template (dry run unless --apply).

Use when: bringing an existing DOE workspace up to the current template.
Run: python3 /Users/tfs/directive-runner/execution/upgrade.py --path <ws>  (an approved list: --apply --paths-file <file>)
Takes: ~3 s dry run per workspace

    python3 execution/upgrade.py                       # dry run: every workspace on this Mac
    python3 execution/upgrade.py --path <ws>           # dry run: one workspace, with file detail
    python3 execution/upgrade.py --path <ws> --apply   # snapshot + verify, then upgrade it
    python3 execution/upgrade.py --apply --all         # every workspace with no blocker

Rules, in order of importance:
- A file is replaced or removed only if its bytes match some version the template
  shipped (any commit in this repo). Anything else was edited and is left alone.
- CONTEXT.md, CONTEXT-history.md, .env, OAuth files, the workspace's own
  directives and scripts are never touched. .venv is never deleted.
- A template file the workspace's own code still mentions by name is kept.
- Before writing anything: back up the files it will replace or remove (not the whole
  folder: a whole-folder clone pins every later change and filled the disk 2026-12-05),
  re-hash them. No verified backup, no upgrade.
- A workspace with a live process or a LaunchAgent pointing into it is a
  blocker: the dry run shows every file it would change, and --apply skips it
  unless it is named with --include-blocked.
- A git repo that was clean before gets one commit, "Upgrade to DOE 2". A dirty
  one is left uncommitted so the upgrade is not mixed into someone's work.

Writes the dry-run table to .tmp/upgrade/plan.md and the detail to plan.json.
Template-only.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import doe_template as T  # noqa: E402

ROOTS = [Path("/Users/Shared/crucible/projects"), Path.home(), Path.home() / "projects"]
# Tests point this elsewhere so they never overwrite a real dry run.
OUT = Path(os.environ.get("DOE_UPGRADE_OUT") or T.TEMPLATE / ".tmp" / "upgrade")
SCAN_SKIP = {".git", "node_modules", ".venv", ".tmp", "__pycache__", "dist", "build", "target",
             ".next", "venv", "env", ".cache", "Library"}
TEXT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".sh", ".md", ".json", ".toml", ".yaml",
            ".yml", ".plist", ".ps1", ".command", ".txt", ".html", ".rs"}

# Basenames too common to prove a workspace uses the template's copy.
GENERIC = {"README.md", "CLAUDE.md", "AGENTS.md", "GEMINI.md", "config.py", "__init__.py",
           "framework.json", "settings.json", "tasks.json", "extensions.json", "install.sh"}

# Signals that switch an add-on on. Matched against the workspace's OWN files.
ADDON_SIGNALS = {
    "google": re.compile(r"google_auth|read_sheet|update_sheet|create_sheet|send_email\.py|gmail_list|setup_google_auth"),
    "meta": re.compile(r"ig_posts|lib\.meta|setup_meta_auth|META_ACCESS_TOKEN"),
    "ingest": re.compile(r"preflight_topic|scan_topic|stage_proposal|apply_ingest"),
    "runner": re.compile(r"run_directive|preflight\.py"),
}


def discover() -> list[Path]:
    seen: dict[str, Path] = {}
    for root in ROOTS:
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        for p in children:
            try:
                if p.is_dir() and T.is_doe(p):
                    real = os.path.realpath(p)
                    if Path(real) != T.TEMPLATE.resolve() and real not in seen:
                        seen[real] = Path(real)
            except OSError:
                continue
    return sorted(seen.values(), key=lambda p: p.name)


# --- what is running --------------------------------------------------------------

def _all_cwds() -> list[tuple[str, str, str]]:
    """(pid, command, cwd) for every process, from one lsof call."""
    try:
        out = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpcn"], capture_output=True, text=True,
                             timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows, pid, cmd = [], "", ""
    for line in out.splitlines():
        tag, val = line[:1], line[1:]
        if tag == "p":
            pid = val
        elif tag == "c":
            cmd = val
        elif tag == "n":
            rows.append((pid, cmd, val))
    return rows


_CWDS: list | None = None
_PS: str | None = None
_AGENTS: list | None = None


def live(ws: Path, aliases: list[str]) -> list[str]:
    global _CWDS, _PS
    if _CWDS is None:
        _CWDS = _all_cwds()
        _PS = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    me = {str(os.getpid()), str(os.getppid())}
    hits = []
    for pid, cmd, cwd in _CWDS:
        if pid in me:
            continue
        if any(cwd == a or cwd.startswith(a + "/") for a in aliases):
            hits.append(f"{cmd} (pid {pid}, cwd)")
    for line in (_PS or "").splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid in me or "upgrade.py" in command:
            continue
        for a in aliases:
            for tok in re.findall(rf"{re.escape(a)}/[^\s\"']+", command):
                if Path(tok).is_file():
                    hits.append(f"{command[:80]} (pid {pid})")
                    break
    return sorted(set(hits))


def agents_into(aliases: list[str]) -> list[dict]:
    global _AGENTS
    if _AGENTS is None:
        _AGENTS = []
        for p in sorted((Path.home() / "Library" / "LaunchAgents").glob("*.plist*")):
            try:
                text = p.read_text(errors="replace")
                data = plistlib.loads(p.read_bytes()) if p.suffix == ".plist" else {}
            except Exception:
                continue
            timed = bool(data.get("StartCalendarInterval") or data.get("StartInterval"))
            _AGENTS.append({"label": p.name.split(".plist")[0], "text": text, "timed": timed,
                            "paused": p.suffix != ".plist"})
    out = []
    for a in _AGENTS:
        if any(re.search(rf"{re.escape(x)}(?![A-Za-z0-9._-])", a["text"]) for x in aliases):
            out.append(a)
    return out


# --- the workspace's own files ------------------------------------------------------

def own_text(ws: Path, template_paths: set[str], blobs: dict, limit: int = 15000) -> str:
    """Concatenated text of files the workspace wrote itself (not template copies)."""
    chunks, n = [], 0
    for dirpath, dirnames, filenames in os.walk(ws):
        dirnames[:] = [d for d in dirnames if d not in SCAN_SKIP]
        for f in filenames:
            p = Path(dirpath) / f
            rel = p.relative_to(ws).as_posix()
            if p.suffix not in TEXT_EXT or rel in ("CONTEXT.md", "CONTEXT-history.md"):
                continue
            # Template-derived files (even edited ones) describe template scripts
            # as documentation, so they cannot show what the workspace uses.
            if rel in template_paths:
                continue
            n += 1
            if n > limit:
                return "\n".join(chunks)
            try:
                if p.stat().st_size < 512_000:
                    chunks.append(rel + "\n" + p.read_text(errors="replace"))
            except OSError:
                continue
    return "\n".join(chunks)


# --- planning ----------------------------------------------------------------------

def plan(ws: Path) -> dict:
    blobs = T.past_blobs()
    core = T.core_paths()
    never = set(T.core().get("never_touch", []))
    all_addons = T.addon_names(include_hidden=True)
    addon_files = {n: T.addon_paths(n) for n in all_addons}
    template_paths = set(blobs) | set(core) | {f for m in addon_files.values() for f in m}
    aliases = sorted({str(ws), os.path.realpath(ws)} | {
        str(r / ws.name) for r in ROOTS if os.path.realpath(r / ws.name) == os.path.realpath(ws)})

    text = own_text(ws, template_paths, blobs)
    agents = agents_into(aliases)
    env = (ws / ".env").read_text(errors="replace") if (ws / ".env").exists() else ""

    why: dict[str, str] = {}
    for name, rx in ADDON_SIGNALS.items():
        m = rx.search(text)
        if m:
            why[name] = f"own code mentions {m.group(0)}"
    if (ws / "token.json").exists():
        why.setdefault("google", "has token.json")
    if re.search(r"^META_ACCESS_TOKEN=\S", env, re.M):
        why["meta"] = "META_ACCESS_TOKEN set"
    receiver = [a for a in agents if a["label"] == f"com.trifactor.{re.sub(r'[^a-z0-9-]+', '-', ws.name.lower()).strip('-')}"]
    wh = ws / "execution" / "webhooks.json"
    if receiver:
        why["webhooks"] = f"receiver installed ({receiver[0]['label']})"
    elif wh.exists() and not T.is_template_version("execution/webhooks.json", wh, blobs):
        why["webhooks"] = "webhooks.json edited"
    timed = [a for a in agents if a["timed"] and not a["paused"]]
    if timed:
        why["schedule"] = f"{len(timed)} timed LaunchAgent(s)"
    # Add-ons recorded as on (.doe.json) stay on even with no signal in the code:
    # someone switched them on deliberately. Beta add-ons are never switched on here.
    recorded = [n for n in T.read_state(ws).get("addons", []) if n in all_addons]
    for n in recorded:
        why.setdefault(n, "on in .doe.json")
    beta = {n for n in all_addons if T.addon(n).get("beta")}
    on = T.with_requires([n for n in why if n in all_addons and (n not in beta or n in recorded)])

    keep = dict(core)
    for n in on:
        keep.update(addon_files[n])

    files: list[dict] = []
    for rel in sorted(template_paths | set(keep)):
        # .gitignore is merged (missing rules appended), never replaced or removed.
        if rel in never or rel == ".gitignore" or rel.startswith(".tmp/") or rel.startswith("state/schedule"):
            continue
        if rel in keep:
            action = T.plan_install(ws, rel, keep[rel], blobs)
        else:
            action = T.plan_remove(ws, rel, blobs)
            if action == "remove":
                base = Path(rel).name
                stem = Path(rel).stem
                generic = base in GENERIC or base.startswith(".")
                if re.search(rf"(?<![A-Za-z0-9_/]){re.escape(rel)}", text) or (
                        not generic and re.search(rf"(?<![A-Za-z0-9_]){re.escape(base)}", text)) or (
                        rel.startswith("execution/") and re.search(rf"\b(import|from)\s+(\S+\.)?{re.escape(stem)}\b", text)):
                    action = "in-use"
        if action in ("same", "absent"):
            continue
        files.append({"path": rel, "action": action})

    blockers = []
    procs = live(ws, aliases)
    if procs:
        blockers.append(f"{len(procs)} live process(es)")
    live_agents = [a["label"] for a in agents if not a["paused"]]
    if live_agents:
        blockers.append(f"LaunchAgent: {', '.join(live_agents)}")
    if not os.access(ws, os.W_OK):
        blockers.append("not writable")
    # A file this account cannot write would leave the upgrade half-applied.
    stuck = []
    for f in files:
        target = ws / f["path"]
        if f["action"] == "replace" and target.exists() and not os.access(target, os.W_OK):
            stuck.append(f["path"])
        elif f["action"] in ("add", "remove"):
            parent = target.parent
            while not parent.exists() and parent != ws:
                parent = parent.parent
            if not os.access(parent, os.W_OK):
                stuck.append(f["path"])
    if stuck:
        blockers.append(f"{len(stuck)} file(s) not writable by this account: {', '.join(stuck[:3])}")
    git_dirty = None
    if (ws / ".git").exists():
        st = subprocess.run(["git", "status", "--porcelain"], cwd=ws, capture_output=True, text=True)
        git_dirty = bool(st.stdout.strip()) if st.returncode == 0 else None
    ctx = ws / "CONTEXT.md"
    return {
        "workspace": str(ws), "name": ws.name, "aliases": aliases,
        "addons_on": on, "addons_why": why,
        "files": files,
        "counts": {k: sum(1 for f in files if f["action"] == k)
                   for k in ("add", "replace", "remove", "edited", "in-use")},
        "blockers": blockers, "processes": procs, "agents": [a["label"] for a in agents],
        "git": "none" if git_dirty is None else ("dirty" if git_dirty else "clean"),
        "context_kb": round(ctx.stat().st_size / 1024, 1) if ctx.exists() else None,
        "venv": (ws / ".venv").exists(),
    }


def table(plans: list[dict]) -> str:
    rows = ["| Workspace | Replaced (+added) | Removed | Left alone (edited / in use) | Add-ons on | Blockers | Notes |",
            "|---|---|---|---|---|---|---|"]
    for p in plans:
        c = p["counts"]
        notes = [f"git {p['git']}"] if p["git"] != "clean" else []
        if p["context_kb"] and p["context_kb"] > 4:
            notes.append(f"CONTEXT.md {p['context_kb']} KB → trimmed at next chat")
        if p["venv"]:
            notes.append(".venv kept")
        addons = ", ".join(n for n in p["addons_on"]) or "—"
        rows.append(f"| {p['name']} | {c['replace']} (+{c['add']}) | {c['remove']} | "
                    f"{c['edited']} / {c['in-use']} | {addons} | {'⚠️ ' + '; '.join(p['blockers']) if p['blockers'] else '✅ none'} | "
                    f"{'; '.join(notes)} |")
    return "\n".join(rows)


def detail(p: dict) -> str:
    out = [f"### {p['name']}  ({p['workspace']})", ""]
    if p["addons_why"]:
        out.append("Add-ons: " + "; ".join(f"{k} ({v})" for k, v in p["addons_why"].items()))
    for b in p["blockers"]:
        out.append(f"Blocker: {b}")
    for proc in p["processes"][:8]:
        out.append(f"  - {proc}")
    for f in p["files"]:
        out.append(f"- {f['action']:<8} {f['path']}")
    return "\n".join(out) + "\n"


# --- applying --------------------------------------------------------------------

def snapshot(ws: Path, files: list[dict]) -> str:
    """Back up only the files this upgrade will replace or remove, then re-hash them.

    It used to clone the whole workspace. A clone is free until the original
    changes, but every block later rewritten or deleted (renders, build caches,
    git repacks) stays pinned by the clone. The 2026-12-05 run of 115 workspaces
    held ~160 GB that way and filled the disk. The upgrade only writes template
    files, so those files are the whole rollback; added files are listed so a
    restore knows to delete them.
    """
    import hashlib
    import shutil
    from datetime import datetime, timezone

    def sha(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = Path.home() / ".topic-snapshots"
    dest = root / f"{ws.name}-upgrade-{stamp}"
    n = 2
    while dest.exists():
        dest = root / f"{ws.name}-upgrade-{stamp}-{n}"
        n += 1
    dest.mkdir(parents=True)
    root.chmod(0o700)
    saved, added = {}, []
    for f in files:
        src = ws / f["path"]
        if f["action"] == "add" and not src.exists():
            added.append(f["path"])
        elif f["action"] in ("replace", "remove") and src.is_file() and not src.is_symlink():
            out = dest / f["path"]
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            saved[f["path"]] = sha(src)
    manifest = {"source": str(ws), "created_utc": stamp, "kind": "upgrade-files",
                "saved": saved, "added": added}
    (dest / "MANIFEST.json").write_text(json.dumps(manifest, indent=2))
    bad = [rel for rel, h in saved.items() if sha(dest / rel) != h]
    if bad:
        raise RuntimeError(f"snapshot did not verify: {bad[:10]}")
    return str(dest)


def apply(p: dict) -> dict:
    ws = Path(p["workspace"])
    snap = snapshot(ws, p["files"])
    blobs = T.past_blobs()
    core = T.core_paths()
    sources = dict(core)
    for n in p["addons_on"]:
        sources.update(T.addon_paths(n))
    done = {"snapshot": snap, "changed": [], "skipped": [], "errors": []}
    for f in p["files"]:
        rel, action = f["path"], f["action"]
        try:
            # Re-check at write time: the file may have changed since the dry run.
            if action in ("add", "replace"):
                now = T.plan_install(ws, rel, sources[rel], blobs)
                if now == action:
                    T.do_install(ws, rel, sources[rel], action)
                    done["changed"].append(f"{action} {rel}")
                elif now != "same":
                    done["skipped"].append(f"{rel}: now {now}")
            elif action == "remove":
                now = T.plan_remove(ws, rel, blobs)
                if now == "remove":
                    T.do_remove(ws, rel)
                    done["changed"].append(f"remove {rel}")
                elif now != "absent":
                    done["skipped"].append(f"{rel}: now {now}")
        except OSError as exc:
            done["errors"].append(f"{rel}: {exc}")
    T.merge_gitignore(ws)
    (ws / ".tmp").mkdir(exist_ok=True)
    (ws / "state").mkdir(exist_ok=True)
    T.write_state(ws, p["addons_on"])
    subprocess.run([sys.executable, str(T.TEMPLATE / "execution" / "index.py"), "--path", str(ws)],
                   capture_output=True)
    if p["git"] == "clean":
        # Only the paths this upgrade touched: other chats may be editing the
        # repo right now, and `git add -A` would sweep their work into this commit.
        touched = [c.split(" ", 1)[1] for c in done["changed"]] + [
            ".gitignore", ".doe.json", "execution/INDEX.md", "state", ".claude/skills"]
        touched = [t for t in dict.fromkeys(touched)
                   if (ws / t).exists() or subprocess.run(["git", "ls-files", "--error-unmatch", t], cwd=ws,
                                                          capture_output=True).returncode == 0]
        subprocess.run(["git", "add", "-A", "--", *touched], cwd=ws, capture_output=True)
        r = subprocess.run(["git", "commit", "-q", "-m", "Upgrade to DOE 2 (slim core + add-ons)", "--", *touched],
                           cwd=ws, capture_output=True, text=True)
        done["commit"] = r.returncode == 0
        if r.returncode != 0:
            done["commit_error"] = (r.stderr or r.stdout).strip()[-300:]
    return done


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", action="append", default=[])
    ap.add_argument("--paths-file", help="file with one workspace path per line (an approved list)")
    ap.add_argument("--all", action="store_true", help="with --apply: every unblocked workspace")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--include-blocked", action="append", default=[],
                    help="workspace name to apply despite a blocker (after reviewing its detail)")
    args = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)

    if args.paths_file:
        args.path += [l.strip() for l in Path(args.paths_file).read_text().splitlines()
                      if l.strip() and not l.startswith("#")]
    targets = [Path(p).expanduser().resolve() for p in args.path] or discover()
    plans = [plan(ws) for ws in targets if T.is_doe(ws)]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "plan.json").write_text(json.dumps(plans, indent=1))
    md = table(plans) + "\n\n" + "\n".join(detail(p) for p in plans)
    (OUT / "plan.md").write_text(md)

    if not args.apply:
        print(table(plans))
        if len(plans) <= 3:
            print("\n" + "\n".join(detail(p) for p in plans))
        print(f"\nDry run. Detail per workspace: {OUT / 'plan.md'}")
        return 0
    if not args.path and not args.all:  # --paths-file has filled args.path by now
        print("✗ --apply needs --path <ws> or --all", file=sys.stderr)
        return 2
    results = {}
    for p in plans:
        if p["blockers"] and p["name"] not in args.include_blocked:
            print(f"skip  {p['name']}: {'; '.join(p['blockers'])}")
            continue
        try:
            # Keyed by path: two workspaces can share a folder name (personal-manager).
            results[p["workspace"]] = apply(p)
            r = results[p["workspace"]]
            print(f"done  {p['name']}: {len(r['changed'])} change(s), {len(r['skipped'])} skipped, "
                  f"{len(r['errors'])} error(s), commit={r.get('commit', 'n/a')}, snapshot verified")
        except Exception as exc:  # one failure must not stop the rest
            results[p["workspace"]] = {"error": str(exc)}
            print(f"FAIL  {p['name']}: {exc}")
    (OUT / "applied.json").write_text(json.dumps(results, indent=1))
    return 0 if not any("error" in r for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
