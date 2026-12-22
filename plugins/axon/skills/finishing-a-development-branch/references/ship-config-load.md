# finishing-a-development-branch — ship config load procedure
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

**Load procedure:**
1. Resolve repo root with `git rev-parse --show-toplevel` (or the common-dir logic in Step 2).
2. Read `<repo-root>/.planning/config.json`.
   - **Missing file or missing `ship` section** → defaults: no version bump, `defaultLevel=L1`.
   - **Invalid JSON** → stop with an error and make **no** git changes.
3. Resolve `defaultBranch` via the canonical procedure above (not from `ship.defaultBranch`).

`defaultLevel` seeds the recommended exact finish choice in Step 0; `versionBump` drives the bump
sub-procedure in Step 5; the canonical `project.defaultBranch` is the L2 merge target.

**Examples:**

A web app and its API — release on `beta`, bump `package.json`:

```json
{ "ship": { "defaultBranch": "beta", "versionBump": { "enabled": true, "file": "package.json", "field": "version" }, "defaultLevel": "L1" } }
```

A repository without a version file — no version bump (legacy behavior):

```json
{ "ship": { "versionBump": { "enabled": false } } }
```

