---
description: "Initialize, inspect, configure, validate, or map the TMT project workspace"
argument-hint: "<init|info|configure|config|doctor|compact|map|link|update> [options]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before `configure` or `map` reads the project, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Invoke `axon:task-state` and follow `axon:interaction-contract`. Parse **$ARGUMENTS**.
For local routine changes, explicit invocation or returned configuration choice authorizes `init`,
`configure`, `map`, and safe deterministic `doctor --fix`; show an informational preview
and proceed without a generic confirm. `info` is read-only. Credentials, remote sync/network
writes, linked-peer writes, and destructive worktree/branch deletion retain mandatory
confirmation. End every subcommand with the next-action menu.

## `init`

Init/re-init seeds the supported post-handoff rule `ship-default-checkout-v1` once, preserving
custom policy and disabled rules. Existing projects can backfill with
`<literal-axon-root>/scripts/axon-state.cmd --repo . policy seed-defaults`.
Its migration marker makes deleting the seeded rule a persistent opt-out. The built-in
`axon-sync-default-checkout` runs only at verified `ship.after:complete`, uses the configured
default/remote, and never integrates an open MR or activates experimental gates.

Resolve the init choices below, then invoke `axon:setup` with those resolved values and follow it
fully. This initializes, migrates, or repairs the multi-task control plane; it does not create a
task or write implementation code.

Syntax:

```text
/axon:project init [--control-path <path>] [--sync local|remote] [--remote <git-url>]
```

Without `--control-path`, create `.planning` directly in the current Git workspace. Only the
explicit option may create/use a dedicated `tmt/control` worktree.

Resolve planning storage once in this command and pass it to setup as `resolvedSyncMode`.
An **explicit `--sync` skips the sync-mode question**: `--sync local` resolves local immediately;
`--sync remote --remote <git-url>` resolves the mode and URL immediately, but it does not authorize
the network write. If `--sync` is absent, ask one
local-vs-remote question before initialization:
"Bạn muốn `.planning` chỉ lưu trên máy này hay đồng bộ qua Git remote?" The returned selection
sets `resolvedSyncMode`; when remote is selected, resolve its Git URL in the same command layer.
Invoke `axon:setup` with `resolvedSyncMode`, the resolved remote URL (if any), control path, and
base branch. Setup must consume those values without asking the sync mode again.

For remote mode, **remote initialization always requires one exact external-write confirmation.** Preview the
canonical remote URL, planning repository path, fetch/rebase, initial commit, and push. An
**explicit `--sync remote` does not bypass** this boundary; flags resolve fields but cannot consent
to credentials/network writes. Store the result as `remoteInitializationAuthorization`. The
returned confirmation is carried into setup, which consumes it for those exact effects and does
not ask a second generic confirmation. Local initialization has no such external-write question.

- **Local** (default): auto-commit locally, no fetch/push.
- **Remote**: requires a Git URL (`--remote <git-url>`); the engine fetches and rebases onto
  `origin/main` before each mutation, auto-commits, then pushes — never force-push. Remote works for
  a personal backup **or** a shared team planning repo; the engine does not distinguish the two. Do
  not ask "personal or team"; the only question is local vs remote. The engine never resolves a
  conflict itself — on a rebase conflict it stops and lists the files for the user to resolve.

After validation, print open tasks. Suggest `/axon:task new "<work-description>"` when empty, otherwise
suggest `/axon:tasks`.

## `info`

Run state CLI `preflight`. If uninitialized, still show the paths with
`Storage mode: not initialized`, then ask whether to run `/axon:project init`. Otherwise
show:

```text
Workspace:     <current git workspace>
Control root:  <resolved state root>
Planning root: <control-root>/.planning
State:         <control-root>/.planning/state.json
Storage mode:  workspace | control-worktree
```

Also print the global focus task when available. This command is read-only.

## `map`

Syntax:

```text
/axon:project map [--focus tech|arch|quality|concerns]
```

Invoke `axon:task-state` and run canonical preflight. If uninitialized, show the exact path
and ask whether to initialize; on approval run setup, rerun preflight, then continue mapping.

**Cloud.** Before dispatching mappers, run `cloud get --host <id> --gate --json` yourself, with `<id>` this host's AXON id (literal, e.g. `codex`; not a hostname), and print the `warning`. `local` → print `line` only when it is not empty (mode `off` prints nothing) and continue below. `stop` → print `reason` and stop. Do not load any skill for `local` or `stop`. `cloud` → only now follow `axon:cloud-dispatch` Dispatch (§ Gate already run above) with kind `explore` and use its result in place of local mapping. If the call fails under `only` (`fallback: stop`), stop; never work locally in its place. Under `prefer` (`fallback: local`), print why and continue below locally. Under mode `only` this subcommand never reads workspace source on this machine.

- `--focus <area>` dispatches one `codebase-mapper` for that area.
- Without `--focus`, dispatch four mappers in parallel for `tech`, `arch`, `quality`, and
  `concerns`.
- `/axon:work` and `/axon:ship` call `codebase-map check` and re-map only the returned areas;
  a missing map returns all four, so the map is generated on first use. The check is
  judged on authored changes; AXON ship-effect commits are excluded.
- Write the seven reference documents under the resolved control root's
  `.planning/codebase/`.
- The coordinator commits generated docs into the `.planning/` planning repo.

If `CONCERNS.md` `## Security` lists Critical/High lines, put them first in the summary, ahead of
everything else, by `path:line` + kind (never copy secret values). Also add a next-action choice
that creates a fix task (`/axon:task new`).
Summarize the generated map and suggest the relevant next task command. This subcommand does
not change task lifecycle state.

## `configure`

Run canonical preflight. If uninitialized, ask whether to initialize; on approval run setup and
continue. Then run state CLI `configure`. Create missing project-level files without overwriting content:

```text
.planning/project/context.md
.planning/project/architecture.md
.planning/project/standards.md
.planning/project/policy.json
```

Review `CLAUDE.md`, README, package scripts, CI, and repository docs, then show concise project
values in the informational preview and fill the templates. If an outcome-changing value is still
open, ask one combined configuration choice; its returned selection authorizes those exact values.

## `doctor`

Run canonical preflight. If uninitialized, report that there is no state to diagnose and ask
whether to initialize; do not create it automatically. Otherwise run state CLI `doctor` (read-only)
or `doctor --fix`. Report state integrity, invalid policy, missing artifacts,
stale locks/leases, terminal global focus task, missing task worktrees, and policy-effect health
diagnostics. Doctor reports missing referenced effects and drift from distributed examples, but it
never copies or overwrites `.planning/effects`. For `--fix`, preview the repairs and proceed from
the invocation authorization. It performs only safe deterministic
repairs: create missing layout/templates, **backfill a missing `journal.md` for existing tasks**,
remove expired runtime leases, clean the weaker no-`fcntl` fallback lock when safe, and clear a
terminal `activeTaskId`. With POSIX `flock`, the state lock file is never deleted. Ask before
deleting worktrees or branches. Doctor also emits a `planning_history_large` **warning** when the
`.planning` git repo exceeds a commit threshold (default 1500, overridable via `config.json` →
`housekeeping.gitCommitWarn`), nudging `project compact` and `task archive --all-terminal`; this is
advisory and never blocks.

When planning sync is **remote**, doctor also checks (read-only, using existing refs — it does
**not** fetch) for a missing `origin`, a missing/non-AXON `origin/main`, branch/divergence drift, an
in-progress rebase, and an unpushed commit. Pass `--network` to allow a fetch; an offline/auth
failure is reported as a **warning** (not a wrong remote). Switch sync mode without re-init via
`config-git --sync remote --remote <url>` or `config-git --sync local --confirm-disable-remote`;
recover an unpushed commit with `sync --retry-push` or `sync --resume-after-rebase`.

Doctor also reports `pluginSource` — where AXON's own source checkout lives on this machine,
recorded at install time. `plugin_source_unknown` means no installer has recorded it yet;
`plugin_source_missing` means the recorded path is gone (the repo moved). Both heal by re-running
the AXON installer from the source checkout. This is the plugin's source, not `task.origin` (the
application control root) and not the host's runtime plugin cache. Both codes are **warnings** —
`healthy` counts only `severity: error` — so neither blocks any gate, and the field is present on
every doctor branch, including the early returns for an unreachable control root and a missing
state file.

## `compact`

Run canonical preflight. If uninitialized, report there is no `.planning` git repo to compact and
stop (do not create it). Otherwise run state CLI `compact`, which repacks the local `.planning` git
repo (`git gc --prune=now`) to reclaim the loose objects the engine never auto-packs (it runs git
with `gc.auto=0`). This is **non-destructive**: it never rewrites history and never pushes, and it
holds the state lock so it cannot race a mutation. Show the informational preview and proceed from
the invocation authorization — no separate confirm. Report the loose-object/size figures **before
and after** so the effect is visible, then end with the next-action menu.

```text
/axon:project compact [--json]
```

Reach for this when `project doctor` warns that `.planning` history has grown large.

## `link`

Syntax:

```text
/axon:project link add --peer <peer-path> --role <role> [--name <mô tả>] [--order <n>]
/axon:project link list
/axon:project link remove --peer <peer-path>
```

Declares this repo as a member of a **linked workspace group** with the peer at
`--peer <peer-path>` — the gateway for multi-repo task linking. Maps directly onto the
state CLI's `link add|list|remove`, which writes both sides of `.planning/links.json`:

The linked peer is an external write. For `link add` or `link remove`, preview both repositories
and require a mandatory confirm; a returned choice that explicitly names the peer and bidirectional
impact satisfies that confirmation once. Even **explicit flags never bypass this cross-repository
confirmation**. Carry the returned authorization into the one bidirectional engine call and do not
ask a second generic confirmation. `link list` remains read-only.

- **Bidirectional and idempotent.** `link add` registers the peer in *this* repo's
  manifest **and** registers this repo back in the peer's manifest, in the same call.
  Re-running `link add` with the same peer path updates the existing record instead of
  duplicating it.
- **The peer must already be an axon-initialized workspace** (run `/axon:project init`
  there first) — `link add` refuses a peer with no `.planning/state.json`.
- **`--self-role` is required.** The engine cannot infer what role *this* repo plays
  in the peer's manifest (project config carries no role field), so ask for it if the
  user omits it — same for `--role` on the peer side. `--name`/`--self-name` default to
  the directory name when omitted; `--order`/`--self-order` set explicit N-repo priority
  (lower number = works first). Missing `role`/`name`/`order` on a link that matters
  (more than a simple FE+BE pair) should be asked for explicitly rather than guessed —
  see §4 of the spec for the "declare clearly" requirement.
- `link list` prints the peers this repo currently knows about, sorted by priority
  (`order`, falling back to backend/esp-before-frontend convention when `order` is
  unset). `link remove --peer <peer-path>` un-registers a peer from both sides (only
  touching the peer's manifest if it still exists and is initialized).

**This is a gateway: it only changes behavior once a group exists.** A repo with no
`links.json` (never linked, or fully unlinked) behaves exactly as before — `link` adds a
capability, it never becomes a new required step. See `commands/task.md` for the
conditional peer gate this manifest unlocks at `task.new`.

**Multi-AI support check.** `project link` runs through the same state CLI
(`axon-state.cmd ... link add/list/remove`) on every host — Claude Code, Codex, Cursor,
Antigravity, Gemini CLI, and Copilot. Any host-specific behavior is limited to how the
`--self-role`/`--name`/`--order` follow-up question is asked (native structured-choice
per `interaction-contract`, text fallback otherwise); the manifest write itself has no
host-specific logic.

## `update`

Update this machine's AXON from the source clone the installer recorded. Run
`<literal-axon-root>/scripts/axon-state.cmd --repo . self-update check --json` and show
`installed` → `latest`. If `status` is not `newer`, report it (`current`, `disabled`, or
`unknown` — say that `unknown` means the check could not reach origin or no clone is recorded,
never "up to date") and stop. Otherwise confirm once, because the pull changes the user's clone:
**Update now** (recommended) / **Cancel**. On **Update now** run
`<literal-axon-root>/scripts/axon-state.cmd --repo . self-update apply` and relay its output.
On a refusal (uncommitted or untracked changes, a clone not on its release branch, or a branch
that cannot fast-forward) relay the message verbatim and stop — never stash, reset, checkout, or
merge the user's clone for them. The refresh after the pull runs the **pulled** clone's
`refresh_all.py`, i.e. code just fetched from origin — the same trust as installing from that
clone, which is why the confirm comes first. After a successful update, tell the user to start a
new session so the new version loads.

`self-update off` / `self-update on` turn the session-start update notice off or on for this
machine (all AI hosts share `~/.axon`). The notice itself appears only on hosts that run the
SessionStart hook (verified on Claude Code); on every other host `/axon:project update` is the
way to check.

## Unknown or missing subcommand

Print:

```text
/axon:project init [--control-path <path>]  Initialize state in this workspace by default
/axon:project info    Show the exact workspace and state paths
/axon:project configure  Define project context, standards, and policy
/axon:project doctor  Check project/task state health
/axon:project map     Map the codebase into shared project references
/axon:project link    Declare/list/remove a linked peer repo
/axon:project update  Check for a newer AXON and update from the source clone
```
