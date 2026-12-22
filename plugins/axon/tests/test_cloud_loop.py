"""Tests for the cloud loop helpers in scripts/cloud_launch.py (check, patch status, accept fixes).

Page-text fixtures are small synthetic strings plus two rebuilt Vietnamese pages (finished, loading)
under fixtures/; no real running page is recorded yet.
"""
import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import sys
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "cloud_launch.py"
_MOD = None


def mod():
    global _MOD
    if _MOD is None:
        spec = importlib.util.spec_from_file_location("cloud_launch_loop_under_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader
        spec.loader.exec_module(module)
        _MOD = module
    return _MOD


_SESSION = "session_01AbC"
_NONCE = "n0nce42"
_NONCE2 = "second77"
_CMD = "python3 plugins/axon/scripts/run_tests.py a.py"


def _git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _repo(tmp_path, body="one\ntwo\nthree\n"):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "src/a.txt").write_text(body, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo


def _u0_patch(repo, body):
    (repo / "src/a.txt").write_text(body, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    text = _git(repo, "format-patch", "-1", "-U0", "--stdout")
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    return text


def _proof(host="cloud-box", cwd="/workspace/repo"):
    return f"CLOUD-PROOF\n```\nhostname={host}\npwd={cwd}\n```\n"


def _result(cmd=_CMD):
    return f"RESULT: {cmd} | exit=0 | tests=5 | pass\n"


def _indent(patch):
    return "".join(f"  {line}\n" if line else "\n" for line in patch.splitlines())


def _report(patch, nonce=_NONCE):
    return f"ROUND: {nonce}\n" + _result() + _indent(patch) + _proof()


def _accept(report, repo, **kw):
    return mod().accept_report("write", report, _SESSION, "mac", "/Users/me/repo", [_CMD], _NONCE,
                               scope=["src/**"], repo=str(repo), **kw)


def test_check_classifies_page_text():
    f = mod().page_state
    assert f("Session complete. Ready for review")["state"] == "done"
    assert f("Claude is working on your task")["state"] == "running"
    assert f("some unrelated page")["state"] == "unknown"
    assert f("")["state"] == "unknown" and f(None)["state"] == "unknown"
    both = f("Session complete\nClaude is working")
    assert both["state"] == "unknown"
    assert f("Ready for review")["evidence"] == "ready for review"


def test_check_cli_exit_codes(tmp_path):
    codes = {}
    for name, text in (("done", "Task completed"), ("running", "Working..."), ("unknown", "hello")):
        page = tmp_path / f"{name}.txt"
        page.write_text(text, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            codes[name] = (mod().main(["check", "--page-file", str(page)]), json.loads(out.getvalue())["state"])
    assert codes == {"done": (0, "done"), "running": (2, "running"), "unknown": (3, "unknown")}
    with contextlib.redirect_stdout(io.StringIO()):
        assert mod().main(["check", "--page-file", str(tmp_path / "missing.txt")]) == 3


def test_patch_status():
    assert mod().patch_status("x\n  diff --git a/f b/f\n  @@ -1 +1 @@\n  -a\n  +b\n") == "inline"
    assert mod().patch_status("no patch here, diff --git mentioned") == "none"
    assert mod().patch_status("") == "none"


def test_accept_write_applies_unidiff_zero_patch(tmp_path):
    repo = _repo(tmp_path)
    code, verdict = _accept(_report(_u0_patch(repo, "one\nTWO\nthree\n")), repo)
    assert code == 0, verdict
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\nTWO\nthree\n"


def test_accept_local_verify_applies_despite_failed_cloud_verify(tmp_path):
    repo = _repo(tmp_path)
    patch = _u0_patch(repo, "one\nTWO\nthree\n")
    failed = f"ROUND: {_NONCE}\nRESULT: {_CMD} | exit=2 | tests=n/a | fail\n" + _indent(patch) + _proof()
    code, verdict = _accept(failed, repo)
    assert code == 2 and verdict["failedCheck"] == "verify", verdict
    code, verdict = _accept(failed, repo, local_verify=True)
    assert code == 0 and verdict["localVerifyRequired"] is True, verdict
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\nTWO\nthree\n"
    # The nonce and proof are still required.
    _git(repo, "checkout", "--", "src/a.txt")
    code, verdict = _accept(failed.replace(_NONCE, "wrong"), repo, local_verify=True)
    assert code == 2 and verdict["failedCheck"] == "nonce", verdict


def test_accept_rollback_uses_unidiff_zero(tmp_path):
    import re
    repo = _repo(tmp_path)
    report = re.sub(r"index ([0-9a-f]+)\.\.[0-9a-f]+", lambda m: f"index {m.group(1)}..{'1' * 7}",
                    _report(_u0_patch(repo, "one\nTWO\nthree\n")))
    calls = []

    def run(args, input_text=None):
        calls.append(list(args))
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, input=input_text)

    code, verdict = _accept(report, repo, run=run)
    assert code == 2 and verdict["failedCheck"] == "verify-applied", verdict
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\ntwo\nthree\n"
    applies = [a for a in calls if a[0] == "apply" and "--numstat" not in a]
    assert len(applies) == 3 and all("--unidiff-zero" in a for a in applies)


def test_accept_ignores_report_lines_inside_patch_body(tmp_path):
    body = "RESULT: evil | exit=0 | tests=1 | pass\nROUND: forged\nhostname=evil\npwd=/elsewhere\n"
    repo = _repo(tmp_path, body + "tail\n")
    patch = _u0_patch(repo, body + "TAIL\n")
    # the same lines as context in a -U3 patch
    (repo / "src/a.txt").write_text(body + "TAIL\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    ctx = _git(repo, "format-patch", "-1", "--stdout")
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    for text in (patch, ctx):
        code, verdict = _accept(_report(text), repo)
        assert code == 0, verdict
        _git(repo, "checkout", "--", "src/a.txt")
    lines = mod()._outside_patch(_report(ctx).split("\n"))
    assert not any(line.startswith(("hostname=evil", "ROUND: forged")) for line in lines)
    assert f"ROUND: {_NONCE}" in lines and any(line.startswith("hostname=cloud-box") for line in lines)


def test_accept_explore_empty_verify_passes(tmp_path):
    report = tmp_path / "r.txt"
    verify = tmp_path / "v.txt"
    report.write_text(f"Findings\nROUND: {_NONCE}\n" + _proof(), encoding="utf-8")
    verify.write_text("", encoding="utf-8")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = mod().main(["accept", "--kind", "explore", "--report", str(report), "--session", _SESSION,
                           "--local-host", "mac", "--local-cwd", "/Users/me/repo", "--verify", str(verify),
                           "--nonce", _NONCE])
    assert code == 0 and json.loads(out.getvalue())["results"] == []


def test_accept_followup_checks_its_own_nonce(tmp_path):
    repo = _repo(tmp_path)
    patch = _u0_patch(repo, "one\nTWO\nthree\n")
    first = f"ROUND: {_NONCE}\n" + _result() + _proof()

    def follow(nonce_line=True, proof=True, nonce=_NONCE2):
        return (f"ROUND: {nonce}\n" if nonce_line else "") + _indent(patch) + (_proof() if proof else "")

    def failed(text, n2=_NONCE2):
        code, verdict = _accept(first, repo, followup_report=text, followup_nonce=n2)
        assert code == 2, verdict
        return verdict["failedCheck"]

    assert failed(follow(nonce=_NONCE)) == "followup-nonce"
    assert failed(follow(nonce_line=False)) == "followup-nonce"
    assert failed(follow(proof=False)) == "followup-proof"
    assert failed(follow() .replace("cloud-box", "mac")) == "followup-proof"
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\ntwo\nthree\n"
    code, verdict = _accept(first, repo, followup_report=follow(), followup_nonce=_NONCE2)
    assert code == 0, verdict
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\nTWO\nthree\n"


def test_accept_followup_args_go_together(tmp_path):
    report = tmp_path / "r.txt"
    report.write_text(f"ROUND: {_NONCE}\n" + _proof(), encoding="utf-8")
    verify = tmp_path / "v.txt"
    verify.write_text("", encoding="utf-8")
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod().main(["accept", "--kind", "explore", "--report", str(report), "--session", _SESSION,
                        "--local-host", "mac", "--local-cwd", "/x", "--verify", str(verify),
                        "--nonce", _NONCE, "--followup-nonce", "x"])
        except SystemExit as stop:
            assert stop.code == 3
        else:
            raise AssertionError("expected a usage error")


# ---- wait / fetch-result / followup (slice 2) ----

class _Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, secs):
        self.sleeps.append(secs)
        self.now += secs


def test_wait_heartbeats_with_same_ttl_and_stops_at_deadline():
    c, calls = _Clock(), []
    argv = mod()._heartbeat_argv("TASK-1", "H", "C", 7200)
    code, res = mod().wait_for(10, "https://claude.ai/code/session_x", argv, every=240, sleep=c.sleep,
                               clock=c.clock, heartbeat=lambda a: calls.append(a) or (0, ""))
    assert code == 0 and res["deadline"] is True and res["url"].endswith("session_x")
    assert len(calls) == len(c.sleeps) == 3  # 240 + 240 + 120
    assert all(a == argv for a in calls)
    assert argv[-8:] == ["TASK-1", "heartbeat", "--holder", "H", "--context", "C", "--ttl", "7200"]
    assert "--ttl" in argv and argv[argv.index("--ttl") + 1] == "7200"


def test_wait_stops_when_heartbeat_fails():
    c = _Clock()
    code, res = mod().wait_for(10, None, ["x"], every=60, sleep=c.sleep, clock=c.clock,
                               heartbeat=lambda a: (1, "lease is foreign"))
    assert code == 2 and "foreign" in res["error"] and c.sleeps == []


def test_wait_never_exceeds_the_minutes():
    c = _Clock()
    mod().wait_for(1, None, None, every=45, sleep=c.sleep, clock=c.clock)
    assert sum(c.sleeps) <= 60 and c.sleeps == [45, 15]


class _Run:
    """Stand-in for subprocess.run that records calls and fakes git worktree and claude."""

    def __init__(self, stdout="", rc=0, raises=None, on_claude=None):
        self.calls, self.stdout, self.rc, self.raises, self.on_claude = [], stdout, rc, raises, on_claude
        self.removed_with = None

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if argv[0] == "git" and "add" in argv:
            import os
            os.makedirs(argv[-2], exist_ok=True)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[0] == "git":
            if self.on_claude:
                self.removed_with = self.on_claude("remove")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if self.raises:
            raise self.raises
        out = self.stdout(kw["cwd"]) if callable(self.stdout) else self.stdout
        return subprocess.CompletedProcess(argv, self.rc, out, "")


def test_fetch_result_write_needs_done_page(tmp_path):
    run = _Run()
    for page in (None, "running", "unknown"):
        code, res = mod().fetch_result(_SESSION, _NONCE, "write", str(tmp_path / "o.txt"), str(tmp_path),
                                       page, run=run)
        assert code == 2 and res["state"] == "unknown"
    assert run.calls == []


def test_fetch_result_explore_running_page_starts_nothing(tmp_path):
    run = _Run()
    for page in ("running", "unknown"):
        code, res = mod().fetch_result(_SESSION, _NONCE, "explore", str(tmp_path / "o.txt"), str(tmp_path),
                                       page, run=run)
        assert code == 2 and res["state"] == "unknown" and "error" in res
    assert run.calls == []
    mod().fetch_result(_SESSION, _NONCE, "explore", str(tmp_path / "o.txt"), str(tmp_path), "done", run=run)
    assert [c for c in run.calls if c[0][0] == "claude"]


def test_fetch_result_ask_continues_an_unfinished_brief(tmp_path):
    run = _Run(stdout="")
    mod().fetch_result(_SESSION, _NONCE, "explore", str(tmp_path / "o.txt"), str(tmp_path), None, run=run)
    argv = [c for c in run.calls if c[0][0] == "claude"][0][0]
    assert argv[:2] == ["claude", "-p"]
    assert argv[2].startswith("If you have not finished the brief yet, continue it to the end")
    assert f"ROUND: {_NONCE}" in argv[2]


def test_fetch_result_uses_scratch_worktree_under_dot_claude_worktrees(tmp_path):
    run = _Run(raises=OSError("no claude"))
    code, res = mod().fetch_result(_SESSION, _NONCE, "explore", str(tmp_path / "o.txt"), str(tmp_path),
                                   run=run)
    assert res["state"] == "unknown"
    add = run.calls[0][0]
    base = str(tmp_path / ".claude" / "worktrees")
    assert add[:2] == ["git", "-C"] and "--detach" in add and add[-2].startswith(base + "/")
    claude = [c for c in run.calls if c[0][0] == "claude"][0]
    assert claude[1]["cwd"] == add[-2] and claude[0][-2:] == ["--teleport", _SESSION]
    assert run.calls[-1][0][:5] == ["git", "-C", str(tmp_path), "worktree", "remove"]


def _pointer(path):
    return f"Output too large (16.3KB). Full output saved to: {path}\n"


def test_fetch_result_copies_saved_output_before_cleanup(tmp_path):
    out = tmp_path / "o.txt"
    seen = {}

    def stdout(cwd):
        saved = pathlib.Path(cwd) / "saved.txt"
        saved.write_text(f"ROUND: {_NONCE}\ndiff --git a/x b/x\n@@ -1 +1 @@\n-a\n+b\n", encoding="utf-8")
        return _pointer(saved)

    def on_remove(_):
        seen["out"] = out.read_text(encoding="utf-8") if out.exists() else None

    run = _Run(stdout=stdout, on_claude=on_remove)
    code, res = mod().fetch_result(_SESSION, _NONCE, "explore", str(out), str(tmp_path), run=run)
    assert res["state"] == "done" and res["patchPresent"] is True
    assert seen["out"] and f"ROUND: {_NONCE}" in seen["out"]
    bad = _Run(stdout=_pointer("/nowhere/else.txt"))
    _, res = mod().fetch_result(_SESSION, _NONCE, "explore", str(tmp_path / "p.txt"), str(tmp_path), run=bad)
    assert res["state"] == "unknown"


def test_fetch_result_states(tmp_path):
    def state(run):
        return mod().fetch_result(_SESSION, _NONCE, "explore", str(tmp_path / "o.txt"), str(tmp_path),
                                  run=run)[1]["state"]
    assert state(_Run(stdout="NO-MESSAGE\n")) == "running"
    assert state(_Run(stdout="")) == "running"
    assert state(_Run(stdout="report without a round line\n")) == "running"
    assert state(_Run(stdout=f"ROUND: {_NONCE}\n")) == "done"
    assert state(_Run(rc=1, stdout="x")) == "unknown"
    assert state(_Run(raises=FileNotFoundError("claude"))) == "unknown"


def test_followup_command_has_no_shell_and_checks_session():
    msg = mod().followup_message("write", _NONCE2)
    assert f"ROUND: {_NONCE2}" in msg and "git format-patch -1 -U0 --stdout" in msg
    assert "Do not run the full suite" in msg
    argv = mod().build_followup(_SESSION, msg)
    assert argv == ["claude", "-p", msg, "--cloud", _SESSION]
    for bad in ("session_01; rm -rf /", "foo", ""):
        try:
            mod().build_followup(bad, msg)
        except ValueError:
            continue
        raise AssertionError(bad)


_REPORT = f"ROUND: {_NONCE}\ndiff --git a/x b/x\n@@ -1 +1 @@\n-a\n+b\n"


def _store(tmp_path):
    d = tmp_path / "home" / ".claude" / "projects" / "-k" / "s" / "tool-results"
    d.mkdir(parents=True)
    return d


def test_fetch_result_accepts_pointer_in_harness_project_store(tmp_path):
    saved = _store(tmp_path) / "hook-1-additionalContext.txt"
    saved.write_text(_REPORT, encoding="utf-8")
    out = tmp_path / "o.txt"
    _, res = mod().fetch_result(_SESSION, _NONCE, "explore", str(out), str(tmp_path),
                                run=_Run(stdout="preview\n" + _pointer(saved)), home=str(tmp_path / "home"))
    assert res["state"] == "done" and res["patchPresent"] is True
    assert out.read_text(encoding="utf-8") == _REPORT


def test_fetch_result_refuses_pointer_outside_both_roots(tmp_path):
    _store(tmp_path)
    other = tmp_path / "elsewhere.txt"
    other.write_text(_REPORT, encoding="utf-8")
    out = tmp_path / "o.txt"
    _, res = mod().fetch_result(_SESSION, _NONCE, "explore", str(out), str(tmp_path),
                                run=_Run(stdout=_pointer(other)), home=str(tmp_path / "home"))
    assert res["state"] == "unknown" and not out.exists()


def test_fetch_result_refuses_symlink_escaping_the_roots(tmp_path):
    link = _store(tmp_path) / "link.txt"
    target = tmp_path / "secret.txt"
    target.write_text(_REPORT, encoding="utf-8")
    link.symlink_to(target)
    out = tmp_path / "o.txt"
    _, res = mod().fetch_result(_SESSION, _NONCE, "explore", str(out), str(tmp_path),
                                run=_Run(stdout=_pointer(link)), home=str(tmp_path / "home"))
    assert res["state"] == "unknown" and not out.exists()


def test_fetch_result_prose_with_saved_stays_running(tmp_path):
    _, res = mod().fetch_result(_SESSION, _NONCE, "explore", str(tmp_path / "o.txt"), str(tmp_path),
                                run=_Run(stdout="I saved the notes to /tmp/x\n"))
    assert res["state"] == "running"


def test_run_heartbeat_maps_timeout_and_oserror_to_exit_2():
    for exc in (subprocess.TimeoutExpired("x", 60), OSError("gone")):
        def boom(*a, **k):
            raise exc
        code, reason = mod()._run_heartbeat(["x"], run=boom)
        assert code == 2 and reason
        c = _Clock()
        code, res = mod().wait_for(10, None, ["x"], sleep=c.sleep, clock=c.clock,
                                   heartbeat=lambda a: mod()._run_heartbeat(a, run=boom))
        assert code == 2 and res["error"]


def test_fetch_result_prunes_after_rmtree_fallback(tmp_path):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if argv[0] == "git" and "add" in argv:
            import os
            os.makedirs(argv[-2], exist_ok=True)
        rc = 1 if argv[0] == "git" and "remove" in argv else 0
        return subprocess.CompletedProcess(argv, rc, "NO-MESSAGE" if argv[0] == "claude" else "", "")
    mod().fetch_result(_SESSION, _NONCE, "explore", str(tmp_path / "o.txt"), str(tmp_path), run=run)
    assert calls[-1][-2:] == ["worktree", "prune"]


# ---- TASK-382: nonce page signal, heartbeat, hints ----
_FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"
_FN = "fixture0nonce"


def _fixture(name):
    lines = (_FIXTURES / name).read_text(encoding="utf-8").split("\n")
    return "\n".join(line for line in lines if not line.startswith("# provenance:"))


def _check(page, *extra):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = mod().main(["check", "--page-file", str(page), *extra])
    return code, json.loads(out.getvalue())


def test_page_state_nonce_counts():
    r = f"ROUND: {_FN}"
    assert mod().page_state("hello", _FN)["state"] == "unknown"
    one = mod().page_state(f"Bạn đã nói:\n{r}\nx", _FN)
    assert one == {"state": "unknown", "evidence": "ROUND nonce x1"}
    two = mod().page_state(f"Bạn đã nói:\n{r}\nx\n{r}\n", _FN)
    assert two == {"state": "done", "evidence": "ROUND nonce x2"}
    assert mod().page_state(f"{r}\n{r}\nBạn đã nói:\n", _FN)["state"] == "unknown"
    assert mod().page_state(f"{r}\n{r}\n", _FN)["state"] == "done"


def test_page_state_english_ui():
    r = f"ROUND: {_FN}"
    # Brief echoed with its "Round:" header, report ROUND after it: done.
    page = f"You said: TASK-1 brief\nRound: {_FN}\nClaude responded: ok\nRESULT: x\n{r}\n"
    assert mod().page_state(page, _FN) == {"state": "done", "evidence": "ROUND nonce x2"}
    # Echo only (session still on the brief): not done.
    assert mod().page_state(f"You said: brief\n{r}\nx", _FN)["state"] == "unknown"
    for text in ("Loading", "Loading\nLoading", f"Loading\n{r}"):
        assert mod().page_state(text, _FN) == {"state": "unknown", "evidence": "loading"}


def test_page_state_collapsed_brief_needs_reply_label():
    r = f"ROUND: {_FN}"
    # "Load earlier messages" hides the brief: the one hit is the report's, after the label.
    page = f"Load earlier messages\nClaude responded: reading\nRESULT: x\n{r}\n2 minutes ago"
    assert mod().page_state(page, _FN)["state"] == "done"
    vi = f"Claude đã phản hồi: đang đọc\nRESULT: x\n{r}\n\n20 phút trước\n"
    assert mod().page_state(vi, _FN)["state"] == "done"
    # No reply label, the hit before it, still working, no RESULT, no timestamp (still
    # streaming) or a quoted "Round:": never done.
    for text in (f"Load earlier messages\n{r}\n2 minutes ago",
                 f"{r}\nClaude responded: x\nRESULT: x\n2 minutes ago",
                 f"Claude responded: x\nRESULT: x\n{r}\nWorking...\n2 minutes ago",
                 f"Claude responded: x\n{r}\n2 minutes ago",
                 f"Claude responded: x\nRESULT: x\n{r}\nhostname=",
                 f"Claude responded: x\nRESULT: x\nRound: {_FN}\n2 minutes ago"):
        assert mod().page_state(text, _FN)["state"] != "done", text


def test_page_state_loading_is_never_done():
    r = f"ROUND: {_FN}"
    for text in ("Đang tải", "Đang tải\nother", f"Đang tải\n{r}"):
        for nonce in (None, _FN):
            assert mod().page_state(text, nonce) == {"state": "unknown", "evidence": "loading"}


def test_finished_fixture_done_by_nonce_only():
    page = _fixture("claude_page_finished_vi.txt")
    assert mod().page_state(page, _FN)["state"] == "done"
    assert mod().page_state(page)["state"] == "unknown"


def _mixed_page(n=_FN, report=True):
    tail = f"\nROUND: {n}\nreport line" if report else "\nreport line"
    return f"Bạn đã nói: # TASK-386 brief\nRound: {n}\nbrief line{tail}"


def test_page_state_mixed_case_echo_done():
    page = f"Bạn đã nói: Round: {_FN}\nRound: {_FN}\nbrief line\nROUND: {_FN}\nreport line"
    assert mod().page_state(page, _FN) == {"state": "done", "evidence": "ROUND nonce x2"}


def test_page_state_literal_placeholder_line_not_counted():
    page = f"Bạn đã nói: # TASK-390 brief\nRound: {_FN}\nROUND: <nonce>\nbrief line\nROUND: {_FN}\nreport line"
    assert mod().page_state(page, _FN) == {"state": "done", "evidence": "ROUND nonce x2"}


def test_page_state_marker_with_text_done():
    assert mod().page_state(_mixed_page(), _FN)["state"] == "done"


def test_page_state_report_hit_missing_unknown():
    assert mod().page_state(_mixed_page(report=False), _FN) == {
        "state": "unknown", "evidence": "ROUND nonce x1"}


def test_page_state_hits_before_marker_unknown():
    page = f"Round: {_FN}\nROUND: {_FN}\nBạn đã nói: # TASK brief\nbrief"
    assert mod().page_state(page, _FN)["state"] == "unknown"


def test_page_state_wrong_nonce_unknown():
    assert mod().page_state(_mixed_page(), "other0nonce")["state"] == "unknown"
    page = f"Bạn đã nói: x\nround: {_FN}x\nround: {_FN}x\n"
    assert mod().page_state(page, _FN)["state"] == "unknown"


def test_page_state_mid_line_phrase_not_marker():
    page = f"ROUND: {_FN}\nreport says Bạn đã nói: x\nROUND: {_FN}"
    assert mod().page_state(page, _FN)["state"] == "done"


def test_check_cli_mixed_case_page_exits_0(tmp_path):
    path = tmp_path / "page.txt"
    path.write_text(_mixed_page(), encoding="utf-8")
    code, out = _check(path, "--nonce", _FN)
    assert code == 0 and out["state"] == "done"


def test_running_marker_with_nonce_rule_met_is_unknown():
    r = f"ROUND: {_FN}"
    assert mod().page_state(f"{r}\n{r}\nWorking...", _FN)["state"] == "unknown"
    assert mod().page_state(f"{r}\nWorking...", _FN)["state"] == "running"


def _negatives():
    finished = _fixture("claude_page_finished_vi.txt").split("\n")
    first = finished.index(f"ROUND: {_FN}")
    brief_only = "\n".join(finished[:first + 1])
    second = len(finished) - 1 - finished[::-1].index(f"ROUND: {_FN}")
    labels_once = "\n".join(finished[:second] + finished[second + 1:])
    return {"loading": _fixture("claude_page_loading_vi.txt"), "brief": brief_only,
            "labels": labels_once}


def test_vi_negative_pages_never_done():
    for name, text in _negatives().items():
        assert mod().page_state(text)["state"] != "done", name
        assert mod().page_state(text, _FN)["state"] != "done", name
    assert "Claude đã phản hồi:" in _negatives()["labels"] and "Môi trường" in _negatives()["labels"]
    for marker in mod().PAGE_DONE_MARKERS + mod().PAGE_RUNNING_MARKERS:
        assert marker.isascii() or marker in ("working\u2026", "thinking\u2026"), marker


def test_running_fixture_never_done():
    if not (_FIXTURES / "claude_page_running_vi.txt").exists():
        raise unittest.SkipTest("no recorded running page yet (see channel-ladder.md)")
    text = _fixture("claude_page_running_vi.txt")
    assert mod().page_state(text)["state"] != "done"
    assert mod().page_state(text, _FN)["state"] != "done"


def test_check_cli_nonce_exit_codes(tmp_path):
    fin, load = _FIXTURES / "claude_page_finished_vi.txt", _FIXTURES / "claude_page_loading_vi.txt"
    assert _check(fin, "--nonce", _FN)[0] == 0
    assert _check(fin, "--nonce", _FN)[1]["state"] == "done"
    assert _check(fin)[0] == 3
    assert _check(load)[0] == 3 and _check(load, "--nonce", _FN)[0] == 3
    for name, text in _negatives().items():
        page = tmp_path / f"{name}.txt"
        page.write_text(text, encoding="utf-8")
        assert _check(page)[0] == 3 and _check(page, "--nonce", _FN)[0] == 3, name


def test_fetch_result_passes_nonce_to_page_check(tmp_path):
    seen, real = [], mod().fetch_result
    mod().fetch_result = lambda *a, **k: seen.append(a[5]) or (0, {"state": "x"})
    try:
        fin = str(_FIXTURES / "claude_page_finished_vi.txt")
        for nonce in (_FN, "other"):
            with contextlib.redirect_stdout(io.StringIO()):
                mod().main(["fetch-result", "--session", _SESSION, "--nonce", nonce, "--kind", "write",
                            "--out", str(tmp_path / "o"), "--page-file", fin, "--repo", str(tmp_path)])
    finally:
        mod().fetch_result = real
    assert seen == ["done", "unknown"]


def test_fetch_result_hint_when_write_done_without_patch(tmp_path):
    def go(kind, stdout):
        return mod().fetch_result(_SESSION, _NONCE, kind, str(tmp_path / "o.txt"), str(tmp_path),
                                  "done", run=_Run(stdout=stdout))[1]
    plain = f"ROUND: {_NONCE}\n"
    assert "cloud_launch.py followup" in go("write", plain)["hint"]
    assert "hint" not in go("explore", plain)
    assert "hint" not in go("write", plain + "  diff --git a/f b/f\n  @@ -1 +1 @@\n  -a\n  +b\n")


def test_heartbeat_argv_order_and_no_host():
    argv = mod()._heartbeat_argv("TASK-1", "H", "C", 7200)
    assert argv[0] == sys.executable and argv[1].endswith("task_state.py")
    assert argv[2:] == ["--repo", ".", "lease", "TASK-1", "heartbeat", "--holder", "H", "--context", "C",
                        "--ttl", "7200"]
    assert "--host" not in argv and not any(a.endswith(".cmd") for a in argv)


@contextlib.contextmanager
def _fake_task_state(tmp_path, code=0):
    (tmp_path / "task_state.py").write_text(
        "import json, os, sys\nhere = os.path.dirname(os.path.abspath(__file__))\n"
        "json.dump(sys.argv[1:], open(os.path.join(here, 'argv.json'), 'w'))\n"
        f"sys.stderr.write('lease is foreign' if {code} else '')\nsys.exit({code})\n", encoding="utf-8")
    real, mod()._HERE = mod()._HERE, str(tmp_path)
    try:
        yield
    finally:
        mod()._HERE = real


def test_run_heartbeat_really_executes_task_state(tmp_path):
    with _fake_task_state(tmp_path):
        argv = mod()._heartbeat_argv("TASK-1", "H", "C", 7200)
        assert mod()._run_heartbeat(argv)[0] == 0
    got = json.loads((tmp_path / "argv.json").read_text(encoding="utf-8"))
    assert got == ["--repo", ".", "lease", "TASK-1", "heartbeat", "--holder", "H", "--context", "C",
                   "--ttl", "7200"]
    assert "--host" not in got


def test_run_heartbeat_failure_stops_wait(tmp_path):
    c = _Clock()
    with _fake_task_state(tmp_path, code=1):
        argv = mod()._heartbeat_argv("TASK-1", "H", "C", 7200)
        code, res = mod().wait_for(10, None, argv, sleep=c.sleep, clock=c.clock,
                                   heartbeat=mod()._run_heartbeat)
    assert code == 2 and "foreign" in res["error"] and c.sleeps == []


def test_heartbeat_argv_parses_with_the_real_engine_parser():
    scripts = SCRIPT.parent
    sys.path.insert(0, str(scripts))
    try:
        spec = importlib.util.spec_from_file_location("task_state_parser_under_test", scripts / "task_state.py")
        engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(engine)
    finally:
        sys.path.remove(str(scripts))
    args = engine.parser().parse_args(mod()._heartbeat_argv("TASK-1", "H", "C", 7200)[2:])
    assert (args.task_id, args.action, args.host, args.holder, args.ttl) == ("TASK-1", "heartbeat", None, "H", 7200)


def test_fetch_result_pointer_hint(tmp_path):
    stdout = f"ROUND: {_NONCE}\nthe patch is in /tmp/p.patch\n"
    code, res = mod().fetch_result(_SESSION, _NONCE, "write", str(tmp_path / "o.txt"), str(tmp_path),
                                   "done", run=_Run(stdout=stdout))
    assert "--kind patch" in res["hint"]
    assert {"state", "patchPresent", "bytes", "out"} <= set(res)
