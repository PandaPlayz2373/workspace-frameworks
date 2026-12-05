# Schedule add-on: run a directive on a timer

The automation we actually use. Modelled on social-media-manager's daily briefing, which its Discord bot runs
once a day as a `claude -p` inside the workspace with the Default output style, then posts the text.

```bash
python3 execution/schedule.py add daily_briefing --at 09:00 --notify          # every day at 09:00
python3 execution/schedule.py add weekly_review --at 08:30 --days mon --tools drive_search,gmail_draft
python3 execution/schedule.py list                                             # ✅ = loaded in launchd
python3 execution/schedule.py kick daily_briefing                              # run now, under launchd
python3 execution/schedule.py remove daily_briefing
```

How it works:
- Each job is a LaunchAgent `com.trifactor.<workspace>.<slug>` with `StartCalendarInterval`. launchd runs a missed
  time once when the Mac wakes, so a sleeping mini still gets its briefing.
- launchd calls `/opt/homebrew/bin/uv run --script execution/schedule.py run <slug>`: uv by absolute path, no venv.
- `run` calls `run_directive.py`, which strips `ANTHROPIC_API_KEY` (docs/runner.md) and grants only `--tools`.
- Jobs live in `state/schedule.json` (committed). `run` re-reads it, so changing tools or notify needs no reinstall;
  changing times does (`add` again).
- Output: `.tmp/runs/<slug>/<date-time>.md`, plus `~/Library/Logs/<workspace>/<slug>.log`.
- `--notify` posts the result to `DISCORD_WEBHOOK_URL` (and/or `SLACK_WEBHOOK_URL`) from `.env`, capped at 1,950
  characters like the bot's briefing.
- Overlapping runs are skipped (a lock in `.tmp/runs/<slug>/`).

Edge cases:
- Mac rebooted and nobody logged in at the console: the keychain is locked and runs fail with an auth error. Log in;
  do not add an API key.
- A directive that must read files or run a script needs that in its grant, or the headless run cannot do it.
  Test with `python3 execution/run_directive.py <slug> --dry-run`, then `kick`, then read the log.
- Removing the schedule add-on refuses while jobs exist. `remove` each job first.
