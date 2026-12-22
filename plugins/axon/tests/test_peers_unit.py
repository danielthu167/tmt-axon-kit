"""TASK-272: `axon_state.peers` with fake ports (no git, no engine).

Every case here fails on the pre-change revision with an ImportError: the
module did not exist.
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from axon_state import peers  # noqa: E402


def _ports(states, *, link_roots=(), registry=(), calls=None):
    """Fake ports over an in-memory {root: state} map, counting state loads."""
    calls = calls if calls is not None else []

    def load(root):
        calls.append(str(root))
        value = states.get(str(root))
        if value is None:
            raise SystemExit(1)
        return value

    def read_link(repo, link, cache=None):
        root = link["repo"]
        if cache is not None and root in cache:
            state = cache[root]
        else:
            try:
                state = load(root)
            except SystemExit:
                return {"available": False, "reasonCode": "peer-state-corrupt"}
            if cache is not None:
                cache[root] = state
        task = {t["id"]: t for t in state["tasks"]}.get(link["taskId"])
        if task is None:
            return {"available": False, "reasonCode": "peer-task-missing"}
        return {"available": True, "task": task}

    return peers.PeerPorts(
        control_root=lambda p: pathlib.Path(str(p)), read_link=read_link,
        load_state_quiet=load, mutate_task=None, append_note=None,
        registry_roots=lambda: list(registry), peer_roots=lambda _r: list(link_roots),
        next_command=lambda t: f"/axon:task show {t['id']}", shim="/x/axon-state.cmd")


def _task(tid, **kw):
    return {"id": tid, "title": tid, "status": "active", "step": "plan", **kw}


class ShapeTest(unittest.TestCase):
    def test_reverse_link_inverts_and_marks_mirror(self):
        link = {"repo": "/b", "taskId": "TASK-3", "direction": "downstream",
                "role": None, "scopeSnapshotHash": "x", "contractDependency": True,
                "gates": {"plan": "spec"}}
        mirror = peers.reverse_link("/a", "TASK-1", link, "backend")
        self.assertEqual(mirror["direction"], "upstream")
        self.assertTrue(mirror["contractDependency"])
        self.assertIsNone(mirror["gates"])
        self.assertTrue(mirror["mirrored"])
        # Same schema as a CLI-parsed back-ref, plus `mirrored` only.
        self.assertEqual(set(mirror), set(link) | {"mirrored"})

    def test_mirrored_link_never_gates(self):
        self.assertFalse(peers.is_gating_link({"direction": "downstream", "mirrored": True}))
        self.assertTrue(peers.is_gating_link({"direction": "downstream"}))
        self.assertTrue(peers.is_gating_link("malformed"))

    def test_peer_row_glyphs(self):
        row = peers.peer_row({"repoName": "repoB", "taskId": "TASK-3", "step": "plan",
                              "direction": "downstream", "contract": True,
                              "visibility": "visible"})
        self.assertEqual(row, "↳ repoB TASK-3 plan ⇢contract")
        row = peers.peer_row({"repoName": "repoC", "taskId": "TASK-9", "step": "draft",
                              "direction": None, "unlinked": True,
                              "visibility": "visible"})
        self.assertEqual(row, "↳ repoC TASK-9 draft [unlinked]")


class LinkedPeersTest(unittest.TestCase):
    def test_one_read_per_repo_and_no_duplicate(self):
        states = {"/b": {"tasks": [_task("TASK-1", externalRefNormalized="sms-1"),
                                   _task("TASK-2")]}}
        calls = []
        ports = _ports(states, link_roots=["/b"], calls=calls)
        task = {"id": "TASK-9", "externalRefNormalized": "sms-1", "links": [
            {"repo": "/b", "taskId": "TASK-1", "direction": "upstream"},
            {"repo": "/b", "taskId": "TASK-2", "direction": "downstream"}]}
        result = peers.linked_peers(pathlib.Path("/a"), task, peers.PeerReader(ports))
        self.assertEqual(calls, ["/b"])
        self.assertEqual([(p["taskId"], p["direction"]) for p in result],
                         [("TASK-1", "downstream"), ("TASK-2", "upstream")])

    def test_unreadable_root_is_read_once(self):
        calls = []
        ports = _ports({}, link_roots=["/dead"], calls=calls)
        reader = peers.PeerReader(ports)
        task = {"id": "TASK-9", "externalRefNormalized": "x", "links": []}
        for _ in range(3):
            result = peers.linked_peers(pathlib.Path("/a"), task, reader)
        self.assertEqual(calls, ["/dead"])
        self.assertEqual(result[0]["visibility"], "unknown")

    def test_cap_emits_truncated_marker(self):
        roots = [f"/r{i}" for i in range(peers.MAX_EXTERNAL_REPOS + 1)]
        states = {root: {"tasks": []} for root in roots}
        ports = _ports(states, registry=roots)
        task = {"id": "TASK-9", "externalRefNormalized": "x", "links": []}
        result = peers.linked_peers(pathlib.Path("/a"), task, peers.PeerReader(ports))
        self.assertEqual(result, [{"source": "externalRef", "visibility": "unknown",
                                   "truncated": True, "skipped": 1}])

    def test_downstream_open_keeps_unknown(self):
        rows = [{"direction": "downstream", "status": "active", "visibility": "visible"},
                {"direction": "downstream", "status": "completed", "visibility": "visible"},
                {"direction": "downstream", "status": None, "visibility": "unknown"},
                {"direction": "upstream", "status": "active", "visibility": "visible"}]
        self.assertEqual(len(peers.downstream_open(rows)), 2)


if __name__ == "__main__":
    unittest.main()
