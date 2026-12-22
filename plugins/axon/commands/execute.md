---
description: "Execute one or more ready tasks with isolation, resumable progress, and review gates"
argument-hint: "[TASK-NNN ...] [--parallel N|--inline|--cloud] [--ready] [--pick] [--approval MODE] [--budget PRESET] [--autonomous --until review --max-attempts N --timeout 45m]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before implementing, follow `using-axon` § Host project-guide
discovery (exist-only Read of the TASK-210 inventory; skip missing; silent if none).
`executing-tasks` repeats this obligation on the implementer hot-path.

Invoke `axon:task-state` and follow `axon:interaction-contract`.
For rule handling, call only `policy check` or `policy enforce`. Consume the AXON CLI result
directly; do not inspect external rules or reimplement policy logic in this command.

For AXON plugin verification evidence, issue one bare
`python3 plugins/axon/scripts/run_tests.py …` (tier, `affected --changed`, or
`plugins/axon/tests/*.py`). No `| tee`, `python -c`, or bare `unittest`; inspect output with Read.

No-duplicate-confirm: a satisfied task selection (or an explicit flag standing in for it)
authorizes this exact step; do not re-ask the same go-ahead again later in this command or in any
skill it invokes. Execution mode and placement are **decided, not asked** (steps 2 and 3), so they
never add a prompt of their own.

1. Run canonical preflight with `--status active --steps ready,executing`:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . preflight --host <host-id> TASK-NNN --context <session> --status active --steps ready,executing --include crossRepo
   ```

   Read `cloud` from this payload: when `mode` is not `off`, put `cloud <mode> (<source label>)` and the phase split of `skills/cloud-dispatch/references/mode-line.md` in the start line; print a non-null `warning` always.

   The `crossRepo` block (`{blockers, affected, changedFilesConsidered:false}`) shows cross-repo
   blockers — an upstream peer not completed, or a malformed link — before any dispatch, so the
   user sees them up front. It is advisory: `execution-guard --task` (`crossRepoBlockers[]`) and
   `transition --to executing` enforce the same blockers in the engine, and `--force` does not
   bypass them. `changedFilesConsidered:false` means scope-overlap peers are not judged here.

   If state is
   uninitialized, ask whether to initialize and rerun preflight after setup. Resolve explicit task
   IDs, or `--ready`; without either, show this session's compatible focus task. If no compatible
   focused task exists, use the sole compatible task directly or require selection from multiple
   compatible tasks. A preflight `resolution=incompatible` **stops here** — see `axon:task-state`
   § *Mandatory command preflight*, step 3: this session's own focus does not satisfy the guard, so
   report it and ask; never fall through to `compatibleTasks`, which holds another session's task.
   **Multi-select picker** — when invoked with no task IDs and no `--ready` (or with `--pick`
   explicitly) AND more than one compatible task exists (`active`, step `ready`/`executing`,
   dependencies done, no foreign lease): present all compatible tasks as a multi-select via
   `interaction-contract`. Always **detect a callable multi-select capability at runtime**, independent of
   the host label (`AskUserQuestion` multiSelect, `ask_question` with `is_multi_select=true`, or
   `ask_user` multi-select are examples). If none is callable, use the **lossless numbered-text
   multi-select fallback** accepting space/comma-separated IDs. Selecting a single ID collapses to
   the single-task path, whose placement step 3 resolves;
   selecting multiple IDs enters the parallel worktree path (preview + dispatch-preview table +
   `execution-guard --mode multi` + dispatch). The returned multi-selection authorizes that exact
   task set; do not ask a second generic confirm. If only one compatible task exists, skip the
   picker and use it directly.
   Show lease/run ownership for every target. Reject unresolved dependencies and active foreign
   leases/runs; never steal them.

   **Proactive base-freshness check (worktree resume only).** For any target already at
   `step=executing` with `executionScope=worktree` (a resume, not a fresh dispatch), compare the
   default branch's current HEAD (`git rev-parse <default-branch>`) against the merge-base of the
   task branch and the default branch (`git merge-base <default-branch> <task-branch>`). This is a
   lighter, independent heuristic — **not** the same check as `evidence_freshness`'s `base` stale
   detection (which compares a *recorded* review/verify `baseSha` against the current default-branch
   HEAD and only exists once evidence has been recorded); this proactive check has no evidence to
   compare yet, so it falls back to the branch's merge-base instead. Both read-only git calls
   (`merge-base`, `rev-parse`, and a `git rev-list --count <merge-base>..<default-branch>` for the
   commit count) are fine to run automatically — "never run git automatically" in this step refers to
   *mutating* commands (rebase/merge), not read-only inspection. If the default branch has advanced
   past that merge-base, print a short non-blocking warning (default branch name + commit count
   ahead) and suggest rebasing/merging the task branch soon. Never block continuing the task, and
   never alter the existing hard stale-block in `ship`/`review`. Skip silently when the task is not
   `worktree` scope or the default branch has not advanced past the merge-base.
2. Resolve execution mode before preview/authorization. **No mode menu is ever shown** — this is a
   decision the command makes and reports, not one it asks.
   **Rule consult first (per interaction-contract § Project-rule enforcement, `skills/interaction-contract/references/policy-enforcement.md`).** Before deciding,
   run `policy enforce --scope execute.mode --candidates inline,subagent,parallel --json`

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy enforce --scope execute.mode --candidates inline,subagent,parallel --json
   ```

   and apply the result (`lock` → use `value` and say it is pinned; `filter` → drop the forbidden
   options; `default` → start from `value`; `none` → behave as below). Likewise, when the per-run
   approval mode is still open, consult `policy enforce --scope execute.approval --candidates
   manual,checkpoints,autonomous --json`:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy enforce --scope execute.approval --candidates manual,checkpoints,autonomous --json
   ```

   A `lock` to `autonomous` means the run is authorized
   continuously and `beforeExecute` is not re-prompted. This is what lets `/axon:rule` (or an
   approval profile) pin these decisions so they stop being asked.
   - explicit `--inline` → Inline, except under mode `only`, where `route` stops it.
   - explicit `--parallel N` → Subagent/parallel N.
   - explicit `--cloud` → Cloud, **only** when `route` below returns `cloud`.
   - cloud follows `execute.cloud`: mode `only` resolves one task to `cloud` with no flag, and it is
     mandatory. Any failure stops with its reason and never silently runs locally; an explicit
     `--inline`/`--parallel N` stops with the `/axon:cloud set prefer` hint; under `prefer`/`off` it skips cloud, stated as "cloud skipped on request". Several
     tasks under `only`: stop with "cloud runs one task at a time". Mode `prefer` uses cloud when
     `route` allows it and otherwise continues with the ordinary mode below.

   **Cloud mode (opt-in, one task).** Mode `cloud` hands the code-writing of one task to a cloud
   session through a brief; this host keeps the lease, state, review, ship and bump. Settings live
   in `/axon:cloud`; this command only reads them and decides. Pass this host's own id as `<id>` (`<host-id>` in the call below)
   (you know which host you run in; never guess it from the environment). Two calls,
   `cloud get --host <id> --json` then `cloud_launch.py route --host <id>`:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . cloud get --host <host-id> --json
   ```

   then, with its `mode` and the flags the user typed — `--cloud`, `--inline` (a typed
   `--parallel N` counts as `--inline`), and `--tasks <N>` with N at least 1:

   ```text
   python3 <literal-axon-root>/scripts/cloud_launch.py route --host <id> --mode <mode> [--cloud] [--inline] --tasks <N>
   ```

   It prints `{action, reason}`: `cloud` → resolved mode is `cloud`; `local` → continue below and, when
   `reason` is set, say it in one line; `stop` → print `reason` and stop. Print any `warning` that
   `cloud get` returned. A `conflict` with `acknowledged` false stops before `route`: print that warning. Exception: a conflict whose `project` is `local` never stops, the repo's local choice just runs. The rules it applies:
   - mode `off` (the default): cloud is unavailable. `--cloud` stops and prints the enabling command
     (`/axon:cloud set prefer`) and says that enabling is the consent to upload repository history
     to Anthropic infrastructure and to spend account usage. Never enable it for the user.
   - mode `prefer`: cloud when the preconditions pass; otherwise `prefer` falls back to local and
     says why. An explicit `--cloud` is stricter and stops instead.
   - mode `only`: cloud or error, as above.
   - the host cannot run it → stop with `cloud mode is not available on this host: <reason>`
     (decided by what the host can do — a cloud launcher for this host, a callable `claude`, a
     claude.ai sign-in, a terminal it can open — never by host name); under `only` never fall back
     to Inline.
   - The engine accepts a locked `execute.mode=cloud` whatever the candidates are, so re-run `route`
     whenever the resolved mode is `cloud` — flag, lock, or default — and stop when it says `stop`.
     A resolved `cloud` that came from a lock or default runs `route` with `--cloud`, so mode
     `off` stops with the enabling command instead of continuing into cloud dispatch. Add `cloud`
     to the `--candidates` list above only when `route` returned `cloud`.
   - Once `route` returns `cloud`, the cloud loop (launch, wait, check, fetch, accept) runs with no question between steps.
   - `route` exits 2 only for a decided `stop` (its JSON is on stdout); a usage error exits 3.
     If `cloud get` or `route` fails, stop with its error. Never run local in its place: a
     corrupt policy file must not turn `only` into a silent local run.
   - `--autonomous`, multiple tasks, or `--ready` → Subagent/default parallel path while `route` does
     not return `cloud`; under `only`, `--ready` and `--autonomous` do not skip cloud (one task →
     cloud, several → stop). Never run multiple tasks inline.
   - single-task interactive and the host cannot dispatch subagents → select Inline and state
     clearly that the host capability forced the fallback.
   - single-task interactive and subagents are callable → **do not ask.** Default to `Inline` and
     escalate to `Subagent` only when the plan is genuinely large (many subtasks, a wide
     `fileScope`); whichever you pick, state the reason in one line. Mode is *who writes the code*,
     not where it lands — it costs the user nothing to have it decided for them, and the placement
     question below is never asked at all.

   **Mode is not placement.** `execute.mode` answers *who writes* (`inline` = this session,
   `subagent`/`parallel` = dispatched workers). *Where the code lands* is a separate answer that
   step 3 gets from the engine. The historical 1-1 mapping (`inline → default-branch`) is now only
   a **default**: an inline task whose placement resolves to `worktree` is normal and correct — you
   still write the code yourself, just inside the task's worktree.

   - **Placement `default-branch` (the ordinary case).**
     The working tree must be clean before starting; the task edits files directly in the main
     workspace with no worktree created, but **must never create a code commit on the default
     branch**. That invariant is what the engine's `evidence record` guard enforces, failing closed
     if a code-touching commit is found on the default branch (see `axon:task-state`); do not
     attempt to work around it by committing manually.
     **The run is not uncommitted, though.** Every `progress` call writes a *checkpoint commit* of
     the whole working tree onto the task's own branch (`workspace.branch`) using git plumbing
     against a temporary index, so HEAD, the checkout, the real index, and the working tree are all
     left exactly as they were: the main checkout stays on the default branch and its working tree
     stays dirty on purpose, while the task branch accumulates a chain of `TASK-NNN: checkpoint`
     commits. This is a crash safety net, not the ship path — `refs/heads/<task-branch>` moves, the
     default branch ref never does, so the guard above still sees nothing.
     `/axon:ship` is still the only step that finishes the work: `ship materialize-inline` adds the
     final commit on top of that checkpoint chain and must run before any push, merge, or MR/PR.
     Finding commits on the task's branch mid-run is therefore expected and legitimate — never
     "clean up", reset, or delete that branch.
     If a `progress` call prints an `[axon] inline checkpoint failed`/`skipped` warning on stderr,
     the safety net is off (often for the rest of the run): relay that warning to the user once,
     then keep going — it never blocks execution.
   - **Placement `worktree`.** The task gets its own worktree + branch off the default branch. This
     is the only placement for multiple IDs / `--ready` / `--parallel N` / `--autonomous`, and it
     is also where a single task lands whenever step 3's guard degrades it. An inline-mode task in
     a worktree writes and commits inside that worktree; the main checkout is untouched, so tell
     the user up front that `git diff` in the main workspace will show nothing.

   If the resolved mode is `Subagent` and capability disappears before dispatch, stop with an
   availability error; do not silently switch to Inline.
   If multi-task execution has no callable subagent capability, stop and ask the user to
   use a supported host or execute tasks separately; never run multiple tasks inline.

   **Switching an already-started task's mode.** A task that already has work in the other mode
   is switched explicitly via
   `<literal-axon-root>/scripts/axon-state.cmd --repo . mode switch TASK-NNN --to <literal-inline-or-worktree>` — never by
   re-running `/axon:execute` with a different flag. `worktree -> inline` refuses unless no other
   task holds a live default-branch lease and the main workspace is on the default branch and
   clean, then copies the task's current diff into the main workspace; `inline -> worktree`
   commits the current inline diff onto the task's branch, materializes a real worktree at the
   task's declared path, and returns the main workspace to a clean default branch. Both refuse
   with no partial state on any precondition failure. After the copy `worktree -> inline` deletes
   the task branch and detaches its worktree, which stays on disk (`worktree`; remove it by hand
   when done, and before switching back); `retiredRef` keeps the old head. If the branch is
   checked out elsewhere, the worktree holds other commits, or git refuses, nothing is deleted and
   the result's `warning` gives the recovery.

   Invocation (explicit IDs, flags, or a rule-locked mode) is the authorization for that exact
   dispatch. No mode menu is shown, so nothing here ends the turn waiting for a selection. The
   preview is informational; it performs no journal/state/Git mutation by itself, and no generic
   confirmation follows it. A multi-select task picker (step 1) still ends the turn — that is a
   *task set* question, not a mode question.
3. **Mutual-exclusion guard (after resolver/lease check, before preview/confirm).**
   Consult the engine before showing a preview:
   - **Multi run** (multiple IDs / `--ready` / `--parallel N` / `--autonomous`): call
     `"<plugin_root>/scripts/axon-state.cmd" --repo . execution-guard --mode multi --json`.
     If `allowed=false`, **stop** — show `reason` and list every `conflicting` entry
     (`taskId`, `holder`, `executionScope`). In practice multi mode does not block on leases at
     all: a worktree task branches off the default branch's *committed* SHA, never another task's
     dirty checkout, so an active default-branch lease is deliberately not a conflict here. Do not
     describe it as one. `--task` is rejected in this mode — multi is always worktree, so there is
     no placement question to ask.
   - **Single run — this is also where placement is decided**: call

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . execution-guard --mode single --task TASK-NNN --json
     ```

     When this session is anchored in one repository but executes a linked task owned
     by another, call the peer explicitly and preserve the session anchor:
     `"<plugin_root>/scripts/axon-state.cmd" --repo <peer-root> execution-guard --mode single --task TASK-NNN --coordinator-root <session-anchor-root> --json`.
     A distinct coordinator root forces a not-yet-started peer task to `worktree`;
     never change the working directory and then omit this provenance.

     **Cross-Repo Execution Context & Cwd Isolation (Critical):**
     - **Target Repository Root (`--repo <peer-root>`)**: ALL `axon-state.cmd` commands
       (`execution-guard`, `lease`, `run`, `transition`, `progress`, `checkpoint`, `evidence`)
       MUST be executed with `--repo <peer-root>`, NOT `--repo .`. Calling with `--repo .` operates on the
       anchor workspace and corrupts state tracking!
     - **Tool Execution Directory (`Cwd: <peer-worktree-path>`)**: Every tool call (`run_command`,
       file edits, test runner, git commands) MUST have its working directory (`Cwd`) explicitly set to the
       target peer task's worktree path (or peer repo root). Never run git/build commands for a peer task
       inside the coordinator/anchor repository!
     - **Root-to-Leaf Enforcement**: If `execution-guard` returns `crossRepoBlockers` (e.g. an upstream
       dependency `esp` or `backend` is not completed), **stop immediately**. Report:
       "Leaf task [TASK-NNN] in [Repo] is blocked because upstream root task(s) are not completed."
       Instruct the user or workflow to switch context and complete the root repository task first.

     **Always pass `--task`**; without it the verb answers the old yes/no question and cannot tell
     you where to run. Read `placement` from the result:
     - `allowed=false` → **stop.** Show `reason`, and when `overlap` is non-empty list those files:
       a dirty file inside the task's `fileScope` is two flows writing the same file, which a
       worktree does not fix. Ask the user to move them onto their own task branch or stash them —
       or, if they are this task's own work, attach them with `update TASK-NNN --attach <paths>` —
       **do not tell them to commit**, which is exactly what trips
       `default_branch_code_commit_detected` on the default branch. A flagged commit that another
       session made and that is not this task's work is acknowledged by the user with
       `workspace accept-base TASK-NNN --commit <full-sha> --by user` (repeat `--commit` for several).
     - `resuming=true` → the task already started; `placement` is simply where it already lives.
       Continue there and do not re-open the question. Changing where a started task runs is
       `mode switch`'s job, and it has guards this path does not. If the result also carries a
       non-empty `overlap`, **say so** before dispatching: the overlap rung deliberately does not
       stop a resume, so this warning is the only thing standing between another flow's edits and
       this task's diff — `ship materialize-inline` commits the whole working tree onto the task
       branch.
     - `placement="default-branch"` → run in the main checkout (the ordinary case).
     - `placement="worktree"` → run in the task's own worktree and **say the one-line `reason`**
       (another task holds the default branch, worktree work is in flight, or the main workspace has
       dirty files not attached to this task). This is a degrade, not a failure — never ask the user
       to choose, and never stop just because placement moved. The single exception is
       `reasonCode="unowned-dirty"` on a task that has not started — run the **Relevance triage**
       below first.
     The engine fails closed here: if it cannot read the working tree at all, `allowed=false` with
     no `placement` rather than a guess.

     **Placement rule (shared with `/axon:debug` and `executing-tasks`).** Before dispatch, print
     one placement line: `placement=<placement> — <reason> (owned <ownedTotal>, unowned
     <unownedTotal>)`. When `reason` carries the copy warning, say it: attached files are not in the
     worktree. Also print every entry of `warnings`; one naming a task parked inline means ship it
     or `mode switch` it before this task ships at L3.

     **Relevance triage** (shared with `/axon:debug`). When the result has `resuming=false`,
     `allowed=true` and `reasonCode="unowned-dirty"`, do this before acquiring the lease — the
     worktree lease persists `workspace.executionScope=worktree`, after which attaching no longer
     moves the task:
     1. Judge every `unowned` path against the task (`task.md`, `spec.md`, `plan.md`, journal, and
        `git diff -- <path>` or the untracked file's content): `related`, `unrelated`, or `unsure`.
        If `unownedTotal` exceeds the list, read all files with
        `git status --porcelain --untracked-files=all` (ignore `.planning/`).
     2. Only when **every** path is `related` and none is in `foreignOwned` or `unattachable`
        (both filled on this rung only): attach them all in one call,
        `update TASK-NNN --attach <path,path,...>`, print one line naming each with a short
        reason, and re-run the guard — `placement="default-branch"` → continue inline;
        `allowed=false` → stop and show `reason`; still `worktree` → continue there and say the
        `reason`. Do not ask: `--detach` reverses it.
     3. Otherwise attach **nothing** — a partial attach would strand files in the main checkout
        once the task moves to a worktree. Ask once via `axon:interaction-contract`, listing each
        path with its verdict, owning task (`foreignOwned`) or reason (`unattachable`): treat them
        all as this task's (attach every path, re-run the guard, run inline); run in a worktree;
        or stop to clean up. Offer inline only when no path is in `foreignOwned` or
        `unattachable`.
     A refused `update --attach` attached nothing (the call is all-or-nothing): do not retry, show
     the refusal, and go to step 3 without the inline option. Autonomous or orchestrated runs
     never ask step 3: they continue in the worktree with nothing attached and name the paths in
     the placement line.
   Use the same absolute plugin path pattern that other commands in this plugin use when invoking
   the canonical state shim.

   **This preview check is advisory, not the sole guard.** The engine's `lease acquire` for
   `--scope default-branch` fails closed on its own: a fresh acquire for a different task while
   another task's default-branch lease is still live is refused by the engine itself, independent
   of whether this command's `execution-guard` preview ran. Treat `execution-guard` here as an
   early, cheap heads-up before dispatch, not the enforcement point.

   **When `lease acquire` refuses after the guard already answered**, the window between the two
   closed on you — another session took the default branch in between. What to do next depends on
   `resuming`, and the two cases are opposites:
   - **`resuming=false`** (the task had not started): **re-run `execution-guard --mode single
     --task TASK-NNN` and use the placement it returns now**, which will be `worktree`. Do not
     retry the same `--scope default-branch`, and do not pass the engine's refusal text to the
     user as if the run were blocked — degrading to a worktree is what the design wants here.
   - **`resuming=true`** (the task is already living on the default branch): re-running the guard
     returns `default-branch` again, forever — rung 0 answers from where the task already is, not
     from who holds what. Re-running is therefore a loop, not a recovery. **Stop and tell the
     user**, naming the task that holds the default branch. The only way to move this task is
     `mode switch TASK-NNN --to worktree`, which carries the diff across properly; offer that,
     and let the user choose it. Never present this as a plain failure, and never keep retrying.

   **Always preview before dispatch** — for a single task show its scope/lease/run and state the
   resolved placement: **"inline trên default branch (cây phải sạch)"** when
   `placement="default-branch"`, or **"inline trong worktree riêng"** plus the guard's `reason`
   when it degraded; for multiple tasks show the task/scope/dependency/conflict/worker table and
   state **"mỗi task worktree+branch riêng off default"**; with `--autonomous` the preview also
   states stop point (`--until`), budget, timeout, and max-attempts.
   For multi-task previews, call `axon-state.cmd --repo . dispatch-preview TASK-1 TASK-2 --json`
   to surface dependencies, leases, branch/worktree placement, and file-scope overlap. Overlapping
   file scopes must not run in the same wave unless the tasks are explicitly rescheduled into a
   reviewed sequential flow.
   Authorization has already happened once: direct invocation with explicit IDs/flags, a
   rule-locked mode, or the exact returned multi-select set authorizes that dispatch.
   `--autonomous` is delegated authorization. The preview is for transparency only;
   do **not** prompt a generic confirm menu afterward, and do not reopen mode or placement as
   questions — step 2 decides mode without asking and step 3 reads placement from the engine.

   Once authorized (confirmed or delegated), record one journal entry **per resolved task** — loop
   over every target id (including each task from `--ready` or several explicit ids) and run
   `journal add --command execute --phase proposed --task TASK-NNN --scope "<dispatch summary>"` for
   each, so a multi-task dispatch leaves an entry per task. For a single task:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . journal add --command execute --phase proposed --task TASK-NNN --scope "<scope>"
   ```

   If the user cancels from the multi-select
   task picker, record `--phase cancelled` for each resolved target and stop; omit `--op` so a
   later re-execute records its own entry. The engine journals `started` per task at its
   `executing` transition.

   **Policy firing point — `execute.before:dispatch`.** Once authorized, before handing tasks to
   `executing-tasks`, fire `policy check --when execute.before:dispatch --changed "<task fileScope>"`
   per resolved task:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when execute.before:dispatch --changed "<task-file-scope>"
   ```

   A `block` **stops** that task's dispatch (surface the message); `warn`
   proceeds; no rule / `ok` → continue. After the run reaches its stop point, fire
   `policy check --when execute.after:complete` (advisory):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when execute.after:complete
   ```

4. The task's `scope` must already be approved (it passed its scope gate via `axon:discuss`,
   `/axon:do`, or `/axon:debug`); `executing-tasks` refuses if it is missing rather
   than self-approving. Hand the resolved tasks to that skill with the input contract it expects:
   already-resolved execution mode (`inline`, `parallel N`, or `cloud`), the **already-resolved placement**
   from step 3 (`default-branch` or `worktree`) — the skill never re-derives it and never asks —
   `--approval`, `--budget`, bounds
   (`--until`/`--max-attempts`/`--timeout`), `runMode=bounded` when `--autonomous` is set (else
   `unbounded`), `beforeExecuteAuthorization=delegated` when `--autonomous` is set, **else
   `confirmed`** — by this point step 2's mode resolution (explicit flag, host-forced fallback, or
   the default) plus step 3's placement and informational preview have already been the
   run's single authorization; no new decision remains for `beforeExecute` to reopen, so never omit
   the field and never let `executing-tasks` re-prompt a `checkpoints`/`manual` task for the same
   go-ahead the user just gave (interaction-contract HARD-GATE 3), `leaseOwner=skill` (this command
   holds no lease, so the skill acquires and releases it), and `approvalActor=execute`. The skill
   owns the lease, run, worktree isolation, subagent dispatch, progress, verification,
   `executing → review`, and cleanup. Do not reproduce that logic here.

With `--autonomous` the run is bounded, so the step-3 authorization is **delegated** (the flag, no
prompt): this command passes `beforeExecuteAuthorization=delegated`, so `executing-tasks`
machine-approves `beforeExecute` and a `checkpoints`/`manual` task is **not** re-prompted. Without
`--autonomous`, the invocation itself already served as that one authorization,
so this command passes `beforeExecuteAuthorization=confirmed` and `executing-tasks` does not
re-prompt there either — matching `/axon:orchestrate`'s existing pattern (see that command's step 3).
An explicit-ID or explicit-mode invocation may show no live interaction this turn; `confirmed`
means the caller holds exact routine-action authorization, not that a prompt was necessarily shown.
The run stops at `--until review` by default, applies project-policy
attempt and timeout limits unless overridden, persists progress after every subtask and attempt,
and stops on blocker, timeout, repeated verification failure, scope expansion, or approval. Never
invoke the ship command automatically.

`--budget economy|balanced|quality` (default `balanced`) controls both helpers' ceremony:
economy combines mechanical-item checks; balanced keeps both stages; quality adds scrutiny and
callable reviewer capability. Inline checks are sequential; caller owns independent final review
at every budget. Helpers preserve mode and return at review; record inherited-model limits.

Persist the `execute_complete` checkpoint before presenting next actions:
<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind execute_complete --artifacts .planning/tasks/TASK-NNN/summary.md
```

End with the interaction-contract next-action menu. Primary next lifecycle action:
`/axon:review TASK-NNN`.
