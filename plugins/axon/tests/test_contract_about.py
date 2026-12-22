import json
import pathlib
import unittest


ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = ROOT.parents[1]


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


class AboutContractTest(unittest.TestCase):
    def test_about_command_and_skill_exist(self):
        self.assertTrue((ROOT / "commands/about.md").is_file())
        self.assertTrue((ROOT / "skills/about/SKILL.md").is_file())

    def test_about_uses_executing_plugin_root_and_safe_manifest_fallback(self):
        command = read("commands/about.md")
        skill = read("skills/about/SKILL.md")
        normalized_command = " ".join(command.split())
        self.assertIn("Resolve the plugin root two levels above this file", skill)
        self.assertIn(".codex-plugin/plugin.json", command)
        self.assertIn(".copilot-plugin/plugin.json", command)
        self.assertIn(".claude-plugin/plugin.json", command)
        self.assertIn("executing plugin root", command)
        self.assertIn(
            "A manifest is valid only when it is a valid JSON object with a non-empty string "
            "`version` field.",
            normalized_command,
        )
        self.assertIn(
            "When the active host is Codex, try `.codex-plugin/plugin.json` first, then "
            "`.claude-plugin/plugin.json`.",
            normalized_command,
        )
        self.assertIn(
            "When the active host is GitHub Copilot, try `.copilot-plugin/plugin.json` first, "
            "then `.claude-plugin/plugin.json`.",
            normalized_command,
        )
        self.assertIn(
            "For every other or unknown host, try `.claude-plugin/plugin.json` first, then "
            "`.codex-plugin/plugin.json`.",
            normalized_command,
        )
        self.assertIn(
            "Use `beta` when a SemVer prerelease identifier contains `beta` "
            "case-insensitively.",
            normalized_command,
        )
        self.assertIn(
            "Use `prerelease` for every other SemVer prerelease, and `stable` when the SemVer "
            "version has no prerelease.",
            normalized_command,
        )
        self.assertIn(
            "Build metadata does not change the release channel.",
            normalized_command,
        )
        self.assertIn(
            "print both `Version: unavailable` and `Release channel: unavailable`",
            normalized_command,
        )
        self.assertIn("Never read the project application version", command)

    def test_copilot_manifest_version_matches_release_manifest(self):
        release = json.loads(
            (REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(
                encoding="utf-8"
            )
        )
        copilot = json.loads(read(".copilot-plugin/plugin.json"))

        self.assertEqual(copilot["version"], release["version"])

    def test_about_has_identity_and_contacts(self):
        body = read("commands/about.md")
        for expected in (
            "Agent eXecution & Orchestration Node",
            "Made by TMT Electronic",
            "https://tmtelectronic.com/",
            "https://www.facebook.com/danielthu167/",
            "0354 171 600",
            "0775 050 039",
        ):
            self.assertIn(expected, body)

    def test_about_omits_source_control_details_from_user_output(self):
        body = read("commands/about.md")
        normalized = " ".join(body.split())
        self.assertIn("common installed metadata only", normalized)
        self.assertIn("Do not mention repository, homepage, Git remote, Git branch", normalized)
        self.assertNotIn("repository/homepage when available", body)

    def test_front_door_routes_identity_questions_to_about(self):
        body = read("commands/axon.md")
        self.assertIn("/axon:about", body)
        self.assertNotIn("Self-introduce naturally", body)
        self.assertNotIn("five beats", body)

    def test_standard_runner_includes_about_contract(self):
        self.assertIn(
            '"plugins/axon/tests/test_contract_about.py"',
            read("scripts/run_tests.py"),
        )


if __name__ == "__main__":
    unittest.main()
