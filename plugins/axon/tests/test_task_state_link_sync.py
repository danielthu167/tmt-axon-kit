"""TASK-235: every .planning write commits, and pushes under planning.sync=remote."""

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
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.co",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.co",
}


class _TwoRepoFixture(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in GIT_ENV}
        os.environ.update(GIT_ENV)
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name).resolve()
        self.a = root / "repoA"
        self.b = root / "repoB"
        for repo in (self.a, self.b):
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

    def dirty(self, repo):
        return subprocess.run(
            ["git", "-C", str(repo / ".planning"), "status", "--porcelain"],
            capture_output=True, text=True, check=True).stdout.strip()

    def head_subject(self, repo):
        return subprocess.run(
            ["git", "-C", str(repo / ".planning"), "log", "-1", "--format=%s"],
            capture_output=True, text=True, check=True).stdout.strip()

    def link_add(self):
        self.run_main("--repo", str(self.a), "link", "add", "--peer", str(self.b),
                      "--role", "frontend", "--self-role", "backend")


class LinkSyncTest(_TwoRepoFixture):
    def test_link_add_commits_both_sides(self):
        self.link_add()
        for repo in (self.a, self.b):
            with self.subTest(repo=repo.name):
                self.assertEqual(self.dirty(repo), "")
                self.assertIn("link add", self.head_subject(repo))

    def test_link_remove_commits_both_sides(self):
        self.link_add()
        self.run_main("--repo", str(self.a), "link", "remove", "--peer", str(self.b))
        for repo in (self.a, self.b):
            with self.subTest(repo=repo.name):
                self.assertEqual(self.dirty(repo), "")
                self.assertIn("link remove", self.head_subject(repo))
                peers = json.loads((repo / ".planning" / "links.json").read_text())["peers"]
                self.assertEqual(peers, [])

    def test_link_remove_uninitialized_peer_is_reported(self):
        self.link_add()
        shutil.rmtree(self.b / ".planning")
        payload = json.loads(self.run_main(
            "--repo", str(self.a), "link", "remove", "--peer", str(self.b), "--json"))
        self.assertFalse(payload["removedSelf"])
        self.assertEqual(payload["peerSkipped"], "not-initialized")
        self.assertEqual(self.dirty(self.a), "")

    def test_link_add_pushes_peer_under_remote_sync(self):
        remote = pathlib.Path(self.tmp.name).resolve() / "b-remote.git"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(remote)], check=True)
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_config_git(task_state.argparse.Namespace(
                repo=str(self.b), auto_commit=None, sync="remote", remote=str(remote),
                confirm_disable_remote=False, retry_push=False, resume_after_rebase=False))
        self.link_add()
        shown = subprocess.run(["git", "-C", str(remote), "show", "main:links.json"],
                               capture_output=True, text=True)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn(str(self.a), shown.stdout)


class PolicyWriteSyncTest(_TwoRepoFixture):
    def test_every_policy_writer_commits(self):
        repo = str(self.a)
        cases = [
            ("policy rule add", ["policy", "rule", "add", "--id", "r1", "--scope",
                                 "ship.level", "--op", "default", "--value", "l2"]),
            ("policy rule replace", ["policy", "rule", "replace", "r1", "--scope",
                                     "ship.level", "--op", "default", "--value", "l3"]),
            ("policy rule remove", ["policy", "rule", "remove", "r1"]),
            ("policy event add", ["policy", "event", "add", "--name", "custom.evt"]),
            ("policy event remove", ["policy", "event", "remove", "custom.evt"]),
            # Values must differ from what is already stored: an identical write is a
            # clean no-op and makes no commit (default mode is already `checkpoints`).
            ("policy rule preset", ["policy", "rule", "preset", "fast"]),
            # Order matters: unset is a real write only because set ran just before it.
            ("config approval set", ["config", "approval", "set", "--mode", "manual"]),
        ]
        for label, argv in cases:
            with self.subTest(label=label):
                self.run_main("--repo", repo, *argv)
                self.assertEqual(self.dirty(self.a), "")
                self.assertIn(label, self.head_subject(self.a))


class UnlinkFollowUpTest(_TwoRepoFixture):
    def test_unlink_prints_peer_follow_up_when_peer_links_back(self):
        a_task = self.run_main("--repo", str(self.a), "create", "--title", "Root work",
                               "--preset", "fast-track").strip()
        b_task = self.run_main("--repo", str(self.b), "create", "--title", "Leaf work",
                               "--preset", "fast-track", "--link-to",
                               f"{self.a}|{a_task}|downstream").strip()
        self.run_main("--repo", str(self.a), "update", a_task, "--link-to",
                      f"{self.b}|{b_task}|upstream")
        # TASK-272: B's entry is hand-authored, so the engine never removes it and
        # names the exact command. A forced write failure prints the same hint.
        real = task_state.mutate_task

        def peer_write_fails(repo, *args, **kwargs):
            if pathlib.Path(repo) == self.b:
                raise SystemExit(1)
            return real(repo, *args, **kwargs)

        with mock.patch.object(task_state, "mutate_task", side_effect=peer_write_fails):
            self.run_main("--repo", str(self.a), "update", a_task, "--unlink",
                          f"{self.b}|{b_task}")
        self.assertIn("warning: reverse link not removed", self.last_stderr)
        self.assertIn("peer still links back:", self.last_stderr)
        self.assertIn(f"--repo {self.b} update {b_task} --unlink", self.last_stderr)
        self.assertIn(f"{self.a}|{a_task}", self.last_stderr)

    def test_repoint_does_not_suggest_unlinking_the_peer(self):
        a_task = self.run_main("--repo", str(self.a), "create", "--title", "Root work",
                               "--preset", "fast-track").strip()
        b_task = self.run_main("--repo", str(self.b), "create", "--title", "Leaf work",
                               "--preset", "fast-track", "--link-to",
                               f"{self.a}|{a_task}|downstream").strip()
        self.run_main("--repo", str(self.a), "update", a_task, "--link-to",
                      f"{self.b}|{b_task}|upstream")
        self.run_main("--repo", str(self.a), "update", a_task, "--unlink",
                      f"{self.b}|{b_task}", "--link-to",
                      f"{self.b}|{b_task}|upstream|contract")
        self.assertNotIn("peer still links back:", self.last_stderr)
        # TASK-272: the peer entry survives the repoint. B's is hand-authored
        # (no contract), so it is left unchanged and reported, never dropped.
        state = json.loads((self.b / ".planning" / "state.json").read_text())
        [peer] = [t for t in state["tasks"] if t["id"] == b_task]
        self.assertEqual(len(peer["links"]), 1)
        self.assertIn("is hand-authored; left unchanged", self.last_stderr)

    def test_unlink_warns_when_peer_state_is_unreadable(self):
        a_task = self.run_main("--repo", str(self.a), "create", "--title", "Root work",
                               "--preset", "fast-track").strip()
        b_task = self.run_main("--repo", str(self.b), "create", "--title", "Leaf work",
                               "--preset", "fast-track", "--link-to",
                               f"{self.a}|{a_task}|downstream").strip()
        self.run_main("--repo", str(self.a), "update", a_task, "--link-to",
                      f"{self.b}|{b_task}|upstream")
        (self.b / ".planning" / "state.json").write_text("{ not json")
        self.run_main("--repo", str(self.a), "update", a_task, "--unlink",
                      f"{self.b}|{b_task}")
        self.assertIn("warning: reverse link not removed", self.last_stderr)

    def test_unlink_is_silent_when_peer_workspace_is_gone(self):
        a_task = self.run_main("--repo", str(self.a), "create", "--title", "Root work",
                               "--preset", "fast-track").strip()
        b_task = self.run_main("--repo", str(self.b), "create", "--title", "Leaf work",
                               "--preset", "fast-track", "--link-to",
                               f"{self.a}|{a_task}|downstream").strip()
        self.run_main("--repo", str(self.a), "update", a_task, "--link-to",
                      f"{self.b}|{b_task}|upstream")
        shutil.rmtree(self.b / ".planning")
        self.run_main("--repo", str(self.a), "update", a_task, "--unlink",
                      f"{self.b}|{b_task}")
        self.assertNotIn("peer still links back:", self.last_stderr)
        self.assertNotIn("warning", self.last_stderr)

    def test_unlink_is_silent_when_peer_has_no_reverse_link(self):
        a_task = self.run_main("--repo", str(self.a), "create", "--title", "Root work",
                               "--preset", "fast-track").strip()
        b_task = self.run_main("--repo", str(self.b), "create", "--title", "Leaf work",
                               "--preset", "fast-track").strip()
        self.run_main("--repo", str(self.a), "update", a_task, "--link-to",
                      f"{self.b}|{b_task}|upstream")
        self.run_main("--repo", str(self.a), "update", a_task, "--unlink",
                      f"{self.b}|{b_task}")
        self.assertNotIn("peer still links back:", self.last_stderr)


if __name__ == "__main__":
    unittest.main()
