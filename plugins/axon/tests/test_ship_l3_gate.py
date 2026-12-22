"""TASK-172/TASK-173: `ship --outcome pr-merged` auto-fires the `ship.l3` policy event instead
of depending on an agent remembering a manual follow-up call. Anything short of a
clean "ok" is recorded in `.planning/ship-l3-debt.json` instead of dropped, surfaced
by `doctor`, and blocks the next `ship create-mr` until retried or resolved."""
import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import init_temp_repo, make_shippable, task_state

BLOCK_SHIP_L3_EFFECT = """import json, sys
json.load(sys.stdin)
print(json.dumps({"status": "block", "message": "simulated ship.l3 failure"}))
"""

RAISE_SHIP_L3_EFFECT = """import json, sys
json.load(sys.stdin)
raise RuntimeError("simulated ship.l3 crash")
"""

OK_SHIP_L3_EFFECT_TEMPLATE = """import json, pathlib, sys
ctx = json.load(sys.stdin)
pathlib.Path(ctx["repoRoot"], "{marker}").write_text("ran")
print(json.dumps({{"status": "ok", "message": "ran"}}))
"""


class ShipL3DebtLedgerTest(unittest.TestCase):
    """Pure ledger round-trip: no `cmd_ship` involved."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = init_temp_repo(self.temp.name, "repo")

    def test_record_creates_then_updates_in_place(self):
        first = task_state.record_ship_l3_debt(
            self.repo, "TASK-1", reason="first failure")
        self.assertTrue(first["id"].startswith("SHIPL3-"))
        self.assertEqual(first["attempts"], 1)
        second = task_state.record_ship_l3_debt(
            self.repo, "TASK-1", reason="second failure")
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(second["attempts"], 2)
        self.assertEqual(second["reason"], "second failure")
        ledger = task_state.load_ship_l3_debt(self.repo)
        self.assertEqual(len(ledger["entries"]), 1)

    def test_record_for_different_tasks_creates_separate_entries(self):
        a = task_state.record_ship_l3_debt(self.repo, "TASK-1", reason="x")
        b = task_state.record_ship_l3_debt(self.repo, "TASK-2", reason="y")
        self.assertNotEqual(a["id"], b["id"])
        summary = task_state.ship_l3_debt_open_summary(self.repo)
        self.assertEqual(summary["open"], 2)
        self.assertCountEqual(summary["tasks"], ["TASK-1", "TASK-2"])

    def test_clear_removes_only_the_named_task(self):
        task_state.record_ship_l3_debt(self.repo, "TASK-1", reason="x")
        task_state.record_ship_l3_debt(self.repo, "TASK-2", reason="y")
        cleared = task_state.clear_ship_l3_debt_for_task(self.repo, "TASK-1")
        self.assertTrue(cleared)
        summary = task_state.ship_l3_debt_open_summary(self.repo)
        self.assertEqual(summary["open"], 1)
        self.assertEqual(summary["tasks"], ["TASK-2"])

    def test_clear_of_absent_task_is_a_noop(self):
        self.assertFalse(
            task_state.clear_ship_l3_debt_for_task(self.repo, "TASK-999"))

    def test_corrupt_ledger_fails_open_on_read_and_strict_on_write(self):
        path = task_state.ship_l3_debt_path(self.repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json", encoding="utf-8")
        summary = task_state.ship_l3_debt_open_summary(self.repo)
        self.assertTrue(summary["invalid"])
        self.assertEqual(summary["open"], 0)
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                task_state.record_ship_l3_debt(self.repo, "TASK-1", reason="x")
        self.assertFalse(
            task_state.clear_ship_l3_debt_for_task(self.repo, "TASK-1"))


class _ShipGateHarness:
    """Copied (not subclassed) from `test_task_state_misc.ShipGateTest`: a real git
    remote + real create-mr/open-pr/pr-merged flow for TASK-1. Copied rather than
    subclassed because `unittest` discovery treats every inherited `test_*` method as
    its own test -- subclassing the TestCase directly re-runs all of that file's own
    ~65 tests a second time under this module. This mixin carries none of its own
    `test_*` methods, only the harness, so nothing here is discovered twice.
    """

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@t.co")
        self.git("config", "user.name", "t")
        self.git("checkout", "-q", "-b", "main")
        (self.repo / "base.txt").write_text("base")
        self.git("add", "base.txt")
        self.git("commit", "-q", "-m", "base")
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        task_state.persist_default_branch(self.repo, "main")

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args],
                              text=True, capture_output=True, check=True)

    def ns(self, **values):
        return task_state.argparse.Namespace(repo=str(self.repo), **values)

    def state(self):
        return json.loads((self.repo / ".planning/state.json").read_text())

    def drive_to_ship(self, separate_worktree=False):
        """Create TASK-1 and walk it to step=ship with fresh review+verify evidence."""
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_create(self.ns(
                title="Feature", type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=f"op-{uuid.uuid4().hex}"))
        workspace = {"branch": "main", "worktree": "."}
        if separate_worktree:
            wt = self.repo / ".worktrees" / "TASK-1"
            self.git("worktree", "add", "-q", "-b", "task/TASK-1", str(wt), "main")
            workspace = {"branch": "task/TASK-1", "worktree": ".worktrees/TASK-1"}
        with task_state.planning_mutation(self.repo, "test") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1")["workspace"] = workspace
            task_state.save_state(self.repo, state, state["revision"])
        task_dir = self.repo / ".planning/tasks/TASK-1"

        def approve(*gates):
            for gate in gates:
                task_state.cmd_approval(self.ns(
                    task_id="TASK-1", gate=gate, decision="approved",
                    by="test", note=None))

        def transition(step, force=False):
            task_state.cmd_transition(self.ns(
                task_id="TASK-1", to=step, status=None, result=None, force=force))

        approve("scope")
        transition("discuss")
        (task_dir / "spec.md").write_text("# Spec\n")
        approve("design", "spec")
        transition("plan")
        (task_dir / "plan.md").write_text("# Plan\n")
        # preset=full requires a fresh plan-review record before the `plan` gate
        # (TASK-184); simulate the machine-recorded PASS a real reviewer dispatch
        # would leave.
        task_state.cmd_plan_review(self.ns(
            task_id="TASK-1", action="record", status="PASS", by="test",
            findings=0, note=None))
        approve("plan")
        transition("ready")
        approve("beforeExecute")
        task_state.cmd_lease(self.ns(
            task_id="TASK-1", action="acquire", holder="s", host="h",
            ttl=300, force=False))
        transition("executing")
        transition("review")
        make_shippable(self.repo, "TASK-1")
        transition("ship")
        return "TASK-1"

    def write_rules(self, rules):
        authorized = []
        for original in rules:
            rule = dict(original)
            kind, _handler = task_state.resolve_effect(
                self.repo, task_state.rule_effect(rule))
            if kind == "project":
                rule["standingAuthorization"] = (
                    task_state.project_effect_authorization_record(
                        self.repo, rule, by="test"))
            authorized.append(rule)
        task_state.save_policy_rules(self.repo, authorized)

    def make_effect(self, name, body):
        effects = self.repo / ".planning" / "effects"
        effects.mkdir(parents=True, exist_ok=True)
        (effects / f"{name}.py").write_text(body, encoding="utf-8")

    def ship(
        self, outcome, pr_ref=None, provider_merged_sha=None,
        provider_pr_ref=None, provider_state=None, provider_head_sha=None,
        authoritative_record=None, invoke_repo=None,
    ):
        args = task_state.argparse.Namespace(
            repo=str(invoke_repo or self.repo),
            task_id="TASK-1", outcome=outcome, pr_ref=pr_ref,
            provider_merged_sha=provider_merged_sha,
            provider_pr_ref=provider_pr_ref, provider_state=provider_state,
            provider_head_sha=provider_head_sha)
        requested_ref = pr_ref or provider_pr_ref
        requested_id = None
        if isinstance(requested_ref, str):
            if requested_ref.startswith("https://"):
                requested_id = requested_ref.rstrip("/").rsplit("/", 1)[-1]
            else:
                requested_id = requested_ref.lstrip("!#")
        canonical_ref = (
            requested_ref
            if isinstance(requested_ref, str) and requested_ref.startswith("https://")
            else (
                f"https://github.com/acme/project/pull/{requested_id}"
                if requested_id is not None else None))
        if authoritative_record is None and outcome == "open-pr":
            authoritative_record = {
                "prRef": canonical_ref,
                "provider": "github",
                "providerId": int(str(requested_id)),
                "providerRepo": "acme/project",
                "providerUrl": canonical_ref,
                "state": "OPEN",
                "mergedSha": None,
                "headSha": self.final_task_head(),
                "targetBranch": "main",
            }
        if authoritative_record is None and outcome == "pr-merged" \
                and provider_pr_ref is not None:
            authoritative_record = {
                "prRef": canonical_ref,
                "provider": "github",
                "providerId": int(str(requested_id)),
                "providerRepo": "acme/project",
                "providerUrl": canonical_ref,
                "state": provider_state,
                "mergedSha": provider_merged_sha,
                "headSha": provider_head_sha,
                "targetBranch": "main",
            }
        if authoritative_record is None:
            task_state.cmd_ship(args)
            return
        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=authoritative_record):
            task_state.cmd_ship(args)

    def propose_for_create_mr(self, changed=None, ship_level=None,
                              effect_decisions=None, authorized_base_sha=None,
                              remote=None, target_branch=None, pr_ref=None):
        if pr_ref is None:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                task_state.cmd_policy_propose(self.ns(
                    when="ship.step.before:create-mr", changed=changed,
                    ship_level=ship_level, effect_decisions=effect_decisions,
                    task_id="TASK-1", ship_choice="create-mr",
                    authorized_base_sha=authorized_base_sha, remote=remote,
                    target_branch=target_branch, json=True))
            return json.loads(out.getvalue())

        task = self.state()["tasks"][0]
        workspace = task_state.require_valid_task_workspace(self.repo, task)
        effect_repo = pathlib.Path(workspace["worktree"])
        canonical_level = task_state.canonical_ship_level(
            ship_level, default="L3")
        engine_changed = task_state.changed_files_between(
            effect_repo, authorized_base_sha, workspace["headSha"],
            remote=remote, target_branch=target_branch)
        supplied = (
            json.loads(effect_decisions)
            if isinstance(effect_decisions, str) else effect_decisions)
        proposal = task_state.propose_policy_rules(
            self.repo, task_state.current_rules(self.repo),
            "ship.step.before:create-mr",
            engine_changed, canonical_level, supplied,
            effect_repo=effect_repo, task_type=task.get("type"))
        return task_state.bind_ship_authorization_proposal(
            proposal,
            task_id="TASK-1",
            final_task_head_sha=workspace["headSha"],
            remote=remote,
            target_branch=target_branch,
            authorized_base_sha=authorized_base_sha,
            changed_files=engine_changed,
            ship_level=canonical_level,
            remote_identity=task_state.canonical_remote_identity(
                self.repo, remote))

    def create_mr(
        self, decision=None, json_out=False, changed=None, ship_level=None,
        effect_decisions=None, authorized_base_sha=None, remote=None,
        target_branch=None, proposal_fingerprint=None,
        prepare_gate=True, prepare_proposal=True, pr_ref=None,
    ):
        canonical_level = task_state.canonical_ship_level(
            ship_level, default="L3")
        if prepare_gate and authorized_base_sha is None:
            configured = subprocess.run(
                ["git", "-C", str(self.repo), "remote", "get-url", "origin"],
                text=True, capture_output=True)
            if configured.returncode != 0:
                self.configure_remote()
            remote = remote or "origin"
            target_branch = target_branch or "main"
            authorized_base_sha = task_state.remote_target_sha(
                self.repo, remote, target_branch)
        if prepare_proposal and proposal_fingerprint is None:
            supplied = (
                json.loads(effect_decisions)
                if isinstance(effect_decisions, str) else effect_decisions)
            if decision is not None and supplied is None:
                initial = self.propose_for_create_mr(
                    changed=changed, ship_level=ship_level,
                    authorized_base_sha=authorized_base_sha,
                    remote=remote, target_branch=target_branch, pr_ref=pr_ref)
                matching = initial["proposalSnapshot"]["rules"]
                if len(matching) == 1:
                    supplied = {
                        matching[0]["id"]: (
                            json.loads(decision)
                            if isinstance(decision, str) else decision),
                    }
            proposal = self.propose_for_create_mr(
                changed=changed, ship_level=ship_level,
                effect_decisions=(
                    json.dumps(supplied) if supplied is not None else None),
                authorized_base_sha=authorized_base_sha,
                remote=remote, target_branch=target_branch, pr_ref=pr_ref)
            proposal_fingerprint = proposal["proposalFingerprint"]
            if supplied is None and proposal.get("effectDecisions"):
                effect_decisions = json.dumps(proposal["effectDecisions"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_ship_create_mr(self.ns(
                task_id="TASK-1", ship_level=ship_level, changed=changed,
                decision=decision, effect_decisions=effect_decisions,
                authorized_base_sha=authorized_base_sha, remote=remote,
                target_branch=target_branch,
                proposal_fingerprint=proposal_fingerprint, json=json_out,
                pr_ref=pr_ref))
        return out.getvalue().strip()

    def configure_remote(self):
        remote_temp = tempfile.TemporaryDirectory()
        self.addCleanup(remote_temp.cleanup)
        remote = pathlib.Path(remote_temp.name) / "remote.git"
        subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "-q", "-u", "origin", "main")
        return remote, self.git("rev-parse", "main").stdout.strip()

    def advance_remote(self, remote):
        clone_temp = tempfile.TemporaryDirectory()
        self.addCleanup(clone_temp.cleanup)
        clone = pathlib.Path(clone_temp.name) / "clone"
        subprocess.run(
            ["git", "clone", "-q", "--branch", "main", str(remote), str(clone)],
            check=True)
        subprocess.run(
            ["git", "-C", str(clone), "config", "user.email", "remote@test"],
            check=True)
        subprocess.run(
            ["git", "-C", str(clone), "config", "user.name", "remote"],
            check=True)
        (clone / "remote.txt").write_text(
            f"{uuid.uuid4().hex}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(clone), "add", "remote.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(clone), "commit", "-q", "-m", "advance remote"],
            check=True)
        subprocess.run(["git", "-C", str(clone), "push", "-q", "origin", "main"],
                       check=True)
        return subprocess.run(
            ["git", "-C", str(clone), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True).stdout.strip()

    def commit_task_change_and_refresh_ship_evidence(self):
        worktree = self.repo / ".worktrees" / "TASK-1"
        (worktree / "task-change.txt").write_text(
            "task result\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(worktree), "add", "task-change.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(worktree), "commit", "-q", "-m", "task result"],
            check=True)
        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="review", status=None, result=None,
            force=False))
        make_shippable(self.repo, "TASK-1")
        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="ship", status=None, result=None,
            force=False))
        return self.final_task_head()

    def final_task_head(self):
        task = self.state()["tasks"][0]
        return task_state.task_branch_head(self.repo, task)


class ShipL3GateIntegrationTest(_ShipGateHarness, unittest.TestCase):
    """Full `cmd_ship`/`cmd_ship_create_mr` integration for TASK-172 and TASK-173."""

    def register_effect(self, name, body):
        self.make_effect(name, body)
        self.write_rules([{
            "id": "post-merge", "when": "ship.l3",
            "effect": name, "reason": "TASK-172 test",
        }])

    def ship_to_merged(self, *, ship_l3_stdout=None, separate_worktree=False,
                       before_pr_merged=None, invoke_from_task_worktree=False):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=separate_worktree)
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        merged_sha = self.advance_remote(remote)
        if before_pr_merged is not None:
            before_pr_merged(merged_sha)
        if ship_l3_stdout is None:
            ship_l3_stdout = io.StringIO()
        with contextlib.redirect_stdout(ship_l3_stdout):
            invoke_repo = (
                self.repo / ".worktrees" / "TASK-1"
                if invoke_from_task_worktree else None)
            self.ship(
                "pr-merged", provider_pr_ref="!1", provider_state="merged",
                provider_merged_sha=merged_sha, provider_head_sha=self.final_task_head(),
                invoke_repo=invoke_repo)

    def assert_ship_l3_debt_stderr(self, stderr, *, debt_id, reason):
        lines = [line for line in stderr.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0]), {
            "status": "warn",
            "code": "ship-l3-debt-recorded",
            "task": "TASK-1",
            "debtId": debt_id,
            "reason": reason,
        })

    # --- auto-fire -----------------------------------------------------------

    def test_ok_rule_auto_fires_with_no_manual_call(self):
        self.register_effect(
            "ok-effect", OK_SHIP_L3_EFFECT_TEMPLATE.format(marker="ran-ok-effect"))
        self.ship_to_merged()
        self.assertTrue((self.repo / "ran-ok-effect").exists())
        self.assertEqual(
            task_state.ship_l3_debt_open_summary(self.repo)["open"], 0)

    def test_ok_rule_emits_the_actual_ship_l3_report_on_stdout(self):
        self.register_effect(
            "ok-effect", OK_SHIP_L3_EFFECT_TEMPLATE.format(marker="reported-ok"))
        reports = []
        original = task_state.check_policy_rules

        def capture_ship_l3_report(*args, **kwargs):
            report = original(*args, **kwargs)
            if args[2] == "ship.l3":
                reports.append(report)
            return report

        out = io.StringIO()
        with mock.patch.object(
                task_state, "check_policy_rules",
                side_effect=capture_ship_l3_report):
            self.ship_to_merged(ship_l3_stdout=out)

        self.assertEqual(len(reports), 1)
        self.assertTrue(out.getvalue().strip(), "expected ship.l3 success payload")
        payload = json.loads(out.getvalue())
        completion = payload.pop("completion")
        self.assertTrue(completion["integrated"])
        self.assertEqual(completion["status"], "ok")
        self.assertEqual(payload, {
            "task": "TASK-1",
            "event": "ship.l3",
            "status": "ok",
            "report": reports[0],
        })

    def test_no_rule_registered_emits_an_empty_successful_ship_l3_report(self):
        out = io.StringIO()
        self.ship_to_merged(ship_l3_stdout=out)
        self.assertEqual(
            task_state.ship_l3_debt_open_summary(self.repo)["open"], 0)
        self.assertFalse(task_state.ship_l3_debt_path(self.repo).exists())
        self.assertTrue(out.getvalue().strip(), "expected ship.l3 success payload")
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["task"], "TASK-1")
        self.assertEqual(payload["event"], "ship.l3")
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["report"]["when"], "ship.l3")
        self.assertEqual(payload["report"]["status"], "ok")
        self.assertEqual(payload["report"]["results"], [])
        self.assertEqual(
            payload["report"]["localDefaultSync"]["status"], "ok")

    def test_failed_planning_push_still_runs_ship_l3_effects_and_names_recovery(self):
        # TASK-524: old code raised pending_push on the terminal commit and never ran
        # the ship.l3 effects; the operator had to fire `policy check` by hand.
        self.register_effect(
            "ok-effect", OK_SHIP_L3_EFFECT_TEMPLATE.format(marker="ran-after-failed-push"))
        failed = {"pushed": False, "reason": "push-failed", "detail": "simulated timeout"}
        patcher = mock.patch.object(task_state, "planning_push", return_value=failed)
        started = []

        def go_remote(_merged_sha):
            bare_temp = tempfile.TemporaryDirectory()
            self.addCleanup(bare_temp.cleanup)
            bare = pathlib.Path(bare_temp.name) / "planning.git"
            subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)],
                           check=True)
            onboarding = task_state.enable_planning_remote(
                self.repo, str(bare), fresh_init=False)
            self.assertTrue(onboarding.get("ok"), onboarding)
            patcher.start()
            started.append(True)

        out = io.StringIO()
        try:
            self.ship_to_merged(ship_l3_stdout=out, before_pr_merged=go_remote)
        finally:
            if started:
                patcher.stop()
        self.assertTrue((self.repo / "ran-after-failed-push").exists())
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["event"], "ship.l3")
        self.assertIs(payload["planningPushed"], False)
        self.assertEqual(payload["pendingPush"]["recovery"], "sync --retry-push")
        planning = self.repo / ".planning"
        head = subprocess.run(["git", "-C", str(planning), "rev-parse", "HEAD"],
                              text=True, capture_output=True, check=True).stdout.strip()
        self.assertEqual(task_state.read_remote_sync(self.repo)["recordedCommit"], head)
        result = task_state.planning_resume_push(self.repo, resume_after_rebase=False)
        self.assertTrue(result["resumed"], result)
        self.assertIsNone(task_state.read_remote_sync(self.repo))

    def test_blocking_rule_completes_ship_and_records_debt(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.ship_to_merged(ship_l3_stdout=out)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        summary = task_state.ship_l3_debt_open_summary(self.repo)
        self.assertEqual(summary["open"], 1)
        self.assertEqual(summary["tasks"], ["TASK-1"])
        self.assertEqual(out.getvalue(), "")
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        self.assert_ship_l3_debt_stderr(
            err, debt_id=debt_id, reason="ship.l3 auto-fire returned block")

    def test_raising_effect_completes_ship_and_records_debt(self):
        self.register_effect("raise-effect", RAISE_SHIP_L3_EFFECT)
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.ship_to_merged(ship_l3_stdout=out)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        self.assertEqual(
            task_state.ship_l3_debt_open_summary(self.repo)["open"], 1)
        self.assertEqual(out.getvalue(), "")
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        self.assert_ship_l3_debt_stderr(
            err, debt_id=debt_id, reason="ship.l3 auto-fire returned block")

    # --- regression guards: only pr-merged ever fires -------------------------

    def test_merge_local_never_fires_or_records_debt(self):
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.git("merge", "--no-ff", "-m", "merge task", "task/TASK-1")
        self.git("push", "-q", "origin", "main")
        self.ship("merge-local")
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        self.assertFalse(task_state.ship_l3_debt_path(self.repo).exists())

    def test_open_pr_never_fires_or_records_debt(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        self.assertFalse(task_state.ship_l3_debt_path(self.repo).exists())

    # --- TASK-182 engine-owned local-default finalizer -----------------------

    def test_pr_merged_fast_forwards_local_default_from_main_checkout(self):
        remote_sha = {}
        self.ship_to_merged(before_pr_merged=lambda sha: remote_sha.setdefault("value", sha))
        self.assertEqual(self.git("rev-parse", "main").stdout.strip(), remote_sha["value"])
        self.assertEqual(self.git("rev-parse", "origin/main").stdout.strip(), remote_sha["value"])

    def test_pr_merged_fast_forwards_local_default_from_task_worktree(self):
        remote_sha = {}
        self.ship_to_merged(
            separate_worktree=True,
            before_pr_merged=lambda sha: remote_sha.setdefault("value", sha),
            invoke_from_task_worktree=True)
        self.assertEqual(self.git("rev-parse", "main").stdout.strip(), remote_sha["value"])
        self.assertEqual(self.git("rev-parse", "origin/main").stdout.strip(), remote_sha["value"])

    def test_dirty_main_checkout_preserves_completion_and_records_sync_debt(self):
        def dirty_main(_merged_sha):
            (self.repo / "user-work.txt").write_text("keep me\n", encoding="utf-8")

        before = self.git("rev-parse", "main").stdout.strip()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.ship_to_merged(
                separate_worktree=True, before_pr_merged=dirty_main)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"], task["result"]),
                         ("completed", "done", "merged"))
        self.assertEqual(self.git("rev-parse", "main").stdout.strip(), before)
        self.assertTrue((self.repo / "user-work.txt").exists())
        entries = task_state.load_ship_l3_debt(self.repo)["entries"]
        self.assertTrue(entries)
        self.assertIn("local", entries[-1].get("reason", "").lower())
        self.assertIn("ship-l3-debt", err.getvalue())

    def test_diverged_main_checkout_preserves_local_ref_and_records_sync_debt(self):
        def diverge_main(merged_sha):
            (self.repo / "local-only.txt").write_text("local\n", encoding="utf-8")
            self.git("add", "local-only.txt")
            self.git("commit", "-q", "-m", "local divergence")
            self.assertNotEqual(self.git("rev-parse", "main").stdout.strip(), merged_sha)

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.ship_to_merged(
                separate_worktree=True, before_pr_merged=diverge_main)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        self.assertTrue((self.repo / "local-only.txt").exists())
        self.assertTrue(task_state.load_ship_l3_debt(self.repo)["entries"])
        self.assertIn("ship-l3-debt", err.getvalue())

    def test_clean_main_checkout_switches_to_target_before_sync(self):
        def leave_main_on_another_branch(_merged_sha):
            self.git("checkout", "-q", "-b", "user-work")

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.ship_to_merged(
                separate_worktree=True,
                before_pr_merged=leave_main_on_another_branch)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        self.assertEqual(
            self.git("branch", "--show-current").stdout.strip(), "main")
        self.assertFalse(task_state.load_ship_l3_debt(self.repo)["entries"])
        self.assertNotIn("ship-l3-debt", err.getvalue())

    def test_sync_helper_reports_fetch_failure_without_moving_local_default(self):
        self.ship_to_merged()
        task = self.state()["tasks"][0]
        before = self.git("rev-parse", "main").stdout.strip()
        original_git = task_state._git

        def fail_fetch(repo, *args, **kwargs):
            if args and args[0] == "fetch":
                return subprocess.CompletedProcess(
                    args=["git", *args], returncode=1,
                    stdout="", stderr="simulated fetch failure")
            return original_git(repo, *args, **kwargs)

        with mock.patch.object(task_state, "_git", side_effect=fail_fetch):
            result = task_state.sync_local_default_after_l3(
                self.repo, "TASK-1", task)
        self.assertEqual(result["status"], "block")
        self.assertEqual(result["code"], "local-default-sync-fetch-failed")
        self.assertEqual(self.git("rev-parse", "main").stdout.strip(), before)

    def test_open_pr_does_not_move_local_default_before_provider_merge(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        before = self.git("rev-parse", "main").stdout.strip()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        self.assertEqual(self.git("rev-parse", "main").stdout.strip(), before)
        self.assertEqual(self.git("rev-parse", "origin/main").stdout.strip(), before)

    # --- ship-l3-debt CLI ------------------------------------------------------

    def test_list_shows_the_open_entry(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.ship_to_merged()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_ship_l3_debt(self.ns(
                action="list", debt_id=None, decision=None, reason=None, json=True))
        listed = json.loads(out.getvalue())
        self.assertEqual(listed["open"], 1)
        self.assertEqual(listed["entries"][0]["taskId"], "TASK-1")

    def test_retry_clears_once_the_rule_is_fixed_and_reauthorized(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.ship_to_merged()
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        # Fixing the effect script changes its content, so it must be
        # re-authorized too (`standingAuthorization.effectSha256` is a tamper
        # check) -- re-registering the same rule id/effect name refreshes it.
        self.register_effect(
            "block-effect", OK_SHIP_L3_EFFECT_TEMPLATE.format(marker="retried-ok"))
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_ship_l3_debt(self.ns(
                action="retry", debt_id=debt_id, decision=None, reason=None,
                json=True))
        self.assertTrue((self.repo / "retried-ok").exists())
        self.assertEqual(
            task_state.ship_l3_debt_open_summary(self.repo)["open"], 0)

    def test_retry_updates_the_entry_in_place_when_still_failing(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.ship_to_merged()
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                task_state.cmd_ship_l3_debt(self.ns(
                    action="retry", debt_id=debt_id, decision=None, reason=None,
                    json=True))
        ledger = task_state.load_ship_l3_debt(self.repo)
        self.assertEqual(len(ledger["entries"]), 1)
        self.assertEqual(ledger["entries"][0]["attempts"], 2)

    def test_resolve_clears_without_retrying(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.ship_to_merged()
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_ship_l3_debt(self.ns(
                action="resolve", debt_id=debt_id, decision=None,
                reason="handled by hand", json=True))
        self.assertEqual(
            task_state.ship_l3_debt_open_summary(self.repo)["open"], 0)

    def test_resolve_requires_a_reason(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.ship_to_merged()
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                task_state.cmd_ship_l3_debt(self.ns(
                    action="resolve", debt_id=debt_id, decision=None,
                    reason=None, json=True))
        self.assertEqual(
            task_state.ship_l3_debt_open_summary(self.repo)["open"], 1)

    # --- doctor ------------------------------------------------------------

    def test_doctor_reports_open_debt(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.ship_to_merged()
        data = task_state.doctor_data(self.repo, network=False)
        self.assertFalse(data["healthy"])
        codes = [issue["code"] for issue in data["issues"]]
        self.assertIn("ship_l3_debt_open", codes)

    def test_doctor_reports_invalid_ledger(self):
        path = task_state.ship_l3_debt_path(self.repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json", encoding="utf-8")
        data = task_state.doctor_data(self.repo, network=False)
        self.assertFalse(data["healthy"])
        codes = [issue["code"] for issue in data["issues"]]
        self.assertIn("ship_l3_debt_invalid", codes)

    # --- escalation at the next ship gate -----------------------------------

    def test_create_mr_refuses_while_ship_l3_debt_is_open_for_any_task(self):
        self.configure_remote()
        self.drive_to_ship()
        task_state.record_ship_l3_debt(self.repo, "TASK-OTHER", reason="simulated")
        err = io.StringIO()
        with self.assertRaises(SystemExit) as raised:
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(err):
                task_state.cmd_ship_create_mr(self.ns(
                    task_id="TASK-1", ship_level=None, changed=None, decision=None,
                    effect_decisions=None, authorized_base_sha=None, remote=None,
                    target_branch=None, proposal_fingerprint=None, json=False,
                    pr_ref=None))
        self.assertEqual(raised.exception.code, 2)
        payload = json.loads(err.getvalue().strip())
        self.assertEqual(payload["code"], "ship-l3-debt-open")
        self.assertEqual(payload["tasks"], ["TASK-OTHER"])

    def test_create_mr_succeeds_again_once_debt_is_cleared(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        task_state.record_ship_l3_debt(self.repo, "TASK-OTHER", reason="simulated")
        task_state.clear_ship_l3_debt_for_task(self.repo, "TASK-OTHER")
        try:
            self.create_mr(
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main")
        except SystemExit as exc:
            self.fail(f"cleared ship-l3-debt must not block create-mr: {exc.code}")

    def test_create_mr_not_blocked_by_a_corrupt_ledger(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        path = task_state.ship_l3_debt_path(self.repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json", encoding="utf-8")
        try:
            self.create_mr(
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main")
        except SystemExit as exc:
            self.fail(
                f"a corrupt ship-l3-debt ledger must not block create-mr: {exc.code}")

    # --- visible stderr signal (spec requirement 4) -------------------------

    def test_clean_merge_stays_silent_on_stderr(self):
        self.register_effect(
            "ok-effect", OK_SHIP_L3_EFFECT_TEMPLATE.format(marker="clean-run"))
        clean_err = io.StringIO()
        with contextlib.redirect_stderr(clean_err):
            self.ship_to_merged()
        self.assertEqual(clean_err.getvalue().strip(), "")

    def test_debt_recorded_prints_one_stderr_line_naming_the_debt_id(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.ship_to_merged()
        lines = [line for line in err.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        payload = json.loads(lines[0])
        self.assertEqual(payload["code"], "ship-l3-debt-recorded")
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        self.assertEqual(payload["debtId"], debt_id)

    def test_warn_status_also_records_debt_not_only_block(self):
        # Design decision in spec.md: any status other than "ok" -- including
        # "warn" -- means the release effect did not actually apply, so it must
        # be recorded, not treated as good enough to proceed.
        self.make_effect(
            "warn-effect",
            'import json, sys\n'
            'json.load(sys.stdin)\n'
            'print(json.dumps({"status": "warn", "message": "needs a decision"}))\n')
        self.write_rules([{
            "id": "post-merge", "when": "ship.l3",
            "effect": "warn-effect", "reason": "TASK-172 test",
        }])
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.ship_to_merged(ship_l3_stdout=out)
        summary = task_state.ship_l3_debt_open_summary(self.repo)
        self.assertEqual(summary["open"], 1)
        self.assertEqual(out.getvalue(), "")
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        self.assert_ship_l3_debt_stderr(
            err, debt_id=debt_id, reason="ship.l3 auto-fire returned warn")

    # --- archived task (I4) -------------------------------------------------

    def test_retry_on_an_archived_task_names_resolve_instead_of_unknown_task(self):
        self.register_effect("block-effect", BLOCK_SHIP_L3_EFFECT)
        self.ship_to_merged()
        debt_id = task_state.load_ship_l3_debt(self.repo)["entries"][0]["id"]
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_archive(self.ns(
                task_id="TASK-1", all_terminal=False, terminal_before=None,
                force=False))
        err = io.StringIO()
        with self.assertRaises(SystemExit) as raised:
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(err):
                task_state.cmd_ship_l3_debt(self.ns(
                    action="retry", debt_id=debt_id, decision=None, reason=None,
                    json=True))
        # fail() prints "ERROR: <message>" to stderr and exits 2 with no message on
        # the SystemExit object itself, so assert on the captured stderr text --
        # without the archived-task guard this still exits 2 (a bare "unknown task"
        # from get_task), so the exit code alone would pass on the unfixed revision.
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("was archived", err.getvalue())
        self.assertIn(f"ship-l3-debt resolve {debt_id}", err.getvalue())
        self.assertEqual(
            task_state.ship_l3_debt_open_summary(self.repo)["open"], 1)


class ShipL3AutoFireNeverRaisesTest(unittest.TestCase):
    """Structural guard for the load-bearing invariant: `fire_ship_l3_gate_or_record_debt`
    must never raise, however deep the failure. Parametrized over where the failure
    happens (the attempt itself, recording debt, or clearing stale debt) and what kind
    of exception it is -- specifically including `SystemExit` and `PlanningSyncFailure`
    (which subclasses `SystemExit`), the exact exception family a plain `except
    Exception` misses. This is the test the TASK-172 review said would have caught
    the bug before it shipped."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = init_temp_repo(self.temp.name, "repo")
        self.task = {"id": "TASK-1"}

    def test_captured_stderr_detail_is_folded_into_the_debt_reason_and_capped(self):
        def raise_with_stderr_message(*_args, **_kwargs):
            print("x" * 600, file=sys.stderr)
            raise SystemExit(2)

        with mock.patch.object(
                task_state, "attempt_ship_l3_gate",
                side_effect=raise_with_stderr_message):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                task_state.fire_ship_l3_gate_or_record_debt(
                    self.repo, "TASK-1", self.task)
        entry = task_state.load_ship_l3_debt(self.repo)["entries"][0]
        self.assertIn("x" * 500, entry["reason"])
        self.assertNotIn("x" * 501, entry["reason"])

    def _exc(self, kind):
        if kind == "systemexit":
            return SystemExit(2)
        if kind == "planning_sync":
            return task_state.PlanningSyncFailure("simulated push rejection")
        return RuntimeError("simulated engine failure")

    def test_never_raises_regardless_of_where_or_how_it_fails(self):
        cases = [
            (where, kind)
            for where in ("attempt", "record", "clear")
            for kind in ("systemexit", "planning_sync", "runtime")
        ]
        for where, kind in cases:
            with self.subTest(where=where, kind=kind):
                exc = self._exc(kind)
                with contextlib.ExitStack() as stack:
                    if where == "attempt":
                        stack.enter_context(mock.patch.object(
                            task_state, "attempt_ship_l3_gate", side_effect=exc))
                    elif where == "record":
                        stack.enter_context(mock.patch.object(
                            task_state, "attempt_ship_l3_gate",
                            return_value={"status": "block", "results": []}))
                        stack.enter_context(mock.patch.object(
                            task_state, "record_ship_l3_debt", side_effect=exc))
                    else:
                        stack.enter_context(mock.patch.object(
                            task_state, "attempt_ship_l3_gate",
                            return_value={"status": "ok", "results": []}))
                        stack.enter_context(mock.patch.object(
                            task_state, "clear_ship_l3_debt_for_task",
                            side_effect=exc))
                    stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                    stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                    result = task_state.fire_ship_l3_gate_or_record_debt(
                        self.repo, "TASK-1", self.task)
                # Reaching this line without an exception propagating IS the
                # assertion; the shape check below is a bonus sanity check.
                self.assertTrue(result is None or isinstance(result, dict))


if __name__ == "__main__":
    unittest.main()
