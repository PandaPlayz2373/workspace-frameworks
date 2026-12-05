# Webhooks add-on: the local receiver

Off by default. `python3 /Users/tfs/directive-runner/execution/addon.py add webhooks` turns it on (it also adds
the runner; read docs/runner.md for the auth rules). Most automation here is a timer, not a webhook: see
docs/schedule.md first.

## Event-driven runs

Webhook/event-driven execution runs on this Mac as the logged-in user, so runs keep
the subscription login. Each webhook maps to exactly one directive with scoped tool access.

⚠️ **Do not reintroduce Modal.** Modal containers are Linux sandboxes with no Keychain,
no OAuth profile, and no `claude` CLI — a Modal-hosted run *must* bill the paid API,
which defeats the entire auth design above. The receiver is installed as a launchd
**LaunchAgent** in the logged-in (Aqua) session; a system LaunchDaemon has no Keychain
access and will fail.

Keep an `ALLOW_BILLED_API=1` gate, defaulting OFF, as the deliberate opt-in for any
future hosted path.

**Public URL.** The receiver is published through the existing Tailscale funnel:

    https://trifactors-mac-mini-1.tailff8e29.ts.net/runner

Funnel = public (correct for external callers); serve = tailnet-only. The mount
strips the prefix, so `/runner/directive?slug=x` reaches the receiver's
`/directive` route. Routes:

    GET  /runner/health                     unauthenticated, no secrets
    GET  /runner/webhooks                   token required
    POST /runner/directive?slug={slug}      token required
    POST /runner/test-email                 token required

Everything except `/health` requires an `X-Webhook-Token` header matching
`WEBHOOK_TOKEN`; an unset token means 401 rather than an unauthenticated run.
`/webhooks` is authenticated because the catalog names every automation and its
tools. `/health` deliberately reports only ok/model/label — never the workspace
path — because a tunnel proxies from loopback, so the receiver cannot tell a
local caller from the internet.

Do not test public reachability from the mini: Tailscale ingress refuses
hairpin connections from its own node, so even mounts that have worked for
months fail there. Test from a device off the tailnet.

**Available tools for webhooks**

Connector-backed — use the claude.ai Google OAuth already on this Mac, so no
`credentials.json` and no sign-in:

- `drive_search`, `drive_read` — read-only Google Drive. A Sheet reads back as
  text/CSV, not cells.
- `gmail_draft` — leaves a draft in Gmail. It cannot send; sending is a separate
  connector tool that is deliberately not granted. Unattended runs draft, a
  human presses send.

Python-backed (deterministic Layer 3, but need a Google OAuth `token.json`
minted once via `python execution/setup_google_auth.py`): `send_email`,
`read_sheet`, `update_sheet`. A run granted one of these refuses up front, with
instructions, rather than discovering the gap mid-flight. Note `send_email`
really sends — prefer `gmail_draft` in webhook grants, and `--dry-run` while
iterating.

There is no connector that writes to a Sheet. `update_sheet` is the only path,
and it needs the OAuth token.

The grant is enforced, not advisory: `run_directive.py` passes it to the CLI as
`--allowedTools`, and a non-interactive run cannot approve anything else. Do not
rely on `.claude/settings.json` for this — its `permissions.allow` is silently
ignored until the workspace has been trusted interactively, which a headless
service must not depend on. Note the boundary is not a sandbox: trivially-safe
read-only commands (`whoami`) are auto-approved. Network egress, file writes,
and ungranted scripts are blocked.

## Install the receiver

```bash
python3 execution/install_agent.py            # probes, installs, starts (LaunchAgent, uv by absolute path)
python3 execution/install_agent.py --status
python3 execution/install_agent.py --uninstall
```

`.env` holds `WEBHOOK_TOKEN` (generated when the add-on is added) and `WEBHOOK_PORT` (a free port, so several
workspaces run side by side). The launchd label is `com.trifactor.<folder-name>`.

## Traps

**`launchctl bootout` is asynchronous.** Bootstrapping immediately after it
fails with a bare I/O error and leaves nothing running. Wait for the service to
leave the domain first.

**The receiver caches Python, not data.** Directives and `webhooks.json` are
re-read per request, so editing them needs no restart. Anything in `execution/`
is imported once at startup — add a tool to `TOOLS` and the running service
still calls it unknown, which reads like a typo in `webhooks.json` and is not
one. Re-run `install_agent.py` after any Python change.

## Adding a webhook (was directives/add_webhook.md)


## Goal

Turn a request like "add a webhook that emails me a digest of the leads sheet
every morning" into: a directive file, an entry in `execution/webhooks.json`, a
deployed endpoint, and a passing test call.

## Inputs

- What the webhook should do, in the user's words
- Which existing tools it needs:
  - `drive_search`, `drive_read` — read-only Google Drive through the claude.ai
    connector. Work today; no credentials file, no sign-in.
  - `gmail_draft` — leaves a Gmail draft for a human to send. Cannot send.
    Prefer this over `send_email` for anything unattended.
  - `send_email`, `read_sheet`, `update_sheet` — Python tools. Deterministic,
    but blocked until `python3 execution/setup_google_auth.py` has been run.
    `send_email` sends for real, with no human in the loop.
- Who or what will call it (cron, Zapier, another service)

## Steps

### 1. Write the directive

Create `directives/<slug>.md`. One webhook maps to exactly one directive. Use
the section order in `directives/README.md`: Goal, Inputs, Steps, Output, Edge
cases. Write it the way you'd brief a mid-level employee — what to do and what
"done" looks like, not Python.

Ask before creating a directive unless the user explicitly told you to. Never
overwrite an existing one without asking.

### 2. Register it

Add an entry to `execution/webhooks.json` under `webhooks`:

```json
"daily_digest": {
  "directive": "daily_digest",
  "description": "Summarize a tracking sheet and email the digest.",
  "tools": ["read_sheet", "send_email"],
  "enabled": true
}
```

Grant the fewest tools that can do the job. This is a real boundary, not a
suggestion: the grant is handed to the CLI as `--allowedTools`, and a
non-interactive run cannot approve anything outside it. An ungranted script,
network call, or file write fails. (Trivially-safe read-only commands like
`whoami` are still auto-approved — treat the grant as a capability limit, not a
sandbox.)

### 3. Test locally before deploying

```bash
python3 execution/run_directive.py <slug> --dry-run                 # inspect the prompt
python3 execution/run_directive.py <slug> --payload '{"date":"2026-08-14"}' --tools read_sheet,send_email
```

A local run bills the claude.ai subscription. Fix the directive until this
works — a broken directive fails the same way in the cloud, just slower.

### 4. Serve it from the LaunchAgent

The receiver runs on this Mac as the logged-in user — that is what keeps runs
on the claude.ai subscription. There is no cloud option; do not add one.

```bash
python3 execution/install_agent.py            # probes, installs, starts
python3 execution/install_agent.py --status
```

The installer runs `preflight.py --probe` first and refuses to install if it
fails. It writes `~/Library/LaunchAgents/com.trifactor.directive-runner.plist`
with an explicit `PATH` (launchd's default PATH does not include `~/.local/bin`,
where `claude` lives — that omission is the classic "works by hand, fails under
launchd" bug). Logs land in `~/Library/Logs/directive-runner/`.

It must stay a **LaunchAgent**, in the logged-in Aqua session. A system
LaunchDaemon cannot unlock the login keychain and every run fails on auth.

Already-running instance? Re-run the installer; it boots the old one out first.

What needs a restart and what does not:

- **No restart** — editing a directive `.md`, or changing a slug's entry in
  `webhooks.json`. Both are re-read on every request.
- **Restart required** — any Python change, including adding a tool to `TOOLS`
  in `run_directive.py`. The receiver imports that module once at startup, so a
  new tool name is rejected as unknown until you re-run the installer. The error
  looks like a typo in `webhooks.json` and is not one.

### 4b. Expose it

It binds to loopback. Put a public tunnel in front:

- Cloudflare tunnel, or
- Tailscale **funnel** — funnel is public; **serve** is tailnet-only and will
  not open for anyone off the network.

Never hand anyone a `localhost`, LAN (`192.168.*`), or Tailscale-IP (`100.*`)
URL, or a file path on this Mac. Confirm the URL actually opens from the public
internet before sending it.

### 5. Test the endpoint

```bash
curl -s "$BASE/webhooks"

curl -s -X POST "$BASE/directive?slug=<slug>" \
  -H "X-Webhook-Token: $WEBHOOK_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"trigger":"manual"}'
```

Confirm the run appears in Slack and the side effect actually happened (mail
delivered, row written). A 200 with no side effect is a failure.

## Output

- `directives/<slug>.md`
- an entry in `execution/webhooks.json`
- a reachable endpoint URL, confirmed by a real call
- the tool grant, stated back to the user

## Edge cases

- **`WEBHOOK_TOKEN` unset** → every POST returns 401. This is deliberate: the
  endpoints fail closed rather than running unauthenticated.
- **Slug collision** → refuse and ask; silently rebinding an existing slug
  redirects live traffic.
- **Directive needs a tool that doesn't exist** → write the script in
  `execution/tools/`, add it to `AVAILABLE_TOOLS` in `run_directive.py`, test it
  standalone, then wire the webhook.
- **Long runs** → the receiver is threaded, so concurrent runs are fine.
  `RUN_TIMEOUT` (default 900s) caps a single run; raise it in `.env` and restart
  the agent. Callers usually give up sooner than that — check the caller's own
  timeout before raising ours.
- **Reboot with no console login** → the login keychain stays locked, so every
  run fails with what looks like an auth error. The fix is to log in at the GUI
  console, not to add an API key. `install_agent.py --status` says this out loud
  when the receiver isn't answering.
- **Caller retries on timeout** → runs are not idempotent by default. If the
  webhook writes anything, say so in the directive's Edge cases and have it
  check for an existing row before appending.
