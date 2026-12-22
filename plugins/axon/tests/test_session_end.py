"""TASK-244: `end` wraps up a session in one engine call."""

import json
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = REPO_ROOT / "plugins" / "axon" / "scripts"
SCRIPT = SCRIPTS / "task_state.py"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from axon_state import session_end  # noqa: E402
from task_state_test_helpers import (  # noqa: E402
    init_temp_repo, install_fake_github_identity, task_state)

BLOCK = f"{session_end.SUMMARY_START}\n\nStatus\n: active\n\n{session_end.SUMMARY_END}\n"


class HandoffTextTest(unittest.TestCase):
    def test_markers_match_the_engine(self):
        # A drifted literal would put the handoff inside the owned block.
        self.assertEqual(session_end.SUMMARY_START, task_state.SUMMARY_START)
        self.assertEqual(session_end.SUMMARY_END, task_state.SUMMARY_END)

    def test_upsert_keeps_only_the_latest_and_never_touches_the_block(self):
        text = "# T summary\n\n" + BLOCK
        once = session_end.upsert_handoff(text, "## Handoff\n\n- Note: first\n")
        twice = session_end.upsert_handoff(once, "## Handoff\n\n- Note: second\n")
        self.assertEqual(twice.count("## Handoff"), 1)
        self.assertNotIn("first", twice)
        self.assertIn("second", twice)
        self.assertIn(BLOCK, twice)
        self.assertGreater(twice.index("## Handoff"), twice.index(session_end.SUMMARY_END))

    def test_upsert_keeps_a_human_section_after_the_handoff(self):
        text = "# T\n\n" + BLOCK + "\n## Handoff\n\n- old\n\n## Notes\n\nkeep me\n"
        out = session_end.upsert_handoff(text, "## Handoff\n\n- new\n")
        self.assertIn("## Notes\n\nkeep me", out)
        self.assertNotIn("- old", out)

    def test_render_flattens_the_note_and_marks_missing_artifacts(self):
        base = pathlib.Path(tempfile.mkdtemp())
        (base / "brief.md").write_text("x")
        artifacts = session_end.artifact_entries(["brief.md", "gone.md"], base)
        self.assertEqual(artifacts, ["brief.md", "gone.md (missing)"])
        section = session_end.render_handoff(
            at="2026-09-27T00:00:00Z", context="claude:a", git=[{
                "branch": "feat/x", "head": "a" * 40, "base": "main",
                "commitsSinceBase": 2, "state": "dirty", "changedFiles": 1,
                "worktree": "/w"}],
            interrupted="interrupted: ready (attempt 1) must be rerun",
            note="line1\nline2 <!-- x -->", artifacts=artifacts,
            resume="/axon:task resume TASK-001")
        self.assertTrue(section.startswith("## Handoff\n"))
        self.assertIn("line1 line2", section)
        self.assertNotIn("<!--", section)
        self.assertIn("+2 commits", section)
        self.assertIn("gone.md (missing)", section)
        self.assertIn("`/axon:task resume TASK-001`", section)
        unknown = session_end.git_text({"branch": "b", "head": "h", "base": None,
                                        "commitsSinceBase": None, "state": "clean"})
        self.assertIn("+? commits", unknown)
        self.assertNotIn("None", unknown)
        self.assertEqual(session_end.interrupted_label("ready", 1),
                         "interrupted: ready (attempt 1) must be rerun")


A = "claude:aaaaaaaaaaaaaaaa"
B = "codex:bbbbbbbbbbbbbbbb"


def run(root, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(root), *args],
                          capture_output=True, text=True)


def ok(root, *args):
    result = run(root, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout


def new_repo(base, name):
    root = init_temp_repo(base, name)
    install_fake_github_identity(root)
    return root


def create(root, slug):
    return ok(root, "create", "--title", slug, "--slug", slug,
              "--preset", "fast-track").strip().splitlines()[-1]


def task(root, task_id):
    state = json.loads((root / ".planning" / "state.json").read_text())
    return next(t for t in state["tasks"] if t["id"] == task_id)


def runtime(root, kind, task_id):
    return root / ".planning" / "runtime" / kind / f"{task_id}.json"


def summary_path(root, task_id):
    return root / ".planning" / "tasks" / task_id / "summary.md"


def file_bytes(path):
    return path.read_bytes() if path.exists() else None


class EndFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.a = new_repo(self._tmp.name, "a")
        self.b = new_repo(self._tmp.name, "b")
        self.mine = create(self.a, "mine-work")
        self.theirs = create(self.a, "their-work")
        self.peer = create(self.b, "peer-work")
        ws = task(self.a, self.mine)["workspace"]
        subprocess.run(["git", "-C", str(self.a), "worktree", "add", "-q",
                        str(self.a / ws["worktree"]), "-b", ws["branch"]], check=True)
        (self.a / ws["worktree"] / "base.txt").write_text("changed")
        ok(self.a, "transition", self.mine, "--to", "ready", "--force")
        ok(self.a, "lease", self.mine, "acquire", "--holder", A, "--context", A,
           "--scope", "worktree")
        ok(self.a, "run", self.mine, "start")
        ok(self.a, "run", self.mine, "attempt")
        ok(self.a, "lease", self.theirs, "acquire", "--holder", B, "--context", B,
           "--scope", "worktree")
        ok(self.a, "update", self.mine, "--link-to", f"{self.b}|{self.peer}|downstream")
        ok(self.b, "lease", self.peer, "claim", "--holder", A, "--context", A)

    def tearDown(self):
        self._tmp.cleanup()


class EndEngineTest(EndFixture):
    def test_end_wraps_up_every_task_this_session_holds(self):
        rows = json.loads(ok(self.a, "end", "--context", A, "--note", "sub-agent X may run",
                             "--json"))
        got = {(pathlib.Path(r["repo"]).resolve(), r["taskId"]): r for r in rows}
        self.assertEqual(set(got), {(self.a.resolve(), self.mine), (self.b.resolve(), self.peer)})
        mine = got[(self.a.resolve(), self.mine)]
        self.assertEqual(mine["interrupted"], "interrupted: ready (attempt 1) must be rerun")
        self.assertEqual(json.loads(runtime(self.a, "runs", self.mine).read_text())["status"], "stopped")
        self.assertEqual(mine["git"][0]["state"], "dirty")
        self.assertEqual(len(mine["git"][0]["head"]), 40)
        self.assertTrue(mine["released"]["lease"] and mine["paused"])
        self.assertFalse(runtime(self.a, "leases", self.mine).exists())
        self.assertFalse(runtime(self.b, "claims", self.peer).exists())
        self.assertEqual(task(self.a, self.mine)["status"], "paused")
        self.assertEqual(task(self.b, self.peer)["status"], "paused")
        self.assertIn("handoff", [c.get("kind") for c in task(self.a, self.mine)["checkpoints"]
                                  if isinstance(c, dict)])
        # Foreign lease and task untouched.
        self.assertEqual(json.loads(runtime(self.a, "leases", self.theirs).read_text())["holder"], B)
        self.assertEqual(task(self.a, self.theirs)["status"], "active")
        self.assertEqual(set(rows[0]) >= {"taskId", "status", "step", "git", "interrupted",
                                          "released", "paused", "resumeCommand", "error"}, True)

    def test_handoff_survives_a_later_summary_refresh(self):
        ok(self.a, "end", "--context", A, "--note", "keep-this-note")
        ok(self.a, "note", self.mine, "after end")
        summary = (self.a / ".planning" / "tasks" / self.mine / "summary.md").read_text()
        self.assertIn("## Handoff", summary)
        self.assertIn("keep-this-note", summary)
        self.assertIn("after end", summary)  # refresh really ran (Latest note)

    def test_dry_run_mutates_nothing(self):
        before = (self.a / ".planning" / "state.json").read_bytes()
        summary_before = file_bytes(summary_path(self.a, self.mine))
        rows = json.loads(ok(self.a, "end", "--context", A, "--dry-run", "--json"))
        self.assertIn("pause", next(r for r in rows if r["taskId"] == self.mine)["actions"])
        self.assertEqual((self.a / ".planning" / "state.json").read_bytes(), before)
        self.assertTrue(runtime(self.a, "leases", self.mine).exists())
        self.assertTrue(runtime(self.b, "claims", self.peer).exists())
        self.assertEqual(json.loads(runtime(self.a, "runs", self.mine).read_text())["status"],
                         "running")
        self.assertEqual(file_bytes(summary_path(self.a, self.mine)), summary_before)

    def test_end_keeps_the_pending_decision_as_it_was(self):
        summary = summary_path(self.a, self.mine)
        if not summary.exists():
            summary.write_text(f"# {self.mine} summary\n\n")
        ok(self.a, "checkpoint", self.mine, "--kind", "spec_ready", "--artifacts",
           str(summary), "--pending-decision", '{"kind":"spec"}')
        before = task(self.a, self.mine).get("pendingDecision")
        self.assertEqual(before["kind"], "spec")
        self.assertTrue(before.get("checkpointId"))
        ok(self.a, "end", self.mine, "--context", A, "--json")
        self.assertEqual(task(self.a, self.mine).get("pendingDecision"), before)

    def test_end_without_pending_decision_leaves_none(self):
        self.assertFalse(task(self.a, self.mine).get("pendingDecision"))
        ok(self.a, "end", self.mine, "--context", A, "--json")
        self.assertFalse(task(self.a, self.mine).get("pendingDecision"))

    def test_empty_set_exits_zero(self):
        result = run(self.a, "end", "--context", "claude:cccccccccccccccc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nothing to end", result.stdout)

    def test_named_foreign_task_is_skipped_and_one_failure_does_not_stop_the_loop(self):
        result = run(self.a, "end", self.theirs, "TASK-999", self.mine, "--context", A, "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        rows = {r["taskId"]: r for r in json.loads(result.stdout)}
        self.assertEqual(rows[self.theirs]["outcome"], "skipped")
        self.assertEqual(rows["TASK-999"]["outcome"], "failed")
        self.assertEqual(rows[self.mine]["outcome"], "ended")
        self.assertTrue(runtime(self.a, "leases", self.theirs).exists())

    def test_context_is_required_without_ids(self):
        result = run(self.a, "end")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--context", result.stderr)

    def test_non_active_task_releases_own_lease_without_pausing(self):
        ok(self.a, "run", self.mine, "stop", "--reason", "test")
        ok(self.a, "pause", self.mine)
        planned = json.loads(ok(self.a, "end", self.mine, "--context", A,
                                "--dry-run", "--json"))[0]
        self.assertIn("release-lease", planned["actions"])
        self.assertNotIn("pause", planned["actions"])
        result = json.loads(ok(self.a, "end", self.mine, "--context", A,
                               "--artifact", "nowhere/brief.md", "--json"))[0]
        self.assertEqual(result["outcome"], "ended")
        self.assertFalse(result["paused"])
        # Our own hold is released even though the task is not active.
        self.assertTrue(result["released"]["lease"])
        self.assertFalse(runtime(self.a, "leases", self.mine).exists())
        self.assertEqual(task(self.a, self.mine)["status"], "paused")
        summary = (self.a / ".planning" / "tasks" / self.mine / "summary.md").read_text()
        self.assertIn("nowhere/brief.md (missing)", summary)
        self.assertIn("handoff", [c.get("kind") for c in task(self.a, self.mine)["checkpoints"]
                                  if isinstance(c, dict)])

    def test_blocked_task_releases_own_claim_and_stays_blocked(self):
        blocked = create(self.a, "blocked-work")
        ok(self.a, "lease", blocked, "claim", "--holder", A, "--context", A)
        ok(self.a, "block", blocked, "--reason", "waiting")
        planned = json.loads(ok(self.a, "end", blocked, "--context", A,
                                "--dry-run", "--json"))[0]
        self.assertIn("release-claim", planned["actions"])
        row = json.loads(ok(self.a, "end", blocked, "--context", A, "--json"))[0]
        self.assertEqual(row["outcome"], "ended")
        self.assertTrue(row["released"]["claim"])
        self.assertFalse(row["paused"])
        self.assertFalse(runtime(self.a, "claims", blocked).exists())
        self.assertEqual(task(self.a, blocked)["status"], "blocked")

    def test_missing_worktree_is_recorded_not_failed(self):
        ws = task(self.a, self.mine)["workspace"]
        subprocess.run(["git", "-C", str(self.a), "worktree", "remove", "--force",
                        str(self.a / ws["worktree"])], check=True)
        row = json.loads(ok(self.a, "end", self.mine, "--context", A, "--json"))[0]
        self.assertEqual(row["outcome"], "ended")
        self.assertEqual(row["git"][0]["state"], "missing")

    def test_corrupt_lease_is_skipped_and_left_in_place(self):
        path = runtime(self.a, "leases", self.theirs)
        for body in ("{not json", "{}", '{"holder": "x"}'):
            with self.subTest(body=body):
                path.write_text(body)
                for extra in (("--dry-run",), ()):
                    rows = json.loads(ok(self.a, "end", self.theirs, "--context", A,
                                         *extra, "--json"))
                    self.assertEqual(rows[0]["outcome"], "skipped")
                    self.assertEqual(path.read_text(), body)
                    self.assertEqual(task(self.a, self.theirs)["status"], "active")

    def test_focus_only_task_is_picked_up(self):
        focused = create(self.a, "focus-only")
        ok(self.a, "select", focused, "--context", A)
        rows = json.loads(ok(self.a, "end", "--context", A, "--json"))
        self.assertIn(focused, {r["taskId"] for r in rows})
        self.assertEqual(task(self.a, focused)["status"], "paused")

    def test_task_claimed_by_another_context_is_skipped(self):
        other = create(self.a, "claimed-elsewhere")
        ok(self.a, "lease", other, "claim", "--holder", B, "--context", B)
        row = json.loads(ok(self.a, "end", other, "--context", A, "--json"))[0]
        self.assertEqual(row["outcome"], "skipped")
        self.assertEqual(task(self.a, other)["status"], "active")
        self.assertTrue(runtime(self.a, "claims", other).exists())

    def _handoff_count(self, root, task_id):
        return [c.get("kind") for c in task(root, task_id).get("checkpoints") or []
                if isinstance(c, dict)].count("handoff")

    def test_corrupt_lease_without_context_is_skipped_and_left_in_place(self):
        path = runtime(self.a, "leases", self.theirs)
        for body in ("{not json", "{}"):
            with self.subTest(body=body):
                path.write_text(body)
                row = json.loads(ok(self.a, "end", self.theirs, "--json"))[0]
                self.assertEqual(row["outcome"], "skipped")
                self.assertEqual(path.read_text(), body)
                self.assertEqual(self._handoff_count(self.a, self.theirs), 0)
                self.assertEqual(task(self.a, self.theirs)["status"], "active")

    def test_live_lease_without_context_is_skipped(self):
        row = json.loads(ok(self.a, "end", self.mine, "--json"))[0]
        self.assertEqual(row["outcome"], "skipped")
        self.assertTrue(runtime(self.a, "leases", self.mine).exists())
        self.assertEqual(self._handoff_count(self.a, self.mine), 0)


class EndDocContractTest(unittest.TestCase):
    def test_task_md_documents_end_with_single_command_fences(self):
        text = (REPO_ROOT / "plugins" / "axon" / "commands" / "task.md").read_text()
        self.assertIn("- `end [TASK-NNN ...] [--note", text)
        section = text[text.index("- `end [TASK-NNN"):]
        section = section[:section.index("\n- `", 5)]
        for needle in ("--context <session>", "--artifact", "host tool", "no confirm",
                       "--dry-run", "never claims"):
            self.assertIn(needle, section)
        fences = section.split("```text\n")[1:]
        self.assertTrue(fences)
        for fence in fences:
            body = fence.split("```", 1)[0].strip()
            self.assertEqual(len(body.splitlines()), 1, body)
            # Placeholders like <session> contain '>'; ban only redirects.
            self.assertNotRegex(re.sub(r"<[^<>\s]+>", "", body), r">")
            self.assertIn(" end --context <session>", body)


class EndInProcessTest(EndFixture):
    def test_failed_pause_keeps_lease_and_claim(self):
        # Pause must run before releases: if it fails, the session still holds the task.
        with mock.patch.object(task_state, "cmd_pause", side_effect=SystemExit(1)):
            mine = task_state._end_one(self.a, self.mine, A, None, [], False)
            peer = task_state._end_one(self.b, self.peer, A, None, [], False)
        self.assertEqual(mine["outcome"], "failed")
        self.assertEqual(peer["outcome"], "failed")
        self.assertTrue(runtime(self.a, "leases", self.mine).exists())
        self.assertTrue(runtime(self.b, "claims", self.peer).exists())
        self.assertFalse(mine["released"]["lease"] or peer["released"]["claim"])

    def test_handoff_is_written_inside_a_planning_mutation(self):
        depth = [0]
        seen: list[int] = []
        real_mutation = task_state.planning_mutation
        real_upsert = session_end.upsert_handoff

        def counting_mutation(*args, **kwargs):
            inner = real_mutation(*args, **kwargs)

            class Wrap:
                def __enter__(self_inner):
                    ctx = inner.__enter__()
                    depth[0] += 1
                    return ctx

                def __exit__(self_inner, *exc):
                    depth[0] -= 1
                    return inner.__exit__(*exc)
            return Wrap()

        def recording_upsert(*args, **kwargs):
            seen.append(depth[0])
            return real_upsert(*args, **kwargs)

        with mock.patch.object(task_state, "planning_mutation", counting_mutation), \
                mock.patch.object(task_state.session_end, "upsert_handoff", recording_upsert):
            row = task_state._end_one(self.a, self.mine, A, "n", [], False)
        self.assertEqual(row["outcome"], "ended", row["error"])
        self.assertEqual(len(seen), 1)
        self.assertGreater(seen[0], 0)
        summary = summary_path(self.a, self.mine).read_text()
        self.assertIn("## Handoff", summary)
