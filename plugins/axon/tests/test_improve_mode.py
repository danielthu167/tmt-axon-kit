"""Contract for the machine-global `improve` mode (TASK-250)."""

import contextlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from task_state_test_helpers import (  # noqa: E402
    SCRIPT,
    init_temp_repo,
    install_fake_github_identity,
    run_cli,
    task_state,
)


class ImproveModeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = pathlib.Path(self.temp.name)
        self.repo = init_temp_repo(base, "work")
        self.axon_repo = init_temp_repo(base, "axon")
        self.env = install_fake_github_identity(self.repo)
        self.env.update(install_fake_github_identity(self.axon_repo))
        self.axon_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.axon_home.cleanup)
        self.env["AXON_KIT_HOME"] = self.axon_home.name

    def cli(self, *args, expect_ok=True, repo=None):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(repo or self.repo), *args],
            capture_output=True, text=True, env=self.env)
        if expect_ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def enable(self):
        self.cli("improve", "on", "--axon-repo", str(self.axon_repo))

    def improve_tasks(self):
        state = json.loads((self.axon_repo / ".planning/state.json").read_text())
        return [t for t in state["tasks"] if "improve" in (t.get("labels") or [])]

    # Task 1: flag

    def test_default_off(self):
        out = json.loads(self.cli("improve", "status", "--json").stdout)
        self.assertEqual(out, {"enabled": False, "axonRepo": None})

    def test_on_then_off(self):
        self.enable()
        out = json.loads(self.cli("improve", "status", "--json").stdout)
        self.assertEqual(out, {"enabled": True, "axonRepo": str(self.axon_repo.resolve())})
        self.cli("improve", "off")
        out = json.loads(self.cli("improve", "status", "--json").stdout)
        self.assertFalse(out["enabled"])

    def test_on_rejects_non_axon_repo(self):
        proc = self.cli("improve", "on", "--axon-repo", self.temp.name + "/missing",
                        expect_ok=False)
        self.assertEqual(proc.returncode, 2)

    # Task 2: report + dedupe

    def test_report_off_is_silent(self):
        proc = self.cli("improve", "report", "--kind", "flow", "--summary", "x")
        self.assertEqual(proc.stdout + proc.stderr, "")
        self.assertEqual(self.improve_tasks(), [])

    def test_report_creates_then_dedupes(self):
        self.enable()
        first = self.cli("improve", "report", "--kind", "flow", "--summary",
                         "Lease  TTL too short")
        self.assertRegex(first.stderr,
                         r"^\[axon-improve\] created TASK-\d+: Lease  TTL too short\n$")
        second = self.cli("improve", "report", "--kind", "flow", "--summary",
                          "lease ttl too SHORT")
        self.assertRegex(second.stderr, r"^\[axon-improve\] noted on TASK-\d+: ")
        self.assertEqual(len(self.improve_tasks()), 1)

    def test_report_never_fails(self):
        self.enable()
        (self.axon_repo / ".planning/state.json").write_text("{broken")
        proc = self.cli("improve", "report", "--kind", "flow", "--summary", "x")
        self.assertEqual(proc.returncode, 0)
        self.assertRegex(proc.stderr, r"(?m)^\[axon-improve\] report failed: ")

    def test_closed_generation_gets_new_task(self):
        self.enable()
        first = self.cli("improve", "report", "--kind", "flow", "--summary", "gate stuck")
        tid = re.search(r"TASK-\d+", first.stderr).group(0)
        run_cli(self.axon_repo, "cancel", tid, "--reason", "test", env=self.env)
        again = self.cli("improve", "report", "--kind", "flow", "--summary", "gate stuck")
        self.assertRegex(again.stderr, r"^\[axon-improve\] created TASK-\d+: ")
        self.assertNotIn(tid, again.stderr)

    def test_occurrence_is_committed(self):
        self.enable()
        self.cli("improve", "report", "--kind", "flow", "--summary", "gate stuck")
        self.cli("improve", "report", "--kind", "flow", "--summary", "gate stuck")
        # .planning is its own git repo (init creates it and excludes it from the outer repo)
        dirty = subprocess.run(
            ["git", "-C", str(self.axon_repo / ".planning"), "status", "--porcelain"],
            capture_output=True, text=True).stdout
        self.assertEqual(dirty, "")

    # TASK-289: a path list in the message must not split one error into many tasks.

    DIRTY = "checkpoint: undeclared dirty files in .planning: "

    def test_fingerprint_ignores_path_list(self):
        # Fails today: the whole file list is hashed, so these three differ.
        fp = task_state.improve_fingerprint
        one = fp("engine", self.DIRTY + "research/explorations/2026-09-29-uc-open-issues.md")
        two = fp("engine", self.DIRTY
                 + "research/explorations/2026-09-29-uc-open-issues.md, research/")
        mixed = fp("engine", self.DIRTY + "a.md, tasks/TASK-1/b.json, c/d")
        self.assertEqual(one, two)
        self.assertEqual(one, mixed)

    def test_fingerprint_keeps_templates_and_verbs_apart(self):
        # Over-normalization guard (passes today): a normalizer that collapsed
        # everything to one value would make these equal.
        fp = task_state.improve_fingerprint
        base = fp("engine", self.DIRTY + "a/b.md")
        self.assertNotEqual(
            base, fp("engine", "checkpoint: artifact path a/b.md is outside task directory c/"))
        self.assertNotEqual(base, fp("engine", "ship: undeclared dirty files in .planning: a/b.md"))
        self.assertNotEqual(base, fp("flow", self.DIRTY + "a/b.md"))

    def test_report_dedupes_across_path_lists(self):
        # Fails today: the second report creates a second task (different fingerprint).
        self.enable()
        self.cli("improve", "report", "--kind", "flow", "--summary",
                 self.DIRTY + "research/a.md, research/b.md")
        second = self.cli("improve", "report", "--kind", "flow", "--summary",
                          self.DIRTY + "research/a.md")
        self.assertRegex(second.stderr, r"^\[axon-improve\] noted on TASK-\d+: ")
        self.assertEqual(len(self.improve_tasks()), 1)

    def test_capture_fingerprints_the_untruncated_message(self):
        # Fails today: _improve_capture cuts at 160 chars before hashing, which can
        # cut a path mid-name (no slash left) so it escapes normalization.
        long_msg = "undeclared dirty files in .planning: " + ", ".join(
            f"research/explorations/note-{i}.md" for i in range(20))
        seen = []
        with mock.patch.object(task_state, "file_improve_report",
                               side_effect=lambda kind, summary, detail, source:
                               seen.append(summary)):
            task_state._improve_capture("checkpoint", mock.Mock(repo=str(self.repo)),
                                        long_msg, "argv")
        self.assertEqual(seen, ["checkpoint: " + long_msg])

    def test_stored_summary_stays_bounded(self):
        # Fails if the 160 cut is dropped from _improve_capture without moving it into
        # file_improve_report: the capture test above mocks file_improve_report out.
        # Deliberate: `improve report` summaries are now bounded to 160 too.
        self.enable()
        long_summary = "gate stuck " + "x" * 300
        proc = self.cli("improve", "report", "--kind", "flow", "--summary", long_summary)
        self.assertIn(": " + long_summary[:160] + "\n", proc.stderr)
        self.assertNotIn(long_summary[:161], proc.stderr)
        # The task scope is the only durable copy when --detail is absent: keep it whole.
        tid = re.search(r"TASK-\d+", proc.stderr).group(0)
        task_md = (self.axon_repo / ".planning/tasks" / tid / "task.md").read_text()
        self.assertIn(long_summary, task_md)

    def test_report_hashes_before_cutting(self):
        # Fails if the 160 cut moves above the fingerprint: this list's cut ends in the
        # slash-free fragment "tas", which escapes path normalization.
        self.enable()
        self.cli("improve", "report", "--kind", "flow", "--summary", self.DIRTY + ", ".join(
            f"tasks/TASK-{i}/summary.md" for i in range(100, 120)))
        second = self.cli("improve", "report", "--kind", "flow", "--summary",
                          self.DIRTY + "tasks/TASK-1/summary.md")
        self.assertRegex(second.stderr, r"^\[axon-improve\] noted on TASK-\d+: ")
        self.assertEqual(len(self.improve_tasks()), 1)

    def test_normalize_is_linear_on_long_tokens(self):
        # Fails on an unanchored path regex: a separator-free run is retried from every
        # character, which took ~15s at 8k chars.
        start = time.monotonic()
        task_state.improve_normalize("x" * 50_000)
        task_state.improve_normalize("a=b&" * 12_500 + ".md")
        self.assertLess(time.monotonic() - start, 2.0)

    # Task 3: engine capture

    def test_uncaught_exception_is_reported(self):
        self.enable()
        err = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(task_state, "cmd_status",
                                  side_effect=RuntimeError("boom")), \
                contextlib.redirect_stderr(err), self.assertRaises(RuntimeError):
            task_state.main(["--repo", str(self.repo), "status"])
        self.assertIn("[axon-improve] created TASK-", err.getvalue())

    def create_task(self):
        return self.cli("create", "--title", "demo task").stdout.strip().splitlines()[-1]

    def run_main(self, argv, **patches):
        """Run task_state.main in process; return captured stderr."""
        err = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(os.environ, self.env, clear=True))
            for name, fn in patches.items():
                stack.enter_context(mock.patch.object(task_state, name, side_effect=fn))
            stack.enter_context(contextlib.redirect_stderr(err))
            with self.assertRaises(SystemExit):
                task_state.main(argv)
        return err.getvalue()

    def test_usage_reason_registry(self):
        core = task_state.axon_core
        self.assertTrue(core.is_usage_refusal("gate.missing"))
        self.assertFalse(core.is_usage_refusal(None))
        self.assertFalse(core.is_usage_refusal("nope"))
        with contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(core.AxonRefusal) as cm:
            core.fail("x", usage=True)
        self.assertEqual(cm.exception.reason, "usage.lookup")
        self.assertEqual(cm.exception.message, "x")
        self.assertEqual(cm.exception.code, 2)

    def test_invalid_transition_is_not_reported(self):
        # TASK-282 repro: a refusal with a copy-paste fix is a caller mistake.
        self.enable()
        tid = self.create_task()
        proc = self.cli("transition", tid, "--to", "plan", expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid transition", proc.stderr)
        self.assertNotIn("[axon-improve]", proc.stderr)
        self.assertEqual(self.improve_tasks(), [])

    def test_missing_scope_gate_is_not_reported(self):
        self.enable()
        tid = self.create_task()
        proc = self.cli("transition", tid, "--to", "discuss", expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("missing approvals: scope", proc.stderr)
        self.assertNotIn("[axon-improve]", proc.stderr)
        self.assertEqual(self.improve_tasks(), [])

    def test_missing_baseline_lease_refusal_is_not_reported(self):
        # TASK-335: an already-started inline task must not adopt the current HEAD;
        # that refusal is expected and keeps its remediation, but files no improve task.
        self.enable()
        tid = self.create_task()
        self.cli("default-branch", "set", "--branch", "main")
        state_path = self.repo / ".planning/state.json"
        state = json.loads(state_path.read_text())
        task = next(t for t in state["tasks"] if t["id"] == tid)
        task["step"] = "executing"
        task["workspace"]["executionScope"] = "default-branch"
        task["workspace"].pop("preExecuteHeadSha", None)
        state_path.write_text(json.dumps(state))
        proc = self.cli("lease", tid, "acquire", "--holder", "h2",
                        "--scope", "default-branch", expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("mode switch", proc.stderr)
        self.assert_not_reported(proc.stderr, "missing_pre_execute_baseline")
        self.assertFalse(
            (self.repo / ".planning/runtime/leases" / f"{tid}.json").exists())

    def test_review_missing_input_is_not_reported(self):
        # TASK-339: a missing/invalid review input file is a caller mistake, not an engine bug.
        self.enable()
        tid = self.create_task()
        for flag, name, body in (("--findings-file", "nope.json", None),
                                 ("--findings-file", "bad.json", "{oops"),
                                 ("--body-file", "nope.md", None)):
            if body is not None:
                (self.repo / name).write_text(body, encoding="utf-8")
            proc = self.cli("review", tid, "save", "--perspective", "code", "--verdict",
                            "PASS", flag, name, expect_ok=False)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)
            self.assertNotIn("[axon-improve]", proc.stderr)
        self.assertEqual(self.improve_tasks(), [])

    def test_engine_fault_refusal_is_still_reported(self):
        self.enable()
        tid = self.create_task()
        err = self.run_main(
            ["--repo", str(self.repo), "transition", tid, "--to", "discuss"],
            cmd_transition=lambda a: task_state.fail("state revision conflict"))
        self.assertIn("[axon-improve] created TASK-", err)

    def test_registry_matches_call_sites(self):
        import ast
        scripts = pathlib.Path(SCRIPT).parent
        files = [scripts / "task_state.py", *sorted((scripts / "axon_state").glob("*.py"))]
        reasons, usage_sites = set(), 0
        for path in files:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id == "fail"):
                    continue
                for kw in node.keywords:
                    if kw.arg == "reason":
                        self.assertIsInstance(kw.value, ast.Constant, f"{path}:{node.lineno}")
                        reasons.add(kw.value.value)
                    elif (kw.arg == "usage" and isinstance(kw.value, ast.Constant)
                          and kw.value.value is True):
                        usage_sites += 1
        core = task_state.axon_core
        self.assertEqual(reasons, set(core.USAGE_REASONS) - {"usage.lookup"})
        self.assertGreater(usage_sites, 0)

    def test_internal_guard_reuse_is_engine_fault(self):
        # A guard reused by an internal engine caller must not carry a caller reason.
        tid = self.create_task()
        core = task_state.axon_core
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.dict(task_state.ALLOWED_TRANSITIONS,
                                {"draft": {"discuss", "review"}}), \
                contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(core.AxonRefusal) as cm:
            task_state.transition_ship_to_review_for_drift_recovery(self.repo, tid)
        self.assertIsNone(cm.exception.reason)
        self.assertIn("spec.md is required", cm.exception.message)

    def test_stale_reason_cannot_classify_later_exit(self):
        self.enable()
        tid = self.create_task()
        argv = ["--repo", str(self.repo), "transition", tid, "--to", "discuss"]

        def swallow_then(final):
            def run(_args):
                try:
                    task_state.fail("x", reason="gate.missing")
                except SystemExit:
                    pass
                final()
            return run

        def engine_fail():
            task_state.fail("state revision conflict")

        def bare_exit():
            raise SystemExit(2)

        err = self.run_main(argv, cmd_transition=swallow_then(engine_fail))
        self.assertIn("[axon-improve] created TASK-", err)
        before = len(self.improve_tasks())
        err = self.run_main(argv, cmd_transition=swallow_then(bare_exit))
        self.assertNotIn("[axon-improve]", err)
        self.assertEqual(len(self.improve_tasks()), before)

    def test_lookup_refusal_is_not_reported(self):
        self.enable()
        # A lifecycle verb: `show` is outside IMPROVE_LIFECYCLE_VERBS and would pass anyway.
        proc = self.cli("transition", "TASK-999", "--to", "ship", expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown task", proc.stderr)
        self.assertNotIn("[axon-improve]", proc.stderr)
        self.assertEqual(self.improve_tasks(), [])

    # TASK-283: ship gate/state and checkpoint input refusals are caller mistakes.

    def merge_local_task(self, head, ev_head=None, base="b" * 40):
        rec = {"status": "PASS", "headSha": ev_head or head, "baseSha": base}
        return {"id": "X", "evidence": {"review": dict(rec), "verify": dict(rec)},
                "approvals": {"userReadiness": {"decision": "approved",
                              "headSha": ev_head or head, "baseSha": base}}}

    def run_merge_local(self, tid, task, head, **extra):
        """Drive the real main/cmd_ship_route into the real require_local_merge_proof."""
        repo = self.repo
        patches = dict(
            require_valid_task_workspace=lambda r, t: {"headSha": head,
                                                       "worktree": str(repo)},
            git_worktree_status=lambda root: [],
            cmd_ship=lambda a: task_state.require_local_merge_proof(
                repo, task_id=tid, task=task))
        patches.update(extra)
        return self.run_main(
            ["--repo", str(repo), "ship", tid, "--outcome", "merge-local"], **patches)

    def head(self):
        return task_state.rev_parse(self.repo, "HEAD")

    def assert_not_reported(self, err, message):
        self.assertIn(message, err)
        self.assertNotIn("[axon-improve]", err)
        self.assertEqual(self.improve_tasks(), [])

    def test_merge_local_missing_evidence_is_not_reported(self):
        self.enable()
        tid = self.create_task()
        err = self.run_merge_local(tid, {"id": "X"}, self.head())
        self.assert_not_reported(
            err, "requires recorded review, verify, and userReadiness")

    def test_merge_local_stale_head_is_not_reported(self):
        self.enable()
        tid = self.create_task()
        head = self.head()
        err = self.run_merge_local(tid, self.merge_local_task(head, ev_head="c" * 40),
                                   head)
        self.assert_not_reported(err, "is not the authorized reviewed result")

    def merge_local_no_ff_patches(self, remote_head):
        return dict(
            resolve_default_branch=lambda r: "main",
            canonical_remote_identity=lambda r, rem: "x",
            remote_target_sha=lambda r, rem, br: remote_head)

    def test_merge_local_not_a_pushed_no_ff_merge_is_not_reported(self):
        self.enable()
        tid = self.create_task()
        real_head = self.head()
        err = self.run_merge_local(tid, self.merge_local_task("d" * 40), "d" * 40,
                                   **self.merge_local_no_ff_patches(real_head))
        self.assert_not_reported(err, "exact parents of a pushed --no-ff merge")

    def test_ship_outside_ship_step_is_not_reported(self):
        self.enable()
        tid = self.create_task()
        proc = self.cli("ship", tid, "--outcome", "keep", expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assert_not_reported(proc.stderr, "ship --outcome keep needs step in {ship}")

    def test_pending_decision_array_is_not_reported(self):
        # TASK-286 repro: a malformed --pending-decision stays refused, not captured.
        self.enable()
        tid = self.create_task()
        state_path = self.repo / ".planning/state.json"
        before = state_path.read_text()
        proc = self.cli("checkpoint", tid, "--kind", "x", "--pending-decision",
                        '["plan"]', expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn('{"kind":"ship_choice"}', proc.stderr)
        self.assert_not_reported(proc.stderr, "accepted forms")
        # Strict format: nothing was recorded for the refused checkpoint.
        self.assertEqual(state_path.read_text(), before)
        self.assertIsNone(task_state.get_task(json.loads(before), tid).get("pendingDecision"))

    # TASK-291: undeclared dirty files at checkpoint time.

    def dirty_spec(self, tid):
        (self.repo / ".planning/tasks" / tid / "spec.md").write_text("# draft\n")
        return f".planning/tasks/{tid}/spec.md"

    def dirty_note(self):
        note = self.repo / ".planning/research/explorations/note.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("# note\n")

    def test_own_undeclared_dirty_checkpoint_is_not_reported(self):
        # TASK-281/TASK-291 repro: spec.md written before the task_created checkpoint.
        self.enable()
        tid = self.create_task()
        spec_rel = self.dirty_spec(tid)
        proc = self.cli("checkpoint", tid, "--kind", "task_created", "--artifacts",
                        f".planning/tasks/{tid}/task.md", expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn(f"undeclared dirty files in .planning: tasks/{tid}/spec.md",
                      proc.stderr)
        self.assertIn(f"add this task's files to --artifacts ({spec_rel})", proc.stderr)
        self.assertNotIn("sync --manual", proc.stderr)
        self.assert_not_reported(proc.stderr, "undeclared dirty files")

    def test_foreign_residue_is_committed_and_own_file_still_refused(self):
        # TASK-316: residue outside the task directory cannot be declared, so the engine
        # commits it on its own; the task's own undeclared file is still the caller's.
        self.enable()
        tid = self.create_task()
        spec_rel = self.dirty_spec(tid)
        self.dirty_note()
        proc = self.cli("checkpoint", tid, "--kind", "task_created", "--artifacts",
                        f".planning/tasks/{tid}/task.md", expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn(f"add this task's files to --artifacts ({spec_rel})", proc.stderr)
        self.assertNotIn("sync --manual", proc.stderr)
        self.assert_not_reported(proc.stderr, "undeclared dirty files")
        self.assertEqual(self.improve_tasks(), [])
        planning = str(self.repo / ".planning")
        note = "research/explorations/note.md"
        status = subprocess.run(
            ["git", "-C", planning, "status", "--porcelain", "--no-renames",
             "--untracked-files=all"], capture_output=True, text=True, check=True).stdout
        self.assertNotIn(note, {line[3:] for line in status.splitlines()})
        subject = subprocess.run(
            ["git", "-C", planning, "log", "-1", "--format=%s", "--", note],
            capture_output=True, text=True, check=True).stdout
        self.assertIn("[planning] residue:", subject)

    def test_unflushable_foreign_residue_is_still_an_engine_fault(self):
        # When the separate residue commit cannot be made, the refusal keeps its old
        # shape: full path list, no caller reason, so improve still files it.
        tid = self.create_task()
        self.dirty_note()
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(task_state, "_commit_planning_paths", return_value=False):
            row = task_state._end_one(self.repo, tid, None, None, [], False)
        self.assertEqual(row["outcome"], "failed")
        self.assertTrue(row["error"].startswith("undeclared dirty files in .planning: "),
                        row["error"])
        self.assertIn("research/explorations/note.md", row["error"])

    def test_foreign_task_file_in_remote_mode_is_not_reported(self):
        # TASK-391: a parallel task's dirty plan.md in remote mode is a usage refusal that
        # names the cause, not an engine fault for improve to file.
        self.enable()
        tid = self.create_task()
        planning = str(self.repo / ".planning")
        task_state.set_planning_sync_mode(self.repo, "remote")
        subprocess.run(["git", "-C", planning, "commit", "-qam", "remote sync"],
                       capture_output=True, check=True)
        foreign = self.repo / ".planning/tasks/TASK-999/plan.md"
        foreign.parent.mkdir(parents=True, exist_ok=True)
        foreign.write_text("# plan\n")
        proc = self.cli("checkpoint", tid, "--kind", "task_created", "--artifacts",
                        f".planning/tasks/{tid}/task.md", expect_ok=False)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("undeclared dirty files in .planning: tasks/TASK-999/plan.md",
                      proc.stderr)
        self.assertIn("sync --manual", proc.stderr)
        self.assert_not_reported(proc.stderr, "undeclared dirty files")

    def test_own_deleted_file_points_to_sync_not_artifacts(self):
        # A deleted task file cannot be passed to --artifacts (it must exist), so the only
        # honest remedy is sync/revert; still the caller's own file, so not reported.
        self.enable()
        tid = self.create_task()
        (self.repo / ".planning/tasks" / tid / "summary.md").unlink()
        proc = self.cli("checkpoint", tid, "--kind", "task_created", "--artifacts",
                        f".planning/tasks/{tid}/task.md", expect_ok=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("sync --manual", proc.stderr)
        self.assertNotIn("add this task's files", proc.stderr)
        self.assert_not_reported(proc.stderr, "undeclared dirty files")

    def test_declared_dirty_checkpoint_records_both_artifacts(self):
        self.enable()
        tid = self.create_task()
        spec_rel = self.dirty_spec(tid)
        task_rel = f".planning/tasks/{tid}/task.md"
        proc = self.cli("checkpoint", tid, "--kind", "task_created", "--artifacts",
                        f"{task_rel},{spec_rel}")
        artifacts = json.loads(proc.stdout)["checkpoint"]["artifacts"]
        self.assertEqual(set(artifacts), {task_rel, spec_rel})
        self.assertEqual(self.improve_tasks(), [])

    def test_ship_git_fault_is_still_reported(self):
        self.enable()
        tid = self.create_task()
        head = self.head()
        err = self.run_merge_local(
            tid, self.merge_local_task(head), head,
            resolve_default_branch=lambda r: "no-such-branch")
        self.assertIn("cannot resolve the local target branch", err)
        self.assertIn("[axon-improve] created TASK-", err)

    def test_merge_local_dirty_split_keeps_missing_head_reported(self):
        self.enable()
        tid = self.create_task()
        head = self.head()
        err = self.run_merge_local(
            tid, self.merge_local_task(head), head,
            require_valid_task_workspace=lambda r, t: {"headSha": None,
                                                       "worktree": str(self.repo)})
        self.assertIn("exact clean task result", err)
        self.assertIn("[axon-improve] created TASK-", err)

    def test_merge_local_remote_split_keeps_ls_remote_failure_reported(self):
        self.enable()
        tid = self.create_task()
        err = self.run_merge_local(tid, self.merge_local_task("d" * 40), "d" * 40,
                                   **self.merge_local_no_ff_patches(None))
        self.assertIn("not pushed to the configured remote", err)
        self.assertIn("[axon-improve] created TASK-", err)

    def test_merge_local_rev_list_failure_is_still_reported(self):
        self.enable()
        tid = self.create_task()
        real_head = self.head()
        real_git = task_state._git

        def failing_rev_list(repo, *args, **kwargs):
            if args[:1] == ("rev-list",):
                return subprocess.CompletedProcess(args, 128, "", "fatal: boom")
            return real_git(repo, *args, **kwargs)

        err = self.run_merge_local(tid, self.merge_local_task("d" * 40), "d" * 40,
                                   _git=failing_rev_list,
                                   **self.merge_local_no_ff_patches(real_head))
        self.assertIn("exact parents of a pushed --no-ff merge", err)
        self.assertIn("[axon-improve] created TASK-", err)

    def test_end_handoff_checkpoint_refusal_is_engine_fault(self):
        # `end` reuses cmd_checkpoint internally: a caller-tagged checkpoint refusal
        # raised there must leave the handoff as an engine fault (reason None).
        tid = self.create_task()
        core = task_state.axon_core
        real_wrap = task_state.as_engine_fault
        escaped = []

        @contextlib.contextmanager
        def spy_wrap():
            try:
                with real_wrap():
                    yield
            except core.AxonRefusal as exc:
                escaped.append(exc.reason)
                raise

        def tagged_refusal(_args):
            task_state.fail("artifact path x is outside task directory y",
                            reason="usage.argument")

        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(task_state, "as_engine_fault", spy_wrap), \
                mock.patch.object(task_state, "cmd_checkpoint", side_effect=tagged_refusal):
            row = task_state._end_one(self.repo, tid, None, None, [], False)
        self.assertEqual(row["outcome"], "failed")
        self.assertIn("outside task directory", row["error"])
        self.assertEqual(escaped, [None])

    def test_end_error_omits_checkpoint_hint(self):
        # TASK-291 review: `end` has no checkpoint --artifacts, so the refusal's hint
        # line is wrong advice there and must not lead row["error"].
        tid = self.create_task()
        self.dirty_spec(tid)
        # TASK-316: outside-task residue is committed on the way and announced with a
        # `note:` line, which is not the error either.
        self.dirty_note()
        with mock.patch.dict(os.environ, self.env, clear=True):
            row = task_state._end_one(self.repo, tid, None, None, [], False)
        self.assertEqual(row["outcome"], "failed")
        self.assertTrue(row["error"].startswith("undeclared dirty files in .planning: "),
                        row["error"])
        self.assertNotIn("hint:", row["error"])
        self.assertNotIn("note:", row["error"])

    def test_ship_commit_unreadable_parent_is_still_reported(self):
        self.enable()
        tid = self.create_task()
        err = self.run_ship_commit(tid, self.head(), parent=None)
        self.assertIn("generated's parent must equal --pre", err)
        self.assertIn("[axon-improve] created TASK-", err)

    def test_ship_commit_wrong_parent_is_not_reported(self):
        self.enable()
        tid = self.create_task()
        err = self.run_ship_commit(tid, self.head(), parent="f" * 40)
        self.assert_not_reported(err, "generated's parent must equal --pre")

    def run_ship_commit(self, tid, workspace_head, marker=None, parent="HEAD"):
        head = self.head()
        parent = head if parent == "HEAD" else parent
        return self.run_main(
            ["--repo", str(self.repo), "evidence", tid, "ship-commit",
             "--pre", head, "--generated", head],
            commit_parent=lambda r, s: parent,
            ship_generated_chain=lambda *a, **k: [],
            resolve_execution_workspace=lambda r, t, **k: {"headSha": workspace_head},
            ship_gate_marker=lambda t: marker)

    def test_ship_commit_missing_head_is_still_reported(self):
        self.enable()
        tid = self.create_task()
        err = self.run_ship_commit(tid, None)
        self.assertIn("generated must equal the current task-branch HEAD", err)
        self.assertIn("[axon-improve] created TASK-", err)

    def test_ship_commit_corrupt_marker_is_still_reported(self):
        self.enable()
        tid = self.create_task()
        marker = {"bumpApplied": True, "effectPreHeadSha": None,
                  "effectPaths": [], "effectExpectedTree": {}}
        err = self.run_ship_commit(tid, self.head(), marker)
        self.assertIn("does not continue the exact pending effect result", err)
        self.assertIn("[axon-improve] created TASK-", err)

    def test_ship_commit_wrong_pre_is_not_reported(self):
        self.enable()
        tid = self.create_task()
        marker = {"bumpApplied": True, "effectPreHeadSha": "e" * 40,
                  "effectPaths": [], "effectExpectedTree": {}}
        err = self.run_ship_commit(tid, self.head(), marker)
        self.assert_not_reported(
            err, "does not continue the exact pending effect result")


if __name__ == "__main__":
    unittest.main()
