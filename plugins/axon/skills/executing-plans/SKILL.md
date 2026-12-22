---
name: executing-plans
description: Use when you have a written implementation plan to execute in a separate session with review checkpoints
user-invocable: false
---

# Executing Plans

## Overview

Load plan, review critically, execute all tasks, report when complete.

**Announce at start:** "I'm using the executing-plans skill to implement this plan."

**Checkpoint delegation:** This execution helper delegates all task-state checkpoint responsibilities to its caller (`axon:executing-tasks`). Subtask progress and state checkpoints are recorded by the caller.

**Mode ownership:** Never switch the caller-resolved mode because tools are available. Honor its placement and `bounds.budget` (default `balanced`). These are agent instructions, not engine-enforced quality guarantees; existing evidence and lifecycle gates remain mandatory.

## Ceremony by Budget

For each plan item, implement then check spec compliance and code quality using the existing reviewer rubrics. Inline checks are sequential coordinator checks, not independent review.

| Budget | Mechanical item (1–2 files, complete spec, no risk signal) | Other items |
| --- | --- | --- |
| `economy` | One combined check with both verdicts; fix Critical findings | `balanced` |
| `balanced` | Spec check gates code-quality check; fix Critical and Important findings | Same |
| `quality` | Full balanced checks plus extra scrutiny of edge cases and assumptions | Same |

For concurrency, security/auth or multi-file integration risks, retain full checks and verification at every budget. If unsure, use `balanced` requirements. Record deferred findings (Important under economy, and Minor) in the caller's progress ledger for final review; never discard them. Spec failures must be resolved before an item is complete. Run the plan's verification at every budget.

Use only callable model controls; inline uses the inherited model. Record unavailable controls and capability limits, with no empirical quality parity claim. Add missing context before retrying; reasoning failures require stronger callable capability or escalation to the caller. Repeated failures require a changed approach or blocker report, never unchanged retries.

## The Process

### Step 1: Load and Review Plan
1. Read plan file
2. Review critically - identify any questions or concerns about the plan
3. If concerns: Raise them with the user before starting
4. If no concerns: Create todos for the plan items and proceed

### Step 2: Execute Tasks

For each task:
1. Mark as in_progress
2. Follow each step exactly (plan has bite-sized steps)
3. Run verifications as specified
4. Mark as completed

### Step 3: Return for Review

After all tasks complete and verified:
- Report the diff, verification evidence, capability limits and deferred findings; return to `axon:executing-tasks` at review.
- The caller owns independent final whole-task review at every budget (orchestration's final reviewer for inline). If unavailable, report the blocker; self-checks cannot substitute. The helper never starts finishing or ship.

## When to Stop and Ask for Help

**STOP executing immediately when:**
- Hit a blocker (missing dependency, test fails, instruction unclear)
- Plan has critical gaps preventing starting
- You don't understand an instruction
- Verification fails repeatedly

**Ask for clarification rather than guessing.**

## When to Revisit Earlier Steps

**Return to Review (Step 1) when:**
- Partner updates the plan based on your feedback
- Fundamental approach needs rethinking

**Don't force through blockers** - stop and ask.

## Remember
- Review plan critically first
- Follow plan steps exactly
- Don't skip verifications
- Reference skills when plan says to
- Stop when blocked, don't guess
- Never start implementation on the default/protected branch without explicit user consent
- **In inline mode (`placement: default-branch`):** NEVER execute `git commit` directly on the default branch. Leave changes uncommitted in the working tree for review, and let AXON CLI `progress` record checkpoint commits on the task branch via plumbing. Direct commits on the default branch will trip `default_branch_code_commit_detected` and invalidate evidence.

Before writing or editing code, resolve these two scopes separately and never merge them into one
instruction:

- `policy enforce --scope lang.comment` — developer-facing comments (docstrings, `//` / `#`).
- `policy enforce --scope lang.content` — string literals the product's end-users see (UI labels,
  toasts, errors, placeholders).

Apply the resolved value whatever `tier` it came from — a repository that configured nothing still
gets a real answer, and that answer is the point. The one exception is the value `auto`: it means
the axis is deliberately unconstrained, so match the strings already in the file instead of picking
a language. Variable, function, and class names are always English regardless of either scope.

## Integration

**Required workflow skills:**
- **axon:using-git-worktrees** - Ensures isolated workspace (creates one or verifies existing)
- **axon:writing-plans** - Creates the plan this skill executes
- **axon:executing-tasks** - Owns checkpoints, final review handoff and lifecycle
