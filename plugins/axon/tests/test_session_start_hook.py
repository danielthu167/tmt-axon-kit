import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import SCRIPT, install_fake_github_identity

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parents[1]
HOOK = PLUGIN_ROOT / "hooks" / "session-start"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, PLUGIN_ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prose_budget = _load("prose_budget")
token_baseline = _load("token_baseline")
BOOTSTRAP = PLUGIN_ROOT / "skills" / "using-axon" / "session-bootstrap.md"


def extract_context(payload: dict) -> str:
    if "hookSpecificOutput" in payload:
        return payload["hookSpecificOutput"]["additionalContext"]
    if "additional_context" in payload:
        return payload["additional_context"]
    return payload["additionalContext"]


class SessionStartHookTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.env = install_fake_github_identity(self.repo)

    def tearDown(self):
        self.temp.cleanup()

    def _run(self, stdin="", extra_env=None):
        env = dict(os.environ)
        env.update(self.env)
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        env.pop("CURSOR_PLUGIN_ROOT", None)
        env.pop("COPILOT_CLI", None)
        env.update(extra_env or {})
        return subprocess.run([str(HOOK)], cwd=str(self.repo), env=env,
                              input=stdin, capture_output=True, text=True)

    def _cli(self, *args):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def _focus(self):
        """Sổ focus của máy này. Không nằm trong `state.json` — state được commit."""
        return json.loads((self.repo / ".planning" / "runtime"
                           / "focus.json").read_text(encoding="utf-8"))

    def test_injects_axon_state_block_when_active_task(self):
        self._cli("init")
        self._cli("create", "--title", "Demo", "--type", "feature", "--preset", "full")
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertIn("<AXON-STATE>", ctx)
        self.assertIn("using-axon", ctx)
        self.assertIn("TASK-1", ctx)

    def test_stale_artifacts_do_not_override_canonical_state(self):
        self._cli("init")
        self._cli("create", "--title", "Demo", "--type", "feature", "--preset", "full")
        state_path = self.repo / ".planning" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["tasks"][0]["step"] = "ready"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        (self.repo / ".planning" / "tasks" / "TASK-1" / "summary.md").write_text(
            "Completed\n: Task is still at step draft.\n", encoding="utf-8")
        (self.repo / ".planning" / "tasks" / "TASK-1" / "progress.json").write_text(
            json.dumps({"taskId": "TASK-1", "step": "draft", "subtasks": []}),
            encoding="utf-8")

        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        # Canonical state drives the block regardless of stale artifacts...
        self.assertIn("Active: TASK-1 · ready · active", ctx)
        # ...and the stale progress.json step no longer raises a false warning.
        self.assertNotIn("Canonical state above is authoritative", ctx)

    def _improve_home(self, enabled):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        if enabled:
            self._cli("init")
            config = {"schemaVersion": 1,
                      "improve": {"enabled": True, "axonRepo": str(self.repo)}}
            pathlib.Path(home.name, "config.json").write_text(json.dumps(config))
        return {"AXON_KIT_HOME": home.name}

    def test_improve_block_only_when_mode_on(self):
        proc = self._run(extra_env=self._improve_home(enabled=False))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("AXON-IMPROVE", extract_context(json.loads(proc.stdout)))

        proc = self._run(extra_env=self._improve_home(enabled=True))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertIn("<AXON-IMPROVE>", ctx)
        self.assertIn("improve report --kind flow|suggestion", ctx)
        # A filed improve task is never silent: the agent tells the user and asks to fix it now.
        self.assertIn("Never silent", ctx)
        self.assertIn("ask once whether to fix it now", ctx)

    def test_update_block_reads_a_stale_cache_without_fetching(self):
        # The session only reads; fetching is the detached refresh's job. A stale row
        # must still surface -- the synchronous path would have refetched (and, with no
        # origin in this repo, lost the answer).
        env = self._update_home(checked_at=0, branch="no-such-branch")
        proc = self._run(extra_env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("→ 999.0.0 available", extract_context(json.loads(proc.stdout)))

    def _update_home(self, disabled=False, checked_at=None, branch="main"):
        # TASK-287: a recorded source home plus a fresh cache row saying origin is at
        # 999.0.0, so the hook's check reads the cache and never fetches.
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        config = {"schemaVersion": 1, "pluginSourceRoot": str(self.repo),
                  "pluginSourcePackage": "plugins/axon"}
        if disabled:
            config["updateCheck"] = {"enabled": False}
        pathlib.Path(home.name, "config.json").write_text(json.dumps(config))
        pathlib.Path(home.name, "update-check.json").write_text(json.dumps(
            {"checkedAt": time.time() if checked_at is None else checked_at,
             "latest": "999.0.0", "branch": branch}))
        return {"AXON_KIT_HOME": home.name}

    def test_update_block_only_when_origin_newer_and_enabled(self):
        proc = self._run(extra_env=self._update_home())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertIn("<AXON-UPDATE>", ctx)
        self.assertIn("→ 999.0.0 available", ctx)

        proc = self._run(extra_env=self._update_home(disabled=True))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("AXON-UPDATE", extract_context(json.loads(proc.stdout)))

    def test_fail_open_when_uninitialized(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertNotIn("<AXON-STATE>", ctx)
        self.assertIn("using-axon", ctx)

    def test_fail_open_when_initialized_but_no_active_task(self):
        self._cli("init")
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertNotIn("<AXON-STATE>", ctx)
        self.assertIn("using-axon", ctx)

    def _shim_line(self, ctx):
        """Read the path out of its tag, not out of whatever mentions the shim.

        The injected skill text sits earlier in the same context; the day it
        happens to name axon-state.cmd, a substring search would silently start
        asserting against the wrong line.
        """
        opening, closing = "<AXON-STATE-CLI>", "</AXON-STATE-CLI>"
        for line in ctx.splitlines():
            if line.startswith(opening) and line.endswith(closing):
                return line[len(opening):-len(closing)].strip()
        return ""

    def _session_context(self, ctx):
        marker = "<AXON-SESSION-CONTEXT>"
        if marker not in ctx:
            return None
        start = ctx.index(marker) + len(marker)
        return ctx[start:ctx.index("</AXON-SESSION-CONTEXT>", start)]

    def test_injects_a_session_focus_context_when_the_host_names_its_session(self):
        self._cli("init")
        proc = self._run(json.dumps({"session_id": "session-alpha",
                                     "hook_event_name": "SessionStart"}))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        token = self._session_context(ctx)
        self.assertIsNotNone(token)
        self.assertTrue(token.startswith("claude:"), token)
        self.assertIn("--context", ctx)

    def test_two_sessions_on_one_checkout_get_different_context_ids(self):
        self._cli("init")
        first = self._session_context(extract_context(json.loads(
            self._run(json.dumps({"session_id": "session-alpha"})).stdout)))
        second = self._session_context(extract_context(json.loads(
            self._run(json.dumps({"session_id": "session-beta"})).stdout)))
        again = self._session_context(extract_context(json.loads(
            self._run(json.dumps({"session_id": "session-alpha"})).stdout)))

        self.assertNotEqual(first, second)
        # Stable within one session, or focus would move every turn.
        self.assertEqual(first, again)

    def test_session_context_never_exposes_the_raw_session_id(self):
        """Token nay nam tren dia va bi in ra output agent hay dan vao chat."""
        self._cli("init")
        ctx = extract_context(json.loads(
            self._run(json.dumps({"session_id": "secret-session-id",
                                  "transcript_path": "/home/u/.claude/x.jsonl"})).stdout))
        self.assertNotIn("secret-session-id", ctx)
        self.assertNotIn("transcript", ctx)

    def test_no_session_context_when_the_host_names_no_session(self):
        """Silence beats claiming an isolation the host cannot back."""
        self._cli("init")
        for payload in ("", "{}", "not json", json.dumps({"cwd": "/repo"})):
            with self.subTest(payload=payload):
                proc = self._run(payload)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                ctx = extract_context(json.loads(proc.stdout))
                self.assertIsNone(self._session_context(ctx))
                # Fail-open: the rest of the payload still arrives.
                self.assertIn("<AXON-STATE-CLI>", ctx)

    def _cursor_invoke_block(self, ctx):
        opening, closing = "<AXON-CURSOR-STATE-INVOKE>", "</AXON-CURSOR-STATE-INVOKE>"
        for line in ctx.splitlines():
            if line.startswith(opening) and line.endswith(closing):
                return line[len(opening):-len(closing)].strip()
        return ""

    def test_cursor_injects_bash_wrap_invoke_block(self):
        self._cli("init")
        fake_home = self.repo / "fakehome"
        bundle_dir = fake_home / ".axon" / "cursor" / "axon" / "scripts"
        bundle_dir.mkdir(parents=True)
        bundle_shim = bundle_dir / "axon-state.cmd"
        bundle_shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        bundle_shim.chmod(0o755)
        proc = self._run("", {
            "CURSOR_PLUGIN_ROOT": str(PLUGIN_ROOT),
            "HOME": str(fake_home),
        })
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertIn("<AXON-CURSOR-STATE-INVOKE>", ctx)
        invoke = self._cursor_invoke_block(ctx)
        self.assertIn("bash", invoke)
        self.assertIn(str(bundle_shim), invoke)
        self.assertIn("126", ctx)
        self.assertIn("required_permissions", ctx)
        self.assertIn("bash wrap", ctx)

    # TASK-315: a Codex plugin cache is not executable under its sandbox.

    def _codex_root(self):
        """The real plugin, reached through a path with a `.codex` component.

        The hook derives its root with a logical `pwd`, so a symlink is enough to
        make it see a Codex cache location while every script it calls still exists.
        """
        cache = pathlib.Path(self.temp.name) / "codexhome" / ".codex" / "plugins" \
            / "cache" / "m" / "axon"
        cache.mkdir(parents=True)
        root = cache / "1.0.0"
        root.symlink_to(PLUGIN_ROOT, target_is_directory=True)
        return root

    def _codex_bundle(self, executable=True):
        fake_home = pathlib.Path(self.temp.name) / "fakehome"
        scripts = fake_home / ".axon" / "codex" / "axon" / "scripts"
        scripts.mkdir(parents=True)
        shim = scripts / "axon-state.cmd"
        shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        shim.chmod(0o755 if executable else 0o644)
        return fake_home, shim

    def _run_codex(self, root, extra_env):
        env = dict(os.environ)
        env.update(self.env)
        env["CLAUDE_PLUGIN_ROOT"] = str(root)
        env.pop("CURSOR_PLUGIN_ROOT", None)
        env.pop("COPILOT_CLI", None)
        env.update(extra_env)
        proc = subprocess.run([str(root / "hooks" / "session-start")],
                              cwd=str(self.repo), env=env, input="",
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return extract_context(json.loads(proc.stdout))

    def test_codex_root_gets_the_stable_bundle_shim(self):
        root = self._codex_root()
        fake_home, shim = self._codex_bundle()
        ctx = self._run_codex(root, {"HOME": str(fake_home)})
        self.assertEqual(self._shim_line(ctx), str(shim))
        self.assertNotIn(str(root / "scripts" / "axon-state.cmd"), ctx)

    def test_codex_improve_block_names_the_same_shim(self):
        root = self._codex_root()
        fake_home, shim = self._codex_bundle()
        env = {"HOME": str(fake_home)}
        env.update(self._improve_home(enabled=True))
        ctx = self._run_codex(root, env)
        start = ctx.index("<AXON-IMPROVE>")
        block = ctx[start:ctx.index("</AXON-IMPROVE>", start)]
        self.assertIn(f"{shim} --repo . improve report", block)

    def test_codex_root_without_a_bundle_keeps_the_plugin_shim(self):
        root = self._codex_root()
        empty_home = pathlib.Path(self.temp.name) / "emptyhome"
        empty_home.mkdir()
        ctx = self._run_codex(root, {"HOME": str(empty_home)})
        self.assertEqual(self._shim_line(ctx),
                         str(root / "scripts" / "axon-state.cmd"))

    def test_codex_root_ignores_a_non_executable_bundle(self):
        root = self._codex_root()
        fake_home, _shim = self._codex_bundle(executable=False)
        ctx = self._run_codex(root, {"HOME": str(fake_home)})
        self.assertEqual(self._shim_line(ctx),
                         str(root / "scripts" / "axon-state.cmd"))

    def test_non_codex_root_ignores_the_codex_bundle(self):
        fake_home, _shim = self._codex_bundle()
        proc = self._run("", {"HOME": str(fake_home)})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertEqual(self._shim_line(ctx),
                         str(PLUGIN_ROOT / "scripts" / "axon-state.cmd"))

    def test_session_context_is_namespaced_per_host(self):
        self._cli("init")
        payload = json.dumps({"session_id": "same-id-everywhere"})
        claude = self._session_context(extract_context(json.loads(
            self._run(payload).stdout)))
        cursor = self._session_context(extract_context(json.loads(
            self._run(payload, {"CURSOR_PLUGIN_ROOT": str(PLUGIN_ROOT)}).stdout)))
        self.assertTrue(claude.startswith("claude:"), claude)
        self.assertTrue(cursor.startswith("cursor:"), cursor)
        self.assertNotEqual(claude, cursor)

    def test_session_context_id_is_accepted_by_the_engine(self):
        """A token the state CLI would reject is worse than no token at all."""
        self._cli("init")
        self._cli("create", "--title", "Demo", "--type", "feature", "--preset", "full")
        token = self._session_context(extract_context(json.loads(
            self._run(json.dumps({"session_id": "session-alpha"})).stdout)))
        self._cli("select", "TASK-1", "--context", token)
        self.assertEqual(self._focus()["focusContexts"][token], "TASK-1")

    def test_hook_does_not_stall_on_a_stdin_that_never_closes(self):
        """Session start is the one place a stall costs the whole payload."""
        self._cli("init")
        env = dict(os.environ)
        env.update(self.env)
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        read_fd, write_fd = os.pipe()
        try:
            proc = subprocess.Popen([str(HOOK)], cwd=str(self.repo), env=env,
                                    stdin=read_fd, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
            os.close(read_fd)
            read_fd = -1
            try:
                out, err = proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                self.fail("session-start hung on an open stdin pipe")
        finally:
            if read_fd != -1:
                os.close(read_fd)
            os.close(write_fd)
        self.assertEqual(proc.returncode, 0, err)
        ctx = extract_context(json.loads(out))
        # The rest of the payload must survive the timed-out read.
        self.assertIn("<AXON-STATE-CLI>", ctx)
        self.assertIsNone(self._session_context(ctx))

    def test_session_context_works_on_the_oldest_supported_interpreter(self):
        """The hook runs whatever python3 is first on PATH; on macOS that is 3.9."""
        legacy = pathlib.Path("/usr/bin/python3")
        if not legacy.exists():
            self.skipTest("no system python3 to test the old-interpreter path")
        env = dict(os.environ)
        env["AXON_HOOK_INPUT"] = json.dumps({"session_id": "old-interpreter"})
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        env.pop("CURSOR_PLUGIN_ROOT", None)
        env.pop("COPILOT_CLI", None)
        proc = subprocess.run(
            [str(legacy), str(PLUGIN_ROOT / "scripts" / "session_context.py")],
            capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.strip().startswith("claude:"), proc.stdout)
        self.assertEqual(proc.stderr.strip(), "")

    def test_token_prefix_agrees_with_the_hooks_own_output_shape(self):
        """A token namespaced to one host inside a payload shaped for another."""
        sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
        from axon_state.core import detect_hook_host

        self._cli("init")
        payload = json.dumps({"session_id": "same-id"})
        combinations = [
            ({"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}, "hookSpecificOutput"),
            ({"CURSOR_PLUGIN_ROOT": str(PLUGIN_ROOT)}, "additional_context"),
            ({"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
              "CURSOR_PLUGIN_ROOT": str(PLUGIN_ROOT)}, "additional_context"),
            ({"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT), "COPILOT_CLI": "1"},
             "additionalContext"),
        ]
        for extra_env, expected_key in combinations:
            with self.subTest(env=sorted(extra_env)):
                proc = self._run(payload, extra_env)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                payload_json = json.loads(proc.stdout)
                self.assertIn(expected_key, payload_json)
                token = self._session_context(extract_context(payload_json))
                env = dict(os.environ)
                env.pop("CURSOR_PLUGIN_ROOT", None)
                env.pop("COPILOT_CLI", None)
                env.pop("CLAUDE_PLUGIN_ROOT", None)
                env.update(extra_env)
                self.assertEqual(token.split(":")[0], detect_hook_host(env))

    def test_session_brief_follows_this_sessions_focus_not_the_global_pointer(self):
        """The bug this task kills, re-run at every compact if the brief ignores context."""
        self._cli("init")
        self._cli("create", "--title", "Mine", "--type", "feature", "--preset", "full")
        self._cli("create", "--title", "Someone else", "--type", "feature",
                  "--preset", "full")
        proc = self._run(json.dumps({"session_id": "session-alpha"}))
        token = self._session_context(extract_context(json.loads(proc.stdout)))
        # This session focuses TASK-1; the global pointer stays on TASK-2.
        self._cli("select", "TASK-1", "--context", token)

        ctx = extract_context(json.loads(
            self._run(json.dumps({"session_id": "session-alpha"})).stdout))
        self.assertEqual(self._focus()["activeTaskId"], "TASK-2")
        self.assertIn("TASK-1", ctx)
        self.assertNotIn("Active: TASK-2", ctx)

    def test_injects_canonical_shim_path(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        expected = str(PLUGIN_ROOT / "scripts" / "axon-state.cmd")
        self.assertIn(expected, ctx)

    def test_injected_path_is_what_pre_tool_use_auto_allows(self):
        """The instruction only helps if the other hook agrees with it.

        Both hooks resolve the plugin root independently. Asserting a hardcoded
        string would stay green even after they drift apart -- and the symptom of
        that drift is exactly the approval prompt this work exists to remove.
        """
        proc = self._run()
        ctx = extract_context(json.loads(proc.stdout))
        path = self._shim_line(ctx)
        self.assertTrue(path, "no tagged shim path line in session context")
        payload = json.dumps({
            "tool_name": "Bash",
            "tool_input": {"command": path + " --repo . status TASK-1"},
        })
        hook = PLUGIN_ROOT / "hooks" / "pre-tool-use"
        decided = subprocess.run(
            ["bash", str(hook)], input=payload, capture_output=True, text=True,
        )
        self.assertTrue(decided.stdout.strip(), "pre-tool-use gave no decision")
        decision = json.loads(decided.stdout)["hookSpecificOutput"]["permissionDecision"]
        self.assertEqual(decision, "allow")

    def test_no_shim_line_when_the_script_is_absent(self):
        """Emitting a path that does not exist would teach the agent a wrong one."""
        fake_root = pathlib.Path(self.temp.name) / "fake-plugin"
        (fake_root / "hooks").mkdir(parents=True)
        (fake_root / "skills" / "using-axon").mkdir(parents=True)
        (fake_root / "skills" / "using-axon" / "SKILL.md").write_text("x", encoding="utf-8")
        target = fake_root / "hooks" / "session-start"
        target.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
        target.chmod(0o755)
        env = dict(os.environ)
        env.update(self.env)
        proc = subprocess.run([str(target)], cwd=str(self.repo), env=env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertNotIn("axon-state.cmd", ctx)

    def test_injects_the_command_hygiene_section(self):
        """TASK-145: the rules must arrive before the first ad-hoc shell call.

        They used to live only in the task-state skill, which loads when a command
        touches task state — so the sessions that most needed them (ad-hoc
        diagnosis) never saw them.
        """
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertIn("<AXON-COMMAND-HYGIENE>", ctx)
        self.assertIn("One bare command per tool call.", ctx)
        self.assertNotIn("Sandbox / tool-not-available error handling", ctx)

    def test_long_form_extraction_still_stops_at_the_next_heading(self):
        """Guards the `awk` cut independently of what fits today.

        The digest satisfies every assertion above, so once the long form starts
        being shed — which it is, on any machine with an output style enabled —
        nothing would notice its extraction breaking. Ask for a budget big enough
        to keep it, and the guard stops depending on the machine's config.
        """
        env = dict(os.environ)
        env.update(self.env)
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        env["AXON_SESSION_CONTEXT_MAX_BYTES"] = "200000"
        proc = subprocess.run([str(HOOK)], cwd=str(self.repo), env=env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertIn("<AXON-COMMAND-HYGIENE-FULL>", ctx)
        self.assertIn("**When you cannot comply.**", ctx)
        # The allowlist detail moved to a reference; the session must still point at it.
        self.assertIn("claude-hook-allowlist.md", ctx)
        # The cut must stop at the next heading, not run to the end of the skill.
        self.assertNotIn("Sandbox / tool-not-available error handling", ctx)

    def test_hygiene_note_is_omitted_when_the_section_cannot_be_found(self):
        """Fail-open: a renamed heading must not emit an empty block or an error."""
        fake_root = pathlib.Path(self.temp.name) / "renamed-plugin"
        (fake_root / "hooks").mkdir(parents=True)
        (fake_root / "skills" / "using-axon").mkdir(parents=True)
        (fake_root / "skills" / "using-axon" / "SKILL.md").write_text("x", encoding="utf-8")
        (fake_root / "skills" / "task-state").mkdir(parents=True)
        (fake_root / "skills" / "task-state" / "SKILL.md").write_text(
            "# Task State\n\n## Something else entirely\n\nbody\n", encoding="utf-8"
        )
        target = fake_root / "hooks" / "session-start"
        target.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
        target.chmod(0o755)
        env = dict(os.environ)
        env.update(self.env)
        proc = subprocess.run([str(target)], cwd=str(self.repo), env=env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertNotIn("AXON-COMMAND-HYGIENE", ctx)

    def test_hygiene_digest_lands_inside_the_truncation_window(self):
        """TASK-147: emitting the rules is not the same as delivering them.

        TASK-145 appended the full section to the payload — and the payload grew
        past what the host inlines, so it was persisted to a file and only a ~2KB
        preview reached the agent. The section sat at the tail, which is exactly
        the part thrown away, so a session could carry the rules in its hook
        output and still violate every one of them.

        Measure the offset rather than the presence: a test that only asserts
        `assertIn` stays green in precisely the broken state this describes.
        """
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        window = ctx[:2048]
        self.assertIn("<AXON-COMMAND-HYGIENE>", window)
        self.assertIn("One bare command per tool call.", window)
        # The last of the six rules, so the whole digest is inside the window —
        # not just its opening tag.
        self.assertIn("never `/usr/bin/python3`", window)

        # And in RAW bytes, which is the unit the host counts. The decoded string
        # is the generous measure: JSON escaping expands every newline, so a
        # digest that fits in 2048 characters can still overrun 2048 bytes of
        # payload. Measured with a margin so a small future edit fails here
        # rather than in a user's session.
        raw = proc.stdout.encode("utf-8")
        closing = raw.find(b"</AXON-COMMAND-HYGIENE>")
        self.assertNotEqual(closing, -1, "digest block missing from raw payload")
        self.assertLess(
            closing, 2048 - 128,
            f"digest ends at raw byte {closing}; it must clear the ~2KB preview "
            f"with room to spare",
        )

    def _plugin_copy(self, name, using_axon_body):
        """A plugin root with a real digest and a caller-sized introduction."""
        root = pathlib.Path(self.temp.name) / name
        (root / "hooks").mkdir(parents=True)
        (root / "skills" / "using-axon").mkdir(parents=True)
        (root / "skills" / "using-axon" / "SKILL.md").write_text(
            using_axon_body, encoding="utf-8")
        (root / "skills" / "task-state").mkdir(parents=True)
        for name_ in ("SKILL.md", "command-hygiene-digest.md"):
            source = PLUGIN_ROOT / "skills" / "task-state" / name_
            (root / "skills" / "task-state" / name_).write_text(
                source.read_text(encoding="utf-8"), encoding="utf-8")
        target = root / "hooks" / "session-start"
        target.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
        target.chmod(0o755)
        return target

    def _run_copy(self, target, extra_env=None, stdin=""):
        env = dict(os.environ)
        env.update(self.env)
        if extra_env:
            env.update(extra_env)
        # Explicit stdin, never inherited: the hook reads the host payload from it,
        # and an inherited pipe that no one closes would stall this helper.
        proc = subprocess.run([str(target)], cwd=str(self.repo), env=env,
                              input=stdin, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return extract_context(json.loads(proc.stdout))

    def test_digest_survives_an_oversized_introduction(self):
        """The failure mode is growth, so the guard must hold as things grow.

        Fixing today's payload size proves nothing about tomorrow's: the section
        was fine until the introduction, profile, state block and style overlay
        accumulated past the limit. Feed a deliberately huge introduction and
        require the digest to still be first.
        """
        huge = "# Using AXON\n\n" + ("filler paragraph. " * 4000)
        target = self._plugin_copy("huge-plugin", huge)
        ctx = self._run_copy(target)
        window = ctx[:2048]
        self.assertIn("<AXON-COMMAND-HYGIENE>", window)
        self.assertIn("One bare command per tool call.", window)
        self.assertIn("Load the full 'axon:using-axon' skill", ctx)

    def test_payload_is_shed_down_to_the_budget(self):
        """Shedding order: the long form first, then the introduction's tail."""
        huge = "# Using AXON\n\n" + ("filler paragraph. " * 4000)
        target = self._plugin_copy("budget-plugin", huge)
        ctx = self._run_copy(target, {"AXON_SESSION_CONTEXT_MAX_BYTES": "6000"})
        self.assertLessEqual(len(ctx.encode("utf-8")), 6600,
                             "payload ignored its budget")
        # The digest is never shed, however tight the budget gets.
        self.assertIn("One bare command per tool call.", ctx[:2048])
        # The long form goes before a single byte of the introduction is cut.
        self.assertNotIn("<AXON-COMMAND-HYGIENE-FULL>", ctx)

    def test_hook_seeds_permissions_into_a_linked_worktree(self):
        """The wiring, not the unit.

        R5 is delivered by this hook line and nothing else — the skill no longer
        tells the agent to run anything. Every other test here runs the hook in a
        plain checkout, where the seed is correctly a no-op, so the feature's only
        real path had no coverage at all. Both bugs that shipped in this area were
        wiring bugs that unit tests could not see.

        Deliberately NO `init`: that writes `.git/axon-control-root`, and the
        first version of this test called it — which is exactly the state where
        the defect it was written for is invisible. Run against the pre-fix
        revision it passed. A clone has no pointer, so neither does this repo.
        """
        settings = self.repo / ".claude" / "settings.local.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(
            json.dumps({"permissions": {"allow": ["Bash(cargo test:*)"]}}),
            encoding="utf-8")

        worktree = pathlib.Path(self.temp.name) / "linked"
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-q",
             str(worktree), "-b", "seeded"],
            check=True,
        )
        env = dict(os.environ)
        env.update(self.env)
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        env["CLAUDECODE"] = "1"
        proc = subprocess.run([str(HOOK)], cwd=str(worktree), env=env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        seeded = worktree / ".claude" / "settings.local.json"
        self.assertTrue(seeded.exists(), "session start did not seed the worktree")
        allow = json.loads(seeded.read_text(encoding="utf-8"))["permissions"]["allow"]
        self.assertIn("Bash(cargo test:*)", allow)

    def test_hook_does_not_seed_the_main_checkout(self):
        """Nothing to inherit from, and nowhere to inherit it to."""
        self._cli("init")
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((self.repo / ".claude" / "settings.local.json").exists())

    def test_hooks_json_session_start_matches_resume(self):
        cfg = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        matcher = cfg["hooks"]["SessionStart"][0]["matcher"]
        self.assertEqual(matcher, "startup|clear|compact|resume")


    def test_session_start_payload_is_within_the_ratchet_budget(self):
        env = dict(os.environ)
        env.update(self.env)
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        for key in ("CURSOR_PLUGIN_ROOT", "COPILOT_CLI", "AXON_SESSION_CONTEXT_MAX_BYTES"):
            env.pop(key, None)
        sizes = token_baseline.measure_session_start(cwd=str(self.repo), env=env)
        budget = prose_budget.SESSION_START_BUDGET
        overage = sizes["total"] - budget
        self.assertLessEqual(
            sizes["total"], budget,
            "SessionStart payload %d B exceeds SESSION_START_BUDGET %d B by %d B "
            "(usingAxon=%d, digest=%d, hygieneFull=%d, other=%d)" % (
                sizes["total"], budget, overage, sizes["usingAxon"], sizes["digest"],
                sizes["hygieneFull"], sizes["other"]))

    def test_bootstrap_is_small_and_keeps_the_required_phrases(self):
        text = BOOTSTRAP.read_text(encoding="utf-8")
        self.assertLessEqual(len(text.encode("utf-8")), 2500)
        for phrase in ("<SUBAGENT-STOP>", "skip this orientation", "axon:task-state",
                       "preflight", "Never hand-edit", "state.json", "/axon:project init",
                       "<AXON-COMMAND-HYGIENE>", "axon:interaction-contract",
                       "axon:using-axon", "/axon:axon", "/axon:tasks", "native-first"):
            self.assertIn(phrase, text)

    def test_hook_injects_the_bootstrap_not_the_full_skill(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = extract_context(json.loads(proc.stdout))
        self.assertIn(BOOTSTRAP.read_text(encoding="utf-8").rstrip("\n"), ctx)
        self.assertIn("short session bootstrap", ctx)
        self.assertNotIn("## Primary commands", ctx)
        self.assertNotIn("## Resolver", ctx)
        self.assertNotIn("Below is the full content", ctx)

    def test_hook_falls_back_to_the_full_skill_when_the_bootstrap_is_missing(self):
        target = self._plugin_copy("fallback-plugin", "# Using AXON\n\nFULL-SKILL-MARKER\n")
        ctx = self._run_copy(target)
        self.assertIn("FULL-SKILL-MARKER", ctx)
        self.assertIn("Below is the full content", ctx)
        self.assertIn("<AXON-COMMAND-HYGIENE>", ctx[:2048])
        # An empty bootstrap falls back too (the hook tests with -s).
        (target.parent.parent / "skills" / "using-axon" / "session-bootstrap.md").write_text("")
        ctx = self._run_copy(target)
        self.assertIn("FULL-SKILL-MARKER", ctx)

    def test_default_payload_has_no_long_hygiene_form_and_keeps_the_digest_first(self):
        proc = self._run()
        ctx = extract_context(json.loads(proc.stdout))
        self.assertNotIn("<AXON-COMMAND-HYGIENE-FULL>", ctx)
        self.assertIn("<AXON-COMMAND-HYGIENE>", ctx[:2048])
        self.assertLess(proc.stdout.encode("utf-8").find(b"</AXON-COMMAND-HYGIENE>"), 2048)
        capped = extract_context(json.loads(
            self._run(extra_env={"AXON_SESSION_CONTEXT_MAX_BYTES": "200000"}).stdout))
        self.assertIn("<AXON-COMMAND-HYGIENE-FULL>", capped)


if __name__ == "__main__":
    unittest.main()
