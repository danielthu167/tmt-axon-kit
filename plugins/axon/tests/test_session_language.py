"""Language scopes, the session-start language/default-command blocks, and rule layering."""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parents[1]


CONTRACT = PLUGIN_ROOT / "skills" / "interaction-contract" / "SKILL.md"


_AXON_REF = re.compile(r"^<!-- axon-ref: (references/[a-z0-9-]+\.md) -->\n[^\n]*\n\n?", re.M)


def splice_skill(path: pathlib.Path) -> str:
    """Return a SKILL.md with each on-demand reference spliced back where its marker sits."""
    text = path.read_text(encoding="utf-8")
    if path.name != "SKILL.md":
        return text
    return _AXON_REF.sub(
        lambda m: (path.parent / m.group(1)).read_text(encoding="utf-8").split("\n", 3)[3], text)


class LangScopeDocumentationTest(unittest.TestCase):
    def test_every_lang_scope_has_a_registry_row(self):
        body = splice_skill(CONTRACT)
        for scope in ("lang.default", "lang.chat", "lang.docs",
                      "lang.comment", "lang.content", "lang.git"):
            self.assertIn(f"| `{scope}` |", body)

    def test_rule_command_lists_lang_scopes_as_lockable(self):
        body = (PLUGIN_ROOT / "commands" / "rule.md").read_text(encoding="utf-8")
        for scope in ("lang.default", "lang.chat", "lang.docs",
                      "lang.comment", "lang.content", "lang.git"):
            self.assertIn(scope, body)


    def test_contract_resolves_lang_chat(self):
        body = splice_skill(CONTRACT)
        self.assertIn("policy enforce --scope lang.chat", body)

    def test_brainstorming_resolves_lang_docs(self):
        # Pin that the skill consults the scope, never how it describes a tier: prose
        # assertions are what broke when the tier chain changed under TASK-237.
        body = (PLUGIN_ROOT / "skills" / "brainstorming" / "SKILL.md").read_text(
            encoding="utf-8")
        self.assertIn("policy enforce --scope lang.docs", body)

    def test_finishing_branch_resolves_lang_git(self):
        body = (PLUGIN_ROOT / "skills" / "finishing-a-development-branch"
                / "SKILL.md").read_text(encoding="utf-8")
        lang_git = body.find("policy enforce --scope lang.git")
        version_bump = body.find(
            "**Version bump sub-procedure (only if `ship.versionBump.enabled`):**")
        self.assertGreaterEqual(lang_git, 0)
        self.assertEqual(body.count("policy enforce --scope lang.git"), 1)
        self.assertLess(lang_git, version_bump)
        self.assertIn("release/bump commit message", body)
        self.assertIn(
            "Engine-written task/checkpoint commit subjects remain out of scope", body)
        self.assertIn('git commit -m "<task commit message>"', body)
        self.assertNotIn("task/release commit message", body)
        self.assertIn("<lang.git release commit message>", body)
        self.assertNotIn(
            'git commit -m "chore(release): bump version + release date"', body)

    def test_lang_git_listed_in_lean_core_and_vi_docs(self):
        scopes = (PLUGIN_ROOT / "skills" / "lean-core" / "references"
                  / "policy-scopes.md").read_text(encoding="utf-8")
        self.assertIn("lang.git", scopes)
        vi = PLUGIN_ROOT.parent.parent / "docs" / "vi" / "12-rules-engine.md"
        self.assertIn("| `lang.git` |", vi.read_text(encoding="utf-8"))

    def test_writing_plans_resolves_lang_docs(self):
        body = (PLUGIN_ROOT / "skills" / "writing-plans" / "SKILL.md").read_text(
            encoding="utf-8")
        self.assertIn("policy enforce --scope lang.docs", body)

    def test_orchestrated_authoring_resolves_lang_docs(self):
        # TASK-328: /axon:orchestrate writes spec.md and plan.md through this skill and
        # forbids the two skills that resolve the scope, so it must resolve it itself.
        body = (PLUGIN_ROOT / "skills" / "orchestrated-authoring" / "SKILL.md").read_text(
            encoding="utf-8")
        self.assertIn("policy enforce --scope lang.docs", body)

    def test_explore_resolves_lang_docs_before_writing_a_task_spec(self):
        # Outcomes 1, 2 and 4 write spec.md themselves after brainstorming was told not to.
        body = (PLUGIN_ROOT / "commands" / "explore.md").read_text(encoding="utf-8")
        self.assertIn("policy enforce --scope lang.docs", body)

    def test_work_fix_round_points_back_to_the_language_read(self):
        # The review fix round sits ~90 lines after the instruction and edits code too.
        body = (PLUGIN_ROOT / "commands" / "work.md").read_text(encoding="utf-8")
        fix_round = body[body.index("**Review fix round on an adopted task.**"):]
        self.assertIn("lang.comment", fix_round)
        self.assertIn("lang.content", fix_round)

    def test_registry_names_the_commands_that_consult_each_lang_scope(self):
        rows = {}
        for line in splice_skill(CONTRACT).splitlines():
            for scope in ("lang.docs", "lang.comment", "lang.content"):
                if line.startswith(f"| `{scope}` |"):
                    rows[scope] = line.split("|")[2]
        for scope in ("lang.docs", "lang.comment", "lang.content"):
            self.assertIn(scope, rows, f"registry lost its {scope} row")
        for command in ("/axon:orchestrate", "/axon:explore"):
            self.assertIn(command, rows["lang.docs"], command)
        for scope in ("lang.comment", "lang.content"):
            for command in ("/axon:do", "/axon:debug", "/axon:work", "/axon:quick"):
                self.assertIn(command, rows[scope], f"{scope}: {command}")

    def test_research_notes_are_exempt_from_lang_docs(self):
        body = (PLUGIN_ROOT / "skills" / "researching-the-web" / "SKILL.md").read_text(
            encoding="utf-8")
        self.assertIn("lang.docs", body)
        self.assertIn("exempt from the `lang.docs` scope", body)

    def test_code_generation_skills_separate_comment_and_content_language(self):
        for rel in ("skills/executing-plans/SKILL.md",
                    "skills/subagent-driven-development/SKILL.md",
                    "skills/subagent-driven-development/implementer-prompt.md",
                    "skills/executing-tasks/SKILL.md",
                    # TASK-328: commands that edit code without loading executing-tasks.
                    "commands/debug.md",
                    "commands/work.md",
                    "commands/quick.md"):
            body = (PLUGIN_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("policy enforce --scope lang.comment", body, rel)
            self.assertIn("policy enforce --scope lang.content", body, rel)


sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import SCRIPT, install_fake_github_identity


def extract_context(payload):
    if "hookSpecificOutput" in payload:
        return payload["hookSpecificOutput"]["additionalContext"]
    if "additional_context" in payload:
        return payload["additional_context"]
    return payload["additionalContext"]


class HookHarness(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.env = install_fake_github_identity(self.repo)
        # Point the machine-wide layer at a scratch dir. Without this the developer's
        # real ~/.axon would leak into every assertion below.
        self.axon_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.axon_home.cleanup)
        self.env["AXON_KIT_HOME"] = self.axon_home.name
        self._cli("init")

    def tearDown(self):
        self.temp.cleanup()

    def _cli(self, *args):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def _run_hook(self):
        return self._run_hook_from(PLUGIN_ROOT)

    def _run_hook_from(self, plugin_root):
        env = dict(os.environ)
        env.update(self.env)
        env["CLAUDE_PLUGIN_ROOT"] = str(plugin_root)
        proc = subprocess.run([str(plugin_root / "hooks" / "session-start")],
                              cwd=str(self.repo), env=env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return extract_context(json.loads(proc.stdout))

    def _stage_plugin_root(self, mutate):
        """Copy the directories the hook needs into a scratch plugin root and let
        `mutate(staged)` break the COPY. The hook derives PLUGIN_ROOT from its own path."""
        staged = pathlib.Path(tempfile.mkdtemp(prefix="axon-plugin-root-"))
        self.addCleanup(shutil.rmtree, staged, ignore_errors=True)
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(PLUGIN_ROOT / "hooks", staged / "hooks", ignore=ignore)
        shutil.copytree(PLUGIN_ROOT / "skills" / "using-axon",
                        staged / "skills" / "using-axon", ignore=ignore)
        shutil.copytree(PLUGIN_ROOT / "scripts", staged / "scripts", ignore=ignore)
        mutate(staged)
        return staged


class RuleLayerTestBase(unittest.TestCase):
    """Shared harness for layered rules. Every layer is scratch —
    nothing here may read or write the developer's real ~/.axon."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.env = install_fake_github_identity(self.repo)
        self.axon_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.axon_home.cleanup)
        self.env["AXON_KIT_HOME"] = self.axon_home.name

    def cli(self, *args, expect_ok=True):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env)
        if expect_ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def init_workspace(self):
        self.cli("init")


    def enforce(self, scope):
        return json.loads(
            self.cli("policy", "enforce", "--scope", scope, "--json").stdout)


class PrecedenceTest(RuleLayerTestBase):
    def test_removed_output_style_rule_is_inert_not_fatal(self):
        # Repos configured before the style was removed still carry this rule.
        self.init_workspace()
        self.cli("policy", "rule", "add", "--id", "axon-output-style", "--scope", "output.style",
                 "--op", "lock", "--value", "caveman:full")
        self.assertEqual(self.cli("preflight").returncode, 0)



    def test_builtin_default_only_covers_declared_scopes(self):
        self.init_workspace()
        for scope in ("ship.level", "execute.mode", "plan.testStrategy"):
            with self.subTest(scope=scope):
                self.assertEqual(self.enforce(scope)["decision"], "none")

    def test_builtin_defaults_are_reachable(self):
        sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
        import task_state
        self.assertTrue(
            set(task_state.BUILTIN_DEFAULTS) <= task_state.GLOBAL_FALLBACK_SCOPES,
            "một scope trong BUILTIN_DEFAULTS mà không có trong "
            "GLOBAL_FALLBACK_SCOPES sẽ không bao giờ tới được nhánh builtin")
        self.assertTrue(
            task_state.LANG_SCOPES <= set(task_state.BUILTIN_DEFAULTS),
            "resolve_lang_scope tra BUILTIN_DEFAULTS[scope] ở nhánh builtin, nên một "
            "scope lang.* thiếu entry sẽ ném KeyError thay vì rơi về mặc định")

    def test_global_write_preserves_the_plugin_source_home(self):
        # TASK-233 lock, not a red-first case: the guarantee already holds. It
        # fails only if `pluginSourceRoot` is ever added to
        # GLOBAL_CONFIG_ALLOWED_FIELDS, because `save_global_config` deletes
        # managed keys absent from the dict it is handed.
        sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
        import task_state

        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            previous = os.environ.get("AXON_KIT_HOME")
            os.environ["AXON_KIT_HOME"] = str(home)
            try:
                home.mkdir(parents=True)
                (home / "config.json").write_text(json.dumps({
                    "pluginSourceRoot": "/src/axon-kit",
                    "pluginSourcePackage": "plugins/axon",
                }), encoding="utf-8")

                task_state.save_global_config({"improve": True})

                stored = json.loads((home / "config.json").read_text(encoding="utf-8"))
                self.assertEqual(stored["pluginSourceRoot"], "/src/axon-kit")
                self.assertIs(stored["improve"], True)
            finally:
                if previous is None:
                    os.environ.pop("AXON_KIT_HOME")
                else:
                    os.environ["AXON_KIT_HOME"] = previous


class ChatLanguagePreflightTest(unittest.TestCase):
    """TASK-246: preflight carries lang.chat so hosts without a SessionStart hook see it."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.env = install_fake_github_identity(self.repo)
        self.axon_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.axon_home.cleanup)
        self.env["AXON_KIT_HOME"] = self.axon_home.name

    def _cli(self, *args):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def _preflight(self):
        return json.loads(self._cli("preflight"))

    def test_profile_language_reaches_preflight(self):
        self._cli("init")
        self._cli("profile", "set", "--language", "vi")
        self.assertEqual(self._preflight()["chatLanguage"],
                         {"value": "vi", "tier": "global_profile"})

    def test_project_rule_beats_profile(self):
        self._cli("init")
        self._cli("profile", "set", "--language", "vi")
        self._cli("policy", "rule", "add", "--id", "chat-en",
                  "--scope", "lang.chat", "--op", "lock", "--value", "en")
        self.assertEqual(self._preflight()["chatLanguage"],
                         {"value": "en", "tier": "own_rule"})

    def test_no_profile_language_reports_builtin(self):
        self._cli("init")
        self.assertEqual(self._preflight()["chatLanguage"]["tier"], "builtin")

    def test_uninitialized_repo_still_carries_the_key(self):
        self.assertIn("chatLanguage", self._preflight())

    def test_resolver_failure_degrades_to_null(self):
        from unittest import mock
        with mock.patch.object(sys, "path", [str(PLUGIN_ROOT / "scripts"), *sys.path]):
            import task_state
        # SystemExit is what `fail()` raises on an invalid policy.json.
        for error in (RuntimeError("boom"), SystemExit(2)):
            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(task_state, "enforce_decision_layered",
                                      side_effect=error):
                self.assertIsNone(task_state.chat_language(self.repo))

    def test_invalid_policy_keeps_preflight_alive(self):
        self._cli("init")
        policy = self.repo / ".planning" / "project" / "policy.json"
        data = json.loads(policy.read_text(encoding="utf-8")) if policy.exists() else {}
        policy.parent.mkdir(parents=True, exist_ok=True)
        data.setdefault("lease", {})["defaultTtlSeconds"] = "soon"
        policy.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(self._preflight()["chatLanguage"])


class ChatLanguageHookTest(unittest.TestCase):
    """TASK-246: SessionStart states the chat language in the never-shed opening."""

    # Borrow the fixture without inheriting the harness class.
    setUp = HookHarness.setUp
    tearDown = HookHarness.tearDown
    _cli = HookHarness._cli
    _run_hook = HookHarness._run_hook
    _run_hook_from = HookHarness._run_hook_from
    _stage_plugin_root = HookHarness._stage_plugin_root

    BLOCK = "<AXON-CHAT-LANGUAGE>"

    def test_profile_language_injects_block(self):
        self._cli("profile", "set", "--language", "vi")
        self.assertIn("<AXON-CHAT-LANGUAGE>vi</AXON-CHAT-LANGUAGE>", self._run_hook())

    def test_block_sits_before_the_introduction(self):
        self._cli("profile", "set", "--language", "vi")
        ctx = self._run_hook()
        self.assertIn(self.BLOCK, ctx)
        self.assertLess(ctx.index(self.BLOCK), ctx.index("**Below is the "))

    def test_project_rule_injects_its_value(self):
        self._cli("profile", "set", "--language", "vi")
        self._cli("policy", "rule", "add", "--id", "chat-en",
                  "--scope", "lang.chat", "--op", "lock", "--value", "en")
        self.assertIn("<AXON-CHAT-LANGUAGE>en</AXON-CHAT-LANGUAGE>", self._run_hook())

    def test_builtin_tier_injects_nothing(self):
        # Regression guard: builtin means "mirror the user", never force `en`.
        self.assertNotIn(self.BLOCK, self._run_hook())

    def test_broken_engine_fails_open(self):
        # Regression guard: the hook must still exit 0 and emit no block.
        self._cli("profile", "set", "--language", "vi")
        staged = self._stage_plugin_root(lambda _root: None)
        (staged / "scripts" / "task_state.py").write_text(
            "raise SystemExit(1)\n", encoding="utf-8")
        self.assertNotIn(self.BLOCK, self._run_hook_from(staged))

    def test_block_survives_a_tight_byte_cap(self):
        # Smoke only; placement is guarded by test_block_sits_before_the_introduction.
        self._cli("profile", "set", "--language", "vi")
        self.env["AXON_SESSION_CONTEXT_MAX_BYTES"] = "4000"
        self.assertIn("<AXON-CHAT-LANGUAGE>vi</AXON-CHAT-LANGUAGE>", self._run_hook())


class DefaultCommandHookTest(unittest.TestCase):
    """SessionStart names the `command.default` command in the never-shed opening."""

    setUp = HookHarness.setUp
    tearDown = HookHarness.tearDown
    _cli = HookHarness._cli
    _run_hook = HookHarness._run_hook
    _run_hook_from = HookHarness._run_hook_from

    BLOCK = "<AXON-DEFAULT-COMMAND>"

    def _add_rule(self, value):
        self._cli("policy", "rule", "add", "--id", "default-command",
                  "--scope", "command.default", "--op", "default", "--value", value)

    def test_rule_injects_block_before_the_introduction(self):
        self._add_rule("work")
        ctx = self._run_hook()
        self.assertIn("<AXON-DEFAULT-COMMAND>work</AXON-DEFAULT-COMMAND>", ctx)
        self.assertIn("run it as /axon:work", ctx)
        self.assertLess(ctx.index(self.BLOCK), ctx.index("**Below is the "))

    def test_no_rule_injects_nothing(self):
        self.assertNotIn(self.BLOCK, self._run_hook())

    def test_value_outside_command_charset_is_dropped(self):
        self._add_rule("Work;x")
        self.assertNotIn(self.BLOCK, self._run_hook())


class ChatLanguageContractTest(unittest.TestCase):
    def test_contract_names_the_delivered_value(self):
        body = splice_skill(CONTRACT)
        self.assertIn("chatLanguage", body)
        self.assertIn("<AXON-CHAT-LANGUAGE>", body)

    def test_subagent_reports_do_not_switch_language(self):
        self.assertIn("not changed by the language of subagent reports",
                      splice_skill(CONTRACT))

    def test_once_per_command_prose_is_gone(self):
        self.assertNotIn("Once per command, also run `policy enforce --scope lang.chat`",
                         splice_skill(CONTRACT))


if __name__ == "__main__":
    unittest.main()
