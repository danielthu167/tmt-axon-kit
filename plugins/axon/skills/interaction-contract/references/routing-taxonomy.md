# interaction-contract — routing taxonomy
Loaded on demand from skills/interaction-contract/SKILL.md.

### Soft size taxonomy (routing hint)

This is the single source for how big a piece of work is and which command it belongs to.
`/axon:explore`, `/axon:clarify` and the `/axon` front door all recommend and reorder from these
bands.

**What is single-source here, and what is not.** The *judgment* — the shape-of-work column below,
what makes something `tiny` rather than `small`, and where the boundary sits — lives only in this
table. A consuming command must not paraphrase it; it points here instead, so the judgment cannot
drift into four slightly different versions. The *band-to-command mapping* is deliberately the
opposite: it is a one-line shortcut (`tiny` → `/axon:quick`, and so on) that commands and user
docs may repeat freely, because repeating a name is cheap and a reader should not have to open
this file to learn which command a band points at. Repeating the mapping is fine; repeating the
reasoning is not.

| Band | Shape of the work | Destination |
| --- | --- | --- |
| `tiny` | Cause and target already known, one obvious edit, no design question left | `/axon:quick` |
| `small` | Clear enough to implement this session, but wants a short exchange or more than a handful of files; no tracked state, no ship gate | `/axon:work` |
| `medium` | Multi-step, worth resuming across sessions, needs kept task history or a review gate | `/axon:do` (fast-track) or `/axon:task new` |
| `large` | Several surfaces or subsystems, needs spec + review + ship | `/axon:task new` then `/axon:work TASK-NNN` |

The taxonomy is **advisory**. It decides which option is offered first and which is worth
mentioning at all; it **never blocks** a choice the user makes anyway, and it **never auto-runs**
the destination command — dispatch still goes through *Select-to-dispatch after any returned
choice* above. A consuming command may restrict this permission for its own menu and say so —
`/axon:explore` does, declaring that ordering never removes one of its outcomes; a narrower local
rule is not a conflict with this one.

Only one band carries a hard limit, and it is not enforced here: `/axon:quick` refuses work past
3 minutes / **3 changed files** and past its exclusion list, per `commands/quick.md`. When a
request sits on that edge, recommend `small` (`/axon:work`) rather than stretching `tiny`.

Bands are read from the work, not from the wording of the request. `/axon:work` is the default
when the work sits between `small` and a tracked band (`tiny` still goes to `/axon:quick`): it still verifies before its commit, and git history is its record. Offer
a tracked band (`medium`, `large`) first only when the work needs what only task state gives —
resuming across sessions, a kept task history, or a spec/review/ship gate — because task
state costs tokens on every later call. `/axon:plan` is always the last option and
`/axon:orchestrate` runs only when the user names it.

### Open tracked task

Picked or resumed task: menu `/axon:work TASK-NNN` first, `nextCommand` second, ending the turn,
only if `nextCommand` is discuss/plan/execute (no code yet), no spec/plan/orchestrate was asked
for, and no `plan.review` lock. Whatever the goal's size. It keeps the task's id and runs where
`execution-guard` places it. `nextCommand` already `/axon:work TASK-NNN`: dispatch it.
Else dispatch `nextCommand`, no extra menu.
