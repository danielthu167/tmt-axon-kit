# finishing-a-development-branch — base direction
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

Two unequal default-branch SHAs are **not yet** base movement. Find the direction first.

- From the engine: the `remote-target-moved` payload carries `direction`.
- By hand (after fetching the target): `git merge-base --is-ancestor <a> <b>` exits 0 when `<a>` is
  an ancestor of `<b>`. Run it both ways, one bare call each.

| `direction` | Meaning | What to do |
| --- | --- | --- |
| `remote-ahead` | Authorized base is an ancestor of the remote tip. | Real base movement: the base-movement confirmation, rebuild, review and verify path applies. |
| `local-ahead` | Remote tip is an ancestor of the authorized base: usually unpushed commits on the local default branch (rarely a rewound remote). | Not base movement. Never propose a rebase onto the remote (it is a no-op). Stop and report those commits; pushing the default branch is a separate high-impact decision for the user. |
| `diverged` | Neither is an ancestor of the other. | Stop and report both tips. Never resolve it automatically. |
| `unknown` | A commit is missing from the local object database, or the clone is shallow. | Fetch the target, then classify again. Do not guess. |

The gate stays closed in every case; only the diagnosis and the next step differ.
