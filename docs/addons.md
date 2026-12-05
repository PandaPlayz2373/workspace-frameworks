# Add-ons

The core is what every chat needs. Everything else is an add-on: its own scripts, its own doc, its own `.env`
keys, switched on per workspace. `.doe.json` records which are on.

| Add-on | What it brings | Doc |
|---|---|---|
| schedule | Run a directive on a timer (launchd, mini only). The automation actually in use. | docs/schedule.md |
| webhooks | Local receiver behind the Tailscale funnel, for external triggers. | docs/webhooks.md |
| google | Drive, Gmail, Sheets scripts and `setup_google_auth.py` (uv + Google libraries). | docs/google.md |
| meta | Instagram Graph API: `setup_meta_auth.py`, `ig_posts.py`. | docs/meta.md |
| ingest | Converting an old folder into a directive proposal. | docs/ingest.md |

schedule, webhooks and ingest also bring **runner** (`run_directive.py`, `preflight.py`, docs/runner.md).

```bash
python3 /Users/tfs/directive-runner/execution/addon.py list
python3 /Users/tfs/directive-runner/execution/addon.py add schedule
python3 /Users/tfs/directive-runner/execution/addon.py remove webhooks      # --dry-run to preview
```

Windows: `frame addon list`, `frame addon add google`.

- Adding never overwrites a file you edited. Removing deletes only files that still match a version the template
  shipped; anything edited stays and is listed. `.env` values are never changed.
- Removing refuses while something is running: a scheduled job, an installed receiver.

## Upgrading a workspace to the current template

```bash
python3 /Users/tfs/directive-runner/execution/upgrade.py --path .            # dry run: what would change
python3 /Users/tfs/directive-runner/execution/upgrade.py --path . --apply    # backup, then upgrade
```

The upgrader snapshots the workspace first (`execution/tools/snapshot_topic.py`, verified), replaces only files
whose bytes match a past template version, and never touches CONTEXT.md, `.env`, directives or scripts of your own.
Windows: `frame upgrade`.
