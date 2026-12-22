"""Tests for `scripts/axon_bench.py` (TASK-194 Step 2).

ExtractorTests exercise `extract_doc_sequence` against hand-written sample docs
(never real command docs -- those are wired in Step 2b). HarnessTests drive the
full `--reps 1 --scenario fast-track --mode {cold,warm}` CLI path against a
`--commands-dir` of synthetic sample docs. PlaceholderTests cover the
`<...>`-token substitution table. ComparisonTests exercise `compare()` on
synthetic aggregate data, ahead of any real baseline (Step 9 applies it to
real files).
"""
import contextlib
import io
import json
import pathlib
import subprocess
import sys
import unittest

TESTS_DIR = pathlib.Path(__file__).parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(TESTS_DIR))

import axon_bench  # noqa: E402


def write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


TASK_STATE = SCRIPTS_DIR / "task_state.py"


def _run_logged(repo, log_path, *args):
    import os
    env = dict(os.environ)
    if log_path is not None:
        env["AXON_CALL_LOG"] = str(log_path)
    else:
        env.pop("AXON_CALL_LOG", None)
    return subprocess.run(
        [sys.executable, str(TASK_STATE), "--repo", str(repo), *args],
        capture_output=True, text=True, env=env,
    )


def _read_lines(log_path):
    return [json.loads(line) for line in log_path.read_text().splitlines()
            if line.strip()]


class CallLogTests(unittest.TestCase):
    """`AXON_CALL_LOG` opt-in call log written from `task_state.main()`
    (Step 1; restored in Step 2b after the Step 2 rewrite dropped it)."""

    def setUp(self):
        import tempfile
        from task_state_test_helpers import init_temp_repo
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = pathlib.Path(self._tmp.name)
        self.repo = init_temp_repo(self.base, "repo")

    def test_successful_call_logs_one_json_line(self):
        log_path = self.base / "calls.jsonl"
        proc = _run_logged(self.repo, log_path, "status", "--all")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = _read_lines(log_path)
        self.assertEqual(len(lines), 1)
        record = lines[0]
        self.assertEqual(set(record), {"verb", "argv", "elapsedMs", "exitCode"})
        self.assertEqual(record["verb"], "status")
        self.assertEqual(record["argv"], ["--repo", str(self.repo), "status", "--all"])
        self.assertEqual(record["exitCode"], 0)

    def test_failing_call_is_logged_with_nonzero_exit_code(self):
        log_path = self.base / "calls.jsonl"
        proc = _run_logged(self.repo, log_path, "show", "TASK-999")
        self.assertNotEqual(proc.returncode, 0)
        record = _read_lines(log_path)[0]
        self.assertEqual(record["verb"], "show")
        self.assertEqual(record["exitCode"], proc.returncode)

    def test_no_env_var_writes_no_file(self):
        log_path = self.base / "calls-unset.jsonl"
        proc = _run_logged(self.repo, None, "status", "--all")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(log_path.exists())

    def test_unwritable_log_path_does_not_break_the_command(self):
        log_dir = self.base / "not-a-file"
        log_dir.mkdir()
        proc = _run_logged(self.repo, log_dir, "status", "--all")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_verb_is_the_subcommand_even_when_it_has_a_command_option(self):
        """Step 2b: `journal add --command plan` overwrote the top-level
        `command` dest, so the log said verb=plan."""
        log_path = self.base / "calls.jsonl"
        _run_logged(self.repo, log_path, "journal", "add", "--command", "plan",
                    "--phase", "proposed", "--scope", "x")
        self.assertEqual(_read_lines(log_path)[0]["verb"], "journal")


class ExtractorTests(unittest.TestCase):
    """`extract_doc_sequence` on hand-written sample docs, not real command docs."""

    def test_marked_fence_is_counted(self):
        doc = (
            "# sample\n"
            "<!-- axon-call -->\n"
            "```text\n"
            "<literal-axon-root>/scripts/axon-state.cmd status TASK-NNN --json\n"
            "```\n"
        )
        self.assertEqual(
            axon_bench.extract_doc_sequence(doc),
            ["<literal-axon-root>/scripts/axon-state.cmd status TASK-NNN --json"],
        )

    def test_unmarked_fence_is_not_counted(self):
        doc = (
            "# sample\n"
            "```text\n"
            "<literal-axon-root>/scripts/axon-state.cmd status TASK-NNN --json\n"
            "```\n"
        )
        self.assertEqual(axon_bench.extract_doc_sequence(doc), [])

    def test_marker_without_following_fence_exits_2(self):
        doc = "<!-- axon-call -->\nsome prose, not a fence\n"
        with self.assertRaises(SystemExit) as ctx:
            axon_bench.extract_doc_sequence(doc)
        self.assertEqual(ctx.exception.code, 2)

    def test_marker_and_fence_share_list_item_indentation(self):
        doc = (
            "- step one\n"
            "  <!-- axon-call -->\n"
            "  ```text\n"
            "  <literal-axon-root>/scripts/axon-state.cmd status TASK-NNN\n"
            "  ```\n"
        )
        self.assertEqual(
            axon_bench.extract_doc_sequence(doc),
            ["<literal-axon-root>/scripts/axon-state.cmd status TASK-NNN"],
        )

    def test_marker_separated_from_fence_by_blank_line_exits_2(self):
        doc = (
            "<!-- axon-call -->\n"
            "\n"
            "```text\n"
            "<literal-axon-root>/scripts/axon-state.cmd status TASK-NNN\n"
            "```\n"
        )
        with self.assertRaises(SystemExit) as ctx:
            axon_bench.extract_doc_sequence(doc)
        self.assertEqual(ctx.exception.code, 2)


class PlaceholderTests(unittest.TestCase):
    def test_known_placeholders_are_substituted(self):
        ctx = axon_bench.BenchContext(
            axon_root="/plugin/root", task_id="TASK-042",
            session="sess-1", peer_root="/peer/root")
        rest = axon_bench.substitute_placeholders(
            "link add --link-to <peer-root>|TASK-NNN|downstream --session <session>",
            ctx)
        self.assertEqual(
            rest,
            "link add --link-to /peer/root|TASK-042|downstream --session sess-1")

    def test_unknown_placeholder_exits_2_naming_token(self):
        ctx = axon_bench.BenchContext(
            axon_root="/plugin/root", task_id="TASK-042",
            session="sess-1", peer_root="/peer/root")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as excinfo:
                axon_bench.substitute_placeholders("show <mystery-token>", ctx)
        self.assertEqual(excinfo.exception.code, 2)
        self.assertIn("<mystery-token>", stderr.getvalue())

    def test_custom_placeholder_can_be_registered(self):
        axon_bench.PLACEHOLDERS["<bench-fixture>"] = lambda ctx: "fixture-value"
        try:
            ctx = axon_bench.BenchContext(
                axon_root="/r", task_id="TASK-1", session="s", peer_root="/p")
            rest = axon_bench.substitute_placeholders("note <bench-fixture>", ctx)
            self.assertEqual(rest, "note fixture-value")
        finally:
            del axon_bench.PLACEHOLDERS["<bench-fixture>"]


class VerbParsingTests(unittest.TestCase):
    """Step 2b: real doc fences carry `--repo .` (and namespaced verbs put the
    task id before the sub-verb), so classification must skip both."""

    P = "<literal-axon-root>/scripts/axon-state.cmd --repo . "

    def test_verb_of_skips_repo_flag(self):
        self.assertEqual(axon_bench.verb_of(self.P + "preflight TASK-NNN"), "preflight")

    def test_verb_of_reads_subverb_after_task_id(self):
        self.assertEqual(
            axon_bench.verb_of(self.P + "evidence TASK-NNN status --json"),
            "evidence status")
        self.assertEqual(
            axon_bench.verb_of(self.P + "policy check --when x"), "policy check")

    def test_doc_reads_count_sees_reads_behind_repo_flag(self):
        seq = [self.P + "preflight TASK-NNN --context <session>",
               self.P + "evidence TASK-NNN status --json",
               self.P + "transition TASK-NNN --to plan",
               self.P + "status TASK-NNN"]
        self.assertEqual(axon_bench.doc_reads_count(seq), 2)


class NormalizeReasonTests(unittest.TestCase):
    """Failure reasons in baseline.json must not churn between regenerations."""

    def test_paths_and_task_ids_are_normalized(self):
        tmp = pathlib.Path("/private/var/folders/x/axon-bench-cold-abc")
        peer = tmp / "session-0" / "peer"
        raw = (f"ERROR: TASK-7: blocked by TASK-3 @ {peer} (status: active); "
               f"worktree {tmp}/session-0/repo/.worktrees/TASK-7; also /var/folders/x/axon-bench-cold-abc/y")
        got = axon_bench.normalize_reason(raw, tmp_root=tmp, peer_root=str(peer),
                                          task_id="TASK-7")
        self.assertEqual(
            got,
            "ERROR: <task>: blocked by <peer-task> @ <peer-root> (status: active); "
            "worktree <tmp>/session-0/repo/.worktrees/<task>; also <tmp>/y")

    def test_task_id_replacement_respects_word_boundary(self):
        got = axon_bench.normalize_reason("TASK-1 and TASK-10", tmp_root=pathlib.Path("/t"),
                                          peer_root="/p", task_id="TASK-1")
        self.assertEqual(got, "<task> and TASK-10")


class BenchSessionTests(unittest.TestCase):
    def test_session_placeholder_is_a_valid_focus_context_id(self):
        from axon_state.core import focus_context_id_is_valid
        value = axon_bench.bench_session_id(pathlib.Path("/tmp/x/session-0"))
        self.assertTrue(focus_context_id_is_valid(value), value)


class DocSequenceTests(unittest.TestCase):
    """Step 2b: every scenario replayed from the REAL command docs is exactly
    the extracted marked-fence sequence, is non-empty (quick is 0 by design),
    and resolves with no unknown placeholder."""

    def test_real_doc_scenarios(self):
        commands_dir = pathlib.Path(axon_bench.parse_args([]).commands_dir)
        ctx = axon_bench.BenchContext(axon_root="/r", task_id="TASK-001",
                                      session="bench:s0", peer_root="/p")
        for scenario, docs in axon_bench.SCENARIO_DOCS.items():
            expected = []
            for name in docs:
                expected.extend(axon_bench.extract_doc_sequence(
                    axon_bench.doc_path(commands_dir, name).read_text(encoding="utf-8")))
            got = axon_bench.build_scenario_templates(commands_dir, scenario)
            self.assertEqual(got, expected, scenario)
            if scenario != "quick":
                self.assertTrue(got, f"{scenario} is empty")
            for template in got:
                axon_bench.to_argv(template, ctx)

    def test_execute_scenarios_include_executing_tasks_skill(self):
        docs = axon_bench.SCENARIO_DOCS
        self.assertEqual(docs["fast-track"][:2], ["do", "skill:executing-tasks"])
        i = docs["full"].index("execute")
        self.assertEqual(docs["full"][i + 1], "skill:executing-tasks")
        commands_dir = pathlib.Path(axon_bench.parse_args([]).commands_dir)
        skill = axon_bench.doc_path(commands_dir, "skill:executing-tasks")
        self.assertTrue(axon_bench.extract_doc_sequence(skill.read_text(encoding="utf-8")))


class ScenarioFixtureTests(unittest.TestCase):
    """Step 2b review: per-scenario setup (uncounted) must differ — preset
    full for full, fast-track for fast-track, a real contract link for
    two-repo and a link to a nonexistent repo for missing-peer."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = pathlib.Path(self._tmp.name)

    def _setup(self, scenario):
        from task_state_test_helpers import run_cli
        session = self.base / scenario
        session.mkdir()
        repo = axon_bench.new_fixture_repo(session, "repo")
        task_id, peer_root = axon_bench.setup_scenario_task(repo, scenario, session, "t")
        task = json.loads(run_cli(repo, "show", task_id, "--json"))
        return task, pathlib.Path(peer_root)

    def test_presets(self):
        self.assertEqual(self._setup("fast-track")[0]["preset"], "fast-track")
        self.assertEqual(self._setup("full")[0]["preset"], "full")

    def test_full_has_no_links(self):
        task, _ = self._setup("full")
        self.assertFalse(task.get("links"))

    def test_two_repo_links_an_existing_peer_with_contract(self):
        task, peer = self._setup("two-repo")
        self.assertTrue(peer.is_dir())
        self.assertIn("contract", json.dumps(task.get("links")))
        self.assertIn(str(peer), json.dumps(task.get("links")))

    def test_setup_creates_the_task_worktree(self):
        task, _ = self._setup("full")
        worktree = pathlib.Path(task["workspace"]["worktree"])
        if not worktree.is_absolute():
            worktree = self.base / "full" / "repo" / worktree
        self.assertTrue(worktree.is_dir(), worktree)

    def test_full_setup_approves_scope_only(self):
        task, _ = self._setup("full")
        approvals = task.get("approvals") or {}
        self.assertEqual((approvals.get("scope") or {}).get("decision"), "approved")
        for gate in ("design", "spec", "plan", "userReadiness"):
            self.assertFalse(approvals.get(gate), gate)

    def test_full_replay_gets_past_draft(self):
        from task_state_test_helpers import run_cli
        session = self.base / "replay"
        session.mkdir()
        repo = axon_bench.new_fixture_repo(session, "repo")
        task_id, peer = axon_bench.setup_scenario_task(repo, "full", session, "r")
        commands_dir = pathlib.Path(axon_bench.parse_args([]).commands_dir)
        axon_bench.run_one_rep(commands_dir, "full", repo, task_id, session, peer)
        task = json.loads(run_cli(repo, "show", task_id, "--json"))
        self.assertNotEqual(task["step"], "draft")

    def _replay(self, scenario):
        session = self.base / f"replay-{scenario}"
        session.mkdir()
        repo = axon_bench.new_fixture_repo(session, "repo")
        task_id, peer = axon_bench.setup_scenario_task(repo, scenario, session, "r")
        commands_dir = pathlib.Path(axon_bench.parse_args([]).commands_dir)
        return axon_bench.run_one_rep(commands_dir, scenario, repo, task_id, session, peer)

    def test_fixture_repo_has_a_confirmed_default_branch(self):
        from task_state_test_helpers import run_cli
        session = self.base / "db"
        session.mkdir()
        repo = axon_bench.new_fixture_repo(session, "repo")
        self.assertIn("main", run_cli(repo, "default-branch", "get"))

    def test_artifacts_table(self):
        self.assertEqual(axon_bench.ARTIFACTS_BEFORE,
                         {"discuss": "spec.md", "plan": "plan.md"})

    def test_peer_scenarios_diverge_on_cross_repo(self):
        two = self._replay("two-repo")
        missing = self._replay("missing-peer")
        two_reasons = " ".join(f["reason"] for f in two["failures"])
        missing_reasons = " ".join(f["reason"] for f in missing["failures"])
        self.assertIn("crossRepo", two_reasons + missing_reasons)
        self.assertNotEqual(two_reasons, missing_reasons)

    def test_missing_peer_links_a_nonexistent_repo(self):
        task, peer = self._setup("missing-peer")
        self.assertFalse(peer.exists())
        self.assertIn(str(peer), json.dumps(task.get("links")))


class ComparisonTests(unittest.TestCase):
    """`compare(baseline, after)` on synthetic aggregate data (TDD, ahead of Step 9)."""

    def _agg(self, **totals):
        return {
            "scenarios": {
                name: {"cold": {"calls": {"total": total}}}
                for name, total in totals.items()
            }
        }

    def test_fails_when_full_does_not_shrink(self):
        ok, reasons = axon_bench.compare(
            self._agg(full=20, **{"fast-track": 10}),
            self._agg(full=20, **{"fast-track": 10}))
        self.assertFalse(ok)
        self.assertTrue(any("full" in r for r in reasons))

    def test_fails_when_any_scenario_grows(self):
        ok, reasons = axon_bench.compare(
            self._agg(full=20, **{"fast-track": 10}),
            self._agg(full=18, **{"fast-track": 11}))
        self.assertFalse(ok)
        self.assertTrue(any("fast-track" in r for r in reasons))

    def test_passes_when_full_down_and_fast_track_equal(self):
        # Relaxed R13: fast-track staying flat is fine as long as it does
        # not grow and `full` strictly decreases.
        ok, reasons = axon_bench.compare(
            self._agg(full=20, **{"fast-track": 10}),
            self._agg(full=18, **{"fast-track": 10}))
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_fails_when_fast_track_down_but_full_equal(self):
        ok, reasons = axon_bench.compare(
            self._agg(full=20, **{"fast-track": 10}),
            self._agg(full=20, **{"fast-track": 8}))
        self.assertFalse(ok)
        self.assertTrue(any("full" in r for r in reasons))

    def test_passes_when_full_down_and_others_equal(self):
        ok, reasons = axon_bench.compare(
            self._agg(full=20, **{"fast-track": 10}, quick=2),
            self._agg(full=18, **{"fast-track": 10}, quick=2))
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_fails_when_full_down_but_another_scenario_grows(self):
        ok, reasons = axon_bench.compare(
            self._agg(full=20, **{"fast-track": 10}, **{"two-repo": 5}),
            self._agg(full=18, **{"fast-track": 10}, **{"two-repo": 6}))
        self.assertFalse(ok)
        self.assertTrue(any("two-repo" in r for r in reasons))


class DefaultCommandsDirTests(unittest.TestCase):
    """--commands-dir default must resolve to the real docs directory, which
    has no axon/ subfolder (plugins/axon/commands/*.md directly)."""

    def test_default_commands_dir_contains_discuss_doc(self):
        args = axon_bench.parse_args([])
        default_dir = pathlib.Path(args.commands_dir)
        self.assertTrue(default_dir.is_dir(), default_dir)
        self.assertTrue((default_dir / "discuss.md").exists(),
                        f"no discuss.md under {default_dir}")


class HarnessTests(unittest.TestCase):
    """End-to-end `axon_bench.py` CLI against a synthetic --commands-dir."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self._tmp.name)
        self.commands_dir = self.base / "commands"
        fence = (
            "<!-- axon-call -->\n"
            "```text\n"
            "<literal-axon-root>/scripts/axon-state.cmd status TASK-NNN --json\n"
            "```\n"
        )
        for name in ("do", "verify", "review", "ship"):
            write(self.commands_dir / f"{name}.md",
                  f"# {name}\n{fence}\nDone.\n")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, *extra):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "axon_bench.py"),
             "--reps", "1", "--scenario", "fast-track",
             "--commands-dir", str(self.commands_dir), *extra],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_cold_mode_shape(self):
        data = self._run("--mode", "cold")
        scenario = data["scenarios"]["fast-track"]["cold"]
        self.assertEqual(scenario["calls"]["total"], 4)
        self.assertEqual(scenario["calls"]["byVerb"], {"status": 4})
        self.assertIn("medianMs", scenario)
        self.assertIn("worstMs", scenario)
        self.assertEqual(data["docReads"]["do"], 1)
        self.assertEqual(data["prompts"]["do"], 0)
        self.assertIn("meta", data)
        self.assertIn("gitHead", data["meta"])
        self.assertIn("python", data["meta"])

    def test_warm_mode_shape(self):
        data = self._run("--mode", "warm")
        scenario = data["scenarios"]["fast-track"]["warm"]
        self.assertEqual(scenario["calls"]["total"], 4)

    def test_phase_metrics_cover_every_call(self):
        """TASK-338: per-phase (per command doc) calls, engine ms, wall ms and
        payload bytes; the phase call counts must add up to calls.total."""
        scenario = self._run("--mode", "cold")["scenarios"]["fast-track"]["cold"]
        phases = scenario["phases"]
        self.assertEqual(set(phases), {"do", "verify", "review", "ship"})
        for name, phase in phases.items():
            self.assertEqual(
                set(phase),
                {"calls", "failedCalls", "engineMs", "wallMs", "payloadBytes"}, name)
            self.assertEqual(phase["calls"], 1, name)
            self.assertEqual(phase["failedCalls"], 0, name)
            self.assertGreater(phase["payloadBytes"], 0, name)
            self.assertGreaterEqual(phase["wallMs"], phase["engineMs"], name)
        self.assertEqual(sum(p["calls"] for p in phases.values()),
                         scenario["calls"]["total"])
        self.assertEqual(scenario["payloadBytes"],
                         sum(p["payloadBytes"] for p in phases.values()))

    def test_failed_fixture_call_is_attributed_to_its_phase(self):
        write(self.commands_dir / "ship.md",
              "# ship\n<!-- axon-call -->\n```text\n"
              "<literal-axon-root>/scripts/axon-state.cmd show TASK-999\n```\n")
        phases = self._run("--mode", "cold")["scenarios"]["fast-track"]["cold"]["phases"]
        self.assertEqual(phases["ship"]["failedCalls"], 1)
        self.assertEqual(phases["do"]["failedCalls"], 0)

    def test_aggregate_phases_median_ms_last_counts(self):
        def rep(engine, wall, failed):
            phase = {"calls": 2, "failedCalls": failed, "engineMs": engine,
                     "wallMs": wall, "payloadBytes": 100}
            return {"total": 2, "byVerb": {}, "failedCalls": failed, "failures": [],
                    "elapsedMs": engine, "payloadBytes": 100, "phases": {"do": phase}}
        agg = axon_bench.aggregate_reps([rep(10.0, 50.0, 1), rep(30.0, 70.0, 0),
                                         rep(20.0, 60.0, 0)])
        phase = agg["phases"]["do"]
        self.assertEqual(phase["engineMs"], 20.0)
        self.assertEqual(phase["wallMs"], 60.0)
        self.assertEqual(phase["failedCalls"], 0)
        self.assertEqual(phase["payloadBytes"], 100)
        self.assertEqual(agg["payloadBytes"], 100)

    def test_help_exits_0(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "axon_bench.py"), "--help"],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
