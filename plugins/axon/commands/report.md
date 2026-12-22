---
description: "Show a read-only project task dashboard with progress, blockers, and next actions"
argument-hint: "[--all] [--health] [--json] [--context <id>]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


Invoke `axon:lean-core` — the only skill this command loads; full lifecycle commands still use the
interaction-contract skill. This is a read-only
command: run immediately, then show the next-action menu; no confirm, no journal entry. Resolve
the stable AXON root and selected flags to literals in memory, then issue one bare tool call:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . report --context <literal-context-id> <literal-selected-flags-if-any>
```

Drop `--context` from that call only when the session context carried no token; on a host that
names its sessions, omitting it reports another session's focus as if it were yours.

Run canonical preflight first. If uninitialized, show the exact `.planning` path and ask whether
to initialize; declining leaves the workspace unchanged. The report remains read-only after init.
With `--json`, use preflight internally and output only the report JSON — no menu, no prose.

Without `--all`, report unfinished tasks only. With `--all`, include terminal and archived
tasks. Preserve JSON output exactly when `--json` is requested.

For the human-readable report, follow the `axon:lean-core` **Display convention** and show:

- project name and state revision;
- the focus task **this session** is on when a `--context <id>` was supplied (the shared
  *Session focus context* rule in `axon:lean-core` applies here too — forward the session token), and
  the global focus task otherwise, plus the suggested next ready task;
- totals by status;
- one table containing ID, status, step, progress, priority, owner, blockers, next command,
  and title;
- a short attention section for blocked, failed, or paused tasks.
- with `--health`: stale, unassigned, blocked/failed, and waiting-review queues, plus a
  `terminalNotArchived` count nudging `task archive --all-terminal` when completed/cancelled tasks
  are piling up in `state.json` (`terminalNotArchived` is also a top-level field in `--json`).

This command is strictly read-only. Do not select a task, resume work, execute a next command,
or modify state. Unless `--json` was requested, end with the next-action menu
— a short numbered list of the 2–3 most likely next commands (e.g. `tasks`,
`task resume TASK-NNN`). Never auto-run them.
