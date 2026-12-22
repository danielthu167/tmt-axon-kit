---
name: cloud-dispatch
description: "Use from any command that reads or edits source. Run this skill's Gate first (`cloud get --host <id> --gate`) and load the rest only when the result is `cloud`; then the kinds apply."
user-invocable: false
---

# Cloud Dispatch

## Gate

Run `cloud get --host <id> --gate --json`. `cloud`: continue to Dispatch. `local`: return to the
command, printing `line` only when it is not empty (mode `off` prints nothing). `stop`: print `reason` and stop. execute and orchestrate run
`cloud_launch.py route --host <id> --mode <mode> [--cloud] [--inline] --tasks N`, the mode from their own `cloud get`.
If a call fails or a round cannot finish or verify: under `only` stop, never run the task locally in its place; under `prefer` say why and work locally. Print the `warning`. Mode off: print only when work runs elsewhere, stops, or falls back, with the reason. Work in another repo than `.`: use `--repo <target>` on every call; a `cloud` gate never means silent local work. The cloud reads the pushed revision plus the bundled working tree; `launch` stages untracked source first (not `artifacts`, not secrets).

## Kinds

- `write`: the cloud edits and a patch returns.
- `explore`: the cloud reads and a report returns.

`explore` purposes (`--purpose`): `spec-check`, `plan-author`, `plan-review`, `review`, `verify`, `research`; see the reference.
Both use Brief and `accept`. For `explore` no patch returns: skip the patch parts of steps 4 and 5, read the report headless, spot-check it, still do step 6. With no task, use `cloud_brief.py build` on the Work Summary.

## Local role

Dialogue, planning-state writes and the state CLI stay local. Under mode `only` the agent
does not edit workspace source (a PreToolUse guard enforces it); no Bash file-write bypass.

## Loop rules (session backend)

No question to the user between launch, wait, check, fetch and accept; ask only after every automatic path fails.
Stop on a GitHub-origin repo (`origin` on github.com). The non-moving completion probe is the browser page read, saved to a file and parsed by `cloud_launch.py check --page-file <file>` (0 done, 2 running, 3 unknown). The headless read never happens on a running write session: `fetch-result` requires a `done` page file (P13). `affected` runs locally only, never in cloud verify.

## Dispatch

1. Brief: `<literal-axon-root>/scripts/axon-state.cmd --repo <target> cloud brief TASK-NNN --host <id> --kind <kind> --out <file> --verify-out <file>` (`--round-note TEXT` scopes a write round to part of the plan); the cloud never touches `.planning`. Errors stop.

   **API branch (`backend="api"`):** follow `references/api-backend.md`; run `python3 scripts/cloud_api.py run --repo <target> --host <id> --brief <file> --verify <file> --kind <kind>` with its purpose/nonce/output flags. The runner filters env, holds provenance, validates scope and applies verified patches. Skip session steps 2–5; go to step 6.
2. Session launch: `cloud_launch.py launch --brief <file>` with `--delete-brief`, `--model`, `--effort` and `--artifacts` from `cloud get --host <id> --json`. Exit 2 prints `{"error","stage"}`: `start` may be relaunched after a fresh brief (`--delete-brief` removed it); `banner` means a session may run, so read the terminal first. Record `cloud session record TASK --session <id> --url <url> --kind <kind> --nonce <nonce> --state launched` (`references/session-registry.md`).
3. Wait. Explore never sleeps first: run `fetch-result` right after launch; its read blocks until the session reports, and running/unknown fetches again. Write waits in slices of 2 minutes (at most 9 minutes) within `waitBudgetMinutes`: `cloud_launch.py wait --minutes <slice> --url <url>`. Each slice ends with `check --page-file` for writes; only `done` permits `fetch-result`. Retry running/unknown until the deadline, then stop and print the session URL. Heartbeat via `--heartbeat-lease TASK --holder H --context C --ttl S`. A heartbeat repeats the `--ttl` used at acquire.
4. Fetch the patch headless: `cloud_launch.py fetch-result --session <id> --nonce <n> --kind write --page-file <file> --out <p>.patch` requires Chrome done proof; explore needs no page gate. Fallback: Terminal via `references/channel-ladder.md` (`cloud_launch.py extract-patch --file <file>`). Session reports carry `CLOUD-PROOF`; `accept` validates `proof_of_cloud` and the nonce. Never apply a patch repaired by hand. Spot-check explore claims.
5. Pass the patch's files (`git apply --numstat`) to `scope_violations` before applying it. Run `git apply --check` on the patch before applying it, using `--unidiff-zero` for both check and apply, then `cloud_launch.py verify-applied --patch <file>`; rollback a mismatch with `git apply -R --unidiff-zero`. `accept` performs these checks. Check `git diff --name-only <base>...<branch>`.
6. Evidence: Cloud claims are not evidence. Under `prefer` and `off`, re-run verify locally; under `only`, a fresh cloud `verify` session replaces the re-run. Review gate applies.
