#!/usr/bin/env python3
"""Refresh AXON Kit adapters for Claude Code, Codex, Cursor, Antigravity, Gemini CLI, and Copilot."""

from __future__ import annotations

import argparse
import pathlib
import sys

import install_antigravity
import install_cursor
import install_gemini
import install_registry
import install_wizard
from axon_state import core, source_home
from install_wizard import refresh_marketplace_host

# Adapter (generated-entrypoint) hosts map to their installer module; marketplace
# hosts are pulled via the CLI. Both sets derive from the canonical registry so the
# host coverage never drifts.
ADAPTER_MODULES = {
    "cursor": install_cursor,
    "antigravity": install_antigravity,
    "gemini": install_gemini,
}
MARKETPLACE_HOSTS = tuple(h for h in core.HOSTS if h not in ADAPTER_MODULES)


def require_git_repository(target: pathlib.Path, parser: argparse.ArgumentParser) -> None:
    if not (target / ".git").exists():
        parser.error(f"target is not a Git repository: {target}")


def _make_runtime() -> install_wizard.Runtime:
    return install_wizard.Runtime()


def refresh_registered(
    plugin_root: pathlib.Path,
    *,
    common_root: str | None = None,
    prune_first: bool = False,
) -> list[str]:
    """Refresh every install target recorded in ~/.axon/installs.json for this machine.

    Adapter hosts (Cursor/Antigravity/Gemini CLI) are re-copied fully. Marketplace hosts
    (Claude/Codex/Copilot) are pulled into cache; their residual reload reminders are
    returned so the caller can surface them (the reload itself is a user action).
    """
    if prune_first:
        install_registry.prune(common_root)
    # Refresh runs FROM the source checkout, so it is the natural heal for a moved
    # repo. The per-host loop below only reaches `record_install` for adapter hosts,
    # so recording here is what covers Claude/Codex/Copilot machines too.
    try:
        # No common_root, for the reason spelled out in `record_install`: this
        # fact must land in the reader's home, not the installer ledger's.
        source_home.record_source_home(plugin_root=plugin_root)
    except Exception:  # noqa: BLE001 -- never abort a refresh over a bookkeeping write
        pass
    reminders: list[str] = []
    for entry in install_registry.load_registry(common_root):
        host = entry.get("host")
        scope = entry.get("scope")
        path = entry.get("path")
        # Isolate each target: one bad entry (e.g. a project folder that is no longer a git
        # repo, so an adapter installer raises) must not abort the refresh of every later
        # target. Collect the failure as a reminder and keep going.
        try:
            if host in ADAPTER_MODULES:
                module = ADAPTER_MODULES[host]
                if scope == "global":
                    module.install_global(plugin_root, common_root)
                else:
                    module.install(pathlib.Path(path), plugin_root, common_root)
            elif host in MARKETPLACE_HOSTS:
                note = refresh_marketplace_host(
                    host,
                    _make_runtime(),
                    yes=True,
                    common_root=common_root,
                    plugin_root=plugin_root,
                )
                reminders.append(f"{host}: {note}")
            else:
                reminders.append(f"{host} {scope} {path}: skipped unknown host")
        except Exception as exc:  # noqa: BLE001 — degrade gracefully, never abort the batch
            reminders.append(f"{host} {scope} {path}: refresh failed ({exc})")
    return reminders


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        help="Target Git repository for thin per-project Cursor/Antigravity entrypoints. "
        "Omit to install user-level (global) entrypoints for every project on this machine.",
    )
    parser.add_argument(
        "--global",
        dest="global_mode",
        action="store_true",
        help="Install user-level entrypoints (synonym for omitting --target)",
    )
    parser.add_argument(
        "--common-root",
        help="User-level AXON common root; defaults to AXON_COMMON_HOME or ~/.axon",
    )
    parser.add_argument("--yes", action="store_true", help="Accepted for symmetry with installers")
    parser.add_argument(
        "--all-registered",
        action="store_true",
        help="Refresh every install target recorded in ~/.axon/installs.json for this machine.",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Drop registry entries whose target path no longer exists.",
    )
    args = parser.parse_args()

    if args.global_mode and args.target is not None:
        parser.error("--global cannot be combined with --target")

    plugin_root = pathlib.Path(__file__).resolve().parents[1]

    if args.all_registered:
        reminders = refresh_registered(
            plugin_root, common_root=args.common_root, prune_first=args.prune
        )
        print("AXON Kit registered-target refresh complete")
        for reminder in reminders:
            print(f"  {reminder}")
        return 0

    if args.prune:
        removed = install_registry.prune(args.common_root)
        print(f"Pruned {len(removed)} stale install target(s) from the registry.")
        for entry in removed:
            print(f"  {entry.get('host')} {entry.get('scope')} {entry.get('path')}")
        return 0

    if args.target is None:
        cursor_dir = install_cursor.install_global(plugin_root, args.common_root)
        antigravity_workflows, antigravity_gemini = install_antigravity.install_global(
            plugin_root,
            args.common_root,
        )
        try:
            gemini_commands, gemini_guidance = install_gemini.install_global(
                plugin_root,
                args.common_root,
            )
        except ValueError as exc:
            # One adapter refusing its own input must not cost the user the other
            # five hosts, and must not arrive as a traceback.
            gemini_commands = gemini_guidance = None
            gemini_error = str(exc)
        else:
            gemini_error = None
        print(
            "AXON Kit global refresh complete"
            if gemini_error is None
            else "AXON Kit global refresh finished with 1 host not installed"
        )
        print("Scope: user-level — every project on this machine")
        print()
        print("Cursor (user-level):")
        print(f"- Commands: {cursor_dir}")
        print()
        print("Antigravity (user-level):")
        print(f"- Workflows: {antigravity_workflows}")
        print(f"- Global guidance: {antigravity_gemini} (scoped axon:antigravity block)")
        print()
        print("Gemini CLI (user-level):")
        if gemini_error:
            print(f"- NOT INSTALLED: {gemini_error}")
        else:
            print(f"- Commands: {gemini_commands}")
            print(f"- Global guidance: {gemini_guidance} (scoped axon:gemini-cli block)")
        print()
        print("Claude Code refresh:")
        _print_marketplace_reminders()
        return 1 if gemini_error else 0

    target = pathlib.Path(args.target).resolve()
    require_git_repository(target, parser)
    if target == plugin_root or target.is_relative_to(plugin_root):
        parser.error("refusing to install adapters into the AXON source tree")

    cursor_bundle, cursor_exclude = install_cursor.install(
        target,
        plugin_root,
        args.common_root,
    )
    antigravity_bundle, antigravity_exclude = install_antigravity.install(
        target,
        plugin_root,
        args.common_root,
    )
    gemini_commands, gemini_guidance = install_gemini.install(
        target,
        plugin_root,
        args.common_root,
    )

    print("AXON Kit refresh complete")
    print(f"Target project: {target}")
    print()
    print("Common runtimes:")
    print(f"- Cursor: {cursor_bundle}")
    print(f"- Antigravity: {antigravity_bundle}")
    print(f"- Gemini CLI: {gemini_commands}")
    print()
    print("Project entrypoints:")
    print("- Cursor: .cursor/commands/axon*.md and .cursor/rules/axon.mdc")
    print("- Antigravity: .agent/workflows/axon*.md and GEMINI.md marker")
    print("- Gemini CLI: .gemini/commands/axon*.toml and GEMINI.md marker")
    print()
    print("Local Git exclusions:")
    print(f"- Cursor: {cursor_exclude}")
    print(f"- Antigravity: {antigravity_exclude}")
    print("- Gemini CLI: /.gemini/commands/ in .git/info/exclude")
    print()
    print(f"Gemini CLI guidance: {gemini_guidance}")
    print()
    print("Claude Code refresh:")
    _print_marketplace_reminders()
    return 0


def _print_marketplace_reminders() -> None:
    print('  claude plugin marketplace add "$TMT_MARKETPLACE"')
    print("  claude plugin install axon@tmt-plugins-official")
    print("  # If already installed: /plugin marketplace update tmt-plugins-official,")
    print("  # then /plugin update axon@tmt-plugins-official and restart Claude Code.")
    print()
    print("OpenAI Codex refresh:")
    print("  codex plugin remove axon@tmt-plugins-official")
    print("  codex plugin marketplace remove tmt-plugins-official")
    print('  codex plugin marketplace add "$TMT_MARKETPLACE"')
    print("  codex plugin add axon@tmt-plugins-official")
    print("  # Then open a new Codex thread.")
    print()
    print("GitHub Copilot refresh:")
    print("  copilot plugin uninstall axon")
    print('  copilot plugin marketplace add "$TMT_MARKETPLACE"')
    print("  copilot plugin install axon@tmt-plugins-official")
    print("  # Then start a new Copilot CLI session.")
    print()
    print("Reload Cursor and Antigravity after this command.")


if __name__ == "__main__":
    sys.exit(main())
