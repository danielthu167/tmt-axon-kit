"""Conformance checks for AXON's supported AI-host adapter contract."""

import pathlib
import re
import sys
import unittest


SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
PLUGIN_ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = PLUGIN_ROOT.parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from axon_state.platforms import COMMANDS, HOST_CAPABILITIES, capability  # noqa: E402


class PlatformContractTests(unittest.TestCase):
    def test_registry_has_exactly_the_supported_hosts(self):
        self.assertEqual(
            tuple(HOST_CAPABILITIES),
            ("claude", "codex", "cursor", "antigravity", "gemini", "copilot"),
        )

    def test_every_host_declares_discovery_and_choice_contract(self):
        for host, capability in HOST_CAPABILITIES.items():
            with self.subTest(host=host):
                self.assertTrue(capability.label)
                self.assertTrue(capability.distribution)
                self.assertTrue(capability.entrypoint)
                self.assertIn(capability.choice_mode, {"native-conditional", "native", "text"})
                self.assertTrue(capability.permission_behavior)
                self.assertIn(capability.evidence_level, {"verified", "conditional", "unverified"})

    def test_all_host_adapters_and_manifests_use_their_registry_contract(self):
        docs = (REPO_ROOT / "docs" / "vi" / "10-platform-support.md").read_text(encoding="utf-8")
        for host, host_capability in HOST_CAPABILITIES.items():
            with self.subTest(host=host):
                self.assertIn(host_capability.docs_entrypoint, docs)
                self.assertIn(host_capability.permission_behavior, docs)
                self.assertIn(host_capability.evidence_level, docs)
                if host_capability.choice_tool:
                    self.assertIn(host_capability.choice_tool, docs)
                if host_capability.manifest_path:
                    manifest = (PLUGIN_ROOT / host_capability.manifest_path).read_text(encoding="utf-8")
                    for marker in host_capability.manifest_markers:
                        self.assertIn(marker, manifest)
                if host_capability.adapter_script:
                    adapter = (SCRIPTS / host_capability.adapter_script).read_text(encoding="utf-8")
                    self.assertIn(f'capability("{host}")', adapter)
                    self.assertIn(host_capability.command_directory, adapter)
                    self.assertIn(host_capability.command_extension, adapter)

    def test_gemini_uses_toml_custom_commands(self):
        gemini = HOST_CAPABILITIES["gemini"]
        self.assertEqual(gemini.command_extension, ".toml")
        self.assertEqual(gemini.command_directory, ".gemini/commands")
        self.assertIn("axon", COMMANDS)

    def test_thin_entrypoints_load_shared_bootstrap_before_command(self):
        for host, name in (("gemini", "command-template.toml"),
                           ("antigravity", "workflow-template.md")):
            with self.subTest(host=host):
                template = (PLUGIN_ROOT / "platforms" / host / name).read_text(encoding="utf-8")
                command = template.index("/commands/{{COMMAND}}.md")
                for skill in ("using-axon", "interaction-contract"):
                    marker = f"/skills/{skill}/SKILL.md"
                    self.assertIn(marker, template)
                    bootstrap = template.index(marker)
                    self.assertLess(bootstrap, command)

    def test_host_bootstrap_skill_references_exist_in_shipped_bundle(self):
        for host in ("gemini", "antigravity"):
            guidance = (PLUGIN_ROOT / "platforms" / host / "GEMINI.md").read_text(encoding="utf-8")
            references = re.findall(r"\{\{COMMON_BUNDLE\}\}/(skills/[^`\s]+)", guidance)
            for reference in references:
                if "<" in reference:
                    continue
                with self.subTest(host=host, reference=reference):
                    self.assertTrue((PLUGIN_ROOT / reference).is_file(), reference)

    def test_host_guidance_does_not_promise_unconditional_runtime_tools(self):
        for host in ("gemini", "antigravity"):
            guidance = (PLUGIN_ROOT / "platforms" / host / "GEMINI.md").read_text(encoding="utf-8")
            with self.subTest(host=host):
                self.assertNotIn("reliably callable", guidance)
                self.assertNotIn("confirmed callable", guidance)
                self.assertIn("inline", guidance)
                self.assertIn("callable", guidance)

    def test_all_common_bundle_references_in_platform_sources_exist(self):
        pattern = r"\{\{COMMON_BUNDLE\}\}/([^\s`\"')]+)"
        platforms = PLUGIN_ROOT / "platforms"
        sources = sorted(
            {
                *platforms.glob("*/GEMINI.md"),
                *platforms.glob("*/*.toml"),
                *platforms.glob("*/*.md"),
            }
        )
        concrete = {}
        for source in sources:
            text = source.read_text(encoding="utf-8")
            for reference in re.findall(pattern, text):
                # Documented placeholders (commands/<command>.md, commands/{{COMMAND}}.md).
                if "<" in reference or ">" in reference or "{{" in reference:
                    continue
                concrete.setdefault(source, []).append(reference)
                with self.subTest(file=str(source.relative_to(PLUGIN_ROOT)), reference=reference):
                    self.assertTrue((PLUGIN_ROOT / reference).exists())
        for host in ("gemini", "antigravity"):
            with self.subTest(host=host):
                self.assertTrue(concrete.get(platforms / host / "GEMINI.md"))

    def test_gemini_ask_user_guidance_is_conditional(self):
        guidance = (PLUGIN_ROOT / "platforms" / "gemini" / "GEMINI.md").read_text(
            encoding="utf-8"
        )
        blocks = []
        for line in guidance.splitlines():
            if re.match(r"\d+\. ", line) or re.match(r"\s*[-*] ", line):
                blocks.append(line)
            elif blocks and line.startswith((" ", "\t")) and re.match(r"\d+\. ", blocks[-1]):
                blocks[-1] += "\n" + line
        mentions = [block for block in blocks if "ask_user" in block]
        self.assertTrue(mentions)
        for block in mentions:
            with self.subTest(block=block.splitlines()[0]):
                self.assertIn("callable", block)

    def test_shared_orientation_uses_generated_gemini_command_spelling(self):
        orientation = (PLUGIN_ROOT / "skills/using-axon/SKILL.md").read_text(encoding="utf-8")
        line = next(line for line in orientation.splitlines() if line.startswith("- Gemini CLI:"))
        self.assertIn("/axon-<command>", line)
        self.assertNotIn("/axon:<command>", line)

    def test_codex_native_choice_is_runtime_conditional(self):
        codex = HOST_CAPABILITIES["codex"]
        self.assertEqual(codex.choice_tool, "request_user_input")
        self.assertEqual(codex.choice_mode, "native-conditional")
        self.assertFalse(codex.session_context_verified)

    def test_gemini_docs_and_installer_reference_toml_entrypoints(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        docs = (REPO_ROOT / "docs" / "vi" / "10-platform-support.md").read_text(
            encoding="utf-8"
        )
        guidance = (PLUGIN_ROOT / "platforms" / "gemini" / "GEMINI.md").read_text(
            encoding="utf-8"
        )
        installer = (SCRIPTS / "install_gemini.py").read_text(encoding="utf-8")
        self.assertIn(".gemini/commands/axon-*.toml", docs)
        self.assertNotIn(".gemini/commands/axon-*.md", docs)
        self.assertIn("command-template.toml", installer)
        self.assertIn(".toml", installer)
        self.assertIn("Gemini CLI custom commands use TOML", readme)
        self.assertIn(".gemini/commands/axon-*.toml", guidance)


if __name__ == "__main__":
    unittest.main()
