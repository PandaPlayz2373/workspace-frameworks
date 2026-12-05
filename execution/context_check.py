#!/usr/bin/env python3
"""Keep CONTEXT.md under 4 KB by moving its oldest items to CONTEXT-history.md.

Use when: CONTEXT.md is over 4 KB (the session-start hook also does this).
Run: python3 execution/context_check.py --fix
Takes: under a second

    python3 execution/context_check.py           # report size, exit 1 if over the cap
    python3 execution/context_check.py --fix     # move old items until it fits

CONTEXT.md is the current state, read at the start of every chat. Lists keep
their newest items at the top, so the oldest item is the last one in each
section. --fix takes items from the bottom of the biggest section first, and
touches "Where things live" last, because those paths stay true for longest.
Nothing is deleted: every moved item lands in CONTEXT-history.md under a dated
heading naming the section it came from.

Stdlib only. The SessionStart hook imports this module to trim automatically.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

CAP = 4096
# Moved last, in this order: the more durable a section, the later it goes.
DURABLE = ("where things live", "key files & decisions", "key decisions", "watch out for")


def split_sections(text: str) -> tuple[str, list[list]]:
    """(preamble, [[heading, [items...]], ...]) on `## ` headings."""
    parts = re.split(r"(?m)^(?=## )", text)
    preamble = parts[0] if parts and not parts[0].startswith("## ") else ""
    sections = []
    for part in parts:
        if not part.startswith("## "):
            continue
        heading, _, body = part.partition("\n")
        sections.append([heading, split_items(body)])
    return preamble, sections


def split_items(body: str) -> list[str]:
    """Top-level list items (with their continuation lines) or paragraphs."""
    items, cur = [], []
    for line in body.splitlines():
        starts_item = bool(re.match(r"^(?:[-*+]|\d+[.)])\s", line))
        if (starts_item or (not line.strip() and cur and not _in_list(cur))) and cur:
            items.append("\n".join(cur).rstrip())
            cur = []
        if line.strip() or cur:
            cur.append(line)
    if cur and "\n".join(cur).strip():
        items.append("\n".join(cur).rstrip())
    return [i for i in items if i.strip()]


def _in_list(cur: list[str]) -> bool:
    return bool(re.match(r"^(?:[-*+]|\d+[.)])\s", cur[0]))


def join(preamble: str, sections: list[list]) -> str:
    out = preamble.rstrip() + "\n\n" if preamble.strip() else ""
    for heading, items in sections:
        glue = "\n" if all(_in_list(i.splitlines()) for i in items) else "\n\n"
        out += heading + "\n" + (glue.join(items) + "\n" if items else "") + "\n"
    return out.rstrip() + "\n"


def size(text: str) -> int:
    return len(text.encode("utf-8"))


def priority(heading: str) -> int:
    h = heading[3:].strip().lower()
    for rank, name in enumerate(DURABLE):
        if h.startswith(name):
            return rank + 1
    return 0


def trim(text: str, cap: int = CAP) -> tuple[str, list[tuple[str, str]]]:
    """Return (new_text, [(section_heading, moved_item), ...])."""
    preamble, sections = split_sections(text)
    moved: list[tuple[str, str]] = []
    while size(join(preamble, sections)) > cap:
        # Keep every section's newest item while any section still has more.
        candidates = [s for s in sections if len(s[1]) > 1] or [s for s in sections if s[1]]
        if not candidates:
            # Only a preamble left that is itself too big: keep its first
            # paragraph, move the rest.
            paras = [p for p in preamble.split("\n\n") if p.strip()]
            if len(paras) <= 1:
                break
            moved.append(("(top of file)", paras.pop()))
            preamble = "\n\n".join(paras) + "\n"
            continue
        low = min(priority(s[0]) for s in candidates)
        pool = [s for s in candidates if priority(s[0]) == low]
        biggest = max(pool, key=lambda s: size("\n".join(s[1])))
        moved.append((biggest[0], biggest[1].pop()))
    return join(preamble, sections), moved


def history_block(moved: list[tuple[str, str]]) -> str:
    by_section: dict[str, list[str]] = {}
    for heading, item in moved:
        by_section.setdefault(heading.lstrip("# ").strip(), []).append(item)
    out = [f"## Moved from CONTEXT.md on {date.today().isoformat()}", ""]
    for name, items in by_section.items():
        out.append(f"### {name}")
        # Oldest first within the block reads naturally as history.
        out += list(reversed(items))
        out.append("")
    return "\n".join(out)


def fix(root: Path, cap: int = CAP) -> tuple[int, int, int]:
    """Trim CONTEXT.md in place. Returns (bytes_before, bytes_after, items_moved)."""
    ctx = root / "CONTEXT.md"
    text = ctx.read_text(encoding="utf-8")
    before = size(text)
    if before <= cap:
        return before, before, 0
    new, moved = trim(text, cap)
    if not moved:
        return before, before, 0
    hist = root / "CONTEXT-history.md"
    old = hist.read_text(encoding="utf-8") if hist.exists() else (
        "# Context history\n\nItems moved out of CONTEXT.md to keep it under 4 KB. "
        "Newest moves at the top. Nothing here is loaded automatically.\n\n")
    head, sep, rest = old.partition("\n## ")
    hist.write_text(head.rstrip() + "\n\n" + history_block(moved) + "\n" + (("## " + rest) if sep else ""),
                    encoding="utf-8")
    ctx.write_text(new, encoding="utf-8")
    return before, size(new), len(moved)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--cap", type=int, default=CAP)
    args = ap.parse_args()
    root = Path(args.path).resolve()
    ctx = root / "CONTEXT.md"
    if not ctx.exists():
        print("no CONTEXT.md")
        return 0
    if args.fix:
        before, after, n = fix(root, args.cap)
        if n:
            print(f"CONTEXT.md {before} -> {after} bytes; moved {n} item(s) to CONTEXT-history.md")
        else:
            print(f"CONTEXT.md is {before} bytes, within {args.cap}")
        return 0 if after <= args.cap else 1
    n = size(ctx.read_text(encoding="utf-8"))
    print(f"CONTEXT.md is {n} bytes (cap {args.cap})")
    return 0 if n <= args.cap else 1


if __name__ == "__main__":
    sys.exit(main())
