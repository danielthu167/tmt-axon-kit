# finishing-a-development-branch — open PR and keep choices
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

#### Resolved choice: Push and Create PR

**Run the [Pre-create-MR rule gate](#pre-create-mr-rule-gate-level-agnostic--run-before-any-glab-mr-create--gh-pr-create) first** — it is level-agnostic, so it applies here exactly as it does for L3.
Commit any bump it produces onto the feature branch **before** pushing, so the bump is part of the PR.

After the shared gate and any bump commit, push the branch:

```text
git push -u origin <literal-feature-branch>
```

Revalidate after every bump/effect commit and immediately before external creation:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship validate-target TASK-NNN --json
```

Then create the GitLab MR (same title/description-file rule as L3 — never `--fill`/`--push`):

```text
glab mr create --repo <literal-project> --head <literal-project> --source-branch <literal-feature-branch> --target-branch <literal-default-branch> --title "<literal-title>" --description-file <literal-description-path> --yes
```

Or create the GitHub PR:

```text
gh pr create --base <literal-default-branch> --head <literal-feature-branch> --title "<literal-title>" --body-file <literal-description-path>
```

Read the returned numeric ID or canonical URL in memory and **immediately after provider
creation** record the exact open PR before any later action:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-NNN --outcome open-pr --pr-ref <literal-provider-url-or-numeric-id> --json
```

**Do NOT clean up worktree** — user needs it alive to iterate on PR feedback.

The engine emits `ship.after:complete` after verified `open-pr`, returning/synchronizing the
owning main checkout while preserving the feature branch/worktree. The open MR stays unmerged
and the task stays at ship. Read `local-default-sync.md` for opt-out and cleanup retry.

#### Resolved choice: Keep As-Is

Report: "Keeping branch <name>. Worktree preserved at <path>."

For tracked L1, record `ship TASK-NNN --outcome keep --ship-level L1 --json`; the verified
completion seam returns the main checkout to default without integrating the kept branch.
Standalone L1 uses `ship complete --branch <literal-feature-branch> --head-sha <literal-head-sha>
--ship-level L1 --json` after a verified keep/push handoff. Report cleanup status separately from
the kept branch and do not claim complete success when `cleanupRetryable` is true.

**Don't cleanup worktree.**

