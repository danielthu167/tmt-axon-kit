---
description: "Wrap up this session: stop running work, record it in a task, save the session's files, then end"
argument-hint: "[--note \"<text>\"] [--dry-run]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


Invoke `axon:lean-core` — the only skill this command loads (its choice rules are the
interaction-contract digest for light commands). Light action, no confirm: resume reverses the
pause and a WIP push only adds to the task's own branch. The invocation authorizes every step once;
a `/axon:ship` it calls keeps its own gates. Never write **host memory**: the task is the record.
`--dry-run`: steps 1-3 read-only (step 2 reads statuses and stops nothing), print what 4-8 would
do, stop.

1. Run `preflight --context <session>`; pass the same `--context` to every call below that takes it.
2. **Running work, status first.** For every subagent, background shell command, workflow, monitor
   and AXON or cloud run this session started: read its last status (finished with its result or
   last output line, still running, failed with the error), then stop it with the host tool
   (`TaskStop` or its equivalent; AXON runs are stopped by `end`). Keep one line each for step 7.
   What cannot be stopped is reported as still running, never as stopped. Close browser tabs this
   session opened.
3. **Inventory**, from this conversation: every repo written (workspace and linked repos), the
   exact paths changed in each, paths that also carry another session's hunks, generated files kept
   local by the repo's rules (path only), unfinished items, answers the user still owes, lessons.
4. **Task.** Held tasks (lease, claim or focus of this context) get the items through
   `note TASK-NNN "<items>"`. None held but work is unfinished → `create` **one task** for all of it
   (`--scope` the items, `--attach` only files wholly this session's, `--context`). Nothing held and nothing unfinished →
   no task; say so in the recap.
5. **Save files, per repo.** Review and verify fresh → `/axon:ship TASK-NNN` at the repo's ship
   level. Otherwise `wip push TASK-NNN --path <p>… [--patch <file>]`: for a file another session
   also edits, write a patch holding only this session's hunks of `git diff HEAD -- <file>`. WIP is
   **no MR**, no merge, **never --force**; a refused push leaves the files local and its reason
   goes in step 7. WIP lands on `wip/<task branch>`, built on the last WIP or the task's base, never
   on local checkpoints. A worktree task instead commits in its own worktree and pushes its branch
   with plain `git push`. `.planning` changes go through the engine's planning sync.
6. **Lessons**: apply the repo's own rule (its host project guide) or add them as next steps.
7. **Handoff text** per task: **Done** (what, where, verified how); **Waiting on** (user, another
   repo, a system); **Next steps** in order, each a command or file; **Assumptions** to check;
   **Running work** from step 2; **Files** (saved: branch @ sha or MR; left local: path and why).
8. `end --context <session> --note "<handoff text>"` for every task touched, then the recap: ≤3
   lines per task (id · title · step, pushed branch @ sha or MR, `/axon:task resume TASK-NNN`)
   plus anything not saved or still running and why. End with the lean-core next-action menu.
