# interaction-contract — policy enforcement
Loaded on demand from skills/interaction-contract/SKILL.md.

### Project-rule enforcement (applies to every command)

Project rules (`/axon:rule`, stored in `policy.json` → `rules[]`) can **lock**, **forbid**, or
**default** a decision before you offer it. This is generic — it is not specific to any one command.
Whenever you are about to present a choice UI/text menu (or pick a default) for a decision that maps to a
named **scope**, first consult the engine and apply the result. Never hardcode per-command logic;
always go through the CLI so new rules take effect without code changes:

Resolve the stable AXON root, scope, and optional candidates to literals in memory, then issue one
bare tool call:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy enforce --scope <literal-scope> <literal-candidates-flag-if-any> --json
```

Apply the returned `decision`:

- `lock` → **do not show the menu.** Use `value` and tell the user it is pinned:
  `<scope> pinned to <value> by rule <ruleId> (<reason>)`. The user cannot override it here.
  When the payload's `source` is `global` there is no project rule, so `ruleId` is `null` — say
  `pinned to <value> by the machine-wide setting` instead of rendering `by rule None`.
- `filter` → show the menu limited to `allowed` (the forbidden options are removed).
- `default` → present the menu normally but preselect `value` as the recommended option.
- `none` → no rule; behave exactly as before.

Enforcement only constrains *which option* a scoped choice offers. A locked routine/reversible
value proceeds under the command's invocation authorization; a locked high-impact value still
requires its mandatory confirmation.

**A scope's own front-door command is exempt.** When a command exists precisely to *set* a scope —
`/axon:rule` for any scope — the current locked value is state to
**display**, never a constraint on that command's own question. Applying "lock suppresses the menu"
there would make the off-switch unreachable exactly when it is set. Suppression applies only to
commands that *consume* the scope.

**Scope registry** (dotted, stable names — reuse these; add new ones as commands gain enforceable
choices, and document them here and in `/axon:rule`):

| Scope | Command | Choice it governs |
| --- | --- | --- |
| `ship.level` | `/axon:ship` | Finish ship level `L0`/`L1`/`L2`/`L3` |
| `execute.mode` | `/axon:execute` | Isolation/execution mode `inline`/`subagent`/`parallel`/`cloud` (`cloud` only while `execute.cloud` allows it) |
| `execute.cloud` | `/axon:execute`, `/axon:orchestrate` | Cloud mode `off`/`prefer`/`only`; no rule means `off`. Legacy `disabled` = `off`, `enabled` = `only`. Only a `lock` counts; read it with `cloud get --host <id> --json`, set it with `/axon:cloud` |
| `execute.cloud.<host>` | `/axon:execute`, `/axon:orchestrate` | Per-host override of `execute.cloud` (host ids from `HOST_CAPABILITIES`); project host, project default, machine host, machine default, built-in `off` |
| `execute.cloud.model` | `/axon:execute` | Cloud model name passed as `--model <name>` when the session opens; bracketed names such as `opus[1m]` are rejected though `claude --model` accepts them; no rule keeps the cloud default |
| `execute.cloud.effort` | `/axon:execute` | Cloud effort `low`/`medium`/`high`/`xhigh`/`max`, passed the same way as `--effort` (not verified); no rule keeps the cloud default |
| `execute.cloud.waitBudgetMinutes` | `/axon:execute` | Minutes the cloud wait may last, a whole number 1-720; no rule keeps 60 |
| `execute.approval` | `/axon:execute` | Per-run approval mode `manual`/`checkpoints`/`autonomous` |
| `plan.testStrategy` | `/axon:plan` | Test strategy `ask`/`auto`/`manual` |
| `plan.review` | `/axon:plan`, `/axon:orchestrate` | Có bắt buộc vòng review kế hoạch độc lập trước khi ghi `plan=approved` không: `required`/`skip`. Không có rule thì preset `full` là `required`, `fast-track`/`debug` là `skip`. Engine ép fail-closed ở `approval --gate plan` |
| `execution.autoReadiness` | `/axon:orchestrate` | Whether `--until review`/`--until ship` may close the `userReadiness` gate itself: `off` (default — stop and ask once) / `on`. Setting it `on` is a one-time high-impact confirmation that grants standing authorization for exactly that gate; it never covers merge, base movement, or a conflict, and the approval still self-expires on `headSha`/`baseSha` change |
| `lang.default` | `/axon:rule` | Base language code when a more specific `lang.*` scope has no rule. Built-in `en` |
| `lang.chat` | every command (via interaction-contract) | Chat language with the developer. **The only scope `profile.language` still feeds** — own rule → `lang.default` rule → `profile.language` → built-in `en`, and at tier `builtin` (no rule, no profile) mirror the developer instead of forcing `en` |
| `lang.docs` | `/axon:discuss`, `/axon:plan`, `/axon:orchestrate`, `/axon:explore`, `/axon:rule` | `spec.md` / `plan.md` / rule `reason`. Own rule → `lang.default` rule → built-in `en`. Research notes exempt |
| `lang.comment` | `/axon:execute`, `/axon:orchestrate`, `/axon:do`, `/axon:debug`, `/axon:work`, `/axon:quick` | Developer-facing comments. Own rule → `lang.default` rule → built-in `en`. Identifiers always English |
| `lang.content` | `/axon:execute`, `/axon:orchestrate`, `/axon:do`, `/axon:debug`, `/axon:work`, `/axon:quick` | End-user-facing string literals — distinct from `lang.comment`. Own rule → `lang.default` rule → built-in **`auto`**, meaning unconstrained: match the product's existing strings rather than imposing English on a non-English UI |
| `lang.git` | `finishing-a-development-branch` | Release/bump commits and MR/PR title/body. Own → `lang.default` → `en`. Prefixes/trailers stay English; task/checkpoint subjects and branch slugs are exempt |

`profile.language` reaches only `lang.chat`. The other five scopes use repository rules or built-in
defaults, so an unconfigured repo writes English comments and planning docs on every machine.

A scope with no **project** rule is usually a no-op, but scopes in `GLOBAL_FALLBACK_SCOPES`
(`lang.*` and the cloud scopes `execute.cloud*`) still resolve through machine and/or builtin layers — for `lang.*`
that machine layer is `lang.chat`'s alone; the cloud scopes resolve through `cloud get`, which adds the per-host order. Consulting
`policy enforce` for a scope not yet in the registry is always safe. Prefer adding the consult
call (cheap, generic) over leaving a decision unenforceable.

#### Event-time rules (`policy check --when`)

Decision-time `policy enforce` constrains *a menu choice*. The companion **event-time** gate runs
at points in the workflow (e.g. shipping) and lets a rule *act* — verify files, stamp a date, bump a
version. A generic rule is `{id, when, match, effect, params, reason}` (the older typed-`kind`
field is gone — `effect` is the discriminator now). Every command that reaches a known event calls
the engine once; it runs rules whose `when` and `match` both hold and returns the worst-of
`ok < warn < needs-confirmation < block`:

Resolve all selected values to literals in memory, then issue one bare tool call:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when <literal-event> <literal-changed-and-ship-level-flags-if-any> --json
```

`block` stops the action; `needs-confirmation` means a project effect's persisted executable scope
no longer matches and the script is not run; `warn` is surfaced but proceeds; `ok` is a no-op —
except a result carrying `code: skip-stale-auth-out-of-scope` (see standing authorization below):
proceed, but relay its `message` to the user verbatim, because it names a re-authorization that is
still pending. `ship create-mr` repeats those results as one `{"status":"notice",…}` JSON line on
stderr.
Adding a rule needs no command change. Rules are only created through `/axon:rule`, which validates
them (and resolves their effect) at the create gate.

A rule's `match` block is engine-enforced as an exact recursive subset of the event context
(`event`, `shipLevel`, `changedFiles`, `requestText`, and semantic fields such as
`mergedToDefault`). A condition like `mergedToDefault:true` therefore fires only when the context
contains that value; a mismatched rule is skipped before any project script executes.
The reserved key `changedPaths` is the one non-exact condition: a non-empty array of path globs
(`**/` zero or more dirs, `**` anything, `*`/`?` within one segment). The rule matches only when
at least one file in `authoredChangedFiles` (the changed files minus AXON's own ship commits)
matches a glob, so `{"changedPaths":["ixt-tool/**"]}` skips the effect when nothing under
`ixt-tool/` changed. It is ANDed with the other keys; an empty or non-string array is rejected.

An **effect** resolves two ways: a built-in shipped in the engine, or a project-local script at
`.planning/effects/<name>.py`. A project-local effect is **trusted code** (same trust level as a git
hook — not sandboxed); the engine runs it by subprocess with a JSON payload on stdin and fails
**closed** to `block` on timeout / bad output.

Optional top-level `timeoutSeconds` (integer `1..1800`, set via
`policy rule add|replace --timeout-seconds`) sets the subprocess budget for
that rule's project-local effect. When omitted, the engine uses the built-in
default of 30 seconds. Invalid values are rejected when the rule is saved.
The field is not part of `standingAuthorization`.

A **project-local unsandboxed event effect** is high impact at rule creation/edit time. `/axon:rule`
must preview the exact effect path, event, and parameters and obtain one **creation-time standing
authorization** before saving the rule. That authorization covers future executions only for the
declared path/event/params and match scope (plus the authorized script digest), so later execution
does not ask again. The engine persists that exact declaration in `standingAuthorization`. A
changed path, event, parameters, match, or script content returns `needs-confirmation` without
executing. Any undeclared or expanded scope stops and returns `needs-confirmation` without
executing; both cases must return to `/axon:rule` for a newly previewed standing authorization.

One narrow exception keeps a stale authorization from stopping work it does not concern. A
project effect may declare `# axon-applies-paths: <glob>[, <glob>…]` in its first 20 lines. The
globs are parsed when the rule is authorized, shown in the confirmation preview, and persisted as
`standingAuthorization.appliesPaths`. When the authorization is later stale and no file in
`authoredChangedFiles` matches those **authorized** globs, the result is `ok` with
`code: skip-stale-auth-out-of-scope`; the script is still not run. The header in the stale file
content is never consulted for this, so a modified effect cannot choose its own scope, and adding
or changing the header needs one re-authorization to take effect. Everything else stays
`needs-confirmation`: no authorization, no authorized `appliesPaths`, a hand-edited record that
no longer hashes to its token, an empty `authoredChangedFiles`, or any in-scope file. Globs use
the `changedPaths` grammar above, are case-sensitive and repo-root anchored, and also cover
everything below them as a directory (`_src` equals `_src/**`); `{}`, `[]`, a leading `!`,
whitespace, quotes, `;` and `#` (so no trailing comment) are rejected.
Built-in local decision rules remain routine; a built-in
event effect follows the ordinary risk matrix for its declared impact but does not need the
unsandboxed-script standing-authorization gate.
`policy rule add|replace` can also return `needs-decision` (exit 4, nothing saved) when the new
rule conflicts with an existing rule in the same layer; return to `/axon:rule`'s three choices
(Merge, Adjust, Accept with `--accept-conflict <id> --reason`).

**Event registry** (stable `when` values):

| Event | Fired by | When |
| --- | --- | --- |
| `command:menu` | every command | a scoped menu is about to show (decision rules) |
| `spec.before:approve` / `spec.after:approve` | `/axon:discuss` | around recording `spec=approved` (a block stops the spec gate) |
| `plan.before:approve` / `plan.after:approve` | `/axon:plan`, `/axon:orchestrate` | `before` right after `plan.md` is saved, before plan-review (a block means fix the plan first); the engine re-fires it at `approval --gate plan`; `after` once `plan=approved` |
| `execute.before:dispatch` / `execute.after:complete` | `/axon:execute` | around handing tasks to executing-tasks (a block stops dispatch) |
| `review.before:start` / `review.after:verdict` | `/axon:review` | around the whole-task review (a block stops the review) |
| `verify.before:run` / `verify.after:evidence` | `/axon:verify` | around running the suite for a resolved task |
| `ship` | `/axon:ship` | any ship action |
| `ship.step.before:create-mr` | `/axon:ship` | right before *any* MR/PR is created, regardless of ship level/option (pre-merge; a block stops shipping) |
| `ship.l3` | `/axon:ship` | only after an L3 MR/PR merges into the default branch |
| `*` | — | matches every event |

The `*.before:*` step events are wired as inert firing points: when no rule matches they return
`ok` and the step proceeds unchanged. A rule attaches behavior to a point without any command edit.
The `spec`/`plan` firing points pass `--changed` (the artifact path plus the task `fileScope`) so a
file-aware effect can judge the change.

The registry is **data-driven**: valid `when` values are these built-ins **∪** project-declared
names in `.planning/project/policy.json` → `events[]` (managed via `policy event add/list/remove`).
Validation is fail-closed — an undeclared event name is rejected.

**Built-in effect registry:**

| Effect | `params` | Result |
| --- | --- | --- |
| `lock-decision` | (decision rule `scope`/`op`/`value`) | decision-time only; no-op at event-time |
| `require-files-together` | `files[]`, `mode` (`block`\|`warn`) | block/warn if part of the group changed without the rest |
| `docs-in-sync` | `pairs[]` (`code[]` globs → `docs[]` paths), `mode`, `debtMaxDays` (default 14) | block/warn when changed code matches a pair but its docs did not change; an open `docs-debt` entry covering every missing doc downgrades it to warn until the entry is older than `debtMaxDays` |
| `stamp-date` | `file`, `pattern` (uses `<DATE>`) | warn if the line is not stamped with today's **local** date |

Project-local effects (e.g. the example `bump-version`) are documented per project, not here.
One shipped example: **`check-multi-ai-support`** (`examples/effects/`) — wired to
`spec.before:approve` / `plan.before:approve`, it `block`s when a change touches the multi-AI
surface (`agents/`, `skills/`, `commands/`, `platforms/`) but the spec/plan artifact lacks a
`## Multi-AI support check` section naming every host (Claude, Codex, Cursor, Antigravity, Gemini, Copilot).


Cloud mode per host: `cloud get --all-hosts` is a read-only matrix of the effective mode for every host, same resolver as `--host`.
