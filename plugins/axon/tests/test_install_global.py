"""Tests for global (user-level) refresh mode across Cursor and Antigravity.

Global mode installs entrypoints into the user's Cursor commands dir and Antigravity global
workflows dir (plus a scoped block in the global GEMINI.md) without needing a Git repository.
"""

import importlib.util
import pathlib
import shutil
import subprocess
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


def restore_hooks_home(install_cursor, previous):
    # Put back what was there: a bare `del` also drops the runner's own sandbox value,
    # and every later install in the same worker then writes the real ~/.cursor.
    if previous is None:
        install_cursor.os.environ.pop("CURSOR_HOOKS_HOME", None)
    else:
        install_cursor.os.environ["CURSOR_HOOKS_HOME"] = previous


class CursorGlobalTests(unittest.TestCase):
    def test_install_global_writes_commands_with_bootstrap(self):
        install_cursor = load("install_cursor")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            common_root = base / "common"
            commands_root = base / "cursor-commands"
            hooks_home = base / "cursor-home"
            previous_hooks_home = install_cursor.os.environ.get("CURSOR_HOOKS_HOME")
            install_cursor.os.environ["CURSOR_HOOKS_HOME"] = str(hooks_home)
            try:
                commands_dir = install_cursor.install_global(
                    ROOT,
                    common_root=str(common_root),
                    commands_root=str(commands_root),
                )
            finally:
                restore_hooks_home(install_cursor, previous_hooks_home)

            self.assertEqual(commands_dir, commands_root.resolve())
            common_bundle = (common_root / "cursor" / "axon").resolve()
            command_names = {path.stem for path in (ROOT / "commands").glob("*.md")}
            written = {p.stem.removeprefix("axon-") for p in commands_root.glob("axon-*.md")}
            self.assertEqual(written, command_names - {"axon"})
            self.assertTrue((commands_root / "axon.md").is_file())
            self.assertTrue((commands_root / "axon-about.md").is_file())
            self.assertFalse((commands_root / "axon-axon.md").exists())

            project_cmd = (commands_root / "axon-project.md").read_text(encoding="utf-8")
            # Common bundle path resolved, and the folded bootstrap is present.
            self.assertIn(str(common_bundle), project_cmd)
            self.assertIn("AXON bootstrap (user-level entrypoint)", project_cmd)
            self.assertIn("using-axon/SKILL.md", project_cmd)
            self.assertIn("CLAUDE_PLUGIN_ROOT", project_cmd)
            # Bundle is actually refreshed.
            self.assertTrue((common_bundle / "scripts" / "task_state.py").is_file())
            self.assertTrue((common_bundle / ".claude-plugin" / "plugin.json").is_file())
            self.assertTrue((common_bundle / ".codex-plugin" / "plugin.json").is_file())

    def test_install_global_commands_contain_hygiene_digest(self):
        install_cursor = load("install_cursor")
        digest = (ROOT / "skills" / "task-state" / "command-hygiene-digest.md").read_text(
            encoding="utf-8"
        )
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            common_root = base / "common"
            commands_root = base / "cursor-commands"
            hooks_home = base / "cursor-home"
            previous_hooks_home = install_cursor.os.environ.get("CURSOR_HOOKS_HOME")
            install_cursor.os.environ["CURSOR_HOOKS_HOME"] = str(hooks_home)
            try:
                install_cursor.install_global(
                    ROOT,
                    common_root=str(common_root),
                    commands_root=str(commands_root),
                )
            finally:
                restore_hooks_home(install_cursor, previous_hooks_home)

            project_cmd = (commands_root / "axon-project.md").read_text(encoding="utf-8")
            self.assertIn("One bare command per tool call.", digest)
            self.assertIn("One bare command per tool call.", project_cmd)
            self.assertNotIn("{{COMMAND_HYGIENE_DIGEST}}", project_cmd)

    def test_install_global_raises_on_missing_hygiene_digest(self):
        install_cursor = load("install_cursor")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            plugin_copy = base / "axon"
            shutil.copytree(ROOT, plugin_copy)
            (plugin_copy / "skills" / "task-state" / "command-hygiene-digest.md").unlink()

            common_root = base / "common"
            commands_root = base / "cursor-commands"
            hooks_home = base / "cursor-home"
            previous_hooks_home = install_cursor.os.environ.get("CURSOR_HOOKS_HOME")
            install_cursor.os.environ["CURSOR_HOOKS_HOME"] = str(hooks_home)
            try:
                with self.assertRaises(RuntimeError):
                    install_cursor.install_global(
                        plugin_copy,
                        common_root=str(common_root),
                        commands_root=str(commands_root),
                    )
            finally:
                restore_hooks_home(install_cursor, previous_hooks_home)

            self.assertFalse(commands_root.exists())

    def test_second_install_global_call_does_not_recopy_bundle(self):
        install_cursor = load("install_cursor")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            common_root = base / "common"
            commands_root = base / "cursor-commands"
            hooks_home = base / "cursor-home"
            previous_hooks_home = install_cursor.os.environ.get("CURSOR_HOOKS_HOME")
            install_cursor.os.environ["CURSOR_HOOKS_HOME"] = str(hooks_home)
            try:
                install_cursor.install_global(
                    ROOT, common_root=str(common_root), commands_root=str(commands_root),
                )
                common_bundle = (common_root / "cursor" / "axon").resolve()
                marker = common_bundle / "skills" / "using-axon" / "SKILL.md"
                before_mtime_ns = marker.stat().st_mtime_ns

                install_cursor.install_global(
                    ROOT, common_root=str(common_root), commands_root=str(commands_root),
                )
                after_mtime_ns = marker.stat().st_mtime_ns
            finally:
                restore_hooks_home(install_cursor, previous_hooks_home)

            # Second call must skip the bundle copytree entirely: the file's
            # own mtime is untouched (no rename/copy happened under it).
            self.assertEqual(before_mtime_ns, after_mtime_ns)

    def test_env_override_resolves_commands_dir(self):
        install_cursor = load("install_cursor")
        with tempfile.TemporaryDirectory() as directory:
            override = pathlib.Path(directory) / "env-commands"
            install_cursor.os.environ["CURSOR_COMMANDS_HOME"] = str(override)
            try:
                resolved = install_cursor.resolve_global_commands_dir()
            finally:
                del install_cursor.os.environ["CURSOR_COMMANDS_HOME"]
            self.assertEqual(resolved, override.resolve())


class AntigravityGlobalTests(unittest.TestCase):
    def test_global_menu_entrypoint_is_written_once(self):
        install_antigravity = load("install_antigravity")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            workflows_root = (base / "global_workflows").resolve()
            menu_path = workflows_root / "axon.md"
            writes = []
            original_write_text = pathlib.Path.write_text

            def tracking_write_text(path, *args, **kwargs):
                if path.resolve() == menu_path:
                    writes.append(path)
                return original_write_text(path, *args, **kwargs)

            pathlib.Path.write_text = tracking_write_text
            try:
                install_antigravity.install_global(
                    ROOT,
                    common_root=str(base / "common"),
                    workflows_root=str(workflows_root),
                    gemini_path=str(base / "GEMINI.md"),
                )
            finally:
                pathlib.Path.write_text = original_write_text

            self.assertEqual(len(writes), 1)

    def test_install_global_writes_workflows_and_scoped_gemini(self):
        install_antigravity = load("install_antigravity")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            common_root = base / "common"
            workflows_root = base / "global_workflows"
            gemini_path = base / "GEMINI.md"
            gemini_path.write_text("# Existing global Gemini CLI rules\n", encoding="utf-8")

            workflows, gemini = install_antigravity.install_global(
                ROOT,
                common_root=str(common_root),
                workflows_root=str(workflows_root),
                gemini_path=str(gemini_path),
            )

            self.assertEqual(workflows, workflows_root.resolve())
            self.assertEqual(gemini, gemini_path.resolve())

            command_names = {path.stem for path in (ROOT / "commands").glob("*.md")}
            written = {p.stem.removeprefix("axon-") for p in workflows_root.glob("axon-*.md")}
            self.assertEqual(written, command_names - {"axon"})
            self.assertTrue((workflows_root / "axon.md").is_file())
            self.assertTrue((workflows_root / "axon-about.md").is_file())
            self.assertFalse((workflows_root / "axon-axon.md").exists())

            # Foreign content preserved; only the scoped block is added once.
            text = gemini_path.read_text(encoding="utf-8")
            self.assertIn("# Existing global Gemini CLI rules", text)
            self.assertEqual(text.count("axon:antigravity:start"), 1)
            self.assertEqual(text.count("axon:antigravity:end"), 1)

            common_bundle = (common_root / "antigravity" / "axon").resolve()
            for path in workflows.glob("axon*.md"):
                workflow = path.read_text(encoding="utf-8")
                command = "<command>" if path.stem == "axon" else path.stem.removeprefix("axon-")
                command_marker = f"{common_bundle}/commands/{command}.md"
                for skill in ("using-axon", "interaction-contract"):
                    reference = common_bundle / "skills" / skill / "SKILL.md"
                    self.assertTrue(reference.is_file(), str(reference))
                    self.assertIn(str(reference), workflow)
                    self.assertLess(workflow.index(str(reference)), workflow.index(command_marker))
            self.assertTrue((common_bundle / "scripts" / "task_state.py").is_file())
            self.assertTrue((common_bundle / ".claude-plugin" / "plugin.json").is_file())
            self.assertTrue((common_bundle / ".codex-plugin" / "plugin.json").is_file())

    def test_idempotent_gemini_merge(self):
        install_antigravity = load("install_antigravity")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            gemini_path = base / "GEMINI.md"
            for _ in range(2):
                install_antigravity.install_global(
                    ROOT,
                    common_root=str(base / "common"),
                    workflows_root=str(base / "wf"),
                    gemini_path=str(gemini_path),
                )
            text = gemini_path.read_text(encoding="utf-8")
            self.assertEqual(text.count("axon:antigravity:start"), 1)


class RefreshAllCliTests(unittest.TestCase):
    def test_global_and_target_conflict_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                ["python3", str(SCRIPTS / "refresh_all.py"), "--global", "--target", directory],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--global cannot be combined with --target", result.stderr)

    def test_no_target_runs_global_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            env = {
                **__import__("os").environ,
                "AXON_COMMON_HOME": str(base / "common"),
                "CURSOR_COMMANDS_HOME": str(base / "cursor"),
                "CURSOR_HOOKS_HOME": str(base / "cursor-home"),
                "ANTIGRAVITY_WORKFLOWS_HOME": str(base / "wf"),
                "ANTIGRAVITY_GLOBAL_GEMINI": str(base / "GEMINI.md"),
                "GEMINI_COMMANDS_HOME": str(base / "gemini-commands"),
                "GEMINI_GLOBAL_GEMINI": str(base / "GEMINI.md"),
            }
            result = subprocess.run(
                ["python3", str(SCRIPTS / "refresh_all.py")],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("global refresh complete", result.stdout.lower())
            self.assertTrue((base / "cursor" / "axon.md").is_file())
            self.assertTrue((base / "wf" / "axon.md").is_file())
            self.assertTrue((base / "gemini-commands" / "axon.toml").is_file())
            self.assertTrue((base / "GEMINI.md").is_file())


if __name__ == "__main__":
    unittest.main()
