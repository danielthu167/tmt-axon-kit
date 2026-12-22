"""TASK-404: every working command runs Host project-guide discovery or is listed as exempt."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = ROOT.parents[1]
PHRASE = "Host project-guide discovery"

# Commands that never read or edit project source; one-line reason each.
EXEMPT = {
    "about": "prints plugin metadata only",
    "axon": "orients and routes to other commands",
    "cloud": "configures cloud settings only",
    "diff": "views or projects a task branch diff with git",
    "report": "read-only task dashboard",
    "rule": "manages decision rules only",
    "stop": "session wrap-up bookkeeping; no design work",
    "task": "task state bookkeeping only",
    "tasks": "lists unfinished tasks only",
}


class HostGuideDiscoveryCoverage(unittest.TestCase):
    def test_every_command_runs_discovery_or_is_exempt(self):
        names = sorted(p.stem for p in (ROOT / "commands").glob("*.md"))
        self.assertTrue(names)
        for name in names:
            body = (ROOT / "commands" / f"{name}.md").read_text(encoding="utf-8")
            if name in EXEMPT:
                continue
            self.assertIn(PHRASE, body, f"commands/{name}.md: add the discovery line or an EXEMPT entry")

    def test_exempt_entries_are_real_commands_with_reasons(self):
        for name, reason in EXEMPT.items():
            self.assertTrue((ROOT / "commands" / f"{name}.md").is_file(), name)
            self.assertTrue(reason.strip(), name)

    def test_named_working_commands_run_discovery(self):
        for name in ("explore", "work", "quick", "debug", "review", "verify", "ship", "clarify"):
            self.assertNotIn(name, EXEMPT)
            body = (ROOT / "commands" / f"{name}.md").read_text(encoding="utf-8")
            self.assertIn(PHRASE, body, name)

    def test_using_axon_table_gives_agents_md_to_every_host(self):
        body = (ROOT / "skills" / "using-axon" / "SKILL.md").read_text(encoding="utf-8")
        section = body[body.index(f"## {PHRASE}"):]
        rows = [line for line in section.splitlines()
                if line.startswith("| ") and not line.startswith(("| Host", "| ---"))]
        self.assertEqual(len(rows), 5, rows)
        for row in rows:
            self.assertIn("`AGENTS.md`", row, row)
        self.assertIn("`@AGENTS.md`", section)

    def test_repo_guides_share_agents_md(self):
        claude = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
        first = [line for line in claude[1:] if line.strip()][0]
        self.assertEqual(first, "@AGENTS.md")
        agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        rules = agents[agents.index("<!-- axon:codex:end -->"):]
        self.assertIn("## Project rules", rules)
        self.assertIn(PHRASE, rules)


if __name__ == "__main__":
    unittest.main()
