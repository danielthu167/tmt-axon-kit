---
description: "List unfinished tasks and ask which one to continue"
argument-hint: "[--context <id>]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


Invoke `axon:lean-core` — the only skill this command loads. The menu format follows it; full
lifecycle commands still use the interaction-contract skill.

1. Run canonical preflight, passing `--context <id>` when supplied. If state is uninitialized, show the exact `.planning` path and ask
   whether to initialize; on approval invoke setup, rerun preflight, then continue.
2. Run `<literal-axon-root>/scripts/axon-state.cmd --repo . list --context <literal-context-id>`
   (drop the flag only when the session context carried no token). `list` marks the focused task
   and prints which focus it is; without the context it marks the shared global pointer, so the
   chooser highlights a task this session is not on.
3. If no open tasks, offer `task new "<work-description>"` (and other empty-state actions as
   today). Presenting that empty-state menu **ends the turn**.
4. Otherwise offer these semantic choices through the `axon:lean-core` **Display convention**, marking active, leased/running, and
   suggested-next tasks. When `list` prints `Suggested next: TASK-NNN (...)`, put that task
   **first**, label it `(Recommended)`, and name it plus its reason (step, or `code dở trong worktree`) in
   the summary; with
   `Suggested next: —` mark nothing recommended. A `Suggested upstream: TASK-N (step) @ <repoRoot> -> <cmd>` line
   (`peerSuggestions[]`) is another repo's task: offer it as its own choice, never match it to a local row by id,
   and select/dispatch it with `--repo <repoRoot>`. `waitingOn: upstream-peer` blocks dispatch (see below). **Do not paste the raw `list` table as the user-facing answer unless the
   user explicitly asks for raw output.** First summarize the situation in 1-2 conversational lines
   (for example: how many open tasks exist, which one is suggested next, and whether any are leased
   or running), then present the chooser. For four-or-more tasks, state that native requires
   lossless search/pagination; otherwise use complete fallback. The fallback must still list every
   candidate with its canonical `TASK-NNN` id, title, status/step, and next command in a readable
   form, plus each task's `peers` (repo, id, step, `[unlinked]` for externalRef-only siblings). Listing is read-only, but you must ask for a task or action — do not stop at the list.
   **Exactly one open task is not an exception:** still present the chooser and stop. Do **not**
   inherit sole-task auto-attach from the generic resolver.
5. Presenting the chooser **ends the turn**. Do not call `select`. Do not read task artifacts beyond
   what the list already showed. Do not load any `commands/<step>.md`. Do not run the task's step
   command. Wait for an explicit user choice in a **later** turn (`TASK-NNN`, menu index, or native
   selection).
6. **Only after** that later-turn user choice of a **task id**:
   - Persist focus with `select`, preserving `--context` when supplied: run
     `<literal-axon-root>/scripts/axon-state.cmd --repo . select TASK-NNN --context <literal-context-id>`
     when a context was supplied; otherwise run the legacy global `select TASK-NNN` form. This is a
     light action: report it, no confirm.
   - Read only its canonical lifecycle projection, `summary.md`, and `progress.json`.
   - If the task is paused, blocked, or failed, present the required recovery decision. A foreign live lease or incompatible destination guard stops further action and reports the blocker.
   - When the user chooses **resume** from that recovery menu, run non-force
     `<literal-axon-root>/scripts/axon-state.cmd --repo . resume TASK-NNN --context <literal-context-id>`
     (drop `--context` only when the session carried no token) as the routine/reversible action.
     After resume succeeds, re-read the task projection
     (`status`, `step`, `nextCommand`, `waitingOn`, `heldBy`). Do **not** load a step command yet —
     continue with the `heldBy` / fail-closed / select-to-dispatch bullets below (same order as an
     active-task pick). Resume does not soft-approve destination gates (scope, plan, lease, etc.).
   - When the task context has `heldBy` other than `null`, do **not** treat that as a reason to load
     a step command. Read `heldBy.kind`:
     - **`heldBy.kind == "claim"`** — soft presence mark. Say who holds it (`heldBy.holder`), on
       which host (`heldBy.host`), since when (`heldBy.since`), then offer three peer choices: pick
       another task, wait, or **take over** with
       `lease TASK-NNN unclaim --holder <session> --context <session> --force`. When `heldBy.host`
       matches this machine, put take-over first (Enter default); when it is another machine, wait
       is the reasonable default. A "other session" claim is often this user's prior window — do not
       present it as an error. Claims are visible only on the same machine/control root.
     - **`heldBy.kind == "lease"`** — real blocker. Another session is **executing** this task
       (live lease — `heldBy.holder`/`heldBy.host`/`heldBy.since`). Stop; do not load a step
       command. Only if the user deliberately affirms takeover (they know the other session is
       dead/hung) mention `lease TASK-NNN release --holder <session> --force` — a **strong**
       action that can steal a live run. `unclaim` does **not** clear a lease.
   - If `nextCommand` is missing or invalid, fail closed: report the task's exact status/step and
     stop — do not guess a destination command.
   - Otherwise the explicit task pick **or successful recovery resume** **is the go-ahead** — do not
     ask the user to confirm the same step again. When `nextCommand` is a lifecycle step command
     (`discuss`, `plan`, `work`, `execute`, `verify`, `review`, `ship`, or `debug` with this `TASK-NNN`,
     whatever host prefix it carries), give a one-line summary (plus one line on `waitingOn`
     when set, and "the engine could not judge from this machine" when `visibility` is `unknown` —
     never "checked and fine"), then load `commands/<step>.md` and continue that workflow now, with
     every guard it carries (preflight, lease, policy, approval, blocker). No second next-action menu.
     Exception: when routing-taxonomy § Open tracked task (interaction-contract) applies,
     present its work-first menu instead and end the turn.
   - When `nextCommand` is **not** a lifecycle step command (`task show …` — e.g. `waitingOn:
     scope-approval` or `upstream-peer` — `task resume …`, or `tasks`), report and present the
     next-action menu with it as the recommended option; that menu ends the turn.
