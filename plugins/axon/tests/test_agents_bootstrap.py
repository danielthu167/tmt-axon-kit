from pathlib import Path
import unittest

class AgentsBootstrapTest(unittest.TestCase):
    def test_agents_bootstrap_content(self):
        repo_root = Path(__file__).resolve().parents[3]
        agents_path = repo_root / "AGENTS.md"
        self.assertTrue(agents_path.exists(), "AGENTS.md must exist at root")
        
        content = agents_path.read_text(encoding="utf-8")
        
        # Check host file enumerations
        self.assertIn("CLAUDE.md", content)
        self.assertIn("GEMINI.md", content)
        self.assertIn(".cursorrules", content)
        self.assertIn(".cursor/rules/**/*.mdc", content)
        self.assertIn(".github/copilot-instructions.md", content)
        self.assertIn(".github/instructions/**/*.instructions.md", content)
        self.assertIn("nested `AGENTS.md`", content)
        
        # Check precedence hierarchy
        self.assertIn("Precedence Hierarchy", content)
        self.assertIn("User Prompt", content)
        self.assertIn("Platform Context", content)
        self.assertIn("Target Directory Guidance", content)
        self.assertIn("Root Repository Guidance", content)
        self.assertIn("Host-Specific Reference Guides", content)
        
        # Check invariant
        self.assertIn("must **never** be copied into each other", content)

if __name__ == "__main__":
    unittest.main()
