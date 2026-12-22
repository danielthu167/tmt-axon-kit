"""Guard: the release packaging allowlist must ship every required manifest dir.

`scripts/build-release.sh` uses an explicit `INCLUDE_DIRS` allowlist (not a
copy-then-exclude flow), so a manifest directory that is not listed there is
silently dropped from the published bundle. `bundle_sync.DEFAULT_MANIFEST_DIRS`
declares the manifest roots the runtime *requires* to be present in a bundle
(`_validate_release_source` raises "missing AXON release root: <name>" otherwise).

If those two lists drift apart, a released bundle installs but fails at sync time.
That is exactly what happened after Copilot support (TASK-99) added
`.copilot-plugin` to the source and to `DEFAULT_MANIFEST_DIRS` without updating
`build-release.sh`: every release built afterwards shipped `.claude-plugin` and
`.codex-plugin` but not `.copilot-plugin`, so `copilot plugin install` failed with
`missing AXON release root: .copilot-plugin`.

These tests fail closed when the drift reappears (e.g. when a sixth platform is
added to `DEFAULT_MANIFEST_DIRS` but not to the packaging allowlist).
"""

import importlib.util
import pathlib
import re
import unittest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
PLUGIN_ROOT = TESTS_DIR.parents[0]
REPO_ROOT = TESTS_DIR.parents[2]
BUILD_RELEASE = REPO_ROOT / "scripts" / "build-release.sh"


def load_bundle_sync():
    path = PLUGIN_ROOT / "scripts" / "bundle_sync.py"
    spec = importlib.util.spec_from_file_location("bundle_sync", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_include_dirs(script_text: str) -> list[str]:
    """Extract the quoted entries of the INCLUDE_DIRS=( ... ) bash array."""
    match = re.search(r"INCLUDE_DIRS=\((.*?)\)", script_text, re.DOTALL)
    if match is None:
        raise AssertionError("INCLUDE_DIRS array not found in build-release.sh")
    return re.findall(r'"([^"]+)"', match.group(1))


class BuildReleaseManifestTests(unittest.TestCase):
    def test_build_release_script_exists(self):
        self.assertTrue(
            BUILD_RELEASE.is_file(),
            f"expected release packaging script at {BUILD_RELEASE}",
        )

    def test_include_dirs_cover_every_required_manifest_dir(self):
        include_dirs = set(parse_include_dirs(BUILD_RELEASE.read_text(encoding="utf-8")))
        required = load_bundle_sync().DEFAULT_MANIFEST_DIRS
        missing = [
            name
            for name in required
            if f"plugins/axon/{name}" not in include_dirs
        ]
        self.assertEqual(
            missing,
            [],
            "build-release.sh INCLUDE_DIRS is missing manifest dirs required by "
            f"bundle_sync.DEFAULT_MANIFEST_DIRS: {missing}. Add "
            f"\"plugins/axon/<name>\" for each so the release bundle ships it.",
        )

    def test_copilot_manifest_is_packaged(self):
        include_dirs = parse_include_dirs(BUILD_RELEASE.read_text(encoding="utf-8"))
        self.assertIn(
            "plugins/axon/.copilot-plugin",
            include_dirs,
            "Copilot CLI support (TASK-99) requires .copilot-plugin in the release "
            "bundle; without it `copilot plugin install` fails with "
            "'missing AXON release root: .copilot-plugin'.",
        )



if __name__ == "__main__":
    unittest.main()
