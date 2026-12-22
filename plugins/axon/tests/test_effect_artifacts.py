"""Durable artifact transport for ship effects (TASK-325).

Every test fails on the pre-TASK-325 engine: `check_policy_rules` had no
`task_id`, effects got no `artifactRoot`, and an `artifacts` result field was
ignored, so declared output vanished with the worktree.
"""
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import init_temp_repo, task_state

RULE = {"id": "pkg", "when": "ship", "mode": "auto", "effect": "t-art", "reason": "pkg"}


class EffectArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = init_temp_repo(self.temp.name, "repo")
        self.wt = pathlib.Path(self.temp.name) / "wt"
        self.git("worktree", "add", "-b", "task-branch", str(self.wt))
        self.seen = {}

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args],
                              check=True, capture_output=True, text=True)

    def run_effect(self, effect):
        def wrapped(ctx):
            self.seen = dict(ctx)
            return effect(ctx)
        with mock.patch.dict(task_state.BUILTIN_EFFECTS, {"t-art": wrapped}):
            return task_state.check_policy_rules(
                self.repo, [RULE], "ship", effect_repo=self.wt, task_id="TASK-9")

    def root(self):
        return self.repo.resolve() / ".planning" / "artifacts" / "TASK-9"

    def test_payload_exposes_control_artifact_root_apart_from_checkout(self):
        self.run_effect(lambda ctx: {"status": "ok"})
        self.assertEqual(self.seen["artifactRoot"], str(self.root()))
        self.assertEqual(self.seen["repoRoot"], str(self.wt.resolve()))

    def test_declared_ignored_output_survives_worktree_removal(self):
        def effect(ctx):
            out = pathlib.Path(ctx["repoRoot"]) / "dist" / "pkg.bin"
            out.parent.mkdir()
            out.write_bytes(b"\x00bytes\xff")
            return {"status": "ok", "artifacts": ["dist/pkg.bin"]}
        report = self.run_effect(effect)
        self.assertEqual(report["status"], "ok")
        entry = report["results"][0]["artifactManifest"][0]
        self.assertEqual(entry["path"], "dist/pkg.bin")
        self.git("worktree", "remove", "--force", str(self.wt))
        self.assertEqual((self.root() / "dist" / "pkg.bin").read_bytes(), b"\x00bytes\xff")

    def test_direct_durable_output_is_accepted(self):
        def effect(ctx):
            out = pathlib.Path(ctx["artifactRoot"]) / "direct.bin"
            out.parent.mkdir(parents=True)
            out.write_bytes(b"direct")
            return {"status": "ok", "artifacts": [str(out)]}
        report = self.run_effect(effect)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["results"][0]["artifactManifest"][0]["path"], "direct.bin")

    def test_repeat_identical_is_idempotent_and_conflict_never_overwrites(self):
        def make(data):
            def effect(ctx):
                (pathlib.Path(ctx["repoRoot"]) / "a.bin").write_bytes(data)
                return {"status": "ok", "artifacts": ["a.bin"]}
            return effect
        self.assertEqual(self.run_effect(make(b"one"))["status"], "ok")
        self.assertEqual(self.run_effect(make(b"one"))["status"], "ok")
        report = self.run_effect(make(b"two"))
        self.assertEqual(report["status"], "block")
        self.assertTrue(report["results"][0]["retryable"])
        self.assertEqual((self.root() / "a.bin").read_bytes(), b"one")
        self.assertEqual((self.wt / "a.bin").read_bytes(), b"two")

    def test_missing_unsafe_and_symlink_paths_fail_closed(self):
        outside = pathlib.Path(self.temp.name) / "secret.txt"
        outside.write_text("secret")
        (self.wt / "link.txt").symlink_to(outside)
        for declared in ("nope.bin", "../secret.txt", "link.txt", str(outside)):
            with self.subTest(declared=declared):
                report = self.run_effect(
                    lambda ctx, d=declared: {"status": "ok", "artifacts": [d]})
                self.assertEqual(report["status"], "block")
                self.assertEqual(report["results"][0]["code"], "artifact-preservation-failed")
                self.assertTrue(outside.exists())
        self.assertFalse((self.root() / "secret.txt").exists())

    def test_effect_without_artifacts_is_unchanged(self):
        report = self.run_effect(lambda ctx: {"status": "ok", "message": "m"})
        self.assertEqual(report["status"], "ok")
        self.assertNotIn("artifactManifest", report["results"][0])
        self.assertFalse(self.root().exists())


if __name__ == "__main__":
    unittest.main()
