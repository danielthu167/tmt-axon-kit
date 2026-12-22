---
name: executing-tasks
description: Use when a axon command must drive one or more ready tasks through the execute phase (executing → review) — lease, bounded autonomous run, worktree isolation, subagent dispatch, progress recording, and stop conditions. Shared by /axon:execute and /axon:orchestrate so the execution logic lives in one place; do not reproduce it in a command.
user-invocable: false
---

# Executing Tasks

Canonical coordinator for the **execute phase** of a tracked task. `/axon:execute` and
`/axon:orchestrate` both invoke this skill instead of duplicating the steps or shelling
out to another slash command. Always invoke `axon:task-state` first and use its CLI.

**Host project-guide discovery:** Before writing or editing code (and before dispatching
workers), follow `using-axon` § Host project-guide discovery — exist-only Read of the TASK-210
inventory (root and nested `AGENTS.md` for every host, plus `CLAUDE.md`, `GEMINI.md`, Cursor/Copilot rules); skip
missing paths; continue silently if none exist. This is the implementer hot-path for workers that
skip `using-axon` orientation.

## Inputs

The calling command resolves and passes an explicit input contract (do **not** infer these from
flags):

- **tasks** — one or more task ids, each `status=active` and `step ∈ {ready, executing}`, with
  dependencies completed and no active foreign lease.
- **already-resolved execution mode** — `inline` (this session writes the code), `parallel N`
  (dispatched workers), or `cloud` (a Claude Code cloud session writes the code; see **Cloud
  dispatch** in step 5). The caller resolves explicit flags, host capability, and task count before
  invoking this skill. This skill must not prompt for execution mode or silently change it.
- **already-resolved placement** — `default-branch`, `worktree`, or `primary`, decided by the
  caller from `execution-guard --mode single --task TASK-NNN`. **Mode and placement are
  independent**: `inline` + `worktree` is a normal, correct combination (the caller writes the code
  itself, inside the task's worktree) and this skill must honour it rather than re-deriving
  placement from the mode. `primary` means the post-inline ship window on the primary checkout
  (same physical root as `default-branch`); lease with `--scope default-branch` without clobbering
  `workspace.executionScope=primary`. Multi-task runs are always `worktree`. This skill never asks about placement and never changes it.
- **approval** — `--approval MODE` applies to this run only; otherwise the task's `approvalMode`.
- **runMode** — `bounded` or `unbounded`. `bounded` always starts a CLI `run` so `until`,
  `maxAttempts`, and `timeout` are enforced. `/orchestrate` and `--autonomous` always pass
  `bounded`. Omitted bounds fall back to `policy.execution.*`.
- **bounds** — `until` (default `review`), `maxAttempts`, `timeout`, `budget`. `until` is always an
  **engine step name**, never a `/orchestrate` `--until` value: that command names the *work* that
  finishes and translates before calling here (its `--until execute` arrives as `until=review`).
  **`until` bounds the run, not this skill.** A caller driving a longer orchestration passes the
  run's own bound — `ship` or `done` — because the same run keeps counting attempts and the deadline
  across the review and ship phases the caller runs afterwards. Accept those values; do **not** refuse
  them and do **not** read them as permission to continue. This skill's own ceiling is fixed: it
  advances no further than `review` whatever `until` says, because recording review evidence, closing
  `userReadiness`, and shipping belong to the caller.
  `budget`
  (`economy|balanced|quality`, default `balanced`) is not merely recorded on the run:
  `axon:subagent-driven-development` reads it to right-size per-task review **ceremony**
  or `axon:executing-plans` for inline (see each **Ceremony by Budget**) — `economy` collapses a mechanical task's two review
  stages into one combined pass and limits fix loops to Critical, `balanced` keeps the
  full two-stage loop, `quality` raises reviewer model tier. The final whole-branch
  review always runs regardless of budget.
- **leaseHolder** — id phiên `<AXON-SESSION-CONTEXT>` của caller, dùng làm cả
  `--holder` lẫn `--context`. Không phải một chuỗi tự đặt khi host CÓ phát id:
  engine từ chối khi hai giá trị lệch nhau, và một lease lấy bằng id phiên chỉ
  phiên đó làm mới được. Host không phát `<AXON-SESSION-CONTEXT>` thì chỉ bỏ
  `--context` (không có gì để truyền) — `--holder` **vẫn bắt buộc** (`lease
  --help` không đặt nó trong ngoặc vuông; thiếu nó lệnh chết ngay với `error:
  the following arguments are required: --holder`), dùng một chuỗi holder do
  caller tự đặt như trước TASK-185. Lease đó ghi `identity="unverified"` và
  không bị `enforce_lease_identity` kiểm gì thêm; nói rõ máy này không phân
  biệt được phiên.
- **leaseOwner** — `caller` (the caller already holds the lease and will release it) or `skill`
  (this skill acquires and releases it). Governs cleanup; see step 7.
- **approvalActor** — the `--by` value this skill uses for the one gate it records
  (`beforeExecute`), e.g. `execute` or `orchestrate`.
- **beforeExecuteAuthorization** — the caller's explicit attestation that the single up-front
  authorization already covered `beforeExecute`: `confirmed` (interactive) or `delegated`
  (`--autonomous`). Only this field — never `runMode` alone — lets the skill skip the `beforeExecute`
  prompt. Absent (or any other value) → record `beforeExecute` per `approvalMode`.
- **targetRepo** — (optional, defaults to `.`) The canonical absolute root of the repository owning the
  task. In cross-repo execution, all state calls MUST pass `--repo <targetRepo>`, and all worker dispatch
  MUST use `Cwd: <task-worktree-path>` of that target repo to prevent polluting the coordinator's checkout.

## Procedure

1. **Guard.** Reject unresolved dependencies and foreign leases. For multiple tasks, the caller
   must already have printed the task/scope/dependency/conflict/worker preview and hold exact-set
   authorization from invocation, flags, or the returned multi-selection — do not dispatch
   without it.
2. **Scope is the caller's responsibility — never self-approved here.** Require `scope` to be
   already approved (check `approvals.scope` via CLI `show`):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . show TASK-NNN --json
   ```

   If it is missing, **refuse and stop**
   — the caller must obtain scope approval first (a human gate, or delegated invocation through
   `/orchestrate` (plain or `--autonomous`)). This skill never records `scope`, so it cannot silently approve a
   fast-track/debug task's scope. It owns **only** the `beforeExecute` gate. **The deciding factor is
   the explicit `beforeExecuteAuthorization` field, not `runMode` and not the stored `approvalMode`:**
   - `beforeExecuteAuthorization ∈ {confirmed, delegated}` — the caller attests its single up-front
     authorization already covered `beforeExecute` (`/execute`, `/do`, or `/orchestrate`).
     Machine-approve `approval … --gate beforeExecute --by <approvalActor>` regardless of
     `approvalMode` and **never re-prompt** — that is what makes those flows exactly one confirmation.

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate beforeExecute --decision approved --by <approval-actor>
     ```

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind before_execute
     ```

     `/do` always passes one of these authorization values.
   - Otherwise (field absent — a legacy or unknown caller) — record per `approvalMode`: in
     `autonomous` auto-record; in `checkpoints`/`manual`, obtain the user's `beforeExecute`
     confirmation first. A bare `runMode=bounded` is **not** sufficient to skip.

   The caller must not record `beforeExecute` (it would overwrite this).
   **Lease:** if `leaseOwner=skill`, acquire with the **resolved placement**, always spelled out —
   `lease acquire --holder <leaseHolder> --context <leaseHolder> --scope default-branch` or
   `lease acquire --holder <leaseHolder> --context <leaseHolder> --scope worktree` (once per task):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . lease TASK-NNN acquire --holder <session> --context <session> --scope <placement>
   ```

   **Never omit `--scope`.** Left off, the engine falls back through the live lease, then the
   persisted `task.workspace.executionScope`, then a locked `execute.mode` rule, then `worktree` —
   and it writes whatever it picked back onto `task.workspace.executionScope`, silently undoing a
   `mode switch`. Do not derive the scope from the execution mode either: `inline` + `worktree` is
   a legitimate pair. Heartbeat with the same flags as the acquire above —
   `--holder <leaseHolder> --context <leaseHolder>` (no `--host`) — in every case: once a lease is
   session-bound, `enforce_lease_identity` compares these flags against the acquire call for an
   exact match, and a heartbeat that drops `--context` fails that check and lets another session
   reclaim the lease out from under a run that is still going. A coordinator blocked on a
   subagent cannot heartbeat: before a dispatch that may outlast the lease, add
   `--ttl <seconds>` longer than the expected run to this call, and repeat it on later heartbeats.

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . lease TASK-NNN heartbeat --holder <session> --context <session>
   ```

   If `leaseOwner=caller`, the lease is already held — heartbeat it the same way
   (`--holder <leaseHolder> --context <leaseHolder>`, no `--host`), do not re-acquire.
3. **Run.** When `runMode=bounded`, start a bounded run with CLI `run ... start` (record that
   **this invocation started it**):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . run TASK-NNN start --until review
   ```

   Before each implementation attempt call `run ... attempt`
   (the CLI rejects expired deadlines and exhausted attempt limits). Transition only tasks at
   `ready` to `executing`:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to executing
   ```

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . run TASK-NNN attempt
   ```

   A task already at `executing` is a resume: continue in place and never
   issue `executing → executing`, which the engine rejects.
4. **Isolation.** The shared **dirty-tree guard** still holds for every entry point — `/execute`,
   `/do`, `/debug`, `/quick`, `/orchestrate`, and review-fix — but who answers it differs. Its one
   non-negotiable rule: **any dirty file intersecting the task's `fileScope` and not attached to this
   task stops the run**, with the files listed. That is a guardrail against two flows editing the same file, not a git
   limitation, so an isolated worktree does not excuse it.
   **The one exception, and be precise about how wide it is:** once a task has started
   (`resuming:true`), the guard reports the overlap but does **not** stop. That is not "it ignores
   the task's own work" — at the level of file paths nothing can tell this task's uncommitted diff
   from another flow's, so after `resuming` it stops on **nothing**. The exception exists because
   at placement `default-branch` the task *is* an uncommitted diff inside its own `fileScope`, so
   a stop there would block every resume. The cost is real and lands on the caller: when a
   resuming result carries a non-empty `overlap`, **say so to the user** — that warning is the
   only thing left between another flow's edits and this task's diff, because `ship
   materialize-inline` commits the whole working tree onto the task branch. Note also what the
   stop message must not say: telling the user to *commit* those files is the one move that trips
   `default_branch_code_commit_detected`.
   - `/quick` edits directly and asks the tree itself with
     `<literal-axon-root>/scripts/axon-state.cmd --repo . worktree status --json` →
     `{"dirty":bool,"files":[...]}`, applying that rule before touching code. It creates no task,
     so there is no `fileScope` to resolve a placement against.
   - `/debug` is **not** in that category, however directly it edits: it takes or creates a real
     `type=bugfix, preset=debug` task, with a `fileScope` and a lease. It owes the guard call and an
     explicit `--scope` exactly like the entry points below. Exempting it on the strength of "it
     edits directly" is how a debug fix ends up stranded as an uncommitted diff in the main checkout
     while the next fix round runs in a worktree cut from the default branch.
   - `/execute`, `/do`, `/orchestrate`, `/debug`, and `/review`'s fix-dispatch each call
     `execution-guard --mode single --task TASK-NNN` themselves — the engine applies the ladder
     there so the command never has to hand-roll it. Every entry point that reaches this skill
     owes that call; this skill does not re-derive it, so a caller that skips it leaves the run
     with **no** overlap check at all. `--task` needs the task to exist, so a command that creates
     the task first (`/do`, `/orchestrate` from a description) calls the guard **after** `create`,
     not in its preflight pass.

   The placement is therefore already decided by the time this skill runs (see Inputs) — for a
   single task the caller got it from that guard, which already applied the whole ladder:
   **the task already started** (it has a persisted `workspace.executionScope`, or its own live
   lease) → that same place, returned with `resuming:true`, and no other rung is consulted; dirty
   file overlapping `fileScope` and not attached to this task → the caller stopped and never
   reached this skill; another task holding the default branch, worktree work in flight, or a main
   workspace with dirty files not attached to this task → `worktree`; otherwise (clean, or every
   dirty file attached via `update TASK-NNN --attach`) `default-branch`. Do **not** re-run that decision here and
   do **not** substitute your own dirty-tree check for it. What remains is honouring it:
   - **Placement `default-branch`:** run **on the default branch in the main checkout** —
     intentional, so the user reviews the diff directly. Do **not** create a worktree, and
     **never** auto-stash, auto-discard, or absorb anyone's changes. If the tree turns out dirty in
     a way the guard did not see (it changed under you), stop and report — do not clean it up.
   - **Placement `worktree`:** the task gets its own worktree + branch off the default branch via
     `axon:using-git-worktrees`. Each task worktree is independent, so a dirty main workspace that
     does not overlap the task's `fileScope` is not a reason to stop.
   - **Parallel (multi task):** always `worktree`, one per task, same skill.

   **Placement rule (shared with `/axon:execute` and `/axon:debug`; the caller prints it).** One
   placement line: `placement=<placement> — <reason> (owned <ownedTotal>, unowned
   <unownedTotal>)`, then every entry of `warnings`. For `reasonCode="unowned-dirty"` on a task that has not started, the caller
   runs the **Relevance triage** (`commands/execute.md` § Placement rule) before acquiring the
   lease; this skill does not repeat it. When `reason` carries the copy warning, say it: attached files are not in the
   worktree.

   Context focus is not isolation; it only chooses which task a section resolves by default.
5. **Dispatch.** Mode picks the writer, placement picks the tree: `inline` executes in this session
   (in the main checkout or the task worktree, per placement); parallel executes in
   per-task worktrees off the default branch. Parallel/default path: invoke
   `axon:subagent-driven-development`. Inline path: invoke `axon:executing-plans`. Workers never
   edit `.planning/`; helpers preserve caller-resolved mode. The caller owns independent final
   review for inline; helpers return at review, never start finishing or ship. The coordinator
   records status/commit with CLI `progress` after every subtask
   and attempt (using `--repo <targetRepo>` if executing a peer task):

Before writing or editing code, resolve these two scopes separately and never merge them into one
instruction:

- `policy enforce --scope lang.comment` — developer-facing comments (docstrings, `//` / `#`).
- `policy enforce --scope lang.content` — string literals the product's end-users see (UI labels,
  toasts, errors, placeholders).

Apply the resolved value whatever `tier` it came from — a repository that configured nothing still
gets a real answer, and that answer is the point. The one exception is the value `auto`: it means
the axis is deliberately unconstrained, so match the strings already in the file instead of picking
a language. Variable, function, and class names are always English regardless of either scope.

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo <targetRepo> progress TASK-NNN --subtask-id <subtask-id> --status completed
   ```

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo <targetRepo> checkpoint TASK-NNN --kind progress
   ```

   **Cloud dispatch.** The caller's `route` call returned `cloud` (`commands/execute.md` § Cloud
   mode; settings live in `/axon:cloud`). Follow `axon:cloud-dispatch` Dispatch with kind `write`, with no question to the user between its steps; this
   skill owns lease, run, state, review and ship. Under `only` or an explicit `--cloud`, failure
   stops with its reason; never run the task locally in its place. Under `prefer`, say why and
   run it locally.
   Use lease heartbeat throughout with `--holder <leaseHolder> --context <leaseHolder>`, no `--host`. As cloud
   claims are not evidence, under `prefer` and `off` re-run the task's verify commands locally before advancing;
   under `only` a fresh cloud `verify` session (`cloud brief --purpose verify`) replaces the local re-run and
   is recorded as cloud-claimed evidence. The independent review gate still applies.
   Record an "executed by" entry (cloud, model, effort, session, proof, commit) in the journal
   and `summary.md`.

   Any implementer or fixer dispatch must receive the resolved placement, default
   branch, task branch, exact work directory (within the target repo's tree/worktree), and explicit Git result contract.
   Never let a worker infer whether it should commit from execution mode alone.

   **Never commit code on the default branch.** With placement `default-branch` the whole task is
   an uncommitted diff in the main checkout until `/axon:ship` runs `ship materialize-inline` —
   that is the only step allowed to create the task's code commit and cut its branch. A code commit
   landing on the default branch mid-task invalidates the workspace
   (`default_branch_code_commit_detected`), which staleens every piece of evidence and blocks ship.
   The issue carries a way out, but read it: `mode switch --to worktree` moves the **working-tree
   diff**, not a commit already made. Undo the commit on the default branch first (`git reset
   --soft HEAD~1` puts the work back in the tree), then switch. Switching while the tree is clean
   moves nothing, cuts the task branch at the default branch, and silences the check while the code
   stays exactly where it must not be. Do not commit "just to be safe", and do not work around the
   guard.

   **A commit that is not this task's.** Another session may push its own commit to the default
   branch. The engine treats it as unrelated by itself only when the task has a concrete `fileScope`
   (or, with none, `attachedPaths`) and every path that commit changes (both ends of a rename; a
   merge against its first parent) is known and sits outside the scope and the attached paths.
   Another task's recorded ship commit is skipped too. Anything else stays flagged: author and lease
   creator say nothing about ownership. After you have checked a flagged commit by hand and it is
   not this task's work, the user can acknowledge that one commit with
   `workspace accept-base TASK-NNN --commit <full-sha> --by user`. It only records the sha in task
   state and events: the baseline, HEAD, index and working tree stay as they are, other commits stay
   flagged, and earlier review/verify evidence stays stale until it is re-run. Never pass `--by
   user` on the user's behalf.

   **Inline checkpoints and their failure notice.** For a task at placement `default-branch` each
   `progress` call also
   writes a checkpoint commit of the whole working tree onto the task's own branch (plumbing against
   a temp index — HEAD, the checkout, the real index, and the working tree are untouched; the main
   checkout stays on the default branch and stays dirty). That moves `refs/heads/<task-branch>`
   only — the default branch ref never moves, so this does not violate the rule above. Commits
   appearing on the task branch mid-run are expected; never reset or delete that branch to
   "clean up".
   When a checkpoint cannot be written, `progress` prints one line on **stderr** starting with
   `[axon] inline checkpoint` (naming the failed step, or the skip reason) and still exits 0. Some
   causes persist for the whole run — git cannot resolve a commit identity, repository config is
   blocked — so the safety net is then off for every remaining subtask. **Surface that warning to
   the user at least once per run**, in plain language, and continue: it is a notice, never a stop
   condition, and it never changes the execute outcome.
6. **Verify + advance (honor `testStrategy`).** Read the task `testStrategy` (default `ask` ⇒ treat
   as `auto`):
   - **`auto`** — invoke `axon:verification-before-completion` and require its evidence
     (including the test suite) to pass before advancing.
   - **`manual`** — the user verifies functionally, so **do not** auto-run the test suite. Run only
     the available cheap static checks (build/lint/typecheck) and require *their* evidence; then
     advance with an explicit "manual runtime acceptance pending" note. Skipping the auto suite here
     is intended, not a verification gap (see `axon:verification-before-completion`).

   Only then transition `executing → review`:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to review
   ```

   **Stop at `until`** (this skill only runs when `until`
   reaches the execute phase). Never merge task branches into base; never invoke `/axon:ship`.
   Stopping at `review` here means the task *reached* that step — the review verdict is recorded and
   readiness closed by the caller, not here. A caller driving `/orchestrate --until review|ship` will
   re-enter this skill at `executing` for each fix round; that re-entry is a resume, so continue in
   place and never issue `executing → executing`.

   Verify evidence can be recorded independently of review at any point during execution — it no
   longer requires a prior PASSed review. A code fix committed after evidence was recorded makes
   that evidence stale automatically (headSha changes), so the next `/axon:verify` (and, for review,
   `/axon:review`) run before ship picks it up without any special handling here.
7. **Cleanup (always, ownership-scoped).** On **every** exit — success at `review`, `until` stop,
   or failure — clean up exactly what this invocation owns:
   - `if run started by this invocation:` `run ... stop --reason <why>`.

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . run TASK-NNN stop --reason "<reason>"
     ```

   - `if leaseOwner == skill:` `lease release --holder <leaseHolder>`.

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . lease TASK-NNN release --holder <session>
     ```

     If `leaseOwner == caller`,
     **leave the lease** — the caller holds it for a longer scope and will release it.
   Never leave a `running` run you started to age out on TTL.
8. **Failure.** On blocker, timeout, exhausted attempts, repeated verification failure, or scope
   expansion: use CLI `fail` (or `block`) with a reason, preserve the current step, run the cleanup
   in step 7, and stop. Do not guess.

## Stop conditions (autonomous)

Stop and hand back at: `until` reached, blocker, timeout, repeated verification failure, scope
expansion beyond approved scope, or an approval the mode requires. Progress is persisted after
every subtask and attempt so the run is resumable. Run + lease are always cleaned up (step 7).
`/axon:ship` is never automatic.

## Journal

Do not write journal entries from this skill. The state-linked phases (`started`, `blocked`,
`failed`, `completed`) are emitted by the engine inside the same lock as the matching transition;
the invoking command owns the `proposed`/`cancelled` entries. See `axon:interaction-contract`.
