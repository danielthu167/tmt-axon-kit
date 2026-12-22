---
description: "Apply one tiny, obvious code fix with a project journal entry but no task state"
argument-hint: "<change>"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before applying the fix, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Parse **$ARGUMENTS** and require a concrete change whose cause and target are already clear.
Follow `axon:interaction-contract`. `/quick` stays untracked: it does **not** prompt to init.
Read `.planning/project/policy.json` when present.

- Do not create, select, pause, resume, or mutate a task, and do not touch `state.json`.
- If `.planning` is **already initialized**, record a project journal entry (`journal add`, no
  `--task`) before and after the fix. If it is **not** initialized, make the change without a
  journal — never create `.planning` for a quick fix (the `journal` CLI also refuses to).
- Hard limit: 3 minutes and maximum 3 changed files, a refusal threshold, not a target: bigger
  work goes to `/axon:work` or a tracked task, never trimmed to fit. It is the one hard edge of
  `axon:interaction-contract` § *Soft size taxonomy (routing hint)* (`skills/interaction-contract/references/routing-taxonomy.md`).
- Never use quick for schema/migration, API contracts, security-sensitive code,
  dependencies, architecture, broad refactors, or unknown-root-cause bugs.
- **Dirty-tree guard (inline run).** `/quick` edits in place, so the working tree must be clean.
  Check `<literal-axon-root>/scripts/axon-state.cmd --repo . worktree status --json`; if dirty,
  **stop** and ask the user to stash or
  commit first. Never auto-stash, auto-discard, or absorb the user's existing changes. (If a dirty
  file would overlap your change, always stop.)

The `/quick` invocation authorizes this exact routine change once the concrete cause, target, limits,
and dirty-tree guard are clear. Restate the exact scope and show an informational **preview** of the
files to change, then proceed without a generic confirm. Ask only if an outcome-changing ambiguity
remains; scope expansion or any destructive/external action must leave `/quick` and use the
appropriate guarded flow. When initialized, record the proposal first:

Resolve every placeholder and the stable AXON root in memory, then issue this as one bare tool call:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . journal add --command quick --phase proposed --scope "<literal-restated-change>" --preview "<literal-files>"
```

**Cloud.** Before reading or editing source, run `cloud get --host <id> --gate --json` yourself, with `<id>` this host's AXON id (literal, e.g. `codex`; not a hostname), and print the `warning`. `local` → print `line` only when it is not empty (mode `off` prints nothing) and continue below. `stop` → print `reason` and stop. Do not load any skill for `local` or `stop`. `cloud` → only now follow `axon:cloud-dispatch` Dispatch (§ Gate already run above) with kind `write` and use its result in place of local source work. If the call fails under `only` (`fallback: stop`), stop; never work locally in its place. Under `prefer` (`fallback: local`), print why and continue below locally. Under mode `only` this command never reads or edits workspace source on this machine; dialogue, menus and `.planning` writes stay local.

Before the first code edit, resolve `policy enforce --scope lang.comment` (developer-facing
comments) and `policy enforce --scope lang.content` (strings the product's end users see)
separately. Apply each value whatever `tier` it came from; `auto` means match the strings already
in the file. Identifiers stay English.

Once authorized, make the smallest safe change and invoke
`axon:verification-before-completion` with focused verification. Then close the journal
(when initialized):

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . journal add --command quick --phase applied --note "<literal-files-changed-and-verification-result>"
```

If the user picks `q`/`b` before the change, record `--phase cancelled` instead (when initialized)
and stop. Stop when the cause is unclear or limits are exceeded. End with the interaction-contract
next-action menu: recommend `/axon:do` for a larger clear change or `/axon:debug`
when the root cause is unknown.
