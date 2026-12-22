# task-state — session focus
Loaded on demand from skills/task-state/SKILL.md.

1. **Where the id comes from.** On a host that names its own session, the session-start payload
   carries it between `<AXON-SESSION-CONTEXT>` tags. Copy that value verbatim. Never invent one,
   never derive one from the checkout path, working directory, PID, or terminal, and never reuse an
   id you saw in another session — each of those either fails to distinguish two windows on one repo
   or actively hijacks the other session's focus. There is no way to look the id up after the fact:
   if the session context did not carry one, this session has none.
2. **Where it must be forwarded.** Every state call that reads or moves task focus:
   `preflight`, `resolve`, `create`, `select`, `next`, `status` (including `status --all`), `list`,
   `report`, `continue`, `resume`, `lease`, `show`, `end`. A command that reads focus with
   `--context` and then mutates it without is the same bug in slow motion, so carry the id through
   to the follow-up mutation, including the one a chooser's returned selection triggers. `lease`
   carries extra weight beyond routing: once a lease's identity is `session`, the engine treats the
   forwarded id as this session's **identity**, not just its focus token — it rejects a `--holder`
   that does not match `--context`, and a mismatched host/holder pair from a later call on the same
   lease.
   In JSON output (`list --json`, `report --json`, `status --all --json`), `focusedTaskId` is the
   focus actually used for routing and `activeTaskId` stays the legacy global pointer — read the
   first one when you need to know what a no-ID command would target. `focusedTaskStatus` rides
   alongside it in all three: a `completed`/`cancelled` value there is why an id you were shown has
   no row in the default listing.
3. **Explicit ids are independent of focus.** An explicit `TASK-NNN` wins over any focus, with or
   without `--context`. Passing both is normal and correct: the id decides the target, the context
   decides which session's focus the follow-up mutation updates.
4. **No id is a supported state, not a degraded one.** When the session context carried no token —
   a host with no session surface, a direct CLI call — omit `--context` entirely. Behaviour then is
   exactly today's legacy global `activeTaskId` path, unchanged. Do not substitute a made-up id to
   "get isolation". Never tell the user their sessions are isolated when the host emitted no token —
   say plainly that this host shares one global focus.

The engine bounds the id because it is persisted to disk and echoed back in CLI output: at most
128 characters from `A-Z a-z 0-9 . _ : @ / -`, starting with a letter or digit. No spaces, ASCII
only. An id **you pass** that breaks that shape is rejected outright, with a message naming the rule.

Focus itself lives in `.planning/runtime/focus.json`, which is **not** committed — it belongs to
this machine, while `state.json` is pulled from the remote. That asymmetry is why a focus entry
**already on disk** is treated as untrusted input and handled gently: another AXON version may have
written the key, and a peer archiving a task is enough to leave a well-formed entry pointing at an
id this checkout no longer has. Such an entry never blocks a write and is never silently deleted by
another session's write. `doctor` reports it, and `doctor --fix` clears it and names what it
removed. Do not "repair" such an entry by hand; run doctor.

Which diagnosis you get says what is actually wrong — quote the right one or the user greps for a
code that never appears:

| What is on disk | `doctor` code | Routing |
| --- | --- | --- |
| Key shape this version does not recognise | `unroutable_focus_context` (warning) | ignored; context falls back to the global pointer |
| Well-formed key, task not in this workspace's index | `foreign_focus_context` (warning) | ignored; context falls back to the global pointer |
| Well-formed key, task is here but `completed`/`cancelled` | `terminal_focus_context` (warning) | **still routed on**, so the command's own guard says "cannot … a terminal task" |
| Global pointer at a terminal task | `terminal_active_task` (error) | still routed on, same reason |
| Value that is not a task id string | none — a known gap | dropped while loading, and gone from disk after the next write |

The terminal row is deliberate: dropping such a focus would move the session onto whatever the
global pointer holds — some other session's task — and a loud refusal is the better failure. For
the same reason, a command whose **session focus** exists but does not satisfy its guard reports it
as `incompatible` (naming its real status/step) instead of quietly resolving to the global pointer;
the global fallback is only for a context that has no focus of its own.

**Know the limit of that row.** When *this* workspace terminalizes a task through `cancel`,
`archive`, `ship`, or `transition --to done` the engine removes every focus reference to it, by
design — so the terminal row covers entries the engine did not clear: a `state.json` pulled from a
peer that finished the task on their side, an older AXON version, a hand edit, or a
`transition --status cancelled` that never passes `--to done` (that one leaves the reference in
place, and the routed-on guard is what you then get). In the cleared case
those sessions do fall back to the global pointer; nothing pretends otherwise, and `list`/`report`
label it `Active (global fallback)` rather than `Focused (this session)`. Say that plainly instead
of promising a refusal that will not come.

When the user does not remember the task, run:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . list --context <literal-context-id>
```

Offer open tasks as semantic choices through `axon:interaction-contract`. For four-or-more tasks, state that native requires lossless search/pagination; otherwise use complete fallback. Read a task's `summary.md` only after selection.

When surfacing tasks to the user, follow the canonical id-render rule in
`interaction-contract` § Task-id render rule: echo each `TASK-NNN` id verbatim — never abbreviate,
re-pad, or invent one.

