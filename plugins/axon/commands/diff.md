---
description: "View, project, or clean a task branch diff against the default branch"
argument-hint: "[TASK-NNN] [--project | --clean]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


Invoke `axon:task-state` and follow `axon:interaction-contract`.

This command has three modes. The default (`view`) is read-only and runs immediately with no
confirm. `--project` is routine/reversible and its explicit invocation authorizes it after the
clean-tree guard. `--clean` remains destructive when exact reverse cleanup is unavailable, so its
fallback requires a mandatory confirmation.

---

**1. view (default — read-only, no confirm)**

Resolve the task ID: use an explicit `TASK-NNN` argument if supplied; otherwise use the active
task. If no task is active and no ID was given, show a numbered task list and wait for selection.

Resolve branches:

- Default branch: run `<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch get`.
  Its non-empty result is the sole canonical merge target. Never substitute `main`,
  `origin/HEAD`, or the legacy `state.project.baseBranch` value. If it is empty, run
  `<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch candidate`, show that
  value only as a candidate, obtain confirmation, and persist the confirmed branch with
  `<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch set --branch <branch>`
  before continuing. If no candidate is available or confirmation is not given, stop.
- Task branch: read the exact stored `workspace.branch` from task state — that value is
  authoritative, and it is the only reliable source. Its **shape is governed by the configured
  `git.branchTemplate`** (default `{account}/{tool}/{id}-{slug}`, and the `{account}` segment is
  absent when `git.namespace` equals the account), so a project may legitimately produce any shape;
  older tasks may retain the legacy `task/TASK-NNN-<slug>` fallback. Do not pattern-match a shape.
  If a worktree exists at `.worktrees/TASK-NNN`, verify it with
  `git -C .worktrees/TASK-NNN branch --show-current`. A diagnostic fallback may search for the task
  ID anywhere in a branch name, but the ID must be **terminated** — followed by `-` or ending the
  name (`*TASK-NNN-*` or `*TASK-NNN`) — plus the legacy `task/TASK-NNN-*`. An unterminated glob is
  wrong, not merely loose: `*TASK-14*` also matches `TASK-140`, so a project holding both IDs gets
  the other task's branch. Never reconstruct the authoritative branch from the current profile, the
  authenticated account, or the template.

Run from the repository root of the DEFAULT checkout. Resolve both branch names first; the
following is a shape, not a literal shell command:

```text
git diff --stat <literal-default>...<literal-task-branch>
```

Print the stat summary. Then offer an interaction-contract choice to show the full diff. Prefer the
host's native structured-choice UI; use the text fallback only when native choice is unavailable.
If the user chooses to show it, print:

```text
git diff <literal-default>...<literal-task-branch>
```

End with the interaction-contract next-action menu (e.g. `/axon:diff TASK-NNN --project`,
`/axon:review TASK-NNN`, `/axon:ship TASK-NNN`).

---

**2. --project (routine projection — informational preview)**

Purpose: temporarily apply the task branch diff onto the DEFAULT working tree so the user can
inspect the full change in context. Nothing is committed.

Pre-flight: run `git status --porcelain` on the default checkout. If the output is non-empty,
**stop** — do not proceed. Print the dirty files and instruct the user to stash or commit them
first. A dirty working tree would mix unrelated changes with the task preview.

Note: the projection diff is `<default>...<task-branch>` (changes since merge-base) and is
approximate if the default branch has advanced since the task branch was last rebased.

The `--project` invocation authorizes this exact temporary projection. Preview before acting:

- Action: apply the diff of `<task-branch>` onto the default checkout without committing.
- Patch file: `.git/axon-diff-TASK-NNN.patch`.
- Recovery: run `/axon:diff TASK-NNN --clean` to revert the projection.

Then resolve both branch names and run the following as two separate tool calls. Have Git write
the patch directly; do not use shell redirection:

```text
git diff --output=.git/axon-diff-TASK-NNN.patch <literal-default>...<literal-task-branch>
```

Only after that succeeds, apply it:

```text
git apply .git/axon-diff-TASK-NNN.patch
```

Use a plain (non-`--3way`) apply so the operation is all-or-nothing: if it fails, nothing is
partially applied — report the error and stop. Do not attempt partial application or conflict
markers.

On success, remind the user clearly: **this is a temporary preview — nothing has been committed
or merged**. Use `/axon:diff TASK-NNN --clean` to revert. Never commit or merge into the default
branch; that is the job of `/axon:ship`.

End with the interaction-contract next-action menu (e.g. `/axon:diff TASK-NNN --clean`,
`/axon:verify TASK-NNN`).

---

**3. --clean (exact reverse or destructive fallback)**

Purpose: revert a projected diff applied by `--project`.

Look for `.git/axon-diff-TASK-NNN.patch`.

If the patch file exists, reverse it first:

```text
git apply -R .git/axon-diff-TASK-NNN.patch
```

Only after the reverse apply succeeds, remove the patch in a separate tool call:

```text
rm -f .git/axon-diff-TASK-NNN.patch
```

Because `--project` used a plain (non-`--3way`) forward apply, the reverse apply is its exact
inverse and is deterministic. If `git apply -R` fails (e.g. the user manually edited the working
tree after projecting), do **not** auto-discard changes — report the failure and ask the user to
resolve manually, offering `git stash` as a manual escape hatch.

If the patch file does **not** exist: do **not** silently discard unrelated changes. Warn the
user that the patch file is missing and present an interaction-contract confirm menu before any
fallback cleanup:

- Action: fall back to `git restore --worktree --staged .`.
- Risk: this discards ALL working-tree changes in the default checkout.
- Reason: `.git/axon-diff-TASK-NNN.patch` is missing, so the exact reverse patch is unavailable.

Prefer the host's native structured-choice UI; use the text fallback only when native confirm is
unavailable.

`--clean` remains destructive in this fallback. Only run
`git restore --worktree --staged .` if the user explicitly confirms.

End with the interaction-contract next-action menu (e.g. `/axon:diff TASK-NNN`,
`/axon:verify TASK-NNN`, `/axon:ship TASK-NNN`).
