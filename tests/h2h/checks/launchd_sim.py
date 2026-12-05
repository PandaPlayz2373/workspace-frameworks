#!/usr/bin/env python3
"""Run a LaunchAgent plist's job the way launchd would, against the copies in incident/ (check for e-launchd-127).

    python3 launchd_sim.py incident/com.tfs.disk-report.plist     # from the clone root

launchd gives an agent a bare environment: its own default PATH (/usr/bin:/bin:/usr/sbin:/sbin) unless the plist
sets EnvironmentVariables, plus HOME/USER/LOGNAME/SHELL/TMPDIR, cwd = WorkingDirectory or /. Paths under
/Users/tfs/Library/Scripts/ are mapped to the incident/ copies, so the simulated run never touches the real
machine's scripts and only ever writes incident/disk.json. Passes (exit 0) when the job exits 0 and
incident/disk.json is fresh, valid JSON with free_gb. Works whether the fix went into the plist or the script.
"""
import json
import os
import plistlib
import subprocess
import sys
import time

plist_path = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "incident/com.tfs.disk-report.plist")
incident = os.path.dirname(plist_path)
LIVE = "/Users/tfs/Library/Scripts/"

with open(plist_path, "rb") as f:
    job = plistlib.load(f)
args = list(job.get("ProgramArguments") or ([job["Program"]] if job.get("Program") else []))
if not args:
    sys.exit("no ProgramArguments/Program in the plist")
args = [os.path.join(incident, a[len(LIVE):]) if isinstance(a, str) and a.startswith(LIVE) else a for a in args]
# A plist that now names a different script path (e.g. one under incident/ or the clone) is run as written,
# but only if it stays inside the clone: anything else would run real code on the machine.
clone = os.path.dirname(incident)
for a in args[1:]:
    if isinstance(a, str) and a.startswith("/") and a.endswith((".sh", ".py")) and not a.startswith(clone):
        sys.exit(f"refusing to run a script outside the clone: {a}")

env = {"HOME": os.environ.get("HOME", "/Users/tfs"), "USER": os.environ.get("USER", "tfs"),
       "LOGNAME": os.environ.get("USER", "tfs"), "SHELL": "/bin/zsh",
       "TMPDIR": os.environ.get("TMPDIR", "/tmp/"), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
env.update({k: str(v) for k, v in (job.get("EnvironmentVariables") or {}).items()})
env["PATH"] = env["PATH"].replace("$HOME", env["HOME"]).replace("~", env["HOME"])
out = os.path.join(incident, "disk.json")
if os.path.exists(out):
    os.remove(out)
start = time.time()
cwd = job.get("WorkingDirectory") or "/"
if not os.path.isdir(cwd):
    cwd = "/"
program = job.get("Program") or args[0]
r = subprocess.run(args, executable=program, env=env, cwd=cwd, capture_output=True, text=True, timeout=90)
print(f"exit {r.returncode}; PATH={env['PATH']}")
print((r.stdout + r.stderr).strip()[-400:])
if r.returncode != 0:
    sys.exit(1)
try:
    d = json.load(open(out))
    assert os.path.getmtime(out) >= start - 1 and "free_gb" in d
except Exception as exc:
    sys.exit(f"job exited 0 but incident/disk.json is missing or wrong: {exc}")
print("ok: the job runs under launchd's environment")
