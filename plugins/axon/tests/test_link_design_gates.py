"""TASK-240: optional per-link design gates on --link-to."""
import contextlib
import io
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (
    install_fake_github_identity,
    make_temp_repos,
    run_cli,
    task_state,
)

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


class LinkGateParseTest(unittest.TestCase):
    """Task 1: gate grammar + link storage."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.a, self.b = make_temp_repos(self.temp.name, 2)
        self.peer_id = "TASK-001"

    def tearDown(self):
        self.temp.cleanup()

    def _parse(self, raw: str):
        return task_state.parse_link_to_backrefs(self.a, raw)

    def test_default_design_gates_map_is_local_to_peer(self):
        self.assertEqual(
            task_state.DEFAULT_DESIGN_GATES,
            {"plan": "spec", "executing": "plan", "ship": "ship"},
        )

    def test_parse_gates_unicode_arrow_stores_local_keys(self):
        links = self._parse(
            f"{self.b}|{self.peer_id}|downstream|gates:spec→plan;plan→executing")
        self.assertEqual(len(links), 1)
        self.assertEqual(
            links[0]["gates"],
            {"plan": "spec", "executing": "plan"},
        )
        self.assertFalse(links[0]["contractDependency"])

    def test_parse_gates_ascii_arrow(self):
        links = self._parse(
            f"{self.b}|{self.peer_id}|downstream|gates:spec->plan")
        self.assertEqual(links[0]["gates"], {"plan": "spec"})

    def test_parse_contract_then_gates(self):
        links = self._parse(
            f"{self.b}|{self.peer_id}|downstream|contract|gates:completed→executing")
        self.assertTrue(links[0]["contractDependency"])
        self.assertEqual(links[0]["gates"], {"executing": "completed"})

    def test_parse_gates_then_contract(self):
        links = self._parse(
            f"{self.b}|{self.peer_id}|downstream|gates:ship→ship|contract")
        self.assertTrue(links[0]["contractDependency"])
        self.assertEqual(links[0]["gates"], {"ship": "ship"})

    def test_omitted_gates_is_none(self):
        links = self._parse(f"{self.b}|{self.peer_id}|downstream")
        self.assertIsNone(links[0]["gates"])
        self.assertFalse(links[0]["contractDependency"])

    def test_contract_only_still_gates_none(self):
        links = self._parse(f"{self.b}|{self.peer_id}|downstream|contract")
        self.assertIsNone(links[0]["gates"])
        self.assertTrue(links[0]["contractDependency"])

    def test_comma_inside_gates_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                self._parse(
                    f"{self.b}|{self.peer_id}|downstream|"
                    f"gates:spec→plan,plan→executing")
        self.assertIn("gates:", err.getvalue())

    def test_unknown_trailing_token_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                self._parse(
                    f"{self.b}|{self.peer_id}|downstream|mystery")
        self.assertIn("mystery", err.getvalue())


class LinkGateBlockerTest(unittest.TestCase):
    """Task 2: peer predicate + gate-aware blockers."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.a, self.b = make_temp_repos(self.temp.name, 2)
        self.env_b = install_fake_github_identity(self.b)
        run_cli(self.b, "create", "--title", "filler", "--type", "feature",
                "--preset", "full", env=self.env_b)
        self.peer = run_cli(
            self.b, "create", "--title", "up", "--type", "feature",
            "--preset", "full", env=self.env_b).strip()

    def tearDown(self):
        self.temp.cleanup()

    def _link(self, gates=None):
        link = {
            "repo": str(self.b.resolve()),
            "taskId": self.peer,
            "direction": "downstream",
            "contractDependency": False,
            "gates": gates,
        }
        return {"id": "TASK-1", "links": [link]}

    def _set_peer(self, *, step=None, status=None, approvals=None):
        state = task_state.load_state(self.b)
        peer = task_state.get_task(state, self.peer)
        if step is not None:
            peer["step"] = step
        if status is not None:
            peer["status"] = status
            if status == "completed":
                peer["step"] = "done"
                peer["result"] = "merged"
        if approvals is not None:
            peer["approvals"] = approvals
        task_state.save_state(self.b, state, state["revision"])

    def test_gates_for_link_defaults(self):
        self.assertEqual(
            task_state.gates_for_link({"gates": None}),
            task_state.DEFAULT_DESIGN_GATES,
        )
        self.assertEqual(
            task_state.gates_for_link({"gates": {"executing": "completed"}}),
            {"executing": "completed"},
        )

    def test_gates_for_link_non_dict_returns_none(self):
        self.assertIsNone(task_state.gates_for_link({"gates": "completed→executing"}))

    def test_corrupt_gates_fail_closed(self):
        task = {"id": "TASK-1", "links": [{
            "repo": str(self.b.resolve()), "taskId": self.peer,
            "direction": "downstream", "gates": "not-a-map",
        }]}
        entries = task_state.cross_repo_blockers(self.a, task)
        self.assertTrue(entries[0]["blocking"])
        self.assertEqual(entries[0]["reasonCode"], "link-malformed")

    def test_peer_satisfies_plan_via_step_ready(self):
        peer = {"status": "active", "step": "ready", "approvals": {}}
        self.assertTrue(task_state.peer_satisfies_predicate(peer, "plan"))
        self.assertFalse(task_state.peer_satisfies_predicate(
            {"status": "active", "step": "discuss", "approvals": {}}, "plan"))

    def test_default_map_blocks_executing_when_peer_lacks_plan(self):
        self._set_peer(step="discuss", status="active")
        entries = task_state.cross_repo_blockers(self.a, self._link())
        self.assertTrue(entries[0]["blocking"])
        self.assertEqual(entries[0]["reasonCode"], "peer-gate-unmet")

    def test_peer_ready_satisfies_plan_gate(self):
        self._set_peer(step="ready", status="active")
        entries = task_state.cross_repo_blockers(self.a, self._link())
        self.assertFalse(entries[0]["blocking"])

    def test_completed_predicate_uses_peer_not_completed_code(self):
        self._set_peer(step="ready", status="active")
        entries = task_state.cross_repo_blockers(
            self.a, self._link(gates={"executing": "completed"}))
        self.assertTrue(entries[0]["blocking"])
        self.assertEqual(entries[0]["reasonCode"], "peer-not-completed")

    def test_plan_target_blocked_without_peer_spec(self):
        self._set_peer(step="discuss", status="active", approvals={})
        entries = task_state.cross_repo_blockers(
            self.a, self._link(), target_step="plan")
        self.assertTrue(entries[0]["blocking"])
        self.assertEqual(entries[0]["reasonCode"], "peer-gate-unmet")
        self.assertIn("spec", entries[0]["label"])

    def test_soft_missing_peer_unchanged(self):
        task = {"id": "TASK-1", "links": [{
            "repo": "/no/such/repo", "taskId": "TASK-9",
            "direction": "downstream", "gates": None,
        }]}
        entries = task_state.cross_repo_blockers(self.a, task)
        self.assertFalse(entries[0]["blocking"])
        self.assertTrue(entries[0]["soft"])

    def test_upstream_ignored(self):
        task = {"id": "TASK-1", "links": [{
            "repo": str(self.b.resolve()), "taskId": self.peer,
            "direction": "upstream", "gates": None,
        }]}
        self.assertEqual(task_state.cross_repo_blockers(self.a, task), [])


class LinkGateEnforceTest(unittest.TestCase):
    """Task 3: enforce on plan / executing / ship."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.a, self.b = make_temp_repos(self.temp.name, 2)
        self.env_b = install_fake_github_identity(self.b)
        run_cli(self.b, "create", "--title", "filler", "--type", "feature",
                "--preset", "full", env=self.env_b)
        self.peer = run_cli(
            self.b, "create", "--title", "up", "--type", "feature",
            "--preset", "full", env=self.env_b).strip()

    def tearDown(self):
        self.temp.cleanup()

    def _task(self, gates=None):
        return {"id": "TASK-1", "links": [{
            "repo": str(self.b.resolve()),
            "taskId": self.peer,
            "direction": "downstream",
            "gates": gates,
        }]}

    def _set_peer_step(self, step):
        state = task_state.load_state(self.b)
        peer = task_state.get_task(state, self.peer)
        peer["step"] = step
        task_state.save_state(self.b, state, state["revision"])

    def test_next_design_gate_step_mapping(self):
        self.assertEqual(task_state.next_design_gate_step("discuss"), "plan")
        self.assertEqual(task_state.next_design_gate_step("ready"), "executing")
        self.assertEqual(task_state.next_design_gate_step("review"), "ship")

    def test_enforce_plan_blocked_without_peer_spec(self):
        self._set_peer_step("discuss")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                task_state.enforce_cross_repo_order(
                    self.a, self._task(), target_step="plan")
        self.assertIn("spec", err.getvalue())

    def test_enforce_executing_blocked_without_peer_plan(self):
        self._set_peer_step("discuss")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                task_state.enforce_cross_repo_order(
                    self.a, self._task(), target_step="executing")
        self.assertIn("plan", err.getvalue())

    def test_enforce_ship_blocked_without_peer_ship(self):
        self._set_peer_step("ready")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                task_state.enforce_cross_repo_order(
                    self.a, self._task(), target_step="ship")
        self.assertIn("ship", err.getvalue())

    def test_enforce_executing_ok_when_peer_ready(self):
        self._set_peer_step("ready")
        # Should not raise.
        task_state.enforce_cross_repo_order(
            self.a, self._task(), target_step="executing")


class LinkGateDocsTest(unittest.TestCase):
    """Task 4: docs mention gates grammar + defaults."""

    def test_task_md_documents_gates_and_defaults(self):
        path = (pathlib.Path(__file__).resolve().parents[1]
                / "commands" / "task.md")
        body = path.read_text(encoding="utf-8")
        self.assertIn("gates:", body)
        for token in ("spec", "plan", "executing", "ship"):
            self.assertIn(token, body)
        self.assertIn("completed→executing", body)
        self.assertIn("replaces the whole map", body)
        self.assertIn("Peer predicates", body)

    def test_skill_md_mentions_link_to_gates(self):
        path = (pathlib.Path(__file__).resolve().parents[1]
                / "skills" / "task-state" / "SKILL.md")
        body = path.read_text(encoding="utf-8")
        self.assertIn("gates:", body)
        self.assertIn("--link-to", body)


class LinkGateSmokeTest(unittest.TestCase):
    """Task 5: CLI smoke across two temp peers."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.a, self.b = make_temp_repos(self.temp.name, 2)
        self.env_a = install_fake_github_identity(self.a)
        self.env_b = install_fake_github_identity(self.b)
        run_cli(self.b, "create", "--title", "filler", "--type", "feature",
                "--preset", "full", env=self.env_b)
        self.peer = run_cli(
            self.b, "create", "--title", "up", "--type", "feature",
            "--preset", "full", env=self.env_b).strip()
        self.mine = run_cli(
            self.a, "create", "--title", "down", "--type", "feature",
            "--preset", "full", env=self.env_a).strip()
        run_cli(self.a, "update", self.mine, "--link-to",
                f"{self.b.resolve()}|{self.peer}|downstream", env=self.env_a)

    def tearDown(self):
        self.temp.cleanup()

    def _set_peer_step(self, step):
        state = task_state.load_state(self.b)
        task_state.get_task(state, self.peer)["step"] = step
        task_state.save_state(self.b, state, state["revision"])

    def _set_mine_step(self, step):
        state = task_state.load_state(self.a)
        task_state.get_task(state, self.mine)["step"] = step
        task_state.save_state(self.a, state, state["revision"])

    def _transition(self, *extra):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.a),
             "transition", self.mine, *extra],
            capture_output=True, text=True, env=self.env_a)

    def test_defaults_block_plan_then_executing_until_peer_ready(self):
        self._set_mine_step("discuss")
        self._set_peer_step("discuss")
        bad_plan = self._transition("--to", "plan", "--force")
        self.assertNotEqual(bad_plan.returncode, 0, bad_plan.stderr)
        self.assertIn("spec", bad_plan.stderr)

        self._set_peer_step("plan")  # reached spec
        ok_plan = self._transition("--to", "plan", "--force")
        self.assertEqual(ok_plan.returncode, 0, ok_plan.stderr)

        ok_ready = self._transition("--to", "ready", "--force")
        self.assertEqual(ok_ready.returncode, 0, ok_ready.stderr)

        bad_exec = self._transition("--to", "executing", "--force")
        self.assertNotEqual(bad_exec.returncode, 0, bad_exec.stderr)
        self.assertIn("plan", bad_exec.stderr)

        self._set_peer_step("ready")
        ok_exec = self._transition("--to", "executing", "--force")
        self.assertEqual(ok_exec.returncode, 0, ok_exec.stderr)

    def test_completed_gate_still_blocks_until_peer_completed(self):
        run_cli(self.a, "update", self.mine,
                "--unlink", f"{self.b.resolve()}|{self.peer}",
                "--link-to",
                f"{self.b.resolve()}|{self.peer}|downstream|gates:completed→executing",
                env=self.env_a)
        # Hand-set only before any transition events exist on this task.
        self._set_mine_step("ready")
        self._set_peer_step("ready")
        bad = self._transition("--to", "executing", "--force")
        self.assertNotEqual(bad.returncode, 0, bad.stderr)
        self.assertIn("completed", bad.stderr)


if __name__ == "__main__":
    unittest.main()
