"""TASK-336: cross-repo blockedBy sets waitingOn and routes to the upstream peer.

Fixture: repo A holds the downstream task, repo B the upstream one. Both start
as the first task of their repo, so they share an id by construction.
"""
import datetime as dt
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (
    install_fake_github_identity,
    make_temp_repos,
    run_cli,
    task_state,
)

WAIT = "upstream-peer"


def _future():
    moment = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


class PeerWaitBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.a, self.b = make_temp_repos(self.temp.name, 2)
        self.env_a = install_fake_github_identity(self.a)
        self.env_b = install_fake_github_identity(self.b)
        self.mine = run_cli(self.a, "create", "--title", "down", "--type", "feature",
                            "--preset", "full", env=self.env_a).strip()
        self.peer = run_cli(self.b, "create", "--title", "up", "--type", "feature",
                            "--preset", "full", env=self.env_b).strip()
        self.b_root = str(task_state.control_root(self.b))

    def edit(self, repo, task_id, **fields):
        state = task_state.load_state(repo)
        task_state.get_task(state, task_id).update(fields)
        task_state.save_state(repo, state, state["revision"])

    def task(self, repo=None, task_id=None):
        repo = repo or self.a
        return task_state.get_task(task_state.load_state(repo), task_id or self.mine)

    def link(self, direction="downstream", gates=None, repo=None, peer=None, **extra):
        entry = {"repo": repo or self.b_root, "taskId": peer or self.peer,
                 "direction": direction, "contractDependency": False,
                 "gates": gates, **extra}
        self.edit(self.a, self.mine, links=[entry])

    def liveness(self):
        return task_state.task_liveness(self.a, self.task())

    def report(self, *extra):
        return json.loads(run_cli(self.a, "report", "--json", *extra, env=self.env_a))

    def waiting_fixture(self, local_step="plan", peer_step="discuss"):
        self.edit(self.a, self.mine, step=local_step)
        self.edit(self.b, self.peer, step=peer_step)
        self.link()


class PeerWaitingLivenessTest(PeerWaitBase):
    def test_plan_task_waits_on_unmet_peer_and_routes_to_inspection(self):
        # Old code: waitingOn is None and nextCommand is `/axon:plan <id>`.
        self.waiting_fixture()
        liveness = self.liveness()
        self.assertEqual(liveness["waitingOn"], WAIT)
        blocker = liveness["detail"]["blockers"][0]
        self.assertEqual(
            (blocker["taskId"], blocker["repo"], blocker["reasonCode"]),
            (self.peer, self.b_root, "peer-gate-unmet"))
        self.assertEqual(task_state.next_command(self.task(), liveness),
                         f"/axon:task show {self.mine}")

    def test_cleared_when_peer_reaches_required_gate(self):
        # Guard against over-blocking: a wait that never clears also passes the
        # test above, so pin the clearing edge on the same fixture.
        self.waiting_fixture()
        self.edit(self.b, self.peer, step="ready")
        liveness = self.liveness()
        self.assertIsNone(liveness["waitingOn"])
        self.assertEqual(task_state.next_command(self.task(), liveness),
                         f"/axon:work {self.mine}")

    def test_draft_target_plan_uses_spec_predicate(self):
        # draft -> next gated step `plan`, whose default predicate is peer `spec`.
        self.waiting_fixture(local_step="draft", peer_step="draft")
        self.assertEqual(self.liveness()["waitingOn"], WAIT)
        self.edit(self.b, self.peer, step="plan")
        self.assertIsNone(self.liveness()["waitingOn"])

    def test_ready_task_waits_with_scope_approved(self):
        run_cli(self.a, "approval", self.mine, "--gate", "scope", "--decision",
                "approved", "--by", "user", "--note", "s", env=self.env_a)
        self.waiting_fixture(local_step="ready", peer_step="plan")
        liveness = self.liveness()
        self.assertEqual(liveness["waitingOn"], WAIT)
        self.assertEqual(task_state.next_command(self.task(), liveness),
                         f"/axon:task show {self.mine}")

    def test_ship_predicate_for_review_target(self):
        # review -> `ship` gate; liveness for review is dominated by evidence
        # freshness, so pin the predicate through the shared entry helper.
        self.waiting_fixture(local_step="review", peer_step="executing")
        entries = task_state.peer_wait_entries(self.a, self.task())
        self.assertEqual([e["reasonCode"] for e in entries], ["peer-gate-unmet"])
        self.edit(self.b, self.peer, step="ship")
        self.assertEqual(task_state.peer_wait_entries(self.a, self.task()), [])

    def test_no_applicable_gate_does_not_wait(self):
        self.edit(self.a, self.mine, step="plan")
        self.edit(self.b, self.peer, step="discuss")
        self.link(gates={"ship": "ship"})  # nothing for the executing target
        self.assertIsNone(self.liveness()["waitingOn"])

    def test_upstream_direction_link_is_informational(self):
        self.edit(self.a, self.mine, step="plan")
        self.edit(self.b, self.peer, step="discuss")
        self.link(direction="upstream")
        self.assertIsNone(self.liveness()["waitingOn"])

    def test_soft_missing_peer_repo_does_not_wait(self):
        self.edit(self.a, self.mine, step="plan")
        self.link(repo=str(pathlib.Path(self.temp.name) / "gone"))
        self.assertIsNone(self.liveness()["waitingOn"])

    def test_corrupt_peer_state_waits_with_reason_code(self):
        self.waiting_fixture()
        (self.b / ".planning" / "state.json").write_text("{not json", encoding="utf-8")
        liveness = self.liveness()
        self.assertEqual(liveness["waitingOn"], WAIT)
        self.assertEqual(liveness["detail"]["blockers"][0]["reasonCode"],
                         "peer-state-corrupt")

    def test_malformed_link_waits_fail_closed(self):
        self.edit(self.a, self.mine, step="plan",
                  links=[{"repo": self.b_root, "taskId": self.peer}])  # no direction
        liveness = self.liveness()
        self.assertEqual(liveness["waitingOn"], WAIT)
        self.assertEqual(liveness["detail"]["blockers"][0]["reasonCode"], "link-malformed")

    def test_scope_approval_outranks_peer_wait(self):
        # ready without a scope approval: the deeper fact still wins.
        self.waiting_fixture(local_step="ready", peer_step="discuss")
        self.assertEqual(self.liveness()["waitingOn"], "scope-approval")

    def test_foreign_hold_and_paused_outrank_peer_wait_command(self):
        self.waiting_fixture()
        liveness = self.liveness()
        self.assertEqual(
            task_state.next_command(self.task(), liveness, {"kind": "lease"}),
            "/axon:tasks")
        self.assertEqual(
            task_state.next_command({**self.task(), "status": "paused"}, liveness),
            f"/axon:task resume {self.mine}")

    def test_wait_does_not_mutate_status(self):
        self.waiting_fixture()
        self.liveness()
        self.assertEqual(self.task()["status"], "active")
        self.assertEqual(self.task()["step"], "plan")


class PeerSuggestionTest(PeerWaitBase):
    def record(self, **over):
        base = {"repoRoot": self.b_root, "taskId": self.peer,
                "nextCommand": f"/axon:discuss {self.peer}"}
        return {**base, **over}

    def suggestions(self, data):
        return [{k: r.get(k) for k in ("repoRoot", "taskId", "nextCommand")}
                for r in data.get("peerSuggestions", [])]

    def test_report_json_suggests_upstream_with_owning_repo(self):
        self.waiting_fixture(peer_step="discuss")
        data = self.report()
        self.assertEqual(self.suggestions(data), [self.record()])
        row = next(t for t in data["tasks"] if t["id"] == self.mine)
        self.assertEqual(row["waitingOn"], WAIT)
        self.assertEqual(row["nextCommand"], f"/axon:task show {self.mine}")
        # Local suggestion fields are preserved and never name the peer.
        self.assertIsNone(data["suggestedNextTaskId"])

    def test_list_json_and_human_render_peer_absent_from_local_rows(self):
        self.waiting_fixture()
        listed = json.loads(run_cli(self.a, "list", "--json", env=self.env_a))
        self.assertEqual(self.suggestions(listed), [self.record()])
        human = run_cli(self.a, "list", env=self.env_a)
        self.assertIn(self.b_root, human)
        self.assertIn(f"/axon:discuss {self.peer}", human)

    def test_preflight_carries_suggestion_and_waiting_row(self):
        self.waiting_fixture()
        data = json.loads(run_cli(self.a, "preflight", self.mine, env=self.env_a))
        self.assertEqual(self.suggestions(data), [self.record()])
        self.assertEqual(data["requestedTask"]["waitingOn"], WAIT)

    def test_identical_ids_stay_repository_qualified(self):
        # Both tasks are the first of their repo: same id, different owners.
        self.assertEqual(self.mine, self.peer)
        self.waiting_fixture()
        data = self.report()
        self.assertEqual(self.suggestions(data), [self.record()])
        human = run_cli(self.a, "list", env=self.env_a)
        local_row = next(line for line in human.splitlines() if "down" in line)
        self.assertNotIn("←", local_row)

    def test_cleared_dependency_drops_suggestion(self):
        self.waiting_fixture()
        self.edit(self.b, self.peer, step="ready")
        self.assertEqual(self.suggestions(self.report()), [])

    def test_unreadable_or_missing_peer_yields_no_target(self):
        self.waiting_fixture()
        (self.b / ".planning" / "state.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.suggestions(self.report()), [])
        self.link(repo=str(pathlib.Path(self.temp.name) / "gone"))
        self.assertEqual(self.suggestions(self.report()), [])

    def test_inactive_peer_is_not_suggested(self):
        self.waiting_fixture()
        self.edit(self.b, self.peer, status="paused")
        self.assertEqual(self.suggestions(self.report()), [])

    def test_peer_blocked_by_its_own_dependency_is_not_suggested(self):
        self.waiting_fixture(peer_step="discuss")
        dep = run_cli(self.b, "create", "--title", "dep", "--type", "feature",
                      "--preset", "full", env=self.env_b).strip()
        self.edit(self.b, self.peer, dependsOn=[dep])
        self.assertEqual(self.suggestions(self.report()), [])

    def test_peer_with_live_lease_is_not_suggested(self):
        self.waiting_fixture()
        path = task_state.lease_path(self.b, self.peer)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"holder": "someone", "expiresAt": _future()}),
                        encoding="utf-8")
        self.assertEqual(self.suggestions(self.report()), [])

    def test_peer_claimed_by_other_session_is_not_suggested(self):
        self.waiting_fixture()
        path = task_state.claim_path(self.b, self.peer)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"holder": "other", "expiresAt": _future()}),
                        encoding="utf-8")
        self.assertEqual(self.suggestions(self.report("--context", "me")), [])
        # Without a session id nothing is "someone else's" (existing claim rule).
        self.assertEqual(len(self.suggestions(self.report())), 1)


if __name__ == "__main__":
    unittest.main()
