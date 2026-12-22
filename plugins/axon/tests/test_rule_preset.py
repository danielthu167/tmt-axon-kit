import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
CLI = SCRIPTS / "task_state.py"


def run(repo, *args):
    return subprocess.run(
        [sys.executable, str(CLI), "--repo", str(repo), *args],
        capture_output=True, text=True)


class RulePresetTest(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q"], cwd=self.repo)
        run(self.repo, "init")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def _mode(self):
        return json.loads(
            run(self.repo, "config", "approval", "show", "--json").stdout
        )["defaultApprovalMode"]

    def _enforce(self, scope):
        return json.loads(
            run(self.repo, "policy", "enforce", "--scope", scope, "--json").stdout)

    def test_fast_sets_mode_and_locks(self):
        self.assertEqual(run(self.repo, "policy", "rule", "preset", "fast").returncode, 0)
        self.assertEqual(self._mode(), "autonomous")
        for scope, val in (("ship.level", "L3"), ("execute.mode", "subagent"),
                           ("plan.testStrategy", "auto")):
            d = self._enforce(scope)
            self.assertEqual((d["decision"], d.get("value")), ("lock", val), scope)

    def test_careful_reverts(self):
        run(self.repo, "policy", "rule", "preset", "fast")
        run(self.repo, "policy", "rule", "preset", "careful")
        self.assertEqual(self._mode(), "checkpoints")
        for scope in ("ship.level", "execute.mode", "plan.testStrategy"):
            self.assertEqual(self._enforce(scope)["decision"], "none", scope)

    def test_fast_touches_only_safe_scopes(self):
        # Safety invariant: a profile may pin decision *values* but must never
        # attach a rule to an action gate (cancel/archive/scope approval/ship
        # decision itself). Locking ship.level pins the LEVEL, not the ship
        # go-ahead. Assert the exact set of scopes the preset owns.
        run(self.repo, "policy", "rule", "preset", "fast")
        rules = json.loads(
            run(self.repo, "policy", "rule", "list", "--json").stdout)["rules"]
        preset_scopes = {r["scope"] for r in rules if r["id"].startswith("preset-")}
        self.assertEqual(preset_scopes,
                         {"ship.level", "execute.mode", "plan.testStrategy"})
        for forbidden in ("cancel", "archive", "scope", "ship", "userReadiness"):
            self.assertEqual(self._enforce(forbidden)["decision"], "none", forbidden)

    def test_reserved_preset_prefix_rejected(self):
        r = run(self.repo, "policy", "rule", "add", "--id", "preset-foo",
                "--scope", "ship.level", "--op", "lock", "--value", "L3")
        self.assertNotEqual(r.returncode, 0,
                            "rule add must reject the reserved 'preset-' id prefix")

    def test_reapply_idempotent(self):
        run(self.repo, "policy", "rule", "preset", "fast")
        self.assertEqual(run(self.repo, "policy", "rule", "preset", "fast").returncode, 0)
        rules = json.loads(
            run(self.repo, "policy", "rule", "list", "--json").stdout)["rules"]
        ids = [r["id"] for r in rules]
        self.assertEqual(len(ids), len(set(ids)))

    def test_preset_keeps_user_rules(self):
        run(self.repo, "policy", "rule", "add", "--id", "my-rule",
            "--scope", "ship.level", "--op", "default", "--value", "L1")
        run(self.repo, "policy", "rule", "preset", "fast")
        run(self.repo, "policy", "rule", "preset", "careful")
        ids = [r["id"] for r in json.loads(
            run(self.repo, "policy", "rule", "list", "--json").stdout)["rules"]]
        self.assertIn("my-rule", ids)


if __name__ == "__main__":
    unittest.main()
