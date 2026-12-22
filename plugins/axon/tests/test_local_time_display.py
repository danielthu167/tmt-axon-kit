"""Output cho người đọc hiện giờ theo múi giờ máy; lưu trữ và --json vẫn UTC.

TASK-198: trước đây `list`/`report`/`log` in thẳng chuỗi ISO UTC (`...Z`) và
người dùng phải tự cộng +7 trong đầu. Máy đọc (`--json`, file trạng thái, sổ
sự kiện) giữ nguyên UTC vì đó là hợp đồng.
"""

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = REPO_ROOT / "plugins" / "axon" / "scripts"
SCRIPT = SCRIPTS / "task_state.py"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (  # noqa: E402
    init_temp_repo, install_fake_github_identity)

SESSION_A = "claude:aaaaaaaaaaaaaaaa"
SESSION_B = "codex:bbbbbbbbbbbbbbbb"
LOCAL_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \+07")
UTC_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?Z")


def run(root: pathlib.Path, *args: str, tz: str = "Asia/Ho_Chi_Minh"
        ) -> subprocess.CompletedProcess:
    env = dict(os.environ, TZ=tz)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(root), *args],
        capture_output=True, text=True, env=env)


class _TZ:
    def __init__(self, name: str):
        self.name = name

    def __enter__(self):
        self.old = os.environ.get("TZ")
        os.environ["TZ"] = self.name
        time.tzset()

    def __exit__(self, *exc):
        if self.old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self.old
        time.tzset()


class FormatLocalTimeTest(unittest.TestCase):
    def test_converts_to_machine_zone_with_visible_offset(self):
        from axon_state.rendering import format_local_time
        with _TZ("Asia/Ho_Chi_Minh"):
            self.assertEqual(format_local_time("2026-09-12T01:02:03Z"),
                             "2026-09-12 08:02:03 +07")
            self.assertEqual(format_local_time("2026-09-12T20:30:00+00:00"),
                             "2026-09-13 03:30:00 +07")

    def test_utc_zone_keeps_utc_clock(self):
        from axon_state.rendering import format_local_time
        with _TZ("UTC"):
            self.assertEqual(format_local_time("2026-09-12T01:02:03Z"),
                             "2026-09-12 01:02:03 +00")

    def test_half_hour_offset_is_not_truncated(self):
        from axon_state.rendering import format_local_time
        with _TZ("Asia/Kolkata"):
            self.assertEqual(format_local_time("2026-09-12T01:00:00Z"),
                             "2026-09-12 06:30:00 +0530")

    def test_unparseable_or_empty_is_returned_unchanged(self):
        from axon_state.rendering import format_local_time
        for value in ("", "not-a-time", "—"):
            self.assertEqual(format_local_time(value), value)
        self.assertEqual(format_local_time(None), "")


class CliLocalTimeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = init_temp_repo(self._tmp.name, "repo")
        install_fake_github_identity(self.root)
        result = run(self.root, "create", "--title", "tz-probe", "--slug",
                     "tz-probe", "--preset", "fast-track")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.task = result.stdout.strip().splitlines()[-1]

    def tearDown(self):
        self._tmp.cleanup()

    def test_show_text_is_local_and_json_stays_utc(self):
        text = run(self.root, "show", self.task)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertRegex(text.stdout, r"Updated\s*:\s*" +LOCAL_RE.pattern)
        self.assertNotRegex(text.stdout, UTC_ISO_RE)
        raw = run(self.root, "show", self.task, "--json")
        self.assertEqual(raw.returncode, 0, raw.stderr)
        payload = json.loads(raw.stdout)
        self.assertTrue(payload["updatedAt"].endswith("Z"), payload["updatedAt"])

    def test_log_text_is_local_and_json_stays_utc(self):
        text = run(self.root, "log", self.task)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertRegex(text.stdout.splitlines()[0], "^" + LOCAL_RE.pattern)
        self.assertNotRegex(text.stdout.split("{")[0], UTC_ISO_RE)
        raw = run(self.root, "log", self.task, "--json")
        events = json.loads(raw.stdout)
        self.assertTrue(events[0]["ts"].endswith("Z"), events[0]["ts"])

    def test_held_since_is_local_in_list_and_report(self):
        run(self.root, "preflight", self.task, "--context", SESSION_A)
        for verb in ("list", "report"):
            result = run(self.root, verb, "--context", SESSION_B)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertRegex(result.stdout, "since " + LOCAL_RE.pattern, verb)
            self.assertNotRegex(result.stdout, UTC_ISO_RE, verb)


if __name__ == "__main__":
    unittest.main()
