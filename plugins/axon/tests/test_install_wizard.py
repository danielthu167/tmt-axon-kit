"""Tests for the friendly AXON installer wizard and OS launchers."""

import importlib.util
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock


ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = ROOT.parents[1]
SCRIPTS = ROOT / "scripts"


def load_wizard():
    spec = importlib.util.spec_from_file_location("install_wizard", SCRIPTS / "install_wizard.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


def load_vscode_chat():
    spec = importlib.util.spec_from_file_location(
        "install_vscode_chat", SCRIPTS / "install_vscode_chat.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


def _head(cmd):
    """Command với basename thay cho command[0] (path resolved) để assert host-agnostic."""
    return [os.path.basename(cmd[0]), *cmd[1:]]


class FakeRuntime:
    def __init__(self, *, available=()):
        self.output = []
        self.commands = []
        self.available = set(available)

    def input(self, prompt):
        raise AssertionError("scriptable mode must not prompt")

    def print(self, *parts, **kwargs):
        self.output.append(" ".join(str(p) for p in parts))

    def run(self, cmd, **kwargs):
        self.commands.append([str(p) for p in cmd])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def which(self, name):
        return f"/usr/bin/{name}" if name in self.available else None


class QueueRuntime(FakeRuntime):
    def __init__(self, answers, *, available=()):
        super().__init__(available=available)
        self.answers = list(answers)

    def input(self, prompt):
        self.output.append(prompt)
        if not self.answers:
            raise AssertionError("unexpected prompt")
        return self.answers.pop(0)


class EOFQueueRuntime(QueueRuntime):
    def input(self, prompt):
        self.output.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)


class PrefixFailRuntime(FakeRuntime):
    def __init__(self, failing_prefix, *, available=()):
        super().__init__(available=available)
        self.failing_prefix = failing_prefix

    def run(self, cmd, **kwargs):
        command = [str(part) for part in cmd]
        self.commands.append(command)
        head = [os.path.basename(command[0]), *command[1:]]
        code = 1 if head[: len(self.failing_prefix)] == self.failing_prefix else 0
        return subprocess.CompletedProcess(cmd, code, stdout="", stderr="")


class MissingCommandRuntime(FakeRuntime):
    def run(self, cmd, **kwargs):
        command = [str(part) for part in cmd]
        self.commands.append(command)
        raise FileNotFoundError(command[0])


class ShimRuntime(FakeRuntime):
    """Host CLI cài dạng shim PATHEXT (vd Windows `copilot.cmd`): `which` resolve ra
    path tuyet doi co duoi, ma ten tran khong launch duoc qua CreateProcess."""

    def which(self, name):
        return f"C:\\tools\\{name}.cmd" if name in self.available else None


class HermeticInstallerTestCase(unittest.TestCase):
    """Keep installer tests away from the developer's real user-level AXON state."""

    def setUp(self):
        super().setUp()
        self._sandbox = tempfile.TemporaryDirectory()
        sandbox = pathlib.Path(self._sandbox.name)
        self.common_root = sandbox / "common"
        self.unwritable_home = sandbox / "unwritable-home"
        self.unwritable_home.mkdir()
        self.unwritable_home.chmod(0o500)
        self._environment = mock.patch.dict(
            os.environ,
            {
                "AXON_COMMON_HOME": str(self.common_root),
                "HOME": str(self.unwritable_home),
            },
        )
        self._environment.start()
        self._home_patch = mock.patch.object(
            pathlib.Path,
            "home",
            side_effect=AssertionError("installer test attempted to access the real ~/.axon"),
        )
        self.home_lookup = self._home_patch.start()

    def tearDown(self):
        try:
            self.assertFalse(
                (self.unwritable_home / ".axon").exists(),
                "installer test wrote through HOME instead of its temporary common root",
            )
            self.home_lookup.assert_not_called()
        finally:
            self._home_patch.stop()
            self._environment.stop()
            self.unwritable_home.chmod(0o700)
            self._sandbox.cleanup()
        super().tearDown()


class VSCodeChatPromptTests(HermeticInstallerTestCase):
    def test_prompt_directory_uses_default_profile_locations(self):
        helper = load_vscode_chat()
        home = pathlib.Path("/home/tester")
        self.assertEqual(
            helper.resolve_prompt_directory("darwin", home, {}),
            home / "Library/Application Support/Code/User/prompts",
        )
        self.assertEqual(
            helper.resolve_prompt_directory("linux", home, {}),
            home / ".config/Code/User/prompts",
        )
        self.assertEqual(
            helper.resolve_prompt_directory(
                "linux", home, {"XDG_CONFIG_HOME": "/custom/config"}
            ),
            pathlib.Path("/custom/config/Code/User/prompts"),
        )
        self.assertEqual(
            helper.resolve_prompt_directory(
                "win32", home, {"APPDATA": "C:/Users/tester/AppData/Roaming"}
            ),
            pathlib.Path("C:/Users/tester/AppData/Roaming/Code/User/prompts"),
        )

    def test_prompt_directory_rejects_missing_or_unsupported_profile_location(self):
        helper = load_vscode_chat()
        home = pathlib.Path("/home/tester")
        with self.assertRaisesRegex(RuntimeError, "APPDATA"):
            helper.resolve_prompt_directory("win32", home, {})
        with self.assertRaisesRegex(RuntimeError, "unsupported"):
            helper.resolve_prompt_directory("freebsd", home, {})

    def test_prompt_directory_rejects_relative_xdg_config_home(self):
        helper = load_vscode_chat()
        home = pathlib.Path("/home/tester")
        with self.assertRaisesRegex(RuntimeError, "XDG_CONFIG_HOME.*absolute"):
            helper.resolve_prompt_directory(
                "linux", home, {"XDG_CONFIG_HOME": "relative/config"}
            )
        self.assertEqual(
            helper.resolve_prompt_directory(
                "linux", home, {"XDG_CONFIG_HOME": ""}
            ),
            home / ".config/Code/User/prompts",
        )

    def test_prompt_render_and_safe_file_install(self):
        helper = load_vscode_chat()
        with tempfile.TemporaryDirectory() as directory:
            home = pathlib.Path(directory)
            runtime = home / ".axon" / "copilot" / "axon"
            prompts = home / "User" / "prompts"
            destination = prompts / "axon.prompt.md"
            content = helper.render_prompt(runtime, home)

            self.assertIn("name: axon", content)
            self.assertIn("agent: agent", content)
            self.assertIn(helper.AXON_PROMPT_MARKER, content)
            self.assertIn("#file:~/.axon/copilot/axon/skills/using-axon/SKILL.md", content)
            self.assertIn("#file:~/.axon/copilot/axon/commands/axon.md", content)

            self.assertTrue(helper.write_prompt_file(destination, content))
            self.assertEqual(destination.read_text(encoding="utf-8"), content)
            self.assertFalse(helper.write_prompt_file(destination, content))

            updated = content + "\nUpdated prompt.\n"
            self.assertTrue(helper.write_prompt_file(destination, updated))
            self.assertEqual(destination.read_text(encoding="utf-8"), updated)

            dry_run_destination = prompts / "dry-run" / "axon.prompt.md"
            self.assertFalse(
                helper.write_prompt_file(dry_run_destination, content, dry_run=True)
            )
            self.assertFalse(dry_run_destination.parent.exists())

            conflict = prompts / "unowned" / "axon.prompt.md"
            conflict.parent.mkdir(parents=True)
            conflict.write_text("User prompt\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                helper.write_prompt_file(conflict, content)
            self.assertEqual(conflict.read_text(encoding="utf-8"), "User prompt\n")

    def test_render_command_prompts_exposes_every_runtime_command(self):
        helper = load_vscode_chat()
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            home = root / "home"
            runtime = home / ".axon" / "copilot" / "axon"
            commands = runtime / "commands"
            commands.mkdir(parents=True)
            (commands / "axon.md").write_text(
                "---\ndescription: AXON front door\nargument-hint: [request]\n---\n",
                encoding="utf-8",
            )
            (commands / "execute.md").write_text(
                '---\ndescription: "Execute a task"\n'
                'argument-hint: "[TASK-NNN]"\n---\n',
                encoding="utf-8",
            )
            (commands / "slides.md").write_text(
                "---\nname: slides\ndescription: Create slides\n---\n",
                encoding="utf-8",
            )

            prompts = helper.render_command_prompts(runtime, runtime, home)

            self.assertEqual(
                set(prompts),
                {
                    "axon.prompt.md",
                    "axon-execute.prompt.md",
                    "axon-slides.prompt.md",
                },
            )
            self.assertIn("name: axon-execute", prompts["axon-execute.prompt.md"])
            self.assertIn('description: "AXON — Execute a task"', prompts["axon-execute.prompt.md"])
            self.assertIn('argument-hint: "[TASK-NNN]"', prompts["axon-execute.prompt.md"])
            self.assertIn(
                "#file:~/.axon/copilot/axon/commands/execute.md",
                prompts["axon-execute.prompt.md"],
            )
            self.assertIn("name: axon-slides", prompts["axon-slides.prompt.md"])
            self.assertIn(
                "#file:~/.axon/copilot/axon/commands/slides.md",
                prompts["axon-slides.prompt.md"],
            )
            self.assertIn("#file:~/.axon/copilot/axon/commands/axon.md", prompts["axon.prompt.md"])

    def test_bulk_install_checks_all_conflicts_before_writing_any_prompt(self):
        helper = load_vscode_chat()
        with tempfile.TemporaryDirectory() as directory:
            prompt_directory = pathlib.Path(directory)
            conflict = prompt_directory / "axon-slides.prompt.md"
            conflict.write_text("User-owned prompt\n", encoding="utf-8")

            with self.assertRaisesRegex(FileExistsError, "unowned"):
                helper.write_prompt_files(
                    prompt_directory,
                    {
                        "axon-execute.prompt.md": (
                            f"{helper.AXON_PROMPT_MARKER}\nExecute prompt\n"
                        ),
                        "axon-slides.prompt.md": (
                            f"{helper.AXON_PROMPT_MARKER}\nSlides prompt\n"
                        ),
                    },
                )

            self.assertFalse((prompt_directory / "axon-execute.prompt.md").exists())
            self.assertEqual(conflict.read_text(encoding="utf-8"), "User-owned prompt\n")

    def test_refresh_prunes_generated_prompts_of_removed_commands_only(self):
        helper = load_vscode_chat()
        with tempfile.TemporaryDirectory() as directory:
            prompt_directory = pathlib.Path(directory)
            stale = prompt_directory / "axon-retired.prompt.md"
            stale.write_text(f"{helper.AXON_PROMPT_MARKER}\nRetired prompt\n", encoding="utf-8")
            user_owned = prompt_directory / "axon-mine.prompt.md"
            user_owned.write_text("User-owned prompt\n", encoding="utf-8")
            other = prompt_directory / "notes.prompt.md"
            other.write_text(f"{helper.AXON_PROMPT_MARKER}\nNot an AXON name\n", encoding="utf-8")
            prompts = {"axon-execute.prompt.md": f"{helper.AXON_PROMPT_MARKER}\nExecute prompt\n"}

            dry = helper.write_prompt_files(prompt_directory, prompts, dry_run=True)
            self.assertIn(stale, dry)
            self.assertTrue(stale.exists())

            changed = helper.write_prompt_files(prompt_directory, prompts)

            self.assertIn(stale, changed)
            self.assertFalse(stale.exists())
            self.assertTrue((prompt_directory / "axon-execute.prompt.md").exists())
            self.assertEqual(user_owned.read_text(encoding="utf-8"), "User-owned prompt\n")
            self.assertTrue(other.exists())

    def test_prompt_install_refuses_file_and_dangling_symlinks(self):
        helper = load_vscode_chat()
        with tempfile.TemporaryDirectory() as directory:
            prompts = pathlib.Path(directory)
            destination = prompts / "axon.prompt.md"
            target = prompts / "target.prompt.md"
            original = f"{helper.AXON_PROMPT_MARKER}\nOriginal prompt\n"
            target.write_text(original, encoding="utf-8")
            try:
                destination.symlink_to(target)
            except OSError as exc:
                self.skipTest(f"platform cannot create symlinks: {exc}")

            with self.assertRaisesRegex(FileExistsError, "symlink"):
                helper.write_prompt_file(destination, "Updated prompt\n")
            self.assertTrue(destination.is_symlink())
            self.assertEqual(destination.resolve(), target.resolve())
            self.assertEqual(target.read_text(encoding="utf-8"), original)

            dangling = prompts / "dangling.prompt.md"
            dangling_target = prompts / "missing-target.prompt.md"
            dangling.symlink_to(dangling_target)
            with self.assertRaisesRegex(FileExistsError, "symlink"):
                helper.write_prompt_file(dangling, "New prompt\n")
            self.assertTrue(dangling.is_symlink())
            self.assertEqual(dangling.readlink(), dangling_target)
            self.assertFalse(dangling_target.exists())


class VscodeChatTargetTests(HermeticInstallerTestCase):
    def test_target_is_optional_and_project_mode_is_rejected(self):
        wizard = load_wizard()
        self.assertIn("vscode-chat", wizard.HOSTS)
        self.assertNotIn("vscode-chat", wizard.core.HOSTS)
        self.assertNotIn("vscode-chat", wizard.install_registry.HOSTS)
        args = wizard.build_parser().parse_args(["--host", "vscode-chat"])
        self.assertEqual(args.host, "vscode-chat")
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            with self.assertRaises(SystemExit):
                wizard.run_wizard(
                    [
                        "--host", "vscode-chat", "--mode", "project",
                        "--target", str(target),
                    ],
                    runtime=FakeRuntime(),
                )

    def test_dispatch_syncs_before_writing_without_copilot_cli(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        events = []
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            prompts = root / "User" / "prompts"
            common_root = root / "common"
            with (
                mock.patch.object(
                    wizard.pathlib.Path, "home", return_value=root
                ),
                mock.patch.object(
                    wizard.install_vscode_chat,
                    "resolve_prompt_directory",
                    return_value=prompts,
                ),
                mock.patch.object(
                    wizard.bundle_sync,
                    "refresh_common_bundle",
                    side_effect=lambda source, bundle: events.append(("sync", bundle)),
                ),
                mock.patch.object(
                    wizard.install_vscode_chat,
                    "write_prompt_file",
                    side_effect=lambda destination, content, **kwargs: (
                        events.append(("write", destination)) or True
                    ),
                ),
            ):
                code = wizard.run_wizard(
                    [
                        "--host", "vscode-chat", "--yes",
                        "--common-root", str(common_root),
                    ],
                    runtime=runtime,
                )
            self.assertEqual(code, 0)
            self.assertEqual(events[0], ("sync", (common_root / "copilot" / "axon").resolve()))
            installed_prompts = [path for event, path in events[1:] if event == "write"]
            command_files = list((wizard.resolve_plugin_root() / "commands").glob("*.md"))
            self.assertEqual(len(installed_prompts), len(command_files))
            self.assertEqual(
                {path.name for path in installed_prompts},
                {
                    "axon.prompt.md",
                    *(
                        f"axon-{command.stem}.prompt.md"
                        for command in command_files
                        if command.stem != "axon"
                    ),
                },
            )
            self.assertIn(str(prompts), "\n".join(runtime.output))
            self.assertTrue(any("Reload VS Code" in line for line in runtime.output))

    def test_sync_failure_does_not_write_prompt(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            prompts = root / "prompts"
            with (
                mock.patch.object(
                    wizard.pathlib.Path, "home", return_value=root
                ),
                mock.patch.object(
                    wizard.install_vscode_chat,
                    "resolve_prompt_directory",
                    return_value=prompts,
                ),
                mock.patch.object(
                    wizard.bundle_sync,
                    "refresh_common_bundle",
                    side_effect=RuntimeError("source bundle invalid"),
                ),
                mock.patch.object(
                    wizard.install_vscode_chat, "write_prompt_file"
                ) as write_prompt,
            ):
                code = wizard.run_wizard(
                    ["--host", "vscode-chat", "--yes"], runtime=runtime
                )
            self.assertEqual(code, 1)
            write_prompt.assert_not_called()
            self.assertIn("source bundle invalid", "\n".join(runtime.output))

    def test_unowned_prompt_conflict_is_reported_and_preserved(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        with tempfile.TemporaryDirectory() as directory:
            prompts = pathlib.Path(directory) / "prompts"
            prompts.mkdir()
            destination = prompts / "axon.prompt.md"
            destination.write_text("User-owned prompt\n", encoding="utf-8")
            with (
                mock.patch.object(
                    wizard.pathlib.Path,
                    "home",
                    return_value=pathlib.Path(directory),
                ),
                mock.patch.object(
                    wizard.install_vscode_chat,
                    "resolve_prompt_directory",
                    return_value=prompts,
                ),
                mock.patch.object(wizard.bundle_sync, "refresh_common_bundle"),
            ):
                code = wizard.run_wizard(
                    ["--host", "vscode-chat", "--yes"], runtime=runtime
                )
            self.assertEqual(code, 1)
            self.assertEqual(
                destination.read_text(encoding="utf-8"), "User-owned prompt\n"
            )
            self.assertIn(
                "refusing to overwrite unowned prompt", "\n".join(runtime.output)
            )

    def test_invalid_utf8_prompt_is_reported_and_preserved(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        with tempfile.TemporaryDirectory() as directory:
            prompts = pathlib.Path(directory) / "prompts"
            prompts.mkdir()
            destination = prompts / "axon.prompt.md"
            original = b"\xff\xfeUser-owned prompt\n"
            destination.write_bytes(original)
            with (
                mock.patch.object(
                    wizard.pathlib.Path,
                    "home",
                    return_value=pathlib.Path(directory),
                ),
                mock.patch.object(
                    wizard.install_vscode_chat,
                    "resolve_prompt_directory",
                    return_value=prompts,
                ),
                mock.patch.object(wizard.bundle_sync, "refresh_common_bundle"),
            ):
                code = wizard.run_wizard(
                    ["--host", "vscode-chat", "--yes"], runtime=runtime
                )
            self.assertEqual(code, 1)
            self.assertEqual(destination.read_bytes(), original)
            output = "\n".join(runtime.output)
            self.assertIn("refusing to overwrite unowned prompt", output)
            self.assertNotIn("Traceback", output)

    def test_dry_run_does_not_sync_or_create_profile_files(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            prompts = root / "User" / "prompts"
            common_root = root / ".axon"
            with (
                mock.patch.object(
                    wizard.pathlib.Path, "home", return_value=root
                ),
                mock.patch.object(
                    wizard.install_vscode_chat,
                    "resolve_prompt_directory",
                    return_value=prompts,
                ),
                mock.patch.object(
                    wizard.bundle_sync, "refresh_common_bundle"
                ) as sync_bundle,
            ):
                code = wizard.run_wizard(
                    [
                        "--host", "vscode-chat", "--dry-run",
                        "--common-root", str(common_root),
                    ],
                    runtime=runtime,
                )
            self.assertEqual(code, 0)
            sync_bundle.assert_not_called()
            self.assertFalse(prompts.exists())
            output = "\n".join(runtime.output)
            self.assertIn(str((common_root / "copilot" / "axon").resolve()), output)
            self.assertIn(str(prompts), output)
            command_count = len(list((wizard.resolve_plugin_root() / "commands").glob("*.md")))
            self.assertIn(f"{command_count} AXON prompts", output)
            self.assertIn("Dry run", output)

    def test_declined_install_does_not_sync_or_write_prompt(self):
        wizard = load_wizard()
        runtime = QueueRuntime(["n"])
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            prompts = root / "User" / "prompts"
            with (
                mock.patch.object(
                    wizard.pathlib.Path, "home", return_value=root
                ),
                mock.patch.object(
                    wizard.install_vscode_chat,
                    "resolve_prompt_directory",
                    return_value=prompts,
                ),
                mock.patch.object(
                    wizard.bundle_sync, "refresh_common_bundle"
                ) as sync_bundle,
                mock.patch.object(
                    wizard.install_vscode_chat, "write_prompt_file"
                ) as write_prompt,
            ):
                code = wizard.run_wizard(
                    ["--host", "vscode-chat"], runtime=runtime
                )
            self.assertEqual(code, 0)
            sync_bundle.assert_not_called()
            write_prompt.assert_not_called()
            self.assertIn("Cancelled.", "\n".join(runtime.output))

    def test_all_target_does_not_select_optional_vscode_chat(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        selected = []
        with mock.patch.object(
            wizard, "dispatch_plugin_host",
            side_effect=lambda args, runtime: selected.append(args.host) or 0,
        ):
            code = wizard.run_wizard(["--host", "all", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertEqual(selected, ["claude", "codex", "copilot"])

    def test_interactive_menu_maps_vscode_chat_label_to_target(self):
        wizard = load_wizard()
        choice = next(
            number for number, host in wizard.HOST_MENU.items()
            if host == "vscode-chat"
        )
        runtime = QueueRuntime([choice])
        self.assertEqual(wizard.prompt_host(runtime), "vscode-chat")
        self.assertIn("VS Code Copilot Chat", "\n".join(runtime.output))


class InstallWizardValidationTests(HermeticInstallerTestCase):
    def test_project_mode_requires_target(self):
        wizard = load_wizard()
        with self.assertRaises(SystemExit):
            wizard.run_wizard(["--host", "cursor", "--mode", "project"], runtime=FakeRuntime())

    def test_all_project_mode_accepts_target(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            runtime = FakeRuntime()
            code = wizard.run_wizard(
                ["--host", "all", "--mode", "project", "--target", str(target), "--yes"],
                runtime=runtime,
            )
        self.assertEqual(code, 0)
        self.assertTrue(any("--target" in cmd for cmd in runtime.commands))

    def test_target_must_be_git_repository_for_project_mode(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as directory:
            parser = wizard.build_parser()
            with self.assertRaises(SystemExit):
                wizard.require_git_repository(pathlib.Path(directory), parser)

    def test_allows_global_all_without_target(self):
        wizard = load_wizard()
        args = wizard.build_parser().parse_args(["--host", "all", "--mode", "global", "--yes"])
        self.assertEqual(args.host, "all")
        self.assertEqual(args.mode, "global")

    def test_rejects_project_mode_for_plugin_hosts(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            with self.assertRaises(SystemExit):
                wizard.run_wizard(
                    ["--host", "claude", "--mode", "project", "--target", str(target)],
                    runtime=FakeRuntime(),
                )

    def test_allows_project_adapter_inside_marketplace_checkout(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        code = wizard.run_wizard(
            ["--host", "cursor", "--mode", "project", "--target", str(REPO_ROOT), "--yes"],
            runtime=runtime,
        )
        self.assertEqual(code, 0)
        self.assertTrue(any("install_cursor.py" in " ".join(cmd) for cmd in runtime.commands))

    def test_rejects_project_adapter_inside_plugin_source_tree(self):
        wizard = load_wizard()
        original_require_git_repository = wizard.require_git_repository
        wizard.require_git_repository = lambda target, parser: None
        try:
            with self.assertRaises(SystemExit):
                wizard.run_wizard(
                    ["--host", "cursor", "--mode", "project", "--target", str(ROOT), "--yes"],
                    runtime=FakeRuntime(),
                )
        finally:
            wizard.require_git_repository = original_require_git_repository

    def test_rejects_target_in_global_mode(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            with self.assertRaises(SystemExit):
                wizard.run_wizard(
                    ["--host", "cursor", "--mode", "global", "--target", str(target)],
                    runtime=FakeRuntime(),
                )


class InstallWizardDispatchTests(HermeticInstallerTestCase):
    def test_marketplace_hosts_sync_release_stable_common_bundles(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as directory:
            common_root = pathlib.Path(directory)
            for host in ("codex", "copilot"):
                bundle = wizard.refresh_marketplace_bundle(host, str(common_root))
                self.assertEqual(bundle, (common_root / host / "axon").resolve())
                self.assertTrue((bundle / "scripts" / "axon-state.cmd").is_file())
                self.assertTrue((bundle / "scripts" / "run_tests.py").is_file())
                self.assertTrue(
                    (bundle / "platforms" / "codex" / "sandbox-behavior.md").is_file()
                )

    def test_claude_remains_hook_native_without_stable_bundle_copy(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(wizard.refresh_marketplace_bundle("claude", directory))
            self.assertFalse((pathlib.Path(directory) / "claude" / "axon").exists())

    def test_declined_marketplace_refresh_does_not_create_stable_bundle(self):
        wizard = load_wizard()
        runtime = QueueRuntime(["n"], available=("codex",))
        with tempfile.TemporaryDirectory() as directory:
            args = wizard.build_parser().parse_args(
                [
                    "--host", "codex", "--mode", "global",
                    "--common-root", directory,
                ]
            )
            code = wizard.dispatch_plugin_host(args, runtime)
            self.assertEqual(code, 0)
            self.assertFalse((pathlib.Path(directory) / "codex" / "axon").exists())
            self.assertFalse(any("Stable AXON runtime:" in line for line in runtime.output))

    def test_declined_registered_refresh_does_not_create_stable_bundle(self):
        wizard = load_wizard()
        runtime = QueueRuntime(["n"], available=("copilot",))
        with tempfile.TemporaryDirectory() as directory:
            note = wizard.refresh_marketplace_host(
                "copilot",
                runtime,
                yes=False,
                common_root=directory,
                plugin_root=ROOT,
            )
            self.assertIn("Copilot", note)
            self.assertFalse((pathlib.Path(directory) / "copilot" / "axon").exists())
            self.assertFalse(any("Stable AXON runtime:" in line for line in runtime.output))

    def test_failed_registered_refresh_propagates_error(self):
        wizard = load_wizard()
        runtime = PrefixFailRuntime(
            ["codex", "plugin", "marketplace", "add"],
            available=("codex",),
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "codex.*failed"):
                wizard.refresh_marketplace_host(
                    "codex",
                    runtime,
                    common_root=directory,
                    plugin_root=ROOT,
                )
            self.assertFalse((pathlib.Path(directory) / "codex" / "axon").exists())

    def test_all_global_refreshes_common_and_plugin_hosts(self):
        wizard = load_wizard()
        runtime = FakeRuntime(available=("claude", "codex", "copilot"))
        with tempfile.TemporaryDirectory() as directory:
            common_root = pathlib.Path(directory)
            code = wizard.run_wizard(
                [
                    "--host", "all", "--mode", "global", "--yes",
                    "--common-root", str(common_root),
                ],
                runtime=runtime,
            )
            self.assertEqual(code, 0)
            for host in ("codex", "copilot"):
                bundle = common_root / host / "axon"
                self.assertTrue((bundle / "scripts" / "axon-state.cmd").is_file())
                self.assertTrue((bundle / "skills" / "task-state" / "SKILL.md").is_file())
                self.assertFalse(any(bundle.parent.glob(".axon.refresh-*")))
                self.assertFalse(any(bundle.parent.glob(".axon.backup-*")))
        self.assertTrue(any("refresh_all.py" in " ".join(cmd) for cmd in runtime.commands))
        self.assertTrue(any("--global" in cmd for cmd in runtime.commands))
        self.assertTrue(any(_head(cmd)[:3] == ["claude", "plugin", "install"] for cmd in runtime.commands))
        self.assertTrue(any(_head(cmd)[:3] == ["codex", "plugin", "add"] for cmd in runtime.commands))
        self.assertTrue(any(_head(cmd)[:3] == ["copilot", "plugin", "install"] for cmd in runtime.commands))

    def test_all_host_prompt_matches_actual_host_count(self):
        wizard = load_wizard()
        self.assertEqual(
            len([host for host in wizard.HOSTS if host != "all"]),
            len(wizard.core.HOSTS) + 1,
        )
        runtime = QueueRuntime(["n"])
        wizard.run_wizard(["--host", "all", "--mode", "global"], runtime=runtime)
        prompt_line = next(line for line in runtime.output if "supported AI hosts" in line)
        self.assertIn("all 6 supported AI hosts", prompt_line)

    def test_hosts_derive_from_core_registry(self):
        wizard = load_wizard()
        from axon_state import core
        self.assertEqual(wizard.HOSTS, ("all",) + core.HOSTS + ("vscode-chat",))
        self.assertIn("gemini", wizard.HOSTS)
        self.assertIn("copilot", wizard.HOSTS)
        # Gemini CLI is an adapter (project) host like Cursor/Antigravity.
        self.assertIn("gemini", wizard.PROJECT_HOSTS)

    def test_cursor_global_calls_cursor_global_installer(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        code = wizard.run_wizard(["--host", "cursor", "--mode", "global", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertEqual(len(runtime.commands), 1)
        command = runtime.commands[0]
        self.assertTrue(any("install_cursor.py" in part for part in command))
        self.assertIn("--global", command)
        self.assertNotIn("--target", command)

    def test_antigravity_global_calls_antigravity_global_installer(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        code = wizard.run_wizard(
            ["--host", "antigravity", "--mode", "global", "--yes"],
            runtime=runtime,
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(runtime.commands), 1)
        command = runtime.commands[0]
        self.assertTrue(any("install_antigravity.py" in part for part in command))
        self.assertIn("--global", command)
        self.assertNotIn("--target", command)

    def test_cursor_project_calls_install_cursor(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            code = wizard.run_wizard(
                ["--host", "cursor", "--mode", "project", "--target", str(target), "--yes"],
                runtime=runtime,
            )
        self.assertEqual(code, 0)
        self.assertTrue(any("install_cursor.py" in " ".join(cmd) for cmd in runtime.commands))
        self.assertFalse(any("--global" in cmd for cmd in runtime.commands))

    def test_antigravity_project_calls_install_antigravity(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            code = wizard.run_wizard(
                ["--host", "antigravity", "--mode", "project", "--target", str(target), "--yes"],
                runtime=runtime,
        )
        self.assertEqual(code, 0)
        self.assertTrue(any("install_antigravity.py" in " ".join(cmd) for cmd in runtime.commands))
        self.assertFalse(any("--global" in cmd for cmd in runtime.commands))

    def test_gemini_global_calls_gemini_global_installer(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        code = wizard.run_wizard(["--host", "gemini", "--mode", "global", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertEqual(len(runtime.commands), 1)
        command = runtime.commands[0]
        self.assertTrue(any("install_gemini.py" in part for part in command))
        self.assertIn("--global", command)
        self.assertNotIn("--target", command)

    def test_gemini_project_calls_install_gemini(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            code = wizard.run_wizard(
                ["--host", "gemini", "--mode", "project", "--target", str(target), "--yes"],
                runtime=runtime,
            )
        self.assertEqual(code, 0)
        self.assertTrue(any("install_gemini.py" in " ".join(cmd) for cmd in runtime.commands))
        self.assertFalse(any("--global" in cmd for cmd in runtime.commands))

    def test_prompt_host_menu_lists_all_hosts_in_core_order(self):
        wizard = load_wizard()
        from axon_state import core
        # Selecting the number for each host must return that exact host.
        for index, host in enumerate(core.HOSTS, start=1):
            runtime = QueueRuntime([str(index)])
            self.assertEqual(wizard.prompt_host(runtime), host)
            menu = "\n".join(runtime.output)
            self.assertIn(f"{index}. {core.HOST_LABELS[host]}", menu)
        # The hint reflects the real host count, not a hardcoded 0-5.
        runtime = QueueRuntime(["q"])
        wizard.prompt_host(runtime)
        self.assertTrue(
            any(f"0-{len(core.HOSTS) + 1}" in line for line in runtime.output)
        )

    def test_project_dispatch_confirms_before_forwarding_yes(self):
        wizard = load_wizard()
        runtime = QueueRuntime([""])
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            code = wizard.run_wizard(
                ["--host", "cursor", "--mode", "project", "--target", str(target)],
                runtime=runtime,
            )
        self.assertEqual(code, 0)
        self.assertIn("--yes", runtime.commands[0])
        self.assertIn("Proceed? [Y/n]: ", runtime.output)

    def test_project_dispatch_can_cancel_without_changes(self):
        wizard = load_wizard()
        runtime = QueueRuntime(["n"])
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            code = wizard.run_wizard(
                ["--host", "antigravity", "--mode", "project", "--target", str(target)],
                runtime=runtime,
            )
        self.assertEqual(code, 0)
        self.assertFalse(runtime.commands)

    def test_claude_missing_cli_prints_manual_commands(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        code = wizard.run_wizard(["--host", "claude", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertFalse(runtime.commands)
        self.assertIn("claude plugin marketplace add", "\n".join(runtime.output))

    def test_codex_available_cli_runs_plugin_commands(self):
        wizard = load_wizard()
        runtime = FakeRuntime(available=("codex",))
        with tempfile.TemporaryDirectory() as directory:
            code = wizard.run_wizard(
                ["--host", "codex", "--yes", "--common-root", directory],
                runtime=runtime,
            )
            stable_shim = pathlib.Path(directory) / "codex" / "axon" / "scripts" / "axon-state.cmd"
            self.assertTrue(stable_shim.is_file())
        self.assertEqual(code, 0)
        self.assertTrue(
            any(_head(cmd)[:4] == ["codex", "plugin", "marketplace", "add"] for cmd in runtime.commands)
        )
        self.assertTrue(any(_head(cmd)[:3] == ["codex", "plugin", "add"] for cmd in runtime.commands))

    def test_default_common_root_is_hermetic_when_home_is_unwritable(self):
        wizard = load_wizard()
        runtime = FakeRuntime(available=("codex",))
        code = wizard.run_wizard(["--host", "codex", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertTrue(
            (self.common_root / "codex" / "axon" / "scripts" / "axon-state.cmd").is_file()
        )
        self.assertTrue((self.common_root / "installs.json").is_file())
        self.home_lookup.assert_not_called()
        self.assertFalse((self.unwritable_home / ".axon").exists())

    def test_copilot_missing_cli_prints_manual_commands(self):
        wizard = load_wizard()
        runtime = FakeRuntime()
        code = wizard.run_wizard(["--host", "copilot", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertFalse(runtime.commands)
        self.assertIn("copilot plugin marketplace add", "\n".join(runtime.output))

    def test_copilot_available_cli_runs_plugin_commands(self):
        wizard = load_wizard()
        runtime = FakeRuntime(available=("copilot",))
        with tempfile.TemporaryDirectory() as directory:
            code = wizard.run_wizard(
                ["--host", "copilot", "--yes", "--common-root", directory],
                runtime=runtime,
            )
            stable_shim = pathlib.Path(directory) / "copilot" / "axon" / "scripts" / "axon-state.cmd"
            self.assertTrue(stable_shim.is_file())
        self.assertEqual(code, 0)
        self.assertTrue(
            any(_head(cmd)[:4] == ["copilot", "plugin", "marketplace", "add"] for cmd in runtime.commands)
        )
        self.assertTrue(any(_head(cmd)[:3] == ["copilot", "plugin", "install"] for cmd in runtime.commands))

    def test_copilot_refresh_removes_cached_plugin_before_install(self):
        wizard = load_wizard()
        runtime = FakeRuntime(available=("copilot",))
        code = wizard.run_wizard(["--host", "copilot", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertTrue(any(_head(cmd)[:3] == ["copilot", "plugin", "uninstall"] for cmd in runtime.commands))
        uninstall_index = next(
            i for i, cmd in enumerate(runtime.commands) if _head(cmd)[:3] == ["copilot", "plugin", "uninstall"]
        )
        install_index = next(
            i for i, cmd in enumerate(runtime.commands) if _head(cmd)[:3] == ["copilot", "plugin", "install"]
        )
        self.assertLess(uninstall_index, install_index)

    def test_marketplace_install_failure_prints_windows_remediation(self):
        wizard = load_wizard()
        runtime = PrefixFailRuntime(["copilot", "plugin", "install"], available=("copilot",))
        with mock.patch.object(wizard, "is_windows", return_value=True), mock.patch.dict(
            os.environ, {"LOCALAPPDATA": "C:\\Users\\tester\\AppData\\Local"}
        ):
            code = wizard.run_wizard(["--host", "copilot", "--yes"], runtime=runtime)
        self.assertEqual(code, 1)
        joined = "\n".join(runtime.output)
        self.assertIn("copilot plugin install failed.", joined)
        self.assertIn("file-lock or permission", joined)
        self.assertIn(".extracting-*", joined)
        self.assertIn("copilot --version", joined)
        self.assertIn("C:\\Users\\tester\\AppData\\Local\\copilot", joined)

    def test_marketplace_install_failure_prints_generic_remediation_off_windows(self):
        wizard = load_wizard()
        runtime = PrefixFailRuntime(["copilot", "plugin", "install"], available=("copilot",))
        with mock.patch.object(wizard, "is_windows", return_value=False):
            code = wizard.run_wizard(["--host", "copilot", "--yes"], runtime=runtime)
        self.assertEqual(code, 1)
        joined = "\n".join(runtime.output)
        self.assertIn("copilot plugin install failed.", joined)
        self.assertIn("write to its plugin directory", joined)
        self.assertNotIn(".extracting-*", joined)

    def test_tolerated_marketplace_add_failure_does_not_trigger_hint(self):
        wizard = load_wizard()
        runtime = PrefixFailRuntime(
            ["copilot", "plugin", "marketplace", "add"], available=("copilot",)
        )
        with mock.patch.object(wizard, "is_windows", return_value=True):
            code = wizard.run_wizard(["--host", "copilot", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertNotIn("plugin install failed.", "\n".join(runtime.output))

    def test_plugin_host_requires_confirmation_without_yes(self):
        wizard = load_wizard()
        runtime = QueueRuntime(["n"], available=("codex",))
        code = wizard.run_wizard(["--host", "codex"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertFalse(runtime.commands)
        self.assertIn("Proceed? [Y/n]: ", runtime.output)

    def test_plugin_host_runs_after_interactive_confirmation(self):
        wizard = load_wizard()
        runtime = QueueRuntime([""], available=("claude",))
        code = wizard.run_wizard(["--host", "claude"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertTrue(
            any(_head(cmd)[:4] == ["claude", "plugin", "marketplace", "add"] for cmd in runtime.commands)
        )
        self.assertTrue(any(_head(cmd)[:3] == ["claude", "plugin", "uninstall"] for cmd in runtime.commands))
        self.assertTrue(any(_head(cmd)[:3] == ["claude", "plugin", "install"] for cmd in runtime.commands))

    def test_missing_cleanup_command_does_not_crash(self):
        wizard = load_wizard()
        runtime = MissingCommandRuntime(available=("claude",))
        code = wizard.run_wizard(["--host", "claude", "--yes"], runtime=runtime)
        self.assertEqual(code, 127)
        self.assertIn(
            "Cleanup command was not needed or command was not found; continuing.",
            runtime.output,
        )

    def test_codex_refresh_removes_cached_plugin_before_install(self):
        wizard = load_wizard()
        runtime = FakeRuntime(available=("codex",))
        code = wizard.run_wizard(["--host", "codex", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertTrue(any(_head(cmd)[:3] == ["codex", "plugin", "remove"] for cmd in runtime.commands))
        self.assertTrue(
            any(_head(cmd)[:4] == ["codex", "plugin", "marketplace", "remove"] for cmd in runtime.commands)
        )
        self.assertTrue(any(_head(cmd)[:3] == ["codex", "plugin", "add"] for cmd in runtime.commands))

    def test_claude_refresh_continues_when_marketplace_is_already_registered(self):
        wizard = load_wizard()
        runtime = PrefixFailRuntime(
            ["claude", "plugin", "marketplace", "add"],
            available=("claude",),
        )
        code = wizard.run_wizard(["--host", "claude", "--yes"], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertTrue(any(_head(cmd)[:3] == ["claude", "plugin", "install"] for cmd in runtime.commands))

    def test_marketplace_commands_run_pathext_resolved_binary(self):
        wizard = load_wizard()
        for host in ("claude", "codex", "copilot"):
            with self.subTest(host=host):
                runtime = ShimRuntime(available=(host,))
                with tempfile.TemporaryDirectory() as directory:
                    code = wizard.run_wizard(
                        ["--host", host, "--yes", "--common-root", directory],
                        runtime=runtime,
                    )
                self.assertEqual(code, 0)
                resolved = f"C:\\tools\\{host}.cmd"
                self.assertTrue(runtime.commands)
                for cmd in runtime.commands:
                    self.assertEqual(
                        cmd[0], resolved,
                        f"{host}: expected resolved shim path, got {cmd[0]!r}",
                    )

    def test_manual_command_quotes_marketplace_paths_with_spaces(self):
        wizard = load_wizard()
        rendered = wizard.format_command(
            ["claude", "plugin", "marketplace", "add", "/tmp/local marketplace"]
        )
        self.assertIn(
            rendered,
            {
                "claude plugin marketplace add '/tmp/local marketplace'",
                'claude plugin marketplace add "/tmp/local marketplace"',
            },
        )


class InstallWizardInteractiveTests(HermeticInstallerTestCase):
    @staticmethod
    def menu_choice(wizard, host):
        return next(choice for choice, mapped_host in wizard.HOST_MENU.items() if mapped_host == host)

    def test_interactive_adapter_hosts_and_all_prompt_for_global_mode_only(self):
        wizard = load_wizard()
        for host in ("all", "cursor", "antigravity", "gemini"):
            with self.subTest(host=host):
                runtime = QueueRuntime([self.menu_choice(wizard, host), "1"])
                code = wizard.run_wizard([], runtime=runtime)
                self.assertEqual(code, 0)
                self.assertEqual(
                    runtime.output.count("Choose [1/2/q, Enter=global]: "),
                    1,
                )
                self.assertFalse(any(line.startswith("Project root ") for line in runtime.output))
                self.assertNotIn("Proceed? [Y/n]: ", runtime.output)
                self.assertTrue(any("--global" in command for command in runtime.commands))
                self.assertFalse(any("--target" in command for command in runtime.commands))
                self.assertFalse(runtime.answers)

    def test_interactive_adapter_hosts_and_all_prompt_for_project_target_only(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            (target / ".git").mkdir()
            for host in ("all", "cursor", "antigravity", "gemini"):
                with self.subTest(host=host):
                    runtime = QueueRuntime(
                        [self.menu_choice(wizard, host), "2", str(target)]
                    )
                    code = wizard.run_wizard([], runtime=runtime)
                    self.assertEqual(code, 0)
                    self.assertEqual(
                        runtime.output.count("Choose [1/2/q, Enter=global]: "),
                        1,
                    )
                    self.assertEqual(
                        sum(line.startswith("Project root ") for line in runtime.output),
                        1,
                    )
                    self.assertNotIn("Proceed? [Y/n]: ", runtime.output)
                    self.assertTrue(any("--target" in command for command in runtime.commands))
                    self.assertFalse(any("--global" in command for command in runtime.commands))
                    self.assertFalse(runtime.answers)

    def test_quit_from_mode_menu_cancels_without_target_or_changes(self):
        wizard = load_wizard()
        for host in ("all", "cursor", "antigravity", "gemini"):
            with self.subTest(host=host):
                runtime = QueueRuntime([self.menu_choice(wizard, host), "q"])
                code = wizard.run_wizard([], runtime=runtime)
                self.assertEqual(code, 0)
                self.assertFalse(runtime.commands)
                self.assertIn("Cancelled.", runtime.output)
                self.assertFalse(any(line.startswith("Project root ") for line in runtime.output))
                self.assertNotIn("Proceed? [Y/n]: ", runtime.output)
                self.assertFalse(runtime.answers)

    def test_eof_from_mode_or_project_target_cancels_without_changes(self):
        wizard = load_wizard()
        choice = self.menu_choice(wizard, "cursor")
        for answers in ([choice], [choice, "2"]):
            with self.subTest(answers=answers):
                runtime = EOFQueueRuntime(answers)
                code = wizard.run_wizard([], runtime=runtime)
                self.assertEqual(code, 0)
                self.assertFalse(runtime.commands)
                self.assertIn("Cancelled.", runtime.output)

    def test_invalid_mode_choice_reprompts_and_can_cancel(self):
        wizard = load_wizard()
        runtime = QueueRuntime([self.menu_choice(wizard, "cursor"), "invalid", "q"])
        code = wizard.run_wizard([], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertFalse(runtime.commands)
        self.assertIn("Invalid choice.", runtime.output)

    def test_invalid_host_choice_reprompts_instead_of_crashing(self):
        wizard = load_wizard()
        runtime = QueueRuntime(["invalid", "q"])
        code = wizard.run_wizard([], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertFalse(runtime.commands)
        self.assertIn("Invalid choice.", runtime.output)

    def test_quit_from_host_menu_cancels_without_changes(self):
        wizard = load_wizard()
        runtime = QueueRuntime(["q"])
        code = wizard.run_wizard([], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertFalse(runtime.commands)

    def test_empty_host_choice_defaults_to_all(self):
        wizard = load_wizard()
        runtime = QueueRuntime(["", ""])
        code = wizard.run_wizard([], runtime=runtime)
        self.assertEqual(code, 0)
        self.assertTrue(any("refresh_all.py" in " ".join(cmd) for cmd in runtime.commands))
        self.assertTrue(any("--global" in command for command in runtime.commands))
        self.assertFalse(any(line.startswith("Project root ") for line in runtime.output))


class MarketplaceRootWorktreeTests(unittest.TestCase):
    """TASK-151: `/axon:ship` deletes the task worktree right after the merge, and
    the `refresh-all-ai` effect runs `install_wizard.py` from inside that worktree
    (the engine passes the task worktree as the effect payload's `repoRoot`, which
    is correct for the bump effects). The wizard located itself from `__file__`, so
    it registered `.worktrees/TASK-NNN` as the marketplace source for claude,
    codex, and copilot alike. Minutes later the cleanup step removed that
    directory, leaving the user's config pointing at a path that no longer exists —
    AXON simply vanished from the host after every single ship.

    A marketplace root is written into user config and outlives the process that
    wrote it, so a disposable path must never end up there, no matter who invokes
    the wizard or from where.
    """

    def _git(self, cwd, *args):
        subprocess.run(
            ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
            cwd=str(cwd),
            check=True,
            capture_output=True,
            text=True,
        )

    def _repo_with_worktree(self, tmp):
        main = pathlib.Path(tmp) / "repo"
        (main / "plugins" / "axon" / "scripts").mkdir(parents=True)
        (main / "plugins" / "axon" / "scripts" / ".keep").write_text("", encoding="utf-8")
        self._git(main, "init", "-b", "main")
        self._git(main, "add", "-A")
        self._git(main, "commit", "-m", "seed")
        linked = pathlib.Path(tmp) / "repo" / ".worktrees" / "TASK-999"
        self._git(main, "worktree", "add", "-b", "task", str(linked))
        return main, linked

    def test_linked_worktree_resolves_to_the_main_worktree(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as tmp:
            main, linked = self._repo_with_worktree(tmp)
            resolved = wizard.marketplace_root(plugin_root=linked / "plugins" / "axon")
            self.assertEqual(
                resolved.resolve(),
                main.resolve(),
                "a linked worktree is deleted right after ship; registering it as "
                "the marketplace source breaks the host every time",
            )

    def test_normal_checkout_is_unchanged(self):
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as tmp:
            main, _ = self._repo_with_worktree(tmp)
            resolved = wizard.marketplace_root(plugin_root=main / "plugins" / "axon")
            self.assertEqual(resolved.resolve(), main.resolve())

    def test_non_git_directory_keeps_the_path_derived_answer(self):
        """This runs on the install path, so a missing/failing `git` must degrade to
        the old behaviour rather than raise."""
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as tmp:
            plain = pathlib.Path(tmp) / "plain"
            (plain / "plugins" / "axon").mkdir(parents=True)
            resolved = wizard.marketplace_root(plugin_root=plain / "plugins" / "axon")
            self.assertEqual(resolved.resolve(), plain.resolve())

    def test_relative_git_common_dir_is_resolved_not_discarded(self):
        """Review finding: the first cut asked for `--path-format=absolute`, a flag
        added in Git 2.31. On anything older `rev-parse` errors, the code lands in
        the soft-fail branch, and the caller silently gets the worktree back — the
        exact bug, restored, on someone else's machine. `--git-common-dir` returns a
        path relative to the queried directory on every Git version, so the answer
        must be normalised rather than required to be absolute."""
        wizard = load_wizard()
        with tempfile.TemporaryDirectory() as tmp:
            main, linked = self._repo_with_worktree(tmp)
            captured = {}
            real_run = subprocess.run

            def fake_run(cmd, **kwargs):
                captured["cmd"] = cmd
                return real_run(cmd, **kwargs)

            with mock.patch.object(wizard.subprocess, "run", fake_run):
                resolved = wizard.marketplace_root(
                    plugin_root=linked / "plugins" / "axon"
                )
            self.assertNotIn("--path-format=absolute", captured["cmd"])
            self.assertEqual(resolved.resolve(), main.resolve())

    def test_default_answer_is_a_durable_root_not_a_worktree(self):
        """Asserting `== REPO_ROOT` would be wrong, and instructively so: this suite
        itself usually runs from a task worktree, where `REPO_ROOT` *is* the
        disposable path. Assert the properties that actually matter — the root
        survives the ship and really is a marketplace."""
        wizard = load_wizard()
        resolved = wizard.marketplace_root().resolve()
        self.assertNotIn(
            ".worktrees",
            resolved.parts,
            "a marketplace root inside .worktrees/ is deleted by ship cleanup",
        )
        self.assertTrue((resolved / ".claude-plugin" / "marketplace.json").is_file())


class InstallWizardLauncherTests(unittest.TestCase):
    def test_launchers_exist_and_delegate_to_python_wizard(self):
        sh_path = SCRIPTS / "install-axon.sh"
        sh = sh_path.read_text(encoding="utf-8")
        ps1 = (SCRIPTS / "install-axon.ps1").read_text(encoding="utf-8")
        bat = (SCRIPTS / "install-axon.bat").read_text(encoding="utf-8")
        self.assertIn("install_wizard.py", sh)
        self.assertIn("python3", sh)
        self.assertTrue(sh_path.stat().st_mode & 0o111)
        self.assertIn("install_wizard.py", ps1)
        self.assertIn("powershell", bat.lower())
        self.assertIn("install-axon.ps1", bat)


class CopilotPluginManifestTests(unittest.TestCase):
    def test_copilot_plugin_manifest_is_valid_and_points_at_shared_dirs(self):
        import json

        manifest_path = ROOT / ".copilot-plugin" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "axon")
        # Paths in plugin.json are relative to the plugin root (ROOT), not the .copilot-plugin/
        # subfolder the manifest itself lives in -- same convention .codex-plugin/plugin.json uses.
        for field, expected_dir in (("skills", "skills"), ("commands", "commands"), ("agents", "agents")):
            self.assertIn(field, manifest)
            resolved = (ROOT / manifest[field]).resolve()
            self.assertEqual(resolved, (ROOT / expected_dir).resolve())


class InstallWizardDocsTests(unittest.TestCase):
    def test_getting_started_leads_with_wizard(self):
        doc = (REPO_ROOT / "docs" / "vi" / "02-getting-started.md").read_text(encoding="utf-8")
        self.assertIn("install-axon.sh", doc)
        self.assertIn("install-axon.ps1", doc)
        self.assertIn("install-axon.bat", doc)
        self.assertIn("10-platform-support.md", doc)

    def test_platform_support_explains_global_and_project_modes(self):
        doc = (REPO_ROOT / "docs" / "vi" / "10-platform-support.md").read_text(encoding="utf-8")
        self.assertIn("global", doc.lower())
        self.assertIn("project-local", doc)
        for host in ("Claude Code", "OpenAI Codex", "Google Antigravity", "Cursor", "GitHub Copilot"):
            self.assertIn(host, doc)

    def test_marketplace_host_docs_use_wizard_to_create_stable_runtimes(self):
        docs = {
            "README.md": (REPO_ROOT / "README.md").read_text(encoding="utf-8"),
            "02-getting-started.md": (
                REPO_ROOT / "docs" / "vi" / "02-getting-started.md"
            ).read_text(encoding="utf-8"),
            "10-platform-support.md": (
                REPO_ROOT / "docs" / "vi" / "10-platform-support.md"
            ).read_text(encoding="utf-8"),
        }
        for name, doc in docs.items():
            with self.subTest(document=name, host="codex"):
                self.assertIn(
                    "install_wizard.py --host codex --mode global --yes",
                    doc,
                )
                self.assertIn("~/.axon/codex/axon", doc)
            with self.subTest(document=name, host="copilot"):
                self.assertIn(
                    "install_wizard.py --host copilot --mode global --yes",
                    doc,
                )
                self.assertIn("~/.axon/copilot/axon", doc)


if __name__ == "__main__":
    unittest.main()
