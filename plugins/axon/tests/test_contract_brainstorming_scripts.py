import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).parents[1]
SCRIPT_REF = re.compile(r"(\S*?)([\w-]+-server\.sh)")
ALLOWED_PREFIXES = (
    "skills/brainstorming/scripts/",
    "<literal-axon-root>/skills/brainstorming/scripts/",
)


class BrainstormingScriptPathContractTest(unittest.TestCase):
    def test_companion_script_references_use_plugin_root_paths(self):
        hits = []
        for doc in sorted((ROOT / "skills/brainstorming").glob("*.md")):
            text = doc.read_text(encoding="utf-8")
            for line_no, line in enumerate(text.splitlines(), 1):
                for match in SCRIPT_REF.finditer(line):
                    prefix = match.group(1).replace("`", "")
                    name = match.group(2)
                    hits.append(name)
                    where = f"{doc.name}:{line_no}"
                    self.assertIn(prefix, ALLOWED_PREFIXES, f"{where}: {prefix}{name}")
                    self.assertTrue(
                        (ROOT / "skills/brainstorming/scripts" / name).is_file(),
                        f"{where}: missing skills/brainstorming/scripts/{name}",
                    )
        self.assertTrue(hits, "no *-server.sh reference in skills/brainstorming/*.md")


if __name__ == "__main__":
    unittest.main()
