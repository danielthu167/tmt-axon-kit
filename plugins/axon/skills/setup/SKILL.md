---
name: setup
description: Use to initialize, migrate, or repair the axon multi-task .planning workspace; defaults to the current workspace and supports an optional dedicated control worktree
user-invocable: false
---

# Setup

Initialize the schema-v2 multi-task workspace. Use `axon:task-state`; do not seed or
edit legacy `STATE.md` manually.

Init/re-init seeds `ship-default-checkout-v1` at `ship.after:complete` with the built-in
`axon-sync-default-checkout` once. It preserves customized/disabled rules and records a migration
marker, so removing the rule is a persistent opt-out. Existing projects use `policy seed-defaults`
for safe backfill. This adds post-handoff checkout return/fast-forward only; it does not run before
ship, merge an open feature branch, or enable the experimental Arduino gate.

## Location rule

- Default `/axon:project init`: store state at `<current-workspace>/.planning`.
- Only when the user explicitly passes `--control-path <path>`: create or reuse a dedicated
  `tmt/control` worktree there and store `.planning` in that worktree.
- Never invent an external path or move existing state without explicit approval.

## Resolved input contract

When called by `/axon:project init`, consume `resolvedSyncMode` without asking again, together with
its resolved remote URL, `remoteInitializationAuthorization` (for remote mode), control path, and
`resolvedBaseBranch`. An explicit `--sync` was already resolved
by the command and must not trigger another local/remote question here. If this skill is invoked
directly without `resolvedSyncMode`, it owns one local-vs-remote choice and returns that resolved
value to the rest of setup; no downstream step restates it. Do not ask "personal or team"; that is
not a storage mode.

Remote mode must carry the command's one exact external-write authorization naming the URL,
planning path, fetch/rebase, commit, and push. Consume it without a second generic confirmation.
If it is absent or any named value changed, return `needs-confirmation` to the owning command and
make no mutation.

## Steps

1. Confirm the current directory is inside a Git repository and identify its root as
   `<workspace-root>`. Determine the current branch.
   - **Crucial Rule:** The AI must explicitly display the current open branch (current branch) to the user.
   - When `/axon:project init` supplied `resolvedBaseBranch`, consume it and do not ask again.
   - On direct skill invocation only, ask one branch choice:
     "Bạn có muốn đặt <current_branch> làm default branch (nhánh chính) của dự án không?".
     If declined, resolve the replacement branch in that same choice flow.
2. **Default (no `--control-path`):** initialize directly in the workspace using the confirmed base branch:

   Resolve the stable AXON root, workspace root, and confirmed branch to literals in memory, then
   issue one bare tool call:

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo <literal-workspace-root> init --base-branch <literal-base-branch>
   ```

   This creates `<workspace-root>/.planning` and registers `<workspace-root>` as the state root for
   linked worktrees.
3. **Optional (`--control-path <path>` only):** create or reuse branch `tmt/control` at the exact
   requested path, then initialize there:

   Resolve every placeholder to a literal in memory. For a new control branch, issue:

   ```text
   git worktree add -b tmt/control <literal-control-path> HEAD
   ```

   To reuse the existing control branch instead, issue:

   ```text
   git worktree add <literal-control-path> tmt/control
   ```

   Issue exactly one of those alternatives, followed by the initialization call as a separate bare
   tool call.

   The first two lines are mutually exclusive: use the first for initial setup or the second when
   the branch already exists. After that call succeeds, issue initialization separately:

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo <literal-control-path> init --base-branch <literal-base-branch>
   ```

   Never delete, replace, or choose an existing worktree automatically.
4. In either mode, create/repair `.planning/{tasks,archive,codebase,research,project,journal,runtime}`,
   `.planning/state.json`, and migrate a legacy `.planning/STATE.md` to `TASK-001`. The `journal/`
   directory holds the human-readable project journal; `doctor --fix` backfills a missing per-task
   `journal.md`.
5. Ensure `.planning/runtime/` is ignored without ignoring the rest of `.planning/`.
6. Print the exact workspace, control root, planning root, state path, and storage mode returned by
   the CLI. The user must never have to guess where state lives.
7. **`.planning` is its own git repo (local by default, optionally synced to a remote).** `init`
   bootstraps it (`git init` inside `.planning`) and adds `/.planning/` to the **workspace repo's
   `.git/info/exclude`** — both idempotent. This
   keeps planning history fully separate from the code repo without touching the code repo's tracked
   `.gitignore`. The init output reports `planningRepo`, `planningRepoCreated`, and `excludeApplied`.
   - Use the carried `resolvedSyncMode`. If this skill was invoked directly, resolve local vs
     remote once under the input contract above: "Bạn muốn `.planning` chỉ lưu trên máy này hay
     đồng bộ qua Git remote?" — do not ask "personal or team".
     - **Local** (default): planning history lives only on this machine (no remote backup).
     - **Remote** (`init --sync remote --remote <git-url>`): the engine fetches + rebases onto
       `origin/main` before each mutation and pushes after committing (never force-push). Remote
       sync requires auto-commit on. The URL lives in `.planning/.git/config` (not `config.json`);
       the shared branch is always `main`. Onboarding stops (does not overwrite) if the remote has a
       non-AXON `main` or diverged history; the engine never resolves a conflict itself.
   - **If init returns `gitignoreCleanupNeeded: true`** (the code repo's tracked `.gitignore` still
     lists `/.planning/`): this is the old coupling. **Propose** removing that line from the code
     repo's `.gitignore` so the code repo no longer references planning at all. This edits the **code
     repo** — confirm with the user first and let them commit it; never auto-commit the code repo.
   - **Inform once:** auto-commit of each completed command step into `.planning` is enabled by
     default for new projects. Offer `axon-state.cmd --repo <root> config-git --auto-commit off`
     only when the user wants to disable it; re-enable with `--auto-commit on`. See the Auto-sync
     rule in `axon:interaction-contract`.
8. Commit control-plane initialization into the `.planning/` planning repo only when the user has
   authorized normal project setup. Never force-push.
9. Validate from the current workspace:

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo <literal-workspace-root> validate
   ```

10. Report existing open tasks. If none exist, suggest
    `/axon:task new "<work-description>"`; otherwise suggest `/axon:tasks`.

The CLI registers the chosen root in Git's common directory, so linked task worktrees resolve the
same state location.

## Safety

- Idempotent: never reset existing tasks.
- Default state location is visible at `<workspace-root>/.planning`.
- Runtime locks/leases/reports are never committed.
- Worker task branches do not write `.planning/`.
- Do not delete legacy `STATE.v1.md`; it is migration evidence.
