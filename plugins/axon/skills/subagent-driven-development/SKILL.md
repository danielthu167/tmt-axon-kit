---
name: subagent-driven-development
description: Use when executing implementation plans with independent tasks in the current session
user-invocable: false
---

# Subagent-Driven Development

Execute plan by dispatching a fresh implementer subagent per task, a **two-stage task review** (stage 1: spec compliance → stage 2: code quality) after each, and a broad whole-branch review at the end. Supports a sequential default and an opt-in `--parallel N` wave mode.

**Why subagents:** You delegate tasks to specialized agents with isolated context. By precisely crafting their instructions and context, you ensure they stay focused and succeed at their task. They should never inherit your session's context or history — you construct exactly what they need. This also preserves your own context for coordination work.

**Core principle:** Fresh subagent per task + task review (spec + quality) + broad final review = high quality, fast iteration

**Checkpoint delegation:** This execution skill delegates all task-state checkpoint responsibilities to its caller (`axon:executing-tasks`). Subagents report findings to the coordinator, which invokes `checkpoint TASK-NNN`.

**Narration:** between tool calls, narrate at most one short line — the
ledger and the tool results carry the record.

**Continuous execution:** Do not pause to check in with the user between tasks. Execute all tasks from the plan without stopping. The only reasons to stop are: BLOCKED status you cannot resolve, ambiguity that genuinely prevents progress, or all tasks complete. "Should I continue?" prompts and progress summaries waste their time — they asked you to execute the plan, so execute it.

## When to Use

```dot
digraph when_to_use {
    "Have implementation plan?" [shape=diamond];
    "Tasks mostly independent?" [shape=diamond];
    "Stay in this session?" [shape=diamond];
    "subagent-driven-development" [shape=box];
    "executing-plans" [shape=box];
    "Manual execution or brainstorm first" [shape=box];

    "Have implementation plan?" -> "Tasks mostly independent?" [label="yes"];
    "Have implementation plan?" -> "Manual execution or brainstorm first" [label="no"];
    "Tasks mostly independent?" -> "Stay in this session?" [label="yes"];
    "Tasks mostly independent?" -> "Manual execution or brainstorm first" [label="no - tightly coupled"];
    "Stay in this session?" -> "subagent-driven-development" [label="yes"];
    "Stay in this session?" -> "executing-plans" [label="no - parallel session"];
}
```

**vs. Executing Plans (parallel session):**
- Same session (no context switch)
- Fresh subagent per task (no context pollution)
- Review after each task (spec compliance + code quality), broad review at the end
- Faster iteration (no human-in-loop between tasks)

## The Process

```dot
digraph process {
    rankdir=TB;

    subgraph cluster_per_task {
        label="Per Task";
        "Dispatch implementer subagent (./implementer-prompt.md)" [shape=box];
        "Implementer returns NEEDS_CONTEXT?" [shape=diamond];
        "Provide missing context, re-dispatch once" [shape=box];
        "Implementer implements, tests, follows placement Git contract, self-reviews" [shape=box];
        "Write diff file, dispatch spec-compliance reviewer (./spec-reviewer-prompt.md)" [shape=box];
        "Spec ✅?" [shape=diamond];
        "Dispatch code-quality reviewer (./code-quality-reviewer-prompt.md)" [shape=box];
        "Quality approved?" [shape=diamond];
        "Dispatch fixes required by Ceremony by Budget" [shape=box];
        "Mark task complete in todo list and progress ledger" [shape=box];
    }

    "Read plan, note context and global constraints, create todos" [shape=box];
    "More tasks remain?" [shape=diamond];
    "Dispatch final code reviewer subagent (../requesting-code-review/code-reviewer.md)" [shape=box];
    "Return to executing-tasks at review" [shape=box style=filled fillcolor=lightgreen];

    "Read plan, note context and global constraints, create todos" -> "Dispatch implementer subagent (./implementer-prompt.md)";
    "Dispatch implementer subagent (./implementer-prompt.md)" -> "Implementer returns NEEDS_CONTEXT?";
    "Implementer returns NEEDS_CONTEXT?" -> "Provide missing context, re-dispatch once" [label="yes"];
    "Provide missing context, re-dispatch once" -> "Dispatch implementer subagent (./implementer-prompt.md)";
    "Implementer returns NEEDS_CONTEXT?" -> "Implementer implements, tests, follows placement Git contract, self-reviews" [label="no"];
    "Implementer implements, tests, follows placement Git contract, self-reviews" -> "Write diff file, dispatch spec-compliance reviewer (./spec-reviewer-prompt.md)";
    "Write diff file, dispatch spec-compliance reviewer (./spec-reviewer-prompt.md)" -> "Spec ✅?";
    "Spec ✅?" -> "Dispatch fixes required by Ceremony by Budget" [label="no"];
    "Spec ✅?" -> "Dispatch code-quality reviewer (./code-quality-reviewer-prompt.md)" [label="yes"];
    "Dispatch code-quality reviewer (./code-quality-reviewer-prompt.md)" -> "Quality approved?";
    "Quality approved?" -> "Dispatch fixes required by Ceremony by Budget" [label="no"];
    "Dispatch fixes required by Ceremony by Budget" -> "Write diff file, dispatch spec-compliance reviewer (./spec-reviewer-prompt.md)" [label="re-review"];
    "Quality approved?" -> "Mark task complete in todo list and progress ledger" [label="yes"];
    "Mark task complete in todo list and progress ledger" -> "More tasks remain?";
    "More tasks remain?" -> "Dispatch implementer subagent (./implementer-prompt.md)" [label="yes"];
    "More tasks remain?" -> "Dispatch final code reviewer subagent (../requesting-code-review/code-reviewer.md)" [label="no"];
    "Dispatch final code reviewer subagent (../requesting-code-review/code-reviewer.md)" -> "Return to executing-tasks at review";
}
```

## Pre-Flight Plan Review

Before dispatching Task 1, scan the plan once for conflicts **and requirement
ambiguities**:

- tasks that contradict each other or the plan's Global Constraints
- anything the plan explicitly mandates that the review rubric treats as a
  defect (a test that asserts nothing, verbatim duplication of a logic block)
- **requirement ambiguities** — a value, interface, format, or acceptance
  criterion an implementer would otherwise have to stop and ask about mid-task

Present genuine conflicts to the user as one batched question — each finding
beside the plan text that mandates it, asking which governs — before execution
begins, not one interrupt per discovery mid-plan. **Resolve the ambiguities up
front too:** decide them (or, if a real choice is undetermined, ask once, batched)
and **fold each resolution into the affected task's brief**, so the implementer
receives complete requirements and never needs a mid-work question (see
[implementer-prompt.md](implementer-prompt.md)). When a brief is still thin, a
`/axon:clarify` pass is the tool for front-loading its open questions. If the scan
is clean, proceed without comment. The review loop remains the net for conflicts
that only emerge from implementation.

## Ceremony by Budget

The per-task ceremony above (implementer → stage-1 spec review → stage-2
code-quality review → fix loops) is **right-sized to the run's budget**. The budget
is not read from the engine here — this coordinator receives it through the execute
input contract (`bounds.budget`, forwarded by `/axon:execute` / `/axon:orchestrate`
from `--budget`). Default when unset: `balanced`. Read it once at skill start and
apply it to every task in the run:

| Budget | Mechanical task (1–2 files, complete spec, no risk signal) | Every other task |
| --- | --- | --- |
| `economy` | implementer (cheapest viable model) + **one combined review** (see below) + fix loop for **Critical only** | falls back to `balanced` ceremony |
| `balanced` (default) | **the full loop unchanged** — implementer + stage-1 spec review + stage-2 code-quality review + fix loop for Critical **and** Important | same |
| `quality` | full loop + most capable available model on both reviewers + extra scrutiny | same |

**Risk guard — economy never strips review on a risky change.** A diff that touches
concurrency, security/auth, or spans multiple files with integration concerns
**always** runs the full two-stage review, at every budget. When you are unsure
whether a task is mechanical, treat it as **not** mechanical (`balanced`) — the
classifier is deliberately conservative.

**The final whole-branch review always runs**, at every budget. Budget right-sizes
the *per-task* ceremony, never the final safety net. Under `economy`, any Important
(non-Critical) finding not fixed in the per-task loop is **recorded in the progress
ledger and handed to the final whole-branch review**, which triages it before merge —
exactly as Minor findings are (see [Constructing Reviewer Prompts](#constructing-reviewer-prompts)).
It is deferred, never dropped.

**Combined review (economy + mechanical only).** Instead of two sequential reviewer
dispatches, dispatch **one** reviewer carrying **both** rubrics — reference
[spec-reviewer-prompt.md](spec-reviewer-prompt.md) and
[code-quality-reviewer-prompt.md](code-quality-reviewer-prompt.md) in the same
prompt and ask for both verdicts (spec compliance first, then code quality) in one
pass. Do **not** add a new prompt file. `balanced` and `quality` keep the two
dispatches separate (stage-1 gates stage-2); the combined form is only for a
mechanical task under `economy`.

Budget is **host-agnostic**: it is resolved from the input contract in this
coordinator skill, with no branch on the host/adapter. Every supported host (Claude,
Codex, Cursor, Antigravity, Gemini, Copilot) inherits the same mapping, and the
[Model Selection](#model-selection) tiers below shift with it — `quality` raises the
model-tier floor. `economy` lowers it **only for tasks that qualify as mechanical**; a
risky task that falls back to `balanced` ceremony also keeps the `balanced` model floor,
so reviewer strength is never weakened on a risky change.

## Execution Modes

Honor the caller-resolved mode; tool availability never authorizes switching from inline.
Return to executing-tasks at review; finishing and ship remain caller-owned.

**Sequential (default):** one task at a time, in plan order, through the per-task
loop above. The safe default — no task can clobber another's files.

**Parallel waves (`--parallel N`):** opt-in, dispatched by `/axon:execute --parallel N`
(default N=3). Run independent tasks concurrently in waves of up to N.

**Git isolation is mandatory — file-conflict checking is NOT enough.** Two
implementers in the same working tree share one index and one HEAD: even when
they edit disjoint files they collide on `git add`/`git commit`, on
formatters/codegen that touch shared output, and on HEAD itself. So in parallel
mode **each concurrent implementer gets its own git worktree + branch** (via
`axon:using-git-worktrees`), and the coordinator integrates their
branches back sequentially. The file-conflict check still applies — it minimizes
*merge* conflicts at integration, it does not replace worktree isolation.

Every implementer and fixer dispatch must fill the placement block in
`implementer-prompt.md`: placement, default branch, task branch, exact work
directory, and Git result contract. `worktree` writers commit only to their
isolated branch. A sequential writer placed on `default-branch` must return
`UNCOMMITTED_DEFAULT_BRANCH`; the coordinator owns checkpointing and later ship
materialization. Never dispatch the template with those fields implicit.

Process:

1. Read the tracked task's plan once → extract all subtasks → check
   `.planning/tasks/TASK-NNN/progress.json` and `git log`; skip completed subtasks.
2. Group the remaining tasks into waves of ≤N. **File-conflict rule:** if two
   tasks in a candidate wave touch the same file (or one depends on another's
   output), push the later one to a subsequent wave. When in doubt, split — a
   smaller wave is cheaper than a merge conflict at integration.
3. For each wave:
   - Create one worktree + branch per task in the wave (e.g. `task-N` off the
     integration branch). Run `scripts/task-brief` for each, then **dispatch all
     N implementers in a single turn** (parallel tool calls). Each implementer
     works *only inside its own worktree* and commits there — never on the
     integration checkout. Each gets its own brief + report path + context.
   - Wait for all N to return. Record each implementer's branch + base/head commits.
   - Review each task (stage-1 spec → stage-2 code-quality; reviews may run
     concurrently; they are read-only and safe to run against the task branches).
     Run fix loops per task against that task's worktree.
   - **Integrate sequentially:** once a task is approved, the *coordinator* merges
     (or cherry-picks) its committed isolated branch into this same tracked task's integration
     branch one at a time. A clean task-local integration is routine under the already-authorized
     execution and uses **no confirmation prompt**. It must never be generalized to a
     default/release/protected branch, another task's branch, or a user-owned branch.
   - If integration conflicts, **stop before resolving anything**. Show the source/target, conflict
     paths, and exact proposed resolution/integration action; conflicts require an exact
     confirmation before modifying files or resuming the merge/cherry-pick. Newly moved base
     rebase/merge follows the same mandatory base-movement confirmation boundary.
   - Remove a clean AXON-owned worker worktree as routine cleanup after integration. If it is dirty,
     preview every uncommitted path; dirty worktree removal requires an exact destructive
     confirmation. Never remove a harness- or user-owned worktree.
   - **The coordinator is the sole writer of task progress.** Workers never touch
     `.planning/`; the coordinator updates `.planning/tasks/TASK-NNN/progress.json`
     as branches integrate cleanly.
4. After all waves are integrated → one final whole-branch code review (see below).

If a wave's tasks turn out not to be independent (an implementer needs another
wave-mate's not-yet-integrated change), treat it as `NEEDS_CONTEXT`/`BLOCKED`:
finish and integrate the wave, then re-sequence the dependent task into a later
wave. Never let two concurrent implementers share a worktree.

> **Scope note:** this mode parallelizes subtasks inside one tracked task. `/axon:execute`
> handles parallel tracked tasks, each with its own branch, worktree, progress file, and
> lease. Workers never share a worktree.

## Model Selection

Use the least powerful model that can handle each role to conserve cost and increase speed.

**Mechanical implementation tasks** (isolated functions, clear specs, 1-2 files): use a fast, cheap model. Most implementation tasks are mechanical when the plan is well-specified.

**Integration and judgment tasks** (multi-file coordination, pattern matching, debugging): use a standard model.

**Architecture and design tasks**: use the most capable available model.
The final whole-branch review is one of these — dispatch it on the most
capable available model, not the session default.

**Review tasks**: choose the model with the same judgment, scaled to the
diff's size, complexity, and risk. A small mechanical diff does not need the
most capable model; a subtle concurrency change does.

**When the active runtime exposes a per-subagent model override, always specify
the model explicitly when dispatching a subagent.** An omitted model inherits
your session's model — often the most capable and most expensive — which silently
defeats this section. When no override is available, use the coordinator model
for the phase instead.

**Turn count beats token price.** Wall-clock and context cost scale with how
many turns a subagent takes, and the cheapest models routinely take 2-3× the
turns on multi-step work — costing more overall. Use a mid-tier model as the
floor for reviewers and for implementers working from prose descriptions.
When the task's plan text contains the complete code to write, the
implementation is transcription plus testing: use the cheapest tier for
that implementer. Single-file mechanical fixes also take the cheapest tier.

**Task complexity signals (implementation tasks):**
- Touches 1-2 files with a complete spec → cheap model
- Touches multiple files with integration concerns → standard model
- Requires design judgment or broad codebase understanding → most capable model

### Tier → model resolution (Claude Code only)

The tiers above are semantic. Concrete per-subagent tier resolution is available
on **Claude Code only**, via the Agent tool's `model` parameter, which overrides
the agent frontmatter:

| Tier | Claude Code model |
| --- | --- |
| strong (most capable) | Opus |
| standard (mid) | Sonnet |
| cheap (fastest) | Haiku |

**Enforcement is capability-based.** When the active runtime exposes a
per-subagent model override, use it to apply the chosen tier. The current Codex
`spawn_agent` interface exposes an optional model override; use it when that is
the active runtime. Do not assume an equivalent override for Cursor,
Antigravity, Gemini CLI, or Copilot without verifying the active runtime. When
the active runtime does not expose an override, the subagent inherits the
coordinator model.

These semantic tiers are instructions, not engine-enforced guarantees or empirical quality parity.
Record inherited-model limitations; unavailable overrides do not authorize invented model controls.

**Coordinator model is host-owned.** AXON cannot switch the session/coordinator
model on any host. When a runtime has no per-subagent override, use that host's
documented coordinator-model control before the phase. Claude Code uses
`/model`; do not infer a corresponding control or tier-to-model mapping for
another host without verification.

When a runtime has no per-subagent override, select the coordinator tier for the
phase:

| Phase | Coordinator tier |
| --- | --- |
| Mechanical/transcription execution | cheap |
| Multi-file/integration execution | standard |
| Normal review/judgment | standard |
| Architecture/design or large/subtle review/judgment | strong |

On Claude Code, named agents (research/review = strong, map = standard) carry
their tier in frontmatter, so no action is needed to select their subagent model.
Do not infer identical named-agent enforcement on another runtime without
verification.

## Handling Implementer Status

Implementer subagents report one of four statuses. Handle each appropriately:

**DONE:** First verify the reported Git result matches placement: worktree work names
only task/worker-branch commits; default-branch work reports
`UNCOMMITTED_DEFAULT_BRANCH` and leaves HEAD unchanged. Then generate the review
package (`scripts/review-package BASE HEAD`, from this skill's directory — it prints
the unique file path it wrote; BASE is the commit recorded before dispatch, never
`HEAD~1`) and dispatch the **stage-1 spec-compliance reviewer**. For an uncommitted
default-branch diff, checkpoint with `progress` first and use the task-branch
checkpoint as HEAD. Dispatch stage 2 only after stage 1 returns ✅.

**DONE_WITH_CONCERNS:** The implementer completed the work but flagged doubts. Read the concerns before proceeding. If the concerns are about correctness or scope, address them before review. If they're observations (e.g., "this file is getting large"), note them and proceed to review.

**NEEDS_CONTEXT:** The implementer needs information that wasn't provided. Provide the missing context and re-dispatch.

**BLOCKED:** The implementer cannot complete the task. Assess the blocker:
1. If it's a context problem, provide more context and re-dispatch with the same model
2. If the task requires more reasoning, re-dispatch with a more capable model
3. If the task is too large, break it into smaller pieces
4. If the plan itself is wrong, escalate to the human

**Never** ignore an escalation or force the same model to retry without changes. If the implementer said it's stuck, something needs to change.

## Handling Reviewer ⚠️ Items

The task reviewer may report "⚠️ Cannot verify from diff" items — requirements
that live in unchanged code or span tasks. These do not block the rest of the
review, but you must resolve each one yourself before marking the task
complete: you hold the plan and cross-task context the reviewer
lacks. If you confirm an item is a real gap, treat it as a failed spec
review — send it back to the implementer and re-review.

## Constructing Reviewer Prompts

Per-task reviews are task-scoped gates. The broad review happens once, at the
final whole-branch review. When you fill a reviewer template:

- Do not add open-ended directives like "check all uses" or "run race tests
  if useful" without a concrete, task-specific reason
- Do not ask a reviewer to re-run tests the implementer already ran on the
  same code — the implementer's report carries the test evidence
- Do not pre-judge findings for the reviewer — never instruct a reviewer to
  ignore or not flag a specific issue. If you believe a finding would be a
  false positive, let the reviewer raise it and adjudicate it in the review
  loop. If the prompt you are writing contains "do not flag," "don't treat X
  as a defect," "at most Minor," or "the plan chose" — stop: you are
  pre-judging, usually to spare yourself a review loop.
- The global-constraints block you hand the reviewer is its attention
  lens. Copy the binding requirements verbatim from the plan's Global
  Constraints section or the spec: exact values, exact formats, and the
  stated relationships between components ("same layout as X", "matches
  Y"). The reviewer's template already carries the process rules (YAGNI,
  test hygiene, review method) — the constraints block is for what THIS
  project's spec demands.
- Hand the reviewer its diff as a file: run this skill's
  `scripts/review-package BASE HEAD` and pass the reviewer the file path
  it prints (or, without bash: `git log --oneline`, `git diff --stat`,
  and `git diff -U10` for the range, redirected to one uniquely named
  file). The output never enters your own context, and the reviewer sees
  the commit list, stat summary, and full diff with context in one Read
  call. Use the BASE you recorded before dispatching the implementer —
  never `HEAD~1`, which silently truncates multi-commit tasks.
- A dispatch prompt describes one task, not the session's history. Do not
  paste accumulated prior-task summaries ("state after Tasks 1-3") into
  later dispatches — a real session's dispatch hit 42k chars of which 99%
  was pasted history. A fresh subagent needs its task, the interfaces it
  touches, and the global constraints. Nothing else.
- Dispatch fixes required by Ceremony by Budget; spec failures always require fixes.
  Record permitted economy Important deferrals and Minor findings in the progress ledger, and point the final
  whole-branch review at that list so it can triage which must be fixed
  before merge. A roll-up nobody reads is a silent discard.
- A finding labeled plan-mandated — or any finding that conflicts with
  what the plan's text requires — is the human's decision, like any plan
  contradiction: present the finding and the plan text, ask which governs.
  Do not dismiss the finding because the plan mandates it, and do not
  dispatch a fix that contradicts the plan without asking.
- The final whole-branch review gets a package too: run
  `scripts/review-package MERGE_BASE HEAD` (MERGE_BASE = the commit the
  branch started from, e.g. `git merge-base <default-branch> HEAD`, where
  `<default-branch>` is the task's base branch, not literally `main`) and include the
  printed path in the final review dispatch, so the final reviewer reads
  one file instead of re-deriving the branch diff with git commands.
- Every fix dispatch carries the implementer contract, including the same explicit
  placement and Git result contract: the fix subagent
  re-runs the tests covering its change and reports the results. Name the
  covering test files in the dispatch — a one-line fix does not need the
  whole suite. Before re-dispatching the reviewer, confirm the fix report
  contains the covering tests, the command run, and the output; dispatch
  the re-review once all three are present.
- Allow at most 3 fix rounds per task. If the reviewer still returns
  required Critical/Important fixes after the third round, stop dispatching and escalate
  to the user with the open findings; never loop silently.
- The final whole-branch fix wave gets at most 3 rounds of fix +
  re-review, then escalates the same way.
- If the final whole-branch review returns findings, dispatch ONE fix
  subagent with the complete findings list — not one fixer per finding.
  Per-finding fixers each rebuild context and re-run suites; a real
  session's final-review fix wave cost more than all its tasks combined.

## File Handoffs

Everything you paste into a dispatch prompt — and everything a subagent
prints back — stays resident in your context for the rest of the session
and is re-read on every later turn. Hand artifacts over as files:

- **Task brief:** before dispatching an implementer, run this skill's
  `scripts/task-brief PLAN_FILE N` — it extracts the task's full text to a
  uniquely named file and prints the path. Compose the dispatch so the
  brief stays the single source of requirements. Your dispatch should
  contain: (1) one line on where this task fits in the project; (2) the
  brief path, introduced as "read this first — it is your requirements,
  with the exact values to use verbatim"; (3) interfaces and decisions
  from earlier tasks that the brief cannot know; (4) your resolution of
  any ambiguity you noticed in the brief; (5) the report-file path and
  report contract. Exact values (numbers, magic strings, signatures, test
  cases) appear only in the brief.
- **Report file:** name the implementer's report file after the brief
  (brief `…/axon:task-N-brief.md` → report `…/axon:task-N-report.md`) and put it in
  the dispatch prompt. The implementer writes the full report there and
  returns only status, commits, a one-line test summary, and concerns.
- **Reviewer inputs:** the task reviewer gets three paths — the same brief
  file, the report file, and the review package — plus the global
  constraints that bind the task.
- Fix dispatches append their fix report (with test results) to the same
  report file and return a short summary; re-reviews read the updated file.

## Durable Progress

Conversation memory does not survive compaction. In real sessions,
controllers that lost their place have re-dispatched completed work. Track progress in
the task's machine-readable file, not only in todos.

- Progress lives at `.planning/tasks/TASK-NNN/progress.json`. At skill start, read it and
  do not re-dispatch completed subtasks.
- When a subtask review is clean, the coordinator records status, base/head commits
  (or the inline checkpoint SHA for `UNCOMMITTED_DEFAULT_BRANCH`),
  test evidence, and review verdict.
- This file is the recovery map. After compaction, trust it and `git log` over memory.

## Prompt Templates

Before writing or editing code (and before dispatching an implementer), resolve these two scopes
separately and never merge them into one instruction:

- `policy enforce --scope lang.comment` — developer-facing comments (docstrings, `//` / `#`).
- `policy enforce --scope lang.content` — string literals the product's end-users see (UI labels,
  toasts, errors, placeholders).

Apply the resolved value whatever `tier` it came from — a repository that configured nothing still
gets a real answer, and that answer is the point. The one exception is the value `auto`: it means
the axis is deliberately unconstrained, so match the strings already in the file instead of picking
a language. Variable, function, and class names are always English regardless of either scope.

- [implementer-prompt.md](implementer-prompt.md) - Dispatch implementer subagent
- [spec-reviewer-prompt.md](spec-reviewer-prompt.md) - Stage 1: spec-compliance reviewer (gate functional correctness first)
- [code-quality-reviewer-prompt.md](code-quality-reviewer-prompt.md) - Stage 2: code-quality reviewer (only after stage 1 ✅)
- Final whole-branch review: use axon:requesting-code-review's [code-reviewer.md](../requesting-code-review/code-reviewer.md)

## Example Workflow

```
You: I'm using Subagent-Driven Development to execute this plan.

[Read plan file once: .planning/tasks/TASK-001/plan.md]
[Create todos for all tasks]

Task 1: Hook installation script

[Pre-flight resolved the install-level ambiguity and folded it into the brief
("install at user level, ~/.config/axon/hooks/"). Run task-brief for Task 1; dispatch
implementer with brief + report paths + context]

Implementer: [brief is complete — proceeds without mid-work questions]
[Later] Implementer:
  - Implemented install-hook command
  - Added tests, 5/5 passing
  - Self-review: Found I missed --force flag, added it
  - Committed

[Run review-package, dispatch task reviewer with the printed path]
Task reviewer: Spec ✅ - all requirements met, nothing extra.
  Strengths: Good test coverage, clean. Issues: None. Task quality: Approved.

[Mark Task 1 complete]

Task 2: Recovery modes

[Run task-brief for Task 2; dispatch implementer with brief + report paths + context]

Implementer: [No questions, proceeds]
Implementer:
  - Added verify/repair modes
  - 8/8 tests passing
  - Self-review: All good
  - Committed

[Run review-package, dispatch task reviewer with the printed path]
Task reviewer: Spec ❌:
  - Missing: Progress reporting (spec says "report every 100 items")
  - Extra: Added --json flag (not requested)
  Issues (Important): Magic number (100)

[Dispatch fix subagent with all findings]
Fixer: Removed --json flag, added progress reporting, extracted PROGRESS_INTERVAL constant

[Task reviewer reviews again]
Task reviewer: Spec ✅. Task quality: Approved.

[Mark Task 2 complete]

...

[After all tasks]
[Dispatch final code-reviewer]
Final reviewer: All requirements met, ready to merge

Done!
```

## Advantages

**vs. Manual execution:**
- Subagents follow TDD naturally
- Fresh context per task (no confusion)
- Parallel-safe (subagents don't interfere)
- Subagent gets a front-loaded brief; a genuine gap returns NEEDS_CONTEXT, not a mid-work Q&A

**vs. Executing Plans:**
- Same session (no handoff)
- Continuous progress (no waiting)
- Review checkpoints automatic

**Efficiency gains:**
- Controller curates exactly what context is needed; bulk artifacts move
  as files, not pasted text
- Subagent gets complete information upfront
- Questions surfaced before work begins (not after)

**Quality gates:**
- Self-review catches issues before handoff
- Task review carries two verdicts: spec compliance and code quality
- Review loops ensure fixes actually work
- Spec compliance prevents over/under-building
- Code quality ensures implementation is well-built

**Cost:**
- More subagent invocations (implementer + reviewer per task)
- Controller does more prep work (extracting all tasks upfront)
- Review loops add iterations
- But catches issues early (cheaper than debugging later)

## Red Flags

**Never:**
- Start implementation on the default/protected branch without explicit user consent
- Skip task review, or accept a report missing either verdict (spec compliance AND task quality are both required)
- Proceed with unresolved spec failures or required fixes; only ledgered budget deferrals may remain
- Dispatch multiple implementation subagents in parallel **outside `--parallel N` wave mode**, or within a wave that wasn't conflict-checked (two implementers editing the same file = guaranteed conflict)
- Make a subagent read the whole plan file (hand it its task brief —
  `scripts/task-brief` — instead)
- Skip scene-setting context (subagent needs to understand where task fits)
- Ignore a NEEDS_CONTEXT/BLOCKED return (provide the missing context and re-dispatch once)
- Accept "close enough" on spec compliance (reviewer found spec issues = not done)
- Skip review loops (reviewer found issues = implementer fixes = review again)
- Let implementer self-review replace actual review (both are needed)
- Tell a reviewer what not to flag, or pre-rate a finding's severity in the
  dispatch prompt ("treat it as Minor at most") — the plan's example code is
  a starting point, not evidence that its weaknesses were chosen
- Dispatch a task reviewer without a diff file — generate it first
  (`scripts/review-package BASE HEAD`) and name the printed path in the
  prompt
- Move to next task with open Critical/Important issues, except ledgered Important findings on mechanical economy items
- Re-dispatch a subtask that `progress.json` already marks complete — check it and
  `git log` after compaction or resume

**If an implementer returns NEEDS_CONTEXT or BLOCKED:**
- Provide the specific missing context (or a more capable model, if BLOCKED for reasoning)
- Re-dispatch once — do not open a back-and-forth
- Fold the resolution into the brief so the next task does not hit the same gap

**If reviewer finds issues:**
- Apply Ceremony by Budget: fix required findings; ledger permitted deferrals for final review
- Implementer (same subagent) fixes required findings
- Reviewer reviews again
- Repeat, at most 3 fix rounds, then escalate to the user with the open findings
- Don't skip the re-review

**If subagent fails task:**
- Dispatch fix subagent with specific instructions
- Don't try to fix manually (context pollution)

## Integration

**Required workflow skills:**
- **axon:using-git-worktrees** - Ensures isolated workspace (creates one or verifies existing)
- **axon:writing-plans** - Creates the plan this skill executes
- **axon:requesting-code-review** - Code review template for the final whole-branch review
- **axon:executing-tasks** - Receives review handoff; caller owns finishing and ship

**Subagents should use:**
- **axon:test-driven-development** - Subagents follow TDD for each task

**Alternative workflow:**
- **axon:executing-plans** - Use for parallel session instead of same-session execution
