"""Machine-wide global decision rules (~/.axon/rules.json) and layered merge."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import SCRIPT, install_fake_github_identity

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parents[1]


class GlobalRulesHarness(unittest.TestCase):
    """Every case points AXON_KIT_HOME at a scratch dir — never the real ~/.axon."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.env = install_fake_github_identity(self.repo)
        self.axon_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.axon_home.cleanup)
        self.env["AXON_KIT_HOME"] = self.axon_home.name

    @property
    def rules_path(self):
        return pathlib.Path(self.axon_home.name) / "rules.json"

    @property
    def config_path(self):
        return pathlib.Path(self.axon_home.name) / "config.json"

    def cli(self, *args, expect_ok=True):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env)
        if expect_ok:
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return proc

    def init_workspace(self):
        self.cli("init")

    def enforce(self, scope, candidates=None):
        args = ["policy", "enforce", "--scope", scope, "--json"]
        if candidates:
            args.extend(["--candidates", candidates])
        return json.loads(self.cli(*args).stdout)

    def write_rules_store(self, payload):
        self.rules_path.parent.mkdir(parents=True, exist_ok=True)
        self.rules_path.write_text(
            json.dumps(payload) if not isinstance(payload, str) else payload,
            encoding="utf-8")

    def import_task_state(self):
        sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
        import task_state
        previous = os.environ.get("AXON_KIT_HOME")
        os.environ["AXON_KIT_HOME"] = self.axon_home.name
        self.addCleanup(
            lambda: (
                os.environ.pop("AXON_KIT_HOME", None)
                if previous is None
                else os.environ.__setitem__("AXON_KIT_HOME", previous)))
        return task_state


class GlobalStoreTest(GlobalRulesHarness):
    def test_load_global_rules_rejects_malformed_store_strict(self):
        ts = self.import_task_state()
        self.write_rules_store("{not json")
        with self.assertRaises(SystemExit):
            ts.load_global_rules(strict=True)

        self.write_rules_store({
            "schemaVersion": 1,
            "rules": [{"id": "bad", "scope": "lang.docs", "op": "nope",
                       "value": "x"}],
        })
        with self.assertRaises(SystemExit):
            ts.load_global_rules(strict=True)

        self.write_rules_store({
            "schemaVersion": 1,
            "rules": [{"id": "fx", "when": "ship", "effect": "bump-version",
                       "reason": "nope"}],
        })
        with self.assertRaises(SystemExit):
            ts.load_global_rules(strict=True)

    def test_load_global_rules_fail_open_on_enforce_path(self):
        ts = self.import_task_state()
        self.write_rules_store("{not json")
        self.assertEqual(ts.load_global_rules(strict=False), [])

        self.write_rules_store({
            "schemaVersion": 1,
            "rules": [{"id": "fx", "when": "ship", "effect": "bump-version",
                       "reason": "nope"}],
        })
        self.assertEqual(ts.load_global_rules(strict=False), [])

    def test_global_rule_scopes_defaults_to_fallback_constant(self):
        ts = self.import_task_state()
        self.assertEqual(ts.global_rule_scopes(), ts.GLOBAL_FALLBACK_SCOPES)

    def test_global_rule_scopes_honours_config_override(self):
        ts = self.import_task_state()
        ts.save_global_config({"globalRuleScopes": ["lang.docs"]})
        self.assertEqual(ts.global_rule_scopes(), {"lang.docs"})

    def test_save_and_load_round_trip(self):
        ts = self.import_task_state()
        rule = {"id": "g-lang", "scope": "lang.docs", "op": "lock",
                "value": "fr", "createdBy": "user", "mode": "ask"}
        ts.save_global_rules([rule])
        stored = json.loads(self.rules_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["schemaVersion"], 1)
        self.assertEqual(stored["rules"], [rule])
        self.assertEqual(ts.load_global_rules(strict=True), [rule])


class LayeredEnforceTest(GlobalRulesHarness):
    def test_global_lock_binds_when_project_has_no_rule(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-lang", "--scope", "lang.docs",
                 "--op", "lock", "--value", "vi")
        out = self.enforce("lang.docs")
        self.assertEqual(out["decision"], "lock")
        self.assertEqual(out["value"], "vi")
        self.assertEqual(out["source"], "global")
        self.assertEqual(out["ruleId"], "g-lang")

    def test_project_default_beats_global_lock(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-lang", "--scope", "lang.docs",
                 "--op", "lock", "--value", "vi")
        self.cli("policy", "rule", "add",
                 "--id", "local-lang", "--scope", "lang.docs",
                 "--op", "default", "--value", "en")
        out = self.enforce("lang.docs")
        self.assertEqual(out["value"], "en")
        self.assertEqual(out["source"], "local")
        self.assertEqual(out["decision"], "default")

    def test_non_opt_in_scope_ignores_global_lock(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-ship", "--scope", "ship.level",
                 "--op", "lock", "--value", "L3")
        out = self.enforce("ship.level", "L0,L1,L2,L3")
        self.assertEqual(out["decision"], "none")

    def test_global_decision_carries_rule_id(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-lang", "--scope", "lang.docs",
                 "--op", "lock", "--value", "vi")
        out = self.enforce("lang.docs")
        self.assertEqual(out["source"], "global")
        self.assertEqual(out["ruleId"], "g-lang")


    def test_empty_opt_in_still_reaches_builtin(self):
        self.init_workspace()
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps({"schemaVersion": 1, "globalRuleScopes": [],
                        }),
            encoding="utf-8")
        out = self.enforce("lang.docs")
        self.assertEqual(out["decision"], "default")
        self.assertEqual(out["source"], "builtin")
        self.assertEqual(out["value"], "en")

    def test_project_lang_default_beats_global_lang_docs(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-docs", "--scope", "lang.docs",
                 "--op", "lock", "--value", "en")
        self.cli("policy", "rule", "add",
                 "--id", "p-default", "--scope", "lang.default",
                 "--op", "default", "--value", "vi")
        out = self.enforce("lang.docs")
        self.assertEqual(out["value"], "vi")
        self.assertEqual(out["source"], "local")
        self.assertEqual(out["tier"], "lang.default")

    def test_global_lang_docs_binds_when_project_has_no_lang_rules(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-docs", "--scope", "lang.docs",
                 "--op", "lock", "--value", "vi")
        out = self.enforce("lang.docs")
        self.assertEqual(out["decision"], "lock")
        self.assertEqual(out["value"], "vi")
        self.assertEqual(out["source"], "global")
        self.assertEqual(out["tier"], "own_rule")
        self.assertEqual(out["ruleId"], "g-docs")

    def test_lang_falls_back_to_global_profile_language(self):
        self.init_workspace()
        self.cli("profile", "set", "--language", "vi")
        out = self.enforce("lang.chat")
        self.assertEqual(out["decision"], "lock")
        self.assertEqual(out["value"], "vi")
        self.assertEqual(out["source"], "global")
        self.assertEqual(out["tier"], "global_profile")
        self.assertEqual(out["ruleId"], "axon-lang-chat")


class GlobalRuleCliTest(GlobalRulesHarness):
    def test_add_list_remove_global(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-lang", "--scope", "lang.docs",
                 "--op", "lock", "--value", "vi")
        listing = json.loads(
            self.cli("policy", "rule", "list", "--json").stdout)
        rows = listing["rules"]
        layers = {(r["id"], r["layer"]) for r in rows}
        self.assertIn(("g-lang", "global"), layers)

        only_global = json.loads(
            self.cli("policy", "rule", "list", "--global", "--json").stdout)
        self.assertEqual(
            [r["id"] for r in only_global["rules"]], ["g-lang"])
        self.assertTrue(all(r["layer"] == "global" for r in only_global["rules"]))

        shown = json.loads(
            self.cli("policy", "rule", "show", "--global", "g-lang").stdout)
        self.assertEqual(shown["id"], "g-lang")

        self.cli("policy", "rule", "remove", "--global", "g-lang")
        only_global = json.loads(
            self.cli("policy", "rule", "list", "--global", "--json").stdout)
        self.assertEqual(only_global["rules"], [])

    def test_project_list_unchanged_by_global_add_for_project_store(self):
        self.init_workspace()
        self.cli("policy", "rule", "add",
                 "--id", "local-ship", "--scope", "ship.level",
                 "--op", "lock", "--value", "L2")
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-lang", "--scope", "lang.docs",
                 "--op", "lock", "--value", "vi")
        # Project policy.json must not grow the global rule.
        policy = json.loads(
            (self.repo / ".planning" / "project" / "policy.json").read_text(
                encoding="utf-8"))
        # Init seeds the post-handoff checkout rule; only the global one must be absent.
        self.assertEqual(
            [r["id"] for r in policy.get("rules", [])],
            ["ship-default-checkout-v1", "local-ship"])

    def test_effect_rule_global_rejected(self):
        self.init_workspace()
        proc = self.cli(
            "policy", "rule", "add", "--global",
            "--id", "g-fx", "--when", "ship", "--effect", "bump-version",
            "--reason", "nope", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("effect", (proc.stderr + proc.stdout).lower())

    def test_list_human_output_shows_layer(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-lang", "--scope", "lang.docs",
                 "--op", "lock", "--value", "vi")
        out = self.cli("policy", "rule", "list").stdout
        self.assertIn("layer=global", out)
        self.assertIn("g-lang", out)

    # --- TASK-277: conflicts are checked within the global layer only -----------
    def test_global_lock_vs_global_forbid_needs_decision(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-lang", "--scope", "ship.level",
                 "--op", "lock", "--value", "L3")
        proc = self.cli("policy", "rule", "add", "--global",
                        "--id", "g-no", "--scope", "ship.level",
                        "--op", "forbid", "--value", "L3", expect_ok=False)
        self.assertEqual(proc.returncode, 4, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["status"], "needs-decision")
        stored = json.loads(self.rules_path.read_text(encoding="utf-8"))
        self.assertEqual([r["id"] for r in stored["rules"]], ["g-lang"])

    def test_cross_layer_lock_override_still_saves(self):
        self.init_workspace()
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-lang", "--scope", "ship.level",
                 "--op", "lock", "--value", "L3")
        self.cli("policy", "rule", "add",
                 "--id", "local-lang", "--scope", "ship.level",
                 "--op", "lock", "--value", "L2")
        self.cli("policy", "rule", "add", "--global",
                 "--id", "g-no-lite", "--scope", "ship.level",
                 "--op", "forbid", "--value", "L2")
        out = self.enforce("ship.level", "L0,L1,L2,L3")
        self.assertEqual(out["value"], "L2")
        self.assertEqual(out["source"], "local")

    def test_malformed_global_file_fails_closed_on_global_add(self):
        self.init_workspace()
        self.write_rules_store({
            "schemaVersion": 1,
            "rules": [{"id": "g-bad", "scope": "lang.docs", "op": "lock",
                       "value": "vi",
                       "touches": [{"resource": "apps:x", "action": "stop"}]}],
        })
        before = self.rules_path.read_bytes()
        proc = self.cli("policy", "rule", "add", "--global",
                        "--id", "g-new", "--scope", "lang.docs",
                        "--op", "lock", "--value", "vi", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.rules_path.read_bytes(), before)

    def test_doctor_reports_invalid_global_store_even_with_broken_policy(self):
        self.init_workspace()
        ts = self.import_task_state()
        self.write_rules_store("{not json")
        (self.repo / ".planning" / "project" / "policy.json").write_text(
            "{broken", encoding="utf-8")
        codes = [i["code"] for i in ts.doctor_data(self.repo)["issues"]]
        self.assertIn("invalid_policy", codes)
        self.assertIn("global_rules_invalid", codes)


if __name__ == "__main__":
    unittest.main()
