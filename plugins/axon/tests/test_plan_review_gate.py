"""Cổng review kế hoạch: verb `plan-review` và guard fail-closed ở `approval --gate plan`.

Mọi ca đều lái CLI thật qua subprocess trên một repo tạm, vì thứ cần chứng minh là
hành vi của engine với người gọi bên ngoài, không phải hình dạng hàm bên trong.
"""

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
CLI = SCRIPTS / "task_state.py"
PLUGIN = pathlib.Path(__file__).parents[1]

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from task_state_test_helpers import task_state  # noqa: E402


def run(repo, *args):
    return subprocess.run(
        [sys.executable, str(CLI), "--repo", str(repo), *args],
        capture_output=True, text=True)


class PlanReviewBase(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@t.co"],
                       cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=self.repo, check=True)
        run(self.repo, "init")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def make_task(self, preset="full"):
        created = run(self.repo, "create", "--title", "Cong review ke hoach",
                      "--slug", "plan-review-probe", "--preset", preset,
                      "--owner", "tester")
        task_id = created.stdout.strip()
        self.assertTrue(task_id.startswith("TASK-"), created.stderr)
        run(self.repo, "approval", task_id, "--gate", "scope",
            "--decision", "approved", "--by", "user")
        run(self.repo, "transition", task_id, "--to", "discuss")
        run(self.repo, "approval", task_id, "--gate", "design",
            "--decision", "approved", "--by", "user")
        run(self.repo, "approval", task_id, "--gate", "spec",
            "--decision", "approved", "--by", "user")
        run(self.repo, "transition", task_id, "--to", "plan")
        return task_id

    def write_plan(self, task_id, text):
        path = self.repo / ".planning" / "tasks" / task_id / "plan.md"
        path.write_text(text, encoding="utf-8")
        return path


class PlanReviewRecordTest(PlanReviewBase):
    def test_status_reports_no_review_before_any_record(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        data = json.loads(run(self.repo, "plan-review", task_id, "status").stdout)
        self.assertIsNone(data["status"])
        self.assertFalse(data["fresh"])

    def test_record_pass_binds_to_current_plan_sha(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "plan-review", task_id, "record",
            "--status", "PASS", "--by", "plan-reviewer", "--findings", "0")
        data = json.loads(run(self.repo, "plan-review", task_id, "status").stdout)
        self.assertEqual(data["status"], "PASS")
        self.assertTrue(data["fresh"])
        self.assertEqual(data["planSha"], data["currentPlanSha"])

    def test_editing_plan_after_record_makes_review_stale(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "plan-review", task_id, "record",
            "--status", "PASS", "--by", "plan-reviewer", "--findings", "0")
        self.write_plan(task_id, "# plan v2 doi noi dung\n")
        data = json.loads(run(self.repo, "plan-review", task_id, "status").stdout)
        self.assertEqual(data["status"], "PASS")
        self.assertFalse(data["fresh"])

    def test_record_without_plan_file_is_refused(self):
        task_id = self.make_task()
        result = run(self.repo, "plan-review", task_id, "record",
                     "--status", "PASS", "--by", "plan-reviewer")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("plan.md", result.stderr)

    def test_plan_review_record_reviewed_sha(self):
        task_id = self.make_task()
        plan = self.write_plan(task_id, "# plan v1\n")
        stale = hashlib.sha256(plan.read_bytes()).hexdigest()
        self.write_plan(task_id, "# plan v2 doi noi dung\n")
        result = run(self.repo, "plan-review", task_id, "record", "--status", "PASS",
                     "--by", "plan-reviewer", "--reviewed-sha", stale)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("plan.md changed", result.stderr)
        data = json.loads(run(self.repo, "plan-review", task_id, "status").stdout)
        self.assertIsNone(data["status"])
        current = hashlib.sha256(plan.read_bytes()).hexdigest()
        result = run(self.repo, "plan-review", task_id, "record", "--status", "PASS",
                     "--by", "plan-reviewer", "--reviewed-sha", current)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(run(self.repo, "plan-review", task_id, "status").stdout)
        self.assertEqual(data["status"], "PASS")
        self.assertTrue(data["fresh"])

    def test_unknown_status_is_refused(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        result = run(self.repo, "plan-review", task_id, "record",
                     "--status", "MAYBE", "--by", "plan-reviewer")
        self.assertNotEqual(result.returncode, 0)
        # Không chấp nhận "đỏ vì bất cứ lý do gì": thông báo phải nêu đúng tập
        # giá trị hợp lệ, nếu không ca này vẫn xanh trên bản chưa có verb.
        self.assertIn("PASS", result.stderr)
        self.assertIn("CHANGES", result.stderr)
        self.assertIn("SKIPPED", result.stderr)

    def record_in_process(self, task_id, status="PASS", by="plan-reviewer"):
        """Call the engine verb directly so the refusal's `reason` is observable."""
        args = argparse.Namespace(
            repo=str(self.repo), task_id=task_id, action="record", status=status,
            by=by, findings=None, note=None)
        with self.assertRaises(task_state.AxonRefusal) as ctx:
            task_state.cmd_plan_review(args)
        return ctx.exception

    def test_approved_status_is_refused_with_approval_hint(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        for value in ("APPROVED", "approved"):
            result = run(self.repo, "plan-review", task_id, "record",
                         "--status", value, "--by", "plan-reviewer")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--status must be one of PASS|CHANGES|SKIPPED", result.stderr)
            self.assertIn("approval", result.stderr)
            self.assertIn("--gate plan --decision approved", result.stderr)
        exc = self.record_in_process(task_id, status="APPROVED")
        self.assertEqual(exc.reason, "usage.argument")
        self.assertTrue(task_state.axon_core.is_usage_refusal(exc.reason))

    def test_lowercase_status_is_refused_with_case_hint(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        result = run(self.repo, "plan-review", task_id, "record",
                     "--status", "pass", "--by", "plan-reviewer")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--status must be one of PASS|CHANGES|SKIPPED", result.stderr)
        self.assertIn("upper-case", result.stderr)
        self.assertIn("PASS", result.stderr)
        self.assertNotIn("--decision approved", result.stderr)
        exc = self.record_in_process(task_id, status="pass")
        self.assertEqual(exc.reason, "usage.argument")

    def test_approved_is_not_an_alias_for_pass(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "plan-review", task_id, "record",
            "--status", "APPROVED", "--by", "plan-reviewer")
        status = json.loads(run(self.repo, "plan-review", task_id, "status").stdout)
        self.assertNotIn("PASS", json.dumps(status))
        self.assertNotIn("APPROVED", json.dumps(status))

    def test_missing_by_is_usage_refusal(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        exc = self.record_in_process(task_id, by=None)
        self.assertEqual(exc.reason, "usage.argument")

    def test_missing_plan_is_usage_refusal(self):
        task_id = self.make_task()
        exc = self.record_in_process(task_id)
        self.assertEqual(exc.reason, "usage.argument")

    def test_missing_by_is_refused(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        result = run(self.repo, "plan-review", task_id, "record",
                     "--status", "PASS")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--by", result.stderr)

    def test_terminal_task_cannot_record_a_plan_review(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        cancelled = run(self.repo, "cancel", task_id, "--reason", "no longer needed")
        self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
        result = run(self.repo, "plan-review", task_id, "record",
                     "--status", "PASS", "--by", "plan-reviewer")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("terminal", result.stderr)


class PlanScopeCheckTest(PlanReviewBase):
    PLAN = ("# plan\n\n**Files:**\n- Modify: `plugins/axon/x.py:10-20`\n"
            "- Create: `outside/x.py`\n")

    def set_scope(self, task_id, scope):
        state_file = self.repo / ".planning" / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        next(t for t in state["tasks"] if t["id"] == task_id)["fileScope"] = scope
        state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def scope_check(self, task_id):
        result = run(self.repo, "plan-review", task_id, "scope-check")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_extraction_bullets_suffix_and_non_paths(self):
        text = ("# plan\nProse names `prose/p.py`.\n\n**Files:**\n\n"
                "- Create: `a/new.py`\n- Modify: `a/b.py:123-145`\n"
                "* Test: `tests/t.py` and `docs/d.md:7`\n- Modify: `foo`\n"
                "- Modify: `a/b.py`\n\nAfter the block.\n- Modify: `late/l.py`\n"
                "```text\n**Files:**\n- Modify: `fence/f.py`\n```\n")
        self.assertEqual(task_state.plan_files_from_text(text),
                         ["a/new.py", "a/b.py", "tests/t.py", "docs/d.md"])

    def test_plan_without_files_bullets_gives_empty(self):
        self.assertEqual(task_state.plan_files_from_text("# plan\nstep\n"), [])

    def test_scope_check_lists_out_of_scope_file(self):
        task_id = self.make_task()
        self.set_scope(task_id, ["plugins/axon/**"])
        self.write_plan(task_id, self.PLAN)
        data = self.scope_check(task_id)
        self.assertEqual(data["planFiles"], ["plugins/axon/x.py", "outside/x.py"])
        self.assertEqual(data["outOfScope"], ["outside/x.py"])
        status = json.loads(run(self.repo, "plan-review", task_id, "status").stdout)
        self.assertIsNone(status["status"])

    def test_scope_check_in_scope_plan_is_empty(self):
        task_id = self.make_task()
        self.set_scope(task_id, ["plugins/axon/**", "outside/x.py"])
        self.write_plan(task_id, self.PLAN)
        self.assertEqual(self.scope_check(task_id)["outOfScope"], [])

    def test_scope_check_empty_file_scope_flags_every_file(self):
        task_id = self.make_task()
        self.set_scope(task_id, [])
        self.write_plan(task_id, self.PLAN)
        data = self.scope_check(task_id)
        self.assertEqual(data["outOfScope"], data["planFiles"])
        self.assertEqual(len(data["planFiles"]), 2)

    def test_scope_check_planning_path_is_out_of_scope(self):
        task_id = self.make_task()
        self.set_scope(task_id, ["**"])
        self.write_plan(task_id, "**Files:**\n- Modify: `.planning/state.json`\n")
        self.assertEqual(self.scope_check(task_id)["outOfScope"], [".planning/state.json"])

    def test_scope_check_without_plan_fails(self):
        task_id = self.make_task()
        result = run(self.repo, "plan-review", task_id, "scope-check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("plan.md", result.stderr)


class PlanReviewGateTest(PlanReviewBase):
    def approve_plan(self, task_id):
        return run(self.repo, "approval", task_id, "--gate", "plan",
                   "--decision", "approved", "--by", "user")

    def test_plan_gate_refuses_without_review(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        result = self.approve_plan(task_id)
        self.assertEqual(result.returncode, 2)
        self.assertIn("plan_review_missing", result.stderr)

    def test_plan_gate_allows_after_pass(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "plan-review", task_id, "record",
            "--status", "PASS", "--by", "plan-reviewer", "--findings", "0")
        self.assertEqual(self.approve_plan(task_id).returncode, 0)

    def test_plan_gate_refuses_stale_review(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "plan-review", task_id, "record",
            "--status", "PASS", "--by", "plan-reviewer", "--findings", "0")
        self.write_plan(task_id, "# plan v2\n")
        result = self.approve_plan(task_id)
        self.assertEqual(result.returncode, 2)
        self.assertIn("plan_review_stale", result.stderr)

    def test_plan_gate_refuses_changes_verdict(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "plan-review", task_id, "record",
            "--status", "CHANGES", "--by", "plan-reviewer", "--findings", "2")
        result = self.approve_plan(task_id)
        self.assertEqual(result.returncode, 2)
        self.assertIn("plan_review_changes_required", result.stderr)

    def test_skipped_by_user_is_accepted(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "plan-review", task_id, "record",
            "--status", "SKIPPED", "--by", "user", "--note", "task nho")
        self.assertEqual(self.approve_plan(task_id).returncode, 0)

    def test_skipped_by_agent_is_refused(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "plan-review", task_id, "record",
            "--status", "SKIPPED", "--by", "plan",
            "--note", "khong dung duoc subagent")
        result = self.approve_plan(task_id)
        self.assertEqual(result.returncode, 2)
        self.assertIn("plan_review_skip_unauthorized", result.stderr)

    def test_rejecting_the_plan_gate_is_never_blocked(self):
        # Cổng chỉ chặn đường CẤP phép. Một lần từ chối phải luôn ghi được, nếu
        # không người dùng mất cách nói "kế hoạch này hỏng".
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        result = run(self.repo, "approval", task_id, "--gate", "plan",
                     "--decision", "rejected", "--by", "user")
        self.assertEqual(result.returncode, 0)

    def test_fast_track_preset_does_not_require_review(self):
        task_id = self.make_task(preset="fast-track")
        self.write_plan(task_id, "# plan v1\n")
        self.assertEqual(self.approve_plan(task_id).returncode, 0)

    def test_rule_can_turn_the_gate_off(self):
        task_id = self.make_task()
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "policy", "rule", "add", "--id", "no-plan-review",
            "--scope", "plan.review", "--op", "lock", "--value", "skip")
        self.assertEqual(self.approve_plan(task_id).returncode, 0)

    def test_rule_can_turn_the_gate_on_for_fast_track(self):
        task_id = self.make_task(preset="fast-track")
        self.write_plan(task_id, "# plan v1\n")
        run(self.repo, "policy", "rule", "add", "--id", "always-plan-review",
            "--scope", "plan.review", "--op", "lock", "--value", "required")
        result = self.approve_plan(task_id)
        self.assertEqual(result.returncode, 2)
        self.assertIn("plan_review_missing", result.stderr)


class PlanReviewContractTest(unittest.TestCase):
    def test_agent_file_exists_and_is_read_only(self):
        text = (PLUGIN / "agents" / "plan-reviewer.md").read_text(encoding="utf-8")
        self.assertIn("plan-reviewer", text)
        frontmatter = text.split("---")[1]
        self.assertNotIn("Write", frontmatter)
        self.assertNotIn("Edit", frontmatter)

    def test_plan_command_dispatches_and_records(self):
        text = (PLUGIN / "commands" / "plan.md").read_text(encoding="utf-8")
        self.assertIn("plan-reviewer", text)
        self.assertIn("plan-review", text)
        self.assertIn("--skip-plan-review", text)

    def test_orchestrated_authoring_covers_the_gate(self):
        text = (PLUGIN / "skills" / "orchestrated-authoring" / "SKILL.md").read_text(
            encoding="utf-8")
        self.assertIn("plan-review", text)

    def test_degrade_is_honest_not_silent(self):
        text = (PLUGIN / "commands" / "plan.md").read_text(encoding="utf-8")
        self.assertIn("SKIPPED", text)
        self.assertIn("--by user", text)


    def test_reviewer_reports_out_of_scope_files(self):
        text = (PLUGIN / "agents" / "plan-reviewer.md").read_text(encoding="utf-8")
        self.assertIn("outOfScope", text)
        self.assertIn("Plan scope check", text)
        self.assertIn("fileScope is empty", text)
        plan = (PLUGIN / "commands" / "plan.md").read_text(encoding="utf-8")
        self.assertIn("scope-check", plan)


if __name__ == "__main__":
    unittest.main()
