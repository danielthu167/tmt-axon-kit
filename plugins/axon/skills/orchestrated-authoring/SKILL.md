---
name: orchestrated-authoring
description: Use only from /axon:orchestrate to author spec.md and plan.md autonomously within an already-approved (or delegated) scope. Produces the same artifacts as /axon:discuss and /axon:plan but with no per-question dialogue and no human approval gate; blocks instead of guessing. Do NOT invoke axon:brainstorming or axon:writing-plans here — their hard-gates require user interaction and would defeat orchestration.
user-invocable: false
---

# Orchestrated Authoring

Non-interactive authoring for `/axon:orchestrate`. The plain `/axon:orchestrate` invocation already
delegated the clear bounded **scope**; `--autonomous` is a synonym, not a prerequisite. This skill
turns that scope into the same artifacts the interactive commands produce, without stopping to ask. Under mode `only` the caller dispatches the `spec-check` and `plan-author` cloud stages (`skills/cloud-dispatch/references/authoring-stages.md`) and this skill authors neither file locally; the checklists below are what those briefs carry.

**Checkpoint delegation:** This authoring skill delegates all task-state checkpoint responsibilities to its caller (`commands/orchestrate.md`). It authors `spec.md` and `plan.md`; the orchestrator invokes `checkpoint TASK-NNN`.

> Do **not** invoke `axon:brainstorming` or `axon:writing-plans`. Those skills have
> hard-gates that require the user to answer questions and approve — invoking them re-introduces
> the prompts orchestration exists to avoid. Author the artifacts directly here.

## Document language

Before writing either artifact, resolve `policy enforce --scope lang.docs` once and write
`spec.md`, `plan.md`, and every later revision of them in the resolved language, whatever `tier`
it came from — a project that configured nothing resolves to the built-in `en`, which is an
answer, not an absence. Code identifiers inside the documents stay English.

## Documentation preview

Before either artifact, consume the caller's `documentation.requiredDocs` from preflight
`--include documentation` (refresh after creation or scope/rule changes). Include these paths
in the plan's files and verification before approval. `unknownScope` means all active pairs
are exposed; refine scope or retain them. Report rule errors explicitly. The preview runs no
effects, creates no debt or authorization; ship remains authoritative.

## Authoring `spec.md` (the discuss step)

Write `tasks/TASK-NNN/spec.md` with the structure a `/axon:discuss` spec uses. It must pass
this checklist before you record the gate — otherwise block:

- [ ] **Goal** — one sentence, the observable outcome.
- [ ] **Context** — why now; what exists; the files/areas touched (read them first, don't assume).
- [ ] **Requirements** — each concrete and testable; no "etc." / "and so on".
- [ ] **Design decisions** — each option you took *and the rejected alternative*, with the reason.
- [ ] **Out of scope** — explicit, and consistent with the approved scope (does not widen it).
- [ ] **Success criteria** — how completion is verified (tests/build/behaviour), not vibes.
- [ ] **No unresolved assumption** — every assumption is either decided here or a reason to block.

## Authoring `plan.md` (the plan step)

Write `tasks/TASK-NNN/plan.md` with the structure a `/axon:plan` plan uses. Checklist:

- [ ] **Ordered steps**, each independently verifiable and small enough to review.
- [ ] **Files per step** — name the files/functions each step changes.
- [ ] **Verification per step** — the exact test/command that proves the step, not "verify it works".
- [ ] **Traceable** — every spec requirement maps to at least one step; no step invents new scope.
- [ ] **Reuse first** — uses existing helpers/`.planning/codebase/` references rather than re-implementing.

Update `summary.md` after each artifact.

Cổng `plan.review` áp cho cả đường orchestrate — xem `/axon:orchestrate` step "At `plan`: plan."
cho việc dispatch `plan-reviewer` và ghi `plan-review … record` trước khi caller ghi
`plan=approved`. Kỹ năng này chỉ viết `plan.md`; nó không tự ghi gate hay dispatch reviewer.

## Block instead of guess

Return a **block** (so the caller records `task block` and stops) when, rather than asking:

- the description is too ambiguous to write a confident spec or plan (a real decision is
  genuinely undetermined, not merely unstated detail you can choose reasonably);
- the work the spec/plan implies **widens the originally approved scope** — never paper over a
  scope expansion by silently broadening the artifacts.

Otherwise author the artifact, make the decisions, and record them in the artifact so the audit
trail shows what was decided and why. Do not write journal entries from this skill — the engine
emits the state-linked phases when `/axon:orchestrate` records each gate/transition. See
`axon:interaction-contract`.
