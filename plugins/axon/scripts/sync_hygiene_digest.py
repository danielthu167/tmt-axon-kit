#!/usr/bin/env python3
"""Embed the command-hygiene digest into every subagent dispatch surface.

A subagent never reads the session-start hook's output — it is dispatched with
its own definition and prompt. Those files used to end with a *pointer*
("the rules live in skills/task-state/SKILL.md"), and a pointer is not a rule:
the reviewer agent went on to write heredocs full of braces and `cp -R`, each
one costing the user a permission prompt.

So each surface carries the digest verbatim. Copies drift, therefore this script
is the only writer and ``test_hygiene_digest_sync`` is the guard: edit
``command-hygiene-digest.md``, run this, commit the result.

    python3 plugins/axon/scripts/sync_hygiene_digest.py [--check]

``--check`` writes nothing and exits non-zero if any surface is out of date,
which is what the test calls.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from axon_state.hygiene_digest import (  # noqa: E402
    END_MARKER,
    START_MARKER,
    digest_text,
    embedded_block,
    plugin_root,
    wrap,
)

#: Every surface that dispatches or defines a subagent. Globs, not a hand-kept
#: list — adding an agent or a prompt without the digest must fail the guard
#: rather than pass unnoticed, which is how the three hand-kept registries in
#: TASK-128 went stale.
SURFACE_GLOBS = (
    "agents/*.md",
    "skills/*/*-prompt.md",
    # Reviewer prompts that predate the `-prompt.md` convention. A pattern, not a
    # filename, so the next one is discovered rather than remembered.
    "skills/*/*review*.md",
)

HEADING = "## Issuing shell commands"


def surfaces(root: pathlib.Path) -> list[pathlib.Path]:
    found: set[pathlib.Path] = set()
    for pattern in SURFACE_GLOBS:
        found.update(root.glob(pattern))
    return sorted(found)


def indent_of(text: str) -> str:
    """Match the surrounding block's indent.

    Prompts quoted inside a skill document are indented four spaces; agent
    definitions are not. Embedding at the wrong depth would break the quoted
    block it lands in.
    """
    marker = text.find(HEADING)
    if marker < 0:
        return ""
    line_start = text.rfind("\n", 0, marker) + 1
    return text[line_start:marker]


def rewrite(text: str, digest: str) -> str:
    """Replace an existing block, or append one under the shell-commands heading."""
    indent = indent_of(text)
    block = wrap(digest, indent)

    start = text.find(f"{indent}{START_MARKER}")
    if start >= 0:
        end = text.find(END_MARKER, start)
        if end < 0:
            raise ValueError("unterminated digest block")
        return text[:start] + block + text[end + len(END_MARKER) + 1:]

    heading = text.find(HEADING)
    if heading < 0:
        # Named, because the globs are patterns now: a file can match
        # `skills/*/*review*.md` without being a dispatch prompt, and a bare
        # traceback would not say which one.
        raise ValueError(
            f"no '{HEADING}' heading to anchor the digest under; either add that "
            f"section or narrow SURFACE_GLOBS so this file is not treated as a "
            f"subagent dispatch surface")
    nxt = text.find(f"\n{indent}## ", heading + len(HEADING))
    cut = nxt + 1 if nxt >= 0 else len(text)
    return text[:cut] + block + "\n" + text[cut:]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    root = plugin_root()
    digest = digest_text(root)
    stale: list[str] = []

    for path in surfaces(root):
        text = path.read_text(encoding="utf-8")
        if embedded_block(text) == digest:
            continue
        stale.append(str(path.relative_to(root)))
        if not args.check:
            path.write_text(rewrite(text, digest), encoding="utf-8")

    if args.check and stale:
        print("hygiene digest out of date in:", file=sys.stderr)
        for name in stale:
            print(f"  {name}", file=sys.stderr)
        print("run: python3 plugins/axon/scripts/sync_hygiene_digest.py",
              file=sys.stderr)
        return 1

    if stale and not args.check:
        for name in stale:
            print(f"updated {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
