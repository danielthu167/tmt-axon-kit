"""Contract tests for the Cursor beforeShellExecution adapter.

Wraps hooks/pre-tool-use — same allowlist, Cursor permission envelope.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import unittest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
ADAPTER = os.path.join(
    REPO_ROOT, "plugins", "axon", "hooks", "cursor-before-shell"
)
BASH = shutil.which("bash")

HOOK_SENSITIVE_ENV = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_EXEC_PATH",
    "GIT_CONFIG",
    "GIT_CONFIG_SYSTEM",
    "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_COUNT",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_NAMESPACE",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_PROXY_COMMAND",
    "GIT_ASKPASS",
    "SSH_ASKPASS",
    "GIT_EXTERNAL_DIFF",
    "RIPGREP_CONFIG_PATH",
}
HOOK_SENSITIVE_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")

BASE_ENV = {
    name: value
    for name, value in os.environ.items()
    if name not in HOOK_SENSITIVE_ENV
    and not name.startswith(HOOK_SENSITIVE_PREFIXES)
}
for _extra_bin in ("/opt/homebrew/bin", "/usr/local/bin"):
    if os.path.isdir(_extra_bin) and _extra_bin not in BASE_ENV.get("PATH", "").split(
        os.pathsep
    ):
        BASE_ENV["PATH"] = BASE_ENV.get("PATH", "") + os.pathsep + _extra_bin


def cursor_payload(command: str) -> dict:
    return {"command": command}


def run_adapter(payload, *, cwd=None, env=None):
    effective_env = dict(BASE_ENV if env is None else env)
    effective_env.setdefault("GIT_CONFIG_GLOBAL", os.devnull)
    effective_env.setdefault("GIT_CONFIG_SYSTEM", os.devnull)
    effective_env.setdefault("GIT_CONFIG_NOSYSTEM", "1")
    proc = subprocess.run(
        [BASH, ADAPTER],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=effective_env,
        cwd=cwd or REPO_ROOT,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr


class CursorBeforeShellHookTest(unittest.TestCase):
    def test_executable(self):
        self.assertTrue(os.access(ADAPTER, os.X_OK), "adapter must be executable")

    def test_allows_shim_list(self):
        shim = os.path.join(
            REPO_ROOT, "plugins", "axon", "scripts", "axon-state.cmd"
        )
        code, out, _ = run_adapter(cursor_payload(f"{shim} --repo . list"))
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "allow")

    def test_allows_git_status(self):
        code, out, _ = run_adapter(cursor_payload("git status"))
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "allow")

    def test_allows_python_m_unittest_with_dotted_target(self):
        code, out, _ = run_adapter(
            cursor_payload(
                "python3 -m unittest plugins.axon.tests.test_pre_tool_use_hook.TestCase.test_ok -v"
            )
        )
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "allow")

    def test_git_push_asks(self):
        code, out, _ = run_adapter(cursor_payload("git push origin HEAD"))
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "ask")

    def test_spoiled_allowed_chain_denies(self):
        # First segment `git status` would allow → shared classifier advisory deny
        # → Cursor deny (not ask). Stops training version-pinned allow rules.
        code, out, _ = run_adapter(cursor_payload("git status && git push"))
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "deny")
        self.assertTrue(parsed.get("agent_message"))

    def test_non_allowable_chain_asks(self):
        code, out, _ = run_adapter(cursor_payload("npm test && npm publish"))
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "ask")

    def test_bare_command_outside_matchers_asks_not_allows(self):
        # Documents the audited, intentional asymmetry (TASK-229): a clean bare
        # command that is NOT one of pre-tool-use's three auto-allow matchers
        # (read-only git, in-repo ls/cat/grep/rg/find/wc, the state CLI) gets no
        # explicit decision from the shared classifier. Claude Code's own
        # permission system may still auto-approve such a command via
        # settings.json; Cursor has no equivalent second layer, so this adapter
        # always falls back to "ask" for it. This is accepted behavior, not a
        # bug — see plugins/axon/platforms/cursor/permission-fallback.md.
        code, out, _ = run_adapter(cursor_payload("npm test"))
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "ask")

    def test_advisory_slicer_denies(self):
        code, out, _ = run_adapter(cursor_payload("git status | head"))
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "deny")
        self.assertTrue(parsed.get("agent_message"))

    def test_empty_command_asks(self):
        code, out, _ = run_adapter({"command": ""})
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "ask")

    def test_unparseable_asks(self):
        effective_env = dict(BASE_ENV)
        proc = subprocess.run(
            [BASH, ADAPTER],
            input="not-json",
            capture_output=True,
            text=True,
            env=effective_env,
            cwd=REPO_ROOT,
        )
        self.assertEqual(proc.returncode, 0)
        parsed = json.loads(proc.stdout.strip())
        self.assertEqual(parsed.get("permission"), "ask")

    def test_python_crash_asks(self):
        # Fake python3 exits 1 with empty stdout — adapter must still emit ask.
        import pathlib
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            bin_dir = pathlib.Path(directory)
            fake = bin_dir / "python3"
            fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            fake.chmod(0o755)
            effective_env = dict(BASE_ENV)
            effective_env["PATH"] = str(bin_dir) + os.pathsep + effective_env.get(
                "PATH", ""
            )
            proc = subprocess.run(
                [BASH, ADAPTER],
                input=json.dumps(cursor_payload("git status")),
                capture_output=True,
                text=True,
                env=effective_env,
                cwd=REPO_ROOT,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertTrue(proc.stdout.strip(), "must emit ask JSON, not empty stdout")
            parsed = json.loads(proc.stdout.strip())
            self.assertEqual(parsed.get("permission"), "ask")

    def test_nested_tool_input_command(self):
        shim = os.path.join(
            REPO_ROOT, "plugins", "axon", "scripts", "axon-state.cmd"
        )
        code, out, _ = run_adapter(
            {"tool_input": {"command": f"{shim} --repo . list"}}
        )
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "allow")

    def test_allows_ls_of_matching_claude_cache_version(self):
        """TASK-230: Cursor envelope allows ls of declared marketplace axon/<ver>."""
        import shlex
        import tempfile

        with tempfile.TemporaryDirectory() as home:
            home = os.path.realpath(home)
            cache_install = os.path.join(
                home, ".claude", "plugins", "cache", "tmt-plugins-official",
                "axon", "1.121.0-beta")
            os.makedirs(os.path.join(cache_install, "scripts"))
            import shutil
            shutil.copytree(
                os.path.join(REPO_ROOT, "plugins", "axon", "scripts"),
                os.path.join(cache_install, "scripts"),
                ignore=shutil.ignore_patterns("__pycache__"),
                dirs_exist_ok=True)
            env = dict(BASE_ENV)
            env["HOME"] = home
            env.pop("USERPROFILE", None)
            code, out, err = run_adapter(
                cursor_payload("ls %s" % shlex.quote(cache_install)),
                env=env,
            )
            self.assertEqual(code, 0, err)
            parsed = json.loads(out)
            self.assertEqual(parsed.get("permission"), "allow")

    # --- TASK-320: routine state verbs Claude allows must not prompt on Cursor ---

    def _shim(self):
        return os.path.join(
            REPO_ROOT, "plugins", "axon", "scripts", "axon-state.cmd"
        )

    def _permission(self, command, **kwargs):
        code, out, err = run_adapter(cursor_payload(command), **kwargs)
        self.assertEqual(code, 0, err)
        return json.loads(out).get("permission")

    def test_allows_plan_review_record_findings(self):
        # `--findings` used to read as an abbreviation of `--findings-file`, so the
        # one routine verb orchestrate records on every plan round always prompted.
        args = (
            "--repo . plan-review TASK-320 record "
            "--status PASS --by plan-reviewer --findings 0"
        )
        for entrypoint in (self._shim(), f"bash {self._shim()}"):
            cmd = f"{entrypoint} {args}"
            self.assertEqual(self._permission(cmd), "allow", cmd)

    def test_allows_plan_review_findings_from_common_bundle(self):
        # A Cursor session runs the hook from ~/.axon/cursor/axon, not the repo.
        import shutil
        import tempfile

        with tempfile.TemporaryDirectory() as home:
            home = os.path.realpath(home)
            bundle = os.path.join(home, ".axon", "cursor", "axon")
            for part in ("hooks", "scripts"):
                shutil.copytree(
                    os.path.join(REPO_ROOT, "plugins", "axon", part),
                    os.path.join(bundle, part),
                    ignore=shutil.ignore_patterns("__pycache__"))
            adapter = os.path.join(bundle, "hooks", "cursor-before-shell")
            shim = os.path.join(bundle, "scripts", "axon-state.cmd")
            env = dict(BASE_ENV)
            env["HOME"] = home
            env.pop("USERPROFILE", None)
            env.setdefault("GIT_CONFIG_GLOBAL", os.devnull)
            env.setdefault("GIT_CONFIG_SYSTEM", os.devnull)
            env.setdefault("GIT_CONFIG_NOSYSTEM", "1")
            for entrypoint in (shim, f"bash {shim}"):
                cmd = (
                    f"{entrypoint} --repo . plan-review TASK-320 record "
                    "--status PASS --by plan-reviewer --findings 0"
                )
                proc = subprocess.run(
                    [BASH, adapter],
                    input=json.dumps(cursor_payload(cmd)),
                    capture_output=True, text=True, env=env, cwd=REPO_ROOT,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(
                    json.loads(proc.stdout.strip()).get("permission"), "allow", cmd)

    def test_allows_explore_commit_note(self):
        cmd = (
            f"{self._shim()} --repo . explore commit-note "
            "research/explorations/2026-10-06-note.md"
        )
        self.assertEqual(self._permission(cmd), "allow")

    def test_true_abbreviation_of_findings_file_still_asks(self):
        # Making `--findings` a known option must not switch the abbreviation guard off.
        for option in ("--findings-f", "--findings-fil", "--findin"):
            cmd = (
                f"{self._shim()} --repo . plan-review TASK-320 record "
                f"--status PASS --by plan-reviewer {option} x"
            )
            self.assertEqual(self._permission(cmd), "ask", cmd)

    def test_duplicate_findings_asks(self):
        cmd = (
            f"{self._shim()} --repo . plan-review TASK-320 record "
            "--status PASS --by plan-reviewer --findings 0 --findings=3"
        )
        self.assertEqual(self._permission(cmd), "ask")

    def test_high_impact_state_verbs_still_ask(self):
        shim = self._shim()
        for args in (
            "ship TASK-320",
            "cancel TASK-320",
            "archive TASK-320",
            "create --title x --preset full",
            "approval TASK-320 --gate userReadiness --decision approved --by user",
            "evidence TASK-320 record --kind verify --status PASS",
            "plan-review TASK-320 record --status PASS --by plan-reviewer "
            "--findings 0 --force",
            # `--findings` being a known option must not carry any other verb through.
            "ship TASK-320 --findings 0",
            "approval TASK-320 --gate userReadiness --decision approved --by user "
            "--findings 0",
            "explore publish research/explorations/n.md",
            "explore commit-note /etc/passwd",
        ):
            for entrypoint in (shim, f"bash {shim}"):
                cmd = f"{entrypoint} --repo . {args}"
                self.assertEqual(self._permission(cmd), "ask", cmd)

    def test_chained_state_calls_do_not_allow(self):
        shim = self._shim()
        cmd = (
            f"{shim} --repo . plan-review TASK-320 record --status PASS "
            f"--by plan-reviewer --findings 0 && {shim} --repo . ship TASK-320"
        )
        # An allowable first segment spoiled by a chain is an advisory deny, not ask.
        self.assertEqual(self._permission(cmd), "deny")

    def test_asks_ls_outside_read_roots(self):
        code, out, _ = run_adapter(cursor_payload("ls /Users"))
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed.get("permission"), "ask")


if __name__ == "__main__":
    unittest.main()
