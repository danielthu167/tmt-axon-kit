"""Hai phiên mở cùng một checkout không được mời cùng đi vào một task.

Trước thay đổi này lease chỉ sống ở `executing`, `--holder` là chuỗi tự do, và
phiên thứ hai vẫn được `preflight`/`list` dispatch thẳng vào bước kế tiếp. Các
test dưới đây ghim đúng bốn lỗ đó.
"""

import datetime as dt
import json
import pathlib
import re
import subprocess
import sys
import tempfile
from typing import Optional
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "plugins" / "axon" / "scripts" / "task_state.py"
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (  # noqa: E402
    init_temp_repo, install_fake_github_identity, make_shippable)

SESSION_A = "claude:aaaaaaaaaaaaaaaa"
SESSION_B = "codex:bbbbbbbbbbbbbbbb"


def run(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    # Gọi thẳng script, KHÔNG qua `axon-state.cmd`: shim là polyglot cmd/bash và
    # không có shebang, nên `subprocess` chạy nó ra `Exec format error`.
    # Cố ý KHÔNG dùng `run_cli` của helper: helper assert returncode == 0, còn
    # nửa số ca ở đây phải kiểm tra chính lần TỪ CHỐI.
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(root), *args],
        capture_output=True, text=True)


def new_repo(tmp: str) -> pathlib.Path:
    """Repo hermetic đã có provider identity ghi RA ĐĨA.

    `task_state_test_helpers` vá `resolve_authenticated_git_account` ở tầm
    module — in-process. `run()` ở đây chạy subprocess nên không hưởng bản vá
    đó, và `create` sẽ chết với "cannot resolve task owner without git remote
    'origin'". `install_fake_github_identity` thêm remote thật + ghi git config
    xuống đĩa, nên subprocess mới thấy."""
    root = init_temp_repo(tmp, "repo")
    install_fake_github_identity(root)
    return root


def create_task(root: pathlib.Path, slug: str, preset: str = "fast-track") -> str:
    result = run(root, "create", "--title", slug, "--slug", slug,
                 "--preset", preset)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]


def claim_file(root: pathlib.Path, task_id: str) -> pathlib.Path:
    return root / ".planning" / "runtime" / "claims" / f"{task_id}.json"


class ClaimStampTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "claim-probe")

    def tearDown(self):
        self._tmp.cleanup()

    def test_preflight_stamps_a_claim_when_the_task_is_named(self):
        result = run(self.root, "preflight", self.task, "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = claim_file(self.root, self.task)
        self.assertTrue(path.exists(), "preflight phải đóng dấu chiếm")
        record = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(record["holder"], SESSION_A)
        self.assertEqual(record["taskId"], self.task)

    def test_a_bare_preflight_claims_nothing(self):
        # Ngó qua không phải là tuyên bố chủ quyền: `resolution` ở đây là `sole`
        # hoặc `active`, không phải `explicit`/`context`.
        result = run(self.root, "preflight", "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(claim_file(self.root, self.task).exists())

    def test_the_sessions_own_focus_does_claim(self):
        select = run(self.root, "select", self.task, "--context", SESSION_A)
        self.assertEqual(select.returncode, 0, select.stderr)
        result = run(self.root, "preflight", "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(claim_file(self.root, self.task).exists())

    def test_preflight_without_a_context_stamps_nothing(self):
        result = run(self.root, "preflight", self.task)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(
            claim_file(self.root, self.task).exists(),
            "host không phát id phiên thì không được giả vờ có khoá")

    def test_a_second_session_never_overwrites_the_first_claim(self):
        run(self.root, "preflight", self.task, "--context", SESSION_A)
        run(self.root, "preflight", self.task, "--context", SESSION_B)
        record = json.loads(
            claim_file(self.root, self.task).read_text(encoding="utf-8"))
        self.assertEqual(record["holder"], SESSION_A)


class ClaimReleaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "release-probe")
        stamp = run(self.root, "preflight", self.task, "--context", SESSION_A)
        # Không assert gì ở đây thì một lần đóng dấu thất bại âm thầm sẽ để cả
        # hai test case bên dưới xanh mà không chứng minh được gì: chúng đều
        # giả định claim ban đầu đã thật sự nằm trên đĩa.
        self.assertEqual(stamp.returncode, 0, stamp.stderr)
        self.assertTrue(
            claim_file(self.root, self.task).exists(),
            "setUp phải đóng dấu chiếm ban đầu thành công trước khi test release")

    def tearDown(self):
        self._tmp.cleanup()

    def test_the_holder_can_drop_its_own_claim(self):
        result = run(self.root, "lease", self.task, "unclaim",
                     "--holder", SESSION_A, "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(claim_file(self.root, self.task).exists())

    def test_another_session_cannot_drop_it_silently(self):
        result = run(self.root, "lease", self.task, "unclaim",
                     "--holder", SESSION_B, "--context", SESSION_B)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(SESSION_A, result.stderr)
        self.assertTrue(claim_file(self.root, self.task).exists())

    def test_a_deliberate_takeover_is_always_available(self):
        # Id phiên đổi sau mỗi lần mở lại cửa sổ, nên chính chủ cũng có lúc gặp
        # dấu cũ của mình. Không có đường này thì dấu chiếm thành bức tường.
        result = run(self.root, "lease", self.task, "unclaim",
                     "--holder", SESSION_B, "--context", SESSION_B, "--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(claim_file(self.root, self.task).exists())


class ClaimActionTest(unittest.TestCase):
    """`lease <task> claim` — hành vi tường minh, khác preflight ở chỗ nó phải
    báo lỗi thật khi không ghi được, thay vì suy biến im lặng."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "claim-action-probe")

    def tearDown(self):
        self._tmp.cleanup()

    def test_claiming_a_terminal_task_is_refused(self):
        cancel = run(self.root, "cancel", self.task, "--reason", "not needed")
        self.assertEqual(cancel.returncode, 0, cancel.stderr)
        result = run(self.root, "lease", self.task, "claim",
                     "--holder", SESSION_A)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(claim_file(self.root, self.task).exists())

    def test_claiming_a_task_someone_else_holds_is_refused_with_holder(self):
        first = run(self.root, "lease", self.task, "claim",
                    "--holder", SESSION_A)
        self.assertEqual(first.returncode, 0, first.stderr)
        second = run(self.root, "lease", self.task, "claim",
                     "--holder", SESSION_B)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn(SESSION_A, second.stderr)
        record = json.loads(
            claim_file(self.root, self.task).read_text(encoding="utf-8"))
        self.assertEqual(record["holder"], SESSION_A)

    def test_a_successful_claim_prints_json_with_the_right_holder(self):
        result = run(self.root, "lease", self.task, "claim",
                     "--holder", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.strip())
        self.assertEqual(payload["holder"], SESSION_A)
        self.assertEqual(payload["taskId"], self.task)
        record = json.loads(
            claim_file(self.root, self.task).read_text(encoding="utf-8"))
        self.assertEqual(record["holder"], SESSION_A)

    def test_claiming_a_task_a_live_lease_holds_points_to_release_not_unclaim(self):
        # TASK-185 vòng review 2 (N2): trước fix, thông báo lỗi ở đây gọi lease
        # là "claimed" — người dùng đọc thấy sẽ làm theo tasks.md, chạy
        # `unclaim`/`unclaim --force`, lệnh đó KHÔNG đụng gì tới lease nên rc 0
        # "thành công" xong `claim` lại vẫn bị chặn y nguyên: vòng lặp không
        # lối thoát. Thông báo đúng phải trỏ tới `release ... --force`, và
        # tuyệt đối không được gợi ý `unclaim` (lối cụt).
        acquired = run(self.root, "lease", self.task, "acquire",
                      "--holder", SESSION_A, "--context", SESSION_A,
                      "--scope", "worktree")
        self.assertEqual(acquired.returncode, 0, acquired.stderr)
        result = run(self.root, "lease", self.task, "claim",
                     "--holder", SESSION_B)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(SESSION_A, result.stderr)
        self.assertIn("release", result.stderr)
        self.assertIn("--force", result.stderr)
        self.assertNotIn("unclaim", result.stderr,
                         "lease ngoại lai thì `unclaim` là lối cụt — không "
                         "được gợi ý")
        self.assertFalse(claim_file(self.root, self.task).exists(),
                         "bị chặn bởi lease ngoại lai thì không được tự đóng "
                         "claim của chính mình")


class PolicyResilienceTest(unittest.TestCase):
    """Một `policy.json` hỏng do peer đẩy lên không được giết chết `preflight`
    của phiên khác — `claim_ttl_seconds` phải tự lùi về mặc định."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "policy-probe")

    def tearDown(self):
        self._tmp.cleanup()

    def test_preflight_survives_a_non_numeric_lease_ttl_in_policy(self):
        policy_path = self.root / ".planning" / "project" / "policy.json"
        policy = json.loads(policy_path.read_text(encoding="utf-8")) \
            if policy_path.exists() else {}
        policy.setdefault("lease", {})["defaultTtlSeconds"] = "soon"
        policy_path.parent.mkdir(parents=True, exist_ok=True)
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        result = run(self.root, "preflight", self.task, "--context", SESSION_A)
        self.assertEqual(
            result.returncode, 0, result.stderr,
        )
        # Đóng dấu vẫn phải xảy ra: hỏng policy chỉ làm TTL lùi về mặc định,
        # không được làm chết cả điểm đóng dấu duy nhất.
        self.assertTrue(claim_file(self.root, self.task).exists())


class ForeignHoldVisibilityTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "hold-probe")
        # Mirror /axon:do: a fast-track task routes to /axon:execute only once scope is approved.
        approved = run(self.root, "approval", self.task, "--gate", "scope",
                       "--decision", "approved", "--by", "user", "--note", "hold-probe")
        self.assertEqual(approved.returncode, 0, approved.stderr)

    def tearDown(self):
        self._tmp.cleanup()

    def preflight(self, session: str, task_id: Optional[str] = None) -> dict:
        args = ["preflight"]
        if task_id:
            args.append(task_id)
        result = run(self.root, *args, "--context", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_the_second_session_is_told_who_holds_the_task(self):
        self.preflight(SESSION_A, self.task)
        data = self.preflight(SESSION_B, self.task)
        held = data["requestedTask"]["heldBy"]
        self.assertIsNotNone(held, "phiên hai phải thấy task đang có người giữ")
        self.assertEqual(held["holder"], SESSION_A)
        self.assertEqual(held["kind"], "claim")
        self.assertTrue(held["since"], "phải nói giữ từ lúc nào")

    def test_the_second_session_is_not_dispatched_into_the_task(self):
        self.preflight(SESSION_A, self.task)
        data = self.preflight(SESSION_B, self.task)
        self.assertEqual(data["requestedTask"]["nextCommand"], "/axon:tasks")

    def test_the_holding_session_still_gets_its_own_step_command(self):
        self.preflight(SESSION_A, self.task)
        data = self.preflight(SESSION_A, self.task)
        self.assertIsNone(data["requestedTask"]["heldBy"])
        self.assertEqual(data["requestedTask"]["nextCommand"],
                         f"/axon:execute {self.task}")

    def test_a_live_lease_is_reported_as_kind_lease(self):
        # `heldBy.kind == "lease"` chưa từng có test trực tiếp nào pin — chỉ có
        # nhánh "claim" (qua preflight tự stamp) được ghim.
        acquired = run(self.root, "lease", self.task, "acquire",
                      "--holder", SESSION_A, "--context", SESSION_A,
                      "--scope", "worktree")
        self.assertEqual(acquired.returncode, 0, acquired.stderr)
        data = self.preflight(SESSION_B, self.task)
        held = data["requestedTask"]["heldBy"]
        self.assertIsNotNone(held, "phiên hai phải thấy lease đang sống")
        self.assertEqual(held["kind"], "lease")
        self.assertEqual(held["holder"], SESSION_A)

    def test_the_lease_holder_is_never_blocked_by_a_stale_foreign_claim(self):
        # Pin trực tiếp Critical fix của `foreign_hold`: khi có lease sống VÀ
        # lease đó là của chính holder, hàm phải trả None NGAY, không đi tiếp
        # kiểm claim ngoại lai — dù claim đó có tồn tại song song.
        #
        # TASK-185 vòng review 2 (N1): thứ tự CŨ (A acquire lease TRƯỚC, rồi B
        # preflight SAU) không còn dựng được kịch bản thật kể từ khi `stamp_claim`
        # (I3) từ chối đóng claim khi có lease ngoại lai sống — B preflight lúc
        # đó không đóng được claim nào cả, nên "claim ngoại lai của B" chưa từng
        # tồn tại trên đĩa. Test cũ vẫn xanh, nhưng xanh vì lý do sai (không còn
        # gì để `foreign_hold` phải ưu tiên), nên gỡ mất logic ưu tiên
        # lease-trước-claim mà Task 2 sửa cũng không làm nó đỏ.
        #
        # Thứ tự ĐÚNG: B preflight TRƯỚC (chưa ai giữ gì) để B tự đóng claim
        # thành công — xác nhận tường minh trên đĩa (`claim_file(...).exists()`),
        # không suy luận qua `heldBy` (lúc preflight tự-claim, `heldBy` của
        # chính B là None, vì không ai khác chặn B — xem
        # `test_preflight_stamps_a_claim_when_the_task_is_named`). SAU ĐÓ A mới
        # acquire lease thật. Giờ B preflight lại: lúc này có CẢ lease sống của
        # A LẪN claim cũ (không foreign) của chính B, nên B phải thấy đúng
        # lease của A (`kind == "lease"`), không phải bị nuốt mất bởi claim của
        # chính mình. Cuối cùng A preflight lại chính task của mình: đây mới là
        # kịch bản thật cần kiểm — claim ngoại lai cũ của B THẬT SỰ tồn tại trên
        # đĩa lúc này, và A (đang giữ lease) không được bị nó chặn.
        stamped = self.preflight(SESSION_B, self.task)
        self.assertIsNone(
            stamped["requestedTask"]["heldBy"],
            "chưa ai giữ gì lúc B preflight nên B không tự thấy mình bị chặn")
        self.assertTrue(
            claim_file(self.root, self.task).exists(),
            "B preflight lúc task rảnh phải tự đóng dấu claim của B trên đĩa")

        acquired = run(self.root, "lease", self.task, "acquire",
                      "--holder", SESSION_A, "--context", SESSION_A,
                      "--scope", "worktree")
        self.assertEqual(acquired.returncode, 0, acquired.stderr)

        blocked = self.preflight(SESSION_B, self.task)
        held = blocked["requestedTask"]["heldBy"]
        self.assertIsNotNone(
            held, "B phải thấy lease sống của A chặn mình, không bị claim cũ "
            "của chính B che mất")
        self.assertEqual(held["kind"], "lease",
                         "lease của A phải thắng, dù claim của B đến trước")
        self.assertEqual(held["holder"], SESSION_A)

        data = self.preflight(SESSION_A, self.task)
        self.assertIsNone(
            data["requestedTask"]["heldBy"],
            "chính phiên đang giữ lease không được bị chặn bởi claim ngoại lai cũ")
        self.assertEqual(data["requestedTask"]["nextCommand"],
                         f"/axon:execute {self.task}")

    def test_a_session_blocked_by_a_live_lease_never_stamps_its_own_claim(self):
        # Đối xứng với test trên: TASK-185 I3. Trước fix, `stamp_claim` không
        # biết gì về lease, nên B preflight trong lúc A giữ lease sống VẪN đóng
        # dấu claim của B — một dấu vô nghĩa (B đã bị lease chặn rồi, đóng thêm
        # claim không tuyên bố được gì) mà lại sống LÂU HƠN cái lease đang chặn
        # nó: A `release` xong việc, quay lại `preflight`/`review` chính task
        # của mình thì `foreign_hold` không còn thấy lease (đã release) nên rơi
        # xuống kiểm claim — và thấy claim ngoại lai của B, tự khoá chính chủ
        # tới hết TTL claim (1800s).
        acquired = run(self.root, "lease", self.task, "acquire",
                      "--holder", SESSION_A, "--context", SESSION_A,
                      "--scope", "worktree")
        self.assertEqual(acquired.returncode, 0, acquired.stderr)
        self.preflight(SESSION_B, self.task)
        self.assertFalse(
            claim_file(self.root, self.task).exists(),
            "B bị lease sống của A chặn thì không được tự đóng dấu claim của B")
        released = run(self.root, "lease", self.task, "release",
                      "--holder", SESSION_A)
        self.assertEqual(released.returncode, 0, released.stderr)
        data = self.preflight(SESSION_A, self.task)
        self.assertIsNone(
            data["requestedTask"]["heldBy"],
            "A release lease xong quay lại chính task của mình không được bị "
            "chặn bởi một claim mà B chưa từng đóng được")
        self.assertEqual(data["requestedTask"]["nextCommand"],
                         f"/axon:execute {self.task}")

    def test_a_session_without_a_context_sees_no_hold_at_all(self):
        self.preflight(SESSION_A, self.task)
        result = run(self.root, "preflight", self.task)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertIsNone(data["requestedTask"]["heldBy"])
        self.assertEqual(data["requestedTask"]["nextCommand"],
                         f"/axon:execute {self.task}")

    def test_the_global_fallback_pointer_reports_the_hold_too(self):
        # Nửa sau Req 4: con trỏ global trỏ vào task đang bị giữ thì phiên rơi về
        # nó cũng phải được cảnh báo, không được tự đi tiếp.
        self.preflight(SESSION_A, self.task)
        data = self.preflight(SESSION_B)
        active = data["globalActiveTask"]
        self.assertIsNotNone(active, "con trỏ global phải có mặt trong payload")
        self.assertEqual(active["heldBy"]["holder"], SESSION_A)
        self.assertEqual(active["nextCommand"], "/axon:tasks")

    def test_session_brief_agrees_with_preflight(self):
        # Hook session-start bơm brief này thẳng vào ngữ cảnh agent. Nếu nó vẫn
        # nói lệnh bước trong khi preflight nói `/axon:tasks`, agent sẽ tin cái
        # nó đọc trước.
        run(self.root, "select", self.task, "--context", SESSION_A)
        self.preflight(SESSION_A, self.task)
        run(self.root, "select", self.task, "--context", SESSION_B)
        result = run(self.root, "session-brief", "--json", "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        brief = json.loads(result.stdout)
        self.assertEqual(brief["activeTask"]["nextCommand"], "/axon:tasks")

    def test_status_agrees_with_preflight(self):
        # `cmd_status` uỷ quyền cho `cmd_show`. Không có ca nào ở đây thì hai bề
        # mặt đó đi qua suite mà không ai chạm — đúng cách `cmd_session_brief` bị
        # bỏ sót ở vòng review trước.
        self.preflight(SESSION_A, self.task)
        result = run(self.root, "status", self.task, "--json",
                     "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["nextCommand"], "/axon:tasks")

    def test_continue_agrees_with_preflight(self):
        self.preflight(SESSION_A, self.task)
        result = run(self.root, "continue", self.task, "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["nextCommand"], "/axon:tasks")

    def test_status_does_not_block_the_holding_session(self):
        # Chỉ có ca của `preflight` (`test_the_holding_session_still_gets_its_own_step_command`)
        # từng được ghim; `status` uỷ quyền cho `cmd_show`/`foreign_hold` riêng,
        # nên phải có ca của chính nó.
        self.preflight(SESSION_A, self.task)
        result = run(self.root, "status", self.task, "--json",
                     "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertIsNone(data["heldBy"])
        self.assertEqual(data["nextCommand"], f"/axon:execute {self.task}")

    def test_continue_does_not_block_the_holding_session(self):
        self.preflight(SESSION_A, self.task)
        result = run(self.root, "continue", self.task, "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["nextCommand"],
                         f"/axon:execute {self.task}")

    def test_session_brief_does_not_block_the_holding_session(self):
        run(self.root, "select", self.task, "--context", SESSION_A)
        self.preflight(SESSION_A, self.task)
        result = run(self.root, "session-brief", "--json", "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        brief = json.loads(result.stdout)
        self.assertIsNone(brief["activeTask"]["heldBy"])
        self.assertEqual(brief["activeTask"]["nextCommand"],
                         f"/axon:execute {self.task}")

    def test_show_with_context_reports_the_hold_directly(self):
        # `status` uỷ quyền cho `cmd_show`, nhưng chưa có ca nào gọi thẳng
        # `show TASK-N --context <session>` để chứng minh chính bề mặt đó đã
        # được nối dây — chỉ đi qua `status` là chưa đủ.
        self.preflight(SESSION_A, self.task)
        result = run(self.root, "show", self.task, "--json",
                     "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertIsNotNone(data["heldBy"])
        self.assertEqual(data["heldBy"]["holder"], SESSION_A)
        self.assertEqual(data["nextCommand"], "/axon:tasks")

    def hold_at(self, task_id: str) -> dict:
        """Đóng dấu bằng phiên A rồi đọc bằng phiên B, trả về view của B."""
        run(self.root, "preflight", task_id, "--context", SESSION_A)
        result = run(self.root, "preflight", task_id, "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["requestedTask"]

    def test_the_hold_covers_the_plan_step(self):
        # Lỗ gốc: `task_liveness` chỉ xét lease ở `executing`, nên hai phiên cùng
        # đứng ở `plan` không có tín hiệu nào.
        task = create_task(self.root, "plan-step-probe", preset="full")
        for step in ("discuss", "plan"):
            moved = run(self.root, "transition", task, "--to", step, "--force")
            self.assertEqual(moved.returncode, 0, moved.stderr)
        view = self.hold_at(task)
        self.assertEqual(view["step"], "plan")
        self.assertEqual(view["heldBy"]["holder"], SESSION_A)
        self.assertEqual(view["nextCommand"], "/axon:tasks")

    def test_the_hold_covers_the_ship_step(self):
        # Bước đắt nhất khi hai phiên giẫm chân nhau: cướp version, base nhảy,
        # `.planning/effects` bị sửa ngay giữa lúc ship.
        for step in ("executing", "review"):
            moved = run(self.root, "transition", self.task, "--to", step, "--force")
            self.assertEqual(moved.returncode, 0, moved.stderr)
        make_shippable(self.root, self.task)
        moved = run(self.root, "transition", self.task, "--to", "ship")
        self.assertEqual(moved.returncode, 0, moved.stderr)
        view = self.hold_at(self.task)
        self.assertEqual(view["step"], "ship")
        self.assertEqual(view["heldBy"]["holder"], SESSION_A)
        self.assertEqual(view["nextCommand"], "/axon:tasks")


class HoldIsVisibleInListingsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "listing-probe")
        run(self.root, "preflight", self.task, "--context", SESSION_A)

    def tearDown(self):
        self._tmp.cleanup()

    def test_list_names_the_holder_and_when(self):
        result = run(self.root, "list", "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("held by", result.stdout)
        self.assertIn(SESSION_A, result.stdout)
        self.assertIn("since", result.stdout)

    def test_list_json_carries_the_hold(self):
        result = run(self.root, "list", "--json", "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["held"][self.task]["holder"], SESSION_A)

    def test_report_json_carries_the_hold(self):
        result = run(self.root, "report", "--json", "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {row["id"]: row for row in json.loads(result.stdout)["tasks"]}
        self.assertEqual(rows[self.task]["heldBy"]["holder"], SESSION_A)

    def test_report_attention_names_the_holder(self):
        # Cố ý KHÔNG dùng `assertIn("held", stdout)`: chuỗi đó cũng khớp chính
        # dòng Attention, nên nó không chứng minh được cột FLAGS có gì.
        result = run(self.root, "report", "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"held by {SESSION_A}", result.stdout)

    def test_report_flags_column_shows_held(self):
        # Chứng minh đúng cột FLAGS (không phải dòng Attention) có cờ `held`,
        # khác với `test_report_attention_names_the_holder` ở trên chỉ chứng
        # minh được dòng Attention. Dòng bảng có tiền tố marker (`* `/`← `)
        # trước task id nên không thể `startswith(self.task)` sau khi strip;
        # loại dòng "Attention" (bắt đầu bằng "-") và dòng tóm tắt phía trên
        # bảng (chứa "Suggested next") để chỉ còn đúng dòng dữ liệu bảng.
        result = run(self.root, "report", "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        row = next(line for line in result.stdout.splitlines()
                   if self.task in line and not line.strip().startswith("-")
                   and "Suggested next" not in line)
        self.assertIn("held", row)

    def test_a_task_held_by_another_session_is_not_suggested_next(self):
        # `eligible_next` đã loại task có lease; claim của phiên KHÁC phải cùng
        # luật, nếu không `Suggested next` trỏ vào đúng task mà cột NEXT COMMAND
        # từ chối.
        moved = run(self.root, "transition", self.task, "--to", "ready", "--force")
        self.assertEqual(moved.returncode, 0, moved.stderr)
        result = run(self.root, "list", "--context", SESSION_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Suggested next: —", result.stdout)

    def test_next_refuses_a_task_held_by_another_session(self):
        # `next` là caller thứ tư của `eligible_next`. Không ca nào chạm nó thì
        # nó là bề mặt thứ năm nói một sự thật khác — đúng thứ task này đi diệt.
        moved = run(self.root, "transition", self.task, "--to", "ready", "--force")
        self.assertEqual(moved.returncode, 0, moved.stderr)
        result = run(self.root, "next", "--context", SESSION_B)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no ready task", result.stderr)

    def test_the_holders_own_task_is_still_suggested_next(self):
        # Req 6: người dùng một phiên vừa mở task của chính mình không được mất
        # gợi ý. Đây là ca mà một điều kiện "có claim" trần sẽ làm đỏ.
        moved = run(self.root, "transition", self.task, "--to", "ready", "--force")
        self.assertEqual(moved.returncode, 0, moved.stderr)
        result = run(self.root, "list", "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Suggested next: {self.task}", result.stdout)

    def test_a_listing_without_a_context_is_completely_unchanged(self):
        # Host không phát id phiên (5/6 host) không bao giờ ĐÓNG được dấu, nên nó
        # cũng không được là bên duy nhất BỊ chặn. Không ca nào khác trong file
        # này chạy `list` mà thiếu `--context`, nên nếu thiếu ca này thì một điều
        # kiện lọc bỏ quên `holder is None` sẽ đi qua suite mà không ai thấy.
        moved = run(self.root, "transition", self.task, "--to", "ready", "--force")
        self.assertEqual(moved.returncode, 0, moved.stderr)
        result = run(self.root, "list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Suggested next: {self.task}", result.stdout)
        self.assertNotIn("held by", result.stdout)

    def test_the_holder_sees_no_hold_in_its_own_listing(self):
        result = run(self.root, "list", "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("held by", result.stdout)


class LeaseIdentityTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "lease-identity-probe")

    def tearDown(self):
        self._tmp.cleanup()

    def lease_file(self) -> pathlib.Path:
        return (self.root / ".planning" / "runtime" / "leases"
                / f"{self.task}.json")

    def acquire_as_session_a(self) -> subprocess.CompletedProcess:
        return run(self.root, "lease", self.task, "acquire",
                   "--holder", SESSION_A, "--context", SESSION_A,
                   "--scope", "worktree")

    def test_holder_must_be_the_session_context_id(self):
        result = run(self.root, "lease", self.task, "acquire",
                     "--holder", "agent", "--context", SESSION_B,
                     "--scope", "worktree")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--holder must be this session's context id", result.stderr)

    def test_a_session_bound_lease_refuses_a_caller_that_cannot_prove_its_session(self):
        first = self.acquire_as_session_a()
        self.assertEqual(first.returncode, 0, first.stderr)
        stolen = run(self.root, "lease", self.task, "acquire",
                     "--holder", SESSION_A, "--scope", "worktree")
        self.assertNotEqual(stolen.returncode, 0,
                            "cùng chuỗi holder từ phiên khác phải bị từ chối")
        self.assertIn("--context", stolen.stderr)
        record = json.loads(self.lease_file().read_text(encoding="utf-8"))
        self.assertEqual(record["holder"], SESSION_A)
        self.assertEqual(record["identity"], "session")

    def test_the_same_session_can_still_refresh_its_own_lease(self):
        self.acquire_as_session_a()
        again = self.acquire_as_session_a()
        self.assertEqual(again.returncode, 0, again.stderr)

    def test_a_second_holder_string_is_still_refused(self):
        self.acquire_as_session_a()
        other = run(self.root, "lease", self.task, "acquire",
                    "--holder", SESSION_B, "--context", SESSION_B,
                    "--scope", "worktree")
        self.assertNotEqual(other.returncode, 0)
        self.assertIn(SESSION_A, other.stderr)

    def test_force_still_cannot_steal_a_live_lease_on_acquire(self):
        # Hôm nay `acquire` từ chối holder lệch VÔ ĐIỀU KIỆN — `--force` không
        # cứu được. Bản vá không được nới chỗ này: không requirement nào đòi.
        self.acquire_as_session_a()
        stolen = run(self.root, "lease", self.task, "acquire",
                     "--holder", SESSION_B, "--context", SESSION_B,
                     "--scope", "worktree", "--force")
        self.assertNotEqual(stolen.returncode, 0)
        record = json.loads(self.lease_file().read_text(encoding="utf-8"))
        self.assertEqual(record["holder"], SESSION_A)

    def test_release_is_not_blocked_by_the_identity_guard(self):
        # Chặn một lần nhả khoá là cách bỏ lại một cái khoá không ai gỡ được.
        self.acquire_as_session_a()
        released = run(self.root, "lease", self.task, "release",
                       "--holder", SESSION_A)
        self.assertEqual(released.returncode, 0, released.stderr)
        self.assertFalse(self.lease_file().exists())

    def test_heartbeat_without_lease_names_reacquire(self):
        beat = run(self.root, "lease", self.task, "heartbeat",
                   "--holder", SESSION_A, "--context", SESSION_A)
        self.assertNotEqual(beat.returncode, 0)
        self.assertIn(f"no active lease on {self.task}", beat.stderr)
        self.assertIn(f"lease {self.task} acquire", beat.stderr)

    def test_release_of_already_released_lease_is_noop(self):
        # R2: a cleanup release after the lease is gone must not fail the flow.
        self.assertEqual(self.acquire_as_session_a().returncode, 0)
        first = run(self.root, "lease", self.task, "release", "--holder", SESSION_A)
        self.assertEqual(first.returncode, 0, first.stderr)
        again = run(self.root, "lease", self.task, "release", "--holder", SESSION_A)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout.strip(), self.task)
        self.assertIn(f"lease {self.task}: already released; nothing to do", again.stderr)

    def test_release_after_terminal_task_is_noop(self):
        # R2: the pr-merged path auto-releases and leaves the task terminal.
        self.assertEqual(self.acquire_as_session_a().returncode, 0)
        run(self.root, "lease", self.task, "release", "--holder", SESSION_A)
        cancelled = run(self.root, "cancel", "--reason", "t", self.task)
        self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
        again = run(self.root, "lease", self.task, "release", "--holder", SESSION_A)
        self.assertEqual(again.returncode, 0, again.stderr)

    def test_release_by_foreign_holder_of_live_lease_is_refused(self):
        # R3: kills the mutation "release always exits 0".
        self.assertEqual(self.acquire_as_session_a().returncode, 0)
        foreign = run(self.root, "lease", self.task, "release", "--holder", "other-session")
        self.assertEqual(foreign.returncode, 2)
        self.assertIn("lease belongs to", foreign.stderr)
        self.assertTrue(self.lease_file().exists())

    def test_heartbeat_succeeds_for_the_owning_session_with_context(self):
        # Cùng cách gọi `--host` ở cả hai đầu (không truyền ở đâu cả) để không
        # dính đúng cái bẫy finding #1: host mặc định phải khớp nhau.
        first = self.acquire_as_session_a()
        self.assertEqual(first.returncode, 0, first.stderr)
        beat = run(self.root, "lease", self.task, "heartbeat",
                  "--holder", SESSION_A, "--context", SESSION_A)
        self.assertEqual(beat.returncode, 0, beat.stderr)

    def test_heartbeat_without_context_is_refused_for_a_session_bound_lease(self):
        first = self.acquire_as_session_a()
        self.assertEqual(first.returncode, 0, first.stderr)
        beat = run(self.root, "lease", self.task, "heartbeat",
                  "--holder", SESSION_A)
        self.assertNotEqual(beat.returncode, 0,
                            "lease đã session-bound thì heartbeat phải chứng minh phiên")
        self.assertIn("--context", beat.stderr)

    def test_an_unverified_lease_still_heartbeats_without_context(self):
        # Req 6: lease do một caller không nêu được phiên lấy giữ nguyên hành
        # vi cũ tuyệt đối -- `identity="unverified"` không đòi `--context`.
        acquired = run(self.root, "lease", self.task, "acquire",
                      "--holder", SESSION_A, "--scope", "worktree")
        self.assertEqual(acquired.returncode, 0, acquired.stderr)
        record = json.loads(self.lease_file().read_text(encoding="utf-8"))
        self.assertEqual(record["identity"], "unverified")
        beat = run(self.root, "lease", self.task, "heartbeat",
                  "--holder", SESSION_A)
        self.assertEqual(beat.returncode, 0, beat.stderr)

    def test_heartbeat_from_a_different_host_is_refused_naming_both_hosts(self):
        acquired = run(self.root, "lease", self.task, "acquire",
                      "--holder", SESSION_A, "--context", SESSION_A,
                      "--scope", "worktree", "--host", "machine1")
        self.assertEqual(acquired.returncode, 0, acquired.stderr)
        beat = run(self.root, "lease", self.task, "heartbeat",
                  "--holder", SESSION_A, "--context", SESSION_A,
                  "--host", "machine2")
        self.assertNotEqual(beat.returncode, 0,
                            "hai máy khác nhau không được dùng chung một holder")
        self.assertIn("machine1", beat.stderr)
        self.assertIn("machine2", beat.stderr)

    def test_heartbeat_after_an_ai_host_id_was_given_as_host_is_not_locked_out(self):
        # TASK-578: `--host claude` names the assistant, not a machine.
        acquired = run(self.root, "lease", self.task, "acquire",
                      "--holder", SESSION_A, "--context", SESSION_A,
                      "--scope", "worktree", "--host", "claude")
        self.assertEqual(acquired.returncode, 0, acquired.stderr)
        beat = run(self.root, "lease", self.task, "heartbeat",
                  "--holder", SESSION_A, "--context", SESSION_A)
        self.assertEqual(beat.returncode, 0, beat.stderr)

    def test_ttl_defaults_to_the_policy_value_not_five_minutes(self):
        result = self.acquire_as_session_a()
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(result.stdout)
        heartbeat = dt.datetime.fromisoformat(
            record["heartbeatAt"].replace("Z", "+00:00"))
        expires = dt.datetime.fromisoformat(
            record["expiresAt"].replace("Z", "+00:00"))
        self.assertGreaterEqual((expires - heartbeat).total_seconds(), 1700,
                                "TTL mặc định phải sống lâu hơn một lệnh engine chậm")


class ClaimCleanupTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "cleanup-probe")
        run(self.root, "preflight", self.task, "--context", SESSION_A)

    def tearDown(self):
        self._tmp.cleanup()

    def expire_the_claim(self) -> pathlib.Path:
        path = claim_file(self.root, self.task)
        record = json.loads(path.read_text(encoding="utf-8"))
        record["expiresAt"] = "2020-01-01T00:00:00Z"
        path.write_text(json.dumps(record), encoding="utf-8")
        return path

    def test_cancelling_a_task_removes_its_claim(self):
        # Khẳng định dấu CÓ trước đã: một `assertFalse` trần là ca rỗng khi chạy
        # lẻ trên bản chưa có Task 1, và nó sẽ xanh mà không chứng minh gì.
        self.assertTrue(claim_file(self.root, self.task).exists())
        result = run(self.root, "cancel", self.task, "--reason", "test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(claim_file(self.root, self.task).exists())

    def test_cancelling_by_a_non_canonical_id_still_removes_its_claim(self):
        # `cmd_cancel` phải tự canonical hoá `args.task_id` (như `cmd_run` làm)
        # TRƯỚC khi dùng nó ở `lease_lock(repo, args.task_id)`. `mutate_task`
        # canonical hoá VÀO BIẾN CỤC BỘ của chính nó và không ghi ngược lại
        # `args.task_id`, nên nếu `cmd_cancel` không tự làm, cancel vẫn thành
        # công nhưng `lease_lock`/`lease_path` ngay sau đó nhận thẳng dạng số
        # trần chưa canonical, `check_task_id` bên trong `fail()` với
        # SystemExit(2) trước khi `release_claim` kịp chạy -- dấu chiếm sống
        # sót nguyên TTL trên một task đã terminal.
        self.assertTrue(claim_file(self.root, self.task).exists())
        bare_number = self.task.split("-", 1)[1]
        result = run(self.root, "cancel", bare_number, "--reason", "test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(claim_file(self.root, self.task).exists())

    def test_a_terminal_task_is_never_re_claimed(self):
        # Đây là lý do `archive` và `transition --to done` không cần hook dọn:
        # `preflight` không đóng dấu cho task đã terminal, nên sau `cancel` không
        # có gì mọc lại.
        self.assertTrue(claim_file(self.root, self.task).exists())
        run(self.root, "cancel", self.task, "--reason", "test")
        run(self.root, "preflight", self.task, "--context", SESSION_A)
        self.assertFalse(claim_file(self.root, self.task).exists())

    def test_doctor_survives_a_garbage_claim_filename(self):
        # `claims/*.json` được quét bằng glob, nên một tên rác lọt vào. Đi đường
        # `claim_path` sẽ cho `check_task_id` fail() giữa vòng quét và làm chết
        # `doctor` thay vì báo `stale_claim`.
        (self.root / ".planning" / "runtime" / "claims" / "TASK-.json").write_text(
            "{}", encoding="utf-8")
        result = run(self.root, "doctor")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        codes = [issue["code"] for issue in payload["issues"]]
        self.assertIn("stale_claim", codes)

    def test_doctor_reports_an_expired_claim(self):
        self.expire_the_claim()
        result = run(self.root, "doctor")
        payload = json.loads(result.stdout)
        codes = [issue["code"] for issue in payload["issues"]]
        self.assertIn("stale_claim", codes)

    def test_doctor_fix_clears_an_expired_claim(self):
        path = self.expire_the_claim()
        result = run(self.root, "doctor", "--fix")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(path.exists())

    def test_doctor_fix_keeps_a_live_claim(self):
        path = claim_file(self.root, self.task)
        run(self.root, "doctor", "--fix")
        self.assertTrue(path.exists(), "dọn rác không được xoá dấu còn sống")

    def break_the_policy(self) -> None:
        # `policy.json` được commit và pull từ peer, nên một giá trị xấu của
        # người khác không được giết phiên này.
        (self.root / ".planning" / "project" / "policy.json").write_text(
            json.dumps({"lease": {"defaultTtlSeconds": "not-a-number"}}),
            encoding="utf-8")

    def test_a_broken_policy_from_a_peer_does_not_kill_preflight(self):
        self.break_the_policy()
        result = run(self.root, "preflight", self.task, "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_broken_policy_does_not_trap_the_user_behind_a_claim(self):
        # Đóng được dấu mà không nhả được là kịch bản tệ nhất: `preflight` sống,
        # dấu vẫn mọc, còn đường thoát thì chết. `unclaim` không dùng `--ttl` nên
        # nó không có lý do gì phải đọc policy.
        self.break_the_policy()
        result = run(self.root, "lease", self.task, "unclaim",
                     "--holder", SESSION_A, "--context", SESSION_A)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(claim_file(self.root, self.task).exists())

    def test_shipping_with_discard_outcome_removes_the_claim(self):
        # Nhánh dọn dấu ở `cmd_ship` (khi task đáp `TERMINAL_STATUSES`) chưa có
        # test nào che. `discard` là outcome rẻ nhất (không cần git/provider
        # thật) để chạm nhánh đó.
        task = create_task(self.root, "ship-cleanup-probe", preset="full")
        for step in ("discuss", "plan", "ready", "executing", "review"):
            moved = run(self.root, "transition", task, "--to", step, "--force")
            self.assertEqual(moved.returncode, 0, moved.stderr)
        make_shippable(self.root, task)
        # `--to ship` KHÔNG `--force` chạy `enforce_transition_guards`, đòi
        # `spec.md` + `plan.md` có thật cho preset `full`.
        directory = self.root / ".planning" / "tasks" / task
        (directory / "spec.md").write_text("# spec\n", encoding="utf-8")
        (directory / "plan.md").write_text("# plan\n", encoding="utf-8")
        shipped_transition = run(self.root, "transition", task, "--to", "ship")
        self.assertEqual(shipped_transition.returncode, 0, shipped_transition.stderr)
        run(self.root, "preflight", task, "--context", SESSION_A)
        self.assertTrue(claim_file(self.root, task).exists())
        result = run(self.root, "ship", task, "--outcome", "discard")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(claim_file(self.root, task).exists())


class SingleSessionWalkthroughTest(unittest.TestCase):
    """Acceptance dòng 3, kiểm trực tiếp thay vì suy ra từ vài ca rời rạc.

    Một phiên duy nhất đi hết vòng đời không được gặp thêm bất kỳ cảnh báo nào.
    Ba Critical của các vòng review trước đều thuộc đúng loại lỗ mà một bộ ca rời
    rạc không thấy: chúng chỉ lộ khi đi liền mạch.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = new_repo(self._tmp.name)
        self.task = create_task(self.root, "solo-walk", preset="full")

    def tearDown(self):
        self._tmp.cleanup()

    def test_one_session_walks_draft_to_ship_with_no_new_warning(self):
        steps = ["discuss", "plan", "ready", "executing", "review"]
        for step in steps:
            moved = run(self.root, "transition", self.task, "--to", step, "--force")
            self.assertEqual(moved.returncode, 0, moved.stderr)
            data = json.loads(run(self.root, "preflight", self.task,
                                  "--context", SESSION_A).stdout)
            view = data["requestedTask"]
            self.assertIsNone(view["heldBy"], f"tự chặn chính mình ở bước {step}")
            self.assertNotEqual(view["nextCommand"], "/axon:tasks",
                                f"tự đẩy mình về chooser ở bước {step}")
            listing = run(self.root, "list", "--context", SESSION_A)
            self.assertNotIn("held by", listing.stdout,
                             f"tự báo bị giữ ở bước {step}")
        make_shippable(self.root, self.task)
        # `--to ship` KHÔNG `--force` chạy `enforce_transition_guards`, và guard
        # đó (`task_state.py:11471-11476`) đòi `spec.md` + `plan.md` có thật.
        # Năm bước trên sống sót chỉ vì chúng có `--force`.
        directory = self.root / ".planning" / "tasks" / self.task
        (directory / "spec.md").write_text("# spec\n", encoding="utf-8")
        (directory / "plan.md").write_text("# plan\n", encoding="utf-8")
        shipped = run(self.root, "transition", self.task, "--to", "ship")
        self.assertEqual(shipped.returncode, 0, shipped.stderr)
        data = json.loads(run(self.root, "preflight", self.task,
                              "--context", SESSION_A).stdout)
        self.assertIsNone(data["requestedTask"]["heldBy"])


PLUGIN_ROOT = REPO_ROOT / "plugins" / "axon"


_AXON_REF = re.compile(r"^<!-- axon-ref: (references/[a-z0-9-]+\.md) -->\n[^\n]*\n\n?", re.M)


def splice_skill(path: pathlib.Path) -> str:
    """Return a SKILL.md with each on-demand reference spliced back where its marker sits."""
    text = path.read_text(encoding="utf-8")
    if path.name != "SKILL.md":
        return text
    return _AXON_REF.sub(
        lambda m: (path.parent / m.group(1)).read_text(encoding="utf-8").split("\n", 3)[3], text)


class DeliveredRuleTest(unittest.TestCase):
    """Luật nằm trong đầu người viết plan thì không tới được agent nào.

    Bốn file dưới đây là nơi một agent thật đọc trước khi gọi `lease`, nên chúng
    phải nói ra chính cái mà engine vừa cưỡng chế. Mỗi assertion nhắm vào một
    chuỗi HÔM NAY CHƯA CÓ trong file — kiểm chuỗi đã tồn tại sẵn là một ca xanh
    giả.
    """

    def read(self, *parts: str) -> str:
        return splice_skill(PLUGIN_ROOT.joinpath(*parts))

    def test_session_start_hook_lists_lease_among_context_commands(self):
        text = self.read("hooks", "session-start")
        self.assertIn("lease", text.split("<AXON-SESSION-CONTEXT>")[0][-900:],
                      "danh sách lệnh phải kèm --context còn thiếu `lease`")

    def test_task_state_skill_documents_the_claim(self):
        text = self.read("skills", "task-state", "SKILL.md")
        self.assertIn("runtime/claims", text)
        self.assertIn("unclaim", text)

    def test_executing_tasks_skill_names_the_session_as_lease_holder(self):
        text = self.read("skills", "executing-tasks", "SKILL.md")
        self.assertIn("AXON-SESSION-CONTEXT", text)

    def test_tasks_command_refuses_to_dispatch_a_held_task(self):
        text = self.read("commands", "tasks.md")
        self.assertIn("heldBy", text)
        self.assertIn("unclaim", text)

    def test_every_command_that_spells_out_lease_acquire_passes_context(self):
        """Req 5 chết ở đúng bước đắt nhất nếu bỏ sót một file ở đây.

        `acquire` không kèm `--context` ghi `identity="unverified"`, và
        `enforce_lease_identity` bỏ qua hẳn một bản ghi như vậy. Bốn file dưới
        đây tự đánh vần lệnh lease, nên chúng — chứ không phải SKILL.md — là thứ
        agent thật đọc trước khi gọi.

        Quét trên văn bản đã gộp khoảng trắng, KHÔNG quét theo dòng: `ship.md` và
        `review.md` để giá trị `--holder` rớt xuống dòng sau, còn `orchestrate.md`
        tách cả chữ `lease` khỏi `TASK-NNN acquire`. Quét theo dòng vừa bỏ sót
        đúng những chỗ đó, vừa bắt nhầm văn xuôi có chữ "acquired".
        """
        pattern = re.compile(r"lease\s+TASK-NNN\s+acquire\b(.{0,160})")
        for name in ("ship.md", "review.md", "debug.md", "orchestrate.md"):
            text = " ".join(self.read("commands", name).split())
            calls = pattern.findall(text)
            self.assertTrue(calls, f"{name}: không tìm thấy lời gọi lease acquire")
            for call in calls:
                with self.subTest(command=name, call=call[:60]):
                    self.assertIn("--context", call)

    def test_every_command_that_describes_heartbeat_ties_it_to_context(self):
        """TASK-185 C1: agent thật đọc câu hướng dẫn heartbeat trước khi gọi, và
        `enforce_lease_identity` so khớp `--holder`/`--context` giữa acquire và
        heartbeat cho CÙNG một lease. Một câu chỉ nói "heartbeat" mà không neo
        lại `--context` (hay không nói rõ "same flags"/"same way" như acquire)
        là lời hứa suông: agent làm đúng chữ vẫn gọi heartbeat thiếu
        `--context`, lease rơi về `identity="unverified"` giữa một acquire đã
        `identity="session"`, và `enforce_lease_identity` từ chối chính heartbeat
        đó.

        `ship.md`/`review.md` không hề nhắc "heartbeat" (acquire rồi release
        ngay, không có vòng lặp cần làm mới lease) nên không có gì để quét ở đó
        — vòng lặp chỉ chạy trên file THẬT SỰ có nhắc từ này.

        Chỉ xét LẦN NHẮC ĐẦU TIÊN mỗi file: đó là câu chỉ dẫn thật (nêu ra
        flag/tham chiếu), các lần nhắc lại sau chỉ là biện minh ngắn ("keep
        heartbeating") không tự đứng thành một chỉ dẫn gọi lệnh mới, nên không
        cần lặp lại bằng chứng.

        Cửa sổ chỉ nhìn VỀ SAU vị trí chữ "heartbeat", không nhìn ngược lại
        phía trước: câu acquire liền kề phía trước luôn có `--context` (test
        khác đã ghim riêng), nên một cửa sổ hai chiều bắt nhầm bằng chứng đó
        và vẫn xanh dù câu heartbeat tự nó không neo gì cả — đúng lỗ hổng
        TASK-185 vòng review 2 chỉ ra. `debug.md`/`orchestrate.md` không nhắc
        lại `--context` bằng chữ sau "heartbeat" — chúng neo bằng "same
        flags"/"same way" (đọc lại câu thật: "heartbeat it the same way (same
        flags, ...)" / "heartbeat it between steps with the same flags"), nên
        bằng chứng hợp lệ là MỘT trong hai cụm.
        """
        for name in ("ship.md", "review.md", "debug.md", "orchestrate.md"):
            text = " ".join(self.read("commands", name).split())
            match = re.search(r"heartbeat", text)
            if match is None:
                continue
            window = text[match.end():match.end() + 120]
            with self.subTest(command=name):
                self.assertTrue(
                    "--context" in window or "same flags" in window,
                    f"{name}: 'heartbeat' được nhắc mà không thấy bằng chứng "
                    "--context/'same flags' NGAY SAU nó")

    def test_executing_tasks_skill_spells_out_context_for_acquire_and_heartbeat(self):
        """Pin trực tiếp TASK-185 C1: trước fix, SKILL.md nói "Heartbeat under
        the same holder in every case" — chỉ nói "same holder", không nói phải
        kèm `--context`. Dòng acquire ngay phía trên đã đúng, nhưng agent làm
        đúng CHỮ của câu heartbeat thì gọi thiếu `--context` — và
        `enforce_lease_identity` (chạy trên nhánh heartbeat) từ chối chính lời
        gọi đó, vì lease đã acquire với `identity="session"`."""
        text = " ".join(
            self.read("skills", "executing-tasks", "SKILL.md").split())
        acquire_calls = re.findall(r"lease\s+acquire\b(.{0,160})", text)
        self.assertTrue(acquire_calls,
                        "SKILL.md: không tìm thấy lời gọi lease acquire")
        for call in acquire_calls:
            with self.subTest(call=call[:60]):
                self.assertIn("--context", call)
        heartbeat_mentions = list(re.finditer(r"[Hh]eartbeat", text))
        self.assertTrue(heartbeat_mentions,
                        "SKILL.md: không tìm thấy chỉ dẫn heartbeat")
        for match in heartbeat_mentions:
            window = text[max(0, match.start() - 250):match.start() + 250]
            with self.subTest(at=match.start()):
                self.assertIn("--context", window,
                    "SKILL.md: 'heartbeat' được nhắc mà không thấy bằng chứng "
                    "--context ở gần đó")


if __name__ == "__main__":
    unittest.main()
