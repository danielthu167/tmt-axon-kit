"""Tests for the machine-local install registry (~/.axon/installs.json)."""

import importlib.util
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
import unittest.mock


ROOT = pathlib.Path(__file__).parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from axon_state import source_home


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


reg = load("install_registry")


class InstallRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.common = str(pathlib.Path(self.tmp) / ".axon")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_path_honors_axon_common_home_and_explicit_root(self):
        os.environ["AXON_COMMON_HOME"] = self.common
        try:
            self.assertEqual(
                reg.resolve_registry_path(),
                pathlib.Path(self.common) / "installs.json",
            )
        finally:
            del os.environ["AXON_COMMON_HOME"]
        # explicit common_root beats the env var
        self.assertEqual(
            reg.resolve_registry_path("/x/y"), pathlib.Path("/x/y") / "installs.json"
        )

    def test_missing_file_loads_empty(self):
        self.assertEqual(reg.load_registry(self.common), [])

    def test_corrupt_file_loads_empty(self):
        p = reg.resolve_registry_path(self.common)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{not json", encoding="utf-8")
        self.assertEqual(reg.load_registry(self.common), [])

    def test_record_upserts_and_dedupes(self):
        proj = pathlib.Path(self.tmp) / "repoA"
        proj.mkdir()
        reg.record_install("cursor", "project", proj, self.common)
        reg.record_install("cursor", "project", proj, self.common)  # same (host,path)
        entries = reg.load_registry(self.common)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["host"], "cursor")
        self.assertEqual(entries[0]["scope"], "project")
        self.assertEqual(entries[0]["path"], str(proj.resolve()))
        self.assertIn("installedAt", entries[0])

    def test_record_keeps_distinct_hosts_and_paths(self):
        proj = pathlib.Path(self.tmp) / "repoA"
        proj.mkdir()
        reg.record_install("cursor", "project", proj, self.common)
        reg.record_install("antigravity", "project", proj, self.common)
        reg.record_install("claude", "global", "(global)", self.common)
        self.assertEqual(len(reg.load_registry(self.common)), 3)

    def test_record_rejects_unknown_host_or_scope(self):
        with self.assertRaises(ValueError):
            reg.record_install("emacs", "global", self.tmp, self.common)
        with self.assertRaises(ValueError):
            reg.record_install("cursor", "everywhere", self.tmp, self.common)

    def test_prune_drops_missing_project_paths_keeps_global(self):
        gone = pathlib.Path(self.tmp) / "gone"
        gone.mkdir()
        reg.record_install("antigravity", "project", gone, self.common)
        reg.record_install("claude", "global", "(global)", self.common)
        shutil.rmtree(gone)
        removed = reg.prune(self.common)
        hosts_left = {e["host"] for e in reg.load_registry(self.common)}
        self.assertEqual(hosts_left, {"claude"})  # global kept
        self.assertEqual([e["host"] for e in removed], ["antigravity"])


class InstallerWiringTests(unittest.TestCase):
    """The adapter installers must record their target in the registry."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.common = str(self.tmp / ".axon")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cursor_global_install_records_target(self):
        install_cursor = load("install_cursor")
        # install_global also merges the shell hook into Cursor's user-level
        # hooks.json; keep that write inside this test's own directory.
        hooks_home = self.tmp / "cursor-home"
        previous = os.environ.get("CURSOR_HOOKS_HOME")
        os.environ["CURSOR_HOOKS_HOME"] = str(hooks_home)
        try:
            install_cursor.install_global(
                ROOT,
                common_root=self.common,
                commands_root=str(self.tmp / "cursor-cmds"),
            )
        finally:
            if previous is None:
                del os.environ["CURSOR_HOOKS_HOME"]
            else:
                os.environ["CURSOR_HOOKS_HOME"] = previous
        entries = reg.load_registry(self.common)
        self.assertTrue(any(e["host"] == "cursor" and e["scope"] == "global" for e in entries))
        self.assertTrue((hooks_home / "hooks.json").is_file())

    def test_antigravity_global_install_records_target(self):
        install_antigravity = load("install_antigravity")
        install_antigravity.install_global(
            ROOT,
            common_root=self.common,
            workflows_root=str(self.tmp / "ag-wf"),
            gemini_path=str(self.tmp / "GEMINI.md"),
        )
        entries = reg.load_registry(self.common)
        self.assertTrue(
            any(e["host"] == "antigravity" and e["scope"] == "global" for e in entries)
        )

    def _wizard_runtime(self, iw, *, cli_present=True):
        import types
        return iw.Runtime(
            input=lambda *a: "y",
            print=lambda *a, **k: None,
            run=lambda *a, **k: types.SimpleNamespace(returncode=0),
            which=lambda b: ("/usr/bin/" + b) if cli_present else None,
        )

    def _wizard_args(self, host, **over):
        import argparse
        base = dict(host=host, yes=True, dry_run=False, common_root=self.common)
        base.update(over)
        return argparse.Namespace(**base)

    def test_marketplace_success_records_global(self):
        iw = load("install_wizard")
        code = iw.dispatch_plugin_host(self._wizard_args("claude"), self._wizard_runtime(iw))
        self.assertEqual(code, 0)
        self.assertTrue(
            any(e["host"] == "claude" and e["scope"] == "global"
                for e in reg.load_registry(self.common))
        )

    def test_marketplace_dry_run_does_not_record(self):
        iw = load("install_wizard")
        iw.dispatch_plugin_host(self._wizard_args("codex", dry_run=True), self._wizard_runtime(iw))
        self.assertEqual(reg.load_registry(self.common), [])

    def test_marketplace_missing_cli_does_not_record(self):
        iw = load("install_wizard")
        iw.dispatch_plugin_host(
            self._wizard_args("copilot"), self._wizard_runtime(iw, cli_present=False)
        )
        self.assertEqual(reg.load_registry(self.common), [])


class SourceHomeOnInstallTests(unittest.TestCase):
    def setUp(self):
        # The source home always lands in the READER's home, so isolation is by
        # env, not by the `common_root` argument. Without this the case would
        # write into the developer's real ~/.axon/config.json.
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = str(pathlib.Path(self.tmp.name) / "home")
        previous = os.environ.get("AXON_KIT_HOME")
        os.environ["AXON_KIT_HOME"] = self.home

        def restore():
            if previous is None:
                os.environ.pop("AXON_KIT_HOME", None)
            else:
                os.environ["AXON_KIT_HOME"] = previous

        self.addCleanup(restore)

    def test_record_install_also_records_the_source_home(self):
        # This case only means anything when the suite runs from the SOURCE
        # checkout; from a runtime mirror (`~/.axon/<host>/axon`) there is no
        # source home to find. Gate on that ENVIRONMENT FACT, never on
        # `resolve_source_home()` itself: asking the function under test whether
        # to run the test makes the test skip green on exactly the bug it
        # exists to catch. Concretely -- an implementer who writes
        # `_plugin_root()` as `parents[1]` instead of `parents[2]` resolves
        # `package="plugins/axon/scripts"`, fails the manifest guard, and gets
        # `None`; a SUT-based guard then skips instead of failing. That default
        # zero-arg path is the ONLY one production uses (`record_install` and
        # `refresh_registered` both call the recorder with no `plugin_root`),
        # and every other case passes `plugin_root=` explicitly -- so this case
        # is its sole coverage and must not be skippable by it.
        from axon_state import paths
        if paths.git_common_dir(
                pathlib.Path(reg.__file__).resolve().parents[1]) is None:
            self.skipTest("not running from the AXON source checkout")

        reg.record_install("claude", "global", "(global)", self.home)

        stored = source_home.load_source_home()
        self.assertIsNotNone(stored)
        self.assertTrue(pathlib.Path(stored["root"], "plugins", "axon").is_dir())
        self.assertEqual(stored["package"], "plugins/axon")

    def test_install_entry_is_written_even_if_source_home_cannot_be(self):
        with unittest.mock.patch.object(
                reg.source_home, "record_source_home",
                side_effect=OSError("read-only home")):
            reg.record_install("claude", "global", "(global)", self.home)

        self.assertEqual(
            [e["host"] for e in reg.load_registry(self.home)], ["claude"])


if __name__ == "__main__":
    unittest.main()
