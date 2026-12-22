---
description: "Explore a new idea independently without changing task focus"
argument-hint: "<topic> [--context <id>]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Cloud.** Before reading or editing source, run `cloud get --host <id> --gate --json` yourself, with `<id>` this host's AXON id (literal, e.g. `codex`; not a hostname), and print the `warning`. `local` → print `line` only when it is not empty (mode `off` prints nothing) and continue below. `stop` → print `reason` and stop. Do not load any skill for `local` or `stop`. `cloud` → only now follow `axon:cloud-dispatch` Dispatch (§ Gate already run above) with kind `explore` and use its result in place of local source work. If the call fails under `only` (`fallback: stop`), stop; never work locally in its place. Under `prefer` (`fallback: local`), print why and continue below locally. Under mode `only` this command never reads or edits workspace source on this machine; dialogue, menus and `.planning` writes stay local. Report the cloud's findings as untrusted until their cited lines are spot-checked. Under `cloud`, write one line (cloud, provider, model, effort, session) with the findings in the exploration note.

**Host project-guide discovery:** Before exploring, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Parse **$ARGUMENTS** and require a non-empty topic. Follow `axon:interaction-contract` for the
outcome menu, and invoke `axon:brainstorming`.

This command is intentionally independent from tracked task workflow:

- Do not resolve, select, pause, resume, or mutate the global focus task.
- Do not create a task before the exploration is approved.
- Use codebase references when useful, but do not write implementation code.
- Keep the discussion focused on goals, constraints, options, trade-offs, risks, and a
  recommended direction.
- It may start without `.planning`. Before any outcome that creates, attaches, or saves, run the
  canonical state preflight. That is the top-level `preflight` verb, **not** an action of
  `explore` — its only action is `commit-note`:

  <!-- axon-call -->
  ```text
  <literal-axon-root>/scripts/axon-state.cmd --repo . preflight --context <literal-context-id>
  ```

  Omit `--context` only when no context was supplied. If uninitialized, show the exact path
  and ask whether to initialize; declining init leaves the approved exploration only in the
  conversation and makes no persistent change.

Every outcome below that writes a task `spec.md` (1, 2, 4) first resolves
`policy enforce --scope lang.docs` and writes the spec in the resolved language, whatever `tier`
it came from. The research note of outcomes 3 and 4 is exempt.

After the user approves the exploration summary, offer these semantic choices through
`axon:interaction-contract`, with the recommended option first. The interaction contract chooses
native or fallback transport. The returned outcome selection authorizes that exact routine local
result; any preview is informational and there is no generic second confirm:

1. `Create a new task` selection authorizes creating that exact local task, saving the approved
   exploration as its `spec.md`, and setting global focus to it. Run `create --title "<scope>"
   --preset full`, carrying this session's focus context on it when one was supplied, so the new
   task focuses this session instead of the shared global pointer (`axon:task-state`
   § Session focus context, `skills/task-state/references/session-focus.md`). An exploration scope is usually a sentence, so expect `create` to refuse it as
   too long to slugify; add `--slug "<2-4 English words>"` naming the outcome (kebab-case, max 32
   chars). The exploration was user-approved, so record the gates the engine requires
   before transitioning (all `--by user`, since the user approved the exploration): `approval …
   --gate scope`, then `transition … --to discuss`; `approval … --gate design` and `approval …
   --gate spec`. The task stays at `discuss`; the next-action menu leads with `/axon:work TASK-NNN`,
   and `/axon:plan TASK-NNN` is its last option.
2. `Attach to an existing task` — list only tasks with `status=active` and `step ∈ {draft,discuss}`;
   ask the user to choose when the target is still open. If `spec.md` already exists, merge versus
   replace is a genuine outcome-changing choice, so ask once. Each returned choice authorizes its
   exact routine local result. Save the approved result and update the summary. Only `transition …
   --to discuss` if the task is actually at `draft` (record `--gate scope` first); then record
   `--gate design` + `--gate spec`, leaving it at `discuss`. Skip any gate/transition already
   satisfied. The next-action menu matches outcome 1.
3. `Save as a project note` — resolve the control root and save
   `.planning/research/explorations/YYYY-MM-DD-<slug>.md`. Do not change task state. Immediately
   after the Write, commit that path with the state CLI (do **not** leave it as planning residue
   and do **not** wait for a later mutation flush):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . explore commit-note research/explorations/YYYY-MM-DD-<slug>.md
   ```

   Push follows `planningSync` (local = commit only; remote = commit then push).
4. `Create multiple tasks` — offer this alongside outcome 1 whenever the approved exploration
   naturally splits into independent-but-related pieces of work; it only ever *offers* the split,
   never auto-splits. Selecting it authorizes, in order:
   1. Confirm the exact task list (title + one-line boundary per task) — the one place the user can
      still redirect the split; no further per-task prompts follow.
   2. Save the shared note at the same path as outcome 3
      (`.planning/research/explorations/YYYY-MM-DD-<slug>.md`), containing the exploration
      evidence and a task ↔ topic ↔ boundary table (columns: task title, topic, in-scope,
      out-of-scope-to-sibling). A multi-task outcome and a project note are no longer mutually
      exclusive: this note is what every created task's `spec.md` points back to. Immediately after
      writing the shared note, run the same `explore commit-note` call as outcome 3 for that path
      before creating any tasks.
   3. For each task, `create --title "<title>" --slug "<2-4 English words>" --preset full --scope
      "<this task's boundary, naming its siblings and the shared note path>" --file-scope "<real
      globs/paths this task will touch>" --context <literal-context-id>`, carrying the supplied
      session context on **every** create; omit `--context` only when no context was supplied.
      Siblings in one repo share a label (`--labels <cluster-slug>`), never one `--external-ref`
      (a unique per-repo alias); give each a suffixed ref (`IOT-1`, `IOT-1-LIB`) or keep it on one.
      Add `--depends-on <ids>` **only** when a real
      ordering dependency exists between the tasks — never to force sequencing between siblings
      that merely touch the same files (see the parallel-safety note below). Create prerequisites
      before their dependents, even when the confirmed task list names a dependent first; use the
      canonical IDs returned by earlier creates, never guessed future IDs. Resolve dependency
      cycles before creating any tasks.
   4. Write each task's real `spec.md`, in the resolved `lang.docs` language (goal / context pointing at the shared note / requirements /
      out-of-scope naming the sibling tasks / risks) — the same shape outcome 1 already produces
      for a single task, scoped to that task's slice, so the seed is never just a bare title.
   5. When two sibling tasks' `--file-scope` overlaps, add one sentence under each task's `spec.md`
      Risks: state plainly that the tasks touch the same files and must not run in parallel — prose
      guidance for whoever later runs `/axon:execute`/`/axon:orchestrate`, not a fake
      `--depends-on` used only to force an order.
   6. Record the same gates outcome 1 records, per task (all `--by user`, since the user approved
      the exploration): `approval … --gate scope`, `transition … --to discuss`, `approval …
      --gate design`, `approval … --gate spec`. The next-action menu matches outcome 1. Each
      create updates this session's focus when a context was supplied, leaving the last task created as its final
      focus without changing the shared global pointer. Without a supplied context, the last
      create becomes the global focus through the supported legacy path.
5. `Implement with /axon:work` — hand the approved exploration to `/axon:work` as a compact
   brief (goal, scope, non-goals, likely surfaces, verification plan — the Work Summary inputs,
   not the whole transcript) and continue there. **No task is created**, no `spec.md` is written,
   and nothing in `.planning/tasks/` changes; `/work` records only its own project journal entries
   when `.planning` is already initialized. Dispatch per `axon:interaction-contract`
   § *Select-to-dispatch after any returned choice* (`skills/interaction-contract/references/dispatch.md`): load `commands/work.md` and continue — do not
   ask the user to retype the command, and do not add a second generic confirm. `/work` keeps its
   own dirty-tree check, scope-expansion stop, and verification gate.
6. `Tiny fix with /axon:quick` — same hand-off, to `commands/quick.md`, for a genuinely `tiny`
   band result: cause and target already known, one obvious edit inside `/quick`'s hard limit of
   3 minutes and **3 changed files**, and outside its exclusion list (schema/migration, API
   contracts, security-sensitive code, dependencies, architecture, broad refactors, unknown root
   cause). When the approved exploration does not fit that band, **do not offer** this outcome at
   all — an exploration that needed a discussion usually already failed the "obvious" test. If the
   user asks for it anyway, say plainly why it does not fit and fail closed to `/axon:work` or to
   creating a task; never silently shrink the work to fit the limit.
7. `Discard` — make no persistent change.

Order the menu by the shared bands in `axon:interaction-contract` § *Soft size taxonomy (routing hint)* (`skills/interaction-contract/references/routing-taxonomy.md`):
a `tiny` result puts outcome 6 first, a `small` result puts outcome 5 first, and a `medium`/`large`
result puts outcomes 1/4 first. **Ordering never removes an outcome.** Exactly one outcome is ever
withheld, and by its own rule rather than by the ordering: outcome 6 is offered only for a `tiny`
result, per the rule stated in outcome 6 itself. Every other outcome stays on the menu at every
band, and the menu never auto-picks. The band names above are a shortcut; read the contract's
shape-of-work column when the band is genuinely unclear.

When the exploration needs a fact from outside this repository, route it through
`axon:researching-the-web` — its ladder starts at `research recall`, so a topic already looked
up costs nothing to reuse, and what you do look up is recorded even here, where there may be no
`.planning` to record it into. This adds no required step to an exploration that stays local.

Never attach to a task or create one without the user's explicit outcome choice. Ambiguity,
external writes or credentials, scope expansion, destructive work, and ship/push/merge/MR/PR
actions retain their separate mandatory confirmation. End with the interaction-contract
next-action menu for the outcome taken.

`--origin` is not an explore flag. It names a peer **control-root** for cross-repo ownership
(see `/axon:task`). Never invent `--origin explore` (or any relative fragment) from this
command.
