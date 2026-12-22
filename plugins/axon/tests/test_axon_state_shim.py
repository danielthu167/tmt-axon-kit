import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SHIM = REPO_ROOT / "plugins" / "axon" / "scripts" / "axon-state.cmd"
BASH = shutil.which("bash")
DIRNAME = shutil.which("dirname")


@unittest.skipIf(os.name == "nt", "bash leg covered on Unix; cmd leg is verified on Windows")
class AxonStateShimTest(unittest.TestCase):
    def make_path(self, *, with_python: bool) -> pathlib.Path:
        sandbox = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, sandbox)
        if DIRNAME:
            os.symlink(DIRNAME, sandbox / "dirname")
        if with_python:
            os.symlink(sys.executable, sandbox / "python")
        return sandbox

    def test_resolves_python_when_python3_absent(self):
        sandbox = self.make_path(with_python=True)
        env = dict(os.environ, PATH=str(sandbox))

        proc = subprocess.run(
            [BASH, str(SHIM), "--help"],
            capture_output=True,
            text=True,
            env=env,
        )

        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_errors_when_no_interpreter(self):
        sandbox = self.make_path(with_python=False)
        env = dict(os.environ, PATH=str(sandbox))

        proc = subprocess.run(
            [BASH, str(SHIM), "--help"],
            capture_output=True,
            text=True,
            env=env,
        )

        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("python", proc.stderr.lower())


if __name__ == "__main__":
    unittest.main()
