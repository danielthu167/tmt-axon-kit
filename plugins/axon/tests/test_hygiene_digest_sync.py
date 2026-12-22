"""The command-hygiene digest must be identical everywhere it is embedded.

A subagent is dispatched with its own definition and prompt; it never sees the
session-start hook's output. Those surfaces used to carry a *pointer* to
``skills/task-state/SKILL.md``, and a pointer is not a rule — the reviewer agent
went on to write brace-laden heredocs and `cp -R`, each costing a prompt.

Embedding the rules fixes that and creates a second problem: nine copies drift.
These tests are the guard. They fail loudly with the command that repairs them.
"""

import pathlib
import subprocess
import sys
import unittest

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from axon_state.hygiene_digest import (  # noqa: E402
    digest_text,
    embedded_block,
)
from sync_hygiene_digest import surfaces  # noqa: E402

SYNC = PLUGIN_ROOT / "scripts" / "sync_hygiene_digest.py"


class HygieneDigestSyncTest(unittest.TestCase):
    def test_every_dispatch_surface_carries_the_digest(self):
        """Discovered by glob, not by a hand-kept list.

        TASK-128 shipped with three hand-maintained registries and a verb missing
        from one of them. A new agent or prompt added without the rules must fail
        here rather than quietly dispatch a subagent that has never seen them.
        """
        expected = digest_text()
        found = surfaces(PLUGIN_ROOT)
        self.assertGreaterEqual(len(found), 9, "surface discovery found too few files")
        for path in found:
            with self.subTest(surface=path.name):
                block = embedded_block(path.read_text(encoding="utf-8"))
                self.assertIsNotNone(
                    block,
                    f"{path.relative_to(PLUGIN_ROOT)} has no digest block; "
                    f"run: python3 plugins/axon/scripts/sync_hygiene_digest.py",
                )
                self.assertEqual(
                    block, expected,
                    f"{path.relative_to(PLUGIN_ROOT)} drifted from the digest; "
                    f"run: python3 plugins/axon/scripts/sync_hygiene_digest.py",
                )

    def test_sync_check_mode_agrees_with_the_tree(self):
        """The repair command and the guard must not disagree about 'in sync'."""
        proc = subprocess.run(
            [sys.executable, str(SYNC), "--check"],
            capture_output=True, text=True, cwd=str(PLUGIN_ROOT.parents[1]),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_digest_states_every_rule_it_claims(self):
        """Guards against a digest trimmed for size until it says nothing."""
        text = digest_text()
        for needle in (
            "One bare command per tool call",
            "braces-with-quotes",
            "No inline multi-line interpreter code",
            "file-read capability",
            "own flag",
            "bare name",
        ):
            with self.subTest(rule=needle):
                self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
