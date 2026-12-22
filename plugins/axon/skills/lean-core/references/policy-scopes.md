# Policy scopes
Loaded on demand from skills/lean-core/SKILL.md.

## Scope registry

| Scope | Consumed by | Choice it governs |
| --- | --- | --- |
| `ship.level` | ship | Ship level `L0`/`L1`/`L2`/`L3` |
| `execute.mode` | execute | `inline`/`subagent`/`parallel`/`cloud` (`cloud` only while `execute.cloud` allows it) |
| `execute.cloud` | execute | Cloud mode `off`/`prefer`/`only`, no rule = `off` (legacy `disabled`/`enabled` = `off`/`only`); set via `/axon:cloud`. `prefer`/`only` consents to repo upload and usage cost |
| `execute.cloud.<host>` | execute | Per-host override of `execute.cloud`; project beats machine, host beats default; `cloud get --all-hosts` lists every host's effective mode |
| `execute.cloud.model` | execute | Cloud model name passed as `--model <name>` at open (no brackets, e.g. `opus[1m]`); no rule = cloud default |
| `execute.cloud.effort` | execute | Cloud effort `low`/`medium`/`high`/`xhigh`/`max`, passed the same way (unverified); no rule = cloud default |
| `execute.cloud.waitBudgetMinutes` | execute | Minutes `wait` may last for one cloud run, a whole number 1-720; no rule = 60 |
| `execute.approval` | execute | Per-run approval mode `manual`/`checkpoints`/`autonomous` |
| `plan.testStrategy` | plan | `ask`/`auto`/`manual` |
| `plan.review` | plan, orchestrate | Independent plan review before `plan=approved`: `required`/`skip`. No rule → preset `full` is `required`, `fast-track`/`debug` is `skip` |
| `execution.autoReadiness` | orchestrate | Whether an orchestrated run may close the `userReadiness` gate itself: `off` (default) / `on` |
| `command.default` | session start, using-axon | The AXON command (`work`, `do`, `orchestrate`, …) a request runs through when the user names none; no rule = route as usual |
| `ship.skillProposal` | ship | `off` silences the repeated-work skill proposal; no rule = on |
| `lang.default`, `lang.chat`, `lang.docs`, `lang.comment`, `lang.content`, `lang.git` | see Language scopes | Language codes |

The registry is open-ended: a scope no command consults yet is inert until one does.

**`execution.autoReadiness` set to `on` is high impact, not a routine rule write.** It grants
standing authorization for an unattended run to approve readiness. Preview exactly that and obtain
one explicit confirmation before saving it. It never covers merge, base movement, or a conflict.

Decisions are read at decision time with `policy enforce --scope <scope> --json`. The result
carries `decision`, `value` or `allowed`, `source` (`local`, `global`, `builtin`), and a `ruleId`
when a real rule matched.

- `lock` → apply `value` and skip the menu.
- `filter` → show the menu limited to `allowed` (a `forbid` rule removed the rest).
- `default` → preselect `value`; every option stays selectable.
- `none` → no rule; behave as before.

A scope's own front-door command is exempt from "lock skips the menu": `rule` for any scope. There the current value is state to display, never a reason to hide
the command's own question.

## Layer merge

Any project decision for a scope wins (for `execute.cloud*` a non-lock one reads as `off`). A global rule binds only when the project decided nothing
for that scope, and only if the scope is in the machine opt-in set `globalRuleScopes` (default:
`lang.*`; `ship.level` and `execute.mode` stay excluded; `execute.cloud*` scopes are included). Legacy
`profile.language` still synthesizes a decision with the stable id `axon-lang-chat`.

In an uninitialized git repository the cloud mode `off` may live in a sidecar, `<git-common-dir>/axon-cloud.json`
(only `off`; a bad file reads as `off`). It is read whenever the project layer holds no cloud decision; a project rule wins.

Conflicts are checked within one layer only. Across layers the project rule wins by precedence.

## Language scopes

- `lang.chat` — the conversation. Only this scope still reads `profile.language` after project and
  global rules.
- `lang.docs` — documents, including a rule's `reason` text: resolve it once and write the reason
  in the resolved language, whatever `tier` it came from.
- `lang.comment` — developer-facing code comments.
- `lang.content` — strings the product's end users see.
- `lang.git` — release/bump commit prose and MR/PR title/body. Prefixes/trailers stay English;
  branch slugs and engine-written task/checkpoint subjects are exempt. Lock it separately to
  override `lang.default`.
- `lang.default` — the fallback the other five fall to before the built-in.

With no rule set, `lang.chat`, `lang.default`, `lang.docs`, `lang.comment`, and `lang.git` fall to the built-in
`en`; `lang.content` falls to `auto`, meaning unconstrained — match the strings already there.
`policy lang status` prints all six with their `tier`: own rule, `lang.default` rule, global own
rule, global `lang.default`, global profile, or built-in.

## Event rules

A generic rule names a workflow event in `when` (for example `ship.l3`) and an `effect`. Events are
consulted with `policy check --when <event>`, which runs the matching effects for real — it is not
a dry check. An effect is either built in or a project-local script at
`.planning/effects/<name>.py`, which is trusted, unsandboxed code. `match.changedPaths` limits an
effect to changes that touch a matching path. `--timeout-seconds` (1..1800, default 30) sets the
subprocess budget of a project-local effect.

Artifact transport: ship effect payloads carry `artifactRoot`
(`<control repo>/.planning/artifacts/<task>`), separate from the checkout `repoRoot`. An effect may
return `artifacts`: relative paths under `repoRoot` (copied to the same relative path under
`artifactRoot`) or absolute paths already inside `artifactRoot`. The engine preserves them before
any worktree removal and returns `artifactManifest` (path, durablePath, size, sha256). A missing or
unreadable file, `..`/symlink path, or different bytes already at the destination blocks with
`code: artifact-preservation-failed`, `retryable: true`; sources are never deleted and durable
files are never overwritten. Identical re-runs are idempotent. Cleanup must not proceed on failure.

Valid `when` values are the built-ins below plus project-declared names in `policy.json` →
`events[]` (`policy event add/list/remove`). An undeclared event name is rejected.

| Event | When it fires |
| --- | --- |
| `command:menu` | a scoped menu is about to show (decision rules) |
| `spec.before:approve` / `spec.after:approve` | around recording `spec=approved` |
| `plan.before:approve` / `plan.after:approve` | after `plan.md` is saved and again at the plan gate; after approval |
| `execute.before:dispatch` / `execute.after:complete` | around handing a task to execution |
| `review.before:start` / `review.after:verdict` | around the whole-task review |
| `verify.before:run` / `verify.after:evidence` | around running the suite |
| `ship` | any ship action |
| `ship.step.before:create-mr` | right before any MR/PR is created |
| `ship.l3` | only after an L3 MR/PR merges into the default branch |
| `*` | every event |

Built-in effects:

| Effect | `params` | Result |
| --- | --- | --- |
| `lock-decision` | the decision rule's `scope`/`op`/`value` | decision time only |
| `require-files-together` | `files[]`, `mode` (`block`/`warn`) | block or warn when part of the group changed without the rest |
| `docs-in-sync` | `pairs[]` (`code[]` globs → `docs[]` paths), `mode`, `debtMaxDays` (default 14) | block or warn when changed code matches a pair but its docs did not change |
| `stamp-date` | `file`, `pattern` (uses `<DATE>`) | warn when the line is not stamped with today's local date |

Project-local effects such as `bump-version` are documented per project.

## Conflict review detail

Before an add or edit is saved, read the rules in the same layer and scope, the rules that run
effects, and the optional `# axon-touches: <ns:name> <action>[, …]` header in the first 20 lines of
each project-local effect. Read the host's persistent memory notes only when the host has them;
otherwise say "checked rules and effects only; no host memory available" and claim nothing more.

List any suspected undeclared chain — for example a note or rule that stops an app, plus an effect
that relaunches only apps still running.

For a project-local effect, the retry after `needs-decision` carries both
`--effect-authorization <token>` and `--accept-conflict <id> --reason "<text>"`.

## Approval profiles

- `careful` — the shipped default: `defaultApprovalMode=checkpoints`, no locks.
- `fast` — `defaultApprovalMode=autonomous` plus locks `ship.level=L3`, `execute.mode=subagent`,
  `plan.testStrategy=auto`: approve once at the start, then run without re-asking each gate.

A preset owns only its own `preset-*` rules. Applying one replaces them, reverting is
`preset careful`, the user's own rules are never touched, and re-applying is idempotent. The safety
invariants still hold: the one initial scope approval and the ship decision remain, and
`cancel`, `archive`, and `--force` always confirm.
