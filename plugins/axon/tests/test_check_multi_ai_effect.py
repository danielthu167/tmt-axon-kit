"""Tests for the check-multi-ai-support example effect's host coverage.

The effect is a standalone trusted script (run by subprocess by the policy engine)
and cannot import axon_state, so its DEFAULT_HOSTS list is duplicated. This test is
the guard that keeps that duplicate in sync with the canonical registry.
"""

import importlib.util
import pathlib
import sys
import unittest


ROOT = pathlib.Path(__file__).parents[1]
SCRIPTS = ROOT / "scripts"
EFFECT = ROOT / "examples" / "effects" / "check-multi-ai-support.py"
sys.path.insert(0, str(SCRIPTS))

from axon_state import core  # noqa: E402


def load_effect():
    spec = importlib.util.spec_from_file_location("check_multi_ai_support", EFFECT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


class CheckMultiAiEffectTests(unittest.TestCase):
    def test_default_hosts_cover_all_six(self):
        effect = load_effect()
        self.assertEqual(
            set(effect.DEFAULT_HOSTS),
            {"Claude", "Codex", "Cursor", "Antigravity", "Gemini", "Copilot"},
        )

    def test_default_hosts_match_core_labels(self):
        effect = load_effect()
        expected = {core.HOST_LABELS[h] for h in core.HOSTS}
        self.assertEqual(
            set(effect.DEFAULT_HOSTS),
            expected,
            "check-multi-ai-support DEFAULT_HOSTS drifted from core.HOST_LABELS",
        )


if __name__ == "__main__":
    unittest.main()
