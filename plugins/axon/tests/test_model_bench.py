"""Offline evaluator contracts; imported artifacts are data, never executable code."""
import copy
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/model_bench.py"


class ModelBenchTests(unittest.TestCase):
    def module(self):
        self.assertTrue(SCRIPT.exists(), "offline evaluator is not implemented")
        spec = importlib.util.spec_from_file_location("model_bench", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def sample(self):
        return json.loads((ROOT / "tests/bench/model/examples/simulated.json").read_text())[0]

    def test_four_fixed_fixtures(self):
        m = self.module()
        self.assertEqual(set(m.fixtures()), {"mechanical", "integration", "debugging", "risky-change"})
        for fixture in m.fixtures().values():
            self.assertTrue(fixture["acceptance"])
            self.assertTrue(fixture["scope"])

    def test_missing_usage_and_quality_stay_null(self):
        m = self.module()
        run = self.sample()
        result = m.report([run])["cohorts"][0]
        self.assertIsNone(result["metrics"]["inputTokens"]["mean"])
        self.assertIsNone(result["quality"]["correctness"]["mean"])
        self.assertIsNone(result["cost"]["mean"])
        self.assertEqual(result["evidenceKind"], "simulated")

    def test_strict_schema_numbers_and_bindings(self):
        m = self.module()
        for field, value in (("inputTokens", True), ("inputTokens", -1),
                             ("inputTokens", 1.5), ("elapsedSeconds", float("nan")),
                             ("toolCalls", "3")):
            run = self.sample()
            run["metrics"][field] = value
            with self.assertRaises(ValueError, msg=field):
                m.validate([run])
        for key, value in (("schemaVersion", True), ("inputHash", "wrong"),
                           ("rubricRevision", "wrong"), ("status", "unknown")):
            run = self.sample()
            run[key] = value
            with self.assertRaises(ValueError):
                m.validate([run])
        run = self.sample()
        run["unexpected"] = "ignored?"
        with self.assertRaises(ValueError):
            m.validate([run])
        with self.assertRaises(ValueError):
            m.validate([self.sample(), self.sample()])

    def test_reference_conformance_is_separate_from_quality(self):
        m = self.module()
        run = self.sample()
        fixture = m.fixtures()[run["fixtureId"]]
        run["artifacts"] = copy.deepcopy(fixture["expectedArtifacts"])
        checked = m.validate([run])[0]
        self.assertEqual(checked["conformance"]["status"], "matched")
        self.assertIsNone(checked["quality"]["correctness"]["value"])
        run["artifacts"]["outside.py"] = "raise RuntimeError()"
        with self.assertRaises(ValueError):
            m.validate([run])

    def test_ast_never_executes_and_alternatives_unsupported(self):
        m = self.module()
        run = self.sample()
        fixture = m.fixtures()[run["fixtureId"]]
        run["artifacts"] = copy.deepcopy(fixture["expectedArtifacts"])
        path = next(k for k in run["artifacts"] if k.endswith(".py"))
        run["artifacts"][path] = "raise RuntimeError('must never run')"
        self.assertEqual(m.validate([run])[0]["conformance"]["status"], "unsupported")
        run["artifacts"][path] = "def invalid(:"
        with self.assertRaises(ValueError):
            m.validate([run])

    def test_pricing_provenance_and_no_double_count(self):
        m = self.module()
        run = self.sample()
        run["metrics"].update(inputTokens=100, cachedTokens=20, outputTokens=50, reasoningTokens=10)
        run["telemetryProvenance"] = "simulated counters"
        run["pricing"] = {"currency": "USD", "unit": "per_million_tokens",
                          "input": 2, "cached": 1, "output": 4,
                          "provenance": "supplied", "source": "user rate card", "date": "2026-10-10"}
        self.assertAlmostEqual(m.validate([run])[0]["cost"], 0.00038)
        run["pricing"]["date"] = "yesterday"
        with self.assertRaises(ValueError):
            m.validate([run])

    def test_repeats_failures_unsupported_and_variation(self):
        m = self.module()
        runs = []
        for index, status in enumerate(("success", "success", "failed", "unsupported")):
            run = self.sample()
            run.update(runId=str(index), status=status)
            run["metrics"]["elapsedSeconds"] = 2 + index * 2
            run["telemetryProvenance"] = "simulated clock"
            runs.append(run)
        cohort = m.report(runs)["cohorts"][0]
        self.assertEqual((cohort["sampleCount"], cohort["failed"], cohort["unsupported"]), (4, 1, 1))
        self.assertGreater(cohort["metrics"]["elapsedSeconds"]["stdev"], 0)
        self.assertEqual(cohort["metrics"]["elapsedSeconds"]["median"], 5)
        self.assertEqual(cohort["failureRate"], 0.25)

    def test_quality_regression_and_missing_quality_prevent_improvement(self):
        m = self.module()
        old, new = self.sample(), self.sample()
        new["runId"] = "new"
        old["metrics"]["elapsedSeconds"] = 10
        new["metrics"]["elapsedSeconds"] = 1
        old["telemetryProvenance"] = new["telemetryProvenance"] = "simulated clock"
        self.assertEqual(m.compare([old], [new])["comparisons"][0]["verdict"], "incomplete")
        for run in (old, new):
            for quality in run["quality"].values():
                quality.update(value=1, provenance="independently_verified", evidence=["retained-test-log"])
        new["quality"]["correctness"]["value"] = 0
        self.assertEqual(m.compare([old], [new])["comparisons"][0]["verdict"], "quality_regression")
        new["evidenceKind"] = "live"
        self.assertEqual(m.compare([old], [new])["comparisons"], [])

    def test_cli_offline_and_explicit_output(self):
        self.module()
        source = ROOT / "tests/bench/model/examples/simulated.json"
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "report.json"
            proc = subprocess.run([sys.executable, str(SCRIPT), "report", str(source), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(out.read_text())["parityClaim"], False)

    def test_missing_fixture_directory_is_actionable(self):
        self.module()
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run([sys.executable, str(SCRIPT), "fixtures", "--fixtures", tmp], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("repository", proc.stderr)

    def test_comparison_deltas_and_missing_elapsed(self):
        m = self.module()
        old, new = self.sample(), self.sample()
        new["runId"] = "new"
        for run in (old, new):
            run["telemetryProvenance"] = "test collector"
            for quality in run["quality"].values():
                quality.update(value=1, provenance="independently_verified", evidence=["claimed audit log"])
        old["metrics"].update(inputTokens=100, outputTokens=50, cachedTokens=20, reasoningTokens=10)
        new["metrics"].update(inputTokens=80, outputTokens=40, cachedTokens=10, reasoningTokens=5)
        comparison = m.compare([old], [new])["comparisons"][0]
        self.assertEqual(comparison["verdict"], "incomplete")
        self.assertEqual(comparison["metricDeltas"]["totalTokens"], -30)
        self.assertIsNone(comparison["metricDeltas"]["cost"])

    def test_huge_numbers_overflow_cost_and_invalid_json_shape(self):
        m = self.module()
        run = self.sample()
        run["metrics"]["inputTokens"] = 10 ** 1000
        with self.assertRaises(ValueError):
            m.validate([run])
        run = self.sample()
        run["telemetryProvenance"] = "test collector"
        run["metrics"].update(inputTokens=10 ** 300, cachedTokens=0, outputTokens=0)
        run["pricing"] = {"currency": "USD", "unit": "per_million_tokens", "input": 1e300,
                          "cached": 0, "output": 0, "provenance": "supplied", "source": "test", "date": "2026-10-10"}
        with self.assertRaises(ValueError):
            m.validate([run])
        run = self.sample()
        run["artifacts"] = {"result.json": '{"outputs": [true, "", "x"]}'}
        self.assertEqual(m.validate([run])[0]["conformance"]["status"], "unsupported")

    def test_subsets_provenance_and_incompatible_currency(self):
        m = self.module()
        for subset, total in (("cachedTokens", "inputTokens"), ("reasoningTokens", "outputTokens")):
            run = self.sample()
            run["metrics"].update({subset: 2, total: 1})
            run["telemetryProvenance"] = "test"
            with self.assertRaises(ValueError):
                m.validate([run])
        run = self.sample()
        run["quality"]["correctness"].update(value=1, provenance="independently_verified")
        with self.assertRaises(ValueError):
            m.validate([run])
        old, new = self.sample(), self.sample()
        new["runId"] = "new"
        for run, currency in ((old, "USD"), (new, "VND")):
            run["pricing"] = {"currency": currency, "unit": "per_million_tokens", "input": 1,
                              "cached": 1, "output": 1, "provenance": "supplied", "source": "test", "date": "2026-10-10"}
        self.assertEqual(m.compare([old], [new])["comparisons"], [])

    def test_json_loader_rejects_duplicate_keys_and_nonfinite(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "data.json"
            for content in ('{"a":1,"a":2}', '[NaN]', '[Infinity]'):
                path.write_text(content)
                with self.assertRaises(ValueError):
                    m.read_json(path)

    def test_path_and_checker_input_rejection(self):
        m = self.module()
        for path in ("/normalize.py", "../normalize.py", "a\\normalize.py", "result.json"):
            run = self.sample()
            run["artifacts"] = {path: "[NaN]"}
            with self.assertRaises(ValueError):
                m.validate([run])

    def test_fixture_catalog_requires_schema_and_matching_rubric(self):
        m = self.module()
        catalog = m.fixtures()
        rubric = json.loads((ROOT / "tests/bench/model/rubric.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp)
            (directory / "fixtures").mkdir()
            for name, fixture in catalog.items():
                fixture.pop("inputHash")
                (directory / "fixtures" / f"{name}.json").write_text(json.dumps(fixture))
            rubric_path = directory / "rubric.json"
            fixture_path = directory / "fixtures/mechanical.json"
            valid_fixture = json.loads(fixture_path.read_text())
            with patch.object(m, "FIXTURE_ROOT", directory):
                for invalid in (None, {"revision": "1"}, {**rubric, "revision": "2"}):
                    if invalid is None:
                        if rubric_path.exists():
                            rubric_path.unlink()
                    else:
                        rubric_path.write_text(json.dumps(invalid))
                    with self.assertRaises(ValueError):
                        m.fixtures()
                rubric_path.write_text(json.dumps(rubric))
                for invalid in ([], {k: v for k, v in valid_fixture.items() if k != "input"},
                                {**valid_fixture, "scope": "normalize.py"},
                                {**valid_fixture, "expectedArtifacts": {"outside.py": "pass"}},
                                {**valid_fixture, "acceptance": []}):
                    fixture_path.write_text(json.dumps(invalid))
                    with self.assertRaises(ValueError):
                        m.fixtures()
                fixture_path.write_text(json.dumps(valid_fixture))
                self.assertEqual(set(m.fixtures()), set(catalog))

    def test_malformed_catalog_cli_returns_actionable_error(self):
        self.module()
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp)
            (directory / "fixtures").mkdir()
            (directory / "fixtures/broken.json").write_text('{}')
            proc = subprocess.run([sys.executable, str(SCRIPT), "fixtures", "--fixtures", tmp], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("model_bench:", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
