import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(pathlib.Path(__file__).parent))

from axon_state import links  # noqa: E402
import task_state  # noqa: E402
import task_state_test_helpers as helpers  # noqa: E402
from unittest import mock


class LinksTest(unittest.TestCase):
    def test_load_missing_returns_empty(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / ".planning").mkdir()
            data = links.load_links(root)
            self.assertEqual(data, {"version": 1, "peers": []})

    def test_add_peer_idempotent_and_sorted(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / ".planning").mkdir()
            links.add_peer(root, role="frontend", path="../fe", name="FE", order=2)
            links.add_peer(root, role="backend", path="../be", name="BE", order=1)
            # re-add updates, not duplicates
            links.add_peer(root, role="backend", path="../be", name="BE NestJS", order=1)
            data = links.load_links(root)
            self.assertEqual(len(data["peers"]), 2)
            self.assertEqual(
                [p["role"] for p in links.sorted_peers(data)], ["backend", "frontend"]
            )
            be = [p for p in data["peers"] if p["role"] == "backend"][0]
            self.assertEqual(be["name"], "BE NestJS")

    def test_sorted_peers_role_fallback_when_no_order(self):
        data = {
            "version": 1,
            "peers": [
                {"role": "frontend", "path": "/fe", "name": "FE", "order": None},
                {"role": "backend", "path": "/be", "name": "BE", "order": None},
            ],
        }
        self.assertEqual(
            [p["role"] for p in links.sorted_peers(data)], ["backend", "frontend"]
        )

    def test_sorted_peers_unknown_role_falls_back_to_99_stable(self):
        data = {
            "version": 1,
            "peers": [
                {"role": "mystery", "path": "/m", "name": "M", "order": None},
                {"role": "backend", "path": "/be", "name": "BE", "order": None},
                {"role": "other", "path": "/o", "name": "O", "order": None},
            ],
        }
        self.assertEqual(
            [p["role"] for p in links.sorted_peers(data)],
            ["backend", "mystery", "other"],
        )

    def test_remove_peer(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / ".planning").mkdir()
            links.add_peer(root, role="backend", path="../be", name="BE", order=1)
            resolved = links.resolve_peer_path(root, "../be")
            removed = links.remove_peer(root, str(resolved))
            self.assertTrue(removed)
            data = links.load_links(root)
            self.assertEqual(data["peers"], [])
            # removing again returns False (no-op, no crash)
            self.assertFalse(links.remove_peer(root, str(resolved)))

    def test_resolve_peer_path_absolute_and_relative(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / ".planning").mkdir()
            rel = links.resolve_peer_path(root, "../peer")
            self.assertTrue(rel.is_absolute())
            self.assertEqual(rel, (root / "../peer").resolve())

            abs_input = str((root / "peer2").resolve())
            absolute = links.resolve_peer_path(root, abs_input)
            self.assertEqual(str(absolute), abs_input)

    def test_save_links_atomic_no_leftover_tmp(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / ".planning").mkdir()
            links.save_links(root, {"version": 1, "peers": []})
            planning_dir = root / ".planning"
            leftovers = [p for p in planning_dir.iterdir() if p.name != "links.json"]
            self.assertEqual(leftovers, [])
            self.assertTrue((planning_dir / "links.json").exists())

    def test_affected_repositories_requires_explicit_contract_or_scope_overlap(self):
        # Scope overlap counts only inside the owner's repo (TASK-426); `/peer` is
        # another repo, so its overlapping scope must not add it.
        task = {"id": "TASK-1", "links": [
            {"repo": "/owner", "taskId": "TASK-4", "direction": "upstream"},
            {"repo": "/peer", "taskId": "TASK-2", "direction": "upstream"},
            {"repo": "/contract", "taskId": "TASK-3", "direction": "upstream",
             "contractDependency": True},
        ]}
        scoped = {"available": True, "task": {"fileScope": ["src/contract.py"]},
                  "fileScope": ["src/contract.py"]}
        with mock.patch.object(task_state, "resolve_link_target",
                               side_effect=[scoped, scoped, scoped]):
            result = task_state.affected_repositories(
                pathlib.Path("/owner"), task, ["src/contract.py"])
        self.assertTrue(result["crossRepoRequired"])
        self.assertEqual([(x["reasonCode"], x["taskId"]) for x in result["affectedRepos"]],
                         [("owner", "TASK-1"), ("linked-scope-overlap", "TASK-4"),
                          ("linked-contract", "TASK-3")])

    def test_cross_repo_scope_overlap_without_contract_does_not_gate(self):
        task = {"id": "TASK-1", "links": [
            {"repo": "/peer", "taskId": "TASK-2", "direction": "downstream"}]}
        with mock.patch.object(task_state, "resolve_link_target", return_value={
                "available": True, "task": {"fileScope": ["src/**"]},
                "fileScope": ["src/**"]}):
            result = task_state.affected_repositories(
                pathlib.Path("/owner"), task, ["src/app.py"])
        self.assertFalse(result["crossRepoRequired"])
        self.assertEqual([x["reasonCode"] for x in result["affectedRepos"]], ["owner"])

    def test_affected_repositories_reports_unresolvable_peer_without_expanding_set(self):
        task = {"id": "TASK-1", "links": [
            {"repo": "/missing", "taskId": "TASK-2", "direction": "downstream"}
        ]}
        with mock.patch.object(task_state, "resolve_link_target",
                               return_value={"available": False,
                                             "reasonCode": "peer-repo-missing"}):
            result = task_state.affected_repositories(pathlib.Path("/owner"), task)
        self.assertFalse(result["crossRepoRequired"])
        self.assertEqual(len(result["affectedRepos"]), 1)
        self.assertEqual(result["unresolvable"][0]["reasonCode"], "peer-repo-missing")

    def test_contract_peer_is_required_even_when_unreadable(self):
        task = {"id": "TASK-1", "links": [
            {"repo": "/missing", "taskId": "TASK-2", "direction": "upstream",
             "contractDependency": True}
        ]}
        with mock.patch.object(task_state, "resolve_link_target",
                               return_value={"available": False,
                                             "reasonCode": "peer-repo-missing"}):
            result = task_state.affected_repositories(pathlib.Path("/owner"), task)
        self.assertTrue(result["crossRepoRequired"])
        self.assertEqual(result["unresolvable"][0]["reasonCode"], "peer-repo-missing")

    def test_hard_unreadable_peer_is_required_even_without_explicit_contract(self):
        """TASK-193 review round 2, Important #2: only the SOFT code
        (`peer-repo-missing`) is exempt from blocking a non-contract link; a
        corrupt/missing/malformed peer is hard-unreadable regardless of
        `contractDependency`, and must not depend on a sibling link's flag."""
        task = {"id": "TASK-1", "links": [
            {"repo": "/corrupt", "taskId": "TASK-2", "direction": "upstream"}
        ]}
        with mock.patch.object(task_state, "resolve_link_target",
                               return_value={"available": False,
                                             "reasonCode": "peer-state-corrupt"}):
            result = task_state.affected_repositories(pathlib.Path("/owner"), task)
        self.assertTrue(result["crossRepoRequired"])
        self.assertTrue(result["unresolvable"][0]["required"])

    def test_soft_unreadable_peer_is_not_required_without_explicit_contract(self):
        task = {"id": "TASK-1", "links": [
            {"repo": "/missing", "taskId": "TASK-2", "direction": "upstream"}
        ]}
        with mock.patch.object(task_state, "resolve_link_target",
                               return_value={"available": False,
                                             "reasonCode": "peer-repo-missing"}):
            result = task_state.affected_repositories(pathlib.Path("/owner"), task)
        self.assertFalse(result["crossRepoRequired"])
        self.assertFalse(result["unresolvable"][0]["required"])

    def test_malformed_link_fails_closed_even_without_explicit_contract(self):
        """A link that is not a dict cannot be read for `contractDependency` or
        `fileScope`, so its intent is unknowable -- must fail closed rather than
        be silently dropped. `cross_repo_blockers` itself SKIPS a non-dict entry
        entirely (no blocker at all); this resolver is deliberately stricter
        because it decides whether a ship may proceed, not just ordering."""
        task = {"id": "TASK-1", "links": ["not-a-dict"]}
        result = task_state.affected_repositories(pathlib.Path("/owner"), task)
        self.assertTrue(result["crossRepoRequired"])
        self.assertEqual(result["unresolvable"][0]["reasonCode"], "link-malformed")
        self.assertEqual(len(result["affectedRepos"]), 1)


class EvidenceBindingHashTest(unittest.TestCase):
    """TASK-193 pha 6: hash canonical ràng buộc evidence vào đúng trạng thái nó
    được ghi (head/base/fileScope/scope đã duyệt/links/dependsOn/checks/contract
    version). Đổi bất kỳ field nào trong tập đó phải làm hash đổi; đổi thứ tự
    hoặc trùng lặp không mang nghĩa (list/dict) thì KHÔNG được đổi hash."""

    def repo(self):
        return pathlib.Path("/owner")

    def task(self, **overrides):
        base = {"id": "TASK-1", "fileScope": ["src/a.py"], "links": [],
               "dependsOn": [], "approvals": {}}
        base.update(overrides)
        return base

    def workspace(self, **overrides):
        base = {"headSha": "h1", "baseSha": "b1"}
        base.update(overrides)
        return base

    def hash_of(self, task, workspace, checks=None):
        return task_state.evidence_binding_hash(
            self.repo(), task, workspace, checks or [])

    def test_deterministic_for_identical_input(self):
        t, w = self.task(), self.workspace()
        self.assertEqual(self.hash_of(t, w, ["lint"]), self.hash_of(t, w, ["lint"]))

    def test_head_sha_change_changes_hash(self):
        t = self.task()
        self.assertNotEqual(
            self.hash_of(t, self.workspace(headSha="h1")),
            self.hash_of(t, self.workspace(headSha="h2")))

    def test_base_sha_change_changes_hash(self):
        t = self.task()
        self.assertNotEqual(
            self.hash_of(t, self.workspace(baseSha="b1")),
            self.hash_of(t, self.workspace(baseSha="b2")))

    def test_file_scope_change_changes_hash(self):
        w = self.workspace()
        self.assertNotEqual(
            self.hash_of(self.task(fileScope=["a.py"]), w),
            self.hash_of(self.task(fileScope=["a.py", "b.py"]), w))

    def test_file_scope_order_does_not_change_hash(self):
        w = self.workspace()
        self.assertEqual(
            self.hash_of(self.task(fileScope=["b.py", "a.py"]), w),
            self.hash_of(self.task(fileScope=["a.py", "b.py"]), w))

    def test_approved_scope_note_change_changes_hash(self):
        w = self.workspace()
        t1 = self.task(approvals={"scope": {"decision": "approved", "note": "A"}})
        t2 = self.task(approvals={"scope": {"decision": "approved", "note": "B"}})
        self.assertNotEqual(self.hash_of(t1, w), self.hash_of(t2, w))

    def test_rejected_scope_note_is_not_read_as_baseline(self):
        """`evidence_binding_snapshot` must use `approved_scope_note`, not a raw
        `.get('note')` -- a rejected scope gate writes the same record shape
        (TASK-179), so reading it unconditionally would bind evidence to a note
        nobody approved."""
        w = self.workspace()
        approved = self.task(approvals={"scope": {"decision": "approved", "note": "A"}})
        rejected = self.task(approvals={"scope": {"decision": "rejected", "note": "A"}})
        self.assertEqual(self.hash_of(approved, w), self.hash_of(approved, w))
        self.assertNotEqual(self.hash_of(approved, w), self.hash_of(rejected, w))

    def test_links_change_changes_hash(self):
        w = self.workspace()
        t1 = self.task(links=[])
        t2 = self.task(links=[{"repo": "/peer", "taskId": "TASK-2",
                               "direction": "upstream"}])
        self.assertNotEqual(self.hash_of(t1, w), self.hash_of(t2, w))

    def test_depends_on_change_changes_hash(self):
        w = self.workspace()
        self.assertNotEqual(
            self.hash_of(self.task(dependsOn=[]), w),
            self.hash_of(self.task(dependsOn=["TASK-0"]), w))

    def test_checks_change_changes_hash(self):
        t, w = self.task(), self.workspace()
        self.assertNotEqual(self.hash_of(t, w, ["lint"]), self.hash_of(t, w, ["typecheck"]))

    def test_checks_order_does_not_change_hash(self):
        t, w = self.task(), self.workspace()
        self.assertEqual(self.hash_of(t, w, ["a", "b"]), self.hash_of(t, w, ["b", "a"]))

    def test_contract_version_is_embedded(self):
        snapshot = task_state.evidence_binding_snapshot(
            self.repo(), self.task(), self.workspace(), [])
        self.assertEqual(snapshot["contractVersion"],
                         task_state.EVIDENCE_CONTRACT_VERSION)


    def test_canonical_task_arg_hints_peer_repo(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = pathlib.Path(tmp_dir)
            repo_a = helpers.init_temp_repo(tmp, "repo_a")
            repo_b = helpers.init_temp_repo(tmp, "repo_b")
            helpers.run_cli(repo_a, "default-branch", "set", "--branch", "main")
            helpers.run_cli(repo_b, "default-branch", "set", "--branch", "main")
            
            env_a = helpers.install_fake_github_identity(repo_a)
            env_b = helpers.install_fake_github_identity(repo_b)
            
            # Link repo_a and repo_b
            helpers.run_cli(repo_a, "link", "add", "--peer", str(repo_b),
                            "--role", "backend", "--self-role", "frontend", env=env_a)
            
            # Create task in repo_b
            tb = helpers.run_cli(repo_b, "create", "--title", "Task in B", "--preset", "fast-track", env=env_b)
            
            # In repo_a, querying tb should fail with a hint naming repo_b
            proc = subprocess.run(
                [sys.executable, str(helpers.SCRIPT), "--repo", str(repo_a), "show", tb],
                capture_output=True, text=True, env=env_a,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("found in linked peer", proc.stderr)
            self.assertIn(f"--repo {repo_b.resolve()}", proc.stderr)


if __name__ == "__main__":
    unittest.main()
