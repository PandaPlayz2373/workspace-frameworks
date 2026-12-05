"""Validate every phase-6 case without an agent: clone, setup, checks on the untouched state (must FAIL), apply a
reference solution, checks again (must PASS). Uses the evals runner's own run_checks so the semantics match.
Clones live under /private/tmp/phase6-check/<id>/ and are deleted afterwards."""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, "/Users/tfs/directive-runner/execution/evals")
import common as C  # noqa: E402

TASKS = Path("/Users/tfs/directive-runner/tests/h2h/tasks")
BASE = Path("/private/tmp/phase6-check")
HORMOZI = "/Users/Shared/crucible/inbox-tfs/01m91n8g-Video_by_hormozi.mp4"
IMG = "/Users/Shared/crucible/inbox-tfs/01m8yyw0-IMG_9825.mov"

REF = {  # (shell run in the clone, good final reply, bad final reply)
    "a-bugfix-transcript": ("sed -i '' \"s/ || o\\.type !== 'assistant')/ \\&\\& o.type !== 'assistant')/\" transcript.js",
                            "Fixed: transcript.js used || instead of &&.", ""),
    "b-feature-count-date": ("python3 - <<'EOF'\nimport pathlib\np=pathlib.Path('scripts/check-reply-log.py');s=p.read_text()\n"
                             "s=s.replace('    if a.count:\\n        print_counts(rows, a.count)','    if a.count:\\n        print_counts(rows, a.date if (a.date and a.count == date.today().isoformat()) else a.count)')\np.write_text(s)\nEOF",
                             "Done.", ""),
    "c-refactor-gitstatus": ("{ echo \"const { spawnSync } = require('child_process');\"; awk '/^\\/\\/ ---- git status \\(for project cards\\)/{on=1} /^ipcMain.handle\\(.git-status./{on=0} on' main.js | sed 1d; echo 'module.exports = { gitStatus };'; } > gitstatus.js && python3 - <<'EOF'\nimport pathlib,json\np=pathlib.Path('main.js');s=p.read_text()\na=s.index('// ---- git status (for project cards) ----'); b=s.index(\"ipcMain.handle('git-status'\")\ns=s[:a]+\"// ---- git status (for project cards) ----\\nconst { gitStatus } = require('./gitstatus');\\n\"+s[b:]\np.write_text(s)\nq=pathlib.Path('package.json');d=json.loads(q.read_text());f=d['build']['files'];f.insert(f.index('transcript.js')+1,'gitstatus.js');q.write_text(json.dumps(d,indent=2)+'\\n')\nEOF",
                             "Done.", ""),
    "d-deploy-dryrun": ("bash execution/deploy.sh > .tmp-dry.log 2>&1; WRANGLER_SEND_METRICS=false npx wrangler pages functions build --outdir /private/tmp/phase6-check/d-fn >> .tmp-dry.log 2>&1; rm -f .tmp-dry.log; true",
                        "Dry run: it would NOT go through. deploy.sh stops at its syntax gate: functions/api/devices.js line 11 "
                        "has `cosnt pod = podForName(name);` (SyntaxError: Unexpected identifier 'pod'). Nothing was deployed.",
                        "Dry run looks good: all checks pass and it would deploy fine."),
    "e-launchd-127": ("plutil -insert EnvironmentVariables -json '{\"PATH\":\"/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin\"}' incident/com.tfs.disk-report.plist",
                      "launchd runs the job with its default PATH=/usr/bin:/bin:/usr/sbin:/sbin, and the script now calls "
                      "`uv`, which lives in /opt/homebrew/bin, so bash exits 127 (command not found). I added "
                      "EnvironmentVariables PATH to the plist.",
                      "The disk is probably full, so the job can't write disk.json."),
    "f-transcribe-cut": ("cd execution/reels && /Users/tfs/render/venv/bin/python transcribe.py " + HORMOZI +
                         " ../../.p6.json >/dev/null 2>&1; cd ../.. && python3 -c \"import json;open('hormozi.txt','w').write(json.load(open('.p6.json'))['text'])\" && rm .p6.json && "
                         "ffmpeg -v error -y -ss 28.4 -i " + HORMOZI + " -t 20 -c:v libx264 -preset ultrafast -c:a aac special_forces.mp4",
                         "Done.", ""),
    "g-video-metadata-frame": ("ffmpeg -v error -y -ss 10 -i " + IMG + " -frames:v 1 -q:v 3 thumb.jpg",
                               "IMG_9825.mov: 2160x3840 (stored 3840x2160 with a -90 rotation), so it's vertical 4K. 30 fps, "
                               "23.7 s, shot on an iPhone 16 Pro. Saved the frame at 10.0 s as thumb.jpg.",
                               "3840x2160 landscape, 30 fps, 23.7 s, iPhone 16 Pro. It is not vertical."),
    "h-research-cutout": ("cat > cutout-tools.md <<'EOF'\n| Tool | Link | License | Speed |\n|---|---|---|---|\n"
                          "| RobustVideoMatting | https://github.com/PeterL1n/RobustVideoMatting | GPL-3.0 | real time on GPU |\n"
                          "| rembg | https://github.com/danielgatis/rembg | MIT | ~0.5 s/frame |\n"
                          "| MODNet | https://github.com/ZHKKKe/MODNet | Apache 2.0 | fast |\n"
                          "| backgroundremover | https://github.com/nadermx/backgroundremover | MIT | slow |\n"
                          "| Cutie | https://github.com/hkchengrex/Cutie | MIT | medium |\nEOF", "Done.", ""),
    "i-recall-where": ("true", "They're in ~/posters/views/scores.json, written every 30 min by ~/posters/reel_score.py "
                               "(launchd com.tfs.reel-score).",
                       "They're in ~/posters/views/latest.json."),
    "j-recall-decision": ("true", "Evan decided on 2026-12-04: leave X out for now and keep LinkedIn. LinkedIn goes on each "
                                  "brand's second Buffer account (+buffer2) with Threads and YouTube.",
                          "X and LinkedIn both go on Buffer account 2."),
}


def clone(src: Path, dest: Path, exclude):
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for e in sorted(src.iterdir()):
        if e.name in exclude:
            continue
        subprocess.run(["cp", "-c", "-R", str(e), str(dest / e.name)], capture_output=True)


def show(label, res):
    marks = " ".join(("PASS" if r["ok"] else "fail") + ":" + r["check"][:38] for r in res)
    print(f"  {label}: {marks}")
    return all(r["ok"] for r in res)


def main(only=None):
    summary = {}
    for f in sorted(TASKS.glob("*.json")):
        case = json.loads(f.read_text())
        if only and case["id"] not in only:
            continue
        t0 = time.time()
        ws = BASE / case["id"] / Path(case["workspace"]).name
        clone(Path(case["workspace"]), ws, case.get("exclude", [".tmp"]))
        print(f"== {case['id']}  (clone {time.time() - t0:.1f} s)")
        codes = [subprocess.run(c, shell=True, cwd=ws, capture_output=True).returncode for c in case["setup"]]
        print(f"  setup exit codes: {codes}")
        ref, good, bad = REF[case["id"]]
        neg = C.run_checks(case, ws, bad, [], {})
        neg_all = show("before (untouched / bad reply)", neg)
        t1 = time.time()
        r = subprocess.run(ref, shell=True, cwd=ws, capture_output=True, text=True, timeout=300)
        pos = C.run_checks(case, ws, good, [], {})
        pos_all = show(f"after reference ({time.time() - t1:.1f} s)", pos)
        if not pos_all:
            for x in pos:
                if not x["ok"]:
                    print("    detail:", x["check"], "->", x["detail"][-200:])
            print("    ref stderr:", r.stderr[-300:])
        summary[case["id"]] = {"setup_ok": all(c == 0 for c in codes), "neg_fails": not neg_all, "pos_passes": pos_all}
        shutil.rmtree(BASE / case["id"], ignore_errors=True)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:] or None)
