"""TASK-264: team-safe remote planning sync -- two workspaces, one bare remote."""
import argparse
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
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}


class TeamSyncBase(unittest.TestCase):
    def setUp(self):
        saved = {k: os.environ.get(k) for k in GIT_ENV}
        os.environ.update(GIT_ENV)

        def restore_env():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore_env)
        for name in ("_sleep", "_monotonic", "planning_push"):
            self.addCleanup(setattr, task_state, name, getattr(task_state, name))
        task_state._sleep = lambda s: None
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(self.remote)], check=True)
        self.a = self.workspace("a")
        task_state.cmd_init(argparse.Namespace(repo=str(self.a)))
        task_state.cmd_config_git(argparse.Namespace(
            repo=str(self.a), auto_commit=None, sync="remote", remote=str(self.remote),
            confirm_disable_remote=False, retry_push=False, resume_after_rebase=False))
        self.b = self.workspace("b")
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.b / ".planning")], check=True)

    def workspace(self, name):
        path = self.tmp / name
        path.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
        return path

    def create(self, ws):
        task_state.cmd_create(argparse.Namespace(
            repo=str(ws), title="Task", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None, assignee=None,
            labels=None, external_ref=None, severity=None, due_at=None,
            test_strategy=None, operation_id=f"op-{uuid.uuid4().hex}"))

    def pull(self, ws):
        subprocess.run(["git", "-C", str(ws / ".planning"), "pull", "-q", "origin", "main"],
                       check=True)

    def race(self, peer_action):
        """Run peer_action right before our first push, so our push is rejected."""
        real, fired = task_state.planning_push, []

        def racing(repo):
            if not fired:
                fired.append(True)
                peer_action()
            return real(repo)
        task_state.planning_push = racing
        return fired


class CasRetryTest(TeamSyncBase):
    def test_harness_peer_can_mutate(self):
        self.create(self.b)

    def test_rejected_push_resets_and_reruns_writer(self):
        runs, rolled = [], []
        self.race(lambda: self.create(self.b))

        def writer(ctx):
            runs.append(True)
            path = task_state.planning_root(self.a) / "leases" / "probe.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text('{"n": %d}' % len(runs), encoding="utf-8")
            return len(runs)
        result = task_state.run_planning_mutation(self.a, "probe", writer,
                                                  on_rollback=lambda ctx: rolled.append(True))
        self.assertEqual((result, rolled), (2, [True]))
        self.assertIsNone(task_state.read_remote_sync(self.a))
        log = subprocess.run(["git", "--git-dir", str(self.remote), "log", "--format=%s", "main"],
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("probe", log)

    def test_auth_failure_is_not_retried(self):
        task_state.planning_push = lambda repo: {"pushed": False, "reason": "push-failed",
                                                 "detail": "Permission denied (publickey)"}
        runs = []

        def writer(ctx):
            runs.append(1)
            (task_state.planning_root(self.a) / "p.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(SystemExit) as cm:
            task_state.run_planning_mutation(self.a, "probe", writer)
        self.assertEqual((cm.exception.code, len(runs)), (4, 1))


class CreateCasTest(TeamSyncBase):
    """TASK-267: two workspaces creating a task at once must end with distinct ids."""

    def created_id(self, ws):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.create(ws)
        # race() runs peer B's create inside A's push, i.e. inside this redirect, so B's
        # printed id lands here too; A prints last.
        return out.getvalue().split()[-1]

    def test_concurrent_create_gets_next_id(self):
        self.race(lambda: self.create(self.b))
        self.assertEqual(self.created_id(self.a), "TASK-2")
        tree = subprocess.run(["git", "--git-dir", str(self.remote), "ls-tree", "--name-only",
                               "main", "tasks/"], capture_output=True, text=True,
                              check=True).stdout.split()
        self.assertEqual(sorted(tree), ["tasks/TASK-1", "tasks/TASK-2"])
        self.assertIsNone(task_state.read_remote_sync(self.a))

    def test_rolled_back_attempt_does_not_leave_focus_on_dropped_id(self):
        self.race(lambda: self.create(self.b))
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_create(argparse.Namespace(
                repo=str(self.a), title="Task", type="feature", preset="full",
                priority="normal", depends_on=None, file_scope=None, owner=None,
                assignee=None, labels=None, external_ref=None, severity=None, due_at=None,
                test_strategy=None, operation_id=f"op-{uuid.uuid4().hex}",
                context="claude:ctx1"))
        focus = json.loads(task_state.focus_path(self.a).read_text(encoding="utf-8"))
        self.assertEqual(focus["focusContexts"].get("claude:ctx1"), "TASK-2")

    def test_focus_snapshot_restore(self):
        path = task_state.focus_path(self.a)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"activeTaskId": "TASK-9", "focusContexts": {}}', encoding="utf-8")
        snap = task_state.snapshot_file(path)
        path.write_text('{"activeTaskId": "TASK-1", "focusContexts": {}}', encoding="utf-8")
        task_state.restore_file(path, snap)
        self.assertIn("TASK-9", path.read_text(encoding="utf-8"))
        missing = path.parent / "nope.json"
        snap = task_state.snapshot_file(missing)
        missing.write_text("x", encoding="utf-8")
        task_state.restore_file(missing, snap)
        self.assertFalse(missing.exists())

    def test_create_wires_focus_restore_into_rollback(self):
        # Guards the wiring, not just the helpers: create must hand run_planning_mutation an
        # on_rollback that restores focus.
        real, seen = task_state.run_planning_mutation, {}
        self.addCleanup(setattr, task_state, "run_planning_mutation", real)

        def spy(repo, command, writer, **kw):
            seen.update(kw)
            return real(repo, command, writer, **kw)
        task_state.run_planning_mutation = spy
        self.created_id(self.a)
        undo = seen.get("on_rollback")
        self.assertIsNotNone(undo)
        # And the hook actually restores focus: put back a known snapshot...
        path = task_state.focus_path(self.a)
        ctx = task_state.MutationContext(None)
        ctx.focus_snapshot = b'{"activeTaskId": "TASK-7", "focusContexts": {}}'
        undo(ctx)
        self.assertIn("TASK-7", path.read_text(encoding="utf-8"))
        # ...and leaves the file alone when the writer never took one.
        undo(task_state.MutationContext(None))
        self.assertIn("TASK-7", path.read_text(encoding="utf-8"))


class ReadRefreshTest(TeamSyncBase):
    """TASK-268: read-only verbs see teammates' pushes (throttled, fast-forward only)."""

    def setUp(self):
        super().setUp()
        for name in ("_wallclock", "planning_read_fetch", "refresh_planning_for_read"):
            if hasattr(task_state, name):
                self.addCleanup(setattr, task_state, name, getattr(task_state, name))
        self.clock = [1000.0]
        task_state._wallclock = lambda: self.clock[0]
        real_fetch, self.fetches = task_state.planning_read_fetch, []

        def fetch(root):
            self.fetches.append(root)
            return real_fetch(root)
        task_state.planning_read_fetch = fetch

    def quiet_create(self, ws):
        with contextlib.redirect_stdout(io.StringIO()):
            self.create(ws)

    def list_ids(self, ws):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.cmd_list(argparse.Namespace(
                repo=str(ws), all=False, archived=False, ready=False, open=False,
                status=None, owner=None, json=True, context=None))
        self.stderr = err.getvalue()
        return [t["id"] for t in json.loads(out.getvalue())["tasks"]]

    def test_read_sees_peer_task(self):
        self.quiet_create(self.b)
        self.assertIn("TASK-1", self.list_ids(self.a))

    def test_read_fetch_is_throttled(self):
        self.list_ids(self.a)
        self.list_ids(self.a)
        self.assertEqual(len(self.fetches), 1)
        self.clock[0] += task_state.READ_FETCH_INTERVAL_SECONDS + 1
        self.list_ids(self.a)
        self.assertEqual(len(self.fetches), 2)

    def test_dirty_tree_skips_fast_forward(self):
        self.quiet_create(self.b)
        (task_state.planning_root(self.a) / "scratch.txt").write_text("x", encoding="utf-8")
        self.assertNotIn("TASK-1", self.list_ids(self.a))
        self.assertIn("not refreshed (dirty)", self.stderr)

    def test_unreachable_remote_is_soft(self):
        self.quiet_create(self.a)
        subprocess.run(["git", "-C", str(task_state.planning_root(self.a)), "remote", "set-url",
                        "origin", str(self.tmp / "missing.git")], check=True)
        self.clock[0] += task_state.READ_FETCH_INTERVAL_SECONDS + 1
        self.assertIn("TASK-1", self.list_ids(self.a))
        self.assertIn("could not fetch", self.stderr)

    def test_local_mode_does_not_fetch(self):
        """Pins req 6 (local mode untouched); errors on HEAD only because the spy target is new."""
        local = self.workspace("local")
        task_state.cmd_init(argparse.Namespace(repo=str(local)))
        self.list_ids(local)
        self.assertEqual(self.fetches, [])
        self.assertFalse((task_state.planning_root(local) / "runtime" / "remote-read.json").exists())

    def test_all_read_verbs_refresh(self):
        self.quiet_create(self.a)
        real, calls = task_state.refresh_planning_for_read, []

        def spy(repo):
            calls.append(repo)
            return real(repo)
        task_state.refresh_planning_for_read = spy
        for argv in (["status", "TASK-1"], ["status", "--all", "--json"], ["report", "--json"],
                     ["preflight"]):
            calls.clear()
            args = task_state.parser().parse_args(["--repo", str(self.a), *argv])
            with contextlib.redirect_stdout(io.StringIO()):
                args.func(args)
            self.assertTrue(calls, f"{argv[0]} did not refresh")

    def test_inside_state_lock_does_not_wait_or_fetch(self):
        with task_state.state_lock(self.a):
            result = task_state.refresh_planning_for_read(self.a)
        self.assertEqual((result["reason"], self.fetches), ("in-lock", []))

    def test_busy_writer_is_quiet_skip(self):
        self.quiet_create(self.b)
        lock = task_state.planning_root(self.a) / "runtime" / "state.lock"
        err = io.StringIO()
        # Another process's writer: raw file_lock, not state_lock, so depth stays 0.
        with task_state.file_lock(lock, 1.0), contextlib.redirect_stderr(err):
            original = task_state.state_lock
            self.addCleanup(setattr, task_state, "state_lock", original)
            task_state.state_lock = lambda repo, timeout=10.0: original(repo, timeout=0.2)
            result = task_state.refresh_planning_for_read(self.a)
        self.assertEqual(result["reason"], "busy")
        self.assertNotIn("ERROR", err.getvalue())

    def test_busy_read_verbs_still_print_payload(self):
        # TASK-428: a busy refresh skips the fast-forward but never drops the verb's JSON.
        self.quiet_create(self.a)
        lock = task_state.planning_root(self.a) / "runtime" / "state.lock"
        original = task_state.state_lock
        self.addCleanup(setattr, task_state, "state_lock", original)
        task_state.state_lock = lambda repo, timeout=10.0, command=None: original(
            repo, timeout=0.2, command=command)
        cases = ((["preflight"], "resolution"), (["list", "--json"], "tasks"),
                 (["status", "--all", "--json"], None), (["report", "--json"], "tasks"))
        with task_state.file_lock(lock, 1.0):
            for argv, field in cases:
                self.clock[0] += task_state.READ_FETCH_INTERVAL_SECONDS + 1
                out, err = io.StringIO(), io.StringIO()
                args = task_state.parser().parse_args(["--repo", str(self.a), *argv])
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    args.func(args)
                payload = json.loads(out.getvalue())
                if field:
                    self.assertIn(field, payload, argv)
                self.assertIn("not refreshed (busy)", err.getvalue(), argv)
                self.assertNotIn("ERROR", err.getvalue(), argv)
                self.assertNotIn("not refreshed", out.getvalue(), argv)

    def test_failed_fast_forward_is_reported(self):
        self.quiet_create(self.b)
        real_git = task_state._git
        self.addCleanup(setattr, task_state, "_git", real_git)

        def git(cwd, *args, **kw):
            if args[:1] == ("merge",):
                return subprocess.CompletedProcess(args, 1, "", "would overwrite")
            return real_git(cwd, *args, **kw)
        task_state._git = git
        self.assertNotIn("TASK-1", self.list_ids(self.a))
        self.assertIn("not refreshed (ff-failed)", self.stderr)

    def test_corrupt_marker_is_ignored(self):
        marker = task_state.planning_root(self.a) / "runtime" / "remote-read.json"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('{"fetchedAt": null}', encoding="utf-8")
        self.list_ids(self.a)
        self.assertEqual(len(self.fetches), 1)


class TeamLeaseTest(TeamSyncBase):
    def setUp(self):
        super().setUp()
        self.create(self.a)
        self.pull(self.b)

    def lease(self, ws, action, holder, task="TASK-1", **kw):
        task_state.cmd_lease(argparse.Namespace(
            repo=str(ws), task_id=task, action=action, context=None, holder=holder,
            host=f"host-{holder}", ttl=kw.get("ttl"), force=kw.get("force", False),
            scope=None, no_wait=kw.get("no_wait", False)))

    def team(self, ws, task="TASK-1"):
        return task_state.read_team_lease(
            task_state.team_lease_path(task_state.planning_root(ws), task))

    def test_waits_then_gets_lease_after_release(self):
        self.lease(self.a, "acquire", "alice")
        released = []

        def sleep(_):
            if not released:
                released.append(True)
                self.lease(self.a, "release", "alice")
        task_state._sleep = sleep
        self.lease(self.b, "acquire", "bob")
        self.assertEqual((self.team(self.b)["holder"], released), ("bob", [True]))

    def test_no_wait_fails_fast(self):
        self.lease(self.a, "acquire", "alice")
        with self.assertRaises(SystemExit) as cm:
            self.lease(self.b, "acquire", "bob", no_wait=True)
        self.assertEqual(cm.exception.code, 2)

    def test_timeout_after_wait_seconds(self):
        self.lease(self.a, "acquire", "alice")
        clock = [0.0]
        task_state._monotonic = lambda: clock[0]
        task_state._sleep = lambda s: clock.__setitem__(0, clock[0] + s)
        with self.assertRaises(SystemExit) as cm:
            self.lease(self.b, "acquire", "bob")
        self.assertEqual(cm.exception.code, 2)
        self.assertGreaterEqual(clock[0], 600)

    def test_stale_lease_taken_over_with_history(self):
        self.lease(self.a, "acquire", "alice", ttl=60)
        path = task_state.team_lease_path(task_state.planning_root(self.a), "TASK-1")
        rec = self.team(self.a)
        rec["heartbeatAt"] = "2000-01-01T00:00:00Z"
        task_state.run_planning_mutation(self.a, "stale",
                                         lambda ctx: task_state.atomic_json(path, rec))
        self.lease(self.b, "acquire", "bob")
        self.assertEqual(self.team(self.b)["takenOverFrom"]["holder"], "alice")

    def test_lost_race_leaves_no_local_lease(self):
        self.race(lambda: self.lease(self.b, "acquire", "bob"))
        with self.assertRaises(SystemExit) as cm:
            self.lease(self.a, "acquire", "alice", no_wait=True)
        self.assertEqual(cm.exception.code, 2)
        self.assertIsNone(task_state.active_lease(self.a, "TASK-1"))

    def test_two_tasks_concurrently_both_push(self):
        self.create(self.a)
        self.pull(self.b)
        self.race(lambda: self.lease(self.b, "acquire", "bob"))
        self.lease(self.a, "acquire", "alice", task="TASK-2")
        self.pull(self.a)
        self.assertEqual((self.team(self.a)["holder"], self.team(self.a, "TASK-2")["holder"]),
                         ("bob", "alice"))

    def test_heartbeat_refreshes_team_record_only_when_old(self):
        self.lease(self.a, "acquire", "alice", ttl=60)
        first = self.team(self.a)["heartbeatAt"]
        self.lease(self.a, "heartbeat", "alice", ttl=60)
        self.assertEqual(self.team(self.a)["heartbeatAt"], first)  # fresh: no commit
        path = task_state.team_lease_path(task_state.planning_root(self.a), "TASK-1")
        rec = self.team(self.a)
        rec["heartbeatAt"] = "2000-01-01T00:00:00Z"
        task_state.run_planning_mutation(self.a, "age",
                                         lambda ctx: task_state.atomic_json(path, rec))
        self.lease(self.a, "heartbeat", "alice", ttl=60)
        self.assertNotEqual(self.team(self.a)["heartbeatAt"], "2000-01-01T00:00:00Z")

    def test_heartbeat_with_longer_ttl_reaches_team_record_at_once(self):
        # TASK-530: inside the 1/3-TTL throttle window a heartbeat that grows
        # the TTL still writes, or other machines expire the lease early.
        self.lease(self.a, "acquire", "alice", ttl=60)
        self.assertEqual(self.team(self.a)["ttlSeconds"], 60)
        self.lease(self.a, "heartbeat", "alice", ttl=7200)
        self.assertEqual(self.team(self.a)["ttlSeconds"], 7200)
        self.assertIn('"ttlSeconds": 7200', self.remote_lease())

    def remote_lease(self):
        out = subprocess.run(["git", "--git-dir", str(self.remote), "show",
                              "main:leases/TASK-1.json"], capture_output=True, text=True)
        return out.stdout

    def test_failed_acquire_leaves_tree_and_remote_untouched(self):
        self.lease(self.a, "acquire", "alice")
        before = self.remote_lease()
        # --force passes the team check, then the local lease (alice) refuses carol.
        with self.assertRaises(SystemExit) as cm:
            self.lease(self.a, "acquire", "carol", force=True)
        self.assertEqual(cm.exception.code, 2)
        status = subprocess.run(["git", "-C", str(task_state.planning_root(self.a)), "status",
                                 "--porcelain"], capture_output=True, text=True, check=True)
        self.assertEqual(status.stdout, "")
        task_state.run_planning_mutation(self.a, "noop", lambda ctx: None)
        self.assertEqual(self.remote_lease(), before)
        self.assertEqual(self.team(self.a)["holder"], "alice")

    def test_release_with_unreachable_remote_still_releases_locally(self):
        self.lease(self.a, "acquire", "alice")
        self.remote.rename(self.tmp / "gone.git")
        self.lease(self.a, "release", "alice")  # must not raise
        self.assertIsNone(task_state.active_lease(self.a, "TASK-1"))
        self.assertIsNone(task_state.read_remote_sync(self.a))

    def test_noop_release_with_force_keeps_foreign_team_record(self):
        # A clone with no local lease has nothing to release: its idempotent no-op
        # must not use --force to drop another holder's team record.
        self.lease(self.a, "acquire", "alice")
        self.pull(self.b)
        self.lease(self.b, "release", "bob", force=True)
        self.pull(self.b)
        self.assertEqual(self.team(self.b)["holder"], "alice")
        self.assertIn('"holder": "alice"', self.remote_lease())

    def test_rollback_happens_under_state_lock(self):
        seen = []
        real = task_state.rollback_unpushed_commit

        def spy(repo, sha):
            seen.append(task_state.state_lock_depth() > 0)
            return real(repo, sha)
        task_state.rollback_unpushed_commit = spy
        self.addCleanup(setattr, task_state, "rollback_unpushed_commit", real)
        self.race(lambda: self.lease(self.b, "acquire", "bob"))
        with self.assertRaises(SystemExit):
            self.lease(self.a, "acquire", "alice", no_wait=True)
        self.assertEqual(seen, [True])

    def test_local_mode_writes_no_team_record(self):
        task_state.cmd_config_git(argparse.Namespace(
            repo=str(self.a), auto_commit=None, sync="local", remote=None,
            confirm_disable_remote=True, retry_push=False, resume_after_rebase=False))
        self.lease(self.a, "acquire", "alice")
        self.assertIsNone(self.team(self.a))


if __name__ == "__main__":
    unittest.main()
