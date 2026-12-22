import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (
    _AXON_HOME,
    BLOCK_EFFECT,
    BUMP_EFFECT,
    NOOP_BUMP_EFFECT,
    SCRIPT,
    configure_task_worktree,
    make_shippable,
    run_cli,
    task_state,
)


def authorized_project_rule(repo, rule):
    """Mark a project-effect fixture as if its exact scope was confirmed."""
    candidate = dict(rule)
    try:
        kind, _handler = task_state.resolve_effect(repo, candidate.get("effect", ""))
    except SystemExit:
        return candidate
    if kind == "project":
        candidate["standingAuthorization"] = (
            task_state.project_effect_authorization_record(
                repo, candidate, by="test"))
    return candidate


class FiringPointGateTest(unittest.TestCase):
    """TASK-33 P4: spec/plan approval and verify.before:run are engine-fired, fail-closed.
    A `block` rule must stop the mutation even if a host skips the prose policy check."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        g = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a],
                                      check=True, capture_output=True, text=True)
        g("init", "-q")
        g("config", "user.email", "t@t.co")
        g("config", "user.name", "t")
        g("checkout", "-q", "-b", "main")
        (self.repo / "base.txt").write_text("base")
        g("add", "base.txt")
        g("commit", "-q", "-m", "base")
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        # A confirmed default branch lets the scope-aware resolver (TASK-56) treat
        # evidence recorded on a freshly-created task as inline default-branch work.
        task_state.persist_default_branch(self.repo, "main")

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def ns(self, **values):
        return task_state.argparse.Namespace(repo=str(self.repo), **values)

    def state(self):
        return json.loads((self.repo / ".planning/state.json").read_text())

    def create(self):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_create(self.ns(
                title="Feature", type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=f"op-{uuid.uuid4().hex}"))
        configure_task_worktree(self.repo, "TASK-1")

    def make_effect(self, name, body):
        effects = self.repo / ".planning" / "effects"
        effects.mkdir(parents=True, exist_ok=True)
        (effects / f"{name}.py").write_text(body, encoding="utf-8")

    def block_rule(self, when):
        self.make_effect("blocker", BLOCK_EFFECT)
        task_state.save_policy_rules(self.repo, [
            authorized_project_rule(
                self.repo,
                {"id": "b", "when": when, "effect": "blocker", "reason": "x"})])

    def approve(self, gate, decision="approved"):
        task_state.cmd_approval(self.ns(
            task_id="TASK-1", gate=gate, decision=decision, by="t", note=None))

    def test_task_new_fires_with_request_text_and_warns_without_blocking(self):
        # task.new is warn-only per the effect contract (e.g. cross-repo-task-split):
        # the raw work-description reaches the effect as requestText, and a warn
        # result must surface without stopping task creation.
        self.make_effect("cross-repo-task-split", """import json, sys
payload = json.loads(sys.stdin.read() or "{}")
text = payload.get("requestText") or ""
if "multi-repo" in text:
    print(json.dumps({"status": "warn", "message": "split this across repos"}))
else:
    print(json.dumps({"status": "ok", "message": "single repo"}))
""")
        task_state.save_policy_rules(self.repo, [
            authorized_project_rule(
                self.repo,
                {"id": "split", "when": "task.new",
                 "effect": "cross-repo-task-split", "reason": "x"})])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.cmd_create(self.ns(
                title="multi-repo change across the web app and the API",
                type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=f"op-{uuid.uuid4().hex}"))
        self.assertIn("split this across repos", err.getvalue())
        self.assertEqual(len(self.state()["tasks"]), 1)

    def test_task_new_missing_effect_never_blocks_creation(self):
        # A rule naming an effect with no built-in and no .planning/effects/<name>.py
        # would normally fail() -> SystemExit (ship-time gates fail closed on this).
        # task.new must never block on it: the task is still created, with an
        # advisory message instead of an abort.
        task_state.save_policy_rules(self.repo, [
            {"id": "split", "when": "task.new", "effect": "does-not-exist",
             "reason": "x"}])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.cmd_create(self.ns(
                title="some change", type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=f"op-{uuid.uuid4().hex}"))
        self.assertEqual(len(self.state()["tasks"]), 1)
        self.assertIn("task.new check could not run", err.getvalue())

    def test_task_new_broken_effect_surfaces_block_without_stopping_creation(self):
        # A block-status effect result (timeout/crash/bad output all fail closed to
        # "block" in run_project_effect) must still be visible, not swallowed --
        # a broken cross-repo rule shouldn't look identical to a healthy one.
        self.make_effect("cross-repo-task-split", """import sys
sys.exit(1)
""")
        task_state.save_policy_rules(self.repo, [
            authorized_project_rule(
                self.repo,
                {"id": "split", "when": "task.new",
                 "effect": "cross-repo-task-split", "reason": "x"})])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.cmd_create(self.ns(
                title="some change", type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=f"op-{uuid.uuid4().hex}"))
        self.assertEqual(len(self.state()["tasks"]), 1)
        self.assertIn("split", err.getvalue())

    def test_task_new_skipped_on_idempotent_operation_id_replay(self):
        # Replaying the same operation_id after the task already exists must not
        # re-fire the effect (it would waste a subprocess and re-warn spuriously).
        self.make_effect("cross-repo-task-split", """import json, sys
print(json.dumps({"status": "warn", "message": "should not fire twice"}))
""")
        task_state.save_policy_rules(self.repo, [
            authorized_project_rule(
                self.repo,
                {"id": "split", "when": "task.new",
                 "effect": "cross-repo-task-split", "reason": "x"})])
        op_id = f"op-{uuid.uuid4().hex}"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            task_state.cmd_create(self.ns(
                title="some change", type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=op_id))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.cmd_create(self.ns(
                title="some change", type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=op_id))
        self.assertEqual(len(self.state()["tasks"]), 1)
        self.assertNotIn("should not fire twice", err.getvalue())

    def test_spec_before_approve_block_stops_approval(self):
        self.create()
        self.block_rule("spec.before:approve")
        with self.assertRaises(SystemExit) as cm:
            self.approve("spec")
        self.assertEqual(cm.exception.code, 2)
        self.assertNotIn("spec", self.state()["tasks"][0].get("approvals", {}))

    def test_plan_before_approve_block_stops_approval(self):
        self.create()
        self.block_rule("plan.before:approve")
        with self.assertRaises(SystemExit) as cm:
            self.approve("plan")
        self.assertEqual(cm.exception.code, 2)
        self.assertNotIn("plan", self.state()["tasks"][0].get("approvals", {}))

    def test_block_does_not_stop_rejection(self):
        self.create()
        self.block_rule("spec.before:approve")
        # A rejection/cancel must never be blocked by the before:approve gate.
        self.approve("spec", decision="rejected")
        self.assertEqual(
            self.state()["tasks"][0]["approvals"]["spec"]["decision"], "rejected")

    def test_unguarded_gate_not_affected(self):
        self.create()
        self.block_rule("spec.before:approve")
        # scope has no before:approve event, so the block rule must not touch it.
        self.approve("scope")
        self.assertEqual(
            self.state()["tasks"][0]["approvals"]["scope"]["decision"], "approved")

    def test_verify_before_run_block_stops_evidence(self):
        self.create()
        self.block_rule("verify.before:run")
        with self.assertRaises(SystemExit) as cm:
            task_state.cmd_evidence(self.ns(
                task_id="TASK-1", action="record", kind="verify", status="PASS",
                checks=None, pre=None, generated=None, json=False))
        self.assertEqual(cm.exception.code, 2)
        self.assertNotIn("verify", self.state()["tasks"][0].get("evidence", {}))

    def test_verify_block_does_not_affect_review_evidence(self):
        self.create()
        self.block_rule("verify.before:run")
        task_state.cmd_evidence(self.ns(
            task_id="TASK-1", action="record", kind="review", status="PASS",
            checks=None, pre=None, generated=None, json=False))
        self.assertIn("review", self.state()["tasks"][0]["evidence"])

    def record_evidence(self, kind, status="PASS"):
        task_state.cmd_evidence(self.ns(
            task_id="TASK-1", action="record", kind=kind, status=status,
            checks=None, pre=None, generated=None, json=False))

    def test_verify_recordable_without_prior_review_evidence(self):
        # TASK-60: verify no longer requires a prior PASSed review — review and
        # verify are recorded independently; only review -> ship still enforces both
        # (see test_force_does_not_bypass_stale_evidence in test_task_state_evidence.py).
        self.create()
        self.record_evidence("verify")
        self.assertEqual(self.state()["tasks"][0]["evidence"]["verify"]["status"], "PASS")

    def test_approval_emits_one_event_and_journal(self):
        self.create()
        self.approve("scope")
        events = [json.loads(l) for l in
                  (self.repo / ".planning/tasks/TASK-1/events.jsonl")
                  .read_text().splitlines() if l.strip()]
        approval_events = [e for e in events if e.get("type") == "approval"]
        self.assertEqual(len(approval_events), 1)
        self.assertEqual(approval_events[0]["gate"], "scope")
        journal = (self.repo / ".planning/tasks/TASK-1/journal.md").read_text()
        self.assertIn("· approved", journal)


BLOCK_EFFECT = """import json, sys
print(json.dumps({"status": "block", "message": "blocked by test rule"}))
"""

BUMP_EFFECT = """import json, sys
from pathlib import Path
payload = json.loads(sys.stdin.read() or "{}")
seg = (payload.get("decision") or {}).get("segment")
if seg is None:
    print(json.dumps({"status": "warn", "message": "choose segment",
                      "proposedSegment": "minor"}))
else:
    Path(payload["repoRoot"], "BUMPED.txt").write_text(f"bumped {seg}\\n")
    print(json.dumps({"status": "ok", "message": f"bumped {seg}",
                      "appliedChanges": ["BUMPED.txt"]}))
"""

NOOP_BUMP_EFFECT = """import json, sys
payload = json.loads(sys.stdin.read() or "{}")
seg = (payload.get("decision") or {}).get("segment")
if seg is None:
    print(json.dumps({"status": "warn", "message": "choose segment",
                      "proposedSegment": "minor"}))
else:
    print(json.dumps({"status": "ok", "message": f"pretended {seg}",
                      "appliedChanges": ["nothing changed"]}))
"""

class PolicyRulesTest(unittest.TestCase):
    """Project Rules: policy.json rules[] validation + `policy rule`/`enforce` CLI."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        # These policy CRUD tests own their entire rule set; opt out of the seeded checkout rule.
        task_state.save_policy_rules(self.repo, [])

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    # --- helpers -------------------------------------------------------------
    def policy_with(self, rules):
        base = task_state.default_policy()
        base["rules"] = rules
        return base

    def add(self, **values):
        defaults = {"repo": str(self.repo), "id": "r1", "scope": "ship.level",
                    "op": "lock", "value": "L3", "reason": None, "by": None,
                    "effect": None, "when": None, "params": None, "match": None,
                    "mode": "ask", "effect_authorization": None}
        defaults.update(values)
        return task_state.cmd_policy_rule_add(task_state.argparse.Namespace(**defaults))

    def replace(self, rule_id, **values):
        self.assertTrue(
            hasattr(task_state, "cmd_policy_rule_replace"),
            "engine must expose one atomic policy rule replacement command")
        defaults = {"repo": str(self.repo), "id": rule_id, "scope": "ship.level",
                    "op": "lock", "value": "L2", "reason": None, "by": None,
                    "effect": None, "when": None, "params": None, "match": None,
                    "mode": "ask", "effect_authorization": None}
        defaults.update(values)
        return task_state.cmd_policy_rule_replace(
            task_state.argparse.Namespace(**defaults))

    def rules_file(self):
        path = self.repo / ".planning/project/policy.json"
        return json.loads(path.read_text()).get("rules", []) if path.exists() else []

    def write_effect(self, directory, name, body):
        path = pathlib.Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        (path / f"{name}.py").write_text(body, encoding="utf-8")

    def enforce(self, scope, candidates=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_policy_enforce(task_state.argparse.Namespace(
                repo=str(self.repo), scope=scope, candidates=candidates, json=True))
        return json.loads(out.getvalue())

    def add_capture(self, **values):
        """Run add; return (exit code or 0, stdout text)."""
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out):
            try:
                self.add(**values)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    # --- TASK-277: rule conflicts ----------------------------------------------
    def test_add_lock_vs_forbid_same_scope_needs_decision(self):
        self.add(id="f", op="forbid", value="L3")
        code, out = self.add_capture(id="l", op="lock", value="L3")
        self.assertEqual(code, 4)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "needs-decision")
        self.assertEqual(payload["conflicts"][0]["kind"], "decision")
        self.assertEqual([r["id"] for r in self.rules_file()], ["f"])

    def test_accept_conflict_saves_with_audit(self):
        self.add(id="f", op="forbid", value="L3")
        self.add(id="l", op="lock", value="L3", accept_conflict=["f"],
                 reason="beta only")
        rule = next(r for r in self.rules_file() if r["id"] == "l")
        self.assertEqual(len(rule["acceptedConflicts"]), 1)
        entry = rule["acceptedConflicts"][0]
        self.assertEqual(entry["with"], "f")
        self.assertEqual(entry["reason"], "beta only")
        self.assertIsInstance(entry["at"], str)

    def test_accept_conflict_requires_reason_and_real_conflict(self):
        self.add(id="f", op="forbid", value="L3")
        self.add(id="other", scope="review.mode", op="lock", value="x")
        code, _ = self.add_capture(id="l", op="lock", value="L3",
                                   accept_conflict=["f"], reason=None)
        self.assertEqual(code, 2)
        code, _ = self.add_capture(id="l", op="lock", value="L3",
                                   accept_conflict=["nope"], reason="r")
        self.assertEqual(code, 2)
        code, _ = self.add_capture(id="l", op="lock", value="L3",
                                   accept_conflict=["other"], reason="r")
        self.assertEqual(code, 2)
        self.assertEqual(sorted(r["id"] for r in self.rules_file()), ["f", "other"])

    def test_malformed_touches_fail_closed(self):
        code, _ = self.add_capture(id="g", scope=None, op=None, value=None,
                                   effect="stamp-date", when="ship",
                                   params=json.dumps({"file": "R.md", "pattern": "x <DATE>"}),
                                   reason="r", touches="prod stop")
        self.assertEqual(code, 2)
        self.assertEqual(self.rules_file(), [])
        policy = task_state.load_policy(self.repo)
        policy["rules"] = [{"id": "g", "when": "ship", "effect": "stamp-date",
                            "reason": "r",
                            "touches": [{"resource": "prod", "action": "stop"}]}]
        path = self.repo / ".planning/project/policy.json"
        path.write_text(json.dumps(policy), encoding="utf-8")
        with self.assertRaises(SystemExit):
            task_state.load_policy(self.repo)

    def test_doctor_reports_conflict_and_silences_accepted(self):
        task_state.save_policy_rules(self.repo, [
            {"id": "a", "scope": "ship.level", "op": "lock", "value": "L2"},
            {"id": "b", "scope": "ship.level", "op": "lock", "value": "L3"}])
        codes = [i["code"] for i in task_state.doctor_data(self.repo)["issues"]]
        self.assertIn("policy_conflict", codes)
        task_state.save_policy_rules(self.repo, [
            {"id": "a", "scope": "ship.level", "op": "lock", "value": "L2"},
            {"id": "b", "scope": "ship.level", "op": "lock", "value": "L3",
             "acceptedConflicts": [{"with": "a", "reason": "ok", "at": "t"}]}])
        codes = [i["code"] for i in task_state.doctor_data(self.repo)["issues"]]
        self.assertNotIn("policy_conflict", codes)

    def test_replace_into_conflict_is_blocked_and_keeps_audit(self):
        self.add(id="f", op="forbid", value="L0")
        self.add(id="l", op="lock", value="L3")
        path = self.repo / ".planning/project/policy.json"
        before = path.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                self.replace("l", value="L0")
        self.assertEqual(ctx.exception.code, 4)
        self.assertEqual(path.read_bytes(), before)
        self.replace("l", value="L0", accept_conflict=["f"], reason="first")
        self.replace("l", value="L0", reason="new reason text")
        rule = next(r for r in self.rules_file() if r["id"] == "l")
        self.assertEqual([e["with"] for e in rule["acceptedConflicts"]], ["f"])

    def test_rules_without_touches_unchanged(self):
        self.add(id="a", op="lock", value="L3")
        self.add(id="b", scope="review.mode", op="lock", value="x")
        for rule in self.rules_file():
            self.assertNotIn("touches", rule)
            self.assertNotIn("acceptedConflicts", rule)

    # --- validation ----------------------------------------------------------
    def test_absent_rules_validates_as_empty(self):
        policy = task_state.default_policy()
        policy.pop("rules", None)
        task_state.validate_policy(policy)  # no raise

    def test_wellformed_rules_validate(self):
        task_state.validate_policy(self.policy_with([
            {"id": "ship-lock", "scope": "ship.level", "op": "lock", "value": "L3"},
            {"id": "ship-forbid", "scope": "x.y", "op": "forbid", "value": ["L0", "L1"]},
            {"id": "ship-default", "scope": "a.b", "op": "default", "value": "L2",
             "mode": "auto"},
        ]))

    def test_invalid_rule_mode_rejected(self):
        with self.assertRaises(SystemExit):
            task_state.validate_policy(self.policy_with([
                {"id": "r", "scope": "s", "op": "lock", "value": "L3",
                 "mode": "always"}]))

    def test_duplicate_id_rejected(self):
        with self.assertRaises(SystemExit):
            task_state.validate_policy(self.policy_with([
                {"id": "dup", "scope": "ship.level", "op": "lock", "value": "L3"},
                {"id": "dup", "scope": "other", "op": "default", "value": "L1"},
            ]))

    def test_unknown_op_rejected(self):
        with self.assertRaises(SystemExit):
            task_state.validate_policy(self.policy_with([
                {"id": "r", "scope": "s", "op": "require", "value": "L3"}]))

    def test_missing_value_rejected(self):
        with self.assertRaises(SystemExit):
            task_state.validate_policy(self.policy_with([
                {"id": "r", "scope": "s", "op": "lock"}]))

    def test_forbid_requires_array_value(self):
        with self.assertRaises(SystemExit):
            task_state.validate_policy(self.policy_with([
                {"id": "r", "scope": "s", "op": "forbid", "value": "L0"}]))

    def test_empty_scope_rejected(self):
        with self.assertRaises(SystemExit):
            task_state.validate_policy(self.policy_with([
                {"id": "r", "scope": "  ", "op": "lock", "value": "L3"}]))

    # --- CRUD round-trip -----------------------------------------------------
    def test_add_persists_and_round_trips(self):
        self.add(id="ship-lock", reason="always L3")
        rules = self.rules_file()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["id"], "ship-lock")
        self.assertEqual(rules[0]["value"], "L3")
        self.assertEqual(rules[0]["reason"], "always L3")
        self.assertEqual(rules[0]["createdBy"], "user")
        self.assertEqual(rules[0]["mode"], "ask")

    def test_add_persists_auto_mode(self):
        self.add(id="ship-lock", mode="auto")
        self.assertEqual(self.rules_file()[0]["mode"], "auto")

    def test_add_duplicate_id_rejected(self):
        self.add(id="dup")
        with self.assertRaises(SystemExit):
            self.add(id="dup")

    def test_add_forbid_splits_csv_value(self):
        self.add(id="f", scope="ship.level", op="forbid", value="L0,L1")
        self.assertEqual(self.rules_file()[0]["value"], ["L0", "L1"])

    def test_remove_deletes(self):
        self.add(id="ship-lock")
        task_state.cmd_policy_rule_remove(task_state.argparse.Namespace(
            repo=str(self.repo), id="ship-lock"))
        self.assertEqual(self.rules_file(), [])

    def test_remove_missing_rejected(self):
        with self.assertRaises(SystemExit):
            task_state.cmd_policy_rule_remove(task_state.argparse.Namespace(
                repo=str(self.repo), id="nope"))

    def test_concurrent_rule_adds_are_serialized_and_preserve_unrelated_policy_keys(self):
        policy_path = self.repo / ".planning/project/policy.json"
        policy_path.parent.mkdir(parents=True, exist_ok=True)
        policy_path.write_text(json.dumps({
            "sentinel": {"owner": "project", "keep": True},
            "rules": [],
        }), encoding="utf-8")
        original_current_rules = task_state.current_rules
        first_read = threading.Event()
        release_first = threading.Event()
        errors = []

        def coordinated_read(repo):
            rules = original_current_rules(repo)
            if threading.current_thread().name == "policy-writer-a":
                first_read.set()
                release_first.wait(timeout=5)
            return rules

        def add_rule(rule_id):
            try:
                self.add(id=rule_id)
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(
                task_state, "current_rules", side_effect=coordinated_read):
            writer_a = threading.Thread(
                target=add_rule, args=("writer-a",), name="policy-writer-a")
            writer_b = threading.Thread(
                target=add_rule, args=("writer-b",), name="policy-writer-b")
            writer_a.start()
            self.assertTrue(first_read.wait(timeout=2))
            writer_b.start()
            writer_b.join(timeout=0.5)
            release_first.set()
            writer_a.join(timeout=5)
            writer_b.join(timeout=5)

        self.assertFalse(writer_a.is_alive())
        self.assertFalse(writer_b.is_alive())
        self.assertEqual(errors, [])
        stored = json.loads(policy_path.read_text(encoding="utf-8"))
        self.assertEqual(
            {rule["id"] for rule in stored["rules"]},
            {"writer-a", "writer-b"})
        self.assertEqual(
            stored["sentinel"], {"owner": "project", "keep": True})

    def test_concurrent_preset_and_event_add_preserve_both_updates(self):
        policy_path = self.repo / ".planning/project/policy.json"
        policy_path.parent.mkdir(parents=True, exist_ok=True)
        policy_path.write_text(json.dumps({
            "sentinel": {"owner": "project", "keep": True},
            "rules": [],
            "events": [],
            "defaultApprovalMode": "checkpoints",
        }), encoding="utf-8")
        original_load = task_state.load_policy_file
        event_snapshot = threading.Event()
        release_event = threading.Event()
        errors = []
        blocked = False

        def coordinated_load(repo):
            nonlocal blocked
            configured = original_load(repo)
            if threading.current_thread().name == "policy-event-writer" \
                    and not blocked:
                blocked = True
                event_snapshot.set()
                release_event.wait(timeout=5)
            return configured

        def add_event():
            try:
                task_state.cmd_policy_event_add(task_state.argparse.Namespace(
                    repo=str(self.repo), name="release.ready",
                    description="release is ready"))
            except BaseException as exc:
                errors.append(exc)

        def apply_preset():
            try:
                task_state.cmd_policy_rule_preset(task_state.argparse.Namespace(
                    repo=str(self.repo), name="fast", by="test"))
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(
                task_state, "load_policy_file", side_effect=coordinated_load):
            event_writer = threading.Thread(
                target=add_event, name="policy-event-writer")
            preset_writer = threading.Thread(
                target=apply_preset, name="policy-preset-writer")
            event_writer.start()
            self.assertTrue(event_snapshot.wait(timeout=2))
            preset_writer.start()
            preset_writer.join(timeout=0.5)
            release_event.set()
            event_writer.join(timeout=5)
            preset_writer.join(timeout=5)

        self.assertEqual(errors, [])
        stored = json.loads(policy_path.read_text(encoding="utf-8"))
        self.assertEqual(
            {event["name"] for event in stored["events"]},
            {"release.ready"})
        self.assertEqual(stored["defaultApprovalMode"], "autonomous")
        self.assertEqual(
            {rule["id"] for rule in stored["rules"]},
            {
                "preset-ship-level",
                "preset-execute-mode",
                "preset-plan-teststrategy",
            })
        self.assertEqual(
            stored["sentinel"], {"owner": "project", "keep": True})

    def test_concurrent_approval_mode_and_rule_add_preserve_both_updates(self):
        policy_path = self.repo / ".planning/project/policy.json"
        policy_path.parent.mkdir(parents=True, exist_ok=True)
        policy_path.write_text(json.dumps({
            "sentinel": {"owner": "project", "keep": True},
            "rules": [],
            "defaultApprovalMode": "checkpoints",
        }), encoding="utf-8")
        original_load = task_state.load_policy_file
        approval_snapshot = threading.Event()
        release_approval = threading.Event()
        errors = []
        blocked = False

        def coordinated_load(repo):
            nonlocal blocked
            configured = original_load(repo)
            if threading.current_thread().name == "policy-approval-writer" \
                    and not blocked:
                blocked = True
                approval_snapshot.set()
                release_approval.wait(timeout=5)
            return configured

        def set_approval():
            try:
                task_state.cmd_config_approval(task_state.argparse.Namespace(
                    repo=str(self.repo), approval_action="set",
                    mode="autonomous", json=True))
            except BaseException as exc:
                errors.append(exc)

        def add_rule():
            try:
                self.add(id="concurrent-rule")
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(
                task_state, "load_policy_file", side_effect=coordinated_load):
            approval_writer = threading.Thread(
                target=set_approval, name="policy-approval-writer")
            rule_writer = threading.Thread(
                target=add_rule, name="policy-rule-writer")
            approval_writer.start()
            self.assertTrue(approval_snapshot.wait(timeout=2))
            rule_writer.start()
            rule_writer.join(timeout=0.5)
            release_approval.set()
            approval_writer.join(timeout=5)
            rule_writer.join(timeout=5)

        self.assertEqual(errors, [])
        stored = json.loads(policy_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["defaultApprovalMode"], "autonomous")
        self.assertEqual(
            {rule["id"] for rule in stored["rules"]},
            {"concurrent-rule"})
        self.assertEqual(
            stored["sentinel"], {"owner": "project", "keep": True})

    def test_nested_policy_lock_does_not_treat_another_repo_as_reentrant(self):
        with tempfile.TemporaryDirectory() as other_temp:
            other_repo = pathlib.Path(other_temp)
            subprocess.run(
                ["git", "-C", str(other_repo), "init", "-q"], check=True)
            task_state.cmd_init(task_state.argparse.Namespace(
                repo=str(other_repo)))
            other_locked = threading.Event()
            release_other = threading.Event()

            def hold_other_repo():
                with task_state.policy_lock(other_repo):
                    other_locked.set()
                    release_other.wait(timeout=5)

            holder = threading.Thread(target=hold_other_repo)
            holder.start()
            self.assertTrue(other_locked.wait(timeout=2))
            try:
                with task_state.policy_lock(self.repo):
                    with self.assertRaises(SystemExit):
                        with task_state.policy_lock(other_repo, timeout=0.05):
                            pass
            finally:
                release_other.set()
                holder.join(timeout=5)

    def test_policy_effect_health_warns_on_referenced_example_drift(self):
        self.write_effect(self.repo / ".planning" / "effects", "custom", "print('local')\n")
        self.write_effect(self.repo / "plugins" / "axon" / "examples" / "effects", "custom",
                          "print('example')\n")
        rules = [{"id": "r1", "when": "ship", "effect": "custom"}]

        report = task_state.policy_effect_health(self.repo, rules, mode="referenced")

        self.assertEqual(report["status"], "warn")
        self.assertEqual(report["issues"][0]["code"], "project_effect_drift")
        self.assertEqual(report["issues"][0]["severity"], "warning")
        self.assertEqual(report["issues"][0]["ruleId"], "r1")
        self.assertEqual(report["issues"][0]["effect"], "custom")

    def test_rule_add_blocks_missing_effect_before_save(self):
        with self.assertRaises(SystemExit):
            self.add(id="bad", scope=None, op=None, value=None, when="ship",
                     effect="missing-effect")
        self.assertEqual(self.rules_file(), [])

    def test_rule_add_warns_but_saves_drifted_effect(self):
        self.write_effect(self.repo / ".planning" / "effects", "custom", "print('local')\n")
        self.write_effect(self.repo / "plugins" / "axon" / "examples" / "effects", "custom",
                          "print('example')\n")
        token = task_state.project_effect_authorization_token(
            self.repo, {
                "id": "drift", "when": "ship", "effect": "custom",
                "reason": "x", "createdBy": "user", "mode": "ask",
            })
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.add(id="drift", scope=None, op=None, value=None, when="ship",
                     effect="custom", reason="x", effect_authorization=token)
        self.assertIn("project_effect_drift", out.getvalue())
        self.assertEqual(self.rules_file()[0]["id"], "drift")

    def test_rule_add_allows_local_only_effect_without_warning(self):
        self.write_effect(self.repo / ".planning" / "effects", "local-only", "print('ok')\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.add(id="local", scope=None, op=None, value=None, when="ship",
                     effect="local-only", reason="x",
                     effect_authorization=task_state.project_effect_authorization_token(
                         self.repo, {
                             "id": "local", "when": "ship", "effect": "local-only",
                             "reason": "x", "createdBy": "user", "mode": "ask",
                         }))
        self.assertNotIn("project_effect_drift", out.getvalue())
        self.assertEqual(self.rules_file()[0]["id"], "local")

    def test_project_effect_add_without_exact_authorization_is_non_mutating(self):
        self.write_effect(
            self.repo / ".planning" / "effects", "trusted-local",
            "import json; print(json.dumps({'status':'ok','message':'ran'}))\n")
        out = io.StringIO()

        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as raised:
            self.add(
                id="trusted-local", scope=None, op=None, value=None,
                when="ship.l3", effect="trusted-local", reason="release check",
                params='{"segment":"minor"}',
                match='{"shipLevel":"L3"}')

        payload = json.loads(out.getvalue())
        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(payload["status"], "needs-confirmation")
        self.assertEqual(
            payload["authorization"]["effectPath"],
            ".planning/effects/trusted-local.py")
        self.assertEqual(payload["authorization"]["event"], "ship.l3")
        self.assertEqual(payload["authorization"]["params"], {"segment": "minor"})
        self.assertEqual(payload["authorization"]["match"], {"shipLevel": "L3"})
        self.assertTrue(payload["authorizationToken"].startswith("sha256:"))
        self.assertEqual(self.rules_file(), [])

    def test_project_effect_add_persists_exact_standing_authorization(self):
        self.write_effect(
            self.repo / ".planning" / "effects", "trusted-local",
            "import json; print(json.dumps({'status':'ok','message':'ran'}))\n")
        proposed = {
            "id": "trusted-local", "when": "ship.l3", "effect": "trusted-local",
            "reason": "release check", "createdBy": "user", "mode": "ask",
            "params": {"segment": "minor"}, "match": {"shipLevel": "L3"},
        }
        self.assertTrue(
            hasattr(task_state, "project_effect_authorization_token"),
            "engine must expose an exact project-effect authorization token")
        token = task_state.project_effect_authorization_token(self.repo, proposed)

        self.add(
            id="trusted-local", scope=None, op=None, value=None,
            when="ship.l3", effect="trusted-local", reason="release check",
            params='{"segment":"minor"}', match='{"shipLevel":"L3"}',
            effect_authorization=token)

        stored = self.rules_file()[0]["standingAuthorization"]
        self.assertEqual(stored["effectPath"], ".planning/effects/trusted-local.py")
        self.assertEqual(stored["event"], "ship.l3")
        self.assertEqual(stored["params"], {"segment": "minor"})
        self.assertEqual(stored["match"], {"shipLevel": "L3"})
        self.assertEqual(stored["token"], token)
        self.assertEqual(stored["authorizedBy"], "user")

    def test_project_effect_add_authorizes_one_immutable_source_snapshot(self):
        script = self.repo / ".planning" / "effects" / "trusted-local.py"
        source_v1 = (
            b"import json; print(json.dumps({'status':'ok','message':'v1'}))\n")
        source_v2 = (
            b"import json; print(json.dumps({'status':'ok','message':'v2'}))\n")
        self.write_effect(
            script.parent, "trusted-local", source_v1.decode("utf-8"))
        proposed = {
            "id": "trusted-local", "when": "ship.l3",
            "effect": "trusted-local", "reason": "release check",
            "createdBy": "user", "mode": "ask",
        }
        snapshot_v1 = (
            script.resolve(), source_v1, hashlib.sha256(source_v1).hexdigest())
        snapshot_v2 = (
            script.resolve(), source_v2, hashlib.sha256(source_v2).hexdigest())
        declaration_v1 = task_state.project_effect_authorization_declaration(
            self.repo, proposed, snapshot_v1)
        token_v1 = task_state._project_effect_authorization_token(declaration_v1)

        with mock.patch.object(
                task_state, "project_effect_snapshot",
                side_effect=[snapshot_v1, snapshot_v2]) as snapshot_read:
            self.add(
                id="trusted-local", scope=None, op=None, value=None,
                when="ship.l3", effect="trusted-local",
                reason="release check", effect_authorization=token_v1)

        stored = self.rules_file()[0]["standingAuthorization"]
        self.assertEqual(snapshot_read.call_count, 1)
        self.assertEqual(stored["effectSha256"], snapshot_v1[2])
        self.assertEqual(stored["token"], token_v1)

    def test_project_effect_name_rejects_parent_traversal_before_preview(self):
        (self.repo / ".planning" / "effects").mkdir(parents=True, exist_ok=True)
        escaped = self.repo / ".planning" / "escape.py"
        escaped.write_text("print('{}')\n", encoding="utf-8")
        out = io.StringIO()

        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as raised:
            self.add(
                id="escape", scope=None, op=None, value=None, when="ship.l3",
                effect="../escape", reason="must stay confined")

        self.assertEqual(raised.exception.code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(self.rules_file(), [])

    def test_project_effect_authorization_rejects_symlink_escape(self):
        outside = self.repo / "outside.py"
        outside.write_text("print('{}')\n", encoding="utf-8")
        effects = self.repo / ".planning" / "effects"
        effects.mkdir(parents=True, exist_ok=True)
        (effects / "escape.py").symlink_to(outside)
        rule = {
            "id": "escape", "when": "ship.l3", "effect": "escape",
            "reason": "must stay confined", "createdBy": "user", "mode": "ask",
        }

        with self.assertRaises(SystemExit) as raised:
            task_state.project_effect_authorization_token(self.repo, rule)

        self.assertEqual(raised.exception.code, 2)

    def test_project_effect_resolver_rejects_non_regular_file(self):
        effect_dir = self.repo / ".planning" / "effects" / "directory.py"
        effect_dir.mkdir(parents=True)

        with self.assertRaises(SystemExit) as raised:
            task_state.resolve_effect(self.repo, "directory")

        self.assertEqual(raised.exception.code, 2)

    def test_project_effect_run_rejects_legacy_symlink_authorization(self):
        outside = self.repo / "outside.py"
        marker = self.repo / "escaped-effect-ran"
        outside.write_text(
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'escaped-effect-ran').write_text('yes')\n"
            "print(json.dumps({'status':'ok','message':'ran'}))\n",
            encoding="utf-8")
        effects = self.repo / ".planning" / "effects"
        effects.mkdir(parents=True, exist_ok=True)
        (effects / "escape.py").symlink_to(outside)
        declaration = {
            "effect": "escape",
            "effectPath": "outside.py",
            "event": "ship.l3",
            "params": {},
            "match": {},
            "effectSha256": hashlib.sha256(outside.read_bytes()).hexdigest(),
        }
        token_bytes = json.dumps(
            declaration, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")
        rule = {
            "id": "escape", "when": "ship.l3", "effect": "escape",
            "reason": "legacy unsafe record",
            "standingAuthorization": {
                **declaration,
                "token": f"sha256:{hashlib.sha256(token_bytes).hexdigest()}",
                "authorizedBy": "legacy",
                "authorizedAt": "2026-01-01T00:00:00Z",
            },
        }

        with self.assertRaises(SystemExit) as raised:
            task_state.run_effect(
                self.repo, rule,
                {"event": "ship.l3", "repoRoot": str(self.repo), "rule": rule})

        self.assertEqual(raised.exception.code, 2)
        self.assertFalse(marker.exists())

    def test_rule_replace_failure_preserves_existing_rule_atomically(self):
        self.add(id="ship-lock", value="L3", reason="keep me")
        before = (self.repo / ".planning/project/policy.json").read_bytes()

        with self.assertRaises(SystemExit):
            self.replace(
                "ship-lock", scope=None, op=None, value=None,
                when="ship.l3", effect="missing-effect", reason="invalid replacement")

        self.assertEqual(
            (self.repo / ".planning/project/policy.json").read_bytes(), before)
        self.assertEqual(self.rules_file()[0]["value"], "L3")

    def test_rule_replace_keeps_mode_and_timeout_it_was_not_given(self):
        # TASK-446: replace reset mode auto -> ask and dropped timeoutSeconds 1800.
        self.add(id="ship-lock", value="L3", mode="auto")
        self.replace("ship-lock", value="L2", mode=None)
        self.assertEqual(self.rules_file()[0]["mode"], "auto")
        self.write_effect(
            self.repo / ".planning" / "effects", "build-check",
            "import json; print(json.dumps({'status':'ok','message':'ok'}))\n")
        first = {"id": "ship-lock", "when": "ship.l3", "effect": "build-check",
                 "reason": "r", "createdBy": "user", "mode": "auto", "timeoutSeconds": 1800}
        self.replace("ship-lock", scope=None, op=None, value=None, when="ship.l3",
                     effect="build-check", reason="r", mode="auto", timeout_seconds=1800,
                     effect_authorization=task_state.project_effect_authorization_token(
                         self.repo, first))
        self.write_effect(
            self.repo / ".planning" / "effects", "build-check",
            "import json; print(json.dumps({'status':'ok','message':'v2'}))\n")
        self.replace("ship-lock", scope=None, op=None, value=None, when="ship.l3",
                     effect="build-check", reason="r", mode=None,
                     effect_authorization=task_state.project_effect_authorization_token(
                         self.repo, first))
        rule = self.rules_file()[0]
        self.assertEqual((rule["mode"], rule["timeoutSeconds"]), ("auto", 1800))

    def test_rule_replace_project_effect_validates_token_before_single_write(self):
        self.add(id="ship-lock", value="L3", reason="old")
        self.write_effect(
            self.repo / ".planning" / "effects", "release-check",
            "import json; print(json.dumps({'status':'ok','message':'ok'}))\n")
        proposed = {
            "id": "ship-lock", "when": "ship.l3", "effect": "release-check",
            "reason": "new", "createdBy": "user", "mode": "ask",
            "params": {"channel": "stable"},
        }
        token = task_state.project_effect_authorization_token(self.repo, proposed)

        self.replace(
            "ship-lock", scope=None, op=None, value=None,
            when="ship.l3", effect="release-check", reason="new",
            params='{"channel":"stable"}', effect_authorization=token)

        rules = self.rules_file()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["effect"], "release-check")
        self.assertEqual(rules[0]["standingAuthorization"]["token"], token)

    def test_rule_replace_changed_digest_rejects_and_preserves_old_rule(self):
        self.add(id="ship-lock", value="L3", reason="old")
        self.write_effect(
            self.repo / ".planning" / "effects", "release-check",
            "import json; print(json.dumps({'status':'ok','message':'v1'}))\n")
        proposed = {
            "id": "ship-lock", "when": "ship.l3", "effect": "release-check",
            "reason": "new", "createdBy": "user", "mode": "ask",
        }
        stale_token = task_state.project_effect_authorization_token(self.repo, proposed)
        self.write_effect(
            self.repo / ".planning" / "effects", "release-check",
            "import json; print(json.dumps({'status':'ok','message':'v2'}))\n")
        before = (self.repo / ".planning/project/policy.json").read_bytes()

        with self.assertRaises(SystemExit) as raised:
            self.replace(
                "ship-lock", scope=None, op=None, value=None,
                when="ship.l3", effect="release-check", reason="new",
                effect_authorization=stale_token)

        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(
            (self.repo / ".planning/project/policy.json").read_bytes(), before)
        self.assertEqual(self.rules_file()[0]["value"], "L3")

    def test_parser_exposes_atomic_rule_replace_and_read_only_propose(self):
        try:
            replace = task_state.parser().parse_args([
                "policy", "rule", "replace", "ship-lock",
                "--scope", "ship.level", "--op", "lock", "--value", "L3",
            ])
        except SystemExit:
            self.fail("policy rule replace must be exposed by the CLI parser")
        self.assertEqual(replace.func, task_state.cmd_policy_rule_replace)
        self.assertEqual(replace.id, "ship-lock")
        try:
            proposal = task_state.parser().parse_args([
                "policy", "propose", "--when", "ship.step.before:create-mr",
                "--changed", "a.py", "--ship-level", "L3", "--json",
            ])
        except SystemExit:
            self.fail("policy propose must be exposed by the CLI parser")
        self.assertEqual(proposal.func, task_state.cmd_policy_propose)
        self.assertEqual(proposal.ship_level, "L3")

    def test_doctor_reports_referenced_effect_drift(self):
        self.write_effect(self.repo / ".planning" / "effects", "custom", "print('local')\n")
        self.write_effect(self.repo / "plugins" / "axon" / "examples" / "effects", "custom",
                          "print('example')\n")
        task_state.save_policy_rules(self.repo, [
            {"id": "drift", "when": "ship.l3", "effect": "custom", "reason": "x"}
        ])

        issues = task_state.doctor_data(self.repo)["issues"]

        self.assertTrue(any(i["code"] == "project_effect_drift" for i in issues))

    def test_release_mode_only_checks_release_events(self):
        self.write_effect(self.repo / ".planning" / "effects", "custom", "print('local')\n")
        self.write_effect(self.repo / "plugins" / "axon" / "examples" / "effects", "custom",
                          "print('example')\n")
        rules = [
            {"id": "release", "when": "ship.step.before:create-mr", "effect": "custom"},
            {"id": "plan", "when": "plan.before:approve", "effect": "custom"},
        ]

        report = task_state.policy_effect_health(self.repo, rules, mode="release")

        self.assertEqual(report["status"], "warn")
        self.assertEqual([i["ruleId"] for i in report["issues"]], ["release"])

    # --- enforcement ---------------------------------------------------------
    def test_enforce_none_when_no_rule(self):
        self.assertEqual(self.enforce("ship.level")["decision"], "none")

    def test_enforce_lock(self):
        self.add(id="ship-lock", op="lock", value="L3", reason="pin", mode="auto")
        out = self.enforce("ship.level", "L0,L1,L2,L3")
        self.assertEqual(out["decision"], "lock")
        self.assertEqual(out["value"], "L3")
        self.assertEqual(out["ruleId"], "ship-lock")
        self.assertEqual(out["reason"], "pin")
        self.assertEqual(out["mode"], "auto")

    def test_enforce_forbid_filters_candidates(self):
        self.add(id="ship-forbid", op="forbid", value="L0,L1")
        out = self.enforce("ship.level", "L0,L1,L2,L3")
        self.assertEqual(out["decision"], "filter")
        self.assertEqual(out["allowed"], ["L2", "L3"])

    def test_enforce_default(self):
        self.add(id="ship-default", op="default", value="L2")
        out = self.enforce("ship.level")
        self.assertEqual(out["decision"], "default")
        self.assertEqual(out["value"], "L2")

    def test_enforce_lock_beats_forbid_and_default(self):
        self.add(id="d", op="default", value="L1")
        self.add(id="f", op="forbid", value="L0")
        self.add(id="l", op="lock", value="L3")
        self.assertEqual(self.enforce("ship.level", "L0,L1,L2,L3")["decision"], "lock")

    # --- lang.* scopes -------------------------------------------------------
    def test_lang_docs_falls_back_to_lang_default_rule(self):
        self.add(id="lang-default", scope="lang.default", op="default", value="vi")
        out = self.enforce("lang.docs")
        self.assertEqual(out["decision"], "default")
        self.assertEqual(out["value"], "vi")
        self.assertEqual(out["source"], "local")
        self.assertEqual(out["scope"], "lang.docs")
        self.assertEqual(out["tier"], "lang.default")

    def test_lang_scope_own_rule_beats_lang_default(self):
        self.add(id="lang-default", scope="lang.default", op="default", value="vi")
        self.add(id="lang-comment", scope="lang.comment", op="lock", value="en")
        out = self.enforce("lang.comment")
        self.assertEqual(out["decision"], "lock")
        self.assertEqual(out["value"], "en")
        self.assertEqual(out["source"], "local")
        self.assertEqual(out["tier"], "own_rule")

    def test_lang_falls_back_to_global_profile_language(self):
        # _AXON_HOME is already imported from task_state_test_helpers in this file —
        # do NOT import test_task_state_profile. Unlink shared profile.json after.
        profile_path = pathlib.Path(_AXON_HOME) / "profile.json"
        try:
            run_cli(self.repo, "profile", "set", "--language", "vi")
            out = self.enforce("lang.chat")
            self.assertEqual(out["decision"], "lock")
            self.assertEqual(out["value"], "vi")
            self.assertEqual(out["source"], "global")
            self.assertEqual(out["tier"], "global_profile")
        finally:
            if profile_path.exists():
                profile_path.unlink()

    def test_lang_builtin_default_is_en_when_nothing_set(self):
        for scope in ("lang.docs", "lang.comment"):
            out = self.enforce(scope)
            self.assertEqual(out["decision"], "default", scope)
            self.assertEqual(out["value"], "en", scope)
            self.assertEqual(out["source"], "builtin", scope)
            self.assertEqual(out["tier"], "builtin", scope)

    def test_lang_content_builtin_default_is_auto(self):
        # End-user-facing strings belong to the product, so the shipped default declines to
        # pick a language rather than imposing English on a non-English UI.
        out = self.enforce("lang.content")
        self.assertEqual(out["decision"], "default")
        self.assertEqual(out["value"], "auto")
        self.assertEqual(out["tier"], "builtin")

    def test_lang_git_defaults_to_en(self):
        out = self.enforce("lang.git")
        self.assertEqual(out["decision"], "default")
        self.assertEqual(out["source"], "builtin")
        self.assertEqual(out["value"], "en")
        self.assertEqual(out["tier"], "builtin")

    def test_profile_language_reaches_only_lang_chat(self):
        profile_path = pathlib.Path(_AXON_HOME) / "profile.json"
        try:
            run_cli(self.repo, "profile", "set", "--language", "vi")
            chat = self.enforce("lang.chat")
            self.assertEqual(chat["value"], "vi")
            self.assertEqual(chat["tier"], "global_profile")
            for scope in ("lang.comment", "lang.docs", "lang.default", "lang.git"):
                out = self.enforce(scope)
                self.assertEqual(out["value"], "en", scope)
                self.assertEqual(out["tier"], "builtin", scope)
            content = self.enforce("lang.content")
            self.assertEqual(content["value"], "auto")
            self.assertEqual(content["tier"], "builtin")
        finally:
            if profile_path.exists():
                profile_path.unlink()

    def test_lang_default_rule_still_reaches_content(self):
        # Severing the profile tier must not sever the project tier above it.
        self.add(id="lang-default", scope="lang.default", op="default", value="vi")
        out = self.enforce("lang.content")
        self.assertEqual(out["value"], "vi")
        self.assertEqual(out["tier"], "lang.default")

    def test_lang_default_itself_does_not_recurse(self):
        out = self.enforce("lang.default")
        self.assertEqual(out["value"], "en")
        self.assertEqual(out["source"], "builtin")
        self.assertEqual(out["tier"], "builtin")

    def test_lang_scope_rejects_forbid(self):
        # self.add CSV-splits string values; use value="vi" (not a list).
        # setUp redirects stderr — capture the fail() message from there.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                self.add(id="lang-forbid", scope="lang.comment", op="forbid",
                         value="vi")
        self.assertIn("lang.comment", err.getvalue())
        self.assertEqual(self.rules_file(), [])

    def test_lang_status_reports_all_six_scopes_with_tier(self):
        self.add(id="lang-default", scope="lang.default", op="default", value="vi")
        self.add(id="lang-comment", scope="lang.comment", op="lock", value="en")
        out = json.loads(run_cli(self.repo, "policy", "lang", "status", "--json"))
        by_scope = {row["scope"]: row for row in out["scopes"]}
        self.assertEqual(set(by_scope), {
            "lang.default", "lang.chat", "lang.docs", "lang.comment", "lang.content",
            "lang.git"})
        self.assertEqual(by_scope["lang.git"]["tier"], "lang.default")
        self.assertEqual(by_scope["lang.git"]["value"], "vi")
        self.assertEqual(by_scope["lang.comment"]["value"], "en")
        self.assertEqual(by_scope["lang.comment"]["tier"], "own_rule")
        self.assertEqual(by_scope["lang.docs"]["value"], "vi")
        self.assertEqual(by_scope["lang.docs"]["tier"], "lang.default")
        self.assertEqual(by_scope["lang.chat"]["tier"], "lang.default")

class GenericRuleEngineTest(unittest.TestCase):
    """TASK-15: generic when/match/effect rules, two-tier effect resolver, policy check."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        # Keep the effect-isolation fixture independent of init's default completion policy.
        task_state.save_policy_rules(self.repo, [])

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def write_rules(self, rules):
        task_state.save_policy_rules(
            self.repo,
            [authorized_project_rule(self.repo, rule) for rule in rules])

    def check(self, when, changed=None, ship_level=None, decision=None):
        # The CLI receives --decision as a JSON string; mirror that here.
        if isinstance(decision, dict):
            decision = json.dumps(decision)
        if when == "ship.l3":
            # Unit-level effect tests below exercise the post-merge engine seam.
            # The dedicated public-CLI regression test separately proves that a
            # caller cannot manufacture this authority without a task merge proof.
            return task_state.check_policy_rules(
                self.repo, task_state.current_rules(self.repo), when,
                task_state._split_csv(changed), ship_level,
                json.loads(decision) if decision else None,
                merged_to_default=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                task_state.cmd_policy_check(task_state.argparse.Namespace(
                    repo=str(self.repo), when=when, changed=changed,
                    ship_level=ship_level, decision=decision, task_id=None,
                    json=True))
            except SystemExit:
                pass  # block exits 2 after printing the JSON report
        return json.loads(out.getvalue())

    def propose(self, when, changed=None, ship_level=None):
        self.assertTrue(
            hasattr(task_state, "cmd_policy_propose"),
            "engine must expose a read-only policy proposal command")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_policy_propose(task_state.argparse.Namespace(
                repo=str(self.repo), when=when, changed=changed,
                ship_level=ship_level, json=True))
        return json.loads(out.getvalue())

    def make_effect(self, name, body):
        effects = self.repo / ".planning" / "effects"
        effects.mkdir(parents=True, exist_ok=True)
        (effects / f"{name}.py").write_text(body, encoding="utf-8")

    def add_authorized_project_rule(
        self, *, rule_id="project-effect", when="ship.l3", effect="probe",
        params=None, match=None, **extra,
    ):
        self.assertTrue(
            hasattr(task_state, "project_effect_authorization_token"),
            "engine must expose an exact project-effect authorization token")
        rule = {
            "id": rule_id, "when": when, "effect": effect, "reason": "test",
            "createdBy": "user", "mode": "ask",
        }
        if params:
            rule["params"] = params
        if match:
            rule["match"] = match
        token = task_state.project_effect_authorization_token(self.repo, rule)
        task_state.cmd_policy_rule_add(task_state.argparse.Namespace(
            repo=str(self.repo), id=rule_id, scope=None, op=None, value=None,
            effect=effect, when=when,
            params=json.dumps(params) if params else None,
            match=json.dumps(match) if match else None,
            reason="test", mode="ask", by="user",
            effect_authorization=token, **extra))
        return token

    # --- TASK-277: chained-rule conflicts via effect headers -------------------
    def test_chain_via_effect_header_state_loss(self):
        self.make_effect("quit-prod", "# axon-touches: apps:prod stop\nprint('{}')\n")
        self.make_effect("relaunch", "print('{}')\n")
        self.add_authorized_project_rule(rule_id="a", effect="quit-prod")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                self.add_authorized_project_rule(
                    rule_id="b", effect="relaunch",
                    touches="apps:prod start-if-running")
        self.assertEqual(ctx.exception.code, 4)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "needs-decision")
        self.assertIn("state loss", payload["conflicts"][0]["detail"])
        self.assertEqual([r["id"] for r in task_state.current_rules(self.repo)], ["a"])

    def test_accepted_conflict_with_authorization_saves_and_effect_runs(self):
        effect_body = ("import json,pathlib,sys\n"
                       "payload = json.load(sys.stdin)\n"
                       "pathlib.Path(payload['repoRoot'], 'ran-{name}').write_text('x')\n"
                       "print(json.dumps({'status':'ok','message':'ran'}))\n")
        self.make_effect("quit-prod", "# axon-touches: apps:prod stop\n"
                         + effect_body.replace("{name}", "quit"))
        self.make_effect("relaunch", effect_body.replace("{name}", "relaunch"))
        self.add_authorized_project_rule(rule_id="a", effect="quit-prod")
        # One retry carries both the authorization token and the accept flags.
        self.add_authorized_project_rule(
            rule_id="b", effect="relaunch", touches="apps:prod start-if-running",
            accept_conflict=["a"])
        stored = {r["id"]: r for r in task_state.current_rules(self.repo)}
        self.assertEqual(stored["b"]["acceptedConflicts"][0]["with"], "a")
        self.assertTrue(task_state.project_effect_authorization_matches(
            self.repo, stored["b"]))
        report = self.check("ship.l3")
        self.assertEqual(report["status"], "ok", report)
        self.assertTrue((self.repo / "ran-relaunch").exists())
        self.assertTrue((self.repo / "ran-quit").exists())

    def test_doctor_names_effect_with_malformed_header(self):
        self.make_effect("bad", "print('{}')\n")
        self.add_authorized_project_rule(rule_id="x", effect="bad")
        self.make_effect("bad", "# axon-touches: apps:prod nuke\nprint('{}')\n")
        all_issues = task_state.doctor_data(self.repo)["issues"]
        issues = [i for i in all_issues if i["code"] == "policy_touches_invalid"]
        self.assertEqual(len(issues), 1, all_issues)
        self.assertEqual(issues[0]["effect"], "bad")
        self.assertIn("nuke", issues[0]["message"])

    def test_malformed_effect_header_fails_before_confirmation(self):
        self.make_effect("bad", "# axon-touches: apps:prod nuke\nprint('{}')\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                task_state.cmd_policy_rule_add(task_state.argparse.Namespace(
                    repo=str(self.repo), id="x", scope=None, op=None, value=None,
                    effect="bad", when="ship.l3", params=None, match=None,
                    reason="test", mode="ask", by="user",
                    effect_authorization=None))
        self.assertEqual(ctx.exception.code, 2)
        self.assertNotIn("needs-confirmation", out.getvalue())

    # --- back-compat normalization ------------------------------------------
    def test_legacy_rule_maps_to_lock_decision_and_command_menu(self):
        rule = {"id": "ship-lock", "scope": "ship.level", "op": "lock", "value": "L3"}
        self.assertFalse(task_state.rule_is_generic(rule))
        self.assertEqual(task_state.rule_effect(rule), "lock-decision")
        self.assertEqual(task_state.rule_when(rule), "command:menu")

    def test_legacy_and_generic_validate_together(self):
        task_state.validate_rules([
            {"id": "ship-lock", "scope": "ship.level", "op": "lock", "value": "L3"},
            {"id": "stamp", "when": "ship", "effect": "stamp-date",
             "reason": "keep date fresh", "params": {"file": "R.md", "pattern": "x <DATE>"}},
        ])

    def test_generic_rule_requires_reason(self):
        with self.assertRaises(SystemExit):
            task_state.validate_rules([
                {"id": "g", "when": "ship", "effect": "stamp-date"}])

    def test_generic_rule_rejects_unknown_when(self):
        with self.assertRaises(SystemExit):
            task_state.validate_rules([
                {"id": "g", "when": "whenever", "effect": "stamp-date", "reason": "x"}])

    def test_pivot_event_is_builtin(self):
        # The new pre-MR pivot event is valid out of the box (no declaration needed).
        task_state.validate_rules([
            {"id": "g", "when": "ship.step.before:create-mr", "effect": "stamp-date",
             "reason": "pivot", "params": {"file": "R.md", "pattern": "x <DATE>"}}])

    def test_project_declared_event_becomes_valid(self):
        # A project-declared event in policy.events[] is accepted by validate_policy.
        task_state.cmd_policy_event_add(task_state.argparse.Namespace(
            repo=str(self.repo), name="custom.gate", description="x"))
        self.write_rules([{"id": "g", "when": "custom.gate", "effect": "stamp-date",
                           "reason": "custom", "params": {"file": "R.md", "pattern": "x <DATE>"}}])
        # still fail-closed: an undeclared event is rejected
        with self.assertRaises(SystemExit):
            self.write_rules([{"id": "g2", "when": "nope.undeclared", "effect": "stamp-date",
                               "reason": "bad", "params": {"file": "R.md", "pattern": "x <DATE>"}}])

    def test_legacy_declared_event_can_become_builtin(self):
        policy = task_state.default_policy()
        policy["events"] = [
            {"name": "spec.before:approve", "description": "legacy project event"}]
        policy["rules"] = [
            {"id": "r1", "when": "spec.before:approve", "effect": "stamp-date",
             "reason": "uses promoted built-in",
             "params": {"file": "R.md", "pattern": "x <DATE>"}}]
        task_state.validate_policy(policy)  # no raise

    def test_policy_event_add_list_remove(self):
        task_state.cmd_policy_event_add(task_state.argparse.Namespace(
            repo=str(self.repo), name="custom.gate", description="desc"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_policy_event_list(task_state.argparse.Namespace(
                repo=str(self.repo), json=True))
        payload = json.loads(out.getvalue())
        self.assertIn("custom.gate", {e["name"] for e in payload["events"]})
        self.assertIn("ship.step.before:create-mr", payload["builtin"])
        task_state.cmd_policy_event_remove(task_state.argparse.Namespace(
            repo=str(self.repo), name="custom.gate"))
        self.assertEqual(task_state.load_policy(self.repo).get("events", []), [])

    def test_policy_event_add_rejects_builtin_name(self):
        with self.assertRaises(SystemExit):
            task_state.cmd_policy_event_add(task_state.argparse.Namespace(
                repo=str(self.repo), name="ship.l3", description="dup"))

    def test_policy_check_rejects_undeclared_event(self):
        # Fail-closed on the CLI surface: a typo'd / undeclared event must error,
        # not silently pass as an empty no-op.
        with self.assertRaises(SystemExit):
            task_state.cmd_policy_check(task_state.argparse.Namespace(
                repo=str(self.repo), when="ship.step.before:creat-mr",
                changed=None, ship_level=None, decision=None, json=True))

    def test_policy_check_accepts_builtin_and_declared_events(self):
        # builtin pivot event is accepted
        self.check("ship.step.before:create-mr")
        # project-declared event is accepted
        task_state.cmd_policy_event_add(task_state.argparse.Namespace(
            repo=str(self.repo), name="custom.gate", description="x"))
        self.assertEqual(self.check("custom.gate")["status"], "ok")
        # wildcard stays valid
        self.check("*")

    def test_policy_event_remove_blocked_when_referenced(self):
        task_state.cmd_policy_event_add(task_state.argparse.Namespace(
            repo=str(self.repo), name="custom.gate", description="x"))
        self.write_rules([{"id": "r1", "when": "custom.gate", "effect": "stamp-date",
                           "reason": "uses it", "params": {"file": "R.md", "pattern": "x <DATE>"}}])
        with self.assertRaises(SystemExit):
            task_state.cmd_policy_event_remove(task_state.argparse.Namespace(
                repo=str(self.repo), name="custom.gate"))

    def test_rule_list_does_not_keyerror_on_generic(self):
        self.write_rules([{"id": "g", "when": "ship", "effect": "stamp-date",
                           "reason": "x", "params": {"file": "R", "pattern": "p"}}])
        task_state.cmd_policy_rule_list(task_state.argparse.Namespace(
            repo=str(self.repo), json=False))  # no raise

    # --- resolver ------------------------------------------------------------
    def test_resolve_builtin(self):
        kind, _ = task_state.resolve_effect(self.repo, "stamp-date")
        self.assertEqual(kind, "builtin")

    def test_resolve_project_local(self):
        self.make_effect("bump-version", "print('{}')\n")
        kind, path = task_state.resolve_effect(self.repo, "bump-version")
        self.assertEqual(kind, "project")
        self.assertTrue(str(path).endswith(".planning/effects/bump-version.py"))

    def test_cli_from_separate_worktree_loads_control_effect_but_uses_worktree_payload(self):
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.email", "t@t.co"],
            check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.name", "t"],
            check=True)
        (self.repo / "base.txt").write_text("base\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(self.repo), "add", "base.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "commit", "-q", "-m", "base"],
            check=True)
        worktree = self.repo / ".worktrees" / "TASK-1"
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-q", "-b",
             "task/TASK-1", str(worktree), "HEAD"],
            check=True)
        self.make_effect(
            "context-probe",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'effect-payload-root').write_text('ok')\n"
            "print(json.dumps({'status':'ok','message':ctx['repoRoot']}))\n")
        self.add_authorized_project_rule(
            rule_id="context-probe", when="ship", effect="context-probe")

        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(worktree),
             "policy", "check", "--when", "ship", "--json"],
            text=True, capture_output=True)

        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "ok")
        self.assertTrue((worktree / "effect-payload-root").exists())
        self.assertFalse((self.repo / "effect-payload-root").exists())

    def test_resolve_missing_fails(self):
        with self.assertRaises(SystemExit):
            task_state.resolve_effect(self.repo, "no-such-effect")

    def _task_ship_effect_workspace(self):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Ship checkout", type="feature",
            preset="full", priority="normal", depends_on=None, file_scope=None,
            owner=None, assignee=None, labels=None, external_ref=None,
            severity=None, due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))
        task_id = task_state.load_state(self.repo)["tasks"][-1]["id"]
        worktree = configure_task_worktree(self.repo, task_id)
        self.make_effect(
            "checkout-probe",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path('relative-effect').write_text('control')\n"
            "print(json.dumps({'status':'ok','message':ctx['repoRoot']}))\n")
        self.add_authorized_project_rule(
            rule_id="checkout-probe", when="ship", effect="checkout-probe")
        return task_id, worktree

    def test_task_ship_from_control_runs_trusted_effect_in_task_checkout(self):
        task_id, worktree = self._task_ship_effect_workspace()
        effects = worktree / ".planning/effects"
        effects.mkdir(parents=True, exist_ok=True)
        (effects / "checkout-probe.py").write_text("raise RuntimeError('untrusted')\n")
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "policy",
             "check", "--when", "ship", "--task-id", task_id, "--json"],
            cwd=self.temp.name, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["results"][0]["message"], str(worktree))
        self.assertEqual((worktree / "relative-effect").read_text(), "control")
        self.assertFalse((self.repo / "relative-effect").exists())

    def test_task_ship_missing_workspace_refuses_before_effect(self):
        task_id, worktree = self._task_ship_effect_workspace()
        subprocess.run(["git", "-C", str(self.repo), "worktree", "remove",
                        str(worktree)], check=True, capture_output=True)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "policy",
             "check", "--when", "ship", "--task-id", task_id, "--json"],
            cwd=self.temp.name, text=True, capture_output=True)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("invalid_task_workspace", result.stderr)
        self.assertFalse((self.repo / "relative-effect").exists())

    def test_task_ship_default_branch_snapshot_keeps_repository_root(self):
        task_id, _worktree = self._task_ship_effect_workspace()
        with task_state.planning_mutation(self.repo, "scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            workspace = task_state.get_task(state, task_id)["workspace"]
            workspace["executionScope"] = "default-branch"
            workspace["worktree"] = None
            workspace["preExecuteHeadSha"] = task_state.rev_parse(self.repo, "HEAD")
            task_state.save_state(self.repo, state, state["revision"])
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "policy",
             "check", "--when", "ship", "--task-id", task_id, "--json"],
            cwd=self.temp.name, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["results"][0]["message"], str(self.repo.resolve()))
        self.assertEqual((self.repo / "relative-effect").read_text(), "control")

    def test_project_effect_path_py39_compat(self):
        # Regression for Python 3.9: Path.stat(follow_symlinks=False) is not
        # supported before 3.10. project_effect_path must not raise TypeError.
        self.make_effect("compat-probe", "# probe\n")
        path = task_state.project_effect_path(self.repo, "compat-probe")
        self.assertTrue(path.exists())
        self.assertTrue(path.is_file())



    # --- project effect runner (fail-closed) --------------------------------
    def test_project_effect_ok(self):
        self.make_effect("e", "import json,sys; sys.stdin.read();"
                              " print(json.dumps({'status':'ok','message':'fine'}))\n")
        out = task_state.run_project_effect(
            task_state.project_effect_path(self.repo, "e"), {})
        self.assertEqual(out["status"], "ok")

    def test_project_effect_bad_json_blocks(self):
        self.make_effect("e", "print('not json')\n")
        out = task_state.run_project_effect(
            task_state.project_effect_path(self.repo, "e"), {})
        self.assertEqual(out["status"], "block")

    def test_project_effect_timeout_blocks(self):
        self.make_effect("e", "import time; time.sleep(5)\n")
        out = task_state.run_project_effect(
            task_state.project_effect_path(self.repo, "e"), {}, timeout=1)
        self.assertEqual(out["status"], "block")

    def test_rule_project_effect_timeout_defaults_to_30(self):
        self.assertEqual(task_state.rule_project_effect_timeout({}), 30)
        self.assertEqual(
            task_state.rule_project_effect_timeout(
                {"effect": "x", "when": "ship", "reason": "r"}),
            30)

    def test_rule_project_effect_timeout_reads_top_level(self):
        self.assertEqual(
            task_state.rule_project_effect_timeout({"timeoutSeconds": 600}),
            600)

    def test_validate_generic_rule_rejects_bad_timeout(self):
        base = {
            "id": "t", "when": "ship", "effect": "probe",
            "reason": "timeout probe",
        }
        for bad in (0, -1, 1801, 30.5, "600", True, None):
            rule = dict(base, timeoutSeconds=bad)
            with self.assertRaises(SystemExit):
                task_state.validate_generic_rule(rule)

    def test_validate_generic_rule_accepts_timeout_bounds(self):
        for value in (1, 600, 1800):
            task_state.validate_generic_rule({
                "id": "t", "when": "ship", "effect": "probe",
                "reason": "timeout probe", "timeoutSeconds": value,
            })

    def test_policy_rule_add_persists_timeout_seconds(self):
        self.make_effect(
            "probe",
            "print('{\"status\":\"ok\",\"message\":\"x\"}')\n")
        rule = {
            "id": "with-timeout", "when": "ship.l3", "effect": "probe",
            "reason": "test", "createdBy": "user", "mode": "ask",
            "timeoutSeconds": 600,
        }
        token = task_state.project_effect_authorization_token(self.repo, rule)
        task_state.cmd_policy_rule_add(task_state.argparse.Namespace(
            repo=str(self.repo), id="with-timeout", scope=None, op=None,
            value=None, effect="probe", when="ship.l3", params=None,
            match=None, reason="test", mode="ask", by="user",
            effect_authorization=token, timeout_seconds=600, touches=None,
            accept_conflict=None))
        stored = task_state.current_rules(self.repo)[0]
        self.assertEqual(stored["timeoutSeconds"], 600)

    def test_run_effect_honors_rule_timeoutSeconds(self):
        self.make_effect("e", "import time; time.sleep(5)\n")
        self.add_authorized_project_rule(rule_id="slow", when="ship", effect="e")
        rules = task_state.current_rules(self.repo)
        rules[0]["timeoutSeconds"] = 1
        task_state.save_policy_rules(self.repo, rules)
        rule = task_state.current_rules(self.repo)[0]
        out = task_state.run_effect(
            self.repo, rule,
            {"event": "ship", "repoRoot": str(self.repo), "rule": rule})
        self.assertEqual(out["status"], "block")
        self.assertIn("timed out after 1s", out["message"])

    def test_timeout_seconds_change_does_not_break_standing_auth(self):
        self.make_effect(
            "probe",
            "import json,sys; sys.stdin.read(); "
            "print(json.dumps({'status':'ok','message':'fine'}))\n")
        self.add_authorized_project_rule(
            rule_id="auth-stable", when="ship", effect="probe")
        rules = task_state.current_rules(self.repo)
        self.assertTrue(
            task_state.project_effect_authorization_matches(self.repo, rules[0]))
        rules[0]["timeoutSeconds"] = 600
        task_state.save_policy_rules(self.repo, rules)
        rule = task_state.current_rules(self.repo)[0]
        self.assertTrue(
            task_state.project_effect_authorization_matches(self.repo, rule))

    def test_project_effect_nonzero_blocks(self):
        self.make_effect("e", "import sys; sys.exit(3)\n")
        out = task_state.run_project_effect(
            task_state.project_effect_path(self.repo, "e"), {})
        self.assertEqual(out["status"], "block")

    def test_rule_match_is_enforced_before_project_effect_execution(self):
        self.make_effect(
            "probe",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'effect-ran').write_text('yes')\n"
            "print(json.dumps({'status':'ok','message':'ran'}))\n")
        self.add_authorized_project_rule(
            match={"shipLevel": "L3"}, params={"channel": "stable"})

        report = self.check("ship.l3", ship_level="L2")

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["results"], [])
        self.assertFalse((self.repo / "effect-ran").exists())

        report = self.check("ship.l3", ship_level="L3")

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["results"][0]["ruleId"], "project-effect")
        self.assertTrue((self.repo / "effect-ran").exists())

    def _make_ran_probe(self):
        self.make_effect(
            "probe",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'effect-ran').write_text('yes')\n"
            "print(json.dumps({'status':'ok','message':'ran'}))\n")

    def test_match_changed_paths_runs_effect_only_when_a_changed_file_matches(self):
        # TASK-299: match.changedPaths filters by changed-file globs.
        self._make_ran_probe()
        self.add_authorized_project_rule(match={"changedPaths": ["ixt-tool/**"]})

        report = self.check("ship.l3", changed="docs/x.md", ship_level="L3")
        self.assertEqual(report["results"], [])
        self.assertFalse((self.repo / "effect-ran").exists())

        report = self.check("ship.l3", ship_level="L3")
        self.assertEqual(report["results"], [])
        self.assertFalse((self.repo / "effect-ran").exists())

        report = self.check(
            "ship.l3", changed="docs/x.md,ixt-tool/sub/a.py", ship_level="L3")
        self.assertEqual(
            [r["ruleId"] for r in report["results"]], ["project-effect"])
        self.assertTrue((self.repo / "effect-ran").exists())

    def test_match_changed_paths_is_anded_with_exact_match(self):
        self._make_ran_probe()
        self.add_authorized_project_rule(
            match={"changedPaths": ["ixt-tool/**"], "shipLevel": "L3"})

        report = self.check("ship.l3", changed="ixt-tool/a.py", ship_level="L2")
        self.assertEqual(report["results"], [])
        self.assertFalse((self.repo / "effect-ran").exists())

        report = self.check("ship.l3", changed="ixt-tool/a.py", ship_level="L3")
        self.assertEqual(
            [r["ruleId"] for r in report["results"]], ["project-effect"])
        self.assertTrue((self.repo / "effect-ran").exists())

    def test_match_changed_paths_uses_authored_files(self):
        rule = {"match": {"changedPaths": ["ixt-tool/**"]}}
        bump_only = task_state.canonical_effect_context(
            self.repo, "ship.l3", changed=["ixt-tool/a.py"], authored_changed=[])
        self.assertFalse(task_state.rule_matches_context(rule, bump_only))
        authored = task_state.canonical_effect_context(
            self.repo, "ship.l3", changed=["ixt-tool/a.py"],
            authored_changed=["ixt-tool/a.py"])
        self.assertTrue(task_state.rule_matches_context(rule, authored))

    def test_match_changed_paths_must_be_non_empty_string_list(self):
        base = {"effect": "probe", "when": "ship.l3", "reason": "r"}
        for bad in ([], "ixt-tool/**", [""], [1]):
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit):
                    task_state.validate_generic_rule(
                        {**base, "match": {"changedPaths": bad}})
        task_state.validate_generic_rule(
            {**base, "match": {"changedPaths": ["a/**"]}})
        ctx = task_state.canonical_effect_context(
            self.repo, "ship.l3", changed=["a/b.py"])
        for bad in ([], "a/**", [1]):
            with self.subTest(runtime=bad):
                self.assertFalse(task_state.rule_matches_context(
                    {"match": {"changedPaths": bad}}, ctx))

    def test_changed_project_effect_scope_needs_confirmation_without_execution(self):
        self.make_effect(
            "probe",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'effect-ran').write_text('yes')\n"
            "print(json.dumps({'status':'ok','message':'ran'}))\n")
        self.add_authorized_project_rule(
            match={"shipLevel": "L3"}, params={"channel": "stable"})
        rules = task_state.current_rules(self.repo)
        rules[0]["params"] = {"channel": "beta"}
        task_state.save_policy_rules(self.repo, rules)

        report = self.check("ship.l3", ship_level="L3")

        self.assertEqual(report["status"], "needs-confirmation")
        self.assertEqual(report["results"][0]["code"], "needs-confirmation")
        self.assertIn("policy rule replace", report["results"][0]["message"])
        self.assertIn(report["results"][0]["authorizationToken"], report["results"][0]["message"])
        self.assertEqual(
            report["results"][0]["authorization"]["params"],
            {"channel": "beta"})
        self.assertFalse((self.repo / "effect-ran").exists())

    def test_changed_project_effect_script_needs_confirmation_without_execution(self):
        self.make_effect(
            "probe",
            "import json; print(json.dumps({'status':'ok','message':'v1'}))\n")
        self.add_authorized_project_rule(params={"channel": "stable"})
        self.make_effect(
            "probe",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'effect-ran').write_text('v2')\n"
            "print(json.dumps({'status':'ok','message':'v2'}))\n")

        report = self.check("ship.l3")

        self.assertEqual(report["status"], "needs-confirmation")
        self.assertEqual(report["results"][0]["code"], "needs-confirmation")
        self.assertFalse((self.repo / "effect-ran").exists())

    _APPLIES_HEADER = "# axon-applies-paths: _src/**\n"
    _PROBE_V1 = "import json; print(json.dumps({'status':'ok','message':'v1'}))\n"
    _PROBE_V2 = (
        "import json,pathlib,sys\n"
        "ctx=json.load(sys.stdin)\n"
        "pathlib.Path(ctx['repoRoot'],'effect-ran').write_text('v2')\n"
        "print(json.dumps({'status':'ok','message':'v2'}))\n")

    def _stale_applies_paths_probe(
        self, authorized_header=_APPLIES_HEADER, stale_header=_APPLIES_HEADER,
    ):
        """Authorize v1 with one header, then rewrite the effect so auth is stale."""
        self.make_effect("probe", authorized_header + self._PROBE_V1)
        self.add_authorized_project_rule()
        self.make_effect("probe", stale_header + self._PROBE_V2)

    def _propose_ship_l3(self, changed):
        return task_state.propose_policy_rules(
            self.repo, task_state.current_rules(self.repo), "ship.l3",
            changed=changed, ship_level="L3", merged_to_default=True)

    def test_applies_paths_soft_skips_stale_auth_out_of_scope(self):
        self._stale_applies_paths_probe()
        report = self.check("ship.l3", changed="docs/a.md")
        self.assertEqual(report["status"], "ok")
        result = report["results"][0]
        self.assertEqual(result["code"], "skip-stale-auth-out-of-scope")
        self.assertTrue(result["authorizationToken"].startswith("sha256:"))
        self.assertEqual(result["authorization"]["effect"], "probe")
        self.assertFalse((self.repo / "effect-ran").exists())
        notice = task_state.stale_auth_skip_notice(
            "TASK-1", "ship.l3", report["results"])
        self.assertEqual(notice["code"], "skip-stale-auth-out-of-scope")
        self.assertEqual(notice["results"], [result])
        self.assertIn(result["authorizationToken"], result["message"])
        self.assertIsNone(task_state.stale_auth_skip_notice(
            "TASK-1", "ship.l3", [{"status": "ok"}]))

    def test_applies_paths_propose_soft_skips_stale_auth_out_of_scope(self):
        self._stale_applies_paths_probe()
        report = self._propose_ship_l3(["docs/a.md"])
        self.assertEqual(report["status"], "ok")
        result = report["results"][0]
        self.assertEqual(result["code"], "skip-stale-auth-out-of-scope")
        self.assertIs(result["proposable"], False)
        # The snapshot digest keeps the `sha256:` wire format that proposal
        # fingerprints and ship markers already recorded.
        self.assertEqual(
            report["proposalSnapshot"]["rules"][0]["effectSha256"],
            task_state.policy_effect_sha256(self.repo, "probe"))
        self.assertTrue(result["authorizationToken"].startswith("sha256:"))
        self.assertEqual(result["authorization"]["effect"], "probe")
        self.assertFalse((self.repo / "effect-ran").exists())

    def test_stale_auth_without_header_needs_confirmation_with_changed_files(self):
        self._stale_applies_paths_probe(authorized_header="", stale_header="")
        report = self.check("ship.l3", changed="docs/a.md")
        self.assertEqual(report["status"], "needs-confirmation")
        self.assertEqual(report["results"][0]["code"], "needs-confirmation")
        proposal = self._propose_ship_l3(["docs/a.md"])
        self.assertEqual(proposal["status"], "needs-confirmation")
        self.assertFalse((self.repo / "effect-ran").exists())

    def test_applies_paths_added_after_authorization_does_not_soft_skip(self):
        # The stale bytes must not pick their own scope: only globs that were
        # part of the confirmed authorization may waive the confirmation.
        self._stale_applies_paths_probe(authorized_header="")
        report = self.check("ship.l3", changed="docs/a.md")
        self.assertEqual(report["status"], "needs-confirmation")
        proposal = self._propose_ship_l3(["docs/a.md"])
        self.assertEqual(proposal["status"], "needs-confirmation")
        self.assertFalse((self.repo / "effect-ran").exists())

    def test_applies_paths_rewritten_header_uses_authorized_globs(self):
        self._stale_applies_paths_probe(
            stale_header="# axon-applies-paths: never/**\n")
        report = self.check(
            "ship.l3", changed=".planning/effects/probe.py,_src/x.c")
        self.assertEqual(report["status"], "needs-confirmation")
        proposal = self._propose_ship_l3(["_src/x.c"])
        self.assertEqual(proposal["status"], "needs-confirmation")
        self.assertFalse((self.repo / "effect-ran").exists())

    def test_applies_paths_hand_edited_authorization_does_not_soft_skip(self):
        self._stale_applies_paths_probe()
        rules = task_state.current_rules(self.repo)
        rules[0]["standingAuthorization"]["appliesPaths"] = ["never/**"]
        task_state.save_policy_rules(self.repo, rules)
        report = self.check("ship.l3", changed="docs/a.md")
        self.assertEqual(report["status"], "needs-confirmation")
        self.assertFalse((self.repo / "effect-ran").exists())

    def test_applies_paths_bare_directory_glob_covers_its_files(self):
        self._stale_applies_paths_probe(
            authorized_header="# axon-applies-paths: _src, bpfmock/\n")
        for changed in ("_src/x.c", "bpfmock/deep/y.c"):
            with self.subTest(changed=changed):
                report = self.check("ship.l3", changed=changed)
                self.assertEqual(report["status"], "needs-confirmation")
        report = self.check("ship.l3", changed="_srcs/x.c")
        self.assertEqual(report["status"], "ok")

    def test_applies_paths_malformed_header_rejected_at_authorization(self):
        self.make_effect("probe", "# axon-applies-paths:\n" + self._PROBE_V1)
        with self.assertRaises(SystemExit):
            self.add_authorized_project_rule()
        self.assertEqual(task_state.current_rules(self.repo), [])

    def test_applies_paths_stale_auth_in_scope_still_needs_confirmation(self):
        self._stale_applies_paths_probe()
        report = self.check("ship.l3", changed="_src/x.c")
        self.assertEqual(report["status"], "needs-confirmation")
        self.assertEqual(report["results"][0]["code"], "needs-confirmation")
        self.assertFalse((self.repo / "effect-ran").exists())

    def test_applies_paths_stale_auth_empty_authored_needs_confirmation(self):
        self._stale_applies_paths_probe()
        report = task_state.check_policy_rules(
            self.repo, task_state.current_rules(self.repo), "ship.l3",
            changed=["docs/a.md"], authored_changed=[],
            ship_level="L3", merged_to_default=True)
        self.assertEqual(report["status"], "needs-confirmation")
        self.assertFalse((self.repo / "effect-ran").exists())

    def test_applies_paths_authorized_effect_still_runs(self):
        body = (
            "# axon-applies-paths: _src/**\n"
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'effect-ran').write_text('yes')\n"
            "print(json.dumps({'status':'ok','message':'ran'}))\n")
        self.make_effect("probe", body)
        self.add_authorized_project_rule()
        report = self.check("ship.l3", changed="docs/a.md")
        self.assertEqual(report["status"], "ok")
        self.assertTrue((self.repo / "effect-ran").exists())

    def test_applies_paths_malformed_header_fails_closed(self):
        self._stale_applies_paths_probe(stale_header="# axon-applies-paths:\n")
        with self.assertRaises(SystemExit):
            self.check("ship.l3", changed="docs/a.md")
        with self.assertRaises(SystemExit):
            self._propose_ship_l3(["docs/a.md"])

    def test_authorized_effect_executes_verified_bytes_when_path_changes_before_spawn(self):
        self.make_effect(
            "probe",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "root=pathlib.Path(ctx['repoRoot'])\n"
            "runtime={\n"
            "  'file':str(pathlib.Path(__file__).resolve()),\n"
            "  'argv0':str(pathlib.Path(sys.argv[0]).resolve()),\n"
            "  'path0':str(pathlib.Path(sys.path[0]).resolve()),\n"
            "  'cwd':str(pathlib.Path.cwd().resolve()),\n"
            "  'event':ctx['event'],\n"
            "}\n"
            "(root/'authorized-runtime.json').write_text(json.dumps(runtime))\n"
            "(root/'authorized-effect-ran').write_text('v1')\n"
            "print(json.dumps({'status':'ok','message':'v1'}))\n")
        self.add_authorized_project_rule()
        effect = task_state.project_effect_path(self.repo, "probe")
        replacement = (
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'replacement-effect-ran').write_text('v2')\n"
            "print(json.dumps({'status':'ok','message':'v2'}))\n"
        )
        real_run = subprocess.run
        replaced = False

        def replace_effect_before_spawn(*args, **kwargs):
            nonlocal replaced
            command = args[0]
            if not replaced and str(effect) in command:
                replaced = True
                effect.write_text(replacement, encoding="utf-8")
            return real_run(*args, **kwargs)

        with mock.patch.object(
            task_state.subprocess,
            "run",
            side_effect=replace_effect_before_spawn,
        ):
            report = self.check("ship.l3")

        self.assertTrue(replaced)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["results"][0]["message"], "v1")
        self.assertEqual(
            (self.repo / "authorized-effect-ran").read_text(encoding="utf-8"),
            "v1",
        )
        self.assertFalse((self.repo / "replacement-effect-ran").exists())
        runtime = json.loads(
            (self.repo / "authorized-runtime.json").read_text(encoding="utf-8")
        )
        self.assertEqual(runtime["file"], str(effect.resolve()))
        self.assertEqual(runtime["argv0"], str(effect.resolve()))
        self.assertEqual(runtime["path0"], str(effect.parent.resolve()))
        self.assertEqual(runtime["cwd"], str(self.repo.resolve()))
        self.assertEqual(runtime["event"], "ship.l3")

    # --- project effect: check-multi-ai-support (TASK-27) --------------------
    def _install_multi_ai_effect(self):
        src = (pathlib.Path(__file__).resolve().parent.parent
               / "examples" / "effects" / "check-multi-ai-support.py")
        self.make_effect("check-multi-ai-support", src.read_text(encoding="utf-8"))
        return task_state.project_effect_path(self.repo, "check-multi-ai-support")

    def _run_multi_ai(self, changed, event="spec.before:approve", artifact_text=None):
        effect = self._install_multi_ai_effect()
        if artifact_text is not None:
            base = self.repo / "tasks" / "TASK-1"
            base.mkdir(parents=True, exist_ok=True)
            name = "plan.md" if event.startswith("plan") else "spec.md"
            (base / name).write_text(artifact_text, encoding="utf-8")
        ctx = {"event": event, "repoRoot": str(self.repo),
               "changedFiles": changed, "rule": {"params": {}}}
        return task_state.run_project_effect(effect, ctx)

    def test_multi_ai_not_triggered_is_ok(self):
        out = self._run_multi_ai(["docs/readme.md", "scripts/foo.py"])
        self.assertEqual(out["status"], "ok")

    def test_multi_ai_triggered_missing_section_blocks(self):
        out = self._run_multi_ai(
            ["plugins/axon/skills/x/SKILL.md", "tasks/TASK-1/spec.md"],
            artifact_text="# Spec\n\nno ai section here\n")
        self.assertEqual(out["status"], "block")

    def test_multi_ai_triggered_missing_a_host_blocks(self):
        out = self._run_multi_ai(
            ["plugins/axon/commands/x.md", "tasks/TASK-1/spec.md"],
            artifact_text="# Spec\n\n## Multi-AI support check\nClaude, Codex, Cursor\n")
        self.assertEqual(out["status"], "block")  # Gemini missing

    def test_multi_ai_triggered_complete_is_ok(self):
        out = self._run_multi_ai(
            ["plugins/axon/agents/x.md", "tasks/TASK-1/spec.md"],
            artifact_text="# Spec\n\n## Multi-AI support check\n"
                          "Claude / Codex / Cursor / Antigravity / Gemini / Copilot\n")
        self.assertEqual(out["status"], "ok")

    def test_multi_ai_triggered_no_artifact_blocks(self):
        out = self._run_multi_ai(["plugins/axon/skills/x/SKILL.md"])
        self.assertEqual(out["status"], "block")

    def test_multi_ai_plan_event_reads_plan(self):
        out = self._run_multi_ai(
            ["plugins/axon/platforms/cursor/rule.mdc", "tasks/TASK-1/plan.md"],
            event="plan.before:approve",
            artifact_text="# Plan\n\n## Multi-AI support check\n"
                          "Claude Codex Cursor Antigravity Gemini Copilot\n")
        self.assertEqual(out["status"], "ok")

    # --- built-in effects ----------------------------------------------------
    def test_require_files_together_blocks_partial(self):
        self.write_rules([{"id": "grp", "when": "ship", "effect": "require-files-together",
                           "reason": "x", "params": {"files": ["a.py", "b.py"]}}])
        report = self.check("ship", changed="a.py")
        self.assertEqual(report["status"], "block")

    def test_require_files_together_ok_when_all(self):
        self.write_rules([{"id": "grp", "when": "ship", "effect": "require-files-together",
                           "reason": "x", "params": {"files": ["a.py", "b.py"]}}])
        self.assertEqual(self.check("ship", changed="a.py,b.py")["status"], "ok")

    def test_require_files_together_ok_when_none(self):
        self.write_rules([{"id": "grp", "when": "ship", "effect": "require-files-together",
                           "reason": "x", "params": {"files": ["a.py", "b.py"]}}])
        self.assertEqual(self.check("ship", changed="z.py")["status"], "ok")

    def test_stamp_date_ok_with_today_local(self):
        today = task_state.dt.date.today().isoformat()
        (self.repo / "R.md").write_text(f"Release: {today}\n", encoding="utf-8")
        self.write_rules([{"id": "d", "when": "ship", "effect": "stamp-date", "reason": "x",
                           "params": {"file": "R.md", "pattern": "Release: <DATE>"}}])
        self.assertEqual(self.check("ship")["status"], "ok")

    def test_stamp_date_warns_when_stale(self):
        (self.repo / "R.md").write_text("Release: 2000-01-01\n", encoding="utf-8")
        self.write_rules([{"id": "d", "when": "ship", "effect": "stamp-date", "reason": "x",
                           "params": {"file": "R.md", "pattern": "Release: <DATE>"}}])
        self.assertEqual(self.check("ship")["status"], "warn")

    # --- policy check event matching ----------------------------------------
    def test_check_only_runs_matching_when(self):
        self.write_rules([{"id": "g", "when": "ship.l3", "effect": "require-files-together",
                           "reason": "x", "params": {"files": ["a", "b"]}}])
        # event ship (not ship.l3) → rule does not fire
        self.assertEqual(self.check("ship", changed="a")["status"], "ok")
        self.assertEqual(self.check("ship.l3", changed="a")["status"], "block")

    def test_ship_l3_context_never_infers_merge_from_event_name(self):
        unproven = task_state.canonical_effect_context(
            self.repo, "ship.l3")
        proven = task_state.canonical_effect_context(
            self.repo, "ship.l3", merged_to_default=True)

        self.assertFalse(unproven["mergedToDefault"])
        self.assertTrue(proven["mergedToDefault"])

    def test_public_ship_l3_check_requires_authoritative_task_record(self):
        self.make_effect(
            "must-not-run",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'premature-effect').write_text('bad')\n"
            "print(json.dumps({'status':'ok','message':'ran'}))\n")
        self.write_rules([{
            "id": "post-merge", "when": "ship.l3",
            "effect": "must-not-run", "reason": "only after merge",
        }])

        with self.assertRaises(SystemExit) as raised:
            task_state.cmd_policy_check(task_state.argparse.Namespace(
                repo=str(self.repo), when="ship.l3", changed=None,
                ship_level="L3", decision=None, request_text=None,
                task_id=None, json=True))

        self.assertEqual(raised.exception.code, 2)
        self.assertFalse((self.repo / "premature-effect").exists())

    def test_authoritative_merge_requires_completed_recorded_provider_proof(self):
        base = {
            "status": "completed", "step": "done", "result": "merged",
            "shipGate": {
                "gateKind": "external-mr",
                "prRef": "https://github.com/acme/project/pull/17",
                "mergeProof": {
                    "providerPrRef":
                        "https://github.com/acme/project/pull/17",
                    "providerState": "MERGED",
                    "mergeShaContained": True,
                },
            },
        }
        self.assertTrue(task_state.authoritative_merged_to_default(base))
        for mutation in (
            {"status": "active"},
            {"step": "ship"},
            {"result": None},
            {"shipGate": {}},
        ):
            with self.subTest(mutation=mutation):
                self.assertFalse(task_state.authoritative_merged_to_default(
                    {**base, **mutation}))

    def test_check_empty_when_no_rule(self):
        self.assertEqual(self.check("ship.l3")["status"], "ok")

    def test_check_passes_through_effect_extra_fields(self):
        self.make_effect("propose", "import json,sys; sys.stdin.read();"
                         " print(json.dumps({'status':'warn','message':'m',"
                         "'proposedSegment':'minor'}))\n")
        self.write_rules([{"id": "p", "when": "ship.l3", "effect": "propose",
                           "reason": "x"}])
        report = self.check("ship.l3")
        self.assertEqual(report["results"][0]["proposedSegment"], "minor")

    def test_policy_propose_uses_engine_owned_bump_proposer_without_execution(self):
        self.make_effect(
            "bump-all",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'proposal-executed').write_text('bad')\n"
            "print(json.dumps({'status':'warn','message':'script proposal',"
            "'proposedSegment':'major'}))\n")
        self.write_rules([{
            "id": "release-bump",
            "when": "ship.step.before:create-mr",
            "effect": "bump-all",
            "reason": "release",
            "params": {"segment": "ask"},
        }])

        report = self.propose(
            "ship.step.before:create-mr",
            changed=",".join(f"file-{index}.py" for index in range(11)),
            ship_level="L3")

        self.assertEqual(report["status"], "ok")
        self.assertEqual(
            report["proposableEffects"], ["bump-all", "bump-version"])
        self.assertEqual(
            report["effectDecisions"],
            {"release-bump": {"segment": "minor"}})
        self.assertEqual(
            report["results"][0]["choices"], ["major", "minor", "patch"])
        self.assertEqual(report["results"][0]["proposer"], "engine:semver-segment")
        self.assertFalse((self.repo / "proposal-executed").exists())

    def test_policy_propose_never_executes_unregistered_project_effect(self):
        self.make_effect(
            "custom-release",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'custom-proposal-executed').write_text('bad')\n"
            "print(json.dumps({'status':'warn','message':'script proposal',"
            "'proposedSegment':'major'}))\n")
        self.write_rules([{
            "id": "custom",
            "when": "ship.step.before:create-mr",
            "effect": "custom-release",
            "reason": "custom release",
        }])

        report = self.propose("ship.step.before:create-mr", changed="a.py")

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["effectDecisions"], {})
        self.assertFalse(report["results"][0]["proposable"])
        self.assertEqual(
            report["results"][0]["reason"], "no engine-owned proposer")
        self.assertFalse((self.repo / "custom-proposal-executed").exists())

    def test_policy_propose_returns_deterministic_exact_snapshot_fingerprint(self):
        self.make_effect(
            "bump-all",
            "import json; print(json.dumps({'status':'ok','message':'unused'}))\n")
        self.write_rules([{
            "id": "release-bump",
            "when": "ship.step.before:create-mr",
            "effect": "bump-all",
            "reason": "release",
            "params": {"segment": "ask", "channel": "stable"},
            "match": {"shipLevel": "L3"},
        }])

        first = self.propose(
            "ship.step.before:create-mr", changed="a.py,b.py",
            ship_level="L3")
        second = self.propose(
            "ship.step.before:create-mr", changed="a.py,b.py",
            ship_level="L3")

        self.assertIn("proposalFingerprint", first)
        self.assertTrue(first["proposalFingerprint"].startswith("sha256:"))
        self.assertEqual(first["proposalFingerprint"], second["proposalFingerprint"])
        self.assertEqual(first["proposalSnapshot"], second["proposalSnapshot"])
        snapshot = first["proposalSnapshot"]
        self.assertEqual(
            snapshot["context"],
            {
                "event": "ship.step.before:create-mr",
                "repoRoot": str(self.repo.resolve()),
                "changedFiles": ["a.py", "b.py"],
                # No ship-commit provenance supplied here, so the authored set
                # mirrors the full diff (TASK-133).
                "authoredChangedFiles": ["a.py", "b.py"],
                "shipLevel": "L3",
                "requestText": None,
                "mergedToDefault": False,
                # TASK-153: the semver proposer reads the task's type instead of
                # counting files. This caller supplies no task, so it is None and
                # the file-count fallback still applies.
                "taskType": None,
            })
        rule = snapshot["rules"][0]
        self.assertEqual(rule["id"], "release-bump")
        self.assertEqual(rule["effect"], "bump-all")
        self.assertEqual(
            rule["params"], {"segment": "ask", "channel": "stable"})
        self.assertEqual(rule["match"], {"shipLevel": "L3"})
        self.assertTrue(rule["effectSha256"].startswith("sha256:"))
        self.assertEqual(rule["decision"], {"segment": "patch"})

    def test_propose_and_execute_match_same_sorted_deduplicated_changed_files(self):
        rule = {
            "id": "ordered-files",
            "when": "ship.step.before:create-mr",
            "effect": "require-files-together",
            "reason": "canonical ordering",
            "params": {"files": ["a.py", "b.py"]},
            "match": {"changedFiles": ["a.py", "b.py"]},
        }

        proposal = task_state.propose_policy_rules(
            self.repo, [rule], "ship.step.before:create-mr",
            ["b.py", "a.py", "b.py"], "l3")
        execution = task_state.check_policy_rules(
            self.repo, [rule], "ship.step.before:create-mr",
            ["b.py", "a.py", "b.py"], "l3")

        self.assertEqual(
            [item["ruleId"] for item in proposal["results"]],
            ["ordered-files"])
        self.assertEqual(
            [item["ruleId"] for item in execution["results"]],
            ["ordered-files"])
        self.assertEqual(
            proposal["proposalSnapshot"]["context"]["changedFiles"],
            ["a.py", "b.py"])

    def test_propose_and_execute_match_same_per_rule_decision_context(self):
        self.make_effect(
            "bump-all",
            "import json; print(json.dumps({'status':'ok','message':'applied'}))\n")
        self.write_rules([{
            "id": "decision-match",
            "when": "ship.step.before:create-mr",
            "effect": "bump-all",
            "reason": "canonical decision",
            "params": {"segment": "ask"},
            "match": {"decision": {"segment": "patch"}},
        }])
        rules = task_state.current_rules(self.repo)

        proposal = task_state.propose_policy_rules(
            self.repo, rules, "ship.step.before:create-mr",
            ["a.py"], "L3")
        execution = task_state.check_policy_rules(
            self.repo, rules, "ship.step.before:create-mr",
            ["a.py"], "L3",
            effect_decisions={"decision-match": {"segment": "patch"}})

        self.assertEqual(
            [item["ruleId"] for item in proposal["results"]],
            ["decision-match"])
        self.assertEqual(
            [item["ruleId"] for item in execution["results"]],
            ["decision-match"])
        self.assertEqual(
            proposal["proposalSnapshot"]["rules"][0]["context"],
            task_state.canonical_effect_context(
                self.repo, "ship.step.before:create-mr",
                changed=["a.py"], ship_level="L3", rule=rules[0],
                decision={"segment": "patch"}))

    # --- policy rule check (create gate) ------------------------------------
    def test_rule_check_flags_missing_effect(self):
        self.write_rules([{"id": "g", "when": "ship", "effect": "ghost", "reason": "x"}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            task_state.cmd_policy_rule_check(task_state.argparse.Namespace(repo=str(self.repo)))
        report = json.loads(out.getvalue())
        self.assertFalse(report["ok"])
        self.assertTrue(any(p["rule"] == "g" for p in report["problems"]))

    def test_rule_check_passes_clean(self):
        self.make_effect("bump-version", "print('{}')\n")
        self.write_rules([{"id": "g", "when": "ship.l3", "effect": "bump-version",
                           "reason": "x"}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_policy_rule_check(task_state.argparse.Namespace(repo=str(self.repo)))
        self.assertTrue(json.loads(out.getvalue())["ok"])

    # --- add gate rejects unresolvable effect -------------------------------
    def test_add_generic_rule_rejects_unknown_effect(self):
        with self.assertRaises(SystemExit):
            task_state.cmd_policy_rule_add(task_state.argparse.Namespace(
                repo=str(self.repo), id="g", scope=None, op=None, value=None,
                effect="ghost", when="ship.l3", params=None, match=None,
                reason="x", by=None))

    # --- example project-local effect: bump-version (two phases) ------------
    def _bump_example(self):
        return (pathlib.Path(task_state.__file__).resolve().parent.parent
                / "examples" / "effects" / "bump-version.py")

    def _run_bump(self, payload):
        return task_state.run_project_effect(self._bump_example(), payload)

    def test_bump_version_propose_phase_changes_nothing(self):
        (self.repo / "v.txt").write_text("1.0.0-beta\n", encoding="utf-8")
        res = self._run_bump({"repoRoot": str(self.repo), "changedFiles": ["a"],
                              "rule": {"params": {"versionFile": "v.txt", "segment": "ask",
                                                  "keepSuffix": "-beta"}}})
        self.assertEqual(res["status"], "warn")
        self.assertIn(res["proposedSegment"], ("patch", "minor"))
        self.assertEqual((self.repo / "v.txt").read_text().strip(), "1.0.0-beta")

    def test_bump_version_apply_minor_keeps_suffix(self):
        (self.repo / "v.txt").write_text("1.0.0-beta\n", encoding="utf-8")
        res = self._run_bump({"repoRoot": str(self.repo), "changedFiles": ["a"],
                              "decision": {"segment": "minor"},
                              "rule": {"params": {"versionFile": "v.txt", "segment": "ask",
                                                  "keepSuffix": "-beta"}}})
        self.assertEqual(res["status"], "ok")
        self.assertEqual((self.repo / "v.txt").read_text().strip(), "1.1.0-beta")

    def test_bump_version_apply_major_resets_lower(self):
        (self.repo / "v.txt").write_text("1.2.3-beta\n", encoding="utf-8")
        self._run_bump({"repoRoot": str(self.repo),
                        "decision": {"segment": "major"},
                        "rule": {"params": {"versionFile": "v.txt", "segment": "ask",
                                            "keepSuffix": "-beta"}}})
        self.assertEqual((self.repo / "v.txt").read_text().strip(), "2.0.0-beta")

    def test_bump_version_stamps_readme_local_date(self):
        (self.repo / "v.txt").write_text("1.0.0-beta\n", encoding="utf-8")
        (self.repo / "README.md").write_text("Release date: 2000-01-01\n", encoding="utf-8")
        self._run_bump({"repoRoot": str(self.repo),
                        "decision": {"segment": "patch"},
                        "rule": {"params": {"versionFile": "v.txt", "segment": "ask",
                                            "keepSuffix": "-beta", "readmeFile": "README.md",
                                            "readmeDatePattern": "Release date: <DATE>"}}})
        today = task_state.dt.date.today().isoformat()
        self.assertIn(f"Release date: {today}", (self.repo / "README.md").read_text())

    def test_bump_version_end_to_end_via_registered_rule(self):
        # Drive the example effect through the same seam the ship skill uses:
        # a project-local rule resolved by check_policy_rules at --when ship.l3.
        import shutil
        effects = self.repo / ".planning" / "effects"
        effects.mkdir(parents=True, exist_ok=True)
        shutil.copy(self._bump_example(), effects / "bump-version.py")
        (self.repo / "v.txt").write_text("1.0.0-beta\n", encoding="utf-8")
        self.write_rules([{"id": "bump", "when": "ship.l3", "effect": "bump-version",
                           "reason": "bump on L3", "match": {"mergedToDefault": True},
                           "params": {"versionFile": "v.txt", "segment": "ask",
                                      "keepSuffix": "-beta"}}])
        # ship event (not ship.l3) must not fire the rule
        self.assertEqual(self.check("ship", changed="v.txt")["status"], "ok")
        # ship.l3 propose phase: warn + proposedSegment, file untouched
        report = self.check("ship.l3", changed="v.txt")
        self.assertEqual(report["status"], "warn")
        self.assertIn(report["results"][0]["proposedSegment"], ("patch", "minor"))
        self.assertEqual((self.repo / "v.txt").read_text().strip(), "1.0.0-beta")
        # ship.l3 apply phase: feeding the confirmed segment back through the same
        # `policy check` seam drives the effect's APPLY run and bumps the file.
        report = self.check("ship.l3", changed="v.txt", decision={"segment": "minor"})
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["results"][0]["appliedChanges"],
                         ["v.txt: 1.0.0-beta -> 1.1.0-beta"])
        self.assertEqual((self.repo / "v.txt").read_text().strip(), "1.1.0-beta")

    # --- project-local effect: bump-all (multi-file) ------------------------
    def _bump_all_example(self):
        return (pathlib.Path(task_state.__file__).resolve().parent.parent
                / "examples" / "effects" / "bump-all.py")

    def _run_bump_all(self, payload):
        return task_state.run_project_effect(self._bump_all_example(), payload)

    def test_bump_all_applies_multi_file_and_regenerates_codex_build(self):
        (self.repo / "a.json").write_text('{\n  "version": "1.0.0-beta"\n}\n', encoding="utf-8")
        (self.repo / "b.json").write_text(
            '{\n  "version": "1.0.0-beta+codex.20260101000000"\n}\n', encoding="utf-8")
        (self.repo / "R.md").write_text(
            "> Version: `1.0.0-beta`\n> Release date: 2000-01-01\n", encoding="utf-8")
        params = {"segment": "ask", "keepSuffix": "-beta",
                  "versionFiles": [
                      {"file": "a.json", "pattern": '"version": "<VER>"'},
                      {"file": "b.json", "pattern": '"version": "<VER>"'},
                      {"file": "R.md", "pattern": "> Version: `<VER>`"}],
                  "dateStamps": [{"file": "R.md", "pattern": "Release date: <DATE>"}]}
        res = self._run_bump_all({"repoRoot": str(self.repo), "changedFiles": ["a"],
                                  "decision": {"segment": "minor"},
                                  "rule": {"params": params}})
        self.assertEqual(res["status"], "ok")
        self.assertIn("1.1.0-beta", (self.repo / "a.json").read_text())
        b = (self.repo / "b.json").read_text()
        self.assertIn("1.1.0-beta+codex.", b)              # suffix kept, build present
        self.assertNotIn("+codex.20260101000000", b)       # old timestamp regenerated
        self.assertIn("> Version: `1.1.0-beta`", (self.repo / "R.md").read_text())
        today = task_state.dt.date.today().isoformat()
        self.assertIn(f"Release date: {today}", (self.repo / "R.md").read_text())

    def test_bump_all_auto_obeys_the_engine_decision(self):
        """TASK-153, found in review: fixing the engine's proposer was not enough.
        With `segment: "auto"` the effect threw the decision away and recomputed
        from `changedFiles` with its own file-count hint — so the fix was bypassed
        in exactly the mode it was meant to restore, and apply still disagreed with
        propose. Here the engine says `patch` while 18 changed files would make the
        old local heuristic say `minor`."""
        (self.repo / "a.json").write_text(
            '{"version": "1.0.0-beta"}', encoding="utf-8")
        params = {"segment": "auto", "keepSuffix": "-beta",
                  "versionFiles": [{"file": "a.json", "pattern": '"version": "<VER>"'}]}
        res = self._run_bump_all({
            "repoRoot": str(self.repo),
            "changedFiles": [f"f{i}.md" for i in range(18)],
            "decision": {"segment": "patch"},
            "rule": {"params": params}})
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("1.0.1-beta", (self.repo / "a.json").read_text())

    def test_bump_all_auto_falls_back_when_no_decision_is_supplied(self):
        """A standalone run outside a ship carries no decision; the local hint is
        still the answer there."""
        (self.repo / "a.json").write_text(
            '{"version": "1.0.0-beta"}', encoding="utf-8")
        params = {"segment": "auto", "keepSuffix": "-beta",
                  "versionFiles": [{"file": "a.json", "pattern": '"version": "<VER>"'}]}
        res = self._run_bump_all({
            "repoRoot": str(self.repo),
            "changedFiles": [f"f{i}.md" for i in range(18)],
            "rule": {"params": params}})
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("1.1.0-beta", (self.repo / "a.json").read_text())

    def test_bump_all_propose_phase_changes_nothing(self):
        (self.repo / "a.json").write_text('{"version": "1.0.0-beta"}', encoding="utf-8")
        params = {"segment": "ask",
                  "versionFiles": [{"file": "a.json", "pattern": '"version": "<VER>"'}]}
        res = self._run_bump_all({"repoRoot": str(self.repo), "changedFiles": ["a", "b"],
                                  "rule": {"params": params}})
        self.assertEqual(res["status"], "warn")
        self.assertIn("proposedSegment", res)
        self.assertEqual((self.repo / "a.json").read_text(), '{"version": "1.0.0-beta"}')

    def test_bump_all_blocks_on_missing_marker_without_partial_write(self):
        (self.repo / "a.json").write_text('{"version": "9.9.9-beta"}', encoding="utf-8")
        (self.repo / "c.md").write_text("no version marker here\n", encoding="utf-8")
        params = {"segment": "patch",
                  "versionFiles": [
                      {"file": "a.json", "pattern": '"version": "<VER>"'},
                      {"file": "c.md", "pattern": "> Version: `<VER>`"}]}
        res = self._run_bump_all({"repoRoot": str(self.repo),
                                  "rule": {"params": params}})
        self.assertEqual(res["status"], "block")
        # transactional: the first file must NOT be bumped when a later one blocks
        self.assertEqual((self.repo / "a.json").read_text(), '{"version": "9.9.9-beta"}')

    def test_bump_all_blocks_on_out_of_sync_versions(self):
        (self.repo / "a.json").write_text('{"version": "1.0.0-beta"}', encoding="utf-8")
        (self.repo / "b.json").write_text('{"version": "2.5.0-beta"}', encoding="utf-8")
        params = {"segment": "patch",
                  "versionFiles": [
                      {"file": "a.json", "pattern": '"version": "<VER>"'},
                      {"file": "b.json", "pattern": '"version": "<VER>"'}]}
        res = self._run_bump_all({"repoRoot": str(self.repo),
                                  "rule": {"params": params}})
        self.assertEqual(res["status"], "block")
        self.assertEqual((self.repo / "a.json").read_text(), '{"version": "1.0.0-beta"}')

    def test_bump_all_does_not_inject_suffix_into_stable_version(self):
        (self.repo / "a.json").write_text('{"version": "1.0.0"}', encoding="utf-8")
        params = {"segment": "minor", "keepSuffix": "-beta",
                  "versionFiles": [{"file": "a.json", "pattern": '"version": "<VER>"'}]}
        res = self._run_bump_all({"repoRoot": str(self.repo), "rule": {"params": params}})
        self.assertEqual(res["status"], "ok")
        self.assertIn('"version": "1.1.0"', (self.repo / "a.json").read_text())
        self.assertNotIn("-beta", (self.repo / "a.json").read_text())

    def test_worst_status_across_multiple_rules(self):
        self.make_effect("w", "import json,sys; sys.stdin.read();"
                         " print(json.dumps({'status':'warn','message':'m'}))\n")
        self.make_effect("b", "import json,sys; sys.stdin.read();"
                         " print(json.dumps({'status':'block','message':'m'}))\n")
        self.write_rules([
            {"id": "r1", "when": "ship", "effect": "w", "reason": "x"},
            {"id": "r2", "when": "ship", "effect": "b", "reason": "x"},
        ])
        self.assertEqual(self.check("ship")["status"], "block")  # block beats warn

    def test_worst_status_two_warns_stays_warn(self):
        self.make_effect("w", "import json,sys; sys.stdin.read();"
                         " print(json.dumps({'status':'warn','message':'m'}))\n")
        self.write_rules([
            {"id": "r1", "when": "ship", "effect": "w", "reason": "x"},
            {"id": "r2", "when": "ship", "effect": "w", "reason": "x"},
        ])
        self.assertEqual(self.check("ship")["status"], "warn")

    def test_add_generic_rule_round_trips(self):
        self.make_effect("bump-version", "print('{}')\n")
        proposed = {
            "id": "bump", "when": "ship.l3", "effect": "bump-version",
            "params": {"versionFile": "v"},
            "match": {"mergedToDefault": True},
            "reason": "bump on L3", "createdBy": "user", "mode": "ask",
        }
        task_state.cmd_policy_rule_add(task_state.argparse.Namespace(
            repo=str(self.repo), id="bump", scope=None, op=None, value=None,
            effect="bump-version", when="ship.l3",
            params='{"versionFile": "v"}', match='{"mergedToDefault": true}',
            reason="bump on L3", by=None,
            effect_authorization=task_state.project_effect_authorization_token(
                self.repo, proposed)))
        rules = task_state.current_rules(self.repo)
        rule = next(r for r in rules if r["id"] == "bump")
        self.assertEqual(rule["effect"], "bump-version")
        self.assertEqual(rule["when"], "ship.l3")
        self.assertEqual(rule["params"]["versionFile"], "v")
        self.assertTrue(rule["match"]["mergedToDefault"])


class CrossRepoLinkEffectTest(unittest.TestCase):
    """TASK-102 Task 4: builtin `cross-repo-link` advisory effect fired at task.new."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def ctx(self, **extra):
        base = {"repoRoot": str(self.repo), "event": "task.new"}
        base.update(extra)
        return base

    def test_ok_without_manifest(self):
        res = task_state.effect_cross_repo_link(self.ctx())
        self.assertEqual(res["status"], "ok")
        self.assertIn("no linked repos", res["message"])

    def test_ok_with_empty_peers_list(self):
        control = task_state.control_root(self.repo)
        task_state.links.save_links(control, {"version": 1, "peers": []})
        res = task_state.effect_cross_repo_link(self.ctx())
        self.assertEqual(res["status"], "ok")

    def test_warn_lists_peers_in_manifest_order(self):
        control = task_state.control_root(self.repo)
        task_state.links.add_peer(control, role="backend", path="/be",
                                  name="backend-repo", order=1)
        task_state.links.add_peer(control, role="frontend", path="/fe",
                                  name="frontend-repo", order=2)
        res = task_state.effect_cross_repo_link(self.ctx())
        self.assertEqual(res["status"], "warn")
        self.assertIn("backend:/be", res["message"])
        self.assertIn("frontend:/fe", res["message"])
        # order preserved: backend (order=1) must be listed before frontend (order=2)
        self.assertLess(res["message"].index("backend:/be"),
                        res["message"].index("frontend:/fe"))

    def test_warn_respects_explicit_order_over_declaration_order(self):
        control = task_state.control_root(self.repo)
        # declare frontend first but give it a higher order number, so sorted order
        # should still put backend (lower order) ahead of it.
        task_state.links.add_peer(control, role="frontend", path="/fe",
                                  name="frontend-repo", order=5)
        task_state.links.add_peer(control, role="backend", path="/be",
                                  name="backend-repo", order=1)
        res = task_state.effect_cross_repo_link(self.ctx())
        self.assertEqual(res["status"], "warn")
        self.assertLess(res["message"].index("backend:/be"),
                        res["message"].index("frontend:/fe"))

    def test_ok_when_manifest_is_corrupt_json(self):
        path = task_state.links.links_path(task_state.control_root(self.repo))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not valid json!!", encoding="utf-8")
        res = task_state.effect_cross_repo_link(self.ctx())
        self.assertEqual(res["status"], "ok")
        self.assertIn("no linked repos", res["message"])

    def test_ok_when_manifest_is_not_a_json_object(self):
        path = task_state.links.links_path(task_state.control_root(self.repo))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[1, 2, 3]", encoding="utf-8")
        res = task_state.effect_cross_repo_link(self.ctx())
        self.assertEqual(res["status"], "ok")

    def test_registered_under_cross_repo_link_name(self):
        self.assertIs(task_state.BUILTIN_EFFECTS["cross-repo-link"],
                     task_state.effect_cross_repo_link)

    def test_fires_via_task_new_gate_without_blocking_creation(self):
        control = task_state.control_root(self.repo)
        task_state.links.add_peer(control, role="backend", path="/be",
                                  name="backend-repo", order=1)
        task_state.save_policy_rules(self.repo, [
            {"id": "xrepo", "when": "task.new", "effect": "cross-repo-link",
             "reason": "advise linked peers"}])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.cmd_create(task_state.argparse.Namespace(
                repo=str(self.repo), title="some change", type="feature",
                preset="full", priority="normal", depends_on=None, file_scope=None,
                owner=None, assignee=None, labels=None, external_ref=None,
                severity=None, due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))
        state = json.loads((self.repo / ".planning/state.json").read_text())
        self.assertEqual(len(state["tasks"]), 1)
        self.assertIn("linked repos available", err.getvalue())
        self.assertIn("backend:/be", err.getvalue())


class SemverSegmentFollowsTaskTypeTest(unittest.TestCase):
    """TASK-153: the proposer guessed the segment by counting changed files
    (`minor if len(changedFiles) > 10 else patch`), which is wrong twice over.

    It contradicts the contract `finishing-a-development-branch` publishes
    (bugfix → patch, feature → minor), and — the failure that actually stopped a
    ship — it measures a quantity the ship itself changes. The bump commit touches
    16 files, so `changedFiles` went 3 → 18 between `policy propose` and the
    re-propose inside `evidence ship-commit`, the recommendation flipped from patch
    to minor, the snapshot no longer matched the marker, and TASK-151 died on
    `policy/effect scope drifted after mutation`. Task type does not move during a
    ship, which is why the fix is a different quantity rather than a wider
    threshold.
    """

    def rule(self, segment="auto"):
        return {"id": "bump", "effect": "bump-all", "params": {"segment": segment}}

    def ctx(self, task_type, file_count):
        return {
            "changedFiles": [f"f{i}.md" for i in range(file_count)],
            "taskType": task_type,
        }

    def segment_for(self, task_type, file_count, configured="auto"):
        proposal = task_state.propose_semver_segment(
            self.rule(configured), self.ctx(task_type, file_count))
        self.assertEqual(proposal["status"], "ok", proposal)
        return proposal["decision"]["segment"]

    def test_only_feature_is_a_minor_bump(self):
        """Every case runs with more than 10 changed files, so the old file-count
        heuristic would answer `minor` for all of them."""
        self.assertEqual(self.segment_for("feature", 18), "minor")
        for task_type in ("bugfix", "refactor", "maintenance", "research", "work"):
            self.assertEqual(
                self.segment_for(task_type, 18), "patch", task_type)

    def test_a_small_feature_is_still_minor(self):
        """The mirror case: the old heuristic answered `patch` for a 3-file
        feature."""
        self.assertEqual(self.segment_for("feature", 3), "minor")

    def test_segment_is_stable_across_the_bump_commit(self):
        """The test that guards the ship, not the mapping table: propose before the
        bump (3 files) and after it (18 files) and require the same answer. On the
        buggy revision a bugfix flips patch → minor here and the ship jams."""
        for task_type in ("bugfix", "feature", "work"):
            before = self.segment_for(task_type, 3)
            after = self.segment_for(task_type, 18)
            self.assertEqual(before, after, task_type)

    def test_engine_never_proposes_major(self):
        for task_type in ("feature", "bugfix", "refactor", "maintenance", "research"):
            self.assertNotEqual(self.segment_for(task_type, 18), "major", task_type)

    def test_missing_task_type_keeps_the_old_behaviour(self):
        """Callers with no task in hand must be unaffected."""
        self.assertEqual(self.segment_for(None, 18), "minor")
        self.assertEqual(self.segment_for(None, 3), "patch")

    def test_a_configured_segment_still_wins_over_the_task_type(self):
        """`params.segment` pinned to a literal is an explicit project decision and
        outranks the derived recommendation."""
        self.assertEqual(self.segment_for("feature", 3, configured="patch"), "patch")

    def test_context_carries_the_task_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp)
            with_type = task_state.canonical_effect_context(
                repo, "ship.step.before:create-mr", task_type="bugfix")
            self.assertEqual(with_type.get("taskType"), "bugfix")
            without = task_state.canonical_effect_context(
                repo, "ship.step.before:create-mr")
            self.assertIsNone(without.get("taskType"))


class DeclaredPolicyEventsTest(unittest.TestCase):
    """policyEvents cho preflight bo qua diem ban `after:` khong ai dang ky.

    Chi ap dung cho after:, khong bao gio cho before: — xem docstring cua
    declared_policy_events. La TOI UU, KHONG PHAI CONG."""

    setUp = FiringPointGateTest.setUp
    tearDown = FiringPointGateTest.tearDown
    make_effect = FiringPointGateTest.make_effect
    ns = FiringPointGateTest.ns
    create = FiringPointGateTest.create

    def test_lists_only_events_a_rule_actually_fires_on(self):
        self.make_effect("blocker", BLOCK_EFFECT)
        task_state.save_policy_rules(self.repo, [
            authorized_project_rule(self.repo, {
                "id": "b", "when": "ship.step.before:create-mr",
                "effect": "blocker", "reason": "fixture"}),
        ])
        events = task_state.declared_policy_events(self.repo)
        self.assertEqual(events, ["ship.step.before:create-mr"])
        self.assertNotIn("verify.after:evidence", events)

    def test_decision_rules_surface_as_command_menu(self):
        """Rule khong co `effect` anh xa ve command:menu qua rule_when.
        Doc tho khoa `when` se bo sot chung."""
        task_state.save_policy_rules(self.repo, [
            {"id": "lock1", "scope": "ship.level", "op": "lock",
             "value": "L3", "reason": "fixture"},
        ])
        self.assertEqual(task_state.declared_policy_events(self.repo),
                         ["command:menu"])

    def test_wildcard_rule_is_flagged_separately(self):
        """`when: "*"` khop moi event. Phai bao rieng qua
        policy_events_cover_everything, khong duoc lan vao danh sach chinh
        de caller so bang `in` roi hieu nham la an toan."""
        self.make_effect("blocker", BLOCK_EFFECT)
        task_state.save_policy_rules(self.repo, [
            authorized_project_rule(self.repo, {
                "id": "w", "when": "*", "effect": "blocker",
                "reason": "fixture"}),
        ])
        self.assertTrue(task_state.policy_events_cover_everything(self.repo))

    def test_preflight_carries_policy_events(self):
        payload = json.loads(run_cli(self.repo, "preflight"))
        self.assertIn("policyEvents", payload)
        self.assertIsInstance(payload["policyEvents"], list)

    def test_session_brief_stays_empty_with_no_task(self):
        """Khong duoc dung vao session-brief: hop dong 'chua co task thi tra
        rong' (test_session_brief.py:177) khong duoc pha vi mot field toi uu."""
        self.assertEqual(
            json.loads(run_cli(self.repo, "session-brief", "--json")), {})


if __name__ == "__main__":
    unittest.main()
