---
name: task-state
description: Use whenever a axon command reads or changes project/task state, and whenever an agent issues shell commands; provides the canonical multi-task resolver, state CLI, transitions, locking, migration, artifact paths, and the command hygiene rules for every Bash call
user-invocable: false
---

# Task State

This skill is the canonical state adapter for every axon command. Do not hand-edit
`.planning/state.json`. Use the bundled CLI:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . <command>
```

## Invocation hygiene (fewer approval prompts)

An **AXON confirmation** authorizes the workflow action under the interaction
contract. A **platform approval** separately authorizes the host to execute a
tool command. This distinction applies on all six supported hosts: Claude Code,
Codex, Cursor, Antigravity, Gemini CLI, and Copilot CLI. Never add an AXON
confirmation merely because a platform approval appeared, and never broaden a
platform rule to compensate for an unresolved AXON decision.

Hosts with saved rules stop re-asking only when the literal command matches
statically. Shell variables, pipes, redirects, and chaining defeat that analysis.
Use verb-scoped narrow reusable prefixes to consolidate repeated routine state
calls without authorizing unrelated state changes:

1. **Resolve one release-stable literal path, then reuse it verbatim.** Prefer
   the host's stable common-bundle runtime when it exists (for example
   `~/.axon/codex/axon` or `~/.axon/copilot/axon`). Verify the path exists first.
   If it is absent, fall back without blocking to the current plugin root,
   resolved once as a literal absolute path. Never execute `${CLAUDE_PLUGIN_ROOT}`
   or any `$VAR`.

   **On hosts that run the SessionStart hook (Claude Code, Cursor, Copilot CLI) the
   path is handed to you.** The session context opens with a line naming the
   absolute `scripts/axon-state.cmd` of the running plugin. **Copy it character for
   character.** Do not shorten it, do not retype it from memory, and above all do
   not invent or drop the version segment — a plugin-cache path without its version
   does not exist on disk, and `pre-tool-use` trusts only its own real script
   (`realpath` equality), so a near-miss path is refused and escalated to a user
   prompt for a file that cannot run.

   **Claude Code has no `~/.axon/claude/` bundle, and that is deliberate**, not an
   oversight — see the rationale in `scripts/install_wizard.py`
   (`refresh_marketplace_bundle`). Codex and Copilot need a stable bundle because
   they rely on static allow-rules that a version bump would invalidate; Claude
   relies on this plugin's hook instead. A bundle for Claude would be a *copy*, so
   `realpath` would not match the canonical script and every state call would be
   escalated. Do not create one, and do not treat its absence as a bug.
<!-- axon-ref: references/invocation-hygiene.md -->
Rules 2 onward (bare commands, verb-scoped reusable prefixes, what may be saved) load on demand from `skills/task-state/references/invocation-hygiene.md`; read it before saving or proposing any allow-rule.

## Command hygiene — every Bash call, not just state calls

Issue **one bare command** per tool call — for every Bash call, not only state calls. The
invocation rules above enforce this for the state CLI; the reasoning applies to everything else
you run.

Two independent checks decide whether a command costs a confirmation, and only the second one
reads your allow-rules:

1. **The host may analyse the command string first.** On Claude Code this is the host's own Bash
   command analysis — **not** this plugin's `PreToolUse` hook, which falls through on any
   expansion and can never rescue such a command. A variable such as `$pkg`, a `$(…)`
   substitution, or a brace holding a quote (`jq '{name: .n}'`, a Python dict comprehension in a
   heredoc) is read as hidden intent and labelled `simple_expansion` or `expansion obfuscation`;
   the host then asks **regardless of any saved rule**. The other five hosts have not been
   observed to analyse command strings this way — treat it as Claude Code behaviour, not a
   universal one.
2. **Then the command is matched against saved rules.** This part applies everywhere, since all
   six hosts rely on static allow-rule matching. A chained string needs *every* segment to match.
   Answering a host prompt with "don't ask again" saves only the one segment it was offered for,
   not the chain — so the rule list grows while the prompts keep coming. Matching is literal, so a
   rule saved for one spelling of a binary or path does not cover another spelling of it.

<!-- axon-ref: references/claude-hook-allowlist.md -->
Which bare commands the Claude Code hook auto-approves, why chaining never saves a prompt on any host, and how to scope a rule for generated scripts: `skills/task-state/references/claude-hook-allowlist.md`.

So, for **any** command, not only `axon-state.cmd`:

1. **One bare command per tool call.** No `A && B`, no `A; B`, no `|`, no redirect, no `2>&1`.
   Issue independent commands as parallel tool calls instead.
2. **No shell variables, substitutions, braces-with-quotes, or loops.** Unroll a small `for` loop
   into one call per item; for a large one, write a script (rule 3).
3. **No inline multi-line interpreter code.** Write the script out with the agent's file-write
   capability (`Write` on Claude Code), then run it as one bare `python3 <path>`.
4. **Prefer the agent's file-read capability over Bash** (`Read`/`Grep` on Claude Code). It never
   goes through command-string analysis and gives you offset/limit reads, which no shell pipeline
   can match — though it is not automatically free on every host or path.
5. **Slice output with the command's own limiting flag** (`--json`, `--limit`, `-n`,
   `--max-count`), never by piping.
6. **Call an ordinary binary by its bare name** (`python3`, `git`, `ls`) — never
   `/usr/bin/python3`. The hook auto-approves those only as a bare program token, and static
   allow-rules on the other hosts match one spelling literally, so an absolute path forfeits both.
   **The state CLI is the exception:** the shim (and `task_state.py`) is matched by realpath
   identity, so the literal absolute path invocation rule 1 mandates is correct and stays correct.
   That covers the *script* path only — the interpreter in front of it still has to be bare
   `python3`. Keep *arguments* stable for the same reason — pick `--repo .` and stay with it.

**When you cannot comply.** Some work genuinely needs more than one bare command. Two sanctioned
escapes, in this order:

- **Write a file, then act on it.** A multi-line commit message goes through the file-write
  capability and `git commit -F <path>`, never a heredoc. Output you need to keep goes to a file
  the script itself writes, never a `>` redirect. Anything loop-shaped or multi-step becomes a
  script you run bare.
- **Use the command's own flag** instead of shell plumbing: `--output`, `-F`, `--file`, `-n`.

If neither fits, issue the command and accept one prompt. Do **not** silently fall back to a
chained string.

<!-- axon-ref: references/sandbox-errors.md -->
Details load on demand from `skills/task-state/references/sandbox-errors.md` when a tool call fails with a sandbox or tool-not-available error.

<!-- axon-ref: references/engine-and-git.md -->
Details load on demand from `skills/task-state/references/engine-and-git.md` when you touch the engine source, run targeted engine verification, or spawn git from the engine.

## Mandatory command preflight

Before any stateful slash command resolves, reads, or mutates a task, replace every placeholder in
memory and issue one bare tool call:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight <literal-task-id> --context <literal-context-id> <literal-options>
```

The JSON result is the canonical command entry context: exact state paths, whether the project is
initialized, focus pointers, compatible tasks (non-terminal unless named or asked for), resolver outcome, task-context lease/run
summaries, and next command.

Preflight fields have distinct meanings:

- `requestedTask`: explicit task id from the command.
- `focusedTask`: task selected by `--context`.
- `globalActiveTask`: legacy global focus from `activeTaskId`.
- `activeTask`: deprecated compatibility alias for `globalActiveTask`; new command logic must not
  use it.
- `candidates`: resolver-selected tasks for this command; on a bare preflight an `ambiguous` resolution lists only non-terminal ones, so it may show one or zero (see `omittedTerminal`).
- `compatibleTasks`: every task satisfying the command guard; completed/cancelled tasks are omitted and counted in `omittedTerminal` unless `--status` asks for them or the task id names them — pass `--all-candidates` for the full list.
- each task context's `lease` and `run`: execution ownership and running status.
- each task context's `waitingOn`: what an active task is derived to be waiting on —
  `scope-approval` (at `ready`/`executing` with no approved `scope` gate — routed to
  `/axon:task show`, never `/axon:execute`), `external-merge` (MR/PR open, merge pending outside
  AXON), `external-inline-merge` (inline work merged outside AXON, ship proof missing),
  `stale-evidence` (review/verify/base/userReadiness/workspace not fresh), `stalled-run` (a run past its deadline or an expired
  lease), or `null`. Derived per read from state and Git; never stored.
- each task context's `visibility`: `observed` when the engine could actually judge the task, and
  `unknown` when it could not. `unknown` is not a synonym for healthy. It appears when the
  gitignored `.planning/runtime/` holds no run record or lease (normal on a second machine), when a
  run record is unreadable or undated, and when the only staleness is a machine-local workspace
  fault (worktree absent here, checkout on another branch). Report `unknown` as "cannot tell from
  this machine" — never imply the task was checked and found fine.
- `planningResidue`: `{dirty, count, paths, truncated, observed}` — uncommitted control-plane files
  sitting in `.planning` because an earlier command wrote them *after* its last mutating verb
  (canonically the hand-off `summary.md` at a terminal step). This is **not** a fault and never
  blocks: the next mutation commits them separately as `[planning] residue: …` so they cannot be
  folded into an unrelated task's commit. `paths` is truncated for payload size; `count` is the true
  total. `observed=false` means the engine could not judge — not a synonym for clean. Present on
  every preflight branch. Mention residue only if the user asks why `.planning` looks dirty.

**Coordinator payload — `--include` (opt-in).** `preflight … --include <list>` adds top-level
blocks for the resolved task, so a command reads them once up front instead of issuing separate
`show`/`status`/`evidence … status`/`policy enforce --scope plan.review` calls before its first
mutation. Allowed values (comma-separated; anything else exits 2): `evidence`, `planReview`,
`requirements`, `crossRepo`, `documentation`. Without `--include` the output key set is unchanged. With no resolved
task (e.g. `/do` before `create`, uninitialized state) every requested block is `null`.

- `documentation`: advisory docs-in-sync `{unknownScope, scopeReason, rules, requiredDocs}`;
  pairs are normalized, errors explicit. Unknown scope exposes all pairs; no effects run.
  Authoring plans/verifies the docs; ship enforces.
- `evidence`: `{review, verify}`, each `{status, fresh, reason, headSha, baseSha, bindingHash}`.
  `fresh` is false when the kind itself is stale **or** the base drifted **or** the workspace is
  invalid; `reason` names why (e.g. `headSha stale`, the base reason, or `binding stale` — the
  record's `bindingHash` no longer matches fileScope/scope/links/dependsOn/contract of the task).
- `planReview`: the plan-review view plus `requirement` (`required|skip`; a `plan.review` LOCK
  rule wins over the preset).
- `requirements`: `{planReview, research, review, verify}` → `required|optional|skip`, from the
  preset (`planReview` from the same LOCK-aware source). `review`/`verify` are never `skip`.
- `crossRepo`: `{blockers, affected, changedFilesConsidered: false}` — `blockers` carries a
  `reasonCode` per link (`peer-gate-unmet` for design-gate failures, `peer-not-completed` when the
  predicate is `completed`, `peer-repo-missing` as a soft warning, `link-malformed`, …). Downstream
  links use optional `|gates:peerPredicate→localStep;…` on `--link-to` (default
  `spec→plan;plan→executing;ship→ship`); see `commands/task.md` Root-to-Leaf. Scope-overlap peers
  are not judged (no changed-file set); `downstreamPeers`: FYI.

**Task-only view — `--task-only` (opt-in).** When the command already holds an explicit `TASK-NNN`
(typed, or carried within the same run), add `--task-only`: the same payload minus `candidates`,
`compatibleTasks` and the deprecated `activeTask`, plus `view:"task-only"`; resolver, lease/run,
evidence, paths and counts are unchanged. Exit 2 (id not resolved to one task) → run the full
preflight. Bare, description, chooser and `ambiguous` routes always use the full preflight. Within
one active context reuse a spec/plan/preflight block already read only while nothing changed it;
any changed or unknown evidence/binding means read, review or verify again.

The payload is **advisory, never a source of authority** (R4): every mutation — `transition`,
`approval`, `evidence record`, `ship` — re-checks freshness, requirements and cross-repo blockers in
the engine and fails closed, so a stale payload can only cause a refusal, never a bypass. Reuse
rules built on it: `/axon:review` and `/axon:orchestrate` do not dispatch a second reviewer when
`evidence.review.fresh=true`; `/axon:verify` does not rerun a suite when `evidence.verify.fresh=true`
(otherwise its depth rules apply: base stale → `all`, fix loop on the same base → `affected`).

`activeTaskId` is a legacy global focus pointer (the "global activeTaskId"). It is not the only task
with `status=active`; it does not grant execution rights. Focus routes commands only; leases and runs own execution.

Treat preflight JSON as internal coordinator data; render only the relevant human summary. With
`--json`, emit only the command's documented JSON payload, never raw preflight output.

Handle it in this order:

1. **`initialized=false`:** tell the user the exact missing `planningRoot` and ask:
   `AXON Kit is not initialized in this workspace. Initialize it now?`
   If `gitRepository=false`, report that init requires a Git repository and stop.
   - Yes → invoke `axon:setup`, then rerun the original command's preflight and continue.
   - No → stop without creating files.
   Stateless exceptions: `/quick`, `/work`, `/explore` while only discussing, `/verify --changed`
   (`/explore` prompts for init only when it later saves/creates/attaches).
2. **Explicit task ID:** never substitute another task. Report `invalid`/`incompatible` with the
   task's actual status/step and the command's accepted guard.
3. **No ID:** always display **this session's** focus task first when one exists — preflight's
   `focusedTask` when you supplied a `--context`, falling back to `globalActiveTask` otherwise
   (naming the global pointer while the engine routes on the session one shows two different ids).
   For ordinary single-task commands, use it only when compatible.

   **`resolution=incompatible` is a stop, not a step on the way to the fallback.** It means this
   session *has* a focus of its own and that task does not satisfy the command's guard — usually
   because a peer finished it. Report the focused id with its real status/step against the accepted
   guard and stop. Do **not** read on to `compatibleTasks` and "use the sole compatible task": that
   task belongs to whichever session touched it last — that is focus theft. Offer the user a choice (pick another task,
   clear the focus with `select`, run `doctor --fix`) instead of choosing for them.

   Otherwise — no `--context`, or a context with no focus of its own, and no compatible focus:
   - one compatible task → show and use it directly; the command invocation already authorizes
     that exact target;
   - multiple compatible tasks → show a numbered table and ask which task;
   - none → show the command-specific create/explore/stop options.
4. **Choice-sensitive commands:** `/debug` never auto-attaches without an ID. Even when the global
   focus task is compatible, show it and offer: use that focused task, choose another compatible
   task, create a new debug task, or cancel. If two or more compatible tasks exist, selection is
   mandatory.
5. **Lease/run visibility:** before a mutating workflow command, show any active lease and running
   run (`holder`, `host`, `expiresAt`, run status/attempts). A foreign live lease means stop or
   choose another task; never steal it silently. A lease owned by this session means resume using
   the same holder. Read-only commands never alter leased tasks.
6. **Selected task routing:** selection persists focus and exposes the canonical `nextCommand`.
   For `/axon:tasks`, the chooser never
   auto-attaches (not even with one open task), but a returned **task-id** choice is the go-ahead:
   the command coordinator runs `select`, then loads and continues the task's lifecycle
   `nextCommand` in the same turn, while preserving its preflight, lease, policy, approval, and
   blocker guards. A non-lifecycle `nextCommand` (`/axon:task show …`, `/axon:tasks`) gets a
   next-action menu instead.

Creating a task sets global focus (`activeTaskId`) unless `--context` is supplied; this does not
pause, lease, or execute other active tasks. Commands that create a task while another task is
selected must state this before creation.

## Storage

```text
.planning/
├── state.json
├── tasks/TASK-NNN/{task.md,spec.md,plan.md,progress.json,summary.md,events.jsonl,journal.md}
├── archive/TASK-NNN.json
├── codebase/
├── journal/YYYY-MM.md
├── research/explorations/
└── runtime/{state.lock,leases/,reports/,runs/}   # ignored by git
```

`state.json` is a small routing index. Full requirements and progress stay in the task
directory. Runtime files are not committed. `events.jsonl` is the machine log; `journal.md` and
`journal/YYYY-MM.md` are the human-readable audit/resume trail — never hand-edit them, write via the
`journal` CLI (see `axon:interaction-contract`). A missing `journal.md` is **not** an error
(old tasks predate it; `doctor --fix` backfills it).

`note`/`title`/free-text fields are stored as plain text in `state.json`, `journal.md`, and
`events.jsonl`, which may sync over a Git remote (`planning-git`). Never paste secrets, tokens, or
credentials into a task title or note — treat these fields like commit messages, not like a
password manager.

<!-- axon-ref: references/setup-and-types.md -->
Details load on demand from `skills/task-state/references/setup-and-types.md` when you initialize or migrate .planning, or add a task type or preset.

## Resolver

For a command that accepts an optional task ID:

1. The explicit task ID wins.
2. Otherwise use `--context <id>` context focus when that task satisfies the command guard.
3. If that context **has** a focus of its own that does *not* satisfy the guard, stop there and
   report it as `incompatible` with its real status/step. Do **not** slide down to the global
   pointer: that would run the command on whatever task another session last touched, silently.
4. Otherwise — the context has no focus of its own, or no `--context` was passed — use global focus
   (`activeTaskId`) when that task satisfies the command guard.
5. Otherwise, if exactly one task satisfies the guard, use it.
6. If multiple tasks satisfy it, list them and ask the user to choose.
7. Never choose a random task.

Context focus is routing only. It lets independent sections, terminal sessions, panes, or agent
lanes remember different focused tasks without changing task ownership, status, lease, branch, or
worktree. A context focus never grants execution rights; execution still requires the task lease and
the normal branch/worktree isolation.

### Session focus context — one rule for every command

Two chat sessions open on the same checkout share one global focus pointer, so whichever creates or
selects a task last silently steals the other's focus. `--context` is the fix, and this is the
single rule for obtaining and forwarding it. Do not restate it per command.

<!-- axon-ref: references/session-focus.md -->
Details load on demand from `skills/task-state/references/session-focus.md` when a command creates, selects, or resolves a task and a session context may be supplied.

<!-- axon-ref: references/concurrent-sessions.md -->
Details load on demand from `skills/task-state/references/concurrent-sessions.md` when two sessions may work the same task, or you acquire, heartbeat, claim, or release a lease.

<!-- axon-ref: references/common-operations.md -->
Details load on demand from `skills/task-state/references/common-operations.md` when you need the exact syntax of a state verb not shown in the command you are running.

## Canonical lifecycle

```text
draft → discuss → plan → ready → executing → review → ship → done
```

Exceptional statuses preserve the current step: `paused`, `blocked`, `failed`.
Terminal statuses: `completed`, `cancelled`.

Only `/axon:ship` integrates a task branch into the base branch or opens/discards it. Parallel
subtask branches may merge into their task branch after review; task branches remain isolated
until `/axon:ship`.

## State writes

The CLI serializes local writes with `.planning/runtime/state.lock` via `flock` (POSIX): the
kernel releases it on process death, so there is no stale lock to reclaim and `doctor` never
deletes the lock file. It checks `revision`, writes state atomically, validates invariants, and
records idempotent task events under the same lock. `state.json` is canonical if a process stops
between state and journal writes; `doctor` reports recovery issues. On platforms without `fcntl`
(Windows) the lock falls back to an advisory lock file with weaker, age-based reclaim. Commands
must not reproduce this logic in prose or shell snippets.

For multi-machine task execution, configure `policy.lease.backend=shared-filesystem` and a
directory visible to every machine. Lease acquisition serializes via a per-task `flock` plus TTL.
This is only a hard "one executor per task" guarantee when the shared filesystem supports
distributed `flock`; otherwise treat it as advisory (TTL bounds staleness but does not by itself
prevent two hosts from acquiring). Control-plane commits go to the `.planning/` git repo, never the
workspace repo; `planning.sync=remote` rebases onto and pushes (no force) its `origin/main`.
`tmt/control` only hosts the control worktree. A non-fast-forward push is a CAS failure.

**Shared-filesystem runbook (when to use, when not to).** Use `shared-filesystem` only when the
directory is on a filesystem with real distributed `flock` support (e.g. NFSv4 with locking
enabled). Avoid it on filesystems where `flock` is known unreliable across hosts (many SMB/CIFS
mounts, some cloud-synced folders) — there the TTL is only an age-based backstop, not a real mutual
exclusion guarantee, so two hosts can both believe they hold the lease. When unsure, default to the
local backend (one machine per repo checkout) and coordinate multi-machine work by task assignment
(`--owner`/`--assignee`) instead of a shared lease.

## Control-plane rule

The coordinator owns `.planning/`. Implementation workers must not edit it. Workers return
commit SHAs and reports; the coordinator updates progress/summary/events and state.

## Approval

`autonomous` never means unapproved scope. Full tasks require the first design/spec/plan
approval. Fast-track and debug tasks require scope approval; `/axon:quick` creates no task
and confirms its scope directly. `/axon:ship` remains a user decision, except ship's fail-closed
`autonomous-permitted` path (an `autonomous` L3 auto-merge with provider merge permission + all
correctness gates fresh), which skips only the final confirm.
