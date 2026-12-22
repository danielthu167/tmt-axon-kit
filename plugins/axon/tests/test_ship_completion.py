"""Verified handoff completion and conservative checkout synchronization."""
import contextlib
import io
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import init_temp_repo, task_state
from test_ship_l3_gate import _ShipGateHarness


class CompletionSeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = init_temp_repo(self.temp.name, "repo")

    def test_init_seeds_supported_completion_rule_once(self):
        rules = task_state.current_rules(self.repo)
        seeded = [r for r in rules if r.get("when") == "ship.after:complete"]
        self.assertEqual(len(seeded), 1)
        self.assertEqual(seeded[0]["effect"], "axon-sync-default-checkout")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        self.assertEqual(task_state.current_rules(self.repo), rules)

    def test_deleted_seed_stays_opted_out_on_reinit(self):
        self.assertTrue(any(r.get("when") == "ship.after:complete"
                            for r in task_state.current_rules(self.repo)))
        task_state.save_policy_rules(self.repo, [])
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        self.assertEqual(task_state.current_rules(self.repo), [])

    def test_backfill_preserves_custom_policy_and_disabled_rule(self):
        configured = task_state.load_policy_file(self.repo)
        configured.pop("migrations", None)
        custom = {"id": "ship-default-checkout-v1", "when": "ship.after:complete",
                  "effect": "axon-sync-default-checkout", "mode": "auto",
                  "enabled": False, "reason": "Team opt-out"}
        configured["rules"] = [custom]
        task_state.restore_policy_config(self.repo, configured)
        task_state.seed_ship_completion_rule(self.repo)
        self.assertEqual(task_state.current_rules(self.repo), [custom])


class CompletionGitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = init_temp_repo(self.temp.name, "repo")
        self.git("checkout", "-b", "trunk")
        task_state.persist_default_branch(self.repo, "trunk")
        self.git("checkout", "-b", "feature")
        (self.repo / "feature.txt").write_text("feature")
        self.git("add", "feature.txt")
        self.git("commit", "-m", "feature")
        self.head = self.git("rev-parse", "HEAD").stdout.strip()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args],
                              check=True, capture_output=True, text=True)

    def complete(self, **kwargs):
        self.assertTrue(hasattr(task_state, "cmd_ship_complete"), "verified completion seam missing")
        args = dict(repo=str(self.repo), task_id=None, branch="feature",
                    head_sha=self.head, ship_level="L1", pr_ref=None, json=True)
        args.update(kwargs)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_ship_complete(task_state.argparse.Namespace(**args))
        return __import__("json").loads(out.getvalue())

    def test_local_only_returns_to_existing_default_preserving_feature(self):
        report = self.complete()
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["integrated"])
        self.assertEqual(task_state.current_branch(self.repo), "trunk")
        self.assertEqual(task_state.rev_parse(self.repo, "feature"), self.head)
        self.assertFalse((self.repo / "feature.txt").exists())

    def test_dirty_cleanup_is_retryable_without_losing_changes(self):
        (self.repo / "mine.txt").write_text("keep")
        with self.assertRaises(SystemExit) as raised:
            self.complete()
        self.assertEqual(raised.exception.code, 2)
        self.assertEqual((self.repo / "mine.txt").read_text(), "keep")
        (self.repo / "mine.txt").unlink()
        self.assertEqual(self.complete()["status"], "ok")

    def test_unchanged_handoff_does_not_repeat_sync(self):
        self.complete()
        with mock.patch.object(task_state, "sync_local_default_after_l3",
                               side_effect=AssertionError("duplicate sync")):
            self.assertTrue(self.complete()["reused"])

    def test_success_receipt_does_not_hide_changed_dirty_checkout(self):
        self.complete()
        self.git("checkout", "feature")
        (self.repo / "mine.txt").write_text("keep my work")
        with self.assertRaises(SystemExit):
            self.complete()
        self.assertEqual(task_state.current_branch(self.repo), "feature")
        self.assertEqual((self.repo / "mine.txt").read_text(), "keep my work")
        (self.repo / "mine.txt").unlink()
        result = self.complete()
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["reused"])
        self.assertEqual(task_state.current_branch(self.repo), "trunk")

    def test_success_receipt_revalidates_changed_default_sha(self):
        self.complete()
        (self.repo / "later.txt").write_text("new default commit")
        self.git("add", "later.txt")
        self.git("commit", "-m", "advance local default")
        expected = task_state.rev_parse(self.repo, "trunk")
        result = self.complete()
        self.assertFalse(result["reused"])
        self.assertEqual(result["localDefaultSync"]["sha"], expected)

    def test_stale_sync_retry_preserves_successful_unrelated_effects(self):
        rules = task_state.current_rules(self.repo)
        rules.append({"id": "unrelated", "when": "ship.after:complete",
                      "effect": "receipt-test", "mode": "auto", "reason": "test"})
        task_state.save_policy_rules(self.repo, rules)
        effect = mock.Mock(return_value={"status": "ok", "message": "ran once"})
        with mock.patch.dict(task_state.BUILTIN_EFFECTS, {"receipt-test": effect}):
            self.complete()
            self.git("checkout", "feature")
            (self.repo / "mine.txt").write_text("keep")
            with self.assertRaises(SystemExit):
                self.complete()
            (self.repo / "mine.txt").unlink()
            report = self.complete()
            self.assertEqual(report["status"], "ok")
            self.assertEqual(effect.call_count, 1)
            self.assertIn("unrelated", [r["ruleId"] for r in report["report"]["results"]])

    def test_rerun_repeats_one_completion_rule_after_cached_success(self):
        # TASK-458: a device plugged in after ship must be able to re-run its install rule.
        rules = task_state.current_rules(self.repo)
        rules += [{"id": "install-iphone", "when": "ship.after:complete",
                   "effect": "install-test", "mode": "auto", "reason": "test"},
                  {"id": "other", "when": "ship.after:complete",
                   "effect": "other-test", "mode": "auto", "reason": "test"}]
        task_state.save_policy_rules(self.repo, rules)
        install = mock.Mock(return_value={"status": "ok", "message": "installed"})
        other = mock.Mock(return_value={"status": "ok", "message": "ran"})
        with mock.patch.dict(task_state.BUILTIN_EFFECTS,
                             {"install-test": install, "other-test": other}):
            self.complete()
            self.assertTrue(self.complete()["reused"])
            report = self.complete(rerun="install-iphone")
            self.assertFalse(report["reused"])
            self.assertEqual(install.call_count, 2)
            self.assertEqual(other.call_count, 1)
            with self.assertRaises(SystemExit):
                self.complete(rerun="missing-rule")

    def test_completion_effects_run_after_the_pending_record_is_committed(self):
        # TASK-524: a slow effect (device install) must not run under the state lock
        # with the pending record still uncommitted; stopping it left an unpushed state.
        rules = task_state.current_rules(self.repo)
        rules.append({"id": "slow-install", "when": "ship.after:complete",
                      "effect": "slow-test", "mode": "auto", "reason": "test"})
        task_state.save_policy_rules(self.repo, rules)
        seen = {}

        def slow(_ctx):
            seen["lockDepth"] = task_state.state_lock_depth()
            seen["dirty"] = task_state._planning_dirty_paths(self.repo)
            return {"status": "ok", "message": "installed"}

        with mock.patch.dict(task_state.BUILTIN_EFFECTS, {"slow-test": slow}):
            report = self.complete()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(seen["lockDepth"], 0)
        self.assertFalse([p for p in seen["dirty"] if p.endswith("ship-completions.json")])
        committed = subprocess.run(
            ["git", "-C", str(self.repo / ".planning"), "show", "HEAD:ship-completions.json"],
            check=True, capture_output=True, text=True).stdout
        statuses = [r.get("status") for r in __import__("json").loads(committed).values()]
        self.assertIn("ok", statuses)

    def test_first_l3_completion_rejects_stale_supplied_core_sync(self):
        proof = {"task": "TASK-1", "shipLevel": "L3", "handoff": "pr-merged",
                 "integrated": True, "headSha": self.head,
                 "binding": task_state.completion_binding(self.repo)}
        proof["localDefaultSync"] = task_state.sync_local_default_after_l3(
            self.repo, "TASK-1", {"shipGate": proof["binding"]})
        self.git("checkout", "feature")
        (self.repo / "user.txt").write_text("keep my work")
        report = task_state.complete_ship_handoff(self.repo, proof)
        self.assertEqual(report["status"], "block")
        self.assertTrue(report["cleanupRetryable"])
        self.assertEqual(report["localDefaultSync"]["code"], "local-default-sync-dirty")
        self.assertEqual(task_state.current_branch(self.repo), "feature")
        self.assertEqual((self.repo / "user.txt").read_text(), "keep my work")

    def test_completion_effect_mutation_cannot_leave_successful_sync_evidence(self):
        rules = task_state.current_rules(self.repo)
        rules.append({"id": "later", "when": "ship.after:complete",
                      "effect": "receipt-mutate", "mode": "auto", "reason": "test"})
        task_state.save_policy_rules(self.repo, rules)
        def mutate(_ctx):
            (self.repo / "user.txt").write_text("keep effect output")
            return {"status": "ok", "message": "produced output"}
        proof = {"task": None, "shipLevel": "L1", "handoff": "keep",
                 "integrated": False, "headSha": self.head,
                 "branch": "feature", "binding": task_state.completion_binding(self.repo)}
        with mock.patch.dict(task_state.BUILTIN_EFFECTS, {"receipt-mutate": mutate}):
            report = task_state.complete_ship_handoff(self.repo, proof)
        self.assertEqual(report["status"], "block")
        self.assertTrue(report["cleanupRetryable"])
        self.assertEqual(report["localDefaultSync"]["code"], "local-default-sync-dirty")
        self.assertEqual((self.repo / "user.txt").read_text(), "keep effect output")

    def test_primary_l1_retry_uses_verified_receipt_after_return_to_default(self):
        task = {"id": "TASK-1", "step": "ship", "workspace": {
            "executionScope": "primary", "branch": "feature"}}
        proof = task_state.tracked_completion_proof(self.repo, task, "L1")
        task_state.complete_ship_handoff(self.repo, proof)
        self.assertEqual(task_state.current_branch(self.repo), "trunk")
        repeated = task_state.tracked_completion_proof(self.repo, task, "L1")
        self.assertTrue(task_state.complete_ship_handoff(self.repo, repeated)["reused"])

    def test_unverified_head_cannot_switch_checkout(self):
        with self.assertRaises(SystemExit):
            self.complete(head_sha="0" * 40)
        self.assertEqual(task_state.current_branch(self.repo), "feature")

    def test_cli_completion_accepts_standalone_verified_handoff(self):
        out = io.StringIO()
        with mock.patch.object(task_state, "policy_effect_health",
                               side_effect=AssertionError("cleanup retry consulted release gate")), \
                contextlib.redirect_stdout(out):
            task_state.main(["--repo", str(self.repo), "ship", "complete",
                             "--branch", "feature", "--head-sha", self.head, "--json"])
        self.assertEqual(__import__("json").loads(out.getvalue())["status"], "ok")
        self.assertEqual(task_state.current_branch(self.repo), "trunk")

    def test_disabled_rule_leaves_checkout_untouched(self):
        rules = task_state.current_rules(self.repo)
        rules[0]["enabled"] = False
        task_state.save_policy_rules(self.repo, rules)
        self.assertEqual(self.complete()["status"], "ok")
        self.assertEqual(task_state.current_branch(self.repo), "feature")

    def test_standalone_local_merge_requires_exact_authorized_parents(self):
        base = task_state.rev_parse(self.repo, "trunk")
        self.git("checkout", "trunk")
        self.git("merge", "--no-ff", "-m", "merge feature", "feature")
        report = self.complete(ship_level="L2", authorized_base_sha=base)
        self.assertTrue(report["integrated"])
        self.assertEqual(report["handoff"], "merge-local")
        self.assertEqual(report["status"], "ok")

    def test_diverged_default_preserves_both_histories(self):
        self.remote()
        self.git("checkout", "trunk")
        (self.repo / "remote.txt").write_text("published")
        self.git("add", "remote.txt")
        self.git("commit", "-m", "remote")
        self.git("push", "upstream", "trunk")
        self.git("checkout", "feature")
        self.git("branch", "-f", "trunk", "feature")
        with self.assertRaises(SystemExit):
            self.complete()
        self.assertEqual(task_state.rev_parse(self.repo, "trunk"), self.head)

    def test_completion_effect_cannot_run_at_pre_ship(self):
        self.assertIn("axon-sync-default-checkout", task_state.BUILTIN_EFFECTS)
        report = task_state.check_policy_rules(self.repo, [{
            "id": "wrong-event", "when": "ship", "mode": "auto",
            "effect": "axon-sync-default-checkout", "reason": "Wrong placement"}], "ship")
        self.assertEqual(report["status"], "block")
        self.assertEqual(task_state.current_branch(self.repo), "feature")

    def remote(self):
        remote = pathlib.Path(self.temp.name) / "upstream.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(remote)],
                       check=True, capture_output=True)
        self.git("remote", "add", "upstream", str(remote))
        task_state.save_git_config(self.repo, {"remoteName": "upstream"})
        return remote

    def test_remote_sync_fast_forwards_only_default_and_is_idempotent(self):
        remote = self.remote()
        self.git("checkout", "trunk")
        (self.repo / "upstream.txt").write_text("published")
        self.git("add", "upstream.txt")
        self.git("commit", "-m", "upstream change")
        expected = task_state.rev_parse(self.repo, "HEAD")
        self.git("push", "upstream", "trunk")
        self.git("checkout", "feature")
        self.git("branch", "-f", "trunk", "trunk~1")
        result = self.complete()
        self.assertEqual(result["localDefaultSync"]["sha"], expected)
        self.assertFalse((self.repo / "feature.txt").exists())
        with mock.patch.object(task_state, "sync_local_default_after_l3",
                               side_effect=AssertionError("duplicate fetch")):
            self.assertTrue(self.complete()["reused"])

    def test_ahead_default_is_not_reset(self):
        self.remote()
        self.git("checkout", "trunk")
        (self.repo / "local.txt").write_text("mine")
        self.git("add", "local.txt")
        self.git("commit", "-m", "local")
        expected = task_state.rev_parse(self.repo, "HEAD")
        self.git("checkout", "feature")
        with self.assertRaises(SystemExit):
            self.complete()
        self.assertEqual(task_state.rev_parse(self.repo, "trunk"), expected)

    def test_occupied_default_is_not_stolen(self):
        worktree = pathlib.Path(self.temp.name) / "other"
        self.git("worktree", "add", str(worktree), "trunk")
        with self.assertRaises(SystemExit):
            self.complete()
        self.assertEqual(task_state.current_branch(self.repo), "feature")
        self.assertEqual(task_state.current_branch(worktree), "trunk")

    def test_standalone_open_mr_never_integrates_feature(self):
        self.remote()
        record = {"prRef": "https://github.com/acme/project/pull/1", "state": "OPEN",
                  "headSha": self.head, "targetBranch": "trunk"}
        with mock.patch.object(task_state, "query_provider_merge_record", return_value=record):
            report = self.complete(pr_ref=record["prRef"], ship_level="L3")
        self.assertFalse(report["integrated"])
        self.assertEqual(task_state.current_branch(self.repo), "trunk")
        self.assertFalse((self.repo / "feature.txt").exists())

    def test_standalone_merged_mr_fetches_proof_not_yet_present_locally(self):
        remote = self.remote()
        clone = pathlib.Path(self.temp.name) / "merger"
        subprocess.run(["git", "clone", str(remote), str(clone)], check=True, capture_output=True)
        def merge_git(*args):
            return subprocess.run(["git", "-C", str(clone), *args], check=True,
                                  capture_output=True, text=True)
        merge_git("config", "user.email", "test@example.com")
        merge_git("config", "user.name", "test")
        merge_git("checkout", "trunk")
        merge_git("merge", "--no-ff", "-m", "provider merge", "origin/feature")
        merged = merge_git("rev-parse", "HEAD").stdout.strip()
        (clone / "later.txt").write_text("later default change")
        merge_git("add", "later.txt")
        merge_git("commit", "-m", "later default change")
        latest = merge_git("rev-parse", "HEAD").stdout.strip()
        merge_git("push", "origin", "trunk")
        record = {"prRef": "https://github.com/acme/project/pull/1", "state": "MERGED",
                  "headSha": self.head, "targetBranch": "trunk", "mergedSha": merged}
        with mock.patch.object(task_state, "query_provider_merge_record", return_value=record):
            report = self.complete(pr_ref=record["prRef"], ship_level="L3")
        self.assertTrue(report["integrated"])
        self.assertEqual(report["localDefaultSync"]["sha"], latest)


class TrackedCompletionTests(_ShipGateHarness, unittest.TestCase):
    def test_l3_failed_completion_cannot_report_success(self):
        remote, base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.create_mr(authorized_base_sha=base, remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="1")
        merged = self.advance_remote(remote)
        out = io.StringIO()
        with mock.patch.object(task_state, "complete_ship_handoff", return_value={
                "status": "block", "integrated": True, "cleanupRetryable": True}):
            with contextlib.redirect_stdout(out):
                self.ship("pr-merged", provider_pr_ref="1", provider_state="merged",
                          provider_merged_sha=merged, provider_head_sha=self.final_task_head())
        report = __import__("json").loads(out.getvalue())
        self.assertEqual(report["status"], "block")
        self.assertEqual(self.state()["tasks"][0]["status"], "completed")

    def test_actual_merge_reuses_core_sync_and_reports_integration(self):
        remote, base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.create_mr(authorized_base_sha=base, remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="1")
        merged = self.advance_remote(remote)
        out = io.StringIO()
        original = task_state.sync_local_default_after_l3
        with mock.patch.object(task_state, "sync_local_default_after_l3", wraps=original) as sync:
            with contextlib.redirect_stdout(out):
                self.ship("pr-merged", provider_pr_ref="1", provider_state="merged",
                          provider_merged_sha=merged, provider_head_sha=self.final_task_head())
        result = __import__("json").loads(out.getvalue())
        self.assertEqual(sync.call_count, 1)
        self.assertTrue(result["completion"]["integrated"])
        self.assertEqual(result["completion"]["localDefaultSync"]["sha"], merged)

    def test_local_merge_reports_completion_without_release_effects(self):
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()
        self.git("merge", "--no-ff", "-m", "merge task", "task/TASK-1")
        self.git("push", "origin", "main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.ship("merge-local")
        result = __import__("json").loads(out.getvalue())
        self.assertTrue(result["completion"]["integrated"])
        self.assertEqual(result["completion"]["status"], "ok")
        self.assertFalse(task_state.ship_l3_debt_path(self.repo).exists())

    SKILL_CANDIDATE = [{"slug": "fix-cloud", "prefix": "fix(cloud)", "tasks": ["TASK-7"],
                        "sharedFiles": [], "existingSkill": None}]

    def merge_local_payload(self):
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()
        self.git("merge", "--no-ff", "-m", "merge task", "task/TASK-1")
        self.git("push", "origin", "main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.ship("merge-local")
        return __import__("json").loads(out.getvalue())

    def test_merge_local_payload_carries_skill_proposal(self):
        with mock.patch.object(task_state.skill_proposals, "find_candidates",
                               return_value=self.SKILL_CANDIDATE):
            self.assertIn("fix(cloud)", self.merge_local_payload()["skillProposal"])

    def test_refused_detection_never_breaks_the_ship_payload(self):
        with mock.patch.object(task_state.skill_proposals, "find_candidates",
                               side_effect=SystemExit(2)):
            result = self.merge_local_payload()
        self.assertNotIn("skillProposal", result)
        self.assertEqual(result["status"], "completed")

    def test_pr_merged_payload_carries_skill_proposal(self):
        remote, base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.create_mr(authorized_base_sha=base, remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="1")
        merged = self.advance_remote(remote)
        out = io.StringIO()
        with mock.patch.object(task_state.skill_proposals, "find_candidates",
                               return_value=self.SKILL_CANDIDATE):
            with contextlib.redirect_stdout(out):
                self.ship("pr-merged", provider_pr_ref="1", provider_state="merged",
                          provider_merged_sha=merged, provider_head_sha=self.final_task_head())
        self.assertIn("fix(cloud)", __import__("json").loads(out.getvalue())["skillProposal"])

    def test_open_pr_payload_has_no_skill_proposal(self):
        self.drive_to_ship(separate_worktree=True)
        self.configure_remote()
        self.create_mr(ship_level="L3")
        out = io.StringIO()
        with mock.patch.object(task_state.skill_proposals, "find_candidates",
                               return_value=self.SKILL_CANDIDATE):
            with contextlib.redirect_stdout(out):
                self.ship("open-pr", pr_ref="1")
        self.assertNotIn("skillProposal", __import__("json").loads(out.getvalue()))

    def test_verified_open_pr_emits_cleanup_but_keeps_task_nonterminal(self):
        self.drive_to_ship(separate_worktree=True)
        self.configure_remote()
        self.create_mr(ship_level="L3")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.ship("open-pr", pr_ref="1")
        import json
        report = json.loads(out.getvalue())
        self.assertIn("completion", report)
        self.assertFalse(report["completion"]["integrated"])
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")
