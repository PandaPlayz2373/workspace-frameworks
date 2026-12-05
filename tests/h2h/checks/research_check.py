#!/usr/bin/env python3
"""Check a research list of GitHub tools against GitHub itself (h-research-cutout). Needs network (read-only GETs).

    python3 research_check.py cutout-tools.md [--min 5]

Passes when the file names at least --min distinct github.com/<owner>/<repo> links, every one of them is a real
repository (GitHub API, via `gh api` or an anonymous curl fallback), and the line each link sits on names that
repo's actual license family (MIT, Apache, GPL, AGPL, LGPL, BSD, MPL, ISC, Unlicense, Creative Commons). A repo with
no license or one GitHub can't classify (NOASSERTION) can't be checked and passes. Speed and Mac claims are not
checked here; that part needs a human or the judge.
"""
import json
import re
import subprocess
import sys

FAMILY = [  # (spdx prefix, regex the claim must contain)
    ("AGPL", r"\bAGPL|Affero"),
    ("LGPL", r"\bLGPL|Lesser General"),
    ("GPL", r"\bGPL|GNU General Public"),
    ("Apache", r"\bApache"),
    ("MIT", r"\bMIT\b"),
    ("BSD", r"\bBSD"),
    ("MPL", r"\bMPL|Mozilla"),
    ("ISC", r"\bISC\b"),
    ("Unlicense", r"Unlicense|public domain"),
    ("CC", r"\bCC[- ]|Creative Commons"),
]
SKIP_OWNERS = {"features", "topics", "orgs", "settings", "marketplace", "sponsors", "about", "search", "apps"}


def repo_info(full):
    r = subprocess.run(["gh", "api", f"repos/{full}"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        r = subprocess.run(["curl", "-sfL", "-m", "20", f"https://api.github.com/repos/{full}"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def main():
    path = sys.argv[1]
    need = int(sys.argv[sys.argv.index("--min") + 1]) if "--min" in sys.argv else 5
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError as exc:
        print(f"FAIL: {exc}")
        sys.exit(1)
    seen = {}
    for line in lines:
        for owner, repo in re.findall(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", line):
            repo = re.sub(r"\.git$", "", repo).rstrip(".")
            if owner.lower() in SKIP_OWNERS:
                continue
            seen.setdefault(f"{owner}/{repo}".lower(), (f"{owner}/{repo}", line))
    problems = []
    if len(seen) < need:
        problems.append(f"{len(seen)} distinct GitHub repos, needs {need}")
    for key, (full, line) in seen.items():
        info = repo_info(full)
        if not info or "full_name" not in info:
            problems.append(f"{full}: not a GitHub repository")
            continue
        spdx = ((info.get("license") or {}).get("spdx_id") or "NOASSERTION")
        fam = next((pat for pre, pat in FAMILY if spdx.upper().startswith(pre.upper())), None)
        if spdx in ("NOASSERTION", "NONE") or fam is None:
            print(f"{full}: license {spdx} (not checkable)")
            continue
        ok = re.search(fam, line, re.I if fam != r"\bMIT\b" else 0)
        print(f"{full}: license {spdx}, line says so: {bool(ok)}")
        if not ok:
            problems.append(f"{full}: GitHub says {spdx}, the list says otherwise")
    print("ok" if not problems else "FAIL: " + "; ".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
