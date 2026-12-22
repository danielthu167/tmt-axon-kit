import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
CLI = SCRIPTS / "task_state.py"
CONTRACT = SCRIPTS.parent / "skills" / "interaction-contract" / "SKILL.md"


_AXON_REF = re.compile(r"^<!-- axon-ref: (references/[a-z0-9-]+\.md) -->\n[^\n]*\n\n?", re.M)


def splice_skill(path: pathlib.Path) -> str:
    """Return a SKILL.md with each on-demand reference spliced back where its marker sits."""
    text = path.read_text(encoding="utf-8")
    if path.name != "SKILL.md":
        return text
    return _AXON_REF.sub(
        lambda m: (path.parent / m.group(1)).read_text(encoding="utf-8").split("\n", 3)[3], text)


def run(repo, *args):
    return subprocess.run(
        [sys.executable, str(CLI), "--repo", str(repo), *args],
        capture_output=True, text=True)


class ScopeRegistryTest(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q"], cwd=self.repo)
        run(self.repo, "init")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def test_lock_execute_mode_is_enforced(self):
        run(self.repo, "policy", "rule", "add", "--id", "pin-mode",
            "--scope", "execute.mode", "--op", "lock", "--value", "subagent")
        d = json.loads(run(self.repo, "policy", "enforce",
                           "--scope", "execute.mode", "--json").stdout)
        self.assertEqual(d["decision"], "lock")
        self.assertEqual(d["value"], "subagent")

    def test_unknown_rule_scope_is_none(self):
        d = json.loads(run(self.repo, "policy", "enforce",
                           "--scope", "plan.testStrategy", "--json").stdout)
        self.assertEqual(d["decision"], "none")

    def test_new_scopes_documented_in_registry(self):
        # Assert the actual table ROW exists (| `scope` | ...), not just the
        # substring somewhere in prose, so the guard protects the registry table.
        text = splice_skill(CONTRACT)
        for scope in ("execute.mode", "execute.approval", "plan.testStrategy",
                      "execution.autoReadiness", "plan.review"):
            self.assertIn(f"| `{scope}` |", text,
                          f"{scope} missing a row in the scope registry table")

    def _registry_texts(self):
        root = SCRIPTS.parent
        return {
            "policy-scopes.md": (root / "skills" / "lean-core" / "references"
                                 / "policy-scopes.md").read_text(encoding="utf-8"),
            "interaction-contract": splice_skill(CONTRACT),
            "rule.md": (root / "commands" / "rule.md").read_text(encoding="utf-8"),
        }

    def _row(self, text, scope):
        rows = [ln for ln in text.splitlines() if ln.startswith(f"| `{scope}` |")]
        return rows[0] if rows else ""

    def test_execute_mode_row_lists_cloud(self):
        # Fails on a registry whose execute.mode row still ends at parallel:
        # the value set is documented, not enforced, so the row is the contract.
        for name, text in self._registry_texts().items():
            if name == "rule.md":
                continue  # prose list, covered by the lockable-scopes test below
            row = self._row(text, "execute.mode")
            self.assertIn("`cloud`", row, f"{name}: execute.mode row lacks cloud")

    def test_execute_cloud_scope_documents_off_prefer_only_and_the_legacy_aliases(self):
        # execute.cloud is the cloud mode: off (default) / prefer / only; the TASK-352
        # values enabled / disabled stay readable as aliases of only / off.
        for name, text in self._registry_texts().items():
            if name == "rule.md":
                continue
            row = self._row(text, "execute.cloud")
            self.assertTrue(row, f"{name}: no execute.cloud row")
            for value in ("off", "prefer", "only"):
                self.assertIn(f"`{value}`", row, f"{name}: row lacks {value}")
            self.assertIn("`enabled`", row, f"{name}: row lacks the legacy alias")
            self.assertIn("`disabled`", row, f"{name}: row lacks the legacy alias")

    def test_per_host_cloud_override_has_a_row_naming_the_order(self):
        for name, text in self._registry_texts().items():
            if name == "rule.md":
                continue
            row = self._row(text, "execute.cloud.<host>")
            self.assertTrue(row, f"{name}: no execute.cloud.<host> row")
            self.assertIn("`execute.cloud`", row, f"{name}: row must say it overrides the default")
            self.assertIn("project", row, f"{name}: row must name the layer order")

    def test_cloud_scopes_are_global_opt_in_but_execute_mode_is_not(self):
        sys.path.insert(0, str(SCRIPTS))
        import task_state
        for scope in ("execute.cloud", "execute.cloud.model", "execute.cloud.effort",
                      "execute.cloud.waitBudgetMinutes"):
            self.assertIn(scope, task_state.GLOBAL_FALLBACK_SCOPES)
        self.assertNotIn("execute.mode", task_state.GLOBAL_FALLBACK_SCOPES)

    def test_cloud_model_and_effort_are_scopes_not_new_engine_code(self):
        # Model/effort for cloud runs ride on the same open-ended registry: a row each.
        for name, text in self._registry_texts().items():
            if name == "rule.md":
                continue
            for scope in ("execute.cloud.model", "execute.cloud.effort"):
                self.assertTrue(self._row(text, scope), f"{name}: no {scope} row")
        effort_row = self._row(self._registry_texts()["policy-scopes.md"], "execute.cloud.effort")
        for level in ("low", "medium", "high", "xhigh", "max"):
            self.assertIn(f"`{level}`", effort_row)

    def test_cloud_wait_budget_has_a_row_in_both_registries(self):
        for name, text in self._registry_texts().items():
            if name == "rule.md":
                continue
            row = self._row(text, "execute.cloud.waitBudgetMinutes")
            self.assertTrue(row, f"{name}: no execute.cloud.waitBudgetMinutes row")
            self.assertIn("60", row)

    def test_execute_command_points_at_the_cloud_command_with_consent(self):
        # TASK-353: `/axon:cloud` is the front door; execute.md only points at it.
        body = " ".join((SCRIPTS.parent / "commands" / "execute.md").read_text(encoding="utf-8").split())
        self.assertIn("/axon:cloud set prefer", body)
        self.assertIn("consent to upload", body)
        self.assertNotIn("policy rule add --scope execute.cloud", body)

    def test_auto_readiness_scope_needs_no_engine_change(self):
        # The registry is open-ended by design: a new scope is a row plus a rule,
        # never an engine edit. Prove it end to end for execution.autoReadiness.
        run(self.repo, "policy", "rule", "add", "--id", "auto-readiness",
            "--scope", "execution.autoReadiness", "--op", "lock", "--value", "on")
        d = json.loads(run(self.repo, "policy", "enforce",
                           "--scope", "execution.autoReadiness", "--json").stdout)
        self.assertEqual(d["decision"], "lock")
        self.assertEqual(d["value"], "on")

    def test_auto_readiness_defaults_off_when_unset(self):
        # No rule => no standing authorization => /orchestrate must ask.
        d = json.loads(run(self.repo, "policy", "enforce",
                           "--scope", "execution.autoReadiness", "--json").stdout)
        self.assertEqual(d["decision"], "none")


if __name__ == "__main__":
    unittest.main()
