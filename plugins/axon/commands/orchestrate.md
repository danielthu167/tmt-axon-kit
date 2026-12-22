---
description: "Run a full task end-to-end through the workflow to a stop point, without re-prompting at each gate"
argument-hint: "\"<work-description>\" | TASK-NNN [--autonomous] [--cloud] [--until spec|plan|execute|review|ship] [--max-attempts N] [--timeout 90m] [--budget economy|balanced|quality]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before orchestrating (create or resume), follow `using-axon`
§ Host project-guide discovery (exist-only Read of the TASK-210 inventory; skip missing; silent if
none).

Invoke `axon:task-state`, follow `axon:interaction-contract`, resolve the shim once to a literal
absolute path, and use the state CLI shape
`<literal-axon-root>/scripts/axon-state.cmd --repo . <literal-verb-and-args>`.
Never execute a shell variable or placeholder.

Run canonical preflight first:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --host <host-id> TASK-NNN --context <session> --include evidence,planReview,documentation
```

Payload blocks replace later reads: `evidence` (`evidence.review` / `evidence.verify`, each
`{status, fresh, reason, headSha, baseSha, bindingHash}`) for the review-reuse rule in phase 4, and
`planReview.requirement` (`required|skip`, LOCK rule already applied) for the plan-review dose in
phase 2. Read `documentation.requiredDocs` before spec/plan approval; pass the block to authoring
and retain its paths in plan and verification. `unknownScope` exposes all active pairs; report
rule errors explicitly. On the description route the blocks are `null`; refresh `documentation`
after `create` and use the other fallbacks. This preview is advisory; ship remains authoritative.

If state is uninitialized, show the exact `.planning` path and ask
whether to initialize; initializing `.planning` is its **own** explicit user consent (the init
prompt) and only sets up the workspace — it creates no task. Rerun preflight after setup. For
`TASK-NNN`, show task status/step and any lease/run before resuming. For a description, show the
currently selected/running task and explain that orchestration creates a separate full task and
sets global focus (`activeTaskId`) without pausing, leasing, or executing the existing task. Carry
this session's focus context through preflight and the `create` that follows, so a long
orchestration run does not park another session on a task it never chose (`axon:task-state`
§ Session focus context, `skills/task-state/references/session-focus.md`).

No-duplicate-confirm: the single upfront authorization below stands in for every per-gate confirm
downstream; do not re-ask the same go-ahead again in this command or in any skill/subagent it
dispatches.

## Single authorization (before any task is created or mutated)

**First run the read-only guards — refuse and stop without asking if any fails**, so the user is
never asked to authorize a run that cannot proceed: for `TASK-NNN`, require `preset=full` (else point
to `/axon:do` / `/axon:execute`) and refuse a foreign live lease/run; for a description,
confirm it is non-empty. These checks read state only — they create and mutate nothing.

**Cloud gate (once, before any task exists).** Read `cloud` from preflight. Unless `cloud.mode` is `off` and `--cloud` was not typed (the result is then known: `local`), run `python3 <literal-axon-root>/scripts/cloud_launch.py route --host <host-id> --mode <mode> [--cloud] [--inline] --tasks 1`. `stop` → print its `reason` and end the run: no `create`, no `journal add`, no lease, nothing mutated. `local` or `cloud` → continue. The execute-phase gate stays the authority; `--command` stages are not run up front.

Then, after preflight (so task/policy data is known) and **before creating or mutating any task**,
gather the whole-run preflight intake in **one upfront pass** and take exactly one authorization.
**`/orchestrate` runs hands-off by default: typing the command *is* the authorization — do not prompt for a scope confirm.**
Show a one-shot preview **for transparency only**, then proceed — no confirm menu. The intake
gathers, in this single pass:

- **Workflow decisions (always batched up front — fully in the plugin's control):**
  - **Default branch** — resolve

    <!-- axon-call -->
    ```text
    <literal-axon-root>/scripts/axon-state.cmd --repo . default-branch get
    ```

    If empty, build a
    candidate, **show it and ask the user to confirm once** (even in hands-off / delegated /
    autonomous mode), then run `default-branch set`. The task branch will be created from it. Never
    save or proceed silently if the default branch is not yet configured.
  - **Placement + dirty-tree state** — `execution-guard --mode single --task TASK-NNN --json`
    answers both questions at once, and the engine applies the whole ladder so this command never
    hand-rolls it. **`--task` needs a task that exists, so when it runs depends on the entry
    form:**
    - **`TASK-NNN` (resume):** run it here, in this preflight pass —

      <!-- axon-call -->
      ```text
      <literal-axon-root>/scripts/axon-state.cmd --repo . execution-guard --mode single --task TASK-NNN --json
      ```

    - **Description (new task):** no task exists yet, so this call **cannot** run in this pass —
      it would fail with `unknown task`. Run it immediately **after** `create` returns the id,
      before the lease is acquired, and fold the result into the run then. Do not drop the call,
      and do not fall back to bare `execution-guard` without `--task`: that answers the old
      yes/no question and carries no `placement`.

    If orchestration stays anchored in repository A while driving a linked task
    owned by repository B, retain A as explicit provenance:
    `<literal-axon-root>/scripts/axon-state.cmd --repo <peer-root> execution-guard --mode single --task <literal-task-id> --coordinator-root <session-anchor-root> --json`.
    Do this for every peer handoff; changing directories does not transfer ownership.

    **Cross-Repo Orchestration & Execution Context Isolation:**
    - **Target Repo State (`--repo <peer-root>`)**: ALL downstream lifecycle commands for peer task B
      (`lease`, `run`, `transition`, `progress`, `checkpoint`, `evidence`) MUST carry `--repo <peer-root>`.
    - **Execution Tool Working Directory (`Cwd: <peer-worktree-path>`)**: Subagents/workers MUST run shell
      commands and git operations with `Cwd` set to the peer task worktree, NEVER the anchor repo root.
    - **Root-to-Leaf Enforcement**: If B is a downstream task (e.g. frontend) with upstream dependencies (e.g. backend/esp)
      that are not completed, orchestration MUST stop and inform the user that root/upstream tasks must be executed and completed first.

    Read the result the same way in both forms: `allowed:false` → stop and show `overlap`;
    otherwise carry `placement` (`default-branch` or `worktree`) into the run, hand it to
    `axon:executing-tasks` as the resolved placement, and use it as the `--scope` below. Print
    every entry of `warnings`. One that names a task parked inline (its work probably uncommitted
    on the default branch) matters most when this run is one of several in a row: confirm it
    with `foreignOwned` / `git status`, then ship that task, or `mode switch` it to a worktree
    when it was stopped on purpose, before this task ships at L3 — otherwise that ship cannot
    sync a dirty main checkout and records `ship-l3-debt`. Starting this task is still fine. When the
    result has `resuming=false`, `allowed=true` and `reasonCode="unowned-dirty"`, run steps 1-2 of
    the **Relevance triage** from `commands/execute.md` § Placement rule before the lease and use
    the placement the re-run returns; orchestration never asks step 3 — when not every path is
    related and attachable it attaches nothing, keeps the `worktree` placement and names the
    paths in the placement line. When
    `resuming:true` the task already has a place and this is simply where it continues — and if
    `overlap` is non-empty there, **say so**: the guard deliberately does not stop a resume, so
    this warning is the only thing standing between another flow's edits and this task's diff.
    Do not hand-roll the ladder from `worktree status` — that reads a raw dirty flag and cannot
    see leases, so it both stops runs that should degrade to a worktree and misses the ones that
    must stop.
  - **Test strategy** — read the task `testStrategy` (ask once if `ask`, then persist).
  - **Scope** — the run boundary (recorded `scope` gate `by=user`).
- **Predictable tool/system permissions — name them up front if you already know the run needs them**
  (worktree creation, dependency install, test runner, git remote access).
- **Emergent permissions / scope expansion — NOT promised here.** A dependency error discovered mid-
  execute, or a remote provider asking for a new scope, is still asked at the moment it arises; the
  preflight does not pretend to cover everything.

Preview line: cloud `<mode>` (`<source label>`) + phase split of `skills/cloud-dispatch/references/mode-line.md`, omitted when `mode` is `off`, a non-null `warning` printed always · scope · target task · current step if resuming · default branch · stop point
`--until` (and the step it parks at) · budget · timeout · max-attempts; for a `blocked/paused/failed`
resume, also the blocker and that proceeding treats it as resolved. When `--until ship` is requested,
the preview must also state whether `execution.autoReadiness` is on — that decides whether the run
finishes unattended or stops once at the readiness question.

- **Default (delegated, no prompt):** the invocation authorizes the whole bounded run; record the
  scope gate `by=user` and continue. This is what makes a plain `/orchestrate` run end-to-end without
  stopping to ask.
- **`--autonomous`:** accepted synonym of the default — same delegated, no-prompt behavior; still
  exactly one authorization (see interaction-contract § Autonomous, `skills/interaction-contract/references/autonomous.md`).

Safety is preserved without a prompt: the read-only guards above refuse up front, and the
spec/plan authoring **blocks rather than guesses** on genuine ambiguity or scope expansion — so the
run stops and reports instead of asking mid-flow. Use `--until spec|plan` if you want it to stop
early for review.

**Record the authorized run in the journal — on every path, including resume.** Because resume at
`plan`/`ready`/`executing` records no new scope gate, this entry is the only record of the authorized
bounds. The entry always carries `--task TASK-NNN`, so the timing differs by path:

- **Resume (`TASK-NNN`):** the task already exists — record it **before** re-entering the flow:
  `journal add --command orchestrate --phase proposed --task TASK-NNN --scope "<scope>"
  --preview "until=<until> budget=<budget> timeout=<timeout> attempts=<n>"`.

  <!-- axon-call -->
  ```text
  <literal-axon-root>/scripts/axon-state.cmd --repo . journal add --command orchestrate --phase proposed --task TASK-NNN --scope "<scope>" --preview "<preview>"
  ```

- **New task (description):** no task exists during the authorization. Since the default is
  delegated (no prompt), proceed: `create` the task (the authorized action), then immediately record
  the `proposed` entry **with** the new `--task TASK-NNN`. (Only if a read-only guard fails do you
  stop before creating — record a project-level `journal add --command orchestrate --phase cancelled`
  with no `--task`.)

Omit `--op` — a later orchestrate run on the same task records its own entry.

Nothing after this point prompts again: the spec/plan gates auto-pass `by=orchestrate`, and the
execute phase's `beforeExecute` is machine-approved (`runMode=bounded`). The engine writes the
`approved` and `started` journal milestones as gates/transitions are recorded; `completed` is written
only when a task reaches `done`, which happens on the `--until ship` path and nowhere else — every
lower stop point leaves the task short of `done`.

The single exception to "nothing prompts again" is the `userReadiness` question, and only when
`--until` reaches `review` or `ship` in a project where `execution.autoReadiness` is off.

`/orchestrate` is a **coordinator** (distinct from `autonomous`, an execution mode): it drives one
`full` task through scope → spec → plan → execute → verify → review → ship and stops at the point
`--until` names. It does not reproduce execute logic or shell out to other slash commands — it
sequences the existing skills and CLI verbs directly.

## `--until` names the work that is finished, not the step parked at

Each value means **that work is done**. The task then sits at the *next* step, ready for whatever
follows.

| `--until` | finished when | task parks at `step` | old name |
| --- | --- | --- | --- |
| `spec` | `spec.md` written, `spec` gate recorded | `plan` | `plan` |
| `plan` | `plan.md` written, `plan` gate recorded | `ready` | `ready` |
| `execute` | code written, verify evidence PASS | `review` | `review` |
| `review` | review evidence PASS **and** `userReadiness` approved | `ship` | — |
| `ship` | task `status=completed` | `done` | — |

Default **`review`** — record subagent whole-branch review from execute, or run inline's independent
review here, then close readiness before stopping.

**Old names still work.** `plan`, `ready`, and `review` are accepted as aliases mapping to `spec`,
`plan`, and `execute`. Two of them (`plan`, `review`) exist in both spellings one step apart, so a
run that resolves an alias MUST print one line naming the reading it took, e.g.
`--until review → execute (legacy spelling); use --until execute to silence this`. Never resolve an
ambiguous alias silently.

Map `--timeout 90m` → `run … --timeout-minutes 90`. The engine's `run --until` takes **step** names,
never these values, so translate through the "parks at" column before calling it — `--until execute`
becomes `run --until review`, `--until review` becomes `run --until ship`, `--until ship` becomes
`run --until done`. Passing a value from the first column through unchanged is a bug: `execute` is
not a step and the CLI rejects it, while `plan` and `review` *are* steps and would be accepted with
the wrong meaning.

The translated value is what `axon:executing-tasks` receives as its `until`, and for
`--until review|ship` that is a step **past** where the skill itself stops. That is intended: one run
spans the execute, review, and ship phases so `--max-attempts` and the deadline keep counting across
the fix rounds this command drives. The skill still advances no further than `review`; it must not
read the higher bound as permission to continue, and this command must not start a second run for
the later phases.

The project-wide fallback when `--until` is omitted is `policy.execution.autonomousUntil` (a step
name, default `review`); `--until` on the invocation always wins.

## Resolve target (after the single authorization)

- `"<work-description>"` → **only after** the authorization above, `create --title "<description>"
  --preset full` → `TASK-NNN` at `step=draft`. A work description long enough to lose meaning when
  slugified makes `create` fail rather than name the branch after half a sentence; add
  `--slug "<2-4 English words>"` naming the outcome (kebab-case, max 32 chars) and re-run. (No task
  exists during the authorization, so a decline leaves nothing behind.)
- `TASK-NNN` (resume is the default; `--resume` is an explicit alias):
  - Require `preset=full`; otherwise refuse and point to `/axon:do` / `/axon:execute`.
  - If `status ∈ {paused,blocked,failed}`: the single authorization already covered "proceed,
    blocker resolved" — so `resume TASK-NNN`. **With `--autonomous`** (no prompts), additionally
    self-verify from evidence that the blocker is gone; if you cannot confirm it, **leave the task
    `blocked` and stop** — never `resume --force` on a guess.
  - Reconcile state vs artifacts. Stop a stale active `run` left by a dead session. For an artifact
    present but its approval missing, **do not blindly re-record the approval** — re-read
    `spec.md`/`plan.md` and confirm it (a) matches the approved scope, (b) does not widen it, (c)
    has the required structure, (d) leaves no unresolved assumption; only then record the gate, else
    `block` and stop. On a `step`/artifact mismatch, repair explicitly or `block`. Re-enter the flow
    at the task's current `step`; skip steps whose artifact exists **and is verified-approved**.

## Concurrency guard + lease ownership (`leaseOwner=caller`)

This command **owns the lease** for the whole orchestration. Acquire it once at start: `lease
TASK-NNN acquire --holder <session> --context <session> --scope <resolved-placement>`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . lease TASK-NNN acquire --holder <session> --context <session> --scope <placement>
```

And heartbeat it
between steps with the same flags — no `--host` on either call:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . lease TASK-NNN heartbeat --holder <session> --context <session> --scope <placement>
```

Once a lease is session-bound, the
identity guard checks `--host` for an exact match on every later call, and letting both acquire and
heartbeat default to `platform.node()` is the only way they are guaranteed to agree; a hand-typed
`--host` risks a spelling mismatch that locks this session out of its own lease mid-run.
**Refuse** if a foreign lease is active.

**`--scope` is not optional here either.** The value is the `placement` the guard returned (in the
preflight pass for `TASK-NNN`, or right after `create` for a description). Left off, the engine
picks a scope by fallback and writes it onto `task.workspace.executionScope` — which for a task
whose work lives in `.worktrees/` silently relocates it.

If `acquire` is refused because another task took the default branch in between, split on
`resuming`, exactly as `commands/execute.md` does: `resuming=false` → re-run the guard and use the
placement it returns now (it will be `worktree`); `resuming=true` → re-running returns
`default-branch` forever, so **stop and report**, and offer `mode switch TASK-NNN --to worktree` as
the only real way to move it. Do not retry the same scope in either case. Run every step inside a cleanup wrapper: **on any exit — success, `--until`
stop, ambiguity, scope expansion, block, or error — release the lease (`lease TASK-NNN release
--holder <session>`)

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . lease TASK-NNN release --holder <session>
```

and stop any run this command started (`run TASK-NNN stop --reason <why>`).**
The execute phase is handed `leaseOwner=caller`, so `executing-tasks` does **not** release the lease
— this command always does, on every path.

## Scope gate (delegated user authority)

- If the current step is `draft` (the authorization above already happened — here you only **record**
  it, no new prompt):
  - Default: `approval TASK-NNN --gate scope --decision approved --by user --note "<restated scope>"`.

    ```text
    <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate scope --decision approved --by user --note "<scope>"
    ```

  - `--autonomous`: `approval TASK-NNN --gate scope --decision approved --by user --note "Delegated through /orchestrate --autonomous"`.
    Scope is `by=user` (delegated authority), never `by=orchestrate`.
  - Then `transition TASK-NNN --to discuss`.

    ```text
    <literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to discuss
    ```

- If resuming at `discuss|plan|ready|executing|review`, require and preserve the existing approved
  scope; do **not** overwrite it and do not transition an already-reached step. A missing scope
  approval is an artifact/state reconciliation problem: verify it against the task scope as
  described above, record only when justified, otherwise block.

## Drive the workflow (real gates + transitions)

Enter only the phase matching the current step; completed phases are skipped:

1. **At `discuss`: spec.** Invoke `axon:orchestrated-authoring` to write `spec.md` (it must NOT call
   `brainstorming`/`writing-plans`). If it blocks (ambiguity or scope expansion) → `block` + stop. Under mode `only` (from `cloud get --host <id> --json`) the `spec-check` cloud stage writes `spec.md` instead (`skills/cloud-dispatch/references/authoring-stages.md`); `QUESTIONS` above 0 → `block` + stop.
   Else record both gates the engine requires for `discuss→plan`:
   `approval … --gate design --by orchestrate --note "Machine-approved within user-approved scope"`
   and `approval … --gate spec --by orchestrate --note "…"`. Then `transition TASK-NNN --to plan`.

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate design --decision approved --by orchestrate --note "Machine-approved within user-approved scope"
   ```

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate spec --decision approved --by orchestrate --note "<scope>"
   ```

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to plan
   ```

   **Stop here if `--until spec`** (run cleanup).
2. **At `plan`: plan.** Invoke `axon:orchestrated-authoring` to write `plan.md`. Block-and-stop on
   ambiguity/scope expansion. Under mode `only` the `plan-author` cloud stage writes it, and every revision below is a fresh `plan-author` stage; `cloud brief` refuses a fourth round, which is the `block` the cap below asks for.

   Before any plan-review dispatch, fire the `plan.before:approve` check so a rule-required section
   is caught before a review round is spent (a later fix would void the sha-bound review):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when plan.before:approve --changed "<plan-path>,<task-file-scope>"
   ```

   On `block`, revise `plan.md` through `axon:orchestrated-authoring` and re-run the check (this is
   not a plan-review round); still blocked after one revision → `block` and stop. The engine
   re-fires this event at `approval --gate plan`, fail-closed.

   Then honor the `plan.review` gate exactly like `/axon:plan` does —
   the preflight payload's `planReview.requirement` decides liều lượng (`lock` wins; no rule →
   preset `full` is `required`, `fast-track`/`debug` is `skip`). Only when that block is `null`
   (description route) fall back to:

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy enforce --scope plan.review --candidates required,skip --json
   ```

   When
   `required`, dispatch `plan-reviewer` against `spec.md`/`plan.md` (under mode `only`, as `commands/plan.md` does: `cloud brief --purpose plan-review`, `accept --purpose plan-review`, `--note "cloud-claimed;session=<id>" --reviewed-sha <planSha>`) and record
   `plan-review TASK-NNN record --status PASS|CHANGES --by plan-reviewer --findings <n>`
   (`SKIPPED` only on an explicit user decision; `approved` belongs only to `approval --decision`). A
   `CHANGES` verdict is not a stop: record it, then revise `plan.md` through
   `axon:orchestrated-authoring` so every Critical finding is addressed, re-run the
   `plan.before:approve` check above, re-dispatch `plan-reviewer`, and record the new verdict — no prompt; the invocation already authorized
   fixing the plan. The cap is `/axon:plan`'s: count `plan_review_recorded` events with `status` =
   `CHANGES` in `.planning/tasks/TASK-NNN/events.jsonl`; on the third `CHANGES` round, `block` with
   every round's surviving Critical findings and stop instead of revising again. Block earlier only
   when a fix would widen the approved scope or needs a decision the spec leaves open. Plan rounds
   do not consume `run attempt`s (no run exists yet; `--max-attempts` belongs to execute/review).
   Orchestrate never records `SKIPPED`; that value is reserved for an explicit user decision.
   Only then `approval … --gate plan --by orchestrate --note "…"` and
   `transition TASK-NNN --to ready`.

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . plan-review TASK-NNN record --status PASS --by plan-reviewer --findings 0
   ```

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate plan --decision approved --by orchestrate --note "<scope>"
   ```

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to ready
   ```

   **Stop here if `--until plan`** (run cleanup).
3. **At `ready|executing`: execute → review.** Hand the task to the
   `axon:executing-tasks` skill with this input
   contract: `runMode=bounded` (always — `--autonomous` does **not** change this),
   `beforeExecuteAuthorization=delegated` with `--autonomous` else `confirmed` (the single
   authorization above covers `beforeExecute`), `leaseOwner=caller`,
   `leaseHolder=<session>`, `approvalActor=orchestrate`, and bounds (`until=` the **translated** step
   from the table above — `review` for `--until execute`, `ship` for `--until review`, `done` for
   `--until ship` — plus `--max-attempts`,
   `--timeout`→`--timeout-minutes`, `--budget`). `scope` is already approved (recorded above), which
   the skill requires. That skill **owns the `beforeExecute` gate** (do not record it here, or you would
   overwrite its audit) and owns `run start/attempt/stop`, dispatch, verification, progress, and the
   `executing → review` transition. Because `leaseOwner=caller`, it does not release the lease.

   **Cloud.** The execute step follows `commands/execute.md` § Cloud mode exactly: `--cloud`
   is a passthrough, and under mode `only` the step is cloud-only, so a failure
   stops the run with its reason and never continues locally; mode `prefer` falls back to local
   with a stated reason. The cloud loop runs with no question between steps. Read it with `cloud get --host <id> --json` (this host's own id).
   Gates and messages live only there.
   That skill never advances past `review`; the two phases below are this command's own.
   **Stop here if `--until execute`** (run cleanup).
4. **At `review`: settle the verdict.** Whether one already exists depends on how the task executed,
   so check before deciding — the two dispatch paths are not equivalent:
   - **Fresh review evidence already recorded** → when this run entered at `review` (resume
     route, no code changed since preflight) and the payload has `evidence.review.fresh=true` with
     `status=PASS` for the current head, **do not dispatch a second reviewer**: reuse that verdict,
     skip the `evidence … record --kind review` below, and go straight to readiness. The engine
     still blocks `review → ship` if that evidence is stale, so reuse never loosens the gate.
     `fresh=false` (head, base, or `binding stale`) → settle the verdict as below.
   - **Subagent / parallel** (`axon:subagent-driven-development`) runs the final whole-branch review
     at every budget, so the task arrives here **with** a verdict. **Do not dispatch a second
     review** — reuse it. Re-reviewing an unchanged head is the waste this task exists to remove.
   - **Inline** (`axon:executing-plans`) runs **no** whole-branch review — it executes the plan and
     reports. A task that executed inline arrives here with **nothing to reuse**, so dispatch the
     review now via `axon:requesting-code-review`. Under mode `only` the review is the cloud review of `commands/review.md` § Cloud mode (`only`), and its clean path records verify from a cloud session. Skipping it because the other path covers it would
     record a PASS for a review that never ran.

   Then, with a verdict in hand. **The gate is Critical findings only** — a verdict carrying Major or
   lower findings still counts as clean here, so classify by severity and never treat "has findings"
   as "blocked":
   - **No Critical findings** → `evidence TASK-NNN record --kind review --status PASS` (status
     uppercase), then close readiness (next bullet), then `transition TASK-NNN --to ship`:

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN record --kind review --status PASS
     ```

     Surviving
     Major/Minor findings are reported in the run's summary, not silently dropped and not looped on —
     looping on them is how an unattended run never terminates.
   - **Verdict has Critical findings** → do **not** ask. `transition TASK-NNN --to executing`, hand
     the findings back through `axon:subagent-driven-development`'s fix path, re-verify, return to
     `review`, and re-read the verdict. Call `run TASK-NNN attempt` before each fix round so the CLI
     enforces `--max-attempts` and the deadline. When either is exhausted, `block` with the surviving
     findings and stop — still without asking.
     `transition --to executing` fails closed without an active lease; this command already holds one
     for the whole orchestration (`leaseOwner=caller`), so keep heartbeating rather than releasing and
     re-acquiring between rounds.
     Each fix round commits, which moves `headSha` and so **staleens both the verify and the review
     evidence**. That is the intended behaviour, not an error to work around: record fresh evidence
     from the new head each round and never carry a previous round's PASS forward.
   - **`userReadiness`.** With rule scope `execution.autoReadiness` **on**, record
     `approval TASK-NNN --gate userReadiness --decision approved --by orchestrate`; the standing
     authorization came from the one-time rule confirmation. With it **off**, stop and ask this one
     question — it is the only prompt `--until review|ship` may raise. The engine stamps
     `headSha`/`baseSha`/`executionScope` onto the approval, so it self-expires if the code moves.
     A **rejection** is not a block: follow `/axon:review`'s rejection route (record the
     `source=user-readiness` finding, `review → executing`, fix, verify, re-review) and re-present
     readiness. Only exhausted `--max-attempts` or the deadline turns that into a stop.

   With readiness closed, the clean path's `transition TASK-NNN --to ship`:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to ship
   ```

   **Stop here if `--until review`** (run cleanup).
5. **At `ship`: finish.** Only when `--until ship`. Resolve the ship choice through
   `policy propose --when ship.step.before:create-mr` so the version bump is decided by the engine's
   proposer rather than guessed, then hand `resolvedShipChoice` to
   `axon:finishing-a-development-branch` with `authorizationSource=autonomous-permitted`. Do not add a
   second confirm — but the fail-closed conditions still hold: any of `canMerge:false`, base movement,
   a conflict, stale evidence, or a destructive outcome reverts to the normal confirmed path or stops.
   The run ends with the task at `status=completed`, `step=done`.

**Execution mode is always `bounded`.** `--autonomous` only decides whether the **initial scope
question** is asked; it never changes that the execute phase runs under a CLI `run` so
`--until`/`--max-attempts`/`--timeout` are enforced. `--budget economy|balanced|quality` is forwarded
to `run --budget` (persisted for audit) **and** handed to `axon:executing-tasks` as the ceremony
budget: `axon:subagent-driven-development` reads it to right-size per-task review **ceremony** —
`economy` collapses a mechanical task's two review stages into one combined pass and limits fix
loops to Critical, `balanced` keeps the full two-stage loop, `quality` raises reviewer model tier.
The final whole-branch review always runs regardless of budget. Inline uses executing-plans
ceremony; orchestration owns independent final review. Helpers preserve resolved mode and return
at review without finishing/ship. Model overrides require callable capability; record limitations.

## Stop / block

Ambiguity, blocker, scope expansion, timeout, exhausted attempts, or repeated verification failure
→ `block`/`fail` with a reason, run cleanup, and stop instead of guessing.
Persist the `orchestrate_milestone` checkpoint before yielding to the user:
<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind orchestrate_milestone --artifacts .planning/tasks/TASK-NNN/summary.md
```
End with the interaction-
contract next-action menu, reporting the step reached and the resume command
(`/axon:orchestrate TASK-NNN`).

## Examples

```text
/axon:orchestrate "Build invoice export" --until review --max-attempts 3 --timeout 90m --budget balanced
/axon:orchestrate "Bump the changelog date" --until ship
/axon:orchestrate TASK-001 --until execute
/axon:orchestrate TASK-001
```
