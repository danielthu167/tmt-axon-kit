"""Tests for the Gemini CLI adapter installer.

Gemini CLI is a distinct host from Antigravity; both merge into GEMINI.md but with
different scoped markers, so the two adapters must coexist without clobbering.
"""

import contextlib
import importlib.util
import io
import pathlib
import subprocess
import sys
import tempfile
try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None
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


class GeminiInstallTests(unittest.TestCase):
    def test_install_global_writes_commands_and_scoped_gemini(self):
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            commands_dir, gemini = install_gemini.install_global(
                ROOT,
                common_root=str(base / "common"),
                commands_root=str(base / "commands"),
                gemini_path=str(base / "GEMINI.md"),
            )
            self.assertEqual(commands_dir, (base / "commands").resolve())
            command_names = {p.stem for p in (ROOT / "commands").glob("*.md")}
            written = {p.stem.removeprefix("axon-") for p in commands_dir.glob("axon-*.toml")}
            self.assertEqual(written, command_names - {"axon"})
            self.assertTrue((commands_dir / "axon.toml").is_file())
            self.assertTrue((commands_dir / "axon-plan.toml").is_file())
            self.assertIn(
                'description = "Run the AXON Kit plan workflow"',
                (commands_dir / "axon-plan.toml").read_text(encoding="utf-8"),
            )

            text = gemini.read_text(encoding="utf-8")
            self.assertEqual(text.count("axon:gemini-cli:start"), 1)
            self.assertEqual(text.count("axon:gemini-cli:end"), 1)

    def test_idempotent_gemini_merge(self):
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            gemini_path = base / "GEMINI.md"
            for _ in range(2):
                install_gemini.install_global(
                    ROOT,
                    common_root=str(base / "common"),
                    commands_root=str(base / "commands"),
                    gemini_path=str(gemini_path),
                )
            text = gemini_path.read_text(encoding="utf-8")
            self.assertEqual(text.count("axon:gemini-cli:start"), 1)

    def test_coexists_with_antigravity_block(self):
        install_gemini = load("install_gemini")
        install_antigravity = load("install_antigravity")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            gemini_path = base / "GEMINI.md"
            common_root = str(base / "common")

            install_antigravity.install_global(
                ROOT,
                common_root=common_root,
                workflows_root=str(base / "wf"),
                gemini_path=str(gemini_path),
            )
            install_gemini.install_global(
                ROOT,
                common_root=common_root,
                commands_root=str(base / "commands"),
                gemini_path=str(gemini_path),
            )
            text = gemini_path.read_text(encoding="utf-8")
            # Both scoped blocks present exactly once — neither overwrote the other.
            self.assertEqual(text.count("axon:antigravity:start"), 1)
            self.assertEqual(text.count("axon:gemini-cli:start"), 1)

    def test_project_install_writes_into_dot_gemini(self):
        install_gemini = load("install_gemini")
        reg = load("install_registry")
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            subprocess.run(["git", "-C", str(target), "init", "-q"], check=True)
            common = str(target / "common")
            commands_dir, gemini = install_gemini.install(
                target, ROOT, common_root=common,
            )
            self.assertEqual(commands_dir, target / ".gemini" / "commands")
            self.assertTrue((commands_dir / "axon.toml").is_file())
            self.assertEqual(gemini, target / "GEMINI.md")

            # Generated entrypoints are excluded from Git (machine-local paths).
            exclude = target / ".git" / "info" / "exclude"
            self.assertIn("/.gemini/commands/", exclude.read_text(encoding="utf-8"))

            # Registry records the repo ROOT, not the commands dir, so an
            # --all-registered refresh re-installs into the same place.
            entry = next(e for e in reg.load_registry(common) if e["host"] == "gemini")
            self.assertEqual(pathlib.Path(entry["path"]).resolve(), target.resolve())

    def test_install_migrates_only_axon_legacy_markdown_commands(self):
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            commands = base / "commands"
            commands.mkdir()
            legacy = commands / "axon-plan.md"
            legacy.write_text(
                "---\n"
                "description: \"Run the AXON Kit plan workflow\"\n"
                "---\n\n"
                "Use AXON Kit command `plan` with the arguments supplied after this command name.\n\n"
                "Read `/previous/axon/commands/plan.md` completely, then follow it. Load referenced\n"
                "skills from `/previous/axon/skills/`. Present any choice with the native `ask_user` tool.\n"
                "Treat `/previous/axon` as the stable literal AXON root and invoke\n"
                "`/previous/axon/scripts/axon-state.cmd --repo . ...` without shell variables.\n",
                encoding="utf-8",
            )
            user_command = commands / "custom.md"
            user_command.write_text("keep", encoding="utf-8")

            install_gemini.install_global(
                ROOT,
                common_root=str(base / "common"),
                commands_root=str(commands),
                gemini_path=str(base / "GEMINI.md"),
            )

            self.assertFalse(legacy.exists())
            self.assertTrue((commands / "axon-plan.toml").is_file())
            self.assertEqual(user_command.read_text(encoding="utf-8"), "keep")

    def test_install_preserves_user_owned_canonical_legacy_name(self):
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            commands = base / "commands"
            commands.mkdir()
            user_command = commands / "axon-plan.md"
            user_command.write_text("# My customized plan command", encoding="utf-8")

            install_gemini.install_global(
                ROOT,
                common_root=str(base / "common"),
                commands_root=str(commands),
                gemini_path=str(base / "GEMINI.md"),
            )

            self.assertEqual(user_command.read_text(encoding="utf-8"), "# My customized plan command")
            self.assertTrue((commands / "axon-plan.toml").is_file())

    def test_install_preserves_a_customized_copy_of_the_legacy_template(self):
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            commands = base / "commands"
            commands.mkdir()
            user_command = commands / "axon-plan.md"
            user_content = (
                "---\n"
                "description: \"Run the AXON Kit plan workflow\"\n"
                "---\n\n"
                "Use AXON Kit command `plan` with the arguments supplied after this command name.\n\n"
                "Read `/previous/axon/commands/plan.md` completely, then follow it. Load referenced\n"
                "skills from `/previous/axon/skills/`. Present any choice with the native `ask_user` tool.\n"
                "Treat `/previous/axon` as the stable literal AXON root and invoke\n"
                "`/previous/axon/scripts/axon-state.cmd --repo . ...` without shell variables.\n\n"
                "# User-specific deployment instruction\n"
            )
            user_command.write_text(user_content, encoding="utf-8")

            install_gemini.install_global(
                ROOT,
                common_root=str(base / "common"),
                commands_root=str(commands),
                gemini_path=str(base / "GEMINI.md"),
            )

            self.assertEqual(user_command.read_text(encoding="utf-8"), user_content)

    def test_generated_command_is_valid_toml_with_argument_forwarding_guidance(self):
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            commands, _ = install_gemini.install_global(
                ROOT,
                common_root=str(base / "common"),
                commands_root=str(base / "commands"),
                gemini_path=str(base / "GEMINI.md"),
            )
            if tomllib is None:
                self.skipTest("tomllib / tomli not available on Python < 3.11")
            rendered = tomllib.loads((commands / "axon-plan.toml").read_text(encoding="utf-8"))
            self.assertEqual(rendered["description"], "Run the AXON Kit plan workflow")
            self.assertIn("arguments supplied after this command name", rendered["prompt"])
            bundle = install_gemini.resolve_common_bundle(str(base / "common"))
            for path in commands.glob("axon*.toml"):
                prompt = tomllib.loads(path.read_text(encoding="utf-8"))["prompt"]
                command = "axon" if path.stem == "axon" else path.stem.removeprefix("axon-")
                command_marker = f"{bundle}/commands/{command}.md"
                for skill in ("using-axon", "interaction-contract"):
                    reference = bundle / "skills" / skill / "SKILL.md"
                    self.assertTrue(reference.is_file(), str(reference))
                    self.assertIn(str(reference), prompt)
                    self.assertLess(prompt.index(str(reference)), prompt.index(command_marker))

    def test_generated_command_is_valid_toml_for_a_windows_bundle_path(self):
        # A Windows common bundle is a backslash path, and TOML basic strings ("""…""")
        # process escapes: `\U` there demands 8 hex digits and the file stops parsing,
        # so Gemini CLI would discover zero AXON commands. Render the real template
        # directly — the bundle path cannot be created on this filesystem.
        install_gemini = load("install_gemini")
        template = (ROOT / "platforms/gemini/command-template.toml").read_text(encoding="utf-8")
        bundle = "C:\\Users\\me\\.axon\\gemini\\axon"
        with tempfile.TemporaryDirectory() as directory:
            commands = pathlib.Path(directory) / "commands"
            install_gemini._write_commands(commands, template, bundle)
            if tomllib is None:
                self.skipTest("tomllib / tomli not available on Python < 3.11")
            rendered = tomllib.loads((commands / "axon-plan.toml").read_text(encoding="utf-8"))
            self.assertEqual(rendered["description"], "Run the AXON Kit plan workflow")
            self.assertIn(f"{bundle}/commands/plan.md", rendered["prompt"])
            self.assertIn(f"{bundle}/scripts/axon-state.cmd", rendered["prompt"])

    def test_install_preserves_a_user_owned_toml_and_its_legacy_markdown(self):
        # `.toml` is Gemini CLI's own custom-command format and AXON never wrote one
        # before this adapter, so an existing axon*.toml is user-authored by
        # definition. Overwriting it would destroy the only file the host reads.
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            commands = base / "commands"
            commands.mkdir()
            user_toml = commands / "axon-plan.toml"
            user_content = 'description = "my own plan command"\n\nprompt = "do it my way"\n'
            user_toml.write_text(user_content, encoding="utf-8")
            legacy = commands / "axon-plan.md"
            legacy.write_text(
                "---\n"
                "description: \"Run the AXON Kit plan workflow\"\n"
                "---\n\n"
                "Use AXON Kit command `plan` with the arguments supplied after this command name.\n\n"
                "Read `/previous/axon/commands/plan.md` completely, then follow it. Load referenced\n"
                "skills from `/previous/axon/skills/`. Present any choice with the native `ask_user` tool.\n"
                "Treat `/previous/axon` as the stable literal AXON root and invoke\n"
                "`/previous/axon/scripts/axon-state.cmd --repo . ...` without shell variables.\n",
                encoding="utf-8",
            )

            with contextlib.redirect_stderr(io.StringIO()) as captured:
                install_gemini.install_global(
                    ROOT,
                    common_root=str(base / "common"),
                    commands_root=str(commands),
                    gemini_path=str(base / "GEMINI.md"),
                )
            self.assertIn("axon-plan.toml", captured.getvalue())

            self.assertEqual(user_toml.read_text(encoding="utf-8"), user_content)
            # The superseded .md is the user's only working entrypoint for that name
            # now, so it must survive too.
            self.assertTrue(legacy.is_file())
            # Unclaimed names are still installed.
            self.assertTrue((commands / "axon-ship.toml").is_file())

    def test_install_reclaims_its_own_generated_toml_when_the_bundle_moves(self):
        # Re-pointing at a new bundle is the whole job of a refresh. Asserting only
        # that the marker survives would pass even if AXON refused to reclaim its own
        # file and left all 26 commands aimed at a bundle that no longer exists.
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            commands = base / "commands"
            for bundle in ("common-a", "common-b"):
                install_gemini.install_global(
                    ROOT,
                    common_root=str(base / bundle),
                    commands_root=str(commands),
                    gemini_path=str(base / "GEMINI.md"),
                )
            # Every command, not just the one we happen to look at: a partial reclaim
            # leaves the rest aimed at a bundle that no longer exists.
            written = sorted(commands.glob("axon*.toml"))
            self.assertGreater(len(written), 1)
            new_bundle = str(install_gemini.resolve_common_bundle(str(base / "common-b")))
            old_bundle = str(install_gemini.resolve_common_bundle(str(base / "common-a")))
            for path in written:
                generated = path.read_text(encoding="utf-8")
                self.assertIn(install_gemini.GENERATED_MARKER, generated)
                self.assertIn(new_bundle, generated)
                self.assertNotIn(old_bundle, generated)

    def _legacy_markdown(self, command: str, bundle: str) -> str:
        install_gemini = load("install_gemini")
        return (
            install_gemini.LEGACY_COMMAND_TEMPLATE
            .replace("{{COMMAND}}", command)
            .replace("{{COMMON_BUNDLE}}", bundle)
        )

    def test_install_refuses_a_bundle_path_holding_a_literal_string_terminator(self):
        # ''' would terminate the literal string early and the whole file stops
        # parsing. Refusing up front is what keeps the .md fallback alive.
        self.assert_refuses_bundle("/home/me/it's'''here/axon")

    def test_install_refuses_a_control_character_without_tomllib(self):
        # Every control character but tab is legal in a POSIX path and illegal in a
        # TOML string. tomllib would catch it, but the installer must also hold on a
        # Python that has no tomllib -- which is where the .md fallback dies.
        self.assert_refuses_bundle("/home/me/bell\x0cpath/axon", without_tomllib=True)

    def assert_refuses_bundle(self, bundle: str, without_tomllib: bool = False) -> None:
        install_gemini = load("install_gemini")
        if without_tomllib:
            install_gemini.tomllib = None
        template = (ROOT / "platforms/gemini/command-template.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            commands = pathlib.Path(directory) / "commands"
            commands.mkdir()
            legacy = commands / "axon-plan.md"
            legacy.write_text(self._legacy_markdown("plan", "/previous/axon"), encoding="utf-8")
            with self.assertRaises(ValueError) as caught:
                install_gemini._write_commands(commands, template, bundle)
            self.assertIn("refusing", str(caught.exception))
            # Nothing written and -- what made this class catastrophic -- the legacy
            # entrypoint AXON would otherwise have deleted is still there.
            self.assertEqual(list(commands.glob("*.toml")), [])
            self.assertTrue(legacy.is_file())

    def test_install_skips_a_user_file_it_cannot_decode(self):
        # PowerShell writes UTF-16 by default. Reading someone else's file must not
        # crash the installer -- undecodable means "not ours", not "abort".
        install_gemini = load("install_gemini")
        template = (ROOT / "platforms/gemini/command-template.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            commands = pathlib.Path(directory) / "commands"
            commands.mkdir()
            user_toml = commands / "axon-plan.toml"
            user_toml.write_bytes(b"\xff\xfe" + 'description = "mine"'.encode("utf-16-le"))
            original = user_toml.read_bytes()

            with contextlib.redirect_stderr(io.StringIO()):
                skipped = install_gemini._write_commands(commands, template, "/bundle/axon")

            self.assertIn("axon-plan.toml", skipped)
            self.assertEqual(user_toml.read_bytes(), original)
            self.assertTrue((commands / "axon-ship.toml").is_file())

    def test_install_prunes_generated_toml_of_removed_commands_only(self):
        install_gemini = load("install_gemini")
        template = (ROOT / "platforms/gemini/command-template.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            commands = pathlib.Path(directory) / "commands"
            commands.mkdir()
            stale = commands / "axon-retired.toml"
            stale.write_text(
                template.replace("{{COMMAND}}", "retired").replace("{{COMMON_BUNDLE}}", "/old/axon"),
                encoding="utf-8",
            )
            user_toml = commands / "axon-mine.toml"
            user_toml.write_text('description = "mine"\n', encoding="utf-8")

            with contextlib.redirect_stderr(io.StringIO()):
                install_gemini._write_commands(commands, template, "/bundle/axon")

            self.assertFalse(stale.exists())
            self.assertEqual(user_toml.read_text(encoding="utf-8"), 'description = "mine"\n')
            self.assertTrue((commands / "axon-plan.toml").is_file())

    def test_install_reclaims_its_own_file_even_when_an_editor_added_a_bom(self):
        install_gemini = load("install_gemini")
        template = (ROOT / "platforms/gemini/command-template.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            commands = pathlib.Path(directory) / "commands"
            commands.mkdir()
            ours = commands / "axon-plan.toml"
            rendered = template.replace("{{COMMAND}}", "plan").replace(
                "{{COMMON_BUNDLE}}", "/old/axon"
            )
            ours.write_text(rendered, encoding="utf-8-sig")

            with contextlib.redirect_stderr(io.StringIO()):
                skipped = install_gemini._write_commands(commands, template, "/new/axon")

            self.assertNotIn("axon-plan.toml", skipped)
            self.assertIn("/new/axon", ours.read_text(encoding="utf-8"))

    def test_install_leaves_a_dangling_symlink_alone(self):
        # exists() reports a dangling symlink as absent, so an unguarded write would
        # follow it out of the commands directory or crash.
        install_gemini = load("install_gemini")
        template = (ROOT / "platforms/gemini/command-template.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            commands = pathlib.Path(directory) / "commands"
            commands.mkdir()
            link = commands / "axon-plan.toml"
            link.symlink_to(pathlib.Path(directory) / "gone.toml")

            with contextlib.redirect_stderr(io.StringIO()):
                skipped = install_gemini._write_commands(commands, template, "/bundle/axon")

            self.assertIn("axon-plan.toml", skipped)
            self.assertTrue(link.is_symlink())
            self.assertFalse(link.exists())

    def test_install_does_not_claim_a_user_file_that_merely_quotes_the_marker(self):
        install_gemini = load("install_gemini")
        template = (ROOT / "platforms/gemini/command-template.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            commands = pathlib.Path(directory) / "commands"
            commands.mkdir()
            user_toml = commands / "axon-plan.toml"
            user_content = (
                'description = "how AXON marks its files"\n\n'
                f"prompt = 'AXON writes {install_gemini.GENERATED_MARKER} on line one'\n"
            )
            user_toml.write_text(user_content, encoding="utf-8")

            with contextlib.redirect_stderr(io.StringIO()) as captured:
                skipped = install_gemini._write_commands(commands, template, "/bundle/axon")

            self.assertEqual(user_toml.read_text(encoding="utf-8"), user_content)
            self.assertIn("axon-plan.toml", skipped)
            self.assertIn("axon-plan.toml", captured.getvalue())

    def test_project_install_reinstall_is_stable(self):
        # A second install (as --all-registered would do with the recorded repo root)
        # must not nest .gemini/commands inside itself.
        install_gemini = load("install_gemini")
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            subprocess.run(["git", "-C", str(target), "init", "-q"], check=True)
            common = str(target / "common")
            install_gemini.install(target, ROOT, common_root=common)
            install_gemini.install(target, ROOT, common_root=common)
            self.assertFalse((target / ".gemini" / "commands" / ".gemini").exists())
            self.assertTrue((target / ".gemini" / "commands" / "axon.toml").is_file())


if __name__ == "__main__":
    unittest.main()
