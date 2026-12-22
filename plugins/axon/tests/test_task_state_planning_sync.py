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
from unittest import mock
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (
    _AXON_HOME,
    BLOCK_EFFECT,
    BUMP_EFFECT,
    NOOP_BUMP_EFFECT,
    SCRIPT,
    make_shippable,
    task_state,
)


class PlanningSyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        for k, v in (("user.email", "t@t.co"), ("user.name", "t")):
            subprocess.run(["git", "-C", str(self.repo), "config", k, v], check=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        self.init_data = json.loads(out.getvalue())

    def tearDown(self):
        self.temp.cleanup()

    def planning(self):
        return self.repo / ".planning"

    def run_cmd(self, fn, **ns):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn(task_state.argparse.Namespace(repo=str(self.repo), **ns))
        text = out.getvalue().strip()
        return json.loads(text) if text else None

    def create_task(self):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Demo title", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None, assignee=None,
            labels=None, external_ref=None, severity=None, due_at=None,
            operation_id=f"op-{uuid.uuid4().hex}"))

    def test_init_bootstraps_planning_repo_and_exclude(self):
        self.assertEqual(self.init_data["planningRepo"], "local")
        self.assertTrue(self.init_data["planningRepoCreated"])
        self.assertTrue(self.init_data["excludeApplied"])
        self.assertTrue((self.planning() / ".git").exists())
        exclude = (self.repo / ".git" / "info" / "exclude").read_text()
        self.assertIn("/.planning/", exclude)
        self.assertIn("runtime/", (self.planning() / ".gitignore").read_text())

    def test_leftover_atomic_write_temp_file_never_reaches_a_planning_commit(self):
        # TASK-548: a writer killed mid-write left `.state.json.<random>` behind and the
        # next command committed and pushed it as residue.
        (self.planning() / ".state.json.gwvekqis").write_text("{}", encoding="utf-8")
        self.create_task()
        self.assertFalse(task_state.planning_residue(self.repo)["dirty"])
        tracked = subprocess.run(["git", "-C", str(self.planning()), "ls-files"],
                                 capture_output=True, text=True, check=True).stdout
        self.assertIn("state.json", tracked.split())
        self.assertNotIn(".state.json.gwvekqis", tracked)

    def test_preflight_failure_says_when_an_earlier_step_was_applied(self):
        # TASK-553: ship recorded its outcome, then a later step's fetch failed and the
        # payload's bare `mutationApplied: false` read as "nothing happened".
        def refused():
            err = io.StringIO()
            fetch = mock.Mock(returncode=1)
            with mock.patch.object(task_state, "planning_sync_mode", return_value="remote"), \
                    mock.patch.object(task_state, "planning_fetch", return_value=fetch), \
                    mock.patch.object(task_state, "guard_pending_push"), \
                    mock.patch.object(task_state, "auto_commit_enabled", return_value=True), \
                    mock.patch.object(task_state, "planning_remote_preflight",
                                      return_value={"ok": False, "reason": "fetch-failed"}), \
                    contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
                with task_state.planning_mutation(self.repo, "later step"):
                    self.fail("the writer body must not run")
            return json.loads(err.getvalue().strip().splitlines()[-1])

        with mock.patch.object(task_state, "_MUTATIONS_APPLIED", 0):
            first = refused()
            self.assertNotIn("earlierStepsApplied", first)
            with task_state.planning_mutation(self.repo, "first step"):
                pass
            second = refused()
        self.assertFalse(second["mutationApplied"])
        self.assertEqual(second["earlierStepsApplied"], 1)
        self.assertIn("earlier step", second["note"])

    def test_init_is_idempotent(self):
        data = self.run_cmd(task_state.cmd_init)
        self.assertFalse(data["planningRepoCreated"])
        self.assertFalse(data["excludeApplied"])
        exclude = (self.repo / ".git" / "info" / "exclude").read_text()
        self.assertEqual(exclude.count("/.planning/"), 1)

    def test_gitignore_cleanup_flag(self):
        self.assertFalse(self.init_data["gitignoreCleanupNeeded"])
        (self.repo / ".gitignore").write_text("/.planning/\n")
        data = self.run_cmd(task_state.cmd_init)
        self.assertTrue(data["gitignoreCleanupNeeded"])

    def test_sync_auto_disabled_is_noop(self):
        self.run_cmd(task_state.cmd_config_git, auto_commit="off")
        self.create_task()
        data = self.run_cmd(task_state.cmd_sync, command="discuss", task="TASK-1",
                            note=None, manual=False)
        self.assertEqual(data, {
            "synced": False,
            "reason": "autoCommit disabled",
            "reminder": True,
        })

    def test_sync_manual_commits_with_message_and_suggests_enable(self):
        self.run_cmd(task_state.cmd_config_git, auto_commit="off")
        self.create_task()
        data = self.run_cmd(task_state.cmd_sync, command="discuss", task="TASK-1",
                            note=None, manual=True)
        self.assertTrue(data["synced"])
        self.assertEqual(data["message"], "[TASK-1] discuss(draft): Demo title")
        self.assertTrue(data["suggestEnableAuto"])
        # second manual sync with nothing pending is a clean no-op
        data2 = self.run_cmd(task_state.cmd_sync, command="discuss", task="TASK-1",
                             note=None, manual=True)
        self.assertEqual(data2, {"synced": False, "reason": "clean"})

    def test_sync_does_not_commit_runtime(self):
        self.run_cmd(task_state.cmd_config_git, auto_commit="on")
        self.create_task()
        self.run_cmd(task_state.cmd_sync, command="create", task="TASK-1",
                     note=None, manual=False)
        tracked = subprocess.run(
            ["git", "-C", str(self.planning()), "ls-files", "runtime/"],
            text=True, capture_output=True).stdout.strip()
        self.assertEqual(tracked, "")

    def test_config_git_toggle(self):
        self.assertTrue(self.run_cmd(task_state.cmd_config_git, auto_commit=None)["autoCommit"])
        self.assertFalse(self.run_cmd(task_state.cmd_config_git, auto_commit="off")["autoCommit"])
        self.assertFalse(task_state.auto_commit_enabled(self.repo))
        self.assertTrue(self.run_cmd(task_state.cmd_config_git, auto_commit="on")["autoCommit"])

    def test_project_level_sync_message(self):
        (self.planning() / "note.txt").write_text("x")
        data = self.run_cmd(task_state.cmd_sync, command="init", task=None,
                            note="bootstrap", manual=True)
        self.assertEqual(data["message"], "[planning] init: bootstrap")

    def _planning_log_count(self):
        return len(task_state._git(self.planning(), "log", "--oneline",
                                   check=False).stdout.splitlines())

    def _planning_dirty(self):
        task_state._git(self.planning(), "add", "-A", check=False)
        return bool(task_state._git(self.planning(), "status", "--porcelain",
                                    check=False).stdout.strip())

    def test_mutation_auto_commits_planning_without_explicit_sync(self):
        # Engine finalizer: create + an approval mutation each auto-commit, and the
        # planning tree is left clean — no explicit `sync` call in this test.
        self.create_task()
        after_create = self._planning_log_count()
        self.assertGreaterEqual(after_create, 1)
        self.assertFalse(self._planning_dirty())
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", gate="scope",
            decision="approved", by="t", note=None))
        self.assertGreater(self._planning_log_count(), after_create)
        self.assertFalse(self._planning_dirty())

    def test_mutation_leaves_dirty_when_autocommit_off(self):
        self.run_cmd(task_state.cmd_config_git, auto_commit="off")
        self.create_task()  # finalizer is a no-op when autoCommit is off
        self.assertTrue(self._planning_dirty())

    def test_project_level_mutations_auto_commit(self):
        self.create_task()
        (self.repo / "base.txt").write_text("base", encoding="utf-8")
        task_state._git(self.repo, "add", "base.txt", check=True)
        task_state._git(self.repo, "commit", "-m", "base", check=True)
        branch = task_state.current_branch(self.repo)
        cases = [
            ("default branch", lambda: task_state.cmd_default_branch(
                task_state.argparse.Namespace(
                    repo=str(self.repo), action="set", branch=branch))),
            ("journal", lambda: task_state.cmd_journal(
                task_state.argparse.Namespace(
                    repo=str(self.repo), action="add", task="TASK-1",
                    command="test", phase="proposed", scope="scope",
                    preview=None, decision=None, status=None, artifact=None,
                    verify=None, blocker=None, note=None, by="test", next=None,
                    op=None, month=None))),
            ("configure", lambda: task_state.cmd_configure(
                task_state.argparse.Namespace(repo=str(self.repo)))),
            ("doctor fix", lambda: task_state.cmd_doctor(
                task_state.argparse.Namespace(repo=str(self.repo), fix=True))),
        ]
        for label, mutate in cases:
            with self.subTest(label=label):
                mutate()
                self.assertFalse(self._planning_dirty())

    def test_enabling_autocommit_flushes_pending_changes(self):
        self.run_cmd(task_state.cmd_config_git, auto_commit="off")
        self.create_task()
        self.assertTrue(self._planning_dirty())
        payload = self.run_cmd(task_state.cmd_config_git, auto_commit="on")
        self.assertTrue(payload["autoCommit"])
        self.assertTrue(payload["synced"])
        self.assertFalse(self._planning_dirty())

    def test_auto_sync_failure_is_partial_failure(self):
        self.create_task()
        original = task_state.planning_sync
        task_state.planning_sync = lambda *a, **k: {
            "synced": False, "reason": "commit-failed", "detail": "boom"
        }
        try:
            with self.assertRaises(task_state.PlanningSyncFailure):
                task_state.cmd_approval(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id="TASK-1", gate="scope",
                    decision="approved", by="test", note=None))
        finally:
            task_state.planning_sync = original
        state = json.loads((self.repo / ".planning/state.json").read_text())
        self.assertEqual(
            state["tasks"][0]["approvals"]["scope"]["decision"], "approved")

    def test_successful_commit_but_dirty_afterwards_is_failure(self):
        self.create_task()
        (self.repo / ".planning" / "late.txt").write_text("pending", encoding="utf-8")
        original_git = task_state._git
        status_calls = 0

        def dirty_after_commit(repo, *args, **kwargs):
            nonlocal status_calls
            result = original_git(repo, *args, **kwargs)
            if args[:2] == ("status", "--porcelain"):
                status_calls += 1
                if status_calls >= 2:
                    return subprocess.CompletedProcess(args, 0, "late.txt\n", "")
            return result

        task_state._git = dirty_after_commit
        try:
            result = task_state.planning_sync(
                self.repo, "test", manual=True, strict=False)
        finally:
            task_state._git = original_git
        self.assertEqual(result["reason"], "dirty-after-commit")


class PlanningResidueTest(unittest.TestCase):
    """Auto-sync only runs inside `planning_mutation`, so a control-plane file written
    after a command's last mutating verb (canonically the hand-off `summary.md` at a
    terminal step) has no commit to ride along with. It must be reported, and flushed
    under its own message instead of folded into the next task's commit."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        for k, v in (("user.email", "t@t.co"), ("user.name", "t")):
            subprocess.run(["git", "-C", str(self.repo), "config", k, v], check=True)
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
            self.create_task()

    def tearDown(self):
        self.temp.cleanup()

    def planning(self):
        return self.repo / ".planning"

    def create_task(self):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Demo title", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None,
            assignee=None, labels=None, external_ref=None, severity=None,
            due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))

    def approve(self):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_approval(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", gate="scope",
                decision="approved", by="t", note=None))

    def orphan_summary(self, text="SHIPPED — written after the last mutating verb\n"):
        """Reproduce the real failure: a hand-off summary write with no mutation left."""
        path = self.planning() / "tasks" / "TASK-1" / "summary.md"
        path.write_text(text, encoding="utf-8")
        return path

    def log_lines(self):
        return task_state._git(self.planning(), "log", "--oneline",
                               check=False).stdout.splitlines()

    def files_in(self, ref):
        return set(task_state._git(
            self.planning(), "show", "--name-only", "--format=", ref,
            check=False).stdout.split())

    def test_residue_is_reported_by_planning_residue(self):
        self.assertFalse(task_state.planning_residue(self.repo)["dirty"])
        self.orphan_summary()
        residue = task_state.planning_residue(self.repo)
        self.assertTrue(residue["dirty"])
        self.assertEqual(residue["count"], 1)
        self.assertEqual(residue["paths"], ["tasks/TASK-1/summary.md"])
        self.assertFalse(residue["truncated"])

    def test_residue_gets_its_own_commit_not_the_next_task_commit(self):
        """The provenance fix: the orphan must NOT be inside the next mutation's commit."""
        self.orphan_summary()
        before = len(self.log_lines())
        self.approve()
        after = self.log_lines()
        self.assertEqual(len(after), before + 2, "expected a residue commit + the approval commit")
        residue_commit, mutation_commit = after[1], after[0]
        self.assertIn("[planning] residue:", residue_commit)
        self.assertIn("[TASK-1] scope", mutation_commit)
        self.assertEqual(self.files_in("HEAD~1"), {"tasks/TASK-1/summary.md"})
        # The mutation commit legitimately rewrites summary.md (engine-owned block,
        # TASK-243), but the orphan text itself was already committed as residue.
        orphan_diff = task_state._git(
            self.planning(), "show", "--format=", "HEAD", "--",
            "tasks/TASK-1/summary.md", check=False).stdout
        self.assertNotIn("+SHIPPED", orphan_diff)

    def test_planning_tree_is_clean_after_the_next_mutation(self):
        self.orphan_summary()
        self.approve()
        self.assertFalse(task_state.planning_residue(self.repo)["dirty"])

    def test_no_residue_means_no_extra_commit(self):
        before = len(self.log_lines())
        self.approve()
        self.assertEqual(len(self.log_lines()), before + 1)

    def test_flush_is_skipped_before_the_first_commit(self):
        """Bootstrap: with no HEAD yet a dirty tree is just the initial layout, so the
        flush must stand down rather than commit the whole workspace as `residue`."""
        fresh = pathlib.Path(self.temp.name) / "fresh"
        fresh.mkdir()
        subprocess.run(["git", "-C", str(fresh), "init", "-q"], check=True)
        (fresh / ".planning").mkdir()
        subprocess.run(["git", "-C", str(fresh / ".planning"), "init", "-q"], check=True)
        (fresh / ".planning" / "state.json").write_text("{}", encoding="utf-8")
        self.assertEqual(
            task_state.flush_planning_residue(fresh),
            {"flushed": False, "reason": "bootstrap"})

    def test_flush_is_noop_when_autocommit_is_off(self):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_config_git(task_state.argparse.Namespace(
                repo=str(self.repo), auto_commit="off"))
        self.orphan_summary()
        before = len(self.log_lines())
        result = task_state.flush_planning_residue(self.repo)
        self.assertFalse(result["flushed"])
        self.assertEqual(len(self.log_lines()), before)

    def test_preflight_surfaces_residue_at_command_entry(self):
        self.orphan_summary()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_preflight(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=None, status=None, steps=None,
                context=None))
        payload = json.loads(out.getvalue())["planningResidue"]
        self.assertTrue(payload["dirty"])
        self.assertIn("tasks/TASK-1/summary.md", payload["paths"])

    def test_doctor_flags_the_dirty_planning_tree(self):
        codes = {issue["code"] for issue in
                 task_state.doctor_data(self.repo)["issues"]}
        self.assertNotIn("planning_tree_dirty", codes)
        self.orphan_summary()
        issues = [issue for issue in task_state.doctor_data(self.repo)["issues"]
                  if issue["code"] == "planning_tree_dirty"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["severity"], "warning")
        self.assertIn("tasks/TASK-1/summary.md", issues[0]["message"])

    def test_unreadable_status_is_unobserved_not_clean(self):
        """`observed=False` must never be rendered as a clean tree — same honesty rule as
        a task context's `visibility`."""
        original = task_state._git

        def failing_status(root, *args, **kwargs):
            if args[:2] == ("status", "--porcelain"):
                return subprocess.CompletedProcess(args, 128, "", "fatal: boom")
            return original(root, *args, **kwargs)

        task_state._git = failing_status
        try:
            residue = task_state.planning_residue(self.repo)
            codes = {issue["code"] for issue in
                     task_state.doctor_data(self.repo)["issues"]}
        finally:
            task_state._git = original
        self.assertFalse(residue["observed"])
        self.assertFalse(residue["dirty"])
        self.assertIn("planning_tree_unknown", codes)
        self.assertNotIn("planning_tree_dirty", codes)

    def test_clean_tree_is_observed(self):
        residue = task_state.planning_residue(self.repo)
        self.assertTrue(residue["observed"])
        self.assertFalse(residue["dirty"])

    def test_renamed_file_reports_the_destination_path(self):
        source = self.planning() / "tasks" / "TASK-1" / "summary.md"
        task_state._git(self.planning(), "mv", str(source.relative_to(self.planning())),
                        "tasks/TASK-1/summary-renamed.md", check=False)
        residue = task_state.planning_residue(self.repo)
        self.assertIn("tasks/TASK-1/summary-renamed.md", residue["paths"])
        self.assertNotIn("->", " ".join(residue["paths"]))

    def test_uninitialized_preflight_still_carries_the_key(self):
        """Consumers read planningResidue["dirty"] without an existence check."""
        bare = pathlib.Path(self.temp.name) / "bare"
        bare.mkdir()
        subprocess.run(["git", "-C", str(bare), "init", "-q"], check=True)
        payload = task_state.preflight_data(bare)
        self.assertFalse(payload["initialized"])
        self.assertIn("planningResidue", payload)
        self.assertFalse(payload["planningResidue"]["observed"])

    def test_residue_path_list_is_capped_but_count_is_true(self):
        for index in range(task_state.RESIDUE_PATH_SAMPLE + 5):
            (self.planning() / f"stray-{index}.md").write_text("x", encoding="utf-8")
        residue = task_state.planning_residue(self.repo)
        self.assertEqual(residue["count"], task_state.RESIDUE_PATH_SAMPLE + 5)
        self.assertEqual(len(residue["paths"]), task_state.RESIDUE_PATH_SAMPLE)
        self.assertTrue(residue["truncated"])


class PlanningRemoteSyncTest(unittest.TestCase):
    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        # Hermetic git: ignore the runner's global/system config (gpgsign, hooks, file
        # protocol) for both the engine and the raw fixture git calls below, and supply a
        # deterministic identity. This isolates the test from the developer's machine.
        self._env = {k: os.environ.get(k) for k in (
            "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_AUTHOR_NAME",
            "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")}
        os.environ.update({
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.co",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.co"})
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        self.remote = tempfile.mkdtemp()
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", self.remote], check=True)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.temp.cleanup()
        self._io.close()

    def planning(self):
        return self.repo / ".planning"

    def enable_remote(self):
        task_state.cmd_config_git(task_state.argparse.Namespace(
            repo=str(self.repo), auto_commit=None, sync="remote", remote=self.remote,
            confirm_disable_remote=False, retry_push=False, resume_after_rebase=False))

    def create(self, external_ref=None):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Task", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None, assignee=None,
            labels=None, external_ref=external_ref, severity=None, due_at=None,
            test_strategy=None, operation_id=f"op-{uuid.uuid4().hex}"))

    def remote_has_state(self):
        r = task_state._git(pathlib.Path(self.remote), "cat-file", "-e",
                            "main:state.json", check=False)
        return r.returncode == 0

    PLAN = ".planning/tasks/TASK-1/plan.md"

    def remote_has_file(self, path):
        r = task_state._git(pathlib.Path(self.remote), "cat-file", "-e",
                            f"main:{path}", check=False)
        return r.returncode == 0

    def write_task_file(self, name, text):
        path = self.planning() / "tasks" / "TASK-1" / name
        path.write_text(text, encoding="utf-8")
        return path

    def checkpoint(self, artifacts):
        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task="TASK-1", kind="review", artifacts=artifacts,
            pending_decision=None))

    def pgit(self, *args):
        return task_state._git(self.planning(), *args).stdout

    def push_from_clone(self, name, text):
        clone = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "clone", "-q", self.remote, str(clone)], check=True)
        (clone / name).parent.mkdir(parents=True, exist_ok=True)
        (clone / name).write_text(text, encoding="utf-8")
        for cmd in (["add", "-A"], ["commit", "-qm", "remote"], ["push", "-q", "origin", "HEAD:main"]):
            subprocess.run(["git", "-C", str(clone), *cmd], check=True)

    def track_plan(self, text):
        # A tracked, pushed plan.md, so a later edit is a modification the autostash carries.
        self.write_task_file("plan.md", text)
        self.pgit("add", "tasks/TASK-1/plan.md")
        self.pgit("commit", "-qm", "plan")
        self.pgit("push", "-q", "origin", "HEAD:main")

    def test_checkpoint_declared_artifact_passes_remote_preflight(self):
        self.enable_remote()
        self.create()
        plan = self.write_task_file("plan.md", "# Plan\n")
        self.checkpoint(self.PLAN)
        self.assertEqual(self.pgit("status", "--porcelain").strip(), "")
        self.assertTrue(self.remote_has_file("tasks/TASK-1/plan.md"))
        task = task_state.task_map(task_state.load_state(self.repo))["TASK-1"]
        self.assertEqual(task["checkpoints"][-1]["artifacts"][self.PLAN],
                         task_state._file_sha256(plan))

    def test_remote_checkpoint_refuses_undeclared_own_file(self):
        self.enable_remote()
        self.create()
        self.write_task_file("plan.md", "# Plan\n")
        self.write_task_file("other.md", "x\n")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            self.checkpoint(self.PLAN)
        self.assertIn("undeclared dirty files in .planning", err.getvalue())

    def test_preflight_allowed_dirty_unit(self):
        self.enable_remote()
        self.create()
        self.write_task_file("plan.md", "# Plan\n")
        ok = task_state.planning_remote_preflight(self.repo, allowed_dirty={self.PLAN})
        self.assertTrue(ok["ok"], ok)
        for refused in (task_state.planning_remote_preflight(
                            self.repo, allowed_dirty={"tasks/other.md"}),
                        task_state.planning_remote_preflight(self.repo)):
            self.assertEqual(refused["reason"], "dirty-before-preflight")
        with mock.patch.object(task_state, "_planning_dirty_paths", return_value=None):
            failed = task_state.planning_remote_preflight(self.repo, allowed_dirty={self.PLAN})
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["reason"], "status-failed")

    def test_preflight_rebases_with_dirty_declared_artifact(self):
        self.enable_remote()
        self.create()
        self.track_plan("# Plan\n")
        self.push_from_clone("remote.md", "from remote\n")
        plan = self.write_task_file("plan.md", "# Plan v2\n")
        pre = task_state.planning_remote_preflight(self.repo, allowed_dirty={self.PLAN})
        self.assertEqual((pre["ok"], pre.get("rebased")), (True, True), pre)
        self.assertTrue((self.planning() / "remote.md").is_file())
        self.assertEqual(plan.read_text(encoding="utf-8"), "# Plan v2\n")
        self.assertIn("tasks/TASK-1/plan.md", self.pgit("status", "--porcelain"))
        self.assertEqual(self.pgit("stash", "list").strip(), "")

    def test_preflight_autostash_conflict_is_a_rebase_conflict(self):
        # git exits 0 when the autostash re-apply conflicts; the unmerged file must fail it.
        self.enable_remote()
        self.create()
        self.track_plan("# Plan\n")
        self.push_from_clone("tasks/TASK-1/plan.md", "# Plan remote\n")
        self.write_task_file("plan.md", "# Plan local\n")
        pre = task_state.planning_remote_preflight(self.repo, allowed_dirty={self.PLAN})
        self.assertFalse(pre["ok"])
        self.assertIn(pre["reason"], ("rebase-conflict", "rebase-failed"))

    def test_enable_remote_pushes_history(self):
        self.enable_remote()
        self.assertEqual(task_state.planning_sync_mode(self.repo), "remote")
        self.assertTrue(task_state.auto_commit_enabled(self.repo))
        self.assertTrue(self.remote_has_state())

    def test_remote_mutation_pushes(self):
        self.enable_remote()
        self.create()
        head = subprocess.run(["git", "-C", str(self.planning()), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        remote_head = task_state._git(
            pathlib.Path(self.remote), "rev-parse", "main", check=False).stdout.strip()
        self.assertEqual(head, remote_head)
        self.assertIsNone(task_state.read_remote_sync(self.repo))

    def test_autocommit_off_blocked_when_remote(self):
        self.enable_remote()
        with self.assertRaises(SystemExit):
            task_state.cmd_config_git(task_state.argparse.Namespace(
                repo=str(self.repo), auto_commit="off", sync=None, remote=None,
                confirm_disable_remote=False, retry_push=False, resume_after_rebase=False))

    def test_disable_remote_requires_confirmation(self):
        self.enable_remote()
        with self.assertRaises(SystemExit):
            task_state.cmd_config_git(task_state.argparse.Namespace(
                repo=str(self.repo), auto_commit=None, sync="local", remote=None,
                confirm_disable_remote=False, retry_push=False, resume_after_rebase=False))
        task_state.cmd_config_git(task_state.argparse.Namespace(
            repo=str(self.repo), auto_commit=None, sync="local", remote=None,
            confirm_disable_remote=True, retry_push=False, resume_after_rebase=False))
        self.assertEqual(task_state.planning_sync_mode(self.repo), "local")

    def test_onboarding_rejects_non_axon_remote(self):
        # Put a non-AXON commit on the remote's main.
        work = tempfile.mkdtemp()
        subprocess.run(["git", "clone", "-q", self.remote, work], check=True)
        for k, v in (("user.email", "t@t.co"), ("user.name", "t")):
            subprocess.run(["git", "-C", work, "config", k, v], check=True)
        (pathlib.Path(work) / "readme.txt").write_text("not axon")
        subprocess.run(["git", "-C", work, "add", "-A"], check=True)
        subprocess.run(["git", "-C", work, "commit", "-q", "-m", "x"], check=True)
        subprocess.run(["git", "-C", work, "push", "-q", "origin", "HEAD:main"], check=True)
        result = task_state.enable_planning_remote(self.repo, self.remote, fresh_init=False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "remote-not-axon")
        self.assertEqual(task_state.planning_sync_mode(self.repo), "local")

    def test_push_failure_records_pending_and_blocks(self):
        self.enable_remote()
        original = task_state.planning_push
        task_state.planning_push = lambda repo: {"pushed": False, "reason": "push-failed",
                                                 "detail": "simulated"}
        try:
            with self.assertRaises(task_state.PlanningSyncFailure):
                self.create()
            record = task_state.read_remote_sync(self.repo)
            self.assertTrue(record["planningCommitted"])
            self.assertFalse(record["planningPushed"])
            # New mutation is blocked while a push is pending.
            with self.assertRaises(task_state.PlanningSyncFailure):
                self.create()
        finally:
            task_state.planning_push = original
        # retry-push (HEAD unchanged) now succeeds and clears the record.
        result = task_state.planning_resume_push(self.repo, resume_after_rebase=False)
        self.assertTrue(result["resumed"])
        self.assertIsNone(task_state.read_remote_sync(self.repo))
        self.assertTrue(self.remote_has_state())

    def test_ls_remote_calls_are_bounded_by_the_network_timeout(self):
        # TASK-541: an unbounded ls-remote hung `ship open-pr` 2.5 h on a stalled ssh.
        seen = []

        def fake(root, *args, **kwargs):
            seen.append((args[0], kwargs.get("timeout")))
            if args[0] == "ls-remote":
                return subprocess.CompletedProcess(args, 124, stdout="",
                                                   stderr="axon: git ls-remote timed out")
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        original = task_state._git
        try:
            task_state._git = fake
            self.assertIsNone(task_state.remote_target_sha(self.repo, "origin", "main"))
            self.assertIsNone(task_state.remote_branch_sha(self.repo, "main"))
        finally:
            task_state._git = original
        timeouts = [t for name, t in seen if name == "ls-remote"]
        self.assertEqual(timeouts, [task_state.PLANNING_NETWORK_TIMEOUT_SECONDS] * 2)

    def test_planning_push_retries_once_after_a_timeout_only(self):
        # TASK-540: a timed-out push (rc 124) is tried again once; a rejected one is not.
        def fake(results):
            calls = []

            def run(root, *args, **kwargs):
                calls.append(args)
                rc = results[min(len(calls), len(results)) - 1]
                return subprocess.CompletedProcess(args, rc, stdout="",
                                                   stderr="axon: git push timed out after 30s"
                                                   if rc == 124 else "rejected")
            return run, calls

        original = task_state._git
        try:
            task_state._git, calls = fake([124, 0])
            self.assertTrue(task_state.planning_push(self.repo)["pushed"])
            self.assertEqual(len(calls), 2)
            task_state._git, calls = fake([1, 0])
            self.assertFalse(task_state.planning_push(self.repo)["pushed"])
            self.assertEqual(len(calls), 1)
            task_state._git, calls = fake([124, 124])
            self.assertFalse(task_state.planning_push(self.repo)["pushed"])
            self.assertEqual(len(calls), 2)
        finally:
            task_state._git = original

    def test_preflight_names_pending_push_recovery(self):
        # TASK-515: preflight must surface the unpushed commit and the exact
        # recovery before a mutation refuses with pending_push.
        self.enable_remote()
        self.assertNotIn("pendingPush", task_state.preflight_data(self.repo))
        original = task_state.planning_push
        task_state.planning_push = lambda repo: {"pushed": False, "reason": "push-failed",
                                                 "detail": "simulated"}
        try:
            with self.assertRaises(task_state.PlanningSyncFailure):
                self.create()
        finally:
            task_state.planning_push = original
        pending = task_state.preflight_data(self.repo)["pendingPush"]
        self.assertEqual(pending["recovery"], "sync --retry-push")
        self.assertIn("`sync --retry-push`", pending["message"])
        self.assertEqual(pending["commit"],
                         task_state.read_remote_sync(self.repo)["recordedCommit"])
        task_state.planning_resume_push(self.repo, resume_after_rebase=False)
        self.assertNotIn("pendingPush", task_state.preflight_data(self.repo))

    def _pending_record(self):
        self.enable_remote()
        original = task_state.planning_push
        task_state.planning_push = lambda repo: {"pushed": False, "reason": "push-failed",
                                                 "detail": "simulated"}
        try:
            with self.assertRaises(task_state.PlanningSyncFailure):
                self.create()
        finally:
            task_state.planning_push = original
        return task_state.remote_sync_path(self.repo)

    def test_retry_push_clears_record_when_commit_already_on_remote(self):
        # TASK-524: the recorded commit was pushed elsewhere and HEAD moved on; old
        # code refused with head-moved and left the next mutation blocked.
        self._pending_record()
        recorded = task_state.read_remote_sync(self.repo)["recordedCommit"]
        self.pgit("push", "-q", "origin", "HEAD:main")
        (self.planning() / "later.md").write_text("later\n", encoding="utf-8")
        self.pgit("add", "later.md")
        self.pgit("commit", "-qm", "later")
        self.assertNotEqual(self.pgit("rev-parse", "HEAD").strip(), recorded)
        result = task_state.planning_resume_push(self.repo, resume_after_rebase=False)
        self.assertEqual((result["resumed"], result.get("alreadyPushed")), (True, True), result)
        self.assertIsNone(task_state.read_remote_sync(self.repo))

    def test_retry_push_still_refuses_moved_head_when_commit_is_not_on_remote(self):
        self._pending_record()
        (self.planning() / "later.md").write_text("later\n", encoding="utf-8")
        self.pgit("add", "later.md")
        self.pgit("commit", "-qm", "later")
        result = task_state.planning_resume_push(self.repo, resume_after_rebase=False)
        self.assertEqual(result["reason"], "head-moved")
        self.assertIsNotNone(task_state.read_remote_sync(self.repo))

    def test_ship_followup_commits_stack_on_a_pending_push(self):
        # TASK-524: after an unpushed terminal commit, the post-merge records still
        # commit (locally) instead of failing the pending_push gate.
        self._pending_record()
        with task_state.ship_followup_push(self.repo):
            with task_state.planning_mutation(self.repo, "ship complete") as ctx:
                (self.planning() / "followup.md").write_text("x\n", encoding="utf-8")
        self.assertTrue(ctx.sync_result.get("pushDeferred"), ctx.sync_result)
        head = self.pgit("rev-parse", "HEAD").strip()
        self.assertEqual(task_state.read_remote_sync(self.repo)["recordedCommit"], head)
        self.assertFalse(self.remote_has_file("followup.md"))
        # Outside the follow-up the gate still blocks new work.
        with self.assertRaises(task_state.PlanningSyncFailure):
            self.create()
        result = task_state.planning_resume_push(self.repo, resume_after_rebase=False)
        self.assertTrue(result["resumed"], result)
        self.assertTrue(self.remote_has_file("followup.md"))

    def test_ship_followup_tolerates_a_failed_push(self):
        self.enable_remote()
        with mock.patch.object(task_state, "planning_push", return_value={
                "pushed": False, "reason": "push-failed", "detail": "simulated"}):
            with task_state.ship_followup_push(self.repo):
                with task_state.planning_mutation(self.repo, "ship-l3-debt record") as ctx:
                    (self.planning() / "debt.md").write_text("x\n", encoding="utf-8")
        self.assertEqual(ctx.sync_result["reason"], "push-failed")
        self.assertFalse(task_state.read_remote_sync(self.repo)["planningPushed"])

    def test_preflight_names_resume_after_rebase_when_head_moved(self):
        # Kills "always retry-push": planning_resume_push refuses retry-push
        # with head-moved once HEAD differs from the recorded commit.
        path = self._pending_record()
        record = json.loads(path.read_text(encoding="utf-8"))
        record["recordedCommit"] = "0" * 40
        path.write_text(json.dumps(record), encoding="utf-8")
        pending = task_state.preflight_data(self.repo)["pendingPush"]
        self.assertEqual(pending["recovery"], "sync --resume-after-rebase")

    def test_preflight_keeps_a_corrupt_pending_record_for_the_gate(self):
        # Kills "quarantine on read": preflight must leave the record so the
        # mutation gate still fails closed, and must not report it as clean.
        path = self._pending_record()
        path.write_text("{bad", encoding="utf-8")
        pending = task_state.preflight_data(self.repo)["pendingPush"]
        self.assertEqual(pending["recovery"], "project doctor")
        self.assertEqual(path.read_text(encoding="utf-8"), "{bad")
        with self.assertRaises(SystemExit):
            task_state.guard_pending_push(self.repo)

    def test_operation_marker_recorded_from_task_events(self):
        # Regression: the recovery record must capture a real operationId read from
        # tasks/TASK-NNN/events.jsonl (not the planning-repo root).
        self.enable_remote()
        original = task_state.planning_push
        task_state.planning_push = lambda repo: {"pushed": False, "reason": "push-failed",
                                                 "detail": "simulated"}
        try:
            with self.assertRaises(task_state.PlanningSyncFailure):
                self.create()
            record = task_state.read_remote_sync(self.repo)
            self.assertEqual(record["taskId"], "TASK-1")
            self.assertTrue(record["operationId"], "operationId must be recovered")
            head = subprocess.run(["git", "-C", str(self.planning()), "rev-parse", "HEAD"],
                                  capture_output=True, text=True).stdout.strip()
            self.assertTrue(task_state.commit_has_operation(
                self.planning(), head, "TASK-1", record["operationId"]))
        finally:
            task_state.planning_push = original

    def test_resume_after_rebase_verifies_operation(self):
        self.enable_remote()
        original = task_state.planning_push
        task_state.planning_push = lambda repo: {"pushed": False, "reason": "push-failed",
                                                 "detail": "simulated"}
        try:
            with self.assertRaises(task_state.PlanningSyncFailure):
                self.create()
        finally:
            task_state.planning_push = original
        # Simulate a manual rebase that rewrote the commit but kept the mutation.
        planning = str(self.planning())
        subprocess.run(["git", "-C", planning, "commit", "--amend", "--no-edit",
                        "--date", "now"], check=True, capture_output=True)
        result = task_state.planning_resume_push(self.repo, resume_after_rebase=True)
        self.assertTrue(result["resumed"], result)
        self.assertTrue(self.remote_has_state())

    def test_archived_alias_collision_is_ambiguous(self):
        # Two archived tasks sharing an alias must resolve as ambiguous, not pick one.
        loaded = {"tasks": [], "revision": 1}
        rec_a = {"id": "TASK-101", "externalRef": "DUP-1", "externalRefNormalized": "dup-1"}
        rec_b = {"id": "TASK-102", "externalRef": "DUP-1", "externalRefNormalized": "dup-1"}
        archive = self.planning() / "archive"
        archive.mkdir(parents=True, exist_ok=True)
        (archive / "TASK-101.json").write_text(json.dumps(rec_a))
        (archive / "TASK-102.json").write_text(json.dumps(rec_b))
        state = task_state.load_state(self.repo)
        res = task_state.resolve_task_identifier(state, self.repo, "DUP-1",
                                                 include_archived=True)
        self.assertEqual(res["resolution"], "ambiguous")

    def test_preflight_rebase_conflict(self):
        self.enable_remote()
        planning = str(self.planning())
        # Local divergent (unpushed) commit changing state.json.
        sp = self.planning() / "state.json"
        local = json.loads(sp.read_text())
        local["revision"] = local["revision"] + 1
        sp.write_text(json.dumps(local) + "\n")
        subprocess.run(["git", "-C", planning, "commit", "-q", "-am", "local change"], check=True)
        # Remote gets a different change to the same file.
        work = tempfile.mkdtemp()
        subprocess.run(["git", "clone", "-q", self.remote, work], check=True)
        for k, v in (("user.email", "t@t.co"), ("user.name", "t")):
            subprocess.run(["git", "-C", work, "config", k, v], check=True)
        rp = pathlib.Path(work) / "state.json"
        rdata = json.loads(rp.read_text())
        rdata["revision"] = rdata["revision"] + 9
        rp.write_text(json.dumps(rdata) + "\n")
        subprocess.run(["git", "-C", work, "commit", "-q", "-am", "remote change"], check=True)
        subprocess.run(["git", "-C", work, "push", "-q", "origin", "HEAD:main"], check=True)
        result = task_state.planning_remote_preflight(self.repo)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "rebase-conflict")
        # Leaves a recoverable in-progress rebase that doctor can flag.
        self.assertTrue(task_state.rebase_in_progress(self.planning())
                        or task_state.unmerged_files(self.planning()))
        subprocess.run(["git", "-C", planning, "rebase", "--abort"], capture_output=True)

    def test_preflight_fetch_sandbox_detail_has_escalation_hint(self):
        self.enable_remote()
        real_git = task_state._git

        def fake_git(cwd, *args, **kwargs):
            if args and args[0] == "fetch":
                return subprocess.CompletedProcess(
                    args, 1, "", "fatal: Operation not permitted")
            return real_git(cwd, *args, **kwargs)

        task_state._git = fake_git
        try:
            result = task_state.planning_remote_preflight(self.repo)
        finally:
            task_state._git = real_git

        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "fetch-failed")
        self.assertIn("sandbox", result["detail"].lower())

    def test_preflight_pull_network_detail_has_escalation_hint(self):
        self.enable_remote()
        real_git = task_state._git

        def fake_git(cwd, *args, **kwargs):
            if args and args[0] == "rebase" and not {"--abort", "--continue"} & set(args[1:]):
                return subprocess.CompletedProcess(
                    args, 1, "", "fatal: Failed to connect to github.com")
            return real_git(cwd, *args, **kwargs)

        task_state._git = fake_git
        try:
            result = task_state.planning_remote_preflight(self.repo)
        finally:
            task_state._git = real_git

        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "rebase-failed")
        self.assertIn("mạng", result["detail"].lower())

    def test_onboarding_pull_network_detail_has_escalation_hint(self):
        self.enable_remote()
        planning = self.planning()
        remote_ref = "a" * 40
        real_git = task_state._git

        def fake_git(cwd, *args, **kwargs):
            if args and args[0] == "rev-parse" and "origin/main^{commit}" in args:
                return subprocess.CompletedProcess(args, 0, remote_ref + "\n", "")
            if args[:2] == ("merge-base", "HEAD"):
                return subprocess.CompletedProcess(args, 0, task_state.rev_parse(planning, "HEAD") + "\n", "")
            if args and args[0] == "rebase" and not {"--abort", "--continue"} & set(args[1:]):
                return subprocess.CompletedProcess(
                    args, 1, "", "fatal: Operation timed out")
            return real_git(cwd, *args, **kwargs)

        task_state._git = fake_git
        try:
            result = task_state.enable_planning_remote(
                self.repo, self.remote, fresh_init=False)
        finally:
            task_state._git = real_git

        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "rebase-failed")
        self.assertIn("mạng", result["detail"].lower())

    @contextlib.contextmanager
    def fetch_head_guard(self):
        # Two for-merge lines, as two racing fetches leave; rewritten after every
        # planning git call to model a concurrent fetch landing between steps.
        fh = self.planning() / ".git" / "FETCH_HEAD"
        sha = task_state.rev_parse(self.planning(), "HEAD")
        sentinel = (f"{sha}\t\tbranch 'main' of {self.remote}\n"
                    f"{sha}\t\tbranch 'other' of {self.remote}\n").encode()
        fh.write_bytes(sentinel)
        written = []
        real = task_state._git

        def wrapper(cwd, *args, **kwargs):
            res = real(cwd, *args, **kwargs)
            if pathlib.Path(cwd).resolve() == self.planning().resolve():
                if not fh.exists() or fh.read_bytes() != sentinel:
                    written.append(args)
                fh.write_bytes(sentinel)
            return res

        with mock.patch.object(task_state, "_git", wrapper):
            yield written, fh, sentinel

    def test_preflight_ignores_racing_fetch_head(self):
        self.enable_remote()
        self.create()
        self.push_from_clone("remote.md", "from remote\n")
        remote_sha = task_state.rev_parse(pathlib.Path(self.remote), "main")
        with self.fetch_head_guard() as (written, fh, sentinel):
            result = task_state.planning_remote_preflight(self.repo)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["rebased"])
        anc = task_state._git(self.planning(), "merge-base", "--is-ancestor",
                              remote_sha, "HEAD", check=False)
        self.assertEqual(anc.returncode, 0)
        self.assertEqual(written, [])
        self.assertEqual(fh.read_bytes(), sentinel)

    def test_preflight_never_pulls(self):
        self.enable_remote()
        real_git = task_state._git
        calls = []

        def fake_git(cwd, *args, **kwargs):
            calls.append(args)
            if args and args[0] == "pull":
                return subprocess.CompletedProcess(
                    args, 1, "", "fatal: Cannot rebase onto multiple branches.")
            return real_git(cwd, *args, **kwargs)

        with mock.patch.object(task_state, "_git", fake_git):
            result = task_state.planning_remote_preflight(self.repo)
        self.assertTrue(result["ok"], result)
        self.assertFalse([a for a in calls if a and a[0] == "pull"])

    def test_onboarding_rebase_ignores_racing_fetch_head(self):
        self.enable_remote()
        self.push_from_clone("remote.md", "from remote\n")
        with self.fetch_head_guard() as (written, fh, sentinel):
            result = task_state.enable_planning_remote(
                self.repo, self.remote, fresh_init=False)
        self.assertTrue(result["ok"], result)
        self.assertTrue((self.planning() / "remote.md").is_file())
        self.assertEqual(written, [])
        self.assertEqual(fh.read_bytes(), sentinel)


class TaskCheckpointTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        for k, v in (("user.email", "t@t.co"), ("user.name", "t")):
            subprocess.run(["git", "-C", str(self.repo), "config", k, v], check=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        self.create_task("TASK-1")

    def tearDown(self):
        self.temp.cleanup()

    def create_task(self, task_id="TASK-1"):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Test task", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None, assignee=None,
            labels=None, external_ref=None, severity=None, due_at=None,
            operation_id=f"op-{uuid.uuid4().hex}"))

    def test_checkpoint_accepts_a_planning_path_from_a_linked_worktree(self):
        # TASK-594: the documented `.planning/tasks/...` path, called with --repo <worktree>.
        git = ["git", "-C", str(self.repo)]
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "base"], check=True)
        worktree = pathlib.Path(self.temp.name + "-wt")
        subprocess.run([*git, "worktree", "add", "-q", str(worktree), "-b", "side"], check=True)
        self.addCleanup(shutil.rmtree, worktree, ignore_errors=True)
        (self.repo / ".planning" / "tasks" / "TASK-1" / "summary.md").write_text(
            "# Summary content\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_checkpoint(task_state.argparse.Namespace(
                repo=str(worktree), task="TASK-1", kind="review",
                artifacts=".planning/tasks/TASK-1/summary.md", pending_decision=None))
        task = next(t for t in task_state.load_state(self.repo)["tasks"] if t["id"] == "TASK-1")
        self.assertIn(".planning/tasks/TASK-1/summary.md",
                      json.dumps(task.get("checkpoints") or task))

    def test_checkpoint_persists_artifact_and_event(self):
        summary_path = self.repo / ".planning" / "tasks" / "TASK-1" / "summary.md"
        summary_path.write_text("# Summary content\n", encoding="utf-8")
        rel_artifact = ".planning/tasks/TASK-1/summary.md"

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_checkpoint(task_state.argparse.Namespace(
                repo=str(self.repo),
                task="TASK-1",
                kind="review",
                artifacts=rel_artifact,
                pending_decision=None,
            ))

        residue = task_state.planning_residue(self.repo)
        self.assertFalse(residue["dirty"])

        state = task_state.load_state(self.repo)
        task = [t for t in state["tasks"] if t["id"] == "TASK-1"][0]
        self.assertIsInstance(task.get("checkpoints"), list)
        self.assertEqual(len(task["checkpoints"]), 1)
        chk = task["checkpoints"][0]
        self.assertEqual(chk["kind"], "review")
        self.assertIn(rel_artifact, chk["artifacts"])
        expected_hash = task_state.file_sha256(summary_path)
        self.assertEqual(chk["artifacts"][rel_artifact], expected_hash)

        events_file = self.repo / ".planning" / "tasks" / "TASK-1" / "events.jsonl"
        events = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        chk_events = [e for e in events if e.get("type") == "checkpoint_recorded"]
        # Check git commit in .planning
        commit_files = subprocess.run(
            ["git", "-C", str(self.repo / ".planning"), "show", "--name-only", "--pretty=format:", "HEAD"],
            capture_output=True, text=True, check=True
        ).stdout.splitlines()
        self.assertTrue(any("summary.md" in f for f in commit_files))
        self.assertTrue(any("events.jsonl" in f for f in commit_files))

    def test_checkpoint_rejection_cases(self):
        outside = self.repo / ".planning" / "outside.md"
        outside.write_text("bad\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            task_state.cmd_checkpoint(task_state.argparse.Namespace(
                repo=str(self.repo), task="TASK-1", kind="review",
                artifacts=".planning/outside.md", pending_decision=None,
            ))
        outside.unlink()

        with self.assertRaises(SystemExit):
            task_state.cmd_checkpoint(task_state.argparse.Namespace(
                repo=str(self.repo), task="TASK-1", kind="review",
                artifacts=".planning/tasks/TASK-1/nonexistent.md", pending_decision=None,
            ))

        summary_path = self.repo / ".planning" / "tasks" / "TASK-1" / "summary.md"
        summary_path.write_text("# Summary\n", encoding="utf-8")
        undeclared = self.repo / ".planning" / "tasks" / "TASK-1" / "other.md"
        undeclared.write_text("undeclared\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            task_state.cmd_checkpoint(task_state.argparse.Namespace(
                repo=str(self.repo), task="TASK-1", kind="review",
                artifacts=".planning/tasks/TASK-1/summary.md", pending_decision=None,
            ))

    def test_parse_pending_decision_shapes(self):
        parse = task_state.parse_pending_decision
        self.assertEqual(parse('{"kind":"spec"}'), {"kind": "spec"})
        self.assertEqual(parse("ship_choice"), {"kind": "ship_choice"})
        self.assertEqual(parse("{kind:userReadiness}"), {"kind": "userReadiness"})
        self.assertEqual(parse("{kind: plan, note: 'a b'}"), {"kind": "plan", "note": "a b"})
        for bad in ('["kind","ship_choice"]', '{"note":"x"}', "{}", "{kind}", "a b", "null",
                    "5", "true", '"ship_choice"'):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as err:
                parse(bad)
            self.assertIn("--pending-decision ship_choice", err.getvalue(), bad)

    def test_checkpoint_accepts_bare_kind(self):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_checkpoint(task_state.argparse.Namespace(
                repo=str(self.repo), task="TASK-1", kind="ship_choice", artifacts="",
                pending_decision="ship_choice"))
        decision = task_state.task_map(task_state.load_state(self.repo))["TASK-1"]["pendingDecision"]
        self.assertEqual(decision["kind"], "ship_choice")
        self.assertTrue(decision["checkpointId"].startswith("chk-"))

    def test_checkpoint_rejection_digest_change(self):
        summary_path = self.repo / ".planning" / "tasks" / "TASK-1" / "summary.md"
        summary_path.write_text("# Initial\n", encoding="utf-8")
        rel_artifact = ".planning/tasks/TASK-1/summary.md"

        real_mutation = task_state.planning_mutation

        @contextlib.contextmanager
        def mutating_mutation(*args, **kwargs):
            summary_path.write_text("# Changed\n", encoding="utf-8")
            with real_mutation(*args, **kwargs) as ctx:
                yield ctx

        task_state.planning_mutation = mutating_mutation
        try:
            with self.assertRaises(SystemExit):
                task_state.cmd_checkpoint(task_state.argparse.Namespace(
                    repo=str(self.repo), task="TASK-1", kind="review",
                    artifacts=rel_artifact, pending_decision=None,
                ))
        finally:
            task_state.planning_mutation = real_mutation

    def test_effect_produced_task_report_included_in_checkpoint(self):
        report_path = self.repo / ".planning" / "tasks" / "TASK-1" / "effect_report.md"
        report_path.write_text("# Effect Report\nSuccess\n", encoding="utf-8")
        rel_report = ".planning/tasks/TASK-1/effect_report.md"

        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task="TASK-1", kind="effect_milestone",
            artifacts=rel_report, pending_decision=None,
        ))

        residue = task_state.planning_residue(self.repo)
        self.assertFalse(residue["dirty"])

        commit_files = subprocess.run(
            ["git", "-C", str(self.repo / ".planning"), "show", "--name-only", "--pretty=format:", "HEAD"],
            capture_output=True, text=True, check=True
        ).stdout.splitlines()
        self.assertTrue(any("effect_report.md" in f for f in commit_files))

    def test_checkpoint_finalizer_failure_emits_planning_checkpoint_failed(self):
        summary_path = self.repo / ".planning" / "tasks" / "TASK-1" / "summary.md"
        summary_path.write_text("# Summary\n", encoding="utf-8")
        rel_artifact = ".planning/tasks/TASK-1/summary.md"

        with mock.patch.object(task_state, "planning_sync",
                               return_value={"synced": False, "reason": "commit-failed", "detail": "boom"}):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit):
                    task_state.cmd_checkpoint(task_state.argparse.Namespace(
                        repo=str(self.repo), task="TASK-1", kind="review",
                        artifacts=rel_artifact, pending_decision=None,
                    ))
            err_text = err.getvalue().strip()
            self.assertTrue(err_text, "expected error output on stderr")
            payload = json.loads(err_text)
            self.assertEqual(payload.get("error"), "planning_checkpoint_failed")
            self.assertTrue(payload.get("mutationApplied"))
            self.assertFalse(payload.get("planningCommitted"))

    # TASK-316: residue the checkpoint cannot own, and the engine's own summary refresh.

    SUMMARY = ".planning/tasks/TASK-1/summary.md"

    def planning(self):
        return self.repo / ".planning"

    def pgit(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.planning()), "-c", "core.quotePath=false", *args],
            capture_output=True, text=True, check=True).stdout

    def checkpoint(self, artifacts, kind="review"):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_checkpoint(task_state.argparse.Namespace(
                repo=str(self.repo), task="TASK-1", kind=kind, artifacts=artifacts,
                pending_decision=None))

    def files_in(self, ref):
        out = self.pgit("show", "--no-renames", "--name-only", "--format=", ref)
        return [line for line in out.splitlines() if line]

    def subject(self, ref):
        return self.pgit("log", "-1", "--format=%s", ref).strip()

    def dirty(self):
        # --untracked-files=all: without it a new directory collapses to `research/`
        # and assertions about one file inside it would mean nothing.
        out = self.pgit("status", "--porcelain", "--no-renames", "--untracked-files=all")
        return {line[3:] for line in out.splitlines() if line}

    def write_summary(self, text="# Summary\n"):
        path = self.planning() / "tasks" / "TASK-1" / "summary.md"
        path.write_text(text, encoding="utf-8")
        return path

    def outside(self, name="research/x.md"):
        path = self.planning() / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name}\n", encoding="utf-8")
        return path

    def engine_summary(self):
        """A summary.md carrying the engine block plus one human line outside it."""
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_note(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", message="seed", by="tester"))
        path = self.planning() / "tasks" / "TASK-1" / "summary.md"
        text = path.read_text(encoding="utf-8")
        self.assertIn(task_state.SUMMARY_START, text)
        path.write_text(text + "\nHUMAN-LINE\n", encoding="utf-8")
        return path

    def checkpoint_with_drift(self, artifacts, drift):
        """Run a checkpoint while `drift()` fires between its hash and its lock."""
        real_mutation = task_state.planning_mutation

        @contextlib.contextmanager
        def drifting(*args, **kwargs):
            drift()
            with real_mutation(*args, **kwargs) as ctx:
                yield ctx

        with mock.patch.object(task_state, "planning_mutation", drifting):
            self.checkpoint(artifacts)

    def test_outside_task_residue_is_committed_separately(self):
        self.write_summary()
        self.outside()
        self.checkpoint(self.SUMMARY)
        self.assertFalse(task_state.planning_residue(self.repo)["dirty"])
        self.assertIn("[planning] residue:", self.subject("HEAD~1"))
        self.assertEqual(self.files_in("HEAD~1"), ["research/x.md"])
        self.assertIn("tasks/TASK-1/summary.md", self.files_in("HEAD"))
        self.assertNotIn("research/x.md", self.files_in("HEAD"))

    def test_outside_task_residue_beyond_the_sample_is_all_committed(self):
        names = {f"research/n{i:02d}.md" for i in range(25)}
        self.assertGreater(len(names), task_state.RESIDUE_PATH_SAMPLE)
        self.write_summary()
        for name in names:
            self.outside(name)
        self.checkpoint(self.SUMMARY)
        self.assertEqual(set(self.files_in("HEAD~1")), names)
        self.assertEqual(self.dirty(), set())

    def test_outside_residue_names_with_spaces_and_unicode_are_committed(self):
        names = {"research/a b.md", "research/bài.md"}
        self.write_summary()
        for name in names:
            self.outside(name)
        self.checkpoint(self.SUMMARY)
        self.assertEqual(set(self.files_in("HEAD~1")), names)
        self.assertEqual(self.dirty(), set())

    def test_outside_residue_is_announced_on_stderr(self):
        self.write_summary()
        self.outside()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.checkpoint(self.SUMMARY)
        self.assertIn("note: committed 1 file(s) outside", err.getvalue())
        self.assertIn("research/x.md", err.getvalue())

    def test_own_undeclared_file_is_still_refused_after_outside_flush(self):
        self.write_summary()
        (self.planning() / "tasks" / "TASK-1" / "other.md").write_text("x\n", encoding="utf-8")
        self.outside()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            self.checkpoint(self.SUMMARY)
        self.assertEqual(raised.exception.reason, "usage.argument")
        refusal = [line for line in err.getvalue().splitlines()
                   if "undeclared dirty files in .planning: " in line]
        self.assertEqual(len(refusal), 1, err.getvalue())
        self.assertIn("tasks/TASK-1/other.md", refusal[0])
        self.assertNotIn("research/x.md", refusal[0])
        # The outside file really was committed -- on its own, as HEAD.
        self.assertNotIn("research/x.md", self.dirty())
        self.assertEqual(self.files_in("HEAD"), ["research/x.md"])
        self.assertIn("[planning] residue:", self.subject("HEAD"))

    def test_outside_residue_commit_failure_is_an_engine_fault(self):
        self.write_summary()
        self.outside()
        err = io.StringIO()
        with mock.patch.object(task_state, "_commit_planning_paths", return_value=False), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as raised:
            self.checkpoint(self.SUMMARY)
        self.assertIsNone(raised.exception.reason)
        self.assertIn("undeclared dirty files in .planning: research/x.md", err.getvalue())

    def test_outside_residue_does_not_refuse_when_autocommit_is_off(self):
        # Pins only the outside-task rule. With auto-commit off the engine's own
        # events.jsonl stays dirty after any mutation and is still refused as an
        # own-directory file, so no mutation runs between setUp and this checkpoint.
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_config_git(task_state.argparse.Namespace(
                repo=str(self.repo), auto_commit="off"))
        self.outside()
        self.checkpoint("")
        self.assertIn("research/x.md", self.dirty())

    def test_outside_residue_is_still_refused_in_remote_mode(self):
        # A residue commit made here would be stranded unpushed behind a later
        # fetch/rebase failure in the remote preflight.
        self.write_summary()
        self.outside()
        before = self.pgit("rev-list", "--count", "HEAD").strip()
        err = io.StringIO()
        with mock.patch.object(task_state, "planning_sync_mode", return_value="remote"), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            self.checkpoint(self.SUMMARY)
        self.assertIn("undeclared dirty files in .planning: ", err.getvalue())
        self.assertEqual(self.pgit("rev-list", "--count", "HEAD").strip(), before)

    def test_remote_mode_outside_residue_refusal_stays_an_engine_fault(self):
        self.write_summary()
        self.outside("codebase/x.md")
        with mock.patch.object(task_state, "planning_sync_mode", return_value="remote"), \
                contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as raised:
            self.checkpoint(self.SUMMARY)
        self.assertIsNone(raised.exception.reason)

    # TASK-391: another task's dirty files at checkpoint time.

    FOREIGN = "tasks/TASK-2/plan.md"

    def test_remote_mode_foreign_task_file_refusal_names_cause_and_is_a_usage_error(self):
        self.write_summary()
        self.outside(self.FOREIGN)
        before = self.pgit("rev-list", "--count", "HEAD").strip()
        err = io.StringIO()
        with mock.patch.object(task_state, "planning_sync_mode", return_value="remote"), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            self.checkpoint(self.SUMMARY)
        self.assertEqual(raised.exception.reason, "usage.argument")
        text = err.getvalue()
        self.assertIn(f"undeclared dirty files in .planning: {self.FOREIGN}", text)
        self.assertIn("another task's files are dirty", text)
        self.assertIn("sync --manual", text)
        self.assertNotIn("--artifacts (", text)
        self.assertEqual(self.pgit("rev-list", "--count", "HEAD").strip(), before)

    def test_remote_mode_research_ledger_residue_is_a_usage_error(self):
        # TASK-444: `research log` leaves its ledger dirty by design; under remote sync the
        # checkpoint refusal names the move instead of filing an engine fault.
        for extra in ((), (self.FOREIGN,)):
            self.write_summary()
            self.outside("research/SEARCH-LOG.jsonl")
            for name in extra:
                self.outside(name)
            err = io.StringIO()
            with mock.patch.object(task_state, "planning_sync_mode", return_value="remote"), \
                    contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
                self.checkpoint(self.SUMMARY)
            self.assertEqual(raised.exception.reason, "usage.argument", extra)
            self.assertIn("the research ledger is dirty (research/SEARCH-LOG.jsonl)", err.getvalue())
            self.assertIn("sync --manual", err.getvalue())

    def test_remote_mode_research_with_other_residue_stays_engine_fault(self):
        self.write_summary()
        self.outside("research/SEARCH-LOG.jsonl")
        self.outside("codebase/x.md")
        with mock.patch.object(task_state, "planning_sync_mode", return_value="remote"), \
                contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as raised:
            self.checkpoint(self.SUMMARY)
        self.assertIsNone(raised.exception.reason)

    def test_foreign_task_file_is_committed_as_residue_in_local_mode(self):
        self.write_summary()
        self.outside(self.FOREIGN)
        with contextlib.redirect_stderr(io.StringIO()):
            self.checkpoint(self.SUMMARY)
        self.assertEqual(self.files_in("HEAD~1"), [self.FOREIGN])
        self.assertIn("[planning] residue:", self.subject("HEAD~1"))
        self.assertEqual(self.dirty(), set())

    def test_foreign_task_file_commit_failure_is_an_engine_fault(self):
        self.write_summary()
        self.outside(self.FOREIGN)
        err = io.StringIO()
        with mock.patch.object(task_state, "_commit_planning_paths", return_value=False), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as raised:
            self.checkpoint(self.SUMMARY)
        self.assertIsNone(raised.exception.reason)
        self.assertIn(f"undeclared dirty files in .planning: {self.FOREIGN}", err.getvalue())

    def test_foreign_task_path_needs_the_trailing_slash(self):
        foreign = task_state._foreign_task_path
        self.assertTrue(foreign("tasks/TASK-10/x.md", "TASK-1"))
        self.assertTrue(foreign(".planning/tasks/TASK-2/plan.md", "TASK-1"))
        self.assertFalse(foreign("tasks/TASK-1/x.md", "TASK-1"))
        self.assertFalse(foreign("research/x.md", "TASK-1"))
        self.assertFalse(foreign("tasks/TASK-2/plan.md", None))

    def test_glob_named_outside_file_does_not_sweep_in_task_files(self):
        # A stray file literally named `*.md` is what `touch *.md` leaves behind. As a
        # glob pathspec it would match the declared artifact and the undeclared own file.
        self.write_summary()
        (self.planning() / "tasks" / "TASK-1" / "other.md").write_text("x\n", encoding="utf-8")
        self.outside("*.md")
        self.outside(":colon.md")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.checkpoint(self.SUMMARY)
        self.assertEqual(set(self.files_in("HEAD")), {"*.md", ":colon.md"})
        self.assertEqual(self.dirty(), {"tasks/TASK-1/summary.md", "tasks/TASK-1/other.md"})

    def test_autocommit_off_still_refuses_an_own_undeclared_file(self):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_config_git(task_state.argparse.Namespace(
                repo=str(self.repo), auto_commit="off"))
        (self.planning() / "tasks" / "TASK-1" / "other.md").write_text("x\n", encoding="utf-8")
        self.outside()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            self.checkpoint("")
        self.assertEqual(raised.exception.reason, "usage.argument")
        self.assertIn("tasks/TASK-1/other.md", err.getvalue())
        self.assertIn("research/x.md", self.dirty())

    def test_line_ending_change_outside_the_block_is_still_refused(self):
        path = self.engine_summary()

        def drift():
            data = path.read_bytes()
            path.write_bytes(data.replace(b"HUMAN-LINE\n", b"HUMAN-LINE\r\n"))

        with self.assertRaises(SystemExit):
            self.checkpoint_with_drift(self.SUMMARY, drift)

    def test_engine_summary_refresh_between_hash_and_lock_is_accepted(self):
        path = self.engine_summary()

        def drift():
            text = path.read_text(encoding="utf-8")
            marker = task_state.SUMMARY_START + "\n"
            path.write_text(text.replace(marker, marker + "ENGINE-DRIFT\n", 1),
                            encoding="utf-8")

        self.checkpoint_with_drift(self.SUMMARY, drift)
        task = task_state.task_map(task_state.load_state(self.repo))["TASK-1"]
        recorded = task["checkpoints"][-1]["artifacts"][self.SUMMARY]
        self.assertEqual(recorded, task_state.file_sha256(path))
        final = path.read_text(encoding="utf-8")
        self.assertIn("HUMAN-LINE", final)
        self.assertNotIn("ENGINE-DRIFT", final)

    def test_summary_human_change_between_hash_and_lock_is_still_refused(self):
        path = self.engine_summary()

        def drift():
            path.write_text(path.read_text(encoding="utf-8") + "SECOND-HUMAN-LINE\n",
                            encoding="utf-8")

        with self.assertRaises(SystemExit):
            self.checkpoint_with_drift(self.SUMMARY, drift)

    def test_markerless_summary_change_is_still_refused(self):
        path = self.write_summary("# Summary\n\n## Status\n\nold\n")

        def drift():
            path.write_text("# Summary\n\n## Status\n\nnew\n", encoding="utf-8")

        with self.assertRaises(SystemExit):
            self.checkpoint_with_drift(self.SUMMARY, drift)

    def test_truncated_engine_block_change_is_still_refused(self):
        start = task_state.SUMMARY_START
        path = self.write_summary(f"human\n\n{start}\n## Status\nold\n")

        def drift():
            path.write_text(f"human\n\n{start}\n## Status\nnew\n", encoding="utf-8")

        with self.assertRaises(SystemExit):
            self.checkpoint_with_drift(self.SUMMARY, drift)

    def test_non_summary_artifact_change_is_still_refused(self):
        plan = self.planning() / "tasks" / "TASK-1" / "plan.md"
        plan.write_text("# Plan\n", encoding="utf-8")

        def drift():
            plan.write_text("# Plan changed\n", encoding="utf-8")

        with self.assertRaises(SystemExit):
            self.checkpoint_with_drift(".planning/tasks/TASK-1/plan.md", drift)

    def test_legacy_task_residue_compatibility(self):
        legacy_note = self.repo / ".planning" / "tasks" / "TASK-1" / "legacy_note.md"
        legacy_note.write_text("legacy residue\n", encoding="utf-8")

        pf = task_state.preflight_data(self.repo, task_id="TASK-1")
        self.assertTrue(pf["planningResidue"]["dirty"])

        task_state.cmd_note(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", message="adding a note",
            by="tester",
        ))

        residue_after = task_state.planning_residue(self.repo)
        self.assertFalse(residue_after["dirty"])


class PendingPushHintTest(unittest.TestCase):
    """Recovery hints must name a real command: `planning-git` has no `sync` action."""

    def test_pending_push_hints_name_root_sync(self):
        plugin = pathlib.Path(__file__).resolve().parents[1]
        engine = (plugin / "scripts" / "task_state.py").read_text(encoding="utf-8")
        reference = (plugin / "skills" / "task-state" / "references"
                     / "concurrent-sessions.md").read_text(encoding="utf-8")
        for name, text in (("task_state.py", engine), ("concurrent-sessions.md", reference)):
            self.assertEqual(text.count("planning-git " "sync --retry-push"), 0, name)
        # doctor, lease-release warning and the mutation guard each carry the hint.
        self.assertGreaterEqual(engine.count("`sync --retry-push`"), 3)
        self.assertIn("`sync --retry-push`", reference)
