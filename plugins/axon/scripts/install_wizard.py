#!/usr/bin/env python3
"""Friendly AXON installer wizard for Claude Code, Codex, Copilot, Cursor, Antigravity, and Gemini CLI."""

from __future__ import annotations

import argparse
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
from typing import Callable

# Make sibling scripts importable regardless of how this module is loaded (run as a
# script, or imported by path in tests) so `import install_registry` always resolves.
_SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import install_registry
import bundle_sync
import install_common
import install_vscode_chat
from axon_state import core


# Host lists derive from the canonical registry in axon_state.core so the set never
# drifts across installer/refresh/effect. `all` and `vscode-chat` are wizard-only
# targets: VS Code Chat uses a prompt file rather than a canonical host integration.
HOSTS = ("all",) + core.HOSTS + ("vscode-chat",)
MODES = ("global", "project")
# Hosts installed as per-project generated adapters (thin entrypoints in the repo),
# as opposed to marketplace-managed hosts (claude/codex/copilot).
PROJECT_HOSTS = {"cursor", "antigravity", "gemini"}
PROJECT_TARGET_HOSTS = PROJECT_HOSTS | {"all"}
HOST_MENU = {
    "0": "all",
    **{str(i + 1): h for i, h in enumerate(core.HOSTS)},
    str(len(core.HOSTS) + 1): "vscode-chat",
}


class Runtime:
    def __init__(
        self,
        input: Callable[[str], str] = input,
        print: Callable[..., None] = print,
        run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self.input = input
        self.print = print
        self.run = run
        self.which = which


def resolve_plugin_root() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[1]


def marketplace_root(plugin_root: pathlib.Path | None = None) -> pathlib.Path:
    """Repository root to register as the marketplace source.

    Deriving this from `__file__` alone is wrong in exactly one situation, and it
    is a situation this repo hits on every release: `/axon:ship` runs the
    `refresh-all-ai` effect with the **task worktree** as its payload `repoRoot`
    (correct — the bump effects must edit the task branch), so the wizard executes
    from `.worktrees/TASK-NNN/...` and would register that path. The very next ship
    step deletes the worktree, leaving the host's config pointing at a directory
    that no longer exists, and AXON disappears from that host.

    A marketplace root is written into user configuration and outlives the process
    that wrote it, so a disposable path must never reach it. Ask Git where the main
    worktree is instead of trusting our own location: in a linked worktree
    `--git-common-dir` points at the main worktree's `.git`, and in an ordinary
    checkout it points at our own, so the answer is unchanged there.
    """
    candidate = (plugin_root or resolve_plugin_root()).parents[1]
    try:
        result = subprocess.run(
            ["git", "-C", str(candidate), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        # This runs on the install path; a missing or broken `git` must degrade to
        # the path-derived answer rather than abort an installation.
        return candidate
    if result.returncode != 0:
        return candidate
    raw = result.stdout.strip()
    if not raw:
        return candidate
    # `--path-format=absolute` would be tidier but only exists from Git 2.31, and a
    # flag error here lands in the fallback above — silently restoring the exact bug
    # this function exists to prevent. Normalise the relative answer instead, which
    # every Git version returns.
    common = pathlib.Path(raw)
    if not common.is_absolute():
        common = candidate / common
    common = common.resolve()
    if common.name != ".git":
        return candidate
    return common.parent


def script_path(name: str) -> pathlib.Path:
    return resolve_plugin_root() / "scripts" / name


def python_executable() -> str:
    return sys.executable or "python3"


def require_git_repository(target: pathlib.Path, parser: argparse.ArgumentParser) -> None:
    if not (target / ".git").exists():
        parser.error(f"target is not a Git repository: {target}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=HOSTS, help="Host to install or refresh")
    parser.add_argument("--mode", choices=MODES, default="global", help="Install mode")
    parser.add_argument("--target", help="Project root for project-local Cursor/Antigravity adapters")
    parser.add_argument("--common-root", help="User-level AXON common root")
    parser.add_argument("--yes", action="store_true", help="Skip confirmations where safe")
    parser.add_argument("--dry-run", action="store_true", help="Print actions without running them")
    return parser


def validate_args(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if args.mode == "project" and not args.target:
        parser.error("--mode project requires --target")
    if args.mode == "project" and args.host not in PROJECT_TARGET_HOSTS:
        allowed = ", ".join(sorted(PROJECT_TARGET_HOSTS))
        parser.error(f"--mode project is only valid for: {allowed}")
    if args.target and args.mode != "project":
        parser.error("--target requires --mode project")
    if args.target:
        target = pathlib.Path(args.target).expanduser().resolve()
        require_git_repository(target, parser)
        plugin_root = resolve_plugin_root()
        if target == plugin_root or target.is_relative_to(plugin_root):
            parser.error("refusing to install project adapters into the AXON source tree")
        args.target = str(target)


def format_command(command: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(command)
    return shlex.join(command)


def run_command(
    runtime: Runtime,
    command: list[str],
    dry_run: bool,
    *,
    ignore_failure: bool = False,
) -> int:
    runtime.print("Run:", format_command(command))
    if dry_run:
        return 0
    try:
        result = runtime.run(command, check=False, text=True)
    except FileNotFoundError:
        if ignore_failure:
            runtime.print("Cleanup command was not needed or command was not found; continuing.")
            return 0
        runtime.print(f"Command not found: {command[0]}")
        return 127
    code = int(result.returncode)
    if code != 0 and ignore_failure:
        runtime.print("Cleanup command was not needed or could not run; continuing.")
        return 0
    return code


def is_windows() -> bool:
    return os.name == "nt"


def marketplace_failure_hint(runtime: Runtime, binary: str, command: list[str]) -> None:
    """Explain a failed marketplace (un)install and how to recover.

    The claude/codex/copilot CLIs are single-file executables that extract a bundled
    package into `%LOCALAPPDATA%\\<binary>` (Windows) on first run/update. A running
    instance, antivirus, a leftover `.extracting-*` temp dir, or missing write
    permission there surfaces as `EPERM`/`Access is denied (os error 5)` from the CLI
    itself — the wizard only shells out, so it cannot retry around a held OS lock.
    Print an actionable checklist instead of leaving the user with an opaque exit code."""
    verb = command[2] if len(command) > 2 else "install"
    runtime.print(f"{binary} plugin {verb} failed.")
    if is_windows():
        local = os.environ.get("LOCALAPPDATA", "%LOCALAPPDATA%")
        pkg = f"{local}\\{binary}"
        runtime.print(
            f"On Windows this is almost always a file-lock or permission problem in the "
            f"{binary} CLI's own package folder ({pkg}) — not the AXON plugin. Try, in order:"
        )
        runtime.print(f"  1. Close every running {binary} session (and any editor using it), then retry.")
        runtime.print(f"  2. Delete leftover extraction temp dirs: {pkg}\\pkg\\*\\.extracting-*")
        runtime.print(f"  3. Add a Windows Defender / antivirus exclusion for {pkg}.")
        runtime.print(
            f"  4. Ensure your account can write to {pkg} (or open the terminal as Administrator once)."
        )
        runtime.print(f"  5. Warm up the CLI so it finishes self-extraction first: {binary} --version")
        runtime.print("Then re-run this installer.")
    else:
        runtime.print(
            f"Update the {binary} CLI and confirm you can write to its plugin directory, "
            "then re-run this installer."
        )


def confirm(runtime: Runtime, message: str) -> bool:
    runtime.print(message)
    try:
        choice = runtime.input("Proceed? [Y/n]: ").strip().lower()
    except EOFError:
        return False
    return choice in ("", "y", "yes")


def _marketplace_plan(host: str) -> dict:
    """The per-host cleanup/install command table + reload note. Single source of truth
    shared by the install path (dispatch_plugin_host) and the refresh path
    (refresh_marketplace_host)."""
    root = str(marketplace_root())
    if host == "claude":
        commands = [
            ["claude", "plugin", "marketplace", "add", root],
            ["claude", "plugin", "install", "axon@tmt-plugins-official"],
        ]
        return {
            "binary": "claude",
            "cleanup": [["claude", "plugin", "uninstall", "axon"]],
            "commands": commands,
            "tolerated": {tuple(commands[0])},
            "reload_note": "Restart Claude Code after install or update.",
        }
    if host == "codex":
        commands = [
            ["codex", "plugin", "marketplace", "add", root],
            ["codex", "plugin", "add", "axon@tmt-plugins-official"],
        ]
        return {
            "binary": "codex",
            "cleanup": [
                ["codex", "plugin", "remove", "axon@tmt-plugins-official"],
                ["codex", "plugin", "marketplace", "remove", "tmt-plugins-official"],
            ],
            "commands": commands,
            "tolerated": set(),
            "reload_note": "Open a new Codex thread after install or update.",
        }
    if host == "copilot":
        commands = [
            ["copilot", "plugin", "marketplace", "add", root],
            ["copilot", "plugin", "install", "axon@tmt-plugins-official"],
        ]
        return {
            "binary": "copilot",
            "cleanup": [["copilot", "plugin", "uninstall", "axon"]],
            "commands": commands,
            "tolerated": {tuple(commands[0])},
            "reload_note": "Start a new Copilot CLI session after install or update.",
        }
    raise ValueError(f"unsupported plugin host: {host}")


def refresh_marketplace_bundle(
    host: str,
    common_root: str | None = None,
    plugin_root: pathlib.Path | None = None,
) -> pathlib.Path | None:
    """Mirror marketplace runtimes that need a release-stable executable path.

    Claude is hook-native, so its installed plugin path remains canonical. Codex and
    Copilot use a stable common bundle because their versioned plugin cache paths
    would otherwise invalidate saved narrow command approvals on every release.
    """
    if host not in {"codex", "copilot"}:
        return None
    bundle = install_common.resolve_common_bundle(host, common_root)
    bundle_sync.refresh_common_bundle(plugin_root or resolve_plugin_root(), bundle)
    return bundle


def _run_marketplace(runtime: Runtime, plan: dict, dry_run: bool, yes: bool) -> tuple[int, bool]:
    """Run one host's marketplace refresh. Returns (exit_code, installed) where `installed`
    is True only when the plugin was actually (re)installed — so a missing CLI or a declined
    confirm never records a phantom install."""
    binary = plan["binary"]
    resolved = runtime.which(binary)
    if resolved is None:
        runtime.print(f"{binary} CLI not found. Run manually:")
        for command in [*plan["cleanup"], *plan["commands"]]:
            runtime.print("  " + format_command(command))
        runtime.print(plan["reload_note"])
        return 0, False

    if not yes and not dry_run:
        if not confirm(runtime, f"This will refresh the {binary} AXON plugin registration."):
            runtime.print("Cancelled.")
            return 0, False

    # Windows installs claude/codex/copilot as `.cmd`/`.ps1` shims, not `.exe`.
    # `shutil.which` (above) resolves them via PATHEXT, but `subprocess.run([...])`
    # with no shell uses CreateProcess, which does not — so the bare name fails with
    # FileNotFoundError ("Command not found"). Run the resolved absolute path instead;
    # it launches on every OS (the resolved POSIX path has no extension and is unchanged).
    def resolved_command(command: list[str]) -> list[str]:
        return [resolved, *command[1:]]

    for command in plan["cleanup"]:
        run_command(runtime, resolved_command(command), dry_run, ignore_failure=True)
    for command in plan["commands"]:
        code = run_command(
            runtime,
            resolved_command(command),
            dry_run,
            ignore_failure=tuple(command) in plan["tolerated"],
        )
        if code != 0:
            marketplace_failure_hint(runtime, binary, command)
            return code, False
    runtime.print(plan["reload_note"])
    return 0, not dry_run


def dispatch_plugin_host(args: argparse.Namespace, runtime: Runtime) -> int:
    plan = _marketplace_plan(args.host)
    code, installed = _run_marketplace(runtime, plan, args.dry_run, args.yes)
    if code == 0 and installed:
        bundle = refresh_marketplace_bundle(args.host, args.common_root)
        if bundle is not None:
            runtime.print(f"Stable AXON runtime: {bundle}")
        if args.host in {"codex", "copilot"}:
            runtime.print(f"Permission seed: {args.host} uses static allow-rules; approval prompts will be minimal for routine state calls.")
    if installed:
        install_registry.record_install(args.host, "global", "(global)", args.common_root)
    return code


def dispatch_vscode_chat(args: argparse.Namespace, runtime: Runtime) -> int:
    try:
        home = pathlib.Path.home()
        bundle = install_common.resolve_common_bundle("copilot", args.common_root)
        prompt_dir = install_vscode_chat.resolve_prompt_directory(
            sys.platform, home, os.environ
        )
        prompts = install_vscode_chat.render_command_prompts(
            resolve_plugin_root(), bundle, home
        )
        runtime.print(f"Stable AXON runtime: {bundle}")
        runtime.print(f"VS Code user prompts: {prompt_dir} ({len(prompts)} commands)")

        if not args.yes and not args.dry_run:
            if not confirm(
                runtime,
                f"This will install or refresh {len(prompts)} AXON prompts in VS Code.",
            ):
                runtime.print("Cancelled.")
                return 0
        if args.dry_run:
            install_vscode_chat.write_prompt_files(
                prompt_dir, prompts, dry_run=True
            )
            runtime.print(f"Dry run; would install {len(prompts)} AXON prompts.")
            return 0
        bundle_sync.refresh_common_bundle(resolve_plugin_root(), bundle)
        changed = install_vscode_chat.write_prompt_files(prompt_dir, prompts)
    except (OSError, RuntimeError, ValueError) as exc:
        runtime.print(f"VS Code Copilot Chat install failed: {exc}")
        return 1

    runtime.print(
        f"Installed or updated {len(changed)} AXON prompts."
        if changed
        else "All AXON prompts are already up to date."
    )
    runtime.print("Reload VS Code if /axon does not appear in Copilot Chat.")
    return 0



def refresh_marketplace_host(
    host: str,
    runtime: Runtime,
    *,
    dry_run: bool = False,
    yes: bool = True,
    common_root: str | None = None,
    plugin_root: pathlib.Path | None = None,
) -> str:
    """Refresh one marketplace host from the registry-aware refresh path; returns its reload
    note so the caller can surface the residual restart/new-thread/new-session reminder."""
    plan = _marketplace_plan(host)
    code, installed = _run_marketplace(runtime, plan, dry_run, yes)
    if code != 0:
        raise RuntimeError(f"{host} marketplace refresh failed (exit {code})")
    if code == 0 and installed:
        bundle = refresh_marketplace_bundle(host, common_root, plugin_root)
        if bundle is not None:
            runtime.print(f"Stable AXON runtime: {bundle}")
    return plan["reload_note"]


def dispatch(args: argparse.Namespace, runtime: Runtime) -> int:
    py = python_executable()
    common = ["--common-root", args.common_root] if args.common_root else []
    if args.host == "vscode-chat":
        return dispatch_vscode_chat(args, runtime)
    if args.host == "all":
        if not args.yes and not args.dry_run:
            if not confirm(runtime, f"This will refresh AXON for all {len(core.HOSTS)} supported AI hosts."):
                runtime.print("Cancelled.")
                return 0
        refresh_command = [py, str(script_path("refresh_all.py")), "--global", "--yes", *common]
        if args.mode == "project" and args.target:
            refresh_command = [
                py,
                str(script_path("refresh_all.py")),
                "--target",
                args.target,
                "--yes",
                *common,
            ]
        code = run_command(
            runtime,
            refresh_command,
            args.dry_run,
        )
        if code != 0:
            return code
        for host in ("claude", "codex", "copilot"):
            host_args = argparse.Namespace(**vars(args))
            host_args.host = host
            host_args.yes = True
            code = dispatch_plugin_host(host_args, runtime)
            if code != 0:
                return code
        return 0
    adapter_scripts = {
        "cursor": "install_cursor.py",
        "antigravity": "install_antigravity.py",
        "gemini": "install_gemini.py",
    }
    script = adapter_scripts.get(args.host)
    if script is None:
        return dispatch_plugin_host(args, runtime)

    command = [py, str(script_path(script)), *common]
    if args.mode == "project":
        if not args.yes and not args.dry_run:
            if not confirm(runtime, f"This will install the {args.host} adapter into {args.target}."):
                runtime.print("Cancelled.")
                return 0
        command.append("--yes")
        command.extend(["--target", args.target])
    else:
        if args.yes:
            command.append("--yes")
        command.append("--global")
    return run_command(runtime, command, args.dry_run)


def prompt_host(runtime: Runtime) -> str | None:
    # Core hosts derive from the canonical registry; vscode-chat is an extra,
    # wizard-only option for the VS Code prompt integration.
    last = len(core.HOSTS) + 1
    while True:
        runtime.print("What do you want to install or refresh?")
        runtime.print("0. All hosts (default)")
        for index, host in enumerate(core.HOSTS, start=1):
            runtime.print(f"{index}. {core.HOST_LABELS[host]}")
        runtime.print(f"{last}. VS Code Copilot Chat (optional)")
        runtime.print("q. Quit")
        try:
            choice = runtime.input(f"Choose [0-{last}/q, Enter=0]: ").strip().lower()
        except EOFError:
            return None
        if choice == "q":
            return None
        if choice == "":
            return "all"
        host = HOST_MENU.get(choice)
        if host:
            return host
        runtime.print("Invalid choice.")


def prompt_mode(runtime: Runtime, host: str) -> str | None:
    if host not in PROJECT_TARGET_HOSTS:
        return "global"
    while True:
        runtime.print("Install mode:")
        runtime.print("1. Global user-level entrypoints (default)")
        runtime.print("2. Project-local thin adapter")
        runtime.print("q. Cancel")
        try:
            choice = runtime.input("Choose [1/2/q, Enter=global]: ").strip().lower()
        except EOFError:
            return None
        if choice in ("1", "global", ""):
            return "global"
        if choice in ("2", "project"):
            return "project"
        if choice == "q":
            return None
        runtime.print("Invalid choice.")


def prompt_project_root(runtime: Runtime) -> str | None:
    default = pathlib.Path.cwd().resolve()
    try:
        choice = runtime.input(f"Project root [Enter={default}]: ").strip()
    except EOFError:
        return None
    return choice or str(default)


def run_wizard(argv: list[str] | None = None, runtime: Runtime | None = None) -> int:
    runtime = runtime or Runtime()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.host:
        host = prompt_host(runtime)
        if host is None:
            runtime.print("Cancelled.")
            return 0
        args.host = host
        if args.host in PROJECT_TARGET_HOSTS:
            args.mode = prompt_mode(runtime, args.host)
            if args.mode is None:
                runtime.print("Cancelled.")
                return 0
            if args.mode == "project" and not args.target:
                args.target = prompt_project_root(runtime)
            if args.mode == "project" and args.target is None:
                runtime.print("Cancelled.")
                return 0
            # The explicit install-mode selection authorizes this routine install.
            # Forward --yes so neither this dispatcher nor an adapter asks again.
            args.yes = True
        else:
            args.mode = "global"
    validate_args(args, parser)
    return dispatch(args, runtime)


def main() -> int:
    return run_wizard()


if __name__ == "__main__":
    sys.exit(main())
