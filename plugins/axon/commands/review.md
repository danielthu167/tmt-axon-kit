---
description: "Run whole-task or independent multi-perspective review"
argument-hint: "[TASK-NNN] [--mr <id|url>] [--loop [N]] [--independent] [--perspective code|qa|workflow|ux|product] [--all] [--test|--no-test] [--json]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before reviewing, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

## Chọn đích review

This command reviews one of three targets. **The task target is the default and its behaviour is
unchanged**; the other two only ever activate when the user names them, so a plain invocation can
never be re-routed by context:

- **Task (default).** `/axon:review` with no target, or `/axon:review TASK-NNN` — the whole-task
  shipping review, evidence, gates, and `review → ship` exactly as described below.
- **MR (`--mr <id|url>`).** Only when the user names it: the `--mr` flag, a pasted MR/PR URL, or an
  explicit request in words ("review MR 42", "tìm MR đang chờ tôi"). See § *MR review (`--mr`)*.
  Never infer this target from context alone.
- If the wording mentions an MR but does not identify one, ask once through
  `axon:interaction-contract` — do not guess an id and do not fall back to the task target.
- `--mr` together with an explicit `TASK-NNN` is a contradiction: refuse and say the two targets
  are mutually exclusive, because one reviews your own tracked branch and the other reviews someone
  else's server-side MR.

The rest of this section (preflight, workspace validation, lease, evidence, transitions) governs the
**task target only**. The MR target deliberately skips all of it and is described in its own
section.

Invoke `axon:task-state`, follow `axon:interaction-contract`, and run canonical
preflight with `--status active --steps review`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --host <host-id> TASK-NNN --context <session> --status active --steps review --include evidence,crossRepo
```

Read `cloud` from this payload: when `mode` is not `off`, put `cloud <mode> (<source label>)` and the phase split of `skills/cloud-dispatch/references/mode-line.md` in the start line; print a non-null `warning` always.

The `evidence` block (`evidence.review` / `evidence.verify`, each `{status, fresh, reason,
headSha, baseSha, bindingHash}`) is the freshness read for this command — do not call
`evidence TASK-NNN status` again before the first mutation. It is advisory: every mutation below
still re-checks freshness in the engine. At start, list `crossRepo.downstreamPeers` (open
sibling tasks downstream of this one) as information only — they never block review.

If state is uninitialized, ask whether to initialize and rerun
preflight after setup. An explicit ID wins. Without an ID, show this session's compatible focus task;
otherwise use the sole compatible task directly or require selection from multiple candidates.
A preflight `resolution=incompatible` **stops here** — see `axon:task-state` § *Mandatory command
preflight*, step 3: this session's own focus does not satisfy the guard, so report it and ask; never
fall through to `compatibleTasks`, which holds another session's task. Show
any lease/run before continuing and refuse a foreign live lease. Require `step=review`.
For rule handling, call only `policy check` or `policy enforce`.
Consume the AXON CLI result
directly; do not inspect external rules or reimplement policy logic in this command.

No-duplicate-confirm: a satisfied task/scope selection (or an explicit flag standing in for it)
authorizes this exact step; do not re-ask the same go-ahead again later in this command or in any
skill it invokes.

For a tracked whole-task review, run

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . worktree validate TASK-NNN --json
```

immediately after task resolution, before expensive
policy hooks, diff analysis, or subagent dispatch. On failure, surface the structured
engine payload unchanged, stop, and suggest its `nextCommand` (`/axon:task show` is a stop: at
`step=review` the execute preflight refuses the task); do not record evidence or
transition task state. `--independent` skips this task-specific workspace probe because it may
inspect supplied artifacts without recording shipping evidence.

The validate payload's persisted `workspace.executionScope` remains the source of truth for how to
review the task (main checkout vs task worktree/branch). It may also carry a non-blocking
`leaseScopeMismatch` field when a live lease claims a different scope than the persisted one (e.g.
a stale lease left after a mode switch) — surface that to the user as a diagnostic note rather than
silently picking either side.

## Cloud mode (`only`)

Task target only. After `worktree validate`, read `mode` from preflight `cloud.mode`. Mode `off` or `prefer`: skip this section; the local flow below is unchanged. Mode `only`:

```text
python3 <literal-axon-root>/scripts/cloud_launch.py route --host <id> --mode only --command review [--flag <name>]...
```

Pass each typed flag as `--flag` (without dashes). These flags stop under mode `only`: `--all`, `--mr`, `--loop`, `--independent`, `--perspective`, `--test`; `route` prints `stop` and one reason naming the flag, so print it and stop. `stop` for any other reason (no launcher, not darwin): print it and stop; never review locally in its place. `local`: continue below. `cloud`:

1. **Reuse and resume first.** Apply the "reuse fresh verdict" and "resume saved findings" rules below unchanged; a cloud session is dispatched only when they say a reviewer is needed. Never invoke `axon:requesting-code-review` locally under `only`.
2. **A fresh session per round, never a follow-up** (a reviewer given its earlier conclusion is anchored on it). Follow the `axon:cloud-dispatch` skill Dispatch with kind `explore`, with `cloud brief TASK-NNN --host <id> --kind explore --purpose review --out <file> --verify-out <file>`. It exits 2 on untracked files (`git add` them); keep its `nonce` and `headSha`.
3. **Accept** the fetched report: `python3 <literal-axon-root>/scripts/cloud_launch.py accept --kind explore --purpose review --head <headSha> --findings-out <findings-file> ...` (the other flags as `axon:cloud-dispatch` pins). Exit 2 names the failed check (`head`, `verdict`, `findings`, proof); print it and stop. The report is a claim, so spot-check the cited lines of every Critical or Important finding.
4. **Save** with `review TASK-NNN save --perspective code --verdict <VERDICT> --head <headSha> --reviewer cloud:<session> --findings-file <findings-file>`. The findings file is the one `accept` wrote; never retype findings.
5. **Record** `evidence --kind review` only on `PASS` or `PASS_WITH_WARNINGS`, and only when the local head still equals the brief's `headSha`; if the head moved, record nothing and run a fresh round. `CHANGES_REQUIRED` goes to the fix question below.

The clean path under `only` replaces the inline verify below with a second fresh cloud session, `--purpose verify` (see `/axon:verify`), and records `evidence --kind verify --checks "<evidenceChecks>"` from its `accept` output.

## Independent review

`--independent` enables a read-only review that does not transition task state. Use
`--perspective <code|qa|workflow|ux|product>` for one perspective, or `--all` to dispatch all five
perspectives concurrently. Each perspective uses a fresh `code-reviewer` subagent that receives
source artifacts (`spec.md`, `plan.md`, branch diff, tests, progress, events, journal, summary) but
not the implementer's conclusions.

When this task already has ≥1 prior review evidence recorded (a re-review after
`review → executing → review`), determine whether `spec.md`/`plan.md` changed since the prior
round by comparing their current planning-git blob SHA (or mtime, if planning-git is unavailable)
against the value recorded at the prior review — record that pointer alongside the review evidence
so it is available to compare against next time. If unchanged, the reviewer subagent does not need
the full text of `spec.md`/`plan.md` again — pass the existing task `summary.md` plus the new diff,
open findings, tests, progress, and journal instead. If either file changed, or the prior pointer
cannot be determined, load both in full as before — **default to reloading when the comparison is
undeterminable**, never assume unchanged. The task branch diff passed to the reviewer is always the
full diff (never truncated) — only the static, unchanged artifact text is skipped, to keep
bug-finding coverage intact.

- `code`: logic, edge cases, concurrency, security (hardcoded secrets, credentials in git, internal
  endpoints), validation, compatibility and maintainability.
- `qa`: success/failure paths, recovery, retries, old/corrupt data and JSON contracts.
- `workflow`: preview/authorization/mutation ordering, resolver, leases, journal and next actions.
- `ux`: menu clarity, Vietnamese user-facing copy, empty/error states and actionable recovery.
- `product`: fitness for the requirement, unnecessary steps and missing user workflows.

Findings come first, grouped by Critical/High/Medium/Low, with `file:line` evidence and any
unverified areas. Then output scenarios checked, tests run, UX/product observations, verdict
(`PASS`, `PASS WITH WARNINGS`, or `CHANGES REQUIRED`) and next actions. The coordinator verifies
evidence and deduplicates findings across `--all`.

Security findings (Critical/High) come first in every review report, in every mode, cited by
`file:line` + kind. Never quote the secret value; write `<redacted>`.

Independent review is read-only by default: no journal write, task mutation, or planning-git
commit. `--json` emits only structured JSON. After review, end with the interaction-contract
next-action menu through the host's **native structured-choice** UI (text fallback only when
native is unavailable) — never print a literal numbered menu. Offer these next actions: xem chi
tiết finding, tạo follow-up task, chạy perspective khác.

A returned follow-up/save-report selection authorizes that exact routine local result. Show an
informational preview and apply it with no generic second confirm. If the follow-up scope or report
destination is ambiguous, ask once; the returned resolution authorizes that exact result. External
writes, credentials, scope expansion, destructive changes, and ship/push/merge/MR/PR actions keep
their separate mandatory confirmation. Save through
`<literal-axon-root>/scripts/axon-state.cmd --repo . review TASK-NNN save --perspective <literal-perspective> --verdict <literal-verdict>`;
listing uses
`<literal-axon-root>/scripts/axon-state.cmd --repo . review TASK-NNN list --json`. Resolve every
placeholder to a literal before the separate bare tool call. Saved reports are timestamped and
never overwritten.

This release intentionally excludes delete/tombstone, task relations, detailed reporting,
planning-git remote/push, and submodule mode. Do not report their absence as an implementation gap.

## MR review (`--mr`)

Review an open merge/pull request that lives on the forge — typically a teammate's, so there is no
local task for it. This target **never** touches task state: no preflight guard, no
`worktree validate`, no lease, no `run`, no evidence, no transition, no journal entry. It works even
when `.planning` does not exist; the only thing missing then is the option to save a local report.

It runs in two stages with a gate between them, because the two stages cost very different amounts:
reading the diff is minutes, running the suite is tens of minutes. A diff that already shows a
Critical defect will have to be changed regardless of what the suite says, so the suite is not worth
running yet.

### 1. Resolve the provider, and refuse the wrong repo

Read the target remote and inspect the returned literal URL in memory: host `gitlab.com` selects
`glab`, host `github.com` selects `gh`. Any other host — self-hosted forge, a bare local repo, no
remote at all — **stops here**: say plainly that this repository has no forge to ask, and do not
guess a CLI.

The MR must belong to the remote of the repository you are standing in. If it does not, stop and
tell the user to `cd` into the right repository. This command accepts no `--repo <path>`: reviewing
another checkout's MR from here would mean running that project's test suite in this one.

If the provider CLI is missing (exit 127) or blocked by the host sandbox (exit 126, or a network
error), follow `skills/task-state/references/sandbox-errors.md` (*Sandbox / tool-not-available error handling*): report the exact
error, print the equivalent command the user can run in their own terminal, and **do not retry
blind**.

### 2. Fetch the MR

Read the MR metadata — source branch, target branch, head SHA, title, description, author, state:

```text
glab mr view <literal-iid> --output json
```

Bring the head commit into the local object store without checking anything out:

```text
git fetch origin refs/merge-requests/<literal-iid>/head
```

**Fetch the target branch too, in the same pass.** A local `origin/<target>` that has not been
updated for days makes both the diff range and the stage-two merge lie: the review would be computed
against a target that no longer exists, and the suite would run on an integration result nobody will
ever merge — which is exactly the failure this whole target exists to catch:

```text
git fetch origin <literal-target>
```

On GitHub the equivalents are `gh pr view <literal-number> --json …` and the ref
`refs/pull/<literal-number>/head`. **Honest limitation:** the GitLab path is exercised on the
development machine; the GitHub path follows the same contract but has not been run there, so say so
rather than claiming verified support.

`origin` in every shape here stands for the **remote you resolved in step 1**, not the literal
string: a checkout whose remote is named otherwise must use its own name, or the fetch silently
targets nothing.

If the MR state is not `opened` (draft, closed, or already merged), report the state and ask once
whether to continue.

The diff under review is `merge-base(origin/<literal-target>, <literal-mr-head>)..<literal-mr-head>`
— exactly what the MR adds, with none of the target branch's own commits mixed in.

### 3. Stage one — read the code

Invoke `axon:requesting-code-review` and dispatch a fresh `code-reviewer` over that diff. The
reviewer receives:

- the MR title and description — these stand in for the `spec.md` an untracked MR does not have, and
  without them the reviewer can only see what the code does, never what it was supposed to do;
- the **full** diff, never truncated;
- the comments already on the MR, so it does not repeat what a human already said;
- any free-text focus the user typed alongside the command.

The default perspective is `code`; `--perspective <p>` and `--all` keep the exact meaning they have
for `--independent`. An empty diff is reported and stops the run — do not build a worktree for it.

Output findings first, grouped Critical/High/Medium/Low with `file:line` evidence, then anything the
reviewer could not verify, then the verdict.

### 4. The gate

- **Any Critical finding → stop here.** Do not create a worktree and do not run tests. State that
  the suite was skipped and why.
- **No Critical finding → continue to stage two.**
- `--no-test` skips stage two even when the diff is clean. `--test` forces stage two even when
  Critical findings exist.

The final verdict **must state whether the tests actually ran**. Silence reads as "the suite was
green", which is the one misreading this gate could otherwise cause.

### 5. Stage two — as if it were already merged

Create a temporary detached worktree at the MR head and merge the target branch into it, so the
suite runs against the integration result rather than the MR branch alone — a branch can be green by
itself and still break once combined with a target branch that moved:

```text
git worktree add --detach .worktrees/mr-<literal-iid> <literal-mr-head>
```

If that path already exists, an earlier run died before cleaning up. Remove the stale worktree
first rather than reusing it or picking a different name — a leftover tree holds an older head and
would quietly test the wrong code:

```text
git worktree remove --force .worktrees/mr-<literal-iid>
```

```text
git -C .worktrees/mr-<literal-iid> merge origin/<literal-target>
```

A merge conflict is **not** a tool failure — it is a review finding. Record "MR chưa merge được vào
`<target>`" with the conflicting files, clean the worktree up, and go to the conclusion.

**The test command.** Detect it from the repository (`package.json` scripts, `pytest`,
`plugins/axon/scripts/run_tests.py`, `platformio.ini`). Show the exact command and take **one
confirmation per review run** before executing it. For AXON plugin suites, prefer one bare
`python3 plugins/axon/scripts/run_tests.py …` (no `| tee` / `python -c` / bare `unittest`; read
logs with the Read tool). This confirmation is deliberate and is not
cached: running an MR's suite executes unreviewed code written by someone else, so the user
authorizes that each time. If no command can be detected, say so and skip stage two — never invent
one.

**Clean up the worktree on every exit path** — suite passed, suite failed, merge conflicted, the
user declined the command, or anything raised mid-way. Never leave `.worktrees/mr-<iid>` behind. The
working branch and the main checkout are not touched at any point.

### 6. Write back to the MR

Preview **every** comment that is about to be posted — inline ones and the summary — and take one
confirmation. This is an external write, so it keeps its own mandatory confirmation; a refusal posts
nothing at all.

One comment per finding, anchored to the line it is about:

```text
glab mr note create <literal-iid> --file <literal-path> --line <literal-line> --message "<literal-finding>"
```

Use `--old-line` instead of `--line` for a removed line, and omit both for a file-level comment when
a finding cannot be anchored to one line. Then one summary comment carrying the verdict, whether the
tests ran and their result, and the finding counts by severity:

```text
glab mr note create <literal-iid> --message "<literal-summary>" --resolvable=false
```

The summary is posted non-resolvable so an automated status note never blocks a project that
requires every thread to be resolved.

**Do not approve, do not request changes, do not merge, do not change the MR state, and do not edit
the code in the MR.** An approval carries the user's signature on someone else's work and is harder
to withdraw than a comment; that decision stays with them. Skip any finding whose comment body is
already present on the MR from an earlier round.

### 7. Finish

Record nothing in task state. End with the interaction-contract next-action menu: save a local
report to `.planning/reviews/mr-<literal-iid>-YYYY-MM-DD.md`, run another perspective, or re-run with
`--test`. Saving the report is offered, never automatic, and is unavailable when `.planning` does not
exist.

## Whole-task shipping review

`--loop` enables bounded whole-task review/fix/re-review. `--loop` with no value uses 3 cycles;
`--loop N` uses that positive integer. One cycle is review, fix Critical/Important findings through
normal execution, verify, return to review, then re-review. The invocation delegates routine in-scope fixes only
for those cycles; it does not authorize stale-base integration, ship, bypass conflicts, ignore
failed verification, or expand scope. Stop cleanly when review passes, the cycle limit is
exhausted, a guard fails, or a finding conflicts with approved scope. The next-action chooser should visibly offer
`/axon:review TASK-NNN --loop` when findings require another fix round.

**Policy firing point — `review.before:start`.** Before starting the whole-task review, fire
`policy check --when review.before:start --changed "<task fileScope>"`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when review.before:start --changed "<task-file-scope>"
```

A `block` **stops** the
review (surface the message); `warn` proceeds; no rule / `ok` → continue.

**Reuse a fresh review verdict — do not dispatch a second reviewer.** When the preflight payload
has `evidence.review.fresh=true` with `evidence.review.status=PASS` (the recorded verdict is bound
to the current head, base and binding), do **not** dispatch another reviewer: reuse that verdict,
skip `evidence … record --kind review`, and continue at the verify / `userReadiness` steps below.
The engine still blocks `review → ship` if that evidence goes stale, so reuse never loosens the
gate. `fresh=false` (any `reason`: head, base, or `binding stale`) → run the full review below.
When reusing, still run the open-findings load below and list any open findings to the user.

**Resume saved findings — never re-review what is already saved.** A previous round may have saved
its verdict and findings and then stopped at the fix question (session abandoned). Before
dispatching, read the saved reports

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . review TASK-NNN list --json
```

take the **last** item with `perspective` `code` (the list is ordered oldest → newest) and its
`headSha`, and read the
current task head with `git -C <literal-task-worktree> rev-parse HEAD`. Open findings come from the
`review findings --status open` call below. Then:

- `headSha` equals the current head → dispatch no reviewer: reuse that saved verdict and its open
  findings, show them, and continue at the fix question (or the clean path when no
  Critical/Important finding is open).
- `headSha` is an ancestor of the current head
  (`git -C <literal-task-worktree> merge-base --is-ancestor <headSha> HEAD` exits 0) → dispatch the reviewer over the incremental diff
  `<headSha>..HEAD` only, together with the saved open findings to re-confirm; the whole-branch
  diff stays available to the reviewer on request.
- no `headSha`, not an ancestor (history rewritten, base rebuilt), or no saved report → full review
  as below.

Under mode `only` skip this local reviewer: § *Cloud mode (`only`)* runs the review. Invoke `axon:requesting-code-review` over the whole task branch diff. Before dispatching the
reviewer subagent, run the `review findings` action

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . review TASK-NNN findings --status open --json
```

and load any open findings from prior rounds into the reviewer's context; ask it to confirm, per finding,
whether the underlying issue is now closed (status `open`/`fixed`/`wontfix`). End the review with a
short "X/Y finding đã đóng" summary. Finding status is **advisory only** — it never blocks ship.

**Save the verdict before asking.** As soon as the reviewer returns — before the fix question,
before any `--loop` dispatch, before the clean-path verification — persist this round's verdict and
every finding in one call, so an unanswered question never loses the review. Create the `reviews/`
directory, then write the findings as a JSON list (`id`, `summary`, `status`, `severity`,
`location`; reuse prior `id`s so statuses update in place) to
`.planning/tasks/TASK-NNN/reviews/findings-<literal-stamp>.json` (relative input paths resolve
against the control root) and run

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . review TASK-NNN save --perspective code --verdict <literal-verdict> --head <literal-head-sha> --findings-file <literal-findings-path>
```

with `<literal-verdict>` one of `PASS`, `PASS_WITH_WARNINGS`, `CHANGES_REQUIRED` and
`<literal-head-sha>` the reviewed head exactly as `git rev-parse HEAD` printed it. One save per round,
a routine local write already authorized: no confirm. A resumed round
that dispatched no reviewer saves nothing new.

If Critical or Important findings exist, preview the planned fixes. With `--loop`, the `--loop` invocation already delegates
those exact routine in-scope fix cycles, so the preview is informational and dispatch proceeds
without a generic confirm. Without `--loop`, the review invocation did not request mutation: ask
once whether to apply the shown fixes, and the returned selection authorizes that exact fix set.
Then get the placement from
`<literal-axon-root>/scripts/axon-state.cmd --repo . execution-guard --mode single --task <literal-task-id> --json`,
acquire the task lease **with that placement spelled out** (`lease TASK-NNN acquire --holder
<literal-session> --context <literal-session> --scope <resolved-placement>`), transition `review → executing`, dispatch fixes
through the normal TDD/re-review loop, and release the lease when the worker stops. A task at
`review` has already run, so the guard answers `resuming:true` and hands back where the task
already lives — that is exactly the value needed here. A `primary` placement (a materialized
inline task or one adopted by `ship work adopt`) maps to `--scope default-branch`: the lease verb
rejects `primary`, and the engine keeps `workspace.executionScope=primary`. **Never omit `--scope`:** left off, the
engine picks one by fallback and writes it onto `task.workspace.executionScope`, which for a
worktree-backed task relocates it silently. If the result carries a non-empty `overlap`, say so
before dispatching — a resume is not stopped by the overlap rung. Do not proceed to shipping. The
engine bumps `reviewIteration` on that `review → executing` transition; `/axon:report` buckets
these tasks under `refixing` so a repeated fix-loop stays visible.

**Round cap.** Before dispatching another fix round (with or without `--loop`), read
`reviewIteration` from `show TASK-NNN --json`. When `reviewIteration` is 3 or more, do not start a
fourth round on your own: stop and ask the user, listing the still-open findings and whether each was
reproduced by a command. Offer: fix once more, accept the remaining findings as follow-up tasks, or
stop. A third round has found real defects before; past that, more read-only passes rarely do —
the late defects that mattered were found by running the route, not by reading it again.
An explicit `--loop N` with N greater than 3 is the user's advance approval for rounds up to N: the
cap then applies at N instead of 3. A bare `--loop`, or N of 3 or less, keeps the cap at 3.
`reviewIteration` counts across invocations, so N means N more rounds within this invocation:
record the `reviewIteration` value when the invocation starts and stop once it has grown by N.

Any code fix after review invalidates evidence — re-run review (and verify) before ship.

**Independent verdict (`--independent`).** When the verdict is `CHANGES REQUIRED`, the next-action
nudge is to create a follow-up task or save the report — never silently change task state.

**Rebuild base.** If the task's base goes stale mid-review (the default branch advanced), first let
the engine try **soft restamp** (TASK-234): when `old_base..new_base` paths are disjoint from a
non-empty `fileScope`, the range is readable, and `dependsOn` is empty, PASS evidence `baseSha` is
restamped and review continues without a rebuild confirm. Otherwise stop the routine loop and
preview the exact stale-base rebase/merge onto the new base. That fail-closed path is a mandatory
high-impact confirmation even under `--loop`; only after the user confirms may the command rebuild
the integration candidate and re-run review + verify before transitioning to ship. A rejection
leaves the task at review with no base mutation.

**The clean path runs verification itself — no extra question.** (Under mode `only` it is the cloud `verify` session of § *Cloud mode (`only`)*, not the local run below.) When the verdict carries no
Critical or Important finding, run verification in this same turn and record **both** evidence
kinds on the same `headSha` before presenting the `userReadiness` gate. Add no confirm: the
`/axon:review` invocation already authorized this exact step.

Before running the suite, fire `policy check --when verify.before:run --changed "<task
fileScope>"`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when verify.before:run --changed "<task-file-scope>"
```

A `block` **stops** the review and records no evidence at all — being inside
review is not a way around that gate. Record with the state CLI, `--status PASS` in capitals:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN record --kind verify --status PASS --checks test,lint,build
```

Then record review evidence as described below. The path **with** Critical/Important findings
keeps today's behaviour: preview the fixes, run no suite. Running a suite on a branch that is
certainly about to change is wasted time — and the resulting evidence would go stale on the
very next commit anyway.

When review is clean, record review evidence and transition only after `userReadiness` is approved —
**in this command, always by the owner, manually**. There is **no `beforeShip` approval** anymore:
`review → ship` is gated by fresh `review` + `verify` evidence plus a fresh `userReadiness` approval
in the engine. A task approval mode, loop mode, or rule with `mode=auto` must not auto-approve this
gate.

The engine deliberately does **not** enforce who records it — `approval --gate userReadiness` accepts
any `--by`, checking only `step=review` and fresh evidence. So this rule is a contract, not a
guardrail: recording it as some non-human actor to skip the question is a violation even though the
CLI will let it through. The single sanctioned exception is below.

**The one exception** is `/axon:orchestrate --until review|ship` in a project where the rule scope
`execution.autoReadiness` is `on`. Turning that rule on is itself a one-time high-impact
confirmation, which is what supplies the standing authorization
(`axon:interaction-contract` § *"A project-local rule confirmation may grant standing authorization
for its exact declared future executions"*). It is narrow and self-expiring: the approval carries
`headSha`/`baseSha`/`executionScope`, so any later commit or base move invalidates it, and the
verdict must be free of Critical findings. Everywhere else — this command, `--loop`, every approval
mode — the gate stays manual.

If the user rejects readiness, record the rejection as a `source=user-readiness` user finding, transition
`review → executing`, fix through the normal path, verify, and re-review before presenting
readiness again. Steps:

1. Record review evidence on the task branch HEAD:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN record --kind review --status PASS
   ```

   Persist the `review_ready` checkpoint before presenting `userReadiness`:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind review_ready --artifacts .planning/tasks/TASK-NNN/summary.md --pending-decision '{"kind":"userReadiness"}'
   ```

2. Present the manual user-readiness gate after both review and verify evidence are fresh. Approval
   records

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . approval TASK-NNN --gate userReadiness --decision approved --by user
   ```

   Rejection records `--decision rejected --note "<requested changes>"` and routes back to execute.

   **2b. Ask `userReadiness` and the exact ship choice in one question** so one human answer both closes
   readiness and authorizes the ship — the user who already said "ship it" is never asked again.
   Before asking, read `policy enforce --scope ship.level --candidates L0,L1,L2,L3`. When it returns
   `lock` or `default`, offer, recommended first:
   - **"Sẵn sàng + ship `<level>` → `<target>` (bump theo đề xuất, `<MR + auto-merge | merge | …>`)"**
     — selecting it records the approval above, transitions `review → ship` (step 3), and dispatches
     `/axon:ship TASK-NNN` per `axon:interaction-contract` § *Select-to-dispatch after any returned
     choice*, carrying the **carried ship choice** `{outcome, level, targetBranch,
     bump: "recommended"}` exactly as shown. Skip step 4's menu.
   - **"Sẵn sàng, chưa ship"** — records the approval and transitions; step 4 as usual.
   - **"Chưa — cần sửa"** — the rejection path above.

   Bump/effects are not computed here: `policy propose` requires `step=ship`, and an inline task's
   head changes at `ship materialize-inline`, so ship resolves them itself and decides whether the
   "theo đề xuất" answer covers them. No resolvable level (`none`/`filter`) → ask the plain
   readiness question. The question is still asked of the human; this never auto-approves
   `userReadiness`.
3. Transition `review → ship`

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . transition TASK-NNN --to ship
   ```

   The engine refuses
   if review, verify, base, or `userReadiness` evidence is stale/missing (it emits a structured
   `{"error":"stale_evidence","stale":[...]}` payload). If it refuses, route to the stale step:
   `verify` stale → run `/axon:verify`; `userReadiness` stale → ask the manual readiness question
   again; `base` stale → the default branch moved, follow **Rebuild base** above and obtain its
   mandatory high-impact confirmation before rebase/merge, then re-run review+verify.
   `crossRepo` stale (TASK-193 — an explicit `|contract` cross-repo peer, see
   `docs/vi/04-task-management.md` § affectedRepos) → the reason names the peer and code, but
   NOT what specifically is wrong with it (a known gap, tracked for TASK-194): an unreadable
   peer repairs via `axon:setup`/doctor on that repo; a peer whose review/verify evidence is
   stale needs a fresh `/axon:review`/`/axon:verify` run **in that peer repo** (check its own
   `evidence TASK-NNN status` for the real reason — a wrong branch checked out or a pruned
   worktree needs restoring, not another review pass). `update TASK-NNN --link-to` upserts
   a back-ref by `(repo, taskId)`; remove a wrong or permanently dead one (including a `|contract`
   link) with `update TASK-NNN --unlink "<repo>|<taskId>"`, then re-add the right link. No override flag exists for any of this — `evidence TASK-NNN status` on this
   task does not yet surface `crossRepo` at all (only `transition --to ship` enforces it
   today), so do not trust a `fresh: true` from that probe once a `|contract` link is present.
   After recording review evidence, fire `policy check --when review.after:verdict` (advisory).
   Skip this call when `"review.after:verdict"` is absent from `policyEvents`. This applies to
   `after:` events only — the `verify.before:run` call this command fires on its clean path (see
   above) always runs; `policyEvents` never governs a `before:` check.
4. Update summary and end with the interaction-contract next-action menu. Primary next lifecycle
   action: `/axon:ship TASK-NNN`.
