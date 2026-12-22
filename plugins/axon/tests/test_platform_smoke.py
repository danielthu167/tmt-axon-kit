"""Tests for the optional local AI-host smoke diagnostics."""

import importlib.util
import pathlib
import sys
import unittest
from unittest import mock


SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def load_smoke():
    spec = importlib.util.spec_from_file_location("platform_smoke", SCRIPTS / "platform_smoke.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class PlatformSmokeTests(unittest.TestCase):
    def test_missing_binary_is_a_non_failing_skip(self):
        smoke = load_smoke()
        with mock.patch.object(smoke.shutil, "which", return_value=None):
            result = smoke.probe_host("gemini")
        self.assertEqual(result.status, "skip")
        self.assertEqual(result.host, "gemini")

    def test_available_binary_reports_pass_or_fail_without_network(self):
        smoke = load_smoke()
        completed = mock.Mock(returncode=0, stdout="Gemini CLI 1.0", stderr="")
        with mock.patch.object(smoke.shutil, "which", return_value="/bin/gemini"):
            with mock.patch.object(smoke.subprocess, "run", return_value=completed) as run:
                result = smoke.probe_host("gemini")
        self.assertEqual(result.status, "pass")
        run.assert_called_once_with(
            ["/bin/gemini", "--version"], capture_output=True, text=True, timeout=10, check=False
        )

    def test_unknown_host_is_rejected(self):
        smoke = load_smoke()
        with self.assertRaises(ValueError):
            smoke.probe_host("unknown")


if __name__ == "__main__":
    unittest.main()
