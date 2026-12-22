#!/usr/bin/env python3
"""Install the AXON Kit Antigravity adapter into a Git repository."""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys

import bundle_sync
import install_common
import install_registry
from axon_state.platforms import COMMANDS, capability

WORKFLOW_PREFIX = "axon"
START = "<!-- axon:antigravity:start -->"
END = "<!-- axon:antigravity:end -->"
EXCLUDE_START = "# axon:antigravity:start"
EXCLUDE_END = "# axon:antigravity:end"
ANTIGRAVITY_CAPABILITY = capability("antigravity")


def resolve_common_bundle(common_root: str | None = None) -> pathlib.Path:
    return install_common.resolve_common_bundle("antigravity", common_root)


def _mark_generated(rendered: str) -> str:
    """Append the ownership marker, after the body and never above the front matter."""
    return rendered.rstrip("\n") + "\n\n" + install_common.AXON_GENERATED_MARKER + "\n"


def render_workflow(template: str, command: str, common_bundle_text: str) -> str:
    return _mark_generated(
        template
        .replace("{{COMMAND}}", command)
        .replace("{{COMMON_BUNDLE}}", common_bundle_text)
    )


def render_menu(menu: str, common_bundle_text: str) -> str:
    """The `/axon` entrypoint comes from menu-workflow.md, not the command template.

    Marked for consistency rather than for prune safety: `axon.md` is always in the
    current-name set, so prune never asks who owns it — unless `axon` is one day renamed
    out of COMMANDS, which is exactly when the marker earns its keep.
    """
    return _mark_generated(menu.replace("{{COMMON_BUNDLE}}", common_bundle_text))


def workflow_filename(command: str) -> str:
    return install_common.axon_command_filename(
        command, WORKFLOW_PREFIX, ANTIGRAVITY_CAPABILITY.command_extension
    )


def prune_generated(workflows: pathlib.Path) -> tuple[list[str], list[str]]:
    removed, kept = install_common.prune_stale_commands(
        workflows, WORKFLOW_PREFIX, ANTIGRAVITY_CAPABILITY.command_extension
    )
    install_common.report_prune(workflows, removed, kept)
    return removed, kept


def resolve_global_workflows_dir(workflows_root: str | None = None) -> pathlib.Path:
    root = pathlib.Path(
        workflows_root
        or os.environ.get("ANTIGRAVITY_WORKFLOWS_HOME")
        or pathlib.Path.home() / ".gemini" / "antigravity" / "global_workflows"
    ).expanduser()
    return root.resolve()


def resolve_global_gemini_path(gemini_path: str | None = None) -> pathlib.Path:
    path = pathlib.Path(
        gemini_path
        or os.environ.get("ANTIGRAVITY_GLOBAL_GEMINI")
        or pathlib.Path.home() / ".gemini" / "GEMINI.md"
    ).expanduser()
    return path.resolve()


def merge_gemini(target: pathlib.Path, content: str) -> None:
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


def is_generated_only_gemini(target: pathlib.Path) -> bool:
    if not target.exists():
        return False
    current = target.read_text(encoding="utf-8")
    if START not in current or END not in current:
        return False
    before, rest = current.split(START, 1)
    _, after = rest.split(END, 1)
    return not before.strip() and not after.strip()


def git_output(target: pathlib.Path, *args: str) -> str:
    return install_common.git_output(target, *args)


def is_tracked(target: pathlib.Path, relative_path: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(target), "ls-files", "--error-unmatch", relative_path],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def update_local_exclude(target: pathlib.Path, exclude_gemini: bool) -> pathlib.Path:
    exclude_path = pathlib.Path(git_output(target, "rev-parse", "--git-path", "info/exclude"))
    if not exclude_path.is_absolute():
        exclude_path = target / exclude_path
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    current = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    rules = ["/.agent/"]
    if exclude_gemini:
        rules.append("/GEMINI.md")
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
    common_bundle = resolve_common_bundle(common_root)
    bundle_sync.refresh_common_bundle(plugin_root, common_bundle)

    agent_root = target / ".agent"
    legacy_bundle = agent_root / "axon"
    workflows = agent_root / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)

    if legacy_bundle.exists():
        shutil.rmtree(legacy_bundle)

    template = (plugin_root / "platforms/antigravity/workflow-template.md").read_text(
        encoding="utf-8"
    )
    common_bundle_text = str(common_bundle)
    # Remove only filenames generated by older AXON Kit installers. Never glob-delete
    # arbitrary user workflows.
    for command in COMMANDS:
        legacy = workflows / f"tmt-{command}.md"
        if legacy.exists():
            legacy.unlink()

    for command in COMMANDS:
        if command == "axon":
            continue  # the dedicated menu below owns the sole /axon entrypoint
        filename = workflow_filename(command)
        (workflows / filename).write_text(
            render_workflow(template, command, common_bundle_text), encoding="utf-8"
        )

    menu = (plugin_root / "platforms/antigravity/menu-workflow.md").read_text(
        encoding="utf-8"
    )
    (workflows / f"{WORKFLOW_PREFIX}.md").write_text(
        render_menu(menu, common_bundle_text), encoding="utf-8"
    )

    # After every write, including the menu — the old unlink sat above it.
    prune_generated(workflows)

    gemini_path = target / "GEMINI.md"
    gemini_existed = gemini_path.exists()
    gemini_generated_only = is_generated_only_gemini(gemini_path)
    gemini_tracked = is_tracked(target, "GEMINI.md")
    gemini = (
        (plugin_root / "platforms/antigravity/GEMINI.md").read_text(encoding="utf-8")
        .replace("{{COMMON_BUNDLE}}", common_bundle_text)
    )
    merge_gemini(gemini_path, gemini)
    exclude_path = update_local_exclude(
        target,
        exclude_gemini=not gemini_tracked and (not gemini_existed or gemini_generated_only),
    )
    install_registry.record_install("antigravity", "project", target, common_root)
    return common_bundle, exclude_path


def install_global(
    plugin_root: pathlib.Path,
    common_root: str | None = None,
    workflows_root: str | None = None,
    gemini_path: str | None = None,
) -> tuple[pathlib.Path, pathlib.Path]:
    """Install user-level Antigravity workflows + global GEMINI.md guidance.

    No Git repository and no .git/info/exclude. The GEMINI.md merge reuses the scoped
    axon:antigravity markers so a coexisting Gemini CLI GEMINI.md is never overwritten.
    """
    common_bundle = resolve_common_bundle(common_root)
    bundle_sync.refresh_common_bundle(plugin_root, common_bundle)

    workflows = resolve_global_workflows_dir(workflows_root)
    workflows.mkdir(parents=True, exist_ok=True)

    template = (plugin_root / "platforms/antigravity/workflow-template.md").read_text(
        encoding="utf-8"
    )
    common_bundle_text = str(common_bundle)
    for command in COMMANDS:
        if command == "axon":
            continue  # the dedicated menu below owns the sole /axon entrypoint
        filename = workflow_filename(command)
        (workflows / filename).write_text(
            render_workflow(template, command, common_bundle_text), encoding="utf-8"
        )

    menu = (plugin_root / "platforms/antigravity/menu-workflow.md").read_text(
        encoding="utf-8"
    )
    (workflows / f"{WORKFLOW_PREFIX}.md").write_text(
        render_menu(menu, common_bundle_text), encoding="utf-8"
    )

    prune_generated(workflows)

    gemini_target = resolve_global_gemini_path(gemini_path)
    gemini_target.parent.mkdir(parents=True, exist_ok=True)
    gemini = (
        (plugin_root / "platforms/antigravity/GEMINI.md").read_text(encoding="utf-8")
        .replace("{{COMMON_BUNDLE}}", common_bundle_text)
    )
    merge_gemini(gemini_target, gemini)
    install_registry.record_install("antigravity", "global", workflows, common_root)
    return workflows, gemini_target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        help="Target Git repository; defaults to the current directory",
    )
    parser.add_argument(
        "--global",
        dest="global_mode",
        action="store_true",
        help="Install user-level Antigravity workflows instead of project-local adapters",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip confirmation when installing into the current directory",
    )
    parser.add_argument(
        "--common-root",
        help="User-level AXON common root; defaults to AXON_COMMON_HOME or ~/.axon",
    )
    args = parser.parse_args()

    if args.global_mode and args.target:
        parser.error("--global cannot be combined with --target")

    plugin_root = pathlib.Path(__file__).resolve().parents[1]
    if args.global_mode:
        workflows, gemini_path = install_global(plugin_root, args.common_root)
        print("Installed AXON Kit Antigravity global workflows")
        print(f"Workflows: {workflows}")
        print(f"Global guidance: {gemini_path}")
        print("Reload Antigravity, then invoke /axon to call the assistant or /axon for the menu.")
        return 0

    target = pathlib.Path(args.target).resolve() if args.target else pathlib.Path.cwd().resolve()
    if not (target / ".git").exists():
        parser.error(f"target is not a Git repository: {target}")
    if target == plugin_root or target.is_relative_to(plugin_root):
        parser.error("refusing to install the adapter into its own source tree")
    if args.target is None and not args.yes:
        print("AXON Kit will be installed into:")
        print(f"  {target}")
        print()
        print("It will update GEMINI.md, create thin .agent/workflows entrypoints, and keep generated files out of Git.")
        print(f"Common AXON runtime will be refreshed in {resolve_common_bundle(args.common_root)}.")
        print()
        print("1. Install here")
        print("q. Cancel")
        try:
            choice = input("Choose [1/q]: ").strip().lower()
        except EOFError:
            print("Cancelled: confirmation is required. Run again interactively or pass --yes.")
            return 2
        if choice != "1":
            print("Installation cancelled. No files were changed.")
            return 0

    common_bundle, exclude_path = install(target, plugin_root, args.common_root)
    print(f"Installed AXON Kit Antigravity adapter in {target}")
    print(f"Common AXON runtime refreshed in {common_bundle}")
    print(f"Local Git exclusions updated in {exclude_path}")
    print("Reload Antigravity, then invoke /axon to call the assistant or /axon for the menu.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
