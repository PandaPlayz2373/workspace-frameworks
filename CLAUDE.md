# Agent Instructions (DOE 2)

> Mirrored as CLAUDE.md, AGENTS.md and GEMINI.md, so Claude, Codex and Gemini follow one set of rules.

## CONTEXT.md is the shared memory
- **Read it first.** A Claude chat is shown its live sections at start; other agents open the file.
- **Update it before you finish**, hand off or run low: *Where we are*, *Next steps*, *Last updated* (agent + date).
- *Where things live* holds paths to footage, deploy targets and accounts (by name, never secrets). When you
  look something up, add it so nobody searches again.
- Cap: 4 KB. Current state, not a log. `python3 execution/context_check.py --fix` moves old items to
  CONTEXT-history.md (the hook does it at session start).
- Project facts go here. Claude's memory folder holds facts about the person only.

## Three layers
1. **Directives** (`directives/*.md`): SOPs: Goal / Inputs / Steps / Output / Edge cases.
2. **Orchestration** (you): read the directive, run the scripts in order, handle errors, ask when unclear.
3. **Execution** (`execution/`): deterministic scripts. Push work into them; 90% per step is 59% over five.

## Before writing code
- **Check `execution/INDEX.md` first.** It lists every script and directive in one line each.
- One-off scripts go in `.tmp/scratch/`. The **second** time a kind of script is needed, save it to
  `execution/` with a one-line docstring, then run `python3 execution/index.py`. Never write INDEX.md by hand.
- **Ask before creating or overwriting a directive.** Improve existing ones as you learn: limits, timings, traps.

## Self-anneal
When something breaks: fix the script, test it, put the lesson in the directive's Edge cases. Ask first if the
fix spends paid credits.

## Files
- `.tmp/` is scratch. Use it, never `/tmp` or `~/work`. Never committed; anything can be deleted.
- Anything that must be kept, including trackers you commit: `state/` (data) or `docs/` (notes).
- Deliverables live where people open them (Sheet, Doc, Drive, R2, a public URL), not on local disk.

## Long jobs
- A step that may take over a minute (build, deploy, render, laptop over ssh, big download) runs in the
  background with its output in a log under `.tmp/logs/`.
- Never `sleep` to wait. Use Monitor or the background-task notification.
- Bound risky commands with `timeout <seconds> cmd` (installed on the mini; exits 124 on timeout).

## Python
- Core scripts are stdlib-only: run them with `python3`.
- A script that needs packages declares them in a PEP 723 header and runs with `uv run script.py`. No venv,
  no `pip install`. Header shape is in docs/python.md.
- Launchd jobs call uv by absolute path: `/opt/homebrew/bin/uv`.

## Auth
Never let `ANTHROPIC_API_KEY` reach a spawned `claude -p` (it bills the paid API); never import the Anthropic SDK.
Details: docs/runner.md, when the schedule or webhooks add-on is on.

## Docs: open one only when the task needs it
- docs/python.md: uv, PEP 723 headers, why Layer 3 is Python
- docs/addons.md: add-ons (schedule, webhooks, google, meta, ingest): add, remove, upgrade
- docs/runner.md: run a directive headless; auth rules (runner add-on)
- docs/schedule.md: run a directive on a timer (schedule add-on)
- docs/webhooks.md: the receiver and public URL (webhooks add-on)
- docs/google.md: Drive, Gmail, Sheets tools and OAuth (google add-on)
- docs/meta.md: Instagram Graph API (meta add-on)
- docs/ingest.md: converting an old folder (ingest add-on)

A doc listed here but missing means that add-on is off. `docs/addons.md` says how to turn it on.
