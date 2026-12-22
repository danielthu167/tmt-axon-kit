# task-state — setup and types
Loaded on demand from skills/task-state/SKILL.md.

## Adding a new task type or preset

`TYPES` and `PRESETS` are hardcoded sets, single source of truth at
`plugins/axon/scripts/axon_state/core.py:15-16`. To add a new task type or preset, edit those two
sets directly — there is no config-driven extension point (a project's `.planning/config.json`
cannot declare additional types/presets). No other file needs to change for the enum itself; command
help text (`--type`/`--preset choices=...` in `task_state.py`) reads from the same constants.

## Initialize and migrate

```text
<literal-axon-root>/scripts/axon-state.cmd --repo <literal-workspace-root> init --base-branch <literal-base-branch>
```

This default creates `<workspace-root>/.planning` and registers the workspace for every linked
worktree. To use a dedicated control worktree, the user must explicitly request
`/project init --control-path <path>`; setup then runs this same command with `--repo <path>`.
Initialization is idempotent. If legacy `.planning/STATE.md` exists and schema v2 does not, it
migrates the old pipeline to `TASK-001`, copies the current spec/plan when available, and renames
the legacy file to `STATE.v1.md`.

