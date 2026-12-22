"""doctor phải nhìn thấy state mang dấu vết của một máy khác.

Hai lỗi này hôm nay đi qua `doctor` mà không kêu tiếng nào:

* `workspace.worktree` là path tuyệt đối — `state.json` được commit và push, nên
  giá trị đó chỉ đúng trên đúng một máy;
* focus trỏ tới một task không sống ở workspace này — dấu vết của máy khác, hoặc
  của một `.planning` đã bị dọn.

Cả hai đều `warning` (repo vẫn chạy được), và `--fix` phải quy được về đúng.
"""

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "plugins" / "axon" / "scripts" / "task_state.py"


def run(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    # Gọi thẳng script, KHÔNG qua `axon-state.cmd`: shim là polyglot cmd/bash và
    # không có shebang, nên `subprocess` chạy nó ra `Exec format error`.
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(root), *args],
        capture_output=True, text=True)


def init_workspace(root: pathlib.Path) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t.test"],
                   check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "axon-test"],
                   check=True)
    result = run(root, "init")
    assert result.returncode == 0, result.stderr
    # Danh tính git cached: temp repo không có remote, đừng để engine đi hỏi mạng.
    run(root, "config", "git", "set", "--account", "axon-doctor-test")


def create_probe(root: pathlib.Path) -> str:
    result = run(root, "create", "--title", "probe", "--slug", "probe-doctor",
                 "--preset", "fast-track")
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]


def doctor(root: pathlib.Path, *extra: str) -> dict:
    result = run(root, "doctor", *extra)
    return json.loads(result.stdout)


def codes(root: pathlib.Path, *extra: str) -> set[str]:
    return {issue["code"] for issue in doctor(root, *extra)["issues"]}


def read_state(root: pathlib.Path) -> dict:
    return json.loads((root / ".planning" / "state.json").read_text(encoding="utf-8"))


def poison_state_with_foreign_path(root: pathlib.Path, task_id: str) -> None:
    state_file = root / ".planning" / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state["tasks"][0]["workspace"]["worktree"] = \
        f"/Users/someone-else/repo/.worktrees/{task_id}"
    state_file.write_text(json.dumps(state), encoding="utf-8")


def write_focus(root: pathlib.Path, payload: dict) -> None:
    focus_file = root / ".planning" / "runtime" / "focus.json"
    focus_file.parent.mkdir(parents=True, exist_ok=True)
    focus_file.write_text(json.dumps(payload), encoding="utf-8")


def poison_focus_with_foreign_task(root: pathlib.Path) -> None:
    """Focus của máy khác: id không thuộc về workspace này — cả hai con trỏ."""
    write_focus(root, {"activeTaskId": "TASK-9001",
                       "focusContexts": {"pane-7": "TASK-9002"}})


def poison_only_context_focus(root: pathlib.Path) -> None:
    """Chỉ đầu độc `focusContexts`.

    Bản cũ đầu độc cả hai con trỏ trong một helper, nên nhánh chẩn đoán cho
    `focusContexts` chết hẳn mà test vẫn xanh nhờ nửa `global` còn lại.
    """
    write_focus(root, {"activeTaskId": None,
                       "focusContexts": {"pane-7": "TASK-9002"}})


def read_focus(root: pathlib.Path) -> dict:
    return json.loads(
        (root / ".planning" / "runtime" / "focus.json").read_text(encoding="utf-8"))


class AbsolutePathInStateTest(unittest.TestCase):
    def test_absolute_path_in_state_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            init_workspace(root)
            task_id = create_probe(root)
            poison_state_with_foreign_path(root, task_id)
            self.assertIn("absolute_path_in_state", codes(root))

    def test_fix_rewrites_absolute_path_to_relative(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            init_workspace(root)
            task_id = create_probe(root)
            poison_state_with_foreign_path(root, task_id)
            doctor(root, "--fix")
            self.assertEqual(read_state(root)["tasks"][0]["workspace"]["worktree"],
                             f".worktrees/{task_id}")
            self.assertNotIn("absolute_path_in_state", codes(root))


class ForeignFocusTest(unittest.TestCase):
    def test_foreign_focus_context_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            init_workspace(root)
            create_probe(root)
            poison_focus_with_foreign_task(root)
            self.assertIn("foreign_focus_context", codes(root))

    def test_foreign_context_focus_is_reported_on_its_own(self):
        """Không có `activeTaskId` hỏng che lưng cho nó."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            init_workspace(root)
            create_probe(root)
            poison_only_context_focus(root)
            reported = codes(root)
            self.assertIn("foreign_focus_context", reported)
            # Chẩn đoán đúng bệnh: key này đúng khuôn, chỉ là task không ở đây.
            self.assertNotIn("unroutable_focus_context", reported)

    def test_fix_clears_foreign_focus(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            init_workspace(root)
            create_probe(root)
            poison_focus_with_foreign_task(root)
            doctor(root, "--fix")
            focus = read_focus(root)
            self.assertIsNone(focus["activeTaskId"])
            self.assertEqual(focus["focusContexts"], {})
            self.assertNotIn("foreign_focus_context", codes(root))


class CleanWorkspaceTest(unittest.TestCase):
    def test_clean_workspace_reports_neither_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            init_workspace(root)
            create_probe(root)
            found = codes(root)
            self.assertNotIn("absolute_path_in_state", found)
            self.assertNotIn("foreign_focus_context", found)


if __name__ == "__main__":
    unittest.main()
