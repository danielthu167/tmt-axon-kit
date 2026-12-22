import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (
    REAL_BUILD_TASK_BRANCH, REAL_RESOLVE_AUTHENTICATED_GIT_ACCOUNT, task_state)


class GitIdentityHelperTests(unittest.TestCase):
    def test_provider_supports_https_scp_and_ssh_remotes(self):
        cases = {
            "https://gitlab.com/acme/project.git": ("gitlab", "gitlab.com"),
            "git@gitlab.com:acme/project.git": ("gitlab", "gitlab.com"),
            "ssh://git@github.com/acme/project.git": ("github", "github.com"),
        }
        for remote, expected in cases.items():
            with self.subTest(remote=remote):
                self.assertEqual(
                    task_state.git_provider_for_remote(remote), expected)

    def test_provider_never_mistakes_an_unknown_remote_for_a_forge(self):
        """Không nhận ra host thì trả `local`, và tuyệt đối không đoán ra forge.

        Hàm này nằm trên đường đặt tên branch lúc `create`, nên `fail` ở đây từng
        làm một repo dùng bare repo cục bộ hoặc GitLab self-hosted không tạo nổi
        task. `local` là câu trả lời trung thực cho "không có forge nào để hỏi".
        Điều phải giữ nguyên là chiều ngược lại: một chuỗi lạ không bao giờ được
        biến thành `gitlab`/`github`.
        """
        for remote in ("", "git@example.com:acme/project.git", "not a remote"):
            with self.subTest(remote=remote):
                provider, _host = task_state.git_provider_for_remote(remote)
                self.assertEqual(provider, "local")

    def test_declared_provider_cannot_invent_a_forge_without_a_host(self):
        for remote in ("", "not a remote", "/srv/git/repo.git"):
            with self.subTest(remote=remote):
                self.assertEqual(
                    task_state.git_provider_for_remote(remote, declared="github"),
                    ("local", ""))

    def test_provider_repo_rejects_noncanonical_remote_identity(self):
        for remote in (
            "ftp://github.com/acme/project.git",
            "https://user@github.com/acme/project.git",
            "https://github.com:443/acme/project.git",
            "https://github.com/acme/project%2Egit",
            "git@github.com:acme/project:shadow.git",
        ):
            with self.subTest(remote=remote), self.assertRaises(SystemExit):
                task_state.provider_repo_for_remote(remote)

    def test_account_segment_preserves_valid_spelling(self):
        self.assertEqual(
            task_state.normalize_account_segment(" TMT-Electronic_1 "),
            "TMT-Electronic_1")

    def test_account_segment_rejects_git_unsafe_values(self):
        for account in ("", ".", "..", "team/user", "team\\user", "bad\nname"):
            with self.subTest(account=account):
                with self.assertRaises(SystemExit):
                    task_state.normalize_account_segment(account)

    def test_branch_builder_rejects_git_invalid_ref_names(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"],
                           check=True)
            for account in ("foo.lock", "@{", "bad..name", "-bad"):
                with self.subTest(account=account):
                    with self.assertRaises(SystemExit):
                        REAL_BUILD_TASK_BRANCH(
                            repo, account, "TASK-1", "Authenticated task")

    def test_gitlab_uses_authenticated_user_api(self):
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value="/usr/local/bin/glab"),
              mock.patch.object(task_state.subprocess, "run") as run):
            run.return_value = subprocess.CompletedProcess(
                ["glab"], 0, stdout='{"username":"tmtelectronic"}', stderr="")
            account = task_state.query_authenticated_account(
                "gitlab", "gitlab.com")

        self.assertEqual(account, "tmtelectronic")
        self.assertEqual(
            run.call_args.args[0],
            ["/usr/local/bin/glab", "api", "user", "--hostname", "gitlab.com"])
        self.assertFalse(run.call_args.kwargs.get("shell", False))
        self.assertNotEqual(
            pathlib.Path(run.call_args.kwargs["cwd"]).resolve(),
            pathlib.Path.cwd().resolve(),
        )
        self.assertEqual(
            run.call_args.kwargs["env"]["GLAB_PROMPT_DISABLED"], "1")
        self.assertEqual(
            run.call_args.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")

    def test_github_reads_login(self):
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value="/usr/local/bin/gh"),
              mock.patch.object(task_state.subprocess, "run") as run):
            run.return_value = subprocess.CompletedProcess(
                ["gh"], 0, stdout='{"login":"octocat"}', stderr="")
            self.assertEqual(
                task_state.query_authenticated_account("github", "github.com"),
                "octocat")

    def test_missing_cli_reports_login_remediation(self):
        stderr = io.StringIO()
        with (mock.patch.object(
                task_state, "trusted_provider_cli",
                side_effect=SystemExit("missing trusted provider CLI")),
              contextlib.redirect_stderr(stderr),
              self.assertRaises(SystemExit)):
            task_state.query_authenticated_account("gitlab", "gitlab.com")

    def test_provider_failure_does_not_expose_stderr(self):
        stderr = io.StringIO()
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value="/usr/local/bin/gh"),
              mock.patch.object(task_state.subprocess, "run") as run,
              contextlib.redirect_stderr(stderr),
              self.assertRaises(SystemExit)):
            run.return_value = subprocess.CompletedProcess(
                ["gh"], 1, stdout="", stderr="secret-token")
            task_state.query_authenticated_account("github", "github.com")
        self.assertIn("gh auth login", stderr.getvalue())
        self.assertNotIn("secret-token", stderr.getvalue())

    def test_auth_sandbox_denied_not_reported_as_unauthenticated(self):
        stderr = io.StringIO()
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value="/usr/local/bin/glab"),
              mock.patch.object(task_state.subprocess, "run") as run,
              contextlib.redirect_stderr(stderr),
              self.assertRaises(SystemExit)):
            run.return_value = subprocess.CompletedProcess(
                ["glab"], 1, stdout="", stderr="Operation not permitted")
            task_state.query_authenticated_account("gitlab", "gitlab.com")
        err = stderr.getvalue()
        self.assertNotIn("not authenticated", err.lower())
        self.assertIn("sandbox", err.lower())

    def test_auth_network_failure_not_reported_as_unauthenticated(self):
        stderr = io.StringIO()
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value="/usr/local/bin/glab"),
              mock.patch.object(task_state.subprocess, "run") as run,
              contextlib.redirect_stderr(stderr),
              self.assertRaises(SystemExit)):
            run.return_value = subprocess.CompletedProcess(
                ["glab"], 1, stdout="",
                stderr="could not resolve host: gitlab.com")
            task_state.query_authenticated_account("gitlab", "gitlab.com")
        err = stderr.getvalue()
        self.assertNotIn("not authenticated", err.lower())
        self.assertTrue("mạng" in err or "network" in err.lower())

    def test_auth_oserror_sandbox_denied_not_reported_as_unauthenticated(self):
        stderr = io.StringIO()
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value="/usr/local/bin/glab"),
              mock.patch.object(task_state.subprocess, "run",
                                side_effect=PermissionError("Operation not permitted")),
              contextlib.redirect_stderr(stderr),
              self.assertRaises(SystemExit)):
            task_state.query_authenticated_account("gitlab", "gitlab.com")
        err = stderr.getvalue()
        self.assertNotIn("not authenticated", err.lower())
        self.assertIn("sandbox", err.lower())

    def test_auth_genuine_still_reports_login(self):
        stderr = io.StringIO()
        with (mock.patch.object(task_state, "trusted_provider_cli",
                                return_value="/usr/local/bin/glab"),
              mock.patch.object(task_state.subprocess, "run") as run,
              contextlib.redirect_stderr(stderr),
              self.assertRaises(SystemExit)):
            run.return_value = subprocess.CompletedProcess(
                ["glab"], 1, stdout="", stderr="401 Unauthorized")
            task_state.query_authenticated_account("gitlab", "gitlab.com")
        self.assertIn("glab auth login", stderr.getvalue())


class TaskCreationGitIdentityTests(unittest.TestCase):
    def setUp(self):
        self.io = contextlib.ExitStack()
        self.io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"],
                       check=True)
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))

    def tearDown(self):
        self.temp.cleanup()
        self.io.close()

    def args(self, **overrides):
        values = {
            "repo": str(self.repo),
            "title": "Authenticated task",
            "type": "feature",
            "preset": "full",
            "priority": "normal",
            "depends_on": None,
            "file_scope": None,
            "owner": None,
            "assignee": None,
            "labels": None,
            "external_ref": None,
            "severity": None,
            "due_at": None,
            "test_strategy": None,
            "context": None,
            "operation_id": f"op-{uuid.uuid4().hex}",
        }
        values.update(overrides)
        return task_state.argparse.Namespace(**values)

    def state(self):
        return json.loads(
            (self.repo / ".planning/state.json").read_text(encoding="utf-8"))

    def test_default_owner_and_branch_snapshot_authenticated_account(self):
        with (mock.patch.object(
                task_state, "resolve_authenticated_git_account",
                return_value="tmtelectronic"),
              mock.patch.object(
                task_state, "build_task_branch",
                return_value="tmtelectronic/axon/TASK-1-authenticated-task")):
            task_state.cmd_create(self.args())
        task = self.state()["tasks"][0]
        self.assertEqual(task["owner"], "tmtelectronic")
        self.assertEqual(
            task["workspace"]["branch"],
            "tmtelectronic/axon/TASK-1-authenticated-task")

    def test_explicit_owner_does_not_change_branch_account(self):
        with (mock.patch.object(
                task_state, "resolve_authenticated_git_account",
                return_value="git-user"),
              mock.patch.object(
                task_state, "build_task_branch",
                return_value="git-user/axon/TASK-1-authenticated-task")):
            task_state.cmd_create(self.args(owner="Responsible Human"))
        task = self.state()["tasks"][0]
        self.assertEqual(task["owner"], "Responsible Human")
        self.assertEqual(
            task["workspace"]["branch"],
            "git-user/axon/TASK-1-authenticated-task")

    def test_identity_failure_is_atomic(self):
        before = self.state()
        with (mock.patch.object(
                task_state, "resolve_authenticated_git_account",
                side_effect=SystemExit("gh is not authenticated")),
              self.assertRaises(SystemExit)):
            task_state.cmd_create(self.args())
        self.assertEqual(self.state(), before)
        self.assertEqual(
            list((self.repo / ".planning/tasks").glob("TASK-*")), [])

    def test_repeated_operation_does_not_reauthenticate(self):
        operation_id = "op-stable"
        args = self.args(title="Once", operation_id=operation_id)
        with (mock.patch.object(
                task_state, "resolve_authenticated_git_account",
                return_value="git-user") as resolve,
              mock.patch.object(
                task_state, "build_task_branch",
                return_value="git-user/axon/TASK-1-once")):
            task_state.cmd_create(args)
            task_state.cmd_create(args)
        self.assertEqual(resolve.call_count, 1)
        self.assertEqual(len(self.state()["tasks"]), 1)


class GitConfigModelTests(unittest.TestCase):
    def test_git_config_round_trips_non_secret_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            (repo / ".planning").mkdir()
            task_state.save_git_config(repo, {
                "provider": "gitlab", "host": "gitlab.com",
                "cli": "glab", "remoteName": "origin",
                "defaultBranchSource": "remote", "account": "tmtelectronic"})
            cfg = task_state.load_git_config(repo)
            self.assertEqual(cfg["provider"], "gitlab")
            self.assertEqual(cfg["cli"], "glab")
            self.assertEqual(cfg["account"], "tmtelectronic")

    def test_git_config_rejects_secret_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            (repo / ".planning").mkdir()
            with self.assertRaises(SystemExit):
                task_state.save_git_config(repo, {"provider": "github", "token": "ghp_x"})

    def test_git_config_rejects_bad_branch_template_at_write(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            (repo / ".planning").mkdir()
            with self.assertRaises(SystemExit):
                task_state.save_git_config(repo, {"branchTemplate": "{oops}/{id}"})

    def test_preexisting_bad_branch_template_does_not_block_unrelated_set(self):
        # Regression: validate_branch_template used to run against the *merged*
        # config on every `config git set`, so a bad branchTemplate that arrived
        # via sync (config.json is committed/pushed) blocked unrelated calls with
        # no CLI way to clear it. Validation must key off the caller's own update
        # dict, not the merged config, so a pre-existing bad value never holds an
        # unrelated field update hostage.
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            (repo / ".planning").mkdir()
            (repo / ".planning" / "config.json").write_text(json.dumps({
                "git": {"branchTemplate": "{oops}/{id}"},
            }), encoding="utf-8")
            task_state.save_git_config(repo, {"namespace": "someteam"})
            cfg = task_state.load_git_config(repo)
            self.assertEqual(cfg["namespace"], "someteam")
            self.assertEqual(cfg["branchTemplate"], "{oops}/{id}")

    def test_git_config_rejects_provider_cli_mismatch_at_write_boundary(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            (repo / ".planning").mkdir()
            with self.assertRaises(SystemExit):
                task_state.save_git_config(
                    repo, {"provider": "github", "cli": "glab"})

    def test_provider_cli_accepts_windows_executable_names_as_literals(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            cases = (
                ("github", "gh.exe"),
                ("github", "gh.ExE"),
                ("github", "GH.EXE"),
                ("gitlab", "glab.exe"),
                ("gitlab", "GLAB.EXE"),
            )
            for provider, cli in cases:
                with self.subTest(provider=provider, cli=cli):
                    self.assertEqual(
                        task_state.validate_provider_cli_literal(
                            repo, provider, cli),
                        cli,
                    )

    def test_provider_cli_accepts_absolute_windows_named_executables(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            cases = (
                ("github", pathlib.Path(
                    "/Applications/GitHub CLI/gh.EXE")),
                ("gitlab", pathlib.Path(
                    "/Applications/GitLab CLI/GLAB.exe")),
            )
            for provider, cli in cases:
                with self.subTest(provider=provider, cli=cli):
                    self.assertEqual(
                        task_state.validate_provider_cli_literal(
                            repo, provider, str(cli)),
                        str(cli),
                    )

    def test_provider_cli_rejects_wrong_names_arguments_and_whitespace(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            for cli in (
                "glab.exe",
                "not-gh.exe",
                "gh.cmd",
                "gh.exe --version",
                " gh.exe",
                "gh.exe ",
                "gh .exe",
            ):
                with self.subTest(cli=cli), self.assertRaises(SystemExit):
                    task_state.validate_provider_cli_literal(
                        repo, "github", cli)

    def test_trusted_provider_cli_accepts_windows_name_and_resolves_once(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            resolved = "/Applications/GitHubCLI/GH.EXE"
            with (
                mock.patch.object(
                    task_state,
                    "load_git_config",
                    return_value={"cli": "gh.ExE"},
                ),
                mock.patch.object(
                    task_state.shutil,
                    "which",
                    return_value=resolved,
                ) as which,
            ):
                self.assertEqual(
                    task_state.trusted_provider_cli(repo, "github"),
                    resolved,
                )
            self.assertEqual(
                which.mock_calls.count(mock.call("gh.ExE")),
                1,
            )

    def test_provider_adapter_rejects_repo_local_cli_spoof(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run([
                "git", "-C", str(repo), "remote", "add", "origin",
                "https://github.com/acme/project.git",
            ], check=True)
            (repo / ".planning").mkdir()
            fake = repo / "bin" / "gh.EXE"
            fake.parent.mkdir()
            fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake.chmod(0o755)
            (repo / ".planning" / "config.json").write_text(json.dumps({
                "git": {
                    "provider": "github", "host": "github.com",
                    "cli": str(fake), "remoteName": "origin",
                },
            }), encoding="utf-8")

            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), \
                    self.assertRaises(SystemExit):
                task_state.query_provider_merge_record(repo, "17")
            self.assertIn(
                "configured git CLI must not be repository- or temp-controlled",
                stderr.getvalue(),
            )

    def test_trusted_provider_cli_rejects_temp_controlled_path_spoof(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            repo = root / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            (repo / ".planning").mkdir()
            fake = root / "bin" / "gh.ExE"
            fake.parent.mkdir()
            fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake.chmod(0o755)
            (repo / ".planning" / "config.json").write_text(json.dumps({
                "git": {"provider": "github", "cli": "gh.ExE"},
            }), encoding="utf-8")

            stderr = io.StringIO()
            with mock.patch.dict(
                    task_state.os.environ, {"PATH": str(fake.parent)}), \
                    contextlib.redirect_stderr(stderr), \
                    self.assertRaises(SystemExit):
                task_state.trusted_provider_cli(repo, "github")
            self.assertIn(
                "provider CLI resolved to a repository- or temp-controlled executable",
                stderr.getvalue(),
            )

    def test_provider_query_rejects_option_shaped_and_legacy_prefixed_refs(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run([
                "git", "-C", str(repo), "remote", "add", "origin",
                "https://github.com/acme/project.git",
            ], check=True)
            (repo / ".planning").mkdir()
            for ref in ("--repo=attacker/project", "-R", "!17", "#17", "17 extra"):
                stderr = io.StringIO()
                with self.subTest(ref=ref), \
                        contextlib.redirect_stderr(stderr), \
                        self.assertRaises(SystemExit):
                    task_state.query_provider_merge_record(repo, ref)
                self.assertIn(
                    "provider merge query requires a numeric id or canonical provider URL",
                    stderr.getvalue(),
                )

    def test_github_merge_query_uses_configured_read_only_adapter_and_exact_ref(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run([
                "git", "-C", str(repo), "remote", "add", "origin",
                "https://github.com/acme/project.git",
            ], check=True)
            (repo / ".planning").mkdir()
            task_state.save_git_config(repo, {
                "provider": "github", "host": "github.com",
                "cli": "gh", "remoteName": "origin"})
            response = subprocess.CompletedProcess(
                [], 0, json.dumps({
                    "state": "MERGED",
                    "mergeCommit": {"oid": "a" * 40},
                    "headRefOid": "b" * 40,
                    "baseRefName": "main",
                    "number": 17,
                    "url": "https://github.com/acme/project/pull/17",
                }), "")
            real_run = subprocess.run
            real_which = task_state.shutil.which

            def provider_only(command, **kwargs):
                if pathlib.Path(command[0]).name == "git":
                    return real_run(command, **kwargs)
                return response

            def trusted_which(name, *args, **kwargs):
                if name == "gh":
                    return "/usr/bin/gh"
                return real_which(name, *args, **kwargs)

            with mock.patch.object(
                    task_state.shutil, "which", side_effect=trusted_which), \
                    mock.patch.object(
                        task_state.subprocess, "run",
                        side_effect=provider_only) as run:
                record = task_state.query_provider_merge_record(repo, "17")

            self.assertEqual(record, {
                "prRef": "https://github.com/acme/project/pull/17",
                "provider": "github",
                "providerId": 17,
                "providerRepo": "acme/project",
                "state": "MERGED",
                "mergedSha": "a" * 40,
                "headSha": "b" * 40,
                "targetBranch": "main",
                "providerUrl": "https://github.com/acme/project/pull/17",
            })
            provider_call = next(
                call for call in run.call_args_list
                if pathlib.Path(call.args[0][0]).name != "git")
            command = provider_call.args[0]
            self.assertEqual(
                command,
                ["/usr/bin/gh", "pr", "view", "17", "--repo",
                 "acme/project", "--json",
                 "state,mergeCommit,headRefOid,baseRefName,number,url"])
            self.assertNotIn("merge", command[1:3])
            self.assertNotEqual(
                pathlib.Path(provider_call.kwargs["cwd"]).resolve(),
                repo.resolve(),
            )
            self.assertEqual(provider_call.kwargs["env"]["GH_HOST"], "github.com")
            self.assertEqual(provider_call.kwargs["env"]["GH_PROMPT_DISABLED"], "1")
            self.assertEqual(provider_call.kwargs["env"]["GH_PAGER"], "cat")

    def test_gitlab_merge_query_uses_configured_read_only_adapter_and_exact_ref(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run([
                "git", "-C", str(repo), "remote", "add", "origin",
                "https://gitlab.com/acme/project.git",
            ], check=True)
            (repo / ".planning").mkdir()
            task_state.save_git_config(repo, {
                "provider": "gitlab", "host": "gitlab.com",
                "cli": "glab", "remoteName": "origin"})
            response = subprocess.CompletedProcess(
                [], 0, json.dumps({
                    "state": "merged",
                    "merge_commit_sha": "c" * 40,
                    "sha": "d" * 40,
                    "target_branch": "main",
                    "iid": 8,
                    "web_url": "https://gitlab.com/acme/project/-/merge_requests/8",
                }), "")
            real_run = subprocess.run
            real_which = task_state.shutil.which

            def provider_only(command, **kwargs):
                if pathlib.Path(command[0]).name == "git":
                    return real_run(command, **kwargs)
                return response

            def trusted_which(name, *args, **kwargs):
                if name == "glab":
                    return "/usr/bin/glab"
                return real_which(name, *args, **kwargs)

            with mock.patch.object(
                    task_state.shutil, "which", side_effect=trusted_which), \
                    mock.patch.object(
                        task_state.subprocess, "run",
                        side_effect=provider_only) as run:
                record = task_state.query_provider_merge_record(
                    repo, "https://gitlab.com/acme/project/-/merge_requests/8")

            self.assertEqual(record, {
                "prRef": "https://gitlab.com/acme/project/-/merge_requests/8",
                "provider": "gitlab",
                "providerId": 8,
                "providerRepo": "acme/project",
                "state": "merged",
                "mergedSha": "c" * 40,
                "headSha": "d" * 40,
                "targetBranch": "main",
                "providerUrl":
                    "https://gitlab.com/acme/project/-/merge_requests/8",
            })
            self.assertEqual(
                next(
                    call.args[0] for call in run.call_args_list
                    if pathlib.Path(call.args[0][0]).name != "git"),
                ["/usr/bin/glab", "mr", "view", "8", "--repo",
                 "acme/project", "--output", "json"])

    def test_provider_query_rejects_returned_repo_or_id_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run([
                "git", "-C", str(repo), "remote", "add", "origin",
                "https://github.com/acme/project.git",
            ], check=True)
            (repo / ".planning").mkdir()
            task_state.save_git_config(repo, {
                "provider": "github", "host": "github.com",
                "cli": "gh", "remoteName": "origin"})
            response = subprocess.CompletedProcess(
                [], 0, json.dumps({
                    "state": "OPEN",
                    "mergeCommit": None,
                    "headRefOid": "b" * 40,
                    "number": 18,
                    "url": "https://github.com/attacker/project/pull/18",
            }), "")
            real_run = subprocess.run
            real_which = task_state.shutil.which

            def provider_only(command, **kwargs):
                if pathlib.Path(command[0]).name == "git":
                    return real_run(command, **kwargs)
                return response

            def trusted_which(name, *args, **kwargs):
                if name == "gh":
                    return "/usr/bin/gh"
                return real_which(name, *args, **kwargs)

            with mock.patch.object(
                    task_state.shutil, "which", side_effect=trusted_which), \
                    mock.patch.object(
                        task_state.subprocess, "run",
                        side_effect=provider_only), \
                    self.assertRaises(SystemExit):
                task_state.query_provider_merge_record(repo, "17")

    def test_gitlab_open_mr_empty_commit_sha_reads_as_not_yet_merged(self):
        # Regression (TASK-111): GitLab returns "" (not null) for
        # merge_commit_sha / squash_commit_sha while an MR is still open. That
        # empty string must read as "not yet merged" (mergedSha=None), not fail
        # the 40-hex sha validation as an "invalid mergedSha" — the bug that
        # deadlocked open-pr -> pr-merged recording.
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run([
                "git", "-C", str(repo), "remote", "add", "origin",
                "https://gitlab.com/acme/project.git",
            ], check=True)
            (repo / ".planning").mkdir()
            task_state.save_git_config(repo, {
                "provider": "gitlab", "host": "gitlab.com",
                "cli": "glab", "remoteName": "origin"})
            response = subprocess.CompletedProcess(
                [], 0, json.dumps({
                    "state": "opened",
                    "merge_commit_sha": "",
                    "squash_commit_sha": "",
                    "sha": "d" * 40,
                    "target_branch": "main",
                    "iid": 9,
                    "web_url": "https://gitlab.com/acme/project/-/merge_requests/9",
                }), "")
            real_run = subprocess.run
            real_which = task_state.shutil.which

            def provider_only(command, **kwargs):
                if pathlib.Path(command[0]).name == "git":
                    return real_run(command, **kwargs)
                return response

            def trusted_which(name, *args, **kwargs):
                if name == "glab":
                    return "/usr/bin/glab"
                return real_which(name, *args, **kwargs)

            with mock.patch.object(
                    task_state.shutil, "which", side_effect=trusted_which), \
                    mock.patch.object(
                        task_state.subprocess, "run",
                        side_effect=provider_only):
                record = task_state.query_provider_merge_record(
                    repo, "https://gitlab.com/acme/project/-/merge_requests/9")

            self.assertIsNone(record["mergedSha"])
            self.assertEqual(record["headSha"], "d" * 40)
            self.assertEqual(record["state"], "opened")


class GitAccountResolverTests(unittest.TestCase):
    def test_resolver_uses_cached_account_without_probing(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            (repo / ".planning").mkdir()
            task_state.save_git_config(repo, {
                "provider": "gitlab", "host": "gitlab.com",
                "cli": "glab", "account": "cacheduser"})
            with mock.patch.object(task_state, "query_authenticated_account") as probe:
                account = REAL_RESOLVE_AUTHENTICATED_GIT_ACCOUNT(repo)
            self.assertEqual(account, "cacheduser")
            probe.assert_not_called()

    def test_resolver_falls_back_to_remote_probe_when_no_config(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin",
                            "https://gitlab.com/acme/project.git"], check=True)
            with mock.patch.object(task_state, "query_authenticated_account",
                                   return_value="probeduser") as probe:
                account = REAL_RESOLVE_AUTHENTICATED_GIT_ACCOUNT(repo)
            self.assertEqual(account, "probeduser")
            probe.assert_called_once_with(
                "gitlab", "gitlab.com", repo=repo)


def _run_state(repo, *args):
    script = pathlib.Path(task_state.__file__)
    return subprocess.run([sys.executable, str(script), "--repo", str(repo), *args],
                          capture_output=True, text=True)


class GitConfigCliTests(unittest.TestCase):
    def test_config_git_set_then_show(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = pathlib.Path(temp)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            _run_state(repo, "init")
            res = _run_state(repo, "config", "git", "set",
                             "--provider", "github", "--host", "github.com",
                             "--cli", "gh", "--account", "octocat")
            self.assertEqual(res.returncode, 0, res.stderr)
            show = _run_state(repo, "config", "git", "show", "--json")
            self.assertEqual(show.returncode, 0, show.stderr)
            cfg = json.loads(show.stdout)
            self.assertEqual(cfg["provider"], "github")
            self.assertEqual(cfg["account"], "octocat")


if __name__ == "__main__":
    unittest.main()
