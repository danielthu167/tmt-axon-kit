---
description: "Create, inspect, coordinate, audit, pause, block, resume, cancel, or archive tasks"
argument-hint: "<subcommand> [arguments]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


Invoke `axon:task-state` and follow `axon:interaction-contract`. Parse **$ARGUMENTS**.
Supported subcommands:

Before every subcommand, run canonical preflight. If state is uninitialized, show the exact
`.planning` path and ask whether to initialize; on approval invoke setup, rerun preflight, then
continue. Commands with an explicit ID never substitute another task. Commands without an ID resolve
through context focus, then global focus (`activeTaskId`), then the compatible task chooser. Always show a live
lease/run before a mutating operation.

Resolver order with context support: explicit task ID → `--context` focus → global
`activeTaskId` → compatible task chooser. Creating/selecting with `--context` changes only that
context focus; without `--context`, legacy global `activeTaskId` behavior remains. This focus is
routing only; it does not pause, lease, or execute other active tasks.

Apply the contract's risk classes and **Display convention**: `list`, `show`, `status`, `log`,
`history` are **read-only** (run, then show the next-action menu) — the one exception is the
`show` scope-approval step below, a mutation that runs only on the user's explicit approval;
`select`, `note`, and `end` are **light**
(do them, report, menu). With clear intent and target, create, update, pause, block, and non-force resume
are routine/reversible: invocation or returned task selection authorizes the exact action,
so preview for transparency when useful and run immediately without a generic confirm.
`cancel`, `archive`, and any `--force` are destructive and require a mandatory confirm after an
impact preview. In `--json` mode (`list`, `status`, `log`, `history`), output only the JSON — no menu,
no prose.

- `new "<work-description>" [--type ... --preset ... --priority ... --owner ... --assignee ...
  --depends-on ... --file-scope ... --attach <paths> --scope "<boundary text>" --external-ref <IOT-123>
  --context <id>]` → CLI `create`. `--scope` seeds `task.md`'s Scope section with the given text
  instead of the `To be confirmed.` placeholder.
  If another task is selected/running, explain that the new task becomes the invoking context's
  focus (or sets global focus through `activeTaskId` without `--context`) without pausing,
  leasing, or executing the existing task.
  `--external-ref` links a Jira/custom id (e.g. `IOT-123`). It is unique case-insensitively across
  active **and** archived tasks; `update --external-ref ""` clears it. Every subcommand below that takes `TASK-NNN` also accepts the
  external id (alias); displays show both as `TASK-000123 · IOT-123 · Title`. A mutation that resolves
  to an **archived** task is refused with its canonical id; read-only `show`/`status` still resolve it.
  New ids use the shortest decimal form (`TASK-1`, `TASK-2`, ..., `TASK-10`). Existing padded ids
  (`TASK-001`, `TASK-000001`) stay valid and are never renamed. Allocation compares the numeric
  suffix, so a repository containing `TASK-000009` continues with `TASK-10`.
  **Authenticated account and owner:** resolve the git provider/account config-first, then fall
  back to a live probe. `resolve_authenticated_git_account` first reads the non-secret `git` block
  in `.planning/config.json` (`config git show`): a cached `account` short-circuits with no probe;
  a cached `provider`/`host` skips remote detection but still calls the CLI. Only when no config is
  present does it fall back to detecting `origin` and probing the CLI: for `gitlab.com`, read
  `username` via `glab api user --hostname gitlab.com`; for `github.com`, read `login` via
  `gh api user --hostname github.com`. If the provider/CLI/account cannot be resolved, fail
  atomically and show `glab auth login` or `gh auth login` remediation. The branch is rendered from
  `git.branchTemplate` (default `{account}/{tool}/{id}-{slug}`, e.g.
  `tmtelectronic/axon/TASK-81-use-authenticated-git-account`) — the `{account}` segment is dropped
  when `git.namespace` equals the resolved account. If `--owner` is omitted, `owner` defaults to that
  authenticated account. An explicit `--owner` changes responsible-human metadata only and never
  the branch account. Existing tasks keep their stored owner and branch. The event `actor` remains
  the profile identity of whoever performs each later mutation.

  **`--slug` — the branch slug, when the title cannot carry it.** `{slug}` normally comes from the
  title. A title longer than 32 slug characters has to be cut, and the cut lands mid-thought, so the
  branch stops naming the work. `create` therefore **fails** on such a title instead of truncating
  silently, and the error names both the slug it would have produced and this flag. Pass
  `--slug "<2-4 English words>"`: kebab-case, max 32 characters, naming the **outcome** rather than
  the activity. An explicit slug is normalized the same way (lowercased, accents stripped) but is
  **never truncated** — one that is too long, or that normalizes to nothing, is refused so a human
  can pick a shorter one. Short titles are unaffected and still need no flag.

  **`config git show|set` — non-secret git provider config.**
  `<literal-axon-root>/scripts/axon-state.cmd --repo . config git show
  [--json]` prints the current `git` block; `config git set [--provider ...] [--host ...]
  [--cli ...] [--remote-name ...] [--default-branch-source ...] [--account ...] [--namespace ...]
  [--branch-template ...]`
  merges only the fields passed. Allowed keys: `host`, `provider`, `cli`, `remoteName`,
  `defaultBranchSource`, `account`, `namespace`, `branchTemplate` — anything else, or any key that
  looks like a secret (`token`, `pat`, `password`, `secret`, `credential`), is refused with a
  non-zero exit.
  **Never store tokens/PATs/credentials here** — this file is read by every command, not just the
  one that set it.
  `branchTemplate` (`--branch-template`) renders the task branch from five tokens — `{account}`
  `{tool}` `{type}` `{id}` `{slug}` — and must contain `{id}`. `{slug}` comes from the title, or
  from `create --slug` when the title is too long to slugify intact (see `new` above); the naming
  rule is delivered by the `create` error message, because command docs do not reach every host.
  A value with an unknown token, or one
  that renders an invalid branch name, is refused at `config git set` time. Only the call that
  itself sets `branchTemplate` validates it, so a bad value already sitting in
  `.planning/config.json` (synced in from elsewhere) never blocks unrelated `config git set` calls
  that leave the field alone.
  **Policy firing point — `task.new`.** The CLI `create` command itself fires
  `policy check --when task.new` with the `<work-description>` title as `--request-text` before
  writing the task record (e.g. the `cross-repo-task-split` rule warns when the title appears to
  span multiple TMT repos — there is no separate description/body field to inspect). This gate is
  warn-only per the effect contract: a `warn` or `block` result is printed as an advisory but never
  stops creation, even if the rule names a missing or broken effect. It is also skipped on an
  idempotent replay (same `--operation-id`, task already exists) so a retry never re-fires it.
  Nothing in this command needs to call it separately.

  Immediately after `new` creates the task, record its baseline checkpoint:
  `<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind task_created --artifacts .planning/tasks/TASK-NNN/task.md`
  If this task already has other uncommitted files by then (for example a `spec.md` drafted right
  after `new`), list them in the same `--artifacts` value, comma-separated — the engine refuses a
  checkpoint that leaves this task's own dirty files undeclared. Dirty `.planning` files outside
  this task's directory need nothing from you: the engine commits them as their own residue commit
  first. Only a deleted file of this task — or any outside residue when `planning.sync=remote` —
  must be committed first with `sync --manual`.

  **Conditional peer gate (multi-repo linking, after creation).** The `cross-repo-link`
  effect above is only an advisory signal (`warn`, "linked repos available") — it never
  enumerates peers precisely enough to act on, and the engine itself has no UI. So
  immediately after `new` returns a task id, the coordinator reads `.planning/links.json`
  **directly** via `link list` to get the authoritative peer set:
  - **Peers exist** → record a checkpoint with kind `peer_link` and pending-decision metadata before prompting:
    `<literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind peer_link --pending-decision '{"kind":"peer_link"}'`
    Then ask the user, once, whether this task also needs work in any linked
    peer(s): native structured-choice per `interaction-contract` (2–3 options for a small
    peer set; text fallback listing every peer when there are more, or when native isn't
    callable). Show each peer as `name (role)`, ordered by priority (`order`, or the
    backend/esp-before-frontend convention when `order` is unset).
    - **User picks one or more peers** → for each chosen peer:
      1. `create --repo <peer-path> --preset fast-track --title "<related work>"
         --origin <peer-control-root> --link-to "<this-repo-root>|<this-TASK-NNN>|downstream"`
         — creates the stub in the peer's own workspace, owned there, back-ref pointing
         to this task. **`--origin` is the peer's absolute control-root path** (the repo
         that owns the new stub) and **must canonicalize to the same control root as
         `--repo`**. The engine rejects a different path, a relative fragment, or the
         invoking session root before any write. Omit `--origin` unless it is exactly
         that path. Never pass `--origin explore` or any other relative fragment.
         Same contract on Claude, Codex, Cursor, Antigravity, Gemini, and Copilot.
         Note the direction convention:
         `downstream` means the peer task runs *after*
         this task (this task is upstream/root, peer is downstream/leaf).
         Step 1 is the only link that gates ordering. The engine then **mirrors** the
         reverse back-ref onto this task (`mirrored: true`, inverse direction, `contract`
         kept for display). A mirror never gates ordering, evidence or ship. If the mirror
         cannot be written, `create` still succeeds and prints
         `warning: reverse link not written on …` plus a `fix:` line: run that command
         only. The mirror write runs the peer's own planning mutation, so it commits there
         and pushes when that peer uses `planning.sync=remote`.
         Re-running step 1 creates a second stub.

      **Root-to-Leaf Execution Rule (Gốc trước - Ngọn sau):**
      In multi-repo architectures (e.g. firmware `esp` / database / backend `be` → frontend `fe`),
      tasks MUST originate from or depend on the root repository. A downstream task (leaf) carrying
      `links[].direction=downstream` pointing to an upstream peer (root) is gated by **design
      gates** on `transition --to plan|executing|ship` and on `execution-guard` / preflight
      cross-repo views — not a hardcoded “peer must be completed before execute”.

      **Default gate map** (when `gates:` is omitted on a `downstream` link):
      `spec→plan;plan→executing;ship→ship` (pair orientation is **peerPredicate→localStep**;
      stored as local step → peer predicate). Example: the leaf may enter `executing` once the
      peer has reached **plan** (approval or lifecycle), not only when the peer is `completed`.

      **Peer predicates** (exact satisfaction rules — approval ∪ step-reached ∪ completed):
      - `spec`: `approvals.spec` approved, **or** peer `step ∈ {plan,ready,executing,review,ship,done}`,
        **or** `status == completed`
      - `plan`: `approvals.plan` approved, **or** peer `step ∈ {ready,executing,review,ship,done}`,
        **or** `status == completed` — so peer `step=plan` alone does **not** unlock leaf `executing`
      - `ship`: peer `step ∈ {ship,done}` **or** `status == completed`
      - `completed`: `status == completed` only

      **Breaking default:** existing `downstream` links without `gates:` no longer wait for peer
      `completed` before `executing`; they wait for peer **plan**. Escape hatch for the old
      completion-only execute block: explicit
      `gates:completed→executing` (ASCII `->` also accepted).

      **`gates:` replaces the whole map (does not merge).** A present `gates:` value is the
      entire local-step → peer-predicate set for that edge. Omitting a pair means that local
      step is ungated. If you still want plan/ship defaults alongside an execute escape hatch,
      list them explicitly, e.g.
      `gates:spec→plan;completed→executing;ship→ship`.

      **Optional per-edge gates:** trailing `|gates:…` on `--link-to` (semicolon-separated pairs;
      never commas inside `gates:` — top-level `--link-to` is already comma-separated entries).
      `contract` and `gates:` may appear in either order after direction. Example 3–4 repo chain:
      `"<be>|<TASK>|downstream|gates:spec→plan;plan→executing"`,
      `"<fe>|<TASK>|downstream|gates:plan→executing;ship→ship"`.
      Corrupt/non-object stored `gates` fail closed (`link-malformed`).

      When designing a multi-repo feature, plan the shared contract/API first, advance the root
      through the predicates the leaf requires, and only then move the leaf past those steps.

      Restate the peer task's scope in the peer-selection choice. That returned selection is the
      external-write confirmation for the exact peer set — never invent a title silently or add a
      second generic confirm.
      `<this-repo-root>` and `<peer-repo-root>` must be canonical absolute control
      roots captured before switching repository context. Never construct either from
      the peer's current directory or a relative fragment. A later same-session peer
      execute/orchestrate call must pass `<this-repo-root>` as
      `execution-guard --coordinator-root`, which forces fresh peer work into a worktree.
    - **User declines** → proceed normally; no stub is created; this task's `links[]`
      stays empty. Never re-ask on the same creation.
  - **No `links.json` / no peers registered** → stay **completely silent**: no question,
    no extra menu, no behavior change at all. This is the gateway invariant (see
    `commands/project.md`'s `link` verb) — a repo that has never linked must behave
    identically to one that has never heard of multi-repo linking. Do not even mention
    that linking exists in this case.

  This gate is a **coordinator-side** flow, not an engine mutation: the engine never asks
  or creates a stub on its own (`effect_cross_repo_link` only ever reports `ok`/`warn`). It
  applies identically to `/axon:task new` and `/axon:do` (`commands/do.md`), since both
  create a task through the same `create` CLI verb.

  **Scope drift after the stub exists is not auto-propagated.** The peer stub's title/scope is
  written once, from this task's scope *as understood at link time*. If this task's own scope
  later changes (spec rewritten, requirements narrowed or widened), nothing rewrites the peer
  stub to match — that would mutate a task record this coordinator doesn't own. This peer gate
  runs right after `create`, before `scope` is ever approved, so `update --link-to` stamps no hash
  yet; the engine backfills a baseline hash onto the back-ref at the *first* `scope` approval that
  follows, and any further scope change after that reads as drift. `link show TASK-NNN` and the
  ship-time preview (`axon:finishing-a-development-branch` Step 0) surface it later as
  `scopeStale`/`peerOpen`, for manual follow-up — never as a block.

  **Explicit contract dependency (cross-repo ship gate, distinct from ordering).**
  A trailing `|contract` segment on `--link-to`
  (`"<repo>|<taskId>|<direction>|contract"` or with `|gates:…` in either order after direction)
  marks the back-ref as an explicit contract dependency: the peer becomes part of this
  task's `affectedRepos` set, which `enforce_ship_evidence` requires fresh (or terminal
  and successfully shipped) before this task may ship, even when file scopes never
  overlap (see `docs/vi/04-task-management.md` relationship table). Recording review/verify
  evidence itself is not yet gated by this set — only ship is. This is orthogonal to
  `direction` (ordering) and to `gates:` (design-step predicates). Add it whenever the peer's
  API/schema is a hard dependency of this task's correctness, not just something touched
  incidentally.  `--link-to` upserts by `(repo, taskId)` (an explicit link replaces a
  mirror); to drop a wrong or dead back-ref use
  `update TASK-NNN --unlink "<repo>|<taskId>"` (comma-separated for several). It removes every
  entry matching both `repo` and `taskId`, fails with no change when any target matches
  nothing (listing the stored links to copy from), and still works when the peer directory is
  gone. It also removes the peer's engine-written mirror. Only when that fails, or the
  peer's entry is hand-authored, does the engine print `peer still links back:` on stderr
  with the exact `update … --unlink` command to run in the peer. Each removal is
  recorded as `unlinked=[...]` on the task's `task_updated` event.

  **Multi-AI support check.** This peer gate — reading `links.json`, asking the question,
  and creating the reciprocal stub — runs identically across Claude Code, Codex, Cursor,
  Antigravity, Gemini CLI, and Copilot: same `axon-state.cmd` CLI (`link list`,
  `create --link-to`, `update --link-to`), same `interaction-contract` transport rules
  for the ask. No host-specific branching.

  **Filing a bug against AXON itself.** When the user reports a bug in AXON (not in this
  application), the task belongs in AXON's own control root, not here. Read the recorded source
  checkout with `<literal-axon-root>/scripts/axon-state.cmd --repo . source --json`, then create the
  task against that root with the existing global `--repo` flag:
  `<literal-axon-root>/scripts/axon-state.cmd --repo <pluginSourceRoot> create --title "<bug>" --type bugfix --context <session>`.
  Do **not** set `--origin`, whose meaning (this application's control root) is unchanged, and do
  not confuse the plugin source with the host's runtime mirror (`~/.axon/<host>/axon`) — the mirror
  is not where kit bugs get fixed. `create` writes a focus pointer, so it must carry
  `--context <session>`; without it the creation seizes the shared global pointer and moves another
  session's focus. `create` also resolves the task owner from the target repo's `origin` remote, so
  a control root without one is refused — that is a real precondition, not a bug in the route.
  When `pluginSource` is `null` or its `present` is false, say so and ask the user for the checkout
  path instead of guessing one; re-running the AXON installer from that checkout records it
  permanently.
- `list [--open|--ready|--all|--archived|--status ...|--owner ...|--json]` → CLI `list`.
  With `--interactive`, use the same chooser as `/axon:tasks`.
- `show TASK-NNN` → CLI `show`, then read that task's summary/progress. When its `waitingOn` is
  `scope-approval` (a task at `ready`/`executing` whose `scope` gate was never approved — e.g. a
  fast-track task created outside `/axon:do`), restate the scope from `task.md` and ask once
  (approve / revise / cancel). Record the gate only on the user's explicit approval:
  `<literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate scope --decision approved --by user --note "<scope>"`;
  `nextCommand` then becomes `/axon:execute TASK-NNN`, which you offer next. Never record it on
  the user's behalf.
- `status [TASK-NNN|--all] [--context <id>]` → CLI `status`, read-only. With `--all`, list open tasks and blockers. With an
  ID, show that task and read only its summary/progress. Without an ID, use this session's focus
  task (`--context`), falling back to the global pointer when the session has none; if neither
  exists, open `/axon:tasks`. Print the exact next workflow command.
- `select TASK-NNN [--context <id>]` → CLI `select`.
- `next [--select] [--context <id>]` → CLI `next`; without `--select`, only suggest. With
  `--select`, pass the session context too, or the selection lands on the shared global pointer.
- `continue [TASK-NNN] [--resume] [--context <id>]` → CLI `continue`; print summary and next command without
  executing it. A paused/blocked/failed task requires explicit `--resume`. `continue` itself is read-only: it prints the canonical summary and next command. If the user then chooses that command from the next-action menu, the returned next-action selection invokes it through the shared select-to-dispatch contract; never require command re-entry.
- `update TASK-NNN [metadata flags]` → CLI `update`. `--attach <paths> --detach <paths>` declare
  exact dirty paths as this task's own (`attachedPaths`; attach also adds them to `fileScope`, and
  is refused when another open task has attached the path, or has started and holds it in its
  `fileScope`), so `execution-guard` keeps the task inline.
  Only exact file paths — no globs, no `.`/`..`, no directories. `--detach` does not remove the
  path from `fileScope`: if the file is still dirty, the guard then stops on it, so also drop it
  with `--file-scope`.
- `pause TASK-NNN` → CLI `pause`.
- `end [TASK-NNN ...] [--note "<text>"] [--artifact <path>]... [--dry-run]` → wrap up this
  session in one call. Front door for a whole session: `/axon:stop` (adds stopping running work
  status first, one task for untracked work, saving the session's files; `end` is its last step). First stop this session's own subagents with the host tool when one
  exists; list anything you could not stop in `--note`. Collect side artifacts written outside
  `.planning` this session (subagent briefs, reports, ledgers) into repeatable `--artifact`.
  Then run one bare call and show its recap (≤3 lines per task: id · title · step, git state,
  resume command). An active task is paused; a paused/blocked/failed task keeps its status but
  still has this session's own lease and claim released. Light action, no confirm (resume reverses it). Use `--dry-run` first only
  when the user asks.
  ```text
  <literal-axon-root>/scripts/axon-state.cmd --repo . end --context <session>
  ```
  The engine finds every task whose lease or claim this context holds, plus its focus task and
  linked peer tasks this context also holds; without `--context`, any task with a live lease is
  skipped instead. For each held task it records a git snapshot, stops a live AXON run (recorded
  as `interrupted: <step> (attempt N) must be rerun`), writes a `## Handoff` section in
  `summary.md`, records a `handoff` checkpoint, pauses the task, then releases this context's
  lease and its claim, in that order. A task leased or claimed by another context, or whose
  lease cannot be read, is skipped and its file left in place. An explicitly named task with no
  hold at all is still ended. The engine never claims to have stopped host subagents.
- `block TASK-NNN --reason "<reason>"` → CLI `block`.
- `resume TASK-NNN [--force] [--context <id>]` → show blockers, then run normal resume directly; with `--force`,
  preview the override and require the mandatory confirm before CLI `resume`. After resume succeeds
  (non-force, or after a confirmed `--force`), re-read the task projection (`status`, `step`,
  `nextCommand`, `waitingOn`, `heldBy`). Then:
  - If `nextCommand` is missing or invalid, fail closed: report the task's exact status/step and
    stop — do not guess a destination command.
  - If `nextCommand` is a lifecycle step command (`/axon:discuss`, `/axon:plan`, `/axon:work`,
    `/axon:execute`, `/axon:verify`, `/axon:review`, `/axon:ship`, or `/axon:debug` with this `TASK-NNN`), give a
    one-line summary then load `commands/<step>.md` and continue that workflow now with every guard
    it carries — No second next-action menu (same membership and rule as `/axon:tasks` step 6,
    including its routing-taxonomy § Open tracked task exception).
  - If `nextCommand` is **not** a lifecycle step command (`/axon:task show …`, `/axon:tasks`, …),
    report and present the next-action menu with it as the recommended option.
  Resume does not soft-approve destination gates. `continue` itself is read-only and is unchanged
  by this path.
- `note TASK-NNN "<message>" [--by <id>]` → append an audit note without lifecycle change.
- `log TASK-NNN [--limit N] [--json]` → read the task event timeline.
- `history TASK-NNN [--full] [--json]` → show a consolidated task history from metadata,
  summary, progress, lifecycle events, approvals, journal, and execution runs. Default output is
  concise; `--full` includes audit details and UTC; `--json` emits JSON only. To export, capture
  the JSON-only tool result and write it with the host's file-write capability; never add shell
  redirection to the state command.
- `cancel TASK-NNN --reason "<reason>"` → preview discarded state/work and always confirm, then
  CLI `cancel`.
- `archive TASK-NNN [--force]` → preview and always confirm before archiving a terminal task;
  `--force` also permits references from open tasks and must state that added impact.
- `archive --all-terminal [--force]` or `archive --terminal-before YYYY-MM-DD [--force]` → **bulk**
  housekeeping: archive every completed/cancelled task (optionally only those last active before a
  date) in **one** commit to keep `state.json` lean. Preview the exact list ("sẽ archive N task:
  …") and confirm — this is a many-task, reversible action (`list --archived` restores visibility).
  Without `--force`, a terminal task still referenced by an **open** task is skipped (a terminal
  dependent never blocks). Reach for this when `report --health`/`project doctor` flags a backlog of
  terminal tasks.

Unknown/missing subcommand: print this list. Never hand-edit state JSON. After any non-`--json`
subcommand, end with the interaction-contract next-action menu — except a successful `resume`
whose `nextCommand` is a lifecycle step command (dispatch per the `resume` bullet) or whose
`nextCommand` is missing/invalid (fail closed per that bullet).
