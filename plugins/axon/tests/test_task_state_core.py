import contextlib
import datetime as dt
import inspect
import io
import json
import os
import pathlib
import platform
import re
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
    install_fake_github_identity,
    NOOP_BUMP_EFFECT,
    SCRIPT,
    make_shippable,
    task_state,
)


class TaskStateTest(unittest.TestCase):
    def setUp(self):
        # Silence the CLI's stdout/stderr (printed JSON, "ERROR:" from fail())
        # so negative-path tests don't flood the test runner output.
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))

    def test_terminal_table_keeps_unicode_columns_aligned(self):
        lines = task_state.terminal_table(
            ["OWNER", "LEASE", "TITLE"],
            [
                ["TMT Electronic", "short", "One"],
                ["负责人 Người phụ trách rất dài", "codex-20260622-doc-align", "Two"],
            ],
            [16, 18, 0],
        )
        title_widths = [
            task_state.display_width(line[:line.index(title)])
            for line, title in zip(lines, ["TITLE", "One", "Two"])
        ]
        self.assertEqual(title_widths, [36, 36, 36])
        self.assertTrue(lines[2].endswith(" codex-20260622-do… Two"))

    def test_non_ascii_output_does_not_crash_under_cp1252(self):
        create_env = install_fake_github_identity(self.repo)
        create = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--repo",
                str(self.repo),
                "create",
                "--title",
                "Sửa lỗi đo nhiệt độ ⟦box⟧",
                "--type",
                "bugfix",
                "--preset",
                "full",
            ],
            capture_output=True,
            env=create_env,
        )
        self.assertEqual(
            create.returncode,
            0,
            create.stderr.decode("utf-8", "replace"),
        )

        env = dict(os.environ)
        env.pop("PYTHONUTF8", None)
        env["PYTHONIOENCODING"] = "cp1252"
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--repo",
                str(self.repo),
                "list",
            ],
            capture_output=True,
            env=env,
        )

        self.assertEqual(
            proc.returncode,
            0,
            proc.stderr.decode("utf-8", "replace"),
        )
        proc.stdout.decode("utf-8")

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def args(self, **values):
        defaults = {
            "repo": str(self.repo), "title": "Task", "type": "feature",
            "preset": "full", "priority": "normal", "depends_on": None,
            "file_scope": None, "owner": None, "assignee": None,
            "labels": None, "external_ref": None, "severity": None, "due_at": None,
            "operation_id": f"op-{uuid.uuid4().hex}",
            "origin": None, "link_to": None,
        }
        defaults.update(values)
        return task_state.argparse.Namespace(**defaults)

    def state(self):
        """Hình dạng state ĐANG CHẠY, không phải nội dung thô của `state.json`.

        Focus (`activeTaskId`, `focusContexts`) đã rời sang `runtime/focus.json`
        vì nó thuộc về một máy chứ không phải về repo. Hình dạng in-memory không
        đổi, nên mọi khẳng định ở đây vẫn nói đúng thứ nó muốn nói — chỉ nơi bền
        hoá đổi. Việc focus KHÔNG còn nằm trong `state.json` được ghim riêng ở
        `test_focus_runtime.py`; đọc thô ở đây chỉ ghim lại chỗ lưu, không ghim
        hành vi.
        """
        return task_state.load_state(self.repo)

    def raw_state(self):
        return json.loads((self.repo / ".planning/state.json").read_text())

    def write_state(self, state):
        """Bền hoá một state dựng tay — CẢ hai chỗ.

        Sau khi focus rời xuống `runtime/focus.json`, ghi mỗi `state.json` là ghi
        thiếu: `load_state` chỉ đọc focus trong `state.json` khi file runtime
        VẮNG, nên giá trị vừa tiêm bị bỏ qua và test đo nhầm thứ khác. Đây là bản
        test của `save_state`, cố tình không đi qua `validate_state`/revision để
        còn tiêm được state hỏng.
        """
        task_state.atomic_json(self.repo / ".planning/state.json", state)
        task_state.save_focus(self.repo, state)

    def approve(self, task_id, *gates):
        for gate in gates:
            task_state.cmd_approval(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, gate=gate,
                decision="approved", by="test", note=None))

    def plan_review_pass(self, task_id):
        """preset=full requires a fresh plan-review record before the `plan`
        gate (TASK-184); simulate the machine-recorded PASS a real reviewer
        dispatch would leave. Call after writing plan.md, before approving
        the `plan` gate."""
        task_state.cmd_plan_review(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, action="record",
            status="PASS", by="test", findings=0, note=None))

    def record_evidence(self, task_id, *kinds, status="PASS"):
        for kind in kinds or ("review", "verify"):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=task_id, action="record",
                kind=kind, status=status, checks=None, pre=None,
                generated=None, json=False))

    def acquire(self, task_id, holder="test-session", ttl=300):
        task_state.cmd_lease(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, action="acquire",
            holder=holder, host="test", ttl=ttl, force=False))

    def summary(self, task_id="TASK-1"):
        return (task_state.task_dir(self.repo, task_id) / "summary.md").read_text(
            encoding="utf-8")

    def test_summary_refreshes_progress_and_lifecycle(self):
        task_state.cmd_create(self.args(title="Current hand-off", preset="fast-track"))
        task_state.cmd_progress(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", subtask_id="S1",
            status="completed", title="Implement renderer", commit=None))
        task_state.cmd_progress(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", subtask_id="S2",
            status="pending", title="Review renderer", commit=None))
        fields = task_state._history_summary(task_state.task_dir(self.repo, "TASK-1") / "summary.md")
        self.assertIn("Implement renderer", fields["completed"])
        self.assertIn("Review renderer", fields["remaining"])
        self.transition("TASK-1", "ready", force=True)
        self.assertIn("active; step=ready", self.summary())
        self.assertIn("`/axon:execute TASK-1`", self.summary())
        task_state.cmd_pause(task_state.argparse.Namespace(repo=str(self.repo), task_id="TASK-1"))
        self.assertIn("paused; step=ready", self.summary())
        self.assertIn("`/axon:task resume TASK-1`", self.summary())

    def test_summary_migrates_legacy_fields_and_preserves_human_content(self):
        task_state.cmd_create(self.args(title="Human context"))
        path = task_state.task_dir(self.repo, "TASK-1") / "summary.md"
        human = "Goal\n: Keep this goal.\n\nApproved decisions\n: Keep this decision.\n\n"
        tail = "## Investigation\n\nKeep this paragraph verbatim.\n\nCustom field\n: Keep this field.\n"
        path.write_text("# TASK-1 summary\n\n" + human +
                        "Status\n: obsolete status\n\nCompleted\n: obsolete completion\n\n"
                        "Remaining\n: obsolete work\n\nRisks\n: obsolete risks\n\n"
                        "Next command\n: `/obsolete`\n\nRequired files\n: `obsolete.md`\n\n" + tail,
                        encoding="utf-8")
        for _ in range(2):
            task_state.cmd_note(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", by="tester", message="Latest note"))
            rendered = self.summary()
            self.assertIn(human, rendered)
            self.assertIn(tail, rendered)
            self.assertNotIn("obsolete", rendered)
            self.assertEqual(rendered.count("<!-- axon:summary:start -->"), 1)
            if _ == 0:
                first = rendered
            else:
                self.assertEqual(rendered, first)

    def test_summary_migrates_markdown_headings_and_preserves_free_text(self):
        task_state.cmd_create(self.args(title="Markdown hand-off"))
        path = task_state.task_dir(self.repo, "TASK-1") / "summary.md"
        path.write_text("# Summary\n\nFree introduction.\n\n## Goal\n\nHuman goal.\n\n"
                        "## Status\n\nobsolete status\n\n## Completed\n\nobsolete completion\n\n"
                        "## Approved decisions\n\nHuman decision.\n\n## Required files\n\nobsolete.md\n\n"
                        "## Notes\n\nHuman ending.\n", encoding="utf-8")
        task_state.cmd_note(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", by="tester", message="A note"))
        rendered = self.summary()
        for preserved in ("Free introduction.", "## Goal\n\nHuman goal.",
                          "## Approved decisions\n\nHuman decision.", "## Notes\n\nHuman ending."):
            self.assertIn(preserved, rendered)
        self.assertNotIn("obsolete", rendered)

    def test_summary_legacy_definition_preserves_separated_indented_code(self):
        task_state.cmd_create(self.args(title="Indented example"))
        path = task_state.task_dir(self.repo, "TASK-1") / "summary.md"
        for indent in ("    ", "\t"):
            with self.subTest(indent=repr(indent)):
                example = (f"\n{indent}print('Keep this example.')\n"
                           f"{indent}Status\n{indent}: Keep this example field.\n"
                           f"{indent}## Completed\n{indent}Keep this example heading.\n"
                           f"{indent}print('Keep this too.')\n\nHuman ending.\n")
                path.write_text("# Summary\n\nStatus\n: obsolete status\n"
                                "  obsolete continuation\n" + example +
                                "\nCompleted\n: obsolete completion\n", encoding="utf-8")
                for iteration in range(2):
                    task_state.cmd_note(task_state.argparse.Namespace(
                        repo=str(self.repo), task_id="TASK-1", by="tester", message="A note"))
                    rendered = self.summary()
                    self.assertIn(example, rendered)
                    self.assertNotIn("obsolete", rendered)
                    self.assertEqual(rendered.count(task_state.SUMMARY_START), 1)
                    if iteration == 0:
                        first = rendered
                    else:
                        self.assertEqual(rendered, first)

    def test_summary_preserves_fenced_marker_examples_and_refreshes_real_block(self):
        task_state.cmd_create(self.args(title="Fenced examples"))
        path = task_state.task_dir(self.repo, "TASK-1") / "summary.md"
        owned = self.summary()
        for opening, inner, closing in (
                ("```markdown", "", "```"),
                ("~~~markdown", "", "~~~"),
                ("````markdown", "```\n~~~\n", "`````"),
                ("   ~~~~markdown", "~~~\n```\n", "   ~~~~~")):
            with self.subTest(opening=opening):
                example = ("## Human example\n\n" + opening + "\n" + inner +
                           task_state.SUMMARY_START + "\nStatus\n: example status\n" +
                           task_state.SUMMARY_END + "\n" + closing + "\n\n")
                path.write_text(example + owned + "\n" + example, encoding="utf-8")
                for iteration in range(2):
                    task_state.cmd_note(task_state.argparse.Namespace(
                        repo=str(self.repo), task_id="TASK-1", by="tester", message="Latest note"))
                    rendered = self.summary()
                    self.assertTrue(rendered.startswith(example), rendered)
                    self.assertTrue(rendered.endswith("\n" + example), rendered)
                    self.assertEqual(rendered.count(": Latest note\n"), 1)
                    self.assertEqual(rendered.count(task_state.SUMMARY_START), 3)
                    if iteration == 0:
                        first = rendered
                    else:
                        self.assertEqual(rendered, first)

    def test_summary_legacy_migration_preserves_fenced_marker_example(self):
        task_state.cmd_create(self.args(title="Legacy fenced example"))
        path = task_state.task_dir(self.repo, "TASK-1") / "summary.md"
        example = ("```markdown\n" + task_state.SUMMARY_START +
                   "\nStatus\n: example status\n" + task_state.SUMMARY_END + "\n```\n\n")
        path.write_text("# Summary\n\n" + example + "Status\n: obsolete status\n", encoding="utf-8")
        for iteration in range(2):
            task_state.cmd_note(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", by="tester", message="A note"))
            rendered = self.summary()
            self.assertIn(example, rendered)
            self.assertNotIn("obsolete", rendered)
            self.assertEqual(rendered.count(task_state.SUMMARY_START), 2)
            if iteration == 0:
                first = rendered
            else:
                self.assertEqual(rendered, first)

    def test_summary_notes_and_task_links_refresh_directly(self):
        task_state.cmd_create(self.args(title="Linked hand-off"))
        for message in ("Old note", "Latest note with details"):
            task_state.cmd_note(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", by="tester", message=message))
        self.assertIn("Latest note with details", self.summary())
        self.assertNotIn("Old note", self.summary())
        with tempfile.TemporaryDirectory() as peer:
            task_state.cmd_init(task_state.argparse.Namespace(repo=peer))
            task_state.links.add_peer(self.repo, role="backend", path=peer, name="Backend")
            task_state.cmd_update(self.update_args("TASK-1", link_to=f"{peer}|TASK-9|downstream"))
            self.assertIn("TASK-9", self.summary())
            self.assertIn("downstream", self.summary())
            self.assertIn("backend", self.summary())
            self.assertNotIn(str(self.repo), self.summary())
            self.assertNotIn(peer, self.summary())
            task_state.cmd_update(self.update_args("TASK-1", unlink=f"{peer}|TASK-9"))
            self.assertNotIn("TASK-9", self.summary())

    def test_summary_findings_refresh_on_save_and_status_change(self):
        task_state.cmd_create(self.args(title="Review hand-off"))
        path = self.repo / "findings.json"
        path.write_text(json.dumps([{"id": "F1", "summary": "Missing null check", "status": "open"}]),
                        encoding="utf-8")
        task_state.cmd_review(self._review_args("TASK-1", findings_file=str(path)))
        self.assertIn("Open finding F1: Missing null check", self.summary())
        path.write_text(json.dumps([{"id": "F1", "summary": "Missing null check", "status": "fixed"}]),
                        encoding="utf-8")
        task_state.cmd_review(self._review_args("TASK-1", findings_file=str(path)))
        self.assertNotIn("Open finding F1", self.summary())

    def test_summary_checkpoint_refresh_keeps_summary_artifact_current(self):
        task_state.cmd_create(self.args(title="Checkpoint hand-off"))
        relative = ".planning/tasks/TASK-1/summary.md"
        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task="TASK-1", kind="peer_link", artifacts=relative,
            pending_decision=json.dumps({"kind": "peer_link", "choices": ["none"]})))
        self.assertIn("Checkpoint: peer_link", self.summary())
        self.assertIn("Pending decision: peer_link", self.summary())
        task = self.state()["tasks"][0]
        self.assertEqual(task["checkpoints"][-1]["artifacts"][relative],
                         task_state._file_sha256(self.repo / relative))
        task_state.cmd_checkpoint(task_state.argparse.Namespace(
            repo=str(self.repo), task="TASK-1", action_verb="resolve",
            checkpoint=task["pendingDecision"]["checkpointId"], decision="selected", action="none", note=None))
        self.assertNotIn("Pending decision: peer_link", self.summary())

    def test_summary_missing_review_evidence_remains_unfinished(self):
        task_state.cmd_create(self.args(title="Unverified hand-off"))
        self.transition("TASK-1", "review", force=True)
        fields = task_state._history_summary(task_state.task_dir(self.repo, "TASK-1") / "summary.md")
        self.assertIn("Record review evidence", fields["remaining"])
        self.assertIn("Record verify evidence", fields["remaining"])
        self.assertNotIn("PASS", fields["completed"])

    def test_summary_note_can_quote_an_engine_marker(self):
        task_state.cmd_create(self.args(title="Quoted marker"))
        path = task_state.task_dir(self.repo, "TASK-1") / "summary.md"
        path.write_text(self.summary() + "\n## Human ending\n\nKeep this ending.\n", encoding="utf-8")
        task_state.cmd_note(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", by="tester",
            message="Discuss <!-- axon:summary:end --> in the template."))
        task_state.cmd_note(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", by="tester", message="Latest note"))
        rendered = self.summary()
        self.assertEqual(rendered.count("<!-- axon:summary:end -->"), 1)
        self.assertNotIn("in the template.", rendered)
        self.assertIn("## Human ending\n\nKeep this ending.\n", rendered)

    def test_summary_orphan_start_marker_keeps_human_content(self):
        start = task_state.SUMMARY_START
        text = f"# T\n\nmy note\n{start}\nhalf\n\nHuman keep me\n"
        prefix, suffix = task_state._summary_preserved_content(text)
        once = prefix + f"{start}\nBLOCK\n{task_state.SUMMARY_END}" + suffix
        prefix, suffix = task_state._summary_preserved_content(once)
        twice = prefix + f"{start}\nBLOCK\n{task_state.SUMMARY_END}" + suffix
        self.assertIn("Human keep me", twice)
        self.assertEqual(twice.count(start), 1)

    def test_summary_refresh_failure_does_not_block_mutation(self):
        task_state.cmd_create(self.args(title="Refresh failure"))
        with mock.patch.object(task_state, "refresh_task_summary",
                               side_effect=RuntimeError("boom")):
            task_state.cmd_note(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", by="tester", message="still saved"))
        events = (task_state.task_dir(self.repo, "TASK-1") / "events.jsonl").read_text(
            encoding="utf-8")
        self.assertIn("still saved", events)

    def test_summary_replaces_balanced_fenced_code_note(self):
        task_state.cmd_create(self.args(title="Code note"))
        task_state.cmd_note(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", by="tester",
            message="```python\nprint('Old code note')\n```"))
        self.assertIn("print('Old code note')", self.summary())
        for _ in range(2):
            task_state.cmd_note(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", by="tester",
                message="Replacement note"))
            rendered = self.summary()
            self.assertEqual(rendered.count(task_state.SUMMARY_START), 1)
            self.assertEqual(rendered.count(task_state.SUMMARY_END), 1)
            self.assertEqual(rendered.count("Latest note\n"), 1)
            self.assertIn(": Replacement note\n", rendered)
            self.assertNotIn("Old code note", rendered)
            self.assertNotIn("```", rendered)

    def test_summary_cross_drive_peer_link_finishes_mutation(self):
        task_state.cmd_create(self.args(title="Cross-drive peer"))
        with tempfile.TemporaryDirectory() as peer:
            task_state.cmd_init(task_state.argparse.Namespace(repo=peer))
            task_state.links.add_peer(self.repo, role="backend", path=peer, name="Backend")
            peer_root = str(pathlib.Path(peer).resolve())
            original_relpath = os.path.relpath

            def cross_drive_relpath(path, start=None):
                if str(path) == peer_root:
                    raise ValueError("path is on mount 'D:', start on mount 'C:'")
                return original_relpath(path, start)

            with mock.patch.object(task_state.os.path, "relpath", side_effect=cross_drive_relpath), \
                    mock.patch.object(task_state, "planning_sync", wraps=task_state.planning_sync) as sync:
                task_state.cmd_update(self.update_args("TASK-1", link_to=f"{peer}|TASK-9|downstream"))
                self.assertEqual(sync.call_args.args[1:3], ("task_updated", "TASK-1"))
                self.assertEqual(self.state()["tasks"][0]["links"][0]["taskId"], "TASK-9")
                rendered = self.summary()
                self.assertIn("`peer` · TASK-9 (downstream, backend)", rendered)
                self.assertNotIn(peer_root, rendered)
                self.assertNotIn(str(self.repo), rendered)
                task_state.cmd_note(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id="TASK-1", by="tester", message="Current note"))
                first = self.summary()
                task_state.cmd_note(task_state.argparse.Namespace(
                    repo=str(self.repo), task_id="TASK-1", by="tester", message="Current note"))
                self.assertEqual(self.summary(), first)
                self.assertEqual(sync.call_args.args[1:3], ("task note", "TASK-1"))

    def test_summary_cli_uses_alternate_repo_from_unrelated_cwd(self):
        task_state.cmd_create(self.args(title="Alternate repository"))
        result = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(self.repo),
                                 "note", "TASK-1", "Cross-repository note", "--by", "tester"],
                                cwd=str(pathlib.Path(__file__).resolve().parent),
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Cross-repository note", self.summary())
        self.assertNotIn(str(self.repo), self.summary())

    def test_lifecycle_view_projects_canonical_state(self):
        task_state.cmd_create(self.args(title="Canonical"))
        state = self.state()
        state["tasks"][0]["step"] = "ready"
        self.write_state(state)

        task = task_state.load_state(self.repo)["tasks"][0]
        view = task_state.lifecycle_view(task, active_task_id="TASK-1")

        self.assertEqual(view["status"], "active")
        self.assertEqual(view["step"], "ready")
        self.assertEqual(view["nextCommand"], "/axon:execute TASK-1")
        self.assertTrue(view["active"])

    def test_lifecycle_view_terminal_and_interrupted_status_precedence(self):
        task_state.cmd_create(self.args(title="Canonical"))
        cases = [
            ("paused", "ready", "/axon:task resume TASK-1"),
            ("blocked", "ready", "/axon:task show TASK-1"),
            ("failed", "ready", "/axon:task show TASK-1"),
            ("cancelled", "ready", "—"),
            ("completed", "ship", "—"),
        ]
        for status, step, expected_command in cases:
            with self.subTest(status=status):
                state = self.state()
                state["tasks"][0]["status"] = status
                state["tasks"][0]["step"] = step
                self.write_state(state)

                task = task_state.load_state(self.repo)["tasks"][0]
                view = task_state.lifecycle_view(task, active_task_id="TASK-1")

                self.assertEqual(view["status"], status)
                self.assertEqual(view["step"], step)
                self.assertEqual(view["nextCommand"], expected_command)

    def test_ship_stale_review_evidence_routes_to_ship_not_review(self):
        task_state.cmd_create(self.args(title="Stale ship"))
        state = self.state()
        state["tasks"][0]["step"] = "ship"
        self.write_state(state)
        task = task_state.load_state(self.repo)["tasks"][0]
        liveness = {"waitingOn": "stale-evidence",
                    "detail": {"stale": ["review"]},
                    "visibility": "observed"}

        command = task_state.next_command(task, liveness)

        self.assertEqual(command, "/axon:ship TASK-1")
        self.assertNotEqual(command, "/axon:review TASK-1")

    def test_create_and_transition(self):
        task_state.cmd_create(self.args(title="Export PDF"))
        self.assertEqual(self.state()["activeTaskId"], "TASK-1")
        self.approve("TASK-1", "scope")
        self.transition("TASK-1", "discuss")
        task_dir = self.repo / ".planning/tasks/TASK-1"
        (task_dir / "spec.md").write_text("# Approved spec\n")
        self.approve("TASK-1", "design", "spec")
        self.transition("TASK-1", "plan")
        (task_dir / "plan.md").write_text("# Approved plan\n")
        self.plan_review_pass("TASK-1")
        self.approve("TASK-1", "plan")
        self.transition("TASK-1", "ready")
        self.approve("TASK-1", "beforeExecute")
        self.acquire("TASK-1")
        self.transition("TASK-1", "executing")
        self.transition("TASK-1", "review")
        make_shippable(self.repo, "TASK-1")
        self.transition("TASK-1", "ship")
        task_state.cmd_ship(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1",
            outcome="merge-local", pr_ref=None))
        task = self.state()["tasks"][0]
        self.assertEqual((task["status"], task["step"], task["result"]),
                         ("completed", "done", "merged"))

    LIFECYCLE_FIELDS = ("status", "step", "nextCommand", "waitingOn", "visibility")

    def _assert_lifecycle_agrees(self, task_id):
        state = self.state()
        task = task_state.task_map(state)[task_id]
        active_id = state.get("activeTaskId")
        # Probe the baseline the same way the real surfaces do. Liveness can
        # legitimately route `nextCommand` away from the plain step command, so an
        # unprobed baseline would assert that the derived layer has no effect
        # rather than that the surfaces agree with each other.
        liveness = task_state.task_liveness(self.repo, task)
        view = task_state.lifecycle_view(task, active_id, liveness)

        preflight = task_state.preflight_data(self.repo, task_id)
        report = task_state.report_data(self.repo, include_all=True)
        row = next(r for r in report["tasks"] if r["id"] == task_id)
        for name, surface in (("preflight", preflight["requestedTask"]),
                              ("report", row)):
            for field in self.LIFECYCLE_FIELDS:
                self.assertEqual(surface[field], view[field],
                                 f"{name} disagrees on {field}")

    def test_lifecycle_matrix_agrees_across_read_surfaces(self):
        task_state.cmd_create(self.args(title="Matrix"))
        self._assert_lifecycle_agrees("TASK-1")
        self.approve("TASK-1", "scope")
        self.transition("TASK-1", "discuss")
        self._assert_lifecycle_agrees("TASK-1")
        task_dir = self.repo / ".planning/tasks/TASK-1"
        (task_dir / "spec.md").write_text("# Approved spec\n")
        self.approve("TASK-1", "design", "spec")
        self.transition("TASK-1", "plan")
        self._assert_lifecycle_agrees("TASK-1")
        (task_dir / "plan.md").write_text("# Approved plan\n")
        self.plan_review_pass("TASK-1")
        self.approve("TASK-1", "plan")
        self.transition("TASK-1", "ready")
        self._assert_lifecycle_agrees("TASK-1")
        self.approve("TASK-1", "beforeExecute")
        self.acquire("TASK-1")
        self.transition("TASK-1", "executing")
        self._assert_lifecycle_agrees("TASK-1")
        self.transition("TASK-1", "review")
        self._assert_lifecycle_agrees("TASK-1")
        make_shippable(self.repo, "TASK-1")
        self.transition("TASK-1", "ship")
        self._assert_lifecycle_agrees("TASK-1")
        task_state.cmd_ship(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1",
            outcome="merge-local", pr_ref=None))
        self._assert_lifecycle_agrees("TASK-1")

    def test_lifecycle_matrix_pause_block_fail_cancel(self):
        task_state.cmd_create(self.args(title="Pause", preset="fast-track"))
        self.approve("TASK-1", "scope")
        task_state.cmd_pause(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1"))
        self._assert_lifecycle_agrees("TASK-1")
        task_state.cmd_resume(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", force=True, context=None))
        self._assert_lifecycle_agrees("TASK-1")
        task_state.cmd_block(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="blocked"))
        self._assert_lifecycle_agrees("TASK-1")
        task_state.cmd_resume(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", force=True, context=None))
        self._assert_lifecycle_agrees("TASK-1")
        task_state.cmd_fail(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="failed", blocked=False))
        self._assert_lifecycle_agrees("TASK-1")
        task_state.cmd_resume(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", force=True, context=None))
        self._assert_lifecycle_agrees("TASK-1")
        task_state.cmd_cancel(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="done"))
        self._assert_lifecycle_agrees("TASK-1")

    def test_focus_contexts_default_to_empty_and_legacy_state_validates(self):
        task_state.cmd_create(self.args(title="One"))
        state = self.state()
        self.assertEqual(state.get("focusContexts"), {})

        state.pop("focusContexts", None)
        self.write_state(state)

        reloaded = task_state.load_state(self.repo)
        task_state.validate_state(self.repo, reloaded)
        self.assertEqual(task_state.focus_contexts(reloaded), {})

    def test_resolve_prefers_explicit_then_context_then_global_active(self):
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Section", preset="fast-track"))
        section_id = self.state()["activeTaskId"]

        state = self.state()
        state["activeTaskId"] = global_id
        state["focusContexts"] = {"left-pane": section_id}
        self.write_state(state)

        by_context = task_state.resolve_data(
            self.repo, None, "active", {"ready"}, context_id="left-pane")
        self.assertEqual(by_context["resolution"], "context")
        self.assertEqual(by_context["taskId"], section_id)

        explicit = task_state.resolve_data(
            self.repo, global_id, "active", {"ready"}, context_id="left-pane")
        self.assertEqual(explicit["resolution"], "explicit")
        self.assertEqual(explicit["taskId"], global_id)

        fallback = task_state.resolve_data(
            self.repo, None, "active", {"ready"}, context_id="missing-pane")
        self.assertEqual(fallback["resolution"], "active")
        self.assertEqual(fallback["taskId"], global_id)

    def test_preflight_reports_focus_context_and_focused_task(self):
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Pane", preset="fast-track"))
        pane_id = self.state()["activeTaskId"]
        state = self.state()
        state["activeTaskId"] = global_id
        state["focusContexts"] = {"pane": pane_id}
        self.write_state(state)

        result = task_state.preflight_data(
            self.repo, status="active", steps={"ready"}, context_id="pane")
        self.assertEqual(result["focusContext"], "pane")
        self.assertEqual(result["focusedTask"]["id"], pane_id)
        self.assertEqual(result["globalActiveTask"]["id"], global_id)

    def test_preflight_distinguishes_requested_focused_global_and_candidates(self):
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Pane", preset="fast-track"))
        pane_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Requested", preset="fast-track"))
        requested_id = self.state()["activeTaskId"]

        state = self.state()
        state["activeTaskId"] = global_id
        state["focusContexts"] = {"pane": pane_id}
        self.write_state(state)

        result = task_state.preflight_data(
            self.repo,
            task_id=requested_id,
            status="active",
            steps={"ready"},
            context_id="pane",
        )

        self.assertEqual(result["resolution"], "explicit")
        self.assertEqual(result["requestedTask"]["id"], requested_id)
        self.assertEqual(result["focusedTask"]["id"], pane_id)
        self.assertEqual(result["globalActiveTask"]["id"], global_id)
        self.assertEqual([task["id"] for task in result["candidates"]], [requested_id])

    def test_preflight_active_task_alias_matches_global_focus_only(self):
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Requested", preset="fast-track"))
        requested_id = self.state()["activeTaskId"]

        state = self.state()
        state["activeTaskId"] = global_id
        self.write_state(state)

        result = task_state.preflight_data(
            self.repo,
            task_id=requested_id,
            status="active",
            steps={"ready"},
        )

        self.assertEqual(result["requestedTask"]["id"], requested_id)
        self.assertEqual(result["globalActiveTask"]["id"], global_id)
        self.assertEqual(result["activeTask"]["id"], global_id)

    def test_create_with_context_sets_context_focus_without_stealing_global(self):
        task_state.cmd_create(self.args(title="Global"))
        global_id = self.state()["activeTaskId"]

        args = self.args(title="Pane Task")
        args.context = "pane-a"
        task_state.cmd_create(args)

        state = self.state()
        self.assertEqual(state["activeTaskId"], global_id)
        self.assertEqual(state["focusContexts"]["pane-a"], "TASK-2")

    def test_select_with_context_does_not_change_global_active(self):
        task_state.cmd_create(self.args(title="One"))
        one = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Two"))
        state = self.state()
        state["activeTaskId"] = one
        self.write_state(state)

        task_state.cmd_select(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-2", context="right-pane"))

        state = self.state()
        self.assertEqual(state["activeTaskId"], one)
        self.assertEqual(state["focusContexts"]["right-pane"], "TASK-2")

    def test_focus_context_pointing_to_missing_task_is_dropped_not_fatal(self):
        """Doi tu bat bien cung sang degrade — ly do o
        `test_a_focus_entry_pointing_nowhere_degrades_instead_of_bricking`.

        O day chi ghim hai nua cua cung mot quyet dinh: view dinh tuyen bo entry do,
        va `validate_state` khong nem.
        """
        task_state.cmd_create(self.args(title="One"))
        state = self.state()
        state["focusContexts"] = {"pane": "TASK-404"}
        self.assertEqual(task_state.focus_contexts(state), {})
        task_state.validate_state(self.repo, state)

    def test_cancel_clears_matching_focus_context(self):
        task_state.cmd_create(self.args(title="Done", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"pane": "TASK-1"}
        self.write_state(state)

        task_state.cmd_cancel(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="done"))

        self.assertEqual(self.state().get("focusContexts"), {})

    def test_doctor_fix_clears_missing_and_terminal_focus_contexts(self):
        task_state.cmd_create(self.args(title="Done", preset="fast-track"))
        task_state.cmd_cancel(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="done"))
        state = self.state()
        state["focusContexts"] = {"done-pane": "TASK-1", "missing-pane": "TASK-404"}
        self.write_state(state)

        task_state.cmd_doctor(task_state.argparse.Namespace(
            repo=str(self.repo), fix=True, network=False))

        self.assertEqual(self.state().get("focusContexts"), {})
        task_state.validate_state(self.repo, self.state())

    def test_two_sessions_on_one_checkout_keep_independent_focus(self):
        """The whole point of the feature: same repo, two sessions, no stealing."""
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Left", preset="fast-track"))
        left_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Right", preset="fast-track"))
        right_id = self.state()["activeTaskId"]

        state = self.state()
        state["activeTaskId"] = global_id
        state["focusContexts"] = {"claude:aaa111": left_id, "claude:bbb222": right_id}
        self.write_state(state)

        left = task_state.resolve_data(
            self.repo, None, "active", {"ready"}, context_id="claude:aaa111")
        right = task_state.resolve_data(
            self.repo, None, "active", {"ready"}, context_id="claude:bbb222")
        self.assertEqual(left["taskId"], left_id)
        self.assertEqual(right["taskId"], right_id)

        # One session re-focusing must not disturb the other, nor the legacy global.
        task_state.cmd_select(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=right_id, context="claude:aaa111"))

        state = self.state()
        self.assertEqual(state["activeTaskId"], global_id)
        self.assertEqual(state["focusContexts"]["claude:aaa111"], right_id)
        self.assertEqual(state["focusContexts"]["claude:bbb222"], right_id)
        no_context = task_state.resolve_data(
            self.repo, None, "active", {"ready"})
        self.assertEqual(no_context["taskId"], global_id)

    def test_create_with_context_leaves_other_sessions_focus_alone(self):
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Other", preset="fast-track"))
        other_id = self.state()["activeTaskId"]
        state = self.state()
        state["activeTaskId"] = global_id
        state["focusContexts"] = {"claude:other": other_id}
        self.write_state(state)

        args = self.args(title="Mine", preset="fast-track")
        args.context = "claude:mine"
        task_state.cmd_create(args)

        state = self.state()
        self.assertEqual(state["activeTaskId"], global_id)
        self.assertEqual(state["focusContexts"]["claude:other"], other_id)
        self.assertEqual(state["focusContexts"]["claude:mine"], "TASK-3")

    def test_routing_ignores_malformed_focus_context_from_synced_state(self):
        """Focus keys off disk are untrusted, whatever version wrote them."""
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Pane", preset="fast-track"))
        pane_id = self.state()["activeTaskId"]

        state = self.state()
        state["activeTaskId"] = global_id
        state["focusContexts"] = {"chat text with spaces": pane_id}
        self.write_state(state)

        reloaded = task_state.load_state(self.repo)
        self.assertEqual(task_state.focus_contexts(reloaded), {})

        result = task_state.preflight_data(
            self.repo, status="active", steps={"ready"})
        self.assertEqual(result["globalActiveTask"]["id"], global_id)
        self.assertIsNone(result["focusedTask"])

    def test_unroutable_focus_context_never_blocks_a_write(self):
        """`validate_state` runs inside every save; failing here bricks the CLI.

        An older AXON version left a key in `runtime/focus.json` — or a repo
        upgraded from before focus moved out of `state.json` carries one. If an
        entry this version cannot route on were an integrity *error*, every mutating
        verb here would refuse until someone guessed `doctor --fix`.
        """
        task_state.cmd_create(self.args(title="One", preset="fast-track"))
        task_state.cmd_create(self.args(title="Two", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"chat text with spaces": "TASK-1"}
        self.write_state(state)

        task_state.validate_state(self.repo, task_state.load_state(self.repo))
        # A plain no-context mutation must still go through.
        task_state.cmd_select(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-2", context=None))
        self.assertEqual(self.state()["activeTaskId"], "TASK-2")

    def test_writing_one_sessions_focus_preserves_entries_it_cannot_route(self):
        """Otherwise one session's `select` quietly destroys another's focus."""
        task_state.cmd_create(self.args(title="One", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"chat text with spaces": "TASK-1"}
        self.write_state(state)

        task_state.cmd_select(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", context="claude:abcdef0123456789"))

        contexts = self.state()["focusContexts"]
        self.assertEqual(contexts["claude:abcdef0123456789"], "TASK-1")
        self.assertIn("chat text with spaces", contexts)

    def test_clearing_a_tasks_focus_preserves_unrelated_unroutable_entries(self):
        task_state.cmd_create(self.args(title="One", preset="fast-track"))
        task_state.cmd_create(self.args(title="Two", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"chat text with spaces": "TASK-2",
                                  "claude:abcdef0123456789": "TASK-1"}
        self.write_state(state)

        task_state.cmd_cancel(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="done"))

        contexts = self.state()["focusContexts"]
        self.assertNotIn("claude:abcdef0123456789", contexts)
        self.assertEqual(contexts["chat text with spaces"], "TASK-2")

    def test_doctor_reports_unroutable_focus_context_as_a_warning(self):
        task_state.cmd_create(self.args(title="One", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"chat text with spaces": "TASK-1"}
        self.write_state(state)

        report = task_state.doctor_data(self.repo)
        issue = next(i for i in report["issues"]
                     if i["code"] == "unroutable_focus_context")
        self.assertEqual(issue["severity"], "warning")
        self.assertIn("doctor --fix", issue["message"])
        # A warning, so the repo is not declared broken over it.
        self.assertNotIn("invalid_state", [i["code"] for i in report["issues"]])

    def test_a_focus_entry_pointing_nowhere_degrades_instead_of_bricking(self):
        """Focus la routing, khong phai integrity.

        Focus nam o `runtime/focus.json` (cua may nay) con `state.json` thi duoc
        pull ve: peer archive mot task la du de entry nay tro vao khoang khong.
        Neu do la loi integrity thi `validate_state` — chay ben trong MOI
        `save_state` — giet moi lenh ghi tren may nay.
        """
        task_state.cmd_create(self.args(title="One", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"claude:abcdef0123456789": "TASK-404"}
        self.write_state(state)

        # 1. Khong chan lenh ghi.
        task_state.validate_state(self.repo, task_state.load_state(self.repo))
        task_state.cmd_select(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", context=None))
        self.assertEqual(self.state()["activeTaskId"], "TASK-1")

        # 2. Khong dinh tuyen tiep: context do roi ve global fallback.
        resolved = task_state.resolve_data(
            self.repo, None, "active", set(), context_id="claude:abcdef0123456789")
        self.assertEqual(resolved["taskId"], "TASK-1")

        # 3. Doctor bao dung benh (key dung khuon, task khong o day), va `--fix`
        #    don, co in ra da don.
        report = task_state.doctor_data(self.repo)
        codes = [i["code"] for i in report["issues"]]
        issue = next(i for i in report["issues"]
                     if i["code"] == "foreign_focus_context")
        self.assertEqual(issue["severity"], "warning")
        self.assertNotIn("unroutable_focus_context", codes)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            task_state.cmd_doctor(task_state.argparse.Namespace(
                repo=str(self.repo), fix=True, network=False))
        self.assertIn("claude:abcdef0123456789", err.getvalue())
        self.assertEqual(self.state().get("focusContexts"), {})

    def test_focus_on_a_task_a_peer_finished_fails_loudly_not_silently(self):
        """Entry tro task TERMINAL van duoc dinh tuyen — co y.

        Bo qua no thi lenh roi ve con tro global, tuc task cua PHIEN KHAC, va tra
        exit 0. Do la dung hinh dang "mot phien bi keo sang task cua phien khac ma
        khong go gi" ma task nay sinh ra de diet, chi doi huong.
        """
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        # Peer hoan thanh TASK-2 roi push; may nay pull ve, focus van tro vao no.
        state["tasks"][1]["status"] = "completed"
        state["tasks"][1]["step"] = "done"
        state["tasks"][1]["result"] = "merged"
        state["focusContexts"] = {"pane": "TASK-2"}
        self.write_state(state)

        reloaded = task_state.load_state(self.repo)
        self.assertEqual(task_state.get_focus_task_id(reloaded, "pane"), "TASK-2")
        with self.assertRaises(SystemExit):
            task_state.cmd_continue(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=None, resume=False, force=False,
                context="pane"))

        # Cung mot state, route khac phai tra loi GIONG NHAU. `resolve`/`preflight`
        # la duong agent dung nhieu nhat; roi ve global o day la day phien sang task
        # cua phien khac, exit 0, khong mot dong canh bao.
        resolved = task_state.resolve_data(
            self.repo, None, "active", {"ready"}, context_id="pane")
        self.assertEqual(resolved["resolution"], "incompatible")
        self.assertEqual(resolved["taskId"], "TASK-2")
        pre = task_state.preflight_data(
            self.repo, status="active", steps={"ready"}, context_id="pane")
        self.assertEqual(pre["taskId"], "TASK-2")

        # Doctor goi dung benh: task nay CO trong index, chi la da dong.
        report = task_state.doctor_data(self.repo)
        codes = [i["code"] for i in report["issues"]]
        self.assertIn("terminal_focus_context", codes)
        self.assertNotIn("foreign_focus_context", codes)

    def test_both_renderers_say_the_focused_task_is_closed(self):
        """`list` va `report` la hai ban ve cua mot su that — dung de lech.

        Bang mac dinh an task terminal, nen in tron mot id la chi vao dong ma
        nguoi doc khong tim thay. Va `report` khong duoc noi khac `list`.
        """
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["tasks"][1]["status"] = "cancelled"
        state["tasks"][1]["result"] = "cancelled"
        state["focusContexts"] = {"pane": "TASK-2"}
        self.write_state(state)

        for renderer in ("list", "report"):
            with self.subTest(renderer=renderer):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    if renderer == "list":
                        task_state.cmd_list(task_state.argparse.Namespace(
                            repo=str(self.repo), ready=False, open=False, all=False,
                            archived=False, status=None, owner=None, json=False,
                            context="pane"))
                    else:
                        task_state.cmd_report(task_state.argparse.Namespace(
                            repo=str(self.repo), all=False, health=False, json=False,
                            context="pane"))
                self.assertIn("TASK-2 (cancelled)", out.getvalue())

    def test_transition_to_a_terminal_status_keeps_the_focus_reference(self):
        """Chieu con lai cua hop dong "engine don tham chieu".

        Ba doc khai `cancel`/`archive`/`ship`/`transition --to done` MOI don tham
        chieu, va `transition --status cancelled` thi KHONG. Test hop dong o
        `test_contract_misc` doc dieu kien tu source bang `assertIn`, nen no bat duoc
        chieu HEP di ma khong bat duoc chieu RONG ra: them `or args.status == …` vao
        dieu kien la ba cau van kia thanh noi doi, suite van xanh. Ghim bang HANH VI.
        """
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"pane": "TASK-1"}
        self.write_state(state)

        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", to="executing",
            status="cancelled", result="cancelled", force=True))

        # Tham chieu con nguyen: lenh khong kem ID se bao loi on ao thay vi lang le
        # day phien nay sang task cua phien khac.
        self.assertEqual(self.state()["focusContexts"].get("pane"), "TASK-1")
        report = task_state.doctor_data(self.repo)
        self.assertIn("terminal_focus_context",
                      [issue["code"] for issue in report["issues"]])

    def test_all_three_json_payloads_carry_the_same_focus_keys(self):
        """`list`/`report`/`status --all` duoc khai la MOT HO ba payload.

        Mot cai lang le thieu key la vi pham hop dong — va truoc test nay, xoa
        `focusedTaskStatus` khoi `cmd_list` khong lam do bat cu thu gi.
        """
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["tasks"][1]["status"] = "cancelled"
        state["tasks"][1]["result"] = "cancelled"
        state["focusContexts"] = {"pane": "TASK-2"}
        self.write_state(state)

        payloads = {}
        for name in ("list", "report", "status"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                if name == "list":
                    task_state.cmd_list(task_state.argparse.Namespace(
                        repo=str(self.repo), ready=False, open=False, all=False,
                        archived=False, status=None, owner=None, json=True,
                        context="pane"))
                elif name == "report":
                    task_state.cmd_report(task_state.argparse.Namespace(
                        repo=str(self.repo), all=False, health=False, json=True,
                        context="pane"))
                else:
                    task_state.cmd_status(task_state.argparse.Namespace(
                        repo=str(self.repo), task_id=None, all=True, json=True,
                        context="pane"))
            payloads[name] = json.loads(out.getvalue())

        for name, payload in payloads.items():
            with self.subTest(payload=name):
                self.assertEqual(payload["focusedTaskId"], "TASK-2")
                self.assertEqual(payload["focusedTaskStatus"], "cancelled")
                self.assertEqual(payload["activeTaskId"], "TASK-1")

    def test_a_context_with_no_focus_of_its_own_still_falls_back_to_global(self):
        """Duong fallback la duong duoc ho tro — dung siet nham no."""
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["focusContexts"] = {}
        self.write_state(state)

        resolved = task_state.resolve_data(
            self.repo, None, "active", {"ready"}, context_id="claude:abcdef0123456789")
        self.assertEqual(resolved["resolution"], "active")
        self.assertEqual(resolved["taskId"], "TASK-1")

    def test_next_select_writes_this_sessions_focus_not_the_global_pointer(self):
        """`/axon:tasks` la duong so tay day agent di; no khong duoc cuop con tro chung."""
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["focusContexts"] = {}
        self.write_state(state)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_next(task_state.argparse.Namespace(
                repo=str(self.repo), select=True, context="claude:abcdef0123456789"))

        state = self.state()
        self.assertEqual(state["activeTaskId"], "TASK-1")
        self.assertIn("claude:abcdef0123456789", state["focusContexts"])

    def test_a_dangling_global_pointer_does_not_brick_mutating_verbs(self):
        """Bat doi xung se de lai dung cai brick do qua cua kia.

        `activeTaskId` cung nam trong `runtime/focus.json` cua may nay, nen peer
        archive mot task la du de no tro vao khoang khong. Neu `validate_state` nem
        o day thi `pause`/`block`/`update` chet het voi nguoi vua `git pull`.
        """
        task_state.cmd_create(self.args(title="One", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-9001"
        self.write_state(state)

        reloaded = task_state.load_state(self.repo)
        task_state.validate_state(self.repo, reloaded)
        self.assertIsNone(task_state.get_focus_task_id(reloaded, None))

        task_state.cmd_pause(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1"))
        self.assertEqual(self.state()["tasks"][0]["status"], "paused")

        report = task_state.doctor_data(self.repo)
        self.assertIn("foreign_focus_context",
                      [issue["code"] for issue in report["issues"]])

    def test_doctor_fix_never_echoes_a_malformed_focus_key(self):
        """Chinh cai chat text `focus_context_id_is_valid` chan khong duoc in ra."""
        task_state.cmd_create(self.args(title="One", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"secret chat text with spaces": "TASK-1"}
        self.write_state(state)

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            task_state.cmd_doctor(task_state.argparse.Namespace(
                repo=str(self.repo), fix=True, network=False))
        rendered = err.getvalue()
        self.assertIn("removed focus contexts no longer usable here", rendered)
        self.assertIn("fall back to the global pointer", rendered)
        self.assertNotIn("secret chat text", rendered)
        report = task_state.doctor_data(self.repo)
        self.assertNotIn("secret chat text", json.dumps(report))

    def test_list_marks_this_sessions_focus_not_the_frozen_global_pointer(self):
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["focusContexts"] = {"claude:abcdef0123456789": "TASK-2"}
        self.write_state(state)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_list(task_state.argparse.Namespace(
                repo=str(self.repo), ready=False, open=False, all=False,
                archived=False, status=None, owner=None, json=False,
                context="claude:abcdef0123456789"))
        rendered = out.getvalue()
        self.assertIn("Focused (this session): TASK-2", rendered)
        self.assertRegex(rendered, r"\*.?TASK-2")

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_list(task_state.argparse.Namespace(
                repo=str(self.repo), ready=False, open=False, all=False,
                archived=False, status=None, owner=None, json=False, context=None))
        self.assertIn("Active (global): TASK-1", out.getvalue())

    def test_session_brief_follows_the_supplied_context(self):
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["focusContexts"] = {"claude:abcdef0123456789": "TASK-2"}
        self.write_state(state)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_session_brief(task_state.argparse.Namespace(
                repo=str(self.repo), json=True, context="claude:abcdef0123456789"))
        self.assertEqual(json.loads(out.getvalue())["activeTask"]["id"], "TASK-2")

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_session_brief(task_state.argparse.Namespace(
                repo=str(self.repo), json=True, context=None))
        self.assertEqual(json.loads(out.getvalue())["activeTask"]["id"], "TASK-1")

    def test_doctor_fix_removes_malformed_focus_context_id(self):
        task_state.cmd_create(self.args(title="One", preset="fast-track"))
        state = self.state()
        state["focusContexts"] = {"chat text with spaces": "TASK-1",
                                  "claude:ok": "TASK-1"}
        self.write_state(state)

        task_state.cmd_doctor(task_state.argparse.Namespace(
            repo=str(self.repo), fix=True, network=False))

        self.assertEqual(self.state().get("focusContexts"), {"claude:ok": "TASK-1"})
        task_state.validate_state(self.repo, self.state())

    def test_continue_resume_with_context_does_not_steal_global_active(self):
        task_state.cmd_create(self.args(title="Global"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Pane", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = global_id
        state["tasks"][1]["status"] = "paused"
        state["focusContexts"] = {"pane": "TASK-2"}
        self.write_state(state)

        task_state.cmd_continue(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=None, resume=True, force=False,
            context="pane"))

        state = self.state()
        self.assertEqual(state["activeTaskId"], global_id)
        self.assertEqual(state["focusContexts"]["pane"], "TASK-2")
        self.assertEqual(state["tasks"][1]["status"], "active")

    def test_resume_with_context_does_not_steal_the_global_pointer(self):
        """`resume` truc tiep, khong qua `continue`.

        `cmd_resume` doc `args.context` tu dau; chung nao parser chua co co do thi
        no luon nhan None va MOI `resume` ghi de con tro global — phien khac dang
        khong co context bi keo sang task nay ma khong go gi.
        """
        task_state.cmd_create(self.args(title="Global"))
        global_id = self.state()["activeTaskId"]
        task_state.cmd_create(self.args(title="Pane", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = global_id
        state["tasks"][1]["status"] = "paused"
        state["focusContexts"] = {"pane": "TASK-2"}
        self.write_state(state)

        task_state.cmd_resume(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-2", force=False, context="pane"))

        state = self.state()
        self.assertEqual(state["activeTaskId"], global_id)
        self.assertEqual(state["focusContexts"]["pane"], "TASK-2")
        self.assertEqual(state["tasks"][1]["status"], "active")

    def test_report_follows_this_sessions_focus_not_the_global_pointer(self):
        """`report` la renderer thu hai cua cung su that — `list` da va, no thi chua."""
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["focusContexts"] = {"claude:abcdef0123456789": "TASK-2"}
        self.write_state(state)

        data = task_state.report_data(self.repo, context_id="claude:abcdef0123456789")
        self.assertEqual(data["focusedTaskId"], "TASK-2")
        marked = [row["id"] for row in data["tasks"] if row["active"]]
        self.assertEqual(marked, ["TASK-2"])

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_report(task_state.argparse.Namespace(
                repo=str(self.repo), all=False, health=False, json=False,
                context="claude:abcdef0123456789"))
        self.assertIn("Focused (this session): TASK-2", out.getvalue())

    def test_status_all_forwards_the_context_instead_of_swallowing_it(self):
        """`status --all` giao viec cho renderer report, phai giao ca context."""
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        task_state.cmd_create(self.args(title="Mine", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["focusContexts"] = {"claude:abcdef0123456789": "TASK-2"}
        self.write_state(state)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_status(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=None, all=True, json=True,
                context="claude:abcdef0123456789"))
        self.assertEqual(json.loads(out.getvalue())["focusedTaskId"], "TASK-2")

    def test_focus_label_does_not_claim_isolation_on_a_fallback(self):
        """Context chua co entry thi roi ve global — nhan phai noi dung the."""
        task_state.cmd_create(self.args(title="Global", preset="fast-track"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["focusContexts"] = {}
        self.write_state(state)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_list(task_state.argparse.Namespace(
                repo=str(self.repo), ready=False, open=False, all=False,
                archived=False, status=None, owner=None, json=False,
                context="claude:abcdef0123456789"))
        rendered = out.getvalue()
        self.assertIn("Active (global fallback): TASK-1", rendered)
        self.assertNotIn("Focused (this session)", rendered)

    def test_continue_explicit_task_updates_context_when_global_already_matches(self):
        task_state.cmd_create(self.args(title="Global"))
        task_state.cmd_create(self.args(title="Pane"))
        state = self.state()
        state["activeTaskId"] = "TASK-1"
        state["focusContexts"] = {"pane": "TASK-2"}
        self.write_state(state)

        task_state.cmd_continue(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", resume=False, force=False,
            context="pane"))

        state = self.state()
        self.assertEqual(state["activeTaskId"], "TASK-1")
        self.assertEqual(state["focusContexts"]["pane"], "TASK-1")

    def test_dispatch_preview_reports_dependency_worktree_and_file_scope_overlap(self):
        task_state.cmd_create(self.args(
            title="One", preset="fast-track", file_scope="src/**"))
        task_state.cmd_create(self.args(
            title="Two", preset="fast-track", file_scope="src/payments/**",
            depends_on="TASK-1"))

        preview = task_state.task_dispatch_preview(
            self.repo, ["TASK-1", "TASK-2"])

        self.assertEqual(preview["tasks"][0]["id"], "TASK-1")
        self.assertEqual(preview["tasks"][0]["worktree"], ".worktrees/TASK-1")
        self.assertEqual(preview["tasks"][1]["blockedBy"], ["TASK-1"])
        self.assertEqual(preview["conflicts"], [
            {"left": "TASK-1", "right": "TASK-2",
             "overlap": ["src/**∩src/payments/**"]}
        ])
        self.assertFalse(preview["sameWaveSafe"])

    def test_dispatch_preview_marks_missing_scope_and_worktree_as_risky(self):
        task_state.cmd_create(self.args(title="No scope", preset="fast-track"))
        state = self.state()
        state["tasks"][0]["workspace"]["worktree"] = ""
        self.write_state(state)

        preview = task_state.task_dispatch_preview(self.repo, ["TASK-1"])

        self.assertFalse(preview["sameWaveSafe"])
        self.assertIn(
            {"task": "TASK-1", "code": "missing_file_scope",
             "message": "fileScope is empty or too broad"},
            preview["risks"],
        )
        self.assertIn(
            {"task": "TASK-1", "code": "missing_worktree",
             "message": "task has no isolated worktree"},
            preview["risks"],
        )

    def test_history_json_aggregates_task_summary_events_and_completeness(self):
        task_state.cmd_create(self.args(title="History feature", owner="TMT"))
        task_dir = self.repo / ".planning/tasks/TASK-1"
        (task_dir / "summary.md").write_text(
            "# Summary\n\nGoal\n: Explain the task\n\nCompleted\n: Created\n\n"
            "Remaining\n: Implement\n", encoding="utf-8")
        self.approve("TASK-1", "scope")
        self.transition("TASK-1", "discuss")
        out = io.StringIO()
        before = (self.repo / ".planning/state.json").read_bytes()
        with contextlib.redirect_stdout(out):
            task_state.cmd_history(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", full=False, json=True))
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["task"]["id"], "TASK-1")
        self.assertEqual(payload["summary"]["goal"], "Explain the task")
        event_types = {item["eventType"] for item in payload["timeline"]}
        self.assertIn("task_created", event_types)
        self.assertIn("approval", event_types)
        self.assertIn("step_changed", event_types)
        self.assertIn("sources", payload["dataCompleteness"])
        self.assertEqual(before, (self.repo / ".planning/state.json").read_bytes())

    def test_history_full_keeps_utc_and_reports_malformed_optional_records(self):
        task_state.cmd_create(self.args(title="Legacy history"))
        task_dir = self.repo / ".planning/tasks/TASK-1"
        with (task_dir / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("{bad json}\n")
        (task_dir / "journal.md").write_text(
            "# TASK-1 journal\n\n"
            "## 2026-06-23T09:00:00Z · TASK-1 · /discuss · proposed\n"
            "- Scope: History\n\n", encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_history(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", full=True, json=True))
        payload = json.loads(out.getvalue())
        self.assertTrue(all("timestampLocal" in item for item in payload["timeline"]))
        self.assertTrue(any(item.get("timestampUtc") for item in payload["timeline"]))
        self.assertEqual(payload["dataCompleteness"]["invalidRecords"]["events"], 1)
        self.assertTrue(any(item["source"] == "journal" for item in payload["timeline"]))

    def test_history_human_default_is_concise_and_full_includes_details(self):
        task_state.cmd_create(self.args(title="Readable history"))
        concise = io.StringIO()
        with contextlib.redirect_stdout(concise):
            task_state.cmd_history(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", full=False, json=False))
        self.assertIn("TASK-1 · Readable history", concise.getvalue())
        self.assertIn("Timeline", concise.getvalue())
        full = io.StringIO()
        with contextlib.redirect_stdout(full):
            task_state.cmd_history(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", full=True, json=False))
        self.assertIn("UTC:", full.getvalue())

    def test_default_init_uses_current_workspace(self):
        state = self.state()
        self.assertEqual(task_state.control_root(self.repo), self.repo.resolve())
        self.assertIsNone(state["project"]["controlBranch"])

    def test_init_reports_workspace_state_location(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        data = json.loads(output.getvalue())
        self.assertEqual(data["workspace"], str(self.repo.resolve()))
        self.assertEqual(data["controlRoot"], str(self.repo.resolve()))
        self.assertEqual(data["planningRoot"], str(self.repo.resolve() / ".planning"))
        self.assertEqual(data["storageMode"], "workspace")

    def test_init_records_workspace_in_global_registry(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "workspace_registry", SCRIPT.parent / "workspace_registry.py")
        workspace_registry = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(workspace_registry)
        entries = workspace_registry.load_registry()
        matches = [e for e in entries if e["controlRoot"] == str(self.repo.resolve())]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["repoRoot"], str(self.repo.resolve()))
        self.assertIn("lastSeen", matches[0])

    def test_init_repairs_legacy_control_branch_metadata_in_workspace_mode(self):
        state = self.state()
        state["project"]["controlBranch"] = "tmt/control"
        self.write_state(state)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        repaired = self.state()
        self.assertIsNone(repaired["project"]["controlBranch"])

    def transition(self, task_id, step, force=False):
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, to=step,
            status=None, result=None, force=force))

    def update_args(self, task_id, **values):
        defaults = {
            "repo": str(self.repo), "task_id": task_id, "title": None, "type": None,
            "preset": None, "priority": None, "owner": None, "assignee": None,
            "approval_mode": None, "execution_mode": None, "test_strategy": None,
            "external_ref": None, "severity": None, "due_at": None,
            "depends_on": None, "file_scope": None, "labels": None,
            "link_to": None,
        }
        defaults.update(values)
        return task_state.argparse.Namespace(**defaults)

    def test_test_strategy_defaults_to_ask(self):
        task_state.cmd_create(self.args(title="Default strategy"))
        self.assertEqual(self.state()["tasks"][0]["testStrategy"], "ask")

    def test_test_strategy_create_override_and_update_persist(self):
        task_state.cmd_create(self.args(title="Override", test_strategy="auto"))
        self.assertEqual(self.state()["tasks"][0]["testStrategy"], "auto")
        task_state.cmd_update(self.update_args("TASK-1", test_strategy="manual"))
        # survives reload from disk
        self.assertEqual(self.state()["tasks"][0]["testStrategy"], "manual")

    def test_test_strategy_absent_validates_as_ask(self):
        # A task created before the field existed (no testStrategy key) must still validate.
        task_state.cmd_create(self.args(title="Legacy"))
        state = self.state()
        state["tasks"][0].pop("testStrategy", None)
        (self.repo / ".planning/state.json").write_text(json.dumps(state))
        task_state.cmd_validate(task_state.argparse.Namespace(repo=str(self.repo)))

    def test_new_task_record_has_empty_links(self):
        rec = task_state.new_task_record(
            "TASK-1", "t", "feature", "full", "normal", [], None, None, [],
            branch="alice/axon/TASK-1-t")
        self.assertEqual(rec["links"], [])

    def test_create_sets_origin_to_repo_control_root(self):
        task_state.cmd_create(self.args(title="Origin task"))
        state = self.state()
        self.assertEqual(state["tasks"][0]["origin"],
                         str(task_state.control_root(self.repo)))
        self.assertEqual(state["tasks"][0]["links"], [])

    def test_create_link_to_appends_back_ref(self):
        with tempfile.TemporaryDirectory() as peer_dir:
            peer = pathlib.Path(peer_dir)
            task_state.cmd_create(self.args(
                title="Linked task",
                link_to=f"{peer}|TASK-9|upstream"))
            state = self.state()
            links = state["tasks"][0]["links"]
            self.assertEqual(len(links), 1)
            self.assertEqual(links[0], {
                "repo": str(peer.resolve()),
                "taskId": "TASK-9",
                "direction": "upstream",
                "role": None,
                "scopeSnapshotHash": None,
                "contractDependency": False,
                "gates": None,
            })

    def test_create_link_to_comma_separated_produces_two_back_refs(self):
        with tempfile.TemporaryDirectory() as peer_dir_a, \
                tempfile.TemporaryDirectory() as peer_dir_b:
            peer_a = pathlib.Path(peer_dir_a)
            peer_b = pathlib.Path(peer_dir_b)
            task_state.cmd_create(self.args(
                title="Multi-linked task",
                link_to=f"{peer_a}|TASK-9|upstream,{peer_b}|TASK-2|downstream"))
            state = self.state()
            links = state["tasks"][0]["links"]
            self.assertEqual(len(links), 2)
            self.assertEqual(links[0], {
                "repo": str(peer_a.resolve()),
                "taskId": "TASK-9",
                "direction": "upstream",
                "role": None,
                "scopeSnapshotHash": None,
                "contractDependency": False,
                "gates": None,
            })
            self.assertEqual(links[1], {
                "repo": str(peer_b.resolve()),
                "taskId": "TASK-2",
                "direction": "downstream",
                "role": None,
                "scopeSnapshotHash": None,
                "contractDependency": False,
                "gates": None,
            })

    def test_update_link_to_appends_back_ref(self):
        task_state.cmd_create(self.args(title="Needs reverse back-ref"))
        with tempfile.TemporaryDirectory() as peer_dir:
            peer = pathlib.Path(peer_dir)
            task_state.cmd_update(self.update_args(
                "TASK-1", link_to=f"{peer}|TASK-5|upstream"))
            state = self.state()
            links = state["tasks"][0]["links"]
            self.assertEqual(len(links), 1)
            self.assertEqual(links[0], {
                "repo": str(peer.resolve()),
                "taskId": "TASK-5",
                "direction": "upstream",
                "role": None,
                # No `scope` gate approved yet -- no snapshot is stamped (TASK-179 review:
                # a title-based fallback here used to misfire as drift on the very first
                # scope approval). `approval --gate scope` backfills it later.
                "scopeSnapshotHash": None,
                "contractDependency": False,
                "gates": None,
            })

    def test_update_link_to_appends_without_dropping_existing(self):
        with tempfile.TemporaryDirectory() as peer_dir_a:
            peer_a = pathlib.Path(peer_dir_a)
            task_state.cmd_create(self.args(
                title="Already linked",
                link_to=f"{peer_a}|TASK-9|upstream"))
            with tempfile.TemporaryDirectory() as peer_dir_b:
                peer_b = pathlib.Path(peer_dir_b)
                task_state.cmd_update(self.update_args(
                    "TASK-1", link_to=f"{peer_b}|TASK-5|downstream"))
                state = self.state()
                links = state["tasks"][0]["links"]
                self.assertEqual(len(links), 2)
                self.assertEqual(links[0], {
                    "repo": str(peer_a.resolve()),
                    "taskId": "TASK-9",
                    "direction": "upstream",
                    "role": None,
                    "scopeSnapshotHash": None,
                    "contractDependency": False,
                    "gates": None,
                })
                self.assertEqual(links[1], {
                    "repo": str(peer_b.resolve()),
                    "taskId": "TASK-5",
                    "direction": "downstream",
                    "role": None,
                    "scopeSnapshotHash": None,
                    "contractDependency": False,
                    "gates": None,
                })

    def test_create_rejects_foreign_origin(self):
        with tempfile.TemporaryDirectory() as foreign_dir:
            foreign = pathlib.Path(foreign_dir)
            subprocess.run(["git", "-C", str(foreign), "init", "-q"], check=True)
            task_state.cmd_init(task_state.argparse.Namespace(repo=str(foreign)))
            with self.assertRaises(SystemExit):
                task_state.cmd_create(self.args(
                    title="Foreign origin", origin=str(foreign)))
            self.assertEqual(self.state()["tasks"], [])
            self.assertFalse((self.repo / ".planning/tasks/TASK-1").exists())

    def test_create_rejects_relative_origin(self):
        with self.assertRaises(SystemExit):
            task_state.cmd_create(self.args(title="Relative origin", origin="explore"))
        self.assertEqual(self.state()["tasks"], [])

    def test_create_matching_origin_stamps_repo_control_root(self):
        owner = str(task_state.control_root(self.repo))
        task_state.cmd_create(self.args(title="Matching origin", origin=owner))
        self.assertEqual(self.state()["tasks"][0]["origin"], owner)

    def test_mutate_heals_foreign_origin(self):
        task_state.cmd_create(self.args(title="Heal me"))
        state = self.raw_state()
        state["tasks"][0]["origin"] = "/Users/someone/other-repo"
        (self.repo / ".planning/state.json").write_text(json.dumps(state))
        task_state.cmd_update(self.update_args("TASK-1", assignee="worker"))
        self.assertEqual(
            self.state()["tasks"][0]["origin"],
            str(task_state.control_root(self.repo)))

    def test_transition_rejects_missing_approval_and_artifacts(self):
        task_state.cmd_create(self.args(title="Guarded"))
        with self.assertRaises(SystemExit):
            self.transition("TASK-1", "discuss")
        self.approve("TASK-1", "scope")
        self.transition("TASK-1", "discuss")
        self.approve("TASK-1", "design", "spec")
        with self.assertRaises(SystemExit):
            self.transition("TASK-1", "plan")

    def refused(self, fn, *args, **kwargs):
        err = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(err):
            fn(*args, **kwargs)
        return err.getvalue()

    def resume(self, task_id, force=False):
        task_state.cmd_resume(task_state.argparse.Namespace(
            repo=str(self.repo), task_id=task_id, force=force, context=None))

    def test_invalid_transition_lists_allowed_steps(self):
        task_state.cmd_create(self.args(title="Hint"))
        self.approve("TASK-1", "scope")
        msg = self.refused(self.transition, "TASK-1", "plan")
        self.assertIn("invalid transition: draft -> plan", msg)
        self.assertIn("allowed from draft: discuss", msg)

    def test_transition_to_done_points_at_ship_outcome(self):
        task_state.cmd_create(self.args(title="Done"))
        state = self.state()
        state["tasks"][0]["step"] = "ship"
        self.write_state(state)
        self.assertIn("ship TASK-1 --outcome", self.refused(self.transition, "TASK-1", "done"))

    def test_missing_approval_names_the_command(self):
        task_state.cmd_create(self.args(title="Gate"))
        msg = self.refused(self.transition, "TASK-1", "discuss")
        self.assertIn("missing approvals: scope", msg)
        self.assertIn("approval TASK-1 --gate scope --decision approved --by user", msg)

    def test_resume_active_task_names_next_command(self):
        task_state.cmd_create(self.args(title="Active"))
        msg = self.refused(self.resume, "TASK-1")
        self.assertIn("TASK-1 is active at step=draft", msg)
        self.assertIn("/axon:discuss TASK-1", msg)

    def test_resume_executing_task_names_execute_not_nothing_to_resume(self):
        task_state.cmd_create(self.args(title="Exec", preset="fast-track"))
        self.approve("TASK-1", "scope", "beforeExecute")
        self.acquire("TASK-1")
        self.transition("TASK-1", "executing")
        before = self.state()
        msg = self.refused(self.resume, "TASK-1")
        self.assertIn("TASK-1 is active at step=executing", msg)
        self.assertIn("/axon:execute TASK-1", msg)
        self.assertIn("resume only lifts paused, blocked or failed", msg)
        self.assertNotIn("nothing to resume", msg)
        self.assertEqual(self.state(), before)

    def test_resume_executing_task_is_usage_refusal(self):
        task_state.cmd_create(self.args(title="Exec", preset="fast-track"))
        self.approve("TASK-1", "scope", "beforeExecute")
        self.acquire("TASK-1")
        self.transition("TASK-1", "executing")
        with self.assertRaises(task_state.axon_core.AxonRefusal) as cm, \
                contextlib.redirect_stderr(io.StringIO()):
            self.resume("TASK-1")
        self.assertIn("/axon:execute TASK-1", cm.exception.message)
        self.assertTrue(task_state.axon_core.is_usage_refusal(cm.exception.reason))

    def test_resume_terminal_task_is_usage_refusal(self):
        task_state.cmd_create(self.args(title="Gone"))
        task_state.cmd_cancel(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="x"))
        with self.assertRaises(task_state.axon_core.AxonRefusal) as cm, \
                contextlib.redirect_stderr(io.StringIO()):
            self.resume("TASK-1")
        self.assertIn("nothing to resume", cm.exception.message)
        self.assertTrue(task_state.axon_core.is_usage_refusal(cm.exception.reason))

    def test_resume_executing_without_scope_approval_names_task_show(self):
        task_state.cmd_create(self.args(title="NoScope"))
        state = self.state()
        state["tasks"][0]["step"] = "executing"
        self.write_state(state)
        before = self.state()
        msg = self.refused(self.resume, "TASK-1")
        self.assertIn("TASK-1 is active at step=executing", msg)
        self.assertIn("/axon:task show TASK-1", msg)
        self.assertNotIn("/axon:execute", msg)
        self.assertNotIn("nothing to resume", msg)
        self.assertEqual(self.state(), before)

    def test_resume_manual_block_without_deps_succeeds(self):
        # TASK-263: resume exists to clear blockReason, so it must not count as a blocker.
        task_state.cmd_create(self.args(title="Blocked"))
        task_state.cmd_block(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="waiting on vendor"))
        self.resume("TASK-1")
        task = self.state()["tasks"][0]
        self.assertEqual(task["status"], "active")
        self.assertNotIn("blockReason", task)

    def test_resume_with_open_dependency_still_refuses(self):
        task_state.cmd_create(self.args(title="First"))
        task_state.cmd_create(self.args(title="Second", depends_on="TASK-1"))
        task_state.cmd_block(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-2", reason="needs TASK-1"))
        msg = self.refused(self.resume, "TASK-2")
        self.assertIn("blocked by: TASK-1", msg)
        self.assertIn("resume --force", msg)
        self.assertNotIn("external", msg)

    def test_execute_transition_requires_lease(self):
        task_state.cmd_create(self.args(title="Fast", preset="fast-track"))
        self.approve("TASK-1", "scope", "beforeExecute")
        with self.assertRaises(SystemExit):
            self.transition("TASK-1", "executing")
        self.acquire("TASK-1")
        self.transition("TASK-1", "executing")

    def test_spec_task_goes_to_executing_without_a_plan(self):
        task_state.cmd_create(self.args(title="Spec only"))
        self.approve("TASK-1", "scope", "beforeExecute")
        self.transition("TASK-1", "discuss")
        self.acquire("TASK-1")
        self.assertIn("spec.md is required",
                      self.refused(self.transition, "TASK-1", "executing"))
        (task_state.task_dir(self.repo, "TASK-1") / "spec.md").write_text(
            "# Spec\n", encoding="utf-8")
        self.assertIn("missing approvals: design, spec",
                      self.refused(self.transition, "TASK-1", "executing"))
        self.approve("TASK-1", "design", "spec")
        self.transition("TASK-1", "executing")
        self.transition("TASK-1", "review")
        self.assertEqual(self.state()["tasks"][0]["step"], "review")

    def test_default_flow_is_healthy_and_points_to_work(self):
        task_state.cmd_create(self.args(title="Spec only"))
        self.approve("TASK-1", "scope", "beforeExecute")
        self.transition("TASK-1", "discuss")
        (task_state.task_dir(self.repo, "TASK-1") / "spec.md").write_text(
            "# Spec\n", encoding="utf-8")
        self.assertEqual(task_state.next_command(self.state()["tasks"][0]),
                         "/axon:discuss TASK-1")
        self.approve("TASK-1", "design", "spec")
        self.assertEqual(task_state.next_command(self.state()["tasks"][0]),
                         "/axon:work TASK-1")
        self.acquire("TASK-1")
        self.transition("TASK-1", "executing")
        codes = [issue["code"] for issue in task_state.doctor_data(self.repo)["issues"]]
        self.assertNotIn("missing_plan", codes)

    def test_full_task_cannot_skip_spec_from_draft(self):
        task_state.cmd_create(self.args(title="No spec"))
        self.approve("TASK-1", "scope", "design", "spec", "beforeExecute")
        self.acquire("TASK-1")
        self.assertIn("spec.md is required",
                      self.refused(self.transition, "TASK-1", "executing"))

    def test_plan_path_still_requires_plan_md(self):
        task_state.cmd_create(self.args(title="Planned"))
        state = self.state()
        state["tasks"][0]["step"] = "plan"
        self.write_state(state)
        (task_state.task_dir(self.repo, "TASK-1") / "spec.md").write_text(
            "# Spec\n", encoding="utf-8")
        self.assertIn("plan.md is required",
                      self.refused(self.transition, "TASK-1", "ready"))

    def _task_at_plan_step(self):
        task_state.cmd_create(self.args(title="Parked at plan"))
        state = self.state()
        state["tasks"][0]["step"] = "plan"
        self.write_state(state)
        (task_state.task_dir(self.repo, "TASK-1") / "spec.md").write_text(
            "# Spec\n", encoding="utf-8")
        self.approve("TASK-1", "scope", "design", "spec", "beforeExecute")
        self.acquire("TASK-1")

    def _next_command(self):
        task = self.state()["tasks"][0]
        return task_state.next_command(task, task_state.task_liveness(self.repo, task))

    def test_plan_step_without_plan_md_goes_to_work(self):
        self._task_at_plan_step()
        self.assertEqual(self._next_command(), "/axon:work TASK-1")
        self.transition("TASK-1", "executing")
        self.assertEqual(self.state()["tasks"][0]["step"], "executing")

    def test_plan_step_with_plan_md_keeps_plan_path(self):
        self._task_at_plan_step()
        (task_state.task_dir(self.repo, "TASK-1") / "plan.md").write_text(
            "# Plan\n", encoding="utf-8")
        self.assertEqual(self._next_command(), "/axon:plan TASK-1")
        self.assertIn("go through ready",
                      self.refused(self.transition, "TASK-1", "executing"))
        self.assertIn("go through ready",
                      self.refused(self.transition, "TASK-1", "executing", force=True))

    def test_drop_plan_archives_an_unapproved_plan_and_enters_work(self):
        # TASK-505: the engine-owned way back to the /work flow.
        self._task_at_plan_step()
        directory = task_state.task_dir(self.repo, "TASK-1")
        (directory / "plan.md").write_text("# Plan\n", encoding="utf-8")
        task_state.cmd_transition(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", to="executing",
            status=None, result=None, force=False, drop_plan=True))
        task = self.state()["tasks"][0]
        self.assertEqual(task["step"], "executing")
        self.assertFalse((directory / "plan.md").exists())
        archived = directory / task["planDropped"]["archivedAs"]
        self.assertEqual(archived.read_text(encoding="utf-8"), "# Plan\n")

    def test_drop_plan_refuses_an_approved_plan_and_other_transitions(self):
        self._task_at_plan_step()
        directory = task_state.task_dir(self.repo, "TASK-1")
        (directory / "plan.md").write_text("# Plan\n", encoding="utf-8")
        state = self.state()
        state["tasks"][0].setdefault("approvals", {})["plan"] = {
            "decision": "approved", "by": "user", "at": "2026-11-18T00:00:00Z"}
        self.write_state(state)

        def drop(to="executing"):
            task_state.cmd_transition(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", to=to,
                status=None, result=None, force=False, drop_plan=True))
        self.assertIn("is approved", self.refused(drop))
        self.assertIn("only applies", self.refused(drop, "ready"))
        self.assertTrue((directory / "plan.md").exists())
        self.assertEqual(self.state()["tasks"][0]["step"], "plan")

    def test_summary_names_work_for_plan_step_without_plan_md(self):
        self._task_at_plan_step()
        task_state.refresh_task_summary(self.repo, self.state()["tasks"][0])
        summary = (task_state.task_dir(self.repo, "TASK-1") / "summary.md").read_text(
            encoding="utf-8")
        self.assertIn("`/axon:work TASK-1`", summary)
        self.assertNotIn("`/axon:plan TASK-1`", summary)

    def test_plan_review_lock_keeps_plan_step_on_plan(self):
        self._task_at_plan_step()
        locked = {"decision": "lock", "value": "required"}
        with mock.patch.object(task_state, "enforce_decision_layered", return_value=locked):
            self.assertEqual(self._next_command(), "/axon:plan TASK-1")

    def test_plan_review_lock_refuses_plan_to_executing(self):
        self._task_at_plan_step()
        locked = {"decision": "lock", "value": "required"}
        with mock.patch.object(task_state, "enforce_decision_layered", return_value=locked):
            self.assertIn("plan.review lock",
                          self.refused(self.transition, "TASK-1", "executing", force=True))

    def test_plan_review_lock_routes_approved_spec_to_plan(self):
        self._task_at_plan_step()
        state = self.state()
        state["tasks"][0]["step"] = "discuss"
        self.write_state(state)
        self.assertEqual(self._next_command(), "/axon:work TASK-1")
        locked = {"decision": "lock", "value": "required"}
        with mock.patch.object(task_state, "enforce_decision_layered", return_value=locked):
            self.assertEqual(self._next_command(), "/axon:plan TASK-1")

    def test_invalid_policy_keeps_plan_route_without_dying(self):
        self._task_at_plan_step()
        with mock.patch.object(task_state, "enforce_decision_layered",
                               side_effect=SystemExit(2)):
            self.assertEqual(self._next_command(), "/axon:plan TASK-1")

    def test_resume_refusal_names_work_for_plan_step_without_plan_md(self):
        self._task_at_plan_step()
        self.assertIn("continue with /axon:work TASK-1",
                      self.refused(task_state.cmd_resume,
                                   self.args(task_id="TASK-1", force=False)))

    def test_lifecycle_route_accepts_work(self):
        self.assertTrue(task_state._LIFECYCLE_ROUTE.fullmatch("/axon:work TASK-1"))

    def test_explore_never_moves_a_task_to_plan(self):
        explore = (pathlib.Path(task_state.__file__).resolve().parents[1]
                   / "commands" / "explore.md").read_text(encoding="utf-8")
        self.assertNotIn("--to plan", explore)

    def test_plan_to_executing_still_needs_spec_approval(self):
        task_state.cmd_create(self.args(title="Unapproved"))
        state = self.state()
        state["tasks"][0]["step"] = "plan"
        self.write_state(state)
        (task_state.task_dir(self.repo, "TASK-1") / "spec.md").write_text(
            "# Spec\n", encoding="utf-8")
        self.approve("TASK-1", "scope", "beforeExecute")
        self.acquire("TASK-1")
        self.assertIn("missing approvals: design, spec",
                      self.refused(self.transition, "TASK-1", "executing"))

    def test_quick_is_not_a_task_preset(self):
        self.assertNotIn("quick", task_state.PRESETS)
        with self.assertRaises(SystemExit):
            task_state.parser().parse_args([
                "--repo", str(self.repo), "create", "--title", "No", "--preset", "quick"
            ])

    def test_next_respects_dependency(self):
        task_state.cmd_create(self.args(title="First"))
        task_state.cmd_create(self.args(title="Second", depends_on="TASK-1"))
        state = self.state()
        state["tasks"][0]["step"] = "ready"
        state["tasks"][1]["step"] = "ready"
        self.write_state(state)
        candidates = task_state.eligible_next(task_state.load_state(self.repo), self.repo)
        self.assertEqual([task["id"] for task in candidates], ["TASK-1"])

    def test_create_is_idempotent_by_operation_id(self):
        args = self.args(title="Retry-safe task", operation_id="op-stable")
        task_state.cmd_create(args)
        task_state.cmd_create(args)
        state = self.state()
        self.assertEqual(len(state["tasks"]), 1)
        self.assertEqual(state["tasks"][0]["id"], "TASK-1")

    def test_create_with_scope_seeds_real_task_md_scope(self):
        task_state.cmd_create(self.args(
            title="Scoped task", scope="Only touches X; Y is out of scope."))
        task_md = (task_state.task_dir(self.repo, "TASK-1") / "task.md").read_text()
        self.assertIn("Only touches X; Y is out of scope.", task_md)
        self.assertNotIn("To be confirmed.", task_md)

    def test_create_without_scope_still_seeds_placeholder(self):
        task_state.cmd_create(self.args(title="Unscoped task"))
        task_md = (task_state.task_dir(self.repo, "TASK-1") / "task.md").read_text()
        self.assertIn("To be confirmed.", task_md)

    def test_report_is_read_only_and_includes_next_command(self):
        task_state.cmd_create(self.args(title="Discuss me"))
        before = self.state()
        report = task_state.report_data(self.repo)
        after = self.state()
        self.assertEqual(before, after)
        self.assertEqual(report["activeTaskId"], "TASK-1")
        self.assertEqual(report["tasks"][0]["nextCommand"],
                         "/axon:discuss TASK-1")

    def test_show_defaults_to_human_readable_section_and_json_is_preserved(self):
        task_state.cmd_create(self.args(title="Readable show"))
        human = io.StringIO()
        with contextlib.redirect_stdout(human):
            task_state.cmd_show(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", json=False))
        human_text = human.getvalue()
        self.assertIn("TASK-1 · Readable show", human_text)
        self.assertIn("Status", human_text)
        self.assertIn("Next command   : /axon:discuss TASK-1", human_text)
        self.assertNotIn('"id": "TASK-1"', human_text)

        raw = io.StringIO()
        with contextlib.redirect_stdout(raw):
            task_state.cmd_show(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", json=True))
        payload = json.loads(raw.getvalue())
        self.assertEqual(payload["id"], "TASK-1")
        self.assertEqual(payload["title"], "Readable show")
        self.assertEqual(payload["blockedBy"], [])

    def test_status_uses_human_readable_task_section(self):
        task_state.cmd_create(self.args(title="Readable status"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_status(task_state.argparse.Namespace(
                repo=str(self.repo), task_id="TASK-1", all=False,
                json=False, context=None))
        self.assertIn("TASK-1 · Readable status", out.getvalue())
        self.assertIn("Next command   : /axon:discuss TASK-1", out.getvalue())

    def test_list_and_report_mark_suggested_task_with_legend(self):
        task_state.cmd_create(self.args(title="First"))
        task_state.cmd_create(self.args(title="Second"))
        state = self.state()
        for task in state["tasks"]:
            task["step"] = "ready"
        self.write_state(state)

        listed = io.StringIO()
        with contextlib.redirect_stdout(listed):
            task_state.cmd_list(task_state.argparse.Namespace(
                repo=str(self.repo), all=False, archived=False, ready=False,
                open=False, status=None, owner=None, json=False))
        self.assertIn("←TASK-1", listed.getvalue())
        self.assertIn("← = suggested", listed.getvalue())

        reported = io.StringIO()
        with contextlib.redirect_stdout(reported):
            task_state.cmd_report(task_state.argparse.Namespace(
                repo=str(self.repo), all=False, health=False, json=False))
        report_text = reported.getvalue()
        self.assertIn("←TASK-1", report_text)
        self.assertIn("FLAGS", report_text)
        self.assertIn("PROGRESS", report_text)
        self.assertIn("BLOCKERS", report_text)
        self.assertIn("← = suggested", report_text)

    def test_report_keeps_long_safe_next_commands_untruncated(self):
        report = {
            "project": {"name": "Report test"},
            "revision": 1,
            "focusContexts": {},
            "focusedTaskId": None,
            "focusedTaskStatus": None,
            "suggestedNextTaskId": None,
            "totals": {"active": 3},
            "tasks": [
                {
                    "id": "TASK-000002", "status": "active", "step": "ship",
                    "progress": "—", "priority": "normal", "owner": None,
                    "leaseHolder": None, "blockers": [], "stale": False,
                    "waitingOn": "external-inline-merge",
                    "nextCommand": "/axon:task show TASK-000002", "title": "Safe show",
                    "active": False,
                },
                {
                    "id": "TASK-000003", "status": "active", "step": "ready",
                    "progress": "—", "priority": "normal", "owner": None,
                    "leaseHolder": None, "blockers": [], "stale": False,
                    "waitingOn": None,
                    "nextCommand": "/axon:execute TASK-000002", "title": "Safe execute",
                    "active": False,
                },
                {
                    "id": "TASK-000004", "status": "paused", "step": "ready",
                    "progress": "—", "priority": "normal", "owner": None,
                    "leaseHolder": None, "blockers": [], "stale": False,
                    "waitingOn": None,
                    "nextCommand": "/axon:task resume TASK-000002", "title": "Safe resume",
                    "active": False,
                },
            ],
        }
        output = io.StringIO()
        with mock.patch.object(task_state, "report_data", return_value=report), \
                contextlib.redirect_stdout(output):
            task_state.cmd_report(task_state.argparse.Namespace(
                repo=str(self.repo), all=False, health=False, peers=False, json=False,
                context=None))

        self.assertIn("/axon:task show TASK-000002", output.getvalue())
        self.assertIn("/axon:execute TASK-000002", output.getvalue())
        self.assertIn("/axon:task resume TASK-000002", output.getvalue())
        configured_width = re.search(
            r"\[14, 10, 11, 8, 8, 16, 14, 36, (\d+), 0\]",
            inspect.getsource(task_state.cmd_report),
        )
        self.assertIsNotNone(configured_width)
        self.assertGreaterEqual(int(configured_width.group(1)), 29)

    def test_review_iteration_increments_on_review_to_executing(self):
        task_state.cmd_create(self.args(title="Refixed"))
        state = self.state()
        state["tasks"][0]["step"] = "review"
        self.write_state(state)
        self.transition("TASK-1", "executing", force=True)
        task = self.state()["tasks"][0]
        self.assertEqual(task.get("reviewIteration"), 1)
        self.transition("TASK-1", "review", force=True)
        self.transition("TASK-1", "executing", force=True)
        task = self.state()["tasks"][0]
        self.assertEqual(task.get("reviewIteration"), 2)

    def test_report_buckets_refixing_separately(self):
        task_state.cmd_create(self.args(title="Refixed"))
        state = self.state()
        state["tasks"][0]["step"] = "review"
        self.write_state(state)
        self.transition("TASK-1", "executing", force=True)
        report = task_state.report_data(self.repo)
        self.assertIn("TASK-1", report["health"]["refixing"])

    def test_lifecycle_policy_events_are_builtin_noops(self):
        for event in (
            "spec.after:approve",
            "plan.after:approve",
            "execute.before:dispatch",
            "execute.after:complete",
            "review.before:start",
            "review.after:verdict",
            "verify.after:evidence",
        ):
            with self.subTest(event=event):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    task_state.cmd_policy_check(task_state.argparse.Namespace(
                        repo=str(self.repo), when=event, changed=None,
                        ship_level=None, decision=None, json=True))
                self.assertEqual(json.loads(out.getvalue()),
                                 {"when": event, "status": "ok", "results": []})

    def test_lifecycle_step_tables_are_consistent(self):
        ordered_pairs = dict(zip(task_state.STEPS, task_state.STEPS[1:]))
        for source, target in ordered_pairs.items():
            if target == "done":
                continue
            self.assertIn(target, task_state.ALLOWED_TRANSITIONS[source])
        self.assertEqual(task_state.TERMINAL_PREDECESSOR["ship"], "review")
        self.assertNotIn("done", task_state.TERMINAL_PREDECESSOR)
        self.assertNotIn("done", task_state.ALLOWED_TRANSITIONS["ship"])
        self.assertEqual(set(task_state.LIFECYCLE_COMMANDS), set(task_state.STEPS))
        self.assertEqual(
            task_state.CURRENT_STEP_COMMAND,
            {
                step: commands["current"]
                for step, commands in task_state.LIFECYCLE_COMMANDS.items()
            },
        )
        self.assertEqual(set(task_state.FORWARD_NEXT_COMMAND), set(task_state.STEPS))
        self.assertEqual(
            task_state.FORWARD_NEXT_COMMAND,
            {
                step: commands["forward"]
                for step, commands in task_state.LIFECYCLE_COMMANDS.items()
            },
        )

    def test_transition_cannot_complete_ship_without_a_ship_outcome(self):
        task_state.cmd_create(self.args(title="Ship proof boundary"))
        for force in (False, True):
            with self.subTest(force=force):
                state = self.state()
                state["tasks"][0].update(
                    status="active", step="ship", result=None)
                state["activeTaskId"] = "TASK-1"
                self.write_state(state)

                with self.assertRaises(SystemExit):
                    self.transition("TASK-1", "done", force=force)

                task = self.state()["tasks"][0]
                self.assertEqual(task["step"], "ship")
                self.assertEqual(task["status"], "active")
                self.assertIsNone(task.get("result"))

    def test_report_does_not_create_shared_lease_directory(self):
        task_state.cmd_configure(task_state.argparse.Namespace(repo=str(self.repo)))
        shared = self.repo / "not-created-by-report"
        policy_path = self.repo / ".planning/project/policy.json"
        policy = json.loads(policy_path.read_text())
        policy["lease"].update(
            backend="shared-filesystem", sharedDirectory=str(shared))
        task_state.atomic_json(policy_path, policy)
        task_state.cmd_create(self.args(title="Read only report"))
        task_state.report_data(self.repo)
        self.assertFalse(shared.exists())

    def test_resolve_prefers_compatible_active_task(self):
        task_state.cmd_create(self.args(title="First"))
        task_state.cmd_create(self.args(title="Second"))
        resolved = task_state.resolve_data(
            self.repo, None, "active", {"draft", "discuss"})
        self.assertEqual(resolved["resolution"], "active")
        self.assertEqual(resolved["taskId"], "TASK-2")

    def test_resolve_reports_ambiguity_without_active_task(self):
        task_state.cmd_create(self.args(title="First"))
        task_state.cmd_create(self.args(title="Second"))
        state = self.state()
        state["activeTaskId"] = None
        self.write_state(state)
        resolved = task_state.resolve_data(
            self.repo, None, "active", {"draft", "discuss"})
        self.assertEqual(resolved["resolution"], "ambiguous")
        self.assertEqual([task["id"] for task in resolved["candidates"]],
                         ["TASK-1", "TASK-2"])

    def test_preflight_reports_uninitialized_without_creating_state(self):
        other = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "-C", str(other), "init", "-q"], check=True)
        result = task_state.preflight_data(other, status="active", steps={"ready"})
        self.assertFalse(result["initialized"])
        self.assertTrue(result["gitRepository"])
        self.assertEqual(result["resolution"], "uninitialized")
        self.assertEqual(result["planningRoot"], str((other / ".planning").resolve()))
        self.assertFalse((other / ".planning").exists())

    def test_uninitialized_preflight_surfaces_configured_canonical_default_branch(self):
        other = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "-C", str(other), "init", "-q"], check=True)
        task_state.atomic_json(task_state.config_path(other), {
            "project": {"defaultBranch": "beta"},
        })

        result = task_state.preflight_data(other, status="active", steps={"ready"})

        self.assertFalse(result["initialized"])
        self.assertEqual(result["project"], {
            "defaultBranch": "beta",
            "defaultBranchSource": "config.project.defaultBranch",
        })

    def test_preflight_surfaces_canonical_default_branch_alongside_legacy_base_branch(self):
        state = self.state()
        state["project"]["baseBranch"] = "main"
        self.write_state(state)
        task_state.atomic_json(task_state.config_path(self.repo), {
            "project": {"defaultBranch": "beta"},
        })

        result = task_state.preflight_data(self.repo)

        self.assertEqual(result["project"]["baseBranch"], "main")
        self.assertEqual(result["project"].get("defaultBranch"), "beta")
        self.assertEqual(
            result["project"].get("defaultBranchSource"),
            "config.project.defaultBranch")

    def test_preflight_marks_missing_canonical_default_branch_as_unsourced(self):
        task_state.atomic_json(task_state.config_path(self.repo), {})

        result = task_state.preflight_data(self.repo)

        self.assertIsNone(result["project"].get("defaultBranch"))
        self.assertIsNone(result["project"].get("defaultBranchSource"))

    def test_preflight_shows_active_candidates_lease_and_run(self):
        task_state.cmd_create(self.args(title="First", preset="fast-track"))
        task_state.cmd_create(self.args(title="Second", preset="fast-track"))
        self.acquire("TASK-2", holder="session-2")
        run_args = dict(
            repo=str(self.repo), task_id="TASK-2", action="start",
            budget="balanced", until="review", max_attempts=3,
            timeout_minutes=45, reason=None,
        )
        task_state.cmd_run(task_state.argparse.Namespace(**run_args))
        result = task_state.preflight_data(
            self.repo, status="active", steps={"ready", "executing"})
        self.assertEqual(result["resolution"], "active")
        self.assertEqual(result["activeTask"]["id"], "TASK-2")
        self.assertEqual(result["activeTask"]["lease"]["holder"], "session-2")
        self.assertEqual(result["activeTask"]["run"]["status"], "running")
        self.assertEqual([task["id"] for task in result["candidates"]], ["TASK-2"])
        self.assertNotIn("lease", result)
        self.assertNotIn("run", result)
        self.assertEqual(result["candidates"][0]["lease"]["holder"], "session-2")
        self.assertEqual(result["candidates"][0]["run"]["status"], "running")
        self.assertEqual(
            [task["id"] for task in result["compatibleTasks"]],
            ["TASK-1", "TASK-2"],
        )

    def test_preflight_explains_an_explicit_incompatible_task(self):
        task_state.cmd_create(self.args(title="Still draft"))
        result = task_state.preflight_data(
            self.repo, task_id="TASK-1", status="active", steps={"review"})
        self.assertEqual(result["resolution"], "incompatible")
        self.assertEqual(result["requestedTask"]["id"], "TASK-1")
        self.assertEqual(result["requestedTask"]["step"], "draft")

    def test_configure_and_doctor(self):
        task_state.cmd_configure(task_state.argparse.Namespace(repo=str(self.repo)))
        self.assertTrue((self.repo / ".planning/project/policy.json").exists())
        result = task_state.doctor_data(self.repo)
        self.assertTrue(result["healthy"])

    def test_autocommit_default_on_for_new_project(self):
        self.assertTrue(task_state.load_policy(self.repo)["git"]["autoCommit"])

    def test_sync_reminder_when_autocommit_off(self):
        task_state.set_auto_commit(self.repo, False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_sync(task_state.argparse.Namespace(
                repo=str(self.repo), command="plan", task=None, note=None, manual=False))
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["synced"])
        self.assertEqual(payload["reason"], "autoCommit disabled")
        self.assertTrue(payload["reminder"])

    def test_one_complete_mutation_sync_creates_one_commit(self):
        root = self.repo / ".planning"
        before = len(task_state._git(
            root, "log", "--oneline", check=False).stdout.splitlines())
        task_state.cmd_create(self.args(title="One commit"))
        task_state.cmd_sync(task_state.argparse.Namespace(
            repo=str(self.repo), command="create", task="TASK-1",
            note=None, manual=False))
        after = len(task_state._git(
            root, "log", "--oneline", check=False).stdout.splitlines())
        self.assertEqual(after - before, 1)

    def _review_args(self, task_id, **overrides):
        values = {
            "repo": str(self.repo), "task_id": task_id, "action": "save",
            "perspective": "code", "verdict": "PASS", "base": "main..HEAD",
            "scope": "diff", "reviewer": "agent-1", "summary": "ok",
            "body_file": None, "findings_file": None, "status": None, "json": False,
            "head": None,
        }
        values.update(overrides)
        return task_state.argparse.Namespace(**values)

    def _review_list(self, task_id):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_review(self._review_args(
                task_id, action="list", perspective=None, verdict=None))
        return json.loads(out.getvalue())

    def test_review_save_records_reviewed_head_and_lists_it(self):
        """TASK-298: the reviewed head is persisted so the next round can diff from it."""
        task_state.cmd_create(self.args(title="Review head"))
        git = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t.co"]
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "base"], check=True)
        head = subprocess.run([*git, "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()
        task_state.cmd_review(self._review_args("TASK-1", head=head))
        task_state.cmd_review(self._review_args("TASK-1"))
        items = self._review_list("TASK-1")
        self.assertEqual(items[0]["headSha"], head)
        self.assertIsNone(items[1]["headSha"])

    def test_review_save_rejects_malformed_head_without_writing(self):
        task_state.cmd_create(self.args(title="Review bad head"))
        # The last one is well formed but names no commit of this repository (TASK-552).
        for bad in ("abc\nverdict: PASS", "z" * 40, "A" * 40, "abc1234", "a" * 40):
            with self.assertRaises(SystemExit):
                task_state.cmd_review(self._review_args("TASK-1", head=bad))
        reviews = self.repo / ".planning/tasks/TASK-1/reviews"
        self.assertEqual(list(reviews.glob("REVIEW-*.md")) if reviews.exists() else [], [])

    def test_review_findings_keep_severity_and_location(self):
        task_state.cmd_create(self.args(title="Review severity"))
        fpath = self.repo / "findings.json"
        fpath.write_text(json.dumps([
            {"id": "F1", "summary": "x", "severity": "Important", "location": "a.py:3"},
            {"id": "F2", "summary": "y"}]), encoding="utf-8")
        task_state.cmd_review(self._review_args("TASK-1", findings_file=str(fpath)))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_review(self._review_args(
                "TASK-1", action="findings", perspective=None, verdict=None,
                status="open", json=True))
        items = {item["id"]: item for item in json.loads(out.getvalue())}
        self.assertEqual(items["F1"]["severity"], "Important")
        self.assertEqual(items["F1"]["location"], "a.py:3")
        self.assertNotIn("severity", items["F2"])
        self.assertNotIn("location", items["F2"])

    def test_review_save_is_unique_and_lists_front_matter(self):
        task_state.cmd_create(self.args(title="Review"))
        for _ in range(2):
            task_state.cmd_review(self._review_args("TASK-1"))
        files = list((self.repo / ".planning/tasks/TASK-1/reviews").glob(
            "REVIEW-*-code.md"))
        self.assertEqual(len(files), 2)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_review(self._review_args(
                "TASK-1", action="list", perspective=None, verdict=None))
        items = json.loads(out.getvalue())
        self.assertEqual(items[0]["verdict"], "PASS")
        self.assertEqual(items[0]["reviewer"], "agent-1")
        self.assertTrue(items[0]["createdAt"])

    def test_review_rejects_invalid_values_and_preserves_state_revision(self):
        task_state.cmd_create(self.args(title="Review"))
        revision = self.state()["revision"]
        with self.assertRaises(SystemExit):
            task_state.cmd_review(self._review_args(
                "TASK-1", perspective="../escape"))
        with self.assertRaises(SystemExit):
            task_state.cmd_review(self._review_args(
                "TASK-1", verdict="LGTM"))
        task_state.cmd_review(self._review_args("TASK-1"))
        self.assertEqual(self.state()["revision"], revision)

    def test_review_record_persists_findings_with_ids_and_status(self):
        task_state.cmd_create(self.args(title="Review with findings"))
        findings = [{"summary": "missing null check", "status": "open"},
                    {"summary": "typo", "status": "fixed"}]
        fpath = self.repo / "findings.json"
        fpath.write_text(json.dumps(findings), encoding="utf-8")
        task_state.cmd_review(self._review_args(
            "TASK-1", findings_file=str(fpath)))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_review(self._review_args(
                "TASK-1", action="findings", perspective=None, verdict=None,
                status="open", json=True))
        open_items = json.loads(out.getvalue())
        self.assertEqual(len(open_items), 1)
        self.assertTrue(open_items[0]["id"])
        self.assertEqual(open_items[0]["status"], "open")
        self.assertEqual(open_items[0]["summary"], "missing null check")

    def test_review_findings_latest_record_wins_across_reviews(self):
        task_state.cmd_create(self.args(title="Review re-review"))
        fpath = self.repo / "findings.json"
        fpath.write_text(json.dumps(
            [{"id": "F1", "summary": "bug", "status": "open"}]), encoding="utf-8")
        task_state.cmd_review(self._review_args("TASK-1", findings_file=str(fpath)))
        fpath2 = self.repo / "findings2.json"
        fpath2.write_text(json.dumps(
            [{"id": "F1", "summary": "bug", "status": "fixed"}]), encoding="utf-8")
        task_state.cmd_review(self._review_args("TASK-1", findings_file=str(fpath2)))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_review(self._review_args(
                "TASK-1", action="findings", perspective=None, verdict=None,
                status=None, json=True))
        items = json.loads(out.getvalue())
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "fixed")

    # TASK-339: relative review inputs resolve against the control root, not the cwd.

    @contextlib.contextmanager
    def _cwd_elsewhere(self):
        with tempfile.TemporaryDirectory() as other:
            before = os.getcwd()
            os.chdir(other)
            try:
                yield pathlib.Path(other)
            finally:
                os.chdir(before)

    def _saved_reviews(self, task_id="TASK-1"):
        reviews = self.repo / ".planning/tasks" / task_id / "reviews"
        return sorted(reviews.glob("REVIEW-*.md")) if reviews.exists() else []

    def _write_review_inputs(self, root):
        (root / "peer").mkdir(exist_ok=True)
        (root / "peer/body.md").write_text("PEER-BODY\n", encoding="utf-8")
        (root / "peer/findings.json").write_text(
            json.dumps([{"id": "F9", "summary": "peer finding"}]), encoding="utf-8")

    def test_review_relative_inputs_resolve_against_repo_not_cwd(self):
        task_state.cmd_create(self.args(title="Cross cwd"))
        self._write_review_inputs(self.repo)
        with self._cwd_elsewhere():
            task_state.cmd_review(self._review_args(
                "TASK-1", body_file="peer/body.md",
                findings_file="peer/findings.json"))
        (saved,) = self._saved_reviews()
        text = saved.read_text(encoding="utf-8")
        self.assertIn("PEER-BODY", text)
        self.assertIn('"id": "F9"', text)

    def test_review_relative_inputs_resolve_against_control_root_from_worktree(self):
        task_state.cmd_create(self.args(title="Linked worktree"))
        subprocess.run(
            ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t",
             "commit", "--allow-empty", "-q", "-m", "init"], check=True)
        linked = self.repo.parent / (self.repo.name + "-linked")
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q",
                        "-b", "wt", str(linked)], check=True)
        self.addCleanup(lambda: subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "remove", "--force", str(linked)],
            check=False, capture_output=True))
        self._write_review_inputs(self.repo)
        self.assertFalse((linked / "peer").exists())
        with self._cwd_elsewhere():
            task_state.cmd_review(self._review_args(
                "TASK-1", repo=str(linked), body_file="peer/body.md",
                findings_file="peer/findings.json"))
        (saved,) = self._saved_reviews()
        self.assertIn("PEER-BODY", saved.read_text(encoding="utf-8"))

    def test_review_absolute_inputs_still_work_from_any_cwd(self):
        task_state.cmd_create(self.args(title="Absolute"))
        with tempfile.TemporaryDirectory() as outside:
            root = pathlib.Path(outside)
            self._write_review_inputs(root)
            with self._cwd_elsewhere():
                task_state.cmd_review(self._review_args(
                    "TASK-1", body_file=str(root / "peer/body.md"),
                    findings_file=str(root / "peer/findings.json")))
        self.assertEqual(len(self._saved_reviews()), 1)

    def test_review_bad_inputs_are_usage_refusals_without_writes(self):
        task_state.cmd_create(self.args(title="Bad inputs"))
        revision = self.state()["revision"]
        (self.repo / "bad.json").write_text("{not json", encoding="utf-8")
        (self.repo / "obj.json").write_text('{"id": "F1"}', encoding="utf-8")
        (self.repo / "items.json").write_text('["x", 3]', encoding="utf-8")
        (self.repo / "badtype.json").write_text(
            '[{"id": "F1", "summary": ["no"]}]', encoding="utf-8")
        (self.repo / "binary.md").write_bytes(b"\xff\xfe\x00bad")
        (self.repo / "adir").mkdir()
        cases = [
            {"findings_file": "missing.json"}, {"body_file": "missing.md"},
            {"findings_file": "bad.json"}, {"findings_file": "obj.json"},
            {"findings_file": "items.json"}, {"findings_file": "badtype.json"},
            {"body_file": "binary.md"}, {"body_file": "adir"},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(task_state.axon_core.AxonRefusal) as cm:
                    task_state.cmd_review(self._review_args("TASK-1", **overrides))
                self.assertEqual(cm.exception.reason, "usage.argument")
                self.assertEqual(self._saved_reviews(), [])
        self.assertEqual(self.state()["revision"], revision)
        self.assertEqual(list(self.repo.glob(".planning/tasks/TASK-1/reviews/*")), [])

    def test_planning_git_readonly_requires_existing_repo(self):
        with tempfile.TemporaryDirectory() as directory:
            fresh = pathlib.Path(directory)
            subprocess.run(["git", "-C", str(fresh), "init", "-q"], check=True)
            with self.assertRaises(SystemExit):
                task_state.cmd_planning_git(task_state.argparse.Namespace(
                    repo=str(fresh), action="status", commit=None, limit=20))
            self.assertFalse((fresh / ".planning").exists())

    def test_planning_git_verify_detects_revision_drift(self):
        task_state.cmd_sync(task_state.argparse.Namespace(
            repo=str(self.repo), command="seed", task=None, note="seed", manual=True))
        # Disable auto-commit so the create leaves the planning repo dirty (drift);
        # otherwise the engine auto-sync finalizer would commit it and there would
        # be nothing to detect.
        task_state.set_auto_commit(self.repo, False)
        task_state.cmd_create(self.args(title="Drift"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_planning_git(task_state.argparse.Namespace(
                repo=str(self.repo), action="verify", commit=None, limit=20))
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["inSync"])

    def test_planning_git_restore_preview_does_not_move_head(self):
        task_state.cmd_sync(task_state.argparse.Namespace(
            repo=str(self.repo), command="seed", task=None, note="seed", manual=True))
        root = self.repo / ".planning"
        head = task_state._git(root, "rev-parse", "HEAD").stdout.strip()
        task_state.cmd_planning_git(task_state.argparse.Namespace(
            repo=str(self.repo), action="restore-preview", commit=head, limit=20))
        self.assertEqual(
            task_state._git(root, "rev-parse", "HEAD").stdout.strip(), head)

    def test_cancel_archive_and_ship_keep_task_artifacts(self):
        for outcome in ("cancel", "archive", "ship"):
            with self.subTest(outcome=outcome):
                task_state.cmd_create(self.args(title=outcome, preset="fast-track"))
                task_id = self.state()["activeTaskId"]
                directory = self.repo / ".planning/tasks" / task_id
                marker = directory / "keep.txt"
                marker.write_text("keep", encoding="utf-8")
                if outcome in {"cancel", "archive"}:
                    task_state.cmd_cancel(task_state.argparse.Namespace(
                        repo=str(self.repo), task_id=task_id, reason="test"))
                    if outcome == "archive":
                        task_state.cmd_archive(task_state.argparse.Namespace(
                            repo=str(self.repo), task_id=task_id, force=False))
                else:
                    self.approve(task_id, "scope", "beforeExecute")
                    self.acquire(task_id)
                    self.transition(task_id, "executing")
                    self.transition(task_id, "review")
                    make_shippable(self.repo, task_id)
                    self.transition(task_id, "ship")
                    task_state.cmd_ship(task_state.argparse.Namespace(
                        repo=str(self.repo), task_id=task_id,
                        outcome="keep", pr_ref=None))
                self.assertTrue(marker.exists())

    def test_doctor_warns_only_for_tracked_planning_files(self):
        self.assertFalse(any(
            issue["code"] == "planning_tracked_by_main"
            for issue in task_state.doctor_data(self.repo)["issues"]))
        blob = subprocess.run(
            ["git", "-C", str(self.repo), "hash-object", "-w", "--stdin"],
            input="x", text=True, capture_output=True, check=True,
        ).stdout.strip()
        subprocess.run([
            "git", "-C", str(self.repo), "update-index", "--add", "--cacheinfo",
            f"100644,{blob},.planning/marker.txt",
        ], check=True)
        issues = task_state.doctor_data(self.repo)["issues"]
        warning = next(
            issue for issue in issues if issue["code"] == "planning_tracked_by_main")
        self.assertIn("rm --cached", warning["message"])

    def test_block_note_and_log(self):
        task_state.cmd_create(self.args(title="Blocked task"))
        task_state.cmd_block(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", reason="Waiting for API"))
        task_state.cmd_note(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", message="Contacted backend", by="minh"))
        state = self.state()
        self.assertEqual(state["tasks"][0]["status"], "blocked")
        events = (self.repo / ".planning/tasks/TASK-1/events.jsonl").read_text()
        self.assertIn("Waiting for API", events)
        self.assertIn("Contacted backend", events)

    def test_report_health_uses_authenticated_account_as_owner(self):
        task_state.cmd_create(self.args(title="Authenticated owner"))
        report = task_state.report_data(self.repo)
        self.assertEqual(report["health"]["unassigned"], [])

    def test_create_with_explicit_owner_falls_back_when_auth_resolver_fails(self):
        real_resolver = task_state.resolve_authenticated_git_account
        try:
            task_state.resolve_authenticated_git_account = (
                lambda _repo: (_ for _ in ()).throw(SystemExit("auth unavailable")))
            task_state.cmd_create(self.args(title="Explicit owner", owner="minh"))
        finally:
            task_state.resolve_authenticated_git_account = real_resolver

        state = self.state()
        task = state["tasks"][0]
        self.assertEqual(task["owner"], "minh")
        self.assertTrue(task["workspace"]["branch"].startswith("minh/axon/TASK-1-"))

    def test_approval_progress_and_lease(self):
        task_state.cmd_create(self.args(title="Controlled task"))
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", gate="scope",
            decision="approved", by="minh", note=None))
        task_state.cmd_progress(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", subtask_id="S1",
            status="completed", title="First", commit="abc123"))
        task_state.cmd_lease(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", action="acquire",
            holder="session-1", host="test", ttl=300, force=False))
        state = self.state()
        self.assertEqual(state["tasks"][0]["approvals"]["scope"]["decision"], "approved")
        progress = json.loads(
            (self.repo / ".planning/tasks/TASK-1/progress.json").read_text())
        self.assertEqual(progress["subtasks"][0]["status"], "completed")
        self.assertEqual(task_state.active_lease(self.repo, "TASK-1")["holder"], "session-1")

    def test_lease_rejects_foreign_holder_and_cleans_expired_file(self):
        task_state.cmd_create(self.args(title="Lease"))
        self.acquire("TASK-1", holder="one")
        with self.assertRaises(SystemExit):
            self.acquire("TASK-1", holder="two")
        path = task_state.lease_path(self.repo, "TASK-1")
        lease = json.loads(path.read_text())
        lease["expiresAt"] = "2000-01-01T00:00:00Z"
        task_state.atomic_json(path, lease)
        task_state.cmd_lease(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", action="release",
            holder="one", host="test", ttl=300, force=False))
        self.assertFalse(path.exists())

    def test_terminal_ship_outcomes_clear_active_task(self):
        for outcome in ("discard", "pr-merged"):
            with self.subTest(outcome=outcome):
                other = pathlib.Path(tempfile.mkdtemp())
                subprocess.run(["git", "-C", str(other), "init", "-q"], check=True)
                task_state.cmd_init(task_state.argparse.Namespace(repo=str(other)))
                task_state.cmd_create(self.args(
                    repo=str(other), title=outcome, preset="fast-track"))
                state = json.loads((other / ".planning/state.json").read_text())
                state["tasks"][0]["step"] = "ship"
                if outcome == "pr-merged":
                    pr_ref = "https://github.com/acme/project/pull/1"
                    state["tasks"][0]["prRef"] = pr_ref
                    # This test owns terminal focus cleanup, not provider I/O;
                    # keep a structurally current marker and stub the separately
                    # covered authoritative merge-proof boundary.
                    state["tasks"][0]["shipGate"] = {
                        "firedAt": task_state.now(),
                        "event": "ship.step.before:create-mr",
                        "gateKind": "external-mr",
                        "externalTargetValidated": True,
                        "contentAuthorized": True,
                        "prRef": pr_ref,
                        "finalTaskHeadSha": "a" * 40,
                        "verifyHeadSha": "a" * 40,
                        "bumpApplied": False,
                        "segment": None,
                    }
                task_state.atomic_json(other / ".planning/state.json", state)
                proof = {
                    "providerPrRef":
                        "https://github.com/acme/project/pull/1",
                    "providerState": "MERGED",
                    "mergeShaContained": True,
                }
                proof_boundary = (
                    mock.patch.object(
                        task_state,
                        "require_provider_merge_proof",
                        return_value=proof,
                    )
                    if outcome == "pr-merged"
                    else contextlib.nullcontext()
                )
                published_result_boundary = (
                    mock.patch.object(
                        task_state,
                        "require_current_published_task_result",
                        return_value="a" * 40,
                    )
                    if outcome == "pr-merged"
                    else contextlib.nullcontext()
                )
                # The gated ship path also revalidates the task workspace, and
                # re-checks it under the state lock. Both go through
                # inspect_task_workspace, so that is the seam to stub -- the
                # CAS re-check calls it directly and would otherwise disagree
                # with a stub placed on require_valid_task_workspace. The guard
                # itself is pinned in test_task_state_evidence.EvidenceTest
                # .test_gated_ship_binds_task_workspace_into_apply_snapshot;
                # this synthetic repo has no task worktree, so keep this test on
                # terminal focus cleanup. Point it at a quiet repo -- `other`
                # holds `.planning`, whose churn during the ship mutation would
                # move the captured workspace status and trip the staleness
                # guard.
                quiet_worktree = pathlib.Path(tempfile.mkdtemp())
                subprocess.run(
                    ["git", "-C", str(quiet_worktree), "init", "-q"], check=True)
                workspace_boundary = (
                    mock.patch.object(
                        task_state,
                        "inspect_task_workspace",
                        return_value={
                            "valid": True,
                            "task": "TASK-1",
                            "branch": "task/ship",
                            "worktree": str(quiet_worktree),
                            "headSha": "a" * 40,
                            "baseSha": "b" * 40,
                            "executionScope": "worktree",
                            "issues": [],
                        },
                    )
                    if outcome == "pr-merged"
                    else contextlib.nullcontext()
                )
                with proof_boundary, published_result_boundary, workspace_boundary:
                    task_state.cmd_ship(task_state.argparse.Namespace(
                        repo=str(other), task_id="TASK-1",
                        outcome=outcome, pr_ref=None))
                final = task_state.load_state(other)
                self.assertIsNone(final["activeTaskId"])

    def test_ship_pr_merged_fails_closed_on_invalid_task_workspace(self):
        """A gated pr-merged ship must not record a terminal state when the task
        workspace is invalid.

        Scope note: this asserts the outcome, not a specific call site. Several
        guards on the pr-merged path raise the same invalid_task_workspace
        payload, so this test stays green if any one of them is removed. The
        pre-lock guard that feeds the under-lock workspace CAS is pinned
        separately by
        test_task_state_evidence.EvidenceTest
        .test_gated_ship_binds_task_workspace_into_apply_snapshot.
        """
        other = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "-C", str(other), "init", "-q"], check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(other)))
        task_state.cmd_create(self.args(
            repo=str(other), title="stale workspace", preset="fast-track"))
        state = json.loads((other / ".planning/state.json").read_text())
        state["tasks"][0]["step"] = "ship"
        state["tasks"][0]["prRef"] = "https://github.com/acme/project/pull/1"
        state["tasks"][0]["shipGate"] = {
            "firedAt": task_state.now(),
            "event": "ship.step.before:create-mr",
            "gateKind": "external-mr",
            "externalTargetValidated": True,
            "contentAuthorized": True,
            "prRef": "https://github.com/acme/project/pull/1",
            "finalTaskHeadSha": "a" * 40,
            "verifyHeadSha": "a" * 40,
            "bumpApplied": False,
            "segment": None,
        }
        state["tasks"][0]["workspace"] = {
            "branch": "task/never-created",
            "worktree": ".worktrees/never-created",
            "executionScope": "worktree",
        }
        task_state.atomic_json(other / ".planning/state.json", state)

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                task_state.cmd_ship(task_state.argparse.Namespace(
                    repo=str(other), task_id="TASK-1",
                    outcome="pr-merged", pr_ref=None))
        self.assertEqual(cm.exception.code, 3)
        payload = json.loads(err.getvalue())
        self.assertEqual(payload["error"], "invalid_task_workspace")
        self.assertEqual(payload["task"], "TASK-1")
        self.assertTrue(payload["issues"])

        # The terminal state must not have been recorded.
        final = json.loads((other / ".planning/state.json").read_text())
        self.assertEqual(final["tasks"][0]["step"], "ship")
        self.assertIsNone(final["tasks"][0].get("result"))

    def test_terminal_active_task_is_a_doctor_finding_not_a_write_block(self):
        """Doi tu bat bien cung sang degrade, cung ly do voi `focusContexts`.

        Con tro global cung nam trong `runtime/focus.json` cua may nay. Nem o
        `validate_state` — chay trong moi `save_state` — la giet moi lenh ghi cua
        nguoi vua `git pull` ve mot task peer da hoan thanh.
        """
        task_state.cmd_create(self.args(title="Invalid active"))
        state = self.state()
        state["tasks"][0].update(status="completed", step="done", result="merged")
        self.write_state(state)

        task_state.validate_state(self.repo, task_state.load_state(self.repo))
        report = task_state.doctor_data(self.repo)
        issue = next(i for i in report["issues"]
                     if i["code"] == "terminal_active_task")
        self.assertEqual(issue["severity"], "error")

        task_state.cmd_doctor(task_state.argparse.Namespace(
            repo=str(self.repo), fix=True, network=False))
        self.assertIsNone(self.state().get("activeTaskId"))

    def test_scope_overlap_understands_nested_globs(self):
        overlap = task_state.scope_overlaps(["src/**"], ["src/payments/**"])
        self.assertTrue(overlap)

    def test_run_limits_are_persisted_and_enforced(self):
        task_state.cmd_create(self.args(title="Bounded", preset="fast-track"))
        base = dict(repo=str(self.repo), task_id="TASK-1", budget="economy",
                    until="review", max_attempts=1, timeout_minutes=5, reason=None)
        task_state.cmd_run(task_state.argparse.Namespace(action="start", **base))
        task_state.cmd_run(task_state.argparse.Namespace(action="attempt", **base))
        with self.assertRaises(SystemExit):
            task_state.cmd_run(task_state.argparse.Namespace(action="attempt", **base))
        run = json.loads(task_state.run_path(self.repo, "TASK-1").read_text())
        self.assertEqual(run["stopReason"], "max-attempts")

    def test_invalid_policy_is_reported_by_doctor(self):
        task_state.cmd_configure(task_state.argparse.Namespace(repo=str(self.repo)))
        policy_path = self.repo / ".planning/project/policy.json"
        policy = json.loads(policy_path.read_text())
        policy["execution"]["maxAttempts"] = 0
        task_state.atomic_json(policy_path, policy)
        result = task_state.doctor_data(self.repo)
        self.assertIn("invalid_policy", [issue["code"] for issue in result["issues"]])

    def test_preflight_survives_invalid_policy_for_doctor_routing(self):
        task_state.cmd_create(self.args(title="Needs doctor"))
        task_state.cmd_configure(task_state.argparse.Namespace(repo=str(self.repo)))
        policy_path = self.repo / ".planning/project/policy.json"
        policy = json.loads(policy_path.read_text())
        policy["execution"]["maxAttempts"] = 0
        task_state.atomic_json(policy_path, policy)
        result = task_state.preflight_data(self.repo)
        self.assertTrue(result["initialized"])
        self.assertIn("positive integer", result["activeTask"]["leaseError"])

    def test_doctor_fix_clears_terminal_active_and_expired_lease(self):
        task_state.cmd_create(self.args(title="Repair"))
        state = self.state()
        state["tasks"][0].update(status="cancelled", result="cancelled")
        self.write_state(state)
        lease = task_state.lease_path(self.repo, "TASK-1")
        task_state.atomic_json(lease, {
            "taskId": "TASK-1", "holder": "old", "host": "test",
            "expiresAt": "2000-01-01T00:00:00Z",
        })
        task_state.cmd_doctor(task_state.argparse.Namespace(
            repo=str(self.repo), fix=True))
        self.assertIsNone(self.state()["activeTaskId"])
        self.assertFalse(lease.exists())

    def test_shared_filesystem_lease_backend(self):
        task_state.cmd_configure(task_state.argparse.Namespace(repo=str(self.repo)))
        shared = self.repo / "shared-leases"
        policy_path = self.repo / ".planning/project/policy.json"
        policy = json.loads(policy_path.read_text())
        policy["lease"].update(
            backend="shared-filesystem", sharedDirectory=str(shared))
        task_state.atomic_json(policy_path, policy)
        task_state.cmd_create(self.args(title="Shared lease"))
        self.acquire("TASK-1", holder="team-member")
        self.assertEqual(
            json.loads((shared / "TASK-1.json").read_text())["backend"],
            "shared-filesystem")

    def test_archive_remains_dependency_source(self):
        task_state.cmd_create(self.args(title="First"))
        state = self.state()
        state["tasks"][0].update(status="completed", step="done", result="merged")
        self.write_state(state)
        task_state.cmd_archive(task_state.argparse.Namespace(
            repo=str(self.repo), task_id="TASK-1", force=False))
        task_state.cmd_create(self.args(title="Second", depends_on="TASK-1"))
        state = self.state()
        state["tasks"][0]["step"] = "ready"
        self.write_state(state)
        self.assertFalse(task_state.blocked_by(task_state.load_state(self.repo), self.repo,
                                               self.state()["tasks"][0]))

    def test_archive_all_terminal_bulk(self):
        # TASK-1 completed + TASK-2 cancelled (both terminal), TASK-3 active.
        task_state.cmd_create(self.args(title="One"))
        task_state.cmd_create(self.args(title="Two"))
        task_state.cmd_create(self.args(title="Three"))
        state = self.state()
        by_id = {t["id"]: t for t in state["tasks"]}
        by_id["TASK-1"].update(status="completed", step="done", result="merged")
        by_id["TASK-2"].update(status="cancelled", step="draft", result="cancelled")
        self.write_state(state)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_archive(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=None, all_terminal=True,
                terminal_before=None, force=False))
        self.assertEqual(set(out.getvalue().split()), {"TASK-1", "TASK-2"})
        self.assertEqual({t["id"] for t in self.state()["tasks"]}, {"TASK-3"})
        self.assertTrue(task_state.archive_path(self.repo, "TASK-1").exists())
        self.assertTrue(task_state.archive_path(self.repo, "TASK-2").exists())

    def test_archive_terminal_before_filters_by_date(self):
        task_state.cmd_create(self.args(title="Old"))
        task_state.cmd_create(self.args(title="New"))
        state = self.state()
        by_id = {t["id"]: t for t in state["tasks"]}
        by_id["TASK-1"].update(status="completed", step="done", result="merged",
                               lastActivityAt="2020-01-01T00:00:00Z")
        by_id["TASK-2"].update(status="completed", step="done", result="merged",
                               lastActivityAt="2099-01-01T00:00:00Z")
        state["activeTaskId"] = None  # both terminal — no active focus (matches real state)
        self.write_state(state)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_archive(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=None, all_terminal=False,
                terminal_before="2050-01-01", force=False))
        self.assertEqual(out.getvalue().split(), ["TASK-1"])
        self.assertEqual({t["id"] for t in self.state()["tasks"]}, {"TASK-2"})

    def test_archive_all_terminal_skips_open_dependents(self):
        task_state.cmd_create(self.args(title="Dep"))                      # TASK-1
        task_state.cmd_create(self.args(title="Open", depends_on="TASK-1"))  # TASK-2 (active)
        state = self.state()
        {t["id"]: t for t in state["tasks"]}["TASK-1"].update(
            status="completed", step="done", result="merged")
        self.write_state(state)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_archive(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=None, all_terminal=True,
                terminal_before=None, force=False))
        self.assertEqual(out.getvalue().split(), [])                       # open dependent blocks
        self.assertIn("TASK-1", {t["id"] for t in self.state()["tasks"]})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_archive(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=None, all_terminal=True,
                terminal_before=None, force=True))
        self.assertEqual(out.getvalue().split(), ["TASK-1"])               # --force overrides

    def test_archive_all_terminal_noop_leaves_revision_unchanged(self):
        task_state.cmd_create(self.args(title="active"))  # only an active task exists
        rev_before = self.state()["revision"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_archive(task_state.argparse.Namespace(
                repo=str(self.repo), task_id=None, all_terminal=True,
                terminal_before=None, force=False))
        self.assertEqual(out.getvalue().strip(), "")           # nothing archived
        self.assertEqual(self.state()["revision"], rev_before)  # no pointless commit/bump

    def test_project_compact_preserves_history(self):
        task_state.cmd_create(self.args(title="x"))  # ensure .planning has commits/objects
        root = task_state.planning_root(self.repo)
        head_before = task_state._git(root, "rev-parse", "HEAD", check=False).stdout.strip()
        count_before = task_state._git(
            root, "rev-list", "--count", "HEAD", check=False).stdout.strip()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_compact(task_state.argparse.Namespace(
                repo=str(self.repo), json=True))
        payload = json.loads(out.getvalue())
        head_after = task_state._git(root, "rev-parse", "HEAD", check=False).stdout.strip()
        count_after = task_state._git(
            root, "rev-list", "--count", "HEAD", check=False).stdout.strip()
        self.assertEqual(head_before, head_after)      # history untouched
        self.assertEqual(count_before, count_after)    # no commits rewritten
        self.assertTrue(payload["ok"])
        self.assertIn("loose", payload["before"])
        self.assertIn("loose", payload["after"])

    def test_report_health_flags_terminal_not_archived(self):
        task_state.cmd_create(self.args(title="done"))
        state = self.state()
        state["tasks"][0].update(status="completed", step="done", result="merged")
        state["activeTaskId"] = None
        self.write_state(state)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_report(task_state.argparse.Namespace(
                repo=str(self.repo), all=False, health=True, peers=False, json=True))
        self.assertEqual(json.loads(out.getvalue())["terminalNotArchived"], 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            task_state.cmd_report(task_state.argparse.Namespace(
                repo=str(self.repo), all=False, health=True, peers=False, json=False))
        self.assertIn("archive --all-terminal", out.getvalue())

    def test_doctor_warns_when_planning_history_large(self):
        task_state.save_config(self.repo, {"housekeeping": {"gitCommitWarn": 1}})
        issues = task_state.doctor_data(self.repo)["issues"]
        large = [i for i in issues if i["code"] == "planning_history_large"]
        self.assertEqual(len(large), 1)
        self.assertIn("compact", large[0]["message"])
        self.assertEqual(large[0]["severity"], "warning")

    def test_doctor_silent_on_small_planning_history(self):
        # default threshold (1500) is far above a fresh repo's commit count
        issues = task_state.doctor_data(self.repo)["issues"]
        self.assertFalse(any(i["code"] == "planning_history_large" for i in issues))

    def test_legacy_migration(self):
        other = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "-C", str(other), "init", "-q"], check=True)
        (other / ".planning").mkdir()
        (other / ".planning/STATE.md").write_text(
            "step: plan\ncurrent_topic: migrated\ncurrent_spec:\ncurrent_plan:\n")
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(other)))
        migrated = json.loads((other / ".planning/state.json").read_text())
        self.assertEqual(migrated["tasks"][0]["step"], "plan")
        self.assertTrue((other / ".planning/STATE.v1.md").exists())

    def test_linked_worktree_resolves_control_root(self):
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "Test"], check=True)
        (self.repo / "README").write_text("x")
        subprocess.run(["git", "-C", str(self.repo), "add", "README"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)
        worker = self.repo.parent / f"{self.repo.name}-worker"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-qb", "worker", str(worker)], check=True)
        self.assertEqual(task_state.control_root(worker), self.repo.resolve())

    def test_malformed_task_id_is_rejected(self):
        with self.assertRaises(SystemExit):
            task_state.task_dir(self.repo, "../../etc/passwd")
        with self.assertRaises(SystemExit):
            task_state.archive_path(self.repo, "TASK-1/../../x")
        # Well-formed ids still resolve under .planning/.
        self.assertTrue(
            str(task_state.task_dir(self.repo, "TASK-7")).endswith(".planning/tasks/TASK-7"))

    # Child that acquires the real state lock, signals it holds it, then either
    # crashes while holding (no graceful release) or holds for a fixed time.
    _LOCK_CHILD = (
        "import importlib.util, os, pathlib, sys, time\n"
        "spec = importlib.util.spec_from_file_location('task_state', sys.argv[1])\n"
        "ts = importlib.util.module_from_spec(spec); spec.loader.exec_module(ts)\n"
        "repo, mode, marker, hold = sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5])\n"
        "with ts.state_lock(pathlib.Path(repo)):\n"
        "    open(marker, 'w').close()\n"
        "    if mode == 'crash':\n"
        "        os._exit(0)\n"  # die while holding; no flock LOCK_UN runs
        "    time.sleep(hold)\n"
    )

    def _spawn_holder(self, mode, marker, hold):
        env = dict(os.environ)
        script_dir = str(SCRIPT.parent)
        if "PYTHONPATH" in env:
            env["PYTHONPATH"] = script_dir + os.pathsep + env["PYTHONPATH"]
        else:
            env["PYTHONPATH"] = script_dir
        return subprocess.Popen(
            [sys.executable, "-c", self._LOCK_CHILD, str(SCRIPT), str(self.repo),
             mode, str(marker), str(hold)],
            env=env)

    def _wait_for(self, path, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not path.exists():
            if time.monotonic() > deadline:
                self.fail(f"timed out waiting for {path}")
            time.sleep(0.02)

    def test_lock_released_when_holder_crashes(self):
        if task_state.fcntl is None:
            self.skipTest("kernel auto-release requires fcntl")
        marker = self.repo / "held.marker"
        proc = self._spawn_holder("crash", marker, 0)
        self.assertEqual(proc.wait(), 0)
        self.assertTrue(marker.exists(), "child never actually held the lock")
        # Child died while holding and never released; the kernel released the
        # flock, so we must be able to acquire it.
        with task_state.state_lock(self.repo, timeout=2.0):
            pass

    def test_live_holder_is_not_displaced_then_releases(self):
        if task_state.fcntl is None:
            self.skipTest("exclusive flock requires fcntl")
        marker = self.repo / "held2.marker"
        proc = self._spawn_holder("hold", marker, 2.5)
        try:
            self._wait_for(marker)  # child now holds the lock
            # A live holder must never be displaced: our acquire must fail rather
            # than steal the lock (this is the concurrency invariant a delete-based
            # reclaim scheme violates).
            with self.assertRaises(SystemExit):
                with task_state.state_lock(self.repo, timeout=0.3):
                    pass
        finally:
            proc.wait()
        # Child exited and released; now we can acquire.
        with task_state.state_lock(self.repo, timeout=2.0):
            pass

    def _timeout_stderr(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                with task_state.state_lock(self.repo, timeout=0.3):
                    pass
        self.assertEqual(cm.exception.code, 2)
        return err.getvalue()

    def test_timeout_names_live_holder_and_next_step(self):
        if task_state.fcntl is None:
            self.skipTest("exclusive flock requires fcntl")
        marker = self.repo / "held3.marker"
        proc = self._spawn_holder("hold", marker, 2.5)
        try:
            self._wait_for(marker)
            out = self._timeout_stderr()
        finally:
            proc.wait()
        for text in ("lock timeout:", str(proc.pid), "alive", "wait or retry",
                     "do not delete"):
            self.assertIn(text, out)
        self.assertTrue((task_state.planning_root(self.repo) / "runtime" / "state.lock").exists())

    def test_timeout_message_holder_unknown_and_dead_pid(self):
        if task_state.fcntl is None:
            self.skipTest("exclusive flock requires fcntl")
        lock = task_state.planning_root(self.repo) / "runtime" / "state.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        # Old two-field line and empty file are accepted and rewritten with host.
        lock.write_text(f"{os.getpid()} 2026-01-01T00:00:00Z\n")
        with task_state.state_lock(self.repo, timeout=1.0):
            pass
        lock.write_text("")
        with task_state.state_lock(self.repo, timeout=1.0):
            pass
        done = subprocess.Popen([sys.executable, "-c", "pass"])
        done.wait()
        host = platform.node() or "unknown-host"
        fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            task_state.fcntl.flock(fd, task_state.fcntl.LOCK_EX | task_state.fcntl.LOCK_NB)
            cases = [
                (f"{done.pid} 2026-01-01T00:00:00Z {host}\n",
                 ("not alive", "flock is still held", "end the process")),
                ("", ("holder unknown", "retry")),
                ("1 2026-01-01T00:00:00Z other-host-xyz\n",
                 ("on other-host-xyz", "liveness unknown")),
            ]
            for content, expected in cases:
                os.ftruncate(fd, 0)
                os.pwrite(fd, content.encode(), 0)
                out = self._timeout_stderr()
                for text in expected:
                    self.assertIn(text, out)
        finally:
            os.close(fd)

    def test_busy_timeout_is_lock_busy_names_command_and_is_bounded(self):
        if task_state.fcntl is None:
            self.skipTest("exclusive flock requires fcntl")
        lock = task_state.planning_root(self.repo) / "runtime" / "state.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        host = platform.node() or "unknown-host"
        fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            task_state.fcntl.flock(fd, task_state.fcntl.LOCK_EX | task_state.fcntl.LOCK_NB)
            os.pwrite(fd, f"{os.getpid()} 2026-01-01T00:00:00Z {host} "
                          f"transition_TASK-1\n".encode(), 0)
            err = io.StringIO()
            started = time.monotonic()
            with contextlib.redirect_stderr(err):
                with self.assertRaises(task_state.axon_core.AxonRefusal) as cm:
                    with task_state.state_lock(self.repo, timeout=0.3):
                        pass
            self.assertLess(time.monotonic() - started, 2.0)
        finally:
            os.close(fd)
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(cm.exception.reason, "lock.busy")
        self.assertIn("lock.busy", task_state.axon_core.USAGE_REASONS)
        out = err.getvalue()
        for text in ("lock timeout:", str(os.getpid()), '"transition_TASK-1"',
                     "nothing was mutated", "safe to retry"):
            self.assertIn(text, out)

    def test_holder_line_records_command(self):
        lock = task_state.planning_root(self.repo) / "runtime" / "state.lock"
        with task_state.state_lock(self.repo, timeout=1.0, command="transition TASK-9"):
            holder = task_state._read_flock_holder(lock)
        self.assertEqual(holder[0], os.getpid())
        self.assertEqual(holder[3], "transition_TASK-9")

    def test_advisory_reclaims_fresh_dead_same_host_holder(self):
        lock = task_state.planning_root(self.repo) / "runtime" / "fallback.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.Popen([sys.executable, "-c", "pass"])
        done.wait()
        host = platform.node() or "unknown-host"
        lock.write_text(f"tok {done.pid} {host} 2026-01-01T00:00:00Z\n")
        started = time.monotonic()
        with task_state._advisory_file_lock(lock, timeout=1.0):
            pass  # fresh mtime: only the dead-pid rule can reclaim it in time
        self.assertLess(time.monotonic() - started, 1.0)

    def test_remote_fetch_runs_before_state_lock(self):
        seen = []
        real_git = task_state._git

        def spy(cwd, *args, **kwargs):
            if args[:1] == ("fetch",):
                seen.append((task_state.state_lock_depth(), kwargs.get("timeout")))
            return real_git(cwd, *args, **kwargs)

        with mock.patch.object(task_state, "planning_sync_mode", return_value="remote"), \
                mock.patch.object(task_state, "_git", side_effect=spy), \
                mock.patch.object(task_state, "auto_commit_enabled", return_value=False), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                with task_state.planning_mutation(self.repo, "probe"):
                    pass
        self.assertTrue(seen, "planning fetch never ran")
        self.assertEqual(seen[0], (0, task_state.PLANNING_NETWORK_TIMEOUT_SECONDS))

    def test_git_timeout_returns_failed_result_and_push_fails(self):
        def boom(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout"))

        gitio = sys.modules[task_state._git.__module__]
        with mock.patch.object(gitio, "_effective_config_names", return_value=set()), \
                mock.patch.object(gitio.subprocess, "run", side_effect=boom):
            result = task_state._git(self.repo, "status", check=False, timeout=0.01)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timed out", result.stderr)
        timed_out = subprocess.CompletedProcess(["git"], 124, stdout="",
                                                stderr="axon: git push timed out after 30s")
        with mock.patch.object(task_state, "_git", return_value=timed_out):
            pushed = task_state.planning_push(self.repo)
        self.assertEqual(pushed["reason"], "push-failed")

    def test_advisory_fallback_release_and_stale_reclaim(self):
        # Exercise the no-fcntl fallback path directly on every platform.
        lock = task_state.planning_root(self.repo) / "runtime" / "fallback.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with task_state._advisory_file_lock(lock, timeout=1.0):
            self.assertTrue(lock.exists())
        self.assertFalse(lock.exists(), "owned lock should be released")
        lock.write_text("tok 1 2026-01-01T00:00:00Z\n")
        old = time.time() - (task_state.STALE_LOCK_SECONDS + 5)
        os.utime(lock, (old, old))
        with task_state._advisory_file_lock(lock, timeout=1.0):
            pass  # stale lock reclaimed by age, else this would SystemExit

    def test_lock_is_held_probe(self):
        if task_state.fcntl is None:
            self.skipTest("flock probe requires fcntl")
        lock = task_state.planning_root(self.repo) / "runtime" / "state.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_bytes(b"")
        self.assertFalse(task_state.lock_is_held(lock))  # nobody holds it
        marker = self.repo / "probe.marker"
        proc = self._spawn_holder("hold", marker, 2.0)
        try:
            self._wait_for(marker)
            self.assertTrue(task_state.lock_is_held(lock))  # live holder detected
        finally:
            proc.wait()
        self.assertFalse(task_state.lock_is_held(lock))  # released after exit

    def test_doctor_never_unlinks_flock_file(self):
        if task_state.fcntl is None:
            self.skipTest("flock path keeps the lock file")
        lock = task_state.planning_root(self.repo) / "runtime" / "state.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_bytes(b"")
        old = time.time() - 1200  # well past the 600s age the old code unlinked at
        os.utime(lock, (old, old))
        removed = task_state.doctor_reclaim_state_lock(self.repo)
        self.assertFalse(removed, "doctor must not delete a flock-backed lock file")
        self.assertTrue(lock.exists())

    def test_doctor_no_stale_lock_warning_under_flock(self):
        if task_state.fcntl is None:
            self.skipTest("stale_state_lock only applies to the fallback")
        lock = task_state.planning_root(self.repo) / "runtime" / "state.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_bytes(b"")
        old = time.time() - 1200
        os.utime(lock, (old, old))
        codes = [item["code"] for item in task_state.doctor_data(self.repo)["issues"]]
        self.assertNotIn("stale_state_lock", codes)

    def test_doctor_warns_on_artifact_step_mismatch(self):
        task_state.cmd_create(self.args(title="Canonical", preset="fast-track"))
        state = self.state()
        state["tasks"][0]["step"] = "ready"
        self.write_state(state)
        progress_path = self.repo / ".planning/tasks/TASK-1/progress.json"
        progress_path.write_text(json.dumps({
            "taskId": "TASK-1", "step": "draft", "subtasks": [],
        }), encoding="utf-8")
        summary_path = self.repo / ".planning/tasks/TASK-1/summary.md"
        summary_before = summary_path.read_text(encoding="utf-8")

        payload = task_state.doctor_data(self.repo)
        issues = [item for item in payload["issues"]
                  if item["code"] == "artifact_step_mismatch"]
        self.assertEqual(len(issues), 1)
        self.assertIn("canonical step is ready", issues[0]["message"])
        self.assertTrue(payload["healthy"])

        task_state.cmd_doctor(task_state.argparse.Namespace(
            repo=str(self.repo), fix=True, network=False, json=False))
        self.assertEqual(
            json.loads(progress_path.read_text(encoding="utf-8"))["step"], "draft")
        self.assertEqual(summary_path.read_text(encoding="utf-8"), summary_before)

    def test_session_brief_omits_artifact_step_warning(self):
        task_state.cmd_create(self.args(title="Canonical", preset="fast-track"))
        state = self.state()
        state["tasks"][0]["step"] = "ready"
        self.write_state(state)
        progress_path = self.repo / ".planning/tasks/TASK-1/progress.json"
        progress_path.write_text(json.dumps({
            "taskId": "TASK-1", "step": "draft", "subtasks": [],
        }), encoding="utf-8")

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            task_state.cmd_session_brief(
                task_state.argparse.Namespace(repo=str(self.repo)))
        brief = json.loads(buffer.getvalue())

        active = brief["activeTask"]
        # Canonical state is authoritative; the drift must not surface as a warning
        # in the automatic session brief (doctor keeps its user-invoked diagnostic).
        self.assertNotIn("artifactWarnings", active)
        # The displayed progress step is still normalized to canonical.
        self.assertEqual(active["progress"]["step"], "ready")

    def _write_lease(self, task_id, seconds_from_now):
        ldir = task_state.lease_directory(self.repo, create=True)
        expires = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds_from_now))
        path = ldir / f"{task_id}.json"
        path.write_text(json.dumps({
            "taskId": task_id, "holder": "x", "host": "h", "backend": "local",
            "acquiredAt": task_state.now(), "heartbeatAt": task_state.now(),
            "expiresAt": expires.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        }))
        return path

    def test_doctor_removes_expired_lease(self):
        path = self._write_lease("TASK-1", -10)  # already expired
        task_state.doctor_reclaim_leases(self.repo)
        self.assertFalse(path.exists())

    def test_doctor_keeps_valid_lease(self):
        path = self._write_lease("TASK-1", 300)  # still valid
        task_state.doctor_reclaim_leases(self.repo)
        self.assertTrue(path.exists())

    def test_doctor_lease_cleanup_serializes_on_lease_lock(self):
        # Regression: doctor must hold lease_lock while deciding to delete, so a
        # lease acquired concurrently is not clobbered. While a holder owns the
        # lease_lock and has written a fresh lease, doctor must block (not race
        # ahead and delete), then leave the fresh lease intact.
        if task_state.fcntl is None:
            self.skipTest("requires flock serialization")
        holding, release, done = threading.Event(), threading.Event(), threading.Event()

        def hold():
            with task_state.lease_lock(self.repo, "TASK-1"):
                self._write_lease("TASK-1", 300)  # fresh lease, written under the lock
                holding.set()
                release.wait(5)

        def run_doctor():
            task_state.doctor_reclaim_leases(self.repo)
            done.set()

        holder = threading.Thread(target=hold)
        holder.start()
        try:
            self.assertTrue(holding.wait(5))
            doctor = threading.Thread(target=run_doctor)
            doctor.start()
            time.sleep(0.4)
            self.assertFalse(done.is_set(), "doctor did not wait for lease_lock")
            release.set()
            self.assertTrue(done.wait(5))
            doctor.join(5)
        finally:
            release.set()
            holder.join(5)
        self.assertIsNotNone(task_state.active_lease(self.repo, "TASK-1"),
                             "doctor deleted a concurrently acquired lease")
