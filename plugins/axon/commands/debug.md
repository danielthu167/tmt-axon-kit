---
description: "Systematically debug inside a tracked bugfix task"
argument-hint: "[TASK-NNN] <symptom> [--context <id>]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before reading or changing source, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Invoke `axon:task-state`, follow `axon:interaction-contract`, and use its CLI.

Run canonical preflight with `--host <host-id> --steps ready,executing`. Read `cloud` from this payload: when `mode` is not `off`, put `cloud <mode> (<source label>)` and the phase split of `skills/cloud-dispatch/references/mode-line.md` in the start line; print a non-null `warning` always. If state is uninitialized, show the exact
`.planning` path and ask whether to initialize; after setup rerun preflight and continue.

- Explicit `TASK-NNN`: use only that task when non-terminal and compatible.
- Without an ID, **never silently attach**. Show this session's focus task first — preflight's
  `focusedTask` when a `--context` was supplied, `globalActiveTask` otherwise — including status,
  step, lease holder and running run, then offer:
  1. use the focused task, when compatible;
  2. choose another compatible task from a numbered list;
  3. create a new `type=bugfix, preset=debug` task;
  4. cancel.
- If two or more compatible tasks exist, selection is mandatory even when one is global focus
  (`activeTaskId`).
- If this session has no focus task, list compatible tasks; if none exist, offer create-new or cancel.
- Creating a debug task sets global focus (`activeTaskId`); this does not pause, lease, or execute
  any other active task. With this session's focus context supplied, creation and the chooser's
  `select` both take it, so only this session's focus moves — see `axon:task-state`
  § Session focus context (`skills/task-state/references/session-focus.md`), and carry it through every state call here, not just the first.
- A foreign live lease/run blocks that task; show who owns it and let the user choose another task
  or cancel. Never steal the lease.

Require `step ∈ {ready,executing}`, and branch on which one — the engine rejects
`executing → executing`, so only a `ready` task is transitioned:

Before either branch, if `status ∈ {paused,blocked,failed}`, show the reason. When the explicit
debug invocation or returned task selection clearly requests continuing that task, run the normal
non-force `resume TASK-NNN` so `status=active`; ask only when the blocker leaves a genuinely open
outcome-changing choice. This applies at both `ready` and `executing`. `resume --force` remains a
mandatory destructive confirmation.

**If `step=ready`** (new debug run), satisfy the `ready → executing` guards explicitly:

1. **Scope.** The invocation or returned task selection authorizes the exact debug symptom/scope.
   Show an informational **preview**, then record
   `journal add --command debug --phase proposed --task TASK-NNN --scope "<symptom/scope>"`.
   If the scope changed or expanded beyond what was invoked/selected, ask once before proceeding;
   on decline record `--phase cancelled` and stop. Omit `--op` — a later debug run records its own
   entry. Record the gate only when missing or
   explicitly changed; do not overwrite an existing approval during a same-scope resume:
   `approval TASK-NNN --gate scope --decision approved --by user --note "<symptom/scope>"`.
2. **Placement, then lease.** `/debug` drives a real task with a real `fileScope`, so it owes the
   same placement call every other task entry point owes. Run
   `<literal-axon-root>/scripts/axon-state.cmd --repo . execution-guard --mode single --task <literal-task-id> --json`.
   `allowed:false` → **stop** and show `overlap`. Print the placement line and run the Relevance triage when it applies
   (see the placement rule below) **before** acquiring. Otherwise acquire the lease with the resolved
   placement spelled out: `lease TASK-NNN acquire --holder <session> --context <session> --scope <resolved-placement>`,
   and heartbeat it the same way (same flags, no `--host`) while you work. Never spell `--host`
   explicitly here: once this lease is session-bound, the identity guard checks it on every later
   call for an exact match, and letting acquire and heartbeat each default to `platform.node()` is
   the only way two separate invocations are guaranteed to agree — a hand-typed `--host` risks a
   spelling mismatch that locks this very session out of its own lease. Never omit `--scope`: the engine persists it as
   `workspace.executionScope`, and from then on the placement ladder's first tier hands that value
   back to every later command as "where this task is already running". When `resuming:true`, say so
   in one line before continuing.

   **Then honour what the guard answered — recording it is not obeying it.** The value you persist
   is where every later command will believe this task lives, so debugging somewhere else strands
   the fix exactly as an inferred scope would:
   - `placement="default-branch"` → debug directly in the main checkout. This is the ordinary case.
     Never create a code commit on the default branch; `/axon:ship` is the only step that commits.
   - `placement="worktree"` → the task gets its own worktree and branch off the default branch:
     invoke `axon:using-git-worktrees` and do the debugging **inside that worktree**. Say the
     guard's one-line `reason` (another task holds the default branch, worktree work is in flight,
     or the main workspace has dirty files not attached to this task) and warn that `git diff` in
     the main checkout will show nothing. This is a degrade, not a failure — never ask the user to
     choose. The single exception is `reasonCode="unowned-dirty"` on a task that has not started —
     run the **Relevance triage** below first.

   **Placement rule (shared with `/axon:execute` and `executing-tasks`).** Before dispatch, print
   one placement line: `placement=<placement> — <reason> (owned <ownedTotal>, unowned
   <unownedTotal>)`, then every entry of `warnings`. When the result has `resuming=false`, `allowed=true` and
   `reasonCode="unowned-dirty"`, run the **Relevance triage** from `commands/execute.md` § Placement
   rule before acquiring the lease: give each `unowned` path one verdict (`related`, `unrelated`,
   or `unsure`). When every path is related and attachable, attach them all with
   `update TASK-NNN --attach <path,...>` and re-run the guard; otherwise attach nothing and ask
   once (never offering inline while a path is in `foreignOwned` or `unattachable`). When `reason`
   carries the copy warning, say it: attached files are not in the worktree.
3. **beforeExecute.** Step 1's invocation/selection authorization was already this run's single
   go-ahead — step 2 (lease
   acquire) introduces no new decision, so nothing has changed since. Record `approval TASK-NNN
   --gate beforeExecute --decision approved --by debug` directly; do not re-confirm with the user
   regardless of `approvalMode` (interaction-contract HARD-GATE 3 — carrying forward the step-1
   authorization, not adding a second ask).
4. `transition TASK-NNN --to executing` (only `ready → executing`).

**If `step=executing`** (resume): require existing scope/`beforeExecute` approvals, then run the
same `execution-guard --mode single --task TASK-NNN` call as above and
`lease TASK-NNN acquire --holder <session> --context <session> --scope <resolved-placement>` + heartbeat
(same flags, no `--host` — see the reasoning above)
and continue; do **not** transition the step again. The guard answers `resuming:true` here, so it
returns the placement the task is already running in — say which one in a line, and never let the
scope be inferred.

**Dirty-tree guard.** The `execution-guard` call above already read the tree and applied the whole
ladder, so do not hand-roll a second answer from `worktree status` — it cannot see leases or
`fileScope`, so it both stops runs that should degrade and misses the ones that must stop. But the
engine only does half the job here, and the half it leaves you is the one that loses work:

- **A run that has not started** stops on an overlap with files not attached to it at the ladder's
  overlap rung. Nothing more to do.
- **A resuming run never stops** — the first rung answers from where the task already lives, before
  the overlap rung is ever reached. So when a `resuming:true` result carries a non-empty `overlap`,
  **say so**: list those files to the user before continuing. At the level of paths nothing can tell
  this task's own diff from another flow's, and `ship materialize-inline` commits the whole working
  tree onto the task branch — so that warning is the only thing standing between another session's
  edits and this task's branch. This applies at both placements: at `default-branch` the dirt may be
  someone else's edit mixed into yours, and at `worktree` main-checkout dirt inside this task's
  `fileScope` is foreign unless it is one of the task's attached paths (those are listed in
  `owned` and must be copied into the worktree).
- At `placement="default-branch"` also print the guard's one-line `reason`, and do not read the
  task's own uncommitted diff as a reason to stop: an inline task **is** an uncommitted diff in the
  main checkout until ship, so a dirty tree there is the normal resumed state. Stop and ask the user
  to stash only for dirt the guard did not already account for; never auto-stash or discard, and
  never tell them to commit — committing on the default branch is what trips
  `default_branch_code_commit_detected`. If that issue is caused by another session's unrelated
  commit, the user can acknowledge it with `workspace accept-base TASK-NNN --commit <full-sha>
  --by user`; do not reset or rewrite pushed history for it.

Never read a dirty tree as permission to debug inline while the persisted placement says `worktree`:
that is the exact split between where the work lives and where the engine believes it lives.

**Cloud.** Before reading or editing source, run `cloud get --host <id> --gate --json` yourself, with `<id>` this host's AXON id (literal, e.g. `codex`; not a hostname), and print the `warning`. `local` → print `line` only when it is not empty (mode `off` prints nothing) and continue below. `stop` → print `reason` and stop. Do not load any skill for `local` or `stop`. `cloud` → only now follow `axon:cloud-dispatch` Dispatch (§ Gate already run above) with kind `write`, keeping this task's lease alive with the Dispatch heartbeat while you wait, and use its result in place of local source work. If the call fails under `only` (`fallback: stop`), stop; never work locally in its place. Under `prefer` (`fallback: local`), print why and continue below locally. Under mode `only` this command never reads or edits workspace source on this machine; dialogue, menus and `.planning` writes stay local. When the preflight fragment was printed, print only a `warning`/`reason` it lacked, not `line` again.

Before the first code edit, resolve `policy enforce --scope lang.comment` (developer-facing
comments) and `policy enforce --scope lang.content` (strings the product's end users see)
separately. Apply each value whatever `tier` it came from; `auto` means match the strings already
in the file. Identifiers stay English.

Then invoke `axon:systematic-debugging`: reliable repro, ranked hypotheses, evidence,
root-cause fix, regression test, cleanup. Store evidence in task summary/events. When the fix and
regression test pass, invoke `axon:verification-before-completion`, then
`transition TASK-NNN --to review`.

**Cleanup on every exit** (success, failure, or block): `lease TASK-NNN release --holder <session>`.
On failure record `fail TASK-NNN --reason "<why>" [--blocked]` and preserve the current step.

When a hypothesis turns on a fact from outside the repository — an upstream bug report, a version's
changelog, a documented API contract — get it through `axon:researching-the-web` rather than from
memory, and cite the `RSCH-…` code beside the evidence line. A hypothesis resting on a
half-remembered release note is the kind of confident wrong turn that burns one of the three
attempts below.

Maintain `tasks/TASK-NNN/debug.md` with Reproduction, Evidence, Ranked hypotheses, Experiments,
Root cause, Regression test, and Fix. Before ending, record the `debug_findings` checkpoint:
`<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind debug_findings --artifacts .planning/tasks/TASK-NNN/debug.md`
After three failed fix hypotheses, `block` the task and
require architectural discussion instead of attempting a fourth guess. End with the interaction-
contract next-action menu (primary: `/axon:review TASK-NNN`).
