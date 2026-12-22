import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state


class AtomicityTest(unittest.TestCase):
    """Group 2 (P1-4): events.jsonl must be durable *before* state.json advances,
    so a crash between the two writes never leaves state.json ahead of a mutation
    with no corresponding event -- the narrower, harmless case is the reverse: an
    event with no matching state advance, which is inert until retried."""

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

    def _events(self):
        path = task_state.task_dir(self.repo, self.task_id) / "events.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_append_event_fsyncs_before_returning(self):
        calls = []
        real_fsync = task_state.os.fsync

        def spy(fd):
            calls.append(fd)
            return real_fsync(fd)

        task_state.os.fsync = spy
        try:
            task_state.append_event(self.repo, self.task_id, "note", message="hi")
        finally:
            task_state.os.fsync = real_fsync
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(self._events()[-1]["type"], "note")

    def test_atomic_json_fsyncs_parent_directory_after_replace(self):
        target = self.repo / "durable" / "state.json"
        calls = []
        real_fsync = task_state.os.fsync
        real_replace = task_state.os.replace

        def fsync_spy(fd):
            mode = task_state.os.fstat(fd).st_mode
            calls.append(
                "fsync-directory"
                if task_state.stat.S_ISDIR(mode)
                else "fsync-file")
            return real_fsync(fd)

        def replace_spy(source, destination):
            calls.append("replace")
            return real_replace(source, destination)

        with mock.patch.object(
                task_state.os, "fsync", side_effect=fsync_spy), \
                mock.patch.object(
                    task_state.os, "replace", side_effect=replace_spy):
            task_state.atomic_json(target, {"revision": 1})

        self.assertLess(calls.index("fsync-file"), calls.index("replace"))
        self.assertLess(calls.index("replace"), calls.index("fsync-directory"))
        self.assertEqual(json.loads(target.read_text()), {"revision": 1})

    def test_incomplete_event_tail_is_quarantined_before_next_mutation(self):
        events_path = (
            task_state.task_dir(self.repo, self.task_id) / "events.jsonl")
        torn = b'{"ts":"torn","operationId":"op-torn"'
        with events_path.open("ab") as handle:
            handle.write(torn)

        task_state.cmd_pause(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=self.task_id))

        parsed = [
            json.loads(line)
            for line in events_path.read_bytes().splitlines()
        ]
        self.assertTrue(any(
            event.get("type") == "task_paused" for event in parsed))
        quarantine = (
            task_state.planning_root(self.repo)
            / "runtime" / "recovery" / "malformed-event-tails")
        records = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in quarantine.glob("*.json")
        ]
        recovered = next(
            record for record in records
            if record.get("rawTailBase64")
            == task_state.base64.b64encode(torn).decode("ascii"))
        self.assertEqual(
            recovered["source"],
            f"tasks/{self.task_id}/events.jsonl")

    def test_complete_unframed_event_is_normalized_before_next_append(self):
        events_path = (
            task_state.task_dir(self.repo, self.task_id) / "events.jsonl")
        unframed = {
            "ts": task_state.now(),
            "operationId": "op-complete-without-newline",
            "type": "note",
            "stateRevision": task_state.load_state(self.repo)["revision"],
        }
        with events_path.open("ab") as handle:
            handle.write(json.dumps(unframed).encode("utf-8"))

        task_state.cmd_pause(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=self.task_id))

        raw = events_path.read_bytes()
        self.assertTrue(raw.endswith(b"\n"))
        parsed = [json.loads(line) for line in raw.splitlines()]
        self.assertTrue(any(
            event.get("operationId") == "op-complete-without-newline"
            for event in parsed))
        self.assertTrue(any(
            event.get("type") == "task_paused" for event in parsed))

    def test_framed_malformed_event_record_fails_closed(self):
        events_path = (
            task_state.task_dir(self.repo, self.task_id) / "events.jsonl")
        with events_path.open("ab") as handle:
            handle.write(b"not-json\n")
        before = task_state.load_state(self.repo)

        with self.assertRaises(SystemExit):
            task_state.cmd_validate(task_state.argparse.Namespace(
                repo=str(self.repo)))
        with self.assertRaises(SystemExit):
            task_state.cmd_pause(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=self.task_id))

        self.assertEqual(task_state.load_state(self.repo), before)

    def test_save_state_crash_after_events_is_consistent(self):
        """If save_state raises right after the event was durably written, the event
        file already reflects the attempted mutation and the task record on disk is
        untouched (state.json is canonical) -- no partial, silently-lost mutation."""
        real_save_state = task_state.save_state

        def boom(*a, **k):
            raise RuntimeError("simulated crash after event write")

        task_state.save_state = boom
        try:
            with self.assertRaises(RuntimeError):
                task_state.mutate_task(
                    self.repo, self.task_id,
                    lambda task, _s: task.update(status="paused"),
                    "task_paused")
        finally:
            task_state.save_state = real_save_state

        events = self._events()
        self.assertTrue(any(e["type"] == "task_paused" for e in events))
        state = task_state.load_state(self.repo)
        task = task_state.get_task(state, self.task_id)
        self.assertEqual(task["status"], "active",
                         "state.json must stay canonical when save_state never ran")

    def test_multi_event_cluster_written_in_one_durable_append(self):
        path = task_state.task_dir(self.repo, self.task_id) / "events.jsonl"
        before = len(self._events())
        task_state.append_events_durable(path, [
            {"ts": task_state.now(), "operationId": "op-a", "type": "a"},
            {"ts": task_state.now(), "operationId": "op-b", "type": "b"},
        ])
        events = self._events()
        self.assertEqual(len(events), before + 2)
        self.assertEqual([e["type"] for e in events[-2:]], ["a", "b"])

    def test_commit_has_operation_reconciles_dangling_event_against_state_revision(self):
        """Regression: a durably-written event whose declared stateRevision was never
        actually reached in state.json (crash after event, before save_state) must not
        be mistaken for an applied mutation just because some *later* commit swept the
        stray event line into events.jsonl (P1-4 load reconcile)."""
        root = task_state.planning_root(self.repo)
        events_path = task_state.task_dir(self.repo, self.task_id) / "events.jsonl"
        current_revision = task_state.load_state(self.repo)["revision"]
        # Simulate: event durably written for a mutation that never actually landed
        # (declares a stateRevision far beyond what state.json ever reached).
        task_state.append_events_durable(events_path, [{
            "ts": task_state.now(), "operationId": "op-dangling", "type": "task_paused",
            "stateRevision": current_revision + 50,
        }])
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "sweep"], check=True)
        sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
        self.assertFalse(task_state.commit_has_operation(root, sha, self.task_id, "op-dangling"),
                         "a dangling event must not read back as an applied mutation")

    def test_validate_rejects_event_ahead_of_state_revision(self):
        """A durably-written event from a failed/partial mutation must not leave the
        normal status/list path looking clean. validate is the recovery signal."""
        current_revision = task_state.load_state(self.repo)["revision"]
        events_path = task_state.task_dir(self.repo, self.task_id) / "events.jsonl"
        task_state.append_events_durable(events_path, [{
            "ts": task_state.now(),
            "operationId": "op-dangling-review",
            "type": "step_changed",
            "stateRevision": current_revision + 1,
            "to": "review",
        }])

        with self.assertRaises(SystemExit):
            task_state.cmd_validate(task_state.argparse.Namespace(repo=str(self.repo)))

    def test_validate_rejects_step_event_that_state_never_reflected(self):
        """A later unrelated mutation may advance state.revision beyond a dangling
        event's stateRevision. validate must still catch the semantic mismatch."""
        current_revision = task_state.load_state(self.repo)["revision"]
        events_path = task_state.task_dir(self.repo, self.task_id) / "events.jsonl"
        task_state.append_events_durable(events_path, [{
            "ts": task_state.now(),
            "operationId": "op-dangling-review",
            "type": "step_changed",
            "stateRevision": current_revision + 1,
            "to": "review",
            "status": None,
            "result": None,
        }])
        state = task_state.load_state(self.repo)
        state["revision"] = current_revision + 2
        task_state.atomic_json(task_state.state_path(self.repo), state)

        with self.assertRaises(SystemExit):
            task_state.cmd_validate(task_state.argparse.Namespace(repo=str(self.repo)))

    def test_dangling_event_for_one_task_does_not_block_another_task_mutation(self):
        task_state.cmd_create(task_state.argparse.Namespace(
            repo=str(self.repo), title="Other", type="feature", preset="full",
            priority="normal", depends_on=None, file_scope=None, owner=None,
            assignee=None, labels=None, external_ref=None, severity=None,
            due_at=None, operation_id="op-create-other", test_strategy=None,
            context=None))
        state = task_state.load_state(self.repo)
        other_id = next(
            task["id"] for task in state["tasks"] if task["id"] != self.task_id)
        original = json.loads(json.dumps(
            task_state.get_task(state, self.task_id)))
        current_revision = state["revision"]
        operation_id = "op-dangling-unapplied-pause"
        events_path = task_state.task_dir(
            self.repo, self.task_id) / "events.jsonl"
        task_state.append_events_durable(events_path, [{
            "ts": task_state.now(),
            "operationId": operation_id,
            "type": "task_paused",
            "stateRevision": current_revision + 1,
        }])

        try:
            task_state.cmd_pause(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=other_id))
        except SystemExit as exc:
            self.fail(
                "an unapplied event for one task blocked an unrelated mutation "
                f"(exit {exc.code})")

        recovered = task_state.load_state(self.repo)
        self.assertEqual(
            task_state.get_task(recovered, self.task_id),
            original,
            "recovery must not apply the orphaned mutation to its task",
        )
        self.assertEqual(
            task_state.get_task(recovered, other_id)["status"],
            "paused",
        )
        task_state.cmd_validate(
            task_state.argparse.Namespace(repo=str(self.repo)))
        self.assertFalse(any(
            event.get("operationId") == operation_id
            for event in self._events()
        ))
        quarantine = (
            task_state.planning_root(self.repo)
            / "runtime" / "recovery" / "orphan-events"
        )
        records = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in quarantine.glob("*.json")
        ]
        recovered_event = next(
            record for record in records
            if record["event"].get("operationId") == operation_id
        )
        self.assertEqual(
            recovered_event["canonicalStateRevision"],
            current_revision,
        )
        self.assertEqual(
            recovered_event["source"],
            f"tasks/{self.task_id}/events.jsonl",
        )

    def test_commit_has_operation_accepts_event_that_matches_committed_revision(self):
        root = task_state.planning_root(self.repo)
        task_state.cmd_pause(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=self.task_id))
        sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
        events = self._events()
        op = next(e["operationId"] for e in events if e["type"] == "task_paused")
        self.assertTrue(task_state.commit_has_operation(root, sha, self.task_id, op))

    def test_mutate_task_writes_event_before_state(self):
        """mutate_task must call append_event before save_state so a crash between
        the two leaves only a dangling event, never a state advance without one."""
        order = []
        real_append = task_state.append_event
        real_save = task_state.save_state

        def spy_append(*a, **k):
            order.append("event")
            return real_append(*a, **k)

        def spy_save(*a, **k):
            order.append("state")
            return real_save(*a, **k)

        task_state.append_event = spy_append
        task_state.save_state = spy_save
        try:
            task_state.mutate_task(
                self.repo, self.task_id,
                lambda task, _s: task.update(status="blocked", blockReason="x"),
                "task_blocked", reason="x")
        finally:
            task_state.append_event = real_append
            task_state.save_state = real_save
        self.assertEqual(order, ["event", "state"])


if __name__ == "__main__":
    unittest.main()
