"""Control-root pointer: heal-forward, doctor detection, and `--fix` repair (TASK-141).

The pointer `<git-common-dir>/axon-control-root` is what makes every linked worktree
resolve the *same* `.planning`. It used to be written only by `init`, so a workspace
created before it existed never got one -- and `control_root()` silently fell back to
the worktree, which made the docs-debt escape hatch unreachable for every
worktree-scoped task while `doctor` reported nothing.

Every test runs against a temporary repo; none of them touch the real workspace.
"""

import contextlib
import errno
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

# NTFS has no POSIX mode bits and no `os.geteuid`, so the permission-shaped assertions
# below are skipped there rather than failing with an AttributeError.
POSIX_ONLY = unittest.skipIf(os.name == "nt", "POSIX permission semantics")

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import init_temp_repo, run_cli, task_state
from axon_state import paths as axon_paths

POINTER = "axon-control-root"
SCRIPT = pathlib.Path(__file__).parents[1] / "scripts" / "task_state.py"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          check=True, capture_output=True, text=True)


class ControlRootPointerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = init_temp_repo(self.tmp.name, "repo")
        self.pointer = self.repo / ".git" / POINTER
        # `init` writes the pointer; deleting it reproduces a pre-mechanism workspace.
        self.assertTrue(self.pointer.exists(), "init should register the pointer")

    def add_worktree(self, name="wt"):
        path = self.repo / ".worktrees" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        git(self.repo, "worktree", "add", "-q", "-b", f"task/{name}", str(path), "main")
        return path

    # --- heal-forward -------------------------------------------------------

    def test_heals_from_primary_checkout(self):
        self.pointer.unlink()
        run_cli(self.repo, "list")
        self.assertTrue(self.pointer.exists())
        self.assertEqual(self.pointer.read_text(encoding="utf-8").strip(),
                         str(self.repo.resolve()))

    def test_worktree_never_registers_itself(self):
        """The single most dangerous regression: a worktree writing its own path."""
        worktree = self.add_worktree()
        self.pointer.unlink()
        subprocess.run([sys.executable, str(SCRIPT), "--repo", str(worktree), "list"],
                       capture_output=True, text=True)
        self.assertFalse(self.pointer.exists(),
                         "a linked worktree must never register a control root")
        self.assertFalse(task_state.ensure_control_root_pointer(worktree))

    def test_present_pointer_is_a_noop_without_git(self):
        """The already-registered path must not reach a subprocess."""
        original = task_state.git_common_dir
        calls = []

        def boom(_repo):
            calls.append(_repo)
            raise AssertionError("git_common_dir must not be called on the happy path")

        import axon_state.paths as paths
        paths.git_common_dir = boom
        try:
            self.assertFalse(paths.ensure_control_root_pointer(self.repo))
        finally:
            paths.git_common_dir = original
        self.assertEqual(calls, [])

    def test_a_subdirectory_never_registers_itself(self):
        """The heal runs unattended against whatever `--repo` it is handed.

        A mis-typed path into a subdirectory that happens to hold planning state must not
        rewrite shared `.git` state for the whole repository. Registering a subdirectory
        is something `init --repo <subdir>` may do deliberately; it is not inferable.
        """
        nested = self.repo / "packages" / "app"
        (nested / ".planning").mkdir(parents=True)
        (nested / ".planning" / "state.json").write_text("{}", encoding="utf-8")
        self.pointer.unlink()
        self.assertFalse(task_state.ensure_control_root_pointer(nested))
        self.assertFalse(self.pointer.exists())
        # Tolerate a non-zero exit: the stub state.json is not valid, and what is being
        # asserted is the heal that runs before the verb, not the verb.
        self.cli(nested, "list")
        self.assertFalse(self.pointer.exists(),
                         "the CLI-entry heal must not register a subdirectory either")

    def test_uninitialized_primary_checkout_is_not_registered(self):
        plain = pathlib.Path(self.tmp.name) / "plain"
        plain.mkdir()
        git(plain, "init", "-q")
        self.assertFalse(task_state.ensure_control_root_pointer(plain))
        self.assertFalse((plain / ".git" / POINTER).exists())

    # --- the original bug ---------------------------------------------------

    def test_docs_debt_resolves_from_worktree(self):
        worktree = self.add_worktree()
        run_cli(self.repo, "docs-debt", "add", "--docs", "docs/vi/06-architecture.md",
                "--reason", "deferred for the test")
        doc = ["docs/vi/06-architecture.md"]
        self.assertIsNotNone(
            task_state.docs_debt_covering(worktree, doc),
            "with the pointer present a worktree must read the control root's ledger")
        self.pointer.unlink()
        self.assertIsNone(
            task_state.docs_debt_covering(worktree, doc),
            "without the pointer the ledger silently reads empty -- the TASK-138 bug")

    # --- doctor detection ---------------------------------------------------

    def codes(self, repo):
        return {item["code"]: item["severity"]
                for item in task_state.doctor_data(repo)["issues"]}

    def test_doctor_reports_unregistered_from_worktree(self):
        worktree = self.add_worktree()
        self.pointer.unlink()
        codes = self.codes(worktree)
        self.assertEqual(codes.get("control_root_unregistered"), "error")
        self.assertNotIn("missing_state", codes,
                         "a pointer fault must not masquerade as an uninitialized repo")

    def test_doctor_warns_unregistered_from_primary(self):
        self.pointer.unlink()
        # doctor_data directly: going through the CLI would heal the pointer first.
        codes = self.codes(self.repo)
        self.assertEqual(codes.get("control_root_unregistered"), "warning")

    def test_doctor_reports_stale_pointer(self):
        self.pointer.write_text(str(self.repo / "gone") + "\n", encoding="utf-8")
        codes = self.codes(self.repo)
        self.assertEqual(codes.get("control_root_stale"), "error")

    def test_doctor_reports_state_less_target_as_a_human_decision(self):
        """Target exists but has no state: paths resolve THERE, and --fix must not move it."""
        parked = pathlib.Path(self.tmp.name) / "parked"
        parked.mkdir()
        self.pointer.write_text(str(parked) + "\n", encoding="utf-8")
        issues = task_state.doctor_data(self.repo)["issues"]
        stale = next(i for i in issues if i["code"] == "control_root_stale")
        self.assertEqual(stale["severity"], "error")
        self.assertIn("will not repoint it automatically", stale["message"])
        self.assertIsNone(task_state.doctor_fix_control_root(self.repo))

    def test_uninitialized_repo_still_reports_missing_state(self):
        plain = pathlib.Path(self.tmp.name) / "plain2"
        plain.mkdir()
        git(plain, "init", "-q")
        codes = self.codes(plain)
        self.assertIn("missing_state", codes)
        self.assertNotIn("control_root_unregistered", codes)

    def test_interrupted_init_still_reports_missing_state(self):
        """`cmd_init` writes the pointer BEFORE state.json, naming the checkout itself.

        That directory always exists, so this is *not* the "target missing" case. It is
        an uninitialized workspace, `--fix` has nothing to repoint, and `missing_state`
        must get through -- otherwise doctor loops forever telling the user to hand-edit
        a git internal.

        The pointer is written by the real `register_control_root`, not by hand: the
        exact value `cmd_init:4939` writes is the whole point of the test.
        """
        plain = pathlib.Path(self.tmp.name) / "halfinit"
        plain.mkdir()
        git(plain, "init", "-q")
        task_state.register_control_root(plain)
        issues = task_state.doctor_data(plain)["issues"]
        codes = {item["code"]: item["severity"] for item in issues}
        self.assertEqual(codes.get("control_root_stale"), "warning")
        self.assertIn("missing_state", codes)
        stale = next(i for i in issues if i["code"] == "control_root_stale")
        self.assertIn("/axon:project init", stale["message"])
        self.assertIsNone(task_state.doctor_fix_control_root(plain))

    def test_interrupted_init_advice_from_a_worktree_names_the_directory(self):
        """`cmd_init` registers wherever it runs, so the advice must never be bare here.

        "Run /axon:project init", obeyed by someone standing in a task worktree, would
        make that worktree the control root for the whole workspace -- the exact
        catastrophe this task exists to prevent.
        """
        worktree = self.add_worktree()
        shutil.rmtree(self.repo / ".planning")
        task_state.register_control_root(self.repo)
        issues = task_state.doctor_data(worktree)["issues"]
        stale = next(i for i in issues if i["code"] == "control_root_stale")
        self.assertEqual(stale["severity"], "error")
        self.assertIn(str(self.repo.resolve()), stale["message"])
        self.assertIn("NOT here", stale["message"])
        codes = {item["code"] for item in issues}
        self.assertNotIn("missing_state", codes,
                         "the bare `Run /axon:project init` line is the footgun")

    def cli(self, repo, *args):
        """Raw CLI call that tolerates a non-zero exit, unlike `run_cli`."""
        return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                              capture_output=True, text=True)

    def test_init_from_a_task_worktree_refuses_loudly(self):
        """Closing the weapon, not just the instruction -- and never silently.

        `rc=0 and nothing happened` is the outcome that let the previous attempt at this
        guard break `--control-path` without anybody noticing.
        """
        worktree = self.add_worktree()
        before = self.pointer.read_bytes()
        proc = self.cli(worktree, "init")
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("refusing to initialize", proc.stderr)
        self.assertEqual(self.pointer.read_bytes(), before)
        self.assertEqual(task_state.control_root(worktree), self.repo.resolve())

    def test_init_from_a_task_worktree_refuses_even_with_no_pointer(self):
        """Pointer-absence is not consent: that is the population this task heals."""
        worktree = self.add_worktree()
        self.pointer.unlink()
        proc = self.cli(worktree, "init")
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(self.pointer.exists(),
                         "a task worktree must never become the control root")

    def test_control_path_init_still_works_on_an_initialized_workspace(self):
        """The documented `--control-path` flow, run literally, on a workspace that
        already has a pointer -- the case a pointer-absence guard silently broke."""
        control = self.repo / ".worktrees" / "control"
        control.parent.mkdir(parents=True, exist_ok=True)
        git(self.repo, "worktree", "add", "-q", "-b", "tmt/control", str(control), "HEAD")
        out = json.loads(run_cli(control, "init", "--base-branch", "main"))
        self.assertEqual(pathlib.Path(out["controlRoot"]), control.resolve())
        self.assertEqual(out["storageMode"], "control-worktree")
        self.assertTrue((control / ".planning" / "state.json").exists())
        self.assertEqual(self.pointer.read_text(encoding="utf-8").strip(),
                         str(control.resolve()))
        self.assertEqual(task_state.control_root(self.repo), control.resolve())

    def test_init_works_in_a_separate_git_dir_checkout(self):
        """`.git` is a FILE here, but this is an ordinary primary checkout, not a worktree."""
        work = pathlib.Path(self.tmp.name) / "sepdir"
        gitdir = pathlib.Path(self.tmp.name) / "sepdir.git"
        subprocess.run(["git", "init", "-q", f"--separate-git-dir={gitdir}", str(work)],
                       check=True, capture_output=True)
        self.assertTrue((work / ".git").is_file(), "fixture must reproduce the .git file")
        self.assertFalse(task_state.is_linked_worktree(work))
        git(work, "config", "user.email", "t@t.co")
        git(work, "config", "user.name", "t")
        (work / "base.txt").write_text("base")
        git(work, "add", "base.txt")
        git(work, "commit", "-q", "-m", "init")
        out = json.loads(run_cli(work, "init"))
        self.assertEqual(pathlib.Path(out["controlRoot"]), work.resolve())
        self.assertEqual((gitdir / POINTER).read_text(encoding="utf-8").strip(),
                         str(work.resolve()))

    def test_submodule_is_not_mistaken_for_a_linked_worktree(self):
        """Same `.git`-is-a-file shape, and the guard must not refuse it.

        AXON does not actually work inside a submodule: the hermetic Git adapter refuses a
        repository `core.worktree` override, which every submodule has, so *every* engine
        git call there fails. That is pre-existing and out of this task's scope. What is
        asserted here is only that this guard is not a second, wrong reason for it -- a
        submodule must not be classified as a linked worktree.

        Caveat on what the classification assertion proves: because both git helpers are
        blocked here they return None, so `is_linked_worktree` answers False through its
        fail-open default rather than through the comparison. That still kills the
        `.git`-is-a-file proxy this replaced (which answered True), so it earns its place
        as a regression test -- but it cannot detect a future comparison bug. The
        `--separate-git-dir` test above is the one that exercises the comparison.
        """
        sub = pathlib.Path(self.tmp.name) / "subsource"
        sub.mkdir()
        git(sub, "init", "-q")
        git(sub, "config", "user.email", "t@t.co")
        git(sub, "config", "user.name", "t")
        (sub / "s.txt").write_text("s")
        git(sub, "add", "s.txt")
        git(sub, "commit", "-q", "-m", "s")
        env = dict(os.environ, GIT_ALLOW_PROTOCOL="file")
        subprocess.run(["git", "-C", str(self.repo), "-c", "protocol.file.allow=always",
                        "submodule", "add", "-q", str(sub), "sub"],
                       check=True, capture_output=True, env=env)
        nested = self.repo / "sub"
        self.assertTrue((nested / ".git").is_file())
        self.assertFalse(task_state.is_linked_worktree(nested))
        proc = self.cli(nested, "init")
        self.assertNotIn("refusing to initialize", proc.stderr,
                         "a submodule is a primary checkout, not a linked worktree")
        # The super-project's pointer is untouched either way.
        self.assertEqual(self.pointer.read_text(encoding="utf-8").strip(),
                         str(self.repo.resolve()))

    def test_missing_state_advice_from_a_worktree_names_the_directory(self):
        """The original message that motivated this task -- the last door still open."""
        worktree = self.add_worktree()
        self.pointer.unlink()
        shutil.rmtree(self.repo / ".planning")
        issues = task_state.doctor_data(worktree)["issues"]
        missing = next(i for i in issues if i["code"] == "missing_state")
        self.assertIn("NOT in this worktree", missing["message"])
        self.assertIn(str(self.repo.resolve()), missing["message"])

    def test_deleted_control_root_with_nothing_derivable_lets_missing_state_through(self):
        plain = pathlib.Path(self.tmp.name) / "orphan"
        plain.mkdir()
        git(plain, "init", "-q")
        (plain / ".git" / POINTER).write_text(str(plain / "gone") + "\n",
                                              encoding="utf-8")
        codes = {item["code"]: item["severity"]
                 for item in task_state.doctor_data(plain)["issues"]}
        self.assertEqual(codes.get("control_root_stale"), "warning")
        self.assertIn("missing_state", codes)
        self.assertIsNone(task_state.doctor_fix_control_root(plain))

    @POSIX_ONLY
    def test_pointer_is_readable_by_everyone(self):
        """mkstemp makes 0600; a shared checkout needs what `write_text` produced."""
        self.pointer.unlink()
        task_state.register_control_root(self.repo)
        self.assertEqual(self.pointer.stat().st_mode & 0o777, 0o644)

    @POSIX_ONLY
    def test_unreadable_pointer_degrades_to_absent(self):
        """The pointer is untrusted input; an unreadable one must not kill the command."""
        self.assertEqual(task_state.read_control_root_pointer(self.pointer / "nope"), "")
        self.pointer.chmod(0o000)
        self.addCleanup(self.pointer.chmod, 0o644)
        if os.geteuid() == 0:
            self.skipTest("root ignores the permission bits")
        self.assertEqual(task_state.read_control_root_pointer(self.pointer), "")
        self.assertEqual(task_state.control_root(self.repo), self.repo.resolve())

    @POSIX_ONLY
    def test_doctor_survives_an_unreachable_control_root(self):
        """doctor is this task's reporting channel; it must not die on the thing it reports."""
        if os.geteuid() == 0:
            self.skipTest("root ignores the permission bits")
        control = pathlib.Path(self.tmp.name) / "walled-control"
        (control / ".planning").mkdir(parents=True)
        (control / ".planning" / "state.json").write_text("{}", encoding="utf-8")
        self.pointer.write_text(str(control) + "\n", encoding="utf-8")
        control.chmod(0o000)
        self.addCleanup(control.chmod, 0o755)
        data = task_state.doctor_data(self.repo)
        self.assertFalse(data["healthy"])
        codes = {item["code"] for item in data["issues"]}
        self.assertIn("control_root_unreachable", codes)
        self.assertNotIn("control_root_stale", codes,
                         "'cannot read it' must not be reported as 'has no state.json'")

    def test_only_reachability_errnos_get_the_reachability_sentence(self):
        """A full disk under `.planning` is not "permissions, or a mount that is gone"."""
        state = str(task_state.state_path(self.repo))

        def oserr(code, text):
            return OSError(code, text, state)

        self.assertIsNotNone(task_state.unreachable_control_root_message(
            oserr(errno.EACCES, "Permission denied"), self.repo))
        for code, text in ((errno.ENOSPC, "No space left on device"),
                           (errno.EROFS, "Read-only file system"),
                           (errno.EIO, "Input/output error")):
            self.assertIsNone(
                task_state.unreachable_control_root_message(oserr(code, text), self.repo),
                f"{text} must not be diagnosed as unreachable")
        # …and a reachability errno on a path OUTSIDE the planning root is not ours either.
        self.assertIsNone(task_state.unreachable_control_root_message(
            OSError(errno.EACCES, "Permission denied", "/etc/shadow"), self.repo))

    @POSIX_ONLY
    def test_path_present_says_yes_when_it_cannot_tell(self):
        """A live target behind a denied ancestor must not read as gone and get repointed."""
        self.assertTrue(task_state.path_present(self.repo))
        self.assertFalse(task_state.path_present(self.repo / "definitely-not-here"))
        if os.geteuid() == 0:
            self.skipTest("root ignores the permission bits")
        walled = pathlib.Path(self.tmp.name) / "walled"
        (walled / "inner").mkdir(parents=True)
        walled.chmod(0o000)
        self.addCleanup(walled.chmod, 0o755)
        self.assertTrue(task_state.path_present(walled / "inner"),
                        "permission-denied must mean 'cannot tell', not 'absent'")
        # …which is exactly where `Path.exists()` is unusable: depending on the Python
        # version it either raises PermissionError (3.13, which would crash the caller)
        # or answers False (older, which would repoint the workspace away from a live
        # control root). Both are wrong for this decision; neither is "present".
        with contextlib.suppress(OSError):
            self.assertFalse((walled / "inner").exists())

    def test_empty_pointer_does_not_resolve_to_the_process_cwd(self):
        """`Path("")` is `Path(".")` and always exists -- a truncated pointer must fall back."""
        self.pointer.write_text("\n", encoding="utf-8")
        self.assertEqual(task_state.control_root(self.repo), self.repo.resolve())
        worktree = self.add_worktree()
        self.assertEqual(task_state.control_root(worktree), worktree.resolve())

    def test_pointer_write_is_atomic(self):
        """No partial pointer survives a failed write."""
        target = self.repo.resolve()
        original = os.replace

        def boom(src, dst):
            raise OSError("simulated failure")

        os.replace = boom
        try:
            with self.assertRaises(OSError):
                task_state.write_control_root_pointer(self.pointer, target)
        finally:
            os.replace = original
        self.assertEqual(self.pointer.read_text(encoding="utf-8").strip(), str(target))
        leftovers = [p.name for p in (self.repo / ".git").iterdir()
                     if p.name.startswith(f".{POINTER}.")]
        self.assertEqual(leftovers, [], "temp pointer files must be cleaned up")

    # --- doctor --fix -------------------------------------------------------

    def test_fix_from_worktree_writes_pointer(self):
        worktree = self.add_worktree()
        self.pointer.unlink()
        self.assertTrue(task_state.doctor_fix_control_root(worktree))
        self.assertEqual(self.pointer.read_text(encoding="utf-8").strip(),
                         str(self.repo.resolve()))
        self.assertNotIn("control_root_unregistered", self.codes(worktree))

    def test_fix_overwrites_stale_pointer(self):
        worktree = self.add_worktree()
        self.pointer.write_text(str(self.repo / "gone") + "\n", encoding="utf-8")
        self.assertTrue(task_state.doctor_fix_control_root(worktree))
        self.assertEqual(self.pointer.read_text(encoding="utf-8").strip(),
                         str(self.repo.resolve()))

    def test_fix_is_a_noop_on_a_healthy_pointer(self):
        before = self.pointer.read_bytes()
        self.assertFalse(task_state.doctor_fix_control_root(self.repo))
        self.assertEqual(self.pointer.read_bytes(), before)

    # --- control-worktree mode ---------------------------------------------

    def test_control_path_mode_untouched(self):
        """A pointer naming a *separate* control root is never rewritten."""
        control = pathlib.Path(self.tmp.name) / "control"
        (control / ".planning").mkdir(parents=True)
        (control / ".planning" / "state.json").write_text(
            json.dumps({"schemaVersion": 2, "revision": 1, "tasks": []}),
            encoding="utf-8")
        self.pointer.write_text(str(control) + "\n", encoding="utf-8")
        before = self.pointer.read_bytes()
        worktree = self.add_worktree()
        self.assertFalse(task_state.ensure_control_root_pointer(self.repo))
        self.assertFalse(task_state.doctor_fix_control_root(self.repo))
        self.assertFalse(task_state.doctor_fix_control_root(worktree))
        self.assertEqual(self.pointer.read_bytes(), before)
        self.assertEqual(task_state.control_root(worktree), control.resolve())
        # ...and doctor stays silent about the pointer from both vantage points.
        for where in (self.repo, worktree):
            codes = self.codes(where)
            self.assertNotIn("control_root_unregistered", codes)
            self.assertNotIn("control_root_stale", codes)


class GitCommonDirNoSpawnTest(unittest.TestCase):
    """TASK-169: `git_common_dir` answers from disk, not from a Git subprocess.

    It sits under `control_root` -> `planning_root` -> `load_state`, so it used to
    spawn `git rev-parse --git-common-dir` thousands of times per command. The answer
    it needs is exactly what `gitio._git_dir()` already computes in pure Python.

    Equivalence is asserted against real `git rev-parse` output, never against a
    hand-copied constant -- a constant is how both sides end up agreeing on a wrong
    answer.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def make_repo(self, name="repo"):
        repo = self.root / name
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "-q")
        git(repo, "config", "user.email", "t@t.co")
        git(repo, "config", "user.name", "t")
        git(repo, "checkout", "-q", "-b", "main")
        (repo / "base.txt").write_text("base")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-q", "-m", "base")
        return repo

    def rev_parse_common_dir(self, where):
        """What the old implementation returned, computed by Git itself."""
        raw = git(where, "rev-parse", "--git-common-dir").stdout.strip()
        candidate = pathlib.Path(raw)
        if not candidate.is_absolute():
            candidate = pathlib.Path(where) / candidate
        return candidate.resolve()

    def test_matches_rev_parse_in_plain_repo(self):
        repo = self.make_repo()
        self.assertEqual(task_state.git_common_dir(repo),
                         self.rev_parse_common_dir(repo))

    def test_matches_rev_parse_in_linked_worktree(self):
        repo = self.make_repo()
        worktree = repo / ".worktrees" / "wt"
        worktree.parent.mkdir(parents=True, exist_ok=True)
        git(repo, "worktree", "add", "-q", "-b", "task/wt", str(worktree), "main")
        # The point of the common dir: a linked worktree must resolve to the PARENT
        # repo's git dir, not to its own `.git/worktrees/wt` directory.
        self.assertEqual(task_state.git_common_dir(worktree),
                         self.rev_parse_common_dir(worktree))
        self.assertEqual(task_state.git_common_dir(worktree),
                         (repo / ".git").resolve())

    def test_returns_none_outside_a_repository(self):
        plain = self.root / "not-a-repo"
        plain.mkdir()
        self.assertIsNone(task_state.git_common_dir(plain))

    def test_a_missing_directory_is_not_a_repository(self):
        """A path that does not exist must not inherit its parent's repository.

        `git -C <missing> rev-parse` exits 128, so the old implementation answered
        `None` — and `task_state.py` turns that into `git_repository`. Walking the
        parents from disk would instead hand back the enclosing repo's git dir and
        report a directory that is not there as a Git repository.
        """
        repo = self.make_repo("enclosing")
        missing = repo / "no-such-subdirectory"
        self.assertFalse(missing.exists())
        probe = subprocess.run(
            ["git", "-C", str(missing), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True)
        self.assertNotEqual(probe.returncode, 0, "premise: git itself refuses")
        self.assertIsNone(task_state.git_common_dir(missing))

    def test_does_not_spawn_git(self):
        """The regression guard. Fails on the pre-TASK-169 revision, which spawns."""
        repo = self.make_repo()
        expected = self.rev_parse_common_dir(repo)

        def refuse(*args, **kwargs):
            raise AssertionError(
                "git_common_dir spawned Git; _git_dir() already has the answer")

        original = axon_paths._git
        axon_paths._git = refuse
        self.addCleanup(setattr, axon_paths, "_git", original)
        self.assertEqual(task_state.git_common_dir(repo), expected)


if __name__ == "__main__":
    unittest.main()
