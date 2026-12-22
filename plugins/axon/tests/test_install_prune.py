"""Tests for pruning stale AXON-generated command files (Cursor + Antigravity).

A command removed from ``COMMANDS`` used to leave its generated entrypoint behind forever:
Cursor and Antigravity register every file in their commands/workflows directory, so a
renamed command stayed in the slash picker pointing at a bundle path that no longer exists.

Isolation matters here. ``install()`` needs a real Git repository (it writes
``.git/info/exclude``) and, left alone, would touch the developer's real ``~/.cursor`` and
``~/.gemini``; every test below git-inits a temp target and redirects all four home vars.
"""

import importlib.util
import os
import pathlib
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


from axon_state.platforms import COMMANDS  # noqa: E402  (after sys.path setup)


# Commands that existed in earlier releases and are gone from COMMANDS today. These are
# the real leftovers reported on a user's machine, not invented names.
STALE_COMMANDS = ("make-doc", "make-listing", "marketplace")

# The body older installers generated, reduced to the two markers the ownership check
# looks for. Kept literal rather than rendered from the current template so the test
# still describes a *past* release after the template changes again.
LEGACY_BODY = (
    "---\n"
    'description: "Run the AXON Kit {command} workflow"\n'
    "---\n"
    "\n"
    "Use AXON Kit command `{command}` with the arguments supplied by the user.\n"
    "\n"
    "Read `/tmp/axon-bundle/commands/{command}.md` completely and follow it.\n"
)


def expected_basenames(prefix: str, extension: str) -> set[str]:
    return {
        f"axon{extension}" if command == "axon" else f"{prefix}-{command}{extension}"
        for command in COMMANDS
    }


def description_line(path: pathlib.Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("description:"):
            return line
    raise AssertionError(f"no description line in {path}")


class PruneFixture(unittest.TestCase):
    """Temp repo + redirected host homes, torn down after every test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self._tmp.name)
        self.target = self.base / "repo"
        self.target.mkdir()
        subprocess.run(["git", "-C", str(self.target), "init", "-q"], check=True)
        self.common_root = str(self.base / "common")

        self._saved_env = {}
        for key, value in {
            "CURSOR_COMMANDS_HOME": str(self.base / "cursor-commands"),
            "CURSOR_HOOKS_HOME": str(self.base / "cursor-home"),
            "ANTIGRAVITY_WORKFLOWS_HOME": str(self.base / "workflows"),
            "ANTIGRAVITY_GLOBAL_GEMINI": str(self.base / "GEMINI.md"),
        }.items():
            self._saved_env[key] = os.environ.get(key)
            os.environ[key] = value
        self.addCleanup(self._restore_env)
        self.addCleanup(self._tmp.cleanup)

    def _restore_env(self):
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def seed(self, directory: pathlib.Path, names: dict[str, str]) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for name, body in names.items():
            (directory / name).write_text(body, encoding="utf-8")

    def seed_stale(self, directory: pathlib.Path, prefix: str) -> list[str]:
        """Seed the three real leftovers plus the `<prefix>-axon.md` one."""
        names = {
            f"{prefix}-{command}.md": LEGACY_BODY.format(command=command)
            for command in STALE_COMMANDS
        }
        names[f"{prefix}-axon.md"] = LEGACY_BODY.format(command="axon")
        self.seed(directory, names)
        return sorted(names)


class CursorPruneTests(PruneFixture):
    def install_project(self):
        install_cursor = load("install_cursor")
        install_cursor.install(self.target, ROOT, common_root=self.common_root)
        return self.target / ".cursor" / "commands"

    def install_global(self):
        install_cursor = load("install_cursor")
        return install_cursor.install_global(
            ROOT,
            common_root=self.common_root,
            commands_root=str(self.base / "cursor-commands"),
        )

    def test_install_prunes_stale_generated_commands(self):
        commands_dir = self.target / ".cursor" / "commands"
        stale = self.seed_stale(commands_dir, "axon")
        self.install_project()
        for name in stale:
            self.assertFalse((commands_dir / name).exists(), f"{name} survived the prune")

    def test_install_global_prunes_stale_generated_commands(self):
        commands_dir = self.base / "cursor-commands"
        stale = self.seed_stale(commands_dir, "axon")
        self.install_global()
        for name in stale:
            self.assertFalse((commands_dir / name).exists(), f"{name} survived the prune")

    def test_prunes_axon_axon_leftover(self):
        """The one leftover today's hardcoded unlink handles must stay handled."""
        commands_dir = self.target / ".cursor" / "commands"
        self.seed(commands_dir, {"axon-axon.md": LEGACY_BODY.format(command="axon")})
        self.install_project()
        self.assertFalse((commands_dir / "axon-axon.md").exists())

    def test_axon_entrypoint_survives_prune(self):
        commands_dir = self.install_project()
        self.assertTrue((commands_dir / "axon.md").is_file())

    def test_prune_keeps_user_owned_axon_named_file(self):
        commands_dir = self.target / ".cursor" / "commands"
        body = "---\ndescription: mine\n---\n\nMy own command.\n"
        self.seed(commands_dir, {"axon-mine.md": body})
        self.install_project()
        self.assertEqual((commands_dir / "axon-mine.md").read_text(encoding="utf-8"), body)

    def test_prune_keeps_non_axon_files(self):
        commands_dir = self.target / ".cursor" / "commands"
        self.seed(commands_dir, {"review.md": "not ours\n"})
        self.install_project()
        self.assertTrue((commands_dir / "review.md").is_file())

    def test_generated_commands_carry_ownership_marker(self):
        install_common = load("install_common")
        commands_dir = self.install_project()
        for name in expected_basenames("axon", ".md"):
            path = commands_dir / name
            self.assertTrue(
                install_common.is_axon_generated_command(path, "axon", ".md"),
                f"{name} is not recognised as AXON-generated",
            )

    def test_install_is_idempotent(self):
        commands_dir = self.install_project()
        first = sorted(p.name for p in commands_dir.glob("*.md"))
        self.install_project()
        second = sorted(p.name for p in commands_dir.glob("*.md"))
        self.assertEqual(first, second)

    def test_prune_keeps_every_current_command(self):
        """Post-condition guard: prune never eats a name still in COMMANDS."""
        commands_dir = self.install_project()
        installed = {p.name for p in commands_dir.glob("*.md")}
        self.assertEqual(installed, expected_basenames("axon", ".md"))

    def test_description_carries_slash_id(self):
        commands_dir = self.install_project()
        about = description_line(commands_dir / "axon-about.md")
        self.assertIn("/axon-about", about)
        menu = description_line(commands_dir / "axon.md")
        self.assertIn("/axon", menu)
        self.assertNotIn("/axon-axon", menu)


class AntigravityPruneTests(PruneFixture):
    def install_project(self):
        install_antigravity = load("install_antigravity")
        install_antigravity.install(self.target, ROOT, common_root=self.common_root)
        return self.target / ".agent" / "workflows"

    def install_global(self):
        install_antigravity = load("install_antigravity")
        workflows, _ = install_antigravity.install_global(
            ROOT,
            common_root=self.common_root,
            workflows_root=str(self.base / "workflows"),
            gemini_path=str(self.base / "GEMINI.md"),
        )
        return workflows

    def test_antigravity_install_prunes_stale_workflows(self):
        workflows = self.target / ".agent" / "workflows"
        stale = self.seed_stale(workflows, "axon")
        self.install_project()
        for name in stale:
            self.assertFalse((workflows / name).exists(), f"{name} survived the prune")

    def test_antigravity_install_global_prunes_stale_workflows(self):
        workflows = self.base / "workflows"
        stale = self.seed_stale(workflows, "axon")
        self.install_global()
        for name in stale:
            self.assertFalse((workflows / name).exists(), f"{name} survived the prune")

    def test_antigravity_menu_entrypoint_survives_and_is_marked(self):
        install_common = load("install_common")
        workflows = self.install_project()
        menu = workflows / "axon.md"
        self.assertTrue(menu.is_file())
        self.assertTrue(install_common.is_axon_generated_command(menu, "axon", ".md"))

    def test_antigravity_prune_keeps_user_owned_file(self):
        workflows = self.target / ".agent" / "workflows"
        body = "---\ndescription: mine\n---\n\nMy own workflow.\n"
        self.seed(workflows, {"axon-mine.md": body})
        self.install_project()
        self.assertEqual((workflows / "axon-mine.md").read_text(encoding="utf-8"), body)


class PruneHelperTests(unittest.TestCase):
    """Unit-level checks on the shared helper the two adapters call."""

    def setUp(self):
        self.install_common = load("install_common")
        self._tmp = tempfile.TemporaryDirectory()
        self.directory = pathlib.Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_filenames_use_the_installer_if_else_shape(self):
        names = self.install_common.axon_command_filenames("axon", ".md")
        self.assertIn("axon.md", names)
        self.assertNotIn("axon-axon.md", names)
        self.assertIn("axon-about.md", names)

    def test_marker_makes_a_file_ours(self):
        path = self.directory / "axon-gone.md"
        path.write_text(
            "---\ndescription: x\n---\n\nbody\n\n"
            + self.install_common.AXON_GENERATED_MARKER
            + "\n",
            encoding="utf-8",
        )
        self.assertTrue(
            self.install_common.is_axon_generated_command(path, "axon", ".md")
        )

    def test_legacy_body_is_reclaimed_without_a_marker(self):
        path = self.directory / "axon-make-doc.md"
        path.write_text(LEGACY_BODY.format(command="make-doc"), encoding="utf-8")
        self.assertTrue(
            self.install_common.is_axon_generated_command(path, "axon", ".md")
        )

    def test_legacy_signature_must_name_this_command(self):
        """A generated body for a *different* command does not claim this filename."""
        path = self.directory / "axon-mine.md"
        path.write_text(LEGACY_BODY.format(command="about"), encoding="utf-8")
        self.assertFalse(
            self.install_common.is_axon_generated_command(path, "axon", ".md")
        )

    def test_undecodable_file_is_not_ours(self):
        path = self.directory / "axon-binary.md"
        path.write_bytes(b"\xff\xfe\x00\x00not utf-8")
        self.assertFalse(
            self.install_common.is_axon_generated_command(path, "axon", ".md")
        )

    def test_prune_reports_removed_and_kept(self):
        (self.directory / "axon-make-doc.md").write_text(
            LEGACY_BODY.format(command="make-doc"), encoding="utf-8"
        )
        (self.directory / "axon-mine.md").write_text("mine\n", encoding="utf-8")
        (self.directory / "review.md").write_text("theirs\n", encoding="utf-8")
        removed, kept = self.install_common.prune_stale_commands(
            self.directory, "axon", ".md"
        )
        self.assertEqual(removed, ["axon-make-doc.md"])
        self.assertEqual(kept, ["axon-mine.md"])
        self.assertTrue((self.directory / "review.md").is_file())

    def test_prune_accepts_an_injected_predicate(self):
        """The front-matter fallback must be a one-function swap."""
        (self.directory / "axon-make-doc.md").write_text("anything\n", encoding="utf-8")
        removed, _ = self.install_common.prune_stale_commands(
            self.directory,
            "axon",
            ".md",
            is_generated=lambda path, prefix, extension: True,
        )
        self.assertEqual(removed, ["axon-make-doc.md"])


if __name__ == "__main__":
    unittest.main()
