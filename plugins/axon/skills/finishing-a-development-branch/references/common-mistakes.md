# finishing-a-development-branch — common mistakes
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

## Common Mistakes

**Skipping test verification**
- **Problem:** Merge broken code, create failing PR
- **Fix:** Always verify tests before offering options

**`glab mr create --fill`**
- **Problem:** `--fill` pushes the current HEAD; on `executionScope=primary` that is the default branch, so the push to the task branch is rejected non-fast-forward
- **Fix:** Push the task branch by name with `git push -u origin <branch>`, then pass `--title`/`--description-file`

**Open-ended questions**
- **Problem:** "What should I do next?" is ambiguous
- **Fix:** Present the eligible exact actions once, flattening outcome and level

**Cleaning up worktree for an open PR**
- **Problem:** Remove worktree user needs for PR iteration
- **Fix:** Preserve it until the MR/PR actually merges

**Deleting branch before removing worktree**
- **Problem:** `git branch -d` fails because worktree still references the branch
- **Fix:** Merge first, remove worktree, then delete branch

**Running git worktree remove from inside the worktree**
- **Problem:** Command fails silently when CWD is inside the worktree being removed
- **Fix:** Use the literal `git -C <literal-main-root> worktree remove ...` form from a
  harness-safe working directory

**Cleaning up harness-owned worktrees**
- **Problem:** Removing a worktree the harness created causes phantom state
- **Fix:** Only clean up worktrees under `.worktrees/` or `worktrees/`

**Vague discard choice**
- **Problem:** A generic "discard" label hides which branch, commits, or worktree will be deleted
- **Fix:** Put those exact targets in the destructive ship choice; its returned selection confirms
  once

