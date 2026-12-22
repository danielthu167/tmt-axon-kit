"""Tests for the ship.l3 refresh-installs effect: it must never block a ship."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest


EFFECT = pathlib.Path(__file__).resolve().parents[1] / "examples/effects/refresh-installs.py"


class RefreshInstallsEffectTests(unittest.TestCase):
    def setUp(self):
        # Isolate the registry to an empty temp common root so the effect's real refresh
        # subprocess finds no targets and does nothing (no CLI calls, no file copies).
        self.tmp = tempfile.mkdtemp()
        self.env = dict(os.environ, AXON_COMMON_HOME=str(pathlib.Path(self.tmp) / ".axon"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, stdin: str) -> dict:
        proc = subprocess.run(
            [sys.executable, str(EFFECT)],
            input=stdin,
            text=True,
            capture_output=True,
            env=self.env,
        )
        return json.loads(proc.stdout)

    def test_invalid_payload_warns_not_blocks(self):
        out = self._run("{not json")
        self.assertNotEqual(out["status"], "block")
        self.assertIn(out["status"], ("ok", "warn"))

    def test_empty_registry_returns_ok_without_blocking(self):
        out = self._run(json.dumps({"event": "ship.l3", "repoRoot": "."}))
        self.assertNotEqual(out["status"], "block")
        self.assertIn(out["status"], ("ok", "warn"))


if __name__ == "__main__":
    unittest.main()
