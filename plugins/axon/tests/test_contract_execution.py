"""Static contract checks for command/skill markdown and the marketplace manifest.

The Python engine suite exercises task_state.py but cannot catch contract drift in
the markdown that drives the commands: a duplicated approval gate, a broken
install path, an execution-mode mismatch, or a command re-introducing an
interactive skill into the autonomous path. These string-level invariants encode
exactly the regressions reviewers kept finding.
"""

import json
import importlib.util
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import unicodedata

ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = ROOT.parents[1]  # marketplace root (contains .claude-plugin/)
TASK_STATE_SCRIPT = ROOT / "scripts" / "task_state.py"
sys.path.insert(0, str(TASK_STATE_SCRIPT.parent))
task_state_spec = importlib.util.spec_from_file_location("task_state_contracts", TASK_STATE_SCRIPT)
task_state = importlib.util.module_from_spec(task_state_spec)
assert task_state_spec.loader
task_state_spec.loader.exec_module(task_state)


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def flat(text: str) -> str:
    """Gộp mọi khoảng trắng về một dấu cách.

    Assert nào cần bắt một CÂU nằm vắt qua hai dòng thì so trên bản này. Ghim
    nguyên xuống dòng và thụt đầu dòng vào assert biến việc reflow một đoạn văn
    thành suite đỏ, trong khi hợp đồng nó canh không hề đổi.
    """
    return " ".join(text.split())


def markdown_cell_count(line: str) -> int:
    """Count table cells, ignoring escaped pipes and pipes inside code spans."""
    pipes = 0
    escaped = False
    in_code = False
    for char in line:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == "`":
            in_code = not in_code
        elif char == "|" and not in_code:
            pipes += 1
    return max(0, pipes - 1)


def text_width(value: str) -> int:
    return sum(
        0 if unicodedata.combining(char)
        else 2 if unicodedata.east_asian_width(char) in {"W", "F"}
        else 1
        for char in value
    )


class ExecutionModeContract(unittest.TestCase):
    def test_subagent_helper_returns_without_finishing_directives(self):
        body = flat(read("skills/subagent-driven-development/SKILL.md"))
        self.assertNotIn("axon:finishing-a-development-branch", body)
        self.assertIn('"Return to executing-tasks at review" [shape=box', body)
        self.assertIn('-> "Return to executing-tasks at review";', body)
        self.assertNotIn("- Proceed with unfixed issues", body)
        self.assertNotIn("- Move to next task while the review has open Critical/Important issues", body)
        self.assertIn("except ledgered Important findings on mechanical economy items", body)
        self.assertNotIn("Dispatch fix subagents for Critical and Important findings.", body)
        self.assertNotIn('"Dispatch fix subagent for Critical/Important findings"', body)
        self.assertIn("Dispatch fixes required by Ceremony by Budget", body)
        orchestration = flat(read("commands/orchestrate.md"))
        self.assertNotIn("the whole-branch review already ran inside execute", orchestration)

    def test_inline_helper_preserves_mode_and_returns_to_caller(self):
        body = flat(read("skills/executing-plans/SKILL.md"))
        self.assertIn("Never switch the caller-resolved mode", body)
        self.assertNotIn("If subagents are available, use", body)
        self.assertNotIn("Use axon:finishing-a-development-branch", body)
        self.assertIn("independent final whole-task review", body)
        self.assertIn("return to `axon:executing-tasks`", body)

    def test_inline_budget_has_quality_floor_and_conservative_fallback(self):
        body = flat(read("skills/executing-plans/SKILL.md"))
        for marker in ("`economy`", "`balanced`", "`quality`", "spec compliance",
                       "code quality", "Critical and Important", "concurrency",
                       "security/auth", "integration", "unsure", "deferred findings",
                       "inherited model", "no empirical quality parity", "unchanged retries"):
            self.assertIn(marker, body, marker)
        self.assertIn("agent instructions, not engine-enforced", body)

    def test_orchestrate_runs_bounded_always(self):
        body = read("commands/orchestrate.md")
        self.assertIn("runMode=bounded", body)
        self.assertIn("leaseOwner=caller", body)

    def test_executing_tasks_takes_explicit_runmode_and_leaseowner(self):
        body = read("skills/executing-tasks/SKILL.md")
        self.assertIn("runMode", body)
        self.assertIn("leaseOwner", body)

    def test_executing_tasks_does_not_retransition_a_resumed_task(self):
        body = read("skills/executing-tasks/SKILL.md")
        self.assertIn("Transition only tasks at", body)
        self.assertIn("already at `executing`", body)
        self.assertIn("executing → executing", body)

CLOUD_KIND = {"explore": "explore", "discuss": "explore", "plan": "explore",
              "work": "write", "do": "write", "quick": "write", "debug": "write"}


class ExecuteModeChoiceContract(unittest.TestCase):
    def test_single_task_mode_is_decided_not_asked(self):
        # Mode is "who writes", which costs the user nothing to have decided for
        # them. Asking it every run was the prompt this task removes.
        body = read("commands/execute.md")
        self.assertIn("single-task interactive", body)
        self.assertIn("**do not ask.**", body)
        self.assertIn("No mode menu is ever shown", body)
        self.assertIn("state the reason in one line", body)

    def test_dispatch_needs_no_second_confirm(self):
        body = read("commands/execute.md")
        self.assertIn("authorizes that dispatch", body)
        self.assertIn("No mode menu is shown", body)
        self.assertIn("preview is informational", body)
        self.assertNotIn("mode choice is separate from execute confirmation", body)

    def test_explicit_multi_task_and_autonomous_paths_are_listed(self):
        body = read("commands/execute.md")
        for marker in (
            "explicit `--inline`",
            "explicit `--parallel N`",
            "multiple tasks",
            "`--ready`",
            "`--autonomous`",
        ):
            self.assertIn(marker, body)
        self.assertIn("Never run multiple tasks inline", flat(body))

    def test_placement_comes_from_the_engine_not_from_the_mode(self):
        # The 1-1 map (inline -> default-branch) is only a default now: `inline`
        # in a worktree is legitimate, so placement must be read, not derived.
        body = read("commands/execute.md")
        self.assertIn("execution-guard --mode single --task TASK-NNN --json", body)
        self.assertIn("**Always pass `--task`**", body)
        self.assertIn("Mode is not placement", body)
        self.assertIn('`placement="default-branch"`', body)
        self.assertIn('`placement="worktree"`', body)
        self.assertIn("never ask the user to choose", flat(body))

    def test_unowned_dirt_is_triaged_before_the_worktree_degrade(self):
        # TASK-329: the agent judges unattached dirty files and attaches the
        # task's own before the lease pins a worktree; the old hint is gone.
        for path in ("commands/execute.md", "commands/debug.md"):
            body = flat(read(path))
            self.assertIn('`reasonCode="unowned-dirty"`', body, path)
            self.assertIn("**Relevance triage**", body, path)
            self.assertIn("`related`, `unrelated`, or `unsure`", body, path)
            self.assertIn("update TASK-NNN --attach", body, path)
            self.assertIn("`foreignOwned`", body, path)
            self.assertIn("before acquiring the lease", body, path)
            self.assertIn("`unattachable`", body, path)
            self.assertNotIn("hint: if these files belong", body, path)
            self.assertNotIn("one hint line", body, path)
            self.assertNotIn("unowned hint", body, path)
        skill = flat(read("skills/executing-tasks/SKILL.md"))
        self.assertIn("**Relevance triage**", skill)
        self.assertNotIn("hint: if these files belong", skill)
        self.assertNotIn("one hint line", skill)
        for path in ("commands/do.md", "commands/orchestrate.md"):
            body = flat(read(path))
            self.assertIn('`reasonCode="unowned-dirty"`', body, path)
            self.assertIn("**Relevance triage**", body, path)

    def test_executing_tasks_takes_placement_and_always_spells_out_scope(self):
        body = read("skills/executing-tasks/SKILL.md")
        self.assertIn("already-resolved placement", body)
        self.assertIn("Never omit `--scope`", body)
        self.assertIn("`inline` + `worktree` is", body)
        self.assertIn("never asks about placement", body)

    def test_every_task_entry_point_actually_calls_the_guard(self):
        # `executing-tasks` step 4 hands the dirty-tree/overlap question to the
        # caller and explicitly does not re-derive it. So a command that reaches
        # that skill without calling the guard runs with NO overlap check --
        # which is what `/do` and `/orchestrate` did while the skill still
        # claimed they called it. Assert the call sites, not the prose.
        for command in ("commands/execute.md", "commands/do.md",
                        "commands/orchestrate.md", "commands/review.md",
                        "commands/debug.md"):
            with self.subTest(command=command):
                self.assertIn("execution-guard --mode single --task",
                              read(command))

    def test_every_lease_acquiring_command_spells_out_scope(self):
        # Same regression, one step later: a caller that resolves the placement
        # and then acquires without `--scope` lets the engine pick by fallback
        # and write its pick onto `workspace.executionScope`. Assert the scope on
        # the acquire line itself -- a bare `--scope` anywhere in the file is
        # satisfied by an unrelated `journal add --scope`, which is why this test
        # used to pass on a file that had no scoped acquire at all.
        for command in ("commands/orchestrate.md", "commands/review.md",
                        "commands/debug.md"):
            with self.subTest(command=command):
                # Flatten first: these acquires wrap across lines, so a
                # line-scoped search reports a false positive on a file that is
                # actually correct. Look for `--scope` in the window right after
                # each `acquire` instead -- close enough to belong to that
                # command, tight enough that an unrelated `journal add --scope`
                # elsewhere in the file cannot satisfy it.
                body = flat(read(command))
                # Anchor on the command shape (`acquire --holder`), not the word:
                # prose like "before the lease is acquired" is not an invocation
                # and must not be audited as one.
                spots = [i for i in range(len(body))
                         if body.startswith("acquire --holder", i)]
                self.assertTrue(spots, f"{command} acquires no lease")
                for spot in spots:
                    # Bound the window at the backtick that closes the command
                    # span, not at a character count: a fixed window is satisfied
                    # by the very prose that explains the rule ("Never omit
                    # `--scope`" sits ~100 chars past the acquire), so deleting
                    # the real flag left the assertion green.
                    end = body.find("`", spot)
                    span = body[spot:end if end != -1 else spot + 160]
                    self.assertIn(
                        "--scope", span,
                        f"{command} acquires a lease without an explicit --scope")

    def test_debug_honours_the_placement_it_records(self):
        # Recording a placement is not obeying it. `/debug` resolves the guard and
        # persists `--scope`, but if it never says what to DO with `worktree` the
        # agent keeps editing the main checkout -- and the engine now believes the
        # task lives somewhere it does not, which is the whole failure the guard
        # call was added to prevent.
        body = flat(read("commands/debug.md"))
        self.assertIn('placement="default-branch"', body)
        # Assert the directive, not the token: a mutant that invokes the worktree
        # skill and then says "but keep debugging in the main checkout" keeps
        # every literal while inverting the instruction, so presence checks alone
        # stay green on the exact regression this test is named for.
        spot = body.find('placement="worktree"')
        self.assertNotEqual(spot, -1, "debug.md never names the worktree placement")
        window = body[spot:spot + 700]
        self.assertIn("axon:using-git-worktrees", window)
        self.assertIn("inside that worktree", window)

    def test_debug_is_not_exempt_from_the_placement_guard(self):
        # `/debug` takes or creates a real task with a fileScope and a lease, so
        # the skill must not file it beside `/quick` as "creates no task". That
        # sentence was the written justification for a scope-less acquire, which
        # tier 0 then hands back to every later command as gospel -- stranding a
        # debug fix in the main checkout while the next fix round runs in a
        # worktree cut from the default branch.
        skill = flat(read("skills/executing-tasks/SKILL.md"))
        self.assertNotIn("`/quick` and `/debug` edit directly", skill)
        self.assertIn("`/debug` is **not** in that category", skill)

    def test_a_resuming_overlap_must_be_surfaced_not_swallowed(self):
        # After `resuming` the ladder stops on nothing, so the caller's warning
        # is the last line of defence before `ship materialize-inline` sweeps
        # another flow's edits onto this task's branch.
        skill = flat(read("skills/executing-tasks/SKILL.md"))
        self.assertIn("after `resuming` it stops on **nothing**", skill)
        for command in ("commands/execute.md", "commands/orchestrate.md",
                        "commands/review.md", "commands/do.md",
                        # `/debug` drives a task too, and it is the one entry
                        # point that never reaches `executing-tasks`, so the
                        # skill's copy of this rule cannot cover it.
                        "commands/debug.md"):
            with self.subTest(command=command):
                body = flat(read(command))
                self.assertIn("overlap", body)
                # Anchor the warning to what it is about, not to a phrase: three
                # of these four files already contained a bare "say so" in
                # unrelated prose, so the assertion was green on the very
                # revision that lacked the warning. Require one "say so" whose
                # neighbourhood is actually the resuming-overlap case.
                warned = False
                for spot in range(len(body)):
                    if not body.startswith("say so", spot):
                        continue
                    window = body[max(0, spot - 500):spot + 500]
                    if "overlap" in window and "resum" in window:
                        warned = True
                        break
                self.assertTrue(
                    warned,
                    f"{command} never tells the caller to warn on a resuming overlap")

    def test_orchestrate_acquires_its_lease_with_an_explicit_scope(self):
        # `leaseOwner=caller` means this command acquires the lease itself, so
        # "Never omit `--scope`" binds it too. Without it the engine picks a
        # scope by fallback and writes it onto `workspace.executionScope`.
        body = read("commands/orchestrate.md")
        self.assertIn("--scope <resolved-placement>", body)

    def test_placement_ladder_documents_the_already_started_rung(self):
        # The rung that keeps a started task where it is. Losing it turns
        # `lease acquire` into an unguarded `mode switch --to inline`.
        skill = read("skills/executing-tasks/SKILL.md")
        self.assertIn("resuming:true", flat(skill))
        self.assertIn("the task already started", flat(skill).lower())

    def test_overlap_stop_never_tells_the_user_to_commit(self):
        # Committing on the default branch is exactly what trips
        # `default_branch_code_commit_detected`, so the stop message for an
        # overlap must not recommend it.
        body = flat(read("commands/execute.md"))
        self.assertNotIn("Ask the user to commit or stash", body)
        self.assertIn("do not tell them to commit", body.lower())

    def test_executing_tasks_forbids_code_commits_on_the_default_branch(self):
        body = read("skills/executing-tasks/SKILL.md")
        self.assertIn("Never commit code on the default branch", body)
        self.assertIn("ship materialize-inline", body)
        self.assertIn("default_branch_code_commit_detected", body)

    def test_capability_fallback_is_bounded(self):
        body = read("commands/execute.md")
        self.assertIn("host cannot dispatch subagents", body)
        self.assertIn("select Inline", body)
        self.assertIn("never run multiple tasks inline", body)

    def test_capability_loss_after_choice_is_a_hard_stop(self):
        body = read("commands/execute.md")
        self.assertIn("capability disappears before dispatch", body)
        self.assertIn("availability error", body)
        self.assertIn("do not silently switch to Inline", body)

    def test_multi_task_without_callable_subagent_stops(self):
        body = read("commands/execute.md")
        self.assertIn("multi-task execution has no callable subagent capability", body)
        self.assertIn("use a supported host or execute tasks separately", body)

    def test_execute_cloud_mode_resolves_through_cloud_get_and_route(self):
        # TASK-352 + TASK-353. Anchored sentences, not bare mentions: a stray `--cloud`
        # in prose must not satisfy the contract.
        body = flat(read("commands/execute.md"))
        self.assertIn("explicit `--cloud`", body)
        # The host id is passed by the agent, never guessed; both calls carry it.
        self.assertIn("`cloud get --host <id> --json`", body)
        self.assertIn("`cloud_launch.py route --host <id>`", body)
        self.assertIn("never guess it from the environment", body)
        # off / prefer / only, with the consent pointing at the new front door.
        self.assertIn("mode `off`", body)
        self.assertIn("mode `prefer`", body)
        self.assertIn("mode `only`", body)
        self.assertIn("`/axon:cloud set prefer`", body)
        self.assertIn("consent to upload", body)
        self.assertNotIn("`execute.cloud` is `enabled`", body)
        self.assertNotIn("--candidates enabled,disabled", body)
        self.assertIn("re-run `route` whenever the resolved mode is `cloud`", body)
        # Review H1: a cloud that arrived through a lock or default still needs consent.
        self.assertIn("A resolved `cloud` that came from a lock or default runs `route` with `--cloud`", body)
        # Review M4: failures and flag mapping are stated, not left to inference.
        self.assertIn("If `cloud get` or `route` fails, stop with its error", body)
        self.assertIn("`--parallel N` counts as `--inline`", body)
        self.assertIn("[--cloud] [--inline]", body)
        # Review N2: exit 2 is a decided stop with JSON; a usage error exits 3.
        self.assertIn("`route` exits 2 only for a decided `stop`", body)
        self.assertIn("cloud mode is not available on this host", body)
        self.assertIn("never fall back to Inline", body)
        # Only means mandatory: no silent local fallback; prefer falls back and says why.
        self.assertIn("never silently runs locally", body)
        self.assertIn("`prefer` falls back to local and says why", body)
        self.assertIn("cloud skipped on request", body)
        self.assertIn("`--inline`/`--parallel N` stops", body)
        self.assertIn("except under mode `only`", body)
        self.assertIn("cloud runs one task at a time", body)
        # Review G5: flags that normally select the parallel path must not skip cloud.
        self.assertIn("`--ready` and `--autonomous` do not skip cloud", body)

    def test_orchestrate_follows_the_cloud_only_rule_without_copying_it(self):
        body = flat(read("commands/orchestrate.md"))
        self.assertIn("`--cloud`", body)
        self.assertIn("under mode `only` the step is cloud-only", body)
        self.assertIn("never continues locally", body)
        self.assertIn("`cloud get --host <id> --json`", body)
        self.assertIn("commands/execute.md", body)
        self.assertNotIn("`execute.cloud` is `enabled`", body)

    def test_cloud_command_only_configures_and_confirms_the_upload_consent(self):
        body = flat(read("commands/cloud.md"))
        self.assertIn("`axon:lean-core`", body)
        self.assertIn("never runs work", body)
        self.assertIn("consent to upload", body)
        self.assertIn("one explicit confirmation", body)
        self.assertIn("`--host <id>`", body)
        self.assertIn("project `execute.cloud.<host>`", body)
        self.assertIn("globalRuleScopes", body)
        # Review L4: how to opt the cloud scopes in on a machine with an explicit list.
        self.assertIn('"execute.cloud", "execute.cloud.claude"', body)
        # Review C1: set/unset replace every lock on the scope, whatever its id.
        self.assertIn("replace every lock rule on the scope, whatever its id", body)
        self.assertIn("cloud unset --field mode --global", body)
        # Review N1/N3: a project forbid/default decides too; the list example extends yours.
        self.assertIn("a `forbid` or `default` rule in the project also ends the lookup as `off`", body)
        self.assertIn("add these to your existing list", body)
        self.assertIn("`off`, `unset`, model and effort need no confirmation", body)

    def test_cloud_docs_name_the_matrix_and_the_split(self):
        body = flat(read("commands/cloud.md"))
        self.assertIn("--all-hosts", body)
        self.assertIn("cloud set --field mode --value prefer", body)
        self.assertIn("cloud set --field mode --value only --host claude", body)
        for rel in ("skills/lean-core/references/policy-scopes.md",
                    "skills/interaction-contract/references/policy-enforcement.md"):
            self.assertIn("--all-hosts", read(rel), rel)
        for rel in ("docs/vi/05-commands.md", "docs/vi/12-rules-engine.md"):
            self.assertIn("--all-hosts", (REPO_ROOT / rel).read_text(encoding="utf-8"), rel)

    def test_executing_tasks_cloud_branch_keeps_local_in_control(self):
        body = flat(read("skills/executing-tasks/SKILL.md"))
        self.assertIn("**Cloud dispatch.**", body)
        self.assertIn("cloud claims are not evidence", body)
        self.assertIn("re-run the task's verify commands locally", body)
        self.assertIn("under `only` a fresh cloud `verify` session", body)
        self.assertIn("lease heartbeat", body)
        self.assertIn("never run the task locally in its place", body)
        self.assertIn("\"executed by\" entry", body)
        body = flat(read("skills/cloud-dispatch/SKILL.md"))
        # The Terminal fallback detail lives in Rung 3 of the reference.
        terminal = flat(read("skills/cloud-dispatch/references/channel-ladder.md"))
        self.assertIn("CLOUD-PROOF", body)
        self.assertIn("proof_of_cloud", body)
        self.assertIn("scope_violations", body)
        # TASK-355 (VERIFIED on a real run): how the result is read back and what a long
        # run needs, each as an anchored sentence.
        self.assertIn("A heartbeat repeats the `--ttl` used at acquire", body)
        self.assertIn("Set the tab to 400 columns and 200 rows", terminal)
        self.assertIn("`get contents of selected tab`, never `history`", terminal)
        self.assertIn("`cloud_launch.py extract-patch --file <file>`", body)
        self.assertIn("exit 2 means the text is wrapped or truncated", terminal)
        self.assertIn("exit 4 means it is not a patch", terminal)
        self.assertIn("Never apply a patch repaired by hand", body)
        self.assertIn("`git apply --check` on the patch before applying it", body)
        # Review H2 / M1 / M2 / L7.
        self.assertIn("`cloud_launch.py verify-applied --patch <file>`", body)
        self.assertIn("never address a window by its position", terminal)
        self.assertIn("never send it text again", terminal)
        self.assertIn("at most twice", terminal)
        self.assertIn("fall back to the `manual` return path", terminal)
        self.assertIn("private scratch file outside the repository", terminal)
        self.assertIn("never close any other window", terminal)
        self.assertIn("the cloud never touches `.planning`", body)
        # Review F7: the scope check happens on the patch, before anything is applied.
        self.assertIn("`git apply --numstat`", body)
        self.assertIn("before applying it", body)
        # TASK-357: model and effort reach the cloud as launch flags, not follow-ups.
        self.assertIn("`--model`", body)
        self.assertIn("`--effort`", body)
        # Review G8: the brief file is deleted by the launcher, not left in /tmp.
        self.assertIn("`--delete-brief`", body)

    def test_cloud_dispatch_loop_has_no_user_prompt_and_states_limits(self):
        # TASK-360: the loop runs inside the package and states its limits.
        body = flat(read("skills/cloud-dispatch/SKILL.md"))
        for needle in ("No question to the user between launch, wait, check, fetch and accept",
                       "the browser page read, saved to a file and parsed by `cloud_launch.py check --page-file <file>`",
                       "The headless read never happens on a running write session",
                       "Stop on a GitHub-origin repo",
                       "`--unidiff-zero`",
                       "`affected` runs locally only"):
            self.assertIn(needle, body, needle)
        ladder = flat(read("skills/cloud-dispatch/references/channel-ladder.md"))
        for needle in ("`.claude/worktrees`", "git apply --unidiff-zero", "git format-patch -1 -U0 --stdout",
                       "about 50 KB", "never a new one", "cloud_launch.py fetch-result"):
            self.assertIn(needle, ladder, needle)

    def test_cloud_dispatch_skill_owns_the_dispatch_steps(self):
        body = flat(read("skills/cloud-dispatch/SKILL.md"))
        for needle in ("## Gate", "## Dispatch", "route --host", "CLOUD-PROOF", "proof_of_cloud",
                       "scope_violations", "A heartbeat repeats the `--ttl` used at acquire",
                       "`cloud_launch.py extract-patch --file <file>`",
                       "`cloud_launch.py verify-applied --patch <file>`",
                       "Never apply a patch repaired by hand"):
            self.assertIn(needle, body, needle)
        terminal = flat(read("skills/cloud-dispatch/references/channel-ladder.md"))
        self.assertIn("Set the tab to 400 columns and 200 rows", terminal)
        self.assertIn("never close any other window", terminal)
        local = flat(read("skills/executing-tasks/SKILL.md"))
        self.assertIn("axon:cloud-dispatch", local)
        self.assertNotIn("extract-patch", local)

    def test_cloud_channel_ladder_is_pinned(self):
        # TASK-365: the channel order for checking a cloud run and fetching its result.
        skill = flat(read("skills/cloud-dispatch/SKILL.md"))
        self.assertIn("references/channel-ladder.md", skill)
        step4 = skill[skill.index("4. Fetch the patch"):skill.index("5. Pass the patch's files")]
        self.assertIn("headless", step4)
        self.assertIn("Fallback", step4)
        self.assertIn("Chrome", step4)
        kinds = skill[skill.index("## Kinds"):]
        kinds = kinds[:kinds.index("## ", 3)]
        self.assertNotIn("from the tab", kinds)

        ref = flat(read("skills/cloud-dispatch/references/channel-ladder.md"))
        r1 = "## Rung 1: Chrome page check"
        r2 = "## Rung 2: headless read"
        r3 = "## Rung 3: Terminal window"
        for heading in (r1, r2, r3):
            self.assertEqual(ref.count(heading), 1, heading)
        self.assertLess(ref.index(r1), ref.index(r2))
        self.assertLess(ref.index(r2), ref.index(r3))
        sec1 = ref[ref.index(r1):ref.index(r2)]
        sec2 = ref[ref.index(r2):ref.index(r3)]
        sec3 = ref[ref.index(r3):]
        # TASK-368: the Chrome check gates any headless read of a write session.
        self.assertIn("read-only", sec1)
        self.assertIn("write", sec1)
        self.assertNotIn("--teleport", sec1)
        for needle in ("no headless read of a write session happens until the page shows the run finished",
                       "print the session URL", "deadline", "wait again", "finished"):
            self.assertIn(needle, sec1, needle)
        self.assertIn("headless", sec2)
        self.assertIn("CLOUD-PROOF", sec2)
        self.assertIn("ROUND: <nonce>", sec2)
        self.assertLess(sec2.index("ROUND: <nonce>"), sec2.index("CLOUD-PROOF"))
        for needle in ("NO-MESSAGE", "unknown", "explore", "holds no uncommitted edits"):
            self.assertIn(needle, sec2, needle)
        self.assertIn("no `claude`", sec3)
        self.assertIn("only after the Rung 1 gate says finished", sec3)
        for needle in ("Chrome is never a fetch channel",
                       "never authorizes the next irreversible step",
                       "no `claude` command reports cloud state",
                       "NO-MESSAGE", "ROUND: <nonce>", "unknown",
                       "the wait precedes every read",
                       "destroyed its uncommitted cloud work",
                       "does not generalize", "verify list"):
            self.assertIn(needle, ref, needle)
        self.assertNotIn("## Open item", ref)
        self.assertNotIn("unsettled", ref)

        for rel in ("03-workflows.md", "09-command-flows.md", "12-rules-engine.md"):
            doc = flat((REPO_ROOT / "docs" / "vi" / rel).read_text(encoding="utf-8"))
            self.assertNotIn("chưa được giải quyết", doc, rel)
            self.assertIn("P13", doc, rel)
            ladder = doc[doc.index("channel-ladder.md") - 400:]
            self.assertLess(ladder.index("Chrome"), ladder.index("headless"), rel)

        guide = REPO_ROOT / "AGENTS.md"
        self.assertTrue(guide.is_file(), "AGENTS.md at the repository root")
        text = guide.read_text(encoding="utf-8")
        self.assertIn("local is the manager", text)
        self.assertIn("channel-ladder.md", text)
        self.assertIn("TASK-361", text)
        self.assertNotIn("Until TASK-361 ships", text)
        self.assertIn("plan-review", text)
        self.assertIn("Chrome", text)

    def test_cloud_dispatch_skill_names_purposes(self):
        # TASK-361: the explore purposes and step 6 under `only`.
        body = flat(read("skills/cloud-dispatch/SKILL.md"))
        for needle in ("plan-review", "review", "verify", "research", "## Gate", "## Dispatch",
                       "CLOUD-PROOF", "under `only`, a fresh cloud `verify` session"):
            self.assertIn(needle, body, needle)

    def test_cloud_launch_passes_model_and_effort_at_open(self):
        # TASK-357: `/model` and `/effort` follow-ups applied only after the run.
        body = flat(read("skills/cloud-dispatch/SKILL.md"))
        self.assertIn("--model", body)
        self.assertIn("--effort", body)
        self.assertNotIn("--follow-up", body)
        self.assertNotIn("follow-ups", body)
        terminal = flat(read("skills/cloud-dispatch/references/channel-ladder.md"))
        self.assertIn("never close any other window", terminal)
        self.assertIn("`close window`", terminal)
        self.assertIn("no CLI command archives a cloud session", terminal)
        self.assertNotIn("Ask the user to close", body)
        for rel in ("commands/cloud.md", "skills/lean-core/references/policy-scopes.md",
                    "skills/interaction-contract/references/policy-enforcement.md"):
            doc = flat(read(rel))
            self.assertIn("passed as `--model <name>`", doc, rel)
            self.assertNotIn("sent as `/model", doc, rel)

    def test_executing_tasks_requires_resolved_mode(self):
        body = read("skills/executing-tasks/SKILL.md")
        self.assertIn("already-resolved execution mode", body)
        self.assertIn("must not prompt for execution mode", body)

    def test_guard_warnings_are_shown_and_parked_inline_is_named(self):
        # TASK-334: the guard's advisory `warnings` reach the user on every entry point
        # that prints the placement line.
        execute = flat(read("commands/execute.md"))
        start = execute.index("**Placement rule")
        rule = execute[start:execute.index("**Relevance triage** (shared", start)]
        self.assertIn("print every entry of `warnings`", rule)
        self.assertIn("parked inline", rule)
        for rel in ("commands/debug.md", "skills/executing-tasks/SKILL.md"):
            body = flat(read(rel))
            start = body.index("**Placement rule")
            self.assertIn("every entry of `warnings`", body[start:start + 400], rel)
        orchestrate = flat(read("commands/orchestrate.md"))
        window = orchestrate[orchestrate.index("Print every entry of `warnings`"):][:500]
        self.assertIn("parked inline", window)
        self.assertIn("`mode switch`", window)
        self.assertIn("ship-l3-debt", window)

    def test_orchestrate_does_not_gain_mode_prompt(self):
        body = read("commands/orchestrate.md")
        self.assertIn("runs hands-off by default", body)
        self.assertNotIn("Subagent or Inline", body)

    def test_code_touching_commands_run_the_cloud_gate_and_the_trust_gates_stay_local(self):
        for name, kind in CLOUD_KIND.items():
            body = read(f"commands/{name}.md")
            self.assertIn("axon:cloud-dispatch", body, name)
            self.assertIn(f"kind `{kind}`", body, name)

    def test_review_and_verify_run_the_cloud_gate(self):
        for name in ("review", "verify"):
            body = read(f"commands/{name}.md")
            self.assertIn("`axon:cloud-dispatch` skill", body, name)
            self.assertIn("kind `explore`", body, name)
            self.assertIn("--command " + name, body, name)

    def test_unsupported_flags_are_named_where_they_stop(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import cloud_launch
        for command, flags in cloud_launch.UNSUPPORTED_UNDER_ONLY.items():
            body = " ".join(read(f"commands/{command}.md").split())
            sentence = next(x for x in body.split(". ") if "stop under mode `only`" in x
                            or "stops under mode `only`" in x)
            for flag in flags:
                self.assertIn(f"`--{flag}`", sentence, (command, flag))

    def test_review_cloud_round_contract(self):
        body = " ".join(read("commands/review.md").split())
        for needle in ("--kind explore --purpose review", "accept --kind explore --purpose review",
                       "--findings-out", "--reviewer cloud:<session>", "fresh session",
                       "never a follow-up", "only when the local head still equals the brief's `headSha`",
                       "reuse fresh verdict", "resume saved findings"):
            self.assertIn(needle, body, needle)

    def test_review_clean_path_bypasses_inline_verify_under_only(self):
        body = " ".join(read("commands/review.md").split())
        self.assertIn("Under mode `only` it is the cloud `verify` session", body)
        self.assertIn("--purpose verify", body)
        self.assertIn('--checks "<evidenceChecks>"', body)
        self.assertIn("Under mode `only` skip this local reviewer", body)

    def test_verify_cloud_path_and_changed_stop(self):
        body = " ".join(read("commands/verify.md").split())
        for needle in ("--purpose verify", '--checks "<evidenceChecks>"', "`--changed` stops under mode `only`"):
            self.assertIn(needle, body, needle)

    def test_plan_review_runs_through_the_verb(self):
        for name in ("plan", "orchestrate"):
            body = read(f"commands/{name}.md")
            self.assertIn("--purpose plan-review", body, name)
            self.assertIn("--reviewed-sha", body, name)
        orch = read("commands/orchestrate.md")
        self.assertIn("commands/plan.md", orch)
        self.assertNotIn("axon:cloud-dispatch", orch)

    def test_cloud_dispatch_wait_checks_after_each_slice(self):
        # The wait is a loop of short slices with a check after each, not one budget-long sleep;
        # explore fetches right after launch (the read blocks until the report), never sleeps first.
        skill = flat(read("skills/cloud-dispatch/SKILL.md"))
        step3 = skill[skill.index("3. Wait"):skill.index("4. Fetch the patch")]
        for needle in ("slices of 2 minutes (at most 9 minutes)", "check --page-file", "fetch-result",
                       "Explore never sleeps first", "right after launch",
                       "waitBudgetMinutes", "print the session URL"):
            self.assertIn(needle, step3, needle)
        self.assertNotIn("--minutes <waitBudgetMinutes>", step3)


class DoAuthorizationContract(unittest.TestCase):
    def test_do_consults_project_approval_before_creation(self):
        body = read("commands/do.md")
        self.assertIn("config approval show --json", body)
        self.assertIn("defaultApprovalMode=autonomous", body)

    def test_autonomous_do_uses_invocation_as_delegated_scope_approval(self):
        body = read("commands/do.md")
        self.assertIn("invocation is delegated scope approval", body)
        self.assertIn("beforeExecuteAuthorization=delegated", body)
        self.assertIn("preview for transparency", body)

    def test_non_autonomous_do_combines_scope_and_test_strategy(self):
        body = read("commands/do.md")
        self.assertIn("single combined scope-and-test-strategy choice", body)
        self.assertIn("resolved strategy", body)
        self.assertIn("invocation authorizes the exact clear scope", body)
        self.assertIn("informational preview", body)
        self.assertNotIn("one normal confirm", body)
        self.assertNotIn(
            "scope confirm and the test-strategy choice above were",
            body,
        )

    def test_executing_tasks_recognizes_do_authorization(self):
        body = read("skills/executing-tasks/SKILL.md")
        self.assertIn("`/do` always passes one of these authorization values", body)
        self.assertNotIn(
            "field absent — interactive `/execute`, `/do`",
            body,
        )


class TrackedPlanHandoffContract(unittest.TestCase):
    def test_writing_plans_returns_to_tracked_plan_without_execution_choice(self):
        body = read("skills/writing-plans/SKILL.md")
        self.assertIn("Tracked `/axon:plan` caller", body)
        self.assertIn("return to the command without presenting", body)
        self.assertIn("command owns the one next-action handoff", body)


class PlanSizeContract(unittest.TestCase):
    """Oversized plans were the ones that needed the most review rounds (TASK-248)."""

    def test_writing_plans_states_soft_budget_and_escape(self):
        body = " ".join(read("skills/writing-plans/SKILL.md").split())
        self.assertIn("20 000 bytes", body)
        self.assertIn("## Size justification", body)
        self.assertIn("split the work into sibling tasks", " ".join(body.split()))

    def test_plan_reviewers_check_size(self):
        for rel in ("agents/plan-reviewer.md", "skills/writing-plans/plan-document-reviewer-prompt.md"):
            with self.subTest(rel=rel):
                body = " ".join(read(rel).split())
                self.assertIn("20 000 bytes", body)
                self.assertIn("Size justification", body)
