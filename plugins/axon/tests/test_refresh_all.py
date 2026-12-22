"""Tests for refresh_all.py registry-aware refresh (--all-registered / --prune)."""

import importlib.util
import os
import pathlib
import shutil
import sys
import tempfile
import unittest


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
refresh_all = load("refresh_all")


class RefreshRegisteredTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.common = str(self.tmp / ".axon")
        self._saved = (
            refresh_all.install_cursor.install,
            refresh_all.install_antigravity.install_global,
            refresh_all.refresh_marketplace_host,
        )

    def tearDown(self):
        (
            refresh_all.install_cursor.install,
            refresh_all.install_antigravity.install_global,
            refresh_all.refresh_marketplace_host,
        ) = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dispatch_per_host(self):
        proj = self.tmp / "repoC"
        proj.mkdir()
        reg.record_install("cursor", "project", proj, self.common)
        reg.record_install("antigravity", "global", self.tmp / "wf", self.common)
        reg.record_install("codex", "global", "(global)", self.common)

        seen = {"cursor_project": 0, "antigravity_global": 0, "marketplace": []}
        refresh_all.install_cursor.install = (
            lambda t, r, c=None: seen.__setitem__("cursor_project", seen["cursor_project"] + 1)
        )
        refresh_all.install_antigravity.install_global = (
            lambda r, c=None: seen.__setitem__("antigravity_global", seen["antigravity_global"] + 1)
        )
        refresh_all.refresh_marketplace_host = (
            lambda host, *a, **k: (seen["marketplace"].append(host) or "reload note")
        )

        reminders = refresh_all.refresh_registered(self.tmp, common_root=self.common)

        self.assertEqual(seen["cursor_project"], 1)
        self.assertEqual(seen["antigravity_global"], 1)
        self.assertEqual(seen["marketplace"], ["codex"])
        self.assertEqual(len(reminders), 1)
        self.assertIn("codex", reminders[0])

    def test_failing_target_does_not_abort_the_rest(self):
        proj = self.tmp / "repoBad"
        proj.mkdir()
        reg.record_install("cursor", "project", proj, self.common)      # this one raises
        reg.record_install("antigravity", "global", self.tmp / "wf", self.common)  # must still run

        def boom(*a, **k):
            raise RuntimeError("not a git repo")

        touched = []
        refresh_all.install_cursor.install = boom
        refresh_all.install_antigravity.install_global = (
            lambda r, c=None: touched.append("antigravity")
        )

        reminders = refresh_all.refresh_registered(self.tmp, common_root=self.common)

        self.assertEqual(touched, ["antigravity"])                     # later target still refreshed
        self.assertTrue(any("refresh failed" in r and "cursor" in r for r in reminders))

    def test_failed_marketplace_refresh_is_recorded(self):
        reg.record_install("codex", "global", "(global)", self.common)

        def boom(*args, **kwargs):
            raise RuntimeError("codex marketplace refresh failed (exit 7)")

        refresh_all.refresh_marketplace_host = boom
        reminders = refresh_all.refresh_registered(self.tmp, common_root=self.common)

        self.assertTrue(
            any("codex" in reminder and "refresh failed" in reminder for reminder in reminders)
        )

    def test_unknown_host_reported_not_silently_skipped(self):
        # A partially-corrupt entry that still survives load_registry's dict filter.
        reg._write(
            [{"host": "emacs", "scope": "project", "path": str(self.tmp), "installedAt": "x"}],
            self.common,
        )
        reminders = refresh_all.refresh_registered(self.tmp, common_root=self.common)
        self.assertTrue(any("unknown host" in r for r in reminders))

    def test_prune_first_removes_stale_before_refresh(self):
        gone = self.tmp / "gone"
        gone.mkdir()
        reg.record_install("cursor", "project", gone, self.common)
        shutil.rmtree(gone)

        touched = []
        refresh_all.install_cursor.install = lambda t, r, c=None: touched.append(t)

        reminders = refresh_all.refresh_registered(
            self.tmp, common_root=self.common, prune_first=True
        )
        self.assertEqual(touched, [])          # stale target pruned, never refreshed
        self.assertEqual(reminders, [])
        self.assertEqual(reg.load_registry(self.common), [])

    def test_refresh_records_the_source_home_for_marketplace_only_machines(self):
        # claude/codex/copilot never reach record_install on the refresh path, so
        # without the explicit call in refresh_registered a marketplace-only
        # machine never heals a moved repo.
        #
        # Same environment gate, and for the same reason, as
        # test_record_install_also_records_the_source_home in
        # test_install_registry.py: from a runtime mirror there is no source home
        # to record, so this case would go hard red there. Gate on the environment
        # fact, never on resolve_source_home() itself.
        from axon_state import paths
        if paths.git_common_dir(ROOT) is None:
            self.skipTest("not running from the AXON source checkout")

        refresh_all.refresh_marketplace_host = lambda host, *a, **k: "reload note"
        previous = os.environ.get("AXON_KIT_HOME")
        # Set the home BEFORE record_install -- that call records the source home
        # too, and outside the sandbox it would write to the real ~/.axon.
        os.environ["AXON_KIT_HOME"] = str(self.tmp / "kit")
        try:
            reg.record_install("claude", "global", "(global)", self.common)
            source_home.config_path().unlink(missing_ok=True)

            refresh_all.refresh_registered(ROOT, common_root=self.common)

            self.assertIsNotNone(source_home.load_source_home())
        finally:
            if previous is None:
                os.environ.pop("AXON_KIT_HOME", None)
            else:
                os.environ["AXON_KIT_HOME"] = previous


class RefreshAllHostCoverageTests(unittest.TestCase):
    def test_gemini_is_imported_and_registered_as_adapter(self):
        self.assertTrue(hasattr(refresh_all, "install_gemini"))
        self.assertIn("gemini", refresh_all.ADAPTER_MODULES)
        self.assertIs(refresh_all.ADAPTER_MODULES["gemini"], refresh_all.install_gemini)

    def test_marketplace_hosts_include_copilot_not_adapters(self):
        self.assertIn("copilot", refresh_all.MARKETPLACE_HOSTS)
        self.assertIn("claude", refresh_all.MARKETPLACE_HOSTS)
        # Adapter hosts must never be treated as marketplace hosts.
        for adapter in ("cursor", "antigravity", "gemini"):
            self.assertNotIn(adapter, refresh_all.MARKETPLACE_HOSTS)

    def test_registered_gemini_dispatches_to_gemini_installer(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        try:
            common = str(tmp / ".axon")
            reg.record_install("gemini", "global", "(global)", common)
            saved = refresh_all.install_gemini.install_global
            seen = []
            refresh_all.install_gemini.install_global = (
                lambda r, c=None: seen.append("gemini")
            )
            try:
                refresh_all.refresh_registered(tmp, common_root=common)
            finally:
                refresh_all.install_gemini.install_global = saved
            self.assertEqual(seen, ["gemini"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_registered_gemini_project_refreshes_repo_root(self):
        # A project-scope entry records the repo root; refresh must re-install into
        # that root (not a nested commands dir).
        tmp = pathlib.Path(tempfile.mkdtemp())
        try:
            common = str(tmp / ".axon")
            proj = tmp / "repoG"
            proj.mkdir()
            reg.record_install("gemini", "project", proj, common)
            saved = refresh_all.install_gemini.install
            seen = []
            refresh_all.install_gemini.install = (
                lambda t, r, c=None: seen.append(pathlib.Path(t))
            )
            try:
                refresh_all.refresh_registered(tmp, common_root=common)
            finally:
                refresh_all.install_gemini.install = saved
            self.assertEqual([p.resolve() for p in seen], [proj.resolve()])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
