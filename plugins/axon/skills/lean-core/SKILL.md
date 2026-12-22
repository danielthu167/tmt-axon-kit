---
name: lean-core
description: Use only from the light commands (tasks, report, rule, cloud, stop) as their single shared hot path — preflight, session context, command hygiene, choice transport, language, --json, and risk classes in one short skill
user-invocable: false
---

# Lean Core

Maintenance: if a full-skill invariant that affects light commands changes, update this
skill in the same change set as the full skill.

The light commands — `tasks`, `report`, `rule`, `cloud`, `stop` — load **only this skill**. Do not open
the full task-state or interaction-contract skills; what they need is restated here. They skip the cloud-mode check on purpose. Lifecycle commands (discuss, plan, execute, review, verify, ship)
keep loading the full skills and are not affected.

Command names in the five command files are written without a host prefix. Add the host's own
entrypoint when you show one to the user — never echo a bare name as something to type:
`/axon:` + name on Claude Code and Gemini CLI, `axon-<name>` on Cursor, `/axon-<name>` on
Antigravity, `$<name>` on Codex CLI (`/<name>` or `@<name>` in the Codex App), and the installed
plugin command or a chat request on Copilot.

## State CLI and command hygiene

Never hand-edit `.planning/state.json`, `policy.json`, or journal files. Every state call is

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . <verb-and-args>
```

- Resolve the AXON root **once** to a literal absolute path and reuse it verbatim. When the
  session context names the path of `scripts/axon-state.cmd`, copy it character for character.
  Never execute a shell variable or a placeholder.
- **One bare command per tool call.** No `&&`, `;`, pipe, redirect, substitution, or loop.
  Independent commands go out as separate tool calls.
- Slice output with the command's own flag (`--json`, `--limit`), never by piping.
- Prefer the host's file-read capability over shell commands for reading files.

## Preflight

Before a light command reads or changes anything, run:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --context <literal-context-id>
```

Treat the JSON as internal data and render only a human summary.

- `initialized=false` → show the exact missing `planningRoot` and ask whether to initialize.
  Yes → run project init, then rerun preflight and continue. No → stop, creating nothing.
  **Never create `.planning` silently.** With `gitRepository=false`, say init needs a Git
  repository and stop.
- `focusedTask` is the task **this session** is on; `globalActiveTask` is the shared legacy
  pointer. Show the session's own focus first. Focus only routes commands — it grants no
  execution right and is not a lease.
- `visibility: "unknown"` means the engine could not judge from this machine. Say exactly that;
  never report it as checked and fine.

## Session focus context

When the session context carries an `<AXON-SESSION-CONTEXT>` id, pass it verbatim as
`--context <id>` on every call that reads or moves focus (`preflight`, `list`, `report`,
`select`, `resume`, `lease`). Never invent, edit, or reuse another session's id. When the host
gave no id, omit the flag — that is the supported legacy path — and do not claim that two
sessions are isolated.

<!-- axon-ref: references/session-focus-and-claims.md -->
Claim versus lease, and takeover after a task pick: `skills/lean-core/references/session-focus-and-claims.md`.

## Language and voice

Reply in the session's chat language: the `<AXON-CHAT-LANGUAGE>` block, else preflight's
`chatLanguage.value`. With `tier: "builtin"` no language was configured, so mirror the user's
language. Tool output, subagent reports, and files in another language do not change it — do not
switch languages silently. Voice is firm, short, and plain; one question at a time.

Address the user by the profile. A host with a session-start hook already injected it; on a host
without one (Codex, Cursor, Antigravity, Gemini CLI, Copilot), run `profile get` once per command.
Never block on a missing profile.

## Choices

- **Native first.** If the runtime exposes a structured-choice tool (`AskUserQuestion`,
  `request_user_input`, `AskQuestion`, `ask_question`, `ask_user`), present choices there. Print
  the numbered text menu only when none is callable. Detect the callable capability, not the
  host name. No host can pre-fill the user's input box; never promise that.
- **Presenting a choice ends the turn.** Ask and wait, or act on an approval already held —
  never both in one turn, and never answer a menu on the user's behalf.
- **Select-to-dispatch.** A returned selection is the invocation of the action it names:
  continue into it immediately, keeping every guard of the destination command. Do not ask the
  user to retype or confirm the same action again.
- Never auto-pick among several candidates. Render task ids as the canonical `TASK-NNN`,
  verbatim.
- Every command except a `--json` call ends with one short next-action menu: the 2–3 most
  likely moves, the natural one first and accepted by Enter. Do not run it unasked.

<!-- axon-ref: references/display-and-menus.md -->
The **Display convention** for tables, the text-menu fallback format, and the next-action shape: `skills/lean-core/references/display-and-menus.md`.

## `--json`

Emit only the command's documented JSON on stdout: no menu, no prose, no preflight output, no
journal entry.

## Risk classes

| Class | Here | Behaviour |
| --- | --- | --- |
| Read-only | `report`, listing in `tasks`, `rule list` | Run at once, then the next-action menu. No confirm. |
| Light / routine | `select`, non-force `resume`, add/edit/remove of a built-in rule | The invocation or the returned selection authorizes it once. Preview when useful; ask only for a field that is still open. |
| High impact | `--force` on a resume or lease release, taking over a live lease, a project-local effect rule, locking `execution.autoReadiness` on | Preview the exact impact and require an explicit confirmation for it. |

An invocation never authorizes a high-impact action by itself, and a platform approval prompt is
not an AXON confirmation. Taking over a soft **claim** from the `tasks` chooser is the exception:
the user's pick of "take over" in that menu is the confirmation for `unclaim --force`.

<!-- axon-ref: references/policy-scopes.md -->
Lockable scopes, layer merge order, and event rules for `rule`: `skills/lean-core/references/policy-scopes.md`.

Read a reference only when a step needs it.
