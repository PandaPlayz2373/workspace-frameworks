# Runner: headless directive runs (base of the schedule and webhooks add-ons)

`execution/run_directive.py` runs one directive through `claude -p`. It is the only sanctioned way to invoke a
model from a script. The schedule and webhooks add-ons both call it.

```bash
python3 execution/run_directive.py <slug> --dry-run                      # print the prompt, spawn nothing
python3 execution/run_directive.py <slug> --payload '{"k":"v"}' --tools drive_search,gmail_draft
python3 execution/preflight.py --probe                                    # prove a keyless spawn works
```

The grant is enforced with `--permission-mode dontAsk`: a tool not granted is denied, and the denial shows in
the JSON's `permission_denials`. Without that flag a run inherits the user's `defaultMode`, which on the mini is
`bypassPermissions`, and the grant meant nothing (measured 2026-12-04; true of DOE 1 too).

A run gets the Default output style (`--settings '{"outputStyle":"default"}'`), not the chat style, because its
output is read by a script or posted somewhere.

## Auth — do not break this

Directive runs must bill the **claude.ai subscription**, not the paid API.

The CLI picks its auth mode from the environment, and there is no flag for it:

- `ANTHROPIC_API_KEY` present → billed API (wrong)
- `ANTHROPIC_API_KEY` absent → Keychain subscription login (what we want)

So the subscription path is simply the default, and the entire job is keeping
that variable out of the child environment. Rules that follow from this:

1. Never call the Anthropic SDK from `execution/`. Runs shell out to `claude -p`.
   Reintroducing `import anthropic` silently reintroduces billing.
2. Every spawn builds its env with `execution/lib/childenv.py:build_child_env()`,
   which strips `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` and raises if
   either survives. Never pass `os.environ` straight to a subprocess.
3. Choose the model with the `ANTHROPIC_MODEL` env var, never a `--model` flag.
4. The key never lives in `.env` under its real name. It is stored renamed as
   `ANTHROPIC_API_KEY_DISABLED`, and `config.py` deletes the real name from the
   process on load anyway.
5. Runs need Keychain access, so they run as the logged-in user. A daemon under
   another user, or any sandbox without Keychain, is the *only* case that
   legitimately needs a key — and that choice must be explicit, never a default.
6. Operational failure mode: if this Mac reboots and nobody logs in at the GUI console,
   the login keychain stays locked and every headless run fails with an auth error until
   someone logs in. The symptom looks like broken auth; the cause is a locked keychain.
   Verified working over Remote-SSH on 2026-08-14 with the console session logged in.

`python execution/preflight.py --probe` audits all of this and proves a keyless
spawn works. Run it before trusting a new machine or after changing shell config.

## Traps

**Headless runs cannot answer a permission prompt.** This is the big one. A
`claude -p` child that is not given a tool explicitly cannot use it, and cannot
ask — it simply fails having done nothing. So:

- The grant in `webhooks.json` must reach the CLI as `--allowedTools`.
  `run_directive.py` does this; it is what makes the grant a real boundary.
- **Do not rely on `.claude/settings.json`.** Its `permissions.allow` is
  silently ignored until the workspace has been trusted through an interactive
  session. A headless service must not depend on that. (Trust it anyway if you
  want fewer prompts while working interactively.)
- Put the prompt **before** `--allowedTools`. The flag is variadic and will
  swallow a trailing prompt as one more tool name.
- Pass `stdin=subprocess.DEVNULL`. A webhook run has no console, and an
  inherited stdin makes children behave unpredictably.
- The boundary is a capability limit, not a sandbox: trivially-safe read-only
  commands (`whoami`) are auto-approved. Network egress, file writes, and
  ungranted scripts are blocked.

**launchd's PATH has no bare `python`.** Telling a run to type `python foo.py`
earns exit 127. Use `config.PYTHON`, which is the venv interpreter's absolute
path. Same class of bug for `claude` itself: `install_agent.py` writes an
explicit PATH into the plist, and deliberately does **not** resolve the `claude`
symlink, because its target is version-stamped and would break on the next
update.

- In DOE 2 that means `config.PYTHON` for stdlib scripts and `config.UV` (`/opt/homebrew/bin/uv run ...`) for
  scripts with a PEP 723 header.
