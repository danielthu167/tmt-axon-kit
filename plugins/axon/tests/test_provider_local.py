"""Repo không có forge vẫn phải tạo task được.

`git_provider_for_remote` bị gọi từ đường đặt tên branch lúc `create`. Khi nó
`fail` với mọi host ngoài gitlab.com/github.com, một repo dùng bare repo cục bộ
hoặc GitLab self-hosted không tạo nổi task — hỏng ngay ở bước đầu tiên.

`local` là câu trả lời trung thực cho "không có forge nào để hỏi", không phải lỗi.
"""

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "plugins" / "axon" / "scripts" / "task_state.py"
sys.path.insert(0, str(REPO_ROOT / "plugins" / "axon" / "scripts"))

from axon_state import gitio


class ProviderResolutionTest(unittest.TestCase):
    def test_gitlab_com_still_resolves(self):
        self.assertEqual(
            gitio.git_provider_for_remote("git@gitlab.com:ns/repo.git"),
            ("gitlab", "gitlab.com"))

    def test_github_com_still_resolves(self):
        self.assertEqual(
            gitio.git_provider_for_remote("https://github.com/ns/repo.git"),
            ("github", "github.com"))

    def test_local_bare_repo_resolves_to_local_provider(self):
        provider, host = gitio.git_provider_for_remote("/srv/git/repo.git")
        self.assertEqual(provider, "local")
        self.assertEqual(host, "")

    def test_windows_local_bare_repo_resolves_to_local_provider(self):
        provider, _host = gitio.git_provider_for_remote("C:/git/repo.git")
        self.assertEqual(provider, "local")

    def test_self_hosted_host_is_not_rejected(self):
        provider, host = gitio.git_provider_for_remote(
            "git@gitlab.company.vn:ns/repo.git")
        self.assertEqual(host, "gitlab.company.vn")
        self.assertEqual(provider, "local")

    def test_declared_provider_wins_for_self_hosted(self):
        self.assertEqual(
            gitio.git_provider_for_remote(
                "git@gitlab.company.vn:ns/repo.git", declared="gitlab"),
            ("gitlab", "gitlab.company.vn"))

    def test_declared_provider_is_ignored_without_a_host(self):
        # Không có host thì không có forge để khai. Lời khai không dựng ra được
        # một forge không tồn tại.
        self.assertEqual(
            gitio.git_provider_for_remote("/srv/git/repo.git", declared="gitlab"),
            ("local", ""))

    def test_declaration_cannot_override_a_recognised_forge(self):
        """Khai chỉ có tác dụng khi dò tự động không nhận ra host.

        Cho nó thắng cả host đã nhận ra sẽ giết guard "provider/host không khớp
        remote": khai `gitlab` cho remote `github.com` làm hai vế cùng ra
        `gitlab`, guard so thấy bằng nhau, và AXON đi gọi `glab` vào GitHub.
        """
        self.assertEqual(
            gitio.git_provider_for_remote(
                "https://github.com/ns/repo.git", declared="gitlab"),
            ("github", "github.com"))
        self.assertEqual(
            gitio.git_provider_for_remote(
                "git@gitlab.com:ns/repo.git", declared="github"),
            ("gitlab", "gitlab.com"))

    def test_unknown_declared_value_does_not_override(self):
        provider, host = gitio.git_provider_for_remote(
            "git@gitlab.company.vn:ns/repo.git", declared="bitbucket")
        self.assertEqual((provider, host), ("local", "gitlab.company.vn"))


def run(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(root), *args],
        capture_output=True, text=True)


class LocalRepoCanCreateTasksTest(unittest.TestCase):
    """Bài kiểm tra thật của Task 4: repo không có forge phải tạo được task.

    `git_provider_for_remote` nằm trên đường đặt tên branch lúc `create`. Trả
    `local` thay vì `fail` mới là nửa việc: không có forge để hỏi "tôi là ai" thì
    danh tính duy nhất là git identity của máy, mà `user.name` của phần lớn người
    dùng có dấu cách — và `normalize_account_segment` từ chối mọi khoảng trắng.
    Không slug hoá thì nhánh `local` vẫn `fail` đúng chỗ nó vừa mở ra.
    """

    def _workspace(self, tmp: str, user_name: str) -> pathlib.Path:
        root = pathlib.Path(tmp).resolve()
        bare = root / "origin.git"
        work = root / "work"
        work.mkdir()
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        subprocess.run(["git", "init", "-q", str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email",
                        "t@t.test"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name",
                        user_name], check=True)
        subprocess.run(["git", "-C", str(work), "remote", "add", "origin",
                        str(bare)], check=True)
        result = run(work, "init")
        assert result.returncode == 0, result.stderr
        return work

    def _branch_of(self, work: pathlib.Path, task_id: str) -> str:
        state = json.loads(
            (work / ".planning" / "state.json").read_text(encoding="utf-8"))
        task = next(item for item in state["tasks"] if item["id"] == task_id)
        return task["workspace"]["branch"]

    def test_create_succeeds_with_a_spaced_user_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._workspace(tmp, "TMT Electronic")
            result = run(work, "create", "--title", "probe",
                         "--slug", "probe-local", "--preset", "fast-track")
            self.assertEqual(result.returncode, 0, result.stderr)
            task_id = result.stdout.strip().splitlines()[-1]
            branch = self._branch_of(work, task_id)
            self.assertTrue(branch.startswith("tmt-electronic/"), branch)

    def test_create_succeeds_with_vietnamese_diacritics(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._workspace(tmp, "Nguyễn Minh Thức")
            result = run(work, "create", "--title", "probe",
                         "--slug", "probe-local", "--preset", "fast-track")
            self.assertEqual(result.returncode, 0, result.stderr)
            task_id = result.stdout.strip().splitlines()[-1]
            branch = self._branch_of(work, task_id)
            self.assertNotIn(" ", branch)
            check = subprocess.run(
                ["git", "-C", str(work), "check-ref-format", "--branch", branch],
                capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, branch)


class InitWithoutRemoteTest(unittest.TestCase):
    """TASK-392: `init` on a repo without its remote seeds a local git binding."""

    def _git_repo(self, tmp: str) -> pathlib.Path:
        work = pathlib.Path(tmp).resolve() / "work"
        work.mkdir()
        subprocess.run(["git", "init", "-q", str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email",
                        "t@t.test"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name",
                        "TMT Electronic"], check=True)
        return work

    def _git_config(self, work: pathlib.Path) -> dict:
        path = work / ".planning" / "config.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8")).get("git", {})

    def test_init_without_remote_binds_local_and_create_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._git_repo(tmp)
            result = run(work, "init")
            self.assertEqual(result.returncode, 0, result.stderr)
            git = self._git_config(work)
            self.assertEqual((git.get("provider"), git.get("host")),
                             ("local", "local"))
            result = run(work, "create", "--title", "probe",
                         "--slug", "probe-local", "--preset", "fast-track")
            self.assertEqual(result.returncode, 0, result.stderr)
            task_id = result.stdout.strip().splitlines()[-1]
            state = json.loads(
                (work / ".planning" / "state.json").read_text(encoding="utf-8"))
            task = next(item for item in state["tasks"] if item["id"] == task_id)
            self.assertTrue(
                task["workspace"]["branch"].startswith("tmt-electronic/"),
                task["workspace"]["branch"])

    def test_init_with_remote_does_not_bind_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._git_repo(tmp)
            bare = pathlib.Path(tmp).resolve() / "origin.git"
            subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
            subprocess.run(["git", "-C", str(work), "remote", "add", "origin",
                            str(bare)], check=True)
            result = run(work, "init")
            self.assertEqual(result.returncode, 0, result.stderr)
            git = self._git_config(work)
            self.assertNotIn("provider", git)
            self.assertNotIn("host", git)

    def test_reinit_keeps_explicit_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._git_repo(tmp)
            self.assertEqual(run(work, "init").returncode, 0)
            result = run(work, "config", "git", "set", "--provider", "gitlab",
                         "--host", "gitlab.example.test")
            self.assertEqual(result.returncode, 0, result.stderr)
            result = run(work, "init")
            self.assertEqual(result.returncode, 0, result.stderr)
            git = self._git_config(work)
            self.assertEqual((git.get("provider"), git.get("host")),
                             ("gitlab", "gitlab.example.test"))


if __name__ == "__main__":
    unittest.main()
