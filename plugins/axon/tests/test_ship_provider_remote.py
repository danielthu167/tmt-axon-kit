"""Ship MR/PR query theo remote đã chọn, refusal có lệnh sửa, retry khi timeout.

`query_provider_merge_record` phải hỏi forge của remote mà ship đã fetch/push
(marker `remote`), không phải luôn `git.remoteName`. `git.provider`/`git.host`
rỗng hoặc `local` coi như không khai; khai lệch remote thì refusal nêu key,
remote, URL và lệnh `config git set`. glab/gh timeout được thử lại 20s/40s/60s.
"""

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "plugins" / "axon" / "scripts"))

import task_state
from axon_state.core import AxonRefusal

GITLAB_URL = "https://gitlab.com/acme/widget-boards.git"
GITHUB_URL = "https://github.com/acme/widget-boards.git"
MR_JSON = json.dumps({
    "iid": 1,
    "web_url": "https://gitlab.com/acme/widget-boards/-/merge_requests/1",
    "sha": "a" * 40, "target_branch": "main", "state": "opened",
    "merge_commit_sha": "",
})


class ProviderQueryHarness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = pathlib.Path(tmp.name)
        (self.repo / "state.json").write_text('{"revision": 1}\n')
        self.cli_providers = []
        self.calls = []

    def query(self, cfg, remotes, run_effects, **kwargs):
        def fake_git(repo, *args, check=True):
            url = remotes.get(args[-1], "") if args[:2] == ("remote", "get-url") else ""
            return subprocess.CompletedProcess(args, 0 if url else 2, url + "\n", "")

        def fake_cli(repo, provider):
            self.cli_providers.append(provider)
            return "/usr/local/bin/" + {"gitlab": "glab", "github": "gh"}[provider]

        effects = iter(run_effects)

        def fake_run(command, **run_kwargs):
            self.calls.append((command, run_kwargs))
            effect = next(effects)
            if isinstance(effect, BaseException):
                raise effect
            return subprocess.CompletedProcess(command, 0, effect, "")

        with mock.patch.object(task_state, "load_git_config", return_value=cfg), \
                mock.patch.object(task_state, "_git", side_effect=fake_git), \
                mock.patch.object(task_state, "trusted_provider_cli", side_effect=fake_cli), \
                mock.patch.object(task_state, "save_state") as save_state, \
                mock.patch.object(task_state.subprocess, "run", side_effect=fake_run):
            try:
                return task_state.query_provider_merge_record(self.repo, "1", **kwargs)
            finally:
                self.assertFalse(save_state.called)

    def timeout(self):
        return subprocess.TimeoutExpired(["glab"], 1)


class MismatchRefusalTest(ProviderQueryHarness):
    def test_t1_declared_github_on_gitlab_remote_names_keys_remote_and_fix(self):
        with self.assertRaises(AxonRefusal) as caught:
            self.query({"provider": "github", "host": "github.com"},
                       {"origin": GITLAB_URL}, [])
        message = caught.exception.message
        for needle in ("git.provider=github", "git.host=github.com", "remote origin",
                       GITLAB_URL, "gitlab gitlab.com",
                       "axon-state.cmd --repo . config git set --provider gitlab --host gitlab.com"):
            self.assertIn(needle, message)
        self.assertEqual(caught.exception.reason, "ship.gate")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.cli_providers, [])

    def test_t2_local_provider_and_empty_host_count_as_undeclared(self):
        record = self.query({"provider": "local", "host": ""},
                            {"origin": GITLAB_URL}, [MR_JSON])
        self.assertEqual(record["headSha"], "a" * 40)
        self.assertEqual(self.cli_providers, ["gitlab"])

    def test_self_hosted_declared_gitlab_is_not_a_mismatch(self):
        # Non-gating regression guard for the R3 self-hosted clause (passes on base too).
        with self.assertRaises(AxonRefusal) as caught:
            self.query({"provider": "gitlab", "host": "gitlab.company.vn"},
                       {"origin": "git@gitlab.company.vn:ns/repo.git"}, ["{}"])
        self.assertNotIn("disagree", caught.exception.message)
        self.assertEqual(self.cli_providers, ["gitlab"])


class SelectedRemoteTest(ProviderQueryHarness):
    def test_t3_marker_remote_overrides_remote_name_default(self):
        record = self.query({"remoteName": "origin"},
                            {"origin": GITHUB_URL, "upstream": GITLAB_URL},
                            [MR_JSON], remote_name="upstream")
        self.assertEqual(record["targetBranch"], "main")
        self.assertEqual(self.cli_providers, ["gitlab"])
        command = self.calls[0][0]
        self.assertEqual(command[1:3], ["mr", "view"])
        self.assertEqual(command[command.index("--repo") + 1], "acme/widget-boards")


class TimeoutRetryTest(ProviderQueryHarness):
    def test_t4_one_timeout_then_answer_returns_record(self):
        record = self.query({}, {"origin": GITLAB_URL}, [self.timeout(), MR_JSON])
        self.assertEqual(record["headSha"], "a" * 40)
        self.assertEqual([kw["timeout"] for _, kw in self.calls], [20, 40])

    def test_t5_always_timeout_refuses_with_reason_and_no_state_change(self):
        before = {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        with self.assertRaises(AxonRefusal) as caught:
            self.query({}, {"origin": GITLAB_URL}, [self.timeout()] * 3)
        after = {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual([kw["timeout"] for _, kw in self.calls], [20, 40, 60])
        message = caught.exception.message
        for needle in ("glab timed out on every attempt", "20s, 40s, 60s",
                       "https://gitlab.com/acme/widget-boards/-/merge_requests/1",
                       "not a task-state problem", "no state was changed",
                       "re-running the same ship command is safe"):
            self.assertIn(needle, message)
        self.assertEqual(caught.exception.reason, "provider.timeout")


if __name__ == "__main__":
    unittest.main()
