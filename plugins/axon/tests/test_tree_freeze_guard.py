"""Guard: một lượt suite mà cây đổi giữa chừng phải KÊU, không được in OK.

Hỏng kiểu này im lặng và trông y hệt một lượt xanh thật, nên test ở đây kiểm
đúng cái phần làm nó ồn lên: dấu vân tay cây lúc launch, lúc exit, và exit code
khi hai cái đó lệch nhau.
"""

import contextlib
import importlib.util
import io
import pathlib
import sys
import unittest
from unittest import mock

RUNNER = pathlib.Path(__file__).parents[1] / "scripts" / "run_tests.py"
SPEC = importlib.util.spec_from_file_location("axon_test_runner_freeze", RUNNER)
runner = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(runner)

HEAD_A = "1111111111111111111111111111111111111111"
HEAD_B = "2222222222222222222222222222222222222222"


def clean_at(head):
    return {"available": True, "head": head, "dirty": ""}


def dirty_at(head, entries=(" M plugins/axon/scripts/run_tests.py",)):
    return {"available": True, "head": head, "dirty": "\n".join(entries)}


def unavailable():
    return {"available": False, "head": None, "dirty": None}


def passing_suite():
    return unittest.FunctionTestCase(lambda: None)


def failing_suite():
    def body():
        raise AssertionError("deliberate failure")

    return unittest.FunctionTestCase(body)


class RunGuardTest(unittest.TestCase):
    def _run(self, fingerprints, suite):
        """Drive runner.run() with a scripted fingerprint sequence."""
        buffer = io.StringIO()
        with mock.patch.object(
            runner, "tree_fingerprint", side_effect=fingerprints
        ), mock.patch.object(runner, "load_tests", return_value=suite):
            with contextlib.redirect_stdout(buffer):
                exit_code = runner.run(("fixture.py",))
        return exit_code, buffer.getvalue()

    def test_launch_fingerprint_is_printed_with_head_and_dirty_marker(self):
        launch = dirty_at(HEAD_A, (" M plugins/axon/scripts/run_tests.py",))
        exit_code, output = self._run([launch, launch], passing_suite())

        self.assertEqual(exit_code, 0)
        self.assertIn(HEAD_A[:12], output)
        self.assertIn("dirty", output)

    def test_clean_launch_is_reported_as_clean(self):
        launch = clean_at(HEAD_A)
        _, output = self._run([launch, launch], passing_suite())

        self.assertIn("clean", output)
        self.assertNotIn("dirty", output)

    def test_head_change_during_run_voids_the_result(self):
        exit_code, output = self._run(
            [clean_at(HEAD_A), clean_at(HEAD_B)], passing_suite()
        )

        self.assertEqual(
            exit_code,
            1,
            "a passing suite whose HEAD moved mid-run must not exit 0",
        )
        lowered = output.lower()
        self.assertIn("void", lowered)
        self.assertIn(HEAD_A[:12], output)
        self.assertIn(HEAD_B[:12], output)

    def test_dirty_state_change_during_run_voids_the_result(self):
        exit_code, output = self._run(
            [clean_at(HEAD_A), dirty_at(HEAD_A)], passing_suite()
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("void", output.lower())

    def test_void_message_says_rerun_on_a_settled_tree(self):
        _, output = self._run([clean_at(HEAD_A), clean_at(HEAD_B)], passing_suite())

        self.assertIn("re-run", output.lower())

    def test_stable_tree_passes_a_passing_suite_through(self):
        launch = clean_at(HEAD_A)
        exit_code, _ = self._run([launch, launch], passing_suite())

        self.assertEqual(exit_code, 0)

    def test_stable_tree_passes_a_failing_suite_through(self):
        launch = clean_at(HEAD_A)
        exit_code, output = self._run([launch, launch], failing_suite())

        self.assertEqual(exit_code, 1)
        self.assertNotIn("void", output.lower())

    def test_missing_git_reports_unknown_and_returns_suite_exit_code(self):
        with mock.patch.object(runner, "_git", return_value=None):
            buffer = io.StringIO()
            with mock.patch.object(
                runner, "load_tests", return_value=failing_suite()
            ):
                with contextlib.redirect_stdout(buffer):
                    exit_code = runner.run(("fixture.py",))
        output = buffer.getvalue()

        self.assertEqual(exit_code, 1, "suite failure must survive a blind guard")
        self.assertIn("unknown", output.lower())
        self.assertNotIn("clean", output.lower())

    def test_missing_git_does_not_void_a_passing_suite(self):
        with mock.patch.object(runner, "_git", return_value=None):
            buffer = io.StringIO()
            with mock.patch.object(
                runner, "load_tests", return_value=passing_suite()
            ):
                with contextlib.redirect_stdout(buffer):
                    exit_code = runner.run(("fixture.py",))

        self.assertEqual(exit_code, 0)
        self.assertNotIn("void", buffer.getvalue().lower())


class TimingJsonTest(unittest.TestCase):
    """TASK-338: `--timing-json` is observability only. It must report the verdict
    truthfully (passed / failed / void) and never change selection, execution,
    stdout or the exit code."""

    def setUp(self):
        import json
        import tempfile
        self.json = json
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / "timing.json"

    def _run(self, fingerprints, suite, timing=True):
        buffer = io.StringIO()
        with mock.patch.object(
            runner, "tree_fingerprint", side_effect=fingerprints
        ), mock.patch.object(runner, "load_tests", return_value=suite):
            with contextlib.redirect_stdout(buffer):
                if timing:
                    code = runner.run(("fixture.py",), timing_path=str(self.path))
                else:
                    code = runner.run(("fixture.py",))
        return code, buffer.getvalue()

    def _timing(self):
        return self.json.loads(self.path.read_text(encoding="utf-8"))

    def test_passed_run_records_selection_counts_and_valid_freeze(self):
        launch = clean_at(HEAD_A)
        code, _ = self._run([launch, launch], passing_suite())
        data = self._timing()
        self.assertEqual(code, 0)
        self.assertEqual(data["verdict"], "passed")
        self.assertEqual(data["mode"], "serial")
        self.assertEqual(data["jobs"], 1)
        self.assertEqual(data["selection"], ["fixture.py"])
        self.assertEqual(data["testsRun"], 1)
        self.assertEqual((data["failures"], data["errors"]), (0, 0))
        self.assertTrue(data["freeze"]["valid"])
        self.assertGreaterEqual(data["wallSeconds"], 0)

    def test_failed_run_is_not_reported_as_passed(self):
        launch = clean_at(HEAD_A)
        code, _ = self._run([launch, launch], failing_suite())
        data = self._timing()
        self.assertEqual(code, 1)
        self.assertEqual(data["verdict"], "failed")
        self.assertEqual(data["failures"], 1)
        self.assertTrue(data["freeze"]["valid"])

    def test_void_run_is_void_even_when_every_test_passed(self):
        code, _ = self._run([clean_at(HEAD_A), clean_at(HEAD_B)], passing_suite())
        data = self._timing()
        self.assertEqual(code, 1)
        self.assertEqual(data["verdict"], "void")
        self.assertFalse(data["freeze"]["valid"])
        self.assertEqual(data["freeze"]["launch"]["head"], HEAD_A)
        self.assertEqual(data["freeze"]["settled"]["head"], HEAD_B)

    def test_timing_does_not_change_stdout_or_exit_code(self):
        launch = clean_at(HEAD_A)
        for fingerprints, suite in (([launch, launch], passing_suite()),
                                    ([launch, launch], failing_suite()),
                                    ([clean_at(HEAD_A), clean_at(HEAD_B)],
                                     passing_suite())):
            plain = self._run(list(fingerprints), suite, timing=False)
            timed = self._run(list(fingerprints), suite, timing=True)
            self.assertEqual(timed[0], plain[0])
            self.assertEqual(self._normalize(timed[1]), self._normalize(plain[1]))

    @staticmethod
    def _normalize(text):
        import re
        # unittest prints "Ran N tests in 0.001s"; the duration is the only noise.
        return re.sub(r"in \d+\.\d+s", "in Xs", text)

    def test_unwritable_timing_path_never_changes_the_verdict(self):
        launch = clean_at(HEAD_A)
        buffer = io.StringIO()
        with mock.patch.object(
            runner, "tree_fingerprint", side_effect=[launch, launch]
        ), mock.patch.object(runner, "load_tests", return_value=passing_suite()):
            with contextlib.redirect_stdout(buffer):
                code = runner.run(("fixture.py",),
                                  timing_path=self.tmp.name)  # a directory
        self.assertEqual(code, 0)


class FingerprintTest(unittest.TestCase):
    def _fake_git(self, calls, porcelain=" M plugins/axon/scripts/run_tests.py\n"):
        def fake_git(*args):
            calls.append(args)
            if args[0] == "rev-parse":
                return HEAD_A + "\n"
            return porcelain

        return fake_git

    def test_fingerprint_reads_head_and_both_porcelain_scopes(self):
        calls = []
        with mock.patch.object(runner, "_git", side_effect=self._fake_git(calls)):
            fingerprint = runner.tree_fingerprint()

        self.assertTrue(fingerprint["available"])
        self.assertEqual(fingerprint["head"], HEAD_A)
        self.assertIn(("rev-parse", "HEAD"), calls)
        porcelain = [args for args in calls if args[0] == "status"]
        # Hai lần: cây trừ `.planning`, rồi riêng `.planning/effects` — pathspec
        # loại trừ của git thắng pathspec bao gồm nên không gộp được.
        self.assertEqual(len(porcelain), 2)
        for path in runner.READ_SURFACE:
            self.assertIn(path, porcelain[0])
        for path in runner.EFFECTS_SURFACE:
            self.assertIn(path, porcelain[1])

    def test_public_docs_and_root_readme_are_inside_the_watched_surface(self):
        """Contract test đọc `docs/**` và `README.md` ở gốc từ đĩa.

        Bản đầu của guard chỉ canh `plugins/axon`, nên sửa `docs/vi/*.md` giữa
        lúc suite chạy vẫn báo `clean` — mù đúng chỗ phải canh. Vùng đọc mặc
        định phải là cả repo, và loại trừ duy nhất được phép là `.planning`.
        """
        self.assertEqual(runner.READ_SURFACE[0], ".")
        excludes = [item for item in runner.READ_SURFACE if item.startswith(":(")]
        self.assertEqual(excludes, [":(exclude).planning"])

    def test_effects_are_watched_even_though_planning_is_excluded(self):
        self.assertIn(".planning/effects", runner.EFFECTS_SURFACE)

    def test_fingerprint_is_unavailable_when_git_fails(self):
        with mock.patch.object(runner, "_git", return_value=None):
            fingerprint = runner.tree_fingerprint()

        self.assertFalse(fingerprint["available"])

    def test_fingerprint_is_unavailable_when_only_the_effects_probe_fails(self):
        def fake_git(*args):
            if args[0] == "rev-parse":
                return HEAD_A + "\n"
            if ".planning/effects" in args:
                return None
            return ""

        with mock.patch.object(runner, "_git", side_effect=fake_git):
            fingerprint = runner.tree_fingerprint()

        self.assertFalse(
            fingerprint["available"],
            "a half-read fingerprint must not be reported as a clean one",
        )

    def test_git_helper_returns_none_when_git_is_missing(self):
        with mock.patch.object(
            runner.subprocess, "run", side_effect=FileNotFoundError("git")
        ):
            self.assertIsNone(runner._git("rev-parse", "HEAD"))


class RequireCleanTest(unittest.TestCase):
    def _main(self, argv, fingerprint):
        buffer = io.StringIO()
        with mock.patch.object(
            runner, "tree_fingerprint", return_value=fingerprint
        ), mock.patch.object(runner, "run", return_value=0) as run_mock:
            with mock.patch.object(sys, "argv", ["run_tests.py", *argv]):
                with contextlib.redirect_stdout(buffer):
                    exit_code = runner.main()
        return exit_code, buffer.getvalue(), run_mock

    def test_require_clean_refuses_dirty_tree_without_running_tests(self):
        exit_code, output, run_mock = self._main(
            ["fast", "--require-clean"], dirty_at(HEAD_A)
        )

        self.assertNotEqual(exit_code, 0)
        run_mock.assert_not_called()
        self.assertIn("run_tests.py", output)

    def test_require_clean_accepts_a_clean_tree(self):
        exit_code, _, run_mock = self._main(
            ["fast", "--require-clean"], clean_at(HEAD_A)
        )

        self.assertEqual(exit_code, 0)
        run_mock.assert_called_once()

    def test_dirty_launch_without_the_flag_still_runs(self):
        exit_code, _, run_mock = self._main(["fast"], dirty_at(HEAD_A))

        self.assertEqual(exit_code, 0)
        run_mock.assert_called_once()

    def test_require_clean_refuses_when_fingerprint_is_unavailable(self):
        exit_code, output, run_mock = self._main(
            ["fast", "--require-clean"], unavailable()
        )

        self.assertNotEqual(
            exit_code,
            0,
            "--require-clean cannot pass a precondition it could not check",
        )
        run_mock.assert_not_called()
        self.assertIn("unknown", output.lower())


class RegistrationTest(unittest.TestCase):
    def test_guard_suite_runs_in_a_shipping_tier(self):
        suite = "plugins/axon/tests/test_tree_freeze_guard.py"
        self.assertIn(suite, runner.FAST_FILES)
        self.assertIn(suite, runner.ALL_FILES)

    def test_runner_change_still_selects_the_whole_suite(self):
        self.assertEqual(
            runner.affected_files(["plugins/axon/scripts/run_tests.py"]),
            runner.ALL_FILES,
        )


if __name__ == "__main__":
    unittest.main()
