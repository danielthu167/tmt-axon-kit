"""Guard: the public snapshot publisher never leaks private history or internal files.

`scripts/publish_public.py` copies a clean `git archive` of the private repository into a
separate public remote, one "Release v<version>" commit per publish. Each test here builds
throwaway repositories in a temp dir and uses a local bare repository as the public remote.
"""

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
SCRIPT = TESTS_DIR.parents[0] / "scripts" / "publish_public.py"
AUTHOR = "Public Name <public@example.com>"
PRIVATE_SUBJECT = "private: internal work note"
LEAK = "host-Zq9-internal"
ATTRIBUTES = {
    ".planning": ".planning export-ignore",
    "docs/superpowers": "docs/superpowers export-ignore",
    ".gitattributes": ".gitattributes export-ignore",
}
DENY = ".planning/public-export-deny"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Private Dev", "GIT_AUTHOR_EMAIL": "private@internal.invalid",
    "GIT_COMMITTER_NAME": "Private Dev", "GIT_COMMITTER_EMAIL": "private@internal.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}


def load_script():
    spec = importlib.util.spec_from_file_location("publish_public", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(cwd, *args):
    result = subprocess.run(["git", *args], cwd=str(cwd), text=True, capture_output=True,
                            env={**os.environ, **GIT_ENV})
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout


class PublishPublicTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.src = self.root / "private"
        self.remote = self.root / "public.git"
        git(self.root, "init", "--quiet", "--bare", "-b", "main", str(self.remote))
        git(self.root, "init", "--quiet", "-b", "main", str(self.src))
        self.write("plugins/axon/.claude-plugin/plugin.json", json.dumps({"version": "1.2.3"}))
        self.write("README.md", "public readme\n")
        self.write(".planning/note.md", "internal state\n")
        self.write("docs/superpowers/plan.md", "internal plan\n")
        self.write(DENY, "# private patterns\n" + LEAK + "\n")
        self.write_attributes()
        self.commit(PRIVATE_SUBJECT)

    def write(self, rel, text):
        path = self.src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write_attributes(self, without=None):
        lines = [line for path, line in ATTRIBUTES.items() if path != without]
        self.write(".gitattributes", "\n".join(lines) + "\n")

    def commit(self, subject):
        git(self.src, "add", "-A", "-f")
        git(self.src, "commit", "--quiet", "-m", subject)

    def publish(self, *extra, remote=None, env=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.src), "--remote",
             str(remote or self.remote), "--author", AUTHOR, *extra],
            text=True, capture_output=True, env={**os.environ, **GIT_ENV, **(env or {})})

    def remote_log(self, fmt="%s"):
        refs = git(self.root, "ls-remote", str(self.remote))
        if "refs/heads/main" not in refs:
            return []
        return git(self.remote, "log", "main", f"--format={fmt}").splitlines()

    def remote_files(self):
        return git(self.remote, "ls-tree", "-r", "--name-only", "main").split()

    def assert_refused(self, result, *needles):
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertEqual(self.remote_log(), [], output)
        for needle in needles:
            self.assertIn(needle, output)
        return output

    def test_dry_run_pushes_nothing(self):
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Dry run", result.stdout)
        self.assertEqual(self.remote_log(), [])

    def test_yes_publishes_one_release_commit_without_private_history(self):
        result = self.publish("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.remote_log(), ["Release v1.2.3"])
        self.assertEqual(self.remote_log("%an <%ae>|%cn <%ce>"), [f"{AUTHOR}|{AUTHOR}"])
        self.assertNotIn(PRIVATE_SUBJECT, "\n".join(self.remote_log("%B")))

    def test_inherited_git_dir_never_publishes_the_private_history(self):
        git(self.src, "commit", "--quiet", "--allow-empty", "-m", "private: second commit")
        before = git(self.src, "rev-parse", "HEAD")
        result = self.publish("--yes", env={"GIT_DIR": str(self.src / ".git"),
                                            "GIT_WORK_TREE": str(self.src)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.remote_log(), ["Release v1.2.3"])
        self.assertEqual(git(self.src, "rev-parse", "HEAD"), before)

    def test_export_ignored_files_stay_private(self):
        self.assertEqual(self.publish("--yes").returncode, 0)
        files = self.remote_files()
        self.assertIn("README.md", files)
        self.assertIn("plugins/axon/.claude-plugin/plugin.json", files)
        for private in (".planning/note.md", "docs/superpowers/plan.md", ".gitattributes", DENY):
            self.assertNotIn(private, files)

    def test_each_internal_path_without_export_ignore_refuses(self):
        for path in ATTRIBUTES:
            with self.subTest(path=path):
                self.write_attributes(without=path)
                self.commit(f"expose {path}")
                self.assert_refused(self.publish("--yes"), path)

    def test_deny_pattern_hit_refuses_and_hides_the_match(self):
        self.write("docs/guide.md", "line one\nmeasured on " + LEAK.upper() + " today\n")
        self.commit("add guide")
        output = self.assert_refused(self.publish("--yes"), "docs/guide.md:2")
        self.assertNotIn(LEAK.lower(), output.lower())

    def test_deny_pattern_sees_names_symlinks_binary_and_utf16(self):
        cases = {
            "name": lambda: self.write(f"docs/{LEAK}-notes.md", "plain\n"),
            "name and content": lambda: self.write(f"docs/{LEAK}.md", f"about {LEAK}\n"),
            "folder with a secret file": lambda: self.write(f"d/{LEAK}/prod.pem", "x\n"),
            "folder and token": lambda: self.write(f"d/{LEAK}/t.txt", "ghp_" + "a" * 36 + "\n"),
            "binary utf8": lambda: (self.src / "blob8.bin").write_bytes(
                b"\0" + ("ghi chú " + LEAK).encode("utf-8")),
            "binary": lambda: (self.src / "blob.bin").write_bytes(
                b"\0\1\2" + LEAK.encode() + b"\0"),
            "utf16": lambda: (self.src / "wide.txt").write_bytes(
                ("note " + LEAK + "\n").encode("utf-16")),
        }
        if hasattr(os, "symlink") and sys.platform != "win32":
            cases["symlink"] = lambda: os.symlink(f"{LEAK}/internal", self.src / "link")
            cases["named symlink"] = lambda: os.symlink(f"{LEAK}/x", self.src / f"{LEAK}-link")
        for label, make in cases.items():
            with self.subTest(case=label):
                make()
                self.commit(f"add {label}")
                output = self.assert_refused(self.publish("--yes"))
                self.assertIn("hygiene", output)
                self.assertNotIn(LEAK.lower(), output.lower())
                git(self.src, "reset", "--quiet", "--hard", "HEAD~1")

    def test_missing_deny_file_refuses_unless_waived(self):
        self.assert_refused(self.publish("--yes", "--deny-file", ".planning/public-export-denny"),
                            "public-export-denny")
        self.write(DENY, "# nothing yet\n")
        self.assert_refused(self.publish("--yes"), "no pattern")
        waived = self.publish("--yes", "--no-deny-file")
        self.assertEqual(waived.returncode, 0, waived.stderr)
        self.assertEqual(self.remote_log(), ["Release v1.2.3"])

    def test_deny_file_is_read_from_disk_and_never_needs_tracking(self):
        git(self.src, "rm", "--quiet", "--cached", DENY)
        git(self.src, "commit", "--quiet", "-m", "stop tracking the deny file")
        self.write("docs/guide.md", "measured on " + LEAK + "\n")
        git(self.src, "add", "docs/guide.md")
        git(self.src, "commit", "--quiet", "-m", "add guide")
        self.assert_refused(self.publish("--yes"), "docs/guide.md:1")

    def test_a_deny_file_inside_the_export_is_refused(self):
        self.write("deny.txt", LEAK + "-other\n")
        self.commit("track a deny file in the tree")
        self.assert_refused(self.publish("--yes", "--deny-file", "deny.txt"), "deny.txt")

    def test_json_escaped_private_key_refuses(self):
        key = "-----BEGIN PRIVATE " + "KEY-----" + "\\n" + "A" * 60
        self.write("config/service.json", '{"private_key": "' + key + '"}\n')
        self.commit("add service account")
        self.assert_refused(self.publish("--yes", "--no-deny-file"), "config/service.json:1")

    def test_secret_names_match_any_case_and_folders(self):
        for rel in ("deploy/PROD.PEM", "deploy/.env/values.txt"):
            with self.subTest(path=rel):
                self.write(rel, "x=1\n")
                self.commit(f"add {rel}")
                self.assert_refused(self.publish("--yes"), "secret-like")
                git(self.src, "reset", "--quiet", "--hard", "HEAD~1")

    def test_maintainer_line_ending_config_does_not_change_published_bytes(self):
        (self.src / "crlf.txt").write_bytes(b"a\r\nb\r\n")
        self.commit("add crlf file")
        config = self.root / "gitconfig"
        config.write_text("[core]\n\tautocrlf = input\n", encoding="utf-8")
        result = self.publish("--yes", env={"GIT_CONFIG_GLOBAL": str(config)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.remote, "cat-file", "-s", "main:crlf.txt").strip(), "6")

    def test_maintainer_autocrlf_does_not_convert_the_export(self):
        config = self.root / "gitconfig"
        config.write_text("[core]\n\tautocrlf = true\n", encoding="utf-8")
        result = self.publish("--yes", env={"GIT_CONFIG_GLOBAL": str(config)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.remote, "cat-file", "-s", "main:README.md").strip(),
                         str(len("public readme\n")))

    def test_maintainer_global_attributes_do_not_shape_the_export(self):
        attributes = self.root / "global-attributes"
        attributes.write_text("README.md export-ignore\n", encoding="utf-8")
        config = self.root / "gitconfig"
        config.write_text(f"[core]\n\tattributesFile = {attributes}\n", encoding="utf-8")
        result = self.publish("--yes", env={"GIT_CONFIG_GLOBAL": str(config)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("README.md", self.remote_files())

    def test_case_only_rename_publishes(self):
        self.write("Docs.md", "docs\n")
        self.commit("add Docs")
        self.assertEqual(self.publish("--yes").returncode, 0)
        git(self.src, "mv", "Docs.md", "docs.md")
        self.commit("rename to lower case")
        result = self.publish("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        files = self.remote_files()
        self.assertIn("docs.md", files)
        self.assertNotIn("Docs.md", files)

    def test_private_name_spanning_components_is_hidden(self):
        module = load_script()
        patterns = [("a", __import__("re").compile(LEAK)),
                    ("b", __import__("re").compile("acme/roadmap"))]
        shown = module.display_path(f"{LEAK}/acme/roadmap/n.txt", patterns)
        self.assertNotIn("roadmap", shown)
        self.assertNotIn(LEAK, shown)
        self.assertEqual(module.display_path("docs/plain.md", patterns), "docs/plain.md")

    @unittest.skipIf(sys.platform == "win32", "shell filter")
    def test_maintainer_clean_filter_cannot_change_published_content(self):
        attributes = self.root / "global-attributes"
        attributes.write_text("README.md filter=stamp\n", encoding="utf-8")
        config = self.root / "gitconfig"
        config.write_text(f"[core]\n\tattributesFile = {attributes}\n"
                          '[filter "stamp"]\n\tclean = "sed s/public/' + LEAK + '/"\n',
                          encoding="utf-8")
        result = self.publish("--yes", env={"GIT_CONFIG_GLOBAL": str(config)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.remote, "show", "main:README.md"), "public readme\n")

    def test_tracked_file_under_an_ignore_rule_is_still_published(self):
        self.write(".gitignore", "kept.txt\n")
        self.write("kept.txt", "tracked on purpose\n")
        self.commit("add a tracked but ignored file")
        self.assertEqual(self.publish("--yes").returncode, 0)
        self.assertIn("kept.txt", self.remote_files())

    def test_token_shape_refuses_even_without_a_deny_file(self):
        self.write("notes.txt", "token " + "ghp_" + "a" * 36 + "\n")
        self.commit("add token")
        output = self.assert_refused(self.publish("--yes", "--no-deny-file"), "notes.txt:1")
        self.assertNotIn("ghp_", output)

    def test_each_secret_file_name_refuses(self):
        for name in (".env", ".env.local", "prod.pem", "site.key", "cert.p12", "cert.pfx",
                     "id_rsa", "id_ed25519", "id_ecdsa", ".npmrc", ".netrc", "credentials.json"):
            with self.subTest(name=name):
                self.write(f"deploy/{name}", "x=1\n")
                self.commit(f"add {name}")
                self.assert_refused(self.publish("--yes"), f"deploy/{name}")
                git(self.src, "reset", "--quiet", "--hard", "HEAD~1")

    def test_second_publish_adds_one_commit_and_no_change_adds_none(self):
        self.assertEqual(self.publish("--yes").returncode, 0)
        unchanged = self.publish("--yes")
        self.assertEqual(unchanged.returncode, 0, unchanged.stderr)
        self.assertEqual(len(self.remote_log()), 1)
        self.write("README.md", "public readme, second edition\n")
        self.write("plugins/axon/.claude-plugin/plugin.json", json.dumps({"version": "1.3.0"}))
        self.commit("private: second round")
        self.assertEqual(self.publish("--yes").returncode, 0)
        self.assertEqual(self.remote_log(), ["Release v1.3.0", "Release v1.2.3"])
        self.assertIn("second edition", git(self.remote, "show", "main:README.md"))

    def test_removed_file_disappears_from_the_public_tree(self):
        self.write("old.txt", "old\n")
        self.commit("add old")
        self.assertEqual(self.publish("--yes").returncode, 0)
        (self.src / "old.txt").unlink()
        self.commit("drop old")
        self.assertEqual(self.publish("--yes").returncode, 0)
        self.assertNotIn("old.txt", self.remote_files())

    def test_unported_public_commit_refuses_until_ported(self):
        self.assertEqual(self.publish("--yes").returncode, 0)
        clone = self.root / "contributor"
        git(self.root, "clone", "--quiet", str(self.remote), str(clone))
        (clone / "fix.txt").write_text("community fix\n", encoding="utf-8")
        git(clone, "add", "-A")
        git(clone, "commit", "--quiet", "-m", "Fix typo from a contributor")
        git(clone, "push", "--quiet", "origin", "HEAD:main")
        self.write("README.md", "public readme, third edition\n")
        self.commit("private: third round")
        refused = self.publish("--yes")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("Fix typo from a contributor", refused.stdout + refused.stderr)
        self.assertEqual(len(self.remote_log()), 2)
        self.assertEqual(self.publish("--yes", "--ported").returncode, 0)
        self.assertEqual(self.remote_log()[0], "Release v1.2.3")
        self.assertEqual(len(self.remote_log()), 3)

    def test_unreachable_remote_is_an_error_even_in_a_dry_run(self):
        result = self.publish(remote=self.root / "missing.git")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ls-remote", result.stderr)
        self.assertNotIn("Dry run", result.stdout)

    def test_remote_without_the_branch_is_refused_not_created(self):
        other = self.root / "other"
        git(self.root, "init", "--quiet", "-b", "other", str(other))
        git(other, "commit", "--quiet", "--allow-empty", "-m", "unrelated")
        git(other, "push", "--quiet", str(self.remote), "HEAD:refs/heads/other")
        self.assert_refused(self.publish("--yes"), "has no branch main")

    def test_stderr_noise_does_not_make_an_empty_remote_look_populated(self):
        result = self.publish(env={"GIT_TRACE": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Dry run", result.stdout)

    @unittest.skipIf(sys.platform == "win32", "shell hook")
    def test_maintainer_hooks_do_not_mark_the_public_commit(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        hook = hooks / "prepare-commit-msg"
        hook.write_text('#!/bin/sh\necho "Private-Trailer: internal" >> "$1"\n', encoding="utf-8")
        hook.chmod(0o755)
        config = self.root / "gitconfig"
        config.write_text(f"[core]\n\thooksPath = {hooks}\n", encoding="utf-8")
        result = self.publish("--yes", env={"GIT_CONFIG_GLOBAL": str(config)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual("\n".join(self.remote_log("%B")).strip(), "Release v1.2.3")

    def test_credentials_in_the_remote_url_are_never_printed(self):
        result = self.publish("--yes", remote="http://user:s3cr3tTok@127.0.0.1:9/x.git")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("s3cr3tTok", result.stdout + result.stderr)

    def test_push_names_the_url_and_carries_no_force(self):
        module = load_script()
        command = module.push_command(["git"], "URL", "main")
        self.assertEqual(command, ["git", "push", "URL", "HEAD:refs/heads/main"])
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertEqual(source.count('"push"'), 1, "one push, built by push_command")
        self.assertIn("run(push_command(git, args.remote, args.branch), work)", source)
        for flag in ("--force", "force-with-lease", '"+HEAD'):
            self.assertNotIn(flag, source)

    def test_banner_redacts_credentials(self):
        text = load_script().banner("main", "1.2.3", "https://user:s3cr3tTok@host/x.git", "main")
        self.assertNotIn("s3cr3tTok", text)
        self.assertIn("host/x.git", text)

    def test_author_must_carry_an_email(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.src), "--remote", str(self.remote),
             "--author", "Just A Name", "--yes"], text=True, capture_output=True,
            env={**os.environ, **GIT_ENV})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote_log(), [])


if __name__ == "__main__":
    unittest.main()
