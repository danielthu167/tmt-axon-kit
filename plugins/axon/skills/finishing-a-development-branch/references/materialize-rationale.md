# finishing-a-development-branch — materialize-inline rationale
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

`/axon:ship` step 2's `ship materialize-inline` is the sole exception and has already run before
this skill is reached. It is local-only — it commits the user's own accumulated diff onto the
task's own branch on the primary checkout (`executionScope=primary`, no worktree) and leaves HEAD
on that task branch through create-MR — so it presumes no ship level or outcome and never pushes,
merges, or contacts a provider. It must precede the read-only proposal: a proposal computed on an
unmaterialized inline task is blind (`changedFiles` empty, `finalTaskHeadSha` equal to the
authorized base), and `repoRoot`, `changedFiles`, and `finalTaskHeadSha` all change at
materialization, so its `proposalFingerprint` could never match the one `ship create-mr`
recomputes afterwards.

