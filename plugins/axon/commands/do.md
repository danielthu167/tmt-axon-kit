---
description: "Create and execute one tracked fast-track task"
argument-hint: "<work-description> [--context <id>]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before creating/executing the fast-track task, follow
`using-axon` § Host project-guide discovery (exist-only Read of the TASK-210 inventory; skip
missing; silent if none).

Invoke `axon:task-state`, follow `axon:interaction-contract`, and use its CLI.

Run canonical preflight without a task guard:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --host <host-id> --context <session>
```

Read `cloud` from this payload: when `mode` is not `off`, put `cloud <mode> (<source label>)` and the phase split of `skills/cloud-dispatch/references/mode-line.md` in the start line; print a non-null `warning` always.

This preflight deliberately passes no `--include`: `/do` creates its task afterwards, so every
include block would be `null` here. The verify/review/ship phases that follow run their own
preflight with the blocks they consume.

If state is uninitialized, show the exact `.planning`
path and ask whether to initialize; after setup rerun preflight. If another task is currently
selected or running, show it and explain that `/do` creates a separate task and sets global focus
(`activeTaskId`) without pausing, leasing, or executing the existing task.

Carry this session's focus context through preflight **and** the `create` that follows — see
`axon:task-state` § Session focus context (`skills/task-state/references/session-focus.md`). With a context, creation focuses this session only and
leaves `activeTaskId` where it was, so a `/do` here cannot yank another session off its task.
Without one, the global-focus sentence above is what actually happens; say so rather than implying
isolation.

Validate and restate scope, then call
`axon-state.cmd --repo . config approval show --json` **before task creation** and read
`defaultApprovalMode`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . config approval show --json
```

Resolve test strategy before creation. Consult
`policy enforce --scope plan.testStrategy --candidates auto,manual --json`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy enforce --scope plan.testStrategy --candidates auto,manual --json
```

A locked value or an
already configured project strategy is resolved and must not be asked again. Establish the
applicable invocation/choice authorization before creating anything.

- With `defaultApprovalMode=autonomous` and a clear request, the `/do` invocation is delegated scope approval.
  Show a short preview for transparency, immediately create with
  `create --title "<description>" --preset fast-track --test-strategy <resolved>` (use `auto` when
  no strategy is pinned), and do not present a confirm menu. A long description makes `create` fail
  rather than ship a truncated branch name; add `--slug "<2-4 English words>"` naming the outcome
  (kebab-case, max 32 chars) and re-run. The error text carries the same rule.
- With `manual` or `checkpoints`, if strategy is unresolved, present a **single combined scope-and-test-strategy choice**:
  approve the shown scope with `auto`, approve it with `manual`,
  revise, or cancel. The returned strategy selection also authorizes the exact scope; never ask a
  separate scope confirm.
- With `manual` or `checkpoints` and a resolved strategy (locked or already set), the invocation authorizes the exact clear scope.
  Show an informational preview, create immediately, and do not ask about strategy or show a
  generic confirm.

If the user declines, no task exists yet — record a project-level
`journal add --command do --phase cancelled` (no `--task`) and stop. (No task id exists, so there is
no stable per-task `--op` to reuse here.) Once authorized, create the task with the resolved
strategy (the engine journals `created`), carrying this session's context:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . create --title "<description>" --preset fast-track --test-strategy auto --context <session>
```

Then record the exact scope and persist the scope_handoff checkpoint:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate scope --decision approved --by user --note "<scope>"
```

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind scope_handoff --artifacts .planning/tasks/TASK-NNN/task.md
```

**Conditional peer gate (multi-repo linking).** Right after `create` returns the new task
id, apply the same conditional peer gate `commands/task.md` documents for `task new`: read
`.planning/links.json` via `link list`

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . link list --json
```

— if peers exist, ask once (native structured-choice
per `interaction-contract`, text fallback otherwise) whether this task also needs a linked
stub in any peer, and on yes create it with `create --repo <peer> --link-to ...`. The
engine mirrors the reverse back-ref onto this task (non-gating); if that fails, run only the
printed `fix:` line; the peer stub is already committed. **No `links.json` → stay silent, exactly as
today** — this is the same gateway invariant, not a `/do`-specific behavior. Do not
duplicate the full flow description here; follow `commands/task.md`'s gate verbatim.
That includes capturing canonical absolute roots before the peer write and carrying
this repository's root as `--coordinator-root` when the same session later executes
the peer task.

**Cloud.** Before reading or editing source, run `cloud get --host <id> --gate --json` yourself, with `<id>` this host's AXON id (literal, e.g. `codex`; not a hostname), and print the `warning`. `local` → print `line` only when it is not empty (mode `off` prints nothing) and continue below. `stop` → print `reason` and stop. Do not load any skill for `local` or `stop`. `cloud` → only now follow `axon:cloud-dispatch` Dispatch (§ Gate already run above) with kind `write` and use its result in place of local source work. If the call fails under `only` (`fallback: stop`), stop; never work locally in its place. Under `prefer` (`fallback: local`), print why and continue below locally. Under mode `only` this command never reads or edits workspace source on this machine; dialogue, menus and `.planning` writes stay local. When the preflight fragment was printed, print only a `warning`/`reason` it lacked, not `line` again.

**Resolve placement before dispatch.** Run

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . execution-guard --mode single --task TASK-NNN --json
```

`allowed:false` → **stop** and show `overlap`: a dirty file intersecting this task's `fileScope`
and not attached to this task means two flows would edit the same file, and a private worktree
does not fix that. A `resuming:true` result carrying a non-empty `overlap` does **not** stop — the ladder stops on nothing after
`resuming` — so **say so to the user** in one line: that warning is all that stands between another
flow's edits and this task's diff, because `ship materialize-inline` commits the whole working tree
onto the task branch. When the result has `resuming=false`, `allowed=true` and
`reasonCode="unowned-dirty"`, run the **Relevance triage** from `commands/execute.md` § Placement
rule before the lease, then use the placement the re-run returns. Otherwise carry
`placement` into the dispatch below as the resolved placement. `/do` is a full entry point like
`/execute`, so it owes this call: `axon:executing-tasks` step 4 treats placement as **already
decided by the caller** and explicitly does not re-derive it, so skipping the guard here leaves the
run with no overlap check at all.

Then hand the task to the `axon:executing-tasks` skill with `leaseOwner=skill`,
`placement=<resolved placement>`, `approvalActor=do`, `runMode=unbounded` (or `bounded` if the user
asked for autonomous bounds),
`beforeExecuteAuthorization=delegated` for the autonomous branch, otherwise
`beforeExecuteAuthorization=confirmed`. The invocation delegation, routine invocation
authorization, or single combined choice above was already this run's one authorization, so
`executing-tasks` must not reopen
`beforeExecute` as a separate ask (interaction-contract HARD-GATE 3). The task's `approvalMode`
still governs any *later* mid-execution checkpoint. That skill owns the lease, `beforeExecute`
gate, dispatch, verification, the `executing → review` transition, and cleanup — do not reproduce
it here, and do not shell out to `/axon:execute`.

If scope expands mid-flight, do **not** try to convert this task — the engine forbids changing
`preset` once execution has started. Scope expansion is one of `executing-tasks`' stop conditions:
it blocks the task and releases the lease as part of its own cleanup (it owns the lease here, so do
**not** release it again from `/do`). Once it has stopped, preview the broader full-task scope,
the blocked original task, the proposed link, and the route (`/axon:discuss`). Then **ask for
exact approval** before creating or routing anything.
The exact returned approval authorizes creation and routing once; carry it downstream and do not
ask a second generic question.

Only after that approval, run `create --preset full` for a **new** task, link it back to the old one
(`--external-ref TASK-NNN` or a `note`), and route to `/axon:discuss <new-id>`
— pass the **new task id**, not a quoted description (a quoted
description would create yet another task). The invariant is: declining leaves the original task
blocked and creates no new task; record the cancelled scope-expansion handoff and stop. For an untracked tiny change,
direct the user to `/axon:quick "<change>"`. End with the interaction-contract next-action menu
(primary: `/axon:review TASK-NNN`).
