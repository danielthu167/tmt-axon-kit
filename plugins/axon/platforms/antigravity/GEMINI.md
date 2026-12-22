# AXON Kit for Google Antigravity

This repository uses AXON Kit's persistent task workflow.

When the user invokes `/axon`, a `/axon-*` workflow, or asks to use AXON Kit:

1. Read `{{COMMON_BUNDLE}}/skills/using-axon/SKILL.md`.
2. Read `{{COMMON_BUNDLE}}/commands/<command>.md`.
3. Load referenced skills from `{{COMMON_BUNDLE}}/skills/<skill>/SKILL.md`.
4. Treat `{{COMMON_BUNDLE}}` as the stable literal AXON root. Execute
   `{{COMMON_BUNDLE}}/scripts/axon-state.cmd --repo . ...` without shell
   variables.
5. Load the shared interaction contract. Detect an exposed structured/suggested-response capability; do not depend on a fixed unconfirmed tool name. Use it only when it preserves the complete set.
6. Dispatch subagents only when a delegation tool is callable in the current runtime.
   Otherwise execute inline, preserving the same workflow and evidence gates.
7. Never hand-edit `.planning/state.json`, events, or journals.

The `.agent/workflows/axon*.md` files are generated thin entrypoints. Runtime files live in the
user-level common AXON bundle at `{{COMMON_BUNDLE}}`; update through the installer or refresh
command rather than editing generated files.

## Session focus context (Antigravity)

Antigravity exposes a `Conversation ID` in the system context (`<user_information>` block).
Use it to isolate this session's focused task so two windows on the same checkout stop
stealing each other's focus.

- Read the `Conversation ID` value from `<user_information>` at session start.
- Prefix it: `antigravity:<conversation-id>` (e.g. `antigravity:325239b9-64e4-43d8-838c-18c44ce3a784`).
- Pass it verbatim as `--context <id>` on **every** state call that reads or moves task focus:
  `preflight`, `status`, `list`, `create`, `select`, `next`, `report`, `continue`, `resume`,
  `lease`, `show`, `session-brief`, `end`.
- Also use it as the `--holder` and `--context` on `lease acquire` and `lease heartbeat` —
  the engine ties the lease to this session identity.
- Never invent, edit, shorten, or reuse another session's id.
- When the `Conversation ID` is not present in context: omit `--context` entirely and fall back
  to the global `activeTaskId` pointer (unchanged behaviour, not an error).

## Improve mode

This host has no session-start block. When `preflight` returns `improve.enabled: true`, AXON's
own rough edges (a retry, a gate workaround, a hand-called effect, a guessed path, a clear
optimization) are reported once with `improve report --kind flow|suggestion --summary "<one line>"`
— see `skills/task-state/references/improve-mode.md`. Engine crashes and lifecycle refusals that are not caller/usage errors are
filed automatically on every host.

## Sandbox & Permission (Antigravity)

- Prefer **`ask_question`** only when it is callable in the current runtime and preserves
  the complete choice set. Otherwise use the shared interaction-contract text fallback.
- Sandbox: Antigravity (Google) does not sandbox shell commands the same way Codex does.
  Standard commands (`git`, `glab`, `gh`) are generally accessible without extra trust grants.
- Invocation hygiene still applies: invoke the stable common-bundle shim by its literal path, avoid
  chaining/pipes — see `skills/task-state/references/invocation-hygiene.md` § "Invocation hygiene".
- If a saved-rule capability is actually callable, use only verb-scoped narrow
  reusable prefixes for routine state probes such as `status`, `preflight`, or
  `show`.
  Never persist a saved prefix that ends at `axon-state.cmd --repo .`.
  Keep approvals, forced transitions, ship, cancel, and archive as one-time
  host approvals. Never trust bare Git, Python, `gh`, or `glab`.
- For sandbox errors (rare on this host), apply the same classification from
  `platforms/codex/sandbox-behavior.md` § "Sandbox error classification".
