"""Static checks: /axon:orchestrate reads the cloud mode up front and gates before any task exists."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).parents[1]
TEXT = (ROOT / "commands" / "orchestrate.md").read_text(encoding="utf-8")
FLAT = " ".join(TEXT.split())


class OrchestrateUpFrontGate(unittest.TestCase):
    def test_preflight_passes_the_host(self):
        self.assertRegex(TEXT, r"axon-state\.cmd --repo \. preflight --host <host-id> TASK-NNN")

    def test_preview_names_mode_fragment_only_when_not_off(self):
        line = re.search(r"Preview line:[^\n]*", TEXT).group(0)
        self.assertIn("cloud `<mode>` (`<source label>`)", line)
        self.assertIn("omitted when `mode` is `off`", line)
        self.assertIn("references/mode-line.md", line)
        self.assertIn("`warning` printed always", line)

    def test_route_runs_before_first_create_or_journal(self):
        route = TEXT.index("cloud_launch.py route --host <host-id>")
        for marker in ("axon-state.cmd --repo . create", "journal add"):
            first = TEXT.find(marker)
            self.assertTrue(first == -1 or route < first, marker)
        self.assertLess(route, TEXT.index("Preview line:"))

    def test_stop_ends_the_run_before_anything_is_created(self):
        self.assertIn("`stop` → print its `reason` and end the run: no `create`, no `journal add`, no lease, nothing mutated", FLAT)
        self.assertIn("--tasks 1", FLAT)
        self.assertIn("`--command` stages are not run up front", FLAT)

    def test_skip_rule_for_off(self):
        self.assertIn("Unless `cloud.mode` is `off` and `--cloud` was not typed", FLAT)
        self.assertIn("the result is then known: `local`", FLAT)


if __name__ == "__main__":
    unittest.main()
