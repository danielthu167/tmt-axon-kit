"""Tests for the machine-local workspace registry (~/.axon/registry.json)."""

import importlib.util
import os
import pathlib
import shutil
import sys
import tempfile
import unittest


ROOT = pathlib.Path(__file__).parents[1]
SCRIPTS = ROOT / "scripts"
TESTS_DIR = pathlib.Path(__file__).parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


reg = load("workspace_registry")


class WorkspaceRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.common = str(pathlib.Path(self.tmp) / ".axon")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_path_honors_axon_kit_home_and_explicit_root(self):
        prev = os.environ.get("AXON_KIT_HOME")
        os.environ["AXON_KIT_HOME"] = self.common
        try:
            self.assertEqual(
                reg.resolve_registry_path(),
                pathlib.Path(self.common) / "registry.json",
            )
        finally:
            if prev is None:
                os.environ.pop("AXON_KIT_HOME", None)
            else:
                os.environ["AXON_KIT_HOME"] = prev
        self.assertEqual(
            reg.resolve_registry_path("/x/y"), pathlib.Path("/x/y") / "registry.json"
        )

    def test_axon_kit_home_env_is_restored_after_path_resolution_test(self):
        import task_state_test_helpers

        before = os.environ.get("AXON_KIT_HOME")
        self.test_path_honors_axon_kit_home_and_explicit_root()
        after = os.environ.get("AXON_KIT_HOME")
        self.assertEqual(before, after)
        self.assertEqual(after, task_state_test_helpers._AXON_HOME)

    def test_missing_file_loads_empty(self):
        self.assertEqual(reg.load_registry(self.common), [])

    def test_corrupt_file_loads_empty(self):
        p = reg.resolve_registry_path(self.common)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{not json", encoding="utf-8")
        self.assertEqual(reg.load_registry(self.common), [])

    def test_record_upserts_and_dedupes_by_control_root(self):
        repo = pathlib.Path(self.tmp) / "repoA"
        repo.mkdir()
        reg.record_workspace(repo, repo, "main", self.common)
        reg.record_workspace(repo, repo, "main", self.common)
        entries = reg.load_registry(self.common)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["controlRoot"], str(repo.resolve()))
        self.assertEqual(entries[0]["defaultBranch"], "main")
        self.assertIn("lastSeen", entries[0])

    def test_record_keeps_distinct_control_roots(self):
        a = pathlib.Path(self.tmp) / "repoA"
        b = pathlib.Path(self.tmp) / "repoB"
        a.mkdir()
        b.mkdir()
        reg.record_workspace(a, a, "main", self.common)
        reg.record_workspace(b, b, "trunk", self.common)
        self.assertEqual(len(reg.load_registry(self.common)), 2)

    def test_live_entries_filters_missing_control_roots(self):
        gone = pathlib.Path(self.tmp) / "gone"
        stays = pathlib.Path(self.tmp) / "stays"
        gone.mkdir()
        stays.mkdir()
        reg.record_workspace(gone, gone, "main", self.common)
        reg.record_workspace(stays, stays, "main", self.common)
        shutil.rmtree(gone)
        live = reg.live_entries(self.common)
        self.assertEqual([e["controlRoot"] for e in live], [str(stays.resolve())])
        # lazy-prune: the stale entry is still on disk, not deleted
        self.assertEqual(len(reg.load_registry(self.common)), 2)


if __name__ == "__main__":
    unittest.main()
