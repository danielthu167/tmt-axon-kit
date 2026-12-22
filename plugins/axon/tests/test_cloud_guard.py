import json, os, subprocess, sys, tempfile, unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cloud_guard as g  # noqa: E402

HOOKS = os.path.join(os.path.dirname(SCRIPTS), "hooks")


def only(_root):
    return "only"


class CloudGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        os.mkdir(os.path.join(self.root, ".git"))
        os.makedirs(os.path.join(self.root, ".planning", "tasks"))
        os.makedirs(os.path.join(self.root, "src"))
        self.addCleanup(self.tmp.cleanup)

    def edit(self, path, tool="Edit", key="file_path"):
        return {"tool_name": tool, "cwd": self.root, "tool_input": {key: path}}

    def bash(self, command):
        return {"tool_name": "Bash", "cwd": self.root, "tool_input": {"command": command}}

    def test_denies_source_edit_under_only(self):
        reason = g.decide(self.edit(os.path.join(self.root, "src", "a.py")), only)
        self.assertIn("`only`", reason)
        self.assertIn("/axon:cloud set prefer", reason)

    def test_blocks_code_and_allows_documents(self):
        hooks = os.path.join(self.root, "hooks")
        os.mkdir(hooks)
        tool = os.path.join(hooks, "guard")  # extensionless executable counts as code
        with open(tool, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(tool, 0o755)
        for rel in ("src/a.py", "web/app.ts", "package.json", "run.sh", "hooks/guard"):
            self.assertTrue(g.decide(self.edit(rel), only), rel)
        for rel in ("README.md", "docs/guide.md", "notes.txt", "deck.pptx", "slides.html", "hero.png", "NEWFILE"):
            self.assertIsNone(g.decide(self.edit(rel), only), rel)

    def patch_paths(self):
        return ("fix.patch", "src/x.diff", ".planning/tasks/TASK-1/x.patch",
                os.path.join(tempfile.gettempdir(), "y.patch"))

    def test_denies_patch_file_writes_under_only(self):
        # TASK-464: a patch written by hand could then pass `git apply` locally.
        for tool in ("Write", "Edit", "MultiEdit"):
            for path in self.patch_paths():
                reason = g.decide(self.edit(path, tool), only)
                self.assertIsNotNone(reason, (tool, path))
                for needle in ("patch", "axon:cloud-dispatch", "/axon:cloud set prefer"):
                    self.assertIn(needle, reason, (tool, path))

    def test_patch_file_writes_pass_outside_only(self):
        for mode in ("prefer", "off"):
            for path in self.patch_paths():
                self.assertIsNone(g.decide(self.edit(path, "Write"), lambda _r: mode),
                                  (mode, path))

    def test_denies_every_edit_tool(self):
        for tool, key in (("Write", "file_path"), ("MultiEdit", "file_path"), ("NotebookEdit", "notebook_path")):
            self.assertTrue(g.decide(self.edit("src/a.py", tool, key), only), tool)

    def test_relative_path_resolves_against_the_workspace(self):
        self.assertTrue(g.decide(self.edit("src/a.py"), only))

    def test_planning_and_git_are_exempt_even_for_code_files(self):
        hook = os.path.join(self.root, ".git", "hooks", "pre-commit")
        os.makedirs(os.path.dirname(hook))
        with open(hook, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(hook, 0o755)  # would count as code if the .git exemption were dropped
        for parts in ((".planning", "x.py"), (".planning", "tasks", "TASK-1", "run.sh"), (".git", "hooks", "pre-commit")):
            rel = os.path.join(*parts)
            self.assertIsNone(g.decide(self.edit(os.path.join(self.root, rel)), only), rel)

    def test_symlinks_are_judged_by_their_real_location(self):
        os.symlink(os.path.join(self.root, ".planning"), os.path.join(self.root, "plan_link"))
        os.symlink(os.path.join(self.root, "src"), os.path.join(self.root, ".planning", "src_link"))
        self.assertIsNone(g.decide(self.edit(os.path.join("plan_link", "x.py")), only))  # real path: planning dir
        self.assertTrue(g.decide(self.edit(os.path.join(".planning", "src_link", "a.py")), only))  # real path: src

    def test_paths_outside_the_workspace_are_exempt(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertIsNone(g.decide(self.edit(os.path.join(other, "notes.py")), only))

    def test_other_modes_and_unknown_never_deny(self):
        for mode in ("prefer", "off", None):
            self.assertIsNone(g.decide(self.edit("src/a.py"), lambda _r, m=mode: m), mode)

    def test_exempt_path_never_spawns_the_mode_lookup(self):
        def boom(_root):
            raise AssertionError("mode lookup must not run for an exempt path")
        self.assertIsNone(g.decide(self.edit(os.path.join(".planning", "x.md")), boom))

    def test_bash_allows_provably_read_only_commands(self):
        for command in ("ls", "pwd", "rg cloud src", "git status --short"):
            self.assertIsNone(g.decide(self.bash(command), only), command)

    def test_bash_denies_commands_that_can_write_workspace_files(self):
        for command in ("printf x > src/a.py", "rm src/a.py", "python3 render.py",
                        "git diff --output=src/change.patch", "git branch --delete old"):
            reason = g.decide(self.bash(command), only)
            self.assertIn("`only`", reason, command)
            self.assertIn("Bash", reason, command)

    def test_bash_allows_canonical_coordinator_scripts(self):
        scripts = os.path.dirname(g.__file__)
        for command in (os.path.join(scripts, "axon-state.cmd") + " --repo . show TASK-1 --json",
                        "python3 " + os.path.join(scripts, "cloud_launch.py") + " route --host claude --mode only --tasks 1"):
            self.assertIsNone(g.decide(self.bash(command), only), command)

    def test_bash_other_modes_never_deny(self):
        for mode in ("prefer", "off", None):
            self.assertIsNone(g.decide(self.bash("rm src/a.py"), lambda _r, m=mode: m), mode)

    def test_cloud_mode_fails_open_on_any_read_error(self):
        import task_state
        for exc in (OSError("x"), ValueError("x"), SystemExit(2), KeyError("x")):
            def boom(*_a, _e=exc, **_k):
                raise _e
            with mock.patch.object(task_state, "resolve_cloud_mode", boom):
                self.assertIsNone(g.cloud_mode(self.root), repr(exc))

    def test_bash_allows_coordinator_git_apply_without_a_mode_lookup(self):
        def boom(_root):
            raise AssertionError("git apply must not need the mode lookup")
        for command in ("git apply --check p.patch", "git apply p.patch", "git apply --index p.patch",
                        "git apply --check --index /tmp/x.patch"):
            self.assertIsNone(g.decide(self.bash(command), boom), command)
            self.assertIsNone(g.decide(self.bash(command), only), command)

    def test_git_apply_of_a_non_patch_name_is_denied_under_only(self):
        # TASK-464: Write notes.txt (allowed) then `git apply notes.txt` was a bypass.
        for command in ("git apply notes.txt", "git apply --check .planning/x.md",
                        "git apply p.patch notes"):
            reason = g.decide(self.bash(command), only)
            self.assertIsNotNone(reason, command)
            self.assertIn(".patch", reason, command)
            self.assertIsNone(g.decide(self.bash(command), lambda _r: "prefer"), command)

    def test_bash_denies_git_apply_with_shell_control_or_odd_flags(self):
        for command in ("git apply p.patch; rm x", "git apply p.patch && rm x", "git apply $(cat list)",
                        "git apply --directory=src p.patch", "git -C other apply p.patch"):
            self.assertTrue(g.decide(self.bash(command), only), command)

    def test_bash_denies_compound_and_substituted_commands(self):
        fake = os.path.join(self.root, "task_state.py")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write("print(1)\n")
        for command in ("cat <<EOF\nx\nEOF", "ls\nrm src/a.py", 'echo "$(rm src/a.py)"',
                        "cd src && rm a.py", "python3 " + fake + " show", fake + " show"):
            self.assertTrue(g.decide(self.bash(command), only), command)

    def test_bash_deny_points_to_read_tools(self):
        self.assertIn("Read", g.decide(self.bash("rm src/a.py"), only))
        self.assertIn("Grep", g.decide(self.bash("rm src/a.py"), only))

    def test_hook_is_executable_registered_and_fail_open(self):
        hook = os.path.join(HOOKS, "cloud-edit-guard")
        self.assertTrue(os.access(hook, os.X_OK))
        with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as fh:
            entries = json.load(fh)["hooks"]["PreToolUse"]
        self.assertTrue(any(e["matcher"] == "Bash|Edit|Write|MultiEdit|NotebookEdit"
                            and "cloud-edit-guard" in e["hooks"][0]["command"] for e in entries))
        # cwd is a bare temp dir (no git repo), so the hook must stay silent and exit 0
        with tempfile.TemporaryDirectory() as bare:
            done = subprocess.run(["bash", hook], input=json.dumps(self.edit("x.py")), cwd=bare,
                                  capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, ""))


class CloudModeMatchesCloudGetTest(unittest.TestCase):
    """The in-process read must give what `cloud get --host claude` gives, per layer."""

    def setUp(self):
        from task_state_test_helpers import SCRIPT, install_fake_github_identity
        self.script = str(SCRIPT)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = os.path.realpath(tmp.name)
        subprocess.run(["git", "-C", self.repo, "init", "-q"], check=True)
        self.env = install_fake_github_identity(self.repo)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.env["AXON_KIT_HOME"] = home.name
        self.cli("init")

    def cli(self, *args):
        done = subprocess.run([sys.executable, self.script, "--repo", self.repo, *args],
                              capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
        return done.stdout

    def set_mode(self, value, machine=False):
        self.cli("cloud", "set", "--field", "mode", "--value", value, "--host", "claude",
                 *(["--global"] if machine else []))

    def check(self, expected):
        want = json.loads(self.cli("cloud", "get", "--host", "claude", "--json"))["mode"]
        with mock.patch.dict(os.environ, {"AXON_KIT_HOME": self.env["AXON_KIT_HOME"]}), \
                mock.patch.object(sys, "executable", "/nonexistent/python"):  # no subprocess
            got = g.cloud_mode(self.repo)
        self.assertEqual((got, want), (expected, expected))

    def test_project_layer_only(self):
        self.set_mode("only")
        self.check("only")

    def test_machine_layer_only(self):
        self.set_mode("only", machine=True)
        self.check("only")

    def test_project_layer_wins_over_machine_layer(self):
        self.set_mode("only", machine=True)
        self.set_mode("prefer")
        self.check("prefer")


if __name__ == "__main__":
    unittest.main()
