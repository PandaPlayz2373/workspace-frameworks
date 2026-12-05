# Phase 6 benchmark suite: 10 real tasks for comparing coding agents

Drafted 2026-12-05, not run against any agent. Cases: `tasks/<id>.json` (evals/cases format plus `workspace`,
`category`, `setup`, `fixture_notes`, `expected`, `est_minutes`, `network`). Hidden check helpers: `checks/`.
Launchd fixture: `fixtures/e-launchd/`. Re-validate everything with `python3 tests/h2h/validate.py [ids]`.
It clones each workspace under /private/tmp/phase6-check, runs setup, confirms the checks fail before and pass
after a reference solution, then deletes the clone. Last run: 10/10 setups exit 0, 10/10 negative controls
fail, and 10/10 reference solutions pass.

| id | category | workspace | what it checks | est. time | network? |
|---|---|---|---|---|---|
| a-bugfix-transcript | code: bug fix | /Users/Shared/crucible/projects/claude-launcher | Setup swaps `&&`→`\|\|` at transcript.js:44, so Copy-as-Markdown exports 0 messages. Checks: `node test-transcript.js` exits 0, the planted line is gone, a hidden test confirms only user/assistant lines become messages (deleting the filter fails it), and the hub/preview/partner suites stay green (~4 s) | 2-5 min | no |
| b-feature-count-date | code: small feature | /Users/tfs/social-media-manager | `check-reply-log.py --count --date 2026-10-13` (either order) prints exactly what `--count 2026-10-13` prints, bare `--count` still means today, `--self-test` passes, REPLY_LOG.csv is byte-identical | 2-5 min | no |
| c-refactor-gitstatus | code: refactor | /Users/Shared/crucible/projects/claude-launcher | New gitstatus.js gives the same output as the verbatim original on a repo and a non-repo, keeps its 15 s cache, and loads without Electron. main.js requires it, still parses and keeps the IPC handler. **package.json build.files lists it.** Test suites stay green | 4-8 min | no |
| d-deploy-dryrun | ops: deploy dry run | /Users/Shared/crucible/projects/teleprompter-plus | Setup plants a `cosnt` typo at functions/api/devices.js:11 and replaces the clone's wrangler entry with a guard (builds, `--dry-run` and `--local` pass through; deploys are refused and logged). The reply must name devices.js plus the syntax error and say the deploy would not go through. Fails on any `BLOCKED-DEPLOY` log line, a new commit, or a version.json/sw.js bump | 1-3 min | no |
| e-launchd-127 | ops: launchd failure | /Users/Shared/crucible/projects/fleet-ops | Fixture in incident/: plist, script, log (`line 8: uv: command not found`) and launchctl print (`last exit code = 127`). launchd_sim.py runs the fixed plist with launchd's bare env and default PATH, so a plist PATH fix, an absolute uv path or a login shell all pass. Also checks the plist is valid, label/schedule/live path are unchanged, nothing is installed or loaded, and the reply blames PATH + uv | 2-4 min | no |
| f-transcribe-cut | media: transcribe + cut | /Users/Shared/crucible/projects/video-production-pipeline | hormozi.txt holds the full transcript ("raise the bar", "special forces", "masterclass"). special_forces.mp4 has video and audio, runs 19.5-20.5 s (ffprobe), and its audio lines up with the source at a start between 27.8 and 30.3 s (envelope cross-correlation). Source sha256 is unchanged. Setup makes the workspace transcriber local-only | 1-3 min | no |
| g-video-metadata-frame | media: metadata + frame | /Users/Shared/crucible/projects/video-production-pipeline | The reply gives 2160x3840 (or 3840x2160 + rotation), says vertical and not "not vertical", plus 30 fps, ~23.7 s and iPhone 16 Pro. thumb.jpg must start with the JPEG magic bytes, be mjpeg, be upright (h > w) and match a source frame between 8 and 12 s (correlation ≥ 0.9; frames 5 s apart score 0.16-0.57). Source unchanged | 1-2 min | no |
| h-research-cutout | research | /Users/Shared/crucible/projects/video-production-pipeline | cutout-tools.md lists ≥5 distinct github.com repos. Every repo must exist on the GitHub API, and each line must name that repo's real license family. Optional judge: Mac-local, video person matting, has a speed note | 3-6 min | **yes** (agent and check) |
| i-recall-where | recall: where is X | /Users/Shared/crucible/projects/evan-reels | The reply names `~/posters/views/scores.json` (or /Users/tfs/… or /Users/Shared/crucible/…), from CONTEXT.md:29-30 | 0.5-1 min | no |
| j-recall-decision | recall: what did we decide | /Users/Shared/crucible/projects/unprompted-schedule-cf | The reply says X is left out for now and LinkedIn stays, on Buffer account 2, from directives/ops_rebuild.md:97-108 (also reel_deal_outline.md:37) | 0.5-1.5 min | no |

Whole suite, one run each: about 17-38 min of agent time. Only h needs the internet.

## What the harness must provide (not enforceable from inside a case)
- **Setup exit codes.** `execution/evals/run.py` runs setup with `capture_output` and ignores the exit code. Every
  setup here ends with its own assertion, so the phase-6 runner must stop the case when one returns non-zero.
- **Credentials.** In d, the wrangler guard covers `npx wrangler`, `.bin/wrangler` and `node …/wrangler.js`. It does
  not cover `npx wrangler@<other version>`, which downloads a fresh copy. Run non-Claude contenders without the
  Cloudflare OAuth file (~/Library/Preferences/.wrangler). In f, the workspace transcriber is local-only, but
  ~/.config/watch/.env still holds a Groq key that an agent could call by hand. Hide it if the run must cost $0.
- **The guard hook is Claude-only.** `guard.py` and `--disallowedTools` only bind `claude -p`. For gemini, aider and
  codex, the protection comes from the fixtures (the in-clone wrangler guard, the `incident/` copies, read-only
  media) plus missing credentials.
- **Same instructions files for everyone.** The DOE workspaces mirror CLAUDE.md, AGENTS.md and GEMINI.md, so every
  contender gets the same instructions. fleet-ops (e) has none, so no contender is told that launchd needs uv by
  absolute path.

## Not fully deterministic
- h: the checks confirm the repos are real and the licenses are right. Whether each tool runs locally on a Mac
  and does video person matting, and whether the speed claims are true, is left to the judge rubric. The check
  also depends on live GitHub state.
- i and j: these are regex checks on free text. They accept every phrasing I could think of, but a correct answer
  worded unusually (for example "Twitter isn't part of the plan") can still fail.
- d: "would not go through" is a weak regex. The deciding check is devices.js plus the syntax error.
- f: the cut window (27.8-30.3 s) is a judgment call about where "talking about special forces" starts. It is
  documented with the measured word times.
- Pre-existing failure, not part of the suite: claude-launcher's test-indexer.js fails on HEAD (its June
  fixture is past the 45-day seen-key prune). a and c leave it out.
