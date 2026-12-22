# interaction-contract — checkpoints
Loaded on demand from skills/interaction-contract/SKILL.md.

## Tracked workflow checkpoints inventory

Every tracked command and task-owning milestone that mutates state or writes artifacts before presenting a human decision or terminal handoff must invoke `checkpoint TASK-NNN --kind <kind> [--artifacts <manifest>] [--pending-decision <json>]`.

| Milestone | Command / Skill | Checkpoint Kind | Artifact Manifest | Human Pending Decision | Notes |
|:---|:---|:---|:---|:---|:---|
| Task creation | `commands/task.md` | `task_created` | `.planning/tasks/TASK-NNN/task.md` (+ any task file already written, e.g. `spec.md`) | No | Baseline task state committed |
| Peer link selection | `commands/task.md` | `peer_link` | (state-only) | Yes | Recorded before presenting peer chooser |
| Do scope handoff | `commands/do.md` | `scope_handoff` | `.planning/tasks/TASK-NNN/task.md` | Yes | Scope/strategy choice |
| Debug findings | `commands/debug.md` | `debug_findings` | `.planning/tasks/TASK-NNN/debug.md` | No | Persists debug log before review |
| Verify evidence | `commands/verify.md` | `verify_evidence` | (state-only) | No | Evidence recorded before handoff |
| Spec handoff | `commands/discuss.md` | `spec_ready` | `.planning/tasks/TASK-NNN/spec.md`, `.planning/tasks/TASK-NNN/summary.md` | Yes | Spec approval choice |
| Plan handoff | `commands/plan.md` | `plan_ready` | `.planning/tasks/TASK-NNN/plan.md`, `.planning/tasks/TASK-NNN/summary.md` | Yes | Plan approval choice |
| Execution complete | `commands/execute.md` | `execute_complete` | `.planning/tasks/TASK-NNN/summary.md` | No | Work summary before review handoff |
| Review ready | `commands/review.md` | `review_ready` | `.planning/tasks/TASK-NNN/summary.md` | Yes | Review & userReadiness prompt |
| Orchestrate milestone | `commands/orchestrate.md` | `orchestrate_milestone` | `.planning/tasks/TASK-NNN/summary.md` | No | Subtask/milestone handoff |
| Ship choice | `commands/ship.md` | `ship_choice` | (state-only) | Yes | Final ship/merge/discard choice |
| Before execute | `skills/executing-tasks/SKILL.md` | `before_execute` | (state-only) | No | Pre-execution state & lease |
| Progress checkpoint | `skills/executing-tasks/SKILL.md` | `progress` | (state-only) | No | Subtask progress milestone |
| Branch finish choice | `skills/finishing-a-development-branch/SKILL.md` | `ship_choice` | (state-only) | Yes | Branch resolution choice |

Delegated skills (`executing-plans`, `subagent-driven-development`, `orchestrated-authoring`, `requesting-code-review`) delegate checkpoint responsibility to their callers (`executing-tasks`, `orchestrate`, `review`).
Untracked commands (`quick.md`, ad-hoc chat) do not operate on tracked tasks and are excluded from checkpoint requirements.


