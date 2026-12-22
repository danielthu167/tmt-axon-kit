---
description: "Verify and finish one reviewed task branch"
argument-hint: "[TASK-NNN]"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before verifying and finishing, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Invoke `axon:task-state`, follow `axon:interaction-contract`, and run canonical
preflight with `--status active --steps ship`:

<!-- axon-call -->
```text
<literal-axon-root>/scripts/axon-state.cmd --repo . preflight --host <host-id> TASK-NNN --context <session> --status active --steps ship --include evidence,crossRepo
```

Cloud: read `cloud` from this payload. When `mode` is not `off`, the start line says `cloud <mode> (<source label>)` and "all of ship runs local"; print a non-null `warning` always.

If state is uninitialized, ask whether to initialize and rerun
preflight after setup. An explicit ID wins. Without an ID, show this session's compatible focus task;
otherwise use the sole compatible task directly or require selection from multiple candidates.
A preflight `resolution=incompatible` **stops here** — see `axon:task-state` § *Mandatory command
preflight*, step 3: this session's own focus does not satisfy the guard, so report it and ask; never
fall through to `compatibleTasks`, which holds another session's task. List
`crossRepo.downstreamPeers` at start as information only (never a blocker). Show
any lease/run and refuse to finish a task owned by another live session. Require `step=ship`.
For rule handling, call only `policy propose`, `policy check`, or `policy enforce`. Consume the
AXON CLI result directly; do not inspect external rules or reimplement policy logic in this command.
If the structured preflight task has `waitingOn=external-inline-merge`, or a workspace payload
returns `nextCommand=/axon:task show TASK-NNN`, stop and surface that safe route. It identifies an
externally untracked inline merge without complete AXON ship proof, or (from a workspace payload)
a broken workspace the ship step cannot repair. Do not retry verify, execute,
or ship; do not suggest reset or mode switching. The engine remains fail-closed.

No-duplicate-confirm: a satisfied task selection or ship-level choice (or an explicit flag
standing in for it) authorizes this exact step; do not re-ask the same go-ahead again later in
this command or in any skill it invokes.

1. **Trust fresh evidence — do not re-run the full suite blindly.** Read freshness from the
   preflight payload's `evidence` block (`evidence.review` / `evidence.verify`, each
   `{status, fresh, reason, headSha, baseSha, bindingHash}`; a drifted base shows as
   `fresh:false` with the base reason). No separate evidence read is needed before the first
   mutation. Only when you need the `userReadiness` view as well, the unmarked fallback is:

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN status
   ```

   (The `evidence` verb has no `--json` flag; its output is already JSON.)

   - Fresh → skip the re-verification (review + verify already PASSED on this exact branch HEAD
     and default base). This is the "ít xác nhận" path.
   - Stale → **do not ship.** Route to the stale part and stop: `review`/`verify` stale → run that
     command again. For `base` stale, first understand **soft restamp** (TASK-234): when
     `evidence … status` / `enforce_ship_evidence` runs, the engine may restamp PASS review/verify
     `baseSha` onto the new default tip **without** a human confirm and **without** re-review when
     `old_base..new_base` changed paths are disjoint from the task's non-empty `fileScope`, the
     range is readable, and `dependsOn` is empty. After a successful soft restamp the probe reports
     fresh — continue shipping. If soft restamp does **not** apply (overlap, empty/`**`-only
     unprovable scope, unreadable range, non-empty `dependsOn`), show the task branch, old base,
     new base, and whether the integration candidate will use rebase or merge. That remaining path
     is a mandatory **base-movement confirmation**: ask once for that exact operation **before any
     rebase or merge mutation**. A previous ship choice does not authorize newly observed base
     movement. Only after the returned confirmation may the candidate be rebuilt; then re-run
     review+verify and invoke `/ship` again. The engine also enforces freshness on the `→ ship`
     transition (even under `--force`), so a stale ship is impossible.
     **`crossRepo` is a fifth stale code this status probe does not yet see** (TASK-193):
     neither the payload's `evidence` block nor `evidence TASK-NNN status` sees it — the latter only ever reports `review`/`verify`/`userReadiness`/`base` — a
     `fresh: true` here is not proof a `|contract`-linked task can ship. The `→ ship` transition
     still enforces it and fails closed with `stale: ["crossRepo"]` if it fires; the reason names
     the peer and code but not the exact defect (check that peer's own `evidence TASK-NNN status`).
     Unreadable peer → repair via `axon:setup`/doctor on that repo. Stale peer evidence →
     re-run review/verify **in the peer repo** (a wrong branch or pruned worktree needs
     restoring first, not another review pass). `update TASK-NNN --link-to` upserts by `(repo, taskId)`;
     remove a wrong or permanently dead `|contract` link with
     `update TASK-NNN --unlink "<repo>|<taskId>"`. No override flag exists.
   - For every L2/L3 candidate, resolve the target remote and fetch before ship authorization.
     If that reveals a new base, **fetch, rebuild the integration candidate, review, and verify before**
     presenting the exact ship choice. The base-movement confirmation authorizes only that rebuild;
     it is not the later ship authorization. Enter the resolution phase only when review and verify
     are fresh against the final fetched base. A differing SHA is base movement only when the
     remote is ahead — classify direction per
     `skills/finishing-a-development-branch/references/base-direction.md` before asking for a rebuild.
   **Lối tắt khi MR đã mở.** Nếu preflight trả `waitingOn=external-merge` cho task này, MR/PR đã
   được tạo và đang chờ merge bên ngoài: **bỏ menu chọn ship level và bỏ bước `create-mr`**, đi
   thẳng tới ghi outcome. Xác nhận trạng thái merge ở provider rồi ghi `pr-merged` nếu đã merge,
   hoặc giữ nguyên bản ghi `open-pr` nếu MR còn mở. Đây không phải nới lỏng gate: mọi proof-check
   của `pr-merged` giữ nguyên và engine vẫn fail-closed nếu head, target, hay merge proof lệch.
   Lối tắt này bỏ một câu hỏi mà hệ thống đã biết câu trả lời, không bỏ một quyết định của người dùng.
2. **Materialize inline work before the proposal.** Read the task's `workspace.executionScope`
   from the preflight payload (`requestedTask.executionScope`) — no extra `status TASK-NNN` read.
   If it is `default-branch`, the task executed inline and must be turned into a real branch commit
   **before** step 3 computes its proposal:

   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . ship materialize-inline TASK-NNN --json
   ```

   - `status: "ok"` → the accumulated diff is now committed on the task's own branch
     (`workspace.branch`, unchanged from task creation): one final commit on top of the N
     `TASK-NNN: checkpoint` commits that each `progress` call already wrote there during an inline
     run. That final commit may legitimately be **empty** when the last checkpoint already captured
     the exact same tree — the branch content is still complete, so treat it as success, not as a
     missing commit. `executionScope` is now `primary` (no `.worktrees/TASK-NNN` worktree). **The
     primary checkout stays on the task branch** (clean) through push and `ship create-mr`. After
     create-MR succeeds (and any required host `ship-commit` lands), the engine returns HEAD to
     `project.defaultBranch`. Show the branch name and the commit it created, then continue to
     step 3. Two-phase `primary`: live window = HEAD on task branch + clean; post-shipGate =
     HEAD on `project.defaultBranch` + clean + branch tip matches the gated tip.
   - `error: "no_inline_diff"` (exit 2): no code to commit — do not fabricate a commit. When the
     task legitimately carries no code change (work that lives only in `.planning`, research,
     code already integrated by another route), offer the `no-code` finish (step 6) as the exact
     ship choice — it needs the user's returned choice like any other outcome; otherwise report
     and stop.
   - Any other `block`/non-zero result: **stop**, surface the message, keep `step=ship`. Do not
     hand-edit the working tree or the branch to work around it.
   If `executionScope` is already `worktree` or `primary` (already materialized / worktree-from-start),
   skip this step entirely.

   **Why this precedes authorization.** The step-3 proposal is computed from *committed* history in
   the task's effect repo. An inline task that has not been materialized has no task commit, so the
   proposal would be blind — `changedFiles` empty and `finalTaskHeadSha` equal to the authorized
   base — and its `proposalFingerprint` could never match the one `ship create-mr` recomputes
   afterwards (`repoRoot`, `changedFiles`, and `finalTaskHeadSha` all change at materialization).
   Materializing is **not** an outward action and is exempt from step 3's no-mutation rule: it only
   commits the user's own accumulated diff onto the task's own branch on the primary checkout. It
   never pushes, merges, touches the base branch, or contacts a provider, and nothing about it
   presumes a particular ship level or outcome.
3. **Resolve and authorize the exact ship choice before any mutation.** Perform only read-only
   inspection in this phase:
   - read `workspace.executionScope`, the task branch, environment/worktree ownership, current or
     candidate `project.defaultBranch`, ship config, overlap warnings, and the result of
     `policy enforce --scope ship.level --candidates L0,L1,L2,L3`;

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . policy enforce --scope ship.level --candidates L0,L1,L2,L3
     ```

   - resolve the target base SHA after the fetch/rebuild/review/verify cycle. Call
     `policy propose --when ship.step.before:create-mr --task-id TASK-NNN
     --ship-choice create-mr --ship-level <level>
     --authorized-base-sha <sha> --remote <remote> --target-branch <branch> --json`
     before rendering choices:

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . policy propose --when ship.step.before:create-mr --task-id TASK-NNN --ship-choice create-mr --ship-level <ship-level> --authorized-base-sha <authorized-base-sha> --remote <remote> --target-branch <target-branch> --json
     ```
 This is the **engine-owned read-only proposal** path:
     only `bump-version` and `bump-all` have pure engine proposers, and it **never executes
     project-local effect code**. It computes the task head and changed files rather than trusting
     caller paths, and fingerprints an `authorizationEnvelope` containing the task, head, remote,
     target, authorized base, changed files, ship level/choice, and policy snapshot. It returns the
     exact semver choices plus a recommended `effectDecisions` map. Unsupported effects are
     reported as non-proposable, never sampled by running arbitrary code. Fold the user's selected
     values into the exact action instead of asking during execution;
   - invoke the **resolution phase** of `axon:finishing-a-development-branch` and produce one
     `resolvedShipChoice` containing the exact outcome, optional level `(L0/L1/L2/L3)`, target
     branch, `authorizedBaseSha`, `versionBumpDecision`, `effectDecisions`, Git/network effects,
     cleanup paths, and `authorizationSource`;
   - persist the `ship_choice` checkpoint before prompting the user:
     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . checkpoint TASK-NNN --kind ship_choice --pending-decision '{"kind":"ship_choice"}'
     ```
   - flatten outcome and level into one choice. A live returned choice is itself the exact
     authorization (`authorizationSource=returned-choice`). A locked/default value with no live
     exact choice must show one exact high-impact preview and receive one confirmation
     (`authorizationSource=confirmed-preview`) — **except** the `autonomous-permitted` path below.
     A rule chooses a value only; `mode=auto` alone does not supply user authorization.
   - **Carried ship choice (no second confirm).** When this run was dispatched from `/axon:review`'s
     combined readiness + ship question, the user's selection is a live returned exact choice: set
     `authorizationSource=returned-choice` and show no preview. It holds only when the resolved
     choice equals it — same outcome, level, and target branch (A carried ship choice missing any
     of these fields is a mismatch, never a wildcard). Its `bump: "recommended"` covers the
     `versionBumpDecision` and `effectDecisions` only when the `policy propose` JSON has top-level
     `status: "ok"`, an empty `decisionIssues`, no `results[]` entry with `status`
     `needs-confirmation` or `block`, and a `decision` on every `results[]` entry with
     `proposable: true`. Take the top-level `effectDecisions` (the engine's recommended values,
     whatever the `source`: `configured`, `auto`, or `recommended`) as the choice, since the
     question said "bump theo đề xuất". A `results[]` entry with `proposable: false` and
     `status: "ok"` needs no decision (it runs under its standing authorization at execution time),
     so it does not force a preview. The `authorizedBaseSha` is the base this run resolves after
     step 1's freshness check. The user authorized the target branch, not a SHA. Nothing the
     question did not name may have appeared: base movement or a rebuild, a conflict, stale
     evidence, a new default-branch candidate, a semver/effect decision the predicate above does not
     cover, or `canMerge:false` for L3 auto-merge.
     If the resolution **does not match the carried ship choice**, fall back to `confirmed-preview`
     for the new impact. A direct `/axon:ship` invocation has no carried ship choice and behaves as
     above.
   - **Autonomous-permitted (no confirm).** When the run's approval mode is `autonomous`, the
     resolved choice is L3 with auto-merge, `ship merge-permission TASK-NNN --json` returns
     `canMerge:true`, and every correctness gate is already fresh (review/verify evidence, base
     unchanged, no conflict, `userReadiness`), set `authorizationSource=autonomous-permitted` and
     proceed with **no** human confirm. If any condition is unmet — including a fail-closed
     `canMerge:false` — fall back to `confirmed-preview`. This never applies to `checkpoints`/
     `manual`, to destructive outcomes, or when the base moved / a conflict exists.

   A configured bump or effect choice is **part of the original exact ship choice**. For example,
   render “Finish L3 + minor bump + create MR + auto-merge” as one action, not a ship choice
   followed by another segment/effect question. The preview must include a not-yet-persisted
   default-branch candidate when one is needed. The
   same returned ship choice confirms that candidate and the exact ship action; do not add a
   separate default/outcome/level/merge question. If the user rejects it, stop with **no further
   mutation**. Until a
   valid `resolvedShipChoice` exists there is **no Git or task-state mutation** in this ship run: do
   not persist a default branch, commit, push, rebase, merge, create an MR/PR, remove a worktree, or
   record an outcome. Step 2's `materialize-inline` is the sole exception — it is local-only,
   presumes no ship level or outcome, and has already run by this point. A decline **ends** the run,
   so the recovery route below is a new action the user asked for, not a mutation inside it.

   **Say what step 2 already changed when the user declines.** For a task that was inline, "stop"
   is not "as it was": step 2 has already committed the accumulated diff onto the task branch on the
   primary checkout and flipped `workspace.executionScope` to `primary` (no worktree). HEAD is still
   on the task branch. Nothing is lost and nothing is stuck — say so in one line, and name the
   correct way forward: **re-run `/axon:ship TASK-NNN` whenever ready.** `executionScope` is already
   `primary`, so step 2 is skipped and the task ships from the branch tip it is now on. If the user
   says they want more work first, that needs a step change and a lease: `/axon:execute TASK-NNN`
   guards on `--steps ready,executing` while the declined task sits at `step=ship`, so it resolves
   as `incompatible`. Route the task back in this exact order —
   `transition TASK-NNN --to review`, then `lease TASK-NNN acquire --holder <literal-session>
   --context <literal-session> --scope default-branch` because `transition --to executing` fails
   closed without an active lease (lease stays `--scope default-branch` for the exclusive primary
   checkout; the engine preserves `workspace.executionScope=primary` and must not rewrite it to
   `default-branch`; `primary` is never a `--scope` value — the lease verb rejects it, so a
   `primary` placement always maps to `--scope default-branch`, for tasks adopted by
   `ship work adopt` too), then
   `transition TASK-NNN --to executing`, then `lease TASK-NNN release --holder <literal-session>` so
   the execute run can take its own — and continue on the primary checkout / task branch. No
   `--force` at any hop. If a hop fails and leaves the task at `review`,
   `transition TASK-NNN --to ship` puts it back where the decline left it.

   Do **not** offer `mode switch TASK-NNN --to inline` as the way back here. It copies the diff into
   the main checkout and retires the task branch, or warns when it cannot. A later `materialize-inline`
   then stops at `stale_evidence: userReadiness`, because `enforce_ship_evidence` runs before the branch
   check and the switch does not restamp that approval; refreshing it means routing back through
   `review`, and on a kept branch the retry stops again at `branch_already_exists`. `mode switch --to worktree` is a different path
   (it still creates a real worktree via `_move_inline_diff_to_worktree`) and is not the decline
   recovery. Do not route a declined ship through a mode switch.

   Before resolving the choice, consume the engine's release policy-effect health warnings for
   `ship`, `ship.step.before:create-mr`, and `ship.l3`. Drift from a same-named distributed example
   warns; actual effect execution remains fail-closed through the policy engine. `policy check`
   is execution-time only and must not be used to obtain the pre-authorization proposal.
   When executing generic `ship` release effects for this task (including L0/L2), bind the task:
   `policy check --when ship --task-id TASK-NNN`. The engine validates the task checkout and uses
   it for both payload `repoRoot` and process cwd, while loading trusted effect definitions from
   the control repository. Never substitute an unbound check from the primary checkout.
   If `resolvedShipChoice` authorized a new default-branch candidate, persist that exact candidate
   now, immediately before the first action that needs it. A different candidate or target is new
   impact: stop and resolve again.
4. Show the **default branch target** explicitly before any Git action: print the task branch and
   the target carried by `resolvedShipChoice`. Show the planned Git action clearly.
   Also show active/review/ship tasks whose `fileScope` overlaps the shipping task. This is a
   pre-ship warning and does not replace Git conflict detection; ship remains one task at a time,
   and merge conflicts must be surfaced for user resolution, never auto-resolved.
5. **Execute exactly the carried choice.** Pass `resolvedShipChoice` and its
   `authorizationSource` unchanged to `axon:finishing-a-development-branch`. Do not reopen the
   outcome or level and do not add a generic second confirm. In particular, a returned exact L2
   choice is the merge confirmation and a returned exact L3 choice is the MR/PR-create and
   auto-merge confirmation; neither gets a later generic merge/MR question.

   A project-rule lock selects the ship value only; it is not by itself user authorization for a
   high-impact action. The one exception is the `autonomous-permitted` path (approval mode
   `autonomous` + resolved L3 auto-merge + `ship merge-permission` `canMerge:true` + all correctness
   gates fresh), which skips the human confirm. In every other case — `checkpoints`/`manual`, a
   fail-closed `canMerge:false`, or any unmet gate — `mode=auto` MUST NOT bypass the mandatory exact
   outcome, push, merge, or MR/PR confirmation. Base movement, conflict, and stale-evidence
   hard-stops (steps 1 and this step) and destructive confirms are never skipped, even on the
   autonomous-permitted path. The mandatory manual `userReadiness` gate is enforced before
   `step=ship` and is never bypassed.

   Re-check the base immediately before any rebase or merge. If it moved after
   `resolvedShipChoice` was authorized, stop and show the old base, new base, branch, and operation.
   Because **any later base movement invalidates** the whole exact ship authorization, rebuild, review,
   verify, and resolve again. Do not ask a narrow “continue merge?” question or pull/move the base
   under the old authorization.
   Conflict resolution is likewise new impact and must stop for an exact resolution confirmation.

   Engine `remote-target-moved` (exit 4) means the authorized base ≠ remote tip: **before merge**,
   re-authorize; **after the provider already merged** this task's MR/PR, proceed with
   `ship --outcome pr-merged` (engine still verifies merge proof). Do not treat a post-merge tip
   advance as a fresh pre-merge base-movement confirmation. Read the payload's `direction`:
   `local-ahead` and `diverged` never take the base-movement rebuild path or a rebase onto the remote
   (`skills/finishing-a-development-branch/references/base-direction.md`).

   Then invoke `axon:finishing-a-development-branch`.
   **CRITICAL WARNING FOR AI AGENTS (e.g. Antigravity):** You MUST explicitly load and read the full contents of the `finishing-a-development-branch/SKILL.md` file (using your file reading tool) before proceeding — and any `references/` file it points to for the path you take (L2 stays in the core; e.g. open-PR, effect-drift, merge-proof and post-merge debt are references). Do NOT attempt to guess the ship steps or run `git`/`gh`/`glab` commands based on prior knowledge or summaries.
   The skill file contains the mandatory `ship create-mr` engine subcommand and `shipGate` marker generation that you must run before opening any PR/MR. `ship --outcome open-pr|pr-merged` fails closed without it. If you skip reading the skill file, you will fail the ship process.

   (Summary of the skill's purpose):
   It loads the per-repo ship config, resolves one exact finish-at-a-ship-level
   `(L0/L1/L2/L3)` / open PR / keep / discard choice before mutation, and consumes that same
   authorized choice during execution. It handles version bumping, pushing, local merges (L2), and
   remote MR/PR creation (L3). When the ship creates a version-bump (or metadata) commit,
   record it so a later `/ship` still sees the branch as fresh:
   `<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN ship-commit --pre <literal-pre-bump-sha> --generated <literal-bump-sha>`.
   L3 opens an MR/PR (tool auto-detected from the remote) and auto-merges only if the platform
   allows; otherwise it leaves the MR/PR open. Before **any** MR/PR is created — regardless of ship
   level or option (L3 auto-merge, an open MR/PR, or Option 2 Push-and-Create-PR) — the skill calls
   the engine subcommand `ship create-mr TASK-NNN` instead of hand-running a policy check
   (literal form from `axon:finishing-a-development-branch`):

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . ship create-mr TASK-NNN --ship-level <ship-level> --effect-decisions '<effect-decisions>' --proposal-fingerprint <proposal-fingerprint> --authorized-base-sha <authorized-base-sha> --remote <remote> --target-branch <target-branch> --json
   ```

   Run it from the effect repo the engine will use: the task worktree when
   `executionScope=worktree`, or the primary checkout (task branch HEAD) when
   `executionScope=primary`. The engine resolves that path for bump effects even when
   `--repo` points at the control workspace. That subcommand re-verifies freshness, fires the
   `ship.step.before:create-mr` rule (e.g. the `bump-all` effect for version/date bump), and
   writes a `shipGate` marker. A stderr line `{"status":"notice","code":"skip-stale-auth-out-of-scope",…}`
   is not an error: the ship continues, but relay each result's `message` to the user — it names
   a project-effect re-authorization that is still pending. **The marker is mandatory:**
   `ship --outcome open-pr|pr-merged` fails closed without it, so no host can create an MR that
   bypasses the gate. If `bumpApplied=true`, the effect repo must contain only the exact
   `effectPaths` returned by the engine; stage only those paths (never broad `git add -A`), commit
   them, and record the commit via the same `ship-commit` evidence call. The evidence call binds
   the post-effect tree/head and refreshes the proposal fingerprint before external creation.
6. Record the exact outcome with the state CLI (the engine journals the resulting phase —
   `completed` for merge/pr-merged, `cancelled` for discard):
   - finish **L2** (merged into base) → the finishing skill must record merge-local before worktree cleanup
     with `ship --outcome merge-local`, exactly once. Consume its validated outcome here;
     do not record it again after cleanup.
     Keep the task checkout and branch intact until outcome validation succeeds; the
     engine independently requires the reviewed task head to be the second
     parent of the exact pushed `--no-ff` default-branch merge (or an exact
     authorized no-op), and stores `localMergeProof` before terminalizing
   - immediately after any provider create, before merge/scheduling →
     `ship --outcome open-pr --pr-ref <canonical-url-or-numeric-id>`

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-NNN --outcome open-pr --pr-ref <pr-ref> --json
     ```

   - finish **L3**, MR/PR merged after that open record → `ship --outcome pr-merged`.

     <!-- axon-call -->
     ```text
     <literal-axon-root>/scripts/axon-state.cmd --repo . ship TASK-NNN --outcome pr-merged --json
     ```

     **This call itself fires the post-merge `ship.l3` gate** — no separate step to run. It
     also appends one idempotent note to each open downstream peer task; relay the payload's
     `notifiedPeers` (`repo`, `taskId`, `step`, `nextCommand`) to the user and never advance a
     peer yourself. The key is absent when no peer was notified. If a
     registered `ship.l3` rule cannot complete cleanly, the ship still terminalizes and the
     failure is recorded as `ship-l3-debt` instead of dropped (surfaced by `doctor`, blocking the
     next `ship create-mr` project-wide until `ship-l3-debt retry`/`resolve` clears it) — see
     `skills/finishing-a-development-branch/references/post-merge-debt.md` for the exact CLI.
   - finish **L3**, MR/PR still open → keep the already-recorded `open-pr`
   - finish **L0/L1** (committed/pushed, not integrated into base) → `ship --outcome keep`
   - open PR → immediately record
     `ship --outcome open-pr --pr-ref <canonical-url-or-numeric-id>`
   - keep → `ship --outcome keep`. **Non-terminal:** the task stays at `step=ship` (output shows
     `"terminal": false`); it is not a way to close a task.
   - no code change → `ship --outcome no-code --reason "<why>"` completes the task
     (`result=no-code-change`) with no push, merge, or MR/PR. The engine fails closed unless the
     task has no MR/PR gate, fresh evidence, a clean inline tree / task worktree, and no
     task-branch commit missing from the default branch.
   - discard → the exact destructive ship choice already confirmed it, then
     `ship --outcome discard`
7. Only this command may integrate a task branch into base or discard it.
8. After a successful L1/L2/L3 handoff, consume the engine-owned completion result.
   `completion.integrated` and `completion.localDefaultSync` are separate facts; open MR
   completion stays nonterminal/unmerged. Dirty, occupied, ahead/diverged or unavailable checkouts
   report `cleanupRetryable`; retry with `ship complete TASK-NNN --ship-level <level> --json`,
   no new MR and no release effects rerun. Seeding, opt-out and the standalone/MR-only forms:
   `references/local-default-sync.md`.
   - **L2 (local merge):** the local default already contains the merge → push
     it, then let `ship --outcome merge-local` verify the local/remote target,
     merge parents, task head, and remote identity. No redundant pull runs.
   - **L3 (remote MR/PR merged):** `ship --outcome pr-merged` itself resolves the
     main checkout from Git topology, fetches the marker's exact remote/target,
     returns the clean main checkout to the configured default, fast-forwards it, and proves both SHAs match.
     This shared engine path applies whether execution started inline or in a worktree;
     Claude, Codex, Cursor, Antigravity, Gemini, and Copilot do not implement their own sync.
   - If the main checkout is dirty, occupied, ahead/divergent, unavailable, or cannot fetch/
     fast-forward safely, the provider merge and completed task remain truthful. The same call
     records `ship-l3-debt`, reports the local-sync reason, and blocks the next `ship create-mr`
     until `ship-l3-debt retry` succeeds or the debt is explicitly resolved. Never auto-stash,
     reset, force-update, discard user work, or hand-run a second pull after the engine result.
   - **Open/Pending MR/PR:** If the L3 MR/PR is not yet merged (e.g., remains open, `open-pr`),
     a worktree-from-start task's **worktree** must remain on the feature branch — do NOT clean up
     or exit it. For a task that started inline (`executionScope=primary` after materialize), the
     engine already returned the primary checkout to a clean `project.defaultBranch` after
     create-MR (post-shipGate phase); keep it there while the MR is open — do not park HEAD on the
     task branch for the merge wait.
9. After a **terminal** `merge-local` or `pr-merged` outcome only, refresh the codebase map:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . codebase-map check --task TASK-NNN --json
   ```

   Dispatch one `codebase-mapper` per entry in `areas` (all four when `reason` is `missing`).
   L3 ships resolve the range from the ship-gate marker, L2 from `localMergeProof`.
   Commits recorded as AXON ship effects (`shipGeneratedCommits`, e.g. the version bump)
   are excluded, so a bump alone never re-maps `tech`; dropped paths are listed in
   `generatedOnly`. Empty
   `areas` → skip. After the mappers finish, commit their output through the planning repo:

   <!-- axon-call -->
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . sync --manual --command ship --task TASK-NNN --note "codebase map refresh"
   ```

   The ship outcome is already recorded, so a mapper failure or exit 2 here is reported and
   never changes it.


**Security warnings first:** start the ship result with any open Critical/High security finding
from this task's review, plus any Critical/High line in `.planning/codebase/CONCERNS.md`
`## Security`. Cite each by `path:line` + kind, write `<redacted>` for values, and offer a choice
to create a fix task (`/axon:task new`). This is advisory: it never blocks or changes the ship
outcome.

For an existing `prRef`, verify whether it merged; record `pr-merged` when confirmed — the
post-merge `ship.l3` gate fires automatically as part of that same call, exactly as it does for
an in-run merge (see step 6). End with the interaction-contract next-action menu. Primary next
lifecycle action: `/axon:tasks`.
