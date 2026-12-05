# Context

> Shared memory for every agent (Claude, Codex, Gemini). Read it first; update it before you finish.
> Current state only, under 4 KB, newest items at the top. `python3 execution/context_check.py --fix`
> moves old items to CONTEXT-history.md.

**Last updated:** Claude (Opus 5.5) · 2026-12-04

## Where we are
- DOE 2 built in this repo (the framework registry): slim core (CLAUDE.md 3.9k chars), add-ons
  (schedule, webhooks, google, meta, ingest + hidden runner), recipes (script headers, directive skills),
  upgrader, hooks, timeout shim. 15 tests pass (`python3 -m unittest discover -s tests`).
- Installed on the mini: /Users/tfs/shared/framework-guard.py (DOE briefing), /Users/tfs/shared/recipe-offer.py
  (Stop hook, Crucible-only), /opt/homebrew/bin/timeout (shim). Via `sh setup/install-mac.sh`.
- Phase 2 job benchmark done (n=1): DOE 2 used 24% fewer calls, 22% fewer output tokens; results .tmp/bench-jobs/results.json.

## In progress
- Phase 4: 40 of 41 approved workspaces upgraded 2026-12-04 (verified snapshots in ~/.topic-snapshots/<name>-20261205T*,
  27 committed, 13 dirty repos left uncommitted). ad-set skipped (live icloudpd). 14 workspaces await Evan's review
  (ad-set + 13 with live processes/LaunchAgents); summary in .tmp/upgrade/plan-after.json.

## Next steps
1. Phase 4 rest, after Evan reviews: the 14 (recipe: skill /apply-upgrade), plus a small second pass on the 40
   (snapshot_topic.py + laptop-made .vscode/settings.json). Prove smm's daily briefing with one run after its upgrade.
2. Phase 5 (queued): "evals" add-on, BETA, dev workspaces only. Phase 6 (queued): head-to-head suite
   (10 tasks × contenders), scoreboard = TTCR, first-try pass, tokens/solved, calls before useful, parallel, needed-me.

## Where things live
- Template/registry: this repo, origin github.com/PandaPlayz2373/workspace-frameworks (private)
- Receiver for this repo: launchd com.trifactor.directive-runner, :8787, funnel /runner (still on; last real run Aug 15)
- Daily briefing: social-media-manager Discord bot (launchd com.tfs.social-discord-bot, dailyTick in discord-bot/src/index.js)
- Workspace mining data: /Users/Shared/crucible/projects/prompt-forge/.tmp/doe-mining/
- Before/after numbers: .tmp/bench-before.json, .tmp/bench-after.json; dry run: .tmp/upgrade/plan.md

## Key decisions
- Webhooks are an add-on, off by default. Google libs only with the google add-on. No per-workspace venv.
- Upgrades replace only files whose bytes match a past template version (plus the fleet's byte-exact
  context-backfill block). CONTEXT.md, .env, own directives/scripts, .venv never touched.
- TMPDIR not redirected: project settings can't set it, and a hook-set TMPDIR misses `mktemp` and fills
  workspaces with OS temp on a 96%-full disk. The `.tmp/` rule does the job.
- Directives with name+description frontmatter become project skills (~47 tokens each, load on demand).

## Watch out for
- Workspaces can hold named pipes and sockets (ad-set icloudpd 2FA FIFO, trusshield stale Postgres socket):
  snapshot_topic.py now never opens them. Live-process check misses tools started after the dry run: re-plan at apply.
- Disk is 96-99% full. brew install hung on it; APFS clones (cp -c) are the safe way to copy.
- Benchmarks in scratch copies must run behind tests/bench_guard.py: workspace notes use absolute paths,
  and /Users/Shared/crucible/requests/* triggers real deploys and releases.
