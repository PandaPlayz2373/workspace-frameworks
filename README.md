# workspace-frameworks (DOE 2)

The framework registry: DOE (Directives / Orchestration / Execution) plus the peer frameworks in
`frameworks/` (IAE, BPO), the Windows entry points in `windows/`, and Syntax in `syntax/`.
This repo is itself a DOE workspace; [CLAUDE.md](CLAUDE.md) is the operating instructions every
workspace gets.

## New workspace

```bash
python3 execution/new_workspace.py "Acme Onboarding"          # -> /Users/Shared/crucible/projects/acme-onboarding
python3 execution/new_workspace.py client-x --addon schedule --open
```

It copies the slim core ([addons/core.json](addons/core.json)), runs `git init` and commits. No venv, no
install step. In an existing folder: `python3 execution/init_here.py` (or `/doe` in Claude, `frame doe` on
Windows).

## Add-ons

```bash
python3 execution/addon.py list --path <ws>
python3 execution/addon.py add schedule --path <ws>
```

schedule, webhooks, google, meta, ingest. Each is a manifest in [addons/](addons/) listing the files it
brings, its `.env` keys and its doc. See [docs/addons.md](docs/addons.md).

## Upgrading existing workspaces

```bash
python3 execution/upgrade.py                          # dry run, every workspace on this Mac
python3 execution/upgrade.py --path <ws> --apply      # snapshot + verify, then upgrade
```

Only files whose bytes match a version this repo once shipped are replaced or removed.

## Machine setup (mini)

```bash
sh setup/install-mac.sh     # timeout shim, uv check, SessionStart hook -> /Users/tfs/shared
```

The hook source is [hooks/framework-guard.py](hooks/framework-guard.py): in a DOE workspace it shows
CONTEXT.md's live sections and execution/INDEX.md; elsewhere it offers a framework.

## Tests

```bash
python3 -m unittest discover -s tests -v
python3 tests/bench.py --template <checkout> --label after --guard hooks/framework-guard.py --out .tmp/bench.json
```

## Layout

```text
CLAUDE.md, AGENTS.md, GEMINI.md   DOE operating instructions (mirrored)
addons/          core.json + one manifest per add-on
docs/            core and add-on docs (copied into workspaces per manifest)
execution/       DOE scripts; new_workspace, init_here, addon, upgrade and lib/doe_template are template-only
templates/       starter CONTEXT.md
hooks/           SessionStart hook source
setup/           mini setup and the timeout shim
frameworks/      IAE, BPO
windows/         frame.ps1, Install-Frameworks.ps1, framework-guard.ps1
syntax/          the Plain English reply style
tests/           unit tests and the before/after benchmark
```
