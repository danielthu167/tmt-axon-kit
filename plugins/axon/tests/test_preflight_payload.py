"""Payload preflight: bảng yêu cầu theo preset (`preset_requirements`, R5).

Hàm thuần/read-only, gọi thẳng trong tiến trình; rule LOCK dựng qua CLI thật.
"""

import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
CLI = SCRIPTS / "task_state.py"
sys.path.insert(0, str(SCRIPTS))

import task_state  # noqa: E402


def run(repo, *args):
    return subprocess.run(
        [sys.executable, str(CLI), "--repo", str(repo), *args],
        capture_output=True, text=True)


class PresetRequirementsTests(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        result = run(self.repo, "init")
        self.assertEqual(result.returncode, 0, result.stderr)

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def req(self, preset):
        return task_state.preset_requirements(self.repo, {"preset": preset})

    def test_table_covers_three_presets(self):
        self.assertEqual(self.req("full"), {
            "planReview": "required", "research": "optional",
            "review": "required", "verify": "required"})
        for preset in ("fast-track", "debug"):
            self.assertEqual(self.req(preset), {
                "planReview": "skip", "research": "skip",
                "review": "required", "verify": "required"}, preset)

    def test_unknown_preset_falls_back_to_full_row(self):
        got = self.req("mystery")
        self.assertEqual(got["research"], "optional")
        self.assertEqual(got["review"], "required")
        self.assertEqual(got["verify"], "required")

    def test_lock_rule_overrides_fast_track_plan_review(self):
        result = run(self.repo, "policy", "rule", "add", "--id", "always-plan-review",
                     "--scope", "plan.review", "--op", "lock", "--value", "required")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.req("fast-track")["planReview"], "required")

    def test_review_and_verify_never_skip(self):
        for preset in ("full", "fast-track", "debug", "mystery", None):
            got = self.req(preset)
            self.assertNotEqual(got["review"], "skip", preset)
            self.assertNotEqual(got["verify"], "skip", preset)


sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (  # noqa: E402
    install_fake_github_identity,
    make_temp_repos,
    run_cli,
)

# Tập key của `preflight` KHÔNG kèm `--include`, chụp trên revision gốc
# (dbc7aa7 + Step 0-5, trước Step 6). Đổi tập này là đổi hợp đồng output.
PREFLIGHT_KEYS_INITIALIZED = {
    "workspace", "controlRoot", "planningRoot", "statePath", "gitRepository",
    "initialized", "project", "revision", "resolution", "taskId", "focusContext",
    "focusedTask", "globalActiveTask", "activeTask", "requestedTask", "candidates",
    "compatibleTasks", "openTaskCount", "omittedTerminal", "policyEvents", "planningResidue",
    "pendingDecision", "chatLanguage", "improve", "cloud",
}
PREFLIGHT_KEYS_UNINITIALIZED = {
    "workspace", "controlRoot", "planningRoot", "statePath", "gitRepository",
    "initialized", "project", "resolution", "taskId", "activeTask",
    "requestedTask", "candidates", "compatibleTasks", "openTaskCount", "omittedTerminal",
    "policyEvents", "planningResidue", "chatLanguage", "improve", "cloud",
}
EVIDENCE_VIEW_KEYS = {"status", "fresh", "reason", "headSha", "baseSha", "bindingHash"}
ALL_INCLUDES = "evidence,planReview,requirements,crossRepo"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], text=True,
                          capture_output=True, check=True).stdout.strip()


class PreflightKeySnapshotTests(unittest.TestCase):
    """*[guard]* — xanh ngay trên revision gốc: không `--include` thì tập key y cũ."""

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def keys(self, *args):
        result = run(self.repo, "preflight", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return set(json.loads(result.stdout))

    def test_uninitialized_keys_unchanged(self):
        self.assertEqual(self.keys(), PREFLIGHT_KEYS_UNINITIALIZED)

    def test_initialized_keys_unchanged(self):
        self.assertEqual(run(self.repo, "init").returncode, 0)
        self.assertEqual(self.keys(), PREFLIGHT_KEYS_INITIALIZED)
        run(self.repo, "config", "git", "set", "--account", "axon-test")
        tid = run(self.repo, "create", "--title", "t", "--preset", "fast-track"
                  ).stdout.strip().splitlines()[-1]
        self.assertEqual(self.keys(tid), PREFLIGHT_KEYS_INITIALIZED)


class PreflightJsonFlagTests(unittest.TestCase):
    """TASK-324: preflight only ever prints JSON, and most read verbs take `--json`,
    so an agent adds it here too. The flag must be accepted and change nothing."""

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def same_payload(self, *args):
        plain = run(self.repo, "preflight", *args)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        for with_flag in (("--json", *args), (*args, "--json")):
            flagged = run(self.repo, "preflight", *with_flag)
            self.assertEqual(flagged.returncode, 0, flagged.stderr)
            # Byte-identical, not merely equal once parsed: a flag that only changed
            # the formatting would still break a caller comparing or caching stdout.
            self.assertEqual(flagged.stdout, plain.stdout, with_flag)

    def test_uninitialized_workspace(self):
        self.same_payload()

    def test_initialized_workspace_without_and_with_a_task(self):
        self.assertEqual(run(self.repo, "init").returncode, 0)
        self.same_payload()
        self.same_payload("--context", "ctx-a")
        run(self.repo, "config", "git", "set", "--account", "axon-test")
        tid = run(self.repo, "create", "--title", "t", "--preset", "fast-track"
                  ).stdout.strip().splitlines()[-1]
        self.same_payload(tid)
        self.same_payload(tid, "--context", "ctx-a", "--include", "requirements")

    def test_json_is_not_read_as_a_task_id(self):
        self.assertEqual(run(self.repo, "init").returncode, 0)
        result = run(self.repo, "preflight", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertIsNone(payload["taskId"])
        self.assertEqual(payload["resolution"], "none")

    def test_help_lists_the_flag(self):
        result = run(self.repo, "preflight", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--json", result.stdout)


class PreflightImproveTests(unittest.TestCase):
    """TASK-250: hookless hosts learn the improve mode is on from preflight."""

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)

    def improve(self):
        env = dict(os.environ, AXON_KIT_HOME=str(self.home))
        result = subprocess.run(
            [sys.executable, str(CLI), "--repo", str(self.repo), "preflight"],
            capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["improve"]

    def test_off_by_default_then_on(self):
        self.assertEqual(self.improve(), {"enabled": False})
        self.assertEqual(run(self.repo, "init").returncode, 0)
        (self.home / "config.json").write_text(json.dumps(
            {"schemaVersion": 1,
             "improve": {"enabled": True, "axonRepo": str(self.repo)}}))
        self.assertEqual(self.improve(), {"enabled": True})


class PreflightIncludeTests(unittest.TestCase):
    """TASK-194 Step 6 (R3, R4, R12): `preflight --include`."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo, self.peer = make_temp_repos(self.temp.name, 2)
        self.env = install_fake_github_identity(self.repo)
        task_state.persist_default_branch(self.repo, "main")

    def tearDown(self):
        self.temp.cleanup()

    def create(self, repo=None, preset="fast-track"):
        return run_cli(repo or self.repo, "create", "--title", "t", "--type",
                       "feature", "--preset", preset, env=self.env).strip()

    def preflight(self, *args):
        result = run(self.repo, "preflight", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def worktree_task(self):
        tid = self.create()
        state = task_state.load_state(self.repo)
        branch = task_state.get_task(state, tid)["workspace"]["branch"]
        wt = self.repo / ".worktrees" / tid
        git(self.repo, "worktree", "add", "-q", "-b", branch, str(wt), "main")
        with task_state.planning_mutation(self.repo, "worktree scope") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = tid
            task = task_state.get_task(state, tid)
            task["workspace"]["executionScope"] = "worktree"
            task["workspace"]["worktree"] = f".worktrees/{tid}"
            task_state.save_state(self.repo, state, state["revision"])
        return tid, wt

    def record(self, tid):
        for kind in ("review", "verify"):
            with contextlib.redirect_stdout(io.StringIO()):
                task_state.cmd_evidence(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id=tid, action="record", kind=kind,
                    status="PASS", checks="test", pre=None, generated=None,
                    json=False))

    def test_unknown_include_value_exits_2(self):
        result = run(self.repo, "preflight", "--include", "evidence,bogus")
        self.assertEqual(result.returncode, 2)
        self.assertIn("bogus", result.stderr)

    def test_no_task_resolved_blocks_are_null(self):
        payload = self.preflight("--include", ALL_INCLUDES)
        for key in ("evidence", "planReview", "requirements", "crossRepo"):
            self.assertIn(key, payload)
            self.assertIsNone(payload[key], key)

    def test_include_only_adds_requested_blocks(self):
        tid = self.create()
        payload = self.preflight(tid, "--include", "requirements")
        self.assertEqual(set(payload) - PREFLIGHT_KEYS_INITIALIZED, {"requirements"})
        self.assertEqual(payload["requirements"], {
            "planReview": "skip", "research": "skip",
            "review": "required", "verify": "required"})

    def test_evidence_block_shape_and_head_change_makes_stale(self):
        tid, wt = self.worktree_task()
        (wt / "a.txt").write_text("a")
        git(wt, "add", "a.txt")
        git(wt, "commit", "-q", "-m", "a")
        self.record(tid)
        evidence = self.preflight(tid, "--include", "evidence")["evidence"]
        self.assertEqual(set(evidence), {"review", "verify"})
        for kind in ("review", "verify"):
            view = evidence[kind]
            self.assertEqual(set(view), EVIDENCE_VIEW_KEYS)
            self.assertEqual(view["status"], "PASS")
            self.assertTrue(view["fresh"], view)
            self.assertIsNone(view["reason"])
            self.assertEqual(view["headSha"], git(wt, "rev-parse", "HEAD"))
            self.assertTrue(view["bindingHash"])
        (wt / "b.txt").write_text("b")
        git(wt, "add", "b.txt")
        git(wt, "commit", "-q", "-m", "b")
        evidence = self.preflight(tid, "--include", "evidence")["evidence"]
        for kind in ("review", "verify"):
            self.assertFalse(evidence[kind]["fresh"])
            self.assertEqual(evidence[kind]["reason"], "headSha stale")

    def test_evidence_freshness_runs_once_per_preflight(self):
        """Liveness (task_context) và khối evidence dùng chung một lần tính."""
        tid, _ = self.worktree_task()
        self.record(tid)
        with task_state.planning_mutation(self.repo, "to review") as ctx:
            state = task_state.load_state(self.repo)
            ctx.task_id = tid
            task_state.get_task(state, tid)["step"] = "review"
            task_state.save_state(self.repo, state, state["revision"])
        real = task_state.evidence_freshness
        calls = []

        def counting(repo, task):
            calls.append(task.get("id"))
            return real(repo, task)

        with mock.patch.object(task_state, "evidence_freshness", counting):
            payload = task_state.preflight_data(self.repo, tid, include=["evidence"])
        self.assertIsNotNone(payload["requestedTask"])
        self.assertIn("evidence", payload)
        self.assertEqual(calls, [tid])

    def test_evidence_missing_record_is_not_fresh(self):
        tid = self.create()
        evidence = self.preflight(tid, "--include", "evidence")["evidence"]
        for kind in ("review", "verify"):
            self.assertEqual(set(evidence[kind]), EVIDENCE_VIEW_KEYS)
            self.assertFalse(evidence[kind]["fresh"])
            self.assertIsNone(evidence[kind]["status"])

    def test_evidence_kind_view_base_stale_wins(self):
        freshness = {"fresh": False, "stale": ["base"],
                     "reasons": {"base": "default branch advanced"}}
        task = {"evidence": {"review": {"status": "PASS", "headSha": "h",
                                        "baseSha": "b", "bindingHash": "x"}}}
        view = task_state.evidence_kind_view(self.repo, task, freshness, "review")
        self.assertEqual(view, {"status": "PASS", "fresh": False,
                                "reason": "default branch advanced",
                                "headSha": "h", "baseSha": "b", "bindingHash": "x"})

    def test_plan_review_requirements_cross_repo_shapes(self):
        peer_env = install_fake_github_identity(self.peer)
        run_cli(self.peer, "create", "--title", "filler", "--type", "feature",
                "--preset", "full", env=peer_env)
        peer_id = run_cli(self.peer, "create", "--title", "up", "--type", "feature",
                          "--preset", "full", env=peer_env).strip()
        tid = self.create(preset="full")
        run_cli(self.repo, "update", tid, "--link-to",
                f"{self.peer.resolve()}|{peer_id}|downstream", env=self.env)
        payload = self.preflight(tid, "--include", "planReview,requirements,crossRepo")
        self.assertNotIn("evidence", payload)
        plan_review = payload["planReview"]
        self.assertEqual(plan_review["requirement"], "required")
        for key in ("status", "planSha", "currentPlanSha", "fresh"):
            self.assertIn(key, plan_review)
        self.assertEqual(payload["requirements"]["planReview"], "required")
        cross = payload["crossRepo"]
        self.assertEqual(set(cross), {"blockers", "affected", "changedFilesConsidered",
                                     "downstreamPeers"})
        self.assertIs(cross["changedFilesConsidered"], False)
        self.assertEqual(len(cross["blockers"]), 1)
        blocker = cross["blockers"][0]
        self.assertTrue(blocker["blocking"])
        self.assertEqual(blocker["taskId"], peer_id)
        self.assertIn("reasonCode", blocker)
        self.assertEqual(blocker["peerStatus"], "active")
        self.assertEqual(blocker["reasonCode"], "peer-gate-unmet")
        affected = cross["affected"]
        self.assertIn("affectedRepos", affected)
        for entry in affected["affectedRepos"]:
            self.assertNotIn("_peerTask", entry)

    def test_missing_peer_blocker_carries_reason_code(self):
        tid = self.create()
        run_cli(self.repo, "update", tid, "--link-to",
                f"{self.temp.name}/nope|TASK-9|downstream", env=self.env)
        blocker = self.preflight(tid, "--include", "crossRepo")["crossRepo"]["blockers"][0]
        self.assertEqual(blocker["reasonCode"], "peer-repo-missing")
        self.assertFalse(blocker["blocking"])
        self.assertTrue(blocker["soft"])

    def test_context_a_preflight_does_not_touch_context_b(self):
        """R12: preflight --include của phiên A không đổi focus/lease của B."""
        mine = self.create()
        theirs = self.create()
        run_cli(self.repo, "select", theirs, "--context", "ctx-b", env=self.env)
        run_cli(self.repo, "lease", theirs, "acquire", "--holder", "ctx-b",
                "--context", "ctx-b", env=self.env)
        before_focus = task_state.focus_contexts(task_state.load_state(self.repo))
        before_lease = task_state.active_lease(self.repo, theirs)
        self.assertIsNotNone(before_lease)
        run_cli(self.repo, "select", mine, "--context", "ctx-a", env=self.env)
        self.preflight(mine, "--context", "ctx-a", "--include", ALL_INCLUDES)
        self.preflight("--context", "ctx-a", "--include", ALL_INCLUDES)
        after_focus = task_state.focus_contexts(task_state.load_state(self.repo))
        self.assertEqual(after_focus.get("ctx-b"), before_focus.get("ctx-b"))
        self.assertEqual(after_focus.get("ctx-b"), theirs)
        self.assertEqual(task_state.active_lease(self.repo, theirs), before_lease)


class PreflightDocumentationTests(unittest.TestCase):
    """Documentation previews are conservative, opt-in and never execute effects."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.assertEqual(run(self.repo, "init").returncode, 0)
        self.rule = {"id": "docs", "when": "ship.step.before:create-mr",
                     "effect": "docs-in-sync", "reason": "Keep documentation current",
                     "params": {"pairs": [
                         {"code": ["./src/**"], "docs": ["./docs/GUIDE.md", "docs/GUIDE.md"]},
                         {"code": ["tools/*.py"], "docs": ["docs/TOOLS.md"]}]}}
        self.rules(self.rule)

    def rules(self, *rules):
        task_state.policy_path(self.repo).write_text(json.dumps({"rules": list(rules)}))

    def view(self, scope):
        blocks = task_state.preflight_include_blocks(
            self.repo, {"id": "TASK-1", "fileScope": scope}, ["documentation"])
        self.assertIn("documentation", blocks)
        return blocks["documentation"]

    def test_literal_scope_matches_and_normalizes_pairs(self):
        view = self.view(["src/a.py"])
        self.assertFalse(view["unknownScope"])
        self.assertTrue(view["advisory"])
        self.assertEqual(view["requiredDocs"], ["docs/GUIDE.md"])
        self.assertEqual(view["rules"][0]["id"], "docs")
        self.assertEqual(view["rules"][0]["pairs"], [
            {"code": ["src/**"], "docs": ["docs/GUIDE.md"], "matched": True},
            {"code": ["tools/*.py"], "docs": ["docs/TOOLS.md"], "matched": False}])

    def test_unmatched_literal_is_not_a_directory_prefix(self):
        self.rule["params"]["pairs"][0]["code"] = ["src/a.py"]
        self.rules(self.rule)
        for scope in (["other/a.py"], ["src/a.py.bak"]):
            with self.subTest(scope=scope):
                view = self.view(scope)
                self.assertFalse(view["unknownScope"])
                self.assertEqual(view["requiredDocs"], [])

    def test_empty_malformed_and_glob_scope_exposes_all_pairs(self):
        for scope in ([], None, "src/a.py", {}, [None], [""], ["../src/a.py"],
                      ["/src/a.py"], ["src/*.py"], ["src/a.*"], ["**"],
                      ["src/a.py", 7], ["src/[ab].py"]):
            with self.subTest(scope=scope):
                view = self.view(scope)
                self.assertTrue(view["unknownScope"])
                self.assertTrue(view["scopeReason"])
                self.assertEqual(view["requiredDocs"], ["docs/GUIDE.md", "docs/TOOLS.md"])
                self.assertTrue(all(p["matched"] for p in view["rules"][0]["pairs"]))

    def test_directory_scope_is_unknown_including_worktree_directory(self):
        (self.repo / "src").mkdir()
        for scope in (["src"], ["new-dir/"], ["./src"], ["src\\"]):
            with self.subTest(scope=scope):
                self.assertTrue(self.view(scope)["unknownScope"])
        wt = self.repo / "checkout"
        (wt / "new-source").mkdir(parents=True)
        task = {"id": "TASK-1", "fileScope": ["new-source"],
                "workspace": {"worktree": "checkout"}}
        view = task_state.preflight_include_blocks(self.repo, task, ["documentation"])["documentation"]
        self.assertTrue(view["unknownScope"])

    def test_stale_absolute_worktree_path_uses_canonical_resolver(self):
        canonical = self.repo / ".worktrees" / "TASK-1"
        (canonical / "source.v2").mkdir(parents=True)
        task = {"id": "TASK-1", "fileScope": ["source.v2"],
                "workspace": {"worktree": "/stale/host/.worktrees/TASK-1"}}
        view = task_state.preflight_include_blocks(
            self.repo, task, ["documentation"])["documentation"]
        self.assertTrue(view["unknownScope"])
        self.assertEqual(view["scopeReason"], "fileScope contains a directory")
        self.assertEqual(view["requiredDocs"], ["docs/GUIDE.md", "docs/TOOLS.md"])

    def test_multiple_rules_disabled_and_other_effects(self):
        second = {**self.rule, "id": "second", "params": {"pairs": [
            {"code": ["src/a.py"], "docs": ["docs/EXTRA.md", "docs/GUIDE.md"]}]}}
        self.rules(self.rule, second, {**second, "id": "disabled", "enabled": False},
                   {**second, "id": "other", "effect": "require-section"})
        view = self.view(["src/a.py"])
        self.assertEqual([r["id"] for r in view["rules"]], ["docs", "second"])
        self.assertEqual(view["requiredDocs"], ["docs/GUIDE.md", "docs/EXTRA.md"])

    def test_invalid_pairs_are_explicit_and_do_not_hide_valid_rules(self):
        for pairs in ([], [{"code": []}], [{"code": None, "docs": ["docs/A.md"]}]):
            with self.subTest(pairs=pairs):
                self.rules(self.rule, {**self.rule, "id": "bad", "params": {"pairs": pairs}})
                view = self.view(["src/a.py"])
                self.assertEqual(view["requiredDocs"], ["docs/GUIDE.md"])
                invalid = view["rules"][1]
                self.assertEqual(invalid["pairs"], [])
                self.assertIn("params.pairs", invalid["error"])

    def test_preview_never_executes_effects_or_changes_policy(self):
        before = task_state.policy_path(self.repo).read_bytes()
        with mock.patch.object(task_state, "effect_docs_in_sync", side_effect=AssertionError("effect ran")), \
                mock.patch.object(task_state, "check_policy_rules", side_effect=AssertionError("gate ran")), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("script ran")):
            self.assertEqual(self.view(["src/a.py"])["requiredDocs"], ["docs/GUIDE.md"])
        self.assertEqual(task_state.policy_path(self.repo).read_bytes(), before)

    def test_malformed_pair_arrays_are_not_split_into_characters(self):
        self.rules({**self.rule, "params": {"pairs": [
            {"code": "src/**", "docs": "docs/GUIDE.md"}]}})
        view = self.view(["src/a.py"])
        self.assertIn("params.pairs", view["rules"][0]["error"] or "")
        self.assertEqual(view["rules"][0]["pairs"], [])

    def test_cli_include_and_absent_include_and_no_task(self):
        run(self.repo, "config", "git", "set", "--account", "axon-test")
        result = run(self.repo, "create", "--title", "docs preview", "--preset", "fast-track")
        self.assertEqual(result.returncode, 0, result.stderr)
        tid = result.stdout.strip().splitlines()[-1]
        plain = run(self.repo, "preflight", tid)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertNotIn("documentation", json.loads(plain.stdout))
        included = run(self.repo, "preflight", tid, "--include", "documentation")
        self.assertEqual(included.returncode, 0, included.stderr)
        view = json.loads(included.stdout)["documentation"]
        self.assertTrue(view["unknownScope"])
        self.assertEqual(view["requiredDocs"], ["docs/GUIDE.md", "docs/TOOLS.md"])
        self.assertEqual(task_state.preflight_include_blocks(
            self.repo, None, ["documentation"]), {"documentation": None})


class PreflightTerminalFilterTests(unittest.TestCase):
    """TASK-305/TASK-312: preflight stops emitting closed tasks it was not asked for."""

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.assertEqual(run(self.repo, "init").returncode, 0)
        run(self.repo, "config", "git", "set", "--account", "axon-test")
        self.open_id = self.create("keep me open")
        self.done_id = self.create("cancel me")
        r = run(self.repo, "cancel", self.done_id, "--reason", "test")
        self.assertEqual(r.returncode, 0, r.stderr)

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def create(self, title):
        r = run(self.repo, "create", "--title", title)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip().splitlines()[-1]

    def payload(self, *extra):
        r = run(self.repo, "preflight", *extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    @staticmethod
    def ids(data, key):
        return [t["id"] for t in data[key]]

    def test_bare_preflight_drops_terminal(self):
        data = self.payload()
        # The candidates assertion below only exercises the filter on an ambiguous resolution.
        self.assertEqual(data["resolution"], "ambiguous")
        self.assertIn(self.open_id, self.ids(data, "compatibleTasks"))
        self.assertNotIn(self.done_id, self.ids(data, "compatibleTasks"))
        self.assertNotIn(self.done_id, self.ids(data, "candidates"))
        self.assertEqual(data["omittedTerminal"], 1)

    def test_all_candidates_restores_terminal(self):
        data = self.payload("--all-candidates")
        self.assertIn(self.done_id, self.ids(data, "compatibleTasks"))
        self.assertEqual(data["omittedTerminal"], 0)

    def test_explicit_terminal_status_is_not_filtered(self):
        data = self.payload("--status", "cancelled")
        self.assertEqual(self.ids(data, "compatibleTasks"), [self.done_id])
        self.assertEqual(data["omittedTerminal"], 0)


    def test_explicit_id_of_terminal_task_keeps_its_candidate(self):
        """[guard] — green on the base revision; fails if the filter touches explicit ids."""
        data = self.payload(self.done_id)
        self.assertEqual(data["resolution"], "explicit")
        self.assertEqual(self.ids(data, "candidates"), [self.done_id])

    def test_explicit_id_is_not_a_bare_preflight(self):
        # The named task is never filtered. `omittedTerminal` counts only OTHER closed
        # tasks (TASK-312), and this fixture has none.
        data = self.payload(self.done_id)
        self.assertIn(self.done_id, self.ids(data, "compatibleTasks"))
        self.assertEqual(data["omittedTerminal"], 0)

    # TASK-312: an explicit id no longer drags every closed task into the payload.

    def second_done(self):
        other = self.create("cancel me too")
        r = run(self.repo, "cancel", other, "--reason", "test")
        self.assertEqual(r.returncode, 0, r.stderr)
        return other

    def test_explicit_id_omits_other_terminal_tasks(self):
        other = self.second_done()
        data = self.payload(self.done_id)
        compatible = self.ids(data, "compatibleTasks")
        self.assertIn(self.open_id, compatible)
        self.assertIn(self.done_id, compatible)
        self.assertNotIn(other, compatible)
        self.assertEqual(data["omittedTerminal"], 1)
        self.assertEqual(data["resolution"], "explicit")
        self.assertEqual(self.ids(data, "candidates"), [self.done_id])
        self.assertEqual(data["requestedTask"]["id"], self.done_id)

    def test_numeric_alias_keeps_the_named_terminal_task(self):
        # `preflight 62` is the reported shape: `requestedTask` is null for an alias, so
        # the named task must survive through the resolver's answer.
        other = self.second_done()
        alias = self.done_id.split("-")[-1].lstrip("0")
        data = self.payload(alias)
        self.assertEqual(data["taskId"], self.done_id)
        compatible = self.ids(data, "compatibleTasks")
        self.assertIn(self.done_id, compatible)
        self.assertNotIn(other, compatible)
        self.assertEqual(data["omittedTerminal"], 1)

    def test_explicit_open_id_omits_every_terminal_task(self):
        self.second_done()
        data = self.payload(self.open_id)
        self.assertEqual(self.ids(data, "compatibleTasks"), [self.open_id])
        self.assertEqual(data["omittedTerminal"], 2)

    def test_explicit_id_with_all_candidates_keeps_everything(self):
        other = self.second_done()
        data = self.payload(self.done_id, "--all-candidates")
        compatible = self.ids(data, "compatibleTasks")
        self.assertIn(self.done_id, compatible)
        self.assertIn(other, compatible)
        self.assertEqual(data["omittedTerminal"], 0)

    def test_explicit_id_with_status_is_not_filtered(self):
        other = self.second_done()
        data = self.payload(self.open_id, "--status", "cancelled")
        self.assertEqual(set(self.ids(data, "compatibleTasks")), {self.done_id, other})
        self.assertEqual(data["omittedTerminal"], 0)

    def test_explicit_id_does_not_compute_context_for_omitted_tasks(self):
        other = self.second_done()
        real = task_state.task_context
        seen = []

        def recording(repo, task, *args, **kwargs):
            seen.append(task["id"])
            return real(repo, task, *args, **kwargs)

        with mock.patch.object(task_state, "task_context", recording):
            task_state.preflight_data(self.repo, self.done_id)
        self.assertIn(self.done_id, seen)
        self.assertNotIn(other, seen)

    def test_ambiguous_named_id_keeps_every_candidate(self):
        # Not reachable through the CLI (duplicate aliases are refused at create), so
        # the resolver's answer is injected: a named id never loses a candidate.
        other = self.second_done()
        tasks = task_state.task_map(task_state.load_state(self.repo))
        ambiguous = {"resolution": "ambiguous", "taskId": None,
                     "candidates": [tasks[self.done_id], tasks[other]]}
        with mock.patch.object(task_state, "resolve_data", return_value=ambiguous):
            data = task_state.preflight_data(self.repo, "dup")
        self.assertEqual(set(self.ids(data, "candidates")), {self.done_id, other})
        self.assertEqual(
            set(self.ids(data, "compatibleTasks")), {self.open_id, self.done_id, other})

    def test_resolution_unchanged_by_filter(self):
        self.assertEqual(self.payload()["resolution"],
                         self.payload("--all-candidates")["resolution"])


if __name__ == "__main__":
    unittest.main()


class PreflightTaskOnlyTests(unittest.TestCase):
    """TASK-338: `preflight TASK-NNN --task-only` is a read-only projection of the
    canonical payload for ONE explicit task. It drops only the duplicate blocks
    (candidates, compatibleTasks, the deprecated activeTask alias) and must keep every
    guard/evidence/lease/dependency fact of the full payload."""

    DROPPED = {"candidates", "compatibleTasks", "activeTask"}

    # Reuse the PreflightIncludeTests fixture helpers without inheriting its test cases.
    setUp = PreflightIncludeTests.setUp
    tearDown = PreflightIncludeTests.tearDown
    create = PreflightIncludeTests.create
    preflight = PreflightIncludeTests.preflight
    worktree_task = PreflightIncludeTests.worktree_task
    record = PreflightIncludeTests.record

    def full_and_only(self, tid, *extra):
        full = self.preflight(tid, *extra)
        only = self.preflight(tid, "--task-only", *extra)
        return full, only

    def assert_projection(self, full, only):
        self.assertEqual(only["view"], "task-only")
        self.assertEqual(set(full) - set(only), self.DROPPED)
        self.assertEqual(set(only) - set(full), {"view"})
        for key in set(only) - {"view"}:
            self.assertEqual(only[key], full[key], key)

    def test_projection_keeps_requested_facts_and_is_smaller(self):
        self.create()
        tid = self.create()
        full, only = self.full_and_only(tid, "--include", ALL_INCLUDES)
        self.assert_projection(full, only)
        self.assertEqual(only["requestedTask"]["id"], tid)
        self.assertEqual(only["resolution"], "explicit")
        self.assertEqual(only["openTaskCount"], 2)
        self.assertLess(len(json.dumps(only)), len(json.dumps(full)))

    def test_evidence_guard_facts_identical_after_head_drift(self):
        tid, wt = self.worktree_task()
        (wt / "a.txt").write_text("a")
        git(wt, "add", "a.txt")
        git(wt, "commit", "-q", "-m", "a")
        self.record(tid)
        (wt / "b.txt").write_text("b")
        git(wt, "add", "b.txt")
        git(wt, "commit", "-q", "-m", "b")
        full, only = self.full_and_only(tid, "--include", "evidence")
        self.assert_projection(full, only)
        self.assertFalse(only["evidence"]["verify"]["fresh"])
        self.assertEqual(only["evidence"]["verify"]["reason"], "headSha stale")

    def test_foreign_lease_diagnostics_preserved(self):
        self.create()
        theirs = self.create()
        run_cli(self.repo, "select", theirs, "--context", "ctx-b", env=self.env)
        run_cli(self.repo, "lease", theirs, "acquire", "--holder", "ctx-b",
                "--context", "ctx-b", env=self.env)
        full, only = self.full_and_only(theirs, "--context", "ctx-a")
        self.assert_projection(full, only)
        self.assertIsNotNone(only["requestedTask"]["lease"])
        self.assertIsNotNone(only["requestedTask"]["heldBy"])

    def test_dependency_blocks_preserved(self):
        peer_env = install_fake_github_identity(self.peer)
        run_cli(self.peer, "create", "--title", "filler", "--type", "feature",
                "--preset", "full", env=peer_env)
        peer_id = run_cli(self.peer, "create", "--title", "up", "--type", "feature",
                          "--preset", "full", env=peer_env).strip()
        tid = self.create(preset="full")
        run_cli(self.repo, "update", tid, "--link-to",
                f"{self.peer.resolve()}|{peer_id}|downstream", env=self.env)
        full, only = self.full_and_only(tid, "--include", ALL_INCLUDES)
        self.assert_projection(full, only)
        self.assertTrue(only["crossRepo"]["blockers"][0]["blocking"])

    def test_no_id_is_rejected_as_caller_input(self):
        self.create()
        result = run(self.repo, "preflight", "--task-only")
        self.assertEqual(result.returncode, 2)
        self.assertIn("requires an explicit task id", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_unknown_id_is_rejected_not_guessed(self):
        self.create()
        result = run(self.repo, "preflight", "TASK-999", "--task-only")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--task-only", result.stderr)
        self.assertNotIn("unrecognized", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_default_payload_schema_unchanged(self):
        tid = self.create()
        payload = self.preflight(tid)
        self.assertEqual(set(payload), PREFLIGHT_KEYS_INITIALIZED)
        self.assertNotIn("view", payload)

    def test_help_documents_projection(self):
        text = run(self.repo, "preflight", "--help").stdout
        self.assertIn("--task-only", text)
        for dropped in ("candidates", "compatibleTasks", "activeTask"):
            self.assertIn(dropped, text)


class PreflightCloudTests(unittest.TestCase):
    """Khối `cloud` của preflight (TASK-370): chỉ đọc, không dò máy, không bao giờ sập."""

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.addCleanup(shutil.rmtree, self.home, True)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.env = {**os.environ, "AXON_KIT_HOME": self.home}

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI), "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env)

    def init(self):
        self.assertEqual(self.cli("init").returncode, 0)

    def cloud(self, *args):
        proc = self.cli("preflight", *args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)["cloud"]

    def set_mode(self, value, host=None):
        args = ["cloud", "set", "--field", "mode", "--value", value]
        if host:
            args += ["--host", host]
        proc = self.cli(*args)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_default_is_off_on_both_branches(self):
        for initialized in (False, True):
            if initialized:
                self.init()
            got = self.cloud()
            self.assertEqual(set(got), {"mode", "source", "scope", "warning"})
            self.assertEqual(got, {"mode": "off", "source": "builtin",
                                   "scope": "builtin", "warning": None})

    def test_prefer_and_only_lock(self):
        self.init()
        for mode in ("prefer", "only"):
            self.set_mode(mode)
            got = self.cloud()
            self.assertEqual((got["mode"], got["source"], got["scope"]),
                             (mode, "local", "execute.cloud"))

    def test_host_scope_wins_only_with_host(self):
        self.init()
        self.set_mode("prefer")
        self.set_mode("only", host="claude")
        self.assertEqual(self.cloud("--host", "claude")["mode"], "only")
        self.assertEqual(self.cloud("--host", "claude")["scope"], "execute.cloud.claude")
        self.assertEqual(self.cloud()["mode"], "prefer")

    def test_unknown_host_exits_2(self):
        proc = self.cli("preflight", "--host", "nope")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("nope", proc.stderr)

    def test_corrupt_policy_degrades_to_off(self):
        self.init()
        self.set_mode("only")
        policy = self.repo / ".planning" / "project" / "policy.json"
        policy.write_text("{not json", encoding="utf-8")
        got = self.cloud()
        self.assertEqual(got["mode"], "off")
        self.assertTrue(got["warning"])

    def test_resolver_failures_degrade(self):
        for exc in (SystemExit(2), RuntimeError("boom")):
            with mock.patch.object(task_state, "resolve_cloud_mode", side_effect=exc):
                got = task_state.preflight_cloud(self.repo, None)
            self.assertEqual((got["mode"], got["source"], got["scope"]), ("off", None, None))
            self.assertTrue(got["warning"])

    def test_no_machine_probe(self):
        self.init()
        self.set_mode("only")
        with mock.patch.object(task_state, "_cloud_gate") as gate:
            task_state.preflight_cloud(self.repo, "claude")
        gate.assert_not_called()
