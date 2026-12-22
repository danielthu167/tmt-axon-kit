# finishing-a-development-branch — ship config schema
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

Each repo may declare ship behavior in `<repo-root>/.planning/config.json`. This file is per-repo
(holds config for multiple commands over time); ship reads only the `ship` key:

```jsonc
{
  "ship": {
    "defaultBranch": "beta",        // legacy migration candidate; confirm and persist to project.defaultBranch before canonical use
    "versionBump": {
      "enabled": true,              // false/absent → no version bump
      "file": "package.json",       // path relative to repo root
      "field": "version"            // dotted path to the version field
    },
    "defaultLevel": "L1"            // "L0" | "L1" | "L2" | "L3"; absent → "L1"
  }
}
```

