"""TASK-115 — engine merge-permission probe (fail-closed).

The probe answers "may the authenticated actor merge the target?" for the
autonomous-permitted ship decision. Any uncertainty MUST return canMerge=false so
the ship falls back to the human confirm; it never infers permission from silence.
It reads the actor's own access on the repo/project (no target username lookup).
"""
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state


class ProviderMergeAccessTests(unittest.TestCase):
    def _access(self, provider, slug, stdout, returncode=0):
        cli = "/usr/local/bin/" + ("gh" if provider == "github" else "glab")
        host = "github.com" if provider == "github" else "gitlab.com"
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value=cli),
              mock.patch.object(task_state.subprocess, "run") as run):
            run.return_value = subprocess.CompletedProcess(
                [cli], returncode, stdout=stdout, stderr="")
            allowed, reason = task_state.provider_merge_access(
                provider, host, slug, repo=pathlib.Path("."))
        return allowed, reason, run

    def test_github_push_can_merge(self):
        allowed, _r, run = self._access(
            "github", "acme/app", '{"permissions":{"push":true}}')
        self.assertTrue(allowed)
        self.assertEqual(run.call_args.args[0][:3],
                         ["/usr/local/bin/gh", "api", "repos/acme/app"])
        self.assertFalse(run.call_args.kwargs.get("shell", False))

    def test_github_admin_can_merge(self):
        allowed, _r, _run = self._access(
            "github", "acme/app", '{"permissions":{"admin":true}}')
        self.assertTrue(allowed)

    def test_github_pull_only_cannot_merge(self):
        allowed, _r, _run = self._access(
            "github", "acme/app",
            '{"permissions":{"admin":false,"push":false,"pull":true}}')
        self.assertFalse(allowed)

    def test_github_no_permissions_field_is_fail_closed(self):
        allowed, _r, _run = self._access("github", "acme/app", '{"id":1}')
        self.assertFalse(allowed)

    def test_gitlab_developer_can_merge(self):
        allowed, _r, run = self._access(
            "gitlab", "acme/app",
            '{"permissions":{"project_access":{"access_level":30}}}')
        self.assertTrue(allowed)
        self.assertEqual(run.call_args.args[0][:3],
                         ["/usr/local/bin/glab", "api", "projects/acme%2Fapp"])

    def test_gitlab_group_inherited_access_can_merge(self):
        allowed, _r, _run = self._access(
            "gitlab", "acme/app",
            '{"permissions":{"project_access":null,'
            '"group_access":{"access_level":40}}}')
        self.assertTrue(allowed)

    def test_gitlab_reporter_cannot_merge(self):
        allowed, _r, _run = self._access(
            "gitlab", "acme/app",
            '{"permissions":{"project_access":{"access_level":20}}}')
        self.assertFalse(allowed)

    def test_gitlab_null_access_is_fail_closed(self):
        allowed, _r, _run = self._access(
            "gitlab", "acme/app",
            '{"permissions":{"project_access":null,"group_access":null}}')
        self.assertFalse(allowed)

    def test_provider_nonzero_is_fail_closed(self):
        allowed, _r, _run = self._access(
            "github", "acme/app", "", returncode=1)
        self.assertFalse(allowed)

    def test_invalid_json_is_fail_closed(self):
        allowed, _r, _run = self._access("github", "acme/app", "not json")
        self.assertFalse(allowed)

    def test_timeout_is_fail_closed(self):
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value="/usr/local/bin/gh"),
              mock.patch.object(task_state.subprocess, "run",
                                side_effect=subprocess.TimeoutExpired("gh", 10))):
            allowed, _r = task_state.provider_merge_access(
                "github", "github.com", "acme/app", repo=pathlib.Path("."))
        self.assertFalse(allowed)

    def test_missing_cli_is_fail_closed(self):
        with mock.patch.object(task_state, "trusted_provider_cli",
                               side_effect=SystemExit("missing")):
            allowed, _r = task_state.provider_merge_access(
                "github", "github.com", "acme/app", repo=pathlib.Path("."))
        self.assertFalse(allowed)

    def test_unsupported_provider_is_fail_closed(self):
        allowed, _r = task_state.provider_merge_access(
            "bitbucket", "bitbucket.org", "acme/app", repo=pathlib.Path("."))
        self.assertFalse(allowed)


class ResolveMergePermissionFailClosedTests(unittest.TestCase):
    def test_no_remote_is_fail_closed(self):
        with (mock.patch.object(task_state, "load_git_config", return_value={}),
              mock.patch.object(task_state, "_git") as git):
            git.return_value = subprocess.CompletedProcess(
                ["git"], 1, stdout="", stderr="no remote")
            result = task_state.resolve_merge_permission(pathlib.Path("."), {})
        self.assertFalse(result["canMerge"])
        self.assertEqual(result["provider"], "unknown")

    def test_non_forge_remote_is_fail_closed_as_local(self):
        """Host không phải forge là `local`, không phải lỗi — nhưng vẫn không merge được.

        Trước đây mọi host ngoài gitlab.com/github.com đều bị `fail`, và cùng
        đường đó được gọi lúc `create` để đặt tên branch, nên một repo dùng
        GitLab self-hosted hay bare repo cục bộ không tạo nổi task. Nay nó có tên
        thật là `local`; quyết định merge vẫn đóng vì ở đó không có MR/PR nào.
        """
        with (mock.patch.object(task_state, "load_git_config", return_value={}),
              mock.patch.object(task_state, "_git") as git):
            git.return_value = subprocess.CompletedProcess(
                ["git"], 0, stdout="git@example.com:x/y.git\n", stderr="")
            result = task_state.resolve_merge_permission(pathlib.Path("."), {})
        self.assertFalse(result["canMerge"])
        self.assertEqual(result["provider"], "local")

    def test_unparseable_remote_is_fail_closed(self):
        with (mock.patch.object(task_state, "load_git_config", return_value={}),
              mock.patch.object(task_state, "_git") as git):
            git.return_value = subprocess.CompletedProcess(
                ["git"], 0, stdout="not a url at all\n", stderr="")
            result = task_state.resolve_merge_permission(pathlib.Path("."), {})
        self.assertFalse(result["canMerge"])

    def test_declared_provider_reaches_a_self_hosted_forge(self):
        """`git.provider` khai trong config thắng dò tự động.

        Đó là cách duy nhất nhận diện self-hosted; không có nó thì một GitLab
        nội bộ mãi mãi là `local` và L3 auto-merge không bao giờ bật được.
        """
        with (mock.patch.object(task_state, "load_git_config",
                                return_value={"provider": "gitlab"}),
              mock.patch.object(task_state, "_git") as git,
              mock.patch.object(task_state, "provider_merge_access",
                                return_value=(True, "gitlab access=maintainer"))):
            git.return_value = subprocess.CompletedProcess(
                ["git"], 0, stdout="git@gitlab.company.vn:acme/app.git\n",
                stderr="")
            result = task_state.resolve_merge_permission(pathlib.Path("."), {})
        self.assertEqual(result["provider"], "gitlab")
        self.assertTrue(result["canMerge"])

    def test_permitted_github_actor_resolves_true(self):
        with (mock.patch.object(task_state, "load_git_config", return_value={}),
              mock.patch.object(task_state, "_git") as git,
              mock.patch.object(task_state, "provider_merge_access",
                                return_value=(True, "github access=push"))):
            git.return_value = subprocess.CompletedProcess(
                ["git"], 0, stdout="https://github.com/acme/app.git\n",
                stderr="")
            result = task_state.resolve_merge_permission(pathlib.Path("."), {})
        self.assertTrue(result["canMerge"])
        self.assertEqual(result["provider"], "github")


if __name__ == "__main__":
    unittest.main()
