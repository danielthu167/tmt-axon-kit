---
name: using-git-worktrees
description: Use when starting feature work that needs isolation from current workspace or before executing implementation plans - ensures an isolated workspace exists via native tools or git worktree fallback
user-invocable: false
---

# Using Git Worktrees

## Overview

Ensure work happens in an isolated workspace. Prefer your platform's native worktree tools. Fall back to manual git worktrees only when no native tool is available.

**Core principle:** Detect existing isolation first. Then use native tools. Then fall back to git. Never fight the harness.

**Announce at start:** "I'm using the using-git-worktrees skill to set up an isolated workspace."

## Step 0: Detect Existing Isolation

**Before creating anything, check if you are already in an isolated workspace.**

Issue these as three separate, bare tool calls. Keep each stdout value in agent
memory; do not assign shell variables or combine the calls:

```bash
git rev-parse --git-dir
```

```bash
git rev-parse --git-common-dir
```

```bash
git branch --show-current
```

**Submodule guard:** `GIT_DIR != GIT_COMMON` is also true inside git submodules. Before concluding "already in a worktree," verify you are not in a submodule:

```bash
# If this returns a path, you're in a submodule, not a worktree — treat as normal repo
git rev-parse --show-superproject-working-tree
```

**If `GIT_DIR != GIT_COMMON` (and not a submodule):** You are already in a linked worktree. Skip to Step 2 (Project Setup). Do NOT create another worktree.

Report with branch state:
- On a branch: "Already in isolated workspace at `<path>` on branch `<name>`."
- Detached HEAD: "Already in isolated workspace at `<path>` (detached HEAD, externally managed). Branch creation needed at finish time."

**If `GIT_DIR == GIT_COMMON` (or in a submodule):** You are in a normal repo checkout.

Has the user already approved tracked task execution through `/axon:execute`? If yes, that
`beforeExecute` approval authorizes the task worktree and you must not ask again. Otherwise,
ask for consent before creating a worktree:

> "Would you like me to set up an isolated worktree? It protects your current branch from changes."

Honor any existing declared preference without asking. If the user declines consent, work in place and skip to Step 2.

## Step 1: Create Isolated Workspace

**You have two mechanisms. Try them in this order.**

### 1a. Native Worktree Tools (preferred)

The user has asked for an isolated workspace (Step 0 consent). Do you already have a way to create a worktree? It might be a tool with a name like `EnterWorktree`, `WorktreeCreate`, a `/worktree` command, or a `--worktree` flag. If you do, use it and skip to Step 2.

Native tools handle directory placement, branch creation, and cleanup automatically. Using `git worktree add` when you have a native tool creates phantom state your harness can't see or manage.

Only proceed to Step 1b if you have no native worktree tool available.

### 1b. Git Worktree Fallback

**Only use this if Step 1a does not apply** — you have no native worktree tool available. Create a worktree manually using git.

#### Directory Selection

Follow this priority order. Explicit user preference always beats observed filesystem state.

1. **Check your instructions for a declared worktree directory preference.** If the user has already specified one, use it without asking.

2. **Check for an existing project-local worktree directory:**
   ```bash
   ls -d .worktrees
   ```
   Then, as a separate call:
   ```bash
   ls -d worktrees
   ```
   If found, use it. If both exist, `.worktrees` wins.

3. **Tracked task default:** use `.worktrees/TASK-NNN` and the exact branch stored in
   `task.workspace.branch` — always read it from there, never reconstruct it. Its shape is
   governed by `git.branchTemplate` (default `{account}/{tool}/{id}-{slug}`); the `{account}`
   segment may be absent when it was elided at creation. Legacy tasks may retain
   `task/TASK-NNN-<slug>`. For untracked callers, default to `.worktrees/` at project root.

#### Safety Verification (project-local directories only)

**MUST verify directory is ignored before creating worktree:**

Issue each candidate check separately and inspect its exit status:

```bash
git check-ignore -q .worktrees
```

```bash
git check-ignore -q worktrees
```

**If NOT ignored:** Add to .gitignore, commit the change, then proceed.

**Why critical:** Prevents accidentally committing worktree contents to repository.

#### Create the Worktree

Every step below is **one bare tool call**. First resolve every placeholder to a
literal value in agent memory. The following is a non-executable template: never
send angle-bracket placeholders to a shell, never use variables, substitution,
chaining, pipes, or redirects.

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch get
```

Then probe whether the canonical `origin` remote exists:

```text
git remote get-url origin
```

These branches are mutually exclusive:

**Remote branch — the `origin` probe succeeds:** fetch and resolve only the
remote committed SHA:

```text
git fetch --quiet origin <literal-confirmed-default-branch>
```

```text
git rev-parse --verify --quiet refs/remotes/origin/<literal-confirmed-default-branch>^{commit}
```

Create the worktree from that literal remote SHA:

```text
git worktree add <literal-task-worktree-path> -b <literal-task-branch> <literal-base-sha>
```

Do not run the local-ref probe on this branch. A failed fetch or missing remote
SHA stops creation.

**Local branch — the probe explicitly reports that `origin` does not exist:**
resolve only the local committed SHA:

```text
git rev-parse --verify --quiet refs/heads/<literal-confirmed-default-branch>^{commit}
```

Create the worktree from that literal local SHA:

```text
git worktree add <literal-task-worktree-path> -b <literal-task-branch> <literal-base-sha>
```

On this branch, do not fetch or probe the remote ref. A missing local SHA stops
creation. Any `git remote get-url origin` failure other than an explicitly
missing remote is an error and stops the flow instead of selecting the fallback.

Use the stable common-bundle AXON root when it exists; otherwise resolve the
current plugin root once and substitute its literal absolute path. Set the tool
call's working directory to the new worktree after creation; do not shell-chain
`cd`.

**Host permissions are seeded for you — you do not run anything.** A host reads
its project permission file from the checkout root, and a fresh worktree root has
none, so a session opened there would re-approve everything the main checkout had
already approved. The SessionStart hook carries those rules across (restrictions
included, destructive and outward-facing grants withheld) before your first turn,
and keeps the seeded file out of the task's diff.

Only if a worktree predates that hook, repair it explicitly — note the **absolute
repo path**, because this reads the main checkout's settings, not the worktree's:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo <literal-main-repo-path> worktree seed <literal-task-id>
```

**Default-branch safety:** The local default ref is never required and never forcibly moved by
worktree creation — the new branch bases directly on the fetched `origin/$default_branch` SHA when
a remote exists, or on the local ref's own current committed HEAD when there is no remote (no
fetch is attempted in that case). Either way, `git worktree add` only reads a committed SHA, so
this works regardless of whether that branch is currently checked out elsewhere with a dirty
working tree — git only forbids checking out the *same* branch name twice, not creating a new
branch from another checkout's current commit. Never move or synchronize the local default ref as
part of this flow. On the remote branch, a failed fetch or missing remote branch stops creation;
never create the task branch from an unresolved base.

## Sandbox / network denial

Any subprocess/network op in this workflow — `git worktree add`, auth CLI calls (`glab`/`gh api`),
`git push`, MR/PR creation — can fail for one of three reasons. Classify the failure before
reacting; never assume the first, most alarming interpretation:

- **sandbox_denied** (permission/EPERM/read-only/seccomp in the error): the host sandbox blocked
  the operation, not a real git/auth problem. If the host supports saved rules, request one
  **narrow reusable prefix for that stable safe command** (for example the literal
  `git fetch --quiet origin <default>` shape), then retry once. Otherwise request one-time
  approval or fall back to the current directory. Never trust a bare `git`, Python interpreter,
  `gh`, or `glab` executable.
- **network** (DNS/connect/timeout/SSL in the error): you're offline or the sandbox blocked
  network. Tell the user, ask to enable network or run outside the sandbox, and defer any
  operation that genuinely needs the network (push, MR/PR create) until it's available.
- **genuine**: a real logical error (bad auth, existing branch, diverged history, ...). Follow the
  specific remediation for that error (e.g. `glab auth login` / `gh auth login`).

This is host-agnostic: classify from the error text alone, never by guessing which host/IDE you're
running under. Other AXON skills (`ship`, `finishing-a-development-branch`) reference this section
instead of repeating it — read it here once, apply it at every chokepoint.
For per-tool fallback details (glab, gh, git push, read-only tools) and the Codex-specific
trust setup that prevents most sandbox blocks in normal workflow, see
`skills/task-state/references/sandbox-errors.md` § "Sandbox / tool-not-available error handling" and
`platforms/codex/sandbox-behavior.md`.


## Step 2: Project Setup

Auto-detect the project type with read tools, then issue only the applicable
setup command as one bare tool call: `npm install`, `cargo build`,
`pip install -r requirements.txt`, `poetry install`, or `go mod download`.

## Step 3: Verify Clean Baseline

Run tests to ensure workspace starts clean:

```text
# Non-executable alternatives: choose exactly one project-appropriate command.
npm test / cargo test / pytest / go test ./...
```

**If tests fail:** Report failures, ask whether to proceed or investigate.

**If tests pass:** Report ready.

### Report

```
Worktree ready at <full-path>
Tests passing (<N> tests, 0 failures)
Ready to implement <feature-name>
```

## Quick Reference

| Situation | Action |
|-----------|--------|
| Already in linked worktree | Skip creation (Step 0) |
| In a submodule | Treat as normal repo (Step 0 guard) |
| Native worktree tool available | Use it (Step 1a) |
| No native tool | Git worktree fallback (Step 1b) |
| `.worktrees/` exists | Use it (verify ignored) |
| `worktrees/` exists | Use it (verify ignored) |
| Both exist | Use `.worktrees/` |
| Neither exists | Check instruction file, then default `.worktrees/` |
| Directory not ignored | Add to .gitignore + commit |
| Permission error on create | See "Sandbox / network denial" — sandbox fallback, work in place |
| Tests fail during baseline | Report failures + ask |
| No package.json/Cargo.toml | Skip dependency install |

## Staying Fresh With the Default Branch

For long-running work on a dedicated worktree, don't wait until ship/review to discover the
default branch moved on. Periodically check whether it has advanced past the point the task
branch was created from. The check is read-only. If it moved, preview the task branch, old base,
new base, and the exact rebase or merge operation. Require a mandatory **base-movement
confirmation** before any rebase or merge mutation; neither task execution authorization nor a
prior ship choice covers newly observed base movement. On a returned confirmation, perform only
the previewed operation. On conflict, stop, list the paths, and obtain a separate exact conflict
resolution confirmation before editing or continuing. `/axon:execute` already prints a
non-blocking warning for this at the start of a worktree task's resume; `ship`/`review` remain the
hard-blocking safety net regardless.

## Integration and Cleanup Confirmation Boundary

- Clean integration of a committed isolated worker branch into the already-authorized task's own
  integration branch is routine; show an informational preview and do not prompt.
- Rebase/merge into a default, release, protected, cross-task, or user-owned branch always requires
  the exact high-impact confirmation. Base movement and conflicts are never folded into the
  earlier routine execution authorization.
- Removing a clean AXON-owned worker worktree after task-local integration is routine. Rule:
  dirty worktree removal requires an exact destructive confirmation that names every dirty path.
  Harness- or user-owned worktrees are never removed automatically.

## Common Mistakes

### Fighting the harness

- **Problem:** Using `git worktree add` when the platform already provides isolation
- **Fix:** Step 0 detects existing isolation. Step 1a defers to native tools.

### Skipping detection

- **Problem:** Creating a nested worktree inside an existing one
- **Fix:** Always run Step 0 before creating anything

### Skipping ignore verification

- **Problem:** Worktree contents get tracked, pollute git status
- **Fix:** Always use `git check-ignore` before creating project-local worktree

### Assuming directory location

- **Problem:** Creates inconsistency, violates project conventions
- **Fix:** Follow priority: explicit instructions > existing project-local directory > default

### Proceeding with failing tests

- **Problem:** Can't distinguish new bugs from pre-existing issues
- **Fix:** Report failures, get explicit permission to proceed

## Red Flags

**Never:**
- Create a worktree when Step 0 detects existing isolation
- Use `git worktree add` when you have a native worktree tool (e.g., `EnterWorktree`). This is the #1 mistake — if you have it, use it.
- Skip Step 1a by jumping straight to Step 1b's git commands
- Create worktree without verifying it's ignored (project-local)
- Skip baseline test verification
- Proceed with failing tests without asking

**Always:**
- Run Step 0 detection first
- Prefer native tools over git fallback
- Follow directory priority: explicit instructions > existing project-local directory > default
- Verify directory is ignored for project-local
- Auto-detect and run project setup
- Verify clean test baseline
