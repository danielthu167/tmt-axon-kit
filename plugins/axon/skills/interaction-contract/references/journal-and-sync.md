# interaction-contract — journal and sync
Loaded on demand from skills/interaction-contract/SKILL.md.

## Journal lifecycle (who writes what)

The journal is the human-readable **milestone & decision** trail (`tasks/TASK-NNN/journal.md` +
`.planning/journal/YYYY-MM.md`). It is **not** a mirror of every mutation — the complete machine
audit is `events.jsonl`. The journal records the moments a person cares about: lifecycle milestones
and the decisions taken. Never hand-edit journal files — always go through the CLI. Ownership is
split so entries never duplicate:

- **You (the command)** write a `proposed`/`cancelled` entry for the **authoring & execution flows**
  — `discuss`, `plan`, `execute`, `do`, `debug`, `quick`, and `orchestrate` — where a decision (or a
  bounded-run authorization) precedes a non-trivial artifact/run and capturing "what the user
  approved" matters. `/orchestrate` records this on its single authorization **even when resuming**
  (at `plan`/`ready`/`executing` there is no new scope gate, so this entry is the only record of the
  authorized stop point/budget/timeout/attempts).
  - `journal add --command <cmd> --phase proposed [--task TASK-NNN] --scope "…" [--preview "…"] [--next "…"]`
    once, **when authorized — confirmed (interactive) or delegated (`--autonomous`)** — not on every
    draft of a revise loop. For a multi-task dispatch, write **one entry per resolved task**.
  - `journal add --command <cmd> --phase cancelled [--task TASK-NNN] --note "user declined"`
    when the user picks `q`/`b` before any state change.
  - `/quick` is untracked, so it uses project-level entries with no `--task`: `--phase proposed`
    before the fix and `--phase applied` after.
  - **`--op` (idempotency):** **omit it** — each confirmed proposal/run is a distinct operation and
    gets a fresh auto-generated id, so two genuinely different runs (re-execute after a timeout or
    verification failure, a new debug run — even at the same `step`) each record their own entry and
    none is swallowed. Pass an explicit `--op` **only** to dedupe a literal retry of the *same*
    `journal add` within one invocation. Never derive `--op` from `<cmd>-<task>-<step>`: `step` is not
    an operation identity and would drop a legitimate later run. (True idempotency for the
    state-linked phases is the engine's job, keyed on the mutation's `operationId`.)
- **The engine** writes the state-linked milestone phases automatically — `created`, gate
  `approved`/`cancelled`, `started` (→executing), `paused`, `resumed`, `shipped`, `completed`,
  `blocked`, `failed` — inside the same `state_lock` as the mutation. For routine pause, block, and non-force resume,
  invocation/selection authorization is sufficient; the engine entry is the record, so do not add
  a separate `proposed`. Task cancel remains destructive, while force and ship remain high-impact:
  preview and require their mandatory confirmation, then rely on the engine-owned phase without
  duplicating it.
- Everything else is **not** journaled, by design — its audit lives elsewhere: `task update/archive`
  and `note`, intermediate transitions (`executing→review`), and `run start/attempt/stop` are in
  `events.jsonl`; `project init/configure/map/doctor` are idempotent setup ops whose record is the
  filesystem/state they produce. **Read-only** and `select`/`note` write **no** journal entry.

Resolve the repo root and values to literals in memory, then issue these as two separate bare tool
calls:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo <literal-repo-root> journal add --command plan --phase proposed --task TASK-007 --scope "<literal-scope>" --next "/execute"
```

Then issue the human-view call separately:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo <literal-repo-root> journal show --task TASK-007
```

The second call is the human view; omit `--json` (use `events.jsonl` for machine processing).

`journal add` accepts only the command-owned phases (`proposed`, `cancelled`, `applied`);
state-linked phases are engine-owned and rejected on the CLI, and `journal add` needs an initialized
workspace (it never creates `.planning` silently). `operationId` (`--op`) makes a retry idempotent.

**Ordering, not atomicity.** Under `state_lock` the write order is `state.json` → `events.jsonl` →
journal, and the lock *serializes* writers (no interleaving). It is **not** a single atomic commit:
a crash can leave `state.json` ahead of the journal. That is the safe direction — `state.json` +
`events.jsonl` are authoritative, the journal only ever *trails* them and never claims something
that did not happen. Each journal file is rewritten atomically (temp+rename), so a retry with the
same `operationId` recovers a missing entry without duplicating one.

## Auto-sync rule (`.planning` git repo)

`.planning` is its own git repo, separate from the code repo and excluded from it via the
code repo's `.git/info/exclude` (never via the code repo's tracked `.gitignore`). `project init`
bootstraps this repo and the exclude entry idempotently. It is **local by default**; it can sync to a
Git remote (`config-git --sync remote --remote <url>`), in which case the engine fetches + rebases
onto `origin/main` before each mutation and pushes after committing (never force-push), and a
committed-but-unpushed step blocks new work until `sync --retry-push`/`--resume-after-rebase`.
Whether each command commits its step is governed by the policy flag `policy.git.autoCommit`
(default **on** for new projects; required on when sync is remote).

- **The engine auto-commits — you do not need to call `sync` manually.** Task mutations
  (`create`, `transition`, `approval`, `evidence`, `update`, `pause/block/resume/cancel/fail`,
  `ship`, `progress`, `note`, `select`, `archive`, `review`) and project-level writers
  (`init`, `configure`, `doctor --fix`, `default-branch set`, `journal add`) run a **built-in
  auto-sync finalizer** after they persist: it stages all of `.planning` and makes **one** commit
  (`[TASK-NNN] <command>(<step>): <task title>`, or `[planning] <command>: <note>` for project ops),
  a no-op when nothing changed. It never pushes and only ever touches `.planning`. So the workspace
  is left clean automatically — the agent cannot "forget" to commit. (The explicit `sync` verb still
  exists for project-level commits and as a belt-and-braces final flush; it is idempotent.)
- **Verify clean after a step.** The engine re-checks `.planning` after committing. If staging,
  commit, or the post-commit clean check fails, the mutation remains persisted but the CLI exits
  with code `4` and one structured `planning_sync_failed` payload
  (`mutationApplied=true`, `planningCommitted=false`). Do **not** report the command as done;
  surface this partial failure and stop.
- **When `policy.git.autoCommit` is off:** the finalizer is a deliberate no-op (the workspace stays
  dirty). Do **not** just print a one-line reminder — make it a **direct choice inside the single
  hand-off menu**, recommending re-enable:
  ```text
  ⚠️ Auto-commit .planning đang tắt — bước này chưa được lưu vào git.
  1. Bật auto-commit lại ngay   ← gợi ý   (config-git --auto-commit on)
  2. Commit planning lần này     (sync --manual)
  3. Để nguyên
  ```
  This is part of the one hand-off, not a separate prompt chain. Option 1 → `config-git
  --auto-commit on`, which immediately commits the flag plus all pending planning changes and
  returns the commit SHA. Option 2 → `sync --manual` (commits regardless of the flag, returns
  `"suggestEnableAuto": true`). A manual sync never loses data.
