# Google add-on: Drive, Gmail and Sheets

Off by default. `python3 /Users/tfs/directive-runner/execution/addon.py add google` copies the tools and, when
exactly one sibling workspace has them, its `credentials.json` + `token.json` (same OAuth client, no new consent).

Scripts here carry PEP 723 headers, so run them with `uv run` (docs/python.md). Example:

```bash
uv run execution/setup_google_auth.py --check
uv run execution/tools/read_sheet.py --sheet-id <id> --range A1:Z --header
```

For read-only Drive and Gmail drafts in a chat, the claude.ai connectors already work with no setup at all.

## Two paths

**Connector path — nothing to set up.** A headless `claude -p` child inherits
the claude.ai connectors of the logged-in account, so `drive_search`,
`drive_read` and `gmail_draft` work immediately: no `credentials.json`, no
consent screen. Prefer this whenever reading is enough.

**Python path — needed only for Sheets *writes*** (no connector can write to a
Sheet) **and for really sending mail**:

```bash
uv run execution/setup_google_auth.py --check    # says exactly what is missing
```

It prints the Google Cloud steps when there is no OAuth client. Two things that
are easy to get wrong:

- Create the client as **Desktop app**.
- **Enable the APIs in the same project as the client.** Granted scopes and
  enabled APIs are independent: a project will happily issue a valid Sheets
  token while the Sheets API is switched off, and the failure only appears at
  first use. `--check` probes for this and prints the activation URL.

Then consent. If the person consenting is not sitting at this Mac:

```bash
uv run execution/setup_google_auth.py --remote          # prints a link
uv run execution/setup_google_auth.py --finish '<url>'  # redeem it
```

The link opens anywhere. After approval the browser lands on
`http://localhost:8765` and **fails to load — that is the expected outcome**.
Google only accepts `localhost`/`127.0.0.1` as a Desktop-client redirect (never
a LAN IP or public host), so on any other device that address points at that
device. The authorization code is in the address bar; `--finish` redeems it.
The code is single-use and expires in minutes.

## Traps

**Verify a token against what it can actually do.** Checking a send-only Gmail
token with `users().getProfile()` fails, because that needs a *read* scope —
reporting a healthy token as broken. Use the `tokeninfo` endpoint, which needs
no scope and reports what was really granted, and confirm a refresh token
exists or unattended runs die an hour later.

**Drafts, not sends, for anything unattended.** `gmail_draft` cannot send —
