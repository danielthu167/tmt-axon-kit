"""Tests for the project-local ship.l3 effect .planning/effects/refresh-all-ai.py.

Regression coverage for the bug where this effect shelled out to refresh_all.py
directly, which only refreshes Cursor/Antigravity and merely prints (never runs)
the Claude/Codex CLI plugin refresh commands -- leaving those two hosts stale
after an automated L3 ship.
"""

import importlib.util
import io
import json
import pathlib
import subprocess
import sys
import unittest
from unittest import mock


ROOT = pathlib.Path(__file__).parents[3]
EFFECT_PATH = ROOT / ".planning" / "effects" / "refresh-all-ai.py"


def load_effect():
    spec = importlib.util.spec_from_file_location("refresh_all_ai_effect", EFFECT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless((ROOT / ".gitattributes").is_file(),
                     "public snapshot: the project-local effect is export-ignored")
class RefreshAllAiEffectTests(unittest.TestCase):
    def test_invokes_install_wizard_all_host_not_refresh_all_directly(self):
        effect = load_effect()
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = [str(part) for part in cmd]
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(effect.subprocess, "run", side_effect=fake_run):
            with mock.patch.object(sys, "stdin", io.StringIO(json.dumps({"event": "ship.l3"}))):
                with mock.patch.object(sys, "stdout", new_callable=io.StringIO) as out:
                    code = effect.main()

        self.assertEqual(code, 0)
        cmd = captured["cmd"]
        self.assertIn("install_wizard.py", " ".join(cmd))
        self.assertIn("--host", cmd)
        self.assertIn("all", cmd)
        self.assertNotIn("refresh_all.py", " ".join(cmd))
        result = json.loads(out.getvalue())
        self.assertEqual(result["status"], "ok")

    def test_warns_when_wizard_missing(self):
        effect = load_effect()
        with mock.patch.object(pathlib.Path, "exists", return_value=False):
            with mock.patch.object(sys, "stdin", io.StringIO(json.dumps({"event": "ship.l3"}))):
                with mock.patch.object(sys, "stdout", new_callable=io.StringIO) as out:
                    code = effect.main()
        self.assertEqual(code, 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result["status"], "warn")


if __name__ == "__main__":
    unittest.main()
