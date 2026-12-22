"""Contract for `explore commit-note` (TASK-314)."""

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import SCRIPT, init_temp_repo, run_cli, task_state  # noqa: E402


class ExploreCommitNoteTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = init_temp_repo(pathlib.Path(self.temp.name), "work")

    def planning(self):
        return self.repo / ".planning"

    def write_note(self, name="2026-10-04-demo.md", body="# demo\n"):
        path = self.planning() / "research" / "explorations" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        return path

    def porcelain(self, *paths):
        args = ["git", "-C", str(self.planning()), "status", "--porcelain", "--"]
        args.extend(paths)
        return subprocess.run(args, capture_output=True, text=True).stdout

    def last_message(self):
        return subprocess.run(
            ["git", "-C", str(self.planning()), "log", "-1", "--pretty=%s"],
            capture_output=True, text=True).stdout.strip()

    def cli(self, *args, expect_ok=True):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True, text=True)
        if expect_ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def test_happy_path_commits_note(self):
        self.write_note()
        out = json.loads(run_cli(
            self.repo, "explore", "commit-note",
            "research/explorations/2026-10-04-demo.md"))
        self.assertTrue(out["synced"])
        self.assertEqual(out["message"], "[planning] explore: 2026-10-04-demo")
        self.assertEqual(self.last_message(), "[planning] explore: 2026-10-04-demo")
        self.assertEqual(
            self.porcelain("research/explorations/2026-10-04-demo.md").strip(), "")

    def test_accepts_dot_planning_prefix(self):
        self.write_note()
        out = json.loads(run_cli(
            self.repo, "explore", "commit-note",
            ".planning/research/explorations/2026-10-04-demo.md"))
        self.assertTrue(out["synced"])
        self.assertEqual(out["message"], "[planning] explore: 2026-10-04-demo")

    def test_rejects_outside_explorations(self):
        other = self.planning() / "research" / "foo.md"
        other.parent.mkdir(parents=True, exist_ok=True)
        other.write_text("x\n")
        proc = self.cli("explore", "commit-note", "research/foo.md", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)

    def test_rejects_missing_file(self):
        proc = self.cli(
            "explore", "commit-note",
            "research/explorations/missing.md", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)

    def test_rejects_parent_escape(self):
        # Create a real file outside explorations, then ask via .. traversal.
        outside = self.planning() / "research" / "escape.md"
        outside.write_text("nope\n")
        proc = self.cli(
            "explore", "commit-note",
            "research/explorations/../../research/escape.md", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)

    def test_path_scoped_leaves_other_dirty(self):
        self.write_note()
        other = self.planning() / "research" / "other.md"
        other.write_text("dirty\n")
        run_cli(self.repo, "explore", "commit-note",
                "research/explorations/2026-10-04-demo.md")
        self.assertEqual(
            self.porcelain("research/explorations/2026-10-04-demo.md").strip(), "")
        self.assertIn("other.md", self.porcelain("research/other.md"))

    def test_path_scoped_excludes_pre_staged_sibling(self):
        """Already-staged planning files must not land in the explore commit."""
        self.write_note()
        other = self.planning() / "research" / "other.md"
        other.write_text("dirty\n")
        subprocess.run(
            ["git", "-C", str(self.planning()), "add", "--", "research/other.md"],
            check=True, capture_output=True, text=True)
        run_cli(self.repo, "explore", "commit-note",
                "research/explorations/2026-10-04-demo.md")
        show = subprocess.run(
            ["git", "-C", str(self.planning()), "show",
             "--name-only", "--pretty=format:", "HEAD"],
            capture_output=True, text=True, check=True)
        names = [line for line in show.stdout.splitlines() if line.strip()]
        self.assertIn("research/explorations/2026-10-04-demo.md", names)
        self.assertNotIn("research/other.md", names)
        # Sibling stays staged / dirty — not committed away.
        self.assertIn("other.md", self.porcelain("research/other.md"))

    def test_rejects_symlink_escape(self):
        """Symlink under explorations that resolves outside planning root → refuse."""
        outside = self.repo / "outside-secret.md"
        outside.write_text("secret\n")
        link = self.planning() / "research" / "explorations" / "escape-link.md"
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"symlink unavailable: {exc}")
        proc = self.cli(
            "explore", "commit-note",
            "research/explorations/escape-link.md", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)

    def test_clean_noop(self):
        self.write_note()
        run_cli(self.repo, "explore", "commit-note",
                "research/explorations/2026-10-04-demo.md")
        out = json.loads(run_cli(
            self.repo, "explore", "commit-note",
            "research/explorations/2026-10-04-demo.md"))
        self.assertEqual(out, {"synced": False, "reason": "clean"})

    def test_commits_when_autocommit_off(self):
        task_state.cmd_config_git(task_state.argparse.Namespace(
            repo=str(self.repo), auto_commit="off", sync=None, remote=None,
            confirm_disable_remote=False, retry_push=False, resume_after_rebase=False))
        self.write_note()
        out = json.loads(run_cli(
            self.repo, "explore", "commit-note",
            "research/explorations/2026-10-04-demo.md"))
        self.assertTrue(out["synced"])
        self.assertEqual(self.last_message(), "[planning] explore: 2026-10-04-demo")

    def test_remote_mode_invokes_push(self):
        self.write_note()
        with mock.patch.object(task_state, "planning_sync_mode", return_value="remote"):
            with mock.patch.object(
                    task_state, "planning_push",
                    return_value={"pushed": True}) as push:
                # Drive through the imported module path used by CLI would miss the
                # patch; call the function under test directly.
                result = task_state.explore_commit_note(
                    self.repo, "research/explorations/2026-10-04-demo.md")
        self.assertTrue(result["synced"])
        self.assertTrue(result.get("pushed"))
        push.assert_called_once()


if __name__ == "__main__":
    unittest.main()
