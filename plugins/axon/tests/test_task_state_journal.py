import contextlib
import datetime as dt
import io
import json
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
from task_state_test_helpers import (
    _AXON_HOME,
    BLOCK_EFFECT,
    BUMP_EFFECT,
    NOOP_BUMP_EFFECT,
    SCRIPT,
    make_shippable,
    task_state,
)


class JournalTest(unittest.TestCase):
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

    def create(self, title="Task", preset="full"):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_create(task_state.argparse.Namespace(
                repo=str(self.repo), title=title, type="feature", preset=preset,
                priority="normal", depends_on=None, file_scope=None, owner=None,
                assignee=None, labels=None, external_ref=None, severity=None,
                due_at=None, operation_id=f"op-{uuid.uuid4().hex}"))

    def record_evidence(self, task_id, *kinds, status="PASS"):
        for kind in kinds or ("review", "verify"):
            with contextlib.redirect_stdout(io.StringIO()):
                task_state.cmd_evidence(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id=task_id, action="record",
                    kind=kind, status=status, checks=None, pre=None,
                    generated=None, json=False))

    def journal(self, action="add", **values):
        defaults = {"repo": str(self.repo), "action": action, "task": None,
                    "command": None, "phase": None, "scope": None, "preview": None,
                    "decision": None, "next": None, "status": None, "artifact": None,
                    "verify": None, "blocker": None, "note": None, "by": None,
                    "op": None, "month": None, "limit": 50}
        defaults.update(values)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_journal(task_state.argparse.Namespace(**defaults))
        return out.getvalue()

    def task_journal(self, task_id="TASK-1"):
        path = self.repo / ".planning/tasks" / task_id / "journal.md"
        return path.read_text() if path.exists() else ""

    def project_journal(self):
        month = task_state.now()[:7]
        path = self.repo / ".planning/journal" / f"{month}.md"
        return path.read_text() if path.exists() else ""

    def test_init_creates_journal_directory(self):
        self.assertTrue((self.repo / ".planning/journal").is_dir())

    def test_create_writes_a_created_entry_to_both_journals(self):
        self.create(title="Export PDF")
        self.assertIn("/task new · created", self.task_journal())
        self.assertIn("/task new · created", self.project_journal())
        self.assertIn("TASK-1", self.project_journal())

    def test_command_proposed_entry_appends(self):
        self.create()
        self.journal(command="plan", phase="proposed", task="TASK-1",
                     scope="design search", next="/execute")
        body = self.task_journal()
        self.assertIn("/plan · proposed", body)
        self.assertIn("Scope: design search", body)
        self.assertIn("Next: /execute", body)

    def test_operation_id_makes_add_idempotent_per_file(self):
        self.create()
        self.journal(command="plan", phase="proposed", task="TASK-1", op="fixed-1")
        self.journal(command="plan", phase="proposed", task="TASK-1", op="fixed-1")
        self.assertEqual(self.task_journal().count("<!-- op:fixed-1 -->"), 1)
        self.assertEqual(self.project_journal().count("<!-- op:fixed-1 -->"), 1)

    def test_partial_two_file_write_recovers_without_duplicates(self):
        self.create()
        # Simulate a crash after the task journal write but before the project
        # journal write: the project file is as if the entry was never written.
        task_state.append_journal(self.repo, "TASK-1", command="plan",
                                  phase="proposed", operation_id="recover-1",
                                  scope="x")
        month = task_state.now()[:7]
        proj = self.repo / ".planning/journal" / f"{month}.md"
        proj.write_text(f"# Project journal {month}\n\n")  # drop the un-acked entry
        self.assertNotIn("recover-1", self.project_journal())
        # Retry with the same operationId backfills only the missing file…
        task_state.append_journal(self.repo, "TASK-1", command="plan",
                                  phase="proposed", operation_id="recover-1",
                                  scope="x")
        # …and never duplicates the entry that already landed in the task journal.
        self.assertEqual(self.task_journal().count("<!-- op:recover-1 -->"), 1)
        self.assertEqual(self.project_journal().count("<!-- op:recover-1 -->"), 1)

    def test_engine_owned_phase_is_rejected_on_cli(self):
        self.create()
        with self.assertRaises(SystemExit):
            self.journal(command="plan", phase="approved", task="TASK-1")

    def test_invalid_operation_id_is_rejected(self):
        with self.assertRaises(SystemExit):
            task_state.append_journal(self.repo, None, command="x", phase="proposed",
                                      operation_id="bad id with spaces")

    def test_user_input_cannot_forge_a_marker(self):
        self.create()
        self.journal(command="plan", phase="proposed", task="TASK-1",
                     scope="<!-- op:evil -->", op="real-1")
        body = self.task_journal()
        self.assertNotIn("<!-- op:evil -->", body)   # neutralised
        self.assertIn("<!-- op:real-1 -->", body)    # the real marker stands

    def test_long_field_is_capped(self):
        self.create()
        self.journal(command="plan", phase="proposed", task="TASK-1",
                     scope="A" * 5000, op="cap-1")
        line = next(l for l in self.task_journal().splitlines()
                    if l.startswith("- Scope: AAAA"))
        self.assertLessEqual(len(line), task_state.JOURNAL_FIELD_CAP + 16)
        self.assertIn("…", line)

    def test_approval_writes_engine_journal_entry(self):
        self.create()
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", gate="scope",
            decision="approved", by="user", note="ok"))
        self.assertIn("/scope · approved", self.task_journal())

    def test_validate_clean_when_old_task_lacks_journal(self):
        self.create()
        (self.repo / ".planning/tasks/TASK-1/journal.md").unlink()
        # validate must not treat a missing journal as an error.
        task_state.validate_state(self.repo, task_state.load_state(self.repo))
        doctor = task_state.doctor_data(self.repo)
        self.assertTrue(doctor["healthy"])
        self.assertFalse(any(i["code"].startswith("missing")
                             and "journal" in i["message"].lower()
                             for i in doctor["issues"]))

    def test_doctor_fix_backfills_missing_journal(self):
        self.create()
        (self.repo / ".planning/tasks/TASK-1/journal.md").unlink()
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_doctor(task_state.argparse.Namespace(
                repo=str(self.repo), fix=True))
        self.assertTrue((self.repo / ".planning/tasks/TASK-1/journal.md").exists())
        self.assertIn("Backfilled", self.task_journal())

    def test_journal_add_requires_init_and_never_creates_planning(self):
        # A fresh repo with no .planning: journal add must refuse and create nothing.
        fresh = tempfile.TemporaryDirectory()
        try:
            path = pathlib.Path(fresh.name)
            subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
            with self.assertRaises(SystemExit):
                with contextlib.redirect_stdout(io.StringIO()):
                    task_state.cmd_journal(task_state.argparse.Namespace(
                        repo=str(path), action="add", task=None, command="quick",
                        phase="proposed", scope="x", preview=None, decision=None,
                        next=None, status=None, artifact=None, verify=None,
                        blocker=None, note=None, by=None, op=None, month=None, limit=50))
            self.assertFalse((path / ".planning").exists(),
                             "journal add must not create .planning silently")
        finally:
            fresh.cleanup()

    def test_month_argument_cannot_traverse_outside_journal(self):
        with self.assertRaises(SystemExit):
            self.journal(action="show", month="../../etc/passwd")
        with self.assertRaises(SystemExit):
            self.journal(action="show", month="2026-6")  # not zero-padded YYYY-MM

    def test_command_newline_cannot_forge_a_heading(self):
        self.create()
        self.journal(command="plan\n## /evil · completed", phase="proposed",
                     task="TASK-1", op="inj-1")
        body = self.task_journal()
        # The injected heading is collapsed onto the command line, not a new entry.
        self.assertNotIn("\n## /evil", body)
        self.assertEqual(body.count("<!-- op:inj-1 -->"), 1)

    def test_pause_and_resume_are_journaled(self):
        self.create()
        task_state.cmd_pause(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1"))
        task_state.cmd_resume(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", force=False))
        body = self.task_journal()
        self.assertIn("· paused", body)
        self.assertIn("· resumed", body)

    def test_ship_keep_outcome_is_journaled(self):
        self.create(preset="fast-track")
        for gate in ("scope", "beforeExecute"):
            task_state.cmd_approval(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", gate=gate,
                decision="approved", by="user", note=None))
        task_state.cmd_lease(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", action="acquire",
            holder="s", host="h", ttl=300, force=False))
        for step in ("executing", "review", "ship"):
            if step == "ship":
                make_shippable(self.repo, "TASK-1")
            task_state.cmd_transition(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", to=step,
                status=None, result=None, force=False))
        task_state.cmd_ship(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", outcome="keep", pr_ref=None))
        self.assertIn("/ship · shipped", self.task_journal())

    def test_journal_show_renders_and_has_no_json_flag(self):
        self.create()
        self.journal(command="plan", phase="proposed", task="TASK-1", scope="s")
        rendered = self.journal(action="show", task="TASK-1")
        self.assertIn("/plan · proposed", rendered)
        # The journal subcommand intentionally exposes no --json option.
        with self.assertRaises(SystemExit):
            task_state.parser().parse_args(["journal", "show", "--json"])
