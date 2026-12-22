#!/usr/bin/env python3
"""Carry a project's approved permissions into its task worktrees.

The host reads its project permission file from the checkout root, and a
`git worktree` root is a different directory with no `.claude/` in it. A session
opened inside a task worktree therefore starts with an empty allow-list and
re-approves everything the main checkout had already approved — including writing
the task's own `spec.md`.

**This module authors no rules of its own.** An earlier design seeded rules for
AXON's own entry points and, separately, at install time; both were removed after
review. The entry-point rules were spelled `plugins/axon/...`, which only resolves
inside AXON's own checkout — in a user's project the plugin lives in the host's
cache, so every such rule matched nothing while the seed still reported success.
And Claude Code, the one host with a mergeable permission file, installs globally
through a marketplace, so at install time there is no project to write into.
See `spec.md` §R6 for the full reasoning.

What is left is correct by construction: copy across what the user already
approved for this very project. The spellings are whatever the host itself wrote,
so nothing has to be guessed. Restrictions (`deny`, `ask`) travel with the grants
so the worktree is never wider than the checkout it came from, and destructive or
outward-facing grants are withheld rather than inherited.

Claude Code is the only supported host: it is the one with a declarative,
mergeable allow-list. The rest degrade honestly — they report that nothing was
seeded rather than claiming success.
"""

from __future__ import annotations

import json
import os
import pathlib
import tempfile

SUPPORTED_HOSTS = ("claude",)

SETTINGS_RELATIVE = pathlib.PurePath(".claude") / "settings.local.json"

#: Never copied forward, even when the user already approved it in the main
#: checkout. Carrying their rules into a worktree is a convenience; carrying a
#: destructive or outward-facing one is a decision that should keep its prompt.
#: No trailing spaces: `is_withheld` matches on a word boundary, so `Bash(gh`
#: covers `Bash(gh)`, `Bash(gh:*)` and `Bash(gh pr create *)` while leaving
#: `Bash(ghost-cli status)` alone. Written as `"Bash(gh "` it opted out of that
#: rule and let through `Bash(gh:*)` — which is exactly what the host writes when
#: the user approves `gh` once, and exactly the outward-facing grant this list
#: exists to keep out of a worktree.
WITHHELD_PREFIXES = (
    "Bash(rm",
    "Bash(git push",
    "Bash(glab",
    "Bash(gh",
    "Bash(curl",
    "Bash(ssh",
)


def is_withheld(rule: str) -> bool:
    """Prefix match that stops at a word boundary.

    The first version stripped every space before comparing, which made
    `Bash(ghost-cli status)` match the `Bash(gh ` prefix — a rule withheld for
    merely starting with the same two letters. Whitespace is normalised instead of
    removed, and a prefix that does not already end at a boundary requires the
    next character to be a non-alphanumeric one: `Bash(rm -rf …)` and `Bash(rm:*)`
    are caught while `Bash(rmdir …)` is not.
    """
    normalised = " ".join(rule.split())
    for prefix in WITHHELD_PREFIXES:
        if not normalised.startswith(prefix):
            continue
        rest = normalised[len(prefix):]
        if not rest or not rest[0].isalnum():
            return True
    return False


class SeedResult:
    def __init__(self, host, supported, path=None, added=(), reason=""):
        self.host = host
        self.supported = supported
        self.path = path
        self.added = list(added)
        self.reason = reason

    def as_dict(self):
        return {
            "host": self.host,
            "supported": self.supported,
            "path": str(self.path) if self.path else None,
            "added": self.added,
            "reason": self.reason,
        }


#: Nothing. AXON authors no rules of its own, deliberately — see the note below.
#:
#: An earlier draft seeded `Bash(plugins/axon/scripts/axon-state.cmd *)` and
#: friends. Those paths only exist inside AXON's own checkout: in a user's
#: project the plugin lives in the host's cache, so every one of those rules
#: matched nothing while looking like a working seed. Seeding the cache path
#: instead trades that for a version-pinned rule that nothing prunes, and on the
#: one host with a mergeable permission file the PreToolUse hook already
#: auto-approves the shim by realpath — so it would buy nothing anyway.
#:
#: What is left is the part that is correct by construction: carry across the
#: rules the user already approved for this very project. Their spelling is
#: whatever the host itself wrote, so there is nothing for us to guess.
AUTHORED_RULES: tuple[str, ...] = ()


def _read_settings(path: pathlib.Path) -> dict:
    """Existing settings, or an empty document.

    A malformed file is left strictly alone: rewriting JSON we failed to parse
    would destroy rules the user hand-wrote, which is a far worse outcome than a
    few extra prompts.
    """
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(f"unreadable settings file: {path}")
    if not isinstance(loaded, dict):
        # Valid JSON that is not a settings object. Returning {} here would let
        # the caller write a fresh object straight over it, which is the same
        # data loss the unparseable branch above refuses to cause.
        raise ValueError(f"settings file is not a JSON object: {path}")
    return loaded


def _atomic_write(path: pathlib.Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else None
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        # mkstemp creates 0600 and os.replace carries that onto the target, so a
        # file the user had readable would silently become private.
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _rule_list(block, key: str) -> list[str]:
    if not isinstance(block, dict):
        return []
    return [rule for rule in (block.get(key) or []) if isinstance(rule, str)]


def seed_claude(root: pathlib.Path,
                inherit_from: pathlib.Path | None = None) -> SeedResult:
    """Carry ``inherit_from``'s rules into ``root``'s settings, adding nothing new.

    ``inherit_from`` is the main checkout's settings file; ``root`` is a fresh
    worktree of the same project. It is the same user and the same repository, so
    the rules they already approved are exactly the ones the worktree is about to
    ask about again.

    Restrictions travel with the grants. Copying only the allow-list would hand
    the worktree a strictly WIDER permission set than the checkout it came from:
    a project pairing ``allow: Bash(git *)`` with ``deny: Bash(git push *)``
    would end up auto-approving pushes. A convenience must never grant more than
    the thing it copies.

    With nothing to inherit there is nothing to do — no file is created. AXON
    authors no rules of its own (see ``AUTHORED_RULES``), so an empty source
    means an empty result, reported as such rather than as a successful seed.
    """
    if inherit_from is None or not pathlib.Path(inherit_from).exists():
        return SeedResult("claude", True, None, [],
                          "no project settings to inherit; nothing was seeded")

    inherited = _read_settings(pathlib.Path(inherit_from)).get("permissions", {}) or {}
    if not any(_rule_list(inherited, key) for key in ("allow", "deny", "ask")):
        return SeedResult("claude", True, None, [],
                          "project settings carry no permission rules; "
                          "nothing was seeded")

    path = root / SETTINGS_RELATIVE
    settings = _read_settings(path)
    permissions = settings.setdefault("permissions", {})
    if not isinstance(permissions, dict):
        raise ValueError(f"'permissions' is not an object in {path}")

    added: list[str] = []
    for key in ("deny", "ask"):
        source = _rule_list(inherited, key)
        if not source:
            continue
        target = permissions.setdefault(key, [])
        if not isinstance(target, list):
            raise ValueError(f"'permissions.{key}' is not a list in {path}")
        for rule in source:
            if rule not in target:
                target.append(rule)
                added.append(f"{key}: {rule}")

    allow = permissions.setdefault("allow", [])
    if not isinstance(allow, list):
        raise ValueError(f"'permissions.allow' is not a list in {path}")
    seen = set(allow)
    for rule in _rule_list(inherited, "allow"):
        if rule in seen or is_withheld(rule):
            continue
        seen.add(rule)
        allow.append(rule)
        added.append(rule)

    if not added:
        return SeedResult("claude", True, path, [], "already seeded")

    _atomic_write(path, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")
    return SeedResult("claude", True, path, added)


def detect_host() -> str:
    """Which host is running us, from the environment it hands its subprocesses.

    Branching on ``CLAUDE_PLUGIN_ROOT`` — the variable the session-start hook
    uses — was wrong: that variable is set for *hook* invocations, and the state
    CLI is spawned from the agent's shell, which does not carry it. Measured:
    ``printenv CLAUDE_PLUGIN_ROOT`` fails in a live session while ``CLAUDECODE``
    and ``CLAUDE_CODE_ENTRYPOINT`` are both present. Keying on the absent one
    made every seed report "unknown host" and do nothing, which is the same
    silent no-op that the install-time wiring had before it.

    Kept as a *signal*, not a certainty: an unrecognised environment returns
    ``"unknown"`` and degrades honestly rather than writing a `.claude/`
    directory into a project that has never seen Claude Code.
    """
    if os.environ.get("CURSOR_PLUGIN_ROOT"):
        return "cursor"
    if os.environ.get("COPILOT_CLI"):
        return "copilot"
    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        return "claude"
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        # Hook context: the CLI is invoked from the session-start hook rather
        # than the agent's shell. Kept last so the agent-shell signals win.
        return "claude"
    return "unknown"


def seed(host: str, root, inherit_from=None) -> SeedResult:
    """Seed one host, or report honestly that this host has no such mechanism."""
    if host not in SUPPORTED_HOSTS:
        return SeedResult(
            host, False, None, [],
            f"{host} has no declarative permission file AXON can merge into; "
            f"nothing was seeded",
        )
    return seed_claude(pathlib.Path(root),
                       pathlib.Path(inherit_from) if inherit_from else None)


def exclude_locally(worktree_root: pathlib.Path,
                    git_common_dir: pathlib.Path) -> bool:
    """Keep the seeded file out of git status, via the repository's exclude file.

    The main checkout ignores `.worktrees/`, but inside a worktree that root *is*
    the repository, so a fresh `.claude/settings.local.json` shows up as
    untracked and rides along on the next `git add -A` — carrying the user's
    inherited permission rules into a commit and an MR.

    It must be the **common** dir. ``info/`` is a common-dir path in git's
    repository layout, so a linked worktree's own ``.git/worktrees/<name>/info/
    exclude`` is never read: writing there looks like it works and excludes
    nothing. Resolve with ``git rev-parse --git-common-dir``, not from the
    worktree's ``.git`` pointer file.

    Never the tracked ``.gitignore``: this is host configuration for one machine,
    not something the project should ship to everyone who clones it.
    """
    # POSIX separators: gitignore patterns are always `/`-separated, so the
    # Windows rendering of this path would be an inert pattern and the file would
    # stay visible (cf. TASK-120/124).
    entry = SETTINGS_RELATIVE.as_posix()
    exclude = git_common_dir / "info" / "exclude"
    try:
        current = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        if entry in current.split():
            return False
        exclude.parent.mkdir(parents=True, exist_ok=True)
        prefix = "" if current.endswith("\n") or not current else "\n"
        exclude.write_text(
            f"{current}{prefix}# seeded by AXON: host permissions, not project content\n"
            f"{entry}\n",
            encoding="utf-8",
        )
        return True
    except OSError:
        return False
