"""State chia sẻ không được mang path của một máy cụ thể.

`.planning/state.json` được commit và push. Một path tuyệt đối trong đó chỉ đúng
trên đúng một máy, nên copy repo sang máy khác là hỏng. Hai hàm dưới đây là biên
giới: đường ghi luôn cho ra giá trị tương đối, đường đọc nuốt được cả giá trị
tuyệt đối cũ và quy nó về máy đang chạy.
"""

import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "plugins" / "axon" / "scripts"))

import task_state


def _git(repo: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    )


class TaskWorktreePathTest(unittest.TestCase):
    """Đường đọc: giá trị trong state -> path thật trên máy đang chạy."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        # `resolve()` vì trên macOS `/tmp` là symlink tới `/private/tmp`, và
        # `control_root` resolve đầu vào của nó.
        self.repo = pathlib.Path(self._tmp.name).resolve()

    def test_relative_value_resolves_against_control_root(self):
        task = {"workspace": {"worktree": ".worktrees/TASK-9"}}
        self.assertEqual(
            task_state.task_worktree_path(self.repo, task),
            self.repo / ".worktrees" / "TASK-9",
        )

    def test_relative_nested_explore_worktrees_resolves(self):
        # Keep-green characterization: relative nested parents under the control
        # root must resolve in place (not flatten to <repo>/.worktrees/NAME).
        task = {"workspace": {"worktree": "explore/.worktrees/TASK-9"}}
        self.assertEqual(
            task_state.task_worktree_path(self.repo, task),
            (self.repo / "explore" / ".worktrees" / "TASK-9").resolve(),
        )

    def test_foreign_absolute_value_heals_to_this_machine(self):
        task = {"workspace": {
            "worktree": "/Users/someone-else/repo/.worktrees/TASK-9"}}
        self.assertEqual(
            task_state.task_worktree_path(self.repo, task),
            self.repo / ".worktrees" / "TASK-9",
        )

    def test_absolute_registered_nested_worktree_keeps_path(self):
        # Absolute heal must keep a path that exists AND is a registered git
        # worktree — including nested parents like explore/.worktrees/TASK-9.
        _git(self.repo, "init", "-q")
        (self.repo / "README.md").write_text("hi\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "init")
        nested = self.repo / "explore" / ".worktrees" / "TASK-9"
        nested.parent.mkdir(parents=True)
        _git(self.repo, "worktree", "add", "-q", "-b", "task-9", str(nested))
        task = {"workspace": {"worktree": str(nested)}}
        self.assertEqual(
            task_state.task_worktree_path(self.repo, task),
            nested.resolve(),
        )
        self.assertNotEqual(
            task_state.task_worktree_path(self.repo, task),
            (self.repo / ".worktrees" / "TASK-9").resolve(),
        )

    def test_absolute_value_equal_to_repo_root_means_inline(self):
        task = {"workspace": {"worktree": "/Users/someone-else/repo"}}
        self.assertEqual(
            task_state.task_worktree_path(self.repo, task), self.repo)

    def test_dot_means_repo_root(self):
        task = {"workspace": {"worktree": "."}}
        self.assertEqual(
            task_state.task_worktree_path(self.repo, task), self.repo)

    def test_missing_worktree_returns_none(self):
        self.assertIsNone(
            task_state.task_worktree_path(self.repo, {"workspace": {}}))

    def test_missing_workspace_returns_none(self):
        self.assertIsNone(task_state.task_worktree_path(self.repo, {}))


class RelativeWorktreeValueTest(unittest.TestCase):
    """Đường ghi: path thật -> giá trị an toàn để commit."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = pathlib.Path(self._tmp.name).resolve()

    def test_written_value_is_always_relative_posix(self):
        value = task_state.relative_worktree_value(
            self.repo, self.repo / ".worktrees" / "TASK-9")
        self.assertEqual(value, ".worktrees/TASK-9")
        self.assertFalse(os.path.isabs(value))

    def test_written_value_for_repo_root_is_dot(self):
        self.assertEqual(
            task_state.relative_worktree_value(self.repo, self.repo), ".")

    def test_round_trip_is_stable(self):
        root = self.repo / ".worktrees" / "TASK-42"
        value = task_state.relative_worktree_value(self.repo, root)
        task = {"workspace": {"worktree": value}}
        self.assertEqual(task_state.task_worktree_path(self.repo, task), root)


if __name__ == "__main__":
    unittest.main()
