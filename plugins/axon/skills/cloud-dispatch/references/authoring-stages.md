# Authoring stages under mode only

Loaded by discuss, plan and orchestrate when the Cloud gate returned `cloud` and the mode is `only`. Spec and plan text are authored by fresh `explore` sessions; the cloud never touches `.planning`. Local launches, waits, reads, saves and records gates. The stage list is `CLOUD_STAGES` in `scripts/cloud_brief.py`.

## Route
Before each stage run `cloud_launch.py route --host <id> --mode only --command spec-check` (or `--command plan-author`). `stop` prints `reason` and stops.

## Dispatch
1. `cloud brief TASK-NNN --host <id> --kind explore --purpose <stage> --out <file> --verify-out <file>` (`--purpose spec-check` or `--purpose plan-author`); keep `nonce`.
2. Launch, wait and fetch as `cloud-dispatch` Dispatch steps 2-4, headless read only.
3. `cloud_launch.py accept --kind explore --purpose <stage> --doc-out <control-root>/.planning/tasks/TASK-NNN/<spec.md|plan.md>`, with the other flags as `cloud-dispatch` pins them.
4. The saved file is the accept output, never retyped. If only the Terminal rung returned text, stop (wrapped text is not saved).
5. An exit 2 names `failedCheck`: print it and send one fresh brief; a second failure stops.

## spec-check
- Before the brief, write a draft `spec.md` locally (title plus `## Goal` with the approved scope).
- Save with `--doc-out .../spec.md`.
- `QUESTIONS` above 0: discuss asks the user the `## Open questions`, writes the answers verbatim to a scratch file and sends a fresh spec-check brief with `--answers <file>`; the cloud integrates them. Local never edits the `spec.md` body under `only`. Orchestrate blocks.

## plan-author
- Save with `--doc-out .../plan.md`, then the usual `plan_ready` checkpoint, `plan.before:approve` check and plan-review.
- Run `accept --purpose plan-review` with `--doc-out .../plan-review-findings.md`.
- After a `CHANGES` verdict run a fresh `plan-author` brief; the engine reads the findings file itself.
- The brief refuses a fourth round ("fourth round never starts"): print every round's Critical findings and stop. There is no "revise once more" question under `only`.

## Spot-check
The saved text is a cloud claim: the plan-review session re-opens each cited line. Locally read only the lines a finding cites, never the source tree.
