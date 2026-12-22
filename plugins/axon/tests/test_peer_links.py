"""TASK-272: cross-repo sibling visibility, driven through the real CLI.

Three temp repos (A, B, C) per case. Each test names why it fails on the
pre-change revision.
"""

import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.co",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.co",
}


class _ThreeRepoFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name).resolve()
        self._env = {k: os.environ.get(k) for k in (*GIT_ENV, "AXON_KIT_HOME")}
        os.environ.update(GIT_ENV)
        # A fresh kit home per test: the workspace registry must not leak between cases.
        os.environ["AXON_KIT_HOME"] = str(root / "kit-home")
        self.a, self.b, self.c = root / "repoA", root / "repoB", root / "repoC"
        for repo in (self.a, self.b, self.c):
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            with contextlib.redirect_stdout(io.StringIO()):
                task_state.cmd_init(task_state.argparse.Namespace(repo=str(repo)))

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            task_state.main(list(argv))
        self.last_stderr = err.getvalue()
        return out.getvalue()

    def create(self, repo, title, *extra):
        return self.run_main("--repo", str(repo), "create", "--title", title,
                             "--preset", "fast-track", *extra).strip().splitlines()[0]

    def task(self, repo, task_id):
        state = json.loads((repo / ".planning" / "state.json").read_text())
        return {t["id"]: t for t in state["tasks"]}[task_id]

    def links_of(self, repo, task_id):
        return self.task(repo, task_id).get("links") or []

    def pair(self, contract=True):
        """B is the downstream stub of coordinator A (the real coordinator flow)."""
        a_id = self.create(self.a, "Root work")
        spec = f"{self.a}|{a_id}|downstream" + ("|contract" if contract else "")
        b_id = self.create(self.b, "Leaf work", "--link-to", spec)
        return a_id, b_id


class ReverseWriteTest(_ThreeRepoFixture):
    def test_create_writes_reverse_once(self):
        # Fails today: A's links stay [] after B's create.
        a_id, b_id = self.pair()
        [mirror] = self.links_of(self.a, a_id)
        self.assertEqual((mirror["repo"], mirror["taskId"]), (str(self.b), b_id))
        self.assertTrue(mirror["mirrored"])
        self.assertEqual(mirror["direction"], "upstream")
        self.assertTrue(mirror["contractDependency"])
        self.assertIsNone(mirror["gates"])
        # Re-running the same link is a no-op on both sides.
        self.run_main("--repo", str(self.b), "update", b_id, "--link-to",
                      f"{self.a}|{a_id}|downstream|contract")
        self.assertEqual(len(self.links_of(self.a, a_id)), 1)
        self.assertEqual(len(self.links_of(self.b, b_id)), 1)
        # An explicit link on A replaces its mirror; B's agreeing entry is left alone.
        self.run_main("--repo", str(self.a), "update", a_id, "--link-to",
                      f"{self.b}|{b_id}|upstream|contract")
        [explicit] = self.links_of(self.a, a_id)
        self.assertNotIn("mirrored", explicit)
        self.assertNotIn("warning", self.last_stderr)
        self.assertEqual(len(self.links_of(self.b, b_id)), 1)

    def test_operation_id_replay_is_idempotent(self):
        a_id = self.create(self.a, "Root work")
        spec = f"{self.a}|{a_id}|downstream"
        b_id = self.create(self.b, "Leaf", "--link-to", spec, "--operation-id", "op-1")
        again = self.create(self.b, "Leaf", "--link-to", spec, "--operation-id", "op-1")
        self.assertEqual(b_id, again)
        self.assertEqual(len(self.links_of(self.a, a_id)), 1)

    def test_disagreeing_update_warns_and_doctor_flags_mismatch(self):
        a_id, b_id = self.pair()
        self.run_main("--repo", str(self.a), "update", a_id, "--link-to",
                      f"{self.b}|{b_id}|upstream")
        self.assertIn("is hand-authored; left unchanged", self.last_stderr)
        self.assertTrue(self.links_of(self.b, b_id)[0]["contractDependency"])
        codes = {i["code"] for i in task_state.doctor_data(self.a)["issues"]}
        self.assertIn("link-mismatch", codes)

    def test_unreachable_peer_keeps_local_link(self):
        a_id = self.create(self.a, "Root work")
        (self.a / ".planning" / "state.json").write_text("{ not json")
        b_id = self.create(self.b, "Leaf", "--link-to", f"{self.a}|{a_id}|downstream")
        self.assertEqual(len(self.links_of(self.b, b_id)), 1)
        self.assertIn("warning: reverse link not written on repoA", self.last_stderr)
        self.assertIn(f"update {a_id} --link-to \"{self.b}|{b_id}|upstream\"",
                      self.last_stderr)

    def test_unlink_removes_both_sides(self):
        # Fails today: the peer keeps its entry and only a hint is printed.
        a_id, b_id = self.pair()
        self.assertEqual(len(self.links_of(self.a, a_id)), 1)
        self.run_main("--repo", str(self.b), "update", b_id, "--unlink",
                      f"{self.a}|{a_id}")
        self.assertEqual(self.links_of(self.a, a_id), [])
        self.assertEqual(self.links_of(self.b, b_id), [])
        self.assertNotIn("peer still links back", self.last_stderr)


class GateTest(_ThreeRepoFixture):
    def test_mirrored_contract_link_does_not_gate_upstream(self):
        # Mutation: without `is_gating_link` in the gates, the mirrored contract
        # entry makes B required for A's ship evidence.
        a_id, _b_id = self.pair()
        task = self.task(self.a, a_id)
        affected = task_state.affected_repositories(self.a, task, [], cache={})
        self.assertFalse(affected["crossRepoRequired"])
        self.assertEqual(task_state.cross_repo_blockers(self.a, task, cache={}), [])
        block = task_state.preflight_include_blocks(self.a, task, ["crossRepo"])
        self.assertEqual(block["crossRepo"]["blockers"], [])


    def test_mirrored_downstream_link_does_not_block(self):
        # B declares itself upstream of A, so A's mirror is `downstream` -- the one
        # direction `cross_repo_blockers` evaluates. B sits at draft, so the ship
        # predicate is unmet: the same entry WITHOUT `mirrored` must block, and the
        # mirror must not. Mutation: dropping the filter in cross_repo_blockers fails.
        a_id = self.create(self.a, "Root")
        self.create(self.b, "Leaf", "--link-to", f"{self.a}|{a_id}|upstream")
        task = self.task(self.a, a_id)
        [mirror] = task["links"]
        self.assertEqual((mirror["direction"], mirror["mirrored"]), ("downstream", True))
        explicit = {**task, "links": [{k: v for k, v in mirror.items() if k != "mirrored"}]}
        self.assertTrue(any(e["blocking"] for e in task_state.cross_repo_blockers(
            self.a, explicit, cache={}, target_step="ship")))
        self.assertEqual(task_state.cross_repo_blockers(
            self.a, task, cache={}, target_step="ship"), [])

    def test_mirror_write_keeps_evidence_binding(self):
        # A mirror landing on A must not stale A's evidence. Mutation: dropping the
        # filter in evidence_binding_snapshot changes the `links` field.
        a_id = self.create(self.a, "Root")
        workspace = {"headSha": "h", "baseSha": "b"}
        before = task_state.evidence_binding_snapshot(
            self.a, self.task(self.a, a_id), workspace, ["review"])
        self.create(self.b, "Leaf", "--link-to", f"{self.a}|{a_id}|downstream|contract")
        self.assertEqual(len(self.links_of(self.a, a_id)), 1)
        after = task_state.evidence_binding_snapshot(
            self.a, self.task(self.a, a_id), workspace, ["review"])
        self.assertEqual(before, after)


class VisibilityTest(_ThreeRepoFixture):
    def test_list_and_brief_show_peers(self):
        # Fails today: there is no `peers` key and no sibling row.
        a_id = self.create(self.a, "Root", "--external-ref", "SMS-1")
        b_id = self.create(self.b, "Leaf", "--link-to", f"{self.a}|{a_id}|downstream")
        c_id = self.create(self.c, "Other", "--external-ref", "SMS-1")
        self.run_main("--repo", str(self.a), "link", "add", "--peer", str(self.c),
                      "--role", "frontend", "--self-role", "backend")
        payload = json.loads(self.run_main("--repo", str(self.a), "list", "--json"))
        [task] = [t for t in payload["tasks"] if t["id"] == a_id]
        by_source = {(p["source"], p.get("taskId")): p for p in task["peers"]}
        self.assertEqual(by_source[("link", b_id)]["direction"], "downstream")
        self.assertTrue(by_source[("externalRef", c_id)]["unlinked"])
        text = self.run_main("--repo", str(self.a), "list")
        self.assertIn("↳ repoB", text)
        self.assertIn("[unlinked]", text)
        self.run_main("--repo", str(self.a), "select", a_id)
        brief = json.loads(self.run_main("--repo", str(self.a), "session-brief", "--json"))
        self.assertTrue(brief["activeTask"]["peers"])

    def test_preflight_lists_open_downstream_peer(self):
        # Fails today: `downstreamPeers` is absent; also fails if the stored
        # direction is not inverted (A holds `upstream`, so B is downstream).
        a_id = self.create(self.a, "Root")
        b_id = self.create(self.b, "Leaf")
        self.run_main("--repo", str(self.a), "update", a_id, "--link-to",
                      f"{self.b}|{b_id}|upstream|contract")
        task = self.task(self.a, a_id)
        block = task_state.preflight_include_blocks(self.a, task, ["crossRepo"])
        [peer] = block["crossRepo"]["downstreamPeers"]
        self.assertEqual(peer["taskId"], b_id)
        self.assertEqual(peer["step"], self.task(self.b, b_id)["step"])


class DoctorTest(_ThreeRepoFixture):
    def _hand_link(self, repo, task_id, entry):
        path = repo / ".planning" / "state.json"
        state = json.loads(path.read_text())
        for t in state["tasks"]:
            if t["id"] == task_id:
                t.setdefault("links", []).append(entry)
        path.write_text(json.dumps(state))

    def test_one_sided_and_unreadable(self):
        a_id = self.create(self.a, "Root")
        b_id = self.create(self.b, "Leaf")
        self._hand_link(self.a, a_id, {"repo": str(self.b), "taskId": b_id,
                                       "direction": "upstream"})
        self._hand_link(self.a, a_id, {"repo": str(self.c.parent / "gone"),
                                       "taskId": "TASK-1", "direction": "upstream"})
        issues = task_state.doctor_data(self.a)["issues"]
        codes = [i["code"] for i in issues]
        self.assertEqual(codes.count("link-one-sided"), 1)
        self.assertEqual(codes.count("link-peer-unreadable"), 1)
        [one] = [i for i in issues if i["code"] == "link-one-sided"]
        self.assertIn("--link-to", one["fix"])


class NotifyTest(_ThreeRepoFixture):
    def test_notify_twice_writes_one_note(self):
        # Fails today: the function is absent; a random operationId would give 2 notes.
        a_id = self.create(self.a, "Root")
        b_id = self.create(self.b, "Leaf")
        self.run_main("--repo", str(self.a), "update", a_id, "--link-to",
                      f"{self.b}|{b_id}|upstream|contract")
        before = self.task(self.b, b_id)
        task = {**self.task(self.a, a_id), "prRef": "https://example/mr/1"}
        first = task_state.notify_downstream_peers_for(self.a, task)
        task_state.notify_downstream_peers_for(self.a, task)
        self.assertEqual([p["taskId"] for p in first["notified"]], [b_id])
        events = [json.loads(line) for line in
                  (self.b / ".planning" / "tasks" / b_id / "events.jsonl")
                  .read_text().splitlines()]
        notes = [e for e in events if e["type"] == "note"]
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0]["message"].startswith("upstream repoA"))
        after = self.task(self.b, b_id)
        self.assertEqual(after["step"], before["step"])
        self.assertEqual(after.get("approvals"), before.get("approvals"))

    def test_notify_failure_is_a_warning(self):
        a_id = self.create(self.a, "Root")
        b_id = self.create(self.b, "Leaf")
        self.run_main("--repo", str(self.a), "update", a_id, "--link-to",
                      f"{self.b}|{b_id}|upstream")
        with mock.patch.object(task_state, "_peer_append_note",
                               side_effect=SystemExit(1)):
            result = task_state.notify_downstream_peers_for(
                self.a, self.task(self.a, a_id))
        self.assertEqual(result["notified"], [])
        self.assertTrue(result["warnings"])


import test_ship_l3_gate  # noqa: E402
from test_ship_l3_gate import _ShipGateHarness  # noqa: E402


class NotifyWiringTest(_ShipGateHarness, unittest.TestCase):
    # Borrowed, not inherited: subclassing the integration TestCase would re-run
    # all of its tests under this module.
    ship_to_merged = test_ship_l3_gate.ShipL3GateIntegrationTest.ship_to_merged

    """The inline hook runs once on pr-merged and never on merge-local. Fails today:
    `notify_downstream_peers_for` does not exist, so the patch target is missing."""

    FAKE = {"notified": [{"repo": "/x/repoB", "taskId": "TASK-7", "step": "plan",
                          "nextCommand": "/axon:plan TASK-7"}], "warnings": []}

    def test_pr_merged_calls_hook_and_payload_carries_notified_peers(self):
        out = io.StringIO()
        with mock.patch.object(task_state, "notify_downstream_peers_for",
                               return_value=self.FAKE) as hook:
            self.ship_to_merged(ship_l3_stdout=out)
        self.assertEqual(hook.call_count, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["notifiedPeers"], self.FAKE["notified"])

    def test_merge_local_never_calls_hook(self):
        self.configure_remote()
        self.drive_to_ship(separate_worktree=True)
        self.commit_task_change_and_refresh_ship_evidence()
        self.git("merge", "--no-ff", "-m", "merge task", "task/TASK-1")
        self.git("push", "-q", "origin", "main")
        with mock.patch.object(task_state, "notify_downstream_peers_for",
                               return_value=self.FAKE) as hook:
            self.ship("merge-local")
        self.assertEqual(hook.call_count, 0)


if __name__ == "__main__":
    unittest.main()
