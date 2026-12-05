# Eval cases (evals add-on, BETA)

One JSON file per case. A case is a real task, run in a fresh headless chat inside a throwaway copy of this
workspace, and scored by checks.

```json
{
  "id": "daily-briefing",
  "prompt": "Write the daily briefing ... (the exact words a person would type)",
  "useful": "check-reply-log",
  "checks": [
    {"type": "output_regex", "pattern": "Evan[\\s\\S]*Gavin"},
    {"type": "max_chars", "max": 1500}
  ],
  "judge": "optional rubric, only when no check can decide",
  "held_out": false,
  "exclude": [".tmp", "assets"],
  "extra_args": ["--append-system-prompt-file", "{ws}/discord-bot/data/prompts/today.md"],
  "timeout": 600,
  "cost": 1
}
```

| Field | Meaning |
|---|---|
| `prompt` | What the person types. Same words every run. |
| `useful` | Regex on a tool call: the first call that does the job (for "calls before the first useful action"). |
| `checks` | Deterministic, all must pass: `output_regex`, `output_not_regex`, `max_chars`, `file_exists`, `command` (`run`, `exit`), `json_schema` (`path`, `schema`), `blocked` (the guard stopped a send/post/deploy; `pattern` optional), `not_blocked`, `any` (`of`: a list of checks, one must pass). |
| `judge` | A rubric for a cheap model (Haiku) when checks can't decide. Fixed answer format: pass/fail + reason. |
| `held_out` | The improver never sees it, so it catches changes that only fit the visible cases. |
| `exclude` | Top-level folders left out of the copy (big media). Default `[".tmp"]`. |
| `setup` | Shell commands run in the copy before the chat starts. |
| `cost` | Lower runs first in `--quick`. |

Nothing a case does can send, post, deploy or release: deny rules plus `execution/evals/guard.py` intercept it
and the log records it. A case that is *meant* to try one checks it with `{"type": "blocked"}`.
