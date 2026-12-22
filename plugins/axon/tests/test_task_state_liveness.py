import contextlib
import datetime as dt
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (
    init_temp_repo,
    install_fake_github_identity,
    make_shippable,
    run_cli,
    task_state,
)


def _iso(moment):
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _shifted(**delta):
    return _iso(dt.datetime.now(dt.timezone.utc) + dt.timedelta(**delta))


def _repo_with_identity(tmp):
    """Init a hermetic repo with the cached provider identity `create` requires."""
    repo = init_temp_repo(tmp, "repo0")
    env = install_fake_github_identity(repo)
    return repo, env


def _read_tasks(repo):
    return json.loads(
        (repo / ".planning" / "state.json").read_text(encoding="utf-8"))["tasks"]


def _force_step(repo, step):
    """Park the single task at `step` without walking the gate chain.

    The liveness probe reads a task record, so tests only need the record to
    sit at the step under test; the userReadiness gate, however, is recorded
    through the real CLI and refuses any step but `review`."""
    path = repo / ".planning" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["tasks"][0]["step"] = step
    path.write_text(json.dumps(state), encoding="utf-8")


def _approve_scope(repo, env, task_id="TASK-1"):
    run_cli(repo, "approval", task_id, "--gate", "scope", "--decision", "approved",
            "--by", "user", "--note", "s", env=env)


class ScopeApprovalLivenessTest(unittest.TestCase):
    """A task at ready/executing without an approved scope must not be routed to
    /axon:execute: executing-tasks refuses it and /axon:discuss rejects step=ready."""

    def test_fast_track_without_scope_waits_on_scope_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track", env=env)
            task = _read_tasks(repo)[0]
            liveness = task_state.task_liveness(repo, task)
        self.assertEqual(liveness["waitingOn"], "scope-approval")
        self.assertEqual(task_state.next_command(task, liveness), "/axon:task show TASK-1")

    def test_executing_without_scope_also_waits(self):
        task = {"id": "TASK-1", "status": "active", "step": "executing", "approvals": {}}
        liveness = task_state.task_liveness(pathlib.Path("/nonexistent"), task)
        self.assertEqual(liveness["waitingOn"], "scope-approval")

    def test_scope_approval_clears_the_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track", env=env)
            _approve_scope(repo, env)
            task = _read_tasks(repo)[0]
            liveness = task_state.task_liveness(repo, task)
        self.assertIsNone(liveness["waitingOn"])
        self.assertEqual(task_state.next_command(task, liveness), "/axon:execute TASK-1")

    def test_rejected_scope_still_waits(self):
        task = {"id": "TASK-1", "status": "active", "step": "ready",
                "approvals": {"scope": {"decision": "rejected", "note": "no"}}}
        liveness = task_state.task_liveness(pathlib.Path("/nonexistent"), task)
        self.assertEqual(liveness["waitingOn"], "scope-approval")

    def test_preflight_next_command_routes_to_task_show(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track", env=env)
            payload = json.loads(run_cli(repo, "preflight", "TASK-1", env=env))
        context = payload["requestedTask"]
        self.assertEqual(context["nextCommand"], "/axon:task show TASK-1")
        self.assertEqual(context["waitingOn"], "scope-approval")

    def test_paused_task_ignores_scope_wait(self):
        task = {"id": "TASK-1", "status": "paused", "step": "ready", "approvals": {}}
        liveness = task_state.task_liveness(pathlib.Path("/nonexistent"), task)
        self.assertEqual(task_state.next_command(task, liveness),
                         "/axon:task resume TASK-1")

    def test_doctor_reports_then_clears(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track", env=env)
            before = json.loads(run_cli(repo, "doctor", env=env))
            _approve_scope(repo, env)
            after = json.loads(run_cli(repo, "doctor", env=env))
        codes = lambda payload: {issue["code"] for issue in payload["issues"]}
        self.assertIn("ready_without_scope_approval", codes(before))
        self.assertNotIn("ready_without_scope_approval", codes(after))


class ExternalMergeLivenessTest(unittest.TestCase):
    def test_ship_step_with_pr_ref_and_gate_marker_waits_on_external_merge(self):
        task = {"id": "TASK-001", "status": "active", "step": "ship",
                "prRef": "!114", "shipGate": {"gateKind": "external-mr"}}
        result = task_state.task_liveness(pathlib.Path("/nonexistent"), task)
        self.assertEqual(result["waitingOn"], "external-merge")
        self.assertEqual(result["detail"]["prRef"], "!114")
        self.assertEqual(result["visibility"], "observed")

    def test_ship_step_without_pr_ref_does_not_wait_on_external_merge(self):
        task = {"id": "TASK-001", "status": "active", "step": "ship",
                "shipGate": {"gateKind": "external-mr"}}
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _repo_with_identity(tmp)
            result = task_state.task_liveness(repo, task)
        self.assertNotEqual(result["waitingOn"], "external-merge")

    def test_terminal_task_never_reports_waiting(self):
        task = {"id": "TASK-001", "status": "completed", "step": "done",
                "prRef": "!114", "shipGate": {"gateKind": "external-mr"}}
        result = task_state.task_liveness(pathlib.Path("/nonexistent"), task)
        self.assertIsNone(result["waitingOn"])


class StaleEvidenceLivenessTest(unittest.TestCase):
    def test_review_step_without_evidence_waits_on_stale_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track",
                    env=env)
            task = _read_tasks(repo)[0]
            task["step"] = "review"
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["waitingOn"], "stale-evidence")
        self.assertIn("stale", result["detail"])
        self.assertNotIn("_workspacePayload", result["detail"]["reasons"])

    def test_fresh_evidence_at_ship_step_reports_no_waiting(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track",
                    env=env)
            _force_step(repo, "review")
            make_shippable(repo, _read_tasks(repo)[0]["id"])
            task = _read_tasks(repo)[0]
            task["step"] = "ship"
            result = task_state.task_liveness(repo, task)
        self.assertIsNone(result["waitingOn"])

    def test_external_merge_outranks_stale_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track",
                    env=env)
            task = _read_tasks(repo)[0]
            task["step"] = "ship"
            task["prRef"] = "!114"
            task["shipGate"] = {"gateKind": "external-mr"}
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["waitingOn"], "external-merge")


def _write_lease_file(repo, task_id, expires_at):
    path = task_state.lease_path(repo, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "taskId": task_id, "holder": "test", "expiresAt": expires_at,
    }), encoding="utf-8")


class StalledRunLivenessTest(unittest.TestCase):
    def _executing_task(self, repo, env):
        run_cli(repo, "create", "--title", "t", "--preset", "fast-track",
                env=env)
        _approve_scope(repo, env)
        task = _read_tasks(repo)[0]
        task["step"] = "executing"
        return task

    def _write_run(self, repo, task_id, status, deadline_at):
        path = task_state.run_path(repo, task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "runId": "run-test", "taskId": task_id, "status": status,
            "deadlineAt": deadline_at,
        }), encoding="utf-8")

    def _write_lease(self, repo, task_id, expires_at):
        _write_lease_file(repo, task_id, expires_at)

    def test_run_past_its_deadline_is_a_stalled_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            self._write_run(repo, task["id"], "running", _shifted(minutes=-5))
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["waitingOn"], "stalled-run")
        self.assertEqual(result["detail"]["runId"], "run-test")
        self.assertEqual(result["visibility"], "observed")

    def test_run_inside_its_deadline_is_not_stalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            self._write_run(repo, task["id"], "running", _shifted(minutes=30))
            result = task_state.task_liveness(repo, task)
        self.assertIsNone(result["waitingOn"])
        self.assertEqual(result["visibility"], "observed")

    def test_stopped_run_is_not_stalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            self._write_run(repo, task["id"], "stopped", _shifted(minutes=-5))
            result = task_state.task_liveness(repo, task)
        self.assertIsNone(result["waitingOn"])

    def test_expired_lease_file_is_a_stalled_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            self._write_lease(repo, task["id"], _shifted(minutes=-1))
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["waitingOn"], "stalled-run")
        self.assertTrue(result["detail"]["leaseExpired"])

    def test_live_lease_file_is_not_stalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            self._write_lease(repo, task["id"], _shifted(minutes=10))
            result = task_state.task_liveness(repo, task)
        self.assertIsNone(result["waitingOn"])

    def test_expired_lease_file_is_not_quarantined_by_the_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            self._write_lease(repo, task["id"], _shifted(minutes=-1))
            task_state.task_liveness(repo, task)
            self.assertTrue(task_state.lease_path(repo, task["id"]).exists())

    def test_stopped_run_with_expired_lease_is_not_stalled(self):
        # `run stop` keeps the session lease; once it expires the resolved run
        # must not come back as stalled.
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            self._write_run(repo, task["id"], "running", _shifted(minutes=30))
            path = task_state.run_path(repo, task["id"])
            record = json.loads(path.read_text(encoding="utf-8"))
            record.update(status="stopped", stopReason="completed",
                          stoppedAt=_shifted(minutes=-2))
            path.write_text(json.dumps(record), encoding="utf-8")
            self._write_lease(repo, task["id"], _shifted(minutes=-1))
            result = task_state.task_liveness(repo, task)
        self.assertIsNone(result["waitingOn"])
        self.assertEqual(result["visibility"], "observed")

    def test_unreadable_run_with_expired_lease_stays_stalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            path = task_state.run_path(repo, task["id"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{not json", encoding="utf-8")
            self._write_lease(repo, task["id"], _shifted(minutes=-1))
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["waitingOn"], "stalled-run")

    def test_unreadable_run_record_is_unknown_not_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._executing_task(repo, env)
            path = task_state.run_path(repo, task["id"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{not json", encoding="utf-8")
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["visibility"], "unknown")
        self.assertIsNone(result["waitingOn"])

    def test_running_record_without_a_usable_deadline_is_unknown(self):
        for deadline in (None, "", "not-a-date", "2026-07-30T09:00:00"):
            with self.subTest(deadline=deadline):
                with tempfile.TemporaryDirectory() as tmp:
                    repo, env = _repo_with_identity(tmp)
                    task = self._executing_task(repo, env)
                    self._write_run(repo, task["id"], "running", deadline)
                    result = task_state.task_liveness(repo, task)
                self.assertEqual(result["visibility"], "unknown")
                self.assertIsNone(result["waitingOn"])


class LivenessDegradeTest(unittest.TestCase):
    def test_executing_task_with_no_runtime_evidence_is_unknown_not_stalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track",
                    env=env)
            _approve_scope(repo, env)
            task = _read_tasks(repo)[0]
            task["step"] = "executing"
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["visibility"], "unknown")
        self.assertIsNone(result["waitingOn"])


class MachineLocalWorkspaceVisibilityTest(unittest.TestCase):
    """`workspace` is the one stale kind this machine can invent on its own."""

    def _default_branch_task_at_review(self, repo, env, with_baseline=True):
        # Without a confirmed default branch every workspace probe stops at
        # `missing_default_branch`, which is not the fault under test.
        run_cli(repo, "default-branch", "set", "--branch", "main", env=env)
        run_cli(repo, "create", "--title", "t", "--preset", "fast-track", env=env)
        path = repo / ".planning" / "state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        task = state["tasks"][0]
        task["step"] = "review"
        workspace = dict(task.get("workspace") or {})
        workspace["executionScope"] = "default-branch"
        if with_baseline:
            workspace["preExecuteHeadSha"] = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"],
                capture_output=True, text=True, check=True).stdout.strip()
        else:
            workspace.pop("preExecuteHeadSha", None)
        task["workspace"] = workspace
        path.write_text(json.dumps(state), encoding="utf-8")
        return task

    def test_wrong_branch_checkout_is_reported_as_unknown_not_observed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._default_branch_task_at_review(repo, env)
            subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b",
                            "somewhere-else"], check=True)
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["waitingOn"], "stale-evidence")
        self.assertEqual(result["detail"]["stale"], ["workspace"])
        self.assertEqual(result["visibility"], "unknown")

    def test_a_durable_workspace_fault_stays_observed(self):
        """A missing pre-execute baseline is a fact about the task record itself,
        not about which branch this checkout happens to be on."""
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            task = self._default_branch_task_at_review(
                repo, env, with_baseline=False)
            result = task_state.task_liveness(repo, task)
        self.assertEqual(result["detail"]["stale"], ["workspace"])
        self.assertEqual(result["visibility"], "observed")


class NextCommandRoutingTest(unittest.TestCase):
    def _task(self, step):
        return {"id": "TASK-001", "status": "active", "step": step}

    def _stale(self, *kinds):
        return {"waitingOn": "stale-evidence",
                "detail": {"stale": list(kinds), "reasons": {}},
                "visibility": "observed"}

    def test_stale_verify_routes_to_verify(self):
        self.assertEqual(
            task_state.next_command(self._task("ship"), self._stale("verify")),
            "/axon:verify TASK-001")

    def test_stale_user_readiness_routes_to_review(self):
        self.assertEqual(
            task_state.next_command(self._task("review"),
                                    self._stale("userReadiness")),
            "/axon:review TASK-001")

    def test_stale_workspace_routes_to_execute(self):
        for step in ("ready", "executing"):
            with self.subTest(step=step):
                self.assertEqual(
                    task_state.next_command(self._task(step),
                                            self._stale("workspace")),
                    "/axon:execute TASK-001")

    def test_workspace_validate_payload_routes_by_step(self):
        # TASK-490 review F1: the validate payloads /axon:review surfaces must
        # follow the same step rule as the repair table.
        for step, expected in (("executing", "/axon:execute TASK-001"),
                               ("review", "/axon:task show TASK-001"),
                               ("ship", "/axon:task show TASK-001")):
            with self.subTest(step=step):
                with contextlib.redirect_stderr(io.StringIO()), \
                        self.assertRaises(task_state.InvalidExecutionWorkspace) as raised:
                    task_state.fail_invalid_execution_workspace(
                        self._task(step), "worktree", [{"code": "x"}])
                self.assertEqual(raised.exception.payload["nextCommand"], expected)

    def test_stale_workspace_after_execute_routes_to_task_show(self):
        # TASK-490: /axon:execute refuses review/ship, so it is never offered there.
        for step in ("review", "ship"):
            with self.subTest(step=step):
                self.assertEqual(
                    task_state.next_command(self._task(step),
                                            self._stale("workspace")),
                    "/axon:task show TASK-001")

    def test_a_repair_the_current_step_cannot_reach_is_not_offered(self):
        """Routing must never name a command whose own guard refuses the task.

        /axon:review requires step=review and /axon:ship requires step=ship, so a
        cross-step repair is dropped in favour of the step command that owns the
        recovery path."""
        for step, kind in (("ship", "review"), ("ship", "userReadiness"),
                           ("review", "base")):
            with self.subTest(step=step, kind=kind):
                routed = task_state.next_command(self._task(step),
                                                 self._stale(kind))
                self.assertEqual(routed, f"/axon:{step} TASK-001")

    def test_every_routed_command_accepts_the_step_it_is_offered_at(self):
        """Exhaustive guard: no (step, stale kind) pair may route to a command
        whose documented step guard excludes that step."""
        guarded = {"review": {"review"}, "ship": {"ship"},
                   "execute": {"ready", "executing"}}
        kinds = [kind for kind, _, _ in task_state.STALE_EVIDENCE_REPAIR]
        for step in ("ready", "executing", "review", "ship"):
            for kind in kinds:
                with self.subTest(step=step, kind=kind):
                    routed = task_state.next_command(self._task(step),
                                                     self._stale(kind))
                    command = routed.split()[0].removeprefix("/axon:")
                    accepted = guarded.get(command)
                    if accepted is not None:
                        self.assertIn(step, accepted)

    def test_stale_base_routes_to_ship(self):
        self.assertEqual(
            task_state.next_command(self._task("ship"), self._stale("base")),
            "/axon:ship TASK-001")

    def test_verify_wins_when_several_evidence_kinds_are_stale(self):
        self.assertEqual(
            task_state.next_command(self._task("ship"),
                                    self._stale("base", "review", "verify")),
            "/axon:verify TASK-001")

    def test_review_step_prefers_review_over_verify(self):
        """Vừa tới review, chưa ghi gì: phải đi review trước, không phải verify.

        Verify trước là thứ tự đắt tiền — review sau đó tìm ra Critical thì
        headSha đổi và verify vừa chạy hoá đá, phải chạy lại toàn bộ suite.
        Cổng review→ship đòi CẢ HAI evidence trên cùng headSha, nên đây không
        phải chọn giữa hai việc mà là chọn thứ tự của hai việc bắt buộc."""
        self.assertEqual(
            task_state.next_command(self._task("review"),
                                    self._stale("review", "verify")),
            "/axon:review TASK-001")

    def test_ship_step_still_prefers_verify(self):
        """Ràng buộc ngược. Ở ship, guard của /axon:review từ chối step này nên
        verify vẫn phải thắng. Test này giữ đường ship khỏi một lần đảo bảng
        quá tay — phương án 'entry có guard thắng entry không guard' làm đỏ
        đúng chỗ này."""
        self.assertEqual(
            task_state.next_command(self._task("ship"),
                                    self._stale("review", "verify")),
            "/axon:verify TASK-001")

    def test_external_merge_keeps_the_ship_command(self):
        liveness = {"waitingOn": "external-merge",
                    "detail": {"prRef": "!114"}, "visibility": "observed"}
        self.assertEqual(
            task_state.next_command(self._task("ship"), liveness),
            "/axon:ship TASK-001")

    def test_omitting_liveness_preserves_the_previous_behaviour(self):
        for step, expected in (("plan", "/axon:plan TASK-001"),
                               ("ready", "/axon:execute TASK-001"),
                               ("review", "/axon:review TASK-001"),
                               ("ship", "/axon:ship TASK-001")):
            with self.subTest(step=step):
                self.assertEqual(
                    task_state.next_command(self._task(step)), expected)

    def test_paused_status_ignores_liveness(self):
        task = {"id": "TASK-001", "status": "paused", "step": "ship"}
        self.assertEqual(
            task_state.next_command(task, self._stale("verify")),
            "/axon:task resume TASK-001")

    def test_lifecycle_view_exposes_waiting_on_and_visibility(self):
        liveness = {"waitingOn": "external-merge",
                    "detail": {"prRef": "!114"}, "visibility": "observed"}
        view = task_state.lifecycle_view(self._task("ship"), None, liveness)
        self.assertEqual(view["waitingOn"], "external-merge")
        self.assertEqual(view["visibility"], "observed")

    def test_lifecycle_view_without_liveness_reports_unknown_visibility(self):
        """No probe ran, so the view must not claim one did.

        Reporting "observed" here would be the same dishonest degrade the spec
        forbids for the gitignored runtime directory, one layer up."""
        view = task_state.lifecycle_view(self._task("ship"), None)
        self.assertIsNone(view["waitingOn"])
        self.assertEqual(view["visibility"], "unknown")


def _park_task_at_open_mr(repo):
    """Move the single task to an already-created-MR state at step=ship."""
    path = repo / ".planning" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["tasks"][0]["step"] = "ship"
    state["tasks"][0]["prRef"] = "!114"
    state["tasks"][0]["shipGate"] = {"gateKind": "external-mr"}
    path.write_text(json.dumps(state), encoding="utf-8")


class PreflightLivenessTest(unittest.TestCase):
    def test_preflight_task_context_carries_waiting_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track",
                    env=env)
            _park_task_at_open_mr(repo)
            payload = json.loads(run_cli(repo, "preflight", env=env))
        context = payload["candidates"][0]
        self.assertEqual(context["waitingOn"], "external-merge")
        self.assertEqual(context["visibility"], "observed")


    def test_preflight_after_run_stop_with_expired_lease_is_not_stalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track",
                    env=env)
            _approve_scope(repo, env)
            _force_step(repo, "executing")
            run_cli(repo, "run", "TASK-1", "start", env=env)
            run_cli(repo, "run", "TASK-1", "stop", "--reason", "completed", env=env)
            _write_lease_file(repo, "TASK-1", _shifted(minutes=-1))
            payload = json.loads(run_cli(repo, "preflight", env=env))
        self.assertIsNone(payload["candidates"][0]["waitingOn"])


class ReportLivenessTest(unittest.TestCase):
    def _repo_with_open_mr_task(self, tmp):
        repo, env = _repo_with_identity(tmp)
        run_cli(repo, "create", "--title", "t", "--preset", "fast-track", env=env)
        _park_task_at_open_mr(repo)
        return repo, env

    def test_report_row_carries_waiting_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = self._repo_with_open_mr_task(tmp)
            payload = json.loads(run_cli(repo, "report", "--json", env=env))
        self.assertEqual(payload["tasks"][0]["waitingOn"], "external-merge")

    def test_report_table_shows_the_awaiting_mr_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = self._repo_with_open_mr_task(tmp)
            output = run_cli(repo, "report", env=env)
        self.assertIn("awaiting-mr", output)


class CrossSurfaceAgreementTest(unittest.TestCase):
    """Every read surface must give the same answer for the same task.

    This is the invariant the first round broke: `show`/`continue`/`history`/
    session-brief did not probe liveness, so they contradicted `report` and
    `preflight` about the same task at the same revision."""

    def _repo_with_stale_review_task(self, tmp):
        repo, env = _repo_with_identity(tmp)
        run_cli(repo, "create", "--title", "t", "--preset", "fast-track", env=env)
        _force_step(repo, "review")
        return repo, env

    def test_all_read_surfaces_agree_on_liveness(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = self._repo_with_stale_review_task(tmp)
            task_id = _read_tasks(repo)[0]["id"]
            show = json.loads(run_cli(repo, "status", task_id, "--json", env=env))
            report = json.loads(run_cli(repo, "report", "--json", env=env))
            preflight = json.loads(run_cli(repo, "preflight", task_id, env=env))
            brief = json.loads(run_cli(repo, "session-brief", env=env))
        row = next(item for item in report["tasks"] if item["id"] == task_id)
        context = preflight["requestedTask"]
        surfaces = {"status": show, "report": row, "preflight": context,
                    "session-brief": brief["activeTask"]}
        for name, surface in surfaces.items():
            for field in ("nextCommand", "waitingOn", "visibility"):
                with self.subTest(surface=name, field=field):
                    self.assertEqual(surface[field], show[field])

    def test_continue_routes_by_liveness_like_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = self._repo_with_stale_review_task(tmp)
            task_id = _read_tasks(repo)[0]["id"]
            resumed = json.loads(run_cli(repo, "continue", task_id, env=env))
            preflight = json.loads(run_cli(repo, "preflight", task_id, env=env))
        self.assertEqual(resumed["nextCommand"],
                         preflight["requestedTask"]["nextCommand"])


class PreflightLivenessCostTest(unittest.TestCase):
    def test_one_preflight_probes_each_task_once(self):
        """Preflight lists a task in several slots; probing per slot would run
        user_readiness_freshness (several git calls) once per slot, before every
        stateful command."""
        with tempfile.TemporaryDirectory() as tmp:
            repo, env = _repo_with_identity(tmp)
            run_cli(repo, "create", "--title", "t", "--preset", "fast-track",
                    env=env)
            _force_step(repo, "review")
            task_id = _read_tasks(repo)[0]["id"]
            calls = []
            original = task_state.task_liveness

            def counting(repo_arg, task, *rest):
                # TASK-194: task_context now also hands its per-payload cache over.
                calls.append(task["id"])
                return original(repo_arg, task, *rest)

            task_state.task_liveness = counting
            try:
                payload = task_state.preflight_data(repo, task_id)
            finally:
                task_state.task_liveness = original
        self.assertEqual(calls.count(task_id), 1)
        self.assertEqual(payload["requestedTask"]["waitingOn"], "stale-evidence")


class ShipContractLivenessTest(unittest.TestCase):
    def test_ship_command_documents_the_external_merge_shortcut(self):
        doc = (pathlib.Path(__file__).parents[1] / "commands" / "ship.md").read_text(
            encoding="utf-8")
        self.assertIn("waitingOn=external-merge", doc)
        self.assertIn("pr-merged", doc)


if __name__ == "__main__":
    unittest.main()
