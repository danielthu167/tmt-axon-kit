#!/usr/bin/env python3
"""PreToolUse guard: while cloud mode is `only`, refuse local source writes.

Fail open by design: any internal error, an unknown mode or an unreadable policy means
no decision, so a broken guard never blocks the user. Unknown Bash commands fail closed
because they may write through scripts or redirects."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys

EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path",
              "NotebookEdit": "notebook_path"}
EXEMPT_TOP = (".planning", ".git")
# Code only: documents, decks (`.html` included) and images are never blocked.
SOURCE_SUFFIXES = frozenset({
    ".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".sh", ".bash", ".zsh", ".cmd", ".bat",
    ".ps1", ".json", ".yaml", ".yml", ".toml", ".c", ".cc", ".cpp", ".h", ".hpp", ".ino", ".java",
    ".kt", ".swift", ".m", ".go", ".rs", ".rb", ".php", ".css", ".scss", ".sql", ".gradle"})
DENY = ("cloud mode is `only`: code changes run in the cloud session, not on this machine. "
        "Dispatch through `axon:cloud-dispatch`, or run `/axon:cloud set prefer` (or `off`) to work locally.")
BASH_DENY = ("cloud mode is `only`: this Bash command is not provably read-only and may change workspace files. "
             "Run code-changing commands through `axon:cloud-dispatch`, or run "
             "`/axon:cloud set prefer` (or `off`) to work locally. For read-only inspection "
             "use the Read or Grep tool instead.")
PATCH_SUFFIXES = frozenset({".patch", ".diff"})
PATCH_DENY = ("cloud mode is `only`: patch files come from the cloud through `axon:cloud-dispatch` "
              "scripts, never written by hand (a hand-written patch could then be `git apply`-ed "
              "locally). Run `/axon:cloud set prefer` (or `off`) to work locally.")
PATCH_APPLY_DENY = ("cloud mode is `only`: `git apply` takes only a `.patch`/`.diff` file here "
                    "(the name coordinator scripts give it). Save the cloud patch under such a "
                    "name with `axon:cloud-dispatch`, or run `/axon:cloud set prefer` (or `off`).")
GIT_APPLY_FLAGS = frozenset({"--check", "--index"})
TRUSTED_COORDINATOR_SCRIPTS = frozenset({
    "axon-state.cmd", "cloud_api.py", "cloud_brief.py", "cloud_launch.py", "task_state.py"})
ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def find_root(cwd: str):
    current = os.path.realpath(cwd)
    while True:
        if os.path.exists(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def is_source_path(path: str, root: str) -> bool:
    full = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    if full == root or not full.startswith(root + os.sep):
        return False
    if os.path.relpath(full, root).split(os.sep)[0] in EXEMPT_TOP:
        return False
    suffix = os.path.splitext(full)[1].lower()
    if suffix:
        return suffix in SOURCE_SUFFIXES
    return os.access(full, os.X_OK)  # extensionless executable, e.g. a hook; a new file is not one


def cloud_mode(root: str):
    """The mode `cloud get --host claude` reports, read in-process with the same resolver
    (no CLI subprocess per tool call). Any error fails open as None."""
    try:
        scripts = os.path.dirname(os.path.abspath(__file__))
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import pathlib
        import task_state
        repo = pathlib.Path(root).resolve()
        state = task_state.resolve_cloud_mode(repo, "claude", task_state._cloud_project_root(repo))
        return state.get("mode")
    except (Exception, SystemExit):  # noqa: BLE001 - fail open, as the CLI path did
        return None


def has_shell_control(command: str) -> bool:
    """Return True for unquoted shell syntax that can compose or redirect commands."""
    quote = None
    escaped = False
    for char in command:
        if char == "\n":
            return True
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote != "'":
            escaped = True
            continue
        if quote == "'":
            if char == "'":
                quote = None
            continue
        if quote == '"':
            if char == '"':
                quote = None
            elif char in {"$", "`"}:
                return True
            continue
        if char in {"'", '"'}:
            quote = char
            continue
        if char in {"&", "|", ";", "<", ">", "`", "$"}:
            return True
    return quote is not None or escaped


def trusted_coordinator_path(path: str) -> bool:
    scripts = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    resolved = os.path.realpath(path)
    return (os.path.dirname(resolved) == scripts
            and os.path.basename(resolved) in TRUSTED_COORDINATOR_SCRIPTS)


def plain_tokens(command: str):
    """shlex tokens without leading env assignments, or None when shell control is present."""
    if has_shell_control(command):
        return None
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    while tokens and ENV_ASSIGNMENT.match(tokens[0]):
        tokens.pop(0)
    return tokens or None


def git_apply_patches(command: str):
    """Patch arguments of `git apply [--check] [--index] <patch>...`, else None."""
    tokens = plain_tokens(command)
    if not tokens or tokens[:2] != ["git", "apply"] or len(tokens) < 3:
        return None
    if not all(t in GIT_APPLY_FLAGS or not t.startswith("-") for t in tokens[2:]):
        return None
    return [t for t in tokens[2:] if not t.startswith("-")]


def is_patch_name(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in PATCH_SUFFIXES


def coordinator_git_apply(command: str) -> bool:
    """`git apply` of `.patch`/`.diff` files: how the coordinator lands a cloud patch.

    It passes in every mode without a mode read: under `only` `decide` refuses any
    Edit/Write of a `.patch`/`.diff`, so such a file can only come from coordinator
    scripts. Any other file name falls through to the mode check (TASK-464)."""
    patches = git_apply_patches(command)
    return bool(patches) and all(is_patch_name(p) for p in patches)


def trusted_coordinator_command(command: str) -> bool:
    # Deliberate: a trusted coordinator script passes with any arguments, because coordinator
    # state work (task_state / axon-state.cmd verbs) is allowed under `only`; no per-verb list.
    tokens = plain_tokens(command)
    if not tokens:
        return False
    program = os.path.basename(tokens[0])
    if trusted_coordinator_path(tokens[0]):
        return True
    if program in {"python", "python3", "py"} and len(tokens) > 1:
        script_index = 2 if program == "py" and tokens[1] == "-3" else 1
        return len(tokens) > script_index and trusted_coordinator_path(tokens[script_index])
    return False


def pre_tool_use_allows(payload: dict, runner=subprocess.run) -> bool:
    """Reuse the canonical Bash classifier; empty, deny, or errors fail closed."""
    hook = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "hooks", "pre-tool-use")
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else os.getcwd()
    try:
        done = runner(["bash", hook], input=json.dumps(payload), capture_output=True,
                      text=True, timeout=10, cwd=cwd)
        if done.returncode != 0 or not done.stdout.strip():
            return False
        result = json.loads(done.stdout)
        return result.get("hookSpecificOutput", {}).get("permissionDecision") == "allow"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False


def decide(payload: dict, mode_of=cloud_mode, bash_safe=pre_tool_use_allows):
    tool_input = payload.get("tool_input") or {}
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else os.getcwd()
    if payload.get("tool_name") == "Bash":
        command = tool_input.get("command")
        if not isinstance(command, str) or not command.strip():
            return None
        # Cheap in-process classes first: they pass in every mode, so no mode read is needed.
        if trusted_coordinator_command(command) or coordinator_git_apply(command):
            return None
        root = find_root(cwd)
        if root is None or mode_of(root) != "only":
            return None
        if git_apply_patches(command):
            return PATCH_APPLY_DENY
        return None if bash_safe(payload) else BASH_DENY

    key = EDIT_TOOLS.get(payload.get("tool_name"))
    path = tool_input.get(key) if key else None
    if not isinstance(path, str) or not path:
        return None
    if is_patch_name(path):
        # Anywhere, `.planning` and paths outside the workspace included.
        root = find_root(cwd)
        return PATCH_DENY if root is not None and mode_of(root) == "only" else None
    root = find_root(cwd)
    if root is None or not is_source_path(path, root):
        return None
    return DENY if mode_of(root) == "only" else None


def main() -> int:
    try:
        reason = decide(json.loads(sys.stdin.read() or "{}"))
        if reason:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": reason}}))
    except Exception:  # noqa: BLE001 - the guard must never fail the tool call
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
