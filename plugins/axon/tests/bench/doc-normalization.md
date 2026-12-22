# TASK-194 Step 2b — doc normalization ledger

**Result (Step 9, after-benchmark vs baseline):** `full` 55 → 54, `missing-peer` 55 → 54,
`two-repo` 55 → 54 (each drops the baseline's failing `evidence status --json` call, fixed in
Step 8). `fast-track` 37 → 37 — no redundant call was left to remove: of its 37 calls, 20 are
mutations (state-changing verbs that cannot be replaced by a payload read), 4 are rule-firing
`policy check` calls (gate-specific, not general reads), and the rest need data that `preflight
--include` does not carry for this doc's happy path (per-call detail not covered by the R6 field
table in Step 8). `prompts` per cmd unchanged before/after. Relaxed R13 (this task's revised gate):
`full` must strictly decrease; no scenario may increase; `fast-track` (and every other scenario)
staying flat is acceptable.

Every `<!-- axon-call -->`-marked fence added to the eight lifecycle command docs, with the prose
(or skill section) it was taken from, quoted verbatim. `P` below stands for
`<literal-axon-root>/scripts/axon-state.cmd --repo .`. No call was added without a source here; the
prose around each fence is kept.

**Happy-path assumptions** (chosen once, applied to every doc): placement `worktree`; ship level L3,
recorded as `open-pr` then `pr-merged`; `/axon:orchestrate` entered by the resume route
(`TASK-NNN`), which records no scope gate; test strategy already configured; plan review
`required` with a PASS verdict; executing-tasks called with `leaseOwner=skill` (as `/execute` and
`/do` do) and a bounded run (coordinator decision: `run start/attempt/stop` are marked although
`/execute` and `/do` pass `runMode=unbounded` by default — so the baseline counts them).

**Uncounted fixture setup** (stated preconditions only): the scope gate approved on the task for
full / two-repo / missing-peer (discuss assumes a pre-approved scope; `/do` approves its own in the
replay), the task worktree created with `git worktree add -b <branch> <worktree> main`, a confirmed
default branch (`default-branch set --branch main`) on every fixture repo, and stub artifacts from
`ARTIFACTS_BEFORE` (`spec.md` before discuss's first call, `plan.md` before plan's first call — the
docs where brainstorming / writing-plans write them), and for the peer scenarios a downstream
contract link written with `update TASK-NNN --link-to "<peer-root>|<peer-task>|downstream|contract"`
— two-repo links a real peer repo's `full` task, missing-peer links `TASK-001` in a peer path that
does not exist. No gate is approved in setup except scope.

**Comparable surface:** `calls` (total, byVerb), `docReads` and `prompts`. `failures` in
baseline.json is diagnostic only (reasons normalized: `<tmp>`, `<peer-root>`, `<task>`,
`<peer-task>`); timing fields vary by machine.

**Known doc bug kept verbatim (Step 2b):** ship.md's `evidence TASK-NNN status --json` — the
`evidence` verb has no `--json` flag, so the call exits 2 in every replay. **Fixed in Step 8:** the
marked fence is removed (the preflight `evidence` block replaces it) and the remaining unmarked
fallback / prose mentions read `evidence TASK-NNN status`.

Preflight's literal shape comes from `axon:task-state` § *Mandatory command preflight*:
"issue one bare tool call: `<literal-axon-root>/scripts/axon-state.cmd --repo . preflight <literal-task-id> --context <literal-context-id> <literal-options>`".

Not marked (conditional, alternative, or no concrete verb in prose): uninitialized/setup paths,
`--changed`, scope-undefined `journal add` (discuss), `update --test-strategy` (plan, only "if
chosen in this step"), research hit/refresh bookkeeping, `plan-review record --status SKIPPED`,
`mode switch`, multi-run `execution-guard --mode multi` / `dispatch-preview`, peer
`--coordinator-root` calls, `evidence status` in verify (only "For axon Python changes"), `policy
check … after:evidence|after:verdict` (skipped when absent from `policyEvents`), `review save`
(independent / findings bookkeeping), `review → executing` fix path, `status TASK-NNN` in ship
("or the preflight payload"), `ship materialize-inline` (only "If it is `default-branch`"; scenarios
assume worktree), orchestrate's draft-only scope `approval` and `transition --to discuss` (resume
route), `ship merge-permission` (autonomous only), `evidence ship-commit`
(only when a bump commit is created), non-L3 outcomes, `/do` decline and peer-stub creation, and
"Resolve `<control-root>` with the state CLI" in discuss (no verb named). Execute-phase calls are
marked inside `skills/executing-tasks/SKILL.md` itself (rows below); the scenarios replay that skill
right after `do` / `execute`. In the skill, `/quick`'s `worktree status` and `fail`/`block` stay
unmarked.

| doc | source (verbatim) | fence |
| --- | --- | --- |
| discuss | "issue this as one bare tool call: … preflight <literal-task-id-if-any> --context <literal-context-id> --status active --steps draft,discuss" (existing fence) | `P preflight TASK-NNN --context <session> --status active --steps draft,discuss --include requirements` (Step 8: `--include`) |
| discuss | "transition `draft → discuss` directly when needed" | `P transition TASK-NNN --to discuss` |
| discuss | "fire `policy check --when spec.before:approve --changed "<spec path>,<task fileScope entries>"`" | `P policy check --when spec.before:approve --changed "<spec-path>,<task-file-scope>"` |
| discuss | "Then record gates `design=approved` and `spec=approved`." | `P approval TASK-NNN --gate design --decision approved --by user` |
| discuss | (same sentence) | `P approval TASK-NNN --gate spec --decision approved --by user` |
| discuss | "fire `policy check --when spec.after:approve` (advisory)" | `P policy check --when spec.after:approve` |
| discuss | "then transition `discuss → plan`" | `P transition TASK-NNN --to plan` |
| plan | "Run canonical preflight with `--status active --steps plan`." | `P preflight TASK-NNN --context <session> --status active --steps plan --include planReview,requirements` (Step 8: `--include`) |
| plan | "Slug the topic and ask the ledger: `<literal-axon-root>/scripts/axon-state.cmd --repo . research recall --topic <slug> --json`." (inline → fence) | `P research recall --topic <topic-slug> --json` |
| plan | "Read the task `testStrategy` (`status TASK-NNN`)." | `P status TASK-NNN` |
| plan | "consult `policy enforce --scope plan.testStrategy --candidates ask,auto,manual --json`" | `P policy enforce --scope plan.testStrategy --candidates ask,auto,manual --json` |
| plan | "record `journal add --command plan --phase proposed --task TASK-NNN --scope "<plan scope>"`" | `P journal add --command plan --phase proposed --task TASK-NNN --scope "<scope>"` |
| plan | "Ghi kết quả: `plan-review TASK-NNN record --status PASS\|CHANGES --by plan-reviewer --findings <số Critical>`" (PASS branch) | `P plan-review TASK-NNN record --status PASS --by plan-reviewer --findings 0` |
| plan | "fire `policy check --when plan.before:approve --changed "<plan path>,<task fileScope entries>"`" | `P policy check --when plan.before:approve --changed "<plan-path>,<task-file-scope>"` |
| plan | "After plan-review, record gate `plan=approved`" | `P approval TASK-NNN --gate plan --decision approved --by user` |
| plan | "fire `policy check --when plan.after:approve` (advisory)" | `P policy check --when plan.after:approve` |
| plan | "and transition `plan → ready`." | `P transition TASK-NNN --to ready` |
| execute | "Run canonical preflight with `--status active --steps ready,executing`." | `P preflight TASK-NNN --context <session> --status active --steps ready,executing --include crossRepo` (Step 8: `--include`) |
| execute | "run `policy enforce --scope execute.mode --candidates inline,subagent,parallel --json`" | `P policy enforce --scope execute.mode --candidates inline,subagent,parallel --json` |
| execute | "when the per-run approval mode is still open, consult `policy enforce --scope execute.approval --candidates manual,checkpoints,autonomous --json`" | `P policy enforce --scope execute.approval --candidates manual,checkpoints,autonomous --json` |
| execute | "Single run — this is also where placement is decided: call `"<plugin_root>/scripts/axon-state.cmd" --repo . execution-guard --mode single --task TASK-NNN --json`." (inline → fence, root spelled `<literal-axon-root>`) | `P execution-guard --mode single --task TASK-NNN --json` |
| execute | "run `journal add --command execute --phase proposed --task TASK-NNN --scope "<dispatch summary>"` for each" | `P journal add --command execute --phase proposed --task TASK-NNN --scope "<scope>"` |
| execute | "fire `policy check --when execute.before:dispatch --changed "<task fileScope>"` per resolved task" | `P policy check --when execute.before:dispatch --changed "<task-file-scope>"` |
| execute | "After the run reaches its stop point, fire `policy check --when execute.after:complete` (advisory)." | `P policy check --when execute.after:complete` |
| verify | "invoke `axon:task-state` and run canonical preflight." | `P preflight TASK-NNN --context <session> --include evidence` (Step 8: `--include`) |
| verify | "For a resolved task, run `<literal-axon-root>/scripts/axon-state.cmd --repo . worktree validate TASK-NNN --json`" (inline → fence) | `P worktree validate TASK-NNN --json` |
| verify | "before running the suite fire `policy check --when verify.before:run --changed "<task fileScope>"`" | `P policy check --when verify.before:run --changed "<task-file-scope>"` |
| verify | "record verify evidence …: `<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN record --kind verify --status PASS --checks test,lint,build`" (inline → fence) | `P evidence TASK-NNN record --kind verify --status PASS --checks test,lint,build` |
| review | "run canonical preflight with `--status active --steps review`." | `P preflight TASK-NNN --context <session> --status active --steps review --include evidence,crossRepo` (Step 8: `--include`) |
| review | "For a tracked whole-task review, run `<literal-axon-root>/scripts/axon-state.cmd --repo . worktree validate TASK-NNN --json`" (inline → fence) | `P worktree validate TASK-NNN --json` |
| review | "fire `policy check --when review.before:start --changed "<task fileScope>"`" | `P policy check --when review.before:start --changed "<task-file-scope>"` |
| review | "run the `review findings` action (`<literal-axon-root>/scripts/axon-state.cmd --repo . review TASK-NNN findings --status open --json`)" (inline → fence) | `P review TASK-NNN findings --status open --json` |
| review | "Before running the suite, fire `policy check --when verify.before:run --changed "<task fileScope>"`." | `P policy check --when verify.before:run --changed "<task-file-scope>"` |
| review | "Record with the state CLI, `--status PASS` in capitals:" (existing fence, marker added) | `P evidence TASK-NNN record --kind verify --status PASS --checks test,lint,build` |
| review | "Record review evidence on the task branch HEAD: `… evidence TASK-NNN record --kind review --status PASS`." (inline → fence) | `P evidence TASK-NNN record --kind review --status PASS` |
| review | "Approval records `… approval TASK-NNN --gate userReadiness --decision approved --by user`." (inline → fence) | `P approval TASK-NNN --gate userReadiness --decision approved --by user` |
| review | "Transition `review → ship` (`… transition TASK-NNN --to ship`)." (inline → fence) | `P transition TASK-NNN --to ship` |
| ship | "run canonical preflight with `--status active --steps ship`." | `P preflight TASK-NNN --context <session> --status active --steps ship --include evidence,crossRepo` (Step 8: `--include`) |
| ship | "the result of `policy enforce --scope ship.level --candidates L0,L1,L2,L3`" | `P policy enforce --scope ship.level --candidates L0,L1,L2,L3` |
| ship | "Call `policy propose --when ship.step.before:create-mr --task-id TASK-NNN --ship-choice create-mr --ship-level <level> --authorized-base-sha <sha> --remote <remote> --target-branch <branch> --json`" | `P policy propose --when ship.step.before:create-mr --task-id TASK-NNN --ship-choice create-mr --ship-level <ship-level> --authorized-base-sha <authorized-base-sha> --remote <remote> --target-branch <target-branch> --json` |
| ship | "the skill calls the engine subcommand `ship create-mr TASK-NNN`" + literal from `axon:finishing-a-development-branch` ("… ship create-mr TASK-NNN --ship-level <literal-level> --effect-decisions '<literal-effect-decisions-json>' --proposal-fingerprint … --json") | `P ship create-mr TASK-NNN --ship-level <ship-level> --effect-decisions '<effect-decisions>' --proposal-fingerprint <proposal-fingerprint> --authorized-base-sha <authorized-base-sha> --remote <remote> --target-branch <target-branch> --json` |
| ship | "immediately after any provider create … → `ship --outcome open-pr --pr-ref <canonical-url-or-numeric-id>`" (skill literal `ship TASK-NNN --outcome open-pr --pr-ref … --json`) | `P ship TASK-NNN --outcome open-pr --pr-ref <pr-ref> --json` |
| ship | "finish **L3**, MR/PR merged after that open record → `ship --outcome pr-merged`." (skill literal `ship TASK-NNN --outcome pr-merged --json`) | `P ship TASK-NNN --outcome pr-merged --json` |
| do | "Run canonical preflight without a task guard." + "Carry this session's focus context through preflight" | `P preflight --context <session>` |
| do | "call `axon-state.cmd --repo . config approval show --json` **before task creation**" | `P config approval show --json` |
| do | "Consult `policy enforce --scope plan.testStrategy --candidates auto,manual --json`" | `P policy enforce --scope plan.testStrategy --candidates auto,manual --json` |
| do | "immediately create with `create --title "<description>" --preset fast-track --test-strategy <resolved>` (use `auto` when no strategy is pinned)" + "Carry this session's focus context through preflight **and** the `create`" | `P create --title "<description>" --preset fast-track --test-strategy auto --context <session>` |
| do | "then record the exact scope: `approval TASK-NNN --gate scope --decision approved --by user --note "<restated scope>"`." | `P approval TASK-NNN --gate scope --decision approved --by user --note "<scope>"` |
| do | "read `.planning/links.json` via `link list`" | `P link list --json` |
| do | "Resolve placement before dispatch. Run `… execution-guard --mode single --task <literal-task-id> --json`." (inline → fence) | `P execution-guard --mode single --task TASK-NNN --json` |
| orchestrate | "Run canonical preflight first." | `P preflight TASK-NNN --context <session> --include evidence,planReview` (Step 8: `--include`) |
| orchestrate | "Default branch — resolve `… default-branch get`" (inline → fence) | `P default-branch get` |
| orchestrate | "`TASK-NNN` (resume): run it here, in this preflight pass — `… execution-guard --mode single --task <literal-task-id> --json`." (inline → fence) | `P execution-guard --mode single --task TASK-NNN --json` |
| orchestrate | "Resume (`TASK-NNN`): … `journal add --command orchestrate --phase proposed --task TASK-NNN --scope "<scope>" --preview "until=…"`." | `P journal add --command orchestrate --phase proposed --task TASK-NNN --scope "<scope>" --preview "<preview>"` |
| orchestrate | "Acquire it once at start: `lease TASK-NNN acquire --holder <session> --context <session> --scope <resolved-placement>`" | `P lease TASK-NNN acquire --holder <session> --context <session> --scope <placement>` |
| orchestrate | "and heartbeat it between steps with the same flags — no `--host` on either call" (one boundary shown) | `P lease TASK-NNN heartbeat --holder <session> --context <session> --scope <placement>` |
| orchestrate | "`approval … --gate design --by orchestrate --note "Machine-approved within user-approved scope"`" | `P approval TASK-NNN --gate design --decision approved --by orchestrate --note "Machine-approved within user-approved scope"` |
| orchestrate | "and `approval … --gate spec --by orchestrate --note "…"`" | `P approval TASK-NNN --gate spec --decision approved --by orchestrate --note "<scope>"` |
| orchestrate | "Then `transition TASK-NNN --to plan`." | `P transition TASK-NNN --to plan` |
| orchestrate | "record `plan-review TASK-NNN record --status PASS\|CHANGES --by plan-reviewer --findings <n>`" (PASS branch) | `P plan-review TASK-NNN record --status PASS --by plan-reviewer --findings 0` |
| orchestrate | "Only then `approval … --gate plan --by orchestrate --note "…"`" | `P approval TASK-NNN --gate plan --decision approved --by orchestrate --note "<scope>"` |
| orchestrate | "and `transition TASK-NNN --to ready`." | `P transition TASK-NNN --to ready` |
| orchestrate | "No Critical findings → `evidence TASK-NNN record --kind review --status PASS`" | `P evidence TASK-NNN record --kind review --status PASS` |
| orchestrate | "then close readiness (next bullet), then `transition TASK-NNN --to ship`." | `P transition TASK-NNN --to ship` |
| executing-tasks (skill) | "Require `scope` to be already approved (check `approvals.scope` via CLI `show`)." | `P show TASK-NNN --json` |
| executing-tasks (skill) | "Machine-approve `approval … --gate beforeExecute --by <approvalActor>`" | `P approval TASK-NNN --gate beforeExecute --decision approved --by <approval-actor>` |
| executing-tasks (skill) | "if `leaseOwner=skill`, acquire with the **resolved placement** … `lease acquire --holder <leaseHolder> --context <leaseHolder> --scope worktree`" | `P lease TASK-NNN acquire --holder <session> --context <session> --scope <placement>` |
| executing-tasks (skill) | "Heartbeat with the same flags as the acquire above — `--holder <leaseHolder> --context <leaseHolder>` (no `--host`)" | `P lease TASK-NNN heartbeat --holder <session> --context <session>` |
| executing-tasks (skill) | "When `runMode=bounded`, start a bounded run with CLI `run ... start`" | `P run TASK-NNN start --until review` |
| executing-tasks (skill) | "Transition only tasks at `ready` to `executing`." | `P transition TASK-NNN --to executing` |
| executing-tasks (skill) | "before each implementation attempt call `run ... attempt`" (one attempt) | `P run TASK-NNN attempt` |
| executing-tasks (skill) | "the coordinator records status/commit with CLI `progress` after every subtask and attempt" (one subtask) | `P progress TASK-NNN --subtask-id <subtask-id> --status completed` |
| executing-tasks (skill) | "Only then transition `executing → review`." | `P transition TASK-NNN --to review` |
| executing-tasks (skill) | "`if run started by this invocation:` `run ... stop --reason <why>`." | `P run TASK-NNN stop --reason "<reason>"` |
| executing-tasks (skill) | "`if leaseOwner == skill:` `lease release --holder <leaseHolder>`." | `P lease TASK-NNN release --holder <session>` |
| orchestrate | "release the lease (`lease TASK-NNN release --holder <session>`)" (cleanup; fence sits in the lease section, so it appears before the gate fences in document order) | `P lease TASK-NNN release --holder <session>` |

## Removed in Step 8 (replaced by a `preflight --include` payload field)

Rows deleted from the table above; each marked fence is gone from its doc. The replacement fields
are pinned by `FIELD_REPLACES` in `tests/test_command_doc_invariants.py`, which runs a real
`preflight --include` and asserts every field exists.

| doc | removed fence | replaced by payload field |
| --- | --- | --- |
| plan | `P policy enforce --scope plan.review --candidates required,skip --json` | `planReview.requirement` (same LOCK-over-preset decision, `plan_review_requirement`) |
| ship | `P evidence TASK-NNN status --json` (also the base bug: no `--json` flag) | `evidence.review.{fresh,reason}`, `evidence.verify.{fresh,reason}` |
| orchestrate | `P policy enforce --scope plan.review --candidates required,skip --json` | `planReview.requirement`; the description route (block `null`) keeps it as an unmarked fallback fence |

Unmarked prose reads also redirected to the payload (not counted by the harness): ship's
`status TASK-NNN` for `workspace.executionScope` → `requestedTask.executionScope`; verify's
`evidence TASK-NNN status` prior-verify check → `evidence.verify.{status,fresh,bindingHash}`.

Kept on purpose: plan's `P status TASK-NNN` still runs before the first mutation because the
payload does not carry `testStrategy` (listed in `KEPT_READS`). `/do`'s preflight takes no
`--include` — its task does not exist yet, so every block would be `null` (`NO_INCLUDE`).
