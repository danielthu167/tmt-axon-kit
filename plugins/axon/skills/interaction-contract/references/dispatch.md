# interaction-contract — dispatch
Loaded on demand from skills/interaction-contract/SKILL.md.

Presenting the menu still ends the current turn. The destination command starts only after the host
delivers the user's selection in a subsequent turn or event, and it retains every unresolved guard.

When a host returns the user's native-choice selection (or the text-fallback numbered equivalent)
as the next user input, treat that selection as the user invoking the selected action. If the
selected option contains an AXON lifecycle command such as `/axon:plan TASK-NNN`,
`/axon:execute TASK-NNN`, `/axon:review TASK-NNN`, or their host aliases, load the matching `commands/` instruction and continue that workflow immediately.

Do not ask the user to type the command again, do not print a "copy/paste this command" instruction,
and do not stop after merely echoing the selected command. The user already selected it through the
native control or text fallback. Preserve the normal command guards: run preflight, respect
leases/runs, enforce approval and policy gates, and stop only when that next command itself
presents a new required choice or blocker.

This does not weaken HARD-GATE 2. The original menu turn still ends when the choice is presented;
dispatch begins only after the runtime delivers the user's selected option in a subsequent
message/event.

A recovery-menu or `/axon:task resume` selection that successfully resumes is likewise go-ahead for
a lifecycle `nextCommand` (destination keeps its guards). Missing or invalid `nextCommand` fails
closed. Non-lifecycle still gets a next-action menu. See `commands/tasks.md` step 6 and
`commands/task.md` `resume`.

**HARD-GATE 3 — Invocation is intent: don't re-confirm what the user already asked for.** When the
user **invokes an action command** (e.g. `/execute`, `/verify`, `/review`, `/discuss`, `/plan`) and the state
**guard passes**, that invocation *is* the go-ahead — run it. Do **not** stack a redundant "đồng ý / không?"
confirm on top of a command the user just issued; that is the robotic double-ask this contract
forbids. Specifically, when the user runs a command directly with a specific task ID (for example, `/axon-discuss TASK-NNN`, `/axon-plan TASK-NNN`, or `/axon-execute TASK-NNN`), the AI must skip any redundant confirmation or preview steps and proceed directly to execution or the next phase (e.g., brainstorming or planning) as long as guards are satisfied.
- Note on hosts: Claude Code = `AskUserQuestion` (shipped); Codex = `request_user_input`
  (Plan mode / runtime capability); Cursor = `AskQuestion` (Plan-Mode only);
  Antigravity = `ask_question` (confirmed, supports unlimited options);
  Gemini CLI = `ask_user` (single/multi-select); Copilot = no native ask tool → text fallback.

Ask **only** when a genuine decision is still **open** — something the command cannot infer
and that changes what happens:

- legitimately ask: execution mode not yet chosen (Subagent/Inline), ship level, a scope gate that
  was never approved, destructive `cancel`/`archive`, or an ambiguity that would change the outcome.
  If setup options (such as test strategy selection in `/plan`) are not yet configured, combine the configuration choice and the confirmation/go-ahead into a single unified selection prompt (e.g., choosing "Confirm with Auto tests" or "Confirm with Manual verification") rather than asking twice.
- do **not** ask: a plain "are you sure you want to run the command you just ran?" once the guard is
  green and no open decision remains. Fold any needed authorization **into** the open-decision
  question (the mode pick or setup choice doubles as the go-ahead) instead of adding a separate
  confirm. Concrete recurring case: a downstream skill's own gate (e.g. `executing-tasks`'
  `beforeExecute`) must not re-ask when the calling command's own open decision — an execution-mode
  pick, a scope+test-strategy confirm, a debug-scope confirm — was already, moments earlier, the
  user's one go-ahead with no new information in between; pass that fact through explicitly
  (e.g. `beforeExecuteAuthorization=confirmed`) rather than defaulting to "ask again to be safe."

This applies to **all six supported hosts** — Claude Code, Codex, GitHub Copilot, Gemini CLI,
Antigravity, and Cursor — and to **every command**. The rule of thumb: *one decision per
turn, and only when the decision is real.* A passing guard plus an explicit invocation means act.

**Codex note on HARD-GATE 3:** When the user invokes a command on Codex and the AXON guard passes,
that is sufficient — do not add a separate confirm. However, the Codex platform sandbox may still
prompt for each *shell command* if invocation hygiene is violated (see `skills/task-state/SKILL.md`
§ "Invocation hygiene" and `skills/task-state/references/invocation-hygiene.md`). These are two entirely separate sources of confirmation:
- **AXON confirm** (controlled by the agent, governed by interaction-contract): eliminated when a
  guard passes and no open decision remains.
- **Platform sandbox confirm** (controlled by hygiene): eliminated by resolving the plugin root
  to a literal path, avoiding chaining/pipes, and optionally granting one-time trust in settings.

Fix hygiene at the source. Never skip an AXON confirm gate to compensate for platform prompts.

**No-duplicate-confirm rule (cross-ref).** This is the same rule every command doc's
"No-duplicate-confirm" note points back to: a satisfied scope/spec/plan/mode/ship-level selection,
or an explicit flag standing in for it, authorizes that exact step once; do not re-ask the same
go-ahead again later in the same command or in any skill/subagent it dispatches into (see
`axon:task-state`'s HARD-GATE cross-reference for the state-CLI side of this same rule). A carried
ship choice selected in `/axon:review`'s combined readiness + ship question is such a selection:
the dispatched `/axon:ship` does not re-ask it unless new impact appears.

Both transports carry the same semantic choices:

- Native structured-choice stays at **2–3 options** and puts the recommended/default choice first
  when the callable control has that limit.
- A callable `ask_question` supports any number of options natively — use that capability for
  **all** menus regardless of the nominal host. Never hide candidates to fit a limit.
- Otherwise, if a decision has **more than 3** visible candidates, it **must use the text fallback**
  unless the callable runtime provides a native searchable/paginated picker that preserves
  every candidate. Never hide candidates merely to fit the native control. This includes a task
  chooser with more than three open tasks and broad command menus.
- Native UI: mark the first option as recommended. If the host automatically provides a free-form
  “Other” path, accept it for an explicit `TASK-NNN`, `b`, `q`, or genuinely custom input.
- Text fallback: Enter selects option 1; `b` goes back; `q` stops while preserving resumable state;
  `n` starts something new where applicable. Task choosers also accept an explicit `TASK-NNN`.
- A click or selection is the user's explicit choice. Never auto-run an option just because it is
  recommended.
- `--json` never invokes either transport.

This transport rule applies to task choosers, project decisions, confirm menus, and next-action
menus. Commands define the choices; this contract decides how they are presented. A task chooser
with 2–3 candidates may use native structured-choice; with more than 3 it uses the text fallback
unless a lossless searchable/paginated native picker is callable (Antigravity’s `ask_question`
qualifies — use it for any number of tasks without truncation).

