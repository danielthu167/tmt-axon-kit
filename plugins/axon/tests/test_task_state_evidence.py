import contextlib
import copy
import datetime as dt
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
    make_shippable,
    task_state,
)


class EvidenceTest(unittest.TestCase):
    """Default-branch resolution + commit-SHA-based evidence freshness, exercised
    against a real git history with a dedicated task branch."""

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
        self.commit("seed.txt", "seed")
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        task_state.persist_default_branch(self.repo, "main")

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args],
                              text=True, capture_output=True, check=True)

    def commit(self, path, content):
        (self.repo / path).write_text(content, encoding="utf-8")
        self.git("add", path)
        self.git("commit", "-q", "-m", f"add {path}")
        return self.git("rev-parse", "HEAD").stdout.strip()

    def commit_in(self, root, path, content):
        (root / path).write_text(content, encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", path], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", f"add {path}"],
                       check=True)
        return subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()

    def make_task_on_branch(self):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_create(task_state.argparse.Namespace(
                repo=str(self.repo), title="Feature", type="feature", preset="full",
                priority="normal", depends_on=None, file_scope=None, owner=None,
                assignee=None, labels=None, external_ref=None, severity=None,
                due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))
        state = json.loads((self.repo / ".planning/state.json").read_text())
        branch = state["tasks"][0]["workspace"]["branch"]
        self.git("checkout", "-q", "-b", branch)
        return "TASK-1", branch

    def make_task_worktree(self):
        task_id, branch = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        wt = self.repo / ".worktrees" / task_id
        self.git("worktree", "add", "-q", str(wt), branch)
        with task_state.planning_mutation(self.repo, "worktree scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task.setdefault("workspace", {})["executionScope"] = "worktree"
            task["workspace"]["worktree"] = f".worktrees/{task_id}"
            task_state.save_state(self.repo, state, state["revision"])
        return task_id, branch, wt

    def record(self, task_id, *kinds):
        for kind in kinds or ("review", "verify"):
            with contextlib.redirect_stdout(io.StringIO()):
                task_state.cmd_evidence(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id=task_id, action="record",
                    kind=kind, status="PASS", checks="test,lint", pre=None,
                    generated=None, json=False))

    def freshness(self, task_id):
        state = json.loads((self.repo / ".planning/state.json").read_text())
        task = next(t for t in state["tasks"] if t["id"] == task_id)
        return task_state.evidence_freshness(self.repo, task)

    def test_summary_evidence_refreshes_and_does_not_complete_stale_proof(self):
        task_id, _, wt = self.make_task_worktree()
        path = task_state.task_dir(self.repo, task_id) / "summary.md"
        self.record(task_id)
        completed = task_state._history_summary(path)["completed"]
        self.assertIn("Review evidence: PASS (fresh)", completed)
        self.assertIn("Verify evidence: PASS (fresh)", completed)
        self.commit_in(wt, "changed.txt", "changed")
        task_state.cmd_note(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, by="tester", message="Head advanced"))
        fields = task_state._history_summary(path)
        self.assertNotIn("PASS (fresh)", fields["completed"])
        self.assertIn("Review evidence: stale", fields["risks"])
        self.assertIn("Verify evidence: stale", fields["risks"])
        self.record(task_id)
        self.assertIn("Verify evidence: PASS (fresh)", task_state._history_summary(path)["completed"])
        self.assertNotIn(str(wt), path.read_text(encoding="utf-8"))

    def test_pass_with_warnings_review_counts_as_pass(self):
        task_id, _, _ = self.make_task_worktree()
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="record", kind="review",
                status="PASS_WITH_WARNINGS", checks="review", pre=None, generated=None,
                json=False))
        self.record(task_id, "verify")
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        review = task["evidence"]["review"]
        self.assertEqual(review["status"], "PASS")
        self.assertEqual(review["verdict"], "PASS_WITH_WARNINGS")
        self.assertTrue(self.freshness(task_id)["fresh"])

    def test_summary_failed_evidence_is_a_risk_and_remaining_work(self):
        task_id, _, _ = self.make_task_worktree()
        task_state.cmd_evidence(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, action="record", kind="verify",
            status="FAIL", checks="test", pre=None, generated=None, json=False))
        fields = task_state._history_summary(task_state.task_dir(self.repo, task_id) / "summary.md")
        self.assertIn("Verify evidence: FAIL", fields["risks"])
        self.assertIn("Refresh verify evidence", fields["remaining"])
        self.assertNotIn("Verify evidence: PASS", fields["completed"])

    def test_summary_default_branch_and_worktree_render_same_canonical_inputs(self):
        task_id, _, _ = self.make_task_worktree()
        path = task_state.task_dir(self.repo, task_id) / "summary.md"
        task_state.cmd_note(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, by="tester", message="Placement independent"))
        worktree_summary = path.read_text(encoding="utf-8")
        self.assertIn("<!-- axon:summary:start -->", worktree_summary)
        with task_state.planning_mutation(self.repo, "default placement", task_id=task_id):
            state = task_state.load_state(self.repo)
            task = task_state.get_task(state, task_id)
            task["workspace"] = {"executionScope": "default-branch"}
            task_state.save_state(self.repo, state, state["revision"])
        self.assertEqual(path.read_text(encoding="utf-8"), worktree_summary)

    def test_default_branch_scope_resolves_main_head(self):
        task_id, branch = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        with task_state.planning_mutation(self.repo, "scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task.setdefault("workspace", {})["executionScope"] = "default-branch"
            task["workspace"]["branch"] = branch
            task_state.save_state(self.repo, state, state["revision"])
        state = task_state.load_state(self.repo)
        task = task_state.get_task(state, task_id)
        resolved = task_state.resolve_execution_workspace(self.repo, task)
        self.assertEqual(resolved["executionScope"], "default-branch")
        self.assertEqual(resolved["headSha"], self.git("rev-parse", "main").stdout.strip())

    def test_inline_default_branch_workspace_is_valid_on_main_checkout(self):
        task_id, _ = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        with task_state.planning_mutation(self.repo, "inline scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["workspace"] = {"executionScope": "default-branch",
                                 "preExecuteHeadSha": self.git("rev-parse", "main").stdout.strip()}
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.inspect_task_workspace(self.repo, task)
        self.assertTrue(result["valid"], result)
        self.assertEqual(result["executionScope"], "default-branch")
        self.assertEqual(result["headSha"], self.git("rev-parse", "main").stdout.strip())
        self.assertIsNone(result["worktree"])

    def test_inline_default_branch_workspace_rejects_wrong_checkout(self):
        task_id, branch = self.make_task_on_branch()
        # main checkout is still on the task branch, not main
        with task_state.planning_mutation(self.repo, "inline scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["workspace"] = {"executionScope": "default-branch"}
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.inspect_task_workspace(self.repo, task)
        self.assertFalse(result["valid"])
        self.assertIn("main_workspace_wrong_branch",
                      [issue["code"] for issue in result["issues"]])

    def test_inline_evidence_recordable_without_worktree(self):
        task_id, _ = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        with task_state.planning_mutation(self.repo, "inline scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["workspace"] = {"executionScope": "default-branch",
                                 "preExecuteHeadSha": self.git("rev-parse", "main").stdout.strip()}
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id, "verify")
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["evidence"]["verify"]["status"], "PASS")
        self.assertIsNotNone(task["evidence"]["verify"]["headSha"])

    def test_worktree_scope_rejects_missing_worktree(self):
        task_id, _ = self.make_task_on_branch()
        # No dedicated worktree exists and the task branch is not checked out
        # anywhere, so the worktree scope cannot resolve to a registered tree.
        self.git("checkout", "-q", "main")
        with task_state.planning_mutation(self.repo, "scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task.setdefault("workspace", {})["executionScope"] = "worktree"
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        with self.assertRaises(SystemExit) as cm:
            task_state.resolve_execution_workspace(self.repo, task)
        self.assertEqual(cm.exception.code, 3)

    def test_task_workspace_inspection_rejects_missing_worktree(self):
        task_id, _ = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        with task_state.planning_mutation(self.repo, "worktree scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task.setdefault("workspace", {})["executionScope"] = "worktree"
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.inspect_task_workspace(self.repo, task)
        self.assertFalse(result["valid"])
        self.assertIn("task_worktree_missing",
                      [issue["code"] for issue in result["issues"]])

    def test_task_workspace_inspection_rejects_unresolvable_branch(self):
        task_id, _, _ = self.make_task_worktree()
        with task_state.planning_mutation(self.repo, "missing branch") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["workspace"]["branch"] = "task/missing"
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.inspect_task_workspace(self.repo, task)
        self.assertIn("task_branch_unresolvable",
                      [issue["code"] for issue in result["issues"]])

    def test_task_workspace_inspection_rejects_unregistered_worktree(self):
        task_id, _, wt = self.make_task_worktree()
        self.git("worktree", "remove", "--force", str(wt))
        wt.mkdir(parents=True)
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.inspect_task_workspace(self.repo, task)
        self.assertIn("task_worktree_unregistered",
                      [issue["code"] for issue in result["issues"]])

    def test_task_workspace_inspection_rejects_detached_worktree(self):
        task_id, _, wt = self.make_task_worktree()
        subprocess.run(["git", "-C", str(wt), "checkout", "-q", "--detach"], check=True)
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.inspect_task_workspace(self.repo, task)
        self.assertIn("task_worktree_detached",
                      [issue["code"] for issue in result["issues"]])

    def test_task_workspace_inspection_rejects_wrong_branch(self):
        task_id, _, wt = self.make_task_worktree()
        subprocess.run(["git", "-C", str(wt), "checkout", "-q", "-b", "other"], check=True)
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.inspect_task_workspace(self.repo, task)
        self.assertIn("task_worktree_wrong_branch",
                      [issue["code"] for issue in result["issues"]])

    def test_task_workspace_inspection_rejects_registered_head_mismatch(self):
        task_id, _, _ = self.make_task_worktree()
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        original = task_state.git_worktree_entries

        def mismatched_entries(repo):
            entries = original(repo)
            for entry in entries:
                if entry.get("path", "").endswith(f".worktrees/{task_id}"):
                    entry["head"] = "0" * 40
            return entries

        task_state.git_worktree_entries = mismatched_entries
        try:
            result = task_state.inspect_task_workspace(self.repo, task)
        finally:
            task_state.git_worktree_entries = original
        self.assertIn("task_worktree_head_mismatch",
                      [issue["code"] for issue in result["issues"]])

    def test_task_workspace_inspection_rejects_default_branch_ref_spelling(self):
        task_id, _, _ = self.make_task_worktree()
        with task_state.planning_mutation(self.repo, "default ref spelling") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["workspace"]["branch"] = "refs/heads/main"
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.inspect_task_workspace(self.repo, task)
        self.assertIn("task_branch_is_default",
                      [issue["code"] for issue in result["issues"]])

    def test_valid_task_workspace_records_exact_non_null_head(self):
        task_id, branch, _ = self.make_task_worktree()
        expected = self.git("rev-parse", branch).stdout.strip()
        self.record(task_id, "review")
        actual = task_state.get_task(
            task_state.load_state(self.repo), task_id)["evidence"]["review"]["headSha"]
        self.assertEqual(actual, expected)
        self.assertIsNotNone(actual)

    def test_review_evidence_rejects_missing_task_workspace_without_mutation(self):
        task_id, _ = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        before = task_state.load_state(self.repo)["revision"]
        with self.assertRaises(SystemExit) as cm:
            self.record(task_id, "review")
        self.assertEqual(cm.exception.code, 3)
        state = task_state.load_state(self.repo)
        self.assertEqual(state["revision"], before)
        self.assertNotIn("evidence", task_state.get_task(state, task_id))

    def test_default_branch_scope_records_evidence_from_main_checkout(self):
        # Inline (default-branch scope) tasks run directly in the main checkout
        # with no dedicated task branch/worktree — evidence validates against the
        # default branch HEAD, not a task-specific ref.
        task_id, branch = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        with task_state.planning_mutation(self.repo, "scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["workspace"] = {"executionScope": "default-branch",
                                 "preExecuteHeadSha": self.git("rev-parse", "main").stdout.strip()}
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id, "review")
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["evidence"]["review"]["status"], "PASS")
        self.assertEqual(task["evidence"]["review"]["headSha"],
                         self.git("rev-parse", "main").stdout.strip())

    def test_default_branch_scope_rejects_evidence_off_default_checkout(self):
        # Still on the task branch (not main) — inline evidence must reject this.
        task_id, _ = self.make_task_on_branch()
        with task_state.planning_mutation(self.repo, "scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["workspace"] = {"executionScope": "default-branch"}
            task_state.save_state(self.repo, state, state["revision"])
        with self.assertRaises(SystemExit) as cm:
            self.record(task_id, "review")
        self.assertEqual(cm.exception.code, 3)
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertNotIn("evidence", task)

    def test_missing_scope_does_not_treat_null_heads_as_fresh(self):
        task_id, _ = self.make_task_on_branch()
        with task_state.planning_mutation(self.repo, "remove branch") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["workspace"].pop("branch", None)
            task["evidence"] = {
                "review": {"status": "PASS", "headSha": None, "baseSha": None},
                "verify": {"status": "PASS", "headSha": None, "baseSha": None},
            }
            task_state.save_state(self.repo, state, state["revision"])
        result = self.freshness(task_id)
        self.assertFalse(result["fresh"])
        self.assertIn("workspace", result["stale"])

    def test_legacy_default_branch_scope_is_inferred_and_persisted(self):
        task_id, branch = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        with task_state.planning_mutation(self.repo, "legacy") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task.setdefault("workspace", {}).pop("executionScope", None)
            task["workspace"]["branch"] = branch
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        resolved = task_state.resolve_execution_workspace(self.repo, task, persist_legacy=True)
        self.assertEqual(resolved["executionScope"], "default-branch")
        persisted = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(persisted["workspace"]["executionScope"], "default-branch")

    def test_legacy_worktree_scope_wins_over_main_checkout(self):
        task_id, branch = self.make_task_on_branch()
        wt = self.repo / ".worktrees" / "TASK-1"
        self.git("checkout", "-q", "main")
        self.git("worktree", "add", "-q", str(wt), branch)
        with task_state.planning_mutation(self.repo, "legacy") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task.setdefault("workspace", {}).pop("executionScope", None)
            task["workspace"]["branch"] = branch
            task["workspace"]["worktree"] = ".worktrees/TASK-1"
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        resolved = task_state.resolve_execution_workspace(self.repo, task, persist_legacy=True)
        self.assertEqual(resolved["executionScope"], "worktree")
        self.assertEqual(pathlib.Path(resolved["repo"]).resolve(), wt.resolve())
        persisted = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(persisted["workspace"]["executionScope"], "worktree")

    def test_ambiguous_legacy_scope_fails_without_mutation(self):
        task_id, _ = self.make_task_on_branch()
        with task_state.planning_mutation(self.repo, "legacy") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task.setdefault("workspace", {}).pop("executionScope", None)
            task["workspace"].pop("branch", None)
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        with self.assertRaises(SystemExit):
            task_state.resolve_execution_workspace(self.repo, task, persist_legacy=True)
        unchanged = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertNotIn("executionScope", unchanged["workspace"])

    def test_default_branch_canonical_resolution(self):
        self.assertEqual(task_state.resolve_default_branch(self.repo), "main")

    def test_default_branch_missing_then_candidate(self):
        task_state.atomic_json(task_state.config_path(self.repo), {})
        self.assertIsNone(task_state.resolve_default_branch(self.repo))
        # candidate falls back to legacy ship.defaultBranch when present
        task_state.atomic_json(task_state.config_path(self.repo),
                               {"ship": {"defaultBranch": "develop"}})
        self.assertEqual(task_state.candidate_default_branch(self.repo), "develop")

    def test_evidence_fresh_when_no_new_code(self):
        task_id, _, wt = self.make_task_worktree()
        self.commit_in(wt, "a.txt", "a")  # task branch advances before evidence
        self.record(task_id)
        self.assertTrue(self.freshness(task_id)["fresh"])

    def test_new_code_commit_makes_evidence_stale(self):
        task_id, _, wt = self.make_task_worktree()
        self.record(task_id)
        self.commit_in(wt, "b.txt", "b")  # user code after evidence
        result = self.freshness(task_id)
        self.assertFalse(result["fresh"])
        self.assertIn("review", result["stale"])
        self.assertIn("verify", result["stale"])

    def test_planning_only_commit_is_not_code(self):
        # A commit touching only .planning/ must not count as a code change, so it
        # never invalidates evidence. Exercised in a clean scratch repo (the real
        # repo's .planning is a nested git repo and can't be embedded).
        with tempfile.TemporaryDirectory() as scratch:
            sp = pathlib.Path(scratch)
            run = lambda *a: subprocess.run(["git", "-C", str(sp), *a], check=True,
                                            capture_output=True, text=True)
            run("init", "-q")
            run("config", "user.email", "t@t.co")
            run("config", "user.name", "t")
            (sp / "code.py").write_text("x")
            run("add", "code.py"); run("commit", "-q", "-m", "code")
            (sp / ".planning").mkdir()
            (sp / ".planning/notes.md").write_text("note")
            run("add", "-f", ".planning/notes.md"); run("commit", "-q", "-m", "plan")
            head = run("rev-parse", "HEAD").stdout.strip()
            self.assertFalse(task_state.commit_touches_code(sp, head))

    def test_ship_generated_commit_keeps_fresh(self):
        task_id, _, wt = self.make_task_worktree()
        self.record(task_id)
        pre = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated = self.commit_in(wt, "version.txt", "2.0.0")  # AXON bump
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre,
                generated=generated, json=False))
        self.assertTrue(self.freshness(task_id)["fresh"])

    def test_ship_commit_accepts_abbreviated_shas(self):
        # TASK-262: agents paste short SHAs; the record must still hold full ones.
        task_id, _, wt = self.make_task_worktree()
        self.record(task_id)
        pre = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated = self.commit_in(wt, "version.txt", "2.0.1")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre[:7],
                generated=generated[:7], json=False))
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["shipGeneratedCommits"][-1]["generatedHeadSha"], generated)

    def set_task_field(self, task_id, key, value):
        with task_state.planning_mutation(self.repo, "binding probe") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)[key] = value
            task_state.save_state(self.repo, state, state["revision"])

    def test_file_scope_change_makes_evidence_binding_stale(self):
        """TASK-194 Step 5 (R8/R10): fileScope đổi sau evidence -> binding stale."""
        task_id, _, _ = self.make_task_worktree()
        self.record(task_id)
        self.set_task_field(task_id, "fileScope", ["plugins/other/**"])
        result = self.freshness(task_id)
        self.assertIn("verify", result["stale"])
        self.assertEqual(result["reasons"]["verify"], "binding stale")
        self.assertEqual(result["reasons"]["review"], "binding stale")

    def test_link_change_makes_evidence_binding_stale(self):
        """TASK-194 Step 5: links đổi (như `update --link-to`) -> binding stale."""
        task_id, _, _ = self.make_task_worktree()
        self.record(task_id)
        self.set_task_field(task_id, "links", [
            {"repo": "/tmp/peer", "task": "TASK-9", "direction": "downstream"}])
        result = self.freshness(task_id)
        self.assertEqual(result["reasons"].get("verify"), "binding stale")

    def test_legacy_record_without_binding_hash_is_not_binding_stale(self):
        """TASK-194 Step 5 *[guard]*: record legacy không có bindingHash không bị
        kiểm hash (xanh ngay trên revision gốc)."""
        task_id, _, _ = self.make_task_worktree()
        self.record(task_id)
        with task_state.planning_mutation(self.repo, "legacy") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            for kind in ("review", "verify"):
                task["evidence"][kind].pop("bindingHash", None)
            task["fileScope"] = ["plugins/other/**"]
            task_state.save_state(self.repo, state, state["revision"])
        result = self.freshness(task_id)
        self.assertTrue(result["fresh"], result)

    def test_non_empty_checks_stays_fresh(self):
        """TASK-194 Step 5 *[guard]*: evidence ghi với --checks khác rỗng, không
        đổi gì -> vẫn fresh (hash tính lại dùng checks của record)."""
        task_id, _, _ = self.make_task_worktree()
        self.record(task_id)  # checks="test,lint"
        state = task_state.load_state(self.repo)
        rec = task_state.get_task(state, task_id)["evidence"]["verify"]
        self.assertEqual(rec["checks"], ["test", "lint"])
        self.assertTrue(rec.get("bindingHash"))
        self.assertTrue(self.freshness(task_id)["fresh"])

    def test_ship_chain_commit_after_evidence_is_not_binding_stale(self):
        """TASK-194 Step 5 *[guard]*: commit bump nằm trong ship chain sau evidence
        -> vẫn fresh, không có `binding stale` (head lấy từ record)."""
        task_id, _, wt = self.make_task_worktree()
        self.record(task_id)
        pre = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated = self.commit_in(wt, "version.txt", "2.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre,
                generated=generated, json=False))
        result = self.freshness(task_id)
        self.assertTrue(result["fresh"], result)
        self.assertNotIn("binding stale", result["reasons"].values())

    def test_default_branch_advance_makes_base_stale(self):
        task_id, _, _ = self.make_task_worktree()
        self.record(task_id)
        self.commit("main2.txt", "m2")  # default branch moves on
        result = self.freshness(task_id)
        self.assertFalse(result["fresh"])
        self.assertIn("base", result["stale"])

    def _set_file_scope(self, task_id, patterns, depends_on=None):
        with task_state.planning_mutation(self.repo, "fileScope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["fileScope"] = list(patterns)
            if depends_on is not None:
                task["dependsOn"] = list(depends_on)
            task_state.save_state(self.repo, state, state["revision"])

    def test_unrelated_default_advance_soft_restamps_base(self):
        task_id, _, _ = self.make_task_worktree()
        self._set_file_scope(task_id, ["feature/**"])
        self.record(task_id)
        before = task_state.get_task(task_state.load_state(self.repo), task_id)
        old_base = before["evidence"]["review"]["baseSha"]
        old_head = before["evidence"]["review"]["headSha"]
        self.commit("unrelated.txt", "sibling")
        self.assertTrue(task_state.ensure_soft_restamp_base(self.repo, task_id))
        result = self.freshness(task_id)
        self.assertTrue(result["fresh"], result)
        self.assertNotIn("base", result["stale"])
        after = task_state.get_task(task_state.load_state(self.repo), task_id)
        new_main = self.git("rev-parse", "main").stdout.strip()
        self.assertEqual(after["evidence"]["review"]["baseSha"], new_main)
        self.assertEqual(after["evidence"]["verify"]["baseSha"], new_main)
        self.assertEqual(after["evidence"]["review"]["headSha"], old_head)
        self.assertNotEqual(old_base, new_main)

    def test_overlapping_default_advance_stays_base_stale(self):
        task_id, _, _ = self.make_task_worktree()
        self._set_file_scope(task_id, ["feature/**"])
        self.record(task_id)
        (self.repo / "feature").mkdir(parents=True, exist_ok=True)
        self.commit("feature/hit.txt", "overlap")
        self.assertFalse(task_state.ensure_soft_restamp_base(self.repo, task_id))
        result = self.freshness(task_id)
        self.assertFalse(result["fresh"])
        self.assertIn("base", result["stale"])
        self.assertEqual(result["reasons"].get("base"), "default branch advanced")

    def test_empty_file_scope_refuses_soft_restamp(self):
        task_id, _, _ = self.make_task_worktree()
        self._set_file_scope(task_id, [])
        self.record(task_id)
        self.commit("unrelated.txt", "sibling")
        self.assertFalse(task_state.ensure_soft_restamp_base(self.repo, task_id))
        result = self.freshness(task_id)
        self.assertFalse(result["fresh"])
        self.assertIn("base", result["stale"])

    def test_depends_on_nonempty_refuses_soft_restamp(self):
        task_id, _, _ = self.make_task_worktree()
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_create(task_state.argparse.Namespace(
                repo=str(self.repo), title="Upstream", type="feature", preset="full",
                priority="normal", depends_on=None, file_scope=None, owner=None,
                assignee=None, labels=None, external_ref=None, severity=None,
                due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))
        upstream_id = "TASK-2"
        self._set_file_scope(task_id, ["feature/**"], depends_on=[upstream_id])
        self.record(task_id)
        self.commit("unrelated.txt", "sibling")
        self.assertFalse(task_state.ensure_soft_restamp_base(self.repo, task_id))
        result = self.freshness(task_id)
        self.assertFalse(result["fresh"])
        self.assertIn("base", result["stale"])

    def test_ship_commit_second_attempt_prunes_stale_chain_after_rebase(self):
        task_id, branch, wt = self.make_task_worktree()
        self.record(task_id)  # first evidence: review+verify PASS

        # First ship-commit (first create-mr attempt), before any rebuild.
        pre1 = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated1 = self.commit_in(wt, "version.txt", "1.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre1,
                generated=generated1, json=False))

        # Simulate a base rebuild that rebases the task branch: the AXON bump
        # commit gets rewritten to a new SHA (its old SHA is no longer reachable
        # from the branch tip), exactly like a real `git rebase` would do.
        subprocess.run(
            ["git", "-C", str(wt), "commit", "--amend", "-q", "-m",
             "bump v1 (rebased)"],
            check=True)
        generated1_rebased = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertNotEqual(generated1, generated1_rebased)

        # Fresh evidence recorded against the post-rebuild branch, exactly as
        # the real workflow does before a second `ship create-mr`.
        self.record(task_id)

        # Second ship-commit (second create-mr attempt, after the rebuild).
        # Before the fix this raises SystemExit: the stale chain entry from
        # the first attempt (generated1) is no longer an ancestor of the
        # current head, but the old code still demands --pre == generated1.
        generated2 = self.commit_in(wt, "version.txt", "2.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=generated1_rebased,
                generated=generated2, json=False))

        self.assertTrue(self.freshness(task_id)["fresh"])

    def test_ship_commit_second_attempt_accepts_pre_via_merge_commit(self):
        task_id, branch, wt = self.make_task_worktree()
        self.record(task_id)  # first evidence: review+verify PASS

        # First ship-commit (first create-mr attempt), before any rebuild.
        pre1 = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated1 = self.commit_in(wt, "version.txt", "1.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre1,
                generated=generated1, json=False))

        # Simulate a base rebuild done via a real `git merge <default-branch>`
        # (not a rebase): the default branch moves on and the task branch
        # catches up by merging it in. Unlike a rebase, generated1 stays a
        # real ancestor -- what changes is that a new two-parent merge commit
        # lands directly on top of it, whose first parent is generated1 and
        # second parent is main's new tip.
        self.commit("main2.txt", "m2")  # default branch moves on
        subprocess.run(
            ["git", "-C", str(wt), "merge", "-q", "-m", "merge main", "main"],
            check=True)
        merge_sha = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertNotEqual(merge_sha, generated1)
        parents = subprocess.run(
            ["git", "-C", str(wt), "log", "-1", "--pretty=%P", merge_sha],
            text=True, capture_output=True, check=True).stdout.split()
        self.assertEqual(parents[0], generated1)

        # Fresh evidence recorded against the post-merge branch, exactly as
        # the real workflow does before a second `ship create-mr`.
        self.record(task_id)

        # Second ship-commit (second create-mr attempt, after the merge-based
        # base rebuild). --pre is the merge commit itself -- not equal to
        # generated1, but its first parent is. Before the fix this raised
        # SystemExit("--pre must continue the chain...") even though nothing
        # untrusted happened, forcing a hand-edit of state.json (TASK-119).
        generated2 = self.commit_in(wt, "version.txt", "2.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=merge_sha,
                generated=generated2, json=False))

        self.assertTrue(self.freshness(task_id)["fresh"])

    def test_ship_commit_second_attempt_plain_chain_stays_fresh(self):
        # Regression for the false-negative found alongside TASK-122/126: a
        # perfectly ordinary two-cycle chain -- no rebase, no merge, nothing
        # rewritten -- must still read as fresh. Ship #1 lands, evidence gets
        # re-recorded exactly at that generated head (the normal pre-second-
        # ship-create-mr workflow), then ship #2 lands on top. Before this fix
        # head_is_fresh's chain filter kept the already-consumed first link
        # (its generatedHeadSha == evidence_head) in the walk window, so it
        # occupied chain_index 0 and the second ship commit was compared
        # against the wrong (first) link and rejected as stale.
        task_id, branch, wt = self.make_task_worktree()
        self.record(task_id)  # first evidence: review+verify PASS

        # First ship-commit.
        pre1 = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated1 = self.commit_in(wt, "version.txt", "1.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre1,
                generated=generated1, json=False))

        # Fresh evidence re-recorded exactly at generated1 -- no rebase or
        # merge, nothing rewritten -- exactly as the real workflow does before
        # a second `ship create-mr`.
        self.record(task_id)

        # Second ship-commit continuing the plain chain.
        generated2 = self.commit_in(wt, "version.txt", "2.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=generated1,
                generated=generated2, json=False))

        self.assertTrue(self.freshness(task_id)["fresh"])

    def test_ship_commit_rejects_merge_commit_with_wrong_first_parent(self):
        task_id, branch, wt = self.make_task_worktree()
        self.record(task_id)

        pre1 = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated1 = self.commit_in(wt, "version.txt", "1.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre1,
                generated=generated1, json=False))

        # Fabricate a merge commit whose FIRST parent is NOT generated1 (the
        # expected chain head): branch a sibling off pre1 (generated1's own
        # parent, so the two branches genuinely diverge instead of one being
        # a fast-forward of the other), commit something else on that side
        # branch, then merge the *task branch* (at generated1) into the side
        # branch -- so generated1 lands as the SECOND parent instead of the
        # first.
        subprocess.run(
            ["git", "-C", str(wt), "checkout", "-q", "-b", "other", pre1], check=True)
        other_sha = self.commit_in(wt, "other.txt", "o")
        subprocess.run(
            ["git", "-C", str(wt), "merge", "-q", "-m", "merge task branch", branch],
            check=True)
        bad_merge_sha = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        parents = subprocess.run(
            ["git", "-C", str(wt), "log", "-1", "--pretty=%P", bad_merge_sha],
            text=True, capture_output=True, check=True).stdout.split()
        self.assertEqual(parents, [other_sha, generated1])

        # Move the task branch itself to point at this fabricated merge
        # commit and commit on top of it, so `generated` still resolves as
        # the current task-branch HEAD for the ship-commit call below.
        subprocess.run(
            ["git", "-C", str(wt), "checkout", "-q", "-B", branch, bad_merge_sha],
            check=True)
        generated2 = self.commit_in(wt, "version.txt", "2.0.0")

        with self.assertRaises(SystemExit):
            with contextlib.redirect_stdout(io.StringIO()):
                task_state.cmd_evidence(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id=task_id, action="ship-commit",
                    kind=None, status="PASS", checks=None, pre=bad_merge_sha,
                    generated=generated2, json=False))

    def test_ship_commit_rejects_merge_commit_with_second_parent_off_default_branch(self):
        # Closes the gap found in TASK-126's own final review: a merge commit
        # whose FIRST parent is exactly the expected chain head passed the old
        # check even when the SECOND parent had nothing to do with the real
        # default branch -- i.e. it proved "some merge landed on top of
        # expected", not "a `git merge <default-branch>` base rebuild landed
        # on top of expected". Fabricate that exact shape: merge an unrelated
        # side branch (not main) into the task branch at generated1.
        task_id, branch, wt = self.make_task_worktree()
        self.record(task_id)

        pre1 = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated1 = self.commit_in(wt, "version.txt", "1.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre1,
                generated=generated1, json=False))

        # Side branch that never touches main: forked off pre1, so it is a
        # real second parent candidate, but its tip is never merged into main
        # and so is not an ancestor of main's HEAD.
        subprocess.run(
            ["git", "-C", str(wt), "checkout", "-q", "-b", "sideline", pre1],
            check=True)
        sideline_sha = self.commit_in(wt, "sideline.txt", "s")
        subprocess.run(["git", "-C", str(wt), "checkout", "-q", branch], check=True)
        subprocess.run(
            ["git", "-C", str(wt), "merge", "-q", "-m", "merge sideline", "sideline"],
            check=True)
        bad_merge_sha = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        parents = subprocess.run(
            ["git", "-C", str(wt), "log", "-1", "--pretty=%P", bad_merge_sha],
            text=True, capture_output=True, check=True).stdout.split()
        # First parent is exactly the expected chain head (generated1) --
        # this is what the old check accepted on its own.
        self.assertEqual(parents, [generated1, sideline_sha])
        main_head = self.git("rev-parse", "main").stdout.strip()
        self.assertFalse(task_state.commit_is_ancestor(self.repo, sideline_sha, main_head))

        generated2 = self.commit_in(wt, "version.txt", "2.0.0")

        with self.assertRaises(SystemExit):
            with contextlib.redirect_stdout(io.StringIO()):
                task_state.cmd_evidence(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id=task_id, action="ship-commit",
                    kind=None, status="PASS", checks=None, pre=bad_merge_sha,
                    generated=generated2, json=False))

    def test_head_is_fresh_rejects_when_current_head_regressed_behind_evidence(self):
        evidence_head = self.commit("a.txt", "a")
        # Task branch regressed to an ancestor of the recorded evidence head
        # (e.g. a botched rebase left HEAD behind where evidence was taken).
        current_head = self.git("rev-parse", "HEAD~1").stdout.strip()
        self.assertFalse(
            task_state.head_is_fresh(self.repo, evidence_head, current_head, []))

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            args = task_state.parser().parse_args(["--repo", str(self.repo), *argv])
            args.func(args)
        return out.getvalue().strip()

    def test_default_branch_cli_get_set_candidate(self):
        self.assertEqual(self.cli("default-branch", "get"), "main")
        task_state.atomic_json(task_state.config_path(self.repo),
                               {"ship": {"defaultBranch": "release"}})
        self.assertEqual(self.cli("default-branch", "get"), "")
        self.assertEqual(self.cli("default-branch", "candidate"), "release")
        self.cli("default-branch", "set", "--branch", "main")
        self.assertEqual(self.cli("default-branch", "get"), "main")

    def test_worktree_status_reports_dirty_code_repo(self):
        clean = json.loads(self.cli("worktree", "status"))
        self.assertFalse(clean["dirty"])
        (self.repo / "dirty.txt").write_text("x")
        dirty = json.loads(self.cli("worktree", "status"))
        self.assertTrue(dirty["dirty"])
        self.assertIn("dirty.txt", dirty["files"])

    def test_worktree_validate_prints_task_workspace_result(self):
        task_id, branch, _ = self.make_task_worktree()
        result = json.loads(self.cli("worktree", "validate", task_id, "--json"))
        self.assertTrue(result["valid"])
        self.assertEqual(result["branch"], branch)
        self.assertIsNotNone(result["headSha"])

    def test_worktree_validate_invalid_result_has_stable_error_code(self):
        task_id, _ = self.make_task_on_branch()
        self.git("checkout", "-q", "main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            args = task_state.parser().parse_args([
                "--repo", str(self.repo), "worktree", "validate", task_id, "--json"])
            with self.assertRaises(SystemExit) as cm:
                args.func(args)
        self.assertEqual(cm.exception.code, 3)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["error"], "invalid_task_workspace")
        self.assertEqual(payload["task"], task_id)

    def test_force_does_not_bypass_stale_evidence(self):
        task_id, _, wt = self.make_task_worktree()
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))
        self.commit_in(wt, "c.txt", "c")  # stale
        with self.assertRaises(SystemExit):
            task_state.cmd_transition(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, to="ship",
                status=None, result=None, force=True))

    def test_ship_blocked_without_user_readiness(self):
        task_id, _, _ = self.make_task_worktree()
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                task_state.cmd_transition(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id=task_id, to="ship",
                    status=None, result=None, force=True))
        self.assertEqual(cm.exception.code, 3)
        payload = json.loads(err.getvalue())
        self.assertIn("userReadiness", payload["stale"])

    def test_ship_stuck_readiness_recovers_via_review(self):
        task_id, _, wt = self.make_task_worktree()
        directory = task_state.task_dir(self.repo, task_id)
        (directory / "spec.md").write_text("spec", encoding="utf-8")
        (directory / "plan.md").write_text("plan", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="ship",
            status=None, result=None, force=False))

        # Branch head moves again while parked at ship: re-record fresh review/verify
        # (so only userReadiness, whose approval still points at the old head, goes
        # stale) — isolating this test from the review/verify-also-stale case covered
        # separately in test_ship_stuck_evidence_recovers_via_review.
        # Staleness is discovered the way a real ship subcommand (create-mr /
        # materialize-inline) discovers it: by calling enforce_ship_evidence while
        # already at step=ship, not by re-transitioning into ship (which is itself
        # blocked by enforce_terminal_ordering's ship-must-come-from-review rule).
        self.commit_in(wt, "late.txt", "late")
        self.record(task_id)
        err = io.StringIO()
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                task_state.enforce_ship_evidence(self.repo, task)
        self.assertEqual(cm.exception.code, 3)
        payload = json.loads(err.getvalue())
        self.assertEqual(payload["stale"], ["userReadiness"])

        # Recovery: engine must allow routing back to review to re-approve.
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="review",
            status=None, result=None, force=False))
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["step"], "review")

        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="ship",
            status=None, result=None, force=False))
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["step"], "ship")

    def test_ship_stuck_evidence_recovers_via_review(self):
        task_id, _, wt = self.make_task_worktree()
        directory = task_state.task_dir(self.repo, task_id)
        (directory / "spec.md").write_text("spec", encoding="utf-8")
        (directory / "plan.md").write_text("plan", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="ship",
            status=None, result=None, force=False))

        # New code lands on the task branch while parked at ship: review+verify (and
        # therefore userReadiness) all go stale.
        self.commit_in(wt, "more.txt", "more")
        result = self.freshness(task_id)
        self.assertFalse(result["fresh"])
        self.assertIn("review", result["stale"])
        self.assertIn("verify", result["stale"])

        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                task_state.enforce_ship_evidence(self.repo, task)

        # Recovery: back to review, re-record fresh evidence, re-approve, re-ship.
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="review",
            status=None, result=None, force=False))
        self.record(task_id)
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="ship",
            status=None, result=None, force=False))
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["step"], "ship")

    def test_force_still_cannot_bypass_stale_evidence_after_ship_review_edge(self):
        """Regression: adding ship->review must not weaken the existing --force
        guarantee that stale evidence can never be shipped."""
        task_id, _, wt = self.make_task_worktree()
        directory = task_state.task_dir(self.repo, task_id)
        (directory / "spec.md").write_text("spec", encoding="utf-8")
        (directory / "plan.md").write_text("plan", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="ship",
            status=None, result=None, force=False))
        self.commit_in(wt, "z.txt", "z")
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                task_state.enforce_ship_evidence(self.repo, task)

    def test_no_other_step_locked_gate_has_freshness_check(self):
        """Pins the Task 1 audit conclusion: userReadiness/ship is the only approval
        gate combining a `step ==` lock with a headSha-freshness recheck. If a future
        gate adds both, it must also add the matching recovery transition."""
        src = pathlib.Path(task_state.__file__).read_text(encoding="utf-8")
        step_lock_count = src.count('requires step=review')
        self.assertEqual(
            step_lock_count, 1,
            "found more than one gate requiring step=review; audit whether it also "
            "needs a recovery transition like ship -> review")

    def test_stale_evidence_payload_names_recovery_transition(self):
        task_id, _, wt = self.make_task_worktree()
        directory = task_state.task_dir(self.repo, task_id)
        (directory / "spec.md").write_text("spec", encoding="utf-8")
        (directory / "plan.md").write_text("plan", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="ship",
            status=None, result=None, force=False))
        self.commit_in(wt, "late2.txt", "late2")
        self.record(task_id)
        err = io.StringIO()
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                task_state.enforce_ship_evidence(self.repo, task)
        payload = json.loads(err.getvalue())
        self.assertEqual(payload["recovery"]["transitionTo"], "review")
        self.assertIn(task_id, payload["recovery"]["hint"])

    def test_user_readiness_approval_requires_review_step(self):
        task_id, _, _ = self.make_task_worktree()
        with task_state.planning_mutation(self.repo, "executing step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "executing"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        with self.assertRaises(SystemExit):
            task_state.cmd_approval(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, gate="userReadiness",
                decision="approved", by="test", note=None))

    def test_user_readiness_can_be_reapproved_at_ship_with_fresh_evidence(self):
        """TASK-525: evidence re-recorded at ship (e.g. after an `--attach`
        staled it) drops userReadiness; it is re-approved there, no ship ->
        review -> ship trip. Fails before TASK-525: "requires step=review"."""
        task_id, _, wt = self.make_task_worktree()
        directory = task_state.task_dir(self.repo, task_id)
        (directory / "spec.md").write_text("spec", encoding="utf-8")
        (directory / "plan.md").write_text("plan", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        approve = task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None)
        task_state.cmd_approval(approve)
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to="ship",
            status=None, result=None, force=False))
        # New code at ship: approving on stale evidence still refuses.
        self.commit_in(wt, "late3.txt", "late3")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                task_state.cmd_approval(approve)
        self.record(task_id)
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertNotIn("userReadiness", task.get("approvals", {}))
        task_state.cmd_approval(approve)
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["step"], "ship")
        self.assertEqual(task["approvals"]["userReadiness"]["decision"], "approved")
        task_state.enforce_ship_evidence(self.repo, task)

    def test_user_readiness_rejection_records_user_finding(self):
        task_id, _, _ = self.make_task_worktree()
        self.record(task_id)
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="rejected", by="test", note="change copy"))
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["userFindings"][0]["source"], "user-readiness")
        self.assertEqual(task["userFindings"][0]["text"], "change copy")

    def _approve_user_readiness_at_review(self, task_id):
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id)
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))

    def test_user_readiness_stays_fresh_across_ship_commit(self):
        """TASK-216: soft head_is_fresh keeps readiness fresh across ship bump A→B.

        ship-commit restamps readiness headSha to --generated. Pin it back to
        --pre so this assertion must go through head_is_fresh, not exact match.
        """
        task_id, _, wt = self.make_task_worktree()
        self._approve_user_readiness_at_review(task_id)
        pre = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated = self.commit_in(wt, "version.txt", "2.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre,
                generated=generated, json=False))
        with task_state.planning_mutation(self.repo, "pin readiness at pre") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            readiness = task_state.get_task(state, task_id)["approvals"]["userReadiness"]
            readiness["headSha"] = pre
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["approvals"]["userReadiness"]["headSha"], pre)
        self.assertNotEqual(pre, generated)
        result = task_state.user_readiness_freshness(self.repo, task)
        self.assertTrue(result["fresh"], result)

    def test_user_readiness_stale_on_authored_code_commit(self):
        """TASK-216: authored code commit (not in ship chain) keeps readiness stale."""
        task_id, _, wt = self.make_task_worktree()
        self._approve_user_readiness_at_review(task_id)
        saved = copy.deepcopy(task_state.get_task(
            task_state.load_state(self.repo), task_id)["approvals"]["userReadiness"])
        self.commit_in(wt, "feature.py", "print('x')")
        self.record(task_id)  # clears userReadiness; re-stamp evidence only
        with task_state.planning_mutation(self.repo, "restore readiness") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id).setdefault(
                "approvals", {})["userReadiness"] = saved
            task_state.save_state(self.repo, state, state["revision"])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        result = task_state.user_readiness_freshness(self.repo, task)
        self.assertFalse(result["fresh"])
        self.assertEqual(result["reasons"].get("userReadiness"), "headSha stale")

    def test_ship_commit_restamps_user_readiness_head(self):
        """TASK-216: ship-commit advances readiness headSha when it matched --pre."""
        task_id, _, wt = self.make_task_worktree()
        self._approve_user_readiness_at_review(task_id)
        before = task_state.get_task(
            task_state.load_state(self.repo), task_id)["approvals"]["userReadiness"]
        decision, by, at = before["decision"], before["by"], before["at"]
        pre = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertEqual(before["headSha"], pre)
        generated = self.commit_in(wt, "version.txt", "2.0.0")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre,
                generated=generated, json=False))
        after = task_state.get_task(
            task_state.load_state(self.repo), task_id)["approvals"]["userReadiness"]
        self.assertEqual(after["headSha"], generated)
        self.assertEqual(after["decision"], decision)
        self.assertEqual(after["by"], by)
        self.assertEqual(after["at"], at)

    def test_invalid_workspace_transition_preserves_structured_payload(self):
        task_id, _, _ = self.make_task_worktree()
        self.record(task_id)
        with task_state.planning_mutation(self.repo, "break workspace") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["step"] = "review"
            task["workspace"]["executionScope"] = "worktree"
            task["workspace"].pop("worktree", None)
            task_state.save_state(self.repo, state, state["revision"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                task_state.cmd_transition(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id=task_id, to="ship",
                    status=None, result=None, force=True))
        self.assertEqual(cm.exception.code, 3)
        payload = json.loads(err.getvalue())
        self.assertEqual(payload["error"], "invalid_task_workspace")
        self.assertEqual(payload["task"], task_id)
        self.assertEqual(payload["executionScope"], "worktree")
        self.assertTrue(payload["issues"])

    def test_base_stale_without_confirmed_default_branch(self):
        task_id, _, _ = self.make_task_worktree()
        self.record(task_id)
        task_state.atomic_json(task_state.config_path(self.repo), {})  # unset default
        result = self.freshness(task_id)
        self.assertFalse(result["fresh"])
        self.assertIn("base", result["stale"])

    def test_persist_default_branch_rejects_unknown_branch(self):
        with self.assertRaises(SystemExit):
            task_state.persist_default_branch(self.repo, "no-such-branch-xyz")

    def test_persist_default_branch_rejects_task_branch(self):
        with self.assertRaises(SystemExit):
            task_state.persist_default_branch(self.repo, "task/TASK-1-x")

    def test_evidence_record_requires_kind(self):
        task_id, _ = self.make_task_on_branch()
        with self.assertRaises(SystemExit):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="record", kind=None,
                status="PASS", checks=None, pre=None, generated=None))

    def test_ship_commit_rejects_bad_ancestry_or_non_head(self):
        task_id, _, wt = self.make_task_worktree()
        self.record(task_id)
        pre = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated = self.commit_in(wt, "v.txt", "v")
        # wrong --pre (not generated's parent) is rejected
        with self.assertRaises(SystemExit):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre="0" * 40, generated=generated))
        # generated not equal to current HEAD is rejected
        self.commit_in(wt, "w.txt", "w")  # advance HEAD past `generated`
        with self.assertRaises(SystemExit):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre, generated=generated))

    def test_verify_evidence_recordable_without_review_when_executing(self):
        task_id, _, _ = self.make_task_worktree()
        with task_state.planning_mutation(self.repo, "executing") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "executing"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id, "verify")
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["evidence"]["verify"]["status"], "PASS")
        self.assertNotIn("review", task["evidence"])

    def test_ship_still_blocked_without_review(self):
        task_id, _, _ = self.make_task_worktree()
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        self.record(task_id, "verify")
        with self.assertRaises(SystemExit):
            task_state.cmd_transition(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, to="ship",
                status=None, result=None, force=False))

    def test_ship_commit_legacy_inference_does_not_nested_mutate(self):
        task_id, _, wt = self.make_task_worktree()
        self.record(task_id)
        pre = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        generated = self.commit_in(wt, "version.txt", "2.0.0")
        with task_state.planning_mutation(self.repo, "legacy") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["workspace"].pop("executionScope", None)
            task_state.save_state(self.repo, state, state["revision"])
        original_mutate = task_state.mutate_task
        nested_calls = []

        def fail_nested_mutate(*args, **kwargs):
            event = args[3] if len(args) > 3 else None
            if event == "execution_scope_inferred":
                nested_calls.append(event)
                raise AssertionError("resolve_execution_workspace nested mutate_task")
            return original_mutate(*args, **kwargs)

        task_state.mutate_task = fail_nested_mutate
        try:
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="ship-commit",
                kind=None, status="PASS", checks=None, pre=pre, generated=generated))
        finally:
            task_state.mutate_task = original_mutate
        self.assertEqual(nested_calls, [])
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["workspace"]["executionScope"], "worktree")

    def test_gated_ship_binds_task_workspace_into_apply_snapshot(self):
        """The pre-lock workspace guard must feed the under-lock CAS.

        cmd_ship only records workspace/workspaceRoot/workspaceStatus into the
        apply snapshot when require_valid_task_workspace returned something, and
        require_ship_apply_snapshot only runs the workspace CAS when that binding
        exists. So dropping the guard silently disables task-workspace-changed
        and task-worktree-status-changed detection. Pin it by moving the worktree
        between capture and apply and demanding the CAS notices.
        """
        task_id, _, wt = self.make_task_worktree()
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task_state.get_task(state, task_id)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        make_shippable(self.repo, task_id)
        with task_state.planning_mutation(self.repo, "ship step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["step"] = "ship"
            task["prRef"] = "https://github.com/acme/project/pull/1"
            task["shipGate"] = {
                "firedAt": task_state.now(),
                "event": "ship.step.before:create-mr",
                "gateKind": "external-mr",
                "externalTargetValidated": True,
                "contentAuthorized": True,
                "prRef": "https://github.com/acme/project/pull/1",
                "finalTaskHeadSha": task_state.rev_parse(wt, "HEAD"),
                "verifyHeadSha": task_state.rev_parse(wt, "HEAD"),
                "bumpApplied": False,
                "segment": None,
            }
            task_state.save_state(self.repo, state, state["revision"])

        head = task_state.rev_parse(wt, "HEAD")

        def dirty_the_worktree(*args, **kwargs):
            # Runs after capture_ship_apply_snapshot, before mutate_task's apply.
            (wt / "sneaked-in.txt").write_text("moved after authorization\n")
            return {
                "providerPrRef": "https://github.com/acme/project/pull/1",
                "providerState": "MERGED",
                "mergeShaContained": True,
            }

        err = io.StringIO()
        with mock.patch.object(task_state, "require_provider_merge_proof",
                               side_effect=dirty_the_worktree), \
                mock.patch.object(task_state,
                                  "require_current_published_task_result",
                                  return_value=head):
            with contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as cm:
                    task_state.cmd_ship(task_state.argparse.Namespace(
                        repo=str(self.repo), task_id=task_id,
                        outcome="pr-merged", pr_ref=None))

        self.assertEqual(cm.exception.code, 4)
        payload = json.loads(err.getvalue())
        self.assertEqual(payload["error"], "ship_snapshot_stale")
        codes = {reason["code"] for reason in payload["reasons"]}
        self.assertIn("task-worktree-status-changed", codes)

        # The terminal state must not have been recorded.
        task = task_state.get_task(task_state.load_state(self.repo), task_id)
        self.assertEqual(task["step"], "ship")
        self.assertIsNone(task.get("result"))


class EnforceShipEvidenceCrossRepoTest(unittest.TestCase):
    """TASK-193 pha 6: `enforce_ship_evidence` phải chặn ship khi task đích có
    peer xuyên repo (`affected_repositories`) chưa đọc được, task peer biến
    mất, hoặc evidence review/verify của peer đã cũ -- và phải đi qua bình
    thường khi không có peer nào bắt buộc hoặc mọi peer đều fresh. Cô lập
    logic bằng mock thay vì dựng git fixture hai-repo đầy đủ: hàm này chỉ gọi
    `affected_repositories`/`load_state`/`task_map`/`evidence_freshness`, nên
    mock đúng bốn điểm nối là đủ pin hành vi mà không kéo theo toàn bộ máy
    freshness một-repo (đã có `EvidenceTest` phủ riêng)."""

    def setUp(self):
        self.repo = pathlib.Path("/owner")
        self.task = {"id": "TASK-1", "links": []}
        self.fresh = {"fresh": True, "stale": [], "reasons": {}}

    def enforce(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            task_state.enforce_ship_evidence(self.repo, self.task)
        return err.getvalue()

    def enforce_blocked(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                task_state.enforce_ship_evidence(self.repo, self.task)
        self.assertEqual(cm.exception.code, 3)
        return json.loads(err.getvalue())

    def test_no_cross_repo_required_defers_to_user_readiness(self):
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=self.fresh), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value={"crossRepoRequired": False,
                                                "affectedRepos": [], "unresolvable": []}):
            self.enforce()  # does not raise

    def test_unresolvable_peer_blocks_ship(self):
        affected = {"crossRepoRequired": True, "affectedRepos": [],
                   "unresolvable": [{"repoRoot": "/peer", "taskId": "TASK-2",
                                     "reasonCode": "peer-repo-missing", "required": True}]}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=self.fresh), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value=affected):
            payload = self.enforce_blocked()
        self.assertEqual(payload["stale"], ["crossRepo"])
        self.assertIn("unreadable", payload["reasons"]["crossRepo"])

    def test_missing_peer_task_blocks_ship(self):
        affected = {"crossRepoRequired": True,
                   "affectedRepos": [{"repoRoot": "/owner", "taskId": "TASK-1",
                                       "reasonCode": "owner"},
                                      {"repoRoot": "/peer", "taskId": "TASK-2",
                                       "reasonCode": "linked-contract"}],
                   "unresolvable": []}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=self.fresh), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value=affected):
            payload = self.enforce_blocked()
        self.assertEqual(payload["stale"], ["crossRepo"])
        self.assertIn("missing", payload["reasons"]["crossRepo"])

    def test_stale_peer_evidence_blocks_ship(self):
        affected = {"crossRepoRequired": True,
                   "affectedRepos": [{"repoRoot": "/owner", "taskId": "TASK-1",
                                       "reasonCode": "owner"},
                                      {"repoRoot": "/peer", "taskId": "TASK-2",
                                       "reasonCode": "linked-contract"}],
                   "unresolvable": []}
        affected["affectedRepos"][1]["_peerTask"] = {"id": "TASK-2", "status": "active"}
        stale = {"fresh": False, "stale": ["review"], "reasons": {"review": "missing or not PASS"}}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=self.fresh), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value=affected), \
                mock.patch.object(task_state, "evidence_freshness", return_value=stale):
            payload = self.enforce_blocked()
        self.assertEqual(payload["stale"], ["crossRepo"])
        self.assertIn("TASK-2", payload["reasons"]["crossRepo"])
        self.assertIn("stale", payload["reasons"]["crossRepo"])

    def test_fresh_peer_evidence_allows_ship(self):
        affected = {"crossRepoRequired": True,
                   "affectedRepos": [{"repoRoot": "/owner", "taskId": "TASK-1",
                                       "reasonCode": "owner"},
                                      {"repoRoot": "/peer", "taskId": "TASK-2",
                                       "reasonCode": "linked-contract"}],
                   "unresolvable": []}
        affected["affectedRepos"][1]["_peerTask"] = {"id": "TASK-2", "status": "active"}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=self.fresh), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value=affected), \
                mock.patch.object(task_state, "evidence_freshness", return_value=self.fresh):
            self.enforce()  # does not raise

    def test_terminal_shipped_peer_is_trusted_without_reprobing_freshness(self):
        """A completed+merged peer proved its own evidence was fresh at its own
        ship time; re-probing `evidence_freshness` against its now-terminal
        workspace would deadlock every completed contract peer (TASK-193 review
        round 1, Critical #1)."""
        affected = {"crossRepoRequired": True,
                   "affectedRepos": [{"repoRoot": "/owner", "taskId": "TASK-1",
                                       "reasonCode": "owner"},
                                      {"repoRoot": "/peer", "taskId": "TASK-2",
                                       "reasonCode": "linked-contract",
                                       "_peerTask": {"id": "TASK-2", "status": "completed",
                                                     "result": "merged"}}],
                   "unresolvable": []}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=self.fresh), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value=affected), \
                mock.patch.object(task_state, "evidence_freshness") as freshness:
            self.enforce()  # does not raise
        freshness.assert_not_called()

    def test_terminal_non_merged_peer_blocks_ship(self):
        affected = {"crossRepoRequired": True,
                   "affectedRepos": [{"repoRoot": "/owner", "taskId": "TASK-1",
                                       "reasonCode": "owner"},
                                      {"repoRoot": "/peer", "taskId": "TASK-2",
                                       "reasonCode": "linked-contract",
                                       "_peerTask": {"id": "TASK-2", "status": "cancelled",
                                                     "result": "discarded"}}],
                   "unresolvable": []}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=self.fresh), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value=affected):
            payload = self.enforce_blocked()
        self.assertEqual(payload["stale"], ["crossRepo"])
        self.assertIn("TASK-2", payload["reasons"]["crossRepo"])

    def test_soft_unresolvable_sibling_does_not_block_unrelated_contract_peer(self):
        """An unreadable non-contract link (`peer-repo-missing`, soft everywhere
        else) must not block the ship just because a SIBLING link happens to be
        an explicit contract dependency (TASK-193 review round 1, Important #8)."""
        affected = {"crossRepoRequired": True,
                   "affectedRepos": [{"repoRoot": "/owner", "taskId": "TASK-1",
                                       "reasonCode": "owner"},
                                      {"repoRoot": "/peer", "taskId": "TASK-2",
                                       "reasonCode": "linked-contract",
                                       "_peerTask": {"id": "TASK-2", "status": "active"}}],
                   "unresolvable": [{"repoRoot": "/other", "taskId": "TASK-3",
                                     "reasonCode": "peer-repo-missing", "required": False}]}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=self.fresh), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value=affected), \
                mock.patch.object(task_state, "evidence_freshness", return_value=self.fresh):
            self.enforce()  # does not raise

    def test_local_stale_workspace_payload_is_not_overwritten_by_cross_repo_check(self):
        """TASK-193 review round 2, Important #3: a local staleness verdict can
        carry `_workspacePayload` (the structured routing hint command wrappers
        rely on). The cross-repo check must never run at all -- let alone
        overwrite it -- when the local verdict is already stale, and it must not
        probe peers whose outcome cannot change anything."""
        local_stale = {"fresh": False, "stale": ["workspace"],
                       "reasons": {"workspace": "invalid",
                                   "_workspacePayload": {"error": "invalid_task_workspace"}}}
        affected = {"crossRepoRequired": True,
                   "affectedRepos": [{"repoRoot": "/owner", "taskId": "TASK-1",
                                       "reasonCode": "owner"},
                                      {"repoRoot": "/peer", "taskId": "TASK-2",
                                       "reasonCode": "linked-contract",
                                       "_peerTask": {"id": "TASK-2", "status": "active"}}],
                   "unresolvable": []}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=local_stale), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value=affected), \
                mock.patch.object(task_state, "evidence_freshness") as freshness:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as cm:
                    task_state.enforce_ship_evidence(self.repo, self.task)
        self.assertEqual(cm.exception.code, 3)
        freshness.assert_not_called()
        payload = json.loads(err.getvalue())
        self.assertEqual(payload["error"], "invalid_task_workspace")

    def test_local_evidence_still_wins_when_no_peer_required(self):
        """crossRepoRequired=False phải không che mất một lỗi evidence cục bộ
        thật -- kết quả `user_readiness_freshness` gốc phải xuyên qua nguyên
        vẹn, không bị `affected_repositories` ghi đè thành fresh."""
        local_stale = {"fresh": False, "stale": ["review"],
                       "reasons": {"review": "missing or not PASS"}}
        with mock.patch.object(task_state, "user_readiness_freshness",
                               return_value=local_stale), \
                mock.patch.object(task_state, "affected_repositories",
                                  return_value={"crossRepoRequired": False,
                                                "affectedRepos": [], "unresolvable": []}):
            payload = self.enforce_blocked()
        self.assertEqual(payload["stale"], ["review"])


class TaskCheckpointResumeTest(EvidenceTest):
    """TASK-204: Pending human decisions and resume routing via durable checkpoints."""

    def test_fresh_review_checkpoint_with_user_readiness_pending_decision(self):
        task_id, branch, wt = self.make_task_worktree()
        tdir = task_state.task_dir(self.repo, task_id)
        (tdir / "summary.md").write_text("# Summary\nReady for review", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])

        self.record(task_id)

        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task=task_id, kind="review_ready",
            artifacts=f".planning/tasks/{task_id}/summary.md",
            pending_decision=json.dumps({"kind": "userReadiness", "choices": ["approved", "rejected"]})))

        # Assert preflight exposes the pending decision and resume route
        data = task_state.preflight_data(self.repo, task_id=task_id)
        self.assertIsNotNone(data.get("pendingDecision"))
        self.assertEqual(data["pendingDecision"]["kind"], "userReadiness")
        self.assertEqual(data["requestedTask"]["pendingDecision"]["kind"], "userReadiness")
        self.assertEqual(data["requestedTask"]["nextCommand"], f"/axon:review {task_id}")

        # Process restart check via subprocess CLI
        script_path = pathlib.Path(task_state.__file__).resolve()
        res = subprocess.run([sys.executable, str(script_path), "--repo", str(self.repo),
                              "preflight", task_id],
                             capture_output=True, text=True, check=True)
        cli_data = json.loads(res.stdout)
        self.assertIsNotNone(cli_data.get("pendingDecision"))
        self.assertEqual(cli_data["pendingDecision"]["kind"], "userReadiness")
        self.assertEqual(cli_data["requestedTask"]["nextCommand"], f"/axon:review {task_id}")

    def test_review_checkpoint_binds_task_worktree_head_not_main_checkout(self):
        """TASK-295: a checkpoint taken from the main checkout for a worktree
        task must bind the task branch head (the freshness source), not the
        main checkout HEAD -- otherwise it is stale the moment it is recorded."""
        task_id, branch, wt = self.make_task_worktree()
        self.commit_in(wt, "ahead.txt", "ahead of main")
        tdir = task_state.task_dir(self.repo, task_id)
        (tdir / "summary.md").write_text("# Summary\nReady for review", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])

        self.record(task_id)

        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task=task_id, kind="review_ready",
            artifacts=f".planning/tasks/{task_id}/summary.md",
            pending_decision=json.dumps({"kind": "userReadiness", "choices": ["approved", "rejected"]})))

        task_head = task_state.rev_parse(self.repo, branch)
        main_head = task_state.rev_parse(self.repo, "HEAD")
        self.assertNotEqual(task_head, main_head)
        state = task_state.load_state(self.repo)
        chk = task_state.get_task(state, task_id)["checkpoints"][-1]
        self.assertEqual(chk["workspace"]["headSha"], task_head)
        data = task_state.preflight_data(self.repo, task_id=task_id)
        self.assertFalse(data["pendingDecision"]["stale"], data["pendingDecision"])
        self.assertTrue(data["pendingDecision"]["fresh"])

    def test_checkpoint_marked_stale_when_head_or_base_moves(self):
        task_id, branch, wt = self.make_task_worktree()
        tdir = task_state.task_dir(self.repo, task_id)
        (tdir / "summary.md").write_text("# Summary\nReady for ship", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "ship step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["step"] = "ship"
            task_state.save_state(self.repo, state, state["revision"])

        self.record(task_id)

        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task=task_id, kind="ship_choice",
            artifacts=f".planning/tasks/{task_id}/summary.md",
            pending_decision=json.dumps({"kind": "ship_choice", "choices": ["l1", "l2", "discard"]})))

        # Commit on task branch -> head moves, evidence and checkpoint become stale
        self.commit_in(wt, "update.txt", "change")
        data = task_state.preflight_data(self.repo, task_id=task_id)
        # Should route to verify recovery instead of direct ship
        self.assertEqual(data["requestedTask"]["nextCommand"], f"/axon:verify {task_id}")
        self.assertTrue(data["pendingDecision"]["stale"])
        self.assertFalse(data["pendingDecision"]["fresh"])

    def test_unrelated_approval_does_not_clear_pending_decision(self):
        task_id, branch, wt = self.make_task_worktree()
        tdir = task_state.task_dir(self.repo, task_id)
        (tdir / "summary.md").write_text("# Summary\nReady for review", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])

        self.record(task_id)

        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task=task_id, kind="review_ready",
            artifacts=f".planning/tasks/{task_id}/summary.md",
            pending_decision=json.dumps({"kind": "userReadiness", "choices": ["approved", "rejected"]})))

        # Approval on unrelated gate (e.g. beforeExecute) does not clear userReadiness pendingDecision
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="beforeExecute",
            decision="approved", by="tester", note="unrelated"))

        state = task_state.load_state(self.repo)
        task = task_state.get_task(state, task_id)
        self.assertIsNotNone(task.get("pendingDecision"))
        self.assertEqual(task["pendingDecision"]["kind"], "userReadiness")

    def test_peer_link_and_ship_choice_generic_resolver(self):
        task_id, branch = self.make_task_on_branch()
        # Checkpoint peer_link (state-only, no artifacts)
        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task=task_id, kind="peer_link",
            artifacts="",
            pending_decision=json.dumps({"kind": "peer_link", "choices": ["peer-repo", "none"]})))

        data = task_state.preflight_data(self.repo, task_id=task_id)
        self.assertIsNotNone(data.get("pendingDecision"))
        chk_id = data["pendingDecision"]["checkpointId"]

        # Resolve via generic resolver
        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task=task_id, action_verb="resolve",
            checkpoint=chk_id, decision="selected", action="peer-repo", note="linking"))

        state = task_state.load_state(self.repo)
        task = task_state.get_task(state, task_id)
        self.assertIsNone(task.get("pendingDecision"))
        self.assertNotIn("peer_link", task.get("approvals", {}))

    def test_approval_uses_shared_resolver_when_gate_matches(self):
        task_id, branch, wt = self.make_task_worktree()
        tdir = task_state.task_dir(self.repo, task_id)
        (tdir / "summary.md").write_text("# Summary\nReady for review", encoding="utf-8")
        with task_state.planning_mutation(self.repo, "review step") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = task_id
            task = task_state.get_task(state, task_id)
            task["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])

        self.record(task_id)

        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task=task_id, kind="review_ready",
            artifacts=f".planning/tasks/{task_id}/summary.md",
            pending_decision=json.dumps({"kind": "userReadiness", "choices": ["approved", "rejected"]})))

        # Approval on userReadiness clears pendingDecision
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="tester", note="ready"))

        state = task_state.load_state(self.repo)
        task = task_state.get_task(state, task_id)
        self.assertIsNone(task.get("pendingDecision"))
        self.assertIn("userReadiness", task.get("approvals", {}))
