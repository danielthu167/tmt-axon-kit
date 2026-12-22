"""API credential readiness without paid calls."""
import os
import sys
import pathlib
import unittest
import urllib.error
import hashlib
import json
import subprocess
import tempfile
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))


class ApiRunner(unittest.TestCase):
    def setUp(self):
        import cloud_api
        self.api = cloud_api
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name) / "repo"
        self.root.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        (self.root / "a.py").write_text("original\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.brief = pathlib.Path(self.temp.name) / "brief.md"
        self.brief.write_text(f"Base: {self.head}\nRound: abcdef123456\n\n## Return\nold session instructions")
        self.verify = pathlib.Path(self.temp.name) / "verify.txt"
        self.verify.write_text("python3 --version\n")
        self.gate = {"mode": "only", "backend": "api", "apikey": "env:TEST_API_KEY",
                     "model": "sonnet", "effort": "high",
                     "route": {"action": "cloud"}}
        self.calls = []
        self.change = None
        self.report = "ROUND: abcdef123456"
        self.patch_env = mock.patch.dict(os.environ, {"TEST_API_KEY": "private-test-value",
                                                      "ANTHROPIC_AUTH_TOKEN": "oauth-secret",
                                                      "AWS_SECRET_ACCESS_KEY": "inherited-secret"})
        self.patch_env.start()
        self.addCleanup(self.patch_env.stop)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], text=True)

    def worker(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.change:
            self.change(pathlib.Path(kwargs["cwd"]))
        return subprocess.CompletedProcess(args, 0, json.dumps({"type": "result", "is_error": False,
                                                              "result": self.report, "session_id": "fake"}), "")

    def run_api(self, **kwargs):
        with mock.patch("task_state._cloud_gate", return_value=self.gate) as gate, \
                mock.patch("shutil.which", return_value="/fake/claude"):
            result = self.api.run_api(self.root, "codex", self.brief, self.verify,
                                      kwargs.pop("kind", "explore"), worker=self.worker, **kwargs)
        gate.assert_called_once_with(self.root.resolve(), "codex")
        return result

    def test_a_writer_left_behind_by_verification_does_not_fail_a_finished_run(self):
        # TASK-566: tests spawned a background child that kept writing into the run's TMPDIR while the runner
        # removed it: "OSError: errno 66 Directory not empty" threw away a finished, verified run
        (self.root / "spawn.py").write_text(
            "import os, subprocess, sys\n"
            "code = ('import os, time\\n'\n"
            "        'd = os.path.join(os.environ[\"TMPDIR\"], \"busy\")\\n'\n"
            "        'end = time.time() + 4\\n'\n"
            "        'i = 0\\n'\n"
            "        'while time.time() < end:\\n'\n"
            "        '    os.makedirs(d, exist_ok=True)\\n'\n"
            "        '    open(os.path.join(d, str(i)), \"w\").close()\\n'\n"
            "        '    i += 1\\n')\n"
            "subprocess.Popen([sys.executable, '-c', code], start_new_session=True,\n"
            "                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n")
        self.git("add", "spawn.py")
        self.verify.write_text("python3 spawn.py\n")
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertEqual(code, 0, result)
        self.assertEqual((self.root / "a.py").read_text(), "worker\n")

    def test_git_calls_get_minutes_for_a_large_repo(self):
        # TASK-564: a fixed 60 s stopped the snapshot of a 1.9 GiB repo ("TimeoutExpired: git exceeded 60s")
        seen = []
        real = subprocess.run

        def spy(args, **kwargs):
            if args and args[0] == "git":
                seen.append(kwargs.get("timeout"))
            return real(args, **kwargs)
        with mock.patch.object(self.api.subprocess, "run", side_effect=spy):
            self.api._git(self.root, ["rev-parse", "HEAD"], dict(os.environ))
            with mock.patch.dict(os.environ, {"AXON_API_GIT_TIMEOUT": "1500"}):
                self.api._git(self.root, ["rev-parse", "HEAD"], dict(os.environ))
            for bad in ("5", "abc"):
                with mock.patch.dict(os.environ, {"AXON_API_GIT_TIMEOUT": bad}):
                    self.api._git(self.root, ["rev-parse", "HEAD"], dict(os.environ))
        self.assertEqual(seen, [900, 1500, 60, 900])

    def test_failures_name_their_cause_without_message_text(self):
        def slow(args, **kwargs):
            raise subprocess.TimeoutExpired(["/fake/claude", "--safe-mode", "secret-arg"], 1800,
                                            output="private-test-value")
        self.worker = slow
        code, result = self.run_api()
        self.assertEqual(result["failedCheck"], "worker", result)
        self.assertIn("TimeoutExpired: claude exceeded 1800s", result["detail"])
        self.assertNotIn("private-test-value", result["detail"])
        self.assertNotIn("/fake", result["detail"])

        def garbled(args, **kwargs):
            raise UnicodeDecodeError("utf-8", b"\xff private-test-value", 0, 1, "invalid start byte")
        self.worker = garbled
        code, result = self.run_api()
        self.assertEqual((code, result["failedCheck"]), (2, "runtime"), result)
        self.assertIn("UnicodeDecodeError: output or file is not valid UTF-8", result["detail"])
        self.assertNotIn("private-test-value", result["detail"])

    def test_write_applies_generated_patch_including_binary_and_new_files_preserving_index(self):
        (self.root / "a.py").write_text("staged\n")
        self.git("add", "a.py")
        (self.root / "a.py").write_text("dirty\n")
        index = self.git("diff", "--cached")
        def change(tree):
            self.assertEqual((tree / "a.py").read_text(), "dirty\n")
            (tree / "a.py").write_text("worker\n")
            (tree / "new.bin").write_bytes(b"\x00binary\xff")
        self.change = change
        code, result = self.run_api(kind="write", scope=["a.py", "new.bin"])
        self.assertEqual(code, 0, result)
        self.assertEqual((self.root / "a.py").read_text(), "worker\n")
        self.assertEqual((self.root / "new.bin").read_bytes(), b"\x00binary\xff")
        self.assertEqual(self.git("diff", "--cached"), index)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.head)
        self.assertIn("api-claimed", result["evidenceChecks"])
        self.assertFalse(pathlib.Path(self.calls[0][1]["cwd"]).exists())

    def test_strict_cli_environment_prompt_and_keyless_verification(self):
        (self.root / "keyless.py").write_text('import os\nassert not any(k.startswith("ANTHROPIC") for k in os.environ)\n')
        self.git("add", "keyless.py")
        self.verify.write_text("python3 keyless.py\n")
        code, result = self.run_api()
        self.assertEqual(code, 0, result)
        args, kw = self.calls[0]
        for flag in ("--safe-mode", "--restricted", "--strict-mcp-config", "--no-session-persistence",
                     "--disable-slash-commands", "--no-chrome"):
            self.assertIn(flag, args)
        self.assertNotIn("--bare", args)
        self.assertNotIn("--dangerously-skip-permissions", args)
        self.assertEqual(kw["env"]["ANTHROPIC_API_KEY"], "private-test-value")
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", kw["env"])
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", kw["env"])
        self.assertIsNone(kw["timeout"])
        self.assertIn("Do not emit RESULT", kw["input"])
        self.assertNotIn("old session instructions", kw["input"])
        self.assertEqual(result["results"][0]["exit"], 0)

    def test_web_tools_only_on_explore_runs(self):
        for kind, extra, expected in (("explore", {}, True),
                                      ("write", {"scope": ["a.py"]}, False)):
            with self.subTest(kind=kind):
                self.calls.clear()
                code, result = self.run_api(kind=kind, **extra)
                self.assertEqual(code, 0, result)
                args = self.calls[0][0]
                tools = args[args.index("--tools") + 1].split(",")
                allowed = args[args.index("--allowedTools") + 1:]
                for tool in ("WebSearch", "WebFetch"):
                    self.assertEqual(tool in tools, expected)
                    self.assertEqual(tool in allowed, expected)
                for tool in ("Read", "Glob", "Grep"):
                    self.assertIn(tool, tools)
                    self.assertIn(tool, allowed)
                self.assertIn("--safe-mode", args)
                self.assertNotIn("--bare", args)
                prompt = self.calls[0][1]["input"]
                self.assertEqual("You may use WebSearch and WebFetch" in prompt, expected)
                self.assertEqual("Do not access network" in prompt, not expected)
                self.assertIn("Do not access original checkout paths" if expected
                              else "Do not access network or original checkout paths", prompt)

    def test_selected_allowlisted_source_and_duplicate_values_never_reach_git_or_verify(self):
        (self.root / "keyless.py").write_text(
            'import os\nassert "LANG" not in os.environ\nassert "LC_ALL" not in os.environ\n'
            'assert "TEST_API_KEY" not in os.environ\n'
            'assert not any(k.startswith("ANTHROPIC") for k in os.environ)\n')
        self.git("add", "keyless.py")
        self.verify.write_text("python3 keyless.py\n")
        original_run = subprocess.run
        original_worker = self.worker
        for source in ("LANG", "TEST_API_KEY"):
            with self.subTest(source=source):
                self.gate["apikey"] = "env:" + source
                seen = []
                def execute(args, **kwargs):
                    env = kwargs["env"]
                    self.assertNotIn("LANG", env)
                    self.assertNotIn("LC_ALL", env)
                    self.assertNotIn(source, env)
                    self.assertNotIn("private-test-value", env.values())
                    seen.append(args[0])
                    return original_run(args, **kwargs)
                def worker(args, **kwargs):
                    env = kwargs["env"]
                    self.assertNotIn("LANG", env)
                    self.assertNotIn("LC_ALL", env)
                    self.assertNotIn(source, env)
                    self.assertEqual(env["ANTHROPIC_API_KEY"], "private-test-value")
                    self.assertEqual(list(env.values()).count("private-test-value"), 1)
                    return original_worker(args, **kwargs)
                with mock.patch.dict(os.environ, {"LANG": "private-test-value", "LC_ALL": "private-test-value"}), \
                        mock.patch.object(self.api.subprocess, "run", side_effect=execute), \
                        mock.patch.object(self, "worker", side_effect=worker):
                    code, result = self.run_api()
                self.assertEqual(code, 0, result)
                self.assertIn("git", seen)
                self.assertIn("python3", seen)

    def test_snapshot_excludes_sensitive_files_and_historical_objects(self):
        for name in (".env", ".aws/credentials", ".planning/spec.md", ".codex/config.toml"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("historical-secret-value")
        (self.root / ".env.example").write_text("EXAMPLE=replace-me\n")
        self.git("add", ".")
        self.git("commit", "-qm", "sensitive")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.brief.write_text(f"Base: {self.head}\nRound: abcdef123456\n")
        def inspect(tree):
            for name in (".env", ".aws", ".planning", ".codex"):
                self.assertFalse((tree / name).exists())
            self.assertTrue((tree / ".env.example").exists())
            objects = subprocess.check_output(["git", "-C", str(tree), "rev-list", "--objects", "--all"])
            self.assertNotIn(b".env\n", objects)
            self.assertFalse((tree / ".git/objects/info/alternates").exists())
            self.assertNotIn(b"historical-secret-value", b"".join(
                subprocess.check_output(["git", "-C", str(tree), "cat-file", "-p", line.split()[0].decode()])
                for line in objects.splitlines()))
        self.change = inspect
        self.assertEqual(self.run_api()[0], 0)

    def test_readonly_rejects_edits_new_files_and_commits(self):
        for action in (lambda p: (p / "a.py").write_text("edit"),
                       lambda p: (p / "new.py").write_text("new"),
                       lambda p: subprocess.check_call(["git", "-C", str(p), "-c", "user.name=T", "-c",
                                                        "user.email=t@x", "commit", "--allow-empty", "-qm", "x"])):
            self.change = action
            code, result = self.run_api()
            self.assertEqual(code, 2, result)
            self.assertEqual(result["failedCheck"], "readonly")

    def test_refuses_untracked_and_symlink_source(self):
        (self.root / "new.py").write_text("untracked")
        code, result = self.run_api()
        self.assertEqual(code, 2)
        self.assertIn("git add", result["detail"])
        self.assertFalse(self.calls)
        self.git("add", "new.py")
        (self.root / "link").symlink_to(self.brief)
        self.git("add", "link")
        self.assertEqual(self.run_api()[1]["failedCheck"], "snapshot")

    def test_write_refuses_scope_secret_and_stale_caller_without_apply(self):
        actions = [(lambda p: (p / "outside.py").write_text("outside"), "scope"),
                   (lambda p: (p / ".env").write_text("KEY=value"), "sensitive"),
                   (lambda p: (p / "a.py").write_text("private-test-value"), "secret"),
                   (lambda p: (self.root / "a.py").write_text("concurrent"), "stale")]
        for action, check in actions:
            (self.root / "a.py").write_text("original\n")
            self.change = action
            code, result = self.run_api(kind="write", scope=["a.py"])
            self.assertEqual(code, 2, result)
            self.assertEqual(result["failedCheck"], check)
            self.assertNotIn("private-test-value", str(result))

    def test_all_purposes_use_existing_semantic_validation(self):
        docs = {"spec-check": "# Goal\nX\n# Requirements\nX\n# Out of scope\nX\n# Success criteria\nX\n",
                "plan-author": "# Steps\nX\n# Files\na.py\n# Verification\nX\n"}
        for purpose in (None, "research", "spec-check", "plan-author", "plan-review", "review", "verify"):
            with self.subTest(purpose=purpose):
                if purpose in docs:
                    word = "SPEC" if purpose == "spec-check" else "PLAN"
                    doc = docs[purpose]
                    self.report = f"{word}-BEGIN\n{doc}{word}-END\nDOC-SHA256: {hashlib.sha256(doc.encode()).hexdigest()}\n"
                    if purpose == "spec-check":
                        self.report += "QUESTIONS: 0\n"
                elif purpose == "plan-review":
                    self.report = "VERDICT: PASS\nCRITICAL: 0\n"
                elif purpose == "review":
                    self.report = f"VERDICT: PASS\nREVIEWED-HEAD: {self.head}\n```findings-json\n[]\n```\n"
                elif purpose == "verify":
                    self.report = f"REVIEWED-HEAD: {self.head}\n"
                else:
                    self.report = "Findings\n"
                self.report += "ROUND: abcdef123456"
                code, result = self.run_api(purpose=purpose, head=self.head if purpose in ("review", "verify") else None)
                self.assertEqual(code, 0, result)
                self.assertIn("report", result)

    def test_worker_failure_malformed_secret_and_fabricated_results_are_sanitized(self):
        for report in ("private-test-value", "RESULT: python3 --version | exit=0 | tests=5 | pass\nROUND: abcdef123456",
                       "ROUND: wrong", "ROUND: abcdef123456\nROUND: abcdef123456"):
            self.report = report
            code, result = self.run_api()
            self.assertEqual(code, 2, result)
            self.assertNotIn("private-test-value", str(result))
        for response in (subprocess.CompletedProcess([], 1, "", "private-test-value"),
                         subprocess.CompletedProcess([], 0, "{invalid", "")):
            with mock.patch.object(self, "worker", return_value=response):
                self.assertEqual(self.run_api()[0], 2)
        with mock.patch.object(self, "worker", side_effect=subprocess.TimeoutExpired([], 60, stderr="private-test-value")):
            self.assertEqual(self.run_api()[1]["failedCheck"], "worker")

    def test_a_failed_worker_says_why_without_secrets(self):
        failed = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True})
        with mock.patch.object(self, "worker",
                               return_value=subprocess.CompletedProcess([], 1, failed, "")):
            detail = self.run_api()[1]["detail"]
        self.assertIn("error_max_turns", detail)
        with mock.patch.object(self, "worker", return_value=subprocess.CompletedProcess(
                [], 1, "", "boom\nError: model not found")):
            self.assertIn("model not found", self.run_api()[1]["detail"])
        with mock.patch.object(self, "worker", return_value=subprocess.CompletedProcess(
                [], 1, "", "key private-test-value rejected")):
            self.assertNotIn("private-test-value", self.run_api()[1]["detail"])
        # A key straddling the 200-character cut must not leave a prefix behind.
        with mock.patch.object(self, "worker", return_value=subprocess.CompletedProcess(
                [], 1, "", "bad credential " + "a" * 180 + " private-test-value")):
            self.assertNotIn("private-t", self.run_api()[1]["detail"])
        with mock.patch.object(self, "worker", return_value=subprocess.CompletedProcess(
                [], 1, json.dumps({"subtype": "error", "result": "private-test-value"}), "")):
            self.assertNotIn("private-test-value", self.run_api()[1]["detail"])
        with mock.patch.object(self, "worker", return_value=subprocess.CompletedProcess(
                [], 1, "", "cannot open /Users/someone/secret/file.txt")):
            detail = self.run_api()[1]["detail"]
        self.assertNotIn("/Users/someone", detail)
        self.assertIn("<path>", detail)

    def test_settings_arguments_and_verification_fail_before_apply(self):
        for overrides in ({"backend": "session"}, {"mode": "off"}, {"apikey": "env:MISSING_TEST_KEY"},
                          {"route": {"action": "stop"}}):
            original = self.gate.copy()
            self.gate.update(overrides)
            self.assertEqual(self.run_api()[0], 2)
            self.gate = original
        self.assertFalse(self.calls)
        self.verify.write_text("python3 --version; echo unsafe\n")
        self.assertEqual(self.run_api()[0], 3)
        self.verify.write_text("")
        self.assertEqual(self.run_api(kind="write", scope=["a.py"])[0], 3)
        (self.root / "fail.py").write_text("raise SystemExit(1)\n")
        self.git("add", "fail.py")
        self.verify.write_text("python3 fail.py\n")
        self.change = lambda p: (p / "a.py").write_text("worker")
        self.assertEqual(self.run_api(kind="write", scope=["a.py"])[1]["failedCheck"], "verify")
        self.assertEqual((self.root / "a.py").read_text(), "original\n")

    def test_failed_verification_flags_a_missing_dependency_as_environment(self):
        # TASK-583/584/568: the runner checkout has tracked files only, so a correct patch
        # was rejected with nothing saying the failure was the checkout.
        (self.root / "check.py").write_text(
            'print("Error [ERR_MODULE_NOT_FOUND]: Cannot find package sharp")\nraise SystemExit(1)\n')
        self.git("add", "check.py")
        self.verify.write_text("python3 check.py\n")
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        detail = self.run_api(kind="write", scope=["a.py"])[1]["detail"]
        self.assertIn("likely environment, not the patch", detail)
        (self.root / "check.py").write_text('print("FAILED t.py::test_one")\nraise SystemExit(1)\n')
        self.git("add", "check.py")
        detail = self.run_api(kind="write", scope=["a.py"])[1]["detail"]
        self.assertNotIn("likely environment", detail)

    def test_failed_verification_names_the_tests_and_keeps_the_rejected_patch(self):
        # TASK-565: "a declared verification command failed" said nothing and a long paid run was lost
        (self.root / "check.py").write_text(
            'print("FAILED tests/unit/test_x.py::test_one - AssertionError")\n'
            'print("E   assert 1 == 2")\nprint("=== 1 failed, 3 passed in 0.1s ===")\nraise SystemExit(1)\n')
        self.git("add", "check.py")
        self.verify.write_text("python3 --version\npython3 check.py\n")
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        out = pathlib.Path(self.temp.name) / "report.md"
        code, result = self.run_api(kind="write", scope=["a.py"], out=out)
        self.assertEqual((code, result["failedCheck"]), (2, "verify"), result)
        detail = result["detail"]
        self.assertIn("verification command 2 of 2 failed (exit 1)", detail)
        self.assertIn("FAILED tests/unit/test_x.py::test_one", detail)
        self.assertIn("1 failed, 3 passed", detail)
        self.assertNotIn("assert 1 == 2", detail)
        rejected = pathlib.Path(str(out) + ".rejected.patch")
        self.assertIn(str(rejected), detail)
        self.assertIn("+worker", rejected.read_text())
        self.assertIn("ROUND: abcdef123456", out.read_text())
        self.assertEqual((self.root / "a.py").read_text(), "original\n")   # never applied
        # without --out nothing is saved, the detail still names the tests
        rejected.unlink()
        out.unlink()
        code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertIn("FAILED tests/unit/test_x.py::test_one", result["detail"])
        self.assertFalse(rejected.exists())

    def test_apply_check_failure_keeps_the_verified_patch_and_says_why(self):
        # TASK-572: verify passed, then `git apply --check` on the coordinator failed; the paid patch and git's reason
        # were dropped ("does not apply cleanly"), so nobody could see or reuse the work.
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        out = pathlib.Path(self.temp.name) / "report.md"
        real_run = subprocess.run

        def fake_run(argv, *args, **kwargs):
            if isinstance(argv, list) and argv[:2] == ["git", "-C"] and argv[3:5] == ["apply", "--check"]:
                return subprocess.CompletedProcess(argv, 1, b"", b"error: a.py: already exists in working directory\n")
            return real_run(argv, *args, **kwargs)

        with mock.patch.object(subprocess, "run", side_effect=fake_run):
            code, result = self.run_api(kind="write", scope=["a.py"], out=out)
        self.assertEqual((code, result["failedCheck"]), (2, "apply-check"), result)
        self.assertIn("already exists in working directory", result["detail"])
        rejected = pathlib.Path(str(out) + ".rejected.patch")
        self.assertIn(str(rejected), result["detail"])
        self.assertIn("+worker", rejected.read_text())
        self.assertIn("ROUND: abcdef123456", out.read_text())
        self.assertEqual((self.root / "a.py").read_text(), "original\n")   # never applied

    def test_head_nonce_document_and_output_rejections(self):
        self.assertEqual(self.run_api(purpose="review")[0], 3)
        self.assertEqual(self.run_api(purpose="review", head="0" * 40)[1]["failedCheck"], "head")
        self.assertEqual(self.run_api(nonce="othernonce")[1]["failedCheck"], "nonce")
        self.assertEqual(self.run_api(doc_out=self.root / "a.py", purpose="spec-check")[0], 3)
        self.assertEqual(self.run_api(out=self.root / "a.py")[0], 3)
        self.report = "SPEC-BEGIN\n# Goal\nMissing structure\nSPEC-END\nDOC-SHA256: " + "0" * 64 + "\nROUND: abcdef123456"
        self.assertEqual(self.run_api(purpose="spec-check")[1]["failedCheck"], "doc-hash")

    def test_task_brief_requires_round_and_consistent_review_head(self):
        self.brief.write_text(f"Task: TASK-1\nBase: {self.head}\n")
        self.assertEqual(self.run_api()[1]["failedCheck"], "nonce")
        self.brief.write_text(f"Task: TASK-1\nBase: {self.head}\nHead: {'0' * 40}\nRound: abcdef123456\n")
        self.assertEqual(self.run_api(purpose="review", head=self.head)[1]["failedCheck"], "head")
        self.assertFalse(self.calls)

    def test_verification_artifacts_do_not_join_write_patch_and_source_mutation_is_refused(self):
        (self.root / "verify.py").write_text('from pathlib import Path\nPath("__pycache__").mkdir(exist_ok=True)\nPath("__pycache__/x.pyc").write_bytes(b"cache")\n')
        self.git("add", "verify.py")
        self.verify.write_text("python3 verify.py\n")
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertEqual(code, 0, result)
        self.assertEqual(result["files"], ["a.py"])
        (self.root / "verify.py").write_text('from pathlib import Path\nPath("a.py").write_text("test modified source")\n')
        code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertEqual(code, 2, result)
        self.assertEqual(result["failedCheck"], "verify")
        self.assertEqual((self.root / "a.py").read_text(), "worker\n")

    def test_verification_cannot_create_missing_source_in_returned_write(self):
        for ignored in (False, True):
            with self.subTest(ignored=ignored):
                (self.root / "verify.py").write_text(
                    'from pathlib import Path\nPath("helper.py").write_text("VALUE = 1\\n")\n'
                    'import helper\nassert helper.VALUE == 1\n')
                (self.root / ".gitignore").write_text("helper.py\n" if ignored else "")
                self.git("add", "verify.py", ".gitignore")
                self.verify.write_text("python3 verify.py\n")
                self.change = lambda p: (p / "a.py").write_text("worker\n")
                code, result = self.run_api(kind="write", scope=["**"])
                self.assertEqual(code, 2, result)
                self.assertEqual(result["failedCheck"], "verify")
                self.assertEqual((self.root / "a.py").read_text(), "original\n")
                self.assertFalse((self.root / "helper.py").exists())
                self.assertFalse(pathlib.Path(self.calls[-1][1]["cwd"]).exists())

    def test_verification_can_generate_build_and_cache_artifacts(self):
        (self.root / "verify.py").write_text(
            'from pathlib import Path\nfor name in ("build/output.js", "coverage/index.html", "__pycache__/x.pyc"):\n'
            '    p = Path(name)\n    p.parent.mkdir(parents=True, exist_ok=True)\n    p.write_text("artifact")\n')
        self.git("add", "verify.py")
        self.verify.write_text("python3 verify.py\n")
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        code, result = self.run_api(kind="write", scope=["**"])
        self.assertEqual(code, 0, result)
        self.assertEqual(result["files"], ["a.py"])
        self.assertFalse((self.root / "build").exists())

    def test_worker_gets_only_exact_keyless_shell_commands_and_runner_rechecks(self):
        import shlex
        (self.root / "keyless.py").write_text('import os\nassert "ANTHROPIC_API_KEY" not in os.environ\n')
        self.git("add", "keyless.py")
        self.verify.write_text("python3 keyless.py\n")
        original_worker = self.worker
        def execute(args, **kwargs):
            start = args.index("--allowedTools") + 1
            end = next((i for i in range(start, len(args)) if args[i].startswith("--")), len(args))
            rules = args[start:end]
            bash = [rule for rule in rules if rule.startswith("Bash(")]
            expected = "env -u ANTHROPIC_API_KEY python3 keyless.py"
            self.assertIn("Bash(" + expected + ")", bash)
            self.assertTrue(all(rule.startswith("Bash(env -u ANTHROPIC_API_KEY ") for rule in bash))
            self.assertTrue(all(not any(ch in rule for ch in "*?[]") for rule in bash))
            self.assertNotIn("Bash", rules)
            self.assertNotIn("Bash(python3 keyless.py)", rules)
            self.assertIn(expected, kwargs["input"])
            self.assertNotIn("or run verification commands", kwargs["input"])
            checked = subprocess.run(shlex.split(expected), cwd=kwargs["cwd"], env=kwargs["env"], capture_output=True)
            self.assertEqual(checked.returncode, 0)
            return original_worker(args, **kwargs)
        with mock.patch.object(self, "worker", side_effect=execute):
            code, result = self.run_api()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["results"][0]["command"], "python3 keyless.py")

    def test_permission_globs_are_refused_before_worker_dispatch(self):
        for argument in ("tests/*.py", "test?.py", "test[0].py"):
            with self.subTest(argument=argument):
                self.verify.write_text("python3 " + argument + "\n")
                code, result = self.run_api()
                self.assertEqual(code, 3, result)
                self.assertIn("explicit test paths/plain commands", result["detail"])
                self.assertFalse(self.calls)

    def test_worker_verification_artifacts_are_allowed_without_joining_patch(self):
        (self.root / "verify.py").write_text(
            'from pathlib import Path\nfor name in ("build/output.js", "__pycache__/x.pyc"):\n'
            '    p = Path(name)\n    p.parent.mkdir(parents=True, exist_ok=True)\n    p.write_text("artifact")\n')
        self.git("add", "verify.py")
        self.verify.write_text("python3 verify.py\n")
        original_worker = self.worker
        for kind in ("write", "explore"):
            with self.subTest(kind=kind):
                def execute(args, **kwargs):
                    tree = pathlib.Path(kwargs["cwd"])
                    if kind == "write":
                        (tree / "a.py").write_text("worker\n")
                    checked = subprocess.run(["env", "-u", "ANTHROPIC_API_KEY", "python3", "verify.py"],
                                             cwd=tree, env=kwargs["env"], capture_output=True)
                    self.assertEqual(checked.returncode, 0)
                    return original_worker(args, **kwargs)
                with mock.patch.object(self, "worker", side_effect=execute):
                    code, result = self.run_api(kind=kind, scope=["a.py"] if kind == "write" else None)
                self.assertEqual(code, 0, result)
                self.assertEqual(result["files"], ["a.py"] if kind == "write" else [])
                self.assertFalse((self.root / "build").exists())

    def test_worker_can_inspect_failure_fix_source_and_return_for_authoritative_recheck(self):
        (self.root / "verify.py").write_text(
            'import os\nfrom pathlib import Path\nassert "ANTHROPIC_API_KEY" not in os.environ\n'
            'assert Path("a.py").read_text() == "fixed\\n"\n')
        self.git("add", "verify.py")
        self.verify.write_text("python3 verify.py\n")
        original_worker = self.worker
        observed = []
        def execute(args, **kwargs):
            tree = pathlib.Path(kwargs["cwd"])
            for content in ("first draft\n", "fixed\n"):
                (tree / "a.py").write_text(content)
                checked = subprocess.run(["env", "-u", "ANTHROPIC_API_KEY", "python3", "verify.py"],
                                         cwd=tree, env=kwargs["env"], capture_output=True)
                observed.append(checked.returncode)
            return original_worker(args, **kwargs)
        with mock.patch.object(self, "worker", side_effect=execute):
            code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertEqual(observed, [1, 0])
        self.assertEqual(code, 0, result)
        self.assertEqual((self.root / "a.py").read_text(), "fixed\n")
        self.assertEqual(result["results"], [{"command": "python3 verify.py", "exit": 0, "tests": "n/a", "status": "pass"}])

    def test_review_mapping_and_private_outputs(self):
        (self.root / "a.py").write_text("head\n")
        self.git("add", ".")
        self.git("commit", "-qm", "head")
        original_base = self.head
        self.head = self.git("rev-parse", "HEAD").strip()
        self.report = f"VERDICT: PASS\nREVIEWED-HEAD: {self.head}\n```findings-json\n[]\n```\nROUND: abcdef123456"
        def inspect(tree):
            args, kw = self.calls[-1]
            self.assertIn(f"Original Base {original_base} maps to snapshot", kw["input"])
            diff = subprocess.check_output(["git", "-C", str(tree), "diff", "HEAD~1", "HEAD"], text=True)
            self.assertIn("+head", diff)
            self.assertIn("-original", diff)
        self.change = inspect
        output = pathlib.Path(self.temp.name) / "report.md"
        findings = pathlib.Path(self.temp.name) / "findings.json"
        code, result = self.run_api(purpose="review", head=self.head, out=output, findings_out=findings)
        self.assertEqual(code, 0, result)
        self.assertEqual(output.read_text(), result["report"])
        self.assertEqual(json.loads(findings.read_text()), [])
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(findings.stat().st_mode & 0o777, 0o600)
        link = pathlib.Path(self.temp.name) / "link"
        link.symlink_to(self.root / "a.py")
        self.assertEqual(self.run_api(purpose="review", head=self.head, out=link)[0], 3)

    def test_nonce_generation_and_declared_verification_counts(self):
        self.brief.write_text(f"Base: {self.head}\n\n## Return\nold session instructions")
        (self.root / "verify.py").write_text('print("Ran 7 tests in 0.1s")\n')
        self.git("add", "verify.py")
        self.verify.write_text("python3 verify.py\n")
        def respond(args, **kwargs):
            import re
            nonce = re.search(r"(?m)^Round: ([a-z0-9]+)$", kwargs["input"]).group(1)
            return subprocess.CompletedProcess(args, 0, json.dumps({"type": "result", "result": f"ROUND: {nonce}"}), "")
        with mock.patch.object(self, "worker", side_effect=respond):
            code, result = self.run_api()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["results"][0]["tests"], "7")
        self.assertIn("tests=7", result["evidenceChecks"])

    def test_doc_save_and_rejected_verdict_findings_questions(self):
        doc = "# Goal\nX\n# Requirements\nX\n# Out of scope\nX\n# Success criteria\nX\n"
        self.report = f"SPEC-BEGIN\n{doc}SPEC-END\nDOC-SHA256: {hashlib.sha256(doc.encode()).hexdigest()}\nQUESTIONS: 0\nROUND: abcdef123456"
        target = self.root / ".planning/tasks/TASK-1/spec.md"
        target.parent.mkdir(parents=True)
        code, result = self.run_api(purpose="spec-check", doc_out=target)
        self.assertEqual(code, 0, result)
        self.assertEqual(target.read_text(), doc)
        for purpose, report, check in (
            ("plan-review", "VERDICT: PASS\nCRITICAL: 2", "verdict"),
            ("review", f"VERDICT: PASS\nREVIEWED-HEAD: {self.head}\n```findings-json\nnot json\n```", "findings"),
            ("spec-check", self.report.replace("QUESTIONS: 0", "QUESTIONS: 1").split("ROUND:")[0], "doc-structure")):
            self.report = report + "\nROUND: abcdef123456"
            self.assertEqual(self.run_api(purpose=purpose, head=self.head if purpose == "review" else None)[1]["failedCheck"], check)

    def test_rejected_document_names_the_missing_section_and_keeps_the_report(self):
        doc = "# Steps\nX\n# Verification\nX\n"
        self.report = f"PLAN-BEGIN\n{doc}PLAN-END\nDOC-SHA256: {hashlib.sha256(doc.encode()).hexdigest()}\nROUND: abcdef123456"
        out = pathlib.Path(self.temp.name) / "report.md"
        code, result = self.run_api(purpose="plan-author", out=out)
        self.assertEqual((code, result["failedCheck"]), (2, "doc-structure"))
        self.assertIn("required section missing: files", result["detail"])
        saved = out.read_text()
        self.assertIn(doc, saved)
        self.assertTrue(saved.endswith("ROUND: abcdef123456"))

    def test_cli_returns_json_usage_and_deletes_owned_brief_on_refusal(self):
        import contextlib
        import io
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = self.api.main(["run", "--unknown"])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(stdout.getvalue())["failedCheck"], "arguments")
        self.gate["mode"] = "off"
        self.assertEqual(self.run_api(delete_brief=True)[0], 2)
        self.assertFalse(self.brief.exists())

    def test_real_brief_contract_is_rewritten_for_each_stage(self):
        import cloud_brief
        for purpose in (None, "research", "spec-check", "plan-author", "plan-review", "review", "verify"):
            with self.subTest(purpose=purpose):
                task = {"title": "Inspect source", "goal": "Inspect the source", "plan": "# Steps\nRead a.py",
                        "steps": ["Read a.py"], "file_scope": ["a.py"], "kind": "explore",
                        "purpose": purpose, "from_planning": True, "task_id": "TASK-1",
                        "base_sha": self.head[:12], "head_sha": self.head, "base_source": "task",
                        "nonce": "abcdef1234567890", "verify": ["python3 --version"]}
                self.brief.write_text(cloud_brief.build_brief(task))
                def inspect(args, **kw):
                    prompt = kw["input"]
                    self.assertNotIn("fenced block named CLOUD-PROOF", prompt)
                    self.assertNotIn("Commit your change", prompt)
                    self.assertNotIn("git format-patch", prompt)
                    self.assertNotIn("sha256sum <file>", prompt)
                    self.assertIn("Do not emit RESULT", prompt)
                    if purpose in cloud_brief.AUTHOR_PURPOSES:
                        self.assertIn("Bash(env -u ANTHROPIC_API_KEY shasum -a 256", " ".join(args))
                    # Invalid purpose report is fine here; this test inspects actual prompt/dispatch.
                    return subprocess.CompletedProcess(args, 0, json.dumps({"type": "result", "result": "ROUND: abcdef1234567890"}), "")
                with mock.patch.object(self, "worker", side_effect=inspect) as dispatched:
                    code, result = self.run_api(purpose=purpose, head=self.head if purpose in ("review", "verify") else None)
                dispatched.assert_called_once()

    def test_gitignored_files_are_not_untracked_source(self):
        (self.root / ".gitignore").write_text("build/\n*.log\n")
        self.git("add", ".gitignore")
        (self.root / "build").mkdir()
        (self.root / "build" / "out.bin").write_text("generated")
        (self.root / "run.log").write_text("log")
        code, result = self.run_api()
        self.assertEqual(code, 0, result)
        self.assertTrue(self.calls)

    def test_out_of_scope_changes_are_named(self):
        def change(tree):
            (tree / "a.py").write_text("worker\n")
            (tree / "helper.py").write_text("x = 1\n")
        self.change = change
        code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertEqual(result["failedCheck"], "scope", result)
        self.assertIn("exceed the declared file scope: helper.py", result["detail"])
        self.assertEqual((self.root / "a.py").read_text(), "original\n")

    def test_protected_scope_is_refused_before_the_worker_runs(self):
        for entry in (".claude/settings.json", ".agents/skills/x/SKILL.md"):
            with self.subTest(entry=entry):
                code, result = self.run_api(kind="write", scope=["a.py", entry])
                self.assertEqual(code, 3)
                self.assertEqual(result["failedCheck"], "scope")
                self.assertIn(entry, result["detail"])
                self.assertFalse(self.calls)

    def test_snapshot_refusal_names_a_gitlink_and_how_to_drop_it(self):
        self.git("update-index", "--add", "--cacheinfo", "160000," + self.head + ",vendor/sub")
        code, result = self.run_api()
        self.assertEqual(code, 2)
        self.assertEqual(result["failedCheck"], "snapshot")
        self.assertIn("vendor/sub", result["detail"])
        self.assertIn("gitlink", result["detail"])
        self.assertIn("git rm --cached vendor/sub", result["detail"])
        self.assertFalse(self.calls)
        (self.root / ".gitmodules").write_text('[submodule "s"]\n\tpath = vendor/sub\n\turl = ../s\n')
        self.git("add", ".gitmodules")
        detail = self.run_api()[1]["detail"]
        self.assertIn("vendor/sub (gitlink", detail)
        self.assertNotIn("git rm --cached", detail)

    def test_snapshot_refusal_names_symlinks_and_counts_the_rest(self):
        for i in range(7):
            (self.root / f"l{i}").symlink_to("a.py")
        self.git("add", ".")
        detail = self.run_api()[1]["detail"]
        self.assertIn("l0 (symlink)", detail)
        self.assertIn("(+2 more)", detail)
        self.assertNotIn("l6", detail)

    def test_untracked_refusal_names_paths_and_the_fix(self):
        (self.root / ".gitignore").write_text("build/\n")
        self.git("add", ".gitignore")
        (self.root / "build").mkdir()
        (self.root / "build" / "out.bin").write_text("generated")
        (self.root / "src").mkdir()
        (self.root / "src" / "new.py").write_text("SECRET-CONTENT")
        code, result = self.run_api()
        self.assertEqual(code, 2)
        self.assertEqual(result["failedCheck"], "snapshot")
        self.assertIn("src/new.py", result["detail"])
        self.assertIn("cloud set --field artifacts", result["detail"])
        self.assertNotIn("build/out.bin", result["detail"])
        self.assertNotIn("SECRET-CONTENT", result["detail"])
        self.assertFalse(self.calls)

    def test_untracked_refusal_lists_five_paths_and_counts_the_rest(self):
        for i in range(7, 0, -1):
            (self.root / f"f{i}.py").write_text("x")
        code, result = self.run_api()
        self.assertEqual(code, 2)
        detail = result["detail"]
        for i in range(1, 6):
            self.assertIn(f"f{i}.py", detail)
        self.assertNotIn("f6.py", detail)
        self.assertNotIn("f7.py", detail)
        self.assertIn("(+2 more)", detail)
        self.assertFalse(self.calls)

    def test_project_artifacts_let_declared_generated_files_through(self):
        (self.root / "ephemeral").mkdir()
        (self.root / "ephemeral" / "gen.py").write_text("generated")
        (self.root / "Generated.xcconfig").write_text("generated")
        self.assertEqual(self.run_api()[1]["failedCheck"], "snapshot")
        self.gate["artifacts"] = "ephemeral/,*.xcconfig"
        code, result = self.run_api()
        self.assertEqual(code, 0, result)
        (self.root / "ignored.py").write_text("hidden source")
        self.assertEqual(self.run_api()[1]["failedCheck"], "snapshot")

    def test_long_generated_verification_command_is_allowed(self):
        command = "python3 --version " + " ".join("test_path_" + str(i) + ".py" for i in range(20))
        self.assertGreater(len(command), 200)
        self.verify.write_text(command + "\n")
        self.assertEqual(self.run_api()[0], 0)

    def test_stale_index_and_head_are_refused_and_snapshots_cleaned_on_worker_failure(self):
        def update_index(tree):
            self.git("update-index", "--assume-unchanged", "a.py")
        self.change = update_index
        self.assertEqual(self.run_api()[1].get("failedCheck"), "stale")
        self.git("update-index", "--no-assume-unchanged", "a.py")
        def update_head(tree):
            self.git("commit", "--allow-empty", "-qm", "concurrent")
        self.change = update_head
        self.assertEqual(self.run_api()[1]["failedCheck"], "stale")
        paths = []
        def failed(args, **kw):
            paths.append(pathlib.Path(kw["cwd"]).parent)
            raise subprocess.TimeoutExpired(args, 60)
        with mock.patch.object(self, "worker", side_effect=failed):
            self.assertEqual(self.run_api()[1]["failedCheck"], "worker")
        self.assertTrue(paths)
        self.assertTrue(all(not p.exists() for p in paths))

    def test_cannot_delete_source_as_owned_brief(self):
        self.brief = self.root / "a.py"
        self.gate["mode"] = "off"
        self.assertEqual(self.run_api(delete_brief=True)[0], 3)
        self.assertTrue(self.brief.exists())

    def test_common_ignored_artifacts_do_not_block_but_explicit_source_does(self):
        for name in ("node_modules/pkg/index.js", ".venv/lib/pkg.py", "build/output.js", "coverage/index.html"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("generated")
        self.assertEqual(self.run_api()[0], 0)
        self.assertEqual(self.run_api(kind="write", scope=["**"])[0], 0)
        self.assertEqual(self.run_api(kind="write", scope=["build/output.js"])[1]["failedCheck"], "snapshot")

    def test_a_scoped_folder_still_skips_generated_files_inside_it(self):
        # Scope `app/test` must not pull in golden failure images the project declared as
        # artifacts, nor a default artifact dir nested in it; real untracked source still blocks.
        for name in ("app/test/golden/failures/x.png", "app/test/build/out.js"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("generated")
        self.gate["artifacts"] = "app/test/golden/failures/"
        self.assertEqual(self.run_api(kind="write", scope=["app/test", "a.py"])[0], 0)
        (self.root / "app/test/new_test.py").write_text("source")
        self.assertEqual(self.run_api(kind="write", scope=["app/test", "a.py"])[1]["failedCheck"],
                         "snapshot")

    def test_an_explicitly_scoped_file_matching_a_glob_artifact_is_still_seen(self):
        (self.root / "foo.pyc").write_text("x")
        (self.root / "app/goldens").mkdir(parents=True)
        (self.root / "app/goldens/home.png").write_text("png")
        env = dict(os.environ)
        self.assertIn("foo.pyc", self.api._untracked_source(self.root, env, ["foo.pyc"]))
        self.assertIn("app/goldens/home.png", self.api._untracked_source(
            self.root, env, ["app/goldens/home.png"], ("*.png",)))

    def test_entry_lifts_matches_gitignore_style(self):
        lifts = self.api._entry_lifts
        self.assertTrue(lifts("app/build/src", "build/"))
        self.assertFalse(lifts("build.rs", "build/"))
        self.assertTrue(lifts("foo.pyc", "*.pyc"))
        self.assertTrue(lifts("app/x/failures/a.png", "app/*/failures/"))
        self.assertTrue(lifts("app/test/golden/failures/x.png", "app/test/golden/failures/"))
        self.assertFalse(lifts("app/test", "app/test/golden/failures/"))
        self.assertFalse(lifts("app/test", "node_modules/"))

    def test_source_credentials_are_never_dispatched(self):
        (self.root / "a.py").write_text("private-test-value")
        self.assertEqual(self.run_api()[1].get("failedCheck"), "secret")
        self.assertFalse(self.calls)

    def test_existing_synthetic_credential_test_fixtures_do_not_block_snapshot(self):
        (self.root / "fixture.py").write_text('EXAMPLE = "ghp_' + "a" * 36 + '"\n')
        self.git("add", "fixture.py")
        code, result = self.run_api()
        self.assertEqual(code, 0, result)

    def test_output_save_failure_rolls_back_applied_source(self):
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        output = pathlib.Path(self.temp.name) / "report.md"
        with mock.patch("cloud_launch._write_text", side_effect=OSError("private-test-value")):
            code, result = self.run_api(kind="write", scope=["a.py"], out=output)
        self.assertEqual(code, 2)
        self.assertEqual((self.root / "a.py").read_text(), "original\n")
        self.assertFalse(output.exists())
        self.assertNotIn("private-test-value", str(result))

    def test_post_image_mismatch_rolls_back_without_touching_index(self):
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        original_file = self.api._file
        def mismatch(tree, name):
            value = original_file(tree, name)
            if pathlib.Path(tree).resolve() == self.root.resolve() and value and value[1] == b"worker\n":
                return value[0], b"unexpected post-image"
            return value
        with mock.patch.object(self.api, "_file", side_effect=mismatch):
            code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertEqual(code, 2, result)
        self.assertEqual(result["failedCheck"], "verify-applied")
        self.assertEqual((self.root / "a.py").read_text(), "original\n")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_api_run_ignores_wait_budget_and_caps_worker_only_when_asked(self):
        # TASK-569: waitBudgetMinutes is session-only; the API worker is not killed by it
        for gate_extra in ({}, {"waitBudgetMinutes": 0}, {"waitBudgetMinutes": "bad"}):
            self.gate = {k: v for k, v in self.gate.items() if k != "waitBudgetMinutes"} | gate_extra
            self.calls.clear()
            code, result = self.run_api()
            self.assertEqual(code, 0, result)
            self.assertIsNone(self.calls[-1][1]["timeout"])
        for bad in ("0", "-3", "abc", "nan", "inf"):
            with mock.patch.dict(os.environ, {"AXON_API_WORKER_TIMEOUT": bad}):
                self.run_api()
            self.assertIsNone(self.calls[-1][1]["timeout"], bad)
        with mock.patch.dict(os.environ, {"AXON_API_WORKER_TIMEOUT": "2"}):
            self.assertEqual(self.run_api()[0], 0)
        self.assertEqual(self.calls[-1][1]["timeout"], 120)

    def _timing_out_worker(self, change):
        def worker(args, **kwargs):
            change(pathlib.Path(kwargs["cwd"]))
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        self.worker = worker

    def test_worker_cap_saves_partial_in_scope_work_without_applying(self):
        self._timing_out_worker(lambda p: (p / "a.py").write_text("partial\n"))
        out = pathlib.Path(self.temp.name) / "report.md"
        partial = pathlib.Path(str(out) + ".partial.patch")
        with mock.patch.dict(os.environ, {"AXON_API_WORKER_TIMEOUT": "2"}):
            code, result = self.run_api(kind="write", scope=["a.py"], out=out)
            self.assertEqual((code, result["failedCheck"]), (2, "worker"), result)
            self.assertIn("worker exceeded AXON_API_WORKER_TIMEOUT (2 min); partial work saved to "
                          + str(partial) + ", not applied", result["detail"])
            self.assertIn("+partial", partial.read_text())
            self.assertEqual((self.root / "a.py").read_text(), "original\n")
            self.assertEqual(self.git("status", "--porcelain"), "")
            # without --out there is nowhere to save it
            partial.unlink()
            code, result = self.run_api(kind="write", scope=["a.py"])
            self.assertIn("no partial work to save", result["detail"])
            self.assertFalse(partial.exists())

    def test_worker_cap_saves_nothing_for_out_of_scope_or_empty_work(self):
        out = pathlib.Path(self.temp.name) / "report.md"
        partial = pathlib.Path(str(out) + ".partial.patch")
        (self.root / "b.py").write_text("b\n")
        self.git("add", "b.py")
        self.git("commit", "-qm", "b")
        self.brief.write_text(self.brief.read_text().replace(self.head, self.git("rev-parse", "HEAD").strip()))
        with mock.patch.dict(os.environ, {"AXON_API_WORKER_TIMEOUT": "2"}):
            self._timing_out_worker(lambda p: (p / "b.py").write_text("outside\n"))
            code, result = self.run_api(kind="write", scope=["a.py"], out=out)
            self.assertEqual(result["failedCheck"], "worker", result)
            self.assertIn("no partial work to save", result["detail"])
            self.assertFalse(partial.exists())
            self._timing_out_worker(lambda p: None)
            code, result = self.run_api(kind="write", scope=["a.py"], out=out)
            self.assertIn("no partial work to save", result["detail"])
            self.assertFalse(partial.exists())

    def test_verification_command_gets_its_own_timeout(self):
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        self.verify.write_text("python3 --version\npython3 -c pass\n")
        original_run = self.api.subprocess.run
        seen = []

        def execute(args, **kwargs):
            if args[0] == "python3":
                seen.append(kwargs["timeout"])
                if args[1] == "-c":
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
            return original_run(args, **kwargs)
        with mock.patch.object(self.api.subprocess, "run", side_effect=execute), \
                mock.patch.dict(os.environ, {"AXON_API_VERIFY_TIMEOUT": "0.2"}):
            code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertEqual((code, result["failedCheck"]), (2, "verify"), result)
        self.assertIn("verification command 2 of 2 exceeded AXON_API_VERIFY_TIMEOUT (1 min); nothing was applied",
                      result["detail"])
        self.assertEqual(seen, [60, 60])   # never below 1 minute, independent of the worker
        self.assertEqual((self.root / "a.py").read_text(), "original\n")
        self.assertEqual(self.api._verify_timeout(), 3600)

    def test_verification_timeout_never_applies_and_removes_snapshot(self):
        self.change = lambda p: (p / "a.py").write_text("worker\n")
        original_run = self.api.subprocess.run
        def execute(args, **kwargs):
            if args[0] == "python3":
                raise subprocess.TimeoutExpired(args, kwargs["timeout"], stderr="private-test-value")
            return original_run(args, **kwargs)
        with mock.patch.object(self.api.subprocess, "run", side_effect=execute):
            code, result = self.run_api(kind="write", scope=["a.py"])
        self.assertEqual(code, 2)
        self.assertEqual(result["failedCheck"], "verify")
        self.assertEqual((self.root / "a.py").read_text(), "original\n")
        self.assertFalse(pathlib.Path(self.calls[-1][1]["cwd"]).exists())


class CredentialStatus(unittest.TestCase):
    def test_live_http_status_distinguishes_rejection_from_service_failure(self):
        import cloud_api as api
        with mock.patch.dict(os.environ, {"TEST_API_KEY": "private-test-value"}):
            for code, expected in ((401, "rejected"), (403, "rejected"), (429, "unreachable"),
                                   (500, "unreachable"), (503, "unreachable")):
                with self.subTest(code=code):
                    error = urllib.error.HTTPError("https://example.invalid/private-url", code,
                                                   "private-error-body", {"secret": "private-header"}, None)
                    with mock.patch.object(api.urllib.request, "urlopen", side_effect=error):
                        result = api.key_status("env:TEST_API_KEY", live=True)
                    self.assertEqual(result["status"], expected)
                    self.assertEqual(result["check"], "live")
                    self.assertNotIn("private-", str(result))
            response = mock.MagicMock()
            response.__enter__.return_value.status = 200
            with mock.patch.object(api.urllib.request, "urlopen", return_value=response) as urlopen:
                self.assertEqual(api.key_status("env:TEST_API_KEY", live=True)["status"], "ok")
            self.assertEqual(urlopen.call_count, 1)
            response.read.assert_not_called()

    def test_sources_and_keys_are_validated_without_echo(self):
        import cloud_api as api
        for source in ("secret-value", "env:", "env:BAD-NAME"):
            result = api.key_status(source)
            self.assertEqual(result["status"], "malformed")
            self.assertNotIn("secret-value", str(result))
        for value, status in ((None, "unset"), ("", "empty"), ("abc def", "malformed"),
                              ("abc\n", "malformed"), ("arbitrary-test-key", "present")):
            with mock.patch.dict(os.environ, {}, clear=True):
                if value is not None:
                    os.environ["TEST_API_KEY"] = value
                result = api.key_status("env:TEST_API_KEY")
                self.assertEqual(result["status"], status)
                self.assertEqual(result["check"], "local")
                self.assertEqual(api.read_key("env:TEST_API_KEY"), value if status == "present" else None)

    def test_unset_reason_names_the_variable_and_the_fix(self):
        import cloud_api as api
        with mock.patch.dict(os.environ, {}, clear=True):
            result = api.key_status("env:SOME_UNSET_VAR")
        self.assertEqual(result["status"], "unset")
        self.assertIn("SOME_UNSET_VAR", result["reason"])
        self.assertIn("cloud set --field apikey", result["reason"])

    def test_live_is_explicit_injected_and_sanitizes_failures(self):
        import cloud_api as api
        with mock.patch.dict(os.environ, {"TEST_API_KEY": "private-test-value"}):
            probe = mock.Mock(return_value=True)
            self.assertEqual(api.key_status("env:TEST_API_KEY", probe=probe)["status"], "present")
            probe.assert_not_called()
            self.assertEqual(api.key_status("env:TEST_API_KEY", live=True, probe=probe)["status"], "ok")
            probe.assert_called_once_with("private-test-value")
            probe.side_effect = RuntimeError("private-test-value HTTP body")
            result = api.key_status("env:TEST_API_KEY", live=True, probe=probe)
            self.assertEqual(result["status"], "unreachable")
            self.assertNotIn("private-test-value", str(result))
