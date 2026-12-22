"""Bất biến: AXON không hardcode main/master ở chỗ lẽ ra dùng default branch."""
import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).parents[1]          # plugins/axon
TASK_STATE = ROOT / "scripts" / "task_state.py"
sys.path.insert(0, str(TASK_STATE.parent))
_spec = importlib.util.spec_from_file_location("ts_branch_hygiene", TASK_STATE)
task_state = importlib.util.module_from_spec(_spec)
assert _spec.loader
_spec.loader.exec_module(task_state)


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class DefaultPolicyBranchHygiene(unittest.TestCase):
    def test_no_dead_protected_branches_key(self):
        policy = task_state.default_policy()
        self.assertNotIn(
            "protectedBranches", policy,
            "protectedBranches là config chết (không consumer) — phải xóa khỏi default_policy()",
        )


class SkillBranchLiteralHygiene(unittest.TestCase):
    def test_merge_base_example_not_hardcoded_main(self):
        body = read("skills/subagent-driven-development/SKILL.md")
        self.assertNotIn(
            "git merge-base main HEAD", body,
            "Ví dụ merge-base phải base-aware, không literal main",
        )

    def test_no_main_master_branch_shorthand(self):
        for rel in (
            "skills/executing-plans/SKILL.md",
            "skills/subagent-driven-development/SKILL.md",
        ):
            self.assertNotIn(
                "main/master branch", read(rel),
                f"{rel}: dùng 'default/protected branch' thay 'main/master branch'",
            )

    def test_review_merge_target_is_default_branch(self):
        body = read("skills/requesting-code-review/SKILL.md")
        self.assertNotIn("Before merge to main", body)


if __name__ == "__main__":
    unittest.main()
