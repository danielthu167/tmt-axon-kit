---
name: using-axon
description: Use at session start to orient the coding agent to axon's multi-task state workflow, task chooser, approval gates, parallel isolation, and command routing
user-invocable: false
---

<SUBAGENT-STOP>
If you were dispatched as a worker/reviewer for one concrete task, skip this orientation and
follow the dispatch.
</SUBAGENT-STOP>

# Using AXON Kit

axon is a state-driven development workflow. A repository can contain many tasks.
State lives in `.planning/state.json` plus `.planning/tasks/TASK-NNN/`, not in conversation
memory.

Platform entrypoints:

- Claude Code: `/axon:<command> [arguments]`
- OpenAI Codex: App `/<command>` or `@<command>`; CLI `$<command> [arguments]`; use `$menu` for the command menu
- Cursor: use the generated `axon-<command>` entrypoint or ask AXON in chat
- Google Antigravity: `/axon` for the menu or `/axon-<command> [arguments]`
- Gemini CLI: use the installed `/axon-<command>` entries under `.gemini/commands/`
- GitHub Copilot CLI: use the installed AXON plugin commands or ask AXON in chat

The tables below use the Claude Code spelling for compactness. On Codex, Cursor, Antigravity,
Gemini CLI, or Copilot, translate only the entrypoint; command behavior and arguments remain the
same.

## Required rule

Before any command reads or changes task state, invoke `axon:task-state` and use its
bundled `preflight` CLI. Never hand-edit `state.json`. If the workspace is not initialized,
stateful commands ask whether to run `/axon:project init`; they never create `.planning`
silently.

Issuing shell commands — any of them, not only state calls — follows the command hygiene rules in
`skills/task-state/SKILL.md`: one bare command per tool call. How a command is written decides
whether it costs the user an approval prompt, so read that section before running anything
elaborate. On hosts that run the SessionStart hook it is already in your session context.

## Default command

A `command.default` rule names the command a request runs through when the user names none
(`<AXON-DEFAULT-COMMAND>` in the session context; hosts without the hook read `policy enforce
--scope command.default`). A command or workflow the user names wins.

## If the user does not remember the current task

Use `/axon:tasks`. First turn: list unfinished tasks, propose the best ready task, present the
chooser, and **end the turn** (even when only one open task exists — no auto-select). A later
task-id choice is the go-ahead: it runs `select`, restores summary/`progress.json`, and
continues the task's lifecycle `nextCommand` with its guards — no second confirm. Recovery
states, `heldBy`, and a non-lifecycle `nextCommand` still stop at a menu, and so does an open
task that routing-taxonomy § Open tracked task sends to `/axon:work TASK-NNN` first.

## Task lifecycle

```text
draft → discuss → plan → ready → executing → review → ship → done
```

Statuses: `active`, `paused`, `blocked`, `failed`, `completed`, `cancelled`.

## Primary commands

| Command | Purpose |
| --- | --- |
| `/axon:axon [request]` | Friendly front door — AXON greets, reads context, checks unfinished tasks, and routes you to the right command (read-only; never auto-mutates) |
| `/axon:about` | Show AXON identity, creator/contact details, and installed runtime metadata |
| `/axon:project init [--control-path <path>]` | Initialize `.planning/` in the current workspace by default |
| `/axon:project info` | Show the exact workspace, control root, and state path |
| `/axon:project configure` | Define project context, standards, and policy |
| `/axon:rule [list\|add\|edit\|remove]` | Manage enforceable project rules (lock/forbid/default a decision, e.g. pin `ship.level`) |
| `/axon:cloud [get\|set\|unset] [off\|prefer\|only] [--host <id>] [--global]` | View or set the cloud settings (mode `off`/`prefer`/`only`, model, effort): project beats machine beats the built-in `off`, with an optional per-host override. Configuration only. Gate commands (`debug`, `discuss`, `do`, `explore`, `plan`, `quick`, `work`, `clarify`, `project map`) read it with `cloud get --host <id> --gate`; `execute` and `orchestrate` check their own preconditions. Setting `prefer`/`only` consents to repo upload and usage cost |
| `/axon:project doctor` | Validate state, artifacts, locks, and worktrees (warns when `.planning` history grows large) |
| `/axon:project update` | Check for a newer AXON on the source clone's origin and update after one confirm |
| `/axon:project compact` | Repack the local `.planning` git repo (non-destructive gc; never rewrites history) |
| `/axon:project map` | Build shared codebase reference docs |
| `/axon:tasks` | Interactive list of unfinished tasks (never auto-attaches; an explicit pick continues its step) |
| `/axon:report [--all] [--health]` | Read-only task dashboard and health queues |
| `/axon:clarify "<request>"` | Ask focused follow-up questions and summarize a reusable prompt brief without creating a task |
| `/axon:work "<request>"` | Clarify/scope, then implement an untracked change without creating a task |
| `/axon:task new ...` | Create a tracked task |
| `/axon:task list/show/status/select/next/continue/update/pause/block/resume/note/log/history/cancel/archive` | Manage and audit tasks |
| `/axon:discuss [task-id]` | Discuss an existing active task and approve `spec.md` |
| `/axon:explore "<topic>"` | Explore a new idea without affecting the active task |
| `/axon:plan [task-id]` | Produce and approve `plan.md` |
| `/axon:execute [task-id ...]` | Implement; may use isolated parallel workers |
| `/axon:review [task-id]` | Whole-task branch review |
| `/axon:verify [task-id]` | Fresh test/lint/build evidence |
| `/axon:ship [task-id]` | Finish at a ship level (L0 bump+commit / L1 +push / L2 +local merge into defaultBranch / L3 +MR/PR auto-merge), PR, keep, or discard — driven by per-repo `.planning/config.json` |
| `/axon:quick "..."` | Tiny untracked fix with hard scope limits |
| `/axon:do "..."` | Create a tracked fast-track task |
| `/axon:orchestrate "..."\|TASK-NNN` | Drive a full task create→spec→plan→execute→review to a stop point |
| `/axon:debug [task-id] "..."` | Systematic debugging inside a tracked task |

`/axon:axon` briefs and routes immediately. `/axon:about` owns identity and version output.

## Resolver

Explicit task ID → show compatible active task → use sole compatible task directly → ask when
multiple. The invocation authorizes the sole exact target; never select randomly. `/debug` is
stricter: without an ID it always shows the active task and asks whether to use it, choose another
compatible task, create a new debug task, or cancel. Every mutating workflow command exposes a live
lease/run before continuing.

## Interaction & journal

Every command follows `axon:interaction-contract`: native structured-choice UI when the host
exposes it, numbered text menus with `n`/`b`/`q` as fallback, invocation/selection authorization
for routine reversible actions, explicit confirmation for open/high-impact actions, an always-on next-action
choice, and pure `--json` output. Decisions are
recorded to a human-readable **journal** (`tasks/TASK-NNN/journal.md` + `.planning/journal/
YYYY-MM.md`) that complements `events.jsonl`; the engine writes state-linked phases, commands write
`proposed`/`cancelled` via the `journal` CLI. Never hand-edit journal files.

Choice transport is based on the **callable runtime capability**, not the adapter/host label. A
missing expected picker uses the lossless fallback; a newly exposed recognized picker may be used
on any of the six hosts.

**HARD-GATES (apply on every host — read `interaction-contract` for the full text):**
- **Native first.** If a native structured-choice control is callable, present choices there;
  print a text menu only when native is genuinely not callable. There is **no** input pre-fill /
  ghost-text capability on any host — never promise a "command appears in your input box".
- **Presenting a choice ENDS the turn.** Ask-and-wait, or act directly when you already hold
  approval — never both in one turn.
- **Invocation is intent.** When the user invokes an action command and the state guard passes,
  run it; do not stack a redundant confirm. Ask only when a real decision is still open.
- **Select-to-dispatch.** When a host returns a selected action, treat that selection as its
  invocation and continue immediately with the matching AXON command. Do not ask for command
  re-entry or a generic duplicate confirmation; preserve every genuine decision and
  destination-command guard.
- Adapter expectations (always verify callability): Claude Code = `AskUserQuestion`; Codex =
  `request_user_input`; Cursor = `AskQuestion`; Antigravity = `ask_question`;
  Gemini CLI = `ask_user`; Copilot = text fallback unless a recognized picker is callable.

## Approval

- `manual`: stop after every step/subtask.
- `checkpoints`: stop at important gates.
- `autonomous`: execute continuously only after scope is approved.

Initial scope/spec approval and the `/axon:ship` decision are never silently bypassed — the one
exception is ship's fail-closed `autonomous-permitted` path (an `autonomous` L3 auto-merge with
provider merge permission and all correctness gates fresh), which skips only the final confirm. A plain
`/axon:orchestrate` invocation is delegated authorization for its clear bounded scope: there is no
scope prompt, and the scope is recorded `by=user`. `--autonomous` is an accepted synonym, not a
prerequisite for delegation. Orchestration then auto-passes the spec/plan gates `by=orchestrate`
within that scope and blocks rather than auto-approving if a draft is ambiguous or widens it.

## Parallelism

- Concurrent workers always use separate branches and worktrees.
- Subtask branches may integrate into their task branch after review.
- Task branches never integrate into base before `/axon:ship`.
- Coordinator alone writes `.planning/`; workers report commit SHAs/evidence.
- Multi-task execution uses the explicit IDs/flags or exact returned task set as authorization.
  The preview is informational, and there is no generic confirmation before dispatch.

## Context efficiency

Read `state.json`, then only the selected task's `summary.md` and current-step artifacts.
Do not load every task/spec/plan. Use `progress.json` and git commits to resume after compact.

## Skills

Use the relevant skill before acting: `interaction-contract`, `task-state`, `setup`,
`brainstorming`, `writing-plans`, `subagent-driven-development`, `executing-plans`,
`systematic-debugging`, `test-driven-development`, `verification-before-completion`,
`requesting-code-review`, `receiving-code-review`, `finishing-a-development-branch`,
`using-git-worktrees`, `dispatching-parallel-agents`, `agent-browser`, `writing-skills`.

## Host project-guide discovery

Before meaningful task work (`/axon:discuss`, `/axon:plan`, `/axon:execute`, `/axon:do`,
`/axon:orchestrate`, and every command that reads or edits source; the contract test
`test_contract_host_guide_discovery.py` keeps the exempt list), discover and **Read only the
paths that exist** from this inventory (same as TASK-210 / root `AGENTS.md`). Every host reads
the shared guide (root `AGENTS.md`; nested `AGENTS.md` along the path of files being changed)
plus its own file. Skip missing paths. Do not create them. If none exist, continue **silently**
(no warn, no block).

| Host | Paths (exist-only) |
| --- | --- |
| Claude Code | `CLAUDE.md` (repo root); shared `AGENTS.md` (root, nested) |
| Gemini CLI / Google Antigravity | `GEMINI.md` (repo root); shared `AGENTS.md` (root, nested) |
| Cursor | `.cursorrules`; applicable `.cursor/rules/**/*.mdc` (task-scoped only); shared `AGENTS.md` (root, nested) |
| GitHub Copilot | `.github/copilot-instructions.md`; applicable `.github/instructions/**/*.instructions.md`; shared `AGENTS.md` (root, nested) |
| Codex | Root `AGENTS.md`; nested `AGENTS.md` along the path of files being changed |

**Precedence** when guidance conflicts:

1. User prompt and runtime constraints for the current session
2. Platform / safety boundaries
3. Closest nested `AGENTS.md` along the target path
4. Root `AGENTS.md`
5. Host-specific guides (`CLAUDE.md`, `GEMINI.md`, Cursor rules, Copilot instructions)

Host-specific guide files are read-only references. They must **never** be copied into each
other, translated, or manually synchronized. A host file that imports the shared guide with a
single `@AGENTS.md` line is a one-way import, not copying, and is allowed.

Workers under `<SUBAGENT-STOP>` skip this orientation file — `executing-tasks` is the
implementer hot-path and still requires this discovery before writing code.

## Stop conditions

- State guard does not allow the requested command.
- A task is leased by another session.
- Dependency or file-scope conflict prevents safe execution.
- Scope expands beyond the approved task.
- Tests/review fail.

Explain the blocker and preserve resumable state instead of improvising around it.
