import contextlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state


class ConcurrencyTest(unittest.TestCase):
    """Group 4 (P0-2, P1-5, P2-8): lease/lock primitives must not let a live holder
    be stolen, and acquisition itself must be a true exclusive-create.
    Limitation: simulated via threads + a real filesystem, not a real multi-host
    shared-filesystem cluster (out of scope per plan)."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="T", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None,
            assignee=None, labels=None, external_ref=None, severity=None,
            due_at=None, operation_id="op-create", test_strategy=None, context=None))
        state = task_state.load_state(self.repo)
        self.task_id = state["tasks"][0]["id"]

    def acquire(self, holder, ttl=300):
        task_state.cmd_lease(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=self.task_id, action="acquire",
            holder=holder, ttl=ttl, host=None, scope=None, force=False))

    def test_lease_link_based_single_winner(self):
        """N threads race to create the same lease file via create_lease_exclusive;
        exactly one must win."""
        path = task_state.lease_path(self.repo, self.task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        results = []
        lock = threading.Lock()

        def racer(i):
            won = task_state.create_lease_exclusive(path, {"holder": f"h{i}"})
            with lock:
                results.append(won)

        threads = [threading.Thread(target=racer, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(1 for w in results if w), 1)

    def test_lease_acquire_second_holder_rejected(self):
        self.acquire("holder-a")
        with self.assertRaises(SystemExit):
            self.acquire("holder-b")

    def test_live_holder_lock_not_stolen(self):
        """A no-fcntl advisory lock held by a live PID on this host past the age
        bound must not be reclaimed by a concurrent acquirer."""
        lock = self.repo / "fake.lock"
        lock.write_text(f"tok {os.getpid()} {task_state.platform.node() or 'x'} old\n",
                        encoding="utf-8")
        old_time = time.time() - task_state.STALE_LOCK_SECONDS - 10
        os.utime(lock, (old_time, old_time))
        real_fcntl = task_state.fcntl
        task_state.fcntl = None
        try:
            acquired = threading.Event()

            def try_acquire():
                with task_state._advisory_file_lock(lock, timeout=0.5):
                    acquired.set()

            t = threading.Thread(target=try_acquire, daemon=True)
            t.start()
            t.join(timeout=1.5)
            self.assertFalse(acquired.is_set(),
                             "a live holder's lock must not be stolen by age alone")
        finally:
            task_state.fcntl = real_fcntl

    def test_dead_holder_lock_is_reclaimed(self):
        """A stale lock recorded for a pid that no longer exists is fair game."""
        lock = self.repo / "fake.lock"
        dead_pid = 999999
        lock.write_text(f"tok {dead_pid} {task_state.platform.node() or 'x'} old\n",
                        encoding="utf-8")
        old_time = time.time() - task_state.STALE_LOCK_SECONDS - 10
        os.utime(lock, (old_time, old_time))
        real_fcntl = task_state.fcntl
        task_state.fcntl = None
        try:
            with task_state._advisory_file_lock(lock, timeout=2.0):
                pass
        finally:
            task_state.fcntl = real_fcntl

    def test_doctor_fix_keeps_live_holder_lock(self):
        lock = task_state.planning_root(self.repo) / "runtime" / "state.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(f"tok {os.getpid()} {task_state.platform.node() or 'x'} old\n",
                        encoding="utf-8")
        old_time = time.time() - 601
        os.utime(lock, (old_time, old_time))
        real_fcntl = task_state.fcntl
        task_state.fcntl = None
        try:
            removed = task_state.doctor_reclaim_state_lock(self.repo)
        finally:
            task_state.fcntl = real_fcntl
        self.assertFalse(removed)
        self.assertTrue(lock.exists())

    def test_doctor_fix_reclaims_dead_holder_lock(self):
        lock = task_state.planning_root(self.repo) / "runtime" / "state.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(f"tok 999999 {task_state.platform.node() or 'x'} old\n",
                        encoding="utf-8")
        old_time = time.time() - 601
        os.utime(lock, (old_time, old_time))
        real_fcntl = task_state.fcntl
        task_state.fcntl = None
        try:
            removed = task_state.doctor_reclaim_state_lock(self.repo)
        finally:
            task_state.fcntl = real_fcntl
        self.assertTrue(removed)
        self.assertFalse(lock.exists())


if __name__ == "__main__":
    unittest.main()
