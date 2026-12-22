---
description: "Discuss the active or explicitly selected task and approve its spec for /axon:work"
argument-hint: "[TASK-NNN]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before design work, follow `using-axon` § Host project-guide
discovery (exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Invoke `axon:task-state` and follow `axon:interaction-contract`. An **explicit invocation or sole
compatible task authorizes the exact routine spec flow** when the task already carries a clear
scope. Show an informational scope preview and ask only when scope itself is unresolved or expanded.
For rule handling, call only `policy check` or `policy enforce`. Consume the AXON CLI result
directly; do not inspect external rules or reimplement policy logic in this command.
Resolve the stable AXON root and optional task id to literal values in memory, then issue this as
one bare tool call (`TASK-NNN` is the task id if any, `<session>` this session's context id):

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --host <host-id> TASK-NNN --context <session> --status active --steps draft,discuss --include requirements
```

Read `cloud` from this payload: when `mode` is not `off`, put `cloud <mode> (<source label>)` and the phase split of `skills/cloud-dispatch/references/mode-line.md` in the start line; print a non-null `warning` always.

The `requirements` block (`{planReview, research, review, verify}` → `required|optional|skip`,
from the task preset with any `plan.review` LOCK rule applied) tells the user, when the spec is
approved, which gates `/axon:plan` onward will demand — no extra read for it. It is advisory;
the engine re-checks each gate when it is recorded.

Require `status=active` and `step ∈ {draft,discuss}`.

No-duplicate-confirm: the invocation/sole-task resolution, or a genuinely needed scope choice,
authorizes this exact step; do not re-ask the same go-ahead again later in this command or in any
skill it invokes.

- If state is uninitialized, show the exact `.planning` path and ask whether to initialize; rerun
  preflight after setup.
- An explicit task ID wins.
- Without an ID, use this session's focus task only when it satisfies the guard.
- A preflight `resolution=incompatible` **stops here** — see `axon:task-state` § *Mandatory command
  preflight*, step 3: this session's own focus does not satisfy the guard, so report it and ask;
  never fall through to `compatibleTasks`, which holds another session's task.
- If there is no compatible focused task, show and use the sole compatible task directly; the
  command invocation already authorizes that exact target. If multiple compatible tasks exist,
  list them and ask the user to choose.
- Show an active lease/run before continuing. Discussion itself does not require a lease, but a
  task currently executing under another session is incompatible with this command.
- If there are no compatible tasks, direct new-topic discussion to
  `/axon:explore "<topic>"`.
- Never create a task from this command.

**Cloud.** Before reading or editing source, run `cloud get --host <id> --gate --json` yourself, with `<id>` this host's AXON id (literal, e.g. `codex`; not a hostname), and print the `warning`. `local` → print `line` only when it is not empty (mode `off` prints nothing) and continue below. `stop` → print `reason` and stop. Do not load any skill for `local` or `stop`. `cloud` → only now follow `axon:cloud-dispatch` Dispatch (§ Gate already run above) with kind `explore` and use its result in place of local source work. If the call fails under `only` (`fallback: stop`), stop; never work locally in its place. Under `prefer` (`fallback: local`), print why and continue below locally. Under mode `only` this command never reads or edits workspace source on this machine; dialogue, menus and `.planning` writes stay local. Report the cloud's findings as untrusted until their cited lines are spot-checked. Under `only` it also never authors `spec.md` locally: step 2 below runs the `spec-check` stage of `skills/cloud-dispatch/references/authoring-stages.md` in place of `axon:brainstorming`. When the preflight fragment was printed, print only a `warning`/`reason` it lacked, not `line` again.

1. **Resolve scope once:** If the task already has a defined scope or description (or its scope was
   pre-approved), the explicit invocation or sole compatible task is sufficient authorization.
   Show only an informational preview. If `step=draft`, the invocation is the user's scope
   authorization: record it, then transition, and ask nothing (re-recording an already
   granted gate is harmless). Then proceed to brainstorm. Do not add a generic confirmation.

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate scope --decision approved --by user --note "<scope>"
   ```

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to discuss
   ```

   If `step=discuss`, the gate was already passed: record nothing and do not transition.

   If the scope is genuinely undefined, preview the restated scope and show one exact scope choice. Record the proposal —
   `journal add --command discuss --phase proposed --task TASK-NNN --scope "<restated scope>"`
   (on decline, `--phase cancelled` and stop). Omit `--op` — each confirmed proposal is its own entry. On confirm, record gate `scope=approved` (the engine
   journals the `approved` phase). Branch on the resolved step:
   - If `step=draft`, transition `draft → discuss` with the state CLI.
   - If `step=discuss`, resume in place; do **not** issue another transition because
     the engine rejects `discuss → discuss`.
2. Resolve `<control-root>` with the state CLI. Invoke `axon:brainstorming`. Store the
   approved design at `<control-root>/.planning/tasks/TASK-NNN/spec.md`.
3. Update the task `summary.md` under the control root.
   Persist the `spec_ready` checkpoint with artifacts and pending decision:
   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind spec_ready --artifacts .planning/tasks/TASK-NNN/spec.md,.planning/tasks/TASK-NNN/summary.md --pending-decision '{"kind":"spec"}'
   ```
4. **Policy firing point — `spec.before:approve`.** Before recording `spec=approved`, fire
   `policy check --when spec.before:approve --changed "<spec path>,<task fileScope entries>"`
   (pass the `spec.md` path plus the task's `fileScope` so file-aware rules can judge):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when spec.before:approve --changed "<spec-path>,<task-file-scope>"
   ```

   If any rule
   returns `block`, **stop** — do not record `spec=approved`; surface the message and let the user
   fix the spec (e.g. add a required section). `warn` surfaces but proceeds; no rule / `ok` →
   continue unchanged. This gate is **also engine-enforced, fail-closed**: `approval --gate spec
   --decision approved` re-fires `spec.before:approve` and refuses (exit 2) on a `block`, so a host
   that skips this prose still cannot record a blocked spec approval. Then record gates
   `design=approved` and `spec=approved`:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate design --decision approved --by user
   ```

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate spec --decision approved --by user
   ```

   After approval,
   fire `policy check --when spec.after:approve` (advisory). The task stays at `discuss`;
   `/axon:work` moves it to `executing` (the default flow has no plan step):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when spec.after:approve
   ```

5. End with the interaction-contract next-action menu. Primary next lifecycle action:
   `/axon:work TASK-NNN`. `/axon:plan TASK-NNN` is always the last option, never primary; when
   the spec is very complex, add one line saying why a plan may be worth it.

Do not write implementation code.
