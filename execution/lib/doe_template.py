"""Template-side machinery shared by init_here, new_workspace, addon and upgrade.

Never copied into a workspace. Stdlib only, so it runs before anything exists.

The safety rule everything here enforces: a workspace file is replaced or
removed only when its bytes match some version of that path that the template
itself once shipped (any commit in this repo's history). A file that matches
nothing was edited by someone, and is left exactly as it is.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent.parent
ADDONS_DIR = TEMPLATE / "addons"
CACHE = TEMPLATE / ".tmp" / "upgrade" / "past_blobs.json"

# Workspace path -> other template paths whose past versions also count, because
# an older init_here copied CLAUDE.md under these names, or a rename happened.
ALIASES = {
    "AGENTS.md": ["CLAUDE.md", "AGENTS.md"],
    "GEMINI.md": ["CLAUDE.md", "GEMINI.md"],
}


# --- manifests ---------------------------------------------------------------

def core() -> dict:
    return json.loads((ADDONS_DIR / "core.json").read_text(encoding="utf-8"))


def addon(name: str) -> dict:
    path = ADDONS_DIR / f"{name}.json"
    if not path.is_file() or name in ("core", "devs"):
        raise KeyError(name)
    return json.loads(path.read_text(encoding="utf-8"))


def addon_names(include_hidden: bool = False) -> list[str]:
    out = []
    for p in sorted(ADDONS_DIR.glob("*.json")):
        if p.stem == "core":
            continue
        spec = json.loads(p.read_text(encoding="utf-8"))
        if "files" not in spec:  # devs.json and other settings files are not add-ons
            continue
        if include_hidden or not spec.get("hidden"):
            out.append(p.stem)
    return out


def core_paths() -> dict[str, str]:
    """Workspace path -> template source path, for every core file."""
    c = core()
    out = {f: f for f in c["files"]}
    out.update(c.get("copies", {}))
    return out


def addon_paths(name: str) -> dict[str, str]:
    return {f: f for f in addon(name)["files"]}


def with_requires(names: list[str]) -> list[str]:
    """Add-ons plus everything they require, dependencies first."""
    out: list[str] = []

    def visit(n: str) -> None:
        for dep in addon(n).get("requires", []):
            visit(dep)
        if n not in out:
            out.append(n)

    for n in names:
        visit(n)
    return out


# --- hashing -------------------------------------------------------------------

def blob_sha(data: bytes) -> str:
    """Git's blob id for these bytes, so it compares directly with history."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=TEMPLATE, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def head_sha() -> str:
    return _git("rev-parse", "HEAD").strip()


def past_blobs() -> dict[str, set[str]]:
    """Every blob id each path has had in any commit of the template."""
    head = head_sha()
    if CACHE.exists():
        try:
            cached = json.loads(CACHE.read_text())
            if cached.get("head") == head:
                return {k: set(v) for k, v in cached["paths"].items()}
        except (OSError, ValueError):
            pass
    paths: dict[str, set[str]] = {}
    for commit in _git("rev-list", "--all").split():
        for line in _git("ls-tree", "-r", commit).splitlines():
            meta, _, path = line.partition("\t")
            parts = meta.split()
            if len(parts) == 3 and parts[1] == "blob":
                paths.setdefault(path, set()).add(parts[2])
    # A symlink blob is just its target's name; a resolved copy of it is the
    # target's content, which the alias table covers.
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps({"head": head, "paths": {k: sorted(v) for k, v in paths.items()}}))
    return paths


def _normalise(rel: str, data: bytes) -> list[bytes]:
    """The byte variants a template file can legitimately have on disk."""
    variants = [data]
    if b"\r\n" in data:
        variants.append(data.replace(b"\r\n", b"\n"))
    if rel in ("CLAUDE.md", "AGENTS.md", "GEMINI.md", "DOE.md"):
        # /Users/tfs/shared/context-backfill-commit.sh appended the CONTEXT.md
        # rule to every workspace's CLAUDE.md. A fleet script, not a person, and
        # the text is the template's own; the new CLAUDE.md carries the rule.
        # Matched byte-for-byte (addons/known-edits/), so text anyone added
        # after it still counts as an edit.
        block = (ADDONS_DIR / "known-edits" / "context-backfill-block.bin").read_bytes()
        for v in list(variants):
            if v.endswith(block):
                variants += [v[: -len(block)], v[: -len(block)] + b"\n"]
    if rel == ".vscode/settings.json":
        # bootstrap.py spliced the workspace's absolute marker path in here.
        # Every absolute copy of the marker path, Mac or Windows (bootstrap's
        # str.replace also rewrote the comment that names the placeholder).
        variants += [re.sub(rb'(?<=[\s"])(?:[A-Za-z]:\\\\|/)[^\s"]*?\.open-claude-on-first-launch', b'__MARKER_PATH__', v)
                     for v in list(variants)]
    return variants


def is_template_version(rel: str, path: Path, blobs: dict[str, set[str]]) -> bool:
    """True when the file's bytes equal something the template once shipped."""
    try:
        data = path.read_bytes() if not path.is_symlink() else os.readlink(path).encode()
    except OSError:
        return False
    known: set[str] = set()
    for alias in ALIASES.get(rel, [rel]):
        known |= blobs.get(alias, set())
        current = TEMPLATE / alias
        if current.is_file():  # the version being shipped now, committed or not
            known.add(blob_sha(current.resolve().read_bytes()))
    if path.is_symlink():
        return blob_sha(data) in known or os.readlink(path) == "CLAUDE.md"
    return any(blob_sha(v) in known for v in _normalise(rel, data))


def source_bytes(src_rel: str) -> bytes:
    return (TEMPLATE / src_rel).resolve().read_bytes()


# --- file operations ---------------------------------------------------------

def plan_install(ws: Path, dst_rel: str, src_rel: str, blobs: dict) -> str:
    """What installing one file would do: add | replace | same | edited."""
    dst = ws / dst_rel
    if not dst.exists() and not dst.is_symlink():
        return "add"
    if dst_rel in core().get("seed_once", []):
        return "same"
    new = source_bytes(src_rel)
    if not dst.is_symlink() and dst.read_bytes() == new:
        return "same"
    return "replace" if is_template_version(dst_rel, dst, blobs) else "edited"


def do_install(ws: Path, dst_rel: str, src_rel: str, action: str) -> None:
    if action not in ("add", "replace"):
        return
    dst = ws / dst_rel
    if dst.is_symlink():
        dst.unlink()
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile((TEMPLATE / src_rel).resolve(), dst)
    if os.access(TEMPLATE / src_rel, os.X_OK):
        dst.chmod(0o755)


def plan_remove(ws: Path, rel: str, blobs: dict) -> str:
    """What removing one file would do: remove | absent | edited."""
    p = ws / rel
    if not p.exists() and not p.is_symlink():
        return "absent"
    return "remove" if is_template_version(rel, p, blobs) else "edited"


def do_remove(ws: Path, rel: str) -> None:
    p = ws / rel
    p.unlink()
    # Tidy directories the template made and that are now empty.
    parent = p.parent
    while parent != ws and parent.is_dir() and not any(parent.iterdir()):
        parent.rmdir()
        parent = parent.parent


# --- workspace state ---------------------------------------------------------

def is_doe(ws: Path) -> bool:
    return (ws / "directives").is_dir() and (ws / "execution" / "config.py").is_file()


def read_state(ws: Path) -> dict:
    p = ws / ".doe.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {"framework": "doe", "version": 2, "addons": []}


def write_state(ws: Path, addons: list[str]) -> None:
    state = read_state(ws)
    state.update({"framework": "doe", "version": 2, "template": head_sha()[:12],
                  "addons": sorted(set(addons))})
    (ws / ".doe.json").write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def addon_present(ws: Path, name: str) -> bool:
    """On when the state file says so, or (pre-DOE 2) its files are all there."""
    if name in read_state(ws).get("addons", []):
        return True
    files = addon(name)["files"]
    return bool(files) and all((ws / f).exists() for f in files if not f.startswith("docs/"))


def merge_gitignore(ws: Path) -> int:
    wanted = [l.rstrip() for l in (TEMPLATE / ".gitignore").read_text(encoding="utf-8").splitlines()]
    dst = ws / ".gitignore"
    if not dst.exists():
        dst.write_text("\n".join(wanted) + "\n", encoding="utf-8")
        return len([l for l in wanted if l and not l.startswith("#")])
    have = {l.strip() for l in dst.read_text(encoding="utf-8").splitlines()}
    missing = [l for l in wanted if l.strip() and not l.startswith("#") and l.strip() not in have]
    if missing:
        with dst.open("a", encoding="utf-8") as fh:
            fh.write("\n# --- added by DOE ---\n" + "\n".join(missing) + "\n")
    return len(missing)


def arm_first_launch(ws: Path) -> None:
    """Marker that makes VS Code open a Claude tab on this workspace's first launch."""
    vs = ws / ".vscode"
    settings = vs / "settings.json"
    if not settings.exists():
        return
    marker = vs / ".open-claude-on-first-launch"
    text = settings.read_text(encoding="utf-8")
    if "__MARKER_PATH__" in text:
        marker.write_text("Deleted automatically the first time this workspace opens.\n")
        settings.write_text(text.replace("__MARKER_PATH__", json.dumps(str(marker))[1:-1]), encoding="utf-8")


# --- .env ----------------------------------------------------------------------

def free_port(start: int = 8787, stop: int = 8850) -> int:
    taken: set[int] = set()
    if shutil.which("tailscale"):
        try:
            out = subprocess.run(["tailscale", "funnel", "status"], capture_output=True,
                                 text=True, timeout=15).stdout
            taken = {int(p) for p in re.findall(r"127\.0\.0\.1:(\d+)", out)}
        except (OSError, subprocess.SubprocessError):
            pass
    for ws_env in TEMPLATE.parent.glob("*/.env"):
        m = re.search(r"^WEBHOOK_PORT=(\d+)", ws_env.read_text(errors="replace"), re.M) if ws_env.is_file() else None
        if m:
            taken.add(int(m.group(1)))
    for port in range(start, stop):
        if port in taken:
            continue
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("no free port")


def ensure_env(ws: Path, wanted: dict[str, str]) -> list[str]:
    """Append keys that are missing from .env. Never changes an existing value."""
    path = ws / ".env"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    added = []
    for key, default in wanted.items():
        if re.search(rf"^{re.escape(key)}=", text, re.M):
            continue
        value = {"@token": lambda: secrets.token_urlsafe(32), "@port": lambda: str(free_port())}.get(
            default, lambda: default)()
        text += ("" if text.endswith("\n") or not text else "\n") + f"{key}={value}\n"
        added.append(key)
    if added:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)
    return added


# --- applying the core -----------------------------------------------------------

def apply_core(ws: Path, dry: bool = False, blobs: dict | None = None) -> list[tuple[str, str]]:
    """Install or refresh the DOE core in ws. Returns [(action, path)].

    Never overwrites an edited file. If the folder already had its own
    CLAUDE.md, DOE's rules land in DOE.md instead, so they are not lost.
    """
    if blobs is None:
        blobs = past_blobs() if any((ws / p).exists() for p in core_paths()) else {}
    rows = []
    for dst, src in core_paths().items():
        action = plan_install(ws, dst, src, blobs)
        rows.append((action, dst))
        if not dry:
            do_install(ws, dst, src, action)
    if not dry:
        if ("edited", "CLAUDE.md") in rows and not (ws / "DOE.md").exists():
            shutil.copyfile(TEMPLATE / "CLAUDE.md", ws / "DOE.md")
            rows.append(("add", "DOE.md"))
        merge_gitignore(ws)
        (ws / ".tmp").mkdir(exist_ok=True)
        arm_first_launch(ws)
        write_state(ws, [n for n in addon_names(include_hidden=True) if addon_present(ws, n)])
        import importlib.util
        spec = importlib.util.spec_from_file_location("_doe_index", TEMPLATE / "execution" / "index.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.write(ws)
    return rows
