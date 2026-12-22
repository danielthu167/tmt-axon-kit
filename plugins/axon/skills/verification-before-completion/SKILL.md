---
name: verification-before-completion
description: Use when about to claim work is complete, fixed, or passing, before committing or creating PRs - requires running verification commands and confirming output before making any success claims; evidence before assertions always
user-invocable: false
---

# Verification Before Completion

## Overview

Claiming work is complete without verification is dishonesty, not efficiency.

**Core principle:** Evidence before claims, always.

**Violating the letter of this rule is violating the spirit of this rule.**

## The Iron Law

```
NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE
```

If you haven't run the verification command in this message, you cannot claim it passes.

**AXON Python / hook changes:** prefer one bare
`python3 plugins/axon/scripts/run_tests.py …` call — tier (`fast`/`slow`/`all`),
`affected --changed <paths>`, or explicit `plugins/axon/tests/*.py` paths. Do **not**
chain with `| tee`, `2>&1`, or `&&`; do **not** use `python3 -c` / heredoc / bare
`python3 -m unittest` for evidence. Inspect logs with the Read tool (or the runner's own
stdout), never `tail | rg` pipes that forfeit shell auto-allow.

## `testStrategy=manual` — scope of this rule

When the task's `testStrategy=manual`, the user verifies functionally by hand, so the workflow does
**not** auto-run the test suite — that is an intended decision, not a violation of this skill. What
still holds: the cheap static checks you *do* run (build/lint/typecheck) need fresh evidence, and you
must **never** claim the suite passed without running it — say "manual runtime acceptance pending"
instead. Under `testStrategy=auto` (the default), the full gate below applies as written.

## The Gate Function

```
BEFORE claiming any status or expressing satisfaction:

1. IDENTIFY: What command proves this claim?
2. RUN: Execute the FULL command (fresh, complete)
3. READ: Full output, check exit code, count failures
4. VERIFY: Does output confirm the claim?
   - If NO: State actual status with evidence
   - If YES: State claim WITH evidence
5. ONLY THEN: Make the claim

Skip any step = lying, not verifying
```

## Common Failures

| Claim | Requires | Not Sufficient |
|-------|----------|----------------|
| Tests pass | Test command output: 0 failures | Previous run, "should pass" |
| Linter clean | Linter output: 0 errors | Partial check, extrapolation |
| Build succeeds | Build command: exit 0 | Linter passing, logs look good |
| Bug fixed | Test original symptom: passes | Code changed, assumed fixed |
| Regression test works | Red-green cycle verified | Test passes once |
| Agent completed | VCS diff shows changes | Agent reports "success" |
| Requirements met | Line-by-line checklist | Tests passing |

## Red Flags - STOP

- Using "should", "probably", "seems to"
- Expressing satisfaction before verification ("Great!", "Perfect!", "Done!", etc.)
- About to commit/push/PR without verification
- Trusting agent success reports
- Relying on partial verification
- Thinking "just this once"
- Tired and wanting work over
- **ANY wording implying success without having run verification**

## Rationalization Prevention

| Excuse | Reality |
|--------|---------|
| "Should work now" | RUN the verification |
| "I'm confident" | Confidence ≠ evidence |
| "Just this once" | No exceptions |
| "Linter passed" | Linter ≠ compiler |
| "Agent said success" | Verify independently |
| "I'm tired" | Exhaustion ≠ excuse |
| "Partial check is enough" | Partial proves nothing |
| "Different words so rule doesn't apply" | Spirit over letter |

## Key Patterns

**Tests:**
```
✅ [Run test command] [See: 34/34 pass] "All tests pass"
❌ "Should pass now" / "Looks correct"
```

**Regression tests (TDD Red-Green):**
```
✅ Write → Run (pass) → Revert fix → Run (MUST FAIL) → Restore → Run (pass)
❌ "I've written a regression test" (without red-green verification)
```

**Build:**
```
✅ [Run build] [See: exit 0] "Build passes"
❌ "Linter passed" (linter doesn't check compilation)
```

**Requirements:**
```
✅ Re-read plan → Create checklist → Verify each → Report gaps or completion
❌ "Tests pass, phase complete"
```

**Agent delegation:**
```
✅ Agent reports success → Check VCS diff → Verify changes → Report actual state
❌ Trust agent report
```

## Why This Matters

From 24 failure memories:
- the user said "I don't believe you" - trust broken
- Undefined functions shipped - would crash
- Missing requirements shipped - incomplete features
- Time wasted on false completion → redirect → rework
- Violates: "Honesty is a core value. If you lie, you'll be replaced."

## When To Apply

**ALWAYS before:**
- ANY variation of success/completion claims
- ANY expression of satisfaction
- ANY positive statement about work state
- Committing, PR creation, task completion
- Moving to next task
- Delegating to agents

**Rule applies to:**
- Exact phrases
- Paraphrases and synonyms
- Implications of success
- ANY communication suggesting completion/correctness

## Project runner (axon Python)

For changes under `plugins/axon/`, the verification command is the standard-library runner at
`plugins/axon/scripts/run_tests.py` (run from the repository root):

- `fast` / `affected --changed <files...>` — acceptable evidence *during* iteration.
- `all` — the FULL suite that must pass before any completion, review, or ship claim.

`affected` is conservative: an unknown or cross-cutting change selects `all`, so it never under-runs.
The Iron Law still applies — `fast` output never justifies a "done" claim.

Every tier splits across worker processes by default. `--jobs 1` forces the plain serial path; reach
for it when a failure looks like it might be the sharding rather than the test, because a serial run
is the only control that answers that question.

## Freeze the tree while the suite runs

**Precondition, not a preference.** The suite reads files from disk as each test runs, while modules
import once at start-up. Edit anything it reads after launch and the result is not *weaker* — it is
**meaningless**: no assertion can be attributed to a revision. This failure is silent and looks
exactly like success, because the suite still prints `OK`.

The rule:

1. **Commit before launching.** Uncommitted work is fine to *run against*, but it must stop changing.
2. **From launch until the runner returns, the tree is read-only.** No edits, no branch switches, no
   rebases — in this checkout or any other worktree sharing the same files.
3. **Need to change something? Kill the run and start over.** A wasted suite is cheaper than evidence
   that cannot be stood behind.
4. **Record the SHA with the evidence.** Put the launch SHA the runner prints into the `--checks`
   string of `evidence record`, so the provenance survives the session.

**The runner enforces this, but only after the fact.** It fingerprints repo `HEAD` plus the dirty
state of its read surface (`plugins/axon`, `.planning/effects`) at launch and again at exit. If those
differ it prints `VERIFICATION VOID` and exits non-zero **even when every test passed** — a void run
is not a failing run, and re-running is the only fix. The guard makes the corruption loud; it cannot
prevent it, so the discipline above still does the real work.

When the output is about to become evidence, make the precondition machine-checked instead of
remembered — this refuses to start on a dirty read surface, before any test loads:

```bash
python3 plugins/axon/scripts/run_tests.py all --require-clean
```

Where `git` is unavailable the runner reports provenance as `unknown` and still runs; `unknown` is
never a synonym for clean, and `--require-clean` refuses outright rather than pass a precondition it
could not check.

## The Bottom Line

**No shortcuts for verification.**

Run the command. Read the output. THEN claim the result.

This is non-negotiable.
