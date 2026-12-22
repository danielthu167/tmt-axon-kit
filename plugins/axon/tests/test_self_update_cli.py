"""TASK-287: `self-update check|apply|on|off` drives the update notice and the pull."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from axon_state import source_home

os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_SYSTEM"] = os.devnull
os.environ.setdefault("GIT_AUTHOR_NAME", "axon-test")
os.environ.setdefault("GIT_AUTHOR_EMAIL", "axon@test.local")
os.environ.setdefault("GIT_COMMITTER_NAME", "axon-test")
os.environ.setdefault("GIT_COMMITTER_EMAIL", "axon@test.local")

TASK_STATE = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def write_version(repo, version):
    manifest = pathlib.Path(repo) / "plugins" / "axon" / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"name": "axon", "version": version}), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", version)


class SelfUpdateCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.origin = self.tmp / "origin"
        self.origin.mkdir()
        git(self.origin, "init", "-q", "-b", "main")
        write_version(self.origin, "1.2.0-beta")
        self.clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.clone)],
                       check=True, capture_output=True)
        self.home = str(self.tmp / "home")
        self.plugin = self.clone / "plugins" / "axon"
        self.assertIsNotNone(source_home.record_source_home(self.plugin, common_root=self.home))

    def cli(self, *args):
        # AXON_COMMON_HOME: an empty install registry, so apply's refresh never reaches
        # the developer's real hosts.
        env = {**os.environ, "AXON_KIT_HOME": self.home,
               "AXON_COMMON_HOME": str(self.tmp / "common-home")}
        return subprocess.run([sys.executable, str(TASK_STATE), "--repo", str(self.tmp),
                               "self-update", *args], capture_output=True, text=True, env=env)

    def test_check_notice_prints_line_only_when_newer(self):
        first = self.cli("check", "--notice", "--fetch-timeout", "60", "--plugin-root", str(self.plugin))
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, "")
        write_version(self.origin, "1.3.0")
        (pathlib.Path(self.home) / "update-check.json").unlink(missing_ok=True)
        out = self.cli("check", "--notice", "--fetch-timeout", "60", "--plugin-root", str(self.plugin)).stdout
        self.assertIn("→ 1.3.0 available", out)

    def test_off_suppresses_notice_and_on_restores(self):
        write_version(self.origin, "1.3.0")
        self.assertEqual(self.cli("off").returncode, 0)
        self.assertEqual(self.cli("check", "--notice", "--fetch-timeout", "60", "--plugin-root", str(self.plugin)).stdout, "")
        # `off` must not erase the source-home record sharing the same config file.
        self.assertIsNotNone(source_home.load_source_home(self.home))
        self.assertEqual(self.cli("on").returncode, 0)
        self.assertIn("→ 1.3.0 available",
                      self.cli("check", "--notice", "--fetch-timeout", "60", "--plugin-root", str(self.plugin)).stdout)

    def test_apply_refuses_dirty_clone(self):
        (self.clone / "dirty.txt").write_text("x", encoding="utf-8")
        result = self.cli("apply", "--plugin-root", str(self.plugin))
        self.assertEqual(result.returncode, 2)
        self.assertIn("uncommitted", result.stderr + result.stdout)

    def test_apply_refuses_diverged_clone(self):
        write_version(self.origin, "1.3.0")
        write_version(self.clone, "1.2.1")
        result = self.cli("apply", "--plugin-root", str(self.plugin))
        self.assertEqual(result.returncode, 2)
        self.assertIn("fast-forward", result.stderr + result.stdout)

    def write_refresher(self, repo, marker):
        # A stub refresher per revision: which marker prints tells which one ran.
        script = pathlib.Path(repo) / "plugins" / "axon" / "scripts" / "refresh_all.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(f"import sys\nprint('{marker}', *sys.argv[1:])\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", f"refresher {marker}")

    def test_apply_fast_forwards(self):
        write_version(self.origin, "1.3.0")
        self.write_refresher(self.origin, "new-refresher")
        result = self.cli("apply", "--plugin-root", str(self.plugin))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1.2.0-beta → 1.3.0", result.stdout)
        self.assertEqual(git(self.clone, "rev-parse", "HEAD"), git(self.origin, "rev-parse", "HEAD"))
        self.assertFalse((pathlib.Path(self.home) / "update-check.json").exists())

    def test_apply_runs_the_pulled_refresher(self):
        # The old plugin's refresher would copy the new tree with old install logic.
        self.write_refresher(self.origin, "old-refresher")
        git(self.clone, "pull", "-q", "--ff-only")
        self.write_refresher(self.origin, "new-refresher")
        result = self.cli("apply", "--plugin-root", str(self.plugin))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("new-refresher --all-registered", result.stdout)
        self.assertNotIn("old-refresher", result.stdout)

    def test_apply_refuses_untracked_file_by_name(self):
        (self.clone / "notes.txt").write_text("x", encoding="utf-8")
        result = self.cli("apply", "--plugin-root", str(self.plugin))
        self.assertEqual(result.returncode, 2)
        self.assertIn("untracked", result.stderr + result.stdout)

    def test_apply_refuses_off_default_branch(self):
        # Tracks origin/main, so a bare `pull --ff-only` would happily fast-forward it.
        git(self.clone, "checkout", "-q", "--track", "-b", "my-feature", "origin/main")
        write_version(self.origin, "1.3.0")
        result = self.cli("apply", "--plugin-root", str(self.plugin))
        self.assertEqual(result.returncode, 2)
        self.assertIn("my-feature", result.stderr + result.stdout)
        self.assertNotEqual(git(self.clone, "rev-parse", "HEAD"), git(self.origin, "rev-parse", "HEAD"))

    def test_check_json_reports_disabled(self):
        self.assertEqual(self.cli("off").returncode, 0)
        out = self.cli("check", "--json", "--plugin-root", str(self.plugin))
        self.assertEqual(json.loads(out.stdout)["status"], "disabled")

    def test_check_cache_only_does_not_fetch(self):
        write_version(self.origin, "1.3.0")
        out = self.cli("check", "--notice", "--cache-only", "--plugin-root", str(self.plugin))
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertFalse((pathlib.Path(self.home) / "update-check.json").exists())


if __name__ == "__main__":
    unittest.main()
