#!/usr/bin/env python3
"""Install the AXON Kit Gemini CLI adapter.

Gemini CLI is a DISTINCT host from Antigravity. Both read `~/.gemini/`, but this
adapter writes its command entrypoints to `.gemini/commands/axon-*.toml` and scopes its
GEMINI.md guidance with the `axon:gemini-cli` markers, so it coexists with the
Antigravity adapter's `axon:antigravity` block in the same GEMINI.md without either
overwriting the other.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import subprocess
import sys

try:  # Python 3.11+; the guard below is version-independent without it.
    import tomllib
except ImportError:  # pragma: no cover - exercised only on 3.10
    tomllib = None

import bundle_sync
import install_common
import install_registry
from axon_state.platforms import COMMANDS, capability

START = "<!-- axon:gemini-cli:start -->"
END = "<!-- axon:gemini-cli:end -->"
EXCLUDE_START = "# axon:gemini-cli:start"
EXCLUDE_END = "# axon:gemini-cli:end"
GEMINI_CAPABILITY = capability("gemini")
# Emitted into every generated `.toml`; the only thing that makes a file ours.
GENERATED_MARKER = "# axon:generated"
LEGACY_COMMAND_TEMPLATE = """---
description: "Run the AXON Kit {{COMMAND}} workflow"
---

Use AXON Kit command `{{COMMAND}}` with the arguments supplied after this command name.

Read `{{COMMON_BUNDLE}}/commands/{{COMMAND}}.md` completely, then follow it. Load referenced
skills from `{{COMMON_BUNDLE}}/skills/`. Present any choice with the native `ask_user` tool.
Treat `{{COMMON_BUNDLE}}` as the stable literal AXON root and invoke
`{{COMMON_BUNDLE}}/scripts/axon-state.cmd --repo . ...` without shell variables.
"""


def update_local_exclude(target: pathlib.Path) -> pathlib.Path | None:
    """Keep the generated `.gemini/commands` entrypoints out of Git.

    They embed a machine-local absolute common-bundle path, so they must never be
    committed. Best-effort: returns None when ``target`` is not a Git repo. Uses a
    scoped marker block so it coexists with the Antigravity exclude block.
    """
    if not (target / ".git").exists():
        return None
    raw = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "--git-path", "info/exclude"],
        capture_output=True, text=True,
    ).stdout.strip()
    if not raw:
        return None
    exclude_path = pathlib.Path(raw)
    if not exclude_path.is_absolute():
        exclude_path = target / exclude_path
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    current = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    block = f"{EXCLUDE_START}\n/.gemini/commands/\n{EXCLUDE_END}\n"
    if EXCLUDE_START in current and EXCLUDE_END in current:
        before, rest = current.split(EXCLUDE_START, 1)
        _, after = rest.split(EXCLUDE_END, 1)
        merged = before.rstrip() + "\n\n" + block + after.lstrip("\n")
    else:
        merged = current.rstrip() + "\n\n" + block if current.strip() else block
    exclude_path.write_text(merged, encoding="utf-8")
    return exclude_path


def resolve_common_bundle(common_root: str | None = None) -> pathlib.Path:
    return install_common.resolve_common_bundle("gemini", common_root)


def resolve_global_commands_dir(commands_root: str | None = None) -> pathlib.Path:
    root = pathlib.Path(
        commands_root
        or os.environ.get("GEMINI_COMMANDS_HOME")
        or pathlib.Path.home() / ".gemini" / "commands"
    ).expanduser()
    return root.resolve()


def resolve_global_gemini_path(gemini_path: str | None = None) -> pathlib.Path:
    path = pathlib.Path(
        gemini_path
        or os.environ.get("GEMINI_GLOBAL_GEMINI")
        or pathlib.Path.home() / ".gemini" / "GEMINI.md"
    ).expanduser()
    return path.resolve()


def merge_gemini(target: pathlib.Path, content: str) -> None:
    """Merge our scoped block into GEMINI.md, preserving any other host's block.

    Only the region between our own START/END markers is ever rewritten, so an
    Antigravity (`axon:antigravity`) block in the same file is left untouched.
    """
    block = f"{START}\n{content.rstrip()}\n{END}\n"
    if not target.exists():
        target.write_text(block, encoding="utf-8")
        return
    current = target.read_text(encoding="utf-8")
    if START in current and END in current:
        before, rest = current.split(START, 1)
        _, after = rest.split(END, 1)
        merged = before.rstrip() + "\n\n" + block + after.lstrip("\n")
    else:
        merged = current.rstrip() + "\n\n" + block
    target.write_text(merged, encoding="utf-8")


def _command_filename(command: str, suffix: str) -> str:
    return f"axon{suffix}" if command == "axon" else f"axon-{command}{suffix}"


def _is_owned_legacy_markdown_command(path: pathlib.Path, command: str) -> bool:
    """Recognize the exact old AXON Gemini template without claiming user files."""
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    prefix = "Read `"
    suffix = f"/commands/{command}.md` completely, then follow it."
    if prefix not in content:
        return False
    _, remainder = content.split(prefix, 1)
    if suffix not in remainder:
        return False
    common_bundle, _ = remainder.split(suffix, 1)
    expected = (
        LEGACY_COMMAND_TEMPLATE.replace("{{COMMAND}}", command)
        .replace("{{COMMON_BUNDLE}}", common_bundle)
    )
    return content == expected


def _is_owned_command(path: pathlib.Path) -> bool:
    """Recognize a generated entrypoint by its marker, never by its name.

    `.toml` is Gemini CLI's own custom-command format, so at migration time an
    existing `axon*.toml` can only have been written by the user — AXON never wrote
    one before. Ownership is therefore claimed by the marker this installer emits,
    not by the `axon*` filename.

    Anchored to the first line: a user command that merely quotes the marker in its
    prompt (a command documenting AXON's own conventions is the obvious case) is not
    ours to overwrite.
    """
    try:
        # A file we cannot decode is by definition not one we wrote — PowerShell's
        # default UTF-16 output is the common case, and crashing the installer over
        # someone else's file is the opposite of leaving it alone.
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    # An editor that adds a BOM must not turn our own file into "theirs", which would
    # make every later refresh skip it and nag about it forever.
    return content.lstrip("﻿").startswith(GENERATED_MARKER)


def _is_illegal_in_toml_string(ch: str) -> bool:
    """TOML forbids every control character in a string except tab.

    A newline is legal inside a multi-line literal, but a path containing one would
    still silently change meaning, so it is refused with the rest.
    """
    code = ord(ch)
    return (code < 0x20 and ch != "\t") or code == 0x7F


def _validate_bundle_path(bundle_text: str) -> None:
    """Reject a bundle path a TOML literal string cannot carry.

    Called before the bundle is synced, not just before the commands are written:
    copying megabytes into a location we are about to refuse is wasted work.
    """
    illegal = sorted({ch for ch in bundle_text if _is_illegal_in_toml_string(ch)})
    if "'''" not in bundle_text and not illegal:
        return
    detail = (
        f"control character(s) {[hex(ord(ch)) for ch in illegal]}"
        if illegal
        else "the sequence '''"
    )
    raise ValueError(
        f"refusing to generate Gemini CLI commands: the AXON bundle path "
        f"{bundle_text!r} cannot be embedded in a TOML literal string — it contains "
        f"{detail}. Move the bundle to a path without them."
    )


def _validate_rendered_command(rendered: str, command: str, bundle_text: str) -> None:
    """Refuse to install an entrypoint Gemini CLI could not read.

    The template embeds the bundle path in a TOML literal string, which cannot be
    escaped: `'''` would terminate it early, and every control character except tab is
    illegal inside a TOML string while being perfectly legal in a POSIX filename. Both
    are rejected without tomllib, so the guard is whole on Python 3.10 too — tomllib
    then re-checks the assembled file when the interpreter provides it, rather than
    being the only thing standing between a bad path and 26 unreadable commands.
    """
    _validate_bundle_path(bundle_text)
    if tomllib is None:
        return
    try:
        parsed = tomllib.loads(rendered)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(
            f"refusing to install unparseable Gemini CLI command {command!r}: {exc}"
        ) from exc
    if bundle_text not in parsed.get("prompt", ""):
        raise ValueError(
            f"refusing to install Gemini CLI command {command!r}: the bundle path did "
            "not survive TOML encoding intact."
        )


def _write_atomic(path: pathlib.Path, content: str) -> None:
    """Replace ``path`` in one step so no reader ever sees a half-written file.

    A truncated write would leave a file that no longer starts with the ownership
    marker, i.e. one AXON can never reclaim and would report back to the user as
    their own.
    """
    tmp = path.with_name(path.name + ".axon-tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def _remove_legacy_markdown_commands(
    commands_dir: pathlib.Path, commands: list[str]
) -> None:
    """Remove only legacy command files the AXON Gemini adapter owned."""
    for command in commands:
        legacy = commands_dir / _command_filename(command, ".md")
        if legacy.exists() and _is_owned_legacy_markdown_command(legacy, command):
            legacy.unlink()


def _write_commands(
    commands_dir: pathlib.Path, template: str, common_bundle_text: str
) -> list[str]:
    """Write the generated entrypoints; return the commands skipped as user-owned.

    Renders and validates everything before touching the directory: an entrypoint the
    host cannot parse is worthless, and deleting the `.md` fallback next would leave
    the user with no way to run AXON at all. That combination is what made the
    backslash-escape bug catastrophic rather than merely broken.

    Then writes, and only then drops the superseded `.md`, so an interrupted or
    permission-denied write can never leave the user with neither format. A command
    whose `.toml` is user-owned keeps its legacy `.md` too — replacing nothing is
    better than removing the only entrypoint that still works.
    """
    suffix = GEMINI_CAPABILITY.command_extension or ".toml"
    rendered_by_command = {
        command: (
            template
            .replace("{{COMMAND}}", command)
            .replace("{{COMMON_BUNDLE}}", common_bundle_text)
        )
        for command in COMMANDS
    }
    for command, rendered in rendered_by_command.items():
        _validate_rendered_command(rendered, command, common_bundle_text)

    commands_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    skipped: list[str] = []
    for command, rendered in rendered_by_command.items():
        path = commands_dir / _command_filename(command, suffix)
        # `is_symlink` catches a dangling symlink, which `exists()` reports as absent
        # and which a plain write would follow or fail on.
        if (path.exists() or path.is_symlink()) and not _is_owned_command(path):
            skipped.append(path.name)
            continue
        _write_atomic(path, rendered)
        written.append(command)
    _remove_legacy_markdown_commands(commands_dir, written)
    # Generated `.toml` of commands that left COMMANDS: only marker-owned files go.
    removed, kept = install_common.prune_stale_commands(
        commands_dir, "axon", suffix, lambda path, _prefix, _ext: _is_owned_command(path)
    )
    install_common.report_prune(commands_dir, removed, kept)
    if skipped:
        # Degrade honestly and loudly: those commands are simply absent from Gemini
        # CLI until the user moves their own file out of the way.
        print(
            f"Gemini CLI: kept {len(skipped)} user-owned file(s) in {commands_dir} and "
            f"installed no AXON command for them: {', '.join(skipped)}. "
            "Move or delete them to let AXON manage those names.",
            file=sys.stderr,
        )
    return skipped


def install(
    target: pathlib.Path,
    plugin_root: pathlib.Path,
    common_root: str | None = None,
) -> tuple[pathlib.Path, pathlib.Path]:
    """Install a per-project Gemini CLI adapter into ``target`` (a repo root)."""
    common_bundle = resolve_common_bundle(common_root)
    _validate_bundle_path(str(common_bundle))
    bundle_sync.refresh_common_bundle(plugin_root, common_bundle)
    common_bundle_text = str(common_bundle)

    template = (plugin_root / "platforms/gemini/command-template.toml").read_text(
        encoding="utf-8"
    )
    commands_dir = target / ".gemini" / "commands"
    _write_commands(commands_dir, template, common_bundle_text)

    gemini_target = target / "GEMINI.md"
    gemini = (
        (plugin_root / "platforms/gemini/GEMINI.md").read_text(encoding="utf-8")
        .replace("{{COMMON_BUNDLE}}", common_bundle_text)
    )
    merge_gemini(gemini_target, gemini)
    update_local_exclude(target)
    # Record the repo root (not the commands dir), matching Cursor/Antigravity, so a
    # later `refresh_all --all-registered` re-installs into the same place instead of
    # nesting `.gemini/commands/.gemini/commands/...`.
    install_registry.record_install("gemini", "project", target, common_root)
    return commands_dir, gemini_target


def install_global(
    plugin_root: pathlib.Path,
    common_root: str | None = None,
    commands_root: str | None = None,
    gemini_path: str | None = None,
) -> tuple[pathlib.Path, pathlib.Path]:
    """Install user-level Gemini CLI commands + global GEMINI.md guidance."""
    common_bundle = resolve_common_bundle(common_root)
    _validate_bundle_path(str(common_bundle))
    bundle_sync.refresh_common_bundle(plugin_root, common_bundle)
    common_bundle_text = str(common_bundle)

    template = (plugin_root / "platforms/gemini/command-template.toml").read_text(
        encoding="utf-8"
    )
    commands_dir = resolve_global_commands_dir(commands_root)
    _write_commands(commands_dir, template, common_bundle_text)

    gemini_target = resolve_global_gemini_path(gemini_path)
    gemini_target.parent.mkdir(parents=True, exist_ok=True)
    gemini = (
        (plugin_root / "platforms/gemini/GEMINI.md").read_text(encoding="utf-8")
        .replace("{{COMMON_BUNDLE}}", common_bundle_text)
    )
    merge_gemini(gemini_target, gemini)
    install_registry.record_install("gemini", "global", commands_dir, common_root)
    return commands_dir, gemini_target


def _plugin_root() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install the AXON Kit Gemini CLI adapter.")
    parser.add_argument("--global", dest="is_global", action="store_true")
    parser.add_argument("--target", help="Repo root for a per-project install.")
    parser.add_argument("--common-root")
    # Accepted for symmetry with the wizard's adapter invocation; this installer is
    # already non-interactive, so there is nothing to confirm.
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args(argv)
    plugin_root = _plugin_root()
    if args.is_global or not args.target:
        commands_dir, gemini_target = install_global(plugin_root, args.common_root)
    else:
        commands_dir, gemini_target = install(
            pathlib.Path(args.target).expanduser().resolve(), plugin_root, args.common_root
        )
    print(f"Gemini CLI commands: {commands_dir}")
    print(f"Gemini CLI guidance: {gemini_target} (scoped axon:gemini-cli block)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
