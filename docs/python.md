# Python in a DOE workspace

## The rule
- Core scripts in `execution/` are **stdlib-only** and run with plain `python3`. No venv, no `pip install`.
- A script that needs packages declares them at the top, in a PEP 723 header, and runs with `uv run`:

```python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]
# ///
"""One line saying what this script does (execution/INDEX.md shows it)."""
import requests
```

```bash
uv run execution/tools/fetch_thing.py --flag x     # uv builds and caches the env on first run
```

- uv keeps one shared cache (`~/.cache/uv`), so there is no 160 MB `.venv` per workspace and no venv path to
  get wrong. A script's own sibling modules still import normally (`sys.path` holds the script's folder).
- Launchd jobs and anything else without a login shell call uv by absolute path: `/opt/homebrew/bin/uv`
  (`config.UV` in Python).
- Windows: `uv` installs with `winget install astral-sh.uv`. Core scripts need only `python`.
- A workspace made before DOE 2 may still have `.venv/`. `config.PYTHON` keeps using it so that workspace's
  own scripts keep their packages. Do not delete it while anything points at it.

## Why Layer 3 is Python (and when it would not be)

This gets re-asked every time someone reads "deterministic Python scripts" and wonders whether
C, C++, Rust or Go would be faster. **It would not be.** The answer is settled; do not reopen it
without new measurements.

Layer 3 is I/O-bound orchestration: shell out to a tool, call an HTTPS endpoint, shuffle JSON.
Measured on the mini, 2026-09-01:

| | |
|---|---|
| Python cold start, bare | 10–20 ms |
| Cold start + `requests` | 80 ms |
| Cold start + `googleapiclient` | 110 ms |
| One Google Sheets round trip | 200–600 ms |
| A directive run's budget (`RUN_TIMEOUT`) | 900,000 ms |

The interpreter is ~0.1s against network calls and model runs measured in seconds to minutes.
A compiled rewrite competes for **0.01%** of a run while costing a toolchain, a build step, and
a third language in a fleet that already runs Node and Python. C and C++ are worse still: no
stdlib HTTP/TLS/JSON, and manual string handling over untrusted API payloads is a security
liability, not an accuracy gain.

**Three rules that follow from this:**

1. **Get compiled speed by calling it, never by owning it.** ffmpeg and Pillow are C, numpy is C,
   polars is Rust. Reach for the library; do not write the language.
2. **Measure before you optimise anything, and measure the right thing.** The worked example is
   in this repo: `preflight_topic.py` took **658 seconds**, and the instinct was to parallelise its
   nine probes. Profiling showed one probe (`inbound_symlinks`) was 657.5s of it and the other
   eight were 0.5s combined — so concurrency would have bought 1.0008x. Pruning `~/Library` from
   the walk bought **18x**. The bottleneck is almost never the language and often not even the
   thing you assumed. See `HOME_PRUNE_DIRS` in `execution/lib/topics.py`.
3. **For genuinely independent I/O, reach for threads, not a rewrite.** `concurrent.futures.
   ThreadPoolExecutor` around independent API calls is stdlib and measured **3.1x** on
   `cockpit_snapshot.py` for about fifteen lines. The GIL does not apply — a thread releases it
   while blocked on a socket.

**The escape hatch, if a real CPU hot loop is ever *measured*** (not suspected): PyO3 to move that
one function to Rust while Python keeps the orchestration, or Go for a standalone daemon that must
ship as one binary to a host with no Python — the pain that already forced
`execution/local_webhook.py` to be stdlib-only. Go, not Rust, is the right reach there: faster
compiles, trivial concurrency, stdlib HTTP+JSON. **The measurement is the prerequisite, not a
formality.**
