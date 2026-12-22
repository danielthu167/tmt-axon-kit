---
name: ship
description: Use to verify and finish a reviewed TMT task by merge, pull request, keep, or discard decision
user-invocable: false
---

# Ship

Resolve the plugin root two levels above this file. Read `commands/ship.md` completely and follow it
with the user's arguments. Load referenced skills from `skills/`. Before invoking the engine, set
`CLAUDE_PLUGIN_ROOT` to the plugin root.

Finishing supports per-repo ship config (`<repo-root>/.planning/config.json` → `ship`) and tiered
ship levels: **L0** version bump + commit, **L1** + push the task branch, **L2** + `--no-ff` merge
into the repo's `defaultBranch` (e.g. `beta`) + push, **L3** + open an MR/PR into `defaultBranch`
(tool auto-detected from the remote: `glab`/`gh`) and auto-merge if the platform allows. Version bump (when enabled) updates the
configured file (e.g. `package.json`) using a semver level suggested from the task type and confirmed
by the user. See `skills/finishing-a-development-branch/SKILL.md`.

If any push/MR-create step fails, classify the failure per `skills/using-git-worktrees/SKILL.md`
§"Sandbox / network denial" (sandbox_denied / network / genuine) before reacting — don't repeat
that guidance here.
