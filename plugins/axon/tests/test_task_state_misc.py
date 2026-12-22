import contextlib
import datetime as dt
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (
    _AXON_HOME,
    BLOCK_EFFECT,
    BUMP_EFFECT,
    NOOP_BUMP_EFFECT,
    SCRIPT,
    advance_to_review,
    init_temp_repo,
    install_fake_github_identity,
    make_shippable,
    make_temp_repos,
    run_cli,
    task_state,
)


class StrictArgumentParserTest(unittest.TestCase):
    def test_root_and_every_nested_subparser_disable_long_option_abbreviations(self):
        pending = [task_state.parser()]
        seen = []
        while pending:
            current = pending.pop()
            seen.append(current)
            for action in current._actions:
                if isinstance(action, task_state.argparse._SubParsersAction):
                    pending.extend(action.choices.values())

        self.assertGreater(len(seen), 1)
        self.assertTrue(all(parser.allow_abbrev is False for parser in seen))

    def test_sensitive_long_option_abbreviations_are_rejected_by_cli_parser(self):
        abbreviated = (
            ["approval", "TASK-1", "--gat", "scope",
             "--decision", "approved", "--by", "user"],
            ["approval", "TASK-1", "--gate", "scope",
             "--dec", "approved", "--by", "user"],
            ["evidence", "TASK-1", "record", "--ki", "verify"],
        )
        for argv in abbreviated:
            with self.subTest(argv=argv):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        task_state.parser().parse_args(argv)


class ShipGateTest(unittest.TestCase):
    """TASK-33: the create-mr gate + shipGate marker make bump/verify host-agnostic.

    open-pr/pr-merged outcomes fail closed without a marker; `ship create-mr` is the
    only sanctioned way to produce one (verify-fresh re-check + bump rule fired)."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@t.co")
        self.git("config", "user.name", "t")
        self.git("checkout", "-q", "-b", "main")
        (self.repo / "base.txt").write_text("base")
        self.git("add", "base.txt"); self.git("commit", "-q", "-m", "base")
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        task_state.persist_default_branch(self.repo, "main")

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args],
                              text=True, capture_output=True, check=True)

    def ns(self, **values):
        return task_state.argparse.Namespace(repo=str(self.repo), **values)

    def state(self):
        return json.loads((self.repo / ".planning/state.json").read_text())

    def drive_to_ship(self, separate_worktree=False):
        """Create TASK-1 and walk it to step=ship with fresh review+verify evidence."""
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_create(self.ns(
                title="Feature", type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=f"op-{uuid.uuid4().hex}"))
        workspace = {"branch": "main", "worktree": "."}
        if separate_worktree:
            wt = self.repo / ".worktrees" / "TASK-1"
            self.git("worktree", "add", "-q", "-b", "task/TASK-1", str(wt), "main")
            workspace = {"branch": "task/TASK-1", "worktree": ".worktrees/TASK-1"}
        with task_state.planning_mutation(self.repo, "test") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1")["workspace"] = workspace
            task_state.save_state(self.repo, state, state["revision"])
        task_dir = self.repo / ".planning/tasks/TASK-1"

        def approve(*gates):
            for gate in gates:
                task_state.cmd_approval(self.ns(
                    task_id="TASK-1", gate=gate, decision="approved",
                    by="test", note=None))

        def transition(step, force=False):
            task_state.cmd_transition(self.ns(
                task_id="TASK-1", to=step, status=None, result=None, force=force))

        approve("scope")
        transition("discuss")
        (task_dir / "spec.md").write_text("# Spec\n")
        approve("design", "spec")
        transition("plan")
        (task_dir / "plan.md").write_text("# Plan\n")
        # preset=full requires a fresh plan-review record before the `plan` gate
        # (TASK-184); simulate the machine-recorded PASS a real reviewer dispatch
        # would leave, since this helper drives ship-gate mechanics unrelated to
        # the review feature itself.
        task_state.cmd_plan_review(self.ns(
            task_id="TASK-1", action="record", status="PASS", by="test",
            findings=0, note=None))
        approve("plan")
        transition("ready")
        approve("beforeExecute")
        task_state.cmd_lease(self.ns(
            task_id="TASK-1", action="acquire", holder="s", host="h",
            ttl=300, force=False))
        transition("executing")
        transition("review")
        make_shippable(self.repo, "TASK-1")
        transition("ship")
        return "TASK-1"

    def write_rules(self, rules):
        authorized = []
        for original in rules:
            rule = dict(original)
            kind, _handler = task_state.resolve_effect(
                self.repo, task_state.rule_effect(rule))
            if kind == "project":
                rule["standingAuthorization"] = (
                    task_state.project_effect_authorization_record(
                        self.repo, rule, by="test"))
            authorized.append(rule)
        task_state.save_policy_rules(self.repo, authorized)

    def make_effect(self, name, body):
        effects = self.repo / ".planning" / "effects"
        effects.mkdir(parents=True, exist_ok=True)
        (effects / f"{name}.py").write_text(body, encoding="utf-8")

    def ship(
        self, outcome, pr_ref=None, provider_merged_sha=None,
        provider_pr_ref=None, provider_state=None, provider_head_sha=None,
        authoritative_record=None,
    ):
        args = self.ns(
            task_id="TASK-1", outcome=outcome, pr_ref=pr_ref,
            provider_merged_sha=provider_merged_sha,
            provider_pr_ref=provider_pr_ref, provider_state=provider_state,
            provider_head_sha=provider_head_sha)
        requested_ref = pr_ref or provider_pr_ref
        requested_id = None
        if isinstance(requested_ref, str):
            if requested_ref.startswith("https://"):
                requested_id = requested_ref.rstrip("/").rsplit("/", 1)[-1]
            else:
                requested_id = requested_ref.lstrip("!#")
        canonical_ref = (
            requested_ref
            if isinstance(requested_ref, str) and requested_ref.startswith("https://")
            else (
                f"https://github.com/acme/project/pull/{requested_id}"
                if requested_id is not None else None))
        if authoritative_record is None and outcome == "open-pr":
            authoritative_record = {
                "prRef": canonical_ref,
                "provider": "github",
                "providerId": int(str(requested_id)),
                "providerRepo": "acme/project",
                "providerUrl": canonical_ref,
                "state": "OPEN",
                "mergedSha": None,
                "headSha": self.final_task_head(),
                "targetBranch": "main",
            }
        if authoritative_record is None and outcome == "pr-merged" \
                and provider_pr_ref is not None:
            authoritative_record = {
                "prRef": canonical_ref,
                "provider": "github",
                "providerId": int(str(requested_id)),
                "providerRepo": "acme/project",
                "providerUrl": canonical_ref,
                "state": provider_state,
                "mergedSha": provider_merged_sha,
                "headSha": provider_head_sha,
                "targetBranch": "main",
            }
        if authoritative_record is None:
            task_state.cmd_ship(args)
            return
        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=authoritative_record):
            task_state.cmd_ship(args)

    def propose_for_create_mr(self, changed=None, ship_level=None,
                              effect_decisions=None, authorized_base_sha=None,
                              remote=None, target_branch=None, pr_ref=None):
        """Get the proposal through the same command production calls.

        The fingerprint binds a context this test cannot see the shape of, and
        that shape grows: TASK-153 added `taskType` to it, every production
        caller was threaded, and the copy of that call which used to live inline
        in `create_mr` was not — so 41 tests here started failing with
        `proposal-fingerprint-mismatch` while shipping itself stayed correct.

        Routing through `cmd_policy_propose` makes the fingerprint agree with
        `cmd_ship_create_mr` **by construction** rather than by two call sites
        being kept in sync by hand. Pass `remote`/`target_branch` straight
        through so both commands default them identically.

        `pr_ref` is the one thing that command cannot express: `cmd_ship_create_mr`
        takes an explicit `--pr-ref` self-merge override, while
        `cmd_policy_propose` only ever reads `task["prRef"]` from the record. For
        that case alone we keep the internal call — threading every context field
        production threads, `taskType` included. See the note in this task's
        summary: the asymmetry is an engine gap, not something to paper over here.
        """
        if pr_ref is None:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                task_state.cmd_policy_propose(self.ns(
                    when="ship.step.before:create-mr", changed=changed,
                    ship_level=ship_level, effect_decisions=effect_decisions,
                    task_id="TASK-1", ship_choice="create-mr",
                    authorized_base_sha=authorized_base_sha, remote=remote,
                    target_branch=target_branch, json=True))
            return json.loads(out.getvalue())

        task = self.state()["tasks"][0]
        workspace = task_state.require_valid_task_workspace(self.repo, task)
        effect_repo = pathlib.Path(workspace["worktree"])
        canonical_level = task_state.canonical_ship_level(
            ship_level, default="L3")
        engine_changed = task_state.changed_files_between(
            effect_repo, authorized_base_sha, workspace["headSha"],
            remote=remote, target_branch=target_branch)
        supplied = (
            json.loads(effect_decisions)
            if isinstance(effect_decisions, str) else effect_decisions)
        proposal = task_state.propose_policy_rules(
            self.repo, task_state.current_rules(self.repo),
            "ship.step.before:create-mr",
            engine_changed, canonical_level, supplied,
            effect_repo=effect_repo, task_type=task.get("type"))
        return task_state.bind_ship_authorization_proposal(
            proposal,
            task_id="TASK-1",
            final_task_head_sha=workspace["headSha"],
            remote=remote,
            target_branch=target_branch,
            authorized_base_sha=authorized_base_sha,
            changed_files=engine_changed,
            ship_level=canonical_level,
            remote_identity=task_state.canonical_remote_identity(
                self.repo, remote))

    def create_mr(
        self, decision=None, json_out=False, changed=None, ship_level=None,
        effect_decisions=None, authorized_base_sha=None, remote=None,
        target_branch=None, proposal_fingerprint=None,
        prepare_gate=True, prepare_proposal=True, pr_ref=None,
    ):
        canonical_level = task_state.canonical_ship_level(
            ship_level, default="L3")
        if prepare_gate and authorized_base_sha is None:
            configured = subprocess.run(
                ["git", "-C", str(self.repo), "remote", "get-url", "origin"],
                text=True, capture_output=True)
            if configured.returncode != 0:
                self.configure_remote()
            remote = remote or "origin"
            target_branch = target_branch or "main"
            authorized_base_sha = task_state.remote_target_sha(
                self.repo, remote, target_branch)
        if prepare_proposal and proposal_fingerprint is None:
            supplied = (
                json.loads(effect_decisions)
                if isinstance(effect_decisions, str) else effect_decisions)
            if decision is not None and supplied is None:
                initial = self.propose_for_create_mr(
                    changed=changed, ship_level=ship_level,
                    authorized_base_sha=authorized_base_sha,
                    remote=remote, target_branch=target_branch, pr_ref=pr_ref)
                matching = initial["proposalSnapshot"]["rules"]
                if len(matching) == 1:
                    supplied = {
                        matching[0]["id"]: (
                            json.loads(decision)
                            if isinstance(decision, str) else decision),
                    }
            proposal = self.propose_for_create_mr(
                changed=changed, ship_level=ship_level,
                effect_decisions=(
                    json.dumps(supplied) if supplied is not None else None),
                authorized_base_sha=authorized_base_sha,
                remote=remote, target_branch=target_branch, pr_ref=pr_ref)
            proposal_fingerprint = proposal["proposalFingerprint"]
            if supplied is None and proposal.get("effectDecisions"):
                effect_decisions = json.dumps(proposal["effectDecisions"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_ship_create_mr(self.ns(
                task_id="TASK-1", ship_level=ship_level, changed=changed,
                decision=decision, effect_decisions=effect_decisions,
                authorized_base_sha=authorized_base_sha, remote=remote,
                target_branch=target_branch,
                proposal_fingerprint=proposal_fingerprint, json=json_out,
                pr_ref=pr_ref))
        return out.getvalue().strip()

    def propose(self, changed=None, ship_level="L3", effect_decisions=None,
                authorized_base_sha=None):
        self.assertTrue(
            hasattr(task_state, "cmd_policy_propose"),
            "engine must expose a read-only ship-effect proposal command")
        configured = subprocess.run(
            ["git", "-C", str(self.repo), "remote", "get-url", "origin"],
            text=True, capture_output=True)
        if configured.returncode != 0:
            self.configure_remote()
        if authorized_base_sha is None:
            authorized_base_sha = task_state.remote_target_sha(
                self.repo, "origin", "main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_policy_propose(self.ns(
                when="ship.step.before:create-mr", changed=changed,
                ship_level=ship_level, effect_decisions=effect_decisions,
                task_id="TASK-1", ship_choice="create-mr",
                authorized_base_sha=authorized_base_sha, remote="origin",
                target_branch="main",
                json=True))
        return json.loads(out.getvalue())

    def validate_target(self):
        self.assertTrue(
            hasattr(task_state, "cmd_ship_validate_target"),
            "engine must expose a read-only pre-create/pre-merge target validator")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_ship_validate_target(self.ns(
                task_id="TASK-1", authorized_base_sha=None, remote=None,
                target_branch=None, json=True))
        return json.loads(out.getvalue())

    def configure_remote(self):
        remote_temp = tempfile.TemporaryDirectory()
        self.addCleanup(remote_temp.cleanup)
        remote = pathlib.Path(remote_temp.name) / "remote.git"
        subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "-q", "-u", "origin", "main")
        return remote, self.git("rev-parse", "main").stdout.strip()

    def advance_remote(self, remote):
        clone_temp = tempfile.TemporaryDirectory()
        self.addCleanup(clone_temp.cleanup)
        clone = pathlib.Path(clone_temp.name) / "clone"
        subprocess.run(
            ["git", "clone", "-q", "--branch", "main", str(remote), str(clone)],
            check=True)
        subprocess.run(
            ["git", "-C", str(clone), "config", "user.email", "remote@test"],
            check=True)
        subprocess.run(
            ["git", "-C", str(clone), "config", "user.name", "remote"],
            check=True)
        (clone / "remote.txt").write_text(
            f"{uuid.uuid4().hex}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(clone), "add", "remote.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(clone), "commit", "-q", "-m", "advance remote"],
            check=True)
        subprocess.run(["git", "-C", str(clone), "push", "-q", "origin", "main"],
                       check=True)
        return subprocess.run(
            ["git", "-C", str(clone), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True).stdout.strip()

    def commit_task_change_and_refresh_ship_evidence(self):
        worktree = self.repo / ".worktrees" / "TASK-1"
        (worktree / "task-change.txt").write_text(
            "task result\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(worktree), "add", "task-change.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(worktree), "commit", "-q", "-m", "task result"],
            check=True)
        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="review", status=None, result=None,
            force=False))
        make_shippable(self.repo, "TASK-1")
        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="ship", status=None, result=None,
            force=False))
        return self.final_task_head()

    def restamp_evidence_at_current_base(self):
        # Real recovery path: ship -> review, re-record evidence + readiness, -> ship.
        for step in ("review",):
            task_state.cmd_transition(self.ns(
                task_id="TASK-1", to=step, status=None, result=None, force=False))
        make_shippable(self.repo, "TASK-1")
        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="ship", status=None, result=None, force=False))

    def final_task_head(self):
        task = self.state()["tasks"][0]
        return task_state.task_branch_head(self.repo, task)

    def test_parser_keeps_legacy_ship_outcome_form(self):
        ns = task_state.parser().parse_args(["ship", "TASK-1", "--outcome", "keep"])
        self.assertEqual(ns.func, task_state.cmd_ship_route)
        self.assertEqual(ns.ship_args, ["TASK-1"])
        self.assertEqual(ns.outcome, "keep")

    def test_parser_accepts_create_mr_gate_form(self):
        try:
            ns = task_state.parser().parse_args([
                "ship", "create-mr", "TASK-1", "--ship-level", "L3",
                "--changed", "a.py,b.py",
                "--effect-decisions", '{"bump":{"segment":"minor"}}',
                "--proposal-fingerprint", "sha256:" + "b" * 64,
                "--authorized-base-sha", "a" * 40,
                "--remote", "origin", "--target-branch", "main", "--json"])
        except SystemExit:
            self.fail("ship parser must carry proposal and remote-base fields")
        self.assertEqual(ns.func, task_state.cmd_ship_route)
        self.assertEqual(ns.ship_args, ["create-mr", "TASK-1"])
        self.assertEqual(ns.ship_level, "L3")
        self.assertEqual(ns.changed, "a.py,b.py")
        self.assertEqual(ns.proposal_fingerprint, "sha256:" + "b" * 64)
        self.assertEqual(ns.authorized_base_sha, "a" * 40)
        self.assertEqual(ns.target_branch, "main")
        self.assertTrue(ns.json)

    def test_parser_accepts_provider_merged_sha_outcome_proof(self):
        try:
            ns = task_state.parser().parse_args([
                "ship", "TASK-1", "--outcome", "pr-merged",
                "--provider-pr-ref", "!1",
                "--provider-state", "merged",
                "--provider-merged-sha", "c" * 40,
                "--provider-head-sha", "d" * 40,
            ])
        except SystemExit:
            self.fail("ship parser must carry provider merge outcome evidence")
        self.assertEqual(ns.provider_pr_ref, "!1")
        self.assertEqual(ns.provider_state, "merged")
        self.assertEqual(ns.provider_merged_sha, "c" * 40)
        self.assertEqual(ns.provider_head_sha, "d" * 40)

    # --- Phase 1: cmd_ship fail-closed without marker -----------------------
    def test_open_pr_fails_without_ship_gate_marker(self):
        self.drive_to_ship()
        with self.assertRaises(SystemExit):
            self.ship("open-pr", pr_ref="!1")

    def test_pr_merged_fails_without_ship_gate_marker(self):
        self.drive_to_ship()
        # Open the PR through the gate, then drop the marker to simulate a host that
        # never ran create-mr: pr-merged must refuse to advance to done.
        self.create_mr()
        self.ship("open-pr", pr_ref="!1")
        with task_state.planning_mutation(self.repo, "test") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1").pop("shipGate", None)
            task_state.save_state(self.repo, state, state["revision"])
        with self.assertRaises(SystemExit):
            self.ship("pr-merged")

    def test_open_pr_succeeds_after_marker(self):
        self.drive_to_ship()
        self.create_mr()
        self.ship("open-pr", pr_ref="1")
        self.assertEqual(
            self.state()["tasks"][0]["prRef"],
            "https://github.com/acme/project/pull/1")

    def test_open_pr_records_provider_identity_before_any_merge_attempt(self):
        self.drive_to_ship()
        self.create_mr()

        self.ship("open-pr", pr_ref="1")

        task = self.state()["tasks"][0]
        marker = task["shipGate"]
        self.assertEqual(
            task["prRef"], "https://github.com/acme/project/pull/1")
        self.assertEqual(marker["prRef"], task["prRef"])
        self.assertEqual(marker["providerRepo"], "acme/project")
        self.assertEqual(marker["providerId"], 1)
        self.assertEqual(marker["finalTaskHeadSha"], self.final_task_head())
        self.assertEqual(task["step"], "ship")

    def test_open_pr_rejects_provider_target_branch_mismatch(self):
        self.drive_to_ship()
        self.create_mr()
        head = self.final_task_head()

        with self.assertRaises(SystemExit) as raised:
            self.ship(
                "open-pr",
                pr_ref="1",
                authoritative_record={
                    "prRef": "https://github.com/acme/project/pull/1",
                    "provider": "github",
                    "providerId": 1,
                    "providerRepo": "acme/project",
                    "providerUrl": "https://github.com/acme/project/pull/1",
                    "state": "OPEN",
                    "mergedSha": None,
                    "headSha": head,
                    "targetBranch": "release",
                },
            )

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("prRef"))

    def test_keep_and_discard_do_not_require_marker(self):
        self.drive_to_ship()
        self.ship("keep")  # must not raise
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def ship_no_code(self, reason="planning-only work", by=None, context=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            task_state.cmd_ship(self.ns(
                task_id="TASK-1", outcome="no-code", reason=reason, pr_ref=None,
                by=by, context=context))
        return buf.getvalue()

    def test_keep_reports_that_task_stays_open(self):
        # TASK-259: keep used to print nothing and read as "finished".
        self.drive_to_ship()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            task_state.cmd_ship(self.ns(task_id="TASK-1", outcome="keep", pr_ref=None))
        payload = json.loads(buf.getvalue().strip().splitlines()[-1])
        self.assertEqual(payload["outcome"], "keep")
        self.assertFalse(payload["terminal"])
        self.assertEqual(payload["step"], "ship")

    def test_no_code_completes_task_without_code_change(self):
        self.drive_to_ship()
        payload = json.loads(self.ship_no_code().strip().splitlines()[-1])
        self.assertTrue(payload["terminal"])
        task = self.state()["tasks"][0]
        self.assertEqual(
            (task["status"], task["step"], task["result"]),
            ("completed", "done", "no-code-change"))
        self.assertEqual(task["noCodeProof"]["reason"], "planning-only work")

    def test_no_code_requires_reason(self):
        self.drive_to_ship()
        with self.assertRaises(SystemExit):
            self.ship_no_code(reason="  ")
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_no_code_refuses_dirty_inline_tree(self):
        self.drive_to_ship()
        with task_state.planning_mutation(self.repo, "test") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1")["workspace"] = {
                "branch": "task/TASK-1", "executionScope": "default-branch"}
            task_state.save_state(self.repo, state, state["revision"])
        (self.repo / "base.txt").write_text("edited")
        with self.assertRaises(SystemExit):
            self.ship_no_code()
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def set_workspace(self, workspace):
        with task_state.planning_mutation(self.repo, "test") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1")["workspace"] = workspace
            task_state.save_state(self.repo, state, state["revision"])

    def test_no_code_refuses_dirty_primary_checkout(self):
        self.drive_to_ship()
        self.set_workspace({"branch": "main", "executionScope": "primary"})
        (self.repo / "base.txt").write_text("edited")
        with self.assertRaises(SystemExit):
            self.ship_no_code()
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_no_code_refuses_unresolvable_branch_outside_inline(self):
        self.drive_to_ship()
        self.set_workspace({"branch": "task/gone", "executionScope": "primary"})
        with self.assertRaises(SystemExit):
            self.ship_no_code()
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_no_code_refuses_task_with_create_mr_gate(self):
        self.drive_to_ship()
        with task_state.planning_mutation(self.repo, "test") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1")["prRef"] = "https://example.com/pr/1"
            task_state.save_state(self.repo, state, state["revision"])
        with self.assertRaises(SystemExit):
            self.ship_no_code()
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_no_code_refuses_unmerged_task_branch_commits(self):
        self.drive_to_ship(separate_worktree=True)
        wt = self.repo / ".worktrees" / "TASK-1"
        (wt / "feature.txt").write_text("code")
        subprocess.run(["git", "-C", str(wt), "add", "feature.txt"], check=True)
        subprocess.run(["git", "-C", str(wt), "commit", "-q", "-m", "code"], check=True)
        with self.assertRaises(SystemExit):
            self.ship_no_code()
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    # --- TASK-556: no-code close from any pre-ship step ---------------------
    def create_draft_task(self):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_create(self.ns(
                title="Research", type="feature", preset="full", priority="normal",
                depends_on=None, file_scope=None, owner=None, assignee=None,
                labels=None, external_ref=None, severity=None, due_at=None,
                operation_id=f"op-{uuid.uuid4().hex}"))

    def drive_to_review(self, separate_worktree=False):
        self.drive_to_ship(separate_worktree=separate_worktree)
        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="review", status=None, result=None, force=False))

    def assert_no_code_closed(self, from_step):
        task = self.state()["tasks"][0]
        self.assertEqual(
            (task["status"], task["step"], task["result"]),
            ("completed", "done", "no-code-change"))
        self.assertEqual(task["noCodeProof"]["reason"], "x")
        self.assertEqual(task["noCodeProof"]["closedFromStep"], from_step)

    def refusal(self, **kwargs):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            self.ship_no_code(reason="x", **kwargs)
        return err.getvalue()

    def test_no_code_closes_from_draft_with_user_approval(self):
        self.create_draft_task()
        self.ship_no_code(reason="x", by="user")
        self.assert_no_code_closed("draft")

    def test_no_code_closes_from_review_with_user_approval(self):
        self.drive_to_review()
        self.ship_no_code(reason="x", by="user")
        self.assert_no_code_closed("review")

    def test_no_code_from_draft_without_user_approval_is_refused(self):
        self.create_draft_task()
        message = self.refusal()
        self.assertIn("step=draft", message)
        self.assertIn("--by user", message)
        self.assertEqual(self.state()["tasks"][0]["step"], "draft")

    def test_no_code_from_review_refuses_commits_on_task_branch(self):
        self.drive_to_review(separate_worktree=True)
        wt = self.repo / ".worktrees" / "TASK-1"
        (wt / "feature.txt").write_text("code")
        subprocess.run(["git", "-C", str(wt), "add", "feature.txt"], check=True)
        subprocess.run(["git", "-C", str(wt), "commit", "-q", "-m", "code"], check=True)
        message = self.refusal(by="user")
        self.assertIn("step=review", message)
        self.assertIn("commits found", message)
        self.assertEqual(self.state()["tasks"][0]["step"], "review")

    def test_no_code_refuses_live_lease_of_another_holder(self):
        self.drive_to_review()
        message = self.refusal(by="user", context="someone-else")
        self.assertIn("step=review", message)
        self.assertIn("'s'", message)
        self.assertEqual(self.state()["tasks"][0]["step"], "review")
        # The holder itself may close it.
        self.ship_no_code(reason="x", by="user", context="s")
        self.assert_no_code_closed("review")

    def test_no_code_from_ship_keeps_recording_no_extra_fields(self):
        self.drive_to_ship()
        self.ship_no_code(reason="x")
        task = self.state()["tasks"][0]
        self.assertEqual(task["result"], "no-code-change")
        self.assertNotIn("closedFromStep", task["noCodeProof"])

    # --- Phase 2: ship create-mr branches -----------------------------------
    def test_create_mr_writes_marker_with_no_rule(self):
        self.drive_to_ship()
        self.create_mr()
        marker = self.state()["tasks"][0]["shipGate"]
        self.assertEqual(marker["event"], "ship.step.before:create-mr")
        self.assertFalse(marker["bumpApplied"])
        self.assertIsNone(marker["segment"])
        self.assertTrue(marker["firedAt"])

    def test_create_mr_omitted_level_cannot_bypass_external_target_gate(self):
        self.drive_to_ship()

        with self.assertRaises(SystemExit) as raised:
            self.create_mr(
                ship_level=None, prepare_gate=False,
                prepare_proposal=False)

        self.assertEqual(raised.exception.code, 2)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_mixed_case_level_still_checks_remote_target(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.advance_remote(remote)

        with self.assertRaises(SystemExit) as raised:
            self.create_mr(
                ship_level="l3", authorized_base_sha=authorized_base,
                remote="origin", target_branch="main")

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_stores_canonical_external_gate_marker(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()

        self.create_mr(
            ship_level="l3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")

        marker = self.state()["tasks"][0]["shipGate"]
        self.assertIn("gateKind", marker)
        self.assertEqual(marker["gateKind"], "external-mr")
        self.assertEqual(marker["shipLevel"], "L3")
        self.assertTrue(marker["externalTargetValidated"])

    def test_create_mr_fails_closed_when_stale(self):
        task_id = self.drive_to_ship()
        # Advance the task branch with real code after evidence -> stale.
        (self.repo / "newcode.py").write_text("x = 1\n")
        self.git("add", "newcode.py"); self.git("commit", "-q", "-m", "code")
        with self.assertRaises(SystemExit) as cm:
            self.create_mr()
        self.assertEqual(cm.exception.code, 3)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_invalid_workspace_does_not_persist_inferred_scope(self):
        self.drive_to_ship()
        with task_state.planning_mutation(self.repo, "legacy invalid workspace") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            workspace = task_state.get_task(state, "TASK-1")["workspace"]
            workspace.pop("executionScope", None)
            workspace.pop("worktree", None)
            task_state.save_state(self.repo, state, state["revision"])
        before = self.state()["revision"]
        with self.assertRaises(SystemExit) as cm:
            self.create_mr()
        self.assertEqual(cm.exception.code, 3)
        state = self.state()
        self.assertEqual(state["revision"], before)
        self.assertNotIn("executionScope", state["tasks"][0]["workspace"])

    def test_create_mr_block_rule_aborts_no_marker(self):
        self.drive_to_ship()
        self.make_effect("blocker", BLOCK_EFFECT)
        self.write_rules([{"id": "b", "when": "ship.step.before:create-mr",
                           "effect": "blocker", "reason": "x"}])
        with self.assertRaises(SystemExit) as cm:
            self.create_mr()
        self.assertEqual(cm.exception.code, 2)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_warn_needs_segment_decision(self):
        self.drive_to_ship()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        _remote, authorized_base = self.configure_remote()
        # Same reason as propose_for_create_mr's docstring: build the fingerprint
        # through the real proposer, never from a copy of its internals. This test
        # needs a VALID fingerprint so create-mr gets past that check and reaches
        # the needs-decision path it actually asserts on — a stale fingerprint
        # exits 4 too, from a different branch, and the assertion below would then
        # be checking the wrong rejection.
        proposal = self.propose_for_create_mr(
            authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as cm:
                task_state.cmd_ship_create_mr(self.ns(
                    task_id="TASK-1", ship_level=None, changed=None,
                    decision=None, effect_decisions=None,
                    proposal_fingerprint=proposal["proposalFingerprint"],
                    authorized_base_sha=authorized_base, remote="origin",
                    target_branch="main", json=False))
        self.assertEqual(cm.exception.code, 4)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "needs-decision")
        self.assertEqual(payload["proposedSegments"][0]["proposedSegment"], "minor")
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_stale_readiness_rejects_before_release_effect(self):
        self.drive_to_ship()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        (self.repo / "after-review.txt").write_text("new commit\n")
        self.git("add", "after-review.txt")
        self.git("commit", "-q", "-m", "make readiness stale")
        _remote, authorized_base = self.configure_remote()
        proposal = self.propose_for_create_mr(
            authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")

        with self.assertRaises(SystemExit) as cm:
            self.create_mr(
                effect_decisions=json.dumps(proposal["effectDecisions"]),
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main", proposal_fingerprint=
                proposal["proposalFingerprint"], prepare_gate=False,
                prepare_proposal=False)

        self.assertEqual(cm.exception.code, 3)
        self.assertFalse((self.repo / "BUMPED.txt").exists())
        self.assertEqual(self.git("status", "--short").stdout, "")
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_ship_proposal_and_carried_decision_need_only_one_authorization(self):
        self.drive_to_ship()
        self.make_effect("bump-all", BUMP_EFFECT)
        self.write_rules([{
            "id": "bump", "when": "ship.step.before:create-mr",
            "effect": "bump-all", "reason": "x",
            "params": {"segment": "ask"},
        }])

        proposal = self.propose(changed="a.py")

        # `minor`, not `patch`: drive_to_ship creates TASK-1 with type="feature",
        # and since TASK-153 the segment comes from the task type
        # (TASK_TYPE_SEMVER_SEGMENT) instead of counting changed files. The old
        # `patch` here encoded the retired file-count heuristic — one file, under
        # the threshold. What this test proves is unchanged: one authorization
        # carries the decision through.
        self.assertEqual(
            proposal["effectDecisions"], {"bump": {"segment": "minor"}})
        self.assertFalse((self.repo / ".worktrees/TASK-1/BUMPED.txt").exists())
        self.create_mr(
            changed="a.py",
            effect_decisions=json.dumps(proposal["effectDecisions"]))
        marker = self.state()["tasks"][0]["shipGate"]
        # Compare against the proposal rather than a literal: what this test is
        # about is that the decision travels unchanged on one authorization. A
        # hard-coded segment here only re-encodes whatever rule currently picks it,
        # and goes stale the next time that rule changes — which is exactly how it
        # broke.
        self.assertEqual(
            marker["effectDecisions"], proposal["effectDecisions"])
        self.assertTrue((self.repo / ".worktrees/TASK-1/BUMPED.txt").exists())

    def test_proposal_fingerprint_agrees_across_propose_and_create_mr(self):
        """Guard the drift class that broke 41 tests in this file.

        The fingerprint binds a context whose shape grows over time. When TASK-153
        added `taskType` to it, every production caller was threaded and the test
        helper's private copy of that call was not, so `create-mr` rejected a
        fingerprint the tests had just computed.

        This asserts the two sides agree without naming a single field, so it keeps
        working for whatever gets added next. It is deliberately not a test of
        `taskType`: a test that names today's field only guards today's mistake.
        """
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.make_effect("bump-all", BUMP_EFFECT)
        self.write_rules([{
            "id": "bump", "when": "ship.step.before:create-mr",
            "effect": "bump-all", "reason": "x",
            "params": {"segment": "patch"},
        }])

        via_command = self.propose_for_create_mr(
            authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")

        task = self.state()["tasks"][0]
        workspace = task_state.require_valid_task_workspace(self.repo, task)
        effect_repo = pathlib.Path(workspace["worktree"])
        engine_changed = task_state.changed_files_between(
            effect_repo, authorized_base, workspace["headSha"],
            remote="origin", target_branch="main")
        direct = task_state.bind_ship_authorization_proposal(
            task_state.propose_policy_rules(
                self.repo, task_state.current_rules(self.repo),
                "ship.step.before:create-mr",
                engine_changed, "L3", None,
                effect_repo=effect_repo, task_type=task.get("type")),
            task_id="TASK-1",
            final_task_head_sha=workspace["headSha"],
            remote="origin",
            target_branch="main",
            authorized_base_sha=authorized_base,
            changed_files=engine_changed,
            ship_level="L3",
            remote_identity=task_state.canonical_remote_identity(
                self.repo, "origin"))

        self.assertEqual(
            via_command["proposalFingerprint"], direct["proposalFingerprint"],
            "the proposer command and a direct engine call disagree on the "
            "fingerprint; a field was added to the effect context without being "
            "threaded through every caller")

    def test_create_mr_requires_proposal_fingerprint(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()

        with self.assertRaises(SystemExit) as raised:
            self.create_mr(
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main", proposal_fingerprint=None,
                prepare_proposal=False)

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_rejects_new_rule_after_proposal(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        proposal = self.propose(changed="a.py")
        self.assertIn("proposalFingerprint", proposal)
        self.write_rules([{
            "id": "new-release-rule",
            "when": "ship.step.before:create-mr",
            "effect": "require-files-together",
            "reason": "new rule",
            "params": {"files": ["a.py", "b.py"]},
        }])

        with self.assertRaises(SystemExit) as raised:
            self.create_mr(
                changed="a.py", effect_decisions="{}",
                proposal_fingerprint=proposal["proposalFingerprint"],
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main")

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_rejects_rule_declaration_drift_after_proposal(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.make_effect("bump-all", BUMP_EFFECT)
        self.write_rules([{
            "id": "bump", "when": "ship.step.before:create-mr",
            "effect": "bump-all", "reason": "x",
            "params": {"segment": "ask"},
        }])
        proposal = self.propose(changed="a.py")
        self.assertIn("proposalFingerprint", proposal)
        rules = task_state.current_rules(self.repo)
        rules[0]["params"] = {"segment": "auto"}
        task_state.save_policy_rules(self.repo, rules)

        with self.assertRaises(SystemExit) as raised:
            self.create_mr(
                changed="a.py",
                effect_decisions=json.dumps(proposal["effectDecisions"]),
                proposal_fingerprint=proposal["proposalFingerprint"],
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main")

        self.assertEqual(raised.exception.code, 4)
        self.assertFalse((self.repo / ".worktrees/TASK-1/BUMPED.txt").exists())
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def _bump_to_ship_commit_edge(self):
        """Drive TASK-1 through a real create-mr + real bump commit.

        Returns (worktree_path, pre_sha, generated_sha) at the exact edge where
        the caller would normally call `evidence ship-commit` next -- the same
        edge a concurrent session's effect edit lands on in TASK-152/153.
        """
        self.configure_remote()
        self.drive_to_ship()
        self.make_effect("bump-all", BUMP_EFFECT)
        self.write_rules([{
            "id": "bump", "when": "ship.step.before:create-mr",
            "effect": "bump-all", "reason": "x", "params": {"segment": "ask"},
        }])
        proposal = self.propose(changed="a.py")
        self.create_mr(
            changed="a.py", effect_decisions=json.dumps(proposal["effectDecisions"]))

        wt = self.repo / ".worktrees" / "TASK-1"
        pre = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        # A task branch realistically already has a remote-tracking ref by this
        # point (inline execution pushes checkpoint commits as work progresses) --
        # push the pre-bump state so `refs/remotes/origin/<branch>` exists and
        # `ship_commit_pushed_to_remote` has something real to compare against,
        # instead of the degenerate "no ref at all" case (which is deliberately
        # `None`/unconfirmed, not `False`/confirmed-unpushed -- see spec.md).
        task_branch = self.state()["tasks"][0]["workspace"]["branch"]
        subprocess.run(
            ["git", "-C", str(wt), "push", "-q", "origin", task_branch], check=True)
        subprocess.run(["git", "-C", str(wt), "add", "--", "BUMPED.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(wt), "commit", "-q", "-m", "chore(release): bump"],
            check=True)
        generated = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        return wt, pre, generated

    def _second_bump_after_code_fix_edge(self):
        """Build prior bump -> code fix -> pending second bump.

        The previous generated head and the new gate's effect pre-head are
        intentionally different.  This is the retry shape from TASK-201 that
        the ordinary chain check used to reject before validating the exact
        pending effect marker.
        """
        wt, first_pre, first_generated = self._bump_to_ship_commit_edge()
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(self.ns(
                task_id="TASK-1", action="ship-commit", kind=None,
                status=None, checks=None, pre=first_pre,
                generated=first_generated, json=False))

        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="review", status=None, result=None,
            force=False))

        (wt / "fix.py").write_text("legitimate task fix\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(wt), "add", "--", "fix.py"], check=True)
        subprocess.run(
            ["git", "-C", str(wt), "commit", "-q", "-m", "fix code"],
            check=True)
        code_head = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        make_shippable(self.repo, "TASK-1")
        task_state.cmd_transition(self.ns(
            task_id="TASK-1", to="ship", status=None, result=None,
            force=False))

        second_effect = BUMP_EFFECT.replace(
            'write_text(f"bumped {seg}\\n")',
            'write_text(f"bumped again {seg}\\n")')
        self.make_effect("bump-all", second_effect)
        self.write_rules([{
            "id": "bump", "when": "ship.step.before:create-mr",
            "effect": "bump-all", "reason": "x",
            "params": {"segment": "ask"},
        }])
        proposal = self.propose()
        self.create_mr(
            effect_decisions=json.dumps(proposal["effectDecisions"]))

        marker = self.state()["tasks"][0]["shipGate"]
        self.assertTrue(marker["bumpApplied"])
        self.assertEqual(marker["effectPreHeadSha"], code_head)
        subprocess.run(
            ["git", "-C", str(wt), "add", "--", "BUMPED.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(wt), "commit", "-q", "-m",
             "chore(release): second bump"], check=True)
        generated = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        return wt, first_generated, code_head, generated

    def _assert_pending_ship_commit_rejected_without_mutation(
            self, code_head, generated, expected_error=None):
        before = self.state()["tasks"][0]
        before_chain = list(before.get("shipGeneratedCommits", []))
        before_marker = dict(before["shipGate"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                task_state.cmd_evidence(self.ns(
                    task_id="TASK-1", action="ship-commit", kind=None,
                    status=None, checks=None, pre=code_head,
                    generated=generated, json=False))
        if expected_error is not None:
            self.assertIn(expected_error, err.getvalue())
        after = self.state()["tasks"][0]
        self.assertEqual(after.get("shipGeneratedCommits", []), before_chain)
        self.assertEqual(after["shipGate"], before_marker)

    def test_ship_commit_accepts_pending_effect_after_interleaved_code_fix(self):
        _wt, first_generated, code_head, generated = \
            self._second_bump_after_code_fix_edge()

        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(self.ns(
                task_id="TASK-1", action="ship-commit", kind=None,
                status=None, checks=None, pre=code_head,
                generated=generated, json=False))

        task = self.state()["tasks"][0]
        self.assertIn(
            {"preShipHeadSha": code_head, "generatedHeadSha": generated},
            task["shipGeneratedCommits"])
        self.assertTrue(task["shipGate"]["contentAuthorized"])
        self.assertEqual(task["shipGate"]["effectCommitSha"], generated)
        self.assertNotEqual(first_generated, code_head)

    def test_ship_commit_rejects_pending_pre_without_bump_applied(self):
        _wt, _first_generated, code_head, generated = \
            self._second_bump_after_code_fix_edge()
        with task_state.planning_mutation(self.repo, "disable bump marker") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1")["shipGate"]["bumpApplied"] = False
            task_state.save_state(self.repo, state, state["revision"])
        self._assert_pending_ship_commit_rejected_without_mutation(
            code_head, generated)

    def test_ship_commit_rejects_mismatched_pending_effect_pre(self):
        _wt, first_generated, code_head, generated = \
            self._second_bump_after_code_fix_edge()
        with task_state.planning_mutation(self.repo, "mismatch effect pre") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1")["shipGate"][
                "effectPreHeadSha"] = first_generated
            task_state.save_state(self.repo, state, state["revision"])
        self._assert_pending_ship_commit_rejected_without_mutation(
            code_head, generated)

    def test_ship_commit_rejects_already_authorized_pending_marker(self):
        _wt, _first_generated, code_head, generated = \
            self._second_bump_after_code_fix_edge()
        with task_state.planning_mutation(self.repo, "authorize marker early") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            task_state.get_task(state, "TASK-1")["shipGate"][
                "contentAuthorized"] = True
            task_state.save_state(self.repo, state, state["revision"])
        self._assert_pending_ship_commit_rejected_without_mutation(
            code_head, generated)

    def test_ship_commit_rejects_unrelated_code_after_pending_effect(self):
        wt, first_generated, code_head, _generated = \
            self._second_bump_after_code_fix_edge()
        subprocess.run(
            ["git", "-C", str(wt), "reset", "--hard", code_head],
            text=True, capture_output=True, check=True)
        (wt / "outside.py").write_text("not an effect output\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(wt), "add", "--", "outside.py"], check=True)
        subprocess.run(
            ["git", "-C", str(wt), "commit", "-q", "-m",
             "unrelated code"], check=True)
        unrelated = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertNotEqual(first_generated, code_head)
        self._assert_pending_ship_commit_rejected_without_mutation(
            code_head, unrelated,
            "generated ship commit paths do not match authorized effect paths")

    def test_ship_commit_effect_drift_auto_rolls_back_when_unpushed(self):
        """TASK-152/153's race, reproduced for real: another session edits the
        matched effect file between `create-mr` and `ship-commit`. Nothing of
        this task's bump commit has reached any remote yet, so the engine must
        discard it and park the task back at `review` -- no manual git surgery.
        """
        wt, pre, generated = self._bump_to_ship_commit_edge()

        # The concurrent edit: same file `create-mr` matched, different bytes.
        self.make_effect("bump-all", BUMP_EFFECT + "\n# mutated by another session\n")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                task_state.cmd_evidence(self.ns(
                    task_id="TASK-1", action="ship-commit", kind=None,
                    status=None, checks=None, pre=pre, generated=generated,
                    json=False))
        self.assertEqual(cm.exception.code, 3)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "rolled-back")
        self.assertEqual(payload["code"], "effect-drift-auto-rolled-back")
        self.assertEqual(payload["resetTo"], pre)
        self.assertEqual({d["ruleId"] for d in payload["driftedRules"]}, {"bump"})

        head_after = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertEqual(head_after, pre)
        self.assertFalse((wt / "BUMPED.txt").exists())

        task_after = self.state()["tasks"][0]
        self.assertEqual(task_after["step"], "review")
        self.assertEqual(task_after["evidence"]["verify"]["status"], "PASS")
        self.assertEqual(task_after["evidence"]["review"]["status"], "PASS")
        marker_after = task_after.get("shipGate") or {}
        self.assertNotIn("bumpApplied", marker_after)
        self.assertNotIn("contentAuthorized", marker_after)
        self.assertNotIn(
            {"preShipHeadSha": pre, "generatedHeadSha": generated},
            task_after.get("shipGeneratedCommits", []))

    def test_ship_commit_effect_drift_blocks_when_pushed(self):
        """Same drift, but the bump commit already reached the remote -- the
        engine must NOT discard a commit someone else may already see."""
        wt, pre, generated = self._bump_to_ship_commit_edge()
        task_branch = self.state()["tasks"][0]["workspace"]["branch"]
        subprocess.run(
            ["git", "-C", str(wt), "push", "-q", "origin", task_branch], check=True)

        self.make_effect("bump-all", BUMP_EFFECT + "\n# mutated by another session\n")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                task_state.cmd_evidence(self.ns(
                    task_id="TASK-1", action="ship-commit", kind=None,
                    status=None, checks=None, pre=pre, generated=generated,
                    json=False))
        self.assertEqual(cm.exception.code, 2)
        payload = json.loads(err.getvalue())
        self.assertEqual(payload["status"], "block")
        self.assertEqual(payload["code"], "effect-drift-unrecoverable")
        self.assertEqual({d["ruleId"] for d in payload["driftedRules"]}, {"bump"})
        self.assertIn("remote", payload["reason"])

        head_after = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertEqual(head_after, generated)
        task_after = self.state()["tasks"][0]
        self.assertEqual(task_after["step"], "ship")
        self.assertTrue((task_after.get("shipGate") or {}).get("bumpApplied"))

    def test_ship_commit_no_drift_unchanged(self):
        """Regression guard: an ordinary ship-commit with no concurrent effect
        edit must behave exactly as before this task's change."""
        wt, pre, generated = self._bump_to_ship_commit_edge()

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_evidence(self.ns(
                task_id="TASK-1", action="ship-commit", kind=None,
                status=None, checks=None, pre=pre, generated=generated,
                json=False))
        self.assertEqual(out.getvalue().strip(), "TASK-1")

        task_after = self.state()["tasks"][0]
        self.assertEqual(task_after["step"], "ship")
        marker = task_after["shipGate"]
        self.assertTrue(marker["contentAuthorized"])
        self.assertEqual(marker["effectCommitSha"], generated)
        self.assertIn(
            {"preShipHeadSha": pre, "generatedHeadSha": generated},
            task_after.get("shipGeneratedCommits", []))

    def test_ship_commit_pushed_to_remote_three_states(self):
        """Direct unit coverage for `ship_commit_pushed_to_remote`'s 3 return values.

        The 3 drift tests above only exercise confirmed-pushed/confirmed-unpushed
        indirectly through the full create-mr pipeline (both start from a branch
        already pushed once, so a remote-tracking ref always exists). The `None`
        case -- no local remote-tracking ref at all -- is the fail-safe default
        the whole task exists to protect, and had no direct coverage.
        """
        self.drive_to_ship()
        task = self.state()["tasks"][0]
        wt = self.repo / ".worktrees" / "TASK-1"
        marker = {"remote": "origin"}

        # No remote configured yet -> refs/remotes/origin/<branch> cannot exist
        # locally -> unconfirmable.
        head = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertIsNone(
            task_state.ship_commit_pushed_to_remote(self.repo, task, marker, head))

        # Configure the remote and push the branch at HEAD -> confirmed pushed.
        self.configure_remote()
        task_branch = task["workspace"]["branch"]
        subprocess.run(
            ["git", "-C", str(wt), "push", "-q", "origin", task_branch], check=True)
        self.assertIs(
            task_state.ship_commit_pushed_to_remote(self.repo, task, marker, head),
            True)

        # A new local commit ahead of the pushed ref -> confirmed NOT pushed.
        (wt / "extra.txt").write_text("x")
        subprocess.run(["git", "-C", str(wt), "add", "--", "extra.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(wt), "commit", "-q", "-m", "extra"], check=True)
        ahead = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertIs(
            task_state.ship_commit_pushed_to_remote(self.repo, task, marker, ahead),
            False)

        # Primary scope uses workspace.branch the same way worktree does.
        primary_task = {
            "workspace": {
                "executionScope": "primary",
                "branch": task_branch,
            },
        }
        self.assertIs(
            task_state.ship_commit_pushed_to_remote(
                self.repo, primary_task, marker, head),
            True)

    def test_create_mr_rejects_junk_decision_map_for_unresolved_effect(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.make_effect("custom-release", BUMP_EFFECT)
        self.write_rules([{
            "id": "custom", "when": "ship.step.before:create-mr",
            "effect": "custom-release", "reason": "x",
        }])
        proposal = self.propose(changed="a.py")
        self.assertIn("proposalFingerprint", proposal)

        with self.assertRaises(SystemExit) as raised:
            self.create_mr(
                changed="a.py",
                effect_decisions='{"junk":{"segment":"minor"}}',
                proposal_fingerprint=proposal["proposalFingerprint"],
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main")

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_rejects_partial_decision_map(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.make_effect("bump-all", BUMP_EFFECT)
        self.make_effect("bump-version", BUMP_EFFECT)
        self.write_rules([
            {
                "id": "all", "when": "ship.step.before:create-mr",
                "effect": "bump-all", "reason": "all",
                "params": {"segment": "ask"},
            },
            {
                "id": "one", "when": "ship.step.before:create-mr",
                "effect": "bump-version", "reason": "one",
                "params": {"segment": "ask"},
            },
        ])
        proposal = self.propose(changed="a.py")
        self.assertIn("proposalFingerprint", proposal)

        with self.assertRaises(SystemExit) as raised:
            self.create_mr(
                changed="a.py",
                effect_decisions='{"all":{"segment":"patch"}}',
                proposal_fingerprint=proposal["proposalFingerprint"],
                authorized_base_sha=authorized_base, remote="origin",
                target_branch="main")

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_ok_records_marker_with_bump(self):
        self.drive_to_ship()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        self.create_mr(decision='{"segment":"minor"}')
        marker = self.state()["tasks"][0]["shipGate"]
        self.assertTrue(marker["bumpApplied"])
        self.assertEqual(marker["segment"], "minor")
        self.assertFalse(marker["contentAuthorized"])
        self.assertEqual(marker["effectPaths"], ["BUMPED.txt"])
        self.assertIn("effectExpectedTree", marker)
        self.assertTrue((self.repo / ".worktrees/TASK-1/BUMPED.txt").exists())

    def test_create_mr_json_names_ship_commit_next_step_after_bump(self):
        # TASK-513: with pending effect content the JSON names the exact
        # evidence call, --pre filled with the pre-effect head.
        self.drive_to_ship()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        out = json.loads(self.create_mr(decision='{"segment":"minor"}', json_out=True))
        pre = self.state()["tasks"][0]["shipGate"]["effectPreHeadSha"]
        self.assertIn(f"evidence TASK-1 ship-commit --pre {pre} --generated",
                      out["nextStep"])

    def test_create_mr_json_has_no_next_step_without_bump(self):
        self.drive_to_ship()
        out = json.loads(self.create_mr(json_out=True))
        self.assertNotIn("nextStep", out)

    def test_create_mr_without_authorized_base_names_its_source(self):
        # TASK-514: the refusal says where the value comes from.
        self.drive_to_ship()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            self.create_mr(prepare_gate=False, prepare_proposal=False,
                           proposal_fingerprint="sha256:x")
        self.assertIn("--authorized-base-sha is required", err.getvalue())
        self.assertIn("git rev-parse origin/", err.getvalue())

    def test_create_mr_marker_includes_changed_expected_tree(self):
        """TASK-183: the marker must snapshot content for the FULL task diff --
        a plain range diff (changedFiles ∪ effectPaths), not a provenance-
        filtered one -- so a later `reconcile-head` can prove equivalence after
        a rebase changes every commit SHA (breaking ancestry-based provenance)
        without needing the pre-rebase head object to still be resolvable."""
        self.drive_to_ship()
        self.create_mr()
        state = self.state()
        task = state["tasks"][0]
        marker = task["shipGate"]
        self.assertIn("changedExpectedTree", marker)
        anchor_files = sorted(
            set(marker["proposalContext"]["changedFiles"])
            | set(marker["effectPaths"]))
        workspace = task_state.require_valid_task_workspace(self.repo, task)
        effect_repo = pathlib.Path(workspace["worktree"])
        expected = task_state.expected_effect_tree(effect_repo, anchor_files)
        self.assertEqual(marker["changedExpectedTree"], expected)

    def test_open_pr_requires_recorded_ship_commit_after_bump(self):
        self.drive_to_ship()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        wt = self.repo / ".worktrees/TASK-1"
        run = lambda *args: subprocess.run(
            ["git", "-C", str(wt), *args],
            text=True, capture_output=True, check=True)
        pre = run("rev-parse", "HEAD").stdout.strip()
        self.create_mr(decision='{"segment":"minor"}')
        with self.assertRaises(SystemExit):
            self.ship("open-pr", pr_ref="1")
        run("add", "--", "BUMPED.txt")
        run("commit", "-q", "-m", "bump")
        generated = run("rev-parse", "HEAD").stdout.strip()
        task_state.cmd_evidence(self.ns(
            task_id="TASK-1", action="ship-commit", kind=None, status=None,
            checks=None, pre=pre, generated=generated, json=False))
        marker = self.state()["tasks"][0]["shipGate"]
        self.assertTrue(marker["contentAuthorized"])
        self.assertEqual(marker["finalTaskHeadSha"], generated)
        self.assertNotEqual(
            marker["proposalFingerprint"],
            marker["preEffectProposalFingerprint"])
        self.ship("open-pr", pr_ref="1")
        self.assertEqual(
            self.state()["tasks"][0]["prRef"],
            "https://github.com/acme/project/pull/1")

    def test_create_mr_blocks_preexisting_dirty_content_before_effect_runs(self):
        self.drive_to_ship()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        wt = self.repo / ".worktrees/TASK-1"
        (wt / "unrelated.txt").write_text("pre-existing\n", encoding="utf-8")

        with self.assertRaises(SystemExit) as raised:
            self.create_mr(decision='{"segment":"minor"}')

        self.assertEqual(raised.exception.code, 2)
        self.assertFalse((wt / "BUMPED.txt").exists())
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_blocks_effect_report_that_omits_actual_dirty_path(self):
        self.drive_to_ship()
        self.make_effect(
            "lying-effect",
            "import json,pathlib,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "pathlib.Path(ctx['repoRoot'],'ACTUAL.txt').write_text('changed\\n')\n"
            "print(json.dumps({'status':'ok','message':'changed',"
            "'appliedChanges':['DECLARED.txt']}))\n")
        self.write_rules([{
            "id": "bump", "when": "ship.step.before:create-mr",
            "effect": "lying-effect", "reason": "x",
        }])

        with self.assertRaises(SystemExit) as raised:
            self.create_mr()

        self.assertEqual(raised.exception.code, 2)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_ship_commit_rejects_broad_stage_that_includes_unexpected_file(self):
        self.drive_to_ship()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        wt = self.repo / ".worktrees/TASK-1"
        run = lambda *args: subprocess.run(
            ["git", "-C", str(wt), *args],
            text=True, capture_output=True, check=True)
        pre = run("rev-parse", "HEAD").stdout.strip()
        self.create_mr(decision='{"segment":"minor"}')
        (wt / "UNEXPECTED.txt").write_text("not authorized\n", encoding="utf-8")
        run("add", "-A")
        run("commit", "-q", "-m", "unsafe broad stage")
        generated = run("rev-parse", "HEAD").stdout.strip()

        with self.assertRaises(SystemExit):
            task_state.cmd_evidence(self.ns(
                task_id="TASK-1", action="ship-commit", kind=None,
                status=None, checks=None, pre=pre, generated=generated,
                json=False))

        marker = self.state()["tasks"][0]["shipGate"]
        self.assertFalse(marker["contentAuthorized"])
        self.assertEqual(marker["finalTaskHeadSha"], pre)

    def test_create_mr_applies_bump_in_task_worktree_not_control_repo(self):
        self.drive_to_ship(separate_worktree=True)
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "bumper", "reason": "x"}])
        self.create_mr(decision='{"segment":"minor"}')
        self.assertFalse((self.repo / "BUMPED.txt").exists())
        self.assertTrue((self.repo / ".worktrees/TASK-1/BUMPED.txt").exists())

    def test_create_mr_fingerprint_binds_task_worktree_repo_root_match(self):
        self.drive_to_ship(separate_worktree=True)
        worktree = (self.repo / ".worktrees/TASK-1").resolve()
        self.make_effect(
            "context-probe",
            "import json,sys\n"
            "ctx=json.load(sys.stdin)\n"
            "print(json.dumps({'status':'ok','message':ctx['repoRoot']}))\n")
        self.write_rules([{
            "id": "worktree-context",
            "when": "ship.step.before:create-mr",
            "effect": "context-probe",
            "reason": "bind task worktree",
            "match": {"repoRoot": str(worktree)},
        }])

        self.create_mr(changed="forged.py,forged.py")

        marker = self.state()["tasks"][0]["shipGate"]
        self.assertIn("proposalContext", marker)
        self.assertEqual(marker["proposalContext"]["repoRoot"], str(worktree))
        self.assertEqual(marker["proposalContext"]["changedFiles"], [])

    def test_policy_propose_cli_binds_engine_ship_envelope_and_ignores_changed_argument(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        task = self.state()["tasks"][0]
        final_head = self.final_task_head()
        result = subprocess.run(
            [
                sys.executable, str(SCRIPT), "--repo", str(self.repo),
                "policy", "propose",
                "--when", "ship.step.before:create-mr",
                "--task-id", "TASK-1",
                "--ship-choice", "create-mr",
                "--ship-level", "L3",
                "--changed", "forged.py",
                "--authorized-base-sha", authorized_base,
                "--remote", "origin",
                "--target-branch", "main",
                "--json",
            ],
            text=True, capture_output=True)

        self.assertEqual(result.returncode, 0, result.stderr)
        proposal = json.loads(result.stdout)
        envelope = proposal["authorizationEnvelope"]
        self.assertEqual(envelope["taskId"], "TASK-1")
        self.assertEqual(envelope["finalTaskHeadSha"], final_head)
        self.assertEqual(envelope["remote"], "origin")
        self.assertEqual(
            envelope["remoteIdentity"],
            task_state.canonical_remote_identity(self.repo, "origin"))
        self.assertEqual(envelope["schemaVersion"], 2)
        self.assertEqual(envelope["targetBranch"], "main")
        self.assertEqual(envelope["authorizedBaseSha"], authorized_base)
        self.assertEqual(envelope["changedFiles"], [])
        self.assertEqual(envelope["shipLevel"], "L3")
        self.assertEqual(envelope["shipChoice"], "create-mr")
        self.assertEqual(
            envelope["policySnapshot"], proposal["proposalSnapshot"])
        self.assertEqual(
            proposal["proposalFingerprint"],
            task_state.policy_proposal_fingerprint(envelope))

    def test_create_mr_rejects_envelope_fingerprint_replayed_for_other_context(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        task = self.state()["tasks"][0]
        workspace = task_state.require_valid_task_workspace(self.repo, task)
        effect_repo = pathlib.Path(workspace["worktree"])
        changed = task_state.changed_files_between(
            effect_repo, authorized_base, workspace["headSha"])
        proposal = task_state.propose_policy_rules(
            self.repo, task_state.current_rules(self.repo),
            "ship.step.before:create-mr", changed, "L3",
            effect_repo=effect_repo)
        canonical = {
            "task_id": "TASK-1",
            "final_task_head_sha": workspace["headSha"],
            "remote": "origin",
            "target_branch": "main",
            "authorized_base_sha": authorized_base,
            "changed_files": changed,
            "ship_level": "L3",
            "ship_choice": "create-mr",
            "policy_snapshot": proposal["proposalSnapshot"],
            "remote_identity": task_state.canonical_remote_identity(
                self.repo, "origin"),
        }
        mutations = {
            "task": {"task_id": "TASK-99"},
            "target": {"target_branch": "release"},
            "base": {"authorized_base_sha": "a" * 40},
            "head": {"final_task_head_sha": "b" * 40},
        }

        for field, override in mutations.items():
            with self.subTest(field=field):
                replayed = task_state.ship_authorization_envelope(
                    **{**canonical, **override})
                with self.assertRaises(SystemExit) as raised:
                    self.create_mr(
                        authorized_base_sha=authorized_base,
                        remote="origin", target_branch="main",
                        proposal_fingerprint=(
                            task_state.policy_proposal_fingerprint(replayed)),
                        prepare_proposal=False)
                self.assertEqual(raised.exception.code, 4)

    def test_create_mr_blocks_when_bump_reports_no_diff(self):
        self.drive_to_ship()
        self.make_effect("noop-bumper", NOOP_BUMP_EFFECT)
        self.write_rules([{"id": "bump", "when": "ship.step.before:create-mr",
                           "effect": "noop-bumper", "reason": "x"}])
        with self.assertRaises(SystemExit) as cm:
            self.create_mr(decision='{"segment":"minor"}')
        self.assertEqual(cm.exception.code, 2)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_json_output(self):
        self.drive_to_ship()
        out = self.create_mr(json_out=True)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "ok")
        self.assertFalse(payload["bumpApplied"])

    def test_create_mr_emits_event_and_journal(self):
        task_id = self.drive_to_ship()
        self.create_mr()
        events = (self.repo / f".planning/tasks/{task_id}/events.jsonl").read_text()
        self.assertIn("ship_create_mr", events)
        journal = (self.repo / f".planning/tasks/{task_id}/journal.md").read_text()
        self.assertIn("create-mr gate fired", journal)

    def test_l3_create_mr_rejects_remote_target_drift_before_marker(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        moved_base = self.advance_remote(remote)

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as raised:
                self.create_mr(
                    ship_level="L3", authorized_base_sha=authorized_base,
                    remote="origin", target_branch="main")

        self.assertEqual(raised.exception.code, 4)
        self.assertNotEqual(authorized_base, moved_base)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))
        payload = None
        for line in err.getvalue().splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict) and candidate.get("code") == "remote-target-moved":
                payload = candidate
                break
        self.assertIsNotNone(payload, err.getvalue())
        message = payload.get("message", "")
        self.assertIn("Re-authorize", message)
        self.assertIn("pr-merged", message)

    def commit_local(self, name):
        (self.repo / name).write_text(f"{uuid.uuid4().hex}\n", encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-q", "-m", f"local {name}")
        return self.git("rev-parse", "main").stdout.strip()

    def remote_moved_payload(self, authorized_base_sha):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as raised:
                task_state.require_remote_target_sha(
                    self.repo, task_id="TASK-1",
                    authorized_base_sha=authorized_base_sha,
                    remote="origin", target_branch="main", phase="test")
        self.assertEqual(raised.exception.code, 4)
        for line in err.getvalue().splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            candidate = json.loads(line)
            if candidate.get("code") == "remote-target-moved":
                self.assertEqual(candidate["status"], "needs-confirmation")
                return candidate
        self.fail(f"no remote-target-moved payload: {err.getvalue()}")

    def test_remote_target_moved_reports_remote_ahead(self):
        # TASK-327: unequal SHAs carry a direction, so a host cannot mistake a
        # local-ahead default branch for remote movement.
        remote, authorized_base = self.configure_remote()
        moved = self.advance_remote(remote)
        self.git("fetch", "-q", "origin")

        payload = self.remote_moved_payload(authorized_base)

        self.assertEqual(payload["direction"], "remote-ahead")
        self.assertEqual(payload["remoteTargetSha"], moved)
        self.assertIn("Re-authorize", payload["message"])
        self.assertIn("pr-merged", payload["message"])

    def test_remote_target_moved_reports_local_ahead(self):
        remote, pushed = self.configure_remote()
        local_tip = self.commit_local("local.txt")

        payload = self.remote_moved_payload(local_tip)

        self.assertEqual(payload["direction"], "local-ahead")
        self.assertEqual(payload["remoteTargetSha"], pushed)
        self.assertIn("did not advance", payload["message"])
        self.assertNotIn("Re-authorize", payload["message"])

    def test_remote_target_moved_reports_diverged(self):
        remote, _pushed = self.configure_remote()
        local_tip = self.commit_local("local.txt")
        self.advance_remote(remote)
        self.git("fetch", "-q", "origin")

        payload = self.remote_moved_payload(local_tip)

        self.assertEqual(payload["direction"], "diverged")
        self.assertIn("diverged", payload["message"])
        self.assertNotIn("Re-authorize", payload["message"])

    def test_remote_target_moved_reports_unknown_without_fetch(self):
        remote, authorized_base = self.configure_remote()
        moved = self.advance_remote(remote)

        payload = self.remote_moved_payload(authorized_base)

        self.assertEqual(payload["direction"], "unknown")
        self.assertIn("Re-authorize", payload["message"])
        self.assertIn("fetch the target branch", payload["message"])
        # The classifier is read-only: the remote tip must still be absent locally.
        probe = subprocess.run(
            ["git", "-C", str(self.repo), "cat-file", "-e", f"{moved}^{{commit}}"],
            capture_output=True)
        self.assertNotEqual(probe.returncode, 0)

    def test_base_direction_is_unknown_in_a_shallow_clone(self):
        # A shallow boundary hides ancestry: a real remote advance must not be
        # reported as `diverged`.
        remote, _pushed = self.configure_remote()
        self.advance_remote(remote)
        shallow_temp = tempfile.TemporaryDirectory()
        self.addCleanup(shallow_temp.cleanup)
        shallow = pathlib.Path(shallow_temp.name) / "shallow"
        subprocess.run(
            ["git", "clone", "-q", "--depth", "1", "--branch", "main",
             remote.as_uri(), str(shallow)], check=True)
        base = subprocess.run(
            ["git", "-C", str(shallow), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.advance_remote(remote)
        subprocess.run(
            ["git", "-C", str(shallow), "fetch", "-q", "--depth", "1",
             "origin", "main"], check=True)
        tip = subprocess.run(
            ["git", "-C", str(shallow), "rev-parse", "FETCH_HEAD"],
            text=True, capture_output=True, check=True).stdout.strip()
        self.assertNotEqual(base, tip)

        self.assertEqual(task_state.base_direction(shallow, base, tip), "unknown")
        self.assertEqual(
            task_state.base_direction(self.repo, "--all", base), "unknown")

    def test_base_direction_reference_is_wired(self):
        plugin = pathlib.Path(task_state.__file__).resolve().parents[1]
        rel = "skills/finishing-a-development-branch/references/base-direction.md"
        reference = (plugin / rel).read_text(encoding="utf-8")
        for token in ("remote-ahead", "local-ahead", "diverged", "unknown",
                      "merge-base --is-ancestor"):
            self.assertIn(token, reference)
        ship = (plugin / "commands" / "ship.md").read_text(encoding="utf-8")
        self.assertGreaterEqual(ship.count(rel), 2)
        skill = (plugin / "skills" / "finishing-a-development-branch"
                 / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("<!-- axon-ref: references/base-direction.md -->", skill)

    def test_create_mr_self_merge_bypass_refreshes_marker_via_recorded_pr_ref(self):
        # TASK-125: remote main moved because THIS task's own MR merged. `ship
        # create-mr` must be able to refresh the shipGate marker using the
        # prRef recorded by a prior `open-pr`, provider-verified, exactly
        # like the open-pr/pr-merged paths already do.
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        self.assertEqual(
            self.state()["tasks"][0]["prRef"],
            "https://github.com/acme/project/pull/1")
        merged_sha = self.advance_remote(remote)
        record = {
            "prRef": "https://github.com/acme/project/pull/1",
            "state": "MERGED",
            "targetBranch": "main",
            "mergedSha": merged_sha,
        }

        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=record):
            try:
                self.create_mr(
                    ship_level="L3", authorized_base_sha=authorized_base,
                    remote="origin", target_branch="main")
            except SystemExit as exc:
                self.fail(
                    "self-merge-proven remote advance must not be rejected "
                    f"with {exc.code}")

        marker = self.state()["tasks"][0]["shipGate"]
        self.assertTrue(marker.get("selfMergeAuthorized"))
        self.assertEqual(
            marker.get("selfMergePrRef"),
            "https://github.com/acme/project/pull/1")
        self.assertEqual(marker.get("selfMergeSha"), merged_sha)
        self.assertEqual(marker.get("remoteTargetSha"), merged_sha)
        self.assertEqual(marker.get("authorizedBaseSha"), authorized_base)

    def test_create_mr_self_merge_bypass_accepts_explicit_pr_ref_override(self):
        # Explicit --pr-ref must win even before any open-pr recorded a prRef
        # on the task (getattr(args, "pr_ref", None) or task.get("prRef")).
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.assertIsNone(self.state()["tasks"][0].get("prRef"))
        merged_sha = self.advance_remote(remote)
        record = {
            "prRef": "https://github.com/acme/project/pull/1",
            "state": "MERGED",
            "targetBranch": "main",
            "mergedSha": merged_sha,
        }

        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=record):
            try:
                self.create_mr(
                    ship_level="L3", authorized_base_sha=authorized_base,
                    remote="origin", target_branch="main", pr_ref="!1")
            except SystemExit as exc:
                self.fail(
                    "explicit --pr-ref self-merge proof must not be "
                    f"rejected with {exc.code}")

        marker = self.state()["tasks"][0]["shipGate"]
        self.assertTrue(marker.get("selfMergeAuthorized"))
        self.assertEqual(marker.get("remoteTargetSha"), merged_sha)

    def test_create_mr_rejects_remote_drift_when_recorded_pr_still_open(self):
        # Regression / negative case: a prRef IS recorded, but the provider
        # reports it is still open (not merged). The bypass must stay
        # provider-verified, not "trust whatever prRef is on the task" -
        # create_mr must still fail closed and leave the marker untouched.
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        marker_before = self.state()["tasks"][0]["shipGate"]
        self.advance_remote(remote)
        record = {
            "prRef": "https://github.com/acme/project/pull/1",
            "state": "OPEN",
            "targetBranch": "main",
            "mergedSha": None,
        }

        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.create_mr(
                    ship_level="L3", authorized_base_sha=authorized_base,
                    remote="origin", target_branch="main")

        self.assertEqual(raised.exception.code, 4)
        marker_after = self.state()["tasks"][0]["shipGate"]
        self.assertNotIn("selfMergeAuthorized", marker_after)
        self.assertEqual(marker_before, marker_after)

    def test_policy_propose_self_merge_bypass_via_recorded_pr_ref(self):
        # Final whole-branch review finding 1: `policy propose --when
        # ship.step.before:create-mr` is the mandated step BEFORE `ship
        # create-mr` can even run (create-mr requires the resulting
        # proposalFingerprint). It has the identical remote-target-moved gap
        # one step earlier in the flow: without self_merge_pr_ref wired into
        # its require_remote_target_sha call, a task whose remote main
        # advanced because its own MR merged could never even reach
        # create-mr's self-merge bypass, because propose itself failed
        # closed first. Mirrors
        # test_create_mr_self_merge_bypass_refreshes_marker_via_recorded_pr_ref.
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        self.assertEqual(
            self.state()["tasks"][0]["prRef"],
            "https://github.com/acme/project/pull/1")
        merged_sha = self.advance_remote(remote)
        record = {
            "prRef": "https://github.com/acme/project/pull/1",
            "state": "MERGED",
            "targetBranch": "main",
            "mergedSha": merged_sha,
        }

        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=record):
            try:
                report = self.propose(authorized_base_sha=authorized_base)
            except SystemExit as exc:
                self.fail(
                    "self-merge-proven remote advance must not be rejected "
                    f"by policy propose with {exc.code}")

        self.assertIn("proposalFingerprint", report)
        self.assertEqual(
            report["authorizationEnvelope"]["authorizedBaseSha"],
            authorized_base)

    def test_policy_propose_rejects_remote_drift_when_recorded_pr_still_open(self):
        # Negative/regression companion to the above: propose must stay
        # provider-verified too, not "trust whatever prRef is on the task."
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        self.advance_remote(remote)
        record = {
            "prRef": "https://github.com/acme/project/pull/1",
            "state": "OPEN",
            "targetBranch": "main",
            "mergedSha": None,
        }

        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=record):
            with self.assertRaises(SystemExit) as raised:
                self.propose(authorized_base_sha=authorized_base)

        self.assertEqual(raised.exception.code, 4)

    def test_validate_target_self_merge_bypass_via_recorded_pr_ref(self):
        # TASK-219: validate-target must pass task.prRef into
        # require_remote_target_sha so post-merge checks take the same
        # selfMergeAuthorized path as create-mr / propose.
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        self.assertEqual(
            self.state()["tasks"][0]["prRef"],
            "https://github.com/acme/project/pull/1")
        merged_sha = self.advance_remote(remote)
        record = {
            "prRef": "https://github.com/acme/project/pull/1",
            "state": "MERGED",
            "targetBranch": "main",
            "mergedSha": merged_sha,
        }

        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=record):
            try:
                report = self.validate_target()
            except SystemExit as exc:
                self.fail(
                    "self-merge-proven remote advance must not be rejected "
                    f"by validate-target with {exc.code}")

        self.assertEqual(report.get("status"), "ok")
        self.assertTrue(report.get("selfMergeAuthorized"))
        self.assertEqual(
            report.get("selfMergePrRef"),
            "https://github.com/acme/project/pull/1")
        self.assertEqual(report.get("selfMergeSha"), merged_sha)

    def test_validate_target_without_marker_or_flag_names_both_remedies(self):
        # TASK-293: L2 has no shipGate marker; the error must not claim MR/PR
        # and must say how to pass the base.
        self.configure_remote()
        self.drive_to_ship()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as raised:
            task_state.cmd_ship_validate_target(self.ns(
                task_id="TASK-1", authorized_base_sha=None, remote=None,
                target_branch=None, json=True))
        message = err.getvalue()
        self.assertIn("--authorized-base-sha", message)
        self.assertIn("ship create-mr", message)
        self.assertNotIn("external MR/PR", message)
        self.assertEqual(
            getattr(raised.exception, "reason", None), "usage.argument")

    def test_validate_target_l2_with_explicit_base_passes_without_marker(self):
        _remote, base = self.configure_remote()
        self.drive_to_ship()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_ship_validate_target(self.ns(
                task_id="TASK-1", authorized_base_sha=base, remote="origin",
                target_branch="main", json=True))
        self.assertEqual(json.loads(out.getvalue())["status"], "ok")

    def test_open_pr_rejects_fetch_remote_identity_drift_even_at_same_sha(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base,
            remote="origin",
            target_branch="main",
        )
        mirror_root = tempfile.TemporaryDirectory()
        self.addCleanup(mirror_root.cleanup)
        mirror = pathlib.Path(mirror_root.name) / "mirror.git"
        subprocess.run(
            ["git", "clone", "--bare", "-q", str(remote), str(mirror)],
            check=True,
        )
        self.git("remote", "set-url", "origin", str(mirror))

        with self.assertRaises(SystemExit) as raised:
            self.ship("open-pr", pr_ref="1")

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("prRef"))

    def test_open_pr_rejects_push_remote_identity_drift(self):
        _remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base,
            remote="origin",
            target_branch="main",
        )
        self.git(
            "remote",
            "set-url",
            "--add",
            "--push",
            "origin",
            "https://github.com/acme/other.git",
        )

        with self.assertRaises(SystemExit) as raised:
            self.ship("open-pr", pr_ref="1")

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("prRef"))

    def test_pr_merged_accepts_provider_proof_for_new_remote_merge_sha(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        merged_sha = self.advance_remote(remote)
        final_head = self.final_task_head()

        try:
            self.ship(
                "pr-merged", provider_pr_ref="!1", provider_state="merged",
                provider_merged_sha=merged_sha,
                provider_head_sha=final_head)
        except SystemExit as exc:
            self.fail(f"valid provider merge proof was rejected with {exc.code}")

        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        self.assertIn("prRef", task["shipGate"])
        self.assertIn("finalTaskHeadSha", task["shipGate"])
        self.assertEqual(
            task["shipGate"]["prRef"],
            "https://github.com/acme/project/pull/1")
        self.assertEqual(task["shipGate"]["finalTaskHeadSha"], final_head)
        self.assertEqual(
            task["shipGate"]["mergeProof"]["providerMergedSha"], merged_sha)

    def test_create_mr_refresh_after_open_pr_preserves_provider_binding_for_pr_merged(self):
        # Final whole-branch review finding 2: `write_marker` inside
        # cmd_ship_create_mr replaces the ENTIRE shipGate marker on every
        # run. If `open-pr` already bound provider identity to the marker
        # (prRef/provider/providerId/providerRepo/providerUrl/
        # providerTargetBranch/providerStateAtOpen) and a host later has to
        # re-run `create-mr` to refresh a stale marker -- exactly the
        # self-merge recovery scenario TASK-125 exists to unblock -- that
        # binding was silently dropped, and the subsequent `pr-merged` then
        # failed with "shipGate has no bound prRef/finalTaskHeadSha",
        # forcing an undocumented second `open-pr` call just to re-bind it.
        # Drives the full recovery chain end to end: create-mr -> open-pr
        # (binds provider fields) -> self-merge remote advance -> create-mr
        # refresh (bypass fires) -> assert the binding survived -> pr-merged
        # succeeds directly, first try, with NO second open-pr call.
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="!1")

        provider_binding_fields = (
            "prRef", "provider", "providerId", "providerRepo",
            "providerUrl", "providerTargetBranch", "providerStateAtOpen",
        )
        original_marker = self.state()["tasks"][0]["shipGate"]
        original_binding = {
            key: original_marker[key] for key in provider_binding_fields}
        self.assertTrue(
            all(original_binding.values()),
            "test setup must actually record every provider-binding field "
            f"via open-pr first: {original_binding}")

        merged_sha = self.advance_remote(remote)
        self_merge_record = {
            "prRef": "https://github.com/acme/project/pull/1",
            "state": "MERGED",
            "targetBranch": "main",
            "mergedSha": merged_sha,
        }
        with mock.patch.object(
                task_state, "query_provider_merge_record",
                return_value=self_merge_record):
            try:
                self.create_mr(
                    ship_level="L3", authorized_base_sha=authorized_base,
                    remote="origin", target_branch="main")
            except SystemExit as exc:
                self.fail(
                    "self-merge-proven create-mr refresh must not be "
                    f"rejected with {exc.code}")

        refreshed_marker = self.state()["tasks"][0]["shipGate"]
        self.assertTrue(refreshed_marker.get("selfMergeAuthorized"))
        for key, value in original_binding.items():
            self.assertEqual(
                refreshed_marker.get(key), value,
                f"create-mr refresh dropped provider-binding field {key!r}")

        final_head = self.final_task_head()
        try:
            self.ship(
                "pr-merged", provider_pr_ref="!1", provider_state="merged",
                provider_merged_sha=merged_sha, provider_head_sha=final_head)
        except SystemExit as exc:
            self.fail(
                "pr-merged must succeed directly after the create-mr "
                "refresh, with no second open-pr call, but was rejected "
                f"with {exc.code}")

        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        self.assertEqual(
            task["shipGate"]["mergeProof"]["providerMergedSha"], merged_sha)

    def test_pr_merged_accepts_authoritative_merge_sha_contained_in_later_target(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        merged_sha = self.advance_remote(remote)
        later_target = self.advance_remote(remote)

        try:
            self.ship(
                "pr-merged", provider_pr_ref="!1", provider_state="MERGED",
                provider_merged_sha=merged_sha,
                provider_head_sha=self.final_task_head())
        except SystemExit as exc:
            self.fail(
                "authoritative merge commit contained in the current target "
                f"was rejected with {exc.code}")

        proof = self.state()["tasks"][0]["shipGate"]["mergeProof"]
        self.assertNotEqual(merged_sha, later_target)
        self.assertEqual(proof["remoteTargetSha"], later_target)
        self.assertTrue(proof["mergeShaContained"])

    def test_pr_merged_rejects_remote_advance_without_authoritative_merged_state(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        unrelated_sha = self.advance_remote(remote)

        with self.assertRaises(SystemExit) as raised:
            self.ship(
                "pr-merged", provider_pr_ref="!1", provider_state="merged",
                provider_merged_sha=unrelated_sha,
                provider_head_sha=self.final_task_head(),
                authoritative_record={
                    "prRef": "!1",
                    "state": "open",
                    "mergedSha": None,
                    "headSha": self.final_task_head(),
                })

        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_pr_merged_accepts_mocked_authoritative_record_despite_forged_caller_fields(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        merged_sha = self.advance_remote(remote)
        final_head = self.final_task_head()

        self.ship(
            "pr-merged",
            provider_pr_ref="!forged",
            provider_state="open",
            provider_merged_sha="f" * 40,
            provider_head_sha="e" * 40,
            authoritative_record={
                "prRef": "https://github.com/acme/project/pull/1",
                "provider": "github",
                "providerId": 1,
                "providerRepo": "acme/project",
                "providerUrl":
                    "https://github.com/acme/project/pull/1",
                "state": "merged",
                "mergedSha": merged_sha,
                "headSha": final_head,
                "targetBranch": "main",
            })

        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        self.assertEqual(
            task["shipGate"]["mergeProof"]["providerMergedSha"], merged_sha)

    def test_pr_merged_rejects_provider_pr_ref_mismatch(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        merged_sha = self.advance_remote(remote)

        with self.assertRaises(SystemExit) as raised:
            self.ship(
                "pr-merged", provider_pr_ref="!2", provider_state="merged",
                provider_merged_sha=merged_sha,
                provider_head_sha=self.final_task_head())

        self.assertEqual(raised.exception.code, 4)

    def test_pr_merged_rejects_provider_head_mismatch(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        merged_sha = self.advance_remote(remote)

        with self.assertRaises(SystemExit) as raised:
            self.ship(
                "pr-merged", provider_pr_ref="!1", provider_state="merged",
                provider_merged_sha=merged_sha,
                provider_head_sha="f" * 40)

        self.assertEqual(raised.exception.code, 4)

    def test_pr_merged_rejects_provider_target_branch_mismatch(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base,
            remote="origin",
            target_branch="main",
        )
        self.ship("open-pr", pr_ref="1")
        merged_sha = self.advance_remote(remote)

        with self.assertRaises(SystemExit) as raised:
            self.ship(
                "pr-merged",
                authoritative_record={
                    "prRef": "https://github.com/acme/project/pull/1",
                    "provider": "github",
                    "providerId": 1,
                    "providerRepo": "acme/project",
                    "providerUrl": "https://github.com/acme/project/pull/1",
                    "state": "merged",
                    "mergedSha": merged_sha,
                    "headSha": self.final_task_head(),
                    "targetBranch": "release",
                },
            )

        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_pr_merged_rejects_task_branch_advance_after_open(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.create_mr(
            authorized_base_sha=authorized_base,
            remote="origin",
            target_branch="main",
        )
        self.ship("open-pr", pr_ref="1")
        published_head = self.state()["tasks"][0]["shipGate"][
            "finalTaskHeadSha"]
        worktree = self.repo / ".worktrees" / "TASK-1"
        (worktree / "late.txt").write_text("late\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(worktree), "add", "late.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(worktree), "commit", "-q", "-m", "late"],
            check=True,
        )
        merged_sha = self.advance_remote(remote)

        with self.assertRaises(SystemExit) as raised:
            self.ship(
                "pr-merged",
                authoritative_record={
                    "prRef": "https://github.com/acme/project/pull/1",
                    "provider": "github",
                    "providerId": 1,
                    "providerRepo": "acme/project",
                    "providerUrl": "https://github.com/acme/project/pull/1",
                    "state": "merged",
                    "mergedSha": merged_sha,
                    "headSha": published_head,
                    "targetBranch": "main",
                },
            )

        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_pr_merged_rejects_dirty_task_worktree_after_open(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.create_mr(
            authorized_base_sha=authorized_base,
            remote="origin",
            target_branch="main",
        )
        self.ship("open-pr", pr_ref="1")
        published_head = self.final_task_head()
        worktree = self.repo / ".worktrees" / "TASK-1"
        (worktree / "late-uncommitted.txt").write_text(
            "late\n", encoding="utf-8")
        merged_sha = self.advance_remote(remote)

        with self.assertRaises(SystemExit) as raised:
            self.ship(
                "pr-merged",
                authoritative_record={
                    "prRef": "https://github.com/acme/project/pull/1",
                    "provider": "github",
                    "providerId": 1,
                    "providerRepo": "acme/project",
                    "providerUrl": "https://github.com/acme/project/pull/1",
                    "state": "merged",
                    "mergedSha": merged_sha,
                    "headSha": published_head,
                    "targetBranch": "main",
                },
            )

        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_pr_merged_rejects_provider_merge_sha_not_in_target_history(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            ship_level="L3", authorized_base_sha=authorized_base,
            remote="origin", target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        self.advance_remote(remote)
        err = io.StringIO()

        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            self.ship(
                "pr-merged", provider_pr_ref="!1", provider_state="merged",
                provider_merged_sha="f" * 40,
                provider_head_sha=self.final_task_head())

        self.assertEqual(raised.exception.code, 4)
        payload = json.loads(err.getvalue().splitlines()[-1])
        self.assertEqual(payload["code"], "provider-merge-sha-not-contained")

    # --- Phase 5: end-to-end compliant vs gate-skipping host ----------------
    def test_end_to_end_compliant_host_reaches_done(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base, remote="origin",
            target_branch="main")
        self.ship("open-pr", pr_ref="!1")
        merged_sha = self.advance_remote(remote)
        self.ship(
            "pr-merged", provider_pr_ref="!1", provider_state="merged",
            provider_merged_sha=merged_sha,
            provider_head_sha=self.final_task_head())
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))

    def test_end_to_end_gate_skipping_host_fails_closed(self):
        self.drive_to_ship()
        # Host skips `ship create-mr` and tries to record open-pr directly.
        with self.assertRaises(SystemExit):
            self.ship("open-pr", pr_ref="!1")
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_merge_local_rejects_unintegrated_task_branch(self):
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()

        with self.assertRaises(SystemExit):
            self.ship("merge-local")

        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_merge_local_requires_exact_pushed_no_ff_merge_and_records_proof(self):
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        task_head = self.commit_task_change_and_refresh_ship_evidence()
        self.git("merge", "--no-ff", "-m", "merge task", "task/TASK-1")
        self.git("push", "-q", "origin", "main")

        self.ship("merge-local")

        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        proof = task["localMergeProof"]
        self.assertEqual(proof["finalTaskHeadSha"], task_head)
        self.assertEqual(proof["targetBranch"], "main")
        self.assertEqual(proof["remoteTargetSha"], proof["mergeCommitSha"])
        self.assertEqual(proof["parents"][1], task_head)

    def test_merge_local_accepts_merge_after_evidence_restamped_to_merge_commit(self):
        # TASK-303: merge --no-ff + push first, then evidence re-recorded so
        # baseSha is the merge commit itself.
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        task_head = self.commit_task_change_and_refresh_ship_evidence()
        self.git("merge", "--no-ff", "-m", "merge task", "task/TASK-1")
        self.git("push", "-q", "origin", "main")
        self.restamp_evidence_at_current_base()
        merge_sha = self.git("rev-parse", "main").stdout.strip()
        self.assertEqual(
            self.state()["tasks"][0]["evidence"]["review"]["baseSha"], merge_sha)

        self.ship("merge-local")

        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"]), ("completed", "done"))
        self.assertEqual(task["localMergeProof"]["parents"][1], task_head)
        self.assertEqual(task["localMergeProof"]["mergeCommitSha"], merge_sha)

    def test_merge_local_restamped_base_rejects_merge_of_other_head(self):
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()
        self.git("checkout", "-q", "-b", "side")
        (self.repo / "side.txt").write_text("side\n", encoding="utf-8")
        self.git("add", "side.txt")
        self.git("commit", "-q", "-m", "side")
        self.git("checkout", "-q", "main")
        self.git("merge", "--no-ff", "-m", "merge side", "side")
        self.git("push", "-q", "origin", "main")
        self.restamp_evidence_at_current_base()

        with self.assertRaises(SystemExit):
            self.ship("merge-local")

        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    # TASK-283: real merge-local ship refusals are caller mistakes, not improve tasks.

    def enable_improve(self):
        axon_temp = tempfile.TemporaryDirectory()
        self.addCleanup(axon_temp.cleanup)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        axon = init_temp_repo(axon_temp.name, "axon")
        self.improve_env = {**os.environ, "AXON_KIT_HOME": home.name}
        self.improve_env.update(install_fake_github_identity(axon))
        subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "improve", "on",
             "--axon-repo", str(axon)],
            env=self.improve_env, check=True, capture_output=True)
        self.axon_repo = axon

    def ship_main(self, *argv):
        err = io.StringIO()
        with mock.patch.dict(os.environ, self.improve_env, clear=True), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            task_state.main(["--repo", str(self.repo), "ship", "TASK-1", *argv])
        return err.getvalue()

    def improve_tasks(self):
        state = json.loads((self.axon_repo / ".planning/state.json").read_text())
        return [t for t in state["tasks"] if "improve" in (t.get("labels") or [])]

    def assert_ship_refusal_not_reported(self, err, message):
        self.assertIn(message, err)
        self.assertNotIn("[axon-improve]", err)
        self.assertEqual(self.improve_tasks(), [])
        self.assertEqual(self.state()["tasks"][0]["step"], "ship")

    def test_merge_local_unintegrated_branch_is_not_reported(self):
        # TASK-285 repro: merge-local before the task branch is merged and pushed.
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()
        self.enable_improve()
        err = self.ship_main("--outcome", "merge-local")
        self.assert_ship_refusal_not_reported(
            err, "exact parents of a pushed --no-ff merge")

    def test_merge_local_without_readiness_is_not_reported(self):
        # TASK-284 repro: merge-local without a recorded userReadiness approval.
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()
        with task_state.planning_mutation(self.repo, "drop readiness") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = "TASK-1"
            del task_state.get_task(state, "TASK-1")["approvals"]["userReadiness"]
            task_state.save_state(self.repo, state, state["revision"])
        self.enable_improve()
        err = self.ship_main("--outcome", "merge-local")
        self.assert_ship_refusal_not_reported(
            err, "requires recorded review, verify, and userReadiness")

    def test_create_mr_cas_rejects_revoked_readiness_before_marker(self):
        self.drive_to_ship()
        original_mutate_task = task_state.mutate_task

        def race_before_apply(*args, **kwargs):
            with task_state.planning_mutation(
                    self.repo, "concurrent readiness revoke") as ctx:
                state = task_state.load_state(self.repo)
                ctx.task_id = "TASK-1"
                readiness = task_state.get_task(
                    state, "TASK-1")["approvals"]["userReadiness"]
                readiness["decision"] = "rejected"
                task_state.save_state(self.repo, state, state["revision"])
            return original_mutate_task(*args, **kwargs)

        with mock.patch.object(
                task_state, "mutate_task", side_effect=race_before_apply):
            with self.assertRaises(SystemExit) as raised:
                self.create_mr()

        self.assertEqual(raised.exception.code, 4)
        task = self.state()["tasks"][0]
        self.assertEqual(
            task["approvals"]["userReadiness"]["decision"], "rejected")
        self.assertIsNone(task.get("shipGate"))

    def test_create_mr_cas_rejects_git_config_drift_before_marker(self):
        self.drive_to_ship()
        original_mutate_task = task_state.mutate_task

        def race_before_apply(*args, **kwargs):
            task_state.save_git_config(
                self.repo, {"namespace": "concurrent/namespace"})
            return original_mutate_task(*args, **kwargs)

        with mock.patch.object(
                task_state, "mutate_task", side_effect=race_before_apply):
            with self.assertRaises(SystemExit) as raised:
                self.create_mr()

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_cas_rejects_policy_drift_before_marker(self):
        self.drive_to_ship()
        original_mutate_task = task_state.mutate_task

        def race_before_apply(*args, **kwargs):
            rules = task_state.current_rules(self.repo)
            rules.append({
                "id": "concurrent-release-rule",
                "when": "ship.step.before:create-mr",
                "effect": "require-files-together",
                "reason": "concurrent policy mutation",
                "params": {"files": ["a.py", "b.py"]},
            })
            task_state.save_policy_rules(self.repo, rules)
            return original_mutate_task(*args, **kwargs)

        with mock.patch.object(
                task_state, "mutate_task", side_effect=race_before_apply):
            with self.assertRaises(SystemExit) as raised:
                self.create_mr()

        self.assertEqual(raised.exception.code, 4)
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_create_mr_cas_rejects_unreported_concurrent_effect_path(self):
        self.drive_to_ship()
        self.make_effect("bumper", BUMP_EFFECT)
        self.write_rules([{
            "id": "bump",
            "when": "ship.step.before:create-mr",
            "effect": "bumper",
            "reason": "x",
        }])
        original_mutate_task = task_state.mutate_task
        worktree = self.repo / ".worktrees" / "TASK-1"

        def race_before_apply(*args, **kwargs):
            (worktree / "CONCURRENT.txt").write_text(
                "not reported by the effect\n", encoding="utf-8")
            return original_mutate_task(*args, **kwargs)

        with mock.patch.object(
                task_state, "mutate_task", side_effect=race_before_apply):
            with self.assertRaises(SystemExit) as raised:
                self.create_mr(decision='{"segment":"minor"}')

        self.assertEqual(raised.exception.code, 4)
        self.assertTrue((worktree / "BUMPED.txt").exists())
        self.assertTrue((worktree / "CONCURRENT.txt").exists())
        self.assertIsNone(self.state()["tasks"][0].get("shipGate"))

    def test_pr_merged_cas_rejects_pr_binding_changed_after_proof(self):
        remote, authorized_base = self.configure_remote()
        self.drive_to_ship()
        self.create_mr(
            authorized_base_sha=authorized_base,
            remote="origin",
            target_branch="main",
        )
        self.ship("open-pr", pr_ref="1")
        merged_sha = self.advance_remote(remote)
        final_head = self.final_task_head()
        original_proof = task_state.require_provider_merge_proof
        raced = False

        def prove_then_race(*args, **kwargs):
            nonlocal raced
            proof = original_proof(*args, **kwargs)
            if not raced:
                raced = True
                with task_state.planning_mutation(
                        self.repo, "concurrent pr binding change") as ctx:
                    state = task_state.load_state(self.repo)
                    ctx.task_id = "TASK-1"
                    task = task_state.get_task(state, "TASK-1")
                    replacement = "https://github.com/acme/project/pull/2"
                    task["prRef"] = replacement
                    task["shipGate"]["prRef"] = replacement
                    task_state.save_state(
                        self.repo, state, state["revision"])
            return proof

        with mock.patch.object(
                task_state, "require_provider_merge_proof",
                side_effect=prove_then_race):
            with self.assertRaises(SystemExit) as raised:
                self.ship(
                    "pr-merged",
                    authoritative_record={
                        "prRef": "https://github.com/acme/project/pull/1",
                        "provider": "github",
                        "providerId": 1,
                        "providerRepo": "acme/project",
                        "providerUrl":
                            "https://github.com/acme/project/pull/1",
                        "state": "merged",
                        "mergedSha": merged_sha,
                        "headSha": final_head,
                        "targetBranch": "main",
                    },
                )

        self.assertEqual(raised.exception.code, 4)
        task = self.state()["tasks"][0]
        self.assertEqual(task["step"], "ship")
        self.assertNotIn("mergeProof", task["shipGate"])

    def test_merge_local_cas_rejects_remote_identity_changed_after_proof(self):
        remote, _authorized_base = self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()
        self.git("merge", "--no-ff", "-m", "merge task", "task/TASK-1")
        self.git("push", "-q", "origin", "main")
        mirror_root = tempfile.TemporaryDirectory()
        self.addCleanup(mirror_root.cleanup)
        mirror = pathlib.Path(mirror_root.name) / "mirror.git"
        subprocess.run(
            ["git", "clone", "--bare", "-q", str(remote), str(mirror)],
            check=True,
        )
        original_proof = task_state.require_local_merge_proof
        raced = False

        def prove_then_race(*args, **kwargs):
            nonlocal raced
            proof = original_proof(*args, **kwargs)
            if not raced:
                raced = True
                self.git("remote", "set-url", "origin", str(mirror))
            return proof

        with mock.patch.object(
                task_state, "require_local_merge_proof",
                side_effect=prove_then_race):
            with self.assertRaises(SystemExit) as raised:
                self.ship("merge-local")

        self.assertEqual(raised.exception.code, 4)
        task = self.state()["tasks"][0]
        self.assertEqual(task["step"], "ship")
        self.assertNotIn("localMergeProof", task)


class ExternalRefAliasTest(unittest.TestCase):
    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def create(self, external_ref=None, title="Task"):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title=title, type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None, assignee=None,
            labels=None, external_ref=external_ref, severity=None, due_at=None,
            test_strategy=None, operation_id=f"op-{uuid.uuid4().hex}"))

    def state(self):
        # Hình dạng đang chạy: focus sống ở `runtime/focus.json` chứ không còn
        # trong `state.json`, nên đọc thô sẽ thiếu `activeTaskId`.
        return task_state.load_state(self.repo)

    def test_normalization_rejects_bad_input(self):
        for bad in ("   ", "TASK-7", "task-7", "x" * 65, "a\nb"):
            with self.assertRaises(SystemExit):
                task_state.normalize_external_ref(bad)
        self.assertIsNone(task_state.normalize_external_ref(None))
        self.assertEqual(task_state.normalize_external_ref("  IOT-1 "), ("IOT-1", "iot-1"))

    def test_create_stores_display_and_normalized(self):
        self.create(external_ref="IOT-123")
        task = self.state()["tasks"][0]
        self.assertEqual(task["externalRef"], "IOT-123")
        self.assertEqual(task["externalRefNormalized"], "iot-123")

    def test_uniqueness_case_insensitive(self):
        self.create(external_ref="IOT-1")
        with self.assertRaises(SystemExit):
            self.create(external_ref="iot-1")

    def test_update_with_empty_external_ref_clears_it(self):
        # TASK-425: `update --external-ref ""` clears the alias, freeing it for another task.
        self.create(external_ref="IOT-4")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo),
             "update", "TASK-1", "--external-ref", ""],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        task = self.state()["tasks"][0]
        self.assertIsNone(task["externalRef"])
        self.assertIsNone(task["externalRefNormalized"])
        res = task_state.resolve_task_identifier(self.state(), self.repo, "IOT-4")
        self.assertNotEqual(res.get("canonical"), "TASK-1")
        self.create(external_ref="IOT-4")
        self.assertEqual(self.state()["tasks"][1]["externalRef"], "IOT-4")

    def test_create_with_empty_external_ref_still_fails(self):
        with self.assertRaises(SystemExit):
            self.create(external_ref="  ")

    def test_resolver_accepts_alias_and_canonical(self):
        self.create(external_ref="IOT-9")
        state = self.state()
        for ident in ("TASK-1", "IOT-9", "iot-9"):
            res = task_state.resolve_task_identifier(state, self.repo, ident)
            self.assertEqual(res["canonical"], "TASK-1")

    def test_mutation_on_alias_works(self):
        self.create(external_ref="IOT-5")
        task_state.cmd_select(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="iot-5"))
        self.assertEqual(self.state()["activeTaskId"], "TASK-1")

    def test_alias_collision_reported_by_doctor(self):
        self.create(external_ref="IOT-1")
        self.create(external_ref="IOT-2")
        # Force a legacy collision directly in state (bypasses create-time guard).
        state = self.state()
        state["tasks"][1]["externalRef"] = "IOT-1"
        state["tasks"][1]["externalRefNormalized"] = "iot-1"
        (self.repo / ".planning/state.json").write_text(json.dumps(state))
        data = task_state.doctor_data(self.repo)
        self.assertTrue(any(i["code"] == "externalref_collision" for i in data["issues"]))
        loaded = task_state.load_state(self.repo)
        res = task_state.resolve_task_identifier(loaded, self.repo, "IOT-1")
        self.assertEqual(res["resolution"], "ambiguous")

    def test_archived_canonical_rejected_for_mutation(self):
        self.create()
        # Cancel + archive, then a mutation by canonical id must be rejected specifically.
        task_state.cmd_cancel(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason=None))
        task_state.cmd_archive(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", force=True))
        with self.assertRaises(SystemExit):
            task_state.canonical_task_arg(self.repo, "TASK-1", read_only=False)
        # read-only resolution still works
        self.assertEqual(
            task_state.canonical_task_arg(self.repo, "TASK-1", read_only=True), "TASK-1")

    def test_new_ids_are_not_zero_padded(self):
        state = self.state()
        self.assertEqual(task_state.next_task_id(state, self.repo), "TASK-1")

    def test_old_three_digit_id_still_resolves(self):
        # Back-compat: a legacy TASK-001 record resolves and allocation uses its
        # numeric suffix without carrying its cosmetic padding forward.
        state = self.state()
        state["tasks"].append({
            "id": "TASK-001", "title": "Legacy", "type": "feature", "preset": "fast-track",
            "status": "active", "step": "ready", "result": None, "priority": "normal",
            "owner": None, "assignee": None, "labels": [], "externalRef": None,
            "severity": None, "dueAt": None, "dependsOn": [], "fileScope": [],
            "executionMode": "sequential", "approvalMode": "checkpoints",
            "testStrategy": "ask", "checkpoints": {}, "workspace": {},
            "createdAt": task_state.now(), "updatedAt": task_state.now(),
            "lastActivityAt": task_state.now()})
        state["revision"] += 1
        (self.repo / ".planning/state.json").write_text(json.dumps(state))
        loaded = task_state.load_state(self.repo)
        res = task_state.resolve_task_identifier(loaded, self.repo, "TASK-001")
        self.assertEqual(res["canonical"], "TASK-001")
        self.assertEqual(task_state.next_task_id(loaded, self.repo), "TASK-2")

    def test_padded_nine_continues_with_unpadded_ten(self):
        state = self.state()
        state["tasks"].append({
            "id": "TASK-000009", "title": "Legacy", "type": "feature",
            "preset": "fast-track", "status": "active", "step": "ready",
            "result": None, "priority": "normal", "owner": None, "assignee": None,
            "labels": [], "externalRef": None, "severity": None, "dueAt": None,
            "dependsOn": [], "fileScope": [], "executionMode": "sequential",
            "approvalMode": "checkpoints", "testStrategy": "ask", "checkpoints": {},
            "workspace": {}, "createdAt": task_state.now(), "updatedAt": task_state.now(),
            "lastActivityAt": task_state.now()})
        self.assertEqual(task_state.next_task_id(state, self.repo), "TASK-10")

    def test_orphan_task_folder_is_skipped(self):
        # A folder left by a create that never reached state.json (it was later committed as
        # residue) must not make every later create fail with FileExistsError.
        state = self.state()
        (self.repo / ".planning/tasks/TASK-1").mkdir(parents=True)
        (self.repo / ".planning/tasks/TASK-1/task.md").write_text("# TASK-1 · orphan\n")
        self.assertEqual(task_state.next_task_id(state, self.repo), "TASK-2")

    def test_flexible_task_id_resolution(self):
        state = self.state()
        state["tasks"].append({
            "id": "TASK-31", "title": "Flexible Resolve", "type": "feature",
            "preset": "fast-track", "status": "active", "step": "ready",
            "result": None, "priority": "normal", "owner": None, "assignee": None,
            "labels": [], "externalRef": None, "severity": None, "dueAt": None,
            "dependsOn": [], "fileScope": [], "executionMode": "sequential",
            "approvalMode": "checkpoints", "testStrategy": "ask", "checkpoints": {},
            "workspace": {}, "createdAt": task_state.now(), "updatedAt": task_state.now(),
            "lastActivityAt": task_state.now()})
        state["revision"] += 1
        (self.repo / ".planning/state.json").write_text(json.dumps(state))
        loaded = task_state.load_state(self.repo)

        for ident in ("TASK-31", "TASK-031", "31", "031", "task 31", "task-31", "TASK_31", "task   31"):
            with self.subTest(ident=ident):
                res = task_state.resolve_task_identifier(loaded, self.repo, ident)
                self.assertEqual(res["canonical"], "TASK-31")
                self.assertEqual(res["resolution"], "explicit")


    def test_migration_backfill_idempotent(self):
        self.create(external_ref="IOT-7")
        state = self.state()
        del state["tasks"][0]["externalRefNormalized"]
        (self.repo / ".planning/state.json").write_text(json.dumps(state))
        loaded = task_state.load_state(self.repo)
        self.assertEqual(loaded["tasks"][0]["externalRefNormalized"], "iot-7")
        # second load is stable
        loaded2 = task_state.load_state(self.repo)
        self.assertEqual(loaded2["tasks"][0]["externalRefNormalized"], "iot-7")

class OwnerActorTest(unittest.TestCase):
    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self._home_prev = os.environ.get("AXON_KIT_HOME")
        self._home = tempfile.mkdtemp(prefix="axon-home-")
        os.environ["AXON_KIT_HOME"] = self._home
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))

    def tearDown(self):
        if self._home_prev is None:
            os.environ.pop("AXON_KIT_HOME", None)
        else:
            os.environ["AXON_KIT_HOME"] = self._home_prev
        self.temp.cleanup()
        self._io.close()

    def set_nickname(self, nickname):
        task_state.cmd_profile(task_state.argparse.Namespace(
            action="set", field=None, name=None, addressing=None, language=None,
            nickname=nickname))

    def create(self, owner=None):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Task", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=owner, assignee=None,
            labels=None, external_ref=None, severity=None, due_at=None,
            test_strategy=None, operation_id=f"op-{uuid.uuid4().hex}"))

    def state(self):
        return json.loads((self.repo / ".planning/state.json").read_text())

    def events(self, task_id):
        path = self.repo / ".planning/tasks" / task_id / "events.jsonl"
        return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]

    def test_owner_defaults_to_authenticated_account(self):
        self.set_nickname("minh")
        self.create()
        self.assertEqual(self.state()["tasks"][0]["owner"], "axon-test")

    def test_explicit_owner_overrides_nickname(self):
        self.set_nickname("minh")
        self.create(owner="lan")
        self.assertEqual(self.state()["tasks"][0]["owner"], "lan")

    def test_no_nickname_still_uses_authenticated_owner_without_actor(self):
        self.create()
        self.assertEqual(self.state()["tasks"][0]["owner"], "axon-test")
        self.assertFalse(any("actor" in e for e in self.events("TASK-1")))

    def test_event_actor_recorded_without_changing_owner(self):
        self.set_nickname("minh")
        self.create()  # owner=authenticated account, actor=minh
        # A different teammate selects (mutates) the task.
        self.set_nickname("lan")
        task_state.cmd_select(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1"))
        self.assertEqual(self.state()["tasks"][0]["owner"], "axon-test")
        actors = [e.get("actor") for e in self.events("TASK-1") if e.get("actor")]
        self.assertIn("lan", actors)

    def test_owner_filter_in_list(self):
        self.set_nickname("minh")
        self.create(owner="minh")
        self.set_nickname("lan")
        self.create(owner="lan")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_list(task_state.argparse.Namespace(
                repo=str(self.repo), open=False, ready=False, all=True, archived=False,
                status=None, owner="lan", json=True, interactive=False))
        ids = [t["id"] for t in json.loads(out.getvalue())["tasks"]]
        self.assertEqual(ids, ["TASK-2"])

    def test_profile_rejects_unknown_field_and_keeps_only_allowed(self):
        self.set_nickname("minh")
        profile = task_state.load_profile()
        self.assertEqual(profile.get("nickname"), "minh")
        self.assertNotIn("email", profile)


class SubprocessFailureClassificationTest(unittest.TestCase):
    """Task 1: host-agnostic classify_subprocess_failure/sandbox_remediation_hint."""

    def test_classify_sandbox_denied(self):
        for msg in ["Operation not permitted", "EPERM: operation not permitted",
                    "Permission denied", "sandbox denied: mkdir"]:
            self.assertEqual(
                task_state.classify_subprocess_failure(1, msg), "sandbox_denied")

    def test_sandbox_path_alone_stays_genuine(self):
        self.assertEqual(
            task_state.classify_subprocess_failure(
                1, "fatal: repository '/srv/sandbox/project.git' not found"),
            "genuine")

    def test_publickey_permission_denied_stays_genuine(self):
        messages = (
            "Permission denied (publickey).",
            "Permission denied (publickey,password).",
            "Permission denied (publickey,gssapi-keyex,gssapi-with-mic).",
        )
        for message in messages:
            with self.subTest(message=message):
                self.assertEqual(
                    task_state.classify_subprocess_failure(1, message),
                    "genuine")

    def test_classify_network(self):
        for msg in ["could not resolve host: gitlab.com", "Network is unreachable",
                    "Could not connect to server", "Connection timed out",
                    "Operation timed out", "Failed to connect to github.com",
                    "SSL_ERROR_SYSCALL", "Temporary failure in name resolution"]:
            self.assertEqual(task_state.classify_subprocess_failure(1, msg), "network")

    def test_classify_genuine_default(self):
        self.assertEqual(
            task_state.classify_subprocess_failure(1, "401 Unauthorized"), "genuine")
        self.assertEqual(task_state.classify_subprocess_failure(1, ""), "genuine")

    def test_sandbox_remediation_hint_mentions_escalation(self):
        hint = task_state.sandbox_remediation_hint(
            "sandbox_denied", "run `glab auth login`")
        self.assertIn("sandbox", hint.lower())
        self.assertIn("run `glab auth login`", hint)


class WorktreeAddSandboxDenialTest(unittest.TestCase):
    """Task 3: `worktree add` failures during inline -> worktree switch must be
    classified, so a sandbox denial isn't reported as a plain git error."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        for k, v in (("user.email", "t@t.co"), ("user.name", "t")):
            subprocess.run(["git", "-C", str(self.repo), "config", k, v], check=True)
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "-b", "main"],
                       check=True)
        (self.repo / "base.txt").write_text("base")
        subprocess.run(["git", "-C", str(self.repo), "add", "base.txt"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"],
                       check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        task_state.persist_default_branch(self.repo, "main")

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def ns(self, **values):
        return task_state.argparse.Namespace(repo=str(self.repo), **values)

    def test_worktree_add_sandbox_denied_message(self):
        task_state.cmd_create(self.ns(
            title="Demo", type="feature", preset="fast-track",
            priority="normal", depends_on=None, file_scope=None, owner=None,
            assignee=None, labels=None, external_ref=None, severity=None,
            due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))
        task_state.cmd_lease(self.ns(
            task_id="TASK-1", action="acquire", holder="h1", host="h",
            ttl=300, force=False, scope="default-branch"))

        real_git = task_state._git

        def fake_git(cwd, *args, check=True):
            if args[:2] == ("worktree", "add"):
                return subprocess.CompletedProcess(
                    args, 128, stdout="", stderr="fatal: Operation not permitted")
            return real_git(cwd, *args, check=check)

        task_state._git = fake_git
        try:
            with self.assertRaises(SystemExit):
                task_state._switch_inline_to_worktree(self.repo, "TASK-1")
        finally:
            task_state._git = real_git

        err = sys.stderr.getvalue() if hasattr(sys.stderr, "getvalue") else ""
        self.assertIn("sandbox", err.lower())


class LinkCommandTest(unittest.TestCase):
    """TASK-102 Task 2: `link add/list/remove` — bidirectional, idempotent.

    `link add` must register the peer into the current repo's links.json AND
    register the current repo back into the peer's links.json (with the current
    repo's own self role/name), since a link is a bidirectional relationship
    between two repos, not a one-sided pointer."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repos = make_temp_repos(self.temp.name, 2)

    def tearDown(self):
        self.temp.cleanup()

    def peers(self, repo):
        return task_state.links.load_links(pathlib.Path(repo))["peers"]

    def test_link_add_writes_both_repos(self):
        a, b = self.repos
        run_cli(a, "link", "add", "--peer", str(b), "--role", "backend",
                "--name", "BE", "--order", "1",
                "--self-role", "frontend", "--self-name", "FE")

        peers_a = self.peers(a)
        peers_b = self.peers(b)
        self.assertTrue(any(p["role"] == "backend" and p["name"] == "BE"
                            for p in peers_a))
        self.assertTrue(any(p["role"] == "frontend" and p["name"] == "FE"
                            for p in peers_b))
        # The peer path recorded in B must resolve back to A.
        self.assertTrue(any(pathlib.Path(p["path"]) == pathlib.Path(a).resolve()
                            for p in peers_b))
        self.assertTrue(any(pathlib.Path(p["path"]) == pathlib.Path(b).resolve()
                            for p in peers_a))

    def test_link_add_requires_self_role_when_missing(self):
        a, b = self.repos
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(a), "link", "add",
             "--peer", str(b), "--role", "backend"],
            capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("self-role", proc.stderr.lower())

    def test_link_list_shows_peers_sorted(self):
        a = self.repos[0]
        b = self.repos[1]
        temp2 = tempfile.TemporaryDirectory()
        try:
            c = make_temp_repos(temp2.name, 1)[0]
            run_cli(a, "link", "add", "--peer", str(b), "--role", "backend",
                    "--name", "BE", "--order", "2",
                    "--self-role", "frontend", "--self-name", "FE")
            run_cli(a, "link", "add", "--peer", str(c), "--role", "esp",
                    "--name", "ESP", "--order", "1",
                    "--self-role", "frontend", "--self-name", "FE")
            out = run_cli(a, "link", "list", "--json")
            data = json.loads(out)
            names = [p["name"] for p in data["peers"]]
            self.assertEqual(names, ["ESP", "BE"])
        finally:
            temp2.cleanup()

    def test_link_remove_removes_both_sides(self):
        a, b = self.repos
        run_cli(a, "link", "add", "--peer", str(b), "--role", "backend",
                "--name", "BE", "--self-role", "frontend", "--self-name", "FE")
        run_cli(a, "link", "remove", "--peer", str(b))
        self.assertEqual(self.peers(a), [])
        self.assertEqual(self.peers(b), [])

    def test_link_add_idempotent_no_duplicates(self):
        a, b = self.repos
        run_cli(a, "link", "add", "--peer", str(b), "--role", "backend",
                "--name", "BE", "--self-role", "frontend", "--self-name", "FE")
        run_cli(a, "link", "add", "--peer", str(b), "--role", "backend",
                "--name", "BE2", "--self-role", "frontend", "--self-name", "FE2")
        peers_a = self.peers(a)
        peers_b = self.peers(b)
        self.assertEqual(len(peers_a), 1)
        self.assertEqual(len(peers_b), 1)
        self.assertEqual(peers_a[0]["name"], "BE2")
        self.assertEqual(peers_b[0]["name"], "FE2")

    def test_link_add_rejects_self_link(self):
        a = self.repos[0]
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(a), "link", "add",
             "--peer", str(a), "--role", "backend",
             "--self-role", "frontend"],
            capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("itself", proc.stderr.lower())
        # No corruption: links.json must not have been written for a self-link.
        self.assertEqual(self.peers(a), [])

    def test_link_add_rejects_uninitialized_peer(self):
        a = self.repos[0]
        bogus = pathlib.Path(self.temp.name) / "not-a-repo"
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(a), "link", "add",
             "--peer", str(bogus), "--role", "backend",
             "--self-role", "frontend"],
            capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("initialized", proc.stderr.lower())
        self.assertFalse((bogus / ".planning" / "links.json").exists())
        self.assertFalse(bogus.exists())
        self.assertEqual(self.peers(a), [])


class ResolveLinkTargetTest(unittest.TestCase):
    """TASK-102 Task 5: cross-repo read-back resolver.

    `resolve_link_target` is the core "run AXON in the secondary repo, read the
    main repo" capability. It must be offline-safe: a peer that doesn't exist,
    isn't axon-initialized, or has corrupt state must never raise -- it degrades
    to an `available: False` marker with a `reason`."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp.cleanup()

    def test_resolve_link_target_offline_is_soft(self):
        repo = init_temp_repo(self.temp.name, "solo")
        res = task_state.resolve_link_target(
            repo, {"repo": "/no/such/repo", "taskId": "TASK-9"})
        self.assertFalse(res["available"])
        self.assertIn("reason", res)
        self.assertIsNotNone(res["reason"])
        self.assertEqual(res["repo"], "/no/such/repo")
        self.assertEqual(res["taskId"], "TASK-9")

    def test_resolve_link_target_uninitialized_peer_dir_is_soft(self):
        # A directory that exists but was never `axon:project init`-ed (no
        # .planning/state.json) must also degrade softly, not raise.
        repo = init_temp_repo(self.temp.name, "solo")
        uninitialized = pathlib.Path(self.temp.name) / "plain-dir"
        uninitialized.mkdir()
        res = task_state.resolve_link_target(
            repo, {"repo": str(uninitialized), "taskId": "TASK-1"})
        self.assertFalse(res["available"])
        self.assertIn("reason", res)

    def test_resolve_link_target_available_reads_status_and_spec(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        out = run_cli(b, "create", "--title", "Peer task", "--type", "feature",
                      "--preset", "full", env=env_b)
        peer_task_id = out.strip()
        (task_state.task_dir(b, peer_task_id)).mkdir(parents=True, exist_ok=True)
        (task_state.task_dir(b, peer_task_id) / "spec.md").write_text(
            "# spec\n", encoding="utf-8")

        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": peer_task_id})

        self.assertTrue(res["available"])
        self.assertIsNone(res["reason"])
        self.assertEqual(res["status"], "active")
        self.assertEqual(
            pathlib.Path(res["specPath"]).resolve(),
            (task_state.task_dir(b, peer_task_id) / "spec.md").resolve())

    def test_resolve_link_target_non_list_peer_file_scope_does_not_crash(self):
        """TASK-193 review round 2, Critical #1: a malformed peer record (an
        untrusted `state.json` on the read path) with a non-list `fileScope`
        must degrade, never raise -- this function's own docstring promises
        every peer read here is offline-safe."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer_task_id = run_cli(
            b, "create", "--title", "Peer task", "--type", "feature",
            "--preset", "full", env=env_b).strip()
        state = task_state.load_state(b)
        task_state.get_task(state, peer_task_id)["fileScope"] = 5
        task_state.save_state(b, state, state["revision"])

        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": peer_task_id})

        self.assertTrue(res["available"])
        self.assertEqual(res["fileScope"], [])

    def test_resolve_link_target_missing_peer_task_is_soft(self):
        a, b = make_temp_repos(self.temp.name, 2)
        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": "TASK-999"})
        self.assertFalse(res["available"])
        self.assertIn("reason", res)

    def test_resolve_link_target_corrupt_peer_state_is_soft(self):
        a, b = make_temp_repos(self.temp.name, 2)
        task_state.state_path(b).write_text("{not json", encoding="utf-8")
        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": "TASK-1"})
        self.assertFalse(res["available"])
        self.assertIn("reason", res)

    def test_resolve_link_target_malformed_peer_task_id_is_soft(self):
        # A valid, axon-initialized peer repo but a malformed taskId (e.g. from
        # a typo'd `--link-to "<repo>|task9|upstream"`) must degrade to
        # unavailable, not raise SystemExit via check_task_id()'s fail().
        a, b = make_temp_repos(self.temp.name, 2)
        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": "not-a-task-id"})
        self.assertFalse(res["available"])
        self.assertIn("reason", res)
        self.assertIsNotNone(res["reason"])
        self.assertIsNone(res["specPath"])
        self.assertIsNone(res["status"])

    def test_resolve_link_target_missing_task_id_is_soft(self):
        a, b = make_temp_repos(self.temp.name, 2)
        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve())})
        self.assertFalse(res["available"])
        self.assertIn("reason", res)

    def test_resolve_link_target_empty_task_id_is_soft(self):
        a, b = make_temp_repos(self.temp.name, 2)
        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": ""})
        self.assertFalse(res["available"])
        self.assertIn("reason", res)

    def test_reason_code_peer_repo_missing(self):
        repo = init_temp_repo(self.temp.name, "solo")
        res = task_state.resolve_link_target(
            repo, {"repo": "/no/such/repo", "taskId": "TASK-9"})
        self.assertEqual(res["reasonCode"], "peer-repo-missing")

    def test_reason_code_uninitialized_peer_is_repo_missing(self):
        repo = init_temp_repo(self.temp.name, "solo")
        plain = pathlib.Path(self.temp.name) / "plain-dir-rc"
        plain.mkdir()
        res = task_state.resolve_link_target(
            repo, {"repo": str(plain), "taskId": "TASK-1"})
        self.assertEqual(res["reasonCode"], "peer-repo-missing")

    def test_reason_code_peer_state_corrupt(self):
        a, b = make_temp_repos(self.temp.name, 2)
        task_state.state_path(b).write_text("{not json", encoding="utf-8")
        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": "TASK-1"})
        self.assertEqual(res["reasonCode"], "peer-state-corrupt")

    def test_reason_code_peer_state_corrupt_does_not_leak_error_to_stderr(self):
        # Vá M-1 vòng 3: `load_state` gọi `fail()` khi peer state hỏng, và
        # `fail()` in "ERROR: ..." ra stderr TRƯỚC KHI raise. Từ khi
        # `blocked_by` gọi hàm này trên đường nóng (list/report/transition/
        # resume), một dòng ERROR trần lọt ra là hồi quy im lặng: hàm này cam
        # kết "never raises, never shouts". Xoá `contextlib.redirect_stderr`
        # quanh lời gọi `load_state(peer_root)` sẽ làm test này đỏ dù giá trị
        # trả về vẫn đúng -- các test khác chỉ khẳng định trên dict, không
        # khẳng định trên stream.
        a, b = make_temp_repos(self.temp.name, 2)
        task_state.state_path(b).write_text("{not json", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            res = task_state.resolve_link_target(
                a, {"repo": str(pathlib.Path(b).resolve()), "taskId": "TASK-1"})
        self.assertEqual(res["reasonCode"], "peer-state-corrupt")
        self.assertEqual(err.getvalue(), "")

    def test_reason_code_peer_task_missing(self):
        a, b = make_temp_repos(self.temp.name, 2)
        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": "TASK-999"})
        self.assertEqual(res["reasonCode"], "peer-task-missing")

    def test_reason_code_link_malformed(self):
        repo = init_temp_repo(self.temp.name, "solo")
        res = task_state.resolve_link_target(
            repo, {"repo": "/tmp", "taskId": "task9"})
        self.assertEqual(res["reasonCode"], "link-malformed")

    def test_reason_code_is_none_when_available(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = run_cli(b, "create", "--title", "Peer", "--type", "feature",
                       "--preset", "full", env=env_b).strip()
        res = task_state.resolve_link_target(
            a, {"repo": str(pathlib.Path(b).resolve()), "taskId": peer})
        self.assertTrue(res["available"])
        self.assertIsNone(res["reasonCode"])

    def test_cache_reads_peer_state_once_per_repo(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        first = run_cli(b, "create", "--title", "One", "--type", "feature",
                        "--preset", "full", env=env_b).strip()
        second = run_cli(b, "create", "--title", "Two", "--type", "feature",
                         "--preset", "full", env=env_b).strip()
        peer_root = str(pathlib.Path(b).resolve())
        cache, calls = {}, []
        real_load = task_state.load_state

        def counting_load(root):
            calls.append(str(root))
            return real_load(root)

        with mock.patch.object(task_state, "load_state", counting_load):
            task_state.resolve_link_target(
                a, {"repo": peer_root, "taskId": first}, cache=cache)
            task_state.resolve_link_target(
                a, {"repo": peer_root, "taskId": second}, cache=cache)
        self.assertEqual(calls.count(peer_root), 1)

    def test_cache_does_not_freeze_a_failed_read(self):
        # Một lần đọc hỏng không được đóng băng thành "hỏng vĩnh viễn": cache chỉ
        # giữ kết quả THÀNH CÔNG.
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = run_cli(b, "create", "--title", "Peer", "--type", "feature",
                       "--preset", "full", env=env_b).strip()
        peer_root = str(pathlib.Path(b).resolve())
        good = task_state.state_path(b).read_text(encoding="utf-8")
        cache = {}
        task_state.state_path(b).write_text("{not json", encoding="utf-8")
        first = task_state.resolve_link_target(
            a, {"repo": peer_root, "taskId": peer}, cache=cache)
        self.assertEqual(first["reasonCode"], "peer-state-corrupt")
        task_state.state_path(b).write_text(good, encoding="utf-8")
        second = task_state.resolve_link_target(
            a, {"repo": peer_root, "taskId": peer}, cache=cache)
        self.assertTrue(second["available"])


class LinkBackrefWriteValidationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = init_temp_repo(self.temp.name, "owner")
        self.env = install_fake_github_identity(self.repo)
        self.task_id = run_cli(
            self.repo, "create", "--title", "Source task", "--preset", "full",
            env=self.env).strip()

    def tearDown(self):
        self.temp.cleanup()

    def test_new_backref_rejects_current_repo_as_peer(self):
        with contextlib.redirect_stderr(io.StringIO()) as error:
            with self.assertRaises(SystemExit):
                task_state.parse_link_to_backrefs(
                    self.repo, f"{self.repo}|{self.task_id}|upstream")
        self.assertIn("distinct AXON workspace", error.getvalue())

    def test_new_backref_rejects_nonexistent_nested_relative_peer(self):
        with contextlib.redirect_stderr(io.StringIO()) as error:
            with self.assertRaises(SystemExit):
                task_state.parse_link_to_backrefs(
                    self.repo, f"peer-app|{self.task_id}|upstream")
        self.assertIn("must not resolve inside", error.getvalue())
        self.assertIn(str(self.repo / "peer-app"), error.getvalue())

    def test_new_backref_rejects_registered_peer_with_missing_state(self):
        peer = init_temp_repo(self.temp.name, "peer")
        run_cli(self.repo, "link", "add", "--peer", str(peer), "--role", "backend",
                "--name", "Backend", "--self-role", "frontend",
                "--self-name", "Frontend")
        (peer / ".planning" / "state.json").unlink()

        with contextlib.redirect_stderr(io.StringIO()) as error:
            with self.assertRaises(SystemExit):
                task_state.parse_link_to_backrefs(
                    self.repo, f"{peer}|TASK-9|upstream")

        self.assertIn("registered peer is missing", error.getvalue())


class LinkShowCommandTest(unittest.TestCase):
    """TASK-102 Task 5: `link show TASK-N` prints back-ref read-back results."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp.cleanup()

    def test_link_show_json_reports_available_and_unavailable(self):
        a, b = make_temp_repos(self.temp.name, 2)
        run_cli(a, "link", "add", "--peer", str(b), "--role", "backend",
                "--name", "BE", "--self-role", "frontend", "--self-name", "FE")
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        peer_out = run_cli(b, "create", "--title", "Peer task",
                           "--type", "feature", "--preset", "full", env=env_b)
        peer_task_id = peer_out.strip()

        local_out = run_cli(
            a, "create", "--title", "Local task", "--type", "feature",
            "--preset", "full",
            "--link-to", f"{b}|{peer_task_id}|upstream", env=env_a)
        local_task_id = local_out.strip()

        out = run_cli(a, "link", "show", local_task_id, "--json", env=env_a)
        data = json.loads(out)
        self.assertEqual(len(data["links"]), 1)
        entry = data["links"][0]
        self.assertEqual(entry["link"]["taskId"], peer_task_id)
        self.assertTrue(entry["available"])
        self.assertEqual(entry["status"], "active")

    def test_link_show_unavailable_peer_does_not_raise(self):
        a = make_temp_repos(self.temp.name, 1)[0]
        env_a = install_fake_github_identity(a)
        local_out = run_cli(
            a, "create", "--title", "Local task", "--type", "feature",
            "--preset", "full", env=env_a)
        local_task_id = local_out.strip()
        # No links[] yet -- inject one directly via mutate to simulate an
        # existing back-ref to a peer that has since vanished.
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(
                a, local_task_id,
                lambda t, _s: t.__setitem__(
                    "links", [{"repo": "/no/such/repo", "taskId": "TASK-1",
                               "direction": "upstream", "role": None}]),
                "note")

        out = run_cli(a, "link", "show", local_task_id, "--json")
        data = json.loads(out)
        self.assertEqual(len(data["links"]), 1)
        entry = data["links"][0]
        self.assertFalse(entry["available"])
        self.assertIn("reason", entry)


class CrossRepoOrderTest(unittest.TestCase):
    """TASK-187 / TASK-240: downstream links enforce design gates (default plan).

    `direction` tả vai của NGƯỜI GIỮ link so với đích: mang `downstream` nghĩa là
    "tôi đi sau đích" nên bị chặn theo gate map; mang `upstream` nghĩa là "tôi đi
    trước đích" nên không bị chặn. Defaults: executing waits for peer plan.
    """

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp.cleanup()

    def link(self, peer_repo, task_id, direction="downstream"):
        return {"repo": str(pathlib.Path(peer_repo).resolve()), "taskId": task_id,
                "direction": direction, "role": None, "scopeSnapshotHash": None}

    def peer_with_offset_id(self, repo, env):
        """Tạo một task nháp trước, rồi task thật -- để id peer KHÁC id local.

        `make_temp_repos` cho hai repo mới nên task đầu ở cả hai đều là TASK-1;
        trùng id làm `assertIn(peer, stderr)` pass với bất kỳ lỗi nào của task
        local.
        """
        run_cli(repo, "create", "--title", "Filler", "--type", "feature",
                "--preset", "full", env=env)
        return run_cli(repo, "create", "--title", "Up", "--type", "feature",
                       "--preset", "full", env=env).strip()

    def complete(self, repo, task_id):
        state = task_state.load_state(repo)
        task = task_state.get_task(state, task_id)
        # `validate_state` từ chối `completed` mà thiếu step=done + result=merged.
        task["status"] = "completed"
        task["step"] = "done"
        task["result"] = "merged"
        task_state.save_state(repo, state, state["revision"])

    def test_downstream_blocks_early_peer_under_default_plan_gate(self):
        """Default executing→plan: peer still at draft/discuss blocks for any status."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        for status in ("active", "paused", "blocked", "failed"):
            with self.subTest(status=status):
                state = task_state.load_state(b)
                record = task_state.get_task(state, peer)
                record["status"] = status
                record["step"] = "discuss"
                if status == "blocked":
                    record["blockReason"] = "external"
                task_state.save_state(b, state, state["revision"])
                task = {"id": "TASK-1", "links": [self.link(b, peer)]}
                entries = task_state.cross_repo_blockers(a, task)
                self.assertEqual(len(entries), 1)
                self.assertTrue(entries[0]["blocking"])
                self.assertEqual(entries[0]["reasonCode"], "peer-gate-unmet")

    def test_downstream_ready_peer_does_not_block_under_defaults(self):
        """Peer step=ready satisfies plan even if status is paused (not completed)."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        state = task_state.load_state(b)
        record = task_state.get_task(state, peer)
        record["status"] = "paused"
        record["step"] = "ready"
        task_state.save_state(b, state, state["revision"])
        task = {"id": "TASK-1", "links": [self.link(b, peer)]}
        entries = task_state.cross_repo_blockers(a, task)
        self.assertFalse(entries[0]["blocking"])

    def test_downstream_completed_gate_blocks_until_completed(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        state = task_state.load_state(b)
        task_state.get_task(state, peer)["step"] = "ready"
        task_state.save_state(b, state, state["revision"])
        link = self.link(b, peer)
        link["gates"] = {"executing": "completed"}
        task = {"id": "TASK-1", "links": [link]}
        entries = task_state.cross_repo_blockers(a, task)
        self.assertTrue(entries[0]["blocking"])
        self.assertEqual(entries[0]["reasonCode"], "peer-not-completed")
        self.complete(b, peer)
        entries2 = task_state.cross_repo_blockers(a, task)
        self.assertFalse(entries2[0]["blocking"])

    def test_downstream_completed_does_not_block(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        self.complete(b, peer)
        task = {"id": "TASK-1", "links": [self.link(b, peer)]}
        entries = task_state.cross_repo_blockers(a, task)
        self.assertFalse(entries[0]["blocking"])

    def test_upstream_direction_never_blocks(self):
        # Chiều đối xứng: task điều phối mang `upstream` trỏ sang stub của nó và
        # KHÔNG được bị chặn bởi chính stub đó.
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        task = {"id": "TASK-1", "links": [self.link(b, peer, "upstream")]}
        self.assertEqual(task_state.cross_repo_blockers(a, task), [])

    def test_group_a_missing_repo_is_soft(self):
        a = init_temp_repo(self.temp.name, "solo")
        task = {"id": "TASK-1", "links": [self.link("/no/such/repo", "TASK-9")]}
        entries = task_state.cross_repo_blockers(a, task)
        self.assertFalse(entries[0]["blocking"])
        self.assertTrue(entries[0]["soft"])

    def test_group_b_corrupt_state_blocks(self):
        a, b = make_temp_repos(self.temp.name, 2)
        task_state.state_path(b).write_text("{not json", encoding="utf-8")
        task = {"id": "TASK-1", "links": [self.link(b, "TASK-1")]}
        entries = task_state.cross_repo_blockers(a, task)
        self.assertTrue(entries[0]["blocking"])
        self.assertFalse(entries[0]["soft"])

    def test_group_c_missing_peer_task_blocks(self):
        a, b = make_temp_repos(self.temp.name, 2)
        task = {"id": "TASK-1", "links": [self.link(b, "TASK-999")]}
        self.assertTrue(task_state.cross_repo_blockers(a, task)[0]["blocking"])

    def test_group_d_malformed_link_blocks(self):
        a = init_temp_repo(self.temp.name, "solo")
        task = {"id": "TASK-1", "links": [
            {"repo": "/tmp", "taskId": "task9", "direction": "downstream"}]}
        self.assertTrue(task_state.cross_repo_blockers(a, task)[0]["blocking"])

    def test_task_without_links_is_unaffected(self):
        a = init_temp_repo(self.temp.name, "solo")
        self.assertEqual(task_state.cross_repo_blockers(a, {"id": "TASK-1"}), [])

    def test_blocked_by_includes_cross_repo_label(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        task = {"id": "TASK-1", "links": [self.link(b, peer)], "dependsOn": []}
        blockers = task_state.blocked_by(task_state.load_state(a), a, task)
        self.assertTrue(any(peer in value for value in blockers))

    def ready_task_linked_to(self, repo, env, peer_repo, peer_id):
        task_id = run_cli(repo, "create", "--title", "Down", "--type", "feature",
                          "--preset", "fast-track", env=env).strip()
        run_cli(repo, "update", task_id, "--link-to",
                f"{pathlib.Path(peer_repo).resolve()}|{peer_id}|downstream", env=env)
        return task_id

    def test_eligible_next_excludes_a_cross_repo_blocked_task(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        mine = self.ready_task_linked_to(a, env_a, b, peer)
        state = task_state.load_state(a)
        self.assertNotIn(
            mine, [t["id"] for t in task_state.eligible_next(state, a)])
        self.complete(b, peer)
        state = task_state.load_state(a)
        self.assertIn(
            mine, [t["id"] for t in task_state.eligible_next(state, a)])

    def test_eligible_next_reads_each_peer_repo_once(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        for _ in range(3):
            self.ready_task_linked_to(a, env_a, b, peer)
        peer_root = str(pathlib.Path(b).resolve())
        state = task_state.load_state(a)
        calls = []
        real_load = task_state.load_state

        def counting_load(root):
            calls.append(str(root))
            return real_load(root)

        with mock.patch.object(task_state, "load_state", counting_load):
            task_state.eligible_next(state, a)
        self.assertEqual(calls.count(peer_root), 1)

    def test_cmd_list_reads_each_peer_repo_once(self):
        """`list` phải đọc mỗi repo peer ĐÚNG một lần, không phải hai."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        for _ in range(3):
            self.ready_task_linked_to(a, env_a, b, peer)
        peer_root = str(pathlib.Path(b).resolve())
        args = task_state.argparse.Namespace(
            repo=str(a), all=False, archived=False, ready=False, open=False,
            status=None, owner=None, json=False, context=None)
        calls = []
        real_load = task_state.load_state

        def counting_load(root):
            calls.append(str(root))
            return real_load(root)

        with mock.patch.object(task_state, "load_state", counting_load):
            with contextlib.redirect_stdout(io.StringIO()):
                task_state.cmd_list(args)
        self.assertEqual(calls.count(peer_root), 1)

    def test_report_shows_the_short_blocker_label(self):
        """Nhãn phải ĐỌC ĐƯỢC trong cột BLOCKERS rộng 14 của `report`."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        self.ready_task_linked_to(a, env_a, b, peer)
        report = task_state.report_data(a)
        blockers = [value for row in report["tasks"]
                    for value in row.get("blockers", [])]
        expected = f"{peer}@{pathlib.Path(b).name}"
        self.assertIn(expected, blockers)
        self.assertNotIn(" @ ", expected)

    def blocked_pair(self):
        """(repo_a, task_id, repo_b, peer_id) — A blocked: peer lacks plan under defaults."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        mine = self.ready_task_linked_to(a, env_a, b, peer)
        for gate in ("scope", "beforeExecute"):
            run_cli(a, "approval", mine, "--gate", gate, "--decision", "approved",
                    "--by", "user", env=env_a)
        return a, mine, b, peer

    def transition_executing(self, repo, task_id, *extra):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(repo), "transition",
             task_id, "--to", "executing", *extra],
            capture_output=True, text=True, env=dict(os.environ))

    def test_transition_to_executing_is_refused(self):
        a, mine, b, peer = self.blocked_pair()
        proc = self.transition_executing(a, mine)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(str(pathlib.Path(b).resolve()), proc.stderr)
        self.assertIn(peer, proc.stderr)

    def test_transition_to_executing_is_refused_even_with_force(self):
        a, mine, b, peer = self.blocked_pair()
        proc = self.transition_executing(a, mine, "--force")
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn(str(pathlib.Path(b).resolve()), proc.stderr)
        step = task_state.get_task(task_state.load_state(a), mine)["step"]
        self.assertEqual(step, "ready")

    def test_blocker_message_names_the_repair_command(self):
        # Pin the FULL repair message verbatim, not just "--link-to": this is the
        # sole escape hatch (no --force override exists), so a mangled verb,
        # dropped quote, or unbalanced backtick would strand the user while a
        # loose substring check stayed green (TASK-187 round 2 finding #4).
        a, mine, b, peer = self.blocked_pair()
        proc = self.transition_executing(a, mine)
        self.assertIn(
            f'drop the link with `update {mine} --unlink "<repo>|<taskId>"` '
            f'(then `update {mine} --link-to "<repo>|<taskId>|<direction>"` to repoint it)',
            proc.stderr)

    def test_group_a_warns_on_the_real_executing_path(self):
        """Nhóm A cho đi tiếp NHƯNG phải phát cảnh báo trên chính đường transition."""
        a = init_temp_repo(self.temp.name, "solo")
        env_a = install_fake_github_identity(a)
        mine = run_cli(a, "create", "--title", "Down", "--type", "feature",
                       "--preset", "fast-track", env=env_a).strip()
        state = task_state.load_state(a)
        task_state.get_task(state, mine)["links"] = [
            {"repo": "/no/such/repo", "taskId": "TASK-9",
             "direction": "downstream", "role": None, "scopeSnapshotHash": None}]
        task_state.save_state(a, state, state["revision"])
        for gate in ("scope", "beforeExecute"):
            run_cli(a, "approval", mine, "--gate", gate, "--decision", "approved",
                    "--by", "user", env=env_a)
        run_cli(a, "lease", mine, "acquire", "--holder", "t-187", env=env_a)
        proc = self.transition_executing(a, mine)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[axon]", proc.stderr)
        self.assertIn("TASK-9", proc.stderr)
        # Pin the phrase itself (TASK-187 round 2 finding #5), not just "[axon]"
        # + the id: the whole point of the reword was making explicit that
        # ordering was NOT checked for this link.
        self.assertIn("cross-repo order was NOT checked for that link", proc.stderr)

    def test_hard_blocker_and_unreadable_peer_both_report(self):
        """Vá M-3 vòng 2: cảnh báo nhóm A không được bị `fail()` của một link
        chặn cứng khác nuốt mất. Task có HAI link: một chặn cứng (peer active),
        một nhóm A (repo không đọc được) -- cả hai phải cùng xuất hiện."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        mine = self.ready_task_linked_to(a, env_a, b, peer)
        state = task_state.load_state(a)
        task_state.get_task(state, mine)["links"].append(
            {"repo": "/no/such/repo", "taskId": "TASK-9",
             "direction": "downstream", "role": None, "scopeSnapshotHash": None})
        task_state.save_state(a, state, state["revision"])
        for gate in ("scope", "beforeExecute"):
            run_cli(a, "approval", mine, "--gate", gate, "--decision", "approved",
                    "--by", "user", env=env_a)
        proc = self.transition_executing(a, mine)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(peer, proc.stderr)
        self.assertIn("[axon]", proc.stderr)
        self.assertIn("TASK-9", proc.stderr)

    def test_shared_cache_across_both_guards_reads_the_peer_once(self):
        """Vá M-6 vòng 2: `enforce_cross_repo_order` và `enforce_transition_guards`
        phải dùng CHUNG cache trên đường không-force, không phải đọc peer hai lần
        cho cùng một task. `transition_executing` chạy qua subprocess nên không mock
        được `load_state` của tiến trình con -- gọi trực tiếp trong-process, đúng
        khuôn `cmd_transition` (task_state.py) dùng: một `link_cache` cho cả hai
        lời gọi guard."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        peer = self.peer_with_offset_id(b, env_b)
        self.complete(b, peer)
        peer_root = str(pathlib.Path(b).resolve())
        task = {"id": "TASK-1", "status": "active", "links": [self.link(b, peer)],
                "dependsOn": []}
        calls = []
        real_load = task_state.load_state

        def counting_load(root):
            calls.append(str(root))
            return real_load(root)

        with mock.patch.object(task_state, "load_state", counting_load):
            link_cache: dict = {}
            task_state.enforce_cross_repo_order(a, task, cache=link_cache)
            task_state.blocked_by({"tasks": []}, a, task, cache=link_cache)
        self.assertEqual(calls.count(peer_root), 1)

    def test_resume_without_force_reports_the_cross_repo_blocker(self):
        a, mine, b, peer = self.blocked_pair()
        env_a = dict(os.environ)
        subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(a), "pause", mine],
            capture_output=True, text=True, env=env_a, check=True)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(a), "resume", mine],
            capture_output=True, text=True, env=env_a)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(peer, proc.stderr)


class AffectedRepositoriesIntegrationTest(unittest.TestCase):
    """TASK-193 mục 47: fixture hai-repo THẬT cho `affected_repositories` +
    `enforce_ship_evidence` -- không mock `resolve_link_target`/`load_state`, đi
    qua đúng CLI `create --link-to ...|contract` rồi gọi thẳng hàm engine, khác
    với `EnforceShipEvidenceCrossRepoTest` (cô lập bằng mock) đã có."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp.cleanup()

    def test_explicit_contract_link_gates_ship_and_propagates_peer_drift(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        task_a = run_cli(a, "create", "--title", "Upstream API", "--type", "feature",
                         "--preset", "full", env=env_a).strip()
        task_b = run_cli(
            b, "create", "--title", "Downstream consumer", "--type", "feature",
            "--preset", "full", "--link-to",
            f"{pathlib.Path(a).resolve()}|{task_a}|upstream|contract",
            env=env_b).strip()

        record_b = task_state.get_task(task_state.load_state(b), task_b)
        affected = task_state.affected_repositories(pathlib.Path(b), record_b)
        self.assertTrue(affected["crossRepoRequired"])
        self.assertEqual(
            [entry["reasonCode"] for entry in affected["affectedRepos"]],
            ["owner", "linked-contract"])
        self.assertEqual(affected["affectedRepos"][1]["taskId"], task_a)

        # Peer A carries no evidence yet -> B's ship gate fails closed.
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                task_state.enforce_ship_evidence(pathlib.Path(b), record_b)

        advance_to_review(a, task_a)
        advance_to_review(b, task_b)
        make_shippable(a, task_a)
        make_shippable(b, task_b)
        record_b = task_state.get_task(task_state.load_state(b), task_b)
        task_state.enforce_ship_evidence(pathlib.Path(b), record_b)  # does not raise

        # TASK-193 mục 45: "coordinator-repo-only tests are insufficient" -- both
        # peers ran their own worktree execution (`make_shippable` puts each task
        # in `executionScope=worktree`), so assert each side's own recorded
        # evidence binds to ITS OWN repo_root/task_id/head/base, not the other's.
        record_a = task_state.get_task(task_state.load_state(a), task_a)
        review_a = record_a["evidence"]["review"]
        review_b = record_b["evidence"]["review"]
        self.assertNotEqual(review_a["bindingHash"], review_b["bindingHash"])
        for repo_path, task_id, record in (
                (a, task_a, record_a), (b, task_b, record_b)):
            workspace = task_state.inspect_task_workspace(pathlib.Path(repo_path), record)
            snapshot = task_state.evidence_binding_snapshot(
                pathlib.Path(repo_path), record, workspace, [])
            self.assertEqual(snapshot["repoRoot"],
                             str(task_state.control_root(pathlib.Path(repo_path))))
            self.assertEqual(snapshot["taskId"], task_id)
            self.assertEqual(snapshot["taskHeadSha"], workspace["headSha"])

        # A changes after B verified against it: A's own evidence goes stale, and
        # that staleness must propagate to block B's ship gate again.
        (pathlib.Path(a) / "drift.txt").write_text("drift")
        subprocess.run(["git", "-C", str(a), "add", "drift.txt"], check=True)
        subprocess.run(["git", "-C", str(a), "commit", "-q", "-m", "drift"], check=True)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                task_state.enforce_ship_evidence(pathlib.Path(b), record_b)

    def spec_ship_pair(self, link_suffix, approve_peer_spec):
        """TASK-499: B (shippable) links A as a contract; A has no evidence.

        Returns (b, record_b) so a test can run B's ship gate directly."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        task_a = run_cli(a, "create", "--title", "Upstream API", "--type", "feature",
                         "--preset", "full", env=env_a).strip()
        if approve_peer_spec:
            run_cli(a, "approval", task_a, "--gate", "scope", "--decision",
                    "approved", "--by", "user", env=env_a)
            run_cli(a, "transition", task_a, "--to", "discuss", env=env_a)
            task_dir = pathlib.Path(a) / ".planning" / "tasks" / task_a
            (task_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
            for gate in ("design", "spec"):
                run_cli(a, "approval", task_a, "--gate", gate, "--decision",
                        "approved", "--by", "user", env=env_a)
        task_b = run_cli(
            b, "create", "--title", "Downstream consumer", "--type", "feature",
            "--preset", "full", "--link-to",
            f"{pathlib.Path(a).resolve()}|{task_a}|upstream|contract{link_suffix}",
            env=env_b).strip()
        advance_to_review(b, task_b)
        make_shippable(b, task_b)
        return pathlib.Path(b), task_state.get_task(task_state.load_state(b), task_b)

    def ship_gate_stderr(self, b, record_b):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                task_state.enforce_ship_evidence(b, record_b)
        return err.getvalue()

    def test_spec_ship_gate_accepts_approved_peer_spec_without_peer_evidence(self):
        b, record_b = self.spec_ship_pair("|gates:spec->ship", approve_peer_spec=True)
        self.assertEqual(record_b["links"][0]["gates"], {"ship": "spec"})
        task_state.enforce_ship_evidence(b, record_b)  # does not raise

    def test_contract_link_without_spec_ship_gate_still_needs_peer_evidence(self):
        b, record_b = self.spec_ship_pair("", approve_peer_spec=True)
        stderr = self.ship_gate_stderr(b, record_b)
        self.assertIn("evidence is stale", stderr)
        self.assertIn("gates:spec->ship", stderr)

    def test_spec_ship_gate_blocks_while_peer_spec_unapproved(self):
        b, record_b = self.spec_ship_pair("|gates:spec->ship", approve_peer_spec=False)
        stderr = self.ship_gate_stderr(b, record_b)
        self.assertIn("evidence is stale", stderr)
        self.assertIn("spec->ship needs the peer spec approved", stderr)

    def test_missing_peer_task_blocks_ship_even_with_readable_repo(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_b = install_fake_github_identity(b)
        task_b = run_cli(
            b, "create", "--title", "Downstream", "--type", "feature",
            "--preset", "full", "--link-to",
            f"{pathlib.Path(a).resolve()}|TASK-999|upstream|contract",
            env=env_b).strip()
        advance_to_review(b, task_b)
        make_shippable(b, task_b)
        record_b = task_state.get_task(task_state.load_state(b), task_b)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                task_state.enforce_ship_evidence(pathlib.Path(b), record_b)

    def test_corrupt_peer_state_blocks_ship(self):
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        task_a = run_cli(a, "create", "--title", "Upstream", "--type", "feature",
                         "--preset", "full", env=env_a).strip()
        task_b = run_cli(
            b, "create", "--title", "Downstream", "--type", "feature",
            "--preset", "full", "--link-to",
            f"{pathlib.Path(a).resolve()}|{task_a}|upstream|contract",
            env=env_b).strip()
        advance_to_review(b, task_b)
        make_shippable(b, task_b)
        task_state.state_path(pathlib.Path(a)).write_text("{not json", encoding="utf-8")
        record_b = task_state.get_task(task_state.load_state(b), task_b)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                task_state.enforce_ship_evidence(pathlib.Path(b), record_b)


class LinkScopeAndStatusTest(unittest.TestCase):
    """TASK-179: `link show` surfaces whether a peer task is still open (`peerOpen`) and
    whether this task's approved scope has drifted since the peer link was created
    (`scopeStale`), so a follow-up on a linked task is no longer purely tribal knowledge.

    The peer gate (`commands/task.md`) links a task **immediately after `create`** -- while
    it is still at `draft`, before `scope` is ever approved. So the realistic ordering these
    tests drive is link-first, approve-scope-later, not the other way around."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp.cleanup()

    def _linked_pair(self):
        """Create a source task in repo A (still at draft, scope not approved), a peer stub
        in repo B, and record the reverse back-ref on the source task via `update --link-to`
        -- the realistic peer-gate ordering, and the only path that ever stamps
        `scopeSnapshotHash` (see task_state.py's `cmd_update`)."""
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        source_out = run_cli(a, "create", "--title", "Source task", "--type", "feature",
                             "--preset", "full", env=env_a)
        source_id = source_out.strip()
        peer_out = run_cli(b, "create", "--title", "Peer stub", "--type", "feature",
                           "--preset", "fast-track",
                           "--link-to", f"{a}|{source_id}|downstream", env=env_b)
        peer_id = peer_out.strip()
        run_cli(a, "update", source_id, "--link-to", f"{b}|{peer_id}|upstream", env=env_a)
        return a, b, source_id, peer_id

    def _backref(self, repo, task_id, peer_id):
        state = task_state.load_state(pathlib.Path(repo))
        task = task_state.task_map(state)[task_id]
        return next(link for link in task["links"] if link["taskId"] == peer_id)

    def _links(self, repo, task_id):
        state = task_state.load_state(pathlib.Path(repo))
        return task_state.task_map(state)[task_id].get("links") or []

    def test_update_unlink_removes_contract_link(self):
        # TASK-197: `--link-to` only appends; a contract link had no removal path and
        # blocked ship forever once the peer went stale.
        a, b, source_id, peer_id = self._linked_pair()
        run_cli(a, "update", source_id, "--link-to", f"{b}|{peer_id}|upstream|contract")
        self.assertTrue(any(link.get("contractDependency")
                            for link in self._links(a, source_id)))
        out = run_cli(a, "update", source_id, "--unlink", f"{b}|{peer_id}")
        # TASK-272: `--link-to` upserts by (repo, taskId), so the contract link replaced
        # the plain one and a single entry goes.
        self.assertIn("unlinked 1 link(s)", out)
        self.assertEqual(self._links(a, source_id), [])
        # Removing a contract link turns off a ship gate -- the history must name it.
        events_path = pathlib.Path(a) / ".planning" / "tasks" / source_id / "events.jsonl"
        last = json.loads(events_path.read_text().splitlines()[-1])
        self.assertEqual(len(last["unlinked"]), 1)
        self.assertEqual({entry["taskId"] for entry in last["unlinked"]}, {peer_id})
        self.assertIn(True, [entry["contractDependency"] for entry in last["unlinked"]])

    def test_update_unlink_unknown_target_fails_without_change(self):
        a, b, source_id, _peer_id = self._linked_pair()
        before = self._links(a, source_id)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(a), "update", source_id,
             "--unlink", f"{b}|TASK-999"],
            capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("not found", proc.stderr)
        # The error lists the stored repo|taskId values so the user can copy one.
        self.assertIn(f"existing links: {before[0]['repo']}|{before[0]['taskId']}",
                      proc.stderr)
        self.assertEqual(self._links(a, source_id), before)

    def test_update_unlink_and_link_to_repoint_in_one_call(self):
        # TASK-196: unlink must run before --link-to, else the replacement link for the
        # same repo|taskId is removed together with the old one.
        a, b, source_id, peer_id = self._linked_pair()
        out = run_cli(a, "update", source_id, "--unlink", f"{b}|{peer_id}",
                      "--link-to", f"{b}|{peer_id}|upstream|contract")
        self.assertIn("unlinked 1 link(s)", out)
        links = self._links(a, source_id)
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["taskId"], peer_id)
        self.assertTrue(links[0].get("contractDependency"))

    def test_update_unlink_works_after_peer_directory_is_gone(self):
        a, b, source_id, peer_id = self._linked_pair()
        peer_path = self._backref(a, source_id, peer_id)["repo"]
        shutil.rmtree(b)
        run_cli(a, "update", source_id, "--unlink", f"{peer_path}|{peer_id}")
        self.assertEqual(self._links(a, source_id), [])

    def test_update_link_to_does_not_stamp_before_scope_is_approved(self):
        a, _b, source_id, peer_id = self._linked_pair()
        self.assertIsNone(self._backref(a, source_id, peer_id)["scopeSnapshotHash"])

    def test_link_show_scope_stale_null_before_scope_is_ever_approved(self):
        a, _b, source_id, peer_id = self._linked_pair()
        out = run_cli(a, "link", "show", source_id, "--json")
        entry = next(e for e in json.loads(out)["links"] if e["link"]["taskId"] == peer_id)
        self.assertIsNone(entry["scopeStale"])

    def test_first_scope_approval_backfills_snapshot_and_is_not_stale(self):
        # TASK-179 review, Critical #2: a title-based fallback used to latch `scopeStale`
        # to `true` the moment scope was first approved post-linking -- the common case,
        # since the peer gate always links before scope exists. The fix backfills the
        # baseline snapshot at the first real scope note instead of guessing from title,
        # so this -- the realistic, most common transition -- must NOT read as drift.
        a, _b, source_id, peer_id = self._linked_pair()
        run_cli(a, "approval", source_id, "--gate", "scope", "--decision", "approved",
                "--by", "user", "--note", "Original scope note")
        backref = self._backref(a, source_id, peer_id)
        expected = task_state.hashlib.sha256(b"Original scope note").hexdigest()[:12]
        self.assertEqual(backref["scopeSnapshotHash"], expected)
        out = run_cli(a, "link", "show", source_id, "--json")
        entry = next(e for e in json.loads(out)["links"] if e["link"]["taskId"] == peer_id)
        self.assertIs(entry["scopeStale"], False)

    def test_link_show_scope_stale_true_after_scope_note_changes_again(self):
        a, _b, source_id, peer_id = self._linked_pair()
        run_cli(a, "approval", source_id, "--gate", "scope", "--decision", "approved",
                "--by", "user", "--note", "Original scope note")
        run_cli(a, "approval", source_id, "--gate", "scope", "--decision", "approved",
                "--by", "user", "--note", "Reworded, different scope note")
        out = run_cli(a, "link", "show", source_id, "--json")
        entry = next(e for e in json.loads(out)["links"] if e["link"]["taskId"] == peer_id)
        self.assertIs(entry["scopeStale"], True)

    def test_link_show_scope_stale_null_after_scope_rejection(self):
        # Review round 2: `approved_scope_note` must gate on decision=="approved", so after a
        # rejection there is no currently-approved note to compare the stored baseline
        # against. The honest tri-state answer is `null` ("no current data"), not `true`
        # (which would misread "no approved note right now" as "the approved scope changed")
        # and not `false` (which would misread it as "confirmed unchanged" when we can't
        # actually tell -- the previously-approved note is gone, overwritten by the rejection
        # record, since approvals["scope"] holds only the latest decision).
        a, _b, source_id, peer_id = self._linked_pair()
        run_cli(a, "approval", source_id, "--gate", "scope", "--decision", "approved",
                "--by", "user", "--note", "Original scope note")
        run_cli(a, "approval", source_id, "--gate", "scope", "--decision", "rejected",
                "--by", "user", "--note", "Not this, try again")
        out = run_cli(a, "link", "show", source_id, "--json")
        entry = next(e for e in json.loads(out)["links"] if e["link"]["taskId"] == peer_id)
        self.assertIsNone(entry["scopeStale"])

    def test_link_show_scope_stale_null_when_no_snapshot_recorded(self):
        # A back-ref created via `create --link-to` (the peer-stub side) never gets a
        # scopeSnapshotHash directly -- only `update --link-to` (or a later scope-gate
        # backfill) on the source task stamps one.
        a, b = make_temp_repos(self.temp.name, 2)
        env_a = install_fake_github_identity(a)
        env_b = install_fake_github_identity(b)
        peer_out = run_cli(b, "create", "--title", "Peer task", "--type", "feature",
                           "--preset", "full", env=env_b)
        peer_id = peer_out.strip()
        local_out = run_cli(
            a, "create", "--title", "Local task", "--type", "feature",
            "--preset", "full", "--link-to", f"{b}|{peer_id}|upstream", env=env_a)
        local_id = local_out.strip()
        out = run_cli(a, "link", "show", local_id, "--json")
        entry = json.loads(out)["links"][0]
        self.assertIsNone(entry["scopeStale"])

    def test_link_show_peer_open_true_while_peer_not_completed(self):
        a, _b, source_id, peer_id = self._linked_pair()
        out = run_cli(a, "link", "show", source_id, "--json")
        entry = next(e for e in json.loads(out)["links"] if e["link"]["taskId"] == peer_id)
        self.assertIs(entry["peerOpen"], True)

    def test_link_show_peer_open_false_once_peer_completed(self):
        a, b, source_id, peer_id = self._linked_pair()

        def mark_completed(task, _state):
            task["status"] = "completed"
            task["step"] = "done"
            task["result"] = "merged"

        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(pathlib.Path(b), peer_id, mark_completed, "note")
        out = run_cli(a, "link", "show", source_id, "--json")
        entry = next(e for e in json.loads(out)["links"] if e["link"]["taskId"] == peer_id)
        self.assertIs(entry["peerOpen"], False)

    def test_link_show_peer_open_false_when_peer_unavailable(self):
        a = make_temp_repos(self.temp.name, 1)[0]
        env_a = install_fake_github_identity(a)
        local_out = run_cli(
            a, "create", "--title", "Local task", "--type", "feature",
            "--preset", "full", env=env_a)
        local_id = local_out.strip()
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(
                a, local_id,
                lambda t, _s: t.__setitem__(
                    "links", [{"repo": "/no/such/repo", "taskId": "TASK-1",
                               "direction": "upstream", "role": None}]),
                "note")
        out = run_cli(a, "link", "show", local_id, "--json")
        entry = json.loads(out)["links"][0]
        self.assertIs(entry["available"], False)
        self.assertIs(entry["peerOpen"], False)

    def test_link_show_human_readable_flags_both_markers(self):
        a, _b, source_id, peer_id = self._linked_pair()
        run_cli(a, "approval", source_id, "--gate", "scope", "--decision", "approved",
                "--by", "user", "--note", "Original scope note")
        run_cli(a, "approval", source_id, "--gate", "scope", "--decision", "approved",
                "--by", "user", "--note", "Reworded, different scope note")
        out = run_cli(a, "link", "show", source_id)
        self.assertIn("peer open", out)
        self.assertIn("scope changed since link", out)
        self.assertIn("[peer open, scope changed since link]", out)

    def test_link_show_human_readable_no_markers_before_scope_approved(self):
        a, b, source_id, peer_id = self._linked_pair()

        def mark_completed(task, _state):
            task["status"] = "completed"
            task["step"] = "done"
            task["result"] = "merged"

        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(pathlib.Path(b), peer_id, mark_completed, "note")
        out = run_cli(a, "link", "show", source_id)
        self.assertNotIn("peer open", out)
        self.assertNotIn("scope changed since link", out)

    def test_link_show_human_readable_no_markers_when_both_flags_false(self):
        # The False/False combination specifically -- peer completed *and* scope approved
        # once with no further change -- not merely peerOpen=False/scopeStale=None as in the
        # test above (review round 2, N5).
        a, b, source_id, peer_id = self._linked_pair()
        run_cli(a, "approval", source_id, "--gate", "scope", "--decision", "approved",
                "--by", "user", "--note", "Original scope note")

        def mark_completed(task, _state):
            task["status"] = "completed"
            task["step"] = "done"
            task["result"] = "merged"

        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(pathlib.Path(b), peer_id, mark_completed, "note")
        out = run_cli(a, "link", "show", source_id, "--json")
        entry = next(e for e in json.loads(out)["links"] if e["link"]["taskId"] == peer_id)
        self.assertIs(entry["peerOpen"], False)
        self.assertIs(entry["scopeStale"], False)
        text_out = run_cli(a, "link", "show", source_id)
        self.assertNotIn("peer open", text_out)
        self.assertNotIn("scope changed since link", text_out)
        self.assertNotIn("[", text_out)


class ReportPeersTest(unittest.TestCase):
    """TASK-102 Task 7: `report --peers` -- opt-in cross-repo aggregation.

    Without `--peers`, `report` output must be byte-for-byte unchanged (the
    gateway invariant), even in a repo that already has a links.json. With
    `--peers`, each linked peer is summarized (or shown as unavailable) and
    a bad peer must never crash the command."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp.cleanup()

    def test_report_without_peers_flag_is_unchanged_with_links_present(self):
        a, b = make_temp_repos(self.temp.name, 2)
        run_cli(a, "link", "add", "--peer", str(b), "--role", "backend",
                "--name", "BE", "--self-role", "frontend", "--self-name", "FE")

        baseline_text = run_cli(a, "report")
        baseline_json = json.loads(run_cli(a, "report", "--json"))

        # Re-run: with links.json present, output must be identical to a repo
        # with no links at all -- proving the flag (not the manifest's mere
        # existence) gates any peer behavior.
        again_text = run_cli(a, "report")
        again_json = json.loads(run_cli(a, "report", "--json"))

        self.assertEqual(baseline_text, again_text)
        self.assertEqual(baseline_json, again_json)
        self.assertNotIn("peers", baseline_json)
        self.assertNotIn("\nPeers:", baseline_text)

    def test_report_peers_flag_lists_available_peer(self):
        a, b = make_temp_repos(self.temp.name, 2)
        run_cli(a, "link", "add", "--peer", str(b), "--role", "backend",
                "--name", "BE", "--order", "1",
                "--self-role", "frontend", "--self-name", "FE")
        env_b = install_fake_github_identity(b)
        run_cli(b, "create", "--title", "Peer task", "--type", "feature",
                "--preset", "full", env=env_b)

        data = json.loads(run_cli(a, "report", "--peers", "--json"))
        self.assertIn("peers", data)
        self.assertEqual(len(data["peers"]), 1)
        peer = data["peers"][0]
        self.assertEqual(peer["name"], "BE")
        self.assertEqual(peer["role"], "backend")
        self.assertTrue(peer["available"])
        self.assertEqual(peer["openTasks"], 1)

        text = run_cli(a, "report", "--peers")
        self.assertIn("Peers:", text)
        self.assertIn("BE (backend)", text)
        self.assertIn("openTasks=1", text)

    def test_report_peers_flag_shows_unavailable_peer_without_crashing(self):
        a = make_temp_repos(self.temp.name, 1)[0]
        # Register a peer pointing at a path that doesn't exist -- simulates
        # an offline/removed peer -- directly via the manifest module so we
        # don't need a second real repo for this case.
        task_state.links.add_peer(
            pathlib.Path(a), role="backend", path="/no/such/peer-repo",
            name="Ghost", order=1)

        data = json.loads(run_cli(a, "report", "--peers", "--json"))
        self.assertEqual(len(data["peers"]), 1)
        peer = data["peers"][0]
        self.assertFalse(peer["available"])
        self.assertIn("reason", peer)
        self.assertIsNotNone(peer["reason"])

        text = run_cli(a, "report", "--peers")
        self.assertIn("Ghost (backend): unavailable:", text)

    def test_report_peers_with_no_links_shows_empty_list(self):
        a = make_temp_repos(self.temp.name, 1)[0]
        data = json.loads(run_cli(a, "report", "--peers", "--json"))
        self.assertEqual(data["peers"], [])
        text = run_cli(a, "report", "--peers")
        self.assertIn("no linked peers", text)


class InlineModeDefaultBranchGuardTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = init_temp_repo(self.temp.name, "solo")
        self.env = install_fake_github_identity(self.repo)

    def tearDown(self):
        self.temp.cleanup()

    def test_progress_fails_on_inline_task_when_not_in_executing_step(self):
        out = run_cli(self.repo, "create", "--title", "Inline Guard Test", "--preset", "full", env=self.env)
        task_id = out.strip()
        run_cli(self.repo, "approval", task_id, "--gate", "scope", "--decision", "approved", "--by", "user", "--note", "scope ok")
        run_cli(self.repo, "transition", task_id, "--to", "discuss")
        task_dir = pathlib.Path(self.repo) / ".planning" / "tasks" / task_id
        (task_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
        run_cli(self.repo, "approval", task_id, "--gate", "design", "--decision", "approved", "--by", "orchestrate", "--note", "design ok")
        run_cli(self.repo, "approval", task_id, "--gate", "spec", "--decision", "approved", "--by", "orchestrate", "--note", "spec ok")
        run_cli(self.repo, "transition", task_id, "--to", "plan")

        # Set executionScope to default-branch
        def set_inline(task, _state):
            task.setdefault("workspace", {})["executionScope"] = "default-branch"
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(pathlib.Path(self.repo), task_id, set_inline, "set inline")

        # Progress should fail because step is 'plan', not 'executing'
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "progress", task_id, "--subtask-id", "s1", "--status", "in_progress"],
            capture_output=True,
            text=True,
            env=self.env,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("inline mode (default-branch) only permits progress checkpoints during the 'executing' or 'review' step", result.stderr)

    def test_progress_on_inline_task_at_ready_names_next_step(self):
        run_cli(self.repo, "default-branch", "set", "--branch", "main")
        out = run_cli(self.repo, "create", "--title", "Inline Ready Hint", "--preset", "full", env=self.env)
        task_id = out.strip()
        task_dir = pathlib.Path(self.repo) / ".planning" / "tasks" / task_id
        run_cli(self.repo, "approval", task_id, "--gate", "scope", "--decision", "approved", "--by", "user", "--note", "scope ok")
        run_cli(self.repo, "transition", task_id, "--to", "discuss")
        (task_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
        run_cli(self.repo, "approval", task_id, "--gate", "design", "--decision", "approved", "--by", "orchestrate", "--note", "design ok")
        run_cli(self.repo, "approval", task_id, "--gate", "spec", "--decision", "approved", "--by", "orchestrate", "--note", "spec ok")
        run_cli(self.repo, "transition", task_id, "--to", "plan")
        (task_dir / "plan.md").write_text("# Plan\n", encoding="utf-8")
        run_cli(self.repo, "plan-review", task_id, "record", "--status", "PASS", "--by", "test", "--findings", "0")
        run_cli(self.repo, "approval", task_id, "--gate", "plan", "--decision", "approved", "--by", "orchestrate", "--note", "plan ok")
        run_cli(self.repo, "transition", task_id, "--to", "ready")

        def set_inline(task, _state):
            task.setdefault("workspace", {})["executionScope"] = "default-branch"
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(pathlib.Path(self.repo), task_id, set_inline, "set inline")

        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "progress", task_id, "--subtask-id", "s1", "--status", "in_progress"],
            capture_output=True,
            text=True,
            env=self.env,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"while step is 'ready'", result.stderr)
        self.assertIn("only permits progress checkpoints during the 'executing' or 'review' step", result.stderr)
        self.assertIn(f"transition {task_id} --to executing", result.stderr)
        self.assertIn(f"/axon:execute {task_id}", result.stderr)
        self.assertIn(f"mode switch {task_id} --to worktree", result.stderr)
        self.assertNotIn("Complete prerequisite planning gates first", result.stderr)
        state = task_state.load_state(pathlib.Path(self.repo))
        self.assertEqual(task_state.get_task(state, task_id).get("step"), "ready")

    def _inline_task_in_executing(self, title):
        run_cli(self.repo, "default-branch", "set", "--branch", "main")
        out = run_cli(self.repo, "create", "--title", title, "--preset", "full", env=self.env)
        task_id = out.strip()
        task_dir = pathlib.Path(self.repo) / ".planning" / "tasks" / task_id
        run_cli(self.repo, "approval", task_id, "--gate", "scope", "--decision", "approved", "--by", "user", "--note", "scope ok")
        run_cli(self.repo, "transition", task_id, "--to", "discuss")
        (task_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
        run_cli(self.repo, "approval", task_id, "--gate", "design", "--decision", "approved", "--by", "orchestrate", "--note", "design ok")
        run_cli(self.repo, "approval", task_id, "--gate", "spec", "--decision", "approved", "--by", "orchestrate", "--note", "spec ok")
        run_cli(self.repo, "transition", task_id, "--to", "plan")
        (task_dir / "plan.md").write_text("# Plan\n", encoding="utf-8")
        run_cli(self.repo, "plan-review", task_id, "record", "--status", "PASS", "--by", "test", "--findings", "0")
        run_cli(self.repo, "approval", task_id, "--gate", "plan", "--decision", "approved", "--by", "orchestrate", "--note", "plan ok")
        run_cli(self.repo, "transition", task_id, "--to", "ready")
        run_cli(self.repo, "approval", task_id, "--gate", "beforeExecute", "--decision", "approved", "--by", "orchestrate", "--note", "go")
        run_cli(self.repo, "lease", task_id, "acquire", "--holder", "test", "--scope", "default-branch")
        run_cli(self.repo, "transition", task_id, "--to", "executing")

        head_sha = task_state.rev_parse(pathlib.Path(self.repo), "main")
        def set_inline(task, _state):
            task.setdefault("workspace", {})["executionScope"] = "default-branch"
            task["workspace"]["preExecuteHeadSha"] = head_sha
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(pathlib.Path(self.repo), task_id, set_inline, "set inline")
        return task_id

    def _force_step(self, task_id, step):
        run_cli(self.repo, "evidence", task_id, "record", "--kind", "verify", "--status", "PASS", "--checks", "unit", env=self.env)
        run_cli(self.repo, "transition", task_id, "--to", step, env=self.env)
        self.assertEqual(task_state.get_task(task_state.load_state(pathlib.Path(self.repo)), task_id)["step"], step)

    def test_progress_succeeds_on_inline_task_in_executing_step(self):
        task_id = self._inline_task_in_executing("Inline Executing Test")
        res = run_cli(self.repo, "progress", task_id, "--subtask-id", "s1", "--status", "in_progress", env=self.env)
        self.assertEqual(res.strip(), task_id)

    def test_progress_succeeds_on_inline_task_in_review_step(self):
        # TASK-296: review is post-execution; fix rounds and late subtask
        # bookkeeping must be able to record progress on an inline task.
        task_id = self._inline_task_in_executing("Inline Review Test")
        self._force_step(task_id, "review")
        res = run_cli(self.repo, "progress", task_id, "--subtask-id", "s1", "--status", "completed", env=self.env)
        self.assertEqual(res.strip(), task_id)
        progress = json.loads((pathlib.Path(self.repo) / ".planning" / "tasks" / task_id / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual(progress["step"], "review")
        self.assertEqual([(s["id"], s["status"]) for s in progress["subtasks"]], [("s1", "completed")])

    def test_progress_in_review_still_rejects_default_branch_code_commit(self):
        task_id = self._inline_task_in_executing("Inline Review Commit Test")
        self._force_step(task_id, "review")
        (pathlib.Path(self.repo) / "code.py").write_text("print('x')\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "code.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "direct code commit"], check=True, env=self.env)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "progress", task_id, "--subtask-id", "s1", "--status", "completed"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("default_branch_code_commit_detected", result.stderr)
        progress_path = pathlib.Path(self.repo) / ".planning" / "tasks" / task_id / "progress.json"
        if progress_path.exists():
            subtasks = json.loads(progress_path.read_text(encoding="utf-8")).get("subtasks", [])
            self.assertNotIn("s1", [s.get("id") for s in subtasks])

    def test_default_branch_code_commit_remediation_reports_count_and_commits(self):
        run_cli(self.repo, "default-branch", "set", "--branch", "main")
        out = run_cli(self.repo, "create", "--title", "Commit Detection Test", "--preset", "full", env=self.env)
        task_id = out.strip()
        head_sha = task_state.rev_parse(pathlib.Path(self.repo), "main")

        def set_inline(task, _state):
            task.setdefault("workspace", {})["executionScope"] = "default-branch"
            task["workspace"]["preExecuteHeadSha"] = head_sha
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.mutate_task(pathlib.Path(self.repo), task_id, set_inline, "set inline")

        # Make a commit to code on default branch (outside .planning/)
        dummy_file = pathlib.Path(self.repo) / "code.py"
        dummy_file.write_text("print('hello code')\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "code.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-m", "Illegal code commit"], check=True, env=self.env)

        # Inspect workspace of task
        task = task_state.get_task(task_state.load_state(pathlib.Path(self.repo)), task_id)
        result = task_state.inspect_default_branch_workspace(pathlib.Path(self.repo), task)
        self.assertFalse(result["valid"])
        issue = next(i for i in result["issues"] if i["code"] == "default_branch_code_commit_detected")
        self.assertEqual(len(issue["commits"]), 1)
        self.assertIn("1 offending commit(s) detected", issue["remediation"])
        self.assertIn("git reset --soft HEAD~1", issue["remediation"])

