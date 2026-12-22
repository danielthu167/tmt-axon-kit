import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]  # plugins/axon
SKILLS_DIR = ROOT / "skills"


def frontmatter_lines(path: pathlib.Path) -> list[str]:
    """Return the lines strictly inside the opening `---` … `---` block."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    out: list[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        out.append(line)
    return out


class SkillVisibilityContractTest(unittest.TestCase):
    def skill_files(self) -> list[pathlib.Path]:
        return sorted(SKILLS_DIR.glob("*/SKILL.md"))

    def test_every_skill_hidden_from_slash_menu(self):
        files = self.skill_files()
        self.assertTrue(files, "no SKILL.md files found under skills/")
        missing = [
            p.relative_to(ROOT).as_posix()
            for p in files
            if not any(l.strip() == "user-invocable: false" for l in frontmatter_lines(p))
        ]
        self.assertEqual(missing, [], f"skills missing 'user-invocable: false': {missing}")

    def test_no_skill_blocks_model_invocation(self):
        offenders = [
            p.relative_to(ROOT).as_posix()
            for p in self.skill_files()
            for l in frontmatter_lines(p)
            if l.strip().replace(" ", "") == "disable-model-invocation:true"
        ]
        self.assertEqual(
            offenders, [], f"skills must not set disable-model-invocation: true: {offenders}"
        )


if __name__ == "__main__":
    unittest.main()
