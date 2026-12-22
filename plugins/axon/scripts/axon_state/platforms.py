"""Canonical AI-host capabilities and shared AXON command names.

Host adapters differ only at their delivery and interaction boundary.  Commands,
skills and the task-state engine remain host-neutral; this registry is the small,
reviewable place that records the differences adapters may rely on.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HostCapability:
    """Facts an adapter may expose without promising unavailable runtime tools."""

    label: str
    distribution: str
    entrypoint: str
    command_directory: str | None
    command_extension: str | None
    choice_tool: str | None
    choice_mode: str
    supports_multi_select: bool
    session_context_verified: bool
    hooks: bool
    subagent_tool: str | None
    permission_behavior: str
    evidence_level: str
    docs_entrypoint: str
    manifest_path: str | None
    manifest_markers: tuple[str, ...]
    adapter_script: str | None


COMMANDS = (
    "axon", "about", "project", "tasks", "task", "stop", "clarify", "work", "discuss", "explore", "plan",
    "execute", "review", "verify", "ship", "quick", "do", "orchestrate", "debug", "report",
    "rule", "cloud", "diff",
)


# Cloud-setting coverage (TASK-371): exactly one row per commands/*.md, equal to COMMANDS.
# gate:<kind>  the command runs `cloud get --host <id> --gate --json` itself and names `axon:cloud-dispatch` § Gate with that kind only for the `cloud` result
# gate:local-only  runs `cloud get --host <id> --gate` itself and never dispatches
# own-gate     execute, orchestrate, review, verify: `cloud get --host` plus `cloud_launch.py route` (execute.md § Cloud mode)
# local-gate   stays local on purpose (ship)
# exempt:<reason>  does not touch workspace source through the cloud path (10 to 120 chars)
CLOUD_POLICY = {
    "axon": "exempt:router and help text only; reads and edits no workspace source",
    "about": "exempt:static plugin information; reads no workspace source",
    "project": "gate:explore",
    "tasks": "exempt:lists task state under .planning; reads no workspace source",
    "task": "exempt:task state and planning files only; code work goes through other commands",
    "stop": "exempt:wraps up session state and pushes this session's own files; edits no source",
    "clarify": "gate:local-only",
    "work": "gate:write",
    "discuss": "gate:explore",
    "explore": "gate:explore",
    "plan": "gate:explore",
    "execute": "own-gate",
    "review": "own-gate",
    "verify": "own-gate",
    "ship": "local-gate",
    "quick": "gate:write",
    "do": "gate:write",
    "orchestrate": "own-gate",
    "debug": "gate:write",
    "report": "exempt:reads task state and journal to report; no workspace source",
    "rule": "exempt:edits rule stores only; the cloud setting has its own front door",
    "cloud": "exempt:configures the cloud setting itself; it never runs work",
    "diff": "exempt:owner decision: diff --project and --clean read the working tree locally",
}


HOST_CAPABILITIES = {
    "claude": HostCapability(
        label="Claude",
        distribution="native-plugin",
        entrypoint="/axon:*",
        command_directory="commands",
        command_extension=".md",
        choice_tool="AskUserQuestion",
        choice_mode="native",
        supports_multi_select=True,
        session_context_verified=True,
        hooks=True,
        subagent_tool=None,
        permission_behavior="native-hook + host approval",
        evidence_level="verified",
        docs_entrypoint="/axon:*",
        manifest_path=".claude-plugin/plugin.json",
        manifest_markers=('"name": "axon"',),
        adapter_script=None,
    ),
    "codex": HostCapability(
        label="Codex",
        distribution="native-plugin",
        entrypoint="plugin skills / short command router",
        command_directory=None,
        command_extension=None,
        choice_tool="request_user_input",
        choice_mode="native-conditional",
        supports_multi_select=False,
        session_context_verified=False,
        hooks=False,
        subagent_tool=None,
        permission_behavior="static allow-rules + host approval",
        evidence_level="conditional",
        docs_entrypoint="Codex CLI: $discuss TASK-1",
        manifest_path=".codex-plugin/plugin.json",
        manifest_markers=('"skills"',),
        adapter_script=None,
    ),
    "cursor": HostCapability(
        label="Cursor",
        distribution="thin-adapter",
        entrypoint="/axon-*",
        command_directory=".cursor/commands",
        command_extension=".md",
        choice_tool="AskQuestion",
        choice_mode="native-conditional",
        supports_multi_select=False,
        session_context_verified=False,
        hooks=False,
        subagent_tool=None,
        permission_behavior="runtime-dependent host approval",
        evidence_level="conditional",
        docs_entrypoint="/axon-*",
        manifest_path=None,
        manifest_markers=(),
        adapter_script="install_cursor.py",
    ),
    "antigravity": HostCapability(
        label="Antigravity",
        distribution="thin-adapter",
        entrypoint="/axon[-<command>]",
        command_directory=".agent/workflows",
        command_extension=".md",
        choice_tool="ask_question",
        choice_mode="native",
        supports_multi_select=True,
        # Verified: Antigravity exposes Conversation ID in the <user_information> system
        # context block. The agent prefixes it as `antigravity:<uuid>` and forwards it as
        # --context on every state call — no hook needed, no hook mechanism available.
        # See platforms/antigravity/GEMINI.md § "Session focus context (Antigravity)".
        session_context_verified=True,
        hooks=False,
        subagent_tool=None,
        permission_behavior="runtime-dependent host approval",
        evidence_level="conditional",
        docs_entrypoint="/axon-project init",
        manifest_path=None,
        manifest_markers=(),
        adapter_script="install_antigravity.py",
    ),
    "gemini": HostCapability(
        label="Gemini",
        distribution="thin-adapter",
        entrypoint="/axon-*",
        command_directory=".gemini/commands",
        command_extension=".toml",
        choice_tool="ask_user",
        choice_mode="native",
        supports_multi_select=True,
        # Not yet verified: hooks/session-start handles conversation_id/sessionId keys
        # (SESSION_ID_KEYS in session_context.py) but whether Gemini CLI invokes the hook
        # and delivers an id has not been confirmed on a real Gemini CLI session.
        # See platforms/gemini/GEMINI.md § "Session focus context (Gemini CLI)".
        session_context_verified=False,
        hooks=False,
        subagent_tool="invoke_agent",
        permission_behavior="runtime-dependent host approval",
        evidence_level="conditional",
        docs_entrypoint="/axon-project init",
        manifest_path=None,
        manifest_markers=(),
        adapter_script="install_gemini.py",
    ),
    "copilot": HostCapability(
        label="Copilot",
        distribution="native-plugin",
        entrypoint="/<command>",
        command_directory="commands",
        command_extension=".md",
        choice_tool=None,
        choice_mode="text",
        supports_multi_select=False,
        session_context_verified=False,
        hooks=False,
        subagent_tool=None,
        permission_behavior="runtime-dependent host approval",
        evidence_level="conditional",
        docs_entrypoint="/discuss TASK-1",
        manifest_path=".copilot-plugin/plugin.json",
        manifest_markers=('"skills"', '"commands"'),
        adapter_script=None,
    ),
}


def capability(host: str) -> HostCapability:
    """Return a supported host contract and fail clearly for unknown adapters."""
    return HOST_CAPABILITIES[host]
