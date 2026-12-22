# Session focus and claims
Loaded on demand from skills/lean-core/SKILL.md.

## Why the context id exists

Two chat sessions open on one checkout share a single global focus pointer. Whichever session
selects or creates a task last would otherwise move the other session's focus without notice. The
session context id gives each session its own focus.

- The id comes only from the session-start payload (`<AXON-SESSION-CONTEXT>`). It is also the
  session's identity: `lease` refuses a `--holder` that differs from it.
- Forward it on the call that reads the candidates **and** on the `select` or `resume` that the
  returned choice triggers. A chooser that reads with the id and mutates without it answers for
  this session, then lands the change on the shared pointer.
- A host that emitted no id uses the global pointer. Say that this machine cannot tell sessions
  apart; do not describe the sessions as isolated.

## Resolver result `incompatible`

`resolution=incompatible` means this session has a focus of its own and that task does not satisfy
the command's guard, usually because a peer finished it. Report the focused id with its real status
and step, then stop. Do not fall through to another compatible task: that task belongs to whichever
session touched it last.

## Claim versus lease

A task context may carry `heldBy`. Its `kind` decides what the hold means.

| `heldBy.kind` | Meaning | What to do |
| --- | --- | --- |
| `claim` | A soft presence mark: some session picked this task. Often the same user's earlier window. Visible only on the same machine and control root. | Say who holds it, on which host, and since when. Offer: pick another task, wait, or take over with `lease TASK-NNN unclaim --holder <session> --context <session> --force`. |
| `lease` | A real blocker: another session is executing the task. | Stop. Do not load a step command. Mention `lease TASK-NNN release --holder <session> --force` only when the user deliberately affirms a takeover of a dead or hung session. |

`unclaim` never clears a lease. A forced release can steal a live run, so it is a high-impact action
with its own confirmation.

## Resume does not approve gates

A non-force `resume` only lifts `paused`, `blocked`, or `failed`. Scope, plan, lease, and every
other guard of the destination command still apply afterwards.
