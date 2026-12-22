"""TASK-287: session-start notice when the source clone's origin carries a newer AXON."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from axon_state import source_home, update_check

# Hermetic git (same reason as test_source_home.py): never inherit the developer's
# global/system config such as commit.gpgsign or core.hooksPath.
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_SYSTEM"] = os.devnull
os.environ.setdefault("GIT_AUTHOR_NAME", "axon-test")
os.environ.setdefault("GIT_AUTHOR_EMAIL", "axon@test.local")
os.environ.setdefault("GIT_COMMITTER_NAME", "axon-test")
os.environ.setdefault("GIT_COMMITTER_EMAIL", "axon@test.local")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def write_version(repo, version):
    manifest = pathlib.Path(repo) / "plugins" / "axon" / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"name": "axon", "version": version}), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", version)


class UpdateCheckTests(unittest.TestCase):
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

    def check(self, home, **kwargs):
        # A loaded parallel suite can push a local fetch past the production 3s budget;
        # the timeout itself is not what these tests are about.
        kwargs.setdefault("fetch_timeout", 60.0)
        return update_check.check(self.plugin, home, **kwargs)

    def test_parse_version_ignores_suffix(self):
        self.assertEqual(update_check.parse_version("1.146.1-beta"), (1, 146, 1))
        self.assertIsNone(update_check.parse_version("garbage"))

    def test_same_version_is_current_and_silent(self):
        result = self.check(self.home)
        self.assertEqual(result["status"], "current")
        self.assertEqual(update_check.notice(result), "")

    def test_newer_origin_yields_notice(self):
        write_version(self.origin, "1.3.0-beta")
        result = self.check(self.home)
        self.assertEqual((result["status"], result["installed"], result["latest"]),
                         ("newer", "1.2.0-beta", "1.3.0-beta"))
        self.assertIn("1.2.0-beta → 1.3.0-beta", update_check.notice(result))
        self.assertIn("/axon:project update", update_check.notice(result))

    def test_older_origin_is_not_newer(self):
        write_version(self.origin, "1.1.0")
        self.assertEqual(self.check(self.home)["status"], "current")

    def test_numeric_not_lexical_compare(self):
        # installed = clone working tree 1.9.0; origin 1.10.0. "1.10.0" < "1.9.0" as strings.
        write_version(self.clone, "1.9.0")
        write_version(self.origin, "1.10.0")
        self.assertEqual(self.check(self.home)["status"], "newer")

    def test_cache_skips_second_fetch_within_ttl(self):
        self.check(self.home, now=1000.0)
        write_version(self.origin, "9.0.0")
        result = self.check(self.home, now=1000.0 + 3600)
        self.assertEqual(result["status"], "current")  # cached; "newer" if it refetched
        result = self.check(self.home, now=1000.0 + 86401)
        self.assertEqual(result["status"], "newer")

    def test_unreachable_origin_is_unknown_and_silent(self):
        git(self.clone, "remote", "set-url", "origin", str(self.tmp / "missing"))
        result = self.check(self.home)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(update_check.notice(result), "")

    @unittest.skipIf(os.name == "nt", "POSIX sh transport stub")
    def test_hanging_fetch_times_out_fast_and_silent(self):
        # The "ssh" transport is a stub that never answers; the check must give up at
        # its timeout instead of blocking the session start.
        git(self.clone, "remote", "set-url", "origin", "ssh://example.invalid/axon.git")
        os.environ["GIT_SSH_COMMAND"] = "sh -c 'sleep 30' --"
        self.addCleanup(os.environ.pop, "GIT_SSH_COMMAND", None)
        started = time.monotonic()
        result = update_check.check(self.plugin, self.home, fetch_timeout=1.0)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(update_check.notice(result), "")

    def test_failed_fetch_retries_after_short_ttl(self):
        # An offline first session must not silence the notice for a whole day.
        good = git(self.clone, "remote", "get-url", "origin")
        git(self.clone, "remote", "set-url", "origin", str(self.tmp / "missing"))
        self.assertEqual(self.check(self.home, now=1000.0)["status"], "unknown")
        git(self.clone, "remote", "set-url", "origin", good)
        write_version(self.origin, "9.0.0")
        self.assertEqual(self.check(self.home, now=1000.0 + 7200)["status"], "newer")

    def test_failed_fetch_keeps_last_known_latest(self):
        write_version(self.origin, "9.0.0")
        self.assertEqual(self.check(self.home, now=1000.0)["status"], "newer")
        git(self.clone, "remote", "set-url", "origin", str(self.tmp / "missing"))
        self.assertEqual(self.check(self.home, now=1000.0 + 86401)["status"], "newer")

    def test_cache_only_never_fetches_and_reads_stale_cache(self):
        self.check(self.home, now=1000.0)
        write_version(self.origin, "9.0.0")
        cache = update_check.cache_path(self.home)
        cache.write_text(json.dumps({"checkedAt": 1000.0, "latest": "9.0.0",
                                     "branch": "main"}), encoding="utf-8")
        result = self.check(self.home, now=1000.0 + 10 * 86400, fetch=False)
        self.assertEqual(result["status"], "newer")
        # No fetch happened: the cache stamp is untouched.
        self.assertEqual(json.loads(cache.read_text(encoding="utf-8"))["checkedAt"], 1000.0)

    def test_cache_only_without_cache_is_unknown(self):
        write_version(self.origin, "9.0.0")
        self.assertEqual(self.check(self.home, fetch=False)["status"], "unknown")

    def test_branch_switch_invalidates_cache(self):
        self.check(self.home, now=1000.0)
        git(self.origin, "checkout", "-q", "-b", "next")
        write_version(self.origin, "9.0.0")
        git(self.clone, "fetch", "-q", "origin")
        git(self.clone, "checkout", "-q", "-b", "next", "origin/next")
        write_version(self.origin, "9.1.0")
        self.assertEqual(self.check(self.home, now=1000.0 + 60)["latest"], "9.1.0")

    def test_corrupt_cache_and_config_stay_silent(self):
        update_check.cache_path(self.home).write_text("{not json", encoding="utf-8")
        self.assertEqual(self.check(self.home)["status"], "current")
        source_home.config_path(self.home).write_text("[1, 2", encoding="utf-8")
        result = self.check(self.home)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(update_check.notice(result), "")

    def test_no_source_record_is_unknown(self):
        result = self.check(str(self.tmp / "empty-home"))
        self.assertEqual(result["status"], "unknown")

    def test_global_opt_out_disables(self):
        cfg = source_home.config_path(self.home)
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["updateCheck"] = {"enabled": False}
        cfg.write_text(json.dumps(data), encoding="utf-8")
        write_version(self.origin, "9.0.0")
        self.assertEqual(self.check(self.home)["status"], "disabled")


if __name__ == "__main__":
    unittest.main()
