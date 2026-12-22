---
description: "Run fresh verification for a task or changed workspace"
argument-hint: "[TASK-NNN] [--changed]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before verifying, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Follow `axon:interaction-contract`: this is a read-only command — run verification
immediately, then show the next-action menu; no confirm, no journal entry.

No-duplicate-confirm: this command never confirms (read-only/light action); do not add a confirm
prompt here or in any skill it invokes.

`--changed` can run without `.planning` and uses the current git diff.

**Two roles, not a lifecycle step.** `LIFECYCLE_COMMANDS` in the engine has no `verify` step —
the chain is `executing → review → ship`. This command runs in two places: while code is being
written (`step=executing`), to learn early what broke; and as the repair when the engine reports
`waitingOn=stale-evidence` and points `nextCommand` here, meaning a later commit invalidated the
recorded evidence. The ordinary path to ship never calls it by hand: `/axon:review` runs
verification on its clean path and records both evidence kinds together.

When a task is supplied or must be resolved, invoke `axon:task-state` and run canonical
preflight:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --host <host-id> TASK-NNN --context <session> --include evidence
```

Read `cloud` from this payload: when `mode` is not `off`, put `cloud <mode> (<source label>)` and the phase split of `skills/cloud-dispatch/references/mode-line.md` in the start line; print a non-null `warning` always.

The `evidence.verify` block (`{status, fresh, reason, headSha, baseSha, bindingHash}`) is the
prior-verify read used by **Reuse a fresh verify** below; do not call `evidence TASK-NNN status`
again for it. The payload is advisory — `evidence … record` re-checks everything in the engine.

**Reuse a fresh verify — do not rerun.** For a resolved task, when `evidence.verify.fresh=true`
and `status=PASS` (the engine recomputed the `bindingHash` from the current task — fileScope,
scope, links, dependsOn, contract — and it matched, on the same head and base), report "verify
evidence already fresh" and **do not** rerun the suite or record again. Otherwise choose the run
depth with the rules below.

If uninitialized, ask whether to initialize; declining should suggest `--changed`
instead. An explicit ID wins. Without an ID, show this session's focus task; otherwise use the sole
compatible task directly or require selection from multiple tasks.
A preflight `resolution=incompatible` **stops here** — see `axon:task-state` § *Mandatory command
preflight*, step 3: this session's own focus does not satisfy the guard, so report it and ask; never
fall through to `compatibleTasks`, which holds another session's task.
If the resolved preflight task has `waitingOn=external-inline-merge`, stop and surface its
`nextCommand` (`/axon:task show TASK-NNN`). This is an externally untracked inline merge with
missing AXON ship proof; do not retry verification, execute, or ship, and do not suggest reset or
mode switching. The engine remains fail-closed.
A lease/run is displayed for context but
does not block this read-only verification. Determine scope from the task branch/worktree.

For a resolved task, run

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . worktree validate TASK-NNN --json
```

immediately after
resolution, before expensive policy hooks or verification commands. On failure, surface the
structured engine payload unchanged. If its `nextCommand` is `/axon:task show TASK-NNN`, stop and
surface that safe route; do not retry verification, execute, or ship, and do not suggest reset or
mode switching. Otherwise stop and suggest `/axon:execute TASK-NNN`; do not record evidence.
`--changed` skips this task-specific workspace probe because it is intentionally
untracked and can run without `.planning`.

The payload's persisted `workspace.executionScope` is the source of truth for where to run the
suite (main checkout vs task worktree/branch). A non-blocking `leaseScopeMismatch` field may be
present when a live lease claims a different scope than the persisted one — surface it as a
diagnostic note rather than silently trusting either side.

**Policy firing point — `verify.before:run`.** For a resolved task, before running the suite fire
`policy check --when verify.before:run --changed "<task fileScope>"`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when verify.before:run --changed "<task-file-scope>"
```

A `block` **stops**
verification (surface the message); `warn` proceeds; no rule / `ok` → continue. (`--changed` runs
without a task skip this.) This gate is **also engine-enforced, fail-closed**: recording verify
evidence (`evidence … record --kind verify`) re-fires `verify.before:run` and refuses (exit 2) on a
`block`, so a host that skips this prose still cannot record a blocked verify.

**Cloud mode (`only`).** For a resolved single task, after `worktree validate`, read `mode` from preflight `cloud.mode`; `off` and `prefer` keep the local run below. Mode `only`:

```text
python3 <literal-axon-root>/scripts/cloud_launch.py route --host <id> --mode only --command verify [--flag <name>]...
```

`--changed` stops under mode `only` with the route reason (pass it as `--flag changed`); print the reason and stop. `stop` for any reason: print it and stop, never run the suite locally in its place. `cloud`: run a fresh session with the `axon:cloud-dispatch` skill Dispatch, kind `explore`, `cloud brief TASK-NNN --host <id> --kind explore --purpose verify --out <file> --verify-out <file>` (exit 2 on untracked files: `git add` them), then `accept --kind explore --purpose verify --head <headSha> ...`. Record only when the local head still equals `headSha`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN record --kind verify --status PASS --checks "<evidenceChecks>"
```

`<evidenceChecks>` is the string `accept` printed (`cloud-claimed;session=...`). `verify.before:run` still fires first.

Invoke `axon:verification-before-completion`, run relevant tests/lint/type-check/build
fresh, and report evidence. Do not change lifecycle state.

When verification PASSES for a resolved task, record verify evidence so `/ship` can trust it
without re-running the suite:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN record --kind verify --status PASS --checks test,lint,build
```

After recording verify evidence, fire `policy check --when verify.after:evidence` (advisory).
Skip this call when `"verify.after:evidence"` is absent from the `policyEvents` list in the
`preflight` payload — with no rule registered it only ever answers `{"status":"ok","results":[]}`.
This applies to `after:` events only; never extend the same skip to `verify.before:run`, which
this command also fires — that call stays mandatory regardless of `policyEvents`.

Verify evidence records **independent** of review evidence — you can run and record verify at any
step (including `executing`), even before a review exists or when the last review's verdict was
`CHANGES REQUIRED`. This lets a fix-and-verify loop iterate without waiting on a review pass. The
`review → ship` transition is the only place both are still enforced together (fresh, PASS, same
base) — recording verify here never bypasses that ship gate.

For axon Python changes, use `plugins/axon/scripts/run_tests.py`. During iteration,
`affected --changed <files...>` or `fast` is acceptable. The prior-verify read is the preflight
`evidence.verify` block (see **Reuse a fresh verify** above), then decide:
- Prior verify PASS still fresh (same head, base and `bindingHash`) → nothing to run.
- No prior verify PASS on this base (first verify on the task) → run `all`.
- Base went stale since the last verify (default branch moved, rebuild done) → run `all`.
- Otherwise (subsequent verify in the same fix-and-verify loop, prior PASS still fresh on this
  base) → `affected --changed <fix files...>` is enough; still record PASS evidence — trust
  `run_tests.py`'s own escalation to `all` for cross-cutting/unknown changes.
A failure that looks like an upstream change — a dependency's behaviour, a deprecation, a
platform limit — is checked through `axon:researching-the-web`, not asserted from memory, and the
`RSCH-…` code goes in the evidence note. Nothing here becomes mandatory: a run whose checks all
pass looks up nothing.

(list the checks you actually ran). This stamps the task branch HEAD and the current default
branch base; a later code commit makes it stale automatically. For a resolved task, persist the `verify_evidence` checkpoint:
`<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind verify_evidence`
`--changed` runs (no task) do not
record evidence. End with the interaction-contract next-action menu (e.g. `/axon:review
TASK-NNN`, `/axon:debug TASK-NNN "<symptom>"`).
