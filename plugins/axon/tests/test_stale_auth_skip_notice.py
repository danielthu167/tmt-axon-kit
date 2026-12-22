"""TASK-311: `ship create-mr` says so when a stale project-effect authorization
was soft-skipped. The skip result is `ok`, so without the stderr notice the
pending re-authorization would never be mentioned again.

Reuses `_ShipGateHarness` from `test_ship_l3_gate` (a plain mixin with no
`test_*` methods of its own, so importing it here does not double-run any
existing test)."""

import contextlib
import io
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from test_ship_l3_gate import _ShipGateHarness


class StaleAuthSkipNoticeTest(_ShipGateHarness, unittest.TestCase):

    def test_create_mr_notices_soft_skipped_stale_authorization(self):
        header = "# axon-applies-paths: never-touched/**\n"
        body = "import json; print(json.dumps({'status':'ok','message':'%s'}))\n"
        self.make_effect("scoped", header + body % "v1")
        self.write_rules([{
            "id": "scoped", "when": "ship.step.before:create-mr",
            "effect": "scoped", "reason": "TASK-311 test",
        }])
        self.make_effect("scoped", header + body % "v2")
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        # The skip needs at least one authored file, none of them in scope.
        self.commit_task_change_and_refresh_ship_evidence()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.create_mr(
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main")
        notices = [json.loads(line) for line in err.getvalue().splitlines()
                   if line.startswith("{")]
        self.assertEqual(
            [(n["status"], n["code"], n["results"][0]["ruleId"]) for n in notices],
            [("notice", "skip-stale-auth-out-of-scope", "scoped")])


if __name__ == "__main__":
    unittest.main()
