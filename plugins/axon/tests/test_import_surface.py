"""Regression lock for the task_state.py -> axon_state module split (TASK-106).

Every symbol moved out of ``task_state.py`` into an ``axon_state`` submodule must
stay importable as ``task_state.<name>`` — that is the public surface tests and
callers already depend on. This test fails loudly if a future extraction forgets
a re-export. Extend ``MOVED_PUBLIC`` as more modules split out of the façade.
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state

# Symbols relocated into axon_state submodules so far, still re-exported by the façade.
MOVED_PUBLIC = [
    # axon_state.gitio
    "_git",
    "_GIT_HERMETIC_OVERRIDES",
    "classify_subprocess_failure",
    "sandbox_remediation_hint",
    "git_provider_for_remote",
    "normalize_account_segment",
    # axon_state.paths
    "git_common_dir",
    "control_root",
    "control_root_pointer",
    "control_root_target_usable",
    "ensure_control_root_pointer",
    "infer_control_root_from_worktree",
    "absolute_git_dir",
    "git_toplevel",
    "is_linked_worktree",
    "path_present",
    "read_control_root_pointer",
    "register_control_root",
    "write_control_root_pointer",
    "planning_root",
    "state_path",
    "config_path",
    "task_dir",
    "archive_path",
    "project_root",
    "policy_path",
]


class TestImportSurface(unittest.TestCase):
    def test_moved_symbols_still_reexported_from_task_state(self):
        missing = [name for name in MOVED_PUBLIC if not hasattr(task_state, name)]
        self.assertEqual(
            missing, [],
            f"task_state.py no longer re-exports moved symbols: {missing}")

    def test_moved_symbols_are_the_same_objects_as_the_submodule(self):
        # The re-export must be the identical object, not an accidental shadow.
        import axon_state.gitio as gitio
        import axon_state.paths as paths
        self.assertIs(task_state._git, gitio._git)
        self.assertIs(task_state.classify_subprocess_failure,
                      gitio.classify_subprocess_failure)
        self.assertIs(task_state.planning_root, paths.planning_root)
        self.assertIs(task_state.control_root, paths.control_root)


if __name__ == "__main__":
    unittest.main()
