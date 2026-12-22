# AXON Kit for Gemini CLI

This repository uses AXON Kit's persistent task workflow.

When the user invokes `/axon`, an `axon-*` command, or asks to use AXON Kit:

1. Read `{{COMMON_BUNDLE}}/skills/using-axon/SKILL.md`.
2. Read `{{COMMON_BUNDLE}}/commands/<command>.md`.
3. Load referenced skills from `{{COMMON_BUNDLE}}/skills/<skill>/SKILL.md`.
4. Treat `{{COMMON_BUNDLE}}` as the stable literal AXON root. Execute
   `{{COMMON_BUNDLE}}/scripts/axon-state.cmd --repo . ...` without shell
   variables.
5. Load the shared interaction contract. Present choices with the native `ask_user` tool
   (text / single-select / multi-select) only when it is callable in the current runtime. Fall back to a
   numbered text menu only when `ask_user` is genuinely not callable.
6. Dispatch subagents only when a delegation tool such as `invoke_agent` is callable in the
   current runtime. Otherwise execute inline, preserving the same workflow and evidence gates.
7. Never hand-edit `.planning/state.json`, events, or journals.

Gemini CLI is a **distinct host from Antigravity**: both read `~/.gemini/`, but Gemini CLI's
entrypoints live in `.gemini/commands/axon-*.toml` and its guidance is scoped by the
`axon:gemini-cli` markers below, so the two never overwrite each other's GEMINI.md block.

The `.gemini/commands/axon*.toml` files are generated thin entrypoints. Runtime files live in the
user-level common AXON bundle at `{{COMMON_BUNDLE}}`; update through the installer or refresh
command rather than editing generated files.

## Session focus context (Gemini CLI)

Gemini CLI may expose a session or conversation identity in its hook payload or system
context. If a stable per-session id is available at session start, use it to isolate task
focus so two terminal sessions on the same checkout stop sharing a single global pointer.

- If a session id is present in the hook payload (`session_id`, `sessionId`,
  `conversation_id`, or `conversationId`): prefix it as `gemini:<id>` and pass it verbatim
  as `--context <id>` on every state call that reads or moves task focus: `preflight`,
  `status`, `list`, `create`, `select`, `next`, `report`, `continue`, `resume`,
  `lease`, `show`, `session-brief`, `end`.
- Also use it as the `--holder` and `--context` on `lease acquire` and `lease heartbeat`.
- Never invent, edit, or reuse another session's id.
- When no session id is present: omit `--context` entirely and fall back to the global
  `activeTaskId` pointer (unchanged behaviour, not an error).

> **Note:** Live session id exposure via Gemini CLI hooks has not yet been verified on a
> real Gemini CLI session. The code path in `hooks/session-start` is ready (`SESSION_ID_KEYS`
> covers `conversation_id` and `conversationId`), but whether Gemini CLI actually invokes
> the hook and sends an id has not been confirmed. Until verified, treat session isolation as
> best-effort; two sessions on the same checkout will share `activeTaskId` if no id arrives.

## Improve mode

This host has no session-start block. When `preflight` returns `improve.enabled: true`, AXON's
own rough edges (a retry, a gate workaround, a hand-called effect, a guessed path, a clear
optimization) are reported once with `improve report --kind flow|suggestion --summary "<one line>"`
— see `skills/task-state/references/improve-mode.md`. Engine crashes and lifecycle refusals that are not caller/usage errors are
filed automatically on every host.

## Sandbox & Permission (Gemini CLI)

- **`ask_user`** is the native structured-choice tool — prefer it over text menus for any choice when it is callable in the current runtime, otherwise use the numbered text fallback.
- Invocation hygiene still applies: invoke the stable common-bundle shim by its literal path, avoid
  chaining/pipes — see `skills/task-state/references/invocation-hygiene.md` § "Invocation hygiene".
- When Gemini exposes saved command rules, use only verb-scoped narrow reusable
  prefixes for routine state probes such as `status`, `preflight`, or `show`.
  Never persist a saved prefix that ends at `axon-state.cmd --repo .`. Keep
  approvals, forced transitions, ship, cancel, and archive as one-time host
  approvals. Never trust bare Git, Python, `gh`, or `glab`.
- For sandbox errors, apply the classification in
  `platforms/codex/sandbox-behavior.md` § "Sandbox error classification".
