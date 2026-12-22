"""The three command shapes that cost a prompt no allow-rule can prevent.

Every case here is a real prompt a user hit and screenshotted, not a shape
invented for the test:

  * `python3 - <<'PY' … issues.append({ "severity": … )` — the host reads a brace
    holding a quote as hidden intent and asks *regardless of any saved rule*, so
    the prompt has no "don't ask again" to click.
  * `cd <worktree> && python3 … run_tests.py affected …` — the host splits the
    chain, so the rule saved for the real command never matches the pair.
  * `/usr/bin/python3 <script>` — rules match one spelling literally, so the
    absolute path forfeits the rule saved for the bare name and adds a dead entry.

The hook cannot make the host stop asking. It can refuse the shape first and hand
back the rewrite, so the agent fixes the call inside the same turn instead of
spending the user's attention.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from test_pre_tool_use_hook import BASE_ENV, HOOK, bash, run_hook  # noqa: E402

BASH = shutil.which("bash")
REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]


def decision_of(payload, env=None):
    """Return (decision, reason) for a payload; ("", "") when the hook is silent."""
    proc = subprocess.run(
        [BASH, HOOK],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=dict(BASE_ENV if env is None else env),
    )
    out = proc.stdout.strip()
    if not out:
        return "", ""
    block = json.loads(out).get("hookSpecificOutput", {})
    return block.get("permissionDecision", ""), block.get("permissionDecisionReason", "")


class HeredocShapeTest(unittest.TestCase):
    def test_denies_the_reviewer_agents_mutation_heredoc(self):
        command = (
            "python3 - <<'PY'\n"
            "import pathlib\n"
            'issues.append({ "severity": "warning" })\n'
            "PY"
        )
        decision, reason = decision_of(bash(command))
        self.assertEqual(decision, "deny")
        self.assertIn("heredoc", reason)
        self.assertIn("python3 <duong-dan>", reason)

    def test_deny_offers_an_escape_a_read_only_agent_can_take(self):
        """`axon:code-reviewer` has no Write tool and is told not to create files.

        Rows #1, #2 and #5 of the evidence all came from that agent. "Write the
        script to a file" is not an escape it can take, and a deny is not a prompt
        it can accept — so a rewrite it cannot perform would strand the turn
        instead of saving an interruption.
        """
        command = "python3 - <<'PY'\nx = { \"a\": 1 }\nPY"
        _, reason = decision_of(bash(command))
        self.assertIn("read-only", reason)
        self.assertIn("git commit -F", reason)

    def test_a_plain_heredoc_without_braces_is_left_alone(self):
        """Only the brace-with-quote shape prompts regardless of saved rules.

        A heredoc without it costs at most an ordinary prompt, which any agent can
        accept — so denying it would trade a recoverable cost for a dead end.
        """
        decision, _ = decision_of(bash("git commit -F - <<'MSG'\nfix a thing\nMSG"))
        self.assertNotEqual(decision, "deny")

    def test_a_quoted_double_angle_is_not_a_heredoc(self):
        """`grep '<<'` searches for a literal; denying it would be nonsense."""
        decision, _ = decision_of(bash("grep -n '<<' plugins/axon/hooks/pre-tool-use"))
        self.assertNotEqual(decision, "deny")

    def test_arithmetic_shift_is_not_a_heredoc(self):
        """`$((1<<2))` is a left shift; "write it to a file" answers nothing."""
        decision, _ = decision_of(bash('echo $((1<<2))'))
        self.assertNotEqual(decision, "deny")


class CdChainShapeTest(unittest.TestCase):
    def test_denies_cd_into_a_worktree_before_the_real_command(self):
        command = (
            "cd /Users/x/.worktrees/TASK-146 && python3 "
            "plugins/axon/scripts/run_tests.py affected --changed a.md"
        )
        decision, reason = decision_of(bash(command))
        self.assertEqual(decision, "deny")
        self.assertIn("cd", reason)
        self.assertIn("git -C", reason)

    def test_a_bare_cd_is_left_alone(self):
        """The advice is 'split it', so the split halves must not be denied."""
        decision, _ = decision_of(bash("cd /tmp"))
        self.assertNotEqual(decision, "deny")

    def test_a_non_cd_chain_keeps_its_existing_treatment(self):
        """Only the cd shape is new; other chains keep the older advisories."""
        decision, reason = decision_of(bash("ls /tmp && rm -rf /tmp/x"))
        if decision == "deny":
            self.assertNotIn("cd", reason)

    def test_the_semicolon_spelling_is_denied_too(self):
        """Denying only `&&` teaches the caller to type `;` and pay the same cost."""
        decision, _ = decision_of(bash("cd /tmp; ls"))
        self.assertEqual(decision, "deny")


class ShellWrapperTest(unittest.TestCase):
    def test_denies_bash_dash_c_compounds(self):
        """The landing spot for a denied chain, and strictly more opaque than it."""
        decision, reason = decision_of(bash('bash -c "cd /tmp && ls"'))
        self.assertEqual(decision, "deny")
        self.assertIn("bash -c", reason)

    def test_running_a_script_file_is_not_a_compound(self):
        decision, _ = decision_of(bash("bash /tmp/build.sh"))
        self.assertNotEqual(decision, "deny")

    def test_the_flag_cluster_spellings_do_not_slip_through(self):
        """Matching only a bare `-c` in first position invites `bash -lc`.

        That is precisely the mistake `leading_cd_chain` avoided by covering `;`
        as well as `&&`: a deny that names one spelling teaches the next one.
        """
        for command in (
            "bash -lc 'cd /tmp && ls'",
            "bash -e -c 'ls'",
            "sh -ec 'ls'",
            "zsh -c 'ls'",
        ):
            with self.subTest(command=command):
                decision, _ = decision_of(bash(command))
                self.assertEqual(decision, "deny")

    def test_a_shell_run_without_dash_c_is_left_alone(self):
        """`sh /tmp/x.sh` and `bash -- script` run a file, not an inline string."""
        for command in ("sh /tmp/x.sh", "bash -- /tmp/x.sh", "bash -x /tmp/x.sh"):
            with self.subTest(command=command):
                decision, _ = decision_of(bash(command))
                self.assertNotEqual(decision, "deny")


class AbsoluteInterpreterShapeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bin = pathlib.Path(self.temp.name) / "bin"
        self.bin.mkdir()
        self.fake = self.bin / "python3.13"
        self.fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.fake.chmod(0o755)
        self.env = dict(BASE_ENV)
        self.env["PATH"] = f"{self.bin}:{self.env.get('PATH', '')}"

    def tearDown(self):
        self.temp.cleanup()

    def test_denies_an_absolute_path_to_the_very_same_interpreter(self):
        decision, reason = decision_of(
            bash(f"{self.fake} /tmp/scan_prompts.py /tmp/out.json"), env=self.env)
        self.assertEqual(decision, "deny")
        self.assertIn("python3.13", reason)

    def test_leaves_a_genuinely_different_interpreter_alone(self):
        """A different file is a deliberate choice, not a spelling accident.

        Telling the caller to drop the path would silently switch interpreters —
        a behaviour change dressed up as a hygiene fix.
        """
        other = self.bin.parent / "other"
        other.mkdir()
        distinct = other / "python3.13"
        distinct.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        distinct.chmod(0o755)
        decision, _ = decision_of(bash(f"{distinct} /tmp/x.py"), env=self.env)
        self.assertNotEqual(decision, "deny")

    def test_an_unversioned_name_is_never_touched(self):
        """`python3` means different versions in the hook and in the tool's shell.

        The hook resolves PATH in its own environment; the retry runs in a shell
        initialised from the user's profile, where pyenv/conda/homebrew may put a
        different interpreter first. On this very machine `/usr/bin/python3` is
        3.9 while PATH `python3` is 3.13. A deny here would tidy a spelling by
        silently changing the interpreter — so unversioned names are out of scope
        no matter what the realpaths say.
        """
        plain = self.bin / "python3"
        plain.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        plain.chmod(0o755)
        decision, _ = decision_of(bash(f"{plain} /tmp/x.py"), env=self.env)
        self.assertNotEqual(decision, "deny")

    def test_bare_name_is_never_denied(self):
        decision, _ = decision_of(bash("python3.13 /tmp/x.py"), env=self.env)
        self.assertNotEqual(decision, "deny")

    def test_state_cli_absolute_path_stays_allowed(self):
        """The shim is matched by realpath, so its absolute path is correct.

        A rule that punished every absolute path would break the one invocation
        the plugin mandates.
        """
        cli = REPO_ROOT / "plugins" / "axon" / "scripts" / "task_state.py"
        allowed, _ = run_hook(bash(f"python3 {cli} --repo . status TASK-8"))
        self.assertTrue(allowed)


class ProbeModeTest(unittest.TestCase):
    def test_probe_mode_does_not_deny(self):
        """The hook re-runs itself to classify a segment.

        A deny raised during that probe would be read as the segment's real
        verdict and poison the advisory it was asked to inform.
        """
        env = dict(BASE_ENV)
        env["AXON_HOOK_PROBE"] = "1"
        decision, _ = decision_of(bash("cd /tmp && ls"), env=env)
        self.assertNotEqual(decision, "deny")


if __name__ == "__main__":
    unittest.main()
