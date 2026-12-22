"""TASK-297: `list`/`report` suggest the unfinished task first.

`eligible_next` only admits `step=ready`, so a task half-way through (review,
executing, ...) was never suggested and the chooser printed `Suggested next: —`.
`suggested_next` ranks in-progress work first and promotes a task whose own
worktree already carries code; `next` keeps its ready-only contract.
"""

import contextlib
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (  # noqa: E402
    configure_task_worktree, init_temp_repo, run_cli, task_state)

SESSION_A = "claude:aaaaaaaaaaaaaaaa"
SESSION_B = "codex:bbbbbbbbbbbbbbbb"


class SuggestedNextTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = init_temp_repo(self.temp.name, "repo")

    def tearDown(self):
        self.temp.cleanup()

    # -- fixture helpers -------------------------------------------------

    def create(self, title, priority="normal"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            task_state.cmd_create(task_state.argparse.Namespace(
                repo=str(self.repo), title=title, type="feature", preset="full",
                priority=priority, depends_on=None, file_scope=None, owner=None,
                assignee=None, labels=None, external_ref=None, severity=None,
                due_at=None, operation_id=f"op-{uuid.uuid4().hex}", origin=None,
                link_to=None))
        return out.getvalue().strip().splitlines()[-1]

    def patch(self, task_id, **fields):
        state = task_state.load_state(self.repo)
        task = task_state.get_task(state, task_id)
        for key, value in fields.items():
            if key == "workspace":
                task.setdefault("workspace", {}).update(value)
            else:
                task[key] = value
        task_state.atomic_json(self.repo / ".planning/state.json", state)
        task_state.save_focus(self.repo, state)

    def suggested(self, holder=None):
        ranked = task_state.suggested_next(
            task_state.load_state(self.repo), self.repo, holder)
        if not ranked:
            return (None, None)
        task, reason = ranked[0]
        return (task["id"], reason)

    def git(self, cwd, *args):
        subprocess.run(["git", "-C", str(cwd), *args], check=True,
                       capture_output=True, text=True)

    def worktree(self, task_id):
        path = configure_task_worktree(self.repo, task_id)
        # A red test must never come from an unknown base.
        self.assertTrue(task_state.resolve_default_branch(self.repo))
        return path

    def list_text(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_list(task_state.argparse.Namespace(
                repo=str(self.repo), all=False, archived=False, ready=False,
                open=False, status=None, owner=None, json=False, context=None))
        return out.getvalue()

    # -- ranking ----------------------------------------------------------

    def test_review_task_is_suggested_over_drafts(self):
        # Kills: reusing eligible_next (ready-only) -> nothing suggested.
        self.create("a")
        b = self.create("b")
        self.create("c")
        self.patch(b, step="review")
        self.assertEqual(self.suggested(), (b, "step"))

    def test_executing_beats_ready(self):
        # Kills: no tiering, order by priority/createdAt only (older ready wins).
        a = self.create("a")
        b = self.create("b")
        self.patch(a, step="ready")
        self.patch(b, step="executing")
        self.assertEqual(self.suggested()[0], b)

    def test_further_step_first_within_started_work(self):
        # Kills: tier 0 without step-depth ordering.
        a = self.create("a")
        b = self.create("b")
        c = self.create("c")
        self.patch(a, step="executing")
        self.patch(b, step="review")
        self.patch(c, step="ship")
        self.assertEqual(self.suggested()[0], c)

    def test_discuss_and_plan_beat_ready(self):
        # Kills: tier 1 and tier 2 swapped.
        a = self.create("a")
        b = self.create("b")
        self.patch(a, step="ready")
        self.patch(b, step="discuss")
        self.assertEqual(self.suggested()[0], b)
        self.patch(b, step="plan")
        self.assertEqual(self.suggested()[0], b)

    def test_fresh_drafts_still_get_a_suggestion(self):
        # Kills: a candidate filter that drops drafts (prints `—`).
        self.assertEqual(self.suggested(), (None, None))
        a = self.create("a")
        self.create("b")
        self.assertEqual(self.suggested(), (a, "fresh"))

    def test_draft_with_progress_beats_fresh_draft(self):
        # Kills: progress signal ignored.
        self.create("a")
        b = self.create("b")
        progress = task_state.task_dir(self.repo, b) / "progress.json"
        progress.write_text(json.dumps(
            {"subtasks": [{"id": "1", "status": "completed"}]}), encoding="utf-8")
        self.assertEqual(self.suggested(), (b, "progress"))

    # -- unfinished code --------------------------------------------------

    def test_dirty_own_worktree_promotes_task(self):
        # Kills: dirty probe not wired / promotion missing.
        a = self.create("a")
        b = self.create("b")
        c = self.create("c")
        self.patch(a, step="ready")
        self.patch(b, step="ready")
        self.patch(c, step="discuss")
        path = self.worktree(b)
        (path / "work.txt").write_text("wip", encoding="utf-8")
        self.assertEqual(self.suggested(), (b, "unfinished-code"))

    def test_branch_ahead_of_base_promotes_task(self):
        # Kills: checking only a dirty tree, not `rev-list base..branch`.
        a = self.create("a")
        b = self.create("b")
        self.patch(a, step="ready")
        self.patch(b, step="ready")
        path = self.worktree(b)
        (path / "work.txt").write_text("wip", encoding="utf-8")
        self.git(path, "add", "work.txt")
        self.git(path, "commit", "-q", "-m", "wip")
        self.assertEqual(self.suggested(), (b, "unfinished-code"))

    def test_unfinished_code_does_not_outrank_a_deeper_step(self):
        # Kills: code-promoted tasks ranked at depth 0, ahead of review/ship.
        a = self.create("a")
        b = self.create("b")
        self.patch(a, step="review")
        self.patch(b, step="ready")
        path = self.worktree(b)
        (path / "work.txt").write_text("wip", encoding="utf-8")
        self.assertEqual(self.suggested(), (a, "step"))

    def test_malformed_progress_is_no_signal(self):
        # Kills: an unguarded progress parse breaking the ranking.
        a = self.create("a")
        b = self.create("b")
        progress = task_state.task_dir(self.repo, b) / "progress.json"
        progress.write_text("[]", encoding="utf-8")
        self.assertEqual(self.suggested(), (a, "fresh"))

    def test_clean_worktree_is_not_promoted(self):
        # Kills: promoting any task that merely has a worktree.
        a = self.create("a")
        b = self.create("b")
        self.patch(a, step="ready")
        self.patch(b, step="ready")
        self.worktree(b)
        self.assertEqual(self.suggested(), (a, "step"))

    def test_inline_task_is_not_probed(self):
        # Kills: probing the shared control root for an inline task.
        a = self.create("a")
        b = self.create("b")
        self.patch(a, step="ready")
        self.patch(b, step="ready", workspace={"worktree": "."})
        (self.repo / "stray.txt").write_text("dirty", encoding="utf-8")
        self.assertEqual(self.suggested(), (a, "step"))

    def test_missing_worktree_does_not_break_listing(self):
        # Kills: an unguarded git/path error on a vanished worktree.
        a = self.create("a")
        self.patch(a, step="review")
        path = self.worktree(a)
        shutil.rmtree(path)
        self.assertEqual(self.suggested(), (a, "step"))
        self.assertIn(f"Suggested next: {a} (review)", self.list_text())

    # -- exclusions -------------------------------------------------------

    def test_blocked_and_foreign_claimed_tasks_are_skipped(self):
        # Kills: dropping the eligible_next exclusions.
        a = self.create("a")
        b = self.create("b")
        c = self.create("c")
        self.patch(a, step="review", blockReason="waiting on vendor")
        self.patch(b, step="review")
        self.patch(c, step="ready")
        self.assertEqual(self.suggested()[0], b)
        run_cli(self.repo, "lease", b, "claim", "--holder", SESSION_A,
                "--context", SESSION_A)
        self.assertEqual(self.suggested(holder=SESSION_B)[0], c)
        self.assertEqual(self.suggested(holder=SESSION_A)[0], b)

    def test_leased_task_is_skipped(self):
        # Kills: dropping the active_lease exclusion.
        a = self.create("a")
        b = self.create("b")
        self.patch(a, step="ready")
        self.patch(b, step="ready")
        self.assertEqual(self.suggested()[0], a)
        run_cli(self.repo, "lease", a, "acquire", "--holder", SESSION_A,
                "--context", SESSION_A, "--scope", "worktree")
        self.assertEqual(self.suggested()[0], b)

    # -- wiring -----------------------------------------------------------

    def test_report_text_prints_the_reasoned_label(self):
        # Kills: cmd_report lookup silently falling back to a bare id.
        self.create("a")
        b = self.create("b")
        self.patch(b, step="review")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_report(task_state.argparse.Namespace(
                repo=str(self.repo), all=False, health=False, json=False))
        self.assertIn(f"Suggested next: {b} (review)", out.getvalue())

    def test_list_and_report_use_the_new_ranking(self):
        # Kills: suggested_next added but list/report still call eligible_next.
        self.create("a")
        b = self.create("b")
        self.patch(b, step="review")
        text = self.list_text()
        self.assertIn(f"Suggested next: {b} (review)", text)
        self.assertIn(f"←{b}", text)
        report = task_state.report_data(self.repo)
        self.assertEqual(report["suggestedNextTaskId"], b)
        self.assertEqual(report["suggestedNextReason"], "step")

    def test_unfinished_code_reason_is_printed(self):
        a = self.create("a")
        self.patch(a, step="ready")
        path = self.worktree(a)
        (path / "work.txt").write_text("wip", encoding="utf-8")
        self.assertIn(f"Suggested next: {a} (ready · code dở trong worktree)",
                      self.list_text())
        self.assertEqual(task_state.report_data(self.repo)["suggestedNextReason"],
                         "unfinished-code")

    def test_next_keeps_its_ready_only_contract(self):
        # Kills: someone also switching cmd_next to suggested_next.
        a = self.create("a")
        self.patch(a, step="review")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                task_state.cmd_next(task_state.argparse.Namespace(
                    repo=str(self.repo), select=False, context=None))
        self.assertIn("no ready task", err.getvalue())


if __name__ == "__main__":
    unittest.main()
