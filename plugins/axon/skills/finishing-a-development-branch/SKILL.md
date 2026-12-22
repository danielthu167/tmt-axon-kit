---
name: finishing-a-development-branch
description: Use when implementation is complete, all tests pass, and you need to decide how to integrate the work - guides completion of development work by presenting structured options for merge, PR, or cleanup
user-invocable: false
---

# Finishing a Development Branch

## Overview

Guide completion of development work by presenting clear options and handling chosen workflow.

**Core principle:** Materialize inline work if needed → resolve one exact authorized choice →
verify evidence → execute that carried choice → clean up safely.

**Announce at start:** "I'm using the finishing-a-development-branch skill to complete this work."

## Per-repo ship config

<!-- axon-ref: references/ship-config.md -->
Per-repo `.planning/config.json` → `ship` schema (versionBump, defaultLevel): `skills/finishing-a-development-branch/references/ship-config.md`.

**Canonical default branch:** the authoritative default branch is
`.planning/config.json` → **`project.defaultBranch`**. Resolve it with
`<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch get`:
- **Non-empty** → use it directly (no prompt).
- **Empty (not yet confirmed)** → build a candidate with `default-branch candidate` (which falls
  back legacy `ship.defaultBranch` → `state.json` baseBranch → detected branch), show it inside the
  exact ship-action preview, and **ask
  the user to confirm once** through that same choice. The returned exact ship choice authorizes
  both this candidate and the action that names it; do not ask a separate default-branch question.
  Persist with `default-branch set --branch <name>` only after authorization and immediately before
  the first mutation that needs the target. Never persist a legacy/detected value without
  confirmation. If the user **rejects**, make no change, create no branch, touch no Git ref, and
  stop the workflow that needs a branch with clear guidance.
  - **Bắt buộc hiển thị và hỏi xác nhận:** AI phải hiển thị rõ ràng tên nhánh ứng viên trong đúng
    preview ship và chỉ hỏi một lần.
  - **Không chạy ngầm:** Tuyệt đối không chạy `default-branch set` ngầm mà không có lựa chọn ship
    chính xác của người dùng.

`ship.defaultBranch` is now only a migration candidate, not the source of truth.

<!-- axon-ref: references/ship-config-load.md -->
Config load procedure and per-repo examples: `skills/finishing-a-development-branch/references/ship-config-load.md`.

## The Process

All command templates below are non-executable `text`. Resolve every placeholder to a literal
value in memory, then issue each command line as its own bare tool call. Use the tool's working
directory instead of `cd`. Never create shell variables or use substitution, chaining, pipes, or
redirection to combine these steps. Destructive and remote operations still require their normal
platform approval and the confirmations specified below.

### Step 0: Resolve and Authorize Before Mutation

The command first invokes this skill's **resolution phase** with read-only inputs.

<!-- axon-ref: references/peer-advisory.md -->
If the task has non-empty `links[]`, fold the read-only peer advisory into the ship preview (never a block or extra question): `skills/finishing-a-development-branch/references/peer-advisory.md`.

Resolve the environment, canonical or candidate default branch, policy decision, exact outcome,
level, target, push/MR behavior, and cleanup paths into:

```text
resolvedShipChoice = {
  outcome, level?, featureBranch, defaultBranch, authorizedBaseSha,
  versionBumpDecision?, effectDecisions{}, effects[], cleanupPaths[],
  authorizationSource: returned-choice | confirmed-preview | autonomous-permitted
}
```

Persist the `ship_choice` checkpoint before presenting the choice to the user:
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind ship_choice --pending-decision '{"kind":"ship_choice"}'
```

Flatten outcome and level into a single exact choice; never ask "Finish?" and then ask L0/L1/L2/L3
again. Offer the canonical exact actions directly: finish L0, finish L1, finish L2, finish L3,
open an MR/PR without auto-merge, keep, or discard. Remove L2 when detached HEAD makes local
integration unavailable. For detached HEAD, use the supported exact set: open an MR/PR on a new
branch, keep, or discard.

- A live returned exact choice supplies `authorizationSource=returned-choice`. That includes a
  carried ship choice from `/axon:review`'s combined readiness + ship question, provided the
  resolved choice still matches it exactly (see `commands/ship.md` step 3); any mismatch or new
  impact falls back to `confirmed-preview`.
- A locked/default value with no live exact choice supplies a value only. Preview its complete
  Git/network/destructive impact and ask once; the returned confirmation supplies
  `authorizationSource=confirmed-preview`.
- **Autonomous-permitted (no confirm).** When the run's approval mode is `autonomous`, the resolved
  choice is L3 with auto-merge, `ship merge-permission TASK-NNN --json` returns `canMerge:true`, and
  every correctness gate is already fresh (review/verify evidence, base unchanged, no conflict,
  `userReadiness`), set `authorizationSource=autonomous-permitted` and present **no** confirm. If any
  condition is unmet — including a fail-closed `canMerge:false` — fall back to `confirmed-preview`.
  This never applies to `checkpoints`/`manual`, to a discard or any destructive outcome, or when the
  base moved / a conflict exists — those still stop for their confirmation. The engine's independent
  `shipGate` / merge-proof still binds the actual merge, so this only skips the human confirm.
- Confirmation contract: the returned L2/L3 choice is the merge/MR confirmation. It includes the named source/target,
  push, MR creation, and auto-merge behavior; do not add another generic confirmation later.
- Version-bump and event-effect segments are resolved in this proposal phase and flattened into
  the same exact action. They are part of the original exact ship choice, never a follow-up menu.
- Obtain them through the engine-owned read-only `policy propose` command. Its allowlist contains
  only `bump-version` and `bump-all`; it never invokes a project effect script.
- An exact discard choice must list the branch, commits, and owned worktree it deletes; that
  returned destructive choice is the confirmation, so do not add a typed-confirm round trip.

Until `resolvedShipChoice` exists, make **no mutation**: no `default-branch set`, commit, push,
rebase, merge, MR/PR, outcome record, or cleanup. Return the object and authorization source
unchanged to `/axon:ship`.

<!-- axon-ref: references/materialize-rationale.md -->
Why `ship materialize-inline` (already run by `/axon:ship` step 2) is the sole pre-authorization mutation: `skills/finishing-a-development-branch/references/materialize-rationale.md`.

For the execution phase, consume `resolvedShipChoice` without reopening its outcome or level.
If the task's `executionScope` was `default-branch`, materialization has already happened in step
2, so by the time execution starts the primary checkout is on the task branch (`primary`) with one
materialized commit. Never run `git commit` directly on the default branch; if materialization was
skipped, stop and route back to `/axon:ship`.

### Step 1: Verify Tests

**Before executing the carried choice, verify the fresh evidence/test prerequisite still passes:**

```text
# Run project's test suite
npm test / cargo test / pytest / go test ./...
```

**If tests fail:**
```
Tests failing (<N> failures). Must fix before completing:

[Show failures]

Cannot proceed with merge/PR until tests pass.
```

Stop. Don't proceed to Step 2.

**If tests pass:** Continue to Step 2.

### Step 2: Detect Environment

**Determine workspace state before resolving the exact action:**

```text
git rev-parse --git-dir
```

Then issue:

```text
git rev-parse --git-common-dir
```

Issue those calls separately. Resolve each returned path canonically in memory, then compare the
literal results. This determines which exact actions are eligible and how cleanup works:

| State | Eligible exact actions | Cleanup |
|-------|------------------------|---------|
| `GIT_DIR == GIT_COMMON` (normal repo) | L0/L1/L2/L3, open PR, keep, discard | No worktree to clean up |
| `GIT_DIR != GIT_COMMON`, named branch | L0/L1/L2/L3, open PR, keep, discard | Provenance-based (see Step 6) |
| `GIT_DIR != GIT_COMMON`, detached HEAD | open PR on new branch, keep, discard | No cleanup (externally managed) |

### Step 3: Validate the Carried Base Branch

```text
git merge-base HEAD <literal-resolved-default-branch>
```

Use only `resolvedShipChoice.defaultBranch`; do not infer `main`, `master`, or any different target
here.

<!-- axon-ref: references/base-direction.md -->
Unequal base SHAs are not yet base movement — check direction first: `skills/finishing-a-development-branch/references/base-direction.md`.

If the current base SHA differs from the SHA shown in the authorized preview, show the task branch,
old base, new base, and proposed operation. Soft restamp (TASK-234) may clear a *pre-authorization*
base drift when the advance is proven disjoint from `fileScope` — that happens inside
`evidence … status` / `enforce_ship_evidence` and does **not** rewrite an already-carried
`resolvedShipChoice`. Because **any later base movement invalidates** the carried
choice: stop, rebuild the candidate, re-run review and verify, and resolve again before any merge.
A stale ship choice does not cover new base movement. On conflict, stop with the conflicting
paths; conflict resolution is a new exact decision, never an automatic continuation.

### Step 4: Consume the Resolved Choice

In the execution phase, consume `resolvedShipChoice` without reopening either the outer outcome or
the ship level. The command already rendered any required native/fallback choice and carried the
returned authorization here.

L2 integrates **locally** with `merge --no-ff` and pushes the target branch. L3 integrates through
an MR/PR and schedules auto-merge when allowed. The returned L2/L3 choice is the merge/MR
confirmation; execute only its named source, target, and effects. If any of those values changed
since resolution, stop and resolve again instead of broadening the old authorization.

### Step 5: Execute Choice

#### Resolved choice: Finish at a ship level

Run the steps up to and including the chosen level. **Version bump runs first** (part of L0) so it
lands in the task commit.

Run `policy enforce --scope lang.git --json` once after resolving bump/effect decisions and before
writing Git-facing prose, whether or not `ship.versionBump.enabled`. Use that language for the
release/bump commit message and the MR/PR title and description. Trailers and conventional prefixes
such as `chore(release):` stay English; their human-readable text follows `lang.git`.
Engine-written task/checkpoint commit subjects remain out of scope.

**Version bump sub-procedure (only if `ship.versionBump.enabled`):**

```text
# Read current version from versionBump.file / field (e.g. package.json → .version)
# Parse as semver MAJOR.MINOR.PATCH; if it does not parse → stop, no git changes.
```

Use only `resolvedShipChoice.versionBumpDecision`. The proposal phase already suggested the bump
from the task `type` and folded the user's exact patch/minor/major choice into the ship action:

| task.type | suggested bump |
|-----------|----------------|
| `bugfix` / `debug` | patch |
| `feature` | minor |
| breaking change / large rework | major |

Write the new version back into the file. It will be included in the task commit below.

**L0 — bump + commit:**

```text
git add -A
```

Then commit the staged task and bumped version file:

```text
git commit -m "<task commit message>"
```

**L1 — L0 then push the task branch:**

```text
git push -u origin <feature-branch>
```

Final L1: `ship TASK-NNN --outcome keep --ship-level L1 --json` (`references/local-default-sync.md`).

If this (or any later push/MR-create step) fails, classify the failure per
`skills/using-git-worktrees/SKILL.md` §"Sandbox / network denial" before treating it as a genuine
git error — don't repeat that guidance here.

**L2 — L1 then merge into the default branch:**

The carried `resolvedShipChoice` already authorizes this exact source/target merge. Resolve the
common directory first:

```text
git rev-parse --git-common-dir
```

Derive `<literal-main-root>` from that result in memory. Then issue each release-branch operation
separately:

```text
git -C <literal-main-root> checkout <literal-default-branch>
```

Revalidate the exact remote target immediately before the merge. L2 never runs `ship create-mr`,
so there is no shipGate marker to fall back on — pass the carried base explicitly:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship validate-target TASK-NNN --authorized-base-sha <literal-resolvedShipChoice.authorizedBaseSha> --json
```

Read the local target SHA without moving it:

```text
git -C <literal-main-root> rev-parse <literal-default-branch>
```

Both returned target SHAs must equal `resolvedShipChoice.authorizedBaseSha`; otherwise stop and
resolve again. Do not pull, rebase, or otherwise move the base under the old authorization.
A fail-closed `remote-target-moved` payload means authorized base ≠ remote tip: **before merge**,
re-authorize (rebuild/review/verify); **if the provider already merged** this task's MR/PR,
proceed with `ship --outcome pr-merged` instead (engine still verifies merge proof).

```text
git -C <literal-main-root> merge --no-ff <literal-feature-branch>
```

```text
git -C <literal-main-root> push origin <literal-default-branch>
```

On a merge conflict, stop immediately: report the branch and conflicting files, leave the task at
`step=ship`, and make no further git changes. Do not auto-resolve.

Run `ship TASK-NNN --outcome merge-local` (primary scope: HEAD back on the task branch) before worktree cleanup; keep workspace on failure.

**L3 — L1 then integrate via an MR/PR (detect tool, auto-merge if allowed):**

```text
# Detect the platform tool from the origin remote
git remote get-url origin
# If the detected CLI is not installed → STOP with a clear message (no silent fallback).
```

Inspect the returned literal remote in memory: select `glab` for GitLab, `gh` for GitHub, and stop
for any unsupported host.

###### Pre-create-MR rule gate (level-agnostic — run before ANY `glab mr create` / `gh pr create`)

**This gate is keyed on the act of creating an MR/PR, not on the ship level.** Run it **before**
*every* path that creates an MR/PR — exact L3 auto-merge, an L3 whose auto-merge is blocked and
left open, and the exact open-PR choice — so any bump lands *inside* the MR/PR.

**Do not hand-run the `policy check` + `glab/gh` sequence.** The engine owns this gate now: call the
`ship create-mr` subcommand from the effect repo (task worktree for `executionScope=worktree`, or
the primary repo root for `executionScope=primary`). It re-checks verify-fresh (fail-closed even
under `--force`), always loads project effect executables from the control repo's
`.planning/effects`, uses that same effect repo as the effect payload `repoRoot`, fires the
`ship.step.before:create-mr` rule, and writes a `shipGate` marker on the task. **That marker is
mandatory:** `ship --outcome open-pr|pr-merged` refuses to record without it, so a host that skips
this step cannot reach `done`. This is host-agnostic enforcement — it does not depend on any host
faithfully reading this prose. On a successful create-MR for `primary` with a clean tip and no
pending host `ship-commit`, the engine returns HEAD to `project.defaultBranch`. If create-MR left
pending effect files (`bumpApplied`), stay on the task branch until `evidence ship-commit` lands,
then the engine returns HEAD to `project.defaultBranch`. Hard create-MR failures also restore HEAD
to the default branch; exit 4 `needs-confirmation` / `needs-decision` keep HEAD on the task branch
for retry.

`--ship-level` is passed through for the effect's information only; the gate fires regardless of its
value (L3, or any future level/option that creates an MR/PR).

First issue the engine-owned read-only proposal. It computes the task head and changed files, then
fingerprints the exact authorization envelope:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy propose --when ship.step.before:create-mr --task-id TASK-NNN --ship-choice create-mr --ship-level <literal-level> --authorized-base-sha <literal-authorized-base-sha> --remote <literal-remote> --target-branch <literal-default-branch> --json
```

Carry `proposalFingerprint` and the exact `effectDecisions` map from that response into the apply
call:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship create-mr TASK-NNN --ship-level <literal-level> --effect-decisions '<literal-effect-decisions-json>' --proposal-fingerprint <literal-proposal-fingerprint> --authorized-base-sha <literal-authorized-base-sha> --remote <literal-remote> --target-branch <literal-default-branch> --json
```

Do not supply or derive the changed-file authorization scope. `policy propose` and `ship create-mr`
both compute it from the authorized base and engine-resolved task head. `ship create-mr`
reconstructs the complete `authorizationEnvelope`; a fingerprint replayed for another task, head,
remote, target, base, level, choice, changed-file set, or policy snapshot is rejected.

Handle the engine's response:

- Pass the carried `resolvedShipChoice.effectDecisions` on the **first** call whenever a rule needs
  a segment:

  ```text
  <literal-axon-root>/scripts/axon-state.cmd --repo . policy propose --when ship.step.before:create-mr --task-id TASK-NNN --ship-choice create-mr --ship-level <literal-level> --authorized-base-sha <literal-authorized-base-sha> --remote <literal-remote> --target-branch <literal-default-branch> --effect-decisions '<literal-resolved-effect-decisions-json>' --json
  ```

  Then issue the matching apply call separately:

  ```text
  <literal-axon-root>/scripts/axon-state.cmd --repo . ship create-mr TASK-NNN --ship-level <literal-level> --effect-decisions '<literal-resolved-effect-decisions-json>' --proposal-fingerprint <literal-proposal-fingerprint-from-that-exact-proposal> --authorized-base-sha <literal-authorized-base-sha> --remote <literal-remote> --target-branch <literal-default-branch> --json
  ```

- `status: "needs-decision"` (exit 4) means an effect appeared or changed after resolution.
  **Stop and resolve again.** Do not open a second segment menu during execution and do not let
  the old ship authorization expand to the new effect scope.
- `"auto"` still only picks minor or patch, never major. A breaking/major release must have its
  major decision included in `resolvedShipChoice` before authorization.

  After the authorized apply call:
  The engine returns the exact `effectPaths` whose post-effect bytes it captured. Commit only
  those paths onto the feature branch and record the commit so a later `/ship` still sees the
  branch as fresh:

  ```text
  git rev-parse HEAD
  ```

  Stage exactly the literal paths returned in `effectPaths`; preserve the `--` separator and
  issue no broad `git add -A`:

  ```text
  git add -- <literal-effect-paths>
  ```

  Commit them onto the feature branch:

  ```text
  git commit -m "<lang.git release commit message>"
  ```

  Capture the generated SHA:

  ```text
  git rev-parse HEAD
  ```

  Capture the two SHA results in memory, then issue the evidence call separately:

  ```text
  <literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN ship-commit --pre <literal-pre-sha> --generated <literal-bump-sha>
  ```

<!-- axon-ref: references/effect-drift.md -->
  If `evidence … ship-commit` exits 3 (`rolled-back`) or 2 (`effect-drift-unrecoverable`), STOP and read `skills/finishing-a-development-branch/references/effect-drift.md` before doing anything else.

- `status: "block"` (exit 2): **STOP — do not create the MR/PR.** This gate is pre-merge, so a block
  prevents shipping (it is not advisory like `ship.l3`). No marker is written. Report and keep `step=ship`.
- `status: "ok"`: the gate fired and the marker is written. If the response has
  `bumpApplied: true`, the task worktree now must have a real diff and
  `contentAuthorized: false`; commit only its returned `effectPaths` on the feature branch and
  record `ship-commit`. The engine verifies the generated commit's exact paths and blobs, rejects
  any remaining/unexpected worktree content, then re-proposes and re-fingerprints the
  post-effect head before setting `contentAuthorized: true`. Do not push or create the MR before
  that succeeds. A repo with no
  `ship.step.before:create-mr` rule is a no-op bump but **still writes the marker** so the ship can
  proceed.

`ship create-mr` performs the initial exact remote-SHA comparison. After it returns `ok`, commit
and record every bump/effect change, then run the read-only target check **immediately before
MR/PR creation**.

First push the task branch **by name** so the bump commit reaches the remote. This applies to both
GitLab and GitHub. Name the branch explicitly: on `executionScope=primary` the engine has already
returned HEAD to the default branch, so any push of HEAD would publish the wrong commits:

```text
git push -u origin <literal-feature-branch>
```

Then run the read-only target check:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship validate-target TASK-NNN --json
```

This must be after the bump commit plus `ship-commit` evidence and immediately before the one
provider-create command. GitLab (`<literal-project>` = remote `group/repo`, never the cwd's):

```text
glab mr create --repo <literal-project> --head <literal-project> --source-branch <literal-feature-branch> --target-branch <literal-default-branch> --title "<literal-title>" --description-file <literal-description-path> --yes
```

Title in `lang.git`; description (plus host PR attribution) in a scratch file first. Never
`--fill`/`-f`/`--push`: glab pushes **current HEAD** (the default branch on `primary`), rejected.

For GitHub, issue only:

```text
gh pr create --base <literal-default-branch> --head <literal-feature-branch> --title "<literal-title>" --body-file <literal-description-path>
```

Read the provider command's returned numeric ID or canonical URL in memory. **Immediately after
provider creation**, before any merge/scheduling attempt, bind that exact identity and the
published task head into AXON:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-NNN --outcome open-pr --pr-ref <literal-provider-url-or-numeric-id> --json
```

This state call queries the configured provider itself and stores its canonical URL/repository/ID.
If it cannot bind the exact provider record and head, stop; do not attempt the merge.

Revalidate the same remote target immediately before auto-merge. This read-only call fails with
`needs-confirmation` if it differs from `authorizedBaseSha`:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship validate-target TASK-NNN --json
```

The exact L3 choice already authorizes scheduling auto-merge; do not ask again. For GitLab:

```text
glab mr merge <literal-feature-branch> --repo <literal-project> --yes --auto-merge
```

For GitHub:

```text
gh pr merge --merge --auto
```

If the CLI flag is unsupported, or the repository is not configured for auto-merge, warn and fall
back to the corresponding plain merge call; do not silently change provider. GitLab fallback:

```text
glab mr merge <literal-feature-branch> --repo <literal-project> --yes
```

GitHub fallback:

```text
gh pr merge --merge
```

<!-- axon-ref: references/merge-proof.md -->
Do not query the provider in the host or infer merged state from target movement: the engine verifies the exact recorded MR/PR via the call below (fields it reads: `skills/finishing-a-development-branch/references/merge-proof.md`).

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-NNN --outcome pr-merged --json
```

`--auto-merge` / `--auto` return immediately after *scheduling* the merge — they do
not mean the merge has happened yet. Treat the command's immediate return the same as any other
not-yet-merged case: if the MR/PR is not yet actually merged (CI pending, approval required,
conflict, or merge scheduled and waiting on pipeline), **do not force and do not wait here**:
leave the MR/PR open, report its URL and status (e.g. "merge scheduled, waiting on pipeline"),
and keep `step=ship`. Keep the feature branch and worktree; the engine returns the main checkout to default. The user re-runs `/axon:ship` later to confirm once the scheduled merge has
actually completed (`commands/ship.md` already handles "existing prRef, verify whether it
merged").

Worktree cleanup (Step 6) applies to L2, and to L3 only once the MR/PR has actually merged;
L0/L1 and an open L3 MR/PR keep the branch/worktree for later integration.

<!-- axon-ref: references/local-default-sync.md -->
`ship --outcome pr-merged` owns local-default sync (fetch + fast-forward, `ship-l3-debt` on failure; never stash/reset; no host-side pull after): `skills/finishing-a-development-branch/references/local-default-sync.md`.

##### Post-merge rule gate (L3 + merged-to-default only)

**Fires automatically — this is engine behavior, not an instructed step.** Applies **only** when
an L3 MR/PR has actually merged into `<defaultBranch>`, and **never** for L0/L1/L2, an open MR/PR,
keep, or discard. This is **distinct** from the pre-create gate above: `ship.step.before:create-mr`
fires before the MR/PR (pre-merge, a block stops the ship), while `ship.l3` fires after the merge
(advisory — it cannot un-merge the branch).

`ship --outcome pr-merged` is the only outcome that can ever record an authoritative
merged-to-default proof (`merge-local`/L2 never does), so the engine fires the `ship.l3` event
itself, inside that same CLI call, the moment the merge becomes authoritative — consulting the
project's generic rule engine for any rule registered on `ship.l3` (see `axon:rule`) — on every
route that reaches it: the in-run merge, a scheduled auto-merge landing after the run ended, a
fresh session confirming an existing `prRef`, or `/axon:orchestrate --until ship`. There is no
separate call to make and no changed-file list to compute by hand.

Before project rules run, that same post-merge attempt performs the engine-owned local-default
sync above. `ship-l3-debt retry` repeats the core sync first, then runs project effects, so a local
sync failure and a rule/effect failure share one visible, retryable post-merge recovery path.

<!-- axon-ref: references/post-merge-debt.md -->
If the post-merge gate does not complete cleanly (`ship-l3-debt`, doctor error, create-mr refusal), follow `skills/finishing-a-development-branch/references/post-merge-debt.md`.

<!-- axon-ref: references/open-pr-and-keep.md -->
Push-and-create-PR (runs the same pre-create-MR gate, no glab `--fill`) and keep-as-is choices: `skills/finishing-a-development-branch/references/open-pr-and-keep.md`.

#### Resolved choice: Discard

The Step 0 choice already previewed the exact branch, commit list, and owned worktree deletion.
Its returned selection is the destructive confirmation. Do not ask for a second typed `discard`.
Execute only when `resolvedShipChoice.authorizationSource` is valid and the branch/commit/path
still match; otherwise stop and resolve a new exact choice.

```text
git rev-parse --git-common-dir
```

Derive the literal main root in memory and set that as the tool working directory. Then clean up
the worktree (Step 6), followed by the separately approved force-delete:

```text
git branch -D <literal-feature-branch>
```

### Step 6: Cleanup Workspace

L2: merge-local recorded successfully.

**Only runs for exact L2, L3 once its MR/PR has merged, and discard.** L0/L1, an open L3 MR/PR,
the explicit open-PR choice, and keep always preserve the worktree.

```text
git rev-parse --git-dir
```

```text
git rev-parse --git-common-dir
```

```text
git rev-parse --show-toplevel
```

Compare the canonical literal results in memory. **If the Git dir equals the common dir:** normal
repo, no worktree to clean up. Done.

**If worktree path is under `.worktrees/` or `worktrees/`:** AXON Kit created this worktree — we own cleanup.

Inspect `git status --porcelain` before removal. A clean AXON-owned worktree may be removed as the
routine cleanup already named by `resolvedShipChoice`; do not ask again. A dirty worktree removal
requires a new exact destructive confirmation previewing every dirty path (the earlier choice did not
authorize deleting uncommitted content). If declined, keep the worktree and report its path.
Remove only once effect `artifacts` yield an `artifactManifest`; on `artifact-preservation-failed`
keep and retry. Never rerun effects on primary.

```text
git -C <literal-worktree-path> status --porcelain
```

```text
git -C <literal-main-root> worktree remove <literal-worktree-path>
```

Self-heal stale registrations:

```text
git -C <literal-main-root> worktree prune
```

**Otherwise:** The host harness owns this workspace. Do NOT remove it; use its workspace-exit tool if any, else leave it.

## Quick Reference

| Exact choice | Version bump | Merge | Push | Keep Worktree | Cleanup Branch |
|--------------|--------------|-------|------|---------------|----------------|
| Finish L0 | if enabled | - | - | yes | - |
| Finish L1 | if enabled | - | branch | yes | - |
| Finish L2 | if enabled | `--no-ff` into defaultBranch | branch + defaultBranch | - | yes |
| Finish L3 | if enabled | MR/PR into defaultBranch (auto-merge if allowed) | branch + MR/PR | until merged | when merged |
| Open PR | - | - | yes | yes | - |
| Keep as-is | - | - | - | yes | - |
| Discard | - | - | - | - | yes (force) |

<!-- axon-ref: references/common-mistakes.md -->
Common mistakes (`glab --fill`, open-PR cleanup, removal order): `skills/finishing-a-development-branch/references/common-mistakes.md`.

## Red Flags

**Never:**
- Proceed with failing tests
- Merge without verifying tests on result
- Delete work without an exact destructive choice
- Force-push unrequested
- Remove a worktree before confirming merge success
- Clean up worktrees you didn't create
- Run `git worktree remove` from inside it

**Always:**
- Verify tests before offering options
- Detect environment before presenting menu
- Present one flattened exact-action choice
- Carry the exact destructive authorization for discard
- Clean up only for merged L2/L3 or discard
- Use a literal main-root `git -C` call for worktree removal
- Run `git worktree prune` after removal
