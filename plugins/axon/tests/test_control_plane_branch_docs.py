"""Invariant: docs never claim control-plane commits land on a workspace branch or `tmt/control`.

`.planning/` is its own git repo (`ensure_planning_git_repo`); planning commits and remote sync
(`origin/main` of that repo) never touch the workspace repo. `tmt/control` is only the workspace
branch of the optional control worktree that hosts `.planning/`.
"""
import pathlib
import re
import unittest

REPO = pathlib.Path(__file__).parents[3]

# Each pattern is a directional claim ("commits ON a branch", "USE `tmt/control`"), never mere
# co-occurrence, so correct text such as "carries no planning commits" does not trip it.
STALE = (
    re.compile(r"commit\w*[^.|]{0,40}\b(on|trên)\s+(the\s+)?branch\s+(that owns|chứa|workspace)",
               re.I),
    re.compile(r"commit\w*[^.|]{0,40}\bon\s+the\s+current\s+branch", re.I),
    re.compile(r"\b(use|dùng)\s+(branch\s+)?`tmt/control`", re.I),
    re.compile(r"Theo branch hiện tại", re.I),
)

CANONICAL = (
    "Control-plane commits go to the nested git repo inside `.planning/` (its `main` branch), "
    "never the workspace repo. With `planning.sync=remote` the engine fetches, rebases, and "
    "pushes (never force) to `origin/main` of that repo. `tmt/control` is only the workspace "
    "branch of the optional control worktree that hosts `.planning/`; it carries no planning "
    "commits. Control plane được commit vào git repo riêng nằm trong `.planning/` (branch `main` "
    "của repo đó), không bao giờ vào repo workspace. `tmt/control` chỉ là branch workspace của "
    "control worktree chứa thư mục `.planning/` (khi chạy `--control-path`), không mang commit "
    "planning."
)


def scanned_files():
    return sorted(set(REPO.glob("docs/vi/*.md"))
                  | set(REPO.glob("plugins/axon/skills/**/*.md"))
                  | set(REPO.glob("plugins/axon/commands/*.md"))
                  | {REPO / "README.md"})


def hits(text):
    flat = " ".join(text.split())
    return [m.group(0) for pattern in STALE for m in pattern.finditer(flat)]


class ControlPlaneBranchDocs(unittest.TestCase):
    def test_scans_real_files(self):
        self.assertGreater(len(scanned_files()), 20)

    def test_correct_worktree_sentence_is_clean(self):
        self.assertEqual(hits("the control worktree is checked out on `tmt/control`"), [])

    def test_canonical_wording_is_clean(self):
        self.assertEqual(hits(CANONICAL), [])

    def test_no_stale_control_plane_branch_claims(self):
        found = [f"{path.relative_to(REPO)} | {match}"
                 for path in scanned_files()
                 for match in hits(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [], "control-plane commits go to the `.planning/` repo:\n"
                         + "\n".join(found))


if __name__ == "__main__":
    unittest.main()
