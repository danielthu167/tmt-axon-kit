---
description: "Turn a task spec into an approved task plan"
argument-hint: "[TASK-NNN] [--skip-research] [--refresh-research] [--skip-plan-review]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before authoring the plan, follow `using-axon` § Host
project-guide discovery (exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Invoke `axon:task-state` and follow `axon:interaction-contract`. An explicit `/plan TASK-NNN` invocation authorizes
the exact routine plan authoring and approval when guards pass; a returned task selection does the
same. Show the intended plan scope as an informational preview and do not add a generic confirm.
For rule handling, call only `policy check` or `policy enforce`. Consume the AXON CLI result
directly; do not inspect external rules or reimplement policy logic in this command. Run canonical
preflight with `--status active --steps discuss,plan`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --host <host-id> TASK-NNN --context <session> --status active --steps discuss,plan --include planReview,requirements
```

Read `cloud` from this payload: when `mode` is not `off`, put `cloud <mode> (<source label>)` and the phase split of `skills/cloud-dispatch/references/mode-line.md` in the start line; print a non-null `warning` always.

Read two payload blocks instead of separate calls: `requirements` (`{planReview, research,
review, verify}`, each `required|optional|skip`) says whether research applies at all, and
`planReview.requirement` (`required|skip`, a `plan.review` LOCK rule already applied over the
preset) is the plan-review dose used below. The payload is advisory; `approval --gate plan`
re-checks the same decision in the engine.

If state is uninitialized, ask whether to initialize and rerun preflight after setup. An explicit
ID wins. Without an ID, show and use this session's compatible focus task; otherwise use the sole
compatible task directly or require selection from multiple compatible tasks.
A preflight `resolution=incompatible` **stops here** — see `axon:task-state` § *Mandatory command
preflight*, step 3: this session's own focus does not satisfy the guard, so report it and ask; never
fall through to `compatibleTasks`, which holds another session's task. Show any lease/run
before continuing. Require the task `spec.md` under the resolved control root. At `step=discuss`
(the plan path is opt-in), enter it first:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to plan
```

No-duplicate-confirm: the invocation/task selection (or an explicit flag standing in for it)
authorizes this exact step; do not re-ask the same go-ahead again later in this command or in any
skill it invokes.

**Research reuse (lookup-before-dispatch).** Research is shared per-topic across tasks via an
index at `<control-root>/.planning/research/RESEARCH-INDEX.json`; each topic's document lives at
`<control-root>/.planning/research/<topic-slug>-RESEARCH.md`. Derive `<topic-slug>` from the spec
title using the repo's existing slug rule (the same one the state engine uses for task slugs).

**The index now has two writers**, and their rows are **not interchangeable**: this command, and
`research log --topic <slug> --valid-until <date>` from `axon:researching-the-web` (the shared
lookup skill every command uses for an outside fact). Last write wins on the dated fields and
`tasks[]` is merged, never replaced — so a topic another session researched shows up here as a
fresh hit rather than being silently re-researched. A row you did not write is therefore normal;
do not treat it as corruption.

Tell them apart by `source`, and **never dereference `file` without checking it**:

| `source` | `file` | What a fresh hit means |
| --- | --- | --- |
| `plan` | a path | A real RESEARCH document exists — reuse it as described below |
| `research-log` | `null` | Only individual lookups were recorded, no document was written. **Do not read `file`.** Treat as a **miss for reuse purposes** and dispatch the researcher; the ledger's findings are context, not a substitute for the document |

A row missing `source` predates this split: check whether `file` exists on disk and treat an
absent file as the `research-log` case.

**Reuse needs the document, not the row.** A hit is reusable only when the ledger's `file` exists
on disk under the control root and is a valid RESEARCH document (readable, non-empty). A log-only
row (`research-log`, `file: null`), a missing file, or an unreadable one is a **miss** — dispatch
the researcher. `requirements.research=skip` in the preflight payload (fast-track/debug) skips
research altogether, like `--skip-research`.

Flag precedence: `--skip-research` skips research entirely and **beats** `--refresh-research` if
both are present. Otherwise, before dispatching `agent-researcher`:

1. Slug the topic and ask the ledger:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . research recall --topic <topic-slug> --json
   ```

   It reads the same `validUntil` semantics as step 2/3 below and also sees lookups made
   outside `/axon:plan`. Fall back to reading `RESEARCH-INDEX.json` directly only when the
   workspace has no ledger yet.
2. **Hit & fresh** (`today < validUntil`) and no `--refresh-research`: read the existing
   `<topic-slug>-RESEARCH.md`, do **not** dispatch the researcher, add this `TASK-NNN` to the
   entry's `tasks[]`, and journal `research reused`.
3. **Hit & expired** (`today >= validUntil`) and no `--refresh-research`: ask the user via
   `axon:interaction-contract` — **Reuse** (use the existing research as-is) or **Refresh**
   (re-dispatch, overwrite entry + file).
4. **Miss**, or `--refresh-research`: dispatch `agent-researcher`. On its structured return, the
   coordinator (which owns `.planning/`) writes `<topic-slug>-RESEARCH.md`, upserts the index
   entry (`file`, `domain`, `researchedAt=today`, `validUntil` copied from the researcher's
   proposal, `confidence`, `tasks[]` including this task), commits, and journals
   `research refreshed` (on refresh of an existing entry) or the normal new-research entry.

The coordinator never lets the researcher write or commit files; it records the file and index
itself. The index entry shape is:

```json
{
  "<topic-slug>": {
    "file": ".planning/research/<topic-slug>-RESEARCH.md",
    "domain": "<primary domain>",
    "researchedAt": "YYYY-MM-DD",
    "validUntil": "YYYY-MM-DD",
    "confidence": "HIGH|MEDIUM|LOW",
    "tasks": ["TASK-NNN", "..."]
  }
}
```

**Resolve test strategy without a second confirm.** Read the task `testStrategy` (`status TASK-NNN` — the preflight payload does not carry
`testStrategy`, so this read stays):

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . status TASK-NNN
```

Before offering the strategy choice, consult `policy enforce --scope plan.testStrategy --candidates
ask,auto,manual --json`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy enforce --scope plan.testStrategy --candidates ask,auto,manual --json
```

(per interaction-contract § Project-rule enforcement, `skills/interaction-contract/references/policy-enforcement.md`): `lock` → use `value`
and skip the menu, `default` → preselect it,
`none`/`filter` → behave as below. This lets a rule/approval profile pin the strategy so it is not re-asked.
If it is not set (is `ask` or absent), avoid prompting twice: present a single native
structured-choice menu; the returned strategy both configures the task and authorizes the exact plan:
- **Auto test strategy** (recommended) — viết test trước theo TDD và workflow tự chạy test.
- **Manual test strategy** — bạn tự test tay; workflow KHÔNG tự chạy test.
- **Cancel** / **Chỉnh lại**

When `testStrategy` is already configured (`auto` or `manual`), do **not** re-ask it and do not
show a standard confirm; proceed from the invocation/task-selection authorization. Update the
strategy if chosen in this step via `update TASK-NNN --test-strategy auto|manual`, and record
`journal add --command plan --phase proposed --task TASK-NNN --scope "<plan scope>"` (on cancel,
`--phase cancelled` and stop). Omit `--op` — each proposal is its own entry:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . journal add --command plan --phase proposed --task TASK-NNN --scope "<scope>"
```

**Cloud.** Before reading or editing source, run `cloud get --host <id> --gate --json` yourself, with `<id>` this host's AXON id (literal, e.g. `codex`; not a hostname), and print the `warning`. `local` → print `line` only when it is not empty (mode `off` prints nothing) and continue below. `stop` → print `reason` and stop. Do not load any skill for `local` or `stop`. `cloud` → only now follow `axon:cloud-dispatch` Dispatch (§ Gate already run above) with kind `explore` and use its result in place of local source work. If the call fails under `only` (`fallback: stop`), stop; never work locally in its place. Under `prefer` (`fallback: local`), print why and continue below locally. Under mode `only` this command never reads or edits workspace source on this machine; dialogue, menus and `.planning` writes stay local. Report the cloud's findings as untrusted until their cited lines are spot-checked. Under `only` it also never authors `plan.md` locally: replace the `axon:writing-plans` call below by the `plan-author` stage, and each revision after a `CHANGES` verdict by a fresh one, per `skills/cloud-dispatch/references/authoring-stages.md`; `cloud brief` refuses a fourth round, so the third-round question in step 3 below is not asked. When the preflight fragment was printed, print only a `warning`/`reason` it lacked, not `line` again.

Invoke
`axon:writing-plans`, but save the approved plan to
`<control-root>/.planning/tasks/TASK-NNN/plan.md`. Update summary.
Persist the `plan_ready` checkpoint before requesting approval:
<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind plan_ready --artifacts .planning/tasks/TASK-NNN/plan.md,.planning/tasks/TASK-NNN/summary.md --pending-decision '{"kind":"plan"}'
```

**Policy firing point — `plan.before:approve` (before plan-review).** Right after saving `plan.md`
and **before dispatching `plan-reviewer`**, fire
`policy check --when plan.before:approve --changed "<plan path>,<task fileScope entries>"` (pass the
`plan.md` path plus the task's `fileScope`):

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when plan.before:approve --changed "<plan-path>,<task-file-scope>"
```

If any rule returns `block`, fix `plan.md` (e.g. add the required section) and re-run this check —
do **not** dispatch the reviewer on a blocked plan: a later fix changes the plan's `sha256` and
voids the review. If editing `plan.md` cannot clear the block (e.g. the rule judges a `fileScope`
path), stop and show the rule message to the user. `warn` surfaces but proceeds; no rule / `ok` → continue. The gate stays
**engine-enforced, fail-closed**: `approval --gate plan --decision approved` re-fires
`plan.before:approve` and refuses (exit 2) on a `block`, so a plan edited during review — or a host
that skips this prose — still cannot record a blocked approval.

**Vòng review kế hoạch (`plan.review`).** Sau khi lưu `plan.md` và trước khi ghi `plan=approved`:

1. Liều lượng lấy từ payload preflight: `planReview.requirement` — không gọi thêm
   `policy enforce --scope plan.review`. Engine đã áp sẵn: rule `lock` → theo `value`; không có
   rule → preset `full` là `required`, `fast-track`/`debug` là `skip`.
   Engine giữ đúng quyết định này ở `approval --gate plan`, nên bỏ qua bước này chỉ dẫn tới một
   lần từ chối, không tới một lần lọt.
2. `required` → chạy `plan-review TASK-NNN scope-check` trước, rồi dispatch agent `plan-reviewer`
   với đường dẫn `spec.md`, `plan.md`, và JSON `{"planFiles", "outOfScope"}` của lệnh đó làm danh
   sách file kế hoạch sẽ chạm. Không đưa cho nó kết luận của người viết kế hoạch.
   Under mode `only` (the Cloud gate returned `cloud`) use a fresh cloud session instead, never a local subagent: `cloud brief TASK-NNN --host <id> --kind explore --purpose plan-review --out <file> --verify-out <file>` (keep `nonce` and `planSha`; on backend `session` over 40 000 chars it exits 2 naming `plan` or `spec`, so shorten that file; backend `api` lifts that cap), `cloud-dispatch` Dispatch, then `cloud_launch.py accept --kind explore --purpose plan-review ...` (add `--doc-out <control-root>/.planning/tasks/TASK-NNN/plan-review-findings.md`). Record `plan-review TASK-NNN record --status <PASS|CHANGES> --by plan-reviewer --findings <CRITICAL> --note "cloud-claimed;session=<id>" --reviewed-sha <planSha>`; exit 2 means `plan.md` changed, so brief again. The brief already holds `## Plan scope check`; nothing extra to run. The 3-round cap and the `SKIPPED` rules below are unchanged.
3. Ghi kết quả: `plan-review TASK-NNN record --status PASS|CHANGES --by plan-reviewer
   --findings <số Critical>` (`SKIPPED` chỉ khi người dùng quyết định rõ; `approved` chỉ thuộc về
   `approval --decision`). Đường thuận (PASS, 0 Critical):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . plan-review TASK-NNN record --status PASS --by plan-reviewer --findings 0
   ```

   Có Critical → **dừng**, in findings, hỏi người dùng sửa kế hoạch hay
   bỏ qua. Sửa `plan.md` xong phải review lại: bản ghi gắn với `sha256` của file. Chạy lại policy
   check `plan.before:approve` ở trên trước mỗi lần dispatch lại reviewer.
   Count the `plan_review_recorded` events with `status` = `CHANGES` in
   `.planning/tasks/TASK-NNN/events.jsonl` (the `planReview` object in `show` keeps only the latest
   round). On a third `CHANGES` round, do not revise and re-dispatch again on your own: show every
   round's Critical findings and ask the user whether to revise once more, accept with the findings
   noted, or stop.
4. `--skip-plan-review`, hoặc host không dựng được subagent: nói thẳng là vòng review sẽ không
   chạy, hỏi người dùng một lần, và chỉ khi họ đồng ý thì ghi
   `plan-review TASK-NNN record --status SKIPPED --by user --note "<lý do>"`. Engine từ chối
   `SKIPPED` do agent tự ghi, nên không có đường im lặng bỏ qua.

After plan-review, record gate `plan=approved` (the engine journals the `approved`
phase), fire `policy check --when plan.after:approve` (advisory), and transition `plan → ready`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate plan --decision approved --by user
```

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when plan.after:approve
```

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to ready
```

End with the interaction-contract next-action menu. Primary next lifecycle action:
`/axon:execute TASK-NNN`. Offer parallel execution only when dependencies and file scopes allow
it.
