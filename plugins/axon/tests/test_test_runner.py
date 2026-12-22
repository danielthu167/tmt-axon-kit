import ast
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import time
import types
import unittest
from unittest import mock

RUNNER = pathlib.Path(__file__).parents[1] / "scripts" / "run_tests.py"
SPEC = importlib.util.spec_from_file_location("axon_test_runner", RUNNER)
runner = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(runner)


class TestRunnerTest(unittest.TestCase):
    def test_run_uses_repo_root_cwd_and_restores_callers_cwd(self):
        observed = []
        suite = unittest.FunctionTestCase(
            lambda: observed.append(pathlib.Path.cwd())
        )
        original_cwd = pathlib.Path.cwd()
        with tempfile.TemporaryDirectory() as temp:
            os.chdir(temp)
            try:
                with mock.patch.object(runner, "load_tests", return_value=suite):
                    exit_code = runner.run(("fixture.py",))
                restored_cwd = pathlib.Path.cwd()
            finally:
                os.chdir(original_cwd)

        self.assertEqual(exit_code, 0)
        self.assertEqual(observed, [runner.REPO_ROOT.resolve()])
        self.assertEqual(restored_cwd, pathlib.Path(temp).resolve())

    def test_module_loader_runs_unittest_cases_and_tmp_path_functions(self):
        self.assertTrue(
            hasattr(runner, "load_tests_from_module"),
            "runner must bridge top-level test functions into unittest",
        )
        observed = []
        module = types.ModuleType("axon_runner_mixed_fixture")

        class OrdinaryTest(unittest.TestCase):
            def test_case(self):
                observed.append(("case", None))

        OrdinaryTest.__module__ = module.__name__

        def test_function(tmp_path):
            self.assertIsInstance(tmp_path, pathlib.Path)
            self.assertTrue(tmp_path.is_dir())
            observed.append(("function", tmp_path))

        test_function.__module__ = module.__name__
        module.OrdinaryTest = OrdinaryTest
        module.test_function = test_function

        result = unittest.TestResult()
        runner.load_tests_from_module(module).run(result)

        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        self.assertEqual(result.testsRun, 2)
        self.assertEqual([kind for kind, _ in observed], ["case", "function"])
        self.assertFalse(observed[1][1].exists())

    def test_module_loader_fails_closed_for_unsupported_function_fixture(self):
        self.assertTrue(
            hasattr(runner, "load_tests_from_module"),
            "runner must bridge top-level test functions into unittest",
        )
        module = types.ModuleType("axon_runner_unsupported_fixture")

        def test_function(monkeypatch):
            self.fail("unsupported fixture function must not be invoked")

        test_function.__module__ = module.__name__
        module.test_function = test_function

        result = unittest.TestResult()
        runner.load_tests_from_module(module).run(result)

        self.assertFalse(result.wasSuccessful())
        self.assertEqual(result.testsRun, 1)
        details = "\n".join(trace for _, trace in result.errors + result.failures)
        self.assertIn("unsupported fixture signature", details)
        self.assertIn("monkeypatch", details)

    def test_all_tier_contains_every_test_module(self):
        discovered = {
            path.relative_to(runner.REPO_ROOT).as_posix()
            for path in (runner.PLUGIN_ROOT / "tests").glob("test_*.py")
        }
        self.assertEqual(set(runner.ALL_FILES), discovered)

    def test_changed_paths_outside_this_tree_are_named(self):
        real = "plugins/axon/scripts/run_tests.py"
        elsewhere = "/somewhere/else/plugins/axon/scripts/run_tests.py"
        self.assertEqual(runner.changed_outside_tree([real]), [])
        climbs = f"../{runner.REPO_ROOT.name}/../outside/run_tests.py"
        self.assertEqual(runner.changed_outside_tree([real, "nope/gone.py", elsewhere, climbs]),
                         ["nope/gone.py", elsewhere, climbs])

    def test_affected_run_warns_about_paths_outside_this_tree_and_still_runs(self):
        output = io.StringIO()
        argv = ["run_tests.py", "affected", "--changed", "nope/gone.py"]
        with mock.patch("sys.argv", argv), \
                mock.patch.object(runner, "affected_files", side_effect=SystemExit(0)), \
                contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            runner.main()
        self.assertIn(f"not in {runner.REPO_ROOT}", output.getvalue())
        self.assertIn("nope/gone.py", output.getvalue())

    def test_known_module_selects_targeted_test(self):
        self.assertEqual(
            runner.affected_files(
                ["plugins/axon/scripts/axon_state/rendering.py"]
            ),
            ("plugins/axon/tests/test_rendering.py",),
        )

    def test_cross_cutting_engine_change_selects_all(self):
        self.assertEqual(
            runner.affected_files(["plugins/axon/scripts/task_state.py"]),
            runner.ALL_FILES,
        )

    def test_new_test_file_self_maps_instead_of_widening_to_all(self):
        self.assertEqual(
            runner.affected_files(
                ["plugins/axon/tests/test_preflight_payload.py"]
            ),
            ("plugins/axon/tests/test_preflight_payload.py",),
        )

    def test_unknown_change_selects_all(self):
        self.assertEqual(
            runner.affected_files(["plugins/axon/commands/task.md"]),
            runner.ALL_FILES,
        )

    def test_installer_suites_are_in_all_and_affected_runs(self):
        wizard_test = "plugins/axon/tests/test_install_wizard.py"
        global_test = "plugins/axon/tests/test_install_global.py"
        effect_test = "plugins/axon/tests/test_refresh_all_ai_effect.py"
        registry_test = "plugins/axon/tests/test_install_registry.py"
        refresh_test = "plugins/axon/tests/test_refresh_all.py"
        refresh_installs_effect_test = "plugins/axon/tests/test_refresh_installs_effect.py"
        for suite in (
            wizard_test,
            global_test,
            effect_test,
            registry_test,
            refresh_test,
            refresh_installs_effect_test,
        ):
            self.assertIn(suite, runner.ALL_FILES)
        # install_wizard feeds both the wizard suite and the refresh path (refresh_all
        # imports refresh_marketplace_host from it), so its registry-aware refresh test runs too.
        self.assertEqual(
            runner.affected_files(["plugins/axon/scripts/install_wizard.py"]),
            (wizard_test, effect_test, refresh_test),
        )

    def test_hardening_and_bundle_suites_are_in_all(self):
        for suite in (
            "plugins/axon/tests/test_gitio_hardening.py",
            "plugins/axon/tests/test_bundle_sync.py",
        ):
            self.assertIn(suite, runner.ALL_FILES)

    def test_tiers_never_overlap(self):
        # Một file nằm ở hai tier là chạy hai lần trong `all` — và là dấu hiệu
        # một lượt "move sang tier" mới làm dở dang.
        for left, right in (("FAST_FILES", "SLOW_FILES"),
                            ("FAST_FILES", "UNCATEGORIZED_FILES"),
                            ("SLOW_FILES", "UNCATEGORIZED_FILES")):
            self.assertEqual(
                set(getattr(runner, left)) & set(getattr(runner, right)), set(),
                f"{left} and {right} overlap")

    def test_inline_first_execution_suites_run_in_a_shipping_tier(self):
        # `fast` và `slow` là hai lệnh dùng làm BẰNG CHỨNG lúc ship. Suite chỉ
        # nằm trong ALL_FILES thì một lượt verify xanh vẫn chưa hề chạy tới nó.
        tiered = set(runner.FAST_FILES) | set(runner.SLOW_FILES)
        for suite in (
            "plugins/axon/tests/test_branch_naming.py",
            "plugins/axon/tests/test_mode_switch.py",
            "plugins/axon/tests/test_gitio_hardening.py",
            "plugins/axon/tests/test_ship_inline_to_l3.py",
            "plugins/axon/tests/test_inline_checkpoint.py",
            "plugins/axon/tests/test_ship_materialize_inline.py",
        ):
            self.assertIn(suite, tiered)

    def test_command_doc_invariants_run_in_fast_and_all(self):
        suite = "plugins/axon/tests/test_command_doc_invariants.py"
        self.assertIn(suite, runner.FAST_FILES)
        self.assertIn(suite, runner.ALL_FILES)

    def test_tier_partition_is_total(self):
        # TASK-169. `test_tiers_never_overlap` above proves no file is in two tiers;
        # this proves none is in zero. A file in neither `fast` nor `slow` is code that
        # a green verify never executed, and both tiers are used as ship evidence.
        self.assertEqual(runner.UNCATEGORIZED_FILES, ())
        self.assertEqual(
            set(runner.FAST_FILES) | set(runner.SLOW_FILES), set(runner.ALL_FILES)
        )

    def test_explicit_test_file_selection_under_plugins_axon_tests(self):
        files = runner.resolve_explicit_test_files(
            ["plugins/axon/tests/test_pre_tool_use_hook.py"]
        )
        self.assertEqual(
            files, ("plugins/axon/tests/test_pre_tool_use_hook.py",)
        )
        multi = runner.resolve_explicit_test_files(
            [
                "plugins/axon/tests/test_pre_tool_use_hook.py",
                "plugins/axon/tests/test_test_runner.py",
            ]
        )
        self.assertEqual(
            multi,
            (
                "plugins/axon/tests/test_pre_tool_use_hook.py",
                "plugins/axon/tests/test_test_runner.py",
            ),
        )

    def test_explicit_test_file_selection_rejects_escape(self):
        with self.assertRaises(ValueError):
            runner.resolve_explicit_test_files(
                ["plugins/axon/scripts/task_state.py"]
            )
        with self.assertRaises(ValueError):
            runner.resolve_explicit_test_files(
                ["plugins/axon/tests/../scripts/task_state.py"]
            )
        with self.assertRaises(ValueError):
            runner.resolve_explicit_test_files(["README.md"])


CHEAP_FILES = (
    "plugins/axon/tests/test_links.py",
    "plugins/axon/tests/test_core.py",
)


class ParallelRunnerTest(unittest.TestCase):
    """TASK-169: `--jobs` shards the suite by test, not by file."""

    def setUp(self):
        self.original_cwd = pathlib.Path.cwd()
        os.chdir(runner.REPO_ROOT)
        self.addCleanup(os.chdir, self.original_cwd)

    def test_jobs_one_takes_the_plain_serial_path(self):
        """`--jobs 1` must not touch the parallel machinery at all (D7).

        When the sharding is under suspicion, a serial control run is the only thing
        that tells you whether a failure is the test or the runner.
        """
        def explode(*args, **kwargs):
            raise AssertionError("--jobs 1 must not enter run_parallel")

        with mock.patch.object(runner, "run_parallel", explode), \
                mock.patch.object(runner, "run", return_value=0) as serial, \
                mock.patch.object(runner.sys, "argv",
                                  ["run_tests.py", "fast", "--jobs", "1"]):
            self.assertEqual(runner.main(), 0)
        serial.assert_called_once_with(runner.FAST_FILES)

    def test_every_test_is_assigned_exactly_once(self):
        atoms = runner.plan_atoms(CHEAP_FILES)
        expected = {
            (file, index)
            for file in CHEAP_FILES
            for index in range(
                len(list(runner.flatten_suite(runner.load_tests((file,)))))
            )
        }
        assigned = [
            (file, index)
            for bucket in runner.assign_atoms(atoms, 3)
            for file, indices in bucket.items()
            for index in indices
        ]
        self.assertEqual(len(assigned), len(expected), "a test was dropped or doubled")
        self.assertEqual(set(assigned), expected)

    def test_unsplittable_file_is_kept_in_one_atom(self):
        target = CHEAP_FILES[0]
        with mock.patch.object(runner, "UNSPLITTABLE_FILES", (target,)):
            atoms = runner.plan_atoms((target,))
        self.assertEqual(len(atoms), 1)
        self.assertEqual(atoms[0][0], target)
        self.assertGreater(len(atoms[0][1]), 1)

    def test_parallel_run_reports_totals_and_succeeds(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            exit_code = runner.run_parallel(CHEAP_FILES, 2)
        output = buffer.getvalue()
        expected = sum(
            len(list(runner.flatten_suite(runner.load_tests((file,)))))
            for file in CHEAP_FILES
        )
        self.assertEqual(exit_code, 0, output)
        self.assertIn(f"Ran {expected} tests", output)
        self.assertIn("OK", output)

    def test_failures_carry_their_traceback_and_a_stable_location(self):
        def failing():
            raise AssertionError("deliberate parallel failure")

        suite = unittest.TestSuite([
            unittest.FunctionTestCase(lambda: None),
            unittest.FunctionTestCase(failing),
        ])
        with mock.patch.object(runner, "load_tests", return_value=suite):
            report = runner.run_selection({"fixture.py": [0, 1]})

        self.assertEqual(report["testsRun"], 2)
        self.assertEqual(len(report["problems"]), 1)
        problem = report["problems"][0]
        self.assertEqual(problem["kind"], "FAIL")
        self.assertEqual(problem["file"], "fixture.py")
        self.assertEqual(problem["index"], 1)
        self.assertIn("deliberate parallel failure", problem["traceback"])

    def test_worker_names_each_test_in_its_status_file(self):
        """TASK-534: the parent reads this to tell a stuck worker from a slow one."""
        seen = []
        with tempfile.TemporaryDirectory() as scratch:
            status = pathlib.Path(scratch) / "result-0.json.current"
            suite = unittest.TestSuite([unittest.FunctionTestCase(
                lambda: seen.append(status.read_text(encoding="utf-8")))])
            with mock.patch.object(runner, "load_tests", return_value=suite):
                report = runner.run_selection({"fixture.py": [0]}, status_path=status)
        self.assertEqual(report["testsRun"], 1)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].startswith("fixture.py :: "), seen[0])

    def test_a_stalled_worker_is_killed_and_reported_as_a_crash(self):
        """TASK-534: a worker stuck in one test must fail the run, not block it forever."""
        killed = []

        class Stuck:
            def __init__(self, argv, **kwargs):
                out = pathlib.Path(argv[argv.index("--worker-out") + 1])
                runner.status_path_for(out).write_text(
                    "fixture.py :: test_hangs", encoding="utf-8")
                self.returncode = None

            def poll(self):
                return self.returncode

            def kill(self):
                killed.append(True)
                self.returncode = -9

            def wait(self, timeout=None):
                return self.returncode

        with tempfile.TemporaryDirectory() as scratch, \
                mock.patch.object(runner.subprocess, "Popen", Stuck), \
                mock.patch.object(runner.os, "killpg", side_effect=OSError, create=True), \
                mock.patch.object(runner, "PROGRESS_POLL_SECONDS", 0.01), \
                mock.patch.dict(os.environ, {"AXON_TEST_STALL_SECONDS": "0.2"}):
            reports = runner._spawn_workers([{"fixture.py": [0]}], pathlib.Path(scratch))
        self.assertEqual(killed, [True])
        self.assertTrue(reports[0]["crashed"])
        self.assertEqual(reports[0]["testsRun"], 0)
        label = reports[0]["problems"][0]["label"]
        self.assertIn("stalled", label)
        self.assertIn("fixture.py :: test_hangs", label)

    @unittest.skipUnless(os.name == "posix", "process groups are POSIX-only")
    def test_killing_a_worker_takes_its_children_too(self):
        """TASK-534: a stuck test's own children (a tracker, a git call) must not linger."""
        import subprocess
        with tempfile.TemporaryDirectory() as scratch:
            marker = pathlib.Path(scratch) / "child.pid"
            script = (
                "import subprocess, sys, time, pathlib\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"pathlib.Path({str(marker)!r}).write_text(str(child.pid))\n"
                "time.sleep(60)\n"
            )
            worker = subprocess.Popen([runner.sys.executable, "-c", script],
                                      start_new_session=True)
            deadline = time.monotonic() + 20
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            child = int(marker.read_text())
            runner._kill_worker(worker)
            self.assertIsNotNone(worker.poll())
            deadline = time.monotonic() + 5
            alive = True
            # The orphaned child is reaped by init once killed; until then it exists.
            while alive and time.monotonic() < deadline:
                try:
                    os.kill(child, 0)
                    time.sleep(0.05)
                except OSError:
                    alive = False
            self.assertFalse(alive, "the worker's child survived the stall kill")

    def test_stall_limit_reads_the_override_and_falls_back(self):
        with mock.patch.dict(os.environ, {"AXON_TEST_STALL_SECONDS": "0"}):
            self.assertEqual(runner.stall_seconds(), 0.0)
        with mock.patch.dict(os.environ, {"AXON_TEST_STALL_SECONDS": "soon"}):
            self.assertEqual(runner.stall_seconds(), runner.WORKER_STALL_SECONDS)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AXON_TEST_STALL_SECONDS", None)
            self.assertEqual(runner.stall_seconds(), runner.WORKER_STALL_SECONDS)

    def test_worker_report_carries_file_timing_without_changing_counts(self):
        """TASK-338: the worker seam reports per-file seconds next to the counts."""
        suite = unittest.TestSuite([unittest.FunctionTestCase(lambda: None)])
        with mock.patch.object(runner, "load_tests", return_value=suite):
            report = runner.run_selection({"fixture.py": [0]})
        self.assertEqual(report["testsRun"], 1)
        self.assertEqual(report["problems"], [])
        self.assertEqual(set(report["fileSeconds"]), {"fixture.py"})
        self.assertGreaterEqual(report["fileSeconds"]["fixture.py"], 0)
        self.assertGreaterEqual(report["seconds"], report["fileSeconds"]["fixture.py"])

    def test_timing_flag_is_forwarded_and_selection_is_unchanged(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = os.path.join(scratch, "t.json")
            with mock.patch.object(runner, "run", return_value=0) as serial, \
                    mock.patch.object(runner.sys, "argv",
                                      ["run_tests.py", "fast", "--jobs", "1",
                                       "--timing-json", path]):
                self.assertEqual(runner.main(), 0)
            serial.assert_called_once_with(runner.FAST_FILES, timing_path=path)
            with mock.patch.object(runner, "run_parallel", return_value=0) as par, \
                    mock.patch.object(runner.sys, "argv",
                                      ["run_tests.py", "slow", "--jobs", "2",
                                       "--timing-json", path]):
                self.assertEqual(runner.main(), 0)
            par.assert_called_once_with(runner.SLOW_FILES, 2, timing_path=path)

    def test_parallel_timing_reports_workers_and_matches_ordinary_output(self):
        import json
        with tempfile.TemporaryDirectory() as scratch:
            path = os.path.join(scratch, "t.json")
            plain, timed = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(plain):
                plain_code = runner.run_parallel(CHEAP_FILES, 2)
            with contextlib.redirect_stdout(timed):
                timed_code = runner.run_parallel(CHEAP_FILES, 2, timing_path=path)
            data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        self.assertEqual(timed_code, plain_code)
        self.assertEqual(timed.getvalue(), plain.getvalue())
        self.assertEqual(data["mode"], "parallel")
        self.assertEqual(data["jobs"], 2)
        self.assertEqual(data["selection"], list(CHEAP_FILES))
        self.assertEqual(data["verdict"], "passed")
        self.assertEqual(data["testsRun"],
                         sum(w["testsRun"] for w in data["workers"]))
        self.assertIn(f"Ran {data['testsRun']} tests", timed.getvalue())
        self.assertEqual(set(data["files"]), set(CHEAP_FILES))
        for worker in data["workers"]:
            self.assertFalse(worker["crashed"])
            self.assertGreaterEqual(worker["seconds"], 0)

    def test_parallel_timing_marks_crashed_worker_and_failed_verdict(self):
        import json
        crashed = {"testsRun": 0, "crashed": True, "seconds": None, "fileSeconds": {},
                   "problems": [{"kind": "ERROR", "file": "<worker 0>", "index": -1,
                                 "label": "worker 0 exited 1", "traceback": "x"}]}
        ok = {"testsRun": 3, "crashed": False, "seconds": 0.5,
              "fileSeconds": {"a.py": 0.5}, "problems": []}
        stable = {"available": True, "head": "h", "dirty": ""}
        with tempfile.TemporaryDirectory() as scratch:
            path = os.path.join(scratch, "t.json")
            with mock.patch.object(runner, "tree_fingerprint", return_value=stable), \
                    mock.patch.object(runner, "plan_atoms", return_value=[("a.py", (0,))]), \
                    mock.patch.object(runner, "_spawn_workers",
                                      return_value=[crashed, ok]), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = runner.run_parallel(("a.py",), 2, timing_path=path)
            data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        self.assertEqual(data["verdict"], "failed")
        self.assertEqual(data["crashedWorkers"], 1)
        self.assertEqual(data["errors"], 1)
        self.assertEqual(data["testsRun"], 3)
        self.assertIsNone(data["workers"][0]["seconds"])
        self.assertTrue(data["workers"][0]["crashed"])

    def test_parallel_timing_marks_void_run(self):
        import json
        ok = {"testsRun": 1, "crashed": False, "seconds": 0.1,
              "fileSeconds": {"a.py": 0.1}, "problems": []}
        prints = [{"available": True, "head": "A", "dirty": ""},
                  {"available": True, "head": "B", "dirty": ""}]
        with tempfile.TemporaryDirectory() as scratch:
            path = os.path.join(scratch, "t.json")
            with mock.patch.object(runner, "tree_fingerprint", side_effect=prints), \
                    mock.patch.object(runner, "plan_atoms", return_value=[("a.py", (0,))]), \
                    mock.patch.object(runner, "_spawn_workers", return_value=[ok]), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = runner.run_parallel(("a.py",), 2, timing_path=path)
            data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        self.assertEqual(data["verdict"], "void")
        self.assertFalse(data["freeze"]["valid"])

    def test_a_dead_worker_fails_the_run_instead_of_passing_silently(self):
        """A worker that dies takes its tests with it — that must never read as OK.

        `/tmp/outside.py` makes `_module_name` refuse before any test loads, so the
        worker exits non-zero without writing a result file: exactly the shape of a
        worker killed mid-run.
        """
        with tempfile.TemporaryDirectory() as scratch:
            reports = runner._spawn_workers(
                [{"/tmp/outside-the-repo.py": [0]}], pathlib.Path(scratch)
            )
        self.assertTrue(reports[0]["crashed"])
        self.assertEqual(reports[0]["testsRun"], 0)
        self.assertEqual(len(reports[0]["problems"]), 1)
        self.assertIn("worker 0 exited", reports[0]["problems"][0]["label"])

    def test_an_unimportable_module_is_reported_as_an_error(self):
        """The other half: a module that cannot import must not vanish quietly."""
        with tempfile.TemporaryDirectory() as scratch:
            reports = runner._spawn_workers(
                [{"plugins/axon/tests/no_such_file.py": [0]}], pathlib.Path(scratch)
            )
        problems = reports[0]["problems"]
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["kind"], "ERROR")

    def test_worker_flag_is_hidden_from_the_user_facing_parser(self):
        with self.assertRaises(SystemExit):
            runner.parser().parse_args(["fast", "--worker-ids", "/tmp/x"])
        self.assertNotIn("--worker-ids", runner.parser().format_help())

    def test_a_nested_run_defaults_to_serial(self):
        """The fork-bomb guard.

        Two suites in this repo run the runner as a subprocess. Without this, each
        nested run fans out again, and so does each of its own nested runs.
        """
        with mock.patch.dict(os.environ, {runner._CHILD_ENV: "1"}, clear=False):
            self.assertEqual(runner.default_jobs(), 1)
        environment = dict(os.environ)
        environment.pop(runner._CHILD_ENV, None)
        with mock.patch.dict(os.environ, environment, clear=True):
            self.assertGreaterEqual(runner.default_jobs(), 1)

    def test_running_the_suite_marks_descendants_as_children(self):
        environment = dict(os.environ)
        environment.pop(runner._CHILD_ENV, None)
        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(runner, "run", return_value=0), \
                mock.patch.object(runner.sys, "argv",
                                  ["run_tests.py", "fast", "--jobs", "1"]):
            runner.main()
            self.assertEqual(os.environ.get(runner._CHILD_ENV), "1")

    def test_suite_has_no_class_or_module_fixtures(self):
        """The invariant that makes per-test sharding safe (D6).

        `setUp` runs per test, so splitting a class across workers is harmless.
        `setUpClass`/`setUpModule` do not: they would run once per worker, and any
        state they share would be silently divided. Adding one is allowed — declare
        the file in `run_tests.UNSPLITTABLE_FILES` and the planner keeps it whole.

        Parsed with `ast`, not a regex: a regex also matches the words in this very
        docstring.
        """
        forbidden = {
            "setUpClass", "tearDownClass", "setUpModule", "tearDownModule",
        }
        offenders = []
        for file in runner.ALL_FILES:
            if file in runner.UNSPLITTABLE_FILES:
                continue
            tree = ast.parse(
                (runner.REPO_ROOT / file).read_text(encoding="utf-8"), filename=file
            )
            for node in ast.walk(tree):
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name in forbidden
                ):
                    offenders.append(f"{file}:{node.lineno} {node.name}")
        self.assertEqual(
            offenders, [],
            "declare these files in run_tests.UNSPLITTABLE_FILES, or drop the fixture",
        )


def _fake_popen(finish_after, observed):
    """A worker stand-in that writes its report once `finish_after[n]` seconds pass."""

    class Fake:
        def __init__(self, argv, **kwargs):
            self.out = pathlib.Path(argv[argv.index("--worker-out") + 1])
            self.number = int(self.out.stem.split("-")[1])
            self.returncode = None
            self.born = time.monotonic()

        def _finish(self):
            if self.returncode is None:
                report = {"testsRun": self.number + 1, "problems": [], "seconds": 0.0,
                          "fileSeconds": {}}
                self.out.write_text(json.dumps(report), encoding="utf-8")
                self.returncode = 0
                observed.append(self.number)

        def poll(self):
            if time.monotonic() - self.born >= finish_after[self.number]:
                self._finish()
                return 0
            return None

        def wait(self):
            left = finish_after[self.number] - (time.monotonic() - self.born)
            if left > 0:
                time.sleep(left)
            self._finish()
            return 0

    return Fake


class ProgressLineTest(unittest.TestCase):
    """TASK-412: a long `--jobs N` run shows liveness on stderr only."""

    def setUp(self):
        self.original_cwd = pathlib.Path.cwd()
        os.chdir(runner.REPO_ROOT)
        self.addCleanup(os.chdir, self.original_cwd)

    def _run(self, finish_after, observed):
        # Patched Popen breaks `_git`, so the tree fingerprint is stubbed.
        stable = {"available": True, "head": "h", "dirty": ""}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(runner, "tree_fingerprint", return_value=stable), \
                mock.patch.object(runner.subprocess, "Popen",
                                  _fake_popen(finish_after, observed)), \
                mock.patch.object(runner, "PROGRESS_POLL_SECONDS", 0.01, create=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = runner.run_parallel(CHEAP_FILES, 2)
        return code, out.getvalue(), err.getvalue()

    def test_slow_shard_prints_progress_to_stderr(self):
        with mock.patch.object(runner, "PROGRESS_INTERVAL_SECONDS", 0.05, create=True):
            code, stdout, stderr = self._run({0: 0.3, 1: 0.6}, [])
        self.assertEqual(code, 0)
        self.assertRegex(stderr, r"(?m)^progress: \d+/2 workers done, \d+ tests reported, "
                                 r"\d+s elapsed, slowest running: worker \d+ \(\d+ files, \d+s\)$")
        self.assertIn("Ran 3 tests across 2 workers", stdout)
        self.assertRegex(stdout, r"(?m)^OK$")
        self.assertNotIn("progress:", stdout)

    def test_short_run_prints_no_progress_line(self):
        observed = []
        code, stdout, stderr = self._run({0: 0.2, 1: 0.0}, observed)
        self.assertEqual(code, 0)
        self.assertNotIn("progress:", stderr)
        self.assertIn("Ran 3 tests across 2 workers", stdout)
        self.assertRegex(stdout, r"(?m)^OK$")
        self.assertEqual(observed, [1, 0])


if __name__ == "__main__":
    unittest.main()
