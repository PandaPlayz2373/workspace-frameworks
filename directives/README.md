# Directives and recipes

A directive is an SOP in Markdown, one file per job: `directives/<slug>.md`. Together with the
scripts in `execution/`, directives are the workspace's **recipes**: the second time a job comes up,
the chat finds the recipe and acts in one to three calls instead of rediscovering everything.

Ask before creating or replacing a directive. Improve existing ones as you learn.

## Directive shape

```markdown
---
name: daily-report
description: Write the daily briefing from the reply log and targets. Use when asked for the daily report or how yesterday went.
run: python3 execution/tools/daily_report.py --day yesterday
takes: ~1 min
---
# Directive: daily_report

## Goal
What "done" looks like, in outcomes.

## Inputs
What it needs, and where those live (paths, accounts by name).

## Steps
Numbered. Exact commands. Mark which steps can run at the same time.

## Output
The deliverable: a Sheet, Doc, post, public URL, never a local file.

## Edge cases
Limits, timings, traps learned the hard way.
```

The frontmatter makes the directive a recipe:
- `description` is read by people as well as by Claude (skill list, INDEX, the save card), so write it in
  plain English: what it does for you and when to use it, in everyday words. No flags, file names or jargon;
  those go in `run` and the steps.
- `name` (lowercase, hyphens) + `description` (what it does, then "Use when ...") register it as a
  project skill, `.claude/skills/<name>/SKILL.md`, which Claude loads on its own when a request
  matches (measured: ~47 tokens each in the skill list, the body only when used).
  `python3 execution/index.py` creates and removes these links; never edit them by hand.
- `run`: the one command that does the job, when there is one.
- `takes`: how long it usually runs. Over a minute means it runs in the background.

## Script header shape

Every script in `execution/` starts with the same four facts, which `execution/INDEX.md` is built from:

```python
"""Render one finished reel from an approved spec.

Use when: a spec in specs/ is approved and needs the final mp4.
Run: python3 execution/tools/render_reel.py --spec specs/<name>.json
Takes: ~2 min per reel
"""
```

Shell, Node and PowerShell scripts use comment lines with the same `Use when:` / `Run:` / `Takes:` labels.

## Running a directive headless (runner add-on)

```bash
python3 execution/run_directive.py <slug> --dry-run
python3 execution/run_directive.py <slug> --payload '{"k":"v"}' --tools drive_search,gmail_draft
```
