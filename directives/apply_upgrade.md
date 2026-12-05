---
name: apply-upgrade
description: Upgrade existing DOE workspaces to the current template after a dry run the user approved. Use when asked to upgrade, apply DOE 2, or bring workspaces up to date.
run: python3 execution/upgrade.py --apply --paths-file .tmp/upgrade/apply-list.txt
takes: ~10-30 s per workspace (snapshot + verify + upgrade); background with a log
---
# Directive: apply_upgrade

## Goal
Every approved workspace is on the current template, each with a verified snapshot taken first,
and nothing the user edited was touched.

## Inputs
- The dry run the user saw: `.tmp/upgrade/plan.json` (from `python3 execution/upgrade.py`).
- Their approval: which workspaces (usually "the ready ones", i.e. no blocker at the time they looked).

## Steps
1. Build the approved list from what the user saw, not from a fresh plan. A workspace that was blocked
   then and is idle now still waits for its own review:
   `python3 -c "import json;[print(p['workspace']) for p in json.load(open('.tmp/upgrade/plan.json')) if not p['blockers']]" > .tmp/upgrade/apply-list.txt`
2. Apply in the background with a log:
   `nohup python3 execution/upgrade.py --apply --paths-file .tmp/upgrade/apply-list.txt > .tmp/upgrade/apply.log 2>&1 &`
3. Watch it with Monitor on `^(done|FAIL|skip) ` lines in the log; never `sleep`.
4. Report from `.tmp/upgrade/applied.json`: changed / skipped / errors / commit per workspace, and the snapshot path.

## Output
A table per workspace (changes, skipped, errors, committed or not) and the snapshot folder for each.

## Edge cases
- Pass the list with `--paths-file`. Building `--path a --path b` in a zsh variable sends them as ONE argument
  (zsh does not word-split), so argparse rejects the whole run.
- `upgrade.py` re-checks blockers at apply time: a workspace that gained a live process is skipped, not forced.
- Restore a workspace from its snapshot: `~/.topic-snapshots/<name>-<UTC stamp>/` (APFS clone, verified).
