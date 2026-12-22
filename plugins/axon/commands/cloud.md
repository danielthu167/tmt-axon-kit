---
description: "View or set the cloud settings (mode, backend, apikey, model, effort, wait budget), per project or per machine, optionally per AI host"
argument-hint: "[get|set|unset|choose] [local|cloud|api|off|prefer|only] [--host <id>] [--all-hosts] [--global|--workspace] [--live] [--json]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.

**Host project-guide discovery:** Before running, follow `using-axon` § Host project-guide discovery (exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Invoke `axon:lean-core` — the only skill this command loads; full lifecycle commands still use the
interaction-contract skill. This command is the front door for the `execute.cloud*` scopes. It only
configures: it never runs work, starts no cloud session, reads no task state and takes **no lease**.
`execute`, `orchestrate`, `explore`, `discuss`, `plan`, `work`, `do`, `quick`, `debug`, `clarify` and
`project map` read these settings when they run and check their own preconditions then; `review`, `verify` and
`ship` stay local on purpose.

## Settings

| Setting | Values | Default |
| --- | --- | --- |
| runner | `local` (= mode `off`), `cloud` (= `prefer` + backend `session`), `api` (= `prefer` + backend `api`, requires `--host`); one choice that writes mode and backend; `get` reports it as `runner` | `local` |
| mode | `off`, `prefer`, `only` | `off` |
| backend | `session`, `api` (requires `--host`) | `session` |
| apikey | `env:NAME` (requires `--host`) | `env:ANTHROPIC_API_KEY` |
| model | a cloud model name passed as `--model <name>` when the session opens; names with brackets such as `opus[1m]` are rejected although `claude --model` accepts them | the cloud default |
| effort | `low`, `medium`, `high`, `xhigh`, `max`, passed the same way as `--effort <level>` (not verified on a cloud run) | the cloud default |
| wait | whole minutes 1-720: how long `wait` may last for one run (`waitBudgetMinutes` in `get --json`) | 60 |

Backend and key source meanings:
- `backend`: `session` runs via desktop Terminal and claude.ai auth; `api` runs Claude CLI (`claude --safe-mode --restricted --print`) in an isolated disposable checkout using the configured API key.
- `apikey`: `env:NAME`; only the variable name is stored, never the key.
- Readiness: `cloud get --host <id>` reports key presence; `--live` makes one models request, never implicitly.
- Approvals, transitions, leases, pushes and `ship` stay with the local coordinator; the API runner never writes planning state or persistent branches.

Mode meanings, as consumers apply them: `off` — cloud is unavailable, and a typed `--cloud` stops with the
enabling command; `prefer` — use the cloud when its preconditions pass, else run local and say why; `only`
— cloud or error, never a silent local fallback. TASK-352's `enabled` still reads as `only` and `disabled`
as `off`. `only` also makes the Claude host refuse local Edit, Write, MultiEdit and NotebookEdit on workspace code files (not planning state); the guard is fail-open.

## Layers and hosts

Four layers, highest first: the **project** (`.planning/project/policy.json`, rule ids `axon-cloud-*`),
the **sidecar** (`<git-common-dir>/axon-cloud.json`, `off` only, read whenever the project holds no cloud
decision; see Gate and sidecar), the **machine** (`~/.axon/rules.json`, base honours `AXON_KIT_HOME`), and the built-in `off`. A project
decision, including `off`, stops the lookup, so one repo can opt out of a machine-wide `prefer`.

Mode can also be set per AI host with `--host <id>` (`claude`, `codex`, `cursor`, `antigravity`,
`gemini`, `copilot`). Within one layer the host scope wins over the default. Order, first lock wins:
project `execute.cloud.<host>`, project `execute.cloud`, machine `execute.cloud.<host>`, machine
`execute.cloud`, built-in `off`. Only a `lock` rule enables cloud: a `forbid` or `default` rule in the project also ends the lookup as `off`
at its own scope, even under a lock on a less specific scope (a host scope beats the default scope), and a
machine-wide lock does not override it. On the same scope a lock beats it. Model and effort are host-neutral.

`get --host <id>` takes the host id of the **caller**: the agent knows which host it runs in and passes
it; never guess it from the environment. Without `--host`, only the default scope is read and written.
A host without a cloud launcher yet (today every host except `claude`) still accepts a setting, but
`set` prints a note that the host cannot run cloud, and `only` there stops with a clear reason.

The machine layer binds only for scopes in the machine opt-in set `globalRuleScopes`, whose default now
includes the cloud scopes. A machine whose `~/.axon/config.json` sets `globalRuleScopes` explicitly keeps
its own list; `set --global` then prints a note that the value is ignored until the scope is added. To
opt in, add these to your existing list (keep what it already names), for example `"execute.cloud", "execute.cloud.claude"`
inside `"globalRuleScopes": [...]`; a malformed list opts the cloud scopes out. `execute.mode` is deliberately not
machine-wide.

`set` and `unset` write the fixed rule ids below and replace every lock rule on the scope, whatever its id,
and the note names what was replaced, so an older lock cannot keep winning. `get` warns when several locks share a scope
or the machine rule store is unreadable.

**Repo vs machine.** When both layers set a host's runner field differently and the runner (`local`, `cloud`,
`api:env:NAME`) changes, `get` shows `conflict` and the gate stops until `cloud choose --host <id> --use
repo|machine` (step 2). `repo` keeps what runs until the machine changes; `machine` pins the machine values,
naming repo rules overridden. A sidecar or invalid machine value never conflicts.

`get --all-hosts [--json]` reads one row per host (`host`, `mode`, `modeSource`, `modeScope`, `launcher`, `route`, `conflict`, `warning`)
with the same resolver, never writes and never probes the machine; `route` is only the expectation (`depends-on-machine`,
`local`, `stop` or `off`). It refuses `--host`.

**Claude strict, others auto** ("auto" is `prefer`; no new value). Two writes, one confirmation covering both:
`cloud set --field mode --value prefer`, then `cloud set --field mode --value only --host claude`. With `--global` a
machine-wide `prefer` applies the upload consent to every repo.

## Behavior

1. Read the current state:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . cloud get --host <literal-host-id> --json
```

   Show the effective `runner` first (local, cloud session, or api with its `env:NAME`), then mode with its
   source and scope, model, effort and any `warning`, using the `axon:lean-core` **Display convention**. Do
   not paste raw JSON unless the user asked for it. `--gate` adds `effectiveRunner`: what a run uses now.
2. Ask, one question per turn and only for what the arguments left open. If `conflict` is set and not
   `acknowledged`, ask that first: `Repo — <project>` or `Machine — <machine>`, then `cloud choose`. Then **where work runs**, one
   choice with three options: `Local — chạy trên máy này` (runner `local`), `Cloud — phiên Claude Code trên
   claude.ai` (runner `cloud`), `API key — trả tiền theo token` (runner `api`, name the key source). Mark the
   current one. Then, only if the user wants more: **what** else to change (strict `only`, apikey, model,
   effort, wait), the **value**, and **apply to** (this repo, or every workspace on this machine). Recommend this
   repo. This command is the front door for these scopes, so a current `lock` is state to display and never a
   reason to hide its own question.
3. Write:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . cloud set --field <literal-field> --value <literal-value>
```

   The runner choice is `--field runner --value local|cloud|api --host <literal-host-id>`; it writes backend then
   mode (without `--host` only the default mode, and `api` is refused) and its `note` names hosts still on `api`.
   In an uninitialized git repository only `off` without `--host` is accepted and it writes the sidecar.
   Add `--host <id>` to override mode for one host (mode, backend, apikey) and `--global` for the machine layer.
   Clear a layer with `cloud unset --field <field>` (same flags); it falls back to the layer below.
4. **Consent.** Setting mode to `prefer` or `only` (runner `cloud` or `api`) is the consent to upload repository history to
   Anthropic infrastructure and to spend account usage, and a machine-wide `prefer` applies it to every repo
   without a per-run prompt. Preview exactly that and require one explicit confirmation before writing. An
   invocation never authorizes it by itself, and a platform approval prompt is not this confirmation.
   `off`, `unset`, model and effort need no confirmation (routine and reversible); nor do backend and apikey.
5. Report the layer written (project, sidecar or machine), and relay the `note` field when present (host without a launcher, or a machine
   value outside `globalRuleScopes`). The change applies to the next command that reads it.
6. End with the next-action menu.

## Arguments

- `get` / `set` / `unset` / `choose` — verb; omitted means `get`. `choose` needs `--host`.
- `local` / `cloud` / `api` — positional runner (`set --field runner`); skips the where-to-run question. `off` / `prefer` / `only` — positional mode; skips the value question.
- `--host <id>` — per-host mode, backend, or apikey override. `--all-hosts` — read-only matrix of every host (`get` only). `--global` / `--workspace` — layer; skips the apply-to question.
- `--live` — one live key check (`get` only).
- Fully specified arguments for a routine change write directly; `prefer`/`only` still stop for the one
  explicit confirmation above.
- `--json` → print the `cloud get` payload only. No menu, no prose, no writes.

## Gate and sidecar

`get --host <id> --gate [--json]` is the single call other commands make before touching source. It adds
`projectLayer` (`rules`, `uninitialized`, `unresolved` or none) and `route: {action, reason}` (`cloud`, `local`
or `stop`, also on an unsettled `conflict`), the derived `runner` and `effectiveRunner`, plus a printable `line` that names the backend (`dispatching to the cloud
session` or `dispatching via API key (env:NAME)`), and `fallback`: `local` under `prefer` (a failed or
unfinished cloud round may be worked locally), `stop` under `only`, none under `off`. With mode `off` it runs no machine probe. Any failure inside it exits 0 with
action `stop` and an `error` key, never `cloud`. `unresolved` (a git checkout whose control root cannot be found)
stops unless the sidecar says `off`.

In an uninitialized git repository `set --field mode --value off` (no `--host`) writes only
`<git-common-dir>/axon-cloud.json`. The sidecar can only mean `off`: an unreadable, invalid, symlinked,
oversized or any other value reads as `off` with a warning. A project rule wins over it; `project init` does not
clear it. Remove it by deleting that file. `set prefer|only` there still needs `.planning`.

## Init requirement

The project layer needs an initialized `.planning`. If it is missing, show the exact path and ask whether to
run project init; never create it silently. The exception is mode `off` without `--host` in an uninitialized
git repository, which writes the sidecar described in Gate and sidecar. The **global** layer works in any directory.

## Relationship to other commands

`rule` writes the same scopes under custom ids or other ops; `cloud` writes the fixed ids `axon-cloud-mode`,
`axon-cloud-mode-<host>`, `axon-cloud-model`, `axon-cloud-effort` and `axon-cloud-wait`, so re-running replaces instead of
stacking. `execute` reads the result with `cloud get --host <id> --json` and decides with
`cloud_launch.py route`.

## Examples

Shown without the host prefix (Claude Code: `/axon:` + the line below).

```text
cloud
```

```text
cloud set --field runner --value cloud --host claude
```

```text
cloud set prefer --host claude
```

```text
cloud unset --field mode --global
```

`cloud session record|get|scan|close` keeps the cloud sessions of a task in the ignored `runtime/cloud-sessions.json`
(session id, url, kind, nonce, round, state). `state` is `launched` (default for a new entry), `running`, `done`, `closed` or `unknown`.
Recording the same session id again updates it, but `closed` is final and `record` cannot set it.
`cloud session scan [TASK] [--json]` is offline and read-only: it lists non-closed sessions oldest first and flags `orphan`
when the task is done, cancelled or discarded. `cloud session close TASK [--session ID] [--reason TEXT]` sets `closed`, `closedAt`
and `closeReason`; closing a closed session is a no-op. Close is a registry fact only: it does not archive on claude.ai, it prints
the urls so the user archives them there. When a task completes, is cancelled or discarded, its open sessions close with reason
`task-done`, `task-cancelled` or `task-discarded`; a registry fault only warns, then run `scan` and `close`. `get` also shows `closedAt` and `closeReason`.
