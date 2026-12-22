"""`cloud get|set|unset`: layered, per-host cloud settings (TASK-353).

Every case points AXON_KIT_HOME at a scratch dir, never the real ~/.axon.
"""

from __future__ import annotations

import argparse
import contextlib
import inspect
import io
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import SCRIPT, install_fake_github_identity

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from axon_state.core import AxonRefusal  # noqa: E402
from axon_state.platforms import HOST_CAPABILITIES  # noqa: E402
import cloud_guard  # noqa: E402
import cloud_launch  # noqa: E402
import task_state  # noqa: E402


class CloudSettingsHarness(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.env = install_fake_github_identity(self.repo)
        self.axon_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.axon_home.cleanup)
        self.env["AXON_KIT_HOME"] = self.axon_home.name
        self.cli("init")

    def cli(self, *args, expect_ok=True):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env)
        if expect_ok:
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return proc

    def get(self, host=None):
        args = ["cloud", "get", "--json"]
        if host:
            args += ["--host", host]
        return json.loads(self.cli(*args).stdout)

    def set_(self, value, *, field="mode", host=None, globally=False, expect_ok=True):
        args = ["cloud", "set", "--field", field, "--value", value]
        if host:
            args += ["--host", host]
        if globally:
            args.append("--global")
        return self.cli(*args, expect_ok=expect_ok)

    def write_config(self, payload):
        path = pathlib.Path(self.axon_home.name) / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    def global_rules(self):
        path = pathlib.Path(self.axon_home.name) / "rules.json"
        return json.loads(path.read_text(encoding="utf-8"))["rules"] if path.exists() else []

    def project_rules(self):
        policy = json.loads((self.repo / ".planning" / "project" / "policy.json").read_text(encoding="utf-8"))
        return policy.get("rules", [])


class CloudModeLayering(CloudSettingsHarness):
    def test_fresh_workspace_is_off_from_the_builtin(self):
        got = self.get()
        self.assertEqual((got["mode"], got["modeSource"], got["modeScope"]), ("off", "builtin", "builtin"))
        self.assertIsNone(got["warning"])

    def test_set_writes_a_lock_rule_under_a_stable_id(self):
        self.set_("prefer")
        decision = json.loads(self.cli("policy", "enforce", "--scope", "execute.cloud", "--json").stdout)
        self.assertEqual((decision["decision"], decision["value"], decision["ruleId"]),
                         ("lock", "prefer", "axon-cloud-mode"))
        self.assertEqual(self.get()["mode"], "prefer")

    def test_setting_twice_replaces_instead_of_stacking(self):
        self.set_("prefer")
        self.set_("only")
        rules = [r for r in self.project_rules() if r["id"] == "axon-cloud-mode"]
        self.assertEqual([r["value"] for r in rules], ["only"])

    def test_global_binds_only_when_the_project_decided_nothing(self):
        self.set_("prefer", globally=True)
        got = self.get()
        self.assertEqual((got["mode"], got["modeSource"]), ("prefer", "global"))

    def test_project_off_beats_global_prefer(self):
        self.set_("prefer", globally=True)
        self.set_("off")
        got = self.get()
        self.assertEqual((got["mode"], got["modeSource"]), ("off", "local"))

    def test_execute_mode_is_never_read_from_the_machine_layer(self):
        # Regression guard (passes today): a global `execute.mode` would silently change
        # how every unrelated repo runs, so the cloud scopes must not widen that.
        self.cli("policy", "rule", "add", "--id", "g-mode", "--scope", "execute.mode",
                 "--op", "lock", "--value", "cloud", "--global")
        decision = json.loads(self.cli("policy", "enforce", "--scope", "execute.mode", "--json").stdout)
        self.assertEqual(decision["decision"], "none")

    def test_explicit_global_scope_list_without_cloud_makes_a_global_write_inert_with_a_note(self):
        self.write_config({"globalRuleScopes": ["lang.docs"]})
        out = json.loads(self.set_("prefer", globally=True).stdout)
        self.assertIn("globalRuleScopes", out["note"])
        self.assertEqual(self.get()["mode"], "off")

    def test_empty_global_scope_list_keeps_the_builtin_and_ignores_a_global_rule(self):
        self.write_config({"globalRuleScopes": []})
        self.cli("policy", "rule", "add", "--id", "g-cloud", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "prefer", "--global")
        got = self.get()
        self.assertEqual((got["mode"], got["modeSource"]), ("off", "builtin"))

    def test_unset_clears_only_the_named_layer(self):
        self.set_("prefer", globally=True)
        self.set_("off")
        self.cli("cloud", "unset", "--field", "mode")
        got = self.get()
        self.assertEqual((got["mode"], got["modeSource"]), ("prefer", "global"))
        self.cli("cloud", "unset", "--field", "mode", "--global")
        self.assertEqual(self.get()["modeSource"], "builtin")
        self.assertEqual(self.global_rules(), [])


class CloudModePerHost(CloudSettingsHarness):
    def test_host_override_wins_for_its_host_only(self):
        self.set_("only")
        self.set_("off", host="codex")
        codex, claude = self.get("codex"), self.get("claude")
        self.assertEqual((codex["mode"], codex["modeScope"]), ("off", "execute.cloud.codex"))
        self.assertEqual((claude["mode"], claude["modeScope"]), ("only", "execute.cloud"))

    def test_project_default_beats_a_global_host_specific_rule(self):
        self.set_("prefer", host="claude", globally=True)
        self.set_("off")
        got = self.get("claude")
        self.assertEqual((got["mode"], got["modeSource"]), ("off", "local"))

    def test_project_host_specific_beats_a_global_default(self):
        self.set_("off", globally=True)
        self.set_("prefer", host="claude")
        self.assertEqual(self.get("claude")["mode"], "prefer")

    def test_without_host_only_the_default_scope_is_read(self):
        # Regression guard: passes on any sane build; it pins "never guess the host".
        self.set_("only", host="claude")
        self.assertEqual(self.get()["mode"], "off")

    def test_unknown_host_is_refused_and_nothing_is_written(self):
        proc = self.set_("only", host="nope", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("claude", proc.stderr + proc.stdout)
        self.assertEqual(self.project_rules(), [r for r in self.project_rules() if not r["id"].startswith("axon-cloud")])

    def test_host_model_is_scoped(self):
        self.set_("opus", field="model", host="claude")
        self.assertEqual(self.get("claude")["model"], "opus")
        self.assertIsNone(self.get("codex")["model"])

    def test_host_without_a_launcher_still_writes_but_says_it_cannot_run_cloud(self):
        out = json.loads(self.set_("only", host="cursor").stdout)
        self.assertIn("cursor", out["note"])
        self.assertEqual(self.get("cursor")["mode"], "only")
        quiet = json.loads(self.set_("prefer", host="claude").stdout)
        self.assertIsNone(quiet.get("note"))

    def test_global_host_write_outside_the_opt_in_list_is_inert_with_a_note(self):
        self.write_config({"globalRuleScopes": ["execute.cloud"]})
        out = json.loads(self.set_("prefer", host="claude", globally=True).stdout)
        self.assertIn("globalRuleScopes", out["note"])

    def test_every_host_scope_is_opted_in_by_default_from_the_registry(self):
        sys.path.insert(0, str(SCRIPTS))
        import task_state
        for host in HOST_CAPABILITIES:
            self.assertIn(f"execute.cloud.{host}", task_state.GLOBAL_FALLBACK_SCOPES)

    def test_a_host_scope_non_lock_rule_decides_before_a_default_scope_lock(self):
        # Review M1 / spec decision 8, "first decision wins": a project that wrote a rule
        # about cloud on this host did decide it, so a less specific lock must not
        # re-enable cloud for that host. Other hosts still see the lock.
        self.cli("policy", "rule", "add", "--id", "soft", "--scope", "execute.cloud.claude",
                 "--op", "default", "--value", "off")
        self.cli("policy", "rule", "add", "--id", "hard", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "only")
        claude, codex = self.get("claude"), self.get("codex")
        self.assertEqual((claude["mode"], claude["modeScope"]), ("off", "execute.cloud.claude"))
        self.assertIn("soft", claude["warning"])
        self.assertEqual((codex["mode"], codex["modeScope"]), ("only", "execute.cloud"))

    def test_a_lock_and_a_non_lock_on_the_same_scope_resolve_to_the_lock(self):
        self.cli("policy", "rule", "add", "--id", "soft", "--scope", "execute.cloud.claude",
                 "--op", "default", "--value", "off")
        self.cli("policy", "rule", "add", "--id", "hard", "--scope", "execute.cloud.claude",
                 "--op", "lock", "--value", "prefer")
        self.assertEqual(self.get("claude")["mode"], "prefer")


class CloudValidation(CloudSettingsHarness):
    def test_bad_values_are_refused_and_nothing_is_written(self):
        for field, value in (("mode", "enabled"), ("mode", "bogus"), ("effort", "ultra"), ("model", "a b")):
            proc = self.set_(value, field=field, expect_ok=False)
            self.assertNotEqual(proc.returncode, 0, f"{field}={value} must be refused")
        self.assertEqual([r for r in self.project_rules() if r["id"].startswith("axon-cloud")], [])

    def test_model_and_effort_round_trip(self):
        self.set_("claude-opus-5-5", field="model")
        self.set_("high", field="effort")
        got = self.get()
        self.assertEqual((got["model"], got["effort"]), ("claude-opus-5-5", "high"))

    def test_cloud_artifacts_setting(self):
        self.assertIsNone(self.get()["artifacts"])
        self.set_(".dart_tool/,ephemeral/,*.xcconfig", field="artifacts")
        self.assertEqual(self.get()["artifacts"], ".dart_tool/,ephemeral/,*.xcconfig")
        for bad in ("", "/abs/", "../up/", "!keep", "a,,b", "sp ace/", ".planning/", ".git/"):
            self.assertNotEqual(self.set_(bad, field="artifacts", expect_ok=False).returncode, 0, bad)
        self.cli("cloud", "unset", "--field", "artifacts")
        self.assertIsNone(self.get()["artifacts"])

    def test_cloud_wait_budget_setting(self):
        self.assertEqual(self.get()["waitBudgetMinutes"], 60)
        self.set_("90", field="wait")
        self.assertEqual(self.get()["waitBudgetMinutes"], 90)
        self.set_("720", field="wait")
        self.assertEqual(self.get()["waitBudgetMinutes"], 720)
        for bad in ("0", "721", "abc", "1.5", "-3"):
            self.assertNotEqual(self.set_(bad, field="wait", expect_ok=False).returncode, 0, bad)
        self.assertEqual(self.get()["waitBudgetMinutes"], 720)
        self.cli("cloud", "unset", "--field", "wait")
        self.assertEqual(self.get()["waitBudgetMinutes"], 60)
        self.cli("policy", "rule", "add", "--id", "bad-wait", "--scope", "execute.cloud.waitBudgetMinutes",
                 "--op", "lock", "--value", "9999")
        got = self.get()
        self.assertEqual(got["waitBudgetMinutes"], 60)
        self.assertIn("wait budget", got["warning"])

    def test_an_invalid_project_value_reads_as_off_with_a_warning(self):
        self.cli("policy", "rule", "add", "--id", "bad", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "bogus")
        got = self.get()
        self.assertEqual(got["mode"], "off")
        self.assertIn("bogus", got["warning"])

    def test_an_invalid_global_value_reads_as_off_with_a_warning(self):
        self.cli("policy", "rule", "add", "--id", "bad", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "bogus", "--global")
        got = self.get()
        self.assertEqual(got["mode"], "off")
        self.assertIn("bogus", got["warning"])

    def test_a_bogus_project_value_shadows_a_valid_global_one_and_fails_closed(self):
        self.set_("prefer", globally=True)
        self.cli("policy", "rule", "add", "--id", "bad", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "bogus")
        got = self.get()
        self.assertEqual(got["mode"], "off")
        self.assertIsNotNone(got["warning"])

    def test_legacy_enabled_rule_reads_as_only(self):
        self.cli("policy", "rule", "add", "--id", "legacy", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "enabled")
        self.assertEqual(self.get()["mode"], "only")


class CloudForeignLocks(CloudSettingsHarness):
    """Review C1: a lock written earlier under another id (TASK-352's documented way,
    `/axon:rule add --scope execute.cloud --op lock --value enabled`) must not outlive
    `cloud set` / `cloud unset`, or turning cloud off silently fails."""

    def seed_foreign_lock(self, value="enabled", rule_id="execute-cloud", scope="execute.cloud",
                          accept=None):
        args = ["policy", "rule", "add", "--id", rule_id, "--scope", scope,
                "--op", "lock", "--value", value]
        if accept:
            args += ["--accept-conflict", accept, "--reason", "test seeds two locks on purpose"]
        self.cli(*args)

    def test_set_off_replaces_a_foreign_lock_and_says_so(self):
        self.seed_foreign_lock()
        self.assertEqual(self.get()["mode"], "only")
        out = json.loads(self.set_("off").stdout)
        self.assertIn("execute-cloud", out["note"])
        got = self.get()
        self.assertEqual((got["mode"], got["local"]), ("off", "off"))
        self.assertEqual([r["id"] for r in self.project_rules() if r.get("scope") == "execute.cloud"],
                         ["axon-cloud-mode"])

    def test_set_prefer_over_a_foreign_enabled_lock_leaves_exactly_one_lock(self):
        self.seed_foreign_lock()
        self.set_("prefer")
        locks = [r for r in self.project_rules()
                 if r.get("scope") == "execute.cloud" and r.get("op") == "lock"]
        self.assertEqual([r["value"] for r in locks], ["prefer"])
        self.assertEqual(self.get()["mode"], "prefer")

    def test_unset_removes_a_foreign_lock_too(self):
        self.seed_foreign_lock()
        self.cli("cloud", "unset", "--field", "mode")
        self.assertEqual(self.get()["modeSource"], "builtin")

    def test_a_foreign_lock_on_another_scope_is_left_alone(self):
        self.seed_foreign_lock(scope="execute.cloud.codex", rule_id="codex-only", value="only")
        self.set_("off")
        self.assertEqual(self.get("codex")["mode"], "only")

    def test_two_hand_written_locks_on_one_scope_are_reported(self):
        self.seed_foreign_lock(value="only", rule_id="first")
        self.seed_foreign_lock(value="off", rule_id="second", accept="first")
        got = self.get()
        self.assertEqual(got["mode"], "only")
        self.assertIn("second", got["warning"])
        self.assertIn("first", got["warning"])


class CloudMatrix(CloudSettingsHarness):
    """`cloud get --all-hosts`: one read-only row per registry host (TASK-362)."""

    def matrix(self):
        return json.loads(self.cli("cloud", "get", "--all-hosts", "--json").stdout)

    def by_host(self):
        return {row["host"]: row for row in self.matrix()}

    def in_process(self):
        out = io.StringIO()
        args = argparse.Namespace(repo=str(self.repo), host=None, gate=False, json=True,
                                  all_hosts=True)
        env = {"AXON_KIT_HOME": self.axon_home.name}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            task_state.cmd_cloud_get(args)
        return json.loads(out.getvalue())

    def test_all_hosts_lists_every_registry_host_in_order(self):
        rows = self.matrix()
        self.assertIsInstance(rows, list)
        self.assertEqual([r["host"] for r in rows], list(HOST_CAPABILITIES))
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertEqual(row["launcher"], row["host"] in cloud_launch.CLOUD_LAUNCHERS)
        self.assertEqual(cloud_launch.CLOUD_MODES, ("off", "prefer", "only"))

    def test_all_hosts_text_output_lists_every_host(self):
        text = self.cli("cloud", "get", "--all-hosts").stdout
        for host in HOST_CAPABILITIES:
            self.assertIn(host, text)

    def test_matrix_claude_only_others_prefer(self):
        self.set_("prefer")
        self.set_("only", host="claude")
        rows = self.by_host()
        self.assertEqual((rows["claude"]["mode"], rows["claude"]["modeScope"]),
                         ("only", "execute.cloud.claude"))
        self.assertEqual(len(rows), 6)
        for host, row in rows.items():
            if host != "claude":
                self.assertEqual((row["mode"], row["modeScope"]), ("prefer", "execute.cloud"), host)

    def test_matrix_row_equals_single_host_get(self):
        self.set_("prefer")
        self.set_("only", host="claude")
        self.set_("off", host="codex")
        rows = self.by_host()
        for host in HOST_CAPABILITIES:
            single = self.get(host)
            for key in ("mode", "modeSource", "modeScope"):
                self.assertEqual(rows[host][key], single[key], (host, key))

    def test_all_hosts_conflicts_with_host(self):
        proc = self.cli("cloud", "get", "--all-hosts", "--host", "codex", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        text = proc.stderr + proc.stdout
        self.assertIn("--all-hosts", text)
        self.assertIn("--host", text)

    def test_matrix_project_host_forbid_is_off_for_that_host_only(self):
        self.set_("only", globally=True)
        self.cli("policy", "rule", "add", "--id", "no-claude", "--scope", "execute.cloud.claude",
                 "--op", "forbid", "--value", "only,prefer,enabled")
        rows = self.by_host()
        self.assertEqual(rows["claude"]["mode"], "off")
        self.assertEqual(rows["claude"]["modeSource"], "local")
        for host, row in rows.items():
            if host != "claude":
                self.assertEqual(row["mode"], "only", host)

    def test_matrix_global_layer_and_project_override(self):
        self.set_("prefer", globally=True)
        for row in self.matrix():
            self.assertEqual((row["mode"], row["modeSource"]), ("prefer", "global"), row["host"])
        self.set_("off", host="codex")
        rows = self.by_host()
        self.assertEqual((rows["codex"]["mode"], rows["codex"]["modeSource"]), ("off", "local"))
        for host, row in rows.items():
            if host != "codex":
                self.assertEqual(row["modeSource"], "global", host)

    def test_matrix_route_expectation_needs_no_machine_probe(self):
        self.set_("prefer")
        self.set_("only", host="claude")
        self.set_("only", host="cursor")
        self.set_("off", host="gemini")
        with mock.patch.object(cloud_launch, "_signed_in", side_effect=AssertionError("probe")):
            rows = {r["host"]: r for r in self.in_process()}
        self.assertEqual(rows["claude"]["route"], "depends-on-machine")
        self.assertEqual(rows["codex"]["route"], "local")
        self.assertEqual(rows["cursor"]["route"], "stop")
        self.assertEqual(rows["gemini"]["route"], "off")

    def test_matrix_is_read_only(self):
        self.set_("prefer")
        self.set_("only", host="claude", globally=True)
        files = [self.repo / ".planning" / "project" / "policy.json",
                 pathlib.Path(self.axon_home.name) / "rules.json"]
        files += list(self.repo.glob(".planning/**/state.json"))
        before = {f: f.read_bytes() for f in files if f.exists()}
        self.assertTrue(before)
        self.matrix()
        self.cli("cloud", "get", "--all-hosts")
        self.assertEqual(before, {f: f.read_bytes() for f in before})

    def test_matrix_reads_the_machine_store_once(self):
        self.set_("prefer", globally=True)
        with mock.patch.object(task_state, "load_global_rules",
                               wraps=task_state.load_global_rules) as loader:
            rows = self.in_process()
        self.assertEqual(loader.call_count, 1)
        self.assertEqual(len(rows), 6)

    def test_matrix_corrupt_store_warns_on_every_row(self):
        (pathlib.Path(self.axon_home.name) / "rules.json").write_text("{not json", encoding="utf-8")
        rows = self.matrix()
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertEqual(row["mode"], "off")
            self.assertIn("rules.json", row["warning"])


class CloudProjectDecisionWins(CloudSettingsHarness):
    """Review N1: a project that decided anything for the scope, even with a `forbid` or
    `default` rule, must not fall through to a machine-wide lock. Spec decision 5."""

    def machine_only(self):
        self.set_("only", globally=True)

    def test_project_forbid_ends_the_lookup_and_reads_as_off(self):
        self.machine_only()
        self.cli("policy", "rule", "add", "--id", "no-cloud", "--scope", "execute.cloud",
                 "--op", "forbid", "--value", "only,prefer,enabled")
        got = self.get("claude")
        self.assertEqual((got["mode"], got["modeSource"]), ("off", "local"))
        self.assertIn("no-cloud", got["warning"])

    def test_project_default_off_ends_the_lookup_and_reads_as_off(self):
        self.machine_only()
        self.cli("policy", "rule", "add", "--id", "soft-off", "--scope", "execute.cloud",
                 "--op", "default", "--value", "off")
        got = self.get()
        self.assertEqual((got["mode"], got["modeSource"]), ("off", "local"))
        self.assertIn("soft-off", got["warning"])

    def test_project_host_forbid_ends_the_lookup_for_that_host_only(self):
        self.machine_only()
        self.cli("policy", "rule", "add", "--id", "no-claude-cloud", "--scope", "execute.cloud.claude",
                 "--op", "forbid", "--value", "only")
        self.assertEqual(self.get("claude")["mode"], "off")
        self.assertEqual(self.get("codex")["mode"], "only")

    def test_a_lock_in_the_same_layer_still_beats_a_non_lock_rule(self):
        self.cli("policy", "rule", "add", "--id", "soft", "--scope", "execute.cloud",
                 "--op", "default", "--value", "off")
        self.cli("policy", "rule", "add", "--id", "hard", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "only")
        self.assertEqual(self.get()["mode"], "only")

    def test_unset_reports_the_foreign_lock_it_removed(self):
        self.cli("policy", "rule", "add", "--id", "old", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "enabled")
        out = json.loads(self.cli("cloud", "unset", "--field", "mode").stdout)
        self.assertIn("old", out["note"])


class CloudReadSafety(CloudSettingsHarness):
    def test_a_model_name_with_a_trailing_newline_is_refused(self):
        proc = self.set_("claude-opus-5-5\n", field="model", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
    def test_model_names_the_launch_path_rejects_are_refused_at_write(self):
        # Review M1: one source of truth with cloud_brief, so a stored setting never
        # breaks every later cloud run.
        for bad in ("Claude_Opus:4", "OPUS", "a" * 60):
            proc = self.set_(bad, field="model", expect_ok=False)
            self.assertNotEqual(proc.returncode, 0, bad)
        self.set_("claude-opus-5-5", field="model")
        self.assertEqual(self.get()["model"], "claude-opus-5-5")

    def test_effort_levels_match_the_brief_builder(self):
        import cloud_brief
        sys.path.insert(0, str(SCRIPTS))
        import task_state
        self.assertEqual(tuple(task_state.CLOUD_EFFORTS), tuple(cloud_brief.EFFORTS))

    def test_malformed_global_scope_list_does_not_opt_the_consent_scopes_in(self):
        # Review M2.
        self.write_config({"globalRuleScopes": ["lang.docs", 5]})
        self.cli("policy", "rule", "add", "--id", "g-cloud", "--scope", "execute.cloud",
                 "--op", "lock", "--value", "prefer", "--global")
        got = self.get()
        self.assertEqual((got["mode"], got["modeSource"]), ("off", "builtin"))

    def test_corrupt_machine_rule_store_is_reported_not_silent(self):
        # Review M3: an unreadable ~/.axon/rules.json must not quietly turn a global
        # `only` into a local run.
        (pathlib.Path(self.axon_home.name) / "rules.json").write_text("{not json", encoding="utf-8")
        got = self.get()
        self.assertEqual(got["mode"], "off")
        self.assertIn("rules.json", got["warning"])

    def test_missing_machine_rule_store_is_not_a_warning(self):
        self.assertIsNone(self.get()["warning"])


class CloudWorkspaceRequirement(CloudSettingsHarness):
    def test_project_write_without_a_workspace_fails_but_global_works_anywhere(self):
        with tempfile.TemporaryDirectory() as bare:
            subprocess.run(["git", "-C", bare, "init", "-q"], check=True)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--repo", bare, "cloud", "set", "--field", "mode", "--value", "prefer"],
                capture_output=True, text=True, env=self.env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse((pathlib.Path(bare) / ".planning").exists())
            ok = subprocess.run(
                [sys.executable, str(SCRIPT), "--repo", bare, "cloud", "set", "--field", "mode",
                 "--value", "prefer", "--global"],
                capture_output=True, text=True, env=self.env)
            self.assertEqual(ok.returncode, 0, ok.stderr)


GATE_KEYS = {"host", "mode", "modeSource", "modeScope", "warning", "projectLayer", "route", "line",
             "model", "effort", "backend", "apikey", "api", "waitBudgetMinutes", "artifacts",
             "runner", "fallback", "effectiveRunner", "conflict"}


class GateMixin:
    """In-process `cloud get --gate` with the machine probe patched to raise."""

    def run_gate(self, repo=None, host="claude", *, capability=None, signed_in=None, text=False):
        args = argparse.Namespace(repo=str(repo or self.repo), host=host, json=not text, gate=True)
        probes = {"cap": mock.Mock(side_effect=capability or AssertionError("machine probe ran")),
                  "auth": mock.Mock(side_effect=signed_in or AssertionError("sign-in probe ran"))}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_launch, "_machine_capability", probes["cap"]), \
                mock.patch.object(cloud_launch, "_signed_in", probes["auth"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.cmd_cloud_get(args)
        self.assertEqual(err.getvalue(), "", "the gate must not write to stderr")
        self.probes = probes
        return out.getvalue() if text else json.loads(out.getvalue())

    def run_gate_with(self, cap_result, repo=None, host="claude"):
        args = argparse.Namespace(repo=str(repo or self.repo), host=host, json=True, gate=True)
        cap = mock.Mock(side_effect=cap_result) if isinstance(cap_result, BaseException) \
            else mock.Mock(return_value=cap_result)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_launch, "_machine_capability", cap), \
                mock.patch.object(cloud_launch, "_signed_in", mock.Mock(side_effect=AssertionError)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.cmd_cloud_get(args)
        self.assertEqual(err.getvalue(), "")
        self.cap = cap
        return json.loads(out.getvalue())


class UninitializedHarness(CloudSettingsHarness):
    """A plain git repository: no `.planning`, no AXON init."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = pathlib.Path(self.temp.name) / "work"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.env = dict(os.environ)
        self.axon_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.axon_home.cleanup)
        self.env["AXON_KIT_HOME"] = self.axon_home.name

    @property
    def sidecar(self):
        return self.repo / ".git" / "axon-cloud.json"

    def other_dir(self):
        extra = tempfile.TemporaryDirectory()
        self.addCleanup(extra.cleanup)
        return pathlib.Path(extra.name)


class CloudGateContract(GateMixin, CloudSettingsHarness):
    def test_gate_without_host_exits_2(self):
        proc = self.cli("cloud", "get", "--gate", expect_ok=False)
        self.assertEqual(proc.returncode, 2)

    def test_gate_unknown_host_names_valid_hosts(self):
        proc = self.cli("cloud", "get", "--host", "nope", "--gate", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        for host in HOST_CAPABILITIES:
            self.assertIn(host, proc.stderr)

    def test_gate_prints_the_documented_shape_for_off_and_names_the_source(self):
        self.set_("off")
        got = json.loads(self.cli("cloud", "get", "--host", "claude", "--gate", "--json").stdout)
        self.assertEqual(set(got), GATE_KEYS)
        self.assertEqual(got["route"], {"action": "local", "reason": None})
        self.assertEqual(got["projectLayer"], "rules")
        self.assertEqual(got["line"], "")

    def test_gate_with_mode_off_makes_no_machine_probe(self):
        for setup in (lambda: None, lambda: self.set_("off"), lambda: self.set_("off", globally=True)):
            setup()
            got = self.run_gate()
            self.assertEqual(got["route"]["action"], "local")
            self.assertEqual(got["line"], "")
            self.probes["cap"].assert_not_called()
            self.probes["auth"].assert_not_called()

    def test_gate_without_the_flag_keeps_the_old_output(self):
        got = self.get("claude")
        self.assertEqual(set(got), {"mode", "modeSource", "modeScope", "local", "global", "warning",
                                    "model", "effort", "waitBudgetMinutes", "host", "backend", "apikey", "api",
                                    "artifacts", "runner", "conflict"})

    def test_gate_text_output_names_nothing_for_mode_off(self):
        self.set_("off")
        text = self.run_gate(text=True)
        self.assertIn("route   : local", text)
        self.assertNotIn("cloud off", text)
        self.assertNotIn("running locally", text)

    def test_hosts_without_a_launcher_never_reach_the_probe(self):
        hosts = sorted(set(HOST_CAPABILITIES) - cloud_launch.CLOUD_LAUNCHERS)
        self.assertEqual(len(hosts), 5)
        for host in hosts:
            self.set_("only", globally=True)
            got = self.run_gate(host=host)
            self.assertEqual(got["route"]["action"], "stop", host)
            self.assertTrue(got["line"], host)
            self.set_("prefer", globally=True)
            got = self.run_gate(host=host)
            self.assertEqual(got["route"]["action"], "local", host)
            self.assertTrue(got["line"], host)
            self.probes["cap"].assert_not_called()

    def test_a_launcher_host_follows_the_machine_probe(self):
        self.set_("prefer")
        self.assertEqual(self.run_gate_with("claude CLI not found on PATH")["route"]["action"], "local")
        self.assertEqual(self.run_gate_with(None)["route"]["action"], "cloud")
        self.set_("only")
        got = self.run_gate_with("claude CLI not found on PATH")
        self.assertEqual(got["route"]["action"], "stop")
        self.assertIn("claude CLI not found", got["route"]["reason"])
        self.assertTrue(got["line"])

    def test_a_probe_timeout_reads_as_stop(self):
        self.set_("prefer")
        got = self.run_gate_with(subprocess.TimeoutExpired("claude", 30))
        self.assertEqual(got["route"]["action"], "stop")
        self.assertTrue(got["line"])

    def test_gate_reports_model_and_effort(self):
        self.set_("off")
        self.set_("opus", field="model")
        self.set_("high", field="effort")
        got = self.run_gate()
        self.assertEqual((got["model"], got["effort"]), ("opus", "high"))

    def test_gate_reports_artifacts(self):
        self.set_("off")
        self.set_("ephemeral/", field="artifacts")
        self.assertEqual(self.run_gate()["artifacts"], "ephemeral/")


class CloudGateFailsClosed(GateMixin, CloudSettingsHarness):
    def assert_stopped(self, got):
        self.assertEqual(got["route"]["action"], "stop")
        self.assertIn("error", got)
        self.assertTrue(got["line"])
        self.assertNotEqual(got["route"]["action"], "cloud")
        self.assertEqual(set(got) - {"error"}, GATE_KEYS)

    def test_corrupt_project_policy_exits_0_with_stop_and_no_stderr(self):
        self.set_("prefer")
        (self.repo / ".planning" / "project" / "policy.json").write_text("{not json", encoding="utf-8")
        proc = self.cli("cloud", "get", "--host", "claude", "--gate", "--json")
        self.assertEqual(proc.stderr, "")
        got = json.loads(proc.stdout)
        self.assert_stopped(got)

    def test_internal_failures_never_report_cloud_and_never_probe(self):
        self.set_("prefer")
        failures = (OSError("disk gone"), json.JSONDecodeError("bad", "{", 0),
                    AxonRefusal(2, "cannot read policy"), subprocess.TimeoutExpired("git", 5),
                    ValueError("boom"))
        for failure in failures:
            with self.subTest(failure=type(failure).__name__), \
                    mock.patch.object(task_state, "resolve_cloud_mode", side_effect=failure):
                got = self.run_gate()
            self.assert_stopped(got)
            self.probes["cap"].assert_not_called()
            self.probes["auth"].assert_not_called()

    def test_a_refusal_that_prints_to_stderr_is_swallowed(self):
        def noisy(*_a, **_k):
            task_state.fail("loud failure")
        with mock.patch.object(task_state, "resolve_cloud_mode", side_effect=noisy):
            got = self.run_gate()  # run_gate asserts stderr stayed empty
        self.assert_stopped(got)

    def test_a_missing_host_is_still_a_usage_error_not_a_swallowed_stop(self):
        args = argparse.Namespace(repo=str(self.repo), host=None, json=True, gate=True)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            task_state.cmd_cloud_get(args)
        self.assertEqual(raised.exception.code, 2)


class CloudGateHasNoHostLiteral(unittest.TestCase):
    def gate_functions(self):
        return [task_state.cmd_cloud_get, task_state._cloud_gate, task_state._cloud_gate_line,
                task_state._cloud_source_label, task_state._cloud_project_layer,
                task_state._cloud_project_root, task_state.cloud_sidecar_path,
                task_state.read_cloud_sidecar, task_state._write_cloud_sidecar,
                task_state.resolve_cloud_mode, task_state._cloud_shadow_note,
                task_state._cloud_set_sidecar]

    def test_gate_code_decides_by_capability_not_by_host_name(self):
        for fn in self.gate_functions():
            self.assertNotIn("claude", inspect.getsource(fn).lower(), fn.__name__)

    def test_no_host_id_appears_as_a_quoted_literal_in_the_gate_or_its_helpers(self):
        for fn in self.gate_functions():
            source = inspect.getsource(fn)
            for host in HOST_CAPABILITIES:
                self.assertIsNone(re.search(r"""["']""" + re.escape(host) + r"""["']""", source),
                                  f"{fn.__name__} hard-codes host {host!r}")


class CloudGateProjectLayer(GateMixin, UninitializedHarness):
    def test_plain_git_repository_is_uninitialized_and_machine_layer_applies(self):
        got = self.run_gate()
        self.assertEqual(got["projectLayer"], "uninitialized")
        self.assertEqual(got["route"]["action"], "local")
        self.set_("only", globally=True)
        got = self.run_gate_with("no machine")
        self.assertEqual((got["projectLayer"], got["route"]["action"]), ("uninitialized", "stop"))

    def test_directory_that_is_not_a_git_repository_has_layer_none(self):
        plain = self.other_dir()
        got = self.run_gate(repo=plain)
        self.assertEqual((got["projectLayer"], got["route"]["action"]), ("none", "local"))

    def test_bare_repository_is_unresolved_and_stops(self):
        bare = self.other_dir() / "bare.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        got = self.run_gate(repo=bare)
        self.assertEqual((got["projectLayer"], got["route"]["action"]), ("unresolved", "stop"))
        self.assertIn("project cloud setting cannot be located", got["route"]["reason"])
        self.assertIn("cloud set --field mode --value off", got["route"]["reason"])
        self.assertTrue(got["line"])

    def test_separate_git_dir_is_unresolved(self):
        elsewhere = self.other_dir()
        work = elsewhere / "w"
        work.mkdir()
        subprocess.run(["git", "init", "-q", "--separate-git-dir", str(elsewhere / "g.git"), str(work)],
                       check=True)
        self.assertEqual(self.run_gate(repo=work)["projectLayer"], "unresolved")

    def test_submodule_checkout_is_unresolved(self):
        base = self.other_dir()
        sub_src = base / "src"
        sub_src.mkdir()
        git = ["git", "-c", "user.email=t@t.co", "-c", "user.name=t", "-c", "protocol.file.allow=always"]
        subprocess.run([*git, "-C", str(sub_src), "init", "-q"], check=True)
        (sub_src / "f").write_text("x")
        subprocess.run([*git, "-C", str(sub_src), "add", "f"], check=True)
        subprocess.run([*git, "-C", str(sub_src), "commit", "-qm", "c"], check=True)
        top = base / "top"
        top.mkdir()
        subprocess.run([*git, "-C", str(top), "init", "-q"], check=True)
        subprocess.run([*git, "-C", str(top), "submodule", "add", "-q", str(sub_src), "sub"], check=True)
        self.assertEqual(self.run_gate(repo=top / "sub")["projectLayer"], "unresolved")

    def test_external_control_root_that_is_unusable_is_unresolved(self):
        gone = self.other_dir()
        (self.repo / ".git" / "axon-control-root").write_text(str(gone) + "\n", encoding="utf-8")
        got = self.run_gate()
        self.assertEqual((got["projectLayer"], got["route"]["action"]), ("unresolved", "stop"))

    def test_unresolved_stops_even_when_the_machine_mode_is_off_and_names_the_way_out(self):
        bare = self.other_dir() / "bare.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        self.set_("off", globally=True)
        self.assertEqual(self.run_gate(repo=bare)["route"]["action"], "stop")
        subprocess.run([sys.executable, str(SCRIPT), "--repo", str(bare), "cloud", "set", "--field",
                        "mode", "--value", "off"], env=self.env, check=True, capture_output=True)
        got = self.run_gate(repo=bare)
        self.assertEqual((got["projectLayer"], got["route"]["action"]), ("rules", "local"))

    def test_initialized_repo_is_rules(self):
        self.cli("init")
        self.assertEqual(self.run_gate()["projectLayer"], "rules")


class CloudSidecar(GateMixin, UninitializedHarness):
    def test_set_off_writes_only_the_sidecar_atomically_with_mode_0644(self):
        before = sorted(p.name for p in self.repo.iterdir())
        out = json.loads(self.set_("off").stdout)
        self.assertTrue(self.sidecar.is_file())
        self.assertEqual(stat.S_IMODE(self.sidecar.stat().st_mode), 0o644)
        self.assertEqual(json.loads(self.sidecar.read_text(encoding="utf-8")), {"mode": "off"})
        self.assertEqual(sorted(p.name for p in self.repo.iterdir()), before)
        self.assertFalse((self.repo / ".planning").exists())
        self.assertEqual(sorted(p.name for p in (self.repo / ".git").iterdir()
                                if p.name.startswith(".axon-cloud")), [])
        self.assertIn(str(self.sidecar), out["note"])
        self.assertIn("delete", out["note"])

    def test_sidecar_off_beats_a_machine_only_for_plain_get_and_the_gate(self):
        self.set_("only", globally=True)
        self.set_("off")
        got = self.get("claude")
        self.assertEqual(got["mode"], "off")
        self.assertEqual(got["modeSource"], "sidecar")
        gate = self.run_gate()
        self.assertEqual((gate["projectLayer"], gate["route"]["action"]), ("rules", "local"))
        self.assertEqual(gate["line"], "")
        self.probes["cap"].assert_not_called()

    def test_cloud_guard_and_execute_readers_see_the_sidecar(self):
        self.set_("only", globally=True)
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}):
            self.assertEqual(cloud_guard.cloud_mode(str(self.repo)), "only")
            self.set_("off")
            self.assertEqual(cloud_guard.cloud_mode(str(self.repo)), "off")

    def test_unreadable_or_odd_sidecars_read_as_off_with_a_warning(self):
        self.set_("only", globally=True)
        other = self.other_dir() / "target.json"
        other.write_text('{"mode": "off"}', encoding="utf-8")
        cases = {
            "invalid json": lambda: self.sidecar.write_text("{nope", encoding="utf-8"),
            "other value": lambda: self.sidecar.write_text('{"mode": "prefer"}', encoding="utf-8"),
            "wrong type": lambda: self.sidecar.write_text('["off"]', encoding="utf-8"),
            "oversized": lambda: self.sidecar.write_text('{"mode": "off", "pad": "' + "x" * 5000 + '"}',
                                                          encoding="utf-8"),
            "symlink": lambda: self.sidecar.symlink_to(other),
            "directory": lambda: self.sidecar.mkdir(),
        }
        for name, build in cases.items():
            with self.subTest(name):
                if self.sidecar.is_symlink() or self.sidecar.is_file():
                    self.sidecar.unlink()
                elif self.sidecar.is_dir():
                    self.sidecar.rmdir()
                build()
                got = self.get("claude")
                self.assertEqual((got["mode"], got["modeSource"]), ("off", "sidecar"))
                self.assertIn("axon-cloud.json", got["warning"])

    def test_a_valid_sidecar_has_no_warning(self):
        self.set_("off")
        self.assertIsNone(self.get("claude")["warning"])

    def test_sidecar_is_still_read_after_project_init_and_a_project_rule_wins(self):
        self.set_("only", globally=True)
        self.set_("off")
        self.cli("init")
        self.assertEqual(self.get("claude")["modeSource"], "sidecar")
        self.assertEqual(self.get("claude")["mode"], "off")
        self.set_("prefer")
        got = self.get("claude")
        self.assertEqual((got["mode"], got["modeSource"]), ("prefer", "local"))
        self.assertEqual(json.loads(self.sidecar.read_text(encoding="utf-8")), {"mode": "off"})

    def test_project_unset_leaves_the_sidecar_and_says_so(self):
        self.set_("off")
        self.cli("init")
        self.set_("prefer")
        out = json.loads(self.cli("cloud", "unset", "--field", "mode").stdout)
        self.assertIn("sidecar", out["note"])
        self.assertIn("still", out["note"])
        self.assertTrue(self.sidecar.is_file())
        self.assertEqual(self.get("claude")["mode"], "off")

    def test_prefer_and_only_still_fail_in_an_uninitialized_repo(self):
        for value in ("prefer", "only"):
            proc = self.set_(value, expect_ok=False)
            self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(self.sidecar.exists())
        self.assertFalse((self.repo / ".planning").exists())

    def test_off_with_a_host_is_refused_there(self):
        proc = self.set_("off", host="claude", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--host", proc.stderr)
        self.assertFalse(self.sidecar.exists())

    def test_model_and_effort_still_need_a_workspace(self):
        self.assertNotEqual(self.set_("opus", field="model", expect_ok=False).returncode, 0)

    def test_a_directory_that_is_not_a_repository_still_fails(self):
        plain = self.other_dir()
        proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(plain), "cloud", "set",
                               "--field", "mode", "--value", "off"],
                              capture_output=True, text=True, env=self.env)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(list(plain.iterdir()), [])

    def test_sidecar_from_a_subdirectory_lands_in_the_common_git_dir(self):
        sub = self.repo / "pkg"
        sub.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--repo", str(sub), "cloud", "set", "--field", "mode",
                        "--value", "off"], env=self.env, check=True, capture_output=True)
        self.assertTrue(self.sidecar.is_file())
        self.assertFalse((sub / ".planning").exists())

    def patched_for_sidecar(self, name, error):
        """Raise `error` for the sidecar path only; every other path keeps working."""
        real = getattr(os, name)

        def selective(path, *args, **kwargs):
            if str(path).endswith("axon-cloud.json"):
                raise error
            return real(path, *args, **kwargs)
        return mock.patch.object(os, name, side_effect=selective)

    def assert_reads_as_off_with_warning(self):
        present, warning = task_state.read_cloud_sidecar(self.repo)
        self.assertTrue(present, "an unreadable sidecar must not read as 'no decision'")
        self.assertIn("axon-cloud.json", warning)
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}):
            state = task_state.resolve_cloud_mode(self.repo, "claude")
        self.assertEqual((state["mode"], state["modeSource"]), ("off", "sidecar"))
        self.assertIn("axon-cloud.json", state["warning"])

    def test_a_sidecar_that_cannot_be_opened_reads_as_off_with_a_warning(self):
        self.set_("only", globally=True)
        self.set_("off")
        with self.patched_for_sidecar("open", PermissionError(13, "Permission denied")):
            self.assert_reads_as_off_with_warning()
            self.assertIn("unreadable", task_state.read_cloud_sidecar(self.repo)[1])

    def test_a_sidecar_that_cannot_be_inspected_reads_as_off_with_a_warning(self):
        self.set_("only", globally=True)
        self.set_("off")
        with self.patched_for_sidecar("lstat", PermissionError(13, "Permission denied")):
            self.assert_reads_as_off_with_warning()
            self.assertIn("cannot be inspected", task_state.read_cloud_sidecar(self.repo)[1])

    def test_a_missing_sidecar_is_not_present(self):
        self.assertEqual(task_state.read_cloud_sidecar(self.repo), (False, None))

    def test_a_failed_sidecar_write_is_a_one_line_refusal_naming_the_file(self):
        args = argparse.Namespace(repo=str(self.repo), field="mode", value="off", host=None,
                                  globally=False, by=None)
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(os, "replace", side_effect=OSError(30, "Read-only file system")), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            task_state.cmd_cloud_set(args)
        self.assertEqual(raised.exception.code, 2)
        lines = err.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(str(self.sidecar), lines[0])
        self.assertFalse(self.sidecar.exists())
        self.assertEqual([p.name for p in (self.repo / ".git").iterdir()
                          if p.name.startswith(".axon-cloud")], [])

    def test_sidecar_replaces_an_existing_one_in_place(self):
        self.sidecar.write_text("{nope", encoding="utf-8")
        self.set_("off")
        self.assertEqual(json.loads(self.sidecar.read_text(encoding="utf-8")), {"mode": "off"})
        self.assertIsNone(self.get("claude")["warning"])


class CloudInferredProjectLayer(CloudSettingsHarness):
    def pointer(self):
        return self.repo / ".git" / "axon-control-root"

    def test_subdirectory_reports_the_same_layer_as_the_root_even_without_the_pointer(self):
        self.set_("prefer")
        self.set_("opus", field="model")
        self.set_("high", field="effort")
        sub = self.repo / "deep" / "er"
        sub.mkdir(parents=True)
        self.pointer().unlink()
        root_view = self.get("claude")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(sub), "cloud", "get", "--host", "claude", "--json"],
            capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = json.loads(proc.stdout)
        self.assertEqual(got, root_view)
        self.assertEqual((got["mode"], got["modeSource"], got["model"], got["effort"]),
                         ("prefer", "local", "opus", "high"))

    def test_linked_worktree_reports_the_same_layer_without_the_pointer(self):
        self.set_("prefer")
        git = ["git", "-C", str(self.repo), "-c", "user.email=t@t.co", "-c", "user.name=t"]
        (self.repo / "f.txt").write_text("x")
        subprocess.run([*git, "add", "f.txt"], check=True)
        subprocess.run([*git, "commit", "-qm", "c"], check=True, capture_output=True)
        worktree = pathlib.Path(self.temp.name + "-wt")
        self.addCleanup(lambda: subprocess.run([*git, "worktree", "prune"], capture_output=True))
        subprocess.run([*git, "worktree", "add", "-q", str(worktree), "-b", "side"], check=True,
                       capture_output=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(worktree, ignore_errors=True))
        self.pointer().unlink()
        proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(worktree), "cloud", "get",
                               "--host", "claude", "--json"], capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = json.loads(proc.stdout)
        self.assertEqual((got["mode"], got["modeSource"]), ("prefer", "local"))

    def test_gate_from_a_subdirectory_without_the_pointer_is_rules_not_unresolved(self):
        self.set_("off")
        sub = self.repo / "deep"
        sub.mkdir()
        self.pointer().unlink()
        proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(sub), "cloud", "get", "--host",
                               "claude", "--gate", "--json"], capture_output=True, text=True, env=self.env)
        got = json.loads(proc.stdout)
        self.assertEqual((got["projectLayer"], got["route"]["action"]), ("rules", "local"))


class CloudSetNotesShadowingHostRules(GateMixin, CloudSettingsHarness):
    def note(self, out):
        return json.loads(out.stdout)["note"] or ""

    def test_project_set_names_a_project_host_rule_that_still_overrides(self):
        self.set_("only", host="claude")
        note = self.note(self.set_("prefer"))
        self.assertIn("claude", note)
        self.assertIn("cloud unset", note)
        self.assertIn("--host claude", note)
        self.assertEqual(self.get("claude")["mode"], "only")  # precedence is unchanged

    def test_project_set_names_a_host_forbid_or_default_rule(self):
        policy_file = self.repo / ".planning" / "project" / "policy.json"
        self.set_("off")
        policy = json.loads(policy_file.read_text(encoding="utf-8"))
        policy["rules"].append({"id": "x-codex", "scope": "execute.cloud.codex", "op": "forbid",
                                "value": ["only"], "createdBy": "user", "mode": "ask", "reason": "t"})
        policy_file.write_text(json.dumps(policy), encoding="utf-8")
        self.assertIn("codex", self.note(self.set_("prefer")))

    def test_global_set_names_a_global_host_rule_only(self):
        self.set_("only", host="claude")  # project layer: must not be named by a global set
        self.set_("off", host="codex", globally=True)
        note = self.note(self.set_("prefer", globally=True))
        self.assertIn("codex", note)
        self.assertNotIn("claude", note)
        self.assertIn("--global", note)

    def test_project_set_does_not_name_a_global_host_rule(self):
        self.set_("off", host="codex", globally=True)
        self.assertNotIn("codex", self.note(self.set_("prefer")))

    def test_no_note_when_no_host_rule_exists_and_host_sets_never_get_one(self):
        self.assertEqual(self.note(self.set_("prefer")), "")
        self.assertNotIn("overrid", self.note(self.set_("only", host="claude")))

    def test_sidecar_set_has_no_shadow_note(self):
        extra = tempfile.TemporaryDirectory()
        self.addCleanup(extra.cleanup)
        repo = pathlib.Path(extra.name)
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        self.set_("off", host="codex", globally=True)
        out = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "cloud", "set", "--field",
                              "mode", "--value", "off"], capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("codex", json.loads(out.stdout)["note"])


class CloudAllHostFields(CloudSettingsHarness):
    VALUES = {"mode": ("only", "prefer"), "backend": ("api", "session"),
              "apikey": ("env:FIRST_KEY", "env:SECOND_KEY"), "model": ("opus", "sonnet"),
              "effort": ("high", "low"), "wait": ("20", "30")}

    def test_host_set_unset_isolation_at_both_layers(self):
        for globally in (False, True):
            for field, (first, second) in self.VALUES.items():
                with self.subTest(globally=globally, field=field):
                    self.set_(first, field=field, host="codex", globally=globally)
                    self.set_(second, field=field, host="claude", globally=globally)
                    key = "waitBudgetMinutes" if field == "wait" else field
                    self.assertEqual(self.get("codex")[key], int(first) if field == "wait" else first)
                    flags = ["--global"] if globally else []
                    self.cli("cloud", "unset", "--field", field, "--host", "codex", *flags)
                    self.assertEqual(self.get("claude")[key], int(second) if field == "wait" else second)
                    self.cli("cloud", "unset", "--field", field, "--host", "claude", *flags)

    def test_extras_project_default_beats_machine_host(self):
        for field in ("model", "effort", "wait"):
            first, second = self.VALUES[field]
            self.set_(first, field=field, host="codex", globally=True)
            self.set_(second, field=field)
            key = "waitBudgetMinutes" if field == "wait" else field
            self.assertEqual(self.get("codex")[key], int(second) if field == "wait" else second)

    def test_backend_and_apikey_need_host_and_never_echo_candidates(self):
        for field in ("backend", "apikey"):
            for action in ("set", "unset"):
                args = ["cloud", action, "--field", field]
                if action == "set":
                    args += ["--value", "private-candidate-key"]
                proc = self.cli(*args, expect_ok=False)
                self.assertNotEqual(proc.returncode, 0)
                self.assertNotIn("private-candidate-key", proc.stderr + proc.stdout)
            proc = self.set_("private-candidate-key", field=field, host="codex", expect_ok=False)
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("private-candidate-key", proc.stderr + proc.stdout)

    def test_api_gate_off_never_reads_key(self):
        import cloud_api
        self.set_("api", field="backend", host="codex")
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_api, "read_key", side_effect=AssertionError("credential read")):
            got = task_state._cloud_gate(self.repo, "codex")
        self.assertEqual(got["api"]["check"], "skipped")
        self.assertEqual(got["waitBudgetMinutes"], 60)

    def test_gate_text_reports_backend_and_credential_check(self):
        self.set_("api", field="backend", host="codex")
        output = self.cli("cloud", "get", "--host", "codex", "--gate").stdout
        self.assertIn("backend", output)
        self.assertIn("env:ANTHROPIC_API_KEY", output)
        self.assertIn("skipped", output)

    def test_api_gate_readiness_and_matrix_for_all_hosts(self):
        import cloud_api
        self.set_("only", host="codex")
        self.set_("api", field="backend", host="codex")
        self.set_("17", field="wait", host="codex")
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_api, "key_status", return_value={"source": "env:ANTHROPIC_API_KEY",
                    "status": "present", "present": True, "check": "local", "reason": None}), \
                mock.patch.object(cloud_launch.shutil, "which", return_value="/fake/claude"), \
                mock.patch.object(cloud_launch, "_signed_in", side_effect=AssertionError("subscription probe")):
            got = task_state._cloud_gate(self.repo, "codex")
            self.assertEqual(got["route"]["action"], "cloud")
            self.assertEqual(got["waitBudgetMinutes"], 17)
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_api, "read_key", side_effect=AssertionError("credential read")):
            rows = task_state._cloud_matrix(self.repo)
        row = next(row for row in rows if row["host"] == "codex")
        self.assertTrue(row["launcher"])
        self.assertEqual(row["route"], "depends-on-machine")

    def test_invalid_api_source_from_policy_never_falls_back_to_default(self):
        import cloud_api
        self.set_("only", host="codex")
        self.set_("api", field="backend", host="codex")
        policy_path = self.repo / ".planning" / "project" / "policy.json"
        policy = json.loads(policy_path.read_text())
        policy["rules"].append({"id": "bad-key", "scope": "execute.cloud.apikey.codex", "op": "lock",
                                "value": "private-pasted-key", "createdBy": "user", "mode": "ask", "reason": "test"})
        policy_path.write_text(json.dumps(policy))
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name,
                                         "ANTHROPIC_API_KEY": "valid-default-key"}), \
                mock.patch.object(cloud_launch.shutil, "which", return_value="/fake/claude"):
            got = task_state._cloud_gate(self.repo, "codex")
        self.assertEqual(got["route"]["action"], "stop")
        self.assertNotIn("private-pasted-key", json.dumps(got))


class CloudRunner(GateMixin, CloudSettingsHarness):
    """TASK-526: one choice (local / cloud session / api key) over mode x backend."""

    def runner(self, value, host=None, expect_ok=True):
        return self.set_(value, field="runner", host=host, expect_ok=expect_ok)

    def test_cloud_replaces_a_stale_api_backend(self):
        self.set_("api", field="backend", host="claude")
        out = json.loads(self.runner("cloud", host="claude").stdout)
        self.assertEqual(out["writes"], [{"scope": "execute.cloud.backend.claude", "value": "session"},
                                         {"scope": "execute.cloud.claude", "value": "prefer"}])
        got = self.get("claude")
        self.assertEqual((got["runner"], got["mode"], got["backend"]), ("cloud", "prefer", "session"))

    def test_api_and_local_map_to_mode_and_backend(self):
        self.runner("api", host="claude")
        got = self.get("claude")
        self.assertEqual((got["runner"], got["mode"], got["backend"]), ("api", "prefer", "api"))
        self.runner("local", host="claude")
        got = self.get("claude")
        self.assertEqual((got["runner"], got["mode"]), ("local", "off"))
        self.assertIn("local", self.cli("cloud", "get", "--host", "claude").stdout.splitlines()[1])

    def test_api_needs_a_host_and_bad_values_write_nothing(self):
        before = self.project_rules()
        for value, host in (("api", None), ("remote", "claude")):
            proc = self.runner(value, host=host, expect_ok=False)
            self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.project_rules(), before)

    def test_default_cloud_names_hosts_still_on_api(self):
        self.set_("api", field="backend", host="codex")
        out = json.loads(self.runner("cloud").stdout)
        self.assertEqual(out["writes"], [{"scope": "execute.cloud", "value": "prefer"}])
        self.assertIn("codex", out["note"])

    def test_default_cloud_names_hosts_on_a_machine_api_backend(self):
        # TASK-531: the note resolved only the layer being written, so a machine
        # (global) per-host api backend stayed silent while the host still ran api.
        self.set_("api", field="backend", host="codex", globally=True)
        out = json.loads(self.runner("cloud").stdout)
        self.assertIn("codex", out["note"] or "")
        self.assertEqual(self.get("codex")["backend"], "api")

    def test_runner_writes_mode_and_backend_in_one_planning_commit(self):
        # TASK-531: two separate commits could leave the backend saved alone.
        planning = str(self.repo / ".planning")

        def commits():
            return int(subprocess.run(["git", "-C", planning, "rev-list", "--count", "HEAD"],
                                      capture_output=True, text=True, check=True).stdout)
        before = commits()
        out = json.loads(self.runner("api", host="claude").stdout)
        self.assertEqual(len(out["writes"]), 2)
        self.assertEqual(commits() - before, 1)

    def test_gate_line_names_the_session_backend(self):
        self.runner("cloud", host="claude")
        got = self.run_gate_with(None)
        self.assertEqual(got["runner"], "cloud")
        self.assertTrue(got["line"].endswith(": dispatching to the cloud session"), got["line"])
        # `prefer` may fall back to local work; `only` never does (TASK-537).
        self.assertEqual(got["fallback"], "local")
        self.set_("only", host="claude")
        self.assertEqual(self.run_gate_with(None)["fallback"], "stop")
        self.set_("off", host="claude")
        self.assertIsNone(self.run_gate_with(None)["fallback"])

    def test_gate_line_names_the_api_key(self):
        import cloud_api
        self.runner("api", host="claude")
        self.set_("env:OTHER_KEY", field="apikey", host="claude")
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_api, "key_status", return_value={"source": "env:OTHER_KEY",
                    "status": "present", "present": True, "check": "local", "reason": None}), \
                mock.patch.object(cloud_launch.shutil, "which", return_value="/fake/claude"), \
                mock.patch.object(cloud_launch, "_signed_in", side_effect=AssertionError("subscription probe")):
            got = task_state._cloud_gate(self.repo, "claude")
        self.assertEqual((got["route"]["action"], got["runner"]), ("cloud", "api"))
        self.assertTrue(got["line"].endswith(": dispatching via API key (env:OTHER_KEY)"), got["line"])

    def test_gate_line_is_empty_for_mode_off(self):
        # Owner rule 2026-11-30: the user chose local, so AXON prints nothing about it.
        self.set_("off", host="claude")
        got = self.run_gate()
        self.assertEqual((got["mode"], got["route"]["action"]), ("off", "local"))
        self.assertIn("line", got)
        self.assertEqual(got["line"], "")

    def test_prefer_api_with_a_key_present_prints_the_dispatch_line(self):
        import cloud_api
        self.runner("api", host="claude")
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_api, "key_status", return_value={"source": "env:ANTHROPIC_API_KEY",
                    "status": "present", "present": True, "check": "local", "reason": None}), \
                mock.patch.object(cloud_launch.shutil, "which", return_value="/fake/claude"):
            got = task_state._cloud_gate(self.repo, "claude")
        self.assertEqual((got["mode"], got["backend"], got["route"]["action"]), ("prefer", "api", "cloud"))
        self.assertIn("dispatching via API key", got["line"])

    def test_prefer_falling_back_to_local_prints_the_reason(self):
        import cloud_api
        self.runner("api", host="claude")
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_api, "key_status", return_value={"source": "env:ANTHROPIC_API_KEY",
                    "status": "unset", "present": False, "check": "local", "reason": "API key is unset"}), \
                mock.patch.object(cloud_launch.shutil, "which", return_value="/fake/claude"):
            got = task_state._cloud_gate(self.repo, "claude")
        self.assertEqual((got["mode"], got["route"]["action"]), ("prefer", "local"))
        self.assertTrue(got["route"]["reason"])
        self.assertIn("running locally (", got["line"])

    def test_api_runner_warns_when_the_key_variable_is_absent(self):
        # TASK-560: the default source env:ANTHROPIC_API_KEY is unset -> say so at once.
        with mock.patch.dict(self.env, {}):
            self.env.pop("ANTHROPIC_API_KEY", None)
            out = json.loads(self.runner("api", host="claude").stdout)
        self.assertIn("env:ANTHROPIC_API_KEY", out["note"])
        self.assertIn("cloud set --field apikey", out["note"])
        # A configured source whose variable is present in the env adds no such note.
        self.set_("env:SOME_TEST_VAR", field="apikey", host="claude")
        with mock.patch.dict(self.env, {"SOME_TEST_VAR": "arbitrary-test-key"}):
            out = json.loads(self.runner("api", host="claude").stdout)
        self.assertNotIn("API key", out["note"] or "")
        self.assertNotIn("arbitrary-test-key", json.dumps(out))

    def test_matrix_rows_carry_the_runner(self):
        self.runner("api", host="codex")
        rows = {r["host"]: r for r in json.loads(self.cli("cloud", "get", "--all-hosts", "--json").stdout)}
        self.assertEqual((rows["codex"]["runner"], rows["claude"]["runner"]), ("api", "local"))

    def test_effective_runner_is_what_the_route_really_does(self):
        # `runner` is the setting; a `prefer` api run without its key works locally.
        import cloud_api
        self.runner("api", host="claude")
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_api, "key_status", return_value={"source": "env:ANTHROPIC_API_KEY",
                    "status": "unset", "present": False, "check": "local", "reason": "API key is unset"}), \
                mock.patch.object(cloud_launch.shutil, "which", return_value="/fake/claude"):
            got = task_state._cloud_gate(self.repo, "claude")
        self.assertEqual((got["runner"], got["route"]["action"], got["effectiveRunner"]),
                         ("api", "local", "local"))
        self.set_("only", host="claude")
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(cloud_api, "key_status", return_value={"source": "env:ANTHROPIC_API_KEY",
                    "status": "present", "present": True, "check": "local", "reason": None}), \
                mock.patch.object(cloud_launch.shutil, "which", return_value="/fake/claude"):
            got = task_state._cloud_gate(self.repo, "claude")
        self.assertEqual((got["route"]["action"], got["effectiveRunner"]), ("cloud", "api"))


class CloudRepoMachineConflict(GateMixin, CloudSettingsHarness):
    """A repo whose runner differs from the machine-wide one asks once which to use."""

    def choose(self, use, host="claude", expect_ok=True):
        return self.cli("cloud", "choose", "--host", host, "--use", use, expect_ok=expect_ok)

    def test_no_conflict_when_only_one_layer_decides(self):
        self.set_("api", field="runner", host="claude", globally=True)
        got = self.run_gate()
        self.assertIsNone(got["conflict"])
        self.assertIsNone(self.get("claude")["conflict"])

    def test_same_runner_in_both_layers_is_no_conflict(self):
        self.set_("off", host="claude", globally=True)
        self.set_("off", host="claude")
        self.assertIsNone(self.run_gate()["conflict"])

    def test_a_repo_running_local_is_not_stopped_by_a_machine_runner(self):
        # Owner 2026-12-02: local sends nothing out, so the repo's local choice just runs.
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("off", host="claude")
        got = self.run_gate()
        self.assertEqual(got["conflict"], {"project": "local", "machine": "api:env:ANTHROPIC_API_KEY",
                                           "acknowledged": False})
        self.assertEqual((got["route"]["action"], got["effectiveRunner"]), ("local", "local"))
        plain = self.get("claude")
        self.assertEqual(plain["conflict"]["machine"], "api:env:ANTHROPIC_API_KEY")
        self.assertIsNone(plain["warning"])
        rows = {r["host"]: r for r in json.loads(self.cli("cloud", "get", "--all-hosts", "--json").stdout)}
        self.assertEqual(rows["claude"]["conflict"]["project"], "local")
        self.assertNotEqual(rows["claude"]["route"], "stop")
        self.assertIsNone(rows["codex"]["conflict"])

    def test_differing_runner_stops_the_gate_and_names_both(self):
        self.set_("cloud", field="runner", host="claude", globally=True)
        self.set_("api", field="runner", host="claude")
        got = self.run_gate()
        self.assertEqual(got["conflict"]["project"], "api:env:ANTHROPIC_API_KEY")
        self.assertEqual(got["conflict"]["machine"], "cloud")
        self.assertEqual(got["route"]["action"], "stop")
        self.assertIn("/axon:cloud", got["route"]["reason"])
        self.assertIsNone(got["effectiveRunner"])
        self.assertIn("/axon:cloud", self.get("claude")["warning"])

    def test_a_different_key_source_is_a_conflict(self):
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("env:MACHINE_KEY", field="apikey", host="claude", globally=True)
        self.set_("env:REPO_KEY", field="apikey", host="claude")
        conflict = self.run_gate()["conflict"]
        self.assertEqual((conflict["project"], conflict["machine"]),
                         ("api:env:REPO_KEY", "api:env:MACHINE_KEY"))

    def test_repo_only_setting_a_key_is_layering_not_a_conflict(self):
        # Review F1 case A: machine runs api, the repo only names its own key.
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("env:REPO_KEY", field="apikey", host="claude")
        self.assertIsNone(self.get("claude")["conflict"])
        got = self.get("claude")
        self.assertEqual((got["runner"], got["apikey"]), ("api", "env:REPO_KEY"))

    def test_repo_only_setting_a_backend_is_layering_not_a_conflict(self):
        # Review F1 case B: machine prefer, the repo only picks the api backend.
        self.set_("prefer", globally=True)
        self.set_("api", field="backend", host="claude")
        self.assertIsNone(self.get("claude")["conflict"])
        self.assertEqual(self.get("claude")["runner"], "api")

    def test_a_legacy_repo_value_equal_to_the_machine_is_no_conflict(self):
        self.set_("only", host="claude", globally=True)
        self.cli("policy", "rule", "add", "--id", "old-on", "--scope", "execute.cloud.claude",
                 "--op", "lock", "--value", "enabled")
        self.assertIsNone(self.get("claude")["conflict"])

    def test_same_value_on_a_shared_field_is_no_conflict(self):
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("api", field="runner", host="claude")
        self.assertIsNone(self.get("claude")["conflict"])

    def test_choose_repo_keeps_what_runs_now(self):
        # Repo overrides the machine mode only; the machine still supplies the backend.
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("off", host="claude")
        before = self.get("claude")["runner"]
        self.choose("repo")
        got = self.get("claude")
        self.assertEqual((got["runner"], got["backend"]), (before, "api"))
        ids = {r["id"] for r in self.project_rules()}
        self.assertIn("axon-cloud-ack-claude", ids)
        self.assertNotIn("axon-cloud-backend-claude", ids)  # repo never decided it

    def test_choose_repo_refuses_an_invalid_repo_setting(self):
        # Review F3: an invalid backend fails closed; choose must not turn it into cloud.
        self.set_("off", host="claude", globally=True)
        self.set_("prefer", host="claude")
        policy_path = self.repo / ".planning" / "project" / "policy.json"
        policy = json.loads(policy_path.read_text())
        policy["rules"].append({"id": "bad-backend", "scope": "execute.cloud.backend.claude",
                                "op": "lock", "value": "bogus", "createdBy": "user", "mode": "ask",
                                "reason": "test"})
        policy_path.write_text(json.dumps(policy))
        self.assertEqual(self.run_gate()["conflict"]["project"], "invalid")
        before = self.project_rules()
        self.assertNotEqual(self.choose("repo", expect_ok=False).returncode, 0)
        self.assertEqual(self.project_rules(), before)

    def test_choose_machine_names_a_repo_forbid_it_overrides(self):
        # Review F5: a repo forbid on the host scope is overridden only out loud.
        self.set_("prefer", host="claude", globally=True)
        self.cli("policy", "rule", "add", "--id", "no-claude-cloud", "--scope", "execute.cloud.claude",
                 "--op", "forbid", "--value", "only,prefer")
        self.assertEqual(self.run_gate()["conflict"]["project"], "local")
        out = json.loads(self.choose("machine").stdout)
        self.assertIn("no-claude-cloud", out["note"])
        self.assertEqual(self.get("claude")["runner"], "cloud")

    def test_choose_is_idempotent_and_clears_a_stale_choice(self):
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("off", host="claude")
        self.choose("repo")
        once = self.project_rules()
        self.choose("repo")
        self.assertEqual(self.project_rules(), once)
        self.set_("off", host="claude", globally=True)  # layers agree again
        out = json.loads(self.choose("repo").stdout)
        self.assertIn("stale", out["note"])
        self.assertNotIn("axon-cloud-ack-claude", {r["id"] for r in self.project_rules()})

    def test_a_machine_scope_outside_the_opt_in_set_never_conflicts(self):
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("off", host="claude")
        self.write_config({"globalRuleScopes": ["lang.docs"]})
        self.assertIsNone(self.run_gate()["conflict"])

    def test_gate_live_makes_no_network_probe_when_it_stops_on_a_conflict(self):
        # Review F6.
        import cloud_api
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("env:MACHINE_KEY", field="apikey", host="claude", globally=True)
        self.set_("env:REPO_KEY", field="apikey", host="claude")
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name,
                                         "REPO_KEY": "sk-test-not-real"}), \
                mock.patch.object(cloud_api, "_models_probe", side_effect=AssertionError("network")):
            got = task_state._cloud_gate(self.repo, "claude", live=True)
        self.assertEqual(got["route"]["action"], "stop")
        self.assertIn("/axon:cloud", got["route"]["reason"])

    def test_a_failure_inside_the_conflict_check_fails_closed(self):
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}), \
                mock.patch.object(task_state, "_cloud_conflict", side_effect=RuntimeError("boom")):
            got = task_state._cloud_gate(self.repo, "claude")
        self.assertEqual(got["route"]["action"], "stop")
        self.assertIsNone(got["effectiveRunner"])

    def test_choose_repo_pins_the_repo_and_stops_asking_until_the_machine_changes(self):
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("off")  # repo default, not host scope
        out = json.loads(self.choose("repo").stdout)
        self.assertEqual((out["use"], out["runner"]), ("repo", "local"))
        self.assertTrue(out["conflict"]["acknowledged"])  # as it stands after the write
        got = self.run_gate()
        self.assertTrue(got["conflict"]["acknowledged"])
        self.assertEqual((got["route"]["action"], got["effectiveRunner"]), ("local", "local"))
        self.set_("cloud", field="runner", host="claude", globally=True)
        again = self.run_gate()
        self.assertFalse(again["conflict"]["acknowledged"])
        self.assertEqual(again["route"]["action"], "local")

    def test_choose_machine_follows_the_machine_and_leaves_other_hosts_alone(self):
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("off", host="claude")
        self.set_("prefer", host="codex")
        out = json.loads(self.choose("machine").stdout)
        self.assertEqual((out["use"], out["runner"]), ("machine", "api:env:ANTHROPIC_API_KEY"))
        got = self.get("claude")
        self.assertEqual(got["runner"], "api")
        self.assertIsNone(got["conflict"])
        self.assertEqual(self.get("codex")["mode"], "prefer")

    def test_choose_machine_over_a_repo_default_pins_the_host_only(self):
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("off")  # repo default covers every host
        self.choose("machine")
        self.assertEqual(self.get("claude")["runner"], "api")
        self.assertIsNone(self.get("claude")["conflict"])
        self.assertEqual(self.get("codex")["mode"], "off")

    def test_choose_without_a_conflict_writes_nothing(self):
        before = self.project_rules()
        out = json.loads(self.choose("repo").stdout)
        self.assertIsNone(out["conflict"])
        self.assertEqual(self.project_rules(), before)

    def test_uninitialized_repo_has_no_conflict_and_choose_refuses(self):
        with tempfile.TemporaryDirectory() as plain:
            subprocess.run(["git", "-C", plain, "init", "-q"], check=True)
            self.set_("api", field="runner", host="claude", globally=True)
            with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.axon_home.name}):
                self.assertIsNone(task_state._cloud_conflict(pathlib.Path(plain), "claude"))
            proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", plain, "cloud", "choose",
                                   "--host", "claude", "--use", "repo"],
                                  capture_output=True, text=True, env=self.env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse((pathlib.Path(plain) / ".planning").exists())

    def add_rule(self, rule_id, scope, op, value, globally=False):
        self.cli("policy", "rule", "add", "--id", rule_id, "--scope", scope, "--op", op,
                 "--value", value, *(["--global"] if globally else []))

    def test_an_invalid_machine_setting_is_no_conflict(self):
        # Review I1: a broken machine value must not block the repo's own clean decision.
        self.set_("prefer", host="claude", globally=True)
        self.add_rule("bad-m-backend", "execute.cloud.backend.claude", "lock", "bogus", globally=True)
        self.set_("off", host="claude")
        got = self.run_gate()
        self.assertIsNone(got["conflict"])
        self.assertEqual((got["route"]["action"], got["effectiveRunner"]), ("local", "local"))

    def test_choose_repo_refuses_an_invalid_repo_key(self):
        # Review M2: `api:invalid` is invalid too.
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("env:MACHINE_KEY", field="apikey", host="claude", globally=True)
        self.add_rule("bad-key", "execute.cloud.apikey.claude", "lock", "pasted-not-a-source")
        self.assertEqual(self.run_gate()["conflict"]["project"], "api:invalid")
        before = self.project_rules()
        proc = self.choose("repo", expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("pasted-not-a-source", proc.stdout + proc.stderr)
        self.assertEqual(self.project_rules(), before)

    def test_a_valid_key_name_containing_invalid_is_not_invalid(self):
        # Review R3-1: the check compares whole ids, never a substring.
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("env:my_invalid_key", field="apikey", host="claude", globally=True)
        self.set_("env:REPO_invalid_KEY", field="apikey", host="claude")
        conflict = self.run_gate()["conflict"]
        self.assertEqual((conflict["project"], conflict["machine"]),
                         ("api:env:REPO_invalid_KEY", "api:env:my_invalid_key"))
        out = json.loads(self.choose("repo").stdout)
        self.assertEqual(out["runner"], "api:env:REPO_invalid_KEY")
        self.assertTrue(self.run_gate()["conflict"]["acknowledged"])

    def test_choose_machine_pins_only_fields_that_differ(self):
        # Review R3-3: a repo key under a session backend never changed the runner.
        self.set_("prefer", host="claude", globally=True)
        self.set_("off")
        self.add_rule("repo-key", "execute.cloud.apikey", "lock", "env:REPO_KEY")
        out = json.loads(self.choose("machine").stdout)
        self.assertNotIn("repo-key", out["note"] or "")
        self.assertNotIn("axon-cloud-apikey-claude", {r["id"] for r in self.project_rules()})
        self.assertEqual(self.get("claude")["runner"], "cloud")

    def test_choose_machine_names_a_repo_wide_forbid_it_overrides(self):
        # Review M1.
        self.set_("prefer", host="claude", globally=True)
        self.add_rule("no-cloud-here", "execute.cloud", "forbid", "only,prefer")
        out = json.loads(self.choose("machine").stdout)
        self.assertIn("no-cloud-here", out["note"])
        self.assertEqual(self.get("claude")["runner"], "cloud")

    def test_choose_repo_says_when_it_pins_a_repo_wide_value(self):
        # Review M3.
        self.set_("api", field="runner", host="claude", globally=True)
        self.set_("off")
        out = json.loads(self.choose("repo").stdout)
        self.assertIn("repo-wide mode", out["note"])

    def test_a_repo_sidecar_never_conflicts_with_a_machine_prefer(self):
        # F8: the sidecar is an explicit repo-local off, not a setting to choose against.
        with tempfile.TemporaryDirectory() as plain:
            subprocess.run(["git", "-C", plain, "init", "-q"], check=True)
            self.set_("prefer", host="claude", globally=True)
            subprocess.run([sys.executable, str(SCRIPT), "--repo", plain, "cloud", "set", "--field",
                            "mode", "--value", "off"], check=True, capture_output=True, env=self.env)
            got = self.run_gate(repo=plain)
            self.assertIsNone(got["conflict"])
            self.assertEqual((got["mode"], got["route"]["action"]), ("off", "local"))

    def test_execute_and_orchestrate_stop_on_an_unsettled_conflict(self):
        # Review F2: the dispatching commands read plain `cloud get`, not the gate.
        commands = SCRIPTS.parent / "commands"
        execute = (commands / "execute.md").read_text(encoding="utf-8")
        self.assertRegex(execute, r"`conflict` with `acknowledged` false stops before `route`")
        orchestrate = (commands / "orchestrate.md").read_text(encoding="utf-8")
        self.assertIn("follows `commands/execute.md` § Cloud mode exactly", orchestrate)

    def test_choose_needs_a_known_host_and_a_valid_use(self):
        self.assertNotEqual(self.choose("repo", host="nope", expect_ok=False).returncode, 0)
        self.assertNotEqual(self.choose("both", expect_ok=False).returncode, 0)


if __name__ == "__main__":
    unittest.main()
