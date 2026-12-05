# Evals add-on (BETA): instructions that measurably get better

Dev accounts only (`addons/devs.json`). The upgrader never switches it on.

```bash
python3 /Users/tfs/directive-runner/execution/addon.py add evals
python3 execution/evals/run.py                 # all cases, 3 runs each, compared with the last run
python3 execution/evals/run.py --quick         # 2 cheapest cases once (runs by itself after a commit to CLAUDE.md, a directive or a skill; at most hourly)
python3 execution/evals/improve.py             # up to 5 candidate changes; prints a card per change that won
python3 execution/evals/improve.py apply <id>  # after Apply on the card: makes the change, commits with scores
python3 execution/schedule.py add evals-nightly --at 03:30 --script "python3 execution/evals/run.py --nightly"
```

## How it works
- **Cases** (`evals/cases/*.json`, format in `evals/cases/README.md`): real tasks with deterministic checks.
  Some are held out: the improver never sees them, so they catch overfitting.
- **Runner**: each case runs 3 times (Claude varies; medians are compared) in a fresh keyless `claude -p`
  inside an APFS clone under /private/tmp/doe-evals, thrown away afterwards. Two at a time.
- **No side effects, enforced**: `--disallowedTools` denies push/release/publish/launchctl changes (deny rules
  hold even under bypassPermissions), and `execution/evals/guard.py` intercepts writes to live queues, posting
  and sending scripts, web POSTs, MCP write tools and the real workspace path. Every interception is logged.
- **Usage cap**: reads plan usage the way `/usage` does (Keychain OAuth token, read-only). Won't start above
  the cap (default 60%, `EVALS_USAGE_CAP` or `--cap`) and stops starting runs once it is crossed.
- **Improver**: asks Fable for ONE small change to ONE file (CLAUDE.md, a directive, a recipe header), runs the
  full eval with it swapped into the copies, and keeps it only if the total score beats the baseline by more
  than the run-to-run noise and no case (held-out included) gets worse, then wins again side by side against a
  fresh baseline run at the same time (a slow old baseline once made three ordinary changes look like wins).
  Rejections and reasons go to
  `state/evals/rejected.jsonl`. It never edits a real file.
- **Learning from chats**: with evals on, a chat where you corrected Claude ("no", "that's wrong", "I said") or a
  step took 3+ tries ends with "Save this as a test?". Save runs `learn.py save`, secrets scrubbed.
- **Nightly**: only when the Mac has been idle 30+ minutes and under the cap: full run, improver (1 candidate by
  default, `EVALS_NIGHTLY_CANDIDATES` up to 5; each costs a full run), then a
  morning card with the score trend and waiting proposals in Evan's latest chat here (or a new mini chat).

Outputs: `state/evals/runs/<stamp>.jsonl` (one line per run), `state/evals/latest.json` (the baseline the next
run compares against), `state/evals/proposals/`, transcripts in `.tmp/evals/<stamp>/`.
