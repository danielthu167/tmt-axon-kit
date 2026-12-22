"""TASK-131: doc-drift guard — `docs-in-sync` effect, docs-debt ledger, reminders."""
import contextlib
import datetime as dt
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state


def pair_rule(code, docs, **params):
    return {"rule": {"params": {"pairs": [{"code": code, "docs": docs}], **params}}}


def context(repo, changed, code=("src/**",), docs=("docs/GUIDE.md",),
            authored=None, **params):
    ctx = {"repoRoot": str(repo), "changedFiles": list(changed),
           **pair_rule(list(code), list(docs), **params)}
    if authored is not None:
        ctx["authoredChangedFiles"] = list(authored)
    return ctx


class GlobMatchTest(unittest.TestCase):
    def test_double_star_spans_directories(self):
        self.assertTrue(task_state.docs_path_matches("a/b/c/d.py", "a/**"))
        self.assertTrue(task_state.docs_path_matches("a/d.py", "a/**"))
        self.assertTrue(task_state.docs_path_matches("a/b/d.py", "a/**/d.py"))
        self.assertTrue(task_state.docs_path_matches("a/d.py", "a/**/d.py"))

    def test_single_star_stays_inside_one_segment(self):
        self.assertTrue(task_state.docs_path_matches("a/d.py", "a/*.py"))
        self.assertFalse(task_state.docs_path_matches("a/b/d.py", "a/*.py"))

    def test_question_mark_and_literals(self):
        self.assertTrue(task_state.docs_path_matches("a/d1.py", "a/d?.py"))
        self.assertFalse(task_state.docs_path_matches("a/d12.py", "a/d?.py"))
        self.assertTrue(task_state.docs_path_matches("a+b/c.md", "a+b/c.md"))
        self.assertFalse(task_state.docs_path_matches("axb/c.md", "a+b/c.md"))

    def test_paths_are_normalized_before_matching(self):
        self.assertTrue(task_state.docs_path_matches("./a/b.py", "a/**"))
        self.assertTrue(task_state.docs_path_matches("a\\b.py", "a/**"))


class DocsInSyncEffectTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        (self.repo / ".planning").mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def record_debt(self, docs, *, age_days=0):
        entries = task_state.load_docs_debt(self.repo)["entries"]
        created = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=age_days)
        entries.append({
            "id": task_state.next_docs_debt_id(entries),
            "docs": list(docs),
            "reason": "deferred in test",
            "createdAt": created.replace(microsecond=0).isoformat().replace(
                "+00:00", "Z"),
            "createdBy": "test",
        })
        task_state.save_docs_debt(self.repo, entries)

    def test_no_changed_files_is_ok(self):
        result = task_state.effect_docs_in_sync(context(self.repo, []))
        self.assertEqual(result["status"], "ok")
        self.assertIn("no changed-file context", result["message"])

    def test_unrelated_change_is_ok(self):
        result = task_state.effect_docs_in_sync(context(self.repo, ["README.md"]))
        self.assertEqual(result["status"], "ok")

    def test_code_and_doc_changed_together_is_ok(self):
        result = task_state.effect_docs_in_sync(
            context(self.repo, ["src/a.py", "docs/GUIDE.md"]))
        self.assertEqual(result["status"], "ok")

    def test_missing_doc_blocks_by_default(self):
        result = task_state.effect_docs_in_sync(context(self.repo, ["src/a.py"]))
        self.assertEqual(result["status"], "block")
        self.assertIn("docs/GUIDE.md", result["message"])

    def test_warn_mode_warns_instead_of_blocking(self):
        result = task_state.effect_docs_in_sync(
            context(self.repo, ["src/a.py"], mode="warn"))
        self.assertEqual(result["status"], "warn")

    def test_malformed_params_fail_closed(self):
        for params in ({}, {"pairs": []}, {"pairs": [{"code": ["a/**"]}]},
                       {"pairs": ["nope"]}, {"pairs": [{"code": [], "docs": ["d"]}]}):
            result = task_state.effect_docs_in_sync(
                {"repoRoot": str(self.repo), "changedFiles": ["src/a.py"],
                 "rule": {"params": params}})
            self.assertEqual(result["status"], "block", params)
            self.assertIn("params.pairs", result["message"])

    def test_open_debt_downgrades_block_to_warn(self):
        self.record_debt(["docs/GUIDE.md"])
        result = task_state.effect_docs_in_sync(context(self.repo, ["src/a.py"]))
        self.assertEqual(result["status"], "warn")
        self.assertIn("DEBT-001", result["message"])

    def test_partial_debt_coverage_still_blocks(self):
        self.record_debt(["docs/GUIDE.md"])
        result = task_state.effect_docs_in_sync(
            context(self.repo, ["src/a.py"],
                    docs=("docs/GUIDE.md", "docs/OTHER.md")))
        self.assertEqual(result["status"], "block")
        self.assertIn("docs/OTHER.md", result["message"])

    def test_debt_past_max_days_escalates_back_to_block(self):
        self.record_debt(["docs/GUIDE.md"], age_days=30)
        result = task_state.effect_docs_in_sync(context(self.repo, ["src/a.py"]))
        self.assertEqual(result["status"], "block")
        self.assertIn("past 14d", result["message"])

    def test_zero_max_days_disables_escalation(self):
        self.record_debt(["docs/GUIDE.md"], age_days=900)
        result = task_state.effect_docs_in_sync(
            context(self.repo, ["src/a.py"], debtMaxDays=0))
        self.assertEqual(result["status"], "warn")

    def test_corrupt_ledger_falls_back_to_declared_mode(self):
        task_state.docs_debt_path(self.repo).write_text("{not json", encoding="utf-8")
        result = task_state.effect_docs_in_sync(context(self.repo, ["src/a.py"]))
        self.assertEqual(result["status"], "block")

    def test_effect_is_registered_as_a_builtin(self):
        self.assertIn("docs-in-sync", task_state.BUILTIN_EFFECTS)

    def test_reads_the_ledger_through_the_control_root_from_a_worktree(self):
        # At ship the effect runs with repoRoot = the task worktree, so a naive
        # `repoRoot/.planning` read would miss the ledger entirely.
        git = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a],
                                        check=True, capture_output=True, text=True)
        git("init", "-q")
        git("config", "user.email", "t@t.co")
        git("config", "user.name", "t")
        git("checkout", "-q", "-b", "main")
        (self.repo / "base.txt").write_text("base")
        git("add", "base.txt")
        git("commit", "-q", "-m", "base")
        task_state.register_control_root(self.repo)
        self.record_debt(["docs/GUIDE.md"])
        worktree = pathlib.Path(self.temp.name) / "wt"
        git("worktree", "add", "-q", "-b", "feature", str(worktree), "main")
        result = task_state.effect_docs_in_sync(context(worktree, ["src/a.py"]))
        self.assertEqual(result["status"], "warn")

    def test_bump_only_doc_does_not_satisfy_the_pair(self):
        result = task_state.effect_docs_in_sync(context(
            self.repo, ["src/a.py", "docs/GUIDE.md"], authored=["src/a.py"]))
        self.assertEqual(result["status"], "block")
        self.assertIn("docs/GUIDE.md", result["message"])
        self.assertIn("bump-only", result["message"])

    def test_doc_authored_alongside_a_bump_still_satisfies_the_pair(self):
        result = task_state.effect_docs_in_sync(context(
            self.repo, ["src/a.py", "docs/GUIDE.md"],
            authored=["src/a.py", "docs/GUIDE.md"]))
        self.assertEqual(result["status"], "ok")

    def test_missing_authored_key_keeps_the_previous_behaviour(self):
        result = task_state.effect_docs_in_sync(context(
            self.repo, ["src/a.py", "docs/GUIDE.md"]))
        self.assertEqual(result["status"], "ok")

    def test_code_glob_matching_still_uses_the_full_changed_set(self):
        result = task_state.effect_docs_in_sync(context(
            self.repo, ["src/a.py"], authored=[]))
        self.assertEqual(result["status"], "block")
        self.assertIn("docs/GUIDE.md", result["message"])

    def test_docs_debt_still_downgrades_a_bump_only_doc_to_warn(self):
        self.record_debt(["docs/GUIDE.md"])
        result = task_state.effect_docs_in_sync(context(
            self.repo, ["src/a.py", "docs/GUIDE.md"], authored=["src/a.py"]))
        self.assertEqual(result["status"], "warn")
        self.assertIn("docs still owed", result["message"])

    def test_overdue_docs_debt_still_escalates_for_a_bump_only_doc(self):
        self.record_debt(["docs/GUIDE.md"], age_days=30)
        result = task_state.effect_docs_in_sync(context(
            self.repo, ["src/a.py", "docs/GUIDE.md"],
            authored=["src/a.py"], debtMaxDays=14))
        self.assertEqual(result["status"], "block")
        self.assertIn("docs debt past", result["message"])


class DocsDebtLedgerTest(unittest.TestCase):
    def setUp(self):
        self._io = contextlib.ExitStack()
        self.out = self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        git = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a],
                                        check=True, capture_output=True, text=True)
        git("init", "-q")
        git("config", "user.email", "t@t.co")
        git("config", "user.name", "t")
        git("checkout", "-q", "-b", "main")
        (self.repo / "base.txt").write_text("base")
        git("add", "base.txt")
        git("commit", "-q", "-m", "base")
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def ns(self, **values):
        defaults = {"repo": str(self.repo), "debt_id": None, "docs": None,
                    "reason": None, "rule": None, "task_id": None, "by": None,
                    "note": None, "json": True}
        return task_state.argparse.Namespace(**{**defaults, **values})

    def run_cli(self, **values):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            task_state.cmd_docs_debt(self.ns(**values))
        return buffer.getvalue()

    def test_add_list_resolve_round_trip(self):
        added = json.loads(self.run_cli(action="add", docs="docs/A.md,docs/B.md",
                                        reason="ship first", rule="docs-engine"))
        self.assertEqual(added["id"], "DEBT-001")
        self.assertEqual(added["docs"], ["docs/A.md", "docs/B.md"])
        self.assertEqual(added["reason"], "ship first")
        listed = json.loads(self.run_cli(action="list"))
        self.assertEqual(listed["open"], 1)
        self.assertEqual(listed["docs"], ["docs/A.md", "docs/B.md"])
        self.run_cli(action="resolve", debt_id="DEBT-001")
        self.assertEqual(json.loads(self.run_cli(action="list"))["open"], 0)

    def test_ids_increment(self):
        self.run_cli(action="add", docs="docs/A.md", reason="one")
        second = json.loads(self.run_cli(action="add", docs="docs/B.md", reason="two"))
        self.assertEqual(second["id"], "DEBT-002")

    def test_reason_is_required(self):
        for reason in (None, "   "):
            with self.assertRaises(SystemExit):
                self.run_cli(action="add", docs="docs/A.md", reason=reason)

    def test_docs_are_required(self):
        with self.assertRaises(SystemExit):
            self.run_cli(action="add", docs=" , ", reason="x")

    def test_missing_docs_flag_fails_cleanly(self):
        # `--docs` absent is a user error, not a traceback: _split_csv returns None.
        with self.assertRaises(SystemExit):
            self.run_cli(action="add", docs=None, reason="x")

    def test_resolving_an_unknown_id_fails(self):
        with self.assertRaises(SystemExit):
            self.run_cli(action="resolve", debt_id="DEBT-404")

    def test_corrupt_ledger_is_fail_open_on_read_and_strict_on_write(self):
        task_state.docs_debt_path(self.repo).write_text("[]", encoding="utf-8")
        loose = task_state.load_docs_debt(self.repo, strict=False)
        self.assertTrue(loose["invalid"])
        self.assertEqual(loose["entries"], [])
        with self.assertRaises(SystemExit):
            task_state.load_docs_debt(self.repo, strict=True)

    def test_doctor_reports_open_debt_and_a_corrupt_ledger(self):
        self.run_cli(action="add", docs="docs/A.md", reason="later")
        codes = [issue["code"] for issue in task_state.doctor_data(self.repo)["issues"]]
        self.assertIn("docs_debt_open", codes)
        task_state.docs_debt_path(self.repo).write_text("{oops", encoding="utf-8")
        report = task_state.doctor_data(self.repo)
        self.assertIn("docs_debt_invalid",
                      [issue["code"] for issue in report["issues"]])
        self.assertFalse(report["healthy"])

    def test_session_brief_carries_debt_without_an_active_task(self):
        self.run_cli(action="add", docs="docs/A.md", reason="later")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            task_state.cmd_session_brief(
                task_state.argparse.Namespace(repo=str(self.repo), json=True))
        brief = json.loads(buffer.getvalue())
        self.assertNotIn("activeTask", brief)
        self.assertEqual(brief["docsDebt"]["open"], 1)
        self.assertEqual(brief["docsDebt"]["docs"], ["docs/A.md"])

    def test_session_brief_omits_the_key_when_nothing_is_deferred(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            task_state.cmd_session_brief(
                task_state.argparse.Namespace(repo=str(self.repo), json=True))
        self.assertNotIn("docsDebt", json.loads(buffer.getvalue()))


class AuthoredChangedFilesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name) / "repo"
        self.repo.mkdir(parents=True)
        self.git("init", "-q")
        self.git("config", "user.email", "t@t.co")
        self.git("config", "user.name", "t")
        self.git("checkout", "-q", "-b", "main")
        self.base = self.commit("base.txt", "base", "init")

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                       capture_output=True, text=True)

    def commit(self, relative, body, message):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        self.git("add", relative)
        self.git("commit", "-q", "-m", message)
        return subprocess.run(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True).stdout.strip()

    def chain(self, *links):
        return {"shipGeneratedCommits": [
            {"preShipHeadSha": pre, "generatedHeadSha": generated}
            for pre, generated in links]}

    def test_axon_ship_commit_is_not_authored(self):
        human = self.commit("src/a.py", "print(1)", "feat: real change")
        bump = self.commit("docs/GUIDE.md", "v2", "chore(release): bump")
        task = self.chain((human, bump))
        self.assertEqual(
            task_state.authored_changed_files(self.repo, task, self.base, bump),
            ["src/a.py"])

    def test_doc_touched_by_both_human_and_bump_stays_authored(self):
        human = self.commit("docs/GUIDE.md", "real doc edit", "docs: real edit")
        bump = self.commit("docs/GUIDE.md", "real doc edit\nv2", "chore(release): bump")
        task = self.chain((human, bump))
        self.assertEqual(
            task_state.authored_changed_files(self.repo, task, self.base, bump),
            ["docs/GUIDE.md"])

    def test_empty_chain_matches_the_full_range(self):
        human = self.commit("src/a.py", "print(1)", "feat: real change")
        self.assertEqual(
            task_state.authored_changed_files(self.repo, {}, self.base, human),
            ["src/a.py"])

    def test_link_rebased_away_is_pruned_not_excluded(self):
        human = self.commit("src/a.py", "print(1)", "feat: real change")
        abandoned = self.commit("docs/GUIDE.md", "v2", "chore(release): bump")
        self.git("reset", "-q", "--hard", human)
        replayed = self.commit("docs/GUIDE.md", "hand written", "docs: rewrite")
        task = self.chain((human, abandoned))
        self.assertEqual(
            task_state.authored_changed_files(self.repo, task, self.base, replayed),
            ["docs/GUIDE.md", "src/a.py"])

    def test_extra_generated_excludes_a_commit_not_yet_in_the_chain(self):
        human = self.commit("src/a.py", "print(1)", "feat: real change")
        bump = self.commit("docs/GUIDE.md", "v2", "chore(release): bump")
        self.assertEqual(
            task_state.authored_changed_files(
                self.repo, {}, self.base, bump, extra_generated=[bump]),
            ["src/a.py"])


class EffectContextAuthoredFieldTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_defaults_to_changed_files(self):
        ctx = task_state.canonical_effect_context(
            self.repo, "ship.step.before:create-mr", changed=["b.py", "a.py"])
        self.assertEqual(ctx["authoredChangedFiles"], ["a.py", "b.py"])

    def test_explicit_value_is_kept_and_sorted(self):
        ctx = task_state.canonical_effect_context(
            self.repo, "ship.step.before:create-mr",
            changed=["a.py", "docs/GUIDE.md"], authored_changed=["a.py"])
        self.assertEqual(ctx["changedFiles"], ["a.py", "docs/GUIDE.md"])
        self.assertEqual(ctx["authoredChangedFiles"], ["a.py"])

    def test_empty_authored_list_is_not_treated_as_missing(self):
        ctx = task_state.canonical_effect_context(
            self.repo, "ship.step.before:create-mr",
            changed=["a.py"], authored_changed=[])
        self.assertEqual(ctx["authoredChangedFiles"], [])

    def test_check_policy_rules_forwards_the_field(self):
        rules = [{"id": "probe", "when": "ship.step.before:create-mr",
                  "effect": "docs-in-sync",
                  "params": {"pairs": [{"code": ["src/**"],
                                        "docs": ["docs/GUIDE.md"]}]}}]
        report = task_state.check_policy_rules(
            self.repo, rules, "ship.step.before:create-mr",
            ["src/a.py", "docs/GUIDE.md"], "L3",
            authored_changed=["src/a.py"])
        self.assertEqual(report["status"], "block")

    def test_propose_policy_rules_snapshot_carries_the_field(self):
        rules = [{"id": "probe", "when": "ship.step.before:create-mr",
                  "effect": "docs-in-sync",
                  "params": {"pairs": [{"code": ["src/**"],
                                        "docs": ["docs/GUIDE.md"]}]}}]
        proposal = task_state.propose_policy_rules(
            self.repo, rules, "ship.step.before:create-mr",
            ["src/a.py", "docs/GUIDE.md"], "L3",
            authored_changed=["src/a.py"])
        snapshot = proposal["proposalSnapshot"]
        self.assertEqual(snapshot["context"]["authoredChangedFiles"], ["src/a.py"])
        self.assertEqual(
            snapshot["rules"][0]["context"]["authoredChangedFiles"], ["src/a.py"])


class ShipWiringDocSyncTest(unittest.TestCase):
    """Bảo vệ việc hai call site ship thực sự truyền tập authored xuống effect."""

    def test_create_mr_computes_authored_changed_files(self):
        source = pathlib.Path(task_state.__file__).read_text(encoding="utf-8")
        create_mr = source.split("def cmd_ship_create_mr(", 1)[1]
        create_mr = create_mr.split("\ndef ", 1)[0]
        self.assertIn("authored_changed_files(", create_mr)
        self.assertEqual(create_mr.count("authored_changed=authored"), 3)

    def test_ship_commit_evidence_excludes_the_commit_being_recorded(self):
        source = pathlib.Path(task_state.__file__).read_text(encoding="utf-8")
        evidence = source.split('if args.action == "ship-commit":', 1)[1]
        evidence = evidence.split("\ndef ", 1)[0]
        self.assertIn("authored_changed_files(", evidence)
        self.assertIn("extra_generated=[args.generated]", evidence)
        self.assertIn("authored_changed=authored", evidence)


class PolicyCheckGlobExpansionTest(unittest.TestCase):
    """TASK-418: a fileScope glob in `policy check --changed` sees real edits."""

    def setUp(self):
        self._io = contextlib.ExitStack()
        self._io.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self._io.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@t.co")
        self.git("config", "user.name", "t")
        self.git("checkout", "-q", "-b", "main")
        (self.repo / "src").mkdir()
        (self.repo / "docs" / "rank").mkdir(parents=True)
        (self.repo / "src" / "a.py").write_text("a = 1\n")
        (self.repo / "docs" / "rank" / "architecture.md").write_text("# arch\n")
        self.git("add", "src/a.py", "docs/rank/architecture.md")
        self.git("commit", "-q", "-m", "base")
        task_state.cmd_init(task_state.argparse.Namespace(repo=str(self.repo)))
        task_state.save_policy_rules(self.repo, [
            {"id": "docs-sync", "when": "review.before:start",
             "effect": "docs-in-sync", "reason": "docs follow code",
             "params": {"pairs": [{"code": ["src/**"],
                                   "docs": ["docs/rank/architecture.md"]}]}}])

    def tearDown(self):
        self.temp.cleanup()
        self._io.close()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args],
                       check=True, capture_output=True, text=True)

    def edit_both(self):
        (self.repo / "src" / "a.py").write_text("a = 2\n")
        (self.repo / "docs" / "rank" / "architecture.md").write_text("# arch v2\n")

    def check(self, changed):
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out):
            try:
                task_state.cmd_policy_check(task_state.argparse.Namespace(
                    repo=str(self.repo), when="review.before:start",
                    changed=changed, ship_level=None, decision=None,
                    task_id=None, json=True))
            except SystemExit as exc:
                code = exc.code
        report = json.loads(out.getvalue())
        return code, report["results"][0]

    def test_glob_scope_sees_working_tree_doc_edit(self):
        self.edit_both()
        code, result = self.check("src/**,docs/rank/**")
        self.assertEqual((code, result["status"]), (0, "ok"), result)

    def test_glob_scope_sees_committed_branch_doc_edit(self):
        config = task_state.load_config(self.repo)
        config.setdefault("project", {})["defaultBranch"] = "main"
        task_state.save_config(self.repo, config)
        self.git("checkout", "-q", "-b", "feature")
        self.edit_both()
        self.git("commit", "-q", "-am", "edit")
        self.assertEqual(task_state.dirty_code_paths(self.repo), [])
        code, result = self.check("src/**,docs/rank/**")
        self.assertEqual((code, result["status"]), (0, "ok"), result)

    def test_clean_workspace_keeps_glob_as_early_warning(self):
        (self.repo / "other").mkdir()
        (self.repo / "other" / "x.txt").write_text("x")
        self.assertEqual(
            task_state.expand_changed_globs(self.repo, ["src/**"]), ["src/**"])
        code, result = self.check("src/**")
        self.assertEqual((code, result["status"]), (2, "block"), result)
        self.assertIn("docs/rank/architecture.md", result["message"])

    def test_expansion_fails_open_and_skips_git_without_globs(self):
        from unittest import mock
        self.edit_both()
        with mock.patch.object(task_state, "dirty_code_paths", return_value=None):
            self.assertEqual(
                task_state.expand_changed_globs(self.repo, ["src/**"]), ["src/**"])
        with mock.patch.object(task_state, "_git", side_effect=OSError("no git")):
            self.assertEqual(
                task_state.expand_changed_globs(self.repo, ["src/a.py"]),
                ["src/a.py"])


if __name__ == "__main__":
    unittest.main()
