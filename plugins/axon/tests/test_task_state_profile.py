import contextlib
import datetime as dt
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (
    _AXON_HOME,
    BLOCK_EFFECT,
    BUMP_EFFECT,
    NOOP_BUMP_EFFECT,
    SCRIPT,
    make_shippable,
    task_state,
)


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self._prev = os.environ.get("AXON_KIT_HOME")
        os.environ["AXON_KIT_HOME"] = self.temp.name

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("AXON_KIT_HOME", None)
        else:
            os.environ["AXON_KIT_HOME"] = self._prev
        self.temp.cleanup()

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            args = task_state.parser().parse_args(["--repo", ".", *argv])
            args.func(args)
        return out.getvalue().strip()

    def test_missing_profile_is_empty(self):
        self.assertEqual(self.cli("profile", "get"), "{}")
        self.assertEqual(self.cli("profile", "get", "--field", "name"), "")

    def test_set_then_get_persists_across_processes(self):
        self.cli("profile", "set", "--name", "Minh", "--language", "vi")
        self.assertEqual(self.cli("profile", "get", "--field", "name"), "Minh")
        data = json.loads(self.cli("profile", "get"))
        self.assertEqual(data["language"], "vi")
        self.assertEqual(data["schemaVersion"], 1)
        path = pathlib.Path(self.temp.name) / "profile.json"
        self.assertTrue(path.exists())
        if os.name == "posix":
            self.assertEqual(oct(path.stat().st_mode)[-3:], "600")
