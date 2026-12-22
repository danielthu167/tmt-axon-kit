# task-state — sandbox errors
Loaded on demand from skills/task-state/SKILL.md.

## Sandbox / tool-not-available error handling

When a command is blocked by the sandbox or unavailable, the agent must not stop silently,
retry blind, or treat it as a genuine logic error.

**Detection — classify before acting:**

| Exit code / symptom | Cause |
|---|---|
| 126 / "Permission denied" | Sandbox block (tool exists but is not trusted) |
| 127 / "command not found" | Tool not installed |
| Hang / no stdout after start | Waiting for TTY input — use `--yes`/`--no-input`/`--non-interactive` |
| Network error in stderr | Outbound network access denied in sandbox |

**Per-tool fallback:**

- **`axon-state.cmd` blocked (exit 126 / "permission denied"):** the file is usually already
  executable — this is the sandbox's path-exec rule, typically on a versioned plugin-cache path.
  Do not request broader permissions first. Climb this ladder, one retry per rung, and say
  which rung worked: (1) the host's stable bundle path
  (`~/.axon/<host>/axon/scripts/axon-state.cmd`) when it exists and is not the path that just
  failed; (2) `bash <literal-shim> …`. On Cursor skip rung 1 — the bash wrap is its first
  move (`platforms/cursor/sandbox-behavior.md`). If the last rung fails, report the exact error
  and stop.

- **`glab` / `gh` blocked:** Do not retry. Report the exact error to the user. Provide the
  equivalent manual command they can run in their own terminal. Continue the workflow using
  `--outcome keep` or `--outcome open-pr` as appropriate; the MR/PR step becomes a manual
  action item. Example message:
  ```
  ⚠️ `glab mr merge` was blocked by the sandbox.
  Please run manually: glab mr merge <branch> --yes --auto-merge
  Continuing with outcome=open-pr to record the MR link.
  ```

- **`git push` blocked:** Stop the push step. Keep the branch and report the branch name.
  Leave `step=ship`. Do not attempt a force-push.

- **Read-only tool blocked (e.g. `rg`, `cat`):** Try an equivalent tool (`grep` for `rg`,
  or read the file directly via the agent's file-read capability).

**This rule applies on all six supported hosts.** Claude Code's `pre-tool-use` hook auto-approves
the state CLI and read-only commands, but network-denied tools (`glab`, `gh`) can still be
blocked on any host. The detection and fallback pattern is the same regardless of host.
See `platforms/codex/sandbox-behavior.md` for the Codex-specific trust setup that prevents
most sandbox blocks in normal workflow operation.

