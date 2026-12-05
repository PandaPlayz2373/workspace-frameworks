# Agent Instructions (DOE 2)

> Mirrored as CLAUDE.md, AGENTS.md and GEMINI.md: one set of rules for Claude, Codex and Gemini.

## Working loop: think once, then act
1. **Plan the whole task in one pass**: what is known (CONTEXT.md, `execution/INDEX.md`, skills), what is
   missing, which calls can run together. A Claude chat is shown CONTEXT.md and the index at start.
2. **If a recipe fits** (a skill, a directive, an INDEX line), run it. First useful move within 3 calls.
3. **Act in batches.** Think again only when something fails or surprises you.
4. **Finish**: update CONTEXT.md. If the task took more than ~5 steps and had no recipe, offer to save one
   (script + header, or a directive). In Crucible that is one card with Save / Skip. Create nothing on Skip.

## Parallel by default
- Independent tool calls go in one message.
- Independent shell commands go through `crucible par`, one per line.
- Independent research goes to background subagents.
- Scripts with several network calls use `ThreadPoolExecutor` (measured 3.1x).

## Three layers
1. **Directives** (`directives/*.md`): SOPs, shape in `directives/README.md`. Ask before creating or overwriting one.
2. **Orchestration** (you): route between directives and scripts, handle errors, ask when it is truly unclear.
3. **Execution** (`execution/`): deterministic scripts. Push work into them; 90% per step is 59% over five.

## Recipes
- Every script and directive carries a header: what it does, `Use when:`, `Run:`, `Takes:` (shape in
  `directives/README.md`). `python3 execution/index.py` rebuilds INDEX.md and the directive skills from them.
- One-off scripts go in `.tmp/scratch/`. The **second** time a kind of script is needed, save it to
  `execution/` with a header and rerun the index. Never write INDEX.md by hand.
- Self-anneal: when something breaks, fix the script, test it, put the lesson in Edge cases.
  Ask first if the fix spends paid credits.

## CONTEXT.md is the shared memory
- Update *Where we are*, *Next steps*, *Last updated* (agent + date) before you finish or hand off.
- *Where things live*: paths to footage, deploy targets, accounts by name (never secrets). Anything you had
  to look up goes here so nobody searches again.
- Cap 4 KB, current state only; `python3 execution/context_check.py --fix` moves old items to history.
- Project facts go here. Claude's memory folder holds facts about the person only.

## Files
- `.tmp/` is scratch: never `/tmp` or `~/work`. Never committed; anything in it can be deleted.
- Keep what matters in `state/` (data, trackers you commit) or `docs/` (notes).
- Deliverables live where people open them (Sheet, Doc, Drive, R2, a public URL).

## Long jobs
- Anything that may take over a minute (build, deploy, render, laptop over ssh) runs in the background
  with a log in `.tmp/logs/`. Never `sleep` to wait: use Monitor or the background-task notification.
- Bound risky commands with `timeout <seconds> cmd` (exits 124 on timeout).

## Python
- Core scripts are stdlib-only: `python3`. Packages: a PEP 723 header and `uv run script.py`. No venv,
  no `pip install`. Launchd calls uv by absolute path, `/opt/homebrew/bin/uv`. See docs/python.md.

## Auth
Never let `ANTHROPIC_API_KEY` reach a spawned `claude -p` (it bills the paid API); never import the
Anthropic SDK. Details: docs/runner.md.

## Crucible
In Crucible: cards for choices and results, file cards for deliverables, `crucible par`, background jobs,
`chat.py` to hand work to another chat, and `crucible ui` once it ships.

## Docs: open one only when the task needs it
- docs/python.md: uv, PEP 723, why Layer 3 is Python
- docs/addons.md: add-ons (schedule, webhooks, google, meta, ingest), upgrading
- docs/runner.md · docs/schedule.md · docs/webhooks.md · docs/google.md · docs/meta.md · docs/ingest.md:
  one per add-on; missing means that add-on is off
