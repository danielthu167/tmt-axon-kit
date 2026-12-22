"""TASK-183: `ship reconcile-head` -- narrow recovery when a task branch is
rebased and force-pushed *after* `ship create-mr` already stamped the
shipGate marker, but the provider merge is independently provable.

Reuses `_ShipGateHarness` from `test_ship_l3_gate` (a plain mixin with no
`test_*` methods of its own, so importing it here does not double-run any
existing test)."""

import contextlib
import io
import json
import pathlib
import subprocess
import tempfile
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import BUMP_EFFECT, task_state
from test_ship_inline_to_l3 import bootstrap_inline_task, git, read_task, run
from test_ship_l3_gate import _ShipGateHarness


def refusal_payload(stderr_text):
    """Last JSON object printed on stderr by a refusing verb."""
    for line in reversed(stderr_text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    return None


class ReconcileHeadTest(_ShipGateHarness, unittest.TestCase):

    def wt_git(self, *args):
        worktree = self.repo / ".worktrees" / "TASK-1"
        return subprocess.run(
            ["git", "-C", str(worktree), *args],
            text=True, capture_output=True, check=True)

    def open_pr(self):
        """Drive TASK-1 to an open MR with a real create-mr marker and return it."""
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        old_head = self.commit_task_change_and_refresh_ship_evidence()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        marker = self.state()["tasks"][0]["shipGate"]
        return remote, old_head, marker

    def land_peer_commit_on_main(self):
        """Simulate a peer task merging to `main` first -- the reason the task
        branch must later be rebased before it can merge cleanly."""
        self.git("checkout", "-q", "main")
        (self.repo / "peer-change.txt").write_text("peer\n", encoding="utf-8")
        self.git("add", "peer-change.txt")
        self.git("commit", "-q", "-m", "peer bump")
        return self.git("rev-parse", "HEAD").stdout.strip()

    def rebase_task_branch_onto_new_base(self):
        """Rebase the task branch onto the just-landed peer commit (SHA
        changes, content doesn't), then land a real two-parent merge commit on
        `main` -- exactly what a provider-side MR merge produces -- and push
        it (`reconcile-head`'s containment check requires the merge to
        actually be reachable from the remote target branch)."""
        new_base = self.land_peer_commit_on_main()
        self.wt_git("rebase", "-q", "main")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        self.git("merge", "-q", "--no-ff", "-m", "merge task", "task/TASK-1")
        merge_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", "origin", "main")
        return new_base, new_head, merge_sha

    def authoritative_record_for(self, marker, *, head_sha, merged_sha,
                                 state="merged"):
        """Exactly the keys `query_provider_merge_record` returns in production
        (`task_state.py:4633-4643`) -- deliberately NOT `providerTargetBranch`,
        which is a marker-only field the live adapter never echoes back. A
        fixture that fabricates keys the real function doesn't return can mask
        a broken lookup (this is what let C-B ship past 19 green tests)."""
        return {
            "prRef": marker["prRef"],
            "provider": marker["provider"],
            "providerId": marker["providerId"],
            "providerRepo": marker["providerRepo"],
            "providerUrl": marker["providerUrl"],
            "targetBranch": marker["targetBranch"],
            "state": state,
            "mergedSha": merged_sha,
            "headSha": head_sha,
        }

    def reconcile(self, **overrides):
        args = self.ns(task_id="TASK-1", after_rebase=True, json=False,
                       by="reviewer-probe")
        for key, value in overrides.items():
            setattr(args, key, value)
        task_state.cmd_ship_reconcile_head(args)

    def reconcile_base_merge(self, **overrides):
        self.reconcile(**{"after_rebase": False, "after_base_merge": True,
                          **overrides})

    def refused(self, call):
        """Run `call`, expect SystemExit; return (exit code, stderr payload)."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            call()
        return raised.exception.code, refusal_payload(err.getvalue())

    def provider_merge_task_branch(self):
        """Land the provider-side `[main, task head]` merge on `main` and push it."""
        self.git("merge", "-q", "--no-ff", "-m", "merge task", "task/TASK-1")
        merge_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", "origin", "main")
        return merge_sha

    def base_merge_task_branch(self):
        """TASK-431: resolve the conflict by merging `main` INTO the task branch
        (parents `[gated tip, new_base]`), then land the provider merge."""
        new_base = self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-edit", "main")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        return new_base, new_head, self.provider_merge_task_branch()

    def assert_marker_unchanged(self, before):
        after = self.state()["tasks"][0]["shipGate"]
        self.assertEqual(after["finalTaskHeadSha"], before["finalTaskHeadSha"])
        self.assertEqual(after["authorizedBaseSha"], before["authorizedBaseSha"])
        self.assertIsNone(after.get("reconcileHistory"))

    # --- fixture fidelity ------------------------------------------------------

    def test_authoritative_record_fixture_matches_real_provider_return_shape(self):
        """Guards against a repeat of C-B: a mocked `query_provider_merge_record`
        return whose key set doesn't match what the real function returns can
        make every test green while `reconcile-head` is dead in production
        (it looked up a key -- `providerTargetBranch` -- the real function
        never emits, so every real invocation exited 4)."""
        _remote, _old_head, marker = self.open_pr()
        record = self.authoritative_record_for(
            marker, head_sha="0" * 40, merged_sha="1" * 40)
        real_return_keys = {
            "prRef", "provider", "providerId", "providerRepo", "state",
            "mergedSha", "headSha", "targetBranch", "providerUrl",
        }
        self.assertEqual(set(record.keys()), real_return_keys)

    # --- structural guards ---------------------------------------------------

    def test_requires_after_rebase_flag(self):
        self.open_pr()
        before = self.state()["tasks"][0]["shipGate"]
        with self.assertRaises(task_state.AxonRefusal) as raised:
            self.reconcile(after_rebase=False)
        self.assertEqual(raised.exception.reason, "usage.argument")
        self.assertEqual(self.state()["tasks"][0]["shipGate"], before)

    def test_both_flags_refused_as_usage(self):
        self.open_pr()
        before = self.state()["tasks"][0]["shipGate"]
        with self.assertRaises(task_state.AxonRefusal) as raised:
            self.reconcile(after_rebase=True, after_base_merge=True)
        self.assertEqual(raised.exception.reason, "usage.argument")
        self.assertEqual(self.state()["tasks"][0]["shipGate"], before)

    def test_no_flag_via_main_files_no_improve_task(self):
        self.open_pr()
        with mock.patch.object(task_state, "_improve_capture") as capture:
            with self.assertRaises(SystemExit) as raised:
                task_state.main(
                    ["--repo", str(self.repo), "ship", "reconcile-head", "TASK-1"])
        self.assertEqual(raised.exception.code, 2)
        capture.assert_not_called()

    def test_requires_step_ship(self):
        self.drive_to_ship(separate_worktree=True)
        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="executing", status=None, result=None,
            force=True))
        with self.assertRaises(task_state.AxonRefusal) as raised:
            self.reconcile()
        self.assertEqual(raised.exception.reason, "ship.state")

    def test_requires_external_mr_gate_marker(self):
        self.drive_to_ship(separate_worktree=True)
        with self.assertRaises(task_state.AxonRefusal) as raised:
            self.reconcile()
        self.assertEqual(raised.exception.reason, "ship.gate")

    def test_requires_pr_ref_bound(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.create_mr(authorized_base_sha=authorized_base, remote="origin",
                       target_branch="main")
        with self.assertRaises(task_state.AxonRefusal) as raised:
            self.reconcile()
        self.assertEqual(raised.exception.reason, "ship.gate")

    def test_external_mr_without_validated_target_is_engine_fault(self):
        """Guard against over-tagging: an external-mr marker that lost
        `externalTargetValidated` is an engine fault, not a caller error."""
        self.open_pr()

        def unvalidate(task, _state):
            task["shipGate"]["externalTargetValidated"] = False

        task_state.mutate_task(self.repo, "TASK-1", unvalidate, "test_unvalidate")
        with self.assertRaises(task_state.AxonRefusal) as raised:
            self.reconcile()
        self.assertIsNone(raised.exception.reason)

    def test_requires_clean_worktree(self):
        self.open_pr()
        (self.repo / ".worktrees/TASK-1" / "dirty.txt").write_text("x")
        with self.assertRaises(SystemExit) as raised:
            self.reconcile()
        self.assertEqual(raised.exception.code, 4)

    def test_nothing_to_reconcile_when_head_already_matches_marker(self):
        self.open_pr()
        with self.assertRaises(SystemExit) as raised:
            self.reconcile()
        self.assertEqual(raised.exception.code, 2)
        self.assertIsNone(self.state()["tasks"][0]["shipGate"].get("reconcileHistory"))

    # --- provider-confirmation, containment, and merge-shape checks ----------

    def test_fails_closed_when_provider_reports_not_merged(self):
        _remote, old_head, marker = self.open_pr()
        _new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha, state="opened")
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(
            self.state()["tasks"][0]["shipGate"]["finalTaskHeadSha"], old_head)

    def test_fails_closed_when_provider_head_does_not_match_current_head(self):
        _remote, old_head, marker = self.open_pr()
        _new_base, _new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        record = self.authoritative_record_for(
            marker, head_sha=old_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)

    def test_fails_closed_on_provider_identity_mismatch(self):
        _remote, _old_head, marker = self.open_pr()
        _new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        record["providerRepo"] = "someone-else/other-project"
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)

    def test_fails_closed_when_marker_missing_identity_fields(self):
        _remote, _old_head, _marker = self.open_pr()

        def strip_fields(task, _state):
            task["shipGate"].pop("providerUrl", None)

        task_state.mutate_task(self.repo, "TASK-1", strip_fields, "test_strip")
        with self.assertRaises(SystemExit) as raised:
            self.reconcile()
        self.assertEqual(raised.exception.code, 2)

    def test_fails_closed_when_merge_sha_not_contained_in_remote_target(self):
        """A merge commit that exists locally but was never actually pushed to
        the remote target branch must not be accepted as authority -- this is
        what stops `reconcile-head` from rewriting `authorizedBaseSha` off an
        unverified local commit."""
        _remote, old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("rebase", "-q", "main")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        self.git("merge", "-q", "--no-ff", "-m", "merge task", "task/TASK-1")
        merge_sha = self.git("rev-parse", "HEAD").stdout.strip()
        # Deliberately NOT pushed to origin.
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(
            self.state()["tasks"][0]["shipGate"]["finalTaskHeadSha"], old_head)

    def test_fails_closed_on_unexpected_merge_parent_shape(self):
        _remote, old_head, marker = self.open_pr()
        (self.repo / ".worktrees/TASK-1/another.txt").write_text(
            "another\n", encoding="utf-8")
        self.wt_git("add", "another.txt")
        self.wt_git("commit", "-q", "-m", "another commit")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        self.assertNotEqual(new_head, old_head)
        # Claim the ordinary (single-parent) commit itself is "the merge
        # commit" -- wrong shape, must be refused rather than accepted. Push
        # it so the earlier containment check passes and this scenario
        # actually reaches the merge-shape guard being tested.
        self.git("push", "-q", "-f", "origin", "task/TASK-1:main")
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=new_head)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)

    def test_fails_closed_on_swapped_merge_parent_order(self):
        """Same two endpoints as a valid rebase merge, but built with the task
        head as first parent and the base as second -- the reverse of what a
        provider-side "merge feature into main" produces. Parent *position* is
        what tells `reconcile-head` which side is the authorized new base, so
        getting it backwards must be refused, not silently accepted."""
        _remote, _old_head, marker = self.open_pr()
        new_base, new_head, _correct_merge_sha = \
            self.rebase_task_branch_onto_new_base()
        self.git("checkout", "-q", "-B", "swap-check", new_head)
        self.git("merge", "-q", "--no-ff", "-m", "swapped merge", new_base)
        swapped_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", "-f", "origin", "swap-check:main")
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=swapped_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)

    def test_fails_closed_on_nonlinear_history_content_hidden_in_merge_commit(self):
        """TASK-183 C2 regression: resolving the conflict by merging `main`
        INTO the task branch (instead of rebasing) and slipping an unreviewed
        file into that merge commit must be refused -- a per-commit walk and a
        naive range diff can both miss content that exists only inside a merge
        commit. `--after-rebase` requires a linear range, full stop."""
        _remote, old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-edit", "main")
        (self.repo / ".worktrees/TASK-1/backdoor.txt").write_text(
            "unauthorized\n", encoding="utf-8")
        self.wt_git("add", "backdoor.txt")
        self.wt_git("commit", "--amend", "-q", "--no-edit")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()

        self.git("merge", "-q", "--no-ff", "-m", "merge task", "task/TASK-1")
        merge_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", "origin", "main")

        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)
        marker_after = self.state()["tasks"][0]["shipGate"]
        self.assertEqual(marker_after["finalTaskHeadSha"], old_head)
        self.assertIsNone(marker_after.get("reconcileHistory"))

    def test_fails_closed_when_rename_detection_would_hide_a_deleted_file(self):
        """TASK-183 C-A regression: git's default rename detection collapses a
        delete+add pair into a single destination path in `--name-only`
        output once the two are similar enough -- silently dropping the
        deleted path from both the file-set and content checks unless rename
        detection is turned off for this anchor. `victim.txt` (committed on
        `main` before the task branches) and `task-change.txt` (the task's own
        addition) share identical content, so git pairs them as a 100% rename
        by default; deleting `victim.txt` during the "rebase" must still be
        refused as a file-set change, not silently accepted as a no-op rename."""
        remote, _base = self.configure_remote()
        (self.repo / "victim.txt").write_text("task result\n", encoding="utf-8")
        self.git("add", "victim.txt")
        self.git("commit", "-q", "-m", "victim file on main")
        self.git("push", "-q", "origin", "main")
        authorized_base = self.git("rev-parse", "main").stdout.strip()
        self.drive_to_ship(separate_worktree=True)
        old_head = self.commit_task_change_and_refresh_ship_evidence()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        marker = self.state()["tasks"][0]["shipGate"]
        # `victim.txt` predates the task and is untouched by it, so it is
        # correctly absent from the create-mr-time anchor -- the bug is about
        # what happens when it's deleted LATER, during the "rebase" below.
        self.assertNotIn("victim.txt", marker["changedExpectedTree"])

        new_base = self.land_peer_commit_on_main()
        self.wt_git("rebase", "-q", "main")
        self.wt_git("rm", "-q", "victim.txt")
        self.wt_git("commit", "-q", "-m", "delete victim.txt during rebase")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        # Sanity: rename detection really does pair these by default.
        name_status = self.wt_git(
            "diff", "--name-status", f"{new_base}...{new_head}")
        self.assertIn("R100", name_status.stdout)
        name_only = self.wt_git(
            "diff", "--name-only", f"{new_base}...{new_head}")
        self.assertNotIn("victim.txt", name_only.stdout.split())

        self.git("merge", "-q", "--no-ff", "-m", "merge task", "task/TASK-1")
        merge_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", "origin", "main")

        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)
        marker_after = self.state()["tasks"][0]["shipGate"]
        self.assertEqual(marker_after["finalTaskHeadSha"], old_head)
        self.assertIsNone(marker_after.get("reconcileHistory"))

    # --- content-equivalence checks -------------------------------------------

    def test_fails_closed_when_marker_predates_changed_expected_tree(self):
        _remote, old_head, marker = self.open_pr()
        _new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)

        def strip_field(task, _state):
            task["shipGate"].pop("changedExpectedTree", None)

        task_state.mutate_task(
            self.repo, "TASK-1", strip_field, "test_strip_field")
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 2)
        self.assertEqual(
            self.state()["tasks"][0]["shipGate"]["finalTaskHeadSha"], old_head)

    def test_fails_closed_when_changed_file_set_grew(self):
        _remote, _old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("rebase", "-q", "main")
        # During the "rebase" an extra authored file sneaks in -- not a pure
        # rebase, and must be refused rather than silently accepted.
        (self.repo / ".worktrees/TASK-1/extra.txt").write_text(
            "unexpected\n", encoding="utf-8")
        self.wt_git("add", "extra.txt")
        self.wt_git("commit", "-q", "-m", "unexpected extra change")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        self.git("merge", "-q", "--no-ff", "-m", "merge task", "task/TASK-1")
        merge_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", "origin", "main")

        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)

    def test_fails_closed_when_changed_content_mutated(self):
        _remote, _old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("rebase", "-q", "main")
        # Same file, different content -- not a pure rebase replay.
        (self.repo / ".worktrees/TASK-1/task-change.txt").write_text(
            "mutated\n", encoding="utf-8")
        self.wt_git("add", "task-change.txt")
        self.wt_git("commit", "--amend", "-q", "--no-edit")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        self.git("merge", "-q", "--no-ff", "-m", "merge task", "task/TASK-1")
        merge_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", "origin", "main")

        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 4)

    # --- happy path ------------------------------------------------------------

    def test_reconciles_after_provider_confirmed_rebase_and_unblocks_pr_merged(self):
        _remote, old_head, marker = self.open_pr()
        new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        self.assertNotEqual(new_head, old_head)
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)

        # Sanity: before reconciling, pr-merged would refuse on the stale SHA.
        with self.assertRaises(SystemExit) as raised:
            self.ship("pr-merged", authoritative_record=record)
        self.assertEqual(raised.exception.code, 4)

        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            self.reconcile()

        marker_after = self.state()["tasks"][0]["shipGate"]
        self.assertEqual(marker_after["finalTaskHeadSha"], new_head)
        self.assertEqual(marker_after["authorizedBaseSha"], new_base)
        self.assertEqual(
            marker_after["authorizationEnvelope"]["finalTaskHeadSha"], new_head)
        self.assertEqual(
            marker_after["authorizationEnvelope"]["authorizedBaseSha"], new_base)
        self.assertNotEqual(
            marker_after["proposalFingerprint"], marker["proposalFingerprint"])
        history = marker_after["reconcileHistory"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["previousFinalTaskHeadSha"], old_head)
        self.assertEqual(history[0]["newFinalTaskHeadSha"], new_head)
        self.assertEqual(history[0]["providerMergedSha"], merge_sha)
        self.assertEqual(history[0]["actor"], "reviewer-probe")
        self.assertEqual(history[0]["mode"], "after-rebase")
        self.assertNotIn("baseMergeParentSha", history[0])

        # A second reconcile now hits the nothing-to-reconcile guard.
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.reconcile()
        self.assertEqual(raised.exception.code, 2)

        self.ship("pr-merged", authoritative_record=record)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))

    def test_reconcile_rebinds_evidence_instead_of_dropping_binding_hash(self):
        """TASK-194 final review: reconcile-head used to pop `bindingHash`,
        which permanently disabled the binding check for the task (a record
        without a hash reads as legacy = never binding-stale). It must
        recompute the hash against the restamped head/base/scope instead."""
        _remote, _old_head, marker = self.open_pr()
        _new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            self.reconcile()

        task = self.state()["tasks"][0]
        for kind in ("review", "verify"):
            self.assertTrue(task["evidence"][kind].get("bindingHash"), kind)
        fresh = task_state.evidence_freshness(self.repo, task)
        self.assertNotIn("binding stale", fresh.get("reasons", {}).values())
        for kind in ("review", "verify"):
            self.assertFalse(task_state.evidence_binding_stale(
                self.repo, task, task["evidence"][kind]), kind)

        task["fileScope"] = list(task.get("fileScope") or []) + ["new/scope/**"]
        stale = task_state.evidence_freshness(self.repo, task)
        self.assertEqual(stale["reasons"].get("review"), "binding stale")
        self.assertEqual(stale["reasons"].get("verify"), "binding stale")

    def _mutate_task_1(self, fn):
        with task_state.planning_mutation(self.repo, "test") as ctx:
            st = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            fn(task_state.get_task(st, "TASK-1"))
            task_state.save_state(self.repo, st, st["revision"])

    def test_reconcile_does_not_launder_binding_that_was_already_stale(self):
        """TASK-199: fileScope drifted BEFORE reconcile -> the restamp must keep
        the old hash so the evidence stays `binding stale`, not recompute a
        fresh hash against the drifted task."""
        _remote, _old_head, marker = self.open_pr()
        _new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        self._mutate_task_1(lambda t: t.__setitem__(
            "fileScope", list(t.get("fileScope") or []) + ["drift/**"]))
        before = {kind: self.state()["tasks"][0]["evidence"][kind]["bindingHash"]
                  for kind in ("review", "verify")}
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            self.reconcile()

        task = self.state()["tasks"][0]
        for kind in ("review", "verify"):
            self.assertEqual(task["evidence"][kind]["headSha"], new_head, kind)
            self.assertEqual(task["evidence"][kind]["bindingHash"], before[kind], kind)
            self.assertTrue(task_state.evidence_binding_stale(
                self.repo, task, task["evidence"][kind]), kind)

    def test_reconcile_legacy_record_without_hash_gains_no_hash(self):
        _remote, _old_head, marker = self.open_pr()
        _new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()

        def drop_hash(t):
            for kind in ("review", "verify"):
                t["evidence"][kind].pop("bindingHash", None)
        self._mutate_task_1(drop_hash)
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            self.reconcile()

        task = self.state()["tasks"][0]
        for kind in ("review", "verify"):
            self.assertEqual(task["evidence"][kind]["headSha"], new_head, kind)
            self.assertNotIn("bindingHash", task["evidence"][kind], kind)

    def test_reconciles_when_marker_has_a_ship_generated_bump_commit(self):
        """TASK-183 C1 regression: `authored_changed_files` excludes commits by
        ancestry-based provenance (`ship_generated_chain`), and a rebase breaks
        that ancestry -- so the old anchor would misclassify AXON's own
        already-committed bump commit as new/unauthored content after exactly
        the rebase this verb exists to recover from, and refuse. The
        motivating incident (TASK-96) *is* a version-bump conflict, so this is
        not a corner case -- it is the first thing that must work."""
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        pre_bump_head = self.commit_task_change_and_refresh_ship_evidence()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        self.create_mr(
            decision='{"segment":"minor"}',
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.wt_git("add", "--", "BUMPED.txt")
        self.wt_git("commit", "-q", "-m", "bump")
        generated = self.wt_git("rev-parse", "HEAD").stdout.strip()
        task_state.cmd_evidence(self.ns(
            task_id="TASK-1", action="ship-commit", kind=None, status=None,
            checks=None, pre=pre_bump_head, generated=generated, json=False))
        self.ship("open-pr", pr_ref="!1")
        marker = self.state()["tasks"][0]["shipGate"]
        self.assertEqual(marker["finalTaskHeadSha"], generated)
        old_head = generated

        new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        self.assertNotEqual(new_head, old_head)
        self.assertTrue((self.repo / ".worktrees/TASK-1/BUMPED.txt").exists())

        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            self.reconcile()

        marker_after = self.state()["tasks"][0]["shipGate"]
        self.assertEqual(marker_after["finalTaskHeadSha"], new_head)
        self.assertEqual(marker_after["authorizedBaseSha"], new_base)

        self.ship("pr-merged", authoritative_record=record)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))

    def test_commit_tree_entry_reads_non_ascii_anchor_path(self):
        """TASK-431 fix 1: the commit read must not depend on `core.quotePath`;
        a quoted `ls-tree` line for `docs/tài-liệu.md` used to fail closed."""
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "tài-liệu.md").write_text("tài liệu\n", encoding="utf-8")
        self.git("add", "docs")
        self.git("commit", "-q", "-m", "non-ascii anchor")
        blob = self.git("rev-parse", "HEAD:docs/tài-liệu.md").stdout.strip()
        head = self.git("rev-parse", "HEAD").stdout.strip()
        self.assertEqual(
            task_state.commit_tree_entry(self.repo, head, "docs/tài-liệu.md"),
            {"mode": "100644", "blob": blob})
        self.assertIsNone(task_state.commit_tree_entry(self.repo, head, "docs/khác.md"))

    # --- TASK-431: --after-base-merge (worktree scope) -------------------------

    def test_base_merge_worktree_scope_reconciles_and_pr_merged_reaches_done(self):
        _remote, old_head, marker = self.open_pr()
        new_base, new_head, merge_sha = self.base_merge_task_branch()
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            code, payload = self.refused(self.reconcile)
            self.assertEqual((code, payload["code"]),
                             (4, "reconcile-head-nonlinear-history"))
            self.reconcile_base_merge()

        marker_after = self.state()["tasks"][0]["shipGate"]
        for key in ("finalTaskHeadSha", "verifyHeadSha", "effectPreHeadSha"):
            self.assertEqual(marker_after[key], new_head, key)
        self.assertEqual(marker_after["authorizedBaseSha"], new_base)
        self.assertEqual(
            marker_after["authorizationEnvelope"]["finalTaskHeadSha"], new_head)
        self.assertNotEqual(
            marker_after["proposalFingerprint"], marker["proposalFingerprint"])
        entry = marker_after["reconcileHistory"][-1]
        self.assertEqual(entry["previousFinalTaskHeadSha"], old_head)
        self.assertEqual(entry["mode"], "after-base-merge")
        self.assertEqual(entry["baseMergeParentSha"], new_base)
        events = [json.loads(line) for line in (
            task_state.task_dir(self.repo, "TASK-1") / "events.jsonl"
        ).read_text(encoding="utf-8").splitlines()]
        event = [e for e in events if e["type"] == "ship_reconcile_head"][-1]
        self.assertEqual(event["mode"], "after-base-merge")
        self.assertIn(
            "reconciled head after post-create-mr base merge",
            task_state.task_journal_path(self.repo, "TASK-1").read_text(encoding="utf-8"))

        self.ship("pr-merged", authoritative_record=record)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))

    # --- TASK-453: anchor contaminated by a base-owned path ---------------------

    def inject_anchor_path(self, path, entry, *, effect_paths=None):
        """Put a base-owned `path` into the gated `changedExpectedTree`, the
        TASK-411 shape: gated before the peer file was part of the base."""
        state = task_state.load_state(self.repo)
        gate = state["tasks"][0]["shipGate"]
        gate["changedExpectedTree"][path] = entry
        if effect_paths is not None:
            gate["effectPaths"] = effect_paths
        task_state.save_state(self.repo, state, state["revision"])
        return gate

    def peer_entry(self, sha):
        return task_state.commit_tree_entry(
            self.repo, sha, "peer-change.txt", strict=False)

    def test_base_merge_accepts_inherited_anchor_path(self):
        _remote, _old_head, _marker = self.open_pr()
        new_base, new_head, merge_sha = self.base_merge_task_branch()
        # The task's own gated file doubles as an effectPath so dropping the
        # `changed ∪ effectPaths` union would show up in changedFiles.
        marker = self.inject_anchor_path(
            "peer-change.txt", self.peer_entry(new_base),
            effect_paths=["task-change.txt"])
        effect_paths = ["task-change.txt"]
        self.assertIn("task-change.txt", marker["changedExpectedTree"])
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            self.reconcile_base_merge()
        marker_after = self.state()["tasks"][0]["shipGate"]
        changed = marker_after["authorizationEnvelope"]["changedFiles"]
        self.assertNotIn("peer-change.txt", changed)
        for path in effect_paths:
            self.assertIn(path, changed)
        self.assertEqual(
            marker_after["reconcileHistory"][-1]["inheritedAnchorPaths"],
            ["peer-change.txt"])
        self.ship("pr-merged", authoritative_record=record)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))

    def test_base_merge_inherited_path_base_side_mismatch(self):
        _remote, _old_head, _marker = self.open_pr()
        _new_base, new_head, merge_sha = self.base_merge_task_branch()
        entry = dict(self.peer_entry(new_head))
        entry["blob"] = "0" * 40
        marker = self.inject_anchor_path("peer-change.txt", entry)
        payload = self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-inherited-path-mismatch")
        self.assertEqual((payload["path"], payload["differsAt"]),
                         ("peer-change.txt", "base_side"))

    def test_base_merge_inherited_path_new_base_mismatch(self):
        _remote, _old_head, _marker = self.open_pr()
        base_side = self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-edit", "main")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        # Main moves the peer file again before the provider merge lands.
        (self.repo / "peer-change.txt").write_text("peer again\n", encoding="utf-8")
        self.git("add", "peer-change.txt")
        self.git("commit", "-q", "-m", "peer again")
        merge_sha = self.provider_merge_task_branch()
        marker = self.inject_anchor_path("peer-change.txt", self.peer_entry(base_side))
        payload = self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-inherited-path-mismatch")
        self.assertEqual((payload["path"], payload["differsAt"]),
                         ("peer-change.txt", "new_base"))

    def test_base_merge_new_post_merge_path_lists_unexpected(self):
        _remote, _old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-commit", "main")
        (self.repo / ".worktrees/TASK-1/extra.txt").write_text(
            "unexpected\n", encoding="utf-8")
        self.wt_git("add", "extra.txt")
        self.wt_git("commit", "-q", "--no-edit")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        payload = self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-file-set-changed")
        self.assertEqual(payload["unexpected"], ["extra.txt"])

    # TASK-543: the same inherited-path rule under --after-rebase (new base only).

    def test_after_rebase_accepts_inherited_anchor_path(self):
        _remote, _old_head, _marker = self.open_pr()
        new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        marker = self.inject_anchor_path("peer-change.txt", self.peer_entry(new_base))
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            self.reconcile()
        marker_after = self.state()["tasks"][0]["shipGate"]
        self.assertEqual(marker_after["finalTaskHeadSha"], new_head)
        self.assertNotIn(
            "peer-change.txt", marker_after["authorizationEnvelope"]["changedFiles"])
        entry = marker_after["reconcileHistory"][-1]
        self.assertEqual(entry["mode"], "after-rebase")
        self.assertEqual(entry["inheritedAnchorPaths"], ["peer-change.txt"])
        self.assertNotIn("baseMergeParentSha", entry)
        self.ship("pr-merged", authoritative_record=record)
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))

    def test_after_rebase_inherited_path_content_mismatch_refused(self):
        _remote, _old_head, _marker = self.open_pr()
        new_base, new_head, merge_sha = self.rebase_task_branch_onto_new_base()
        entry = dict(self.peer_entry(new_base))
        entry["blob"] = "0" * 40
        marker = self.inject_anchor_path("peer-change.txt", entry)
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            code, payload = self.refused(self.reconcile)
        self.assertEqual((code, payload["code"]),
                         (4, "reconcile-head-inherited-path-mismatch"))
        self.assertEqual((payload["path"], payload["differsAt"]),
                         ("peer-change.txt", "new_base"))
        self.assert_marker_unchanged(marker)

    def test_after_rebase_inherited_path_moved_on_base_after_rebase_refused(self):
        """Gated entry equals the base the branch was rebased onto, but the
        target moved that path again before the provider merge: the merge's
        first parent (new base) no longer matches, so it stays refused."""
        _remote, _old_head, _marker = self.open_pr()
        rebased_onto = self.land_peer_commit_on_main()
        self.wt_git("rebase", "-q", "main")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        (self.repo / "peer-change.txt").write_text("peer again\n", encoding="utf-8")
        self.git("add", "peer-change.txt")
        self.git("commit", "-q", "-m", "peer again")
        merge_sha = self.provider_merge_task_branch()
        marker = self.inject_anchor_path(
            "peer-change.txt", self.peer_entry(rebased_onto))
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            code, payload = self.refused(self.reconcile)
        self.assertEqual((code, payload["code"]),
                         (4, "reconcile-head-inherited-path-mismatch"))
        self.assertEqual(payload["differsAt"], "new_base")
        self.assert_marker_unchanged(marker)

    def test_after_rebase_new_path_still_lists_unexpected(self):
        _remote, _old_head, _marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("rebase", "-q", "main")
        (self.repo / ".worktrees/TASK-1/extra.txt").write_text(
            "unexpected\n", encoding="utf-8")
        self.wt_git("add", "extra.txt")
        self.wt_git("commit", "-q", "-m", "unexpected extra change")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        marker = self.inject_anchor_path(
            "peer-change.txt", self.peer_entry(new_head))
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            code, payload = self.refused(self.reconcile)
        self.assertEqual((code, payload["code"]),
                         (4, "reconcile-head-file-set-changed"))
        self.assertEqual(payload["unexpected"], ["extra.txt"])
        self.assert_marker_unchanged(marker)

    def _refuse_base_merge(self, marker, new_head, merge_sha, expected_code):
        record = self.authoritative_record_for(
            marker, head_sha=new_head, merged_sha=merge_sha)
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            code, payload = self.refused(self.reconcile_base_merge)
        self.assertEqual((code, payload["code"]), (4, expected_code))
        self.assert_marker_unchanged(marker)
        return payload

    def test_base_merge_refuses_extra_non_anchor_file(self):
        _remote, _old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-commit", "main")
        (self.repo / ".worktrees/TASK-1/extra.txt").write_text(
            "unexpected\n", encoding="utf-8")
        self.wt_git("add", "extra.txt")
        self.wt_git("commit", "-q", "--no-edit")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        payload = self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-file-set-changed")
        self.assertIn("extra.txt", payload["after"])

    def test_base_merge_refuses_content_hidden_in_amended_merge(self):
        """The TASK-183 backdoor shape is refused under --after-base-merge too:
        the tree proof catches content that exists only inside the merge."""
        _remote, _old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-edit", "main")
        (self.repo / ".worktrees/TASK-1/backdoor.txt").write_text(
            "unauthorized\n", encoding="utf-8")
        self.wt_git("add", "backdoor.txt")
        self.wt_git("commit", "--amend", "-q", "--no-edit")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-file-set-changed")

    def test_base_merge_refuses_changed_anchor_bytes(self):
        _remote, _old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-commit", "main")
        (self.repo / ".worktrees/TASK-1/task-change.txt").write_text(
            "mutated\n", encoding="utf-8")
        self.wt_git("add", "task-change.txt")
        self.wt_git("commit", "-q", "--no-edit")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        payload = self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-content-changed")
        self.assertIn("task-change.txt", payload["driftedPaths"])

    def _assert_shape_refused(self, marker, new_head, merge_sha, old_head, new_base):
        payload = self._refuse_base_merge(
            marker, new_head, merge_sha,
            "reconcile-head-base-merge-shape-unexpected")
        self.assertEqual(payload["expectedFirstParent"], old_head)
        self.assertEqual(payload["newBase"], new_base)
        self.assertIsInstance(payload["parents"], list)

    def test_base_merge_refuses_first_parent_not_gated_tip(self):
        _remote, old_head, marker = self.open_pr()
        new_base = self.land_peer_commit_on_main()
        self.wt_git("reset", "-q", "--hard", "main")
        self.wt_git("merge", "-q", "--no-ff", "--no-edit", old_head)
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        self._assert_shape_refused(marker, new_head, merge_sha, old_head, new_base)

    def test_base_merge_refuses_commit_after_the_merge(self):
        _remote, old_head, marker = self.open_pr()
        new_base = self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-edit", "main")
        self.wt_git("commit", "-q", "--allow-empty", "-m", "after merge")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        self._assert_shape_refused(marker, new_head, merge_sha, old_head, new_base)

    def test_base_merge_refuses_base_side_outside_new_base(self):
        _remote, old_head, marker = self.open_pr()
        self.git("checkout", "-q", "-b", "side", "main")
        (self.repo / "side.txt").write_text("side\n", encoding="utf-8")
        self.git("add", "side.txt")
        self.git("commit", "-q", "-m", "side commit")
        new_base = self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-edit", "side")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        self._assert_shape_refused(marker, new_head, merge_sha, old_head, new_base)

    def test_base_merge_refuses_base_side_older_than_gated_base(self):
        """Round 2: a merge from a base OLDER than the gated base, with tree
        tree(stale base) + gated blobs, passes the tree proof yet the provider
        merge would revert target changes made after that stale base."""
        (self.repo / "X.txt").write_text("x0\n", encoding="utf-8")
        self.git("add", "X.txt")
        self.git("commit", "-q", "-m", "x0")
        stale_base = self.git("rev-parse", "HEAD").stdout.strip()
        (self.repo / "X.txt").write_text("x1\n", encoding="utf-8")
        self.git("commit", "-q", "-am", "x1")
        _remote, old_head, marker = self.open_pr()
        new_base = self.land_peer_commit_on_main()
        # `git merge` refuses an ancestor, so build the crafted merge directly.
        self.wt_git("checkout", stale_base, "--", "X.txt")
        tree = self.wt_git("write-tree").stdout.strip()
        new_head = self.wt_git(
            "commit-tree", tree, "-p", old_head, "-p", stale_base,
            "-m", "stale merge").stdout.strip()
        self.wt_git("reset", "-q", "--hard", new_head)
        merge_sha = self.provider_merge_task_branch()
        payload = self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-base-merge-shape-unexpected")
        self.assertEqual(payload["authorizedBaseSha"], marker["authorizedBaseSha"])
        self.assertEqual(payload["parents"], [old_head, stale_base])
        self.assertEqual(payload["newBase"], new_base)

    def test_gated_path_turned_symlink_is_content_drift(self):
        _remote, _old_head, marker = self.open_pr()
        self.land_peer_commit_on_main()
        self.wt_git("merge", "-q", "--no-ff", "--no-commit", "main")
        target = self.repo / ".worktrees/TASK-1/task-change.txt"
        target.unlink()
        target.symlink_to("base.txt")
        self.wt_git("add", "task-change.txt")
        self.wt_git("commit", "-q", "--no-edit")
        new_head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        merge_sha = self.provider_merge_task_branch()
        payload = self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-content-changed")
        self.assertIn("task-change.txt", payload["driftedPaths"])

    def test_base_merge_refuses_dirty_worktree(self):
        _remote, _old_head, marker = self.open_pr()
        _new_base, new_head, merge_sha = self.base_merge_task_branch()
        (self.repo / ".worktrees/TASK-1" / "dirty.txt").write_text("x")
        self._refuse_base_merge(
            marker, new_head, merge_sha, "reconcile-head-dirty-worktree")


class ReconcileHeadPrimaryScopeTest(unittest.TestCase):
    """TASK-431 / TASK-411: primary scope, where create-mr returns HEAD to the
    default branch and the task branch is merged with base after the gate.
    Built through the CLI (materialize-inline + create-mr); reconcile-head and
    pr-merged run in-process so the provider record mock applies."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.addCleanup(self._io.close)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = pathlib.Path(temp.name) / "repo"
        self.repo.mkdir()
        self.tid = bootstrap_inline_task(self.repo)
        (self.repo / "app.py").write_text("print('hi')\n")
        self.default = git(self.repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        authorized_base = git(
            self.repo, "rev-parse", f"origin/{self.default}").stdout.strip()
        materialize = run(self.repo, "ship", "materialize-inline", self.tid, "--json")
        self.assertEqual(materialize.returncode, 0, materialize.stderr)
        gate = ["--authorized-base-sha", authorized_base, "--remote", "origin",
                "--target-branch", self.default]
        proposal = run(
            self.repo, "policy", "propose", "--when", "ship.step.before:create-mr",
            "--task-id", self.tid, "--ship-choice", "create-mr",
            "--ship-level", "L3", *gate, "--json")
        self.assertEqual(proposal.returncode, 0, proposal.stderr)
        fingerprint = json.loads(proposal.stdout)["proposalFingerprint"]
        create_mr = run(self.repo, "ship", "create-mr", self.tid, *gate,
                        "--proposal-fingerprint", fingerprint, "--json")
        self.assertEqual(create_mr.returncode, 0, create_mr.stderr)
        self.branch = read_task(self.repo, self.tid)["workspace"]["branch"]
        self.assertEqual(self.head_branch(), self.default)
        self.assertFalse(git(self.repo, "status", "--porcelain").stdout.strip())
        self.old_head = git(self.repo, "rev-parse", self.branch).stdout.strip()
        url = "https://github.com/acme/project/pull/1"
        self.cmd_ship("open-pr", {
            "prRef": url, "provider": "github", "providerId": 1,
            "providerRepo": "acme/project", "providerUrl": url, "state": "OPEN",
            "mergedSha": None, "headSha": self.old_head,
            "targetBranch": self.default,
        }, pr_ref="!1")
        self.marker = read_task(self.repo, self.tid)["shipGate"]
        self.assertEqual(self.marker["finalTaskHeadSha"], self.old_head)

    def head_branch(self):
        return git(self.repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    def ns(self, **values):
        return task_state.argparse.Namespace(repo=str(self.repo), **values)

    def cmd_ship(self, outcome, record, pr_ref=None):
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            task_state.cmd_ship(self.ns(
                task_id=self.tid, outcome=outcome, pr_ref=pr_ref,
                provider_merged_sha=None, provider_pr_ref=None,
                provider_state=None, provider_head_sha=None))

    def reconcile(self, record, *, after_rebase=False, after_base_merge=True):
        with mock.patch.object(
                task_state, "query_provider_merge_record", return_value=record):
            task_state.cmd_ship_reconcile_head(self.ns(
                task_id=self.tid, after_rebase=after_rebase,
                after_base_merge=after_base_merge, json=False,
                by="reviewer-probe"))

    def refused(self, record, **flags):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            self.reconcile(record, **flags)
        return raised.exception.code, refusal_payload(err.getvalue())

    def record(self, head_sha, merged_sha, state="merged"):
        return ReconcileHeadTest.authoritative_record_for(
            self, self.marker, head_sha=head_sha, merged_sha=merged_sha, state=state)

    def base_merge(self, push=True):
        """Peer commit on default, merge default INTO the task branch, then the
        provider merge on default; HEAD ends on the default branch."""
        (self.repo / "peer-change.txt").write_text("peer\n", encoding="utf-8")
        git(self.repo, "add", "peer-change.txt")
        git(self.repo, "commit", "-q", "-m", "peer bump")
        new_base = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "checkout", "-q", self.branch)
        git(self.repo, "merge", "-q", "--no-ff", "--no-edit", self.default)
        new_head = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "checkout", "-q", self.default)
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge task", self.branch)
        merge_sha = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        if push:
            git(self.repo, "push", "-q", "origin", self.default)
        return new_base, new_head, merge_sha

    def assert_marker_unchanged(self):
        after = read_task(self.repo, self.tid)["shipGate"]
        self.assertEqual(after["finalTaskHeadSha"], self.old_head)
        self.assertEqual(after["authorizedBaseSha"], self.marker["authorizedBaseSha"])
        self.assertIsNone(after.get("reconcileHistory"))

    def test_base_merge_primary_scope_reconciles_and_pr_merged_reaches_done(self):
        new_base, new_head, merge_sha = self.base_merge()
        self.assertEqual(self.head_branch(), self.default)
        record = self.record(new_head, merge_sha)
        # R5: the rebase path still refuses a merge in the range.
        code, payload = self.refused(record, after_rebase=True, after_base_merge=False)
        self.assertEqual((code, payload["code"]), (4, "reconcile-head-nonlinear-history"))
        self.assert_marker_unchanged()

        self.reconcile(record)
        marker_after = read_task(self.repo, self.tid)["shipGate"]
        for key in ("finalTaskHeadSha", "verifyHeadSha", "effectPreHeadSha"):
            self.assertEqual(marker_after[key], new_head, key)
        self.assertEqual(marker_after["authorizedBaseSha"], new_base)
        self.assertEqual(
            marker_after["authorizationEnvelope"]["finalTaskHeadSha"], new_head)
        self.assertEqual(
            marker_after["authorizationEnvelope"]["authorizedBaseSha"], new_base)
        self.assertNotEqual(
            marker_after["proposalFingerprint"], self.marker["proposalFingerprint"])
        entry = marker_after["reconcileHistory"][-1]
        self.assertEqual(entry["mode"], "after-base-merge")
        self.assertEqual(entry["baseMergeParentSha"], new_base)

        self.cmd_ship("pr-merged", record)
        task = read_task(self.repo, self.tid)
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))

    def gated_tip_issue(self, record):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            self.cmd_ship("pr-merged", record)
        payload = refusal_payload(err.getvalue())
        return next(issue for issue in payload["issues"]
                    if issue["code"] == "primary_gated_tip_mismatch")

    def test_gated_tip_mismatch_names_base_merge_recovery(self):
        """TASK-501/502: a merged MR whose branch took a base merge must name
        the reconcile-head verb, not loop back to /axon:ship."""
        _new_base, new_head, merge_sha = self.base_merge()
        issue = self.gated_tip_issue(self.record(new_head, merge_sha))
        self.assertEqual(issue["recovery"],
                         f"ship reconcile-head {self.tid} --after-base-merge")
        self.assert_marker_unchanged()

    def test_gated_tip_mismatch_names_rebase_recovery(self):
        (self.repo / "peer-change.txt").write_text("peer\n", encoding="utf-8")
        git(self.repo, "add", "peer-change.txt")
        git(self.repo, "commit", "-q", "-m", "peer bump")
        git(self.repo, "checkout", "-q", self.branch)
        git(self.repo, "rebase", "-q", self.default)
        new_head = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "checkout", "-q", self.default)
        issue = self.gated_tip_issue(self.record(new_head, "1" * 40))
        self.assertEqual(issue["recovery"],
                         f"ship reconcile-head {self.tid} --after-rebase")

    def test_gated_tip_mismatch_plain_new_commit_has_no_recovery(self):
        git(self.repo, "checkout", "-q", self.branch)
        (self.repo / "app.py").write_text("print('late')\n")
        git(self.repo, "commit", "-q", "-am", "late code")
        new_head = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "checkout", "-q", self.default)
        issue = self.gated_tip_issue(self.record(new_head, "1" * 40))
        self.assertNotIn("recovery", issue)

    def test_rebase_primary_scope_reconciles_from_commit_tree(self):
        """D6: the rebase path also reads the head commit, not the primary
        checkout, which sits on the default branch."""
        (self.repo / "peer-change.txt").write_text("peer\n", encoding="utf-8")
        git(self.repo, "add", "peer-change.txt")
        git(self.repo, "commit", "-q", "-m", "peer bump")
        new_base = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "checkout", "-q", self.branch)
        git(self.repo, "rebase", "-q", self.default)
        new_head = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "checkout", "-q", self.default)
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge task", self.branch)
        merge_sha = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "push", "-q", "origin", self.default)
        record = self.record(new_head, merge_sha)
        self.reconcile(record, after_rebase=True, after_base_merge=False)
        marker_after = read_task(self.repo, self.tid)["shipGate"]
        self.assertEqual(marker_after["finalTaskHeadSha"], new_head)
        self.assertEqual(marker_after["authorizedBaseSha"], new_base)
        self.assertEqual(marker_after["reconcileHistory"][-1]["mode"], "after-rebase")
        self.cmd_ship("pr-merged", record)
        task = read_task(self.repo, self.tid)
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))

    def test_base_merge_keeps_shared_refusal_codes(self):
        with self.subTest("nothing to reconcile"):
            code, payload = self.refused(self.record(self.old_head, "1" * 40))
            self.assertEqual((code, payload["code"]),
                             (2, "reconcile-head-nothing-to-reconcile"))
            self.assert_marker_unchanged()

        new_base, new_head, merge_sha = self.base_merge(push=False)
        with self.subTest("merged sha not pushed"):
            code, payload = self.refused(self.record(new_head, merge_sha))
            self.assertEqual((code, payload["code"]),
                             (4, "reconcile-head-merge-sha-not-contained"))
            self.assert_marker_unchanged()
        git(self.repo, "push", "-q", "origin", self.default)

        identity = self.record(new_head, merge_sha)
        identity["providerRepo"] = "someone-else/other-project"
        cases = [
            ("identity mismatch", identity, "reconcile-head-provider-identity-mismatch"),
            ("not merged", self.record(new_head, merge_sha, state="opened"),
             "reconcile-head-provider-not-merged"),
            ("head mismatch", self.record(self.old_head, merge_sha),
             "reconcile-head-provider-head-mismatch"),
        ]
        for label, record, expected in cases:
            with self.subTest(label):
                code, payload = self.refused(record)
                self.assertEqual((code, payload["code"]), (4, expected))
                self.assert_marker_unchanged()

        with self.subTest("dirty primary checkout"):
            (self.repo / "README.md").write_text("dirty\n")
            code, payload = self.refused(self.record(new_head, merge_sha))
            git(self.repo, "checkout", "--", "README.md")
            self.assertEqual((code, payload["error"]), (3, "invalid_task_workspace"))
            self.assertIn("primary_workspace_dirty",
                          [issue["code"] for issue in payload["issues"]])
            self.assert_marker_unchanged()

        with self.subTest("swapped merge parents"):
            git(self.repo, "checkout", "-q", "-B", "swap-check", new_head)
            git(self.repo, "merge", "-q", "--no-ff", "-m", "swapped", new_base)
            swapped = git(self.repo, "rev-parse", "HEAD").stdout.strip()
            git(self.repo, "push", "-q", "-f", "origin", f"swap-check:{self.default}")
            git(self.repo, "checkout", "-q", self.default)
            code, payload = self.refused(self.record(new_head, swapped))
            self.assertEqual((code, payload["code"]),
                             (4, "reconcile-head-merge-shape-unexpected"))
            self.assert_marker_unchanged()


if __name__ == "__main__":
    unittest.main()
