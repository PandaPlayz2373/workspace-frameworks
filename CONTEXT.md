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
- Phase 2 job benchmark done (n=1): DOE 2 used 20% fewer calls, 18% fewer output tokens; results .tmp/bench-jobs/results.json.
- Phase 4 done 2026-12-04: all 54 mini workspaces on DOE 2, healthy; verified snapshots in ~/.topic-snapshots/.
  Not reached: Carter's home (no access), the laptop's 44 (frame upgrade; needs a Windows backup step first).

## In progress
- Phase 6 scheduled (template's schedule add-on, state/schedule.json): lever screen Fri Dec 5 22:00 (6 variants x 4
  tasks x 2); full suite Thu Dec 10 22:00 (n=2) + Fri Dec 11 22:00 (n=1, then the results card posts itself here).

## Next steps
1. After Dec 11: read the results card; whatever won becomes DOE 2's default settings; add the suite to the
   evals add-on's nightly so the lead is kept. Gemini needs an interactive sign-in to be compared.
2. CLAUDE.md working-loop proposal: rejected at n=5 side by side (release time swings 150-760 s per run).

## Where things live
- Template/registry: this repo, origin github.com/PandaPlayz2373/workspace-frameworks (private)
- Receiver for this repo: launchd com.trifactor.directive-runner, :8787, funnel /runner (still on; last real run Aug 15)
- Daily briefing: social-media-manager Discord bot (launchd com.tfs.social-discord-bot, dailyTick in discord-bot/src/index.js)
- Nightly evals: crucible 03:00, social-media-manager 04:30 (launchd com.trifactor.<ws>.evals-nightly; full run + 1 candidate)
- Head-to-head: tests/h2h.py + tests/h2h/ (10 tasks); results .tmp/bench/<date>/results.jsonl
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
- Evals/h2h never touch Discord, Slack, email or any outside service (Evan 2026-12-05): such cases are refused at
  load, the guard blocks those URLs, copies carry no tokens; the guard is proven against a local stub URL only.
- Workspaces can hold named pipes and sockets (ad-set icloudpd 2FA FIFO, trusshield stale Postgres socket):
  snapshot_topic.py now never opens them. Live-process check misses tools started after the dry run: re-plan at apply.
- Disk is 96-99% full. brew install hung on it; APFS clones (cp -c) are the safe way to copy.
- Benchmarks in scratch copies must run behind tests/bench_guard.py: workspace notes use absolute paths,
  and /Users/Shared/crucible/requests/* triggers real deploys and releases.
