"""Carrying a project's approved permissions into its task worktrees.

A worktree root has no `.claude/`, so a session opened there re-approves
everything the main checkout already approved — down to writing the task's own
`spec.md`.

Install-time seeding and AXON-authored rules were both removed after review; see
`spec.md` §R6. What is tested here is the part that is correct by construction:
copying rules the user already approved for this project.

The tests pin the limits as hard as the behaviour. Seeding writes to a user's
permission file, so "what it refuses to carry" is the important half — and the
wiring tests drive the real entry points, because every bug this feature shipped
was a wiring bug that unit tests could not see.
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

import permission_seed  # noqa: E402

SETTINGS = pathlib.PurePath(".claude") / "settings.local.json"

_EMPTY_EXCLUDES = None


def empty_excludes():
    """A real empty file, not `/dev/null`.

    These assertions have to neutralise the developer's own global excludes or
    they pass for a reason unrelated to the code. `/dev/null` does that on POSIX
    and nowhere else, in a repo that has twice paid for Windows assumptions
    (TASK-120/124).
    """
    global _EMPTY_EXCLUDES
    if _EMPTY_EXCLUDES is None:
        handle = tempfile.NamedTemporaryFile(
            prefix="axon-empty-excludes-", delete=False)
        handle.close()
        _EMPTY_EXCLUDES = handle.name
    return _EMPTY_EXCLUDES


def read_allow(root: pathlib.Path) -> list:
    return json.loads((root / SETTINGS).read_text(encoding="utf-8"))["permissions"]["allow"]


class SeedClaudeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name) / "checkout"
        self.root.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def _source(self, permissions):
        src = pathlib.Path(self.temp.name) / "source.json"
        src.write_text(json.dumps({"permissions": permissions}), encoding="utf-8")
        return src

    def test_authors_no_rules_of_its_own(self):
        """With nothing to inherit, nothing is written — and it says so.

        An earlier draft seeded `Bash(plugins/axon/scripts/axon-state.cmd *)`.
        Those paths exist only inside AXON's own checkout; in a user's project
        the plugin lives in the host's cache, so every such rule matched nothing
        while looking like a working seed.
        """
        result = permission_seed.seed_claude(self.root)
        self.assertTrue(result.supported)
        self.assertEqual(result.added, [])
        self.assertIn("nothing was seeded", result.reason)
        self.assertFalse((self.root / SETTINGS).exists())
        self.assertEqual(permission_seed.AUTHORED_RULES, ())

    def test_seeding_twice_changes_nothing(self):
        src = self._source({"allow": ["Bash(cargo test:*)"]})
        permission_seed.seed_claude(self.root, inherit_from=src)
        first = (self.root / SETTINGS).read_text(encoding="utf-8")
        second = permission_seed.seed_claude(self.root, inherit_from=src)
        self.assertEqual(second.added, [])
        self.assertEqual((self.root / SETTINGS).read_text(encoding="utf-8"), first)

    def test_never_drops_a_rule_the_user_wrote(self):
        path = self.root / SETTINGS
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(
            {"permissions": {"allow": ["Bash(cargo test:*)"]},
             "model": "opus"}), encoding="utf-8")
        permission_seed.seed_claude(
            self.root, inherit_from=self._source({"allow": ["Bash(npm test:*)"]}))
        settings = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("Bash(cargo test:*)", settings["permissions"]["allow"])
        self.assertIn("Bash(npm test:*)", settings["permissions"]["allow"])
        self.assertEqual(settings["model"], "opus", "unrelated settings were touched")

    def test_refuses_to_rewrite_a_file_it_cannot_parse(self):
        """Better a few prompts than shredding hand-written rules."""
        path = self.root / SETTINGS
        path.parent.mkdir(parents=True)
        path.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            permission_seed.seed_claude(
                self.root, inherit_from=self._source({"allow": ["Bash(ls *)"]}))
        self.assertEqual(path.read_text(encoding="utf-8"), "{ not json")

    def test_refuses_valid_json_that_is_not_a_settings_object(self):
        """Same data loss, one step further in: returning {} here would let the
        caller write a fresh object straight over a list the user meant to keep."""
        path = self.root / SETTINGS
        path.parent.mkdir(parents=True)
        path.write_text('["not", "settings"]', encoding="utf-8")
        with self.assertRaises(ValueError):
            permission_seed.seed_claude(
                self.root, inherit_from=self._source({"allow": ["Bash(ls *)"]}))
        self.assertEqual(path.read_text(encoding="utf-8"), '["not", "settings"]')

    def test_keeps_the_files_permissions(self):
        """mkstemp creates 0600 and os.replace carries it onto the target."""
        path = self.root / SETTINGS
        path.parent.mkdir(parents=True)
        path.write_text('{"permissions": {"allow": []}}', encoding="utf-8")
        path.chmod(0o644)
        permission_seed.seed_claude(
            self.root, inherit_from=self._source({"allow": ["Bash(ls *)"]}))
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)


class WithheldPrefixTest(unittest.TestCase):
    """A table, because the boundary rule broke twice with nothing to catch it.

    First it stripped every space and matched `Bash(ghost-cli …)` against
    `Bash(gh `. Then the fix left that one prefix with a trailing space, so it
    opted out of the new rule and let `Bash(gh:*)` through — the spelling the
    host actually writes.
    """

    WITHHELD = (
        "Bash(rm:*)", "Bash(rm -rf /tmp/x)", "Bash(rm)",
        "Bash(gh)", "Bash(gh:*)", "Bash(gh pr create:*)",
        "Bash(git push:*)", "Bash(git push origin main)",
        "Bash(glab:*)", "Bash(glab mr merge *)",
        "Bash(curl:*)", "Bash(ssh:*)",
    )
    ALLOWED = (
        "Bash(rmdir:*)", "Bash(ghost-cli status)", "Bash(github-release *)",
        "Bash(git pushd)", "Bash(git status:*)", "Bash(curlie *)",
        "Bash(sshfs *)", "Bash(cargo test:*)", "Write(//tmp/**)",
    )

    def test_withholds_every_destructive_and_outward_facing_spelling(self):
        for rule in self.WITHHELD:
            with self.subTest(rule=rule):
                self.assertTrue(permission_seed.is_withheld(rule))

    def test_leaves_lookalike_commands_alone(self):
        for rule in self.ALLOWED:
            with self.subTest(rule=rule):
                self.assertFalse(permission_seed.is_withheld(rule))


class InheritIntoWorktreeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.temp.name)
        self.main = base / "main"
        self.worktree = base / "wt"
        (self.main / ".claude").mkdir(parents=True)
        self.worktree.mkdir()
        (self.main / SETTINGS).write_text(json.dumps({"permissions": {"allow": [
            "Bash(cargo test:*)",
            "Write(//tmp/**)",
            "Bash(rm -rf /tmp/scratch)",
            "Bash(git push origin main)",
        ]}}), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_carries_the_approved_rules_across(self):
        permission_seed.seed_claude(self.worktree,
                                    inherit_from=self.main / SETTINGS)
        allow = read_allow(self.worktree)
        self.assertIn("Bash(cargo test:*)", allow)
        self.assertIn("Write(//tmp/**)", allow)

    def test_withholds_the_destructive_and_outward_facing_ones(self):
        """Convenience is not a reason to inherit a prompt worth keeping."""
        permission_seed.seed_claude(self.worktree,
                                    inherit_from=self.main / SETTINGS)
        allow = read_allow(self.worktree)
        self.assertNotIn("Bash(rm -rf /tmp/scratch)", allow)
        self.assertNotIn("Bash(git push origin main)", allow)

    def test_restrictions_travel_with_the_grants(self):
        """Copying only `allow` hands the worktree a WIDER permission set.

        Claude Code resolves `deny` over `allow`, so a project that pairs
        `allow: Bash(git *)` with `deny: Bash(git push *)` would end up
        auto-approving pushes in its own task worktree — a convenience feature
        quietly granting more than the thing it copies from.
        """
        (self.main / SETTINGS).write_text(json.dumps({"permissions": {
            "allow": ["Bash(git *)"],
            "deny": ["Bash(git push *)"],
            "ask": ["Bash(npm publish *)"],
        }}), encoding="utf-8")
        permission_seed.seed_claude(self.worktree,
                                    inherit_from=self.main / SETTINGS)
        settings = json.loads(
            (self.worktree / SETTINGS).read_text(encoding="utf-8"))["permissions"]
        self.assertIn("Bash(git *)", settings["allow"])
        self.assertIn("Bash(git push *)", settings["deny"])
        self.assertIn("Bash(npm publish *)", settings["ask"])


class HonestDegradeTest(unittest.TestCase):
    def test_unsupported_hosts_say_so_instead_of_claiming_success(self):
        for host in ("codex", "cursor", "antigravity", "gemini", "copilot"):
            with self.subTest(host=host):
                result = permission_seed.seed(host, "/tmp")
                self.assertFalse(result.supported)
                self.assertIn("nothing was seeded", result.reason)
                self.assertEqual(result.added, [])


class WorktreeIntegrationTest(unittest.TestCase):
    """The real path: `mode switch`/execute creates a worktree, seeding follows."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name) / "repo"
        self.repo.mkdir()
        for args in (
            ["init", "-q", "-b", "main"],
            ["config", "user.email", "t@example.com"],
            ["config", "user.name", "t"],
        ):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True)
        (self.repo / "README.md").write_text("x", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)

    def tearDown(self):
        self.temp.cleanup()

    def _status(self, worktree):
        """Untracked files as git really reports them, with the user out of it.

        `--porcelain` alone collapses a wholly-untracked directory to `?? .claude/`
        — so asserting on the filename passes whether or not the exclude works.
        And this machine's own `core.excludesFile` already hides the file, which
        would make the assertion pass a second time for a reason that has nothing
        to do with the code. `-uall` and an empty global excludes file remove both.
        """
        proc = subprocess.run(
            ["git", "-C", str(worktree), "-c", f"core.excludesFile={empty_excludes()}",
             "status", "--porcelain", "-uall"],
            capture_output=True, text=True, check=True,
        )
        return proc.stdout

    def _common_dir(self, worktree):
        proc = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, check=True,
        )
        path = pathlib.Path(proc.stdout.strip())
        return path if path.is_absolute() else (worktree / path).resolve()

    def _seed(self, worktree):
        """Seed with something to inherit — there is nothing else to write."""
        src = pathlib.Path(self.temp.name) / "source.json"
        src.write_text(json.dumps({"permissions": {"allow": ["Bash(ls *)"]}}),
                       encoding="utf-8")
        return permission_seed.seed_claude(worktree, inherit_from=src)

    def test_seeded_file_is_excluded_from_the_worktrees_git_status(self):
        """A permission file is host config, not project content.

        Inside a worktree the root *is* the repository, so the main checkout's
        `.worktrees/` ignore does not reach it — the seeded file would show up
        untracked and ride along on the next `git add -A`, carrying the user's
        inherited permission rules into a commit.

        Asserts the negative first. Written the other way round, this test passed
        while the exclusion was writing to a path git never reads.
        """
        wt = pathlib.Path(self.temp.name) / "wt"
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-q", str(wt), "-b", "task"],
            check=True,
        )
        self._seed(wt)
        self.assertIn(".claude/settings.local.json", self._status(wt),
                      "precondition: the seeded file must start out visible")

        permission_seed.exclude_locally(wt, self._common_dir(wt))
        self.assertNotIn("settings.local.json", self._status(wt))

    def test_the_worktrees_own_gitdir_is_the_wrong_place_to_write(self):
        """`info/` is a common-dir path, so a linked worktree's copy is never read.

        This is the trap the first implementation fell into: writing there looks
        like it works, excludes nothing, and an assertion on the post-state alone
        never notices.
        """
        wt = pathlib.Path(self.temp.name) / "wt3"
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-q", str(wt), "-b", "task3"],
            check=True,
        )
        self._seed(wt)
        pointer = (wt / ".git").read_text(encoding="utf-8").strip()
        linked = pathlib.Path(pointer.split(":", 1)[1].strip())
        self.assertNotEqual(linked.resolve(), self._common_dir(wt).resolve())

        permission_seed.exclude_locally(wt, linked)
        self.assertIn(".claude/settings.local.json", self._status(wt),
                      "the linked gitdir must not be treated as effective")

    def test_excluding_twice_does_not_duplicate_the_entry(self):
        wt = pathlib.Path(self.temp.name) / "wt2"
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-q", str(wt), "-b", "task2"],
            check=True,
        )
        common = self._common_dir(wt)
        self.assertTrue(permission_seed.exclude_locally(wt, common))
        self.assertFalse(permission_seed.exclude_locally(wt, common))


class WiringTest(unittest.TestCase):
    """The seam, not the helper.

    An earlier draft wired seeding to `record_install(scope="project")` — which
    the only supported host never reaches, because Claude Code installs globally
    through a marketplace. Every unit test passed while the feature could not
    execute. These tests drive the real entry points.
    """

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.temp.name) / "repo"
        self.repo.mkdir()
        for args in (
            ["init", "-q", "-b", "main"],
            ["config", "user.email", "t@example.com"],
            ["config", "user.name", "t"],
        ):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True)
        (self.repo / "README.md").write_text("x", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)
        # Set the variable production actually has. An earlier version injected
        # CLAUDE_PLUGIN_ROOT — absent from the agent's shell, so it manufactured a
        # precondition that made the test green while every real run reported
        # "unknown host". Inheriting the ambient environment instead over-corrected
        # the other way: the suite then only passed from inside Claude Code, on a
        # repo whose whole posture is six-host-agnostic.
        self.env = dict(os.environ)
        self.env["CLAUDECODE"] = "1"
        (self.repo / ".claude").mkdir()
        (self.repo / SETTINGS).write_text(json.dumps({"permissions": {
            "allow": ["Bash(cargo test:*)"],
            "deny": ["Bash(git push *)"],
        }}), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "scripts" / "task_state.py"),
             "--repo", str(self.repo), *args],
            capture_output=True, text=True, env=self.env,
        )

    def test_host_is_detected_from_the_variable_production_actually_has(self):
        """Measured, not assumed: `CLAUDE_PLUGIN_ROOT` is a hook-only variable.

        `printenv CLAUDE_PLUGIN_ROOT` fails in a live agent shell while
        `CLAUDECODE` and `CLAUDE_CODE_ENTRYPOINT` are both set. Keying on the
        absent one made the whole feature a no-op that reported success.
        """
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}, clear=True):
            self.assertEqual(permission_seed.detect_host(), "claude")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "cli"}, clear=True):
            self.assertEqual(permission_seed.detect_host(), "claude")

    def test_an_unknown_environment_degrades_instead_of_guessing(self):
        """No `.claude/` conjured into a project that has never seen Claude Code."""
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(permission_seed.detect_host(), "unknown")
            result = permission_seed.seed("unknown", self.repo)
            self.assertFalse(result.supported)
            self.assertIn("nothing was seeded", result.reason)

    def _worktree_for_task(self):
        self._cli("init")
        self._cli("config", "git", "set", "--account", "axon-seed-test")
        created = self._cli("create", "--title", "t", "--preset", "fast-track")
        self.assertEqual(created.returncode, 0, created.stderr)
        task_id = created.stdout.strip().splitlines()[-1]
        wt = self.repo / ".worktrees" / task_id
        state = json.loads(
            (self.repo / ".planning" / "state.json").read_text(encoding="utf-8"))
        task = next(t for t in state["tasks"] if t["id"] == task_id)
        branch = task.get("branch") or f"seed/{task_id}"
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-q",
             str(wt), "-b", branch],
            check=True,
        )
        return task_id, wt

    def test_worktree_seed_verb_has_the_effect_it_claims(self):
        """Asserts the EFFECT, not the artifact.

        The previous version checked only that a file appeared. Replacing
        `--git-common-dir` with `--git-dir` — restoring the bug in full — left it
        green.

        The `git status` assertion is the one with teeth: `report["excluded"]`
        is true for any successful write, including a write to the file git never
        reads, so it discriminates nothing on its own. It stays as a cheap check
        that the code path ran at all.
        """
        task_id, wt = self._worktree_for_task()
        proc = self._cli("worktree", "seed", task_id)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        report = json.loads(proc.stdout)
        self.assertTrue(report["supported"], report)
        self.assertTrue(report["excluded"], f"exclusion never applied: {report}")
        self.assertIn("Bash(cargo test:*)", read_allow(wt))

        status = subprocess.run(
            ["git", "-C", str(wt), "-c", f"core.excludesFile={empty_excludes()}",
             "status", "--porcelain", "-uall"],
            capture_output=True, text=True, check=True,
        )
        self.assertNotIn("settings.local.json", status.stdout)

    def test_seeding_works_when_repo_points_at_the_worktree(self):
        """The inheritance source comes from git's topology, not from `--repo`.

        The skill used to tell the agent to make the worktree its working
        directory and then call `--repo .`, so `repo` was routinely the worktree —
        whose settings file is precisely the one that does not exist yet. Reading
        it there seeded nothing and returned `supported: true` with an empty
        `added`, on the documented happy path.

        (An intermediate fix read the control root instead; that needed
        `.git/axon-control-root`, which no clone carries, and reproduced the same
        silent no-op one layer down. The source is now git's main checkout.)
        """
        task_id, wt = self._worktree_for_task()
        proc = subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "scripts" / "task_state.py"),
             "--repo", str(wt), "worktree", "seed", task_id],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["added"], f"seeded nothing: {report}")
        self.assertIn("Bash(cargo test:*)", read_allow(wt))

    def test_seeding_the_current_worktree_needs_no_task_id(self):
        """The seam the SessionStart hook uses: no task id, no agent cooperation.

        Delivering this as "run a command after `git worktree add`" would repeat
        the finding the digest work is built on — an instruction in a skill file
        is not a thing that reliably happens.
        """
        _, wt = self._worktree_for_task()
        proc = subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "scripts" / "task_state.py"),
             "--repo", str(wt), "worktree", "seed"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Bash(cargo test:*)", read_allow(wt))

    def test_seeding_works_without_the_axon_control_root_pointer(self):
        """A clone never carries `.git/axon-control-root` — only `init` writes it.

        Deciding "am I in a linked worktree" from that pointer made the whole
        feature a no-op on any repo that had not been initialised in place: exit
        0, `supported: true`, `added: []`, nothing done. The topology question is
        git's to answer, so removing the pointer must change nothing.
        """
        _, wt = self._worktree_for_task()
        pointer = self.repo / ".git" / "axon-control-root"
        if pointer.exists():
            pointer.unlink()
        proc = subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "scripts" / "task_state.py"),
             "--repo", str(wt), "worktree", "seed"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["added"], f"seeded nothing without the pointer: {report}")
        self.assertIn("Bash(cargo test:*)", read_allow(wt))

    def test_a_subdirectory_seeds_the_checkout_root_not_itself(self):
        """`$PWD` is whatever the session started in.

        Writing there leaves a stray copy of the user's permissions in a random
        directory — git-excluded, so it is never noticed, and frozen at today's
        rules so it tracks nothing afterwards.
        """
        _, wt = self._worktree_for_task()
        nested = wt / "plugins" / "deep"
        nested.mkdir(parents=True)
        proc = subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "scripts" / "task_state.py"),
             "--repo", str(nested), "worktree", "seed"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((wt / SETTINGS).exists(), "root was not seeded")
        self.assertFalse((nested / SETTINGS).exists(),
                         "a stray copy landed in the subdirectory")

    def test_refuses_to_seed_when_the_main_checkout_cannot_be_identified(self):
        """`common.parent` is an inference, and `--separate-git-dir` breaks it.

        Unverified, it imported the allow-list of whatever directory happened to
        sit next to the git dir — a permission *widening* in the one feature whose
        job is permission correctness, and invisible because the seeded file is
        git-excluded. Being unable to identify the source must mean seeding
        nothing, not seeding a guess.

        Note the layered defence, so nobody reads one refusal as proof of the
        other: a **submodule** is also refused, but by `gitio`'s `core.worktree`
        routing guard rejecting the `rev-parse` outright, not by this check. The
        topology gate would refuse it too (a submodule's own git dir equals its
        common dir, so `linked` is False), which is why the outcome is right
        either way.
        """
        base = pathlib.Path(self.temp.name)
        gitdirs = base / "gitdirs"
        gitdirs.mkdir()
        work = base / "sepwork"
        subprocess.run(
            ["git", "clone", "-q", f"--separate-git-dir={gitdirs / 'sep.git'}",
             str(self.repo), str(work)],
            check=True, capture_output=True,
        )
        # The decoy: rules belonging to nobody, sitting where the inference looks.
        (gitdirs / ".claude").mkdir()
        (gitdirs / SETTINGS).write_text(json.dumps({"permissions": {
            "allow": ["Bash(UNRELATED-DECOY *)"]}}), encoding="utf-8")

        wt = base / "sepwt"
        subprocess.run(
            ["git", "-C", str(work), "worktree", "add", "-q", str(wt), "-b", "sep"],
            check=True, capture_output=True,
        )
        proc = subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "scripts" / "task_state.py"),
             "--repo", str(wt), "worktree", "seed"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["added"], [], f"seeded a guess: {report}")
        self.assertIn("main checkout", report["reason"])
        self.assertFalse((wt / SETTINGS).exists())

    def test_a_separate_git_dir_inside_the_checkout_still_seeds(self):
        """The accepting side of the verification, pinned deliberately.

        Only the refusal had a test. A later tightening — say "the candidate must
        also answer `--show-toplevel`" — would turn this layout into a silent
        refusal and nothing would fail. The rule is "is this a checkout of THIS
        repository", not "does it look conventional".
        """
        base = pathlib.Path(self.temp.name)
        work = base / "insidework"
        subprocess.run(
            ["git", "clone", "-q", f"--separate-git-dir={work / 'gitstore'}",
             str(self.repo), str(work)],
            check=True, capture_output=True,
        )
        (work / ".claude").mkdir()
        (work / SETTINGS).write_text(json.dumps({"permissions": {
            "allow": ["Bash(realproject *)"]}}), encoding="utf-8")

        wt = base / "insidewt"
        subprocess.run(
            ["git", "-C", str(work), "worktree", "add", "-q", str(wt), "-b", "inside"],
            check=True, capture_output=True,
        )
        proc = subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "scripts" / "task_state.py"),
             "--repo", str(wt), "worktree", "seed"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Bash(realproject *)", read_allow(wt),
                      f"an ordinary layout was refused: {proc.stdout}")

    def test_seeding_the_main_checkout_is_a_no_op(self):
        """It already holds whatever the user approved; there is nothing to copy."""
        self._cli("init")
        proc = self._cli("worktree", "seed")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("not a linked worktree", proc.stdout)

    def test_worktree_seed_refuses_when_there_is_no_worktree(self):
        self._cli("init")
        self._cli("config", "git", "set", "--account", "axon-seed-test")
        created = self._cli("create", "--title", "t", "--preset", "fast-track")
        task_id = created.stdout.strip().splitlines()[-1]
        proc = self._cli("worktree", "seed", task_id)
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
