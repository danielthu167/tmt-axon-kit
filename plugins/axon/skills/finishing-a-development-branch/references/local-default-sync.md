# finishing-a-development-branch — local default sync
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

Successful L1 keep, L2 integration, and L3 open/merged handoffs use `ship.after:complete`.
Project init seeds `ship-default-checkout-v1` with built-in `axon-sync-default-checkout` once.
Backfill an existing project with `policy seed-defaults`; re-init and backfill preserve customized
or disabled rules. Removing the seeded rule opts out permanently because its migration marker
remains. The effect is post-handoff only and cannot run as a pre-ship release effect.

Once an L3 merge is authoritative, `ship --outcome pr-merged` owns local-default synchronization.
The engine resolves the main checkout even when invoked from the task worktree, fetches the exact
remote/target stored in `shipGate`, returns a clean main checkout to the configured default branch and permits only a
fast-forward, then proves the local and fetched remote-tracking SHAs match. Do not run an additional
host-side sync command afterward. An unsafe or failed local update cannot undo the provider merge: the task
stays completed, while the engine records `ship-l3-debt` with the local-sync reason so retry runs
the core synchronization again before project `ship.l3` effects. It never stashes, resets,
force-updates, or resolves divergence. It preserves task branches and worktrees. Local-only handoffs
return to the existing configured default without remote operations. Open MR/PR completion never
integrates the feature branch and leaves the task nonterminal.

Read `completion.integrated` separately from `completion.localDefaultSync` and
`completion.cleanupRetryable`. Dirty, occupied, ahead/diverged or unavailable checkouts need
retryable cleanup; do not claim complete success. Retry only checkout completion with
`ship complete TASK-NNN --ship-level L1 --json` (use the original level), without creating another
MR or rerunning release effects. An unchanged successful handoff reuses its result without fetch.
For standalone/MR-only handoffs, call `ship complete --branch <literal-feature-branch>
--head-sha <literal-published-sha> --ship-level <literal-level> --pr-ref <literal-provider-ref> --json`
after the handoff; omit `--pr-ref` for L1 keep. The engine independently verifies the branch SHA,
remote identity, provider head and target. L3 reuses its existing core sync result, while
`ship-l3-debt retry` remains the recovery path when that core synchronization or release gate failed.

Standalone L2 uses `ship complete --branch <literal-feature-branch> --head-sha <literal-head-sha>
--ship-level L2 --authorized-base-sha <literal-authorized-base-sha> --json`. It requires the exact
authorized base and feature head as the two parents of the existing default's no-ff merge, and
that default SHA published to the configured remote (or a local-only checkout).

This engine-owned behavior is identical
for Claude, Codex, Cursor, Antigravity, Gemini, and Copilot and is independent of whether execution
started inline or in a worktree.


