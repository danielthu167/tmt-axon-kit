import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
CLI = SCRIPTS / "task_state.py"


def run(repo, *args):
    return subprocess.run(
        [sys.executable, str(CLI), "--repo", str(repo), *args],
        capture_output=True, text=True)


class ConfigApprovalTest(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q"], cwd=self.repo)
        run(self.repo, "init")
        # Cache a git account so `create` resolves the owner without a live CLI probe.
        run(self.repo, "config", "git", "set", "--provider", "gitlab",
            "--host", "gitlab.com", "--account", "test")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def test_default_show_is_checkpoints(self):
        r = run(self.repo, "config", "approval", "show", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["defaultApprovalMode"], "checkpoints")

    def test_set_autonomous_then_show(self):
        self.assertEqual(
            run(self.repo, "config", "approval", "set", "--mode", "autonomous").returncode,
            0)
        r = run(self.repo, "config", "approval", "show", "--json")
        self.assertEqual(json.loads(r.stdout)["defaultApprovalMode"], "autonomous")

    def test_reject_invalid_mode(self):
        r = run(self.repo, "config", "approval", "set", "--mode", "bogus")
        self.assertNotEqual(r.returncode, 0)

    def test_new_task_inherits_mode(self):
        run(self.repo, "config", "approval", "set", "--mode", "autonomous")
        run(self.repo, "create", "--title", "x")
        r = run(self.repo, "status", "TASK-1", "--json")
        self.assertEqual(json.loads(r.stdout)["approvalMode"], "autonomous")


if __name__ == "__main__":
    unittest.main()
