"""Focus là trạng thái của một phiên trên một máy, không phải thuộc tính của repo.

`.planning/state.json` được commit và push. Khi `activeTaskId` nằm trong đó, focus
của máy này đi lạc sang máy khác qua git, và hai phiên chạy song song trên cùng
repo cướp focus của nhau. Chỗ đúng là `.planning/runtime/`, vốn đã được gitignore.

Hình dạng in-memory không đổi — mọi nơi đọc `state["activeTaskId"]` vẫn chạy y cũ.
Chỉ nơi bền hoá đổi. Các test dưới đây ghim đúng ranh giới đó.
"""

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "plugins" / "axon" / "scripts" / "task_state.py"
sys.path.insert(0, str(REPO_ROOT / "plugins" / "axon" / "scripts"))

import task_state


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
    run(root, "config", "git", "set", "--account", "axon-focus-test")


def create_task(root: pathlib.Path, slug: str, *extra: str) -> str:
    result = run(root, "create", "--title", slug, "--slug", slug,
                 "--preset", "fast-track", *extra)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]


def read_state(root: pathlib.Path) -> dict:
    return json.loads((root / ".planning" / "state.json").read_text(encoding="utf-8"))


class FocusFileLocationTest(unittest.TestCase):
    def test_focus_file_lives_under_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            self.assertEqual(
                task_state.focus_path(root).relative_to(root).as_posix(),
                ".planning/runtime/focus.json",
            )

    def test_runtime_directory_is_gitignored_by_the_planning_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            init_workspace(root)
            create_task(root, "probe-ignored")
            planning = root / ".planning"
            check = subprocess.run(
                ["git", "-C", str(planning), "check-ignore", "-q", "runtime"],
                capture_output=True, text=True)
            self.assertEqual(check.returncode, 0,
                             "runtime/ phải được .planning/.gitignore che")


class SharedStateStaysFreeOfFocusTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name).resolve()
        init_workspace(self.root)

    def test_state_json_never_carries_focus_keys(self):
        task_id = create_task(self.root, "probe-shared")
        run(self.root, "select", task_id)
        state = read_state(self.root)
        self.assertNotIn("activeTaskId", state)
        self.assertNotIn("focusContexts", state)

    def test_focus_is_persisted_to_the_runtime_file_instead(self):
        task_id = create_task(self.root, "probe-runtime")
        run(self.root, "select", task_id)
        focus = json.loads(
            task_state.focus_path(self.root).read_text(encoding="utf-8"))
        self.assertEqual(focus["activeTaskId"], task_id)

    def test_two_contexts_do_not_overwrite_each_other(self):
        first = create_task(self.root, "probe-ctx-a")
        second = create_task(self.root, "probe-ctx-b")
        run(self.root, "select", first, "--context", "session-a")
        run(self.root, "select", second, "--context", "session-b")
        focus = json.loads(
            task_state.focus_path(self.root).read_text(encoding="utf-8"))
        self.assertEqual(focus["focusContexts"]["session-a"], first)
        self.assertEqual(focus["focusContexts"]["session-b"], second)

    def test_focus_still_resolves_through_the_cli(self):
        task_id = create_task(self.root, "probe-resolve")
        run(self.root, "select", task_id, "--context", "session-a")
        result = run(self.root, "status", "--context", "session-a", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["id"], task_id)


class LegacyStateMigrationTest(unittest.TestCase):
    """Repo cũ còn focus trong `state.json` phải nâng cấp im lặng, không mất focus."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name).resolve()
        init_workspace(self.root)

    def test_legacy_focus_in_state_is_read_when_runtime_file_is_absent(self):
        task_id = create_task(self.root, "probe-legacy")
        focus_file = task_state.focus_path(self.root)
        focus_file.unlink(missing_ok=True)
        legacy = read_state(self.root)
        legacy["activeTaskId"] = task_id
        (self.root / ".planning" / "state.json").write_text(
            json.dumps(legacy), encoding="utf-8")
        loaded = task_state.load_state(self.root)
        self.assertEqual(loaded["activeTaskId"], task_id)

    def test_next_save_moves_legacy_focus_out_of_shared_state(self):
        task_id = create_task(self.root, "probe-legacy-move")
        focus_file = task_state.focus_path(self.root)
        focus_file.unlink(missing_ok=True)
        legacy = read_state(self.root)
        legacy["activeTaskId"] = task_id
        (self.root / ".planning" / "state.json").write_text(
            json.dumps(legacy), encoding="utf-8")
        # Một mutation KHÔNG liên quan tới focus: chứng minh việc dời chỗ xảy ra
        # ở tầng bền hoá, không phải nhờ một verb focus nào đó làm hộ.
        result = run(self.root, "update", task_id, "--priority", "high")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("activeTaskId", read_state(self.root))
        moved = json.loads(focus_file.read_text(encoding="utf-8"))
        self.assertEqual(moved["activeTaskId"], task_id)


class NormalizePayloadTest(unittest.TestCase):
    """Đầu vào hỏng cho ra focus rỗng, không nổ — file runtime là input không tin được."""

    def test_garbage_payload_becomes_empty_focus(self):
        for garbage in (None, [], "x", 7, {"focusContexts": "no"}):
            with self.subTest(garbage=garbage):
                self.assertEqual(
                    task_state.normalize_focus_payload(garbage),
                    {"activeTaskId": None, "focusContexts": {}})

    def test_non_string_entries_are_dropped(self):
        payload = task_state.normalize_focus_payload(
            {"activeTaskId": 5, "focusContexts": {"a": "TASK-1", "b": 2, 3: "TASK-4"}})
        self.assertIsNone(payload["activeTaskId"])
        self.assertEqual(payload["focusContexts"], {"a": "TASK-1"})


if __name__ == "__main__":
    unittest.main()
