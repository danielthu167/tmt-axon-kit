---
name: writing-plans
description: Use when you have a spec or requirements for a multi-step task, before touching code
user-invocable: false
---

# Writing Plans

## Test strategy input (`testStrategy`)

The caller (`/axon:plan`) passes the task's resolved `testStrategy`. Shape the plan to it:

- **`auto`** — the default engineering mode below: failing-test-first steps (write the failing test,
  watch it fail, implement, run it green), `DRY YAGNI TDD`.
- **`manual`** — the user verifies by hand, so **do not** add auto test-authoring/running steps.
  Each step's verification is a concrete **manual** check the user performs (and cheap static checks
  like build/typecheck where they exist); never a required test-suite run. This is deliberate — it
  saves tokens on work the user will test themselves.

Everything below assumes `auto` unless the strategy is `manual`.

**Research input:** if the task topic has research, the coordinator has saved it per-topic at
`.planning/research/<topic-slug>-RESEARCH.md` and indexed it in
`.planning/research/RESEARCH-INDEX.json`. Read the indexed file for this topic (not a per-task
filename) to ground the plan in its decisions.

## Overview

Write comprehensive implementation plans assuming the engineer has zero context for our codebase and questionable taste. Document everything they need to know: which files to touch for each task, code, testing, docs they might need to check, how to test it. Give them the whole plan as bite-sized tasks. DRY. YAGNI. TDD (when `testStrategy=auto`). Frequent commits.

Assume they are a skilled developer, but know almost nothing about our toolset or problem domain. Assume they don't know good test design very well.

**Announce at start:** "I'm using the writing-plans skill to create the implementation plan."

**Context:** If working in an isolated worktree, it should have been created via the `axon:using-git-worktrees` skill at execution time.

**Save plans to:** the caller-provided task path, normally
`.planning/tasks/TASK-NNN/plan.md`.
- Resolve `policy enforce --scope lang.docs` once and write the plan in the resolved language,
  whatever `tier` it came from — a project that configured nothing resolves to the built-in `en`,
  which is an answer, not an absence. Code identifiers inside the doc stay English.
- (User preferences for plan location override this default)

## Scope Check

If the spec covers multiple independent subsystems, it should have been broken into sub-project specs during brainstorming. If it wasn't, suggest breaking this into separate plans — one per subsystem. Each plan should produce working, testable software on its own.

## File Structure

Before defining tasks, map out which files will be created or modified and what each one is responsible for. This is where decomposition decisions get locked in.

- Design units with clear boundaries and well-defined interfaces. Each file should have one clear responsibility.
- You reason best about code you can hold in context at once, and your edits are more reliable when files are focused. Prefer smaller, focused files over large ones that do too much.
- Files that change together should live together. Split by responsibility, not by technical layer.
- In existing codebases, follow established patterns. If the codebase uses large files, don't unilaterally restructure - but if a file you're modifying has grown unwieldy, including a split in the plan is reasonable.

This structure informs the task decomposition. Each task should produce self-contained changes that make sense independently.

## Task Right-Sizing

A task is the smallest unit that carries its own test cycle and is worth a
fresh reviewer's gate. When drawing task boundaries: fold setup,
configuration, scaffolding, and documentation steps into the task whose
deliverable needs them; split only where a reviewer could meaningfully
reject one task while approving its neighbor. Each task ends with an
independently testable deliverable.

## Bite-Sized Task Granularity

**Each step is one action (2-5 minutes):**
- "Write the failing test" - step
- "Run it to make sure it fails" - step
- "Implement the minimal code to make the test pass" - step
- "Run the tests and make sure they pass" - step
- "Commit" - step

## Plan Document Header

**Every plan MUST start with this header:**

```markdown
# [Feature Name] Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use axon:subagent-driven-development (recommended) or axon:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** [One sentence describing what this builds]

**Architecture:** [2-3 sentences about approach]

**Tech Stack:** [Key technologies/libraries]

## Global Constraints

[The spec's project-wide requirements — version floors, dependency limits,
naming and copy rules, platform requirements — one line each, with exact
values copied verbatim from the spec. Every task's requirements implicitly
include this section.]

---
```

## Task Structure

````markdown
### Task N: [Component Name]

**Files:**
- Create: `exact/path/to/file.py`
- Modify: `exact/path/to/existing.py:123-145`
- Test: `tests/exact/path/to/test.py`

**Interfaces:**
- Consumes: [what this task uses from earlier tasks — exact signatures]
- Produces: [what later tasks rely on — exact function names, parameter
  and return types. A task's implementer sees only their own task; this
  block is how they learn the names and types neighboring tasks use.]

- [ ] **Step 1: Write the failing test**

```python
def test_specific_behavior():
    result = function(input)
    assert result == expected
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/path/test.py::test_name -v`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Write minimal implementation**

```python
def function(input):
    return expected
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/path/test.py::test_name -v`
Expected: PASS

- [ ] **Step 5: Checkpoint / Commit (Honor Placement)**

- **If placement is `default-branch` (Inline mode on main checkout):**
  **DO NOT commit code directly on the default branch.** Leave changes uncommitted in the working tree so the user sees the diff directly. Use AXON CLI progress to create an internal plumbing checkpoint on the task branch:
  ```text
  <literal-axon-root>/scripts/axon-state.cmd --repo . progress TASK-NNN --subtask-id <subtask-id> --status completed
  ```
- **If placement is `worktree` (Isolated worktree):**
  Stage and commit only on the isolated task branch:
  ```text
  git add tests/path/test.py src/path/file.py
  ```
  ```text
  git commit -m "feat: add specific feature"
  ```
````

## No Placeholders

Every step must contain the actual content an engineer needs. These are **plan failures** — never write them:
- "TBD", "TODO", "implement later", "fill in details"
- "Add appropriate error handling" / "add validation" / "handle edge cases"
- "Write tests for the above" (without actual test code)
- "Similar to Task N" (repeat the code — the engineer may be reading tasks out of order)
- Steps that describe what to do without showing how (code blocks required for code steps)
- References to types, functions, or methods not defined in any task

## Remember
- Exact file paths always
- Complete code in every step — if a step changes code, show the code
- Exact commands with expected output
- DRY, YAGNI, TDD, frequent commits

## Plan Size

Keep `plan.md` under a soft budget of **20 000 bytes** (recent median is about 8 KB; the outliers
at 25-80 KB were the plans that needed the most review rounds). Over budget, first try to split the
work into sibling tasks. If it genuinely cannot split, add a `## Size justification` section right
after the header saying why. Never pad a plan to look thorough: repeat code only where a task needs
it to be read out of order.

## Self-Review

After writing the complete plan, look at the spec with fresh eyes and check the plan against it. This is a checklist you run yourself — not a subagent dispatch.

**1. Spec coverage:** Skim each section/requirement in the spec. Can you point to a task that implements it? List any gaps.

**2. Placeholder scan:** Search your plan for red flags — any of the patterns from the "No Placeholders" section above. Fix them.

**3. Type consistency:** Do the types, method signatures, and property names you used in later tasks match what you defined in earlier tasks? A function called `clearLayers()` in Task 3 but `clearFullLayers()` in Task 7 is a bug.

If you find issues, fix them inline. No need to re-review — just fix and move on. If you find a spec requirement with no task, add the task.

## Execution Handoff

**Tracked `/axon:plan` caller:** return to the command without presenting the generic execution
choice below. The command owns the one next-action handoff after it records plan approval and the
`plan → ready` transition.

For an untracked or standalone caller only, after saving the plan offer execution choice:

**"Plan complete and saved to the task's `plan.md`. Two execution options:**

**1. Subagent-Driven (recommended)** - I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** - Execute tasks in this session using executing-plans, batch execution with checkpoints

**Which approach?"**

**If Subagent-Driven chosen:**
- **REQUIRED SUB-SKILL:** Use axon:subagent-driven-development
- Fresh subagent per task + two-stage review

**If Inline Execution chosen:**
- **REQUIRED SUB-SKILL:** Use axon:executing-plans
- Batch execution with checkpoints for review

## Journal note

When invoked from `/axon:plan`, do not write journal entries here: the command records the
`proposed` entry and the engine records `approved` when the plan gate is set. See
`axon:interaction-contract`.
