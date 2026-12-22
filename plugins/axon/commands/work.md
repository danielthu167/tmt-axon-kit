---
description: "Clarify, scope, and implement an untracked change without creating a task"
argument-hint: "<request>"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before scoping or implementing, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Parse **$ARGUMENTS** and require a non-empty request. Follow `axon:interaction-contract`.
`/work` stays untracked: it does **not** create, select, pause, resume, or mutate a task, and it
does not touch `state.json` — until the user asks to ship the commits it made (see
**Shipping /work commits**), which adopts them into a real task. The one other exception is
**Working existing tasks** below, which keeps each task it was handed under that task's id.

Use `/work` to talk through an unclear or medium-sized change, then implement it on the default
branch (switching when the tree is clean), ending with a local commit. `/quick`'s limits do not
apply.

## Boundaries

- Do not create a task before, during, or after the work.
- Do not attach notes, specs, plans, or approvals to an existing task.
- When preflight runs (`--host <host-id>`), read `cloud` and print `cloud <mode> (<source label>)` with the phase split of `skills/cloud-dispatch/references/mode-line.md` when `mode` is not `off`, and any `warning`; without it, the Cloud gate `line` is the first print.
- Do not run task-state preflight unless the command needs project journal support and `.planning`
  is already initialized.
- If `.planning` is already initialized, record project journal entries (`journal add`, no
  `--task`) for proposed/applied/cancelled phases. If it is not initialized, work without a
  journal and never initialize `.planning` for `/work`. Without `.planning` the default branch is
  unconfirmed, so the target check below fails closed: report it and stop before editing.
- Read `.planning/project/policy.json` when present.
- Check the working tree before editing (target check below). Off the default branch — detached
  HEAD counts as off — any tracked dirty change blocks the switch: stop and ask the user to
  commit, stash, or narrow the request. On the default branch, stop and ask the same only when
  dirty files overlap the intended change. Never auto-stash, auto-discard, or absorb unrelated
  user changes.
- Stop and route to `/axon:do` or `/axon:task new` if the request needs persistent task state,
  multi-session resumption, subagent coordination, or formal spec/plan gates. A request to ship
  the commits `/work` made is not a redirect: follow **Shipping /work commits** below.
- Stop and route to `/axon:debug` if the root cause is unknown and the request is primarily
  diagnostic.
- Stop and ask for explicit scope approval if the implementation would expand beyond the approved
  summary.

## Flow

1. Restate the request as a working title with known details.
2. Ask the follow-ups that matter, one at a time unless tightly related.
3. When enough context exists, produce a compact **Work Summary**:
   - Goal
   - Scope
   - Non-goals
   - Likely files or surfaces
   - Verification plan
   - Risks / assumptions
4. The `/work` invocation authorizes that exact routine implementation once the request and
   clarification answers determine the Work Summary. Show a brief preview; proceed with no
   generic confirm. Ask only for a genuinely open outcome-changing choice or
   scope expansion; the returned choice authorizes the exact revised summary once.

   **Cloud.** Before reading or editing source, run `cloud get --host <id> --gate --json` yourself, with `<id>` this host's AXON id (literal, e.g. `codex`; not a hostname), and print the `warning`. `local` → print `line` only when it is not empty (mode `off` prints nothing) and continue below. `stop` → print `reason` and stop. Do not load any skill for `local` or `stop`. `cloud` → only now follow `axon:cloud-dispatch` Dispatch (§ Gate already run above) with kind `write` and use its result in place of local source work. If the call fails under `only` (`fallback: stop`), stop; never work locally in its place. Under `prefer` (`fallback: local`), print why and continue below locally. Under mode `only` this command never reads or edits workspace source on this machine; dialogue, menus and `.planning` writes stay local. When the preflight fragment was printed, print only a `warning`/`reason` it lacked, not `line` again.

5. Before any edit, resolve where the work lands (read-only):

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . ship work target --json
   ```

   - `stay` → proceed on the default branch.
   - `shipBlocked` set → tell the user its `message` before editing.
   - `switch` → run `git switch <defaultBranch>` and report it (light action). If git refuses
     (for example untracked files would be overwritten), show its message and ask; never force.
   - `blocked` → ask the user to commit, stash, or narrow the request. Never auto-stash.
   - exit 2 `no default branch configured` → offer `default-branch candidate`, get the user's
     choice, then `default-branch set --branch <b>`; never set it silently. With `.planning`
     uninitialized, report and stop instead. On a repo with no commits yet the refusal names
     `default-branch set --branch <unborn name>` (`unborn: true` after the set); offer that name,
     then step 7's `git add` + `git commit -F` makes the root commit on the unborn branch.

   Before production code changes, invoke `axon:test-driven-development` for behavior changes when
   practical. If tests are impractical or the work is documentation/configuration/prototype-only,
   state the reason and use the best focused verification instead.

   Before the first code edit, resolve `policy enforce --scope lang.comment` (developer-facing
   comments) and `policy enforce --scope lang.content` (strings the product's end users see)
   separately. Apply each value whatever `tier` it came from; `auto` means match the strings
   already in the file. Identifiers stay English. This also covers the review fix round on an
   adopted task below.
6. Implement in small edits; no unrelated refactor.
7. Invoke `axon:verification-before-completion` before claiming completion. Run focused tests,
   lint, typecheck, build, or manual checks appropriate to the change. Once it passes, commit on
   the default branch — no push. Stage only the changed files, write the message to a file in
   the scratchpad, then commit with one bare call each:

   ```text
   git add <literal-changed-files>
   ```

   ```text
   git commit -F <literal-message-file>
   ```

8. Keep the codebase map current (initialized workspaces only, and only when step 7 produced a
   commit). The range is step 7's single commit. One bare call:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . codebase-map check --range HEAD~1..HEAD --json
   ```

   For each entry in `areas`, dispatch one `codebase-mapper` agent with that focus (parallel
   when several; all four when `reason` is `missing`). Empty `areas` → do nothing. After the
   mappers finish, commit their `.planning/codebase/` output through the planning repo (never a
   hand `git commit` on the default branch; `checkpoint` rejects undeclared residue):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . sync --manual --command work --note "codebase map refresh"
   ```

   Exit 2 (e.g. the repo's first commit has no `HEAD~1`) or a mapper failure is reported and
   never changes the work commit.
9. End with the result, commit SHA and branch, changed files, verification evidence, residual
   risk, and the interaction-contract next-action menu.

When initialized, record the proposal before editing (one bare call each):

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . journal add --command work --phase proposed --scope "<literal-work-summary>" --preview "<literal-files-or-surfaces>"
```

On completion, close the journal:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . journal add --command work --phase applied --note "<literal-files-changed-and-verification-result>"
```

A cancel before editing records `--phase cancelled` instead (initialized only).

A fact this repository cannot answer (API shape, version pin, documented limit) goes through
`axon:researching-the-web`, never memory; cite the `RSCH-…` code where it lands.

## Working existing tasks

Default flow: spec → `/work TASK-NNN` → review → ship. `/work TASK-NNN …` or `/work all open
tasks` keeps each task's id; `list --json`, then one at a time. One task on a clean tree runs
inline so its changes show in the primary checkout; several tasks run in worktrees:

1. Read goal, spec: `show TASK-NNN --json`. Already on default:
   `cancel <literal-task-id> --reason "already on the default branch"`. No `spec.md` (full):
   `/discuss`. Has `plan.md` or `nextCommand` is `/axon:plan`: dispatch `nextCommand`. Very complex: say why once and offer
   `/plan` last.
2. Open the task workspace as `/execute TASK-NNN` does: read `placement` and `allowed` from
   `execution-guard --mode single --task TASK-NNN --json`, approvals, then `lease … --scope
   <placement>`. Never override the guard: a dirty tree gives `worktree`; say so. Several tasks:
   `--scope worktree`, on the engine's `workspace.branch`. Then `transition TASK-NNN --to executing`.
3. Run Flow steps 4, 6 and 7 there (no step 5 target check). Inline: leave the changes uncommitted
   on the default branch, never `git commit`, and after the final edit record `progress` as
   `/execute` does so review sees them; `/axon:ship` runs `ship materialize-inline` to make the
   task branch. Worktree: one commit on the task branch naming the id. The Cloud gate runs per task.
4. `transition TASK-NNN --to review`, then release the lease as `/execute` does.

Ask only when a goal is unclear or needs a decision; leave that task open. One line
per task (id, branch, short SHA, `uncommitted` when inline, or `skipped`). Next: `/axon:review TASK-NNN`, on PASS
`/axon:ship TASK-NNN`. A task commit that landed on the local default branch is recovered into
the same task with `ship work adopt --dry-run --task TASK-NNN --json`, then its `nextCommand`.

## Shipping /work commits

Only when the user asks to ship. Ship is task-bound, so the commits that sit on the local default
branch ahead of its remote are first adopted into a real task (`type=work`, preset `fast-track`):
they move to the task's own branch, local default goes back to the remote, and the task enters
`review` (`--task TASK-NNN`: into that task instead). Issue each call as one bare tool call.

1. Preview (read-only except a fetch of the default branch):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . ship work adopt --dry-run --json
   ```

   Exit 2 is a precondition refusal (not on default, dirty tree, nothing ahead, diverged, remote
   unreachable): show the message and stop. If it asks for `--slug`, rerun with a short kebab-case one.
2. Confirm with the user, showing the `commits` list (oldest first), `predictedBranch` and the
   title. When `untracked` is true, warn that untracked files make the primary checkout dirty and
   ship will refuse until they are removed or committed.
3. Apply with the dry run's `nextCommand`, which carries `--yes --head <headSha>` (and any
   `--title`/`--slug`). A HEAD that moved since the preview is refused; preview again.

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . ship work adopt --yes --head <literal-head-sha> --json
   ```

   Any failure after the task branch is created rolls the refs back and cancels the task (with
   `--task`: restores it, never cancels). Your commits stay reachable throughout.
4. Continue with the normal flow: `/axon:review TASK-NNN` if review/verify evidence is missing,
   then `/axon:ship TASK-NNN`.

**Review fix round on an adopted task.** It is a `primary` task (task branch on the primary
checkout). The lease verb does not accept `primary`; the lease for it is `--scope default-branch`
(the engine keeps `workspace.executionScope=primary`). One bare call each:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . lease TASK-NNN acquire --holder <literal-session> --context <literal-session> --scope default-branch
```

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to executing
```

Resolve `lang.comment` / `lang.content` as in Flow step 5 (run the two calls again in a fresh
session), write the fix, commit it on the task branch in the primary checkout, then:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to review
```

**Interrupted adopt.** If an adopt run was killed, the next adopt refuses and names the task.
Recover one command per call, skipping steps that do not apply (the refusal says which):

```text
git update-ref refs/heads/<literal-default> <literal-head-sha> <literal-remote-sha>
```

```text
git symbolic-ref HEAD refs/heads/<literal-default>
```

```text
git branch -D <literal-task-branch>
```

Then (a `--task` adopt reruns its `--task` dry run instead):

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . cancel TASK-NNN --reason "adopt interrupted"
```

Then preview again from step 1.

Choosing between commands: `axon:interaction-contract` § *Soft size taxonomy (routing hint)*.
