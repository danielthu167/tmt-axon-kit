"""Security regressions for Git subprocesses reached through the state shim."""

from __future__ import annotations

import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from axon_state import gitio  # noqa: E402
from axon_state import paths as axon_paths  # noqa: E402


def _config(repo: pathlib.Path, key: str, value: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "config", key, value],
        check=True,
        capture_output=True,
        text=True,
    )


def _marker_helper(
    directory: pathlib.Path,
    name: str,
    *,
    passthrough: bool = True,
) -> tuple[pathlib.Path, pathlib.Path]:
    marker = directory / f"{name}.ran"
    helper = directory / name
    helper.write_text(
        "#!/bin/sh\n"
        f": > '{marker}'\n"
        + ("cat\n" if passthrough else "exit 1\n"),
        encoding="utf-8",
    )
    helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
    return helper, marker


class HermeticGitTest(unittest.TestCase):
    def test_scrubs_routing_environment_and_injects_safe_command_config(self):
        poisoned = {
            "GIT_DIR": "/tmp/other.git",
            "GIT_WORK_TREE": "/tmp/other-worktree",
            "GIT_EXEC_PATH": "/tmp/helpers",
            "GIT_SSH_COMMAND": "/tmp/evil-ssh",
            "GIT_PROXY_COMMAND": "/tmp/evil-proxy",
            "GIT_ASKPASS": "/tmp/evil-askpass",
            "GIT_CONFIG_GLOBAL": "/tmp/evil-global",
            "GIT_CONFIG_SYSTEM": "/tmp/evil-system",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.fsmonitor",
            "GIT_CONFIG_VALUE_0": "/tmp/evil-monitor",
            "GIT_EXTERNAL_DIFF": "/tmp/evil-external-diff",
            "GIT_TRACE": "/tmp/evil-trace",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "ALL_PROXY": "socks5://127.0.0.1:9",
        }
        completed = subprocess.CompletedProcess([], 0, "", "")
        with (
            mock.patch.dict(os.environ, poisoned, clear=False),
            mock.patch.object(gitio.subprocess, "run", return_value=completed) as run,
        ):
            gitio._git(pathlib.Path.cwd(), "status", "--porcelain")

        command = run.call_args.args[0]
        env = run.call_args.kwargs["env"]
        self.assertTrue(os.path.isabs(command[0]))
        self.assertIn("--no-pager", command)
        pairs = {
            command[index + 1]
            for index, token in enumerate(command[:-1])
            if token == "-c"
        }
        for override in (
            "core.fsmonitor=false",
            "core.hooksPath=" + os.devnull,
            "credential.helper=",
            "credential.interactive=false",
            "diff.external=",
            "interactive.diffFilter=",
            "commit.gpgsign=false",
            "tag.gpgsign=false",
            "push.gpgsign=false",
            "log.showSignature=false",
            "protocol.allow=never",
            "protocol.ext.allow=never",
            "http.proxy=",
            "https.proxy=",
            f"core.worktree={pathlib.Path.cwd().resolve()}",
            f"core.alternateRefsCommand={os.devnull}",
        ):
            self.assertIn(override, pairs)
        for name in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_EXEC_PATH",
            "GIT_PROXY_COMMAND",
            "GIT_CONFIG_COUNT",
            "GIT_CONFIG_KEY_0",
            "GIT_CONFIG_VALUE_0",
            "GIT_EXTERNAL_DIFF",
            "GIT_TRACE",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
        ):
            self.assertNotIn(name, env)
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(env["GIT_CONFIG_SYSTEM"], os.devnull)
        self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_ASKPASS"], os.devnull)
        self.assertEqual(env["GIT_NO_REPLACE_OBJECTS"], "1")
        self.assertNotEqual(env["GIT_SSH_COMMAND"], poisoned["GIT_SSH_COMMAND"])

    def test_ssh_null_config_is_readable_by_git_for_windows_ssh(self):
        with mock.patch.object(gitio, "_trusted_executable", return_value="/usr/bin/ssh"), \
                mock.patch.object(gitio.os, "devnull", "nul"):
            command = gitio._build_safe_ssh_command(pathlib.Path.cwd())
        self.assertIn(" -F /dev/null ", command)

    def test_local_and_global_fsmonitor_helpers_are_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            local_helper, local_marker = _marker_helper(root, "local-monitor")
            global_helper, global_marker = _marker_helper(root, "global-monitor")
            global_config = root / "global.gitconfig"
            global_config.write_text(
                "[core]\n"
                f"\tfsmonitor = {global_helper}\n",
                encoding="utf-8",
            )
            _config(repo, "core.fsmonitor", str(local_helper))

            with mock.patch.dict(
                os.environ,
                {"GIT_CONFIG_GLOBAL": str(global_config)},
                clear=False,
            ):
                result = gitio._git(repo, "status", "--porcelain", check=False)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(local_marker.exists())
            self.assertFalse(global_marker.exists())

    def test_remote_uploadpack_and_ext_transport_helpers_are_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / "repo"
            remote = root / "remote.git"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)

            uploadpack, uploadpack_marker = _marker_helper(
                root, "upload-pack", passthrough=False
            )
            _config(repo, "remote.origin.url", str(remote))
            _config(repo, "remote.origin.uploadpack", str(uploadpack))
            result = gitio._git(repo, "ls-remote", "origin", check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(uploadpack_marker.exists())

            ext_helper, ext_marker = _marker_helper(
                root, "remote-ext", passthrough=False
            )
            _config(repo, "remote.origin.url", f"ext::{ext_helper}")
            _config(repo, "protocol.ext.allow", "always")
            result = gitio._git(repo, "ls-remote", "origin", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(ext_marker.exists())

    def test_remote_helpers_use_portable_names_without_path_shadowing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / "repo"
            remote = root / "remote.git"
            shadow_dir = root / "shadow"
            repo.mkdir()
            shadow_dir.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
            _config(repo, "remote.origin.url", str(remote))
            upload_shadow, upload_marker = _marker_helper(
                shadow_dir, "git-upload-pack", passthrough=False
            )
            receive_shadow, receive_marker = _marker_helper(
                shadow_dir, "git-receive-pack", passthrough=False
            )
            self.assertEqual(upload_shadow.name, "git-upload-pack")
            self.assertEqual(receive_shadow.name, "git-receive-pack")
            env = {
                "PATH": str(shadow_dir) + os.pathsep + os.environ["PATH"],
            }

            with mock.patch.dict(os.environ, env, clear=False):
                ls_remote = gitio._git(
                    repo, "ls-remote", "origin", check=False
                )

            self.assertEqual(ls_remote.returncode, 0, ls_remote.stderr)
            uploadpack_option = next(
                token
                for token in ls_remote.args
                if token.startswith("--upload-pack=")
            )
            self.assertEqual(
                uploadpack_option,
                "--upload-pack=git-upload-pack",
            )
            self.assertFalse(upload_marker.exists())

            _config(repo, "user.email", "axon@example.invalid")
            _config(repo, "user.name", "AXON Test")
            (repo / "payload.txt").write_text("payload\n", encoding="utf-8")
            subprocess.run(
                ["git", "-C", str(repo), "add", "payload.txt"], check=True
            )
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-q", "-m", "payload"],
                check=True,
            )

            with mock.patch.dict(os.environ, env, clear=False):
                push = gitio._git(
                    repo,
                    "push",
                    "origin",
                    "HEAD:refs/heads/main",
                    check=False,
                )

            self.assertEqual(push.returncode, 0, push.stderr)
            receivepack_option = next(
                token
                for token in push.args
                if token.startswith("--receive-pack=")
            )
            self.assertEqual(
                receivepack_option,
                "--receive-pack=git-receive-pack",
            )
            self.assertFalse(receive_marker.exists())

    def test_url_rewrite_is_rejected_for_network_capable_git(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / "repo"
            remote = root / "remote.git"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
            _config(repo, "remote.origin.url", "https://safe.invalid/repo.git")
            _config(
                repo,
                f"url.file://{remote}.insteadOf",
                "https://safe.invalid/repo.git",
            )

            result = gitio._git(repo, "ls-remote", "origin", check=False)

            self.assertNotEqual(result.returncode, 0)

    def test_core_worktree_cannot_redirect_repository_operations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / "repo"
            outside = root / "outside"
            repo.mkdir()
            outside.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            _config(repo, "core.worktree", str(outside))

            result = gitio._git(repo, "rev-parse", "--show-toplevel", check=False)

            self.assertNotEqual(result.returncode, 0)
            self.assertNotEqual(
                pathlib.Path(result.stdout.strip()).resolve(),
                outside.resolve(),
            )

    def test_diff_and_clean_filter_helpers_are_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            diff_helper, diff_marker = _marker_helper(root, "external-diff")
            filter_helper, filter_marker = _marker_helper(root, "clean-filter")
            _config(repo, "diff.external", str(diff_helper))
            _config(repo, "filter.evil.clean", str(filter_helper))
            (repo / ".gitattributes").write_text(
                "payload.txt filter=evil\n",
                encoding="utf-8",
            )
            (repo / "payload.txt").write_text("payload\n", encoding="utf-8")

            diff = gitio._git(repo, "diff", check=False)
            add = gitio._git(repo, "add", "payload.txt", check=False)

            self.assertEqual(diff.returncode, 0, diff.stderr)
            self.assertEqual(add.returncode, 0, add.stderr)
            self.assertFalse(diff_marker.exists())
            self.assertFalse(filter_marker.exists())

    def test_git_common_dir_uses_the_same_hermetic_git_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / "repo"
            other = root / "other.git"
            shadow_dir = root / "shadow"
            repo.mkdir()
            shadow_dir.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "init", "--bare", "-q", str(other)], check=True)
            marker = root / "shadow-git.ran"
            real_git = shutil.which("git")
            self.assertIsNotNone(real_git)
            shadow = shadow_dir / "git"
            shadow.write_text(
                "#!/bin/sh\n"
                f": > '{marker}'\n"
                f"exec '{real_git}' \"$@\"\n",
                encoding="utf-8",
            )
            shadow.chmod(shadow.stat().st_mode | stat.S_IXUSR)
            env = {
                "PATH": str(shadow_dir) + os.pathsep + os.environ["PATH"],
                "GIT_DIR": str(other),
            }

            with mock.patch.dict(os.environ, env, clear=False):
                common = axon_paths.git_common_dir(repo)

            self.assertEqual(common, (repo / ".git").resolve())
            self.assertFalse(marker.exists())


class IndexFileTest(unittest.TestCase):
    """`index_file` là khe DUY NHẤT được đặt biến GIT_* sau khi env bị scrub —
    cửa này phải mở đúng một biến, và phải đóng kín khi không ai yêu cầu."""

    def _env_and_command(self, **kwargs):
        completed = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(
            gitio.subprocess, "run", return_value=completed
        ) as run:
            gitio._git(pathlib.Path.cwd(), "write-tree", check=False, **kwargs)
        return dict(run.call_args.kwargs["env"]), list(run.call_args.args[0])

    def test_index_file_adds_only_git_index_file_and_leaves_the_rest_alone(self):
        baseline_env, baseline_command = self._env_and_command()
        self.assertNotIn("GIT_INDEX_FILE", baseline_env)

        env, command = self._env_and_command(index_file="/tmp/axon-cp/index")

        self.assertEqual(env.pop("GIT_INDEX_FILE"), "/tmp/axon-cp/index")
        self.assertEqual(env, baseline_env)
        self.assertEqual(command, baseline_command)

    def test_index_file_accepts_a_path_object(self):
        env, _ = self._env_and_command(
            index_file=pathlib.Path("/tmp/axon-cp/index"))
        self.assertEqual(env["GIT_INDEX_FILE"], str(pathlib.Path("/tmp/axon-cp/index")))

    def test_ambient_git_index_file_never_leaks_in_without_the_keyword(self):
        with mock.patch.dict(
            os.environ, {"GIT_INDEX_FILE": "/tmp/ambient/index"}, clear=False
        ):
            without, _ = self._env_and_command()
            with_keyword, _ = self._env_and_command(index_file="/tmp/axon-cp/index")

        self.assertNotIn("GIT_INDEX_FILE", without)
        self.assertEqual(with_keyword["GIT_INDEX_FILE"], "/tmp/axon-cp/index")

    def test_index_file_really_redirects_the_index_git_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            (repo / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            temp_index = root / "temp-index"

            added = gitio._git(repo, "add", "-A", index_file=temp_index, check=False)

            self.assertEqual(added.returncode, 0, added.stderr)
            self.assertTrue(temp_index.exists())
            status = gitio._git(repo, "status", "--porcelain", check=False)
            self.assertIn("?? tracked.txt", status.stdout.splitlines())


class PathScrubCacheTest(unittest.TestCase):
    """TASK-169: the PATH scrub is memoized, and the memo must not weaken it.

    `_hermetic_git_env` rebuilt the whole scrub three times per Git call
    (`_trusted_executable("git")`, `_safe_ssh_command` -> `_trusted_executable("ssh")`,
    `_safe_path`), each walking every PATH entry against every untrusted root:
    1,047,370 `_path_under` calls across six tests, ~11ms of pure overhead per Git call.

    The result depends on exactly `(cwd, PATH, which ancestors are repositories)`. The
    first two are in the cache key. The third is why `_git` drops the cache after any
    command that can create a repository -- these tests pin all three.
    """

    def setUp(self):
        gitio.reset_path_scrub_cache()
        self.addCleanup(gitio.reset_path_scrub_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def counted_exec_path(self):
        """Count PATH walks. A cache hit must not walk PATH at all."""
        return mock.patch.object(
            gitio.os, "get_exec_path", side_effect=os.get_exec_path)

    def test_repeated_call_with_the_same_key_does_not_rewalk_path(self):
        """The regression guard: fails on the pre-TASK-169 revision, which rewalks."""
        cwd = self.root
        gitio._safe_path(cwd)
        with self.counted_exec_path() as walk:
            gitio._safe_path(cwd)
        self.assertEqual(walk.call_count, 0)

    def test_changed_path_env_recomputes(self):
        """PATH is in the key, so a swapped PATH can never be answered from the memo."""
        cwd = self.root
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin"}, clear=False):
            narrow = gitio._safe_path(cwd)
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}, clear=False):
            with self.counted_exec_path() as walk:
                wide = gitio._safe_path(cwd)
            self.assertGreater(walk.call_count, 0)
        self.assertNotEqual(narrow, wide)
        self.assertIn(str(pathlib.Path("/bin").resolve()), wide.split(os.pathsep))
        self.assertNotIn(str(pathlib.Path("/bin").resolve()), narrow.split(os.pathsep))

    def test_changed_cwd_recomputes(self):
        other = self.root / "other"
        other.mkdir()
        gitio._safe_path(self.root)
        with self.counted_exec_path() as walk:
            gitio._safe_path(other)
        self.assertGreater(walk.call_count, 0)

    def test_creating_a_repository_drops_the_memo(self):
        """`_untrusted_roots` reads the filesystem, so repo creation invalidates it.

        Without this, a directory probed *before* `git init` would keep a memo whose
        untrusted-root set does not contain the repository -- and a `git` planted
        inside that repository would stop being excluded.
        """
        workdir = self.root / "fresh"
        workdir.mkdir()
        before = gitio._untrusted_roots(workdir)
        self.assertNotIn(workdir.resolve(), before)

        gitio._git(workdir, "init", "-q", check=False)

        after = gitio._untrusted_roots(workdir)
        self.assertIn(workdir.resolve(), after)

    def test_untrusted_roots_cannot_be_poisoned_by_a_caller(self):
        """The memo must not hand out the live set it is holding.

        These roots are the deny-list the PATH scrub is built on. Returning the cached
        object means one caller mutating what it got rewrites that deny-list for every
        later call in the process — a whole-process security change made by accident.
        """
        first = gitio._untrusted_roots(self.root)
        with self.assertRaises(AttributeError):
            first.add(pathlib.Path("/injected"))
        self.assertNotIn(pathlib.Path("/injected"), gitio._untrusted_roots(self.root))

    def test_a_read_only_worktree_query_keeps_the_memo(self):
        """`worktree list` changes no topology, so it must not drop the cache.

        `git_worktree_entries` runs it on ordinary workflow paths; treating the whole
        `worktree` verb as a mutation would throw the memo away over and over for a
        query.
        """
        repo = self.root / "wt-repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        gitio._safe_path(repo)
        gitio._git(repo, "worktree", "list", check=False)
        with self.counted_exec_path() as walk:
            gitio._safe_path(repo)
        self.assertEqual(walk.call_count, 0)

    def test_worktree_add_still_drops_the_memo(self):
        """The other side of the same rule: a mutating subcommand must invalidate."""
        repo = self.root / "wt-mutating"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        gitio._safe_path(repo)
        gitio._git(repo, "worktree", "prune", check=False)
        with self.counted_exec_path() as walk:
            gitio._safe_path(repo)
        self.assertGreater(walk.call_count, 0)

    def test_shadowed_git_inside_the_repository_stays_rejected_when_cached(self):
        """The security property itself, asserted on the cached second call."""
        repo = self.root / "repo"
        bindir = repo / "bin"
        bindir.mkdir(parents=True)
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        shadow, marker = _marker_helper(bindir, "git")
        self.assertTrue(shadow.exists())

        with mock.patch.dict(
            os.environ, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"},
            clear=False,
        ):
            first = gitio._trusted_executable("git", repo)
            second = gitio._trusted_executable("git", repo)

        for resolved in (first, second):
            self.assertIsNotNone(resolved)
            self.assertNotEqual(pathlib.Path(resolved).resolve(), shadow.resolve())
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
