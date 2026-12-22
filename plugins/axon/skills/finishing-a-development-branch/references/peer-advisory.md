# finishing-a-development-branch — cross-repo peer advisory
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

**Cross-repo peer advisory (read-only, resolved before the choice below).** When the task being
shipped has a non-empty `links[]` (check the already-loaded task record, or `show TASK-NNN`), run
`<literal-axon-root>/scripts/axon-state.cmd --repo . link show TASK-NNN --json` and fold any entry
with `peerOpen:true` or `scopeStale:true` into the preview shown before the ship confirmation
below, as a plain informational line per link (peer repo/task id, which flag(s) fired). This is
advisory only — it never blocks, never adds a second confirmation, and is never asked about; it
simply rides along in the same preview text as everything else in this step. When `links[]` is
empty, skip the call entirely and say nothing — matching the gateway invariant the peer gate
itself follows (`commands/task.md`'s Conditional peer gate).

