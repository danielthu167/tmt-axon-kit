import json, pathlib, subprocess, sys, tempfile, unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


def seed_repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    (tmp_path / "seed.txt").write_text("seed\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-m", "seed")
    run(tmp_path, "init")
    run(tmp_path, "config", "git", "set", "--account", "axon-wt-test")
    run(tmp_path, "default-branch", "set", "--branch", "main")


class WorktreeStatusSelector(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = pathlib.Path(self._tmp.name)
        seed_repo(self.repo)
        self.tid = run(self.repo, "create", "--title", "sel",
                       "--preset", "fast-track").stdout.strip().splitlines()[-1]

    def test_status_wrong_selector_names_syntax(self):
        res = run(self.repo, "worktree", "status", "TASK-999")
        self.assertEqual(res.returncode, 2, res.stderr)
        for text in ("unknown task: TASK-999", "TASK-NNN", "TASK-384"):
            self.assertIn(text, res.stderr)

    def test_validate_and_seed_share_message(self):
        for action in ("validate", "seed"):
            res = run(self.repo, "worktree", action, "TASK-999")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("TASK-NNN", res.stderr)
            self.assertIn("TASK-384", res.stderr)

    def test_help_shows_example(self):
        res = run(self.repo, "worktree", "--help")
        self.assertEqual(res.returncode, 0)
        self.assertIn("TASK-384", res.stdout)
        self.assertIn("TASK-NNN", res.stdout)

    def test_status_real_selector_ok(self):
        res = run(self.repo, "worktree", "status", self.tid)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(set(json.loads(res.stdout)), {"dirty", "files"})

    def test_status_no_selector_ok(self):
        for extra in ((), ("--json",)):
            res = run(self.repo, "worktree", "status", *extra)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("dirty", json.loads(res.stdout))

    def test_status_numeric_selector_ok(self):
        number = str(int(self.tid.split("-")[-1]))
        res = run(self.repo, "worktree", "status", number)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
