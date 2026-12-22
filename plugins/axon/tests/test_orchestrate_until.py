"""TASK-146 — `/axon:orchestrate --until` names finished work, and reaches review/ship.

Doc-contract assertions here are deliberately paired with CLI probes. A table in
`orchestrate.md` claiming `--until ship` works proves nothing on its own; these tests
drive the real engine to show the step names behind that table are actually accepted.
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (  # noqa: E402
    init_temp_repo, install_fake_github_identity, run_cli)

PLUGIN = pathlib.Path(__file__).parents[1]
ORCHESTRATE = PLUGIN / "commands" / "orchestrate.md"
REVIEW = PLUGIN / "commands" / "review.md"
SHIP = PLUGIN / "commands" / "ship.md"
FINISHING = PLUGIN / "skills" / "finishing-a-development-branch" / "SKILL.md"
EXECUTING = PLUGIN / "skills" / "executing-tasks" / "SKILL.md"
CLI = PLUGIN / "scripts" / "task_state.py"


class DocAssertions(unittest.TestCase):
    """assertIn dumps the whole document on failure, which buries the real message.

    `contains` reports the missing phrase only, so a failing doc contract stays
    readable in CI output.
    """

    text = ""

    @staticmethod
    def flat(value):
        """Collapse whitespace so a phrase survives the doc being re-wrapped.

        These are prose contracts. Asserting on exact line breaks makes them fail
        for reflow — a false alarm that trains readers to edit the test instead of
        the doc, which is the opposite of what the guard is for.
        """
        return " ".join(value.split())

    def contains(self, phrase):
        self.assertTrue(self.flat(phrase) in self.flat(self.text),
                        f"missing from doc: {phrase!r}")

    def excludes(self, phrase):
        self.assertFalse(self.flat(phrase) in self.flat(self.text),
                         f"should be gone from doc: {phrase!r}")


def cli(repo, *args):
    """Run the CLI without asserting success, so refusals can be inspected."""
    return subprocess.run(
        [sys.executable, str(CLI), "--repo", str(repo), *args],
        capture_output=True, text=True)


class UntilVocabularyTest(DocAssertions):
    """`--until` values name the work that finished, and old spellings still resolve."""

    def setUp(self):
        self.text = ORCHESTRATE.read_text(encoding="utf-8")

    def test_all_five_values_are_documented_as_rows(self):
        for value in ("spec", "plan", "execute", "review", "ship"):
            self.assertIn(f"| `{value}` |", self.text,
                          f"--until {value} missing from the mapping table")

    def test_table_states_the_step_each_value_parks_at(self):
        # The whole point of the rename: every row must say where the task lands,
        # otherwise the old "step the task ends at" confusion survives the change.
        self.contains("parks at")

    def test_legacy_spellings_are_still_accepted(self):
        self.contains("Old names still work")
        for legacy in ("plan", "ready", "review"):
            self.contains(f"`{legacy}`")

    def test_ambiguous_alias_must_warn_not_resolve_silently(self):
        # `plan` and `review` exist in both vocabularies one step apart. Silently
        # picking a reading is the worst failure mode: it succeeds and is wrong.
        self.contains("Never resolve an")
        self.contains("ambiguous alias silently")

    def test_argument_hint_advertises_the_new_vocabulary(self):
        self.contains("--until spec|plan|execute|review|ship")

    def test_translation_to_engine_step_names_is_spelled_out(self):
        # `plan` and `review` are valid step names AND /orchestrate values with a
        # different meaning, so passing one through unchanged fails silently rather
        # than erroring. The mapping has to be explicit, not left to inference.
        for mapping in ("`--until execute`\nbecomes `run --until review`",
                        "`--until review` becomes `run --until ship`",
                        "`--until ship` becomes\n`run --until done`"):
            normalized = " ".join(mapping.split())
            self.assertIn(normalized, " ".join(self.text.split()),
                          f"missing translation: {normalized}")

    def test_ship_row_names_the_step_it_parks_at(self):
        # An em dash here would leave `--until ship` with nothing to translate to.
        self.contains("| `ship` | task `status=completed` | `done` |")

    def test_completed_milestone_no_longer_claims_orchestrate_never_ships(self):
        self.excludes("which `/orchestrate` never does")

    def test_readiness_is_named_as_the_exception_to_no_more_prompts(self):
        self.assertIn('single exception to "nothing prompts again"', self.text)

    def test_old_cap_at_review_is_gone(self):
        self.excludes("never past `review`")
        self.excludes("It never runs\n`/axon:ship`")


class EngineAcceptsShipBoundsTest(unittest.TestCase):
    """Probe: the step names behind the new `--until` values really are accepted."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = init_temp_repo(self.tmp, "repo")
        install_fake_github_identity(self.repo)
        # Use the id the engine actually minted: the artifact directory is keyed
        # by the canonical id, while the resolver also accepts padded aliases.
        self.task = run_cli(self.repo, "create", "--title", "t",
                            "--preset", "full").strip()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def drive_to_ready(self):
        """A run may only start at ready/executing, so walk gates and artifacts.

        The engine refuses each transition without the artifact that step
        produces, so writing them is part of reaching `ready`, not test scaffolding.
        """
        task_dir = pathlib.Path(self.repo) / ".planning" / "tasks" / self.task
        task_dir.mkdir(parents=True, exist_ok=True)
        for gate, to, artifact in (("scope", "discuss", None),
                                   ("design", None, None),
                                   ("spec", "plan", "spec.md"),
                                   ("plan", "ready", "plan.md")):
            if artifact:
                (task_dir / artifact).write_text("# t\n", encoding="utf-8")
            if gate == "plan":
                # preset=full requires a fresh plan-review record before the
                # `plan` gate (TASK-184); simulate the machine-recorded PASS a
                # real reviewer dispatch would leave.
                run_cli(self.repo, "plan-review", self.task, "record",
                        "--status", "PASS", "--by", "test", "--findings", "0")
            run_cli(self.repo, "approval", self.task, "--gate", gate,
                    "--decision", "approved", "--by", "test")
            if to:
                run_cli(self.repo, "transition", self.task, "--to", to)

    def test_run_until_accepts_ship_and_done(self):
        self.drive_to_ready()
        for step in ("ship", "done"):
            proc = cli(self.repo, "run", self.task, "start", "--until", step)
            self.assertEqual(proc.returncode, 0,
                             f"run --until {step} refused: {proc.stderr}")
            self.assertEqual(json.loads(proc.stdout)["until"], step)
            cli(self.repo, "run", self.task, "stop", "--reason", "test")

    def test_run_until_rejects_a_non_step_word(self):
        self.drive_to_ready()
        # Guards the translation requirement: `/orchestrate` must map its own
        # vocabulary to step names before calling the engine, never pass it through.
        proc = cli(self.repo, "run", self.task, "start", "--until", "execute")
        self.assertNotEqual(proc.returncode, 0,
                            "engine accepted a /orchestrate word as a step name")

    def write_autonomous_until(self, value):
        policy = pathlib.Path(self.repo) / ".planning" / "project" / "policy.json"
        policy.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads(policy.read_text(encoding="utf-8")) if policy.exists() else {}
        data.setdefault("execution", {})["autonomousUntil"] = value
        policy.write_text(json.dumps(data), encoding="utf-8")

    def test_autonomous_until_policy_key_accepts_ship(self):
        # The project-wide fallback for an omitted --until must be able to name
        # the new stop points, or `--until ship` can only ever be per-invocation.
        self.write_autonomous_until("ship")
        proc = cli(self.repo, "validate")
        self.assertEqual(proc.returncode, 0,
                         f"autonomousUntil=ship rejected: {proc.stderr}")

    def test_autonomous_until_policy_key_rejects_a_non_step(self):
        # policy.json is committed and shared, so it is untrusted input: the
        # refusal must happen on the READ path, not only when the CLI writes it.
        self.write_autonomous_until("shipped")
        proc = cli(self.repo, "validate")
        self.assertNotEqual(proc.returncode, 0,
                            "invalid autonomousUntil silently accepted")
        self.assertIn("autonomousUntil", proc.stderr)


class PolicyReadIsCrashSafeTest(unittest.TestCase):
    """`validate` now loads the policy, so its read path must fail cleanly.

    Path.exists() ignores ENOENT/ENOTDIR/EBADF/ELOOP but not EACCES — behind a
    permission-denied ancestor it raises instead of returning False.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = init_temp_repo(self.tmp, "repo")
        self.denied = pathlib.Path(self.repo) / ".planning" / "project"
        self.denied.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.denied.chmod(0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    @unittest.skipIf(hasattr(__import__("os"), "geteuid")
                     and __import__("os").geteuid() == 0,
                     "root traverses regardless of mode")
    def test_denied_policy_dir_reports_instead_of_crashing(self):
        self.denied.chmod(0o000)
        proc = cli(self.repo, "validate")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("cannot read", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr,
                         "permission-denied policy dir crashed instead of reporting")


class ReviewPhaseContractTest(DocAssertions):
    """`--until review` reuses the verdict, loops on Critical, never asks mid-flow."""

    def setUp(self):
        self.text = ORCHESTRATE.read_text(encoding="utf-8")

    def test_does_not_dispatch_a_second_review_on_the_subagent_path(self):
        self.contains("Do not dispatch a second review")

    def test_orchestrate_review_phase_follows_cloud_review_under_only(self):
        self.contains("Under mode `only` the review is the cloud review of `commands/review.md` § Cloud mode (`only`)")

    def test_inline_path_has_no_verdict_to_reuse(self):
        # executing-plans runs no whole-branch review, so "reuse the verdict"
        # would record a PASS for a review that never happened.
        self.contains("runs **no** whole-branch review")
        self.contains("nothing to reuse")
        self.contains("record a PASS for a review that never ran")

    def test_records_review_evidence_uppercase(self):
        self.contains("--kind review --status PASS")

    def test_severity_gate_is_critical_only(self):
        # Without this, a Major-but-not-Critical verdict matches neither branch:
        # not "clean", not "has Critical". Looping on it would mean an unattended
        # run that never terminates on a codebase with any standing nitpick.
        self.contains("The gate is Critical findings only")
        self.contains("never treat \"has findings\" as \"blocked\"")

    def test_readiness_rejection_routes_back_rather_than_blocking(self):
        self.contains("A **rejection** is not a block")

    def test_critical_findings_loop_instead_of_asking(self):
        self.contains("Verdict has Critical findings")
        self.contains("do **not** ask")
        self.contains("run TASK-NNN attempt")

    def test_exhausted_bounds_block_without_asking(self):
        self.contains("block` with the surviving")
        self.contains("still without asking")

    def test_bounds_handed_down_are_the_translated_step(self):
        # A hardcoded until=review here would silently cap every longer run at
        # execute, which is exactly the bug this task exists to remove.
        self.contains("`until=` the **translated** step")

    def test_fix_loop_keeps_the_lease_it_already_holds(self):
        self.contains("fails closed without an active lease")

    def test_fix_loop_re_records_evidence_from_the_new_head(self):
        # A fix commit moves headSha, so last round's PASS is stale by construction.
        self.contains("never carry a previous round's PASS forward")

    def test_readiness_is_gated_on_the_rule(self):
        self.contains("execution.autoReadiness")
        self.contains("--gate userReadiness")

    def test_readiness_question_is_the_only_prompt_allowed(self):
        self.contains("only prompt")


class ShipPhaseContractTest(DocAssertions):
    """`--until ship` finishes the task, without loosening any hard stop."""

    def setUp(self):
        self.text = ORCHESTRATE.read_text(encoding="utf-8")

    def test_version_bump_comes_from_the_engine_proposer(self):
        self.contains("policy propose --when ship.step.before:create-mr")

    def test_uses_the_existing_autonomous_permitted_path(self):
        self.contains("authorizationSource=autonomous-permitted")

    def test_hard_stops_are_still_hard(self):
        for guard in ("canMerge:false", "base movement", "conflict"):
            self.assertIn(guard, self.text)

    def test_run_ends_at_done(self):
        self.contains("status=completed`, `step=done")


class ReadinessExceptionIsNarrowTest(DocAssertions):
    """The readiness carve-out must not leak beyond orchestrate + rule on."""

    def setUp(self):
        self.text = REVIEW.read_text(encoding="utf-8")

    def test_manual_rule_still_stated(self):
        self.contains("must not auto-approve this gate")

    def test_exception_names_orchestrate_and_the_rule(self):
        self.contains("execution.autoReadiness")
        self.contains("/axon:orchestrate --until review|ship")

    def test_exception_is_self_expiring(self):
        self.contains("headSha")

    def test_everywhere_else_stays_manual(self):
        self.contains("the gate stays manual")

    def test_says_the_engine_does_not_enforce_the_actor(self):
        # Anyone reading only the prose would assume the CLI blocks a machine
        # actor. It does not, and a reader who assumes otherwise writes an
        # auto-approve that "works" — so the doc has to say the guard is absent.
        self.contains("does **not** enforce who records it")
        self.contains("accepts\nany `--by`")

    def test_no_stale_manual_only_claim_before_the_exception(self):
        self.excludes("transition only after the owner manually approves")


class ShipL3OnPrMergedTest(DocAssertions):
    """TASK-172: a merged L3 owes the post-merge gate on every route, not just the
    in-run one -- and since TASK-172, this is engine behavior (`cmd_ship` fires it
    itself, gated on `authoritative_merged_to_default`, not on which CLI flow reached
    it), not merely a documented reminder. See `test_ship_l3_gate.py` for the CLI
    probes that drive the real engine through this; the assertions here are only
    about the docs staying in sync with that behavior."""

    def test_ship_command_ties_pr_merged_to_the_gate(self):
        text = SHIP.read_text(encoding="utf-8")
        self.assertIn(
            "This call itself fires the post-merge `ship.l3` gate", text)

    def test_ship_command_names_the_debt_fallback(self):
        text = SHIP.read_text(encoding="utf-8")
        self.assertIn("ship-l3-debt", text)

    def test_existing_pr_ref_route_runs_the_gate(self):
        flat = self.flat(SHIP.read_text(encoding="utf-8"))
        self.assertIn(self.flat("record `pr-merged` when confirmed"), flat)
        self.assertIn(
            self.flat("gate fires automatically as part of that same call"), flat)

    def test_finishing_skill_triggers_on_every_route_not_code_path(self):
        flat = self.flat(FINISHING.read_text(encoding="utf-8"))
        self.assertIn(self.flat("on every route that reaches it"), flat)
        self.assertIn("Fires automatically", flat)


class ExecutingTasksBoundaryTest(DocAssertions):
    """The execute skill stops at review and refuses to be pushed past it."""

    def setUp(self):
        self.text = EXECUTING.read_text(encoding="utf-8")

    def test_until_is_documented_as_a_step_name(self):
        self.contains("engine step name")

    def test_shipping_belongs_to_the_caller(self):
        self.contains("belong to the caller")

    def test_accepts_a_run_bound_past_its_own_ceiling(self):
        # /orchestrate --until ship translates to `run --until done` and hands that
        # same run here. Refusing it would break the ship path at the handoff, so
        # the skill must accept the bound while still stopping at review itself.
        self.contains("bounds the run, not this skill")
        self.contains("do **not** refuse")

    def test_higher_bound_is_not_permission_to_continue(self):
        self.contains("do **not** read them as permission to continue")

    def test_own_ceiling_is_stated_as_fixed(self):
        self.contains("advances no further than `review` whatever `until` says")


if __name__ == "__main__":
    unittest.main()
