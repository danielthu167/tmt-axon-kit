import importlib.util
import json
import pathlib
import unittest
import tempfile
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("prose_budget", ROOT / "scripts" / "prose_budget.py")
prose_budget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prose_budget)
spec_tb = importlib.util.spec_from_file_location("token_baseline", ROOT / "scripts" / "token_baseline.py")
token_baseline = importlib.util.module_from_spec(spec_tb)
spec_tb.loader.exec_module(token_baseline)

LIGHT = ("tasks", "report", "rule", "cloud")


class ProseBudgetTests(unittest.TestCase):
    def test_potential_graph_transitive_cycles_and_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "commands").mkdir()
            (root / "skills/a/references").mkdir(parents=True)
            (root / "skills/b").mkdir(parents=True)
            start = root / "commands/demo.md"
            start.write_text("axon:a")
            (root / "skills/a/SKILL.md").write_text("If needed axon:b and axon:missing\n[extra](references/extra.md)")
            (root / "skills/b/SKILL.md").write_text("axon:a")
            (root / "skills/a/references/extra.md").write_text("Extra prose")
            self.assertTrue(hasattr(prose_budget, "potential_load"), "transitive graph is not implemented")
            with patch.object(prose_budget, "ROOT", root):
                result = prose_budget.potential_load("demo")
            self.assertEqual(len(result["files"]), 4)
            self.assertEqual(result["potentialBytes"], sum((root / p).stat().st_size for p in result["files"]))
            self.assertIn("skills/missing/SKILL.md", result["unresolved"])
            self.assertTrue(any(e["conditional"] for e in result["edges"]))
            self.assertEqual(result["measurement"], "potential_bytes_not_runtime_tokens")

    def test_potential_graph_explicit_reference_is_not_rebased(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "commands").mkdir()
            (root / "skills/a/references").mkdir(parents=True)
            (root / "commands/demo.md").write_text("Read skills/a/references/extra.md")
            (root / "skills/a/references/extra.md").write_text("Extra")
            with patch.object(prose_budget, "ROOT", root):
                result = prose_budget.potential_load("demo")
            self.assertEqual(result["unresolved"], [])

    def test_potential_graph_command_wrapper_helpers_anchors_cycles_and_sharing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            contents = {
                "commands/demo.md": "axon:wrapper\n[helper](skills/wrapper/guide.md#details)",
                "skills/wrapper/SKILL.md": "Read commands/task.md and skills/wrapper/guide.md",
                "commands/task.md": "Read skills/wrapper/guide.md\n[shared](../skills/wrapper/references/shared.md#section)",
                "skills/wrapper/guide.md": "Read references/shared.md\n[cycle](../../commands/demo.md#top)",
                "skills/wrapper/references/shared.md": "Read commands/task.md\n[missing](missing.md#heading)",
            }
            for name, text in contents.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            with patch.object(prose_budget, "ROOT", root):
                result = prose_budget.potential_load("demo")
            self.assertEqual(set(result["files"]), set(contents))
            self.assertEqual(result["potentialBytes"], sum((root / p).stat().st_size for p in contents))
            self.assertEqual(result["unresolved"], ["skills/wrapper/references/missing.md"])
            self.assertTrue(any(edge["from"] == "skills/wrapper/SKILL.md" and edge["to"] == "commands/task.md"
                                for edge in result["edges"]))

    def test_discuss_potential_graph_includes_real_bare_references(self):
        result = prose_budget.potential_load("discuss")
        self.assertIn("skills/brainstorming/visual-companion.md", result["files"])
        self.assertIn("commands/task.md", result["files"])

    def test_default_report_keeps_legacy_payload_and_selected_graph_is_opt_in(self):
        with patch.object(prose_budget, "potential_load", side_effect=AssertionError("default must not traverse")):
            result = prose_budget.report()
        self.assertEqual(set(result), {"coreSizes", "budgets", "commandLoad", "taskLoad"})
        import json
        self.assertLess(len(json.dumps(result)), 3000)
        with patch.object(prose_budget, "potential_load", return_value={"potentialBytes": 1}) as graph:
            result = prose_budget.report(potential="discuss")
        graph.assert_called_once_with("discuss")
        self.assertEqual(set(result["potentialInstructionLoad"]), {"discuss"})

    def test_potential_graph_relative_link_does_not_create_root_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for name, text in {
                "commands/demo.md": "axon:a",
                "skills/a/SKILL.md": "[wrong relative](../commands/hidden.md#part)",
                "commands/hidden.md": "Do not include this file via a wrong relative link",
            }.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            with patch.object(prose_budget, "ROOT", root):
                result = prose_budget.potential_load("demo")
            self.assertNotIn("commands/hidden.md", result["files"])
            self.assertEqual(result["unresolved"], ["skills/commands/hidden.md"])

    def test_core_skills_within_budget(self):
        sizes = prose_budget.core_sizes()
        for name, limit in prose_budget.BUDGETS.items():
            self.assertLessEqual(sizes[name], limit, f"{name} is {sizes[name]} bytes, budget {limit}")

    def test_task_state_core_has_headroom(self):
        size = prose_budget.core_sizes()["task-state"]
        self.assertLessEqual(size, prose_budget.BUDGETS["task-state"] - 1500,
                             f"task-state core {size} B leaves <1500 B headroom")

    def test_task_load_within_budget(self):
        self.assertLessEqual(prose_budget.task_load(), prose_budget.TASK_LOAD_BUDGET)

    def test_every_command_has_a_budget_and_meets_it(self):
        loads = prose_budget.report()["commandLoad"]
        self.assertEqual(set(loads), set(prose_budget.COMMAND_BUDGETS),
                         "new/removed command: add or drop its ceiling")
        for cmd, size in loads.items():
            self.assertLessEqual(size, prose_budget.COMMAND_BUDGETS[cmd], cmd)

    def test_raised_ceilings_name_their_task(self):
        src = (ROOT / "scripts" / "prose_budget.py").read_text(encoding="utf-8")
        for cmd in ("review", "verify"):
            line = next(x for x in src.splitlines() if x.startswith(f'    "{cmd}":'))
            self.assertIn("TASK-361", line, cmd)

    def test_command_load_counts_named_references(self):
        ref = ROOT / "skills" / "interaction-contract" / "references" / "policy-enforcement.md"
        self.assertTrue(ref.exists())
        self.assertGreaterEqual(prose_budget.command_load("plan"), ref.stat().st_size)

    def test_every_named_reference_exists(self):
        for path in prose_budget.named_reference_paths():
            self.assertTrue((ROOT / path).exists(), path)

    def test_every_marker_resolves(self):
        for skill in prose_budget.BUDGETS:
            core = (ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
            for rel in prose_budget.MARKER.findall(core):
                self.assertTrue((ROOT / "skills" / skill / rel).exists(), f"{skill}: {rel}")

    def test_every_marker_is_followed_by_one_pointer_line_then_blank(self):
        # The splice readers in the contract tests strip exactly one pointer line; a
        # wrapped pointer would leave a stray fragment in every spliced read.
        for skill in prose_budget.BUDGETS:
            lines = (ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if prose_budget.MARKER.fullmatch(line):
                    self.assertTrue(lines[i + 1].strip(), f"{skill}:{i + 2} pointer missing")
                    self.assertEqual(lines[i + 2], "", f"{skill}:{i + 3} pointer spans lines")

    def test_light_commands_meet_hard_ceiling(self):
        for cmd in LIGHT:
            self.assertLessEqual(prose_budget.command_load(cmd), 20480, cmd)

    def test_light_commands_invoke_only_lean_core(self):
        for cmd in LIGHT:
            text = (ROOT / "commands" / f"{cmd}.md").read_text(encoding="utf-8")
            names = set(prose_budget.SKILL_NAME.findall(text))
            self.assertEqual(names, {"lean-core"}, cmd)

    def test_light_commands_no_counted_full_skill_reference_paths(self):
        for cmd in LIGHT:
            text = (ROOT / "commands" / f"{cmd}.md").read_text(encoding="utf-8")
            self.assertEqual(prose_budget.REFERENCE_PATH.findall(text), [], cmd)

    def test_lean_core_names_no_other_skill(self):
        text = (ROOT / "skills" / "lean-core" / "SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(prose_budget.SKILL_NAME.findall(text), [])

    def test_lean_core_keeps_the_light_path_invariants(self):
        # lean-core is the only carrier of these guards for the five light commands; a
        # byte trim that drops one must fail here, not pass on size alone.
        text = " ".join((ROOT / "skills" / "lean-core" / "SKILL.md")
                        .read_text(encoding="utf-8").split())
        for needle in (
            "Never create `.planning` silently",
            "One bare command per tool call",
            "preflight --context <literal-context-id>",
            "Never invent, edit, or reuse another session's id",
            "Presenting a choice ends the turn",
            "Select-to-dispatch",
            "Native first",
            "do not switch languages silently",
            "Emit only the command's documented JSON",
            "require an explicit confirmation",
            "update this skill in the same change set",
        ):
            self.assertIn(needle, text, needle)

    def test_auto_readiness_lock_is_flagged_high_impact_for_rule(self):
        rule = " ".join((ROOT / "commands" / "rule.md").read_text(encoding="utf-8").split())
        scopes = " ".join((ROOT / "skills" / "lean-core" / "references" / "policy-scopes.md")
                          .read_text(encoding="utf-8").split())
        for body in (rule, scopes):
            self.assertIn("execution.autoReadiness", body)
            self.assertIn("high impact", body.replace("**", ""))

    def test_task_load_is_sum_of_flow(self):
        self.assertEqual(
            prose_budget.task_load(),
            sum(prose_budget.command_load(c) for c in prose_budget.TASK_FLOW),
        )


class TokenBaselineTests(unittest.TestCase):
    def test_approx_tokens_is_ceil_bytes_over_four(self):
        for n, want in ((0, 0), (1, 1), (4, 1), (5, 2), (8, 2), (9, 3)):
            self.assertEqual(token_baseline.approx_tokens(n), want)

    def test_skill_catalog_counts_every_skill_and_sums(self):
        cat = token_baseline.skill_catalog()
        names = sorted(p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md"))
        self.assertEqual(sorted(cat["skills"]), names)
        self.assertTrue(all(v > 0 for v in cat["skills"].values()))
        self.assertEqual(cat["total"], sum(cat["skills"].values()))

    def test_session_start_sections_sum_to_total(self):
        m = token_baseline.measure_session_start()
        self.assertEqual(m["total"], m["usingAxon"] + m["digest"] + m["hygieneFull"] + m["other"])
        self.assertGreater(m["digest"], 0)
        self.assertGreater(m["usingAxon"], 0)
        self.assertGreaterEqual(m["other"], 0)

    def test_session_start_measure_is_deterministic(self):
        self.assertEqual(token_baseline.measure_session_start(),
                         token_baseline.measure_session_start())
        self.assertEqual(token_baseline.skill_catalog(), token_baseline.skill_catalog())

    def test_snapshot_reuses_prose_budget_report(self):
        snap = token_baseline.snapshot(include_state=False)
        rep = prose_budget.report()
        self.assertEqual(snap["commandLoad"], rep["commandLoad"])
        self.assertEqual(snap["taskLoad"], rep["taskLoad"])
        for key in ("commandLoad", "taskLoad", "sessionStart", "skillCatalog",
                    "stateOutputs", "approxTokens"):
            self.assertIn(key, snap)

    def test_state_outputs_never_fail_the_run(self):
        keys = {"preflight", "policyPropose", "shipCreateMr"}

        def ok(argv, cwd, env):
            return 0, '{"a": 1}', ""

        out = token_baseline.state_outputs(run=ok)
        self.assertEqual(set(out), keys)
        self.assertEqual(out["preflight"]["bytes"], len('{"a": 1}'))

        def bad(argv, cwd, env):
            return 2, "", "usage error"

        def boom(argv, cwd, env):
            raise OSError("x")

        def notjson(argv, cwd, env):
            return 0, "plain", ""

        for runner in (bad, boom, notjson):
            out = token_baseline.state_outputs(run=runner)
            self.assertEqual(set(out), keys)
            for v in out.values():
                self.assertIsInstance(v["unavailable"], str)

    def test_write_snapshot_merges_labels_and_computes_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "b.json"
            a = {"sessionStart": {"total": 200}}
            b = {"sessionStart": {"total": 120}}
            token_baseline.write_snapshot(path, "before", a)
            data = json.loads(path.read_text())
            self.assertEqual(set(data), {"before"})
            token_baseline.write_snapshot(path, "after", b)
            data = json.loads(path.read_text())
            self.assertEqual(data["before"], a)
            self.assertEqual(data["delta"]["sessionStart"]["total"],
                             {"bytes": -80, "percent": -40.0})
            self.assertEqual(path.read_text(),
                             json.dumps(data, indent=2, sort_keys=True) + "\n")


    def test_session_start_budget_is_set_names_task_and_covers_after(self):
        budget = prose_budget.SESSION_START_BUDGET
        self.assertIsInstance(budget, int)
        lines = (ROOT / "scripts" / "prose_budget.py").read_text(encoding="utf-8").splitlines()
        line = next(l for l in lines if l.startswith("SESSION_START_BUDGET"))
        self.assertIn("TASK-383", line)
        data = json.loads((ROOT / "tests" / "bench" / "token-baseline.json").read_text())
        for key in ("before", "after", "delta"):
            self.assertIn(key, data)
        self.assertEqual(data["before"]["sessionStart"]["total"], 23129)
        after = data["after"]["sessionStart"]
        self.assertLessEqual(after["total"], budget)
        self.assertLessEqual(after["usingAxon"], 2500)
        self.assertLessEqual(data["delta"]["sessionStart"]["total"]["percent"], -40)

    def test_bootstrap_ships_in_the_common_bundle(self):
        spec_bs = importlib.util.spec_from_file_location(
            "bundle_sync", ROOT / "scripts" / "bundle_sync.py")
        bundle_sync = importlib.util.module_from_spec(spec_bs)
        spec_bs.loader.exec_module(bundle_sync)
        rel = pathlib.Path("skills") / "using-axon" / "session-bootstrap.md"
        with tempfile.TemporaryDirectory() as tmp:
            bundle = pathlib.Path(tmp) / "bundle"
            bundle_sync.refresh_common_bundle(ROOT, bundle, ("skills",), ())
            self.assertEqual((bundle / rel).read_bytes(), (ROOT / rel).read_bytes())


if __name__ == "__main__":
    unittest.main()
