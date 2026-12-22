---
description: "Manage project and machine-wide decision rules — lock, forbid, or default a command decision"
argument-hint: "[list|add|edit|remove|show] [--global] [--json]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


Invoke `axon:lean-core` — the only skill this command loads. Menu and confirm behavior follows it;
full lifecycle commands still use the interaction-contract skill. This command manages **decision
rules** at two layers:

- **Project** — `.planning/project/policy.json` (`rules[]`)
- **Machine** — `~/.axon/rules.json` (honour `AXON_KIT_HOME`), via `--global`

A rule pins, restricts, or defaults a decision point (`scope`) that other commands honor — e.g.
locking `ship.level` to `L3` so the `ship` command cannot offer another level. No decision rules by
default (init seeds one checkout rule, below). **Global rules are decision-only**
(no `effect`/`when`); machine-wide event effects stay out of scope.

Run the canonical state preflight first. If the workspace is uninitialized and the action needs
the project layer, ask whether to run project init (never create `.planning` silently).
`--global` mutates only the machine store and does **not** require an initialized workspace. This
command does **not** read or mutate task state and takes no lease.

## Rule model

There are two rule shapes; the presence of an `effect` key is the discriminator. Only the
decision shape may be stored with `--global`.

**Decision rule** (constrains a menu choice) — `id`, `scope` (dotted path, e.g. `ship.level`),
`op`, `value`, optional `reason`, `createdBy`. `op`:

- `lock` — pin to `value`; the choice menu is skipped and the locked value applied.
- `forbid` — `value` is a comma-separated list of disallowed options; the menu shows the rest.
- `default` — only changes the preselected default; the choice stays fully selectable.

These are consulted at decision time via `policy enforce --scope <scope>`. Lockable scopes today:
`ship.level`, `execute.mode`, `execute.approval`, `plan.testStrategy`,
`lang.default`, `lang.chat`, `lang.docs`, `lang.comment`, `lang.content`, `lang.git`. Discover resolved
language values via **Show language** / `policy lang status`. Locking one stops a
recurring decision being asked (or apply a `preset` profile below to set several at once).
Write every rule's `reason` in the language `policy enforce --scope lang.docs` resolves to.
The full scope, event, and built-in effect registries, layer merge order, and language fallbacks
are in `skills/lean-core/references/policy-scopes.md`; read it before adding a rule whose scope,
event, or effect is not spelled out here. Locking `execution.autoReadiness` to `on` is **high
impact** (it lets an unattended run approve readiness): preview that and confirm once before saving.

**Generic rule** (acts at a workflow event) — `id`, `when` (event, e.g. `ship.l3`), `effect`,
optional `params`, `match`, and a **mandatory** `reason` so the rule reads as plain text. Consulted
at event time via `policy check --when <event>`. An `effect` resolves to a built-in (shipped in the
engine) or a project-local script `.planning/effects/<name>.py` (**trusted code, not sandboxed**).
The engine enforces `match` against the event context before execution; `match.changedPaths` (path
globs) runs the effect only when an authored changed file matches one. **Not allowed with
`--global`.**

A rule on an event/scope not yet wired is simply inert until a command consults it. Legacy decision
rules without `when`/`effect` keep working unchanged (they map to `lock-decision`/`command:menu`).

## Behavior

Init seeds `ship-default-checkout-v1` once (`ship.after:complete`, effect
`axon-sync-default-checkout`, `auto`); backfill with `policy seed-defaults`. Removing it opts
out for good. It runs only via the verified `ship complete` seam.

Read-only listing runs immediately. For local policy mutations, explicit invocation or returned field choice authorizes
the exact add, edit, remove, or preset action. Show an informational
preview and proceed without a generic confirm once all fields are resolved. Ask only for a
genuinely open outcome-changing field. On `--json`, run the matching CLI non-interactively without
prompts for read-only or routine built-in-rule operations. A project-local effect add/edit without
an already returned exact standing authorization must return `needs-confirmation` and make no
mutation; `--json` never silently bypasses that high-impact boundary.

Safety boundary: **built-in local decision rules remain routine**. A built-in event effect follows
the normal risk matrix for its declared impact; it does not inherit the unsandboxed-script gate
merely because it is an effect. A **project-local unsandboxed event effect** at
`.planning/effects/<name>.py` is trusted executable code, so add/edit is high impact. Before saving,
preview the exact effect path, event, and parameters (plus match/reason), then obtain one
**creation-time standing authorization**. The returned confirmation authorizes both the rule write
and future execution for only that declared path/event/params/match. At a matching event, later
execution does not ask again. Any different effect path/event/params or other undeclared or
expanded scope stops; edit the rule and obtain a new standing authorization. Never infer standing
authorization merely because a script already exists.

Offer these semantic choices with the recommended option first; `axon:lean-core` chooses native or
fallback transport. Resolve the stable AXON root and every placeholder to literals in memory. Each
command line below is a separate bare tool call; never execute a block as a shell script.

1. **List rules** — read-only. Default lists the **union** of project + global decision rules with a
   `layer=` / JSON `"layer"` column (`project` | `global`). `list --global` shows only the machine
   store. Which layer an **effective decision** came from for a scope is still
   `policy enforce --scope …` / `policy lang status`.
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule list <literal-json-flag-if-requested>
   ```
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule list --global <literal-json-flag-if-requested>
   ```
1b. **Show language** — resolved values for all six `lang.*` scopes. Runs:
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy lang status
   ```
   Human output must include the `tier=` label so developers can see e.g.
   `lang.comment: en (tier=lang.default, source=local)`.
1c. **Conflict review** — runs before every Add (2) or Edit (3) save. **Read
   `skills/lean-core/references/policy-scopes.md` § Conflict review detail first**, then read the
   same-layer rules, the effect rules, each project-local effect's `# axon-touches:` header, and
   this host's memory notes if it has any; list every suspected undeclared chain.
   For each engine `status:needs-decision` finding (exit 4 — **nothing was saved**) or suspected
   chain, present exactly three choices: **Merge** into one rule (propose its `--touches`),
   **Adjust** one side, or **Accept** with a reason (`--accept-conflict <id> --reason "<text>"`).
2. **Add a rule** — gather the fields for the chosen shape; preview, then run one of:

   Decision rule (project):

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule add --id <literal-id> --scope <literal-scope> --op <literal-operation> --value <literal-value> <literal-reason-flag-if-any> <literal-accept-conflict-flags-if-any> --by user
   ```

   Decision rule (machine-wide):

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule add --global --id <literal-id> --scope <literal-scope> --op <literal-operation> --value <literal-value> <literal-reason-flag-if-any> <literal-accept-conflict-flags-if-any> --by user
   ```

   Generic rule (event-time effect) — project layer only:

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule add --id <literal-id> --when <literal-event> --effect <literal-name> --reason "<literal-reason>" <literal-params-match-and-effect-authorization-flags-if-any> <literal-touches-flag-if-any> <literal-accept-conflict-flags-if-any> --by user
   ```
   The add gate resolves `--effect` and rejects an unknown one. For a project-local effect, the
   script must already exist at `.planning/effects/<name>.py`. First call `policy rule add`
   **without** `--effect-authorization`; the engine returns `status:needs-confirmation`, the exact
   canonical path/event/params/match (plus script digest), and an authorization token while saving
   nothing. When the script declares `# axon-applies-paths:`, the preview also carries
   `appliesPaths` — show those globs too: they decide when a later stale authorization is
   skipped instead of stopping. Show that engine-owned preview and wait. On the exact returned confirmation, rerun the
   same arguments with that token. The engine persists `standingAuthorization` and later refuses
   execution if path, event, params, match, or script digest drifts. This is the one high-impact
   question; do not follow it with a generic "save rule?" confirm.
   After any authorized rule/policy mutation, consume the engine's policy-effect health output.
   Missing referenced effects block before save; drift from a same-named distributed example warns
   but does not block. Do not inspect `.planning/effects` directly and never copy or overwrite
   trusted project-local effect files from command prose.

   **Version-bump effects (`bump-version`, `bump-all`) always ask at creation time.** These
   effects read `params.segment` to decide whether a ship pauses for a major/minor/patch
   confirmation (`"ask"`) or bumps unattended (`"auto"`; a fixed `"major"|"minor"|"patch"` forces
   that segment every time). When the chosen effect is one of these and the user has not already
   stated a segment in the request, ask **once**, before writing the rule:
   `1. ask` dừng lại hỏi major/minor/patch mỗi lần ship (an toàn hơn, tốn thêm 1 xác nhận);
   `2. auto` tự chọn theo heuristic, không hỏi lại (nhanh hơn, đỡ tốn thời gian). Persist the
   answer into `--params`. Do not default silently to either value.
   For a project-local `bump-version`/`bump-all` rule, combine each segment option with the exact
   path/event/params standing-authorization preview. The returned segment choice supplies the one
   creation-time authorization; do not ask a separate effect confirmation afterward.
3. **Edit a rule** — show the current rule (`policy rule show <id>` or `show --global <id>`), gather
   changes, preview the before/after, then call `policy rule replace <id> …` (project layer). The
   engine fully validates the replacement, effect path, digest, and exact authorization token before
   a **single atomic policy write**; never remove the old rule first. When a project-local effect's
   path, event, params, match, or digest changes, the old standing authorization does not carry over:
   obtain one new exact creation-time confirmation and pass its `--effect-authorization` token to the
   replace command. An edit that does not change those executable declarations reuses the existing
   standing authorization and does not ask again.

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule replace <literal-id> <literal-replacement-fields-and-effect-authorization-if-required> <literal-touches-flag-if-any> <literal-accept-conflict-flags-if-any>
   ```

4. **Remove a rule** — preview the rule, then:
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule remove <literal-id>
   ```
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule remove --global <literal-id>
   ```
5. **Check rules** — read-only validation of the whole **project** store (structure, effect
   resolvability, referenced files):
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule check
   ```
6. **Apply an approval profile** — a one-shot bundle of decision locks + a project
   `defaultApprovalMode` (`careful` = the shipped default, `fast` = autonomous plus three locks;
   exact contents in `skills/lean-core/references/policy-scopes.md` § Approval profiles). Preview
   exactly what it will set, then:
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . policy rule preset <literal-careful-or-fast> --by user
   ```
   `cancel`/`archive`/`--force` always confirm regardless of profile.

Never hand-edit `policy.json` or `~/.axon/rules.json`; always go through the `policy rule` CLI so
validation runs.

For each authorized mutation, record a journal entry with the `journal` CLI
(`journal add --command rule --phase proposed --scope "<change>"`; on decline use `--phase
cancelled` and stop). Adding `--by user` records provenance on the rule itself.

End with the next-action menu. When a `ship.level` rule was just added or changed, mention that the
`ship` command will now honor it.
