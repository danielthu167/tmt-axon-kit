import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import SCRIPT, install_fake_github_identity

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
from format_session_brief import format_brief


class FormatSessionBriefTest(unittest.TestCase):
    def test_artifact_warning_labeled_as_authoritative(self):
        block = format_brief({
            "activeTask": {
                "id": "TASK-1",
                "status": "active",
                "step": "ready",
                "nextCommand": "/axon:execute TASK-1",
                "summary": "old narrative says step draft",
                "progress": {"step": "ready"},
                "artifactWarnings": ["progress.json step draft differs from canonical ready"],
            }
        })
        self.assertIn("Active: TASK-1 · ready · active", block)
        self.assertIn("Canonical state above is authoritative", block)

    def test_no_warning_line_when_no_mismatch(self):
        block = format_brief({
            "activeTask": {
                "id": "TASK-1",
                "status": "active",
                "step": "ready",
                "nextCommand": "/axon:execute TASK-1",
                "summary": "",
                "progress": {},
                "artifactWarnings": [],
            }
        })
        self.assertNotIn("Canonical state above is authoritative", block)

    def test_docs_debt_line_prints_without_an_active_task(self):
        block = format_brief({
            "docsDebt": {"open": 2, "oldestDays": 9, "docs": ["docs/A.md"]}
        })
        self.assertIn("Doc debt: 2 deferred, oldest 9d", block)
        self.assertIn("docs/A.md", block)
        self.assertIn("<AXON-STATE>", block)

    def test_docs_debt_line_appends_to_an_active_task_block(self):
        block = format_brief({
            "activeTask": {
                "id": "TASK-1",
                "status": "active",
                "step": "ready",
                "nextCommand": "/axon:execute TASK-1",
                "summary": "",
                "progress": {},
            },
            "docsDebt": {"open": 1, "oldestDays": 0, "docs": []},
        })
        self.assertIn("Active: TASK-1", block)
        self.assertIn("Doc debt: 1 deferred", block)

    def test_no_docs_debt_no_line(self):
        self.assertEqual(format_brief({}), "")
        block = format_brief({
            "activeTask": {"id": "TASK-1", "status": "active", "step": "ready",
                           "nextCommand": "", "summary": "", "progress": {}},
            "docsDebt": {"open": 0, "oldestDays": 0, "docs": []},
        })
        self.assertNotIn("Doc debt", block)


class SessionBriefTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.env = install_fake_github_identity(self.repo)

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def init_repo(self):
        self.run_cli("init")

    def create(self, title):
        self.run_cli("create", "--title", title, "--type", "feature", "--preset", "full")

    def test_active_task_has_summary_and_progress(self):
        self.init_repo()
        self.create("Demo")
        data = json.loads(self.run_cli("session-brief", "--json"))
        self.assertEqual(data["activeTask"]["id"], "TASK-1")
        self.assertEqual(data["activeTask"]["status"], "active")
        self.assertEqual(data["activeTask"]["step"], "draft")
        self.assertEqual(data["activeTask"]["nextCommand"], "/axon:discuss TASK-1")
        self.assertIn("summary", data["activeTask"])
        self.assertIsInstance(data["activeTask"]["progress"], dict)

    def test_open_tasks_excludes_active_and_has_no_summary(self):
        self.init_repo()
        self.create("First")
        self.create("Second")
        data = json.loads(self.run_cli("session-brief", "--json"))
        self.assertEqual(data["activeTask"]["id"], "TASK-2")
        open_ids = [t["id"] for t in data["openTasks"]]
        self.assertIn("TASK-1", open_ids)
        self.assertNotIn("TASK-2", open_ids)
        for t in data["openTasks"]:
            self.assertEqual(set(t.keys()), {"id", "step", "title", "peers"})

    def test_summary_is_capped(self):
        self.init_repo()
        self.create("Big")
        summary_path = self.repo / ".planning" / "tasks" / "TASK-1" / "summary.md"
        summary_path.write_text("x" * 5000, encoding="utf-8")
        data = json.loads(self.run_cli("session-brief", "--json"))
        self.assertLessEqual(len(data["activeTask"]["summary"]), 1501)
        self.assertTrue(data["activeTask"]["summary"].endswith("…"))

    def test_malformed_progress_shape_degrades_to_empty_dict(self):
        self.init_repo()
        self.create("Demo")
        progress_path = self.repo / ".planning" / "tasks" / "TASK-1" / "progress.json"
        progress_path.write_text("[1, 2]", encoding="utf-8")
        data = json.loads(self.run_cli("session-brief", "--json"))
        self.assertIn("activeTask", data)
        self.assertEqual(data["activeTask"]["id"], "TASK-1")
        self.assertEqual(data["activeTask"]["progress"], {})

    def test_stale_progress_step_is_normalized_without_warning(self):
        self.init_repo()
        self.create("Demo")
        state_path = self.repo / ".planning" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["tasks"][0]["step"] = "ready"
        # A task only routes to /axon:execute once its scope gate is approved.
        state["tasks"][0].setdefault("approvals", {})["scope"] = {
            "decision": "approved", "by": "user", "note": "Demo"}
        state_path.write_text(json.dumps(state), encoding="utf-8")
        summary_path = self.repo / ".planning" / "tasks" / "TASK-1" / "summary.md"
        summary_path.write_text(
            "Completed\n: Task is still at step draft.\n", encoding="utf-8")
        progress_path = self.repo / ".planning" / "tasks" / "TASK-1" / "progress.json"
        progress_path.write_text(json.dumps({
            "taskId": "TASK-1", "step": "draft", "subtasks": [],
        }), encoding="utf-8")

        data = json.loads(self.run_cli("session-brief", "--json"))

        self.assertEqual(data["activeTask"]["status"], "active")
        self.assertEqual(data["activeTask"]["step"], "ready")
        self.assertEqual(data["activeTask"]["nextCommand"], "/axon:execute TASK-1")
        # Displayed progress step is normalized to canonical, but the drift is not
        # surfaced as a warning here (that is doctor's user-invoked diagnostic).
        self.assertEqual(data["activeTask"]["progress"]["step"], "ready")
        self.assertNotIn("artifactWarnings", data["activeTask"])
        # The on-disk artifact is left untouched.
        self.assertEqual(
            json.loads(progress_path.read_text(encoding="utf-8"))["step"], "draft")

    def test_uninitialized_returns_empty(self):
        out = self.run_cli("session-brief", "--json")
        self.assertEqual(json.loads(out), {})

    def test_no_active_task_returns_empty(self):
        self.init_repo()
        out = self.run_cli("session-brief", "--json")
        self.assertEqual(json.loads(out), {})


if __name__ == "__main__":
    unittest.main()
