# Improve mode ("Help improve AXON")

A machine-global opt-in, default **off**, never prompted for. It lives in
`~/.axon/config.json` (honours `AXON_KIT_HOME`) under the key `improve`, so it applies to every
repo and every host on the machine.

- `improve on --axon-repo <abs path>` turns it on and names the AXON repo whose `.planning`
  receives the tasks. `improve off` turns it off. Both keep host approval.
- `improve status [--json]` reads it. `preflight` carries `improve: {"enabled": bool}` on every
  branch.
- `improve report --kind flow|suggestion --summary "<one line>" [--detail "<what happened>"]`
  files one report (the printed summary and task title are cut to 160 characters; the task scope
  keeps the full text when `--detail` is absent). Always exits 0 and prints at most one line:
  `[axon-improve] created TASK-NNN: …` or `[axon-improve] noted on TASK-NNN: …`.
- Never silent: on every such line — from the agent's own report or an engine auto-filing — the
  agent tells the user in one line (task id + summary) and asks once whether to fix it now, then
  keeps working on the user's task while waiting.

## What gets reported

| Kind | Who reports | When |
| --- | --- | --- |
| `engine` | the state CLI itself | an uncaught exception, or a refusal (exit 2) from a lifecycle verb that is not a usage refusal (`axon_state.core.is_usage_refusal`): `transition`, `approval`, `evidence`, `ship`, `lease`, `checkpoint`, `plan-review`, `resume`, `progress` |
| `flow` | the agent | AXON made you retry, work around a gate, call an effect by hand, or guess a path/command |
| `suggestion` | the agent | a clear AXON optimization, with no error |

Never report the user's own project bugs, and never report lookup/usage mistakes (unknown task id,
bad flag, invalid transition, missing approvals with a fix hint, lease not held or gone, a ship gate
or state refusal that names its fix step such as missing review/verify/userReadiness or
`ship create-mr` not run, a malformed `--pending-decision`, a checkpoint that left this task's own dirty files out of `--artifacts`).

## Dedupe

The fingerprint is the first 12 hex of sha256 over `kind|summary`, with the summary case-folded,
whitespace-collapsed, path-like tokens (anything with `/` or `\`, or a bare file name with a common
extension) replaced by `<path>`, a comma list of those collapsed to one `<path>`, and digits
replaced by `N` — so the same error with a different file list dedupes. The engine hashes the full
message; only the stored/printed summary is cut to 160 characters (engine capture and
`improve report` alike). The fingerprint is stored as `externalRef improve:<fp>`. An
open task with that ref gets an `improve_occurrence` event (committed through the normal planning
sync) instead of a new task. Once that task is closed, the next occurrence opens `improve:<fp>-2`,
then `-3`, and so on.

Changing this normalization changes fingerprints — for any summary with a path-like token, and for
engine messages longer than 160 characters. An improve task still open under an older fingerprint
does not receive later occurrences: re-point it with `update TASK-NNN --external-ref improve:<new fp>`
while it is being worked, or close it and let the next one open fresh.

## Hosts

Engine capture runs inside the shared state CLI, so every host gets it. Flow/suggestion reports
need the agent to know the mode is on: Claude Code gets the `<AXON-IMPROVE>` session-start block;
hookless hosts (Codex, Gemini CLI, Antigravity, Cursor, and Copilot until its hook is verified)
only when the agent reads `preflight.improve.enabled`. The minimum on every host is engine capture.
