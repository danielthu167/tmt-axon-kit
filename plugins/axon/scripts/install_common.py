#!/usr/bin/env python3
"""Shared helpers for the per-host AXON installers.

De-duplicated verbatim from the individual ``install_<host>.py`` adapters so the
common-bundle path convention and the git query live in exactly one place. Every
host-specific detail (markers, env-var names, command rendering, exclude blocks)
stays in each adapter — only the byte-identical primitives live here.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
from typing import Callable

from axon_state.platforms import COMMANDS

# Ownership marker for the Markdown entrypoints the thin adapters generate. Unlike
# Gemini's first-line ``# axon:generated``, this one is appended as the LAST line:
# these files open with YAML front matter, and anything above the ``---`` would break
# the host's parse of ``description``. Ownership is therefore never decided by position
# alone — it is always paired with the generated-filename check below.
AXON_GENERATED_MARKER = "<!-- axon:generated -->"

# Two phrases every generated Markdown entrypoint has carried since the first release,
# used to reclaim files written before the marker existed.
_LEGACY_SIGNATURE = "Use AXON Kit command "


def resolve_common_bundle(host: str, common_root: str | None = None) -> pathlib.Path:
    """Resolve the per-host copy of the shared command bundle.

    Path convention is identical across hosts: ``<common root>/<host>/axon`` where
    the common root is ``common_root`` → ``$AXON_COMMON_HOME`` → ``~/.axon``.
    """
    root = pathlib.Path(
        common_root
        or os.environ.get("AXON_COMMON_HOME")
        or pathlib.Path.home() / ".axon"
    ).expanduser()
    return (root / host / "axon").resolve()


def axon_command_filename(command: str, prefix: str, extension: str) -> str:
    """The basename an adapter generates for one command.

    ``COMMANDS`` contains ``"axon"``, and that one renders as ``axon<ext>`` — *not*
    ``<prefix>-axon<ext>``, which is a stale leftover from an older release.

    The writers call this and so does :func:`axon_command_filenames`, which prune
    consults. One formula, so generation and prune cannot drift into a state where the
    prune deletes a file the write loop just produced.
    """
    if command == "axon":
        return f"axon{extension}"
    return f"{prefix}-{command}{extension}"


def axon_command_filenames(prefix: str, extension: str) -> set[str]:
    """Basenames the adapters generate for the current ``COMMANDS``."""
    return {
        axon_command_filename(command, prefix, extension) for command in COMMANDS
    }


def _command_from_filename(name: str, prefix: str, extension: str) -> str:
    stem = name[: -len(extension)] if extension and name.endswith(extension) else name
    if stem == "axon":
        return "axon"
    marker = f"{prefix}-"
    return stem[len(marker):] if stem.startswith(marker) else stem


def is_axon_generated_command(
    path: pathlib.Path, prefix: str, extension: str
) -> bool:
    """True when this Markdown entrypoint was written by an AXON adapter.

    Two rungs. The marker is authoritative for anything installed from this release on.
    The legacy rung reclaims files generated before the marker existed, and it must name
    *this* file's command: a user command that happens to quote AXON's template while
    documenting a different command is not ours to delete.

    A file we cannot read or decode is by definition not one we wrote, so it is kept —
    the same call Gemini's adapter makes.
    """
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if AXON_GENERATED_MARKER in content:
        return True
    command = _command_from_filename(path.name, prefix, extension)
    return _LEGACY_SIGNATURE in content and f"/commands/{command}.md" in content


def prune_stale_commands(
    directory: pathlib.Path,
    prefix: str,
    extension: str,
    is_generated: Callable[[pathlib.Path, str, str], bool] = is_axon_generated_command,
) -> tuple[list[str], list[str]]:
    """Delete generated entrypoints whose command no longer exists.

    Returns ``(removed, kept_user_owned)``. A file is removed only when all four hold:
    it lives in the adapter's own directory, its name is one an adapter would generate,
    it is recognised as AXON-generated, and its command is gone from ``COMMANDS``.
    Anything else is left alone and reported, never deleted.

    ``is_generated`` is injectable so that moving ownership into a front-matter key —
    the fallback if a host ever chokes on the trailing marker — costs one function.

    Symlinks: ownership is judged by reading *through* the link, and ``unlink`` then
    removes the link itself, never its target. That asymmetry is deliberate — AXON owns
    the entry in this directory, not whatever a user pointed it at.
    """
    if not directory.is_dir():
        return [], []
    current = axon_command_filenames(prefix, extension)
    removed: list[str] = []
    kept: list[str] = []
    for path in sorted(directory.iterdir()):
        name = path.name
        if not name.endswith(extension) or name in current:
            continue
        if name != f"axon{extension}" and not name.startswith(f"{prefix}-"):
            continue
        if is_generated(path, prefix, extension):
            path.unlink()
            removed.append(name)
        else:
            kept.append(name)
    return removed, kept


def report_prune(directory: pathlib.Path, removed: list[str], kept: list[str]) -> None:
    """Say what was pruned and what was left alone — degrade honestly, and loudly."""
    if removed:
        print(
            f"AXON: removed {len(removed)} stale command file(s) from {directory}: "
            f"{', '.join(removed)}",
            file=sys.stderr,
        )
    if kept:
        # Deliberately not called "user-owned": a subdirectory, a dangling symlink or a
        # file AXON cannot decode lands here too. All of them are kept; only the reason
        # differs, and claiming to know which would be a guess.
        print(
            f"AXON: left {len(kept)} file(s) in {directory} untouched (not recognised "
            f"as AXON-generated): {', '.join(kept)}. Move or delete them to let AXON "
            "manage those names.",
            file=sys.stderr,
        )


def git_output(target: pathlib.Path, *args: str) -> str:
    """Run ``git -C <target> <args>`` and return trimmed stdout (checked)."""
    result = subprocess.run(
        ["git", "-C", str(target), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()
