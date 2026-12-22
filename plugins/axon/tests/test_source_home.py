"""TASK-233: the plugin source home is a durable machine-local fact."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from axon_state import source_home

# Hermetic git: this file git-inits repos and commits, but does NOT import
# `task_state_test_helpers`, which is the only thing in this suite that neutralises the
# developer's global/system git config. Without these lines a machine with
# `commit.gpgsign=true` or a global `core.hooksPath` fails `git commit` under `check=True`
# -- and because run_tests.py shards per test, whether some other file in the same worker
# already imported the helper is nondeterministic, so the failure comes and goes.
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_SYSTEM"] = os.devnull
os.environ.setdefault("GIT_AUTHOR_NAME", "axon-test")
os.environ.setdefault("GIT_AUTHOR_EMAIL", "axon@test.local")
os.environ.setdefault("GIT_COMMITTER_NAME", "axon-test")
os.environ.setdefault("GIT_COMMITTER_EMAIL", "axon@test.local")


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


def make_repo(root: pathlib.Path) -> pathlib.Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    plugin = root / "plugins" / "axon" / "scripts" / "axon_state"
    plugin.mkdir(parents=True)
    manifest = root / "plugins" / "axon" / ".claude-plugin"
    manifest.mkdir(parents=True)
    (manifest / "plugin.json").write_text(
        json.dumps({"name": "axon", "version": "0.0.0-test"}), encoding="utf-8")
    (root / "README.md").write_text("x", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    return root / "plugins" / "axon"


class ResolveTests(unittest.TestCase):
    def test_resolves_repo_root_package_and_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve() / "src"
            plugin = make_repo(root)
            git(root, "remote", "add", "origin",
                "https://gitlab.com/acme/axon-kit.git")

            resolved = source_home.resolve_source_home(plugin_root=plugin)

            self.assertEqual(resolved["root"], str(root))
            self.assertEqual(resolved["package"], "plugins/axon")
            self.assertEqual(resolved["url"],
                             "https://gitlab.com/acme/axon-kit.git")

    def test_linked_worktree_outside_the_repo_resolves_to_main_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve() / "src"
            make_repo(root)
            linked = pathlib.Path(tmp).resolve() / "wt"
            git(root, "worktree", "add", "-q", str(linked), "-b", "side")

            resolved = source_home.resolve_source_home(
                plugin_root=linked / "plugins" / "axon")

            self.assertEqual(resolved["root"], str(root))
            # The bug this locks: computing `package` against the MAIN root while
            # standing in a worktree either raises (worktree outside the repo,
            # silently recording nothing) or yields ".worktrees/TASK-N/plugins/axon".
            self.assertEqual(resolved["package"], "plugins/axon")

    def test_linked_worktree_inside_the_repo_resolves_to_main_worktree(self):
        # This repo's real layout: `git worktree add .worktrees/TASK-N`. Here
        # `relative_to(main_root)` does NOT raise -- it quietly returns the wrong
        # package -- so this case is the one that reaches disk.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve() / "src"
            make_repo(root)
            linked = root / ".worktrees" / "TASK-1"
            git(root, "worktree", "add", "-q", str(linked), "-b", "side")

            resolved = source_home.resolve_source_home(
                plugin_root=linked / "plugins" / "axon")

            self.assertEqual(resolved["root"], str(root))
            self.assertEqual(resolved["package"], "plugins/axon")

    def test_runtime_mirror_inside_an_unrelated_repo_resolves_to_none(self):
        # `~/.axon/<host>/axon` copied under some other checkout must not make
        # that stranger AXON's source home.
        with tempfile.TemporaryDirectory() as tmp:
            stranger = pathlib.Path(tmp).resolve() / "other"
            stranger.mkdir(parents=True)
            git(stranger, "init", "-q")
            mirror = stranger / "axon-mirror" / "plugins" / "axon"
            mirror.mkdir(parents=True)

            self.assertIsNone(source_home.resolve_source_home(plugin_root=mirror))

    def test_non_git_directory_resolves_to_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugin = pathlib.Path(tmp).resolve() / "plugins" / "axon"
            plugin.mkdir(parents=True)

            self.assertIsNone(source_home.resolve_source_home(plugin_root=plugin))

    def test_url_credentials_are_stripped(self):
        self.assertEqual(
            source_home.redact_url("https://user:token@gitlab.com/a/b.git"),
            "https://gitlab.com/a/b.git")
        self.assertEqual(source_home.redact_url("git@gitlab.com:a/b.git"),
                         "git@gitlab.com:a/b.git")
        # ssh:// with userinfo -- a urllib.parse-based implementation handles this
        # one but mangles the scp form above; the pair is what separates them.
        self.assertEqual(
            source_home.redact_url("ssh://user:pass@gitlab.com/a/b.git"),
            "ssh://gitlab.com/a/b.git")
        # Bare username, no colon: `_USERINFO` is `[^/@]*@`, so this is stripped
        # too. That is the intended, deliberately over-eager behaviour -- a
        # username can itself be a token on some forges, and the URL is only
        # ever used to identify the checkout, never to clone from. Pin it, so a
        # later "tighten the regex to require a colon" edit has to argue with a
        # red test instead of silently persisting a credential.
        self.assertEqual(source_home.redact_url("https://user@gitlab.com/a/b.git"),
                         "https://gitlab.com/a/b.git")


class RecordAndLoadTests(unittest.TestCase):
    def test_record_then_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            root = pathlib.Path(tmp).resolve() / "src"
            plugin = make_repo(root)

            recorded = source_home.record_source_home(
                plugin_root=plugin, common_root=str(home))
            loaded = source_home.load_source_home(common_root=str(home))

            self.assertEqual(recorded["root"], str(root))
            self.assertEqual(loaded["root"], str(root))
            self.assertTrue(loaded["present"])
            self.assertIn("recordedAt", loaded)

    def test_load_reports_absent_when_root_is_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            path = source_home.config_path(common_root=str(home))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "pluginSourceRoot": str(pathlib.Path(tmp) / "gone"),
                "pluginSourcePackage": "plugins/axon",
                "pluginSourceUrl": None,
                "pluginSourceRecordedAt": "2026-09-20T00:00:00+07:00",
            }), encoding="utf-8")

            loaded = source_home.load_source_home(common_root=str(home))

            self.assertFalse(loaded["present"])

    def test_load_returns_none_when_never_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(source_home.load_source_home(
                common_root=str(pathlib.Path(tmp) / "home")))

    def test_record_preserves_unrelated_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            path = source_home.config_path(common_root=str(home))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"improve": True,
                                        "schemaVersion": 1}), encoding="utf-8")
            root = pathlib.Path(tmp).resolve() / "src"
            plugin = make_repo(root)

            source_home.record_source_home(plugin_root=plugin,
                                           common_root=str(home))

            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertIs(stored["improve"], True)
            self.assertEqual(stored["pluginSourceRoot"], str(root))

    def test_record_survives_a_corrupt_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            path = source_home.config_path(common_root=str(home))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{not json", encoding="utf-8")
            root = pathlib.Path(tmp).resolve() / "src"
            plugin = make_repo(root)

            recorded = source_home.record_source_home(plugin_root=plugin,
                                                      common_root=str(home))

            self.assertEqual(recorded["root"], str(root))
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8"))["pluginSourceRoot"],
                str(root))

    def test_env_home_is_used_when_no_common_root_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "envhome"
            previous = os.environ.get("AXON_KIT_HOME")
            os.environ["AXON_KIT_HOME"] = str(home)
            try:
                self.assertEqual(source_home.config_path(),
                                 home / "config.json")
            finally:
                if previous is None:
                    os.environ.pop("AXON_KIT_HOME")
                else:
                    os.environ["AXON_KIT_HOME"] = previous


CLI = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py")


def run_cli(repo, home, *args):
    env = dict(os.environ)
    env["AXON_KIT_HOME"] = str(home)
    return subprocess.run(
        [sys.executable, str(CLI), "--repo", str(repo), *args],
        capture_output=True, text=True, env=env)


class TempAppMixin:
    """Temp app repo + isolated AXON home. A mixin, NOT a TestCase: subclassing a
    TestCase here would re-run the parent's cases in every child class."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name) / "home"
        self.app = pathlib.Path(self.tmp.name).resolve() / "app"
        self.app.mkdir(parents=True)
        git(self.app, "init", "-q")
        git(self.app, "config", "user.email", "t@example.com")
        git(self.app, "config", "user.name", "t")
        (self.app / "README.md").write_text("x", encoding="utf-8")
        git(self.app, "add", "-A")
        git(self.app, "commit", "-qm", "init")


class SourceCommandTests(TempAppMixin, unittest.TestCase):
    def test_source_reports_not_recorded(self):
        result = run_cli(self.app, self.home, "source", "--json")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(json.loads(result.stdout)["pluginSource"])

    def test_source_reports_the_recorded_home(self):
        src = pathlib.Path(self.tmp.name).resolve() / "src"
        plugin = make_repo(src)
        source_home.record_source_home(plugin_root=plugin,
                                       common_root=str(self.home))

        result = run_cli(self.app, self.home, "source", "--json")

        payload = json.loads(result.stdout)["pluginSource"]
        self.assertEqual(payload["root"], str(src))
        self.assertTrue(payload["present"])

    def test_source_text_output_names_the_root(self):
        src = pathlib.Path(self.tmp.name).resolve() / "src"
        plugin = make_repo(src)
        source_home.record_source_home(plugin_root=plugin,
                                       common_root=str(self.home))

        result = run_cli(self.app, self.home, "source")

        self.assertIn(str(src), result.stdout)


class DoctorSourceTests(TempAppMixin, unittest.TestCase):
    def _init(self):
        # `init` takes only --base-branch/--sync/--remote (verified with
        # `init --help`); the parser is strict, so a made-up flag exits 2 and
        # leaves the workspace uninitialised. Assert the exit code -- otherwise
        # every doctor case below silently tests the `missing_state` early
        # return instead of the healthy path, and passes while doing it.
        result = run_cli(self.app, self.home, "init", "--base-branch", "main")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(run_cli(self.app, self.home, "doctor").stdout)
        self.assertNotIn("missing_state", [i["code"] for i in payload["issues"]])

    def test_doctor_warns_when_the_source_home_is_unknown(self):
        self._init()

        payload = json.loads(run_cli(self.app, self.home, "doctor").stdout)

        self.assertIsNone(payload["pluginSource"])
        self.assertIn("plugin_source_unknown",
                      [i["code"] for i in payload["issues"]])

    def test_doctor_warns_when_the_recorded_root_is_gone(self):
        self._init()
        path = source_home.config_path(common_root=str(self.home))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "pluginSourceRoot": str(pathlib.Path(self.tmp.name) / "gone"),
        }), encoding="utf-8")

        payload = json.loads(run_cli(self.app, self.home, "doctor").stdout)

        self.assertFalse(payload["pluginSource"]["present"])
        self.assertIn("plugin_source_missing",
                      [i["code"] for i in payload["issues"]])

    def test_doctor_is_clean_when_the_source_home_is_present(self):
        self._init()
        src = pathlib.Path(self.tmp.name).resolve() / "src"
        plugin = make_repo(src)
        source_home.record_source_home(plugin_root=plugin,
                                       common_root=str(self.home))

        payload = json.loads(run_cli(self.app, self.home, "doctor").stdout)

        # Assert the positive fact, not only the absence of two codes: an
        # absence-only assertion is green on a revision with no implementation
        # at all.
        self.assertEqual(payload["pluginSource"]["root"], str(src))
        self.assertTrue(payload["pluginSource"]["present"])
        codes = [i["code"] for i in payload["issues"]]
        self.assertNotIn("plugin_source_unknown", codes)
        self.assertNotIn("plugin_source_missing", codes)


if __name__ == "__main__":
    unittest.main()
