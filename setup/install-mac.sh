#!/bin/sh
# Machine setup for DOE 2 on the Mac mini. Idempotent; run after pulling the registry.
#
#   sh setup/install-mac.sh
#
# 1. `timeout`: macOS has none, and 39 commands in Nov-Dec chats silently never
#    ran because of it. Installed into Homebrew's bin, which is on every
#    account's PATH (Evan's and Carter's).
# 2. uv: needed for scripts with a PEP 723 header. Checked, not installed.
# 3. The SessionStart hook: hooks/framework-guard.py is the source of truth;
#    /Users/tfs/shared/framework-guard.py is the copy settings.json runs.
set -eu
HERE="$(cd "$(dirname "$0")/.." && pwd)"
BREW_BIN=/opt/homebrew/bin

# Prefer real GNU timeout when coreutils is installed; otherwise the stdlib
# shim in setup/timeout (same exit codes). brew install hung on this disk
# (99% full) on 2026-12-04, so the shim is the default path.
if [ -x "$BREW_BIN/gtimeout" ]; then
  ln -sfn gtimeout "$BREW_BIN/timeout"
else
  if [ -e "$BREW_BIN/timeout" ] && ! [ -L "$BREW_BIN/timeout" ] && ! grep -q "DOE shim" "$BREW_BIN/timeout"; then
    echo "refusing: $BREW_BIN/timeout exists and is not ours"; exit 1
  fi
  rm -f "$BREW_BIN/timeout"
  cp "$HERE/setup/timeout" "$BREW_BIN/timeout"
  chmod 755 "$BREW_BIN/timeout"
fi
rc=0; "$BREW_BIN/timeout" 2 sleep 5 || rc=$?
echo "timeout: $BREW_BIN/timeout (timeout 2 sleep 5 exited $rc; 124 expected)"

if [ -x "$BREW_BIN/uv" ]; then echo "uv: $("$BREW_BIN/uv" --version)"; else echo "uv: MISSING - brew install uv"; fi

if [ -d /Users/tfs/shared ]; then
  cp "$HERE/hooks/framework-guard.py" /Users/tfs/shared/framework-guard.py
  echo "hook: installed /Users/tfs/shared/framework-guard.py"
fi

# 4. The recipe-offer Stop hook (hooks/recipe-offer.py). Registered once in
#    this account's settings.json; a backup is written before any change.
if [ -d /Users/tfs/shared ]; then
  cp "$HERE/hooks/recipe-offer.py" /Users/tfs/shared/recipe-offer.py
  mkdir -p /Users/Shared/crucible/hooks && cp "$HERE/hooks/recipe-offer.py" /Users/Shared/crucible/hooks/recipe-offer.py   # teammates cannot read ~tfs
  python3 - "$HOME/.claude/settings.json" <<'PY'
import json, shutil, sys, time
path = sys.argv[1]
data = json.load(open(path))
stop = data.setdefault("hooks", {}).setdefault("Stop", [])
cmd = "python3 /Users/tfs/shared/recipe-offer.py"
if any(h.get("command") == cmd for g in stop for h in g.get("hooks", [])):
    print("hook: recipe-offer already registered")
else:
    shutil.copy2(path, f"{path}.bak-doe2-{time.strftime('%Y%m%d-%H%M%S')}")
    stop.append({"hooks": [{"type": "command", "command": cmd, "timeout": 10}]})
    tmp = path + ".tmp"
    json.dump(data, open(tmp, "w"), indent=2)
    open(tmp, "a").write("\n")
    import os; os.replace(tmp, path)
    print("hook: registered recipe-offer under hooks.Stop")
PY
fi
