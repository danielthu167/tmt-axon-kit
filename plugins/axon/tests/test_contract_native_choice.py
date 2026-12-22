"""Contract test: every command with an embedded choice menu must carry the
canonical native-first pointer so Claude Code and Codex call AskUserQuestion /
request_user_input instead of printing a numbered text menu.
"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).parents[1]


_AXON_REF = re.compile(r"^<!-- axon-ref: (references/[a-z0-9-]+\.md) -->\n[^\n]*\n\n?", re.M)


def splice_skill(path: pathlib.Path) -> str:
    """Return a SKILL.md with each on-demand reference spliced back where its marker sits."""
    text = path.read_text(encoding="utf-8")
    if path.name != "SKILL.md":
        return text
    return _AXON_REF.sub(
        lambda m: (path.parent / m.group(1)).read_text(encoding="utf-8").split("\n", 3)[3], text)


def read(rel: str) -> str:
    return splice_skill(ROOT / rel)


CANONICAL_NATIVE_POINTER = (
    "Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) "
    "/ AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; "
    "chỉ in menu số khi không callable."
)

# All commands that contain embedded choice menus or confirm points.
# Exclusion rationale: none — every command/*.md with interactive menus is listed.
MENU_COMMANDS = [
    "axon.md", "clarify.md", "cloud.md", "debug.md", "diff.md", "discuss.md", "do.md",
    "execute.md", "explore.md",
    "orchestrate.md", "plan.md",
    "project.md", "quick.md", "report.md", "review.md", "rule.md",
    "ship.md", "task.md", "tasks.md", "verify.md", "work.md",
]


class NativeChoiceContract(unittest.TestCase):
    def test_menu_commands_carry_native_first_pointer(self):
        missing = [c for c in MENU_COMMANDS
                   if CANONICAL_NATIVE_POINTER not in read(f"commands/{c}")]
        self.assertEqual(missing, [], f"thiếu native-first pointer: {missing}")

    def test_contract_documents_codex_default_mode_caveat(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("**Codex Default-mode caveat:**", body)
        self.assertIn(
            "Ở **Default mode** nó có thể không exposed → khi đó in text menu là ĐÚNG",
            body,
        )

    def test_standard_runner_includes_native_choice_contract(self):
        runner = read("scripts/run_tests.py")
        self.assertIn(
            '"plugins/axon/tests/test_contract_native_choice.py"',
            runner,
        )

    def test_contract_declares_gemini_cli_transport(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("Gemini CLI", body)
        self.assertIn("ask_user", body)

    def test_contract_declares_copilot_text_only_rule(self):
        body = read("skills/interaction-contract/SKILL.md")
        low = body.lower()
        self.assertIn("copilot", low)
        # Copilot: no native ask tool -> text fallback is correct, not a violation.
        self.assertIn("no** native structured-choice tool", body)
        self.assertIn("text fallback", low)

    def test_contract_names_all_six_hosts(self):
        body = read("skills/interaction-contract/SKILL.md")
        for host in ("Claude", "Codex", "Cursor", "Antigravity", "Gemini CLI", "Copilot"):
            self.assertIn(host, body, f"interaction-contract thiếu host {host}")

    def test_command_labels_do_not_conflate_gemini_antigravity(self):
        # The lazy "Gemini/Antigravity" conflation must be gone from these command docs.
        for rel in ("commands/task.md", "commands/project.md",
                    "skills/interaction-contract/SKILL.md"):
            self.assertNotIn("Gemini/Antigravity", read(rel),
                             f"{rel} still conflates Gemini with Antigravity")


if __name__ == "__main__":
    unittest.main()
