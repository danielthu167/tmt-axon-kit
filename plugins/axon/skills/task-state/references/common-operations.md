# task-state — common operations
Loaded on demand from skills/task-state/SKILL.md.

## Common operations

This catalog is non-executable syntax. Resolve every placeholder and selected option to a literal
in memory, then issue each chosen row as one separate bare tool call:

**Create**

- `<literal-axon-root>/scripts/axon-state.cmd --repo . create --title "<literal-title>" --context <literal-context-id> --type feature --preset full`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . create --title "<literal-title>" --slug "<literal-slug>" --context <literal-context-id> --type feature --preset full`

The task branch takes its `{slug}` from the title. When the title is too long to slugify without
cutting mid-thought, `create` **fails** instead of shipping a branch named after half a sentence;
pass `--slug` with 2-4 English words naming the **outcome**, kebab-case, max 32 characters. An
explicit slug is normalized but never truncated, so one that is too long is refused rather than cut.
The `create` error message states this rule, which is what makes it reach every host.

**List/show/select**

- `<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --context <literal-context-id> <literal-task-and-filter-arguments>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . list --context <literal-context-id> <literal-selected-list-flags>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . status --context <literal-context-id> <literal-task-or-all-and-flags>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . continue --context <literal-context-id> <literal-task-and-resume-context-flags>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . resolve --context <literal-context-id> <literal-task-and-filter-arguments>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . show TASK-001`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . select TASK-001 --context <literal-context-id>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . next --context <literal-context-id> <literal-select-flag-if-any>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . report --context <literal-context-id> <literal-all-and-json-flags-if-any>`

**Metadata**

- `<literal-axon-root>/scripts/axon-state.cmd --repo . update TASK-001 --owner minh --file-scope "src/**"`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . update TASK-001 --attach "public/policy.pdf"` —
  declares exact dirty paths as the task's own (`attachedPaths`, also added to `fileScope`;
  refused when another open task has attached the path, or has started and holds it in its
  `fileScope`) so `execution-guard` keeps it inline;
  `--detach` removes them.
- `--link-to "<repo>|<taskId>|<direction>[|contract][|gates:…]"` — upserts by `(repo, taskId)`
  and mirrors the reverse (`mirrored: true`) onto the peer. `list --json` and `session-brief`
  carry `peers`; `crossRepo.downstreamPeers` lists open downstream peers. `gates:` is
  semicolon-separated `peerPredicate→localStep` pairs (default when omitted on `downstream`:
  `spec→plan;plan→executing;ship→ship`). A present `gates:` map **replaces** the whole default
  set (no merge). Predicates: `spec`/`plan` = approval ∪ step-reached ∪ completed; `ship` =
  step∈{ship,done} ∪ completed; `completed` = status only. See `commands/task.md`.

**Lifecycle**

- `<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-001 --to discuss`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-001 --to plan`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-001 --to ready`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-001 --to executing`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-001 --to review`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-001 --to ship`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . pause TASK-001`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . block TASK-001 --reason "<literal-reason>"`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . resume TASK-001 --context <literal-context-id>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . note TASK-001 "<literal-note>" --by <literal-id>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . log TASK-001 <literal-limit-and-json-flags-if-any>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . history TASK-001 <literal-full-and-json-flags-if-any>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-001 --gate scope --decision approved --by <literal-id>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . progress TASK-001 --subtask-id S1 --status completed --commit <literal-sha>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . lease TASK-001 acquire --holder <literal-context-id> --context <literal-context-id> --scope worktree`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . run TASK-001 start --budget balanced --max-attempts 3 --timeout-minutes 45`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . run TASK-001 attempt`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . run TASK-001 stop --reason completed`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . fail TASK-001 --reason "<literal-reason>" <literal-blocked-flag-if-any>`

**Terminal outcomes**

- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-001 --outcome merge-local`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-001 --outcome open-pr --pr-ref <literal-url-or-number>`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-001 --outcome pr-merged`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship reconcile-head TASK-001 --after-rebase|--after-base-merge` —
  TASK-183: recovers a task whose branch was rebased and force-pushed *after* `ship create-mr`
  already stamped the `shipGate` marker (a provider-side merge conflict forces this, changing every
  commit's SHA), leaving `ship --outcome pr-merged` permanently refusing with
  `published-task-result-moved` even though the reviewed content did merge. Re-stamps
  `finalTaskHeadSha`/`authorizedBaseSha` to the new head only after independently proving the
  provider confirms that exact new head merged, the merge range is a linear rebase (no merge
  commits), and the full content diff is byte-identical to what `create-mr` captured.
  `--after-base-merge` (TASK-431) instead accepts exactly one merge-from-base commit at the tip
  (first parent = gated tip, second parent contained in the new base and containing the gated base) and diffs from that second
  parent. Both modes accept a gated path the base now owns only if its entry is identical at the
  new base (and base side) and head (TASK-453/543), else `reconcile-head-inherited-path-mismatch`;
  there is no confirm flag. Pass exactly one flag; blobs are read from the head commit. On a `primary` task the
  `primary_gated_tip_mismatch` issue carries `recovery` with the exact command and flag when the
  branch shape fits one (TASK-501/502); run it once the provider merged. Never loosens
  the default exact-SHA check every other ship path relies on. See `docs/vi/05-commands.md` for the
  full precondition list.
- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-001 --outcome keep` (non-terminal:
  task stays at `step=ship`)
- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-001 --outcome no-code --reason "<literal-reason>"`
  (completes a task that carries no code change, e.g. `.planning`-only work; fails closed on any
  unmerged/uncommitted code or an MR/PR gate)
- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-001 --outcome discard`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . cancel TASK-001 --reason "<literal-reason>"`
- `<literal-axon-root>/scripts/axon-state.cmd --repo . archive TASK-001`

`merge-local` is not a caller assertion: before completion the engine proves
the exact reviewed task head is integrated by the authorized pushed `--no-ff`
merge and persists `localMergeProof`. External MR/PR outcomes similarly bind
the provider target branch and canonical fetch/push remote identity.

**Integrity**

**Post-handoff checkout completion**

- `<literal-axon-root>/scripts/axon-state.cmd --repo . policy seed-defaults` — idempotent existing-project backfill; preserves opt-out/custom rules.
- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship complete TASK-001 --ship-level L1 --json` — retry checkout cleanup with the original level, without MR creation or release effects.
- `<literal-axon-root>/scripts/axon-state.cmd --repo . ship complete --branch <literal-feature-branch> --head-sha <literal-published-sha> --ship-level L3 --pr-ref <literal-provider-ref> --json` — standalone/MR-only verified handoff; omit the provider reference for L1 keep.

Init seeds `ship-default-checkout-v1` once at `ship.after:complete`. Removing the rule opts out
persistently. Completion reports actual integration separately from local synchronization;
open MRs stay unmerged. It preserves feature branches/worktrees and refuses unsafe checkout
states. Successful unchanged retries reuse the stored result. L3 core failures still use
`ship-l3-debt retry` before release effects.

- `<literal-axon-root>/scripts/axon-state.cmd --repo . validate`

