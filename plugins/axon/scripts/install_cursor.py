#!/usr/bin/env python3
"""Install the AXON Kit Cursor adapter into a Git repository."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import sys

import bundle_sync
import install_common
import install_registry
from axon_state.platforms import COMMANDS, capability

COMMAND_PREFIX = "axon"
EXCLUDE_START = "# axon:cursor:start"
EXCLUDE_END = "# axon:cursor:end"
CURSOR_CAPABILITY = capability("cursor")
AXON_CURSOR_HOOK_SUFFIX = "hooks/cursor-before-shell"


def resolve_cursor_hooks_home(hooks_home: str | None = None) -> pathlib.Path:
    """User-level Cursor config dir that holds hooks.json (default ~/.cursor)."""
    root = pathlib.Path(
        hooks_home
        or os.environ.get("CURSOR_HOOKS_HOME")
        or pathlib.Path.home() / ".cursor"
    ).expanduser()
    return root.resolve()


def _is_axon_cursor_shell_hook(entry: object, expected: pathlib.Path) -> bool:
    if not isinstance(entry, dict):
        return False
    command = entry.get("command")
    if not isinstance(command, str) or not command.strip():
        return False
    candidate = pathlib.Path(command).expanduser()
    try:
        if candidate.resolve() == expected.resolve():
            return True
    except OSError:
        pass
    normalized = command.replace("\\", "/")
    return normalized.endswith("/" + AXON_CURSOR_HOOK_SUFFIX) or normalized.endswith(
        AXON_CURSOR_HOOK_SUFFIX
    )


def ensure_cursor_user_hooks(
    common_bundle: pathlib.Path,
    hooks_home: pathlib.Path | None = None,
) -> pathlib.Path:
    """Idempotently merge AXON beforeShellExecution into user-global hooks.json.

    Preserves non-AXON entries. Raises ValueError if hooks.json exists but is
    not valid JSON (fail closed — do not silently overwrite user config).
    """
    home = resolve_cursor_hooks_home(str(hooks_home) if hooks_home else None)
    if hooks_home is not None:
        home = pathlib.Path(hooks_home).expanduser().resolve()
    home.mkdir(parents=True, exist_ok=True)
    hooks_path = home / "hooks.json"
    adapter = (common_bundle / "hooks" / "cursor-before-shell").resolve()
    entry = {"command": str(adapter), "failClosed": False}

    if hooks_path.exists():
        raw = hooks_path.read_text(encoding="utf-8")
        try:
            data = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"corrupt Cursor hooks.json at {hooks_path}; fix or remove it "
                f"before AXON can merge the shell hook ({exc})"
            ) from exc
        if not isinstance(data, dict):
            raise ValueError(f"corrupt Cursor hooks.json at {hooks_path}: root must be an object")
    else:
        data = {}

    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"corrupt Cursor hooks.json at {hooks_path}: hooks must be an object")
    before = hooks.get("beforeShellExecution")
    if before is None:
        before = []
    if not isinstance(before, list):
        raise ValueError(
            f"corrupt Cursor hooks.json at {hooks_path}: "
            "beforeShellExecution must be an array"
        )
    kept = [item for item in before if not _is_axon_cursor_shell_hook(item, adapter)]
    kept.append(entry)
    hooks["beforeShellExecution"] = kept
    data["hooks"] = hooks
    hooks_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return hooks_path


def resolve_common_bundle(common_root: str | None = None) -> pathlib.Path:
    return install_common.resolve_common_bundle("cursor", common_root)


def load_command_hygiene_digest(plugin_root: pathlib.Path) -> str:
    """Read the single-source-of-truth hygiene digest AXON injects at Claude's SessionStart.

    Cursor has no per-session hook that can inject text into the agent's context the way
    Claude's SessionStart does, so its always-applied rule.mdc (and the global command
    bootstrap) carry this same text statically, substituted in at install time. Raises
    rather than falling back to an unexpanded placeholder, so a missing/renamed digest
    source breaks the install loudly instead of quietly shipping a thinner rule file.
    """
    digest_path = plugin_root / "skills" / "task-state" / "command-hygiene-digest.md"
    try:
        return digest_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RuntimeError(
            f"AXON command-hygiene digest missing at {digest_path}; "
            "cursor install cannot render its hygiene rules"
        ) from exc


def resolve_global_commands_dir(commands_root: str | None = None) -> pathlib.Path:
    root = pathlib.Path(
        commands_root
        or os.environ.get("CURSOR_COMMANDS_HOME")
        or pathlib.Path.home() / ".cursor" / "commands"
    ).expanduser()
    return root.resolve()


# Cursor user-level rules cannot be installed as an alwaysApply file, so global command files
# must carry the bootstrap that rule.mdc supplies in project mode.
GLOBAL_BOOTSTRAP = (
    "\n## AXON bootstrap (user-level entrypoint)\n\n"
    "This is a global Cursor command. Before running the workflow:\n\n"
    "1. Read `{{COMMON_BUNDLE}}/skills/using-axon/SKILL.md`.\n"
    "2. Read `{{COMMON_BUNDLE}}/commands/{{COMMAND}}.md` and load referenced skills from "
    "`{{COMMON_BUNDLE}}/skills/`.\n"
    "3. Treat `{{COMMON_BUNDLE}}` as the stable literal AXON root. `CLAUDE_PLUGIN_ROOT` is a "
    "loading alias only; never execute an unexpanded variable path.\n"
    "4. Follow the shared interaction contract and never hand-edit `.planning` state.\n"
    "5. Command hygiene applies to every shell command you issue, not only AXON state calls:\n\n"
    "{{COMMAND_HYGIENE_DIGEST}}\n"
)


def render_command(
    template: str,
    command: str,
    common_bundle_text: str,
    hygiene_digest: str,
    *,
    with_bootstrap: bool,
) -> str:
    body = template + GLOBAL_BOOTSTRAP if with_bootstrap else template
    rendered = (
        body.replace("{{COMMAND}}", command)
        .replace("{{SLASH_ID}}", slash_id(command))
        .replace("{{COMMON_BUNDLE}}", common_bundle_text)
        .replace("{{COMMAND_HYGIENE_DIGEST}}", hygiene_digest)
    )
    # Trailing, never leading: the file opens with YAML front matter that Cursor parses
    # for `description`, and a marker above it would break that.
    return rendered.rstrip("\n") + "\n\n" + install_common.AXON_GENERATED_MARKER + "\n"


def slash_id(command: str) -> str:
    """The slash command this file installs, as the user types it in Cursor.

    Named in the description so the picker does not make `about` look like a bare
    `/about` — the spelling Copilot and Codex use, which AXON does not claim here.
    """
    return "axon" if command == "axon" else f"{COMMAND_PREFIX}-{command}"


def prune_generated(commands_dir: pathlib.Path) -> tuple[list[str], list[str]]:
    """Drop generated files whose command left COMMANDS, and say what happened.

    Supersedes the old hardcoded `axon-axon.md` unlink: that name is simply one stale
    generated name among the others (`axon-make-doc.md`, `axon-make-listing.md`,
    `axon-marketplace.md` are the ones users actually hit).
    """
    removed, kept = install_common.prune_stale_commands(
        commands_dir, COMMAND_PREFIX, CURSOR_CAPABILITY.command_extension
    )
    install_common.report_prune(commands_dir, removed, kept)
    return removed, kept


def command_filename(command: str) -> str:
    return install_common.axon_command_filename(
        command, COMMAND_PREFIX, CURSOR_CAPABILITY.command_extension
    )


def git_output(target: pathlib.Path, *args: str) -> str:
    return install_common.git_output(target, *args)


def update_local_exclude(target: pathlib.Path) -> pathlib.Path:
    exclude_path = pathlib.Path(git_output(target, "rev-parse", "--git-path", "info/exclude"))
    if not exclude_path.is_absolute():
        exclude_path = target / exclude_path
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    current = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    rules = (
        "/.cursor/commands/axon.md",
        "/.cursor/commands/axon-*.md",
        "/.cursor/rules/axon.mdc",
    )
    block = f"{EXCLUDE_START}\n" + "\n".join(rules) + f"\n{EXCLUDE_END}\n"
    if EXCLUDE_START in current and EXCLUDE_END in current:
        before, rest = current.split(EXCLUDE_START, 1)
        _, after = rest.split(EXCLUDE_END, 1)
        merged = before.rstrip() + "\n\n" + block + after.lstrip("\n")
    else:
        merged = current.rstrip() + "\n\n" + block if current.strip() else block
    exclude_path.write_text(merged, encoding="utf-8")
    return exclude_path


def install(target: pathlib.Path, plugin_root: pathlib.Path, common_root: str | None = None) -> tuple[pathlib.Path, pathlib.Path]:
    hygiene_digest = load_command_hygiene_digest(plugin_root)
    common_bundle = resolve_common_bundle(common_root)
    bundle_sync.refresh_common_bundle(plugin_root, common_bundle)

    cursor_root = target / ".cursor"
    legacy_bundle = cursor_root / "axon"
    commands_dir = cursor_root / "commands"
    rules_dir = cursor_root / "rules"
    commands_dir.mkdir(parents=True, exist_ok=True)
    rules_dir.mkdir(parents=True, exist_ok=True)

    if legacy_bundle.exists():
        shutil.rmtree(legacy_bundle)

    template = (plugin_root / "platforms/cursor/command-template.md").read_text(
        encoding="utf-8"
    )
    common_bundle_text = str(common_bundle)
    for command in COMMANDS:
        rendered = render_command(
            template, command, common_bundle_text, hygiene_digest, with_bootstrap=False
        )
        (commands_dir / command_filename(command)).write_text(rendered, encoding="utf-8")

    # After the write loop, never before: an interrupted install must not leave the
    # directory with fewer commands than it started with.
    prune_generated(commands_dir)

    rule = (
        (plugin_root / "platforms/cursor/rule.mdc").read_text(encoding="utf-8")
        .replace("{{COMMON_BUNDLE}}", common_bundle_text)
        .replace("{{COMMAND_HYGIENE_DIGEST}}", hygiene_digest)
    )
    (rules_dir / "axon.mdc").write_text(rule, encoding="utf-8")
    exclude_path = update_local_exclude(target)
    ensure_cursor_user_hooks(common_bundle)
    install_registry.record_install("cursor", "project", target, common_root)
    return common_bundle, exclude_path


def install_global(
    plugin_root: pathlib.Path,
    common_root: str | None = None,
    commands_root: str | None = None,
) -> pathlib.Path:
    """Install user-level Cursor commands so every project sees the axon-* commands.

    No Git repository and no .git/info/exclude — the entrypoints live in the user's global
    Cursor commands directory and carry the bootstrap rule.mdc would otherwise supply.
    """
    hygiene_digest = load_command_hygiene_digest(plugin_root)
    common_bundle = resolve_common_bundle(common_root)
    bundle_sync.refresh_common_bundle(plugin_root, common_bundle)

    commands_dir = resolve_global_commands_dir(commands_root)
    commands_dir.mkdir(parents=True, exist_ok=True)

    template = (plugin_root / "platforms/cursor/command-template.md").read_text(encoding="utf-8")
    common_bundle_text = str(common_bundle)
    for command in COMMANDS:
        rendered = render_command(
            template, command, common_bundle_text, hygiene_digest, with_bootstrap=True
        )
        (commands_dir / command_filename(command)).write_text(rendered, encoding="utf-8")

    prune_generated(commands_dir)

    # Merge hooks before registry write so a corrupt hooks.json cannot leave
    # a recorded install without the AXON beforeShellExecution entry.
    ensure_cursor_user_hooks(common_bundle)
    install_registry.record_install("cursor", "global", commands_dir, common_root)
    return commands_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", help="Target Git repository; defaults to current directory")
    parser.add_argument(
        "--global",
        dest="global_mode",
        action="store_true",
        help="Install user-level Cursor commands instead of project-local adapters",
    )
    parser.add_argument("--yes", action="store_true", help="Skip interactive confirmation")
    parser.add_argument(
        "--common-root",
        help="User-level AXON common root; defaults to AXON_COMMON_HOME or ~/.axon",
    )
    args = parser.parse_args()

    if args.global_mode and args.target:
        parser.error("--global cannot be combined with --target")

    plugin_root = pathlib.Path(__file__).resolve().parents[1]
    if args.global_mode:
        commands_dir = install_global(plugin_root, args.common_root)
        hooks_path = resolve_cursor_hooks_home() / "hooks.json"
        print("Installed AXON Kit Cursor global commands")
        print(f"Commands: {commands_dir}")
        print(f"User hooks merged: {hooks_path}")
        print("Reload Cursor, then run /axon to call the assistant or an axon workflow command.")
        return 0

    target = pathlib.Path(args.target).resolve() if args.target else pathlib.Path.cwd().resolve()
    if not (target / ".git").exists():
        parser.error(f"target is not a Git repository: {target}")
    if target == plugin_root or target.is_relative_to(plugin_root):
        parser.error("refusing to install the adapter into its own source tree")

    if args.target is None and not args.yes:
        print("AXON Kit Cursor adapter will be installed into:")
        print(f"  {target}")
        print()
        print("Generated AXON entrypoints will be kept local via .git/info/exclude.")
        print("Existing Cursor files outside AXON-owned paths are preserved.")
        print(f"Common AXON runtime will be refreshed in {resolve_common_bundle(args.common_root)}.")
        print()
        print("1. Install here")
        print("q. Cancel")
        try:
            choice = input("Choose [1/q]: ").strip().lower()
        except EOFError:
            print("Cancelled: confirmation is required. Run interactively or pass --yes.")
            return 2
        if choice != "1":
            print("Installation cancelled. No files were changed.")
            return 0

    common_bundle, exclude_path = install(target, plugin_root, args.common_root)
    hooks_path = resolve_cursor_hooks_home() / "hooks.json"

    print(f"Installed AXON Kit Cursor adapter in {target}")
    print(f"Common AXON runtime refreshed in {common_bundle}")
    print(f"Local Git exclusions updated in {exclude_path}")
    print(f"User hooks merged: {hooks_path}")
    print("Reload Cursor, then run /axon to call the assistant or an axon workflow command.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
