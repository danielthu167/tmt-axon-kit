"""TASK-427: every file AXON tells a host or agent to exec directly ships executable.

Reads hooks.json, prose and the git index only; never runs an AXON script.
"""
import json
import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
POLYGLOT = ": << 'CMDBLOCK'"
FIXED = ("scripts/axon-state.cmd", "hooks/run-hook.cmd", "hooks/cursor-before-shell",
         "scripts/install-axon.sh")
# A prose line that starts with the AXON root runs that path bare.
PROSE_EXEC = re.compile(r"^\s*(?:\$ )?<literal-axon-root>/([\w./-]+)")
HOOK_CMD = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]+)\"?(?:\s+([\w-]+))?")


def direct_exec_paths(root: pathlib.Path) -> set[str]:
    paths = set(FIXED)
    hooks = json.loads((root / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    for text in re.findall(r'"command":\s*"((?:[^"\\]|\\.)*)"', json.dumps(hooks)):
        for path, arg in HOOK_CMD.findall(text.replace('\\"', '"')):
            paths.add(path)
            if path == "hooks/run-hook.cmd" and arg:
                paths.add(f"hooks/{arg}")
    docs = [*root.glob("commands/*.md"), *root.glob("skills/**/*.md")]
    for doc in docs:
        for line in doc.read_text(encoding="utf-8").splitlines():
            match = PROSE_EXEC.match(line)
            if match:
                paths.add(match.group(1).rstrip("."))
    return paths


def offenders(index_lines: dict[str, str], bodies: dict[str, str]) -> list[str]:
    """`index_lines`: repo path -> `git ls-files -s` line; `bodies`: path -> first line."""
    bad = []
    for path in sorted(bodies):
        line = index_lines.get(path, "")
        if not line:
            bad.append(f"{path}: not tracked")
            continue
        if not line.startswith("100755 "):
            bad.append(f"{path}: mode {line.split()[0]}")
        first = bodies[path]
        if not (first.startswith("#!") or first == POLYGLOT):
            bad.append(f"{path}: no shebang")
    return bad


class ExecBitsContract(unittest.TestCase):
    def test_direct_exec_files_are_executable(self):
        probe = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--is-inside-work-tree"],
                               capture_output=True, text=True)
        if probe.returncode != 0:
            self.skipTest("not inside a git checkout")
        rels = sorted(direct_exec_paths(ROOT))
        repo_paths = [f"plugins/axon/{rel}" for rel in rels]
        listed = subprocess.run(["git", "-C", str(REPO), "ls-files", "-s", "--", *repo_paths],
                                capture_output=True, text=True, check=True).stdout
        index = {line.split("\t", 1)[1]: line for line in listed.splitlines()}
        bodies = {}
        for repo_path in repo_paths:
            target = REPO / repo_path
            bodies[repo_path] = (target.read_text(encoding="utf-8").splitlines() or [""])[0] \
                if target.is_file() else ""
        self.assertIn("plugins/axon/hooks/session-start", bodies)
        self.assertEqual(offenders(index, bodies), [])

    def test_checker_reports_mode_and_missing_shebang(self):
        path = "plugins/axon/scripts/axon-state.cmd"
        index = {path: f"100644 0123abcd 0\t{path}"}
        self.assertEqual(offenders(index, {path: "echo hi"}),
                         [f"{path}: mode 100644", f"{path}: no shebang"])
        self.assertEqual(offenders({path: f"100755 0123abcd 0\t{path}"}, {path: POLYGLOT}), [])


if __name__ == "__main__":
    unittest.main()
