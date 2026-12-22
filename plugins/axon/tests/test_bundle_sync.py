"""Tests for the shared bundle-sync helper (hash-check skip-copy)."""

import errno
import importlib.util
import json
import multiprocessing
import os
import pathlib
import shutil
import stat
import tempfile
import time
import types
import unittest
from unittest import mock


ROOT = pathlib.Path(__file__).parents[1]
SCRIPTS = ROOT / "scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def hold_bundle_lock(script: str, lock: str, acquired, release) -> None:
    module = load(pathlib.Path(script).stem)
    with module._bundle_lock(pathlib.Path(lock)):
        acquired.set()
        release.wait(10)


def refresh_bundle_worker(
    script: str,
    plugin_root: str,
    bundle: str,
    start,
    results,
) -> None:
    module = load(pathlib.Path(script).stem)
    start.wait(10)
    try:
        copied = module.refresh_common_bundle(
            pathlib.Path(plugin_root),
            pathlib.Path(bundle),
            ("skills",),
            (),
        )
    except BaseException as exc:  # pragma: no cover - parent asserts serialized error text
        results.put(("error", f"{type(exc).__name__}: {exc}"))
    else:
        results.put(("ok", copied))


def mock_junction_paths(*junctions: pathlib.Path):
    """Model Windows junction metadata while running the tests on any host."""
    junction_set = set(junctions)
    real_is_junction = getattr(pathlib.Path, "is_junction", None)

    def is_junction(path: pathlib.Path) -> bool:
        if path in junction_set:
            return True
        if real_is_junction is None:
            return False
        return real_is_junction(path)

    return mock.patch.object(
        pathlib.Path,
        "is_junction",
        is_junction,
        create=True,
    )


def mock_reparse_paths(*reparse_paths: pathlib.Path):
    """Expose Windows st_file_attributes on selected paths on non-Windows hosts."""
    reparse_set = set(reparse_paths)
    real_lstat = pathlib.Path.lstat

    def lstat(path: pathlib.Path, *args, **kwargs):
        result = real_lstat(path, *args, **kwargs)
        if path not in reparse_set:
            return result
        return types.SimpleNamespace(
            st_mode=result.st_mode,
            st_file_attributes=(
                getattr(result, "st_file_attributes", 0) | 0x400
            ),
        )

    return mock.patch.object(pathlib.Path, "lstat", lstat)


class ComputeSourceHashTests(unittest.TestCase):
    def test_default_runtime_bundle_includes_platform_guidance(self):
        bundle_sync = load("bundle_sync")
        self.assertIn("platforms", bundle_sync.DEFAULT_RUNTIME_DIRS)

    def test_default_runtime_bundle_includes_hooks(self):
        bundle_sync = load("bundle_sync")
        self.assertIn("hooks", bundle_sync.DEFAULT_RUNTIME_DIRS)

    def test_default_manifest_bundle_includes_copilot_metadata(self):
        bundle_sync = load("bundle_sync")
        self.assertIn(".copilot-plugin", bundle_sync.DEFAULT_MANIFEST_DIRS)

    def test_hash_stable_for_identical_content(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / "skills").mkdir()
            (root / "skills" / "a.md").write_text("hello", encoding="utf-8")

            first = bundle_sync.compute_source_hash(root, ("skills",), ())
            second = bundle_sync.compute_source_hash(root, ("skills",), ())
            self.assertEqual(first, second)

    def test_hash_changes_when_content_changes(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / "skills").mkdir()
            (root / "skills" / "a.md").write_text("hello", encoding="utf-8")
            before = bundle_sync.compute_source_hash(root, ("skills",), ())

            (root / "skills" / "a.md").write_text("changed", encoding="utf-8")
            after = bundle_sync.compute_source_hash(root, ("skills",), ())
            self.assertNotEqual(before, after)

    def test_hash_ignores_bytecode_written_by_concurrent_imports(self):
        # TASK-441: parallel test workers write `__pycache__` while an installer
        # hashes the source tree, so bytecode must not reach the release hash.
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / "scripts").mkdir()
            (root / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
            before = bundle_sync.compute_source_hash(root, ("scripts",), ())

            (root / "scripts" / "__pycache__").mkdir()
            (root / "scripts" / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"\0")
            (root / "scripts" / "b.pyc").write_bytes(b"\0")
            after = bundle_sync.compute_source_hash(root, ("scripts",), ())
            self.assertEqual(before, after)

    def test_hash_ignores_missing_dirs(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            # No "agents" dir exists — must not raise.
            result = bundle_sync.compute_source_hash(root, ("skills", "agents"), ())
            self.assertIsInstance(result, str)

    def test_hash_rejects_nested_symlink_entries(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            nested = root / "skills" / "nested"
            nested.mkdir(parents=True)
            outside = root / "outside.md"
            outside.write_text("external", encoding="utf-8")
            (nested / "external.md").symlink_to(outside)

            with self.assertRaisesRegex(RuntimeError, "symlink"):
                bundle_sync.compute_source_hash(root, ("skills",), ())

    def test_source_validation_rejects_junction_at_root_and_nested_positions(self):
        bundle_sync = load("bundle_sync")
        for position in ("root", "nested"):
            with (
                self.subTest(position=position),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = pathlib.Path(directory) / "plugin"
                nested = root / "skills" / "nested"
                nested.mkdir(parents=True)
                (nested / "a.md").write_text("hello", encoding="utf-8")
                junction = root if position == "root" else nested

                with mock_junction_paths(junction):
                    with self.assertRaisesRegex(RuntimeError, "junction|reparse"):
                        bundle_sync._validate_release_source(
                            root,
                            ("skills",),
                            (),
                        )

    def test_source_validation_rejects_reparse_at_root_and_nested_positions(self):
        bundle_sync = load("bundle_sync")
        for position in ("root", "nested"):
            with (
                self.subTest(position=position),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = pathlib.Path(directory) / "plugin"
                nested = root / "skills" / "nested"
                nested.mkdir(parents=True)
                (nested / "a.md").write_text("hello", encoding="utf-8")
                reparse_path = root if position == "root" else nested

                with mock_reparse_paths(reparse_path):
                    with self.assertRaisesRegex(RuntimeError, "reparse"):
                        bundle_sync._validate_release_source(
                            root,
                            ("skills",),
                            (),
                        )

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO entries require os.mkfifo")
    def test_hash_rejects_special_entries(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            skills = root / "skills"
            skills.mkdir(parents=True)
            os.mkfifo(skills / "payload.fifo")

            with self.assertRaisesRegex(RuntimeError, "special"):
                bundle_sync.compute_source_hash(root, ("skills",), ())


class RefreshCommonBundleTests(unittest.TestCase):
    @staticmethod
    def operation_id(sequence: int, token: str = "a") -> str:
        return f"{sequence:020d}-123-{token * 32}"

    @staticmethod
    def write_swap_record(
        bundle: pathlib.Path,
        operation_id: str,
        previous_hash: str,
        target_hash: str,
    ) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
        staging = bundle.parent / f".{bundle.name}.refresh-{operation_id}"
        backup = bundle.parent / f".{bundle.name}.backup-{operation_id}"
        transaction = bundle.parent / f".{bundle.name}.swap-{operation_id}.json"
        transaction.write_text(
            json.dumps(
                {
                    "operationId": operation_id,
                    "staging": staging.name,
                    "backup": backup.name,
                    "previousHash": previous_hash,
                    "targetHash": target_hash,
                }
            ),
            encoding="utf-8",
        )
        return staging, backup, transaction

    def test_first_run_copies_bundle(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "skills").mkdir(parents=True)
            (plugin_root / "skills" / "a.md").write_text("hello", encoding="utf-8")
            bundle = root / "bundle" / "axon"

            copied = bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )

            self.assertTrue(copied)
            self.assertTrue((bundle / "skills" / "a.md").is_file())

    def test_refresh_leaves_source_bytecode_out_of_the_bundle(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            cache = plugin_root / "scripts" / "__pycache__"
            cache.mkdir(parents=True)
            (plugin_root / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
            (cache / "a.cpython-312.pyc").write_bytes(b"\0")
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("scripts",), ())

            self.assertTrue((bundle / "scripts" / "a.py").is_file())
            self.assertFalse((bundle / "scripts" / "__pycache__").exists())

    def test_default_bundle_copies_copilot_manifest(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            for name in (
                *bundle_sync.DEFAULT_RUNTIME_DIRS,
                *bundle_sync.DEFAULT_MANIFEST_DIRS,
            ):
                release_root = plugin_root / name
                release_root.mkdir(parents=True)
                (release_root / "payload").write_text(name, encoding="utf-8")
            copilot_manifest = plugin_root / ".copilot-plugin" / "plugin.json"
            copilot_manifest.parent.mkdir(exist_ok=True)
            copilot_manifest.write_text('{"version":"test"}', encoding="utf-8")
            bundle = root / "bundle" / "axon"

            copied = bundle_sync.refresh_common_bundle(plugin_root, bundle)

            self.assertTrue(copied)
            self.assertTrue(
                (bundle / ".copilot-plugin" / "plugin.json").is_file()
            )
            self.assertEqual(
                (bundle / ".copilot-plugin" / "plugin.json").read_text(
                    encoding="utf-8"
                ),
                '{"version":"test"}',
            )

    def test_live_and_backup_hash_validation_rejects_junctions(self):
        bundle_sync = load("bundle_sync")
        for role in ("live", "backup"):
            for position in ("root", "nested"):
                with (
                    self.subTest(role=role, position=position),
                    tempfile.TemporaryDirectory() as directory,
                ):
                    tree = pathlib.Path(directory) / role
                    nested = tree / "skills" / "nested"
                    nested.mkdir(parents=True)
                    (nested / "a.md").write_text("hello", encoding="utf-8")
                    junction = tree if position == "root" else nested

                    with mock_junction_paths(junction):
                        self.assertIsNone(
                            bundle_sync._hash_if_valid(
                                tree,
                                ("skills",),
                                (),
                            )
                        )

    def test_live_and_backup_hash_validation_rejects_reparse_attributes(self):
        bundle_sync = load("bundle_sync")
        for role in ("live", "backup"):
            for position in ("root", "nested"):
                with (
                    self.subTest(role=role, position=position),
                    tempfile.TemporaryDirectory() as directory,
                ):
                    tree = pathlib.Path(directory) / role
                    nested = tree / "skills" / "nested"
                    nested.mkdir(parents=True)
                    (nested / "a.md").write_text("hello", encoding="utf-8")
                    reparse_path = tree if position == "root" else nested

                    with mock_reparse_paths(reparse_path):
                        self.assertIsNone(
                            bundle_sync._hash_if_valid(
                                tree,
                                ("skills",),
                                (),
                            )
                        )

    def test_second_run_skips_when_unchanged(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "skills").mkdir(parents=True)
            (plugin_root / "skills" / "a.md").write_text("hello", encoding="utf-8")
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            copied_again = bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )

            self.assertFalse(copied_again)
            self.assertTrue((bundle / "skills" / "a.md").is_file())

    def test_run_copies_again_when_source_changes(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "skills").mkdir(parents=True)
            (plugin_root / "skills" / "a.md").write_text("hello", encoding="utf-8")
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            (plugin_root / "skills" / "a.md").write_text("changed", encoding="utf-8")
            copied = bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )

            self.assertTrue(copied)
            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"), "changed"
            )

    def test_matching_source_marker_does_not_hide_bundle_damage(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "skills").mkdir(parents=True)
            (plugin_root / "skills" / "a.md").write_text("hello", encoding="utf-8")
            bundle = root / "bundle" / "axon"

            for damage in ("corrupt", "delete"):
                bundle_sync.refresh_common_bundle(
                    plugin_root, bundle, ("skills",), ()
                )
                installed = bundle / "skills" / "a.md"
                if damage == "corrupt":
                    installed.write_text("tampered", encoding="utf-8")
                else:
                    installed.unlink()

                copied = bundle_sync.refresh_common_bundle(
                    plugin_root, bundle, ("skills",), ()
                )

                self.assertTrue(copied, damage)
                self.assertEqual(
                    installed.read_text(encoding="utf-8"),
                    "hello",
                    damage,
                )

    def test_matching_source_marker_does_not_hide_executable_mode_damage(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "scripts").mkdir(parents=True)
            source = plugin_root / "scripts" / "run"
            source.write_text("#!/bin/sh\n", encoding="utf-8")
            source.chmod(0o755)
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("scripts",), ()
            )
            installed = bundle / "scripts" / "run"
            installed.chmod(0o644)

            copied = bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("scripts",), ()
            )

            self.assertTrue(copied)
            self.assertEqual(installed.stat().st_mode & 0o111, 0o111)

    def test_matching_source_marker_repairs_0755_to_0777_file_mode_drift(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "scripts").mkdir(parents=True)
            source = plugin_root / "scripts" / "run"
            source.write_text("#!/bin/sh\n", encoding="utf-8")
            source.chmod(0o755)
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("scripts",), ()
            )
            installed = bundle / "scripts" / "run"
            installed.chmod(0o777)

            copied = bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("scripts",), ()
            )

            self.assertTrue(copied)
            self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o755)

    def test_matching_source_marker_repairs_0644_to_0666_file_mode_drift(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "skills").mkdir(parents=True)
            source = plugin_root / "skills" / "a.md"
            source.write_text("hello", encoding="utf-8")
            source.chmod(0o644)
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )
            installed = bundle / "skills" / "a.md"
            installed.chmod(0o666)

            copied = bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )

            self.assertTrue(copied)
            self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o644)

    def test_matching_source_marker_repairs_directory_mode_drift(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source_dir = plugin_root / "skills"
            source_dir.mkdir(parents=True)
            source_dir.chmod(0o755)
            (source_dir / "a.md").write_text("hello", encoding="utf-8")
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )
            installed_dir = bundle / "skills"
            installed_dir.chmod(0o777)

            copied = bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )

            self.assertTrue(copied)
            self.assertEqual(stat.S_IMODE(installed_dir.stat().st_mode), 0o755)

    def test_matching_source_marker_does_not_hide_symlink_type_damage(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "skills").mkdir(parents=True)
            source = plugin_root / "skills" / "a.md"
            source.write_text("hello", encoding="utf-8")
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )
            installed = bundle / "skills" / "a.md"
            outside = root / "same-content.md"
            outside.write_text("hello", encoding="utf-8")
            installed.unlink()
            installed.symlink_to(outside)

            copied = bundle_sync.refresh_common_bundle(
                plugin_root, bundle, ("skills",), ()
            )

            self.assertTrue(copied)
            self.assertFalse(installed.is_symlink())
            self.assertEqual(installed.read_text(encoding="utf-8"), "hello")

    def test_missing_expected_release_root_cannot_replace_stable_bundle(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("stable", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())

            shutil.rmtree(plugin_root / "skills")

            with self.assertRaisesRegex(RuntimeError, "skills"):
                bundle_sync.refresh_common_bundle(
                    plugin_root,
                    bundle,
                    ("skills",),
                    (),
                )

            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"),
                "stable",
            )

    def test_empty_expected_release_root_cannot_replace_stable_bundle(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("stable", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())

            source.unlink()
            (plugin_root / "skills" / "nested-but-empty").mkdir()

            with self.assertRaisesRegex(RuntimeError, "skills"):
                bundle_sync.refresh_common_bundle(
                    plugin_root,
                    bundle,
                    ("skills",),
                    (),
                )

            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"),
                "stable",
            )

    def test_nested_external_symlink_cannot_replace_stable_bundle(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("stable", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            hash_marker = bundle.parent / f".{bundle.name}.hash"
            stable_marker = hash_marker.read_text(encoding="utf-8")

            source.write_text("replacement", encoding="utf-8")
            outside = root / "external.md"
            outside.write_text("external payload", encoding="utf-8")
            nested = plugin_root / "skills" / "nested"
            nested.mkdir()
            (nested / "external.md").symlink_to(outside)

            with mock.patch.object(
                bundle_sync.shutil,
                "copytree",
                wraps=bundle_sync.shutil.copytree,
            ) as copytree:
                with self.assertRaisesRegex(RuntimeError, "symlink"):
                    bundle_sync.refresh_common_bundle(
                        plugin_root,
                        bundle,
                        ("skills",),
                        (),
                    )

            copytree.assert_not_called()
            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"),
                "stable",
            )
            self.assertEqual(
                hash_marker.read_text(encoding="utf-8"),
                stable_marker,
            )
            self.assertFalse(
                list(bundle.parent.glob(f".{bundle.name}.refresh-*"))
            )
            self.assertFalse(
                list(bundle.parent.glob(f".{bundle.name}.backup-*"))
            )
            self.assertFalse(
                list(bundle.parent.glob(f".{bundle.name}.swap-*.json"))
            )

    def test_staged_tree_fsyncs_regular_files_and_directories_recursively(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            staging = pathlib.Path(directory) / "staging"
            nested = staging / "skills" / "nested"
            nested.mkdir(parents=True)
            (staging / "skills" / "root.md").write_text("root", encoding="utf-8")
            (nested / "child.md").write_text("child", encoding="utf-8")
            observed_types = []
            real_fsync = bundle_sync.os.fsync

            def recording_fsync(descriptor):
                observed_types.append(
                    stat.S_IFMT(bundle_sync.os.fstat(descriptor).st_mode)
                )
                return real_fsync(descriptor)

            with mock.patch.object(
                bundle_sync.os,
                "fsync",
                side_effect=recording_fsync,
            ):
                bundle_sync._fsync_staged_tree(staging)

            self.assertGreaterEqual(observed_types.count(stat.S_IFREG), 2)
            if bundle_sync.os.name != "nt":
                self.assertGreaterEqual(observed_types.count(stat.S_IFDIR), 3)

    def test_staging_durability_failure_retains_stable_bundle(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("stable", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            source.write_text("replacement", encoding="utf-8")

            with mock.patch.object(
                bundle_sync,
                "_fsync_staged_tree",
                side_effect=OSError("simulated staged durability failure"),
            ):
                with self.assertRaisesRegex(OSError, "durability"):
                    bundle_sync.refresh_common_bundle(
                        plugin_root,
                        bundle,
                        ("skills",),
                        (),
                    )

            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"),
                "stable",
            )
            self.assertFalse(
                list(bundle.parent.glob(f".{bundle.name}.backup-*"))
            )

    def test_cleanup_preserves_unowned_and_invalid_prefix_matches(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("old", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())

            arbitrary_staging = bundle.parent / f".{bundle.name}.refresh-keep"
            arbitrary_backup = bundle.parent / f".{bundle.name}.backup-keep"
            arbitrary_swap = bundle.parent / f".{bundle.name}.swap-keep.json"
            invalid_legacy_staging = (
                bundle.parent / f".{bundle.name}.refresh-{'b' * 32}"
            )
            invalid_legacy_backup = (
                bundle.parent / f".{bundle.name}.backup-{'c' * 32}"
            )
            for candidate in (
                arbitrary_staging,
                arbitrary_backup,
                invalid_legacy_staging,
                invalid_legacy_backup,
            ):
                candidate.mkdir()
                (candidate / "sentinel").write_text("keep", encoding="utf-8")
            arbitrary_swap.write_text("keep", encoding="utf-8")

            source.write_text("new", encoding="utf-8")
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())

            for candidate in (
                arbitrary_staging,
                arbitrary_backup,
                arbitrary_swap,
                invalid_legacy_staging,
                invalid_legacy_backup,
            ):
                self.assertTrue(candidate.exists(), candidate)

    def test_rollback_restores_original_on_copy_failure(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            (plugin_root / "skills").mkdir(parents=True)
            (plugin_root / "skills" / "a.md").write_text("hello", encoding="utf-8")
            bundle = root / "bundle" / "axon"

            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"), "hello"
            )

            (plugin_root / "skills" / "a.md").write_text("changed", encoding="utf-8")

            real_copytree = shutil.copytree

            def failing_copytree(*args, **kwargs):
                raise RuntimeError("simulated copy failure")

            shutil.copytree = failing_copytree
            try:
                with self.assertRaises(RuntimeError):
                    bundle_sync.refresh_common_bundle(
                        plugin_root, bundle, ("skills",), ()
                    )
            finally:
                shutil.copytree = real_copytree

            # Original bundle content must be restored (backup rolled back).
            self.assertTrue(bundle.is_dir())
            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"), "hello"
            )
            # No leftover staging/backup dirs from the failed run.
            leftovers = list(bundle.parent.glob(f".{bundle.name}.refresh-*"))
            leftovers += list(bundle.parent.glob(f".{bundle.name}.backup-*"))
            self.assertEqual(leftovers, [])

    def test_interprocess_lock_serializes_owners(self):
        bundle_sync = load("bundle_sync")
        self.assertTrue(
            hasattr(bundle_sync, "_bundle_lock"),
            "refresh must expose its shared interprocess lock helper",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            lock = root / ".axon.lock"
            context = multiprocessing.get_context("spawn")
            first_acquired = context.Event()
            release_first = context.Event()
            second_acquired = context.Event()
            release_second = context.Event()
            script = str(SCRIPTS / "bundle_sync.py")
            first = context.Process(
                target=hold_bundle_lock,
                args=(script, str(lock), first_acquired, release_first),
            )
            second = context.Process(
                target=hold_bundle_lock,
                args=(script, str(lock), second_acquired, release_second),
            )
            first.start()
            self.assertTrue(first_acquired.wait(5))
            second.start()
            time.sleep(0.25)
            self.assertFalse(second_acquired.is_set())
            release_first.set()
            self.assertTrue(second_acquired.wait(5))
            release_second.set()
            first.join(5)
            second.join(5)
            self.assertEqual(first.exitcode, 0)
            self.assertEqual(second.exitcode, 0)

    def test_recovers_crash_after_live_bundle_was_renamed(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("old", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            previous_hash = bundle_sync.compute_source_hash(bundle, ("skills",), ())

            source.write_text("new", encoding="utf-8")
            target_hash = bundle_sync.compute_source_hash(plugin_root, ("skills",), ())
            operation_id = self.operation_id(1)
            staging, backup, _ = self.write_swap_record(
                bundle, operation_id, previous_hash, target_hash
            )
            shutil.copytree(plugin_root / "skills", staging / "skills")
            bundle.rename(backup)

            real_copytree = shutil.copytree

            def failing_copytree(*args, **kwargs):
                raise RuntimeError("simulated copy failure after recovery")

            shutil.copytree = failing_copytree
            try:
                with self.assertRaises(RuntimeError):
                    bundle_sync.refresh_common_bundle(
                        plugin_root, bundle, ("skills",), ()
                    )
            finally:
                shutil.copytree = real_copytree

            self.assertTrue(bundle.is_dir())
            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"),
                "old",
            )

    def test_recovery_uses_latest_valid_backup_and_skips_corrupt_newer_one(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("valid-old", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            previous_hash = bundle_sync.compute_source_hash(bundle, ("skills",), ())

            source.write_text("future", encoding="utf-8")
            target_hash = bundle_sync.compute_source_hash(plugin_root, ("skills",), ())
            _, valid_backup, _ = self.write_swap_record(
                bundle,
                self.operation_id(1, "a"),
                previous_hash,
                target_hash,
            )
            bundle.rename(valid_backup)

            _, corrupt_backup, _ = self.write_swap_record(
                bundle,
                self.operation_id(2, "b"),
                previous_hash,
                target_hash,
            )
            shutil.copytree(valid_backup, corrupt_backup)
            (corrupt_backup / "skills" / "a.md").write_text(
                "corrupt",
                encoding="utf-8",
            )

            real_copytree = shutil.copytree

            def failing_copytree(*args, **kwargs):
                raise RuntimeError("stop after recovery")

            shutil.copytree = failing_copytree
            try:
                with self.assertRaises(RuntimeError):
                    bundle_sync.refresh_common_bundle(
                        plugin_root, bundle, ("skills",), ()
                    )
            finally:
                shutil.copytree = real_copytree

            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"),
                "valid-old",
            )
            self.assertTrue(corrupt_backup.exists())

    def test_recovers_valid_backup_before_hashing_unusable_source(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("stable", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            previous_hash = bundle_sync.compute_source_hash(bundle, ("skills",), ())

            source.write_text("future", encoding="utf-8")
            target_hash = bundle_sync.compute_source_hash(plugin_root, ("skills",), ())
            _, backup, _ = self.write_swap_record(
                bundle,
                self.operation_id(3, "c"),
                previous_hash,
                target_hash,
            )
            bundle.rename(backup)

            real_compute_source_hash = bundle_sync.compute_source_hash
            source_hash_observations = []

            def fail_source_hash(path, *args, **kwargs):
                if pathlib.Path(path) == plugin_root:
                    source_hash_observations.append(bundle.is_dir())
                    raise RuntimeError("simulated unavailable source")
                return real_compute_source_hash(path, *args, **kwargs)

            with mock.patch.object(
                bundle_sync,
                "compute_source_hash",
                side_effect=fail_source_hash,
            ):
                with self.assertRaisesRegex(RuntimeError, "unavailable source"):
                    bundle_sync.refresh_common_bundle(
                        plugin_root,
                        bundle,
                        ("skills",),
                        (),
                    )

            self.assertEqual(source_hash_observations, [True])
            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"),
                "stable",
            )

    def test_swap_failure_restores_previous_live_bundle(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_text("old", encoding="utf-8")
            bundle = root / "bundle" / "axon"
            bundle_sync.refresh_common_bundle(plugin_root, bundle, ("skills",), ())
            source.write_text("new", encoding="utf-8")

            real_rename = pathlib.Path.rename

            def failing_staging_swap(path, target):
                if path.name.startswith(f".{bundle.name}.refresh-"):
                    raise OSError("simulated staging swap failure")
                return real_rename(path, target)

            pathlib.Path.rename = failing_staging_swap
            try:
                with self.assertRaises(OSError):
                    bundle_sync.refresh_common_bundle(
                        plugin_root, bundle, ("skills",), ()
                    )
            finally:
                pathlib.Path.rename = real_rename

            self.assertEqual(
                (bundle / "skills" / "a.md").read_text(encoding="utf-8"),
                "old",
            )

    def test_windows_lock_retries_beyond_ten_contentions(self):
        bundle_sync = load("bundle_sync")

        class FakeHandle:
            def seek(self, *_args):
                return 0

            def fileno(self):
                return 99

        class FakeMsvcrt:
            LK_NBLCK = 1

            def __init__(self):
                self.calls = 0

            def locking(self, _descriptor, _mode, _length):
                self.calls += 1
                if self.calls <= 12:
                    raise OSError(errno.EACCES, "lock is held")

        fake_msvcrt = FakeMsvcrt()
        with mock.patch.object(bundle_sync.time, "sleep") as sleep:
            bundle_sync._acquire_windows_lock(FakeHandle(), fake_msvcrt)

        self.assertEqual(fake_msvcrt.calls, 13)
        self.assertEqual(sleep.call_count, 12)

    def test_concurrent_refreshes_leave_one_verified_bundle(self):
        bundle_sync = load("bundle_sync")
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            plugin_root = root / "plugin"
            source = plugin_root / "skills" / "a.md"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"x" * (2 * 1024 * 1024))
            bundle = root / "bundle" / "axon"
            context = multiprocessing.get_context("spawn")
            start = context.Event()
            results = context.Queue()
            script = str(SCRIPTS / "bundle_sync.py")
            workers = [
                context.Process(
                    target=refresh_bundle_worker,
                    args=(
                        script,
                        str(plugin_root),
                        str(bundle),
                        start,
                        results,
                    ),
                )
                for _ in range(2)
            ]
            for worker in workers:
                worker.start()
            start.set()
            for worker in workers:
                worker.join(10)
                self.assertEqual(worker.exitcode, 0)

            outcomes = [results.get(timeout=2) for _ in workers]
            self.assertEqual([kind for kind, _ in outcomes], ["ok", "ok"])
            self.assertEqual(sorted(value for _, value in outcomes), [False, True])
            self.assertEqual(
                bundle_sync.compute_source_hash(bundle, ("skills",), ()),
                bundle_sync.compute_source_hash(plugin_root, ("skills",), ()),
            )
            self.assertFalse(
                list(bundle.parent.glob(f".{bundle.name}.refresh-*"))
            )
            self.assertFalse(
                list(bundle.parent.glob(f".{bundle.name}.backup-*"))
            )
            self.assertFalse(
                list(bundle.parent.glob(f".{bundle.name}.swap-*.json"))
            )


if __name__ == "__main__":
    unittest.main()
