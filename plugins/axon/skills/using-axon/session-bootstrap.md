<SUBAGENT-STOP>
If you were dispatched as a worker/reviewer for one concrete task, skip this orientation and
follow the dispatch.
</SUBAGENT-STOP>

### Using AXON (session bootstrap)

axon is a state-driven development workflow. State lives in `.planning/state.json` plus
`.planning/tasks/TASK-NNN/`, not in conversation memory.

#### Required rule

Before any command reads or changes task state, invoke `axon:task-state` and use its bundled
`preflight` CLI. Never hand-edit `state.json`. If the workspace is not initialized, stateful
commands ask whether to run `/axon:project init`; they never create `.planning` silently.

Shell hygiene (one bare command per tool call, for every shell call, not only state calls)
follows the `<AXON-COMMAND-HYGIENE>` digest block above.

#### Where the rest lives

The native-first choice rule (use the host's structured-choice control when it is callable;
presenting a choice ends the turn) and the full orientation (lifecycle, resolver, approval
modes, parallelism, every command) live in the `axon:interaction-contract` and `axon:using-axon`
skills. Load them with the Skill tool; for all other skills use the Skill tool too.

#### Entry points

- `/axon:axon [request]`: friendly front door; reads context and routes (read-only).
- `/axon:tasks`: task chooser for unfinished tasks (never auto-attaches).
- All commands and the task lifecycle: load `axon:using-axon`.

On Codex, Cursor, Antigravity, Gemini CLI or Copilot only the entrypoint spelling changes; command
behavior stays the same.
