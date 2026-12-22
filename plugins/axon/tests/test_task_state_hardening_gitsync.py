import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state


class GitSyncFailClosedTest(unittest.TestCase):
    """Group 3 (P1-3, P2-7, P2-9): git-sync recovery must fail closed instead of
    silently treating an unrecorded/unparsable mutation as fine."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        for k, v in (("user.email", "t@t.co"), ("user.name", "t")):
            subprocess.run(["git", "-C", str(self.repo), "config", k, v], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))

    def create_task(self):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Demo", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None,
            assignee=None, labels=None, external_ref=None, severity=None,
            due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))

    def test_clean_but_state_changed_fails_closed(self):
        """If `git status --porcelain` comes back empty despite the writer advancing
        the revision (e.g. a stray exclude/root mismatch), planning_mutation must
        raise instead of reporting success."""
        real_git = task_state._git

        def fake_git(cwd, *args, **kwargs):
            if args and args[0] == "status":
                result = real_git(cwd, *args, **kwargs)
                result.stdout = ""
                return result
            return real_git(cwd, *args, **kwargs)

        task_state._git = fake_git
        try:
            with self.assertRaises(task_state.PlanningSyncFailure):
                self.create_task()
        finally:
            task_state._git = real_git

    def test_clean_because_state_unchanged_is_ok(self):
        """A genuine no-op mutation (nothing to commit because nothing changed) must
        stay a normal, non-raising 'clean' result."""
        self.create_task()
        result = task_state.planning_sync(self.repo, "noop", None, None,
                                          manual=False, strict=False)
        self.assertEqual(result["reason"], "clean")

    def test_recovery_detects_push_success_non_english_locale(self):
        """planning_resume_push must never string-match git's (locale-dependent)
        message; it asks the remote directly via ls-remote."""
        remote_dir = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "--bare", str(remote_dir)], check=True)
        root = task_state.planning_root(self.repo)
        subprocess.run(["git", "-C", str(root), "remote", "add", "origin", str(remote_dir)],
                       check=True)
        self.create_task()
        subprocess.run(["git", "-C", str(root), "push", "-q", "origin", "HEAD:main"],
                       check=True)
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()
        task_state.write_remote_sync(self.repo, {
            "operationId": None, "command": "task new", "taskId": None,
            "phase": "committed", "recordedCommit": head, "mutationApplied": True,
            "planningCommitted": True, "planningPushed": False,
        })
        # Simulate a push that git reports as rejected/failed (any message, any
        # locale) even though the remote already has HEAD (a prior push actually
        # succeeded before the crash) -- recovery must trust the remote, not text.
        real_push = task_state.planning_push
        task_state.planning_push = lambda repo: {"pushed": False, "reason": "push-failed",
                                                 "detail": "üzerinde çalışılıyor"}
        try:
            result = task_state.planning_resume_push(self.repo, resume_after_rebase=False)
        finally:
            task_state.planning_push = real_push
        self.assertTrue(result["resumed"])
        self.assertTrue(result.get("alreadyPushed"))

    def test_planning_push_network_detail_has_escalation_hint(self):
        """Task 4: planning_push's push-failed detail must carry sandbox/network
        escalation guidance instead of a bare raw stderr string, so a caller (or a
        human reading the rollback record) knows to retry outside the sandbox /
        with network before treating it as a genuine git error."""
        remote_dir = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "--bare", str(remote_dir)], check=True)
        root = task_state.planning_root(self.repo)
        subprocess.run(["git", "-C", str(root), "remote", "add", "origin", str(remote_dir)],
                       check=True)
        self.create_task()

        real_git = task_state._git

        def fake_git(cwd, *args, **kwargs):
            if args and args[0] == "push":
                return subprocess.CompletedProcess(
                    args, 1, "", "fatal: could not resolve host: gitlab.com")
            return real_git(cwd, *args, **kwargs)

        task_state._git = fake_git
        try:
            result = task_state.planning_push(self.repo)
        finally:
            task_state._git = real_git

        self.assertFalse(result["pushed"])
        self.assertEqual(result["reason"], "push-failed")
        detail = result["detail"].lower()
        self.assertTrue("mạng" in detail or "network" in detail)

    def test_corrupt_lease_fails_closed_not_free(self):
        path = task_state.lease_path(self.repo, "TASK-1")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(SystemExit):
            task_state.read_lease_file(path)
        self.assertFalse(path.exists())
        quarantined = list(path.parent.glob("TASK-1.json.corrupt-*"))
        self.assertEqual(len(quarantined), 1)

    def test_missing_lease_file_is_none_not_corrupt(self):
        path = task_state.lease_path(self.repo, "TASK-404")
        self.assertIsNone(task_state.read_lease_file(path))

    def test_non_strict_corrupt_lease_quarantines_without_raising(self):
        """Regression: a diagnostic/enumeration read (doctor, status, active_leases)
        must not abort the whole scan just because one lease file is corrupt."""
        path = task_state.lease_path(self.repo, "TASK-2")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        result = task_state.read_lease_file(path, strict=False)
        self.assertIsNone(result)
        self.assertFalse(path.exists())
        self.assertEqual(len(list(path.parent.glob("TASK-2.json.corrupt-*"))), 1)

    def test_active_leases_skips_one_corrupt_file_and_returns_the_rest(self):
        good_path = task_state.lease_path(self.repo, "TASK-3")
        good_path.parent.mkdir(parents=True, exist_ok=True)
        expires = (task_state.dt.datetime.now(task_state.dt.timezone.utc)
                  + task_state.dt.timedelta(hours=1))
        task_state.atomic_json(good_path, {
            "taskId": "TASK-3", "holder": "h", "host": "x", "backend": "local",
            "acquiredAt": task_state.now(), "heartbeatAt": task_state.now(),
            "expiresAt": expires.isoformat().replace("+00:00", "Z"),
        })
        bad_path = task_state.lease_path(self.repo, "TASK-4")
        bad_path.write_text("{not json", encoding="utf-8")
        leases = task_state.active_leases(self.repo)
        self.assertEqual([l["taskId"] for l in leases], ["TASK-3"])

    def test_doctor_survives_a_corrupt_lease_file(self):
        """Regression: cmd_doctor previously aborted mid-scan (SystemExit) on the
        first corrupt lease instead of reporting it as a warning and continuing."""
        path = task_state.lease_path(self.repo, "TASK-9")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        result = self.run_cmd_json(task_state.cmd_doctor, fix=False)
        self.assertTrue(any(i.get("code") == "stale_lease" for i in result["issues"]))

    def run_cmd_json(self, fn, **ns):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn(task_state.argparse.Namespace(repo=str(self.repo), json=True, **ns))
        return json.loads(out.getvalue())

    def test_doctor_fix_commits_state_changes_atomically(self):
        """Regression (TASK-87 F1): `project doctor --fix` mutates state.json (e.g.
        clearing activeTaskId for a terminal task) and must commit that change
        through the single planning_mutation chokepoint -- not via a bare
        state_lock followed by a separate auto_sync call. After --fix runs, the
        planning-root working tree must be clean (the mutation was committed),
        proving save_state and the commit happened atomically."""
        self.create_task()
        state = task_state.load_state(self.repo)
        task_id = state["tasks"][0]["id"]
        # Force the task into a terminal status with it still set as active, so
        # doctor --fix has a real state.json change to make (clearing activeTaskId).
        state["activeTaskId"] = task_id
        task = task_state.get_task(state, task_id)
        task["status"] = "cancelled"
        task["result"] = "cancelled"
        # Write state.json directly (no revision bump, no save_state) to reproduce
        # the inconsistent-but-real state that `doctor --fix` exists to repair. Focus
        # goes to runtime/focus.json as well: since TASK-158 that file wins over
        # state.json, so writing only state.json would inject a pointer nothing reads
        # and leave `--fix` with no change to make.
        task_state.atomic_json(task_state.state_path(self.repo), state)
        task_state.save_focus(self.repo, state)
        # Commit this setup so the pre-existing dirty state doesn't mask the bug.
        root = task_state.planning_root(self.repo)
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "test setup"],
                       check=True)
        # Simulate a crash/failure that happens right after the state.json write
        # but before the (former) separate auto_sync commit call, by making the
        # post-state-write step raise. Under the F1 bug (bare state_lock + save_state
        # then a LATER, separate auto_sync) this would leave state.json advanced
        # but uncommitted. With the fix, the commit happens inside the same
        # planning_mutation as the write, so it is already durable before this
        # later step ever runs -- the crash cannot leave a dirty, uncommitted
        # state.json behind.
        real_reclaim = task_state.doctor_reclaim_leases
        task_state.doctor_reclaim_leases = lambda repo: (_ for _ in ()).throw(
            RuntimeError("simulated crash after state write"))
        try:
            with self.assertRaises(RuntimeError):
                self.run_cmd_json(task_state.cmd_doctor, fix=True)
        finally:
            task_state.doctor_reclaim_leases = real_reclaim
        status = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                                capture_output=True, text=True, check=True).stdout
        self.assertEqual(status.strip(), "",
                         "doctor --fix's state.json write must already be committed "
                         "before any later step runs; a crash there must not leave "
                         "an uncommitted, advanced state.json behind")

    def test_lease_acquire_commits_workspace_scope_write(self):
        """Regression (TASK-87 F2): `task lease acquire` with --scope default-branch
        writes task.workspace.executionScope/preExecuteHeadSha into state.json but
        (before the fix) never committed that change through planning_mutation/
        auto_sync -- leaving state.json advanced-but-dirty. After acquiring the
        lease, the planning-root working tree must be clean."""
        self.create_task()
        state = task_state.load_state(self.repo)
        task_id = state["tasks"][0]["id"]
        root = task_state.planning_root(self.repo)
        task_state.cmd_lease(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, action="acquire",
            holder="session-1", host="test", ttl=300, force=False,
            scope="default-branch"))
        status = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                                capture_output=True, text=True, check=True).stdout
        self.assertEqual(status.strip(), "",
                         "lease acquire must commit its executionScope/"
                         "preExecuteHeadSha write to state.json; working tree "
                         "should be clean afterward")

    def test_lease_heartbeat_and_release_skip_remote_preflight(self):
        """Regression (TASK-87 F2 follow-up): a code-review flagged the original F2
        fix as over-scoped -- it wrapped the ENTIRE cmd_lease body (acquire,
        heartbeat, release) in planning_mutation, but heartbeat/release only touch
        the gitignored lease file (never a git-tracked file). In planning.sync=remote
        mode that meant every heartbeat/release call paid for a real git fetch +
        pull --rebase (planning_remote_preflight) for nothing -- risking exactly the
        kind of mid-execution-loop network stall/failure this task exists to
        eliminate. Only `acquire` (which writes executionScope/preExecuteHeadSha
        into state.json) legitimately needs the planning_mutation chokepoint."""
        self.create_task()
        state = task_state.load_state(self.repo)
        task_id = state["tasks"][0]["id"]
        task_state.set_auto_commit(self.repo, True)
        task_state.set_planning_sync_mode(self.repo, "remote")

        calls = []
        real_preflight = task_state.planning_remote_preflight
        real_push = task_state.planning_push

        def spy_preflight(repo, prefetched=None):
            calls.append(repo)
            # Fake success without touching a real (nonexistent) `origin` remote --
            # this test only cares whether the preflight is invoked, not its outcome.
            return {"ok": True, "mode": "remote", "rebased": False}

        task_state.planning_remote_preflight = spy_preflight
        # No real `origin` remote exists in this temp repo -- stub the push step too
        # (mode=remote also pushes after each commit) so the test isolates the
        # preflight call count instead of failing on an unrelated push error.
        task_state.planning_push = lambda repo: {"pushed": True}
        try:
            # acquire: writes state.json workspace fields -- must go through the
            # planning_mutation chokepoint, so preflight fires.
            task_state.cmd_lease(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="acquire",
                holder="session-1", host="test", ttl=300, force=False,
                scope="worktree"))
            self.assertEqual(len(calls), 1,
                             "lease acquire must invoke planning_remote_preflight "
                             "via planning_mutation")

            # heartbeat on a fresh team record is throttled (TASK-264): it only
            # touches the gitignored lease file, so no remote preflight.
            task_state.cmd_lease(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="heartbeat",
                holder="session-1", host="test", ttl=300, force=False))
            self.assertEqual(len(calls), 1,
                             "a fresh-record heartbeat must not trigger "
                             "planning_remote_preflight")

            # release drops the committed team record (TASK-264), so in remote mode
            # it now goes through the chokepoint exactly once.
            task_state.cmd_lease(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="release",
                holder="session-1", host="test", ttl=300, force=False))
            self.assertEqual(len(calls), 2,
                             "lease release must sync the team lease record once")
        finally:
            task_state.planning_remote_preflight = real_preflight
            task_state.planning_push = real_push

    def test_run_start_commits_events_jsonl(self):
        """Regression (TASK-87 F3): `run start` appends a run_started event to the
        task's (git-tracked) events.jsonl via append_event, but (before the fix)
        never committed that write through planning_mutation/auto_sync -- leaving
        events.jsonl advanced-but-dirty. After `run start`, the planning-root
        working tree must be clean."""
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Runnable", type="feature", preset="fast-track",
            priority="normal", depends_on=None, file_scope=None, owner=None,
            assignee=None, labels=None, external_ref=None, severity=None,
            due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))
        root = task_state.planning_root(self.repo)
        run_args = dict(
            repo=str(self.repo), task_id="TASK-1", budget="economy",
            until="review", max_attempts=3, timeout_minutes=45, reason=None,
        )
        task_state.cmd_run(task_state.argparse.Namespace(action="start", **run_args))
        status = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                                capture_output=True, text=True, check=True).stdout
        self.assertEqual(status.strip(), "",
                         "run start must commit its events.jsonl (run_started) "
                         "write; working tree should be clean afterward")

    def test_corrupt_remote_sync_fails_closed_not_none(self):
        path = task_state.remote_sync_path(self.repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(SystemExit):
            task_state.read_remote_sync(self.repo)

    def test_missing_remote_sync_is_none(self):
        self.assertIsNone(task_state.read_remote_sync(self.repo))


if __name__ == "__main__":
    unittest.main()
