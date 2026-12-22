"""Tests for Cursor user-global hooks.json merge in install_cursor."""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest


ROOT = pathlib.Path(__file__).parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SuiteNeverTouchesTheRealCursorHomeTests(unittest.TestCase):
    """TASK-320: a test that calls `install_global` must not rewrite the developer's
    own `~/.cursor/hooks.json` — doing so pointed the live Cursor hook at a deleted
    temp path, and Cursor then asked for approval on every shell command."""

    @unittest.skipUnless(os.environ.get("AXON_RUN_TESTS_CHILD"),
                         "only the run_tests.py runner provides the sandbox")
    def test_runner_redirects_the_default_hooks_home(self):
        install_cursor = load("install_cursor")
        real = (pathlib.Path.home() / ".cursor").resolve()
        self.assertNotEqual(install_cursor.resolve_cursor_hooks_home(), real)


class EnsureCursorUserHooksTests(unittest.TestCase):
    def test_ensure_cursor_user_hooks_creates_file(self):
        install_cursor = load("install_cursor")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            common_bundle = base / "common" / "cursor" / "axon"
            hooks_home = base / "cursor-home"
            adapter = common_bundle / "hooks" / "cursor-before-shell"
            adapter.parent.mkdir(parents=True)
            adapter.write_text("#!/bin/bash\n", encoding="utf-8")
            adapter.chmod(0o755)

            hooks_path = install_cursor.ensure_cursor_user_hooks(
                common_bundle, hooks_home=hooks_home
            )
            self.assertEqual(hooks_path.resolve(), (hooks_home / "hooks.json").resolve())
            data = json.loads(hooks_path.read_text(encoding="utf-8"))
            self.assertEqual(data.get("version"), 1)
            entries = data["hooks"]["beforeShellExecution"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(
                pathlib.Path(entries[0]["command"]).resolve(),
                adapter.resolve(),
            )
            self.assertIs(entries[0].get("failClosed"), False)

    def test_ensure_cursor_user_hooks_preserves_foreign_entries(self):
        install_cursor = load("install_cursor")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            common_bundle = base / "common" / "cursor" / "axon"
            hooks_home = base / "cursor-home"
            hooks_home.mkdir(parents=True)
            adapter = common_bundle / "hooks" / "cursor-before-shell"
            adapter.parent.mkdir(parents=True)
            adapter.write_text("#!/bin/bash\n", encoding="utf-8")
            adapter.chmod(0o755)

            seed = {
                "version": 1,
                "hooks": {
                    "afterFileEdit": [{"command": ".cursor/hooks/format.sh"}],
                    "beforeShellExecution": [
                        {"command": "/tmp/foreign-shell.sh"},
                    ],
                },
            }
            (hooks_home / "hooks.json").write_text(
                json.dumps(seed), encoding="utf-8"
            )

            install_cursor.ensure_cursor_user_hooks(
                common_bundle, hooks_home=hooks_home
            )
            install_cursor.ensure_cursor_user_hooks(
                common_bundle, hooks_home=hooks_home
            )

            data = json.loads(
                (hooks_home / "hooks.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                data["hooks"]["afterFileEdit"],
                [{"command": ".cursor/hooks/format.sh"}],
            )
            before = data["hooks"]["beforeShellExecution"]
            foreign = [
                e for e in before if e.get("command") == "/tmp/foreign-shell.sh"
            ]
            axon = [
                e
                for e in before
                if str(e.get("command", "")).endswith(
                    "/hooks/cursor-before-shell"
                )
                or pathlib.Path(e.get("command", "")).resolve()
                == adapter.resolve()
            ]
            self.assertEqual(len(foreign), 1)
            self.assertEqual(len(axon), 1)

    def test_corrupt_hooks_json_raises_and_leaves_file(self):
        install_cursor = load("install_cursor")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            common_bundle = base / "common" / "cursor" / "axon"
            hooks_home = base / "cursor-home"
            hooks_home.mkdir(parents=True)
            adapter = common_bundle / "hooks" / "cursor-before-shell"
            adapter.parent.mkdir(parents=True)
            adapter.write_text("#!/bin/bash\n", encoding="utf-8")
            adapter.chmod(0o755)

            hooks_path = hooks_home / "hooks.json"
            corrupt = "{ not valid json"
            hooks_path.write_text(corrupt, encoding="utf-8")

            with self.assertRaises(ValueError) as ctx:
                install_cursor.ensure_cursor_user_hooks(
                    common_bundle, hooks_home=hooks_home
                )
            self.assertIn("corrupt", str(ctx.exception).lower())
            self.assertEqual(hooks_path.read_text(encoding="utf-8"), corrupt)


if __name__ == "__main__":
    unittest.main()
