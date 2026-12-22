# finishing-a-development-branch — post-merge debt recovery
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

**If it could not complete cleanly** — a rule blocks, an effect times out or raises, or anything
short of `ok` — the ship itself still completes (the task is already terminal; a release-effect
failure can never revert that), and the engine records a **`ship-l3-debt`** entry instead of
dropping the failure silently:

- `ship --outcome pr-merged` prints one non-fatal JSON line to stderr naming the debt id when this
  happens.
- `doctor` reports it as an `error`-severity issue (`ship_l3_debt_open`), naming the task(s) and
  oldest age.
- Every subsequent `ship create-mr` (any task, project-wide) refuses with `ship-l3-debt-open`
  until it is cleared — this is unconditional engine behavior, not something a project has to
  configure into a rule.

Resolve it before the next L3 ship:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship-l3-debt list --json
```

then, once the underlying rule/effect is fixed (re-authorize it first if its script content
changed — see `axon:rule`), re-attempt it:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship-l3-debt retry <literal-debt-id>
```

If the debt came from a two-phase effect (e.g. a bump-segment decision) answering `warn` with a
`proposedSegment` instead of completing, feed the confirmed decision back through the same verb
rather than guessing a resolution:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship-l3-debt retry <literal-debt-id> --decision '{"segment":"minor"}'
```

or, if the release step was handled by hand and no re-attempt is needed:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . ship-l3-debt resolve <literal-debt-id> --reason "<literal-reason>"
```

The underlying policy call (`policy check --when ship.l3 --task-id TASK-NNN`) still exists and
routes through the same engine logic `ship-l3-debt retry` does — useful for direct debugging, not
a step to run routinely. The two are not quite interchangeable: the manual CLI call's
`authoredChangedFiles` comes from whatever `--changed` the caller typed (no separate authored-only
list), while the auto-fire/retry path always computes both `changedFiles` and
`authoredChangedFiles` from the task's own `shipGate` marker, so a rule matching on the
authored-only set can answer differently between the two. The rule engine itself is unchanged and
data-driven: project-local effects live in
`.planning/effects/<name>.py` and are **trusted code** (same trust level as a git hook — not
sandboxed). Adding or changing a rule never requires editing this skill.

