"""`task_state.py cloud brief`: the engine builds the cloud brief from the task itself (TASK-359).

Each case uses a throwaway repo with a real task, a spec, a plan and two review files.
"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import (SCRIPT, init_temp_repo, install_fake_github_identity,
                                     run_cli)

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
RUNNER = SCRIPTS / "run_tests.py"
BRANCH = "tmtelectronic/axon/TASK-1-canonical-branch"

SPEC = """# Spec
Background nobody needs.

## Requirements
REQ-ALPHA retry three times.

### Detail
DETAIL-NESTED keep this.

## Non-goals
NONGOAL-SKIPPED text.

## Design decisions
DESIGN-BETA use backoff.
"""
PLAN = """# Plan
PLAN-GAMMA step one touches tests/test_upload.py.

## Step 2
PLAN-DELTA second step.
"""
REVIEW_ONE = [
    {"id": "A", "summary": "FIND-A old critical", "severity": "Critical", "status": "open"},
    {"id": "C1", "summary": "FIND-C1 critical open", "severity": "Critical", "status": "open"},
    {"id": "I1", "summary": "FIND-I1 important open", "severity": "Important", "status": "open"},
    {"id": "N1", "summary": "FIND-N1 no severity", "status": "open"},
    {"id": "M1", "summary": "FIND-M1 minor open", "severity": "Minor", "status": "open"},
    {"id": "X1", "summary": "FIND-X1 closed critical", "severity": "Critical", "status": "closed"},
]
REVIEW_TWO = [
    {"id": "A", "summary": "FIND-A now closed", "severity": "Critical", "status": "closed"},
    {"id": "B", "summary": "FIND-B new important", "severity": "Important", "status": "open"},
]


def write_review(reviews, name, findings):
    reviews.mkdir(parents=True, exist_ok=True)
    body = json.dumps(findings, indent=2)
    (reviews / name).write_text(
        f"---\nreviewId: {name}\nverdict: CHANGES_REQUIRED\n---\n\n## Findings\n\n```json\n{body}\n```\n",
        encoding="utf-8")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


class Fixture:
    def __init__(self, tmp_path, scope="src/upload.py", spec=SPEC, plan=PLAN, runner=False):
        self.repo = init_temp_repo(tmp_path, "repo")
        self.env = install_fake_github_identity(self.repo)
        self.env["AXON_KIT_HOME"] = str(tmp_path / "home")
        self.task_base = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "later.txt").write_text("later")
        git(self.repo, "add", "later.txt")
        git(self.repo, "commit", "-q", "-m", "later")
        self.default_tip = git(self.repo, "rev-parse", "HEAD")
        self.tid = run_cli(self.repo, "create", "--title", "Retry uploads", "--type", "feature",
                           "--file-scope", scope, env=self.env).strip()
        state_file = self.repo / ".planning" / "state.json"
        state = json.loads(state_file.read_text())
        task = next(t for t in state["tasks"] if t["id"] == self.tid)
        task["workspace"]["baseSha"] = self.task_base
        task["workspace"]["branch"] = BRANCH
        state_file.write_text(json.dumps(state, indent=2))
        self.dir = self.repo / ".planning" / "tasks" / self.tid
        if spec is not None:
            (self.dir / "spec.md").write_text(spec)
        if plan is not None:
            (self.dir / "plan.md").write_text(plan)
        write_review(self.dir / "reviews", "REVIEW-20260101-000000000001-code.md", REVIEW_ONE)
        write_review(self.dir / "reviews", "REVIEW-20260102-000000000001-code.md", REVIEW_TWO)
        if runner:
            scripts = self.repo / "plugins" / "axon" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "run_tests.py").write_text("")
        self.out = self.repo / "brief.md"
        self.verify_out = self.repo / "verify.txt"

    def set_workspace(self, **fields):
        state_file = self.repo / ".planning" / "state.json"
        state = json.loads(state_file.read_text())
        task = next(t for t in state["tasks"] if t["id"] == self.tid)
        for key, value in fields.items():
            if value is None:
                task["workspace"].pop(key, None)
            else:
                task["workspace"][key] = value
        state_file.write_text(json.dumps(state, indent=2))

    def brief(self, kind="write", check=True, extra=()):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "cloud", "brief", self.tid,
             "--kind", kind, "--out", str(self.out), "--verify-out", str(self.verify_out), *extra],
            capture_output=True, text=True, env=self.env)
        if check:
            assert proc.returncode == 0, proc.stderr or proc.stdout
        return proc

    def text(self):
        return self.out.read_text()


def test_brief_picks_sources(tmp_path):
    fx = Fixture(tmp_path, runner=True)
    git(fx.repo, "checkout", "-q", "-b", "somewhere-else")
    fx.brief()
    text = fx.text()
    for wanted in ("FIND-C1", "FIND-I1", "FIND-B", "FIND-N1"):
        assert wanted in text, wanted
    # a later review file wins: A is closed there, so neither of its texts appears
    for unwanted in ("FIND-A", "FIND-X1", "FIND-M1"):
        assert unwanted not in text, unwanted
    assert fx.task_base in text and fx.default_tip not in text
    assert BRANCH in text and "somewhere-else" not in text
    for body in ("REQ-ALPHA", "DETAIL-NESTED", "DESIGN-BETA", "PLAN-GAMMA", "PLAN-DELTA"):
        assert body in text, body
    assert "NONGOAL-SKIPPED" not in text and "Background nobody needs" not in text


def test_brief_fields_and_header(tmp_path):
    fx = Fixture(tmp_path, scope="src/upload.py,tests/test_upload.py", runner=True)
    out = json.loads(fx.brief().stdout)
    text = fx.text()
    lines = text.splitlines()
    assert lines[0] == f"# {fx.tid}: Retry uploads (write)"
    assert f"Task: {fx.tid}" in lines
    assert f"Base: {fx.task_base} (task)" in lines
    assert f"Round: {out['nonce']}" in lines
    order = [text.index(h) for h in ("REQ-ALPHA", "PLAN-GAMMA", "## Findings", "## Scope",
                                     "## Steps", "## Verify", "## Rules", "## Return")]
    assert order == sorted(order)
    assert "- `src/upload.py`" in text and "- `tests/test_upload.py`" in text
    assert f"`{BRANCH}`" in text
    assert "planning directory was not delivered" in text.lower()
    # explore: read-only steps, no branch
    fx.brief(kind="explore")
    explore = fx.text()
    assert "(explore)" in explore.splitlines()[0] and "git format-patch" not in explore
    assert "Do not modify, create or delete any file" in explore
    # missing spec / plan are left out and the header says so
    (fx.dir / "spec.md").unlink()
    (fx.dir / "plan.md").unlink()
    fx.brief()
    bare = fx.text()
    assert "REQ-ALPHA" not in bare and "PLAN-GAMMA" not in bare
    assert "Spec: not available" in bare and "Plan: not available" in bare


def test_brief_without_spec_carries_the_task_md_scope(tmp_path):
    # TASK-581: a fast-track task has no spec.md; its task.md Scope must reach the worker.
    fx = Fixture(tmp_path, spec=None, plan=None)
    fx.brief(kind="explore")
    assert "Spec: not available" in fx.text()  # "- To be confirmed." is not a scope
    task_md = fx.dir / "task.md"
    task_md.write_text(task_md.read_text().replace("- To be confirmed.", "Move SCOPE-OMEGA into the uploader."))
    fx.brief(kind="explore")
    text = fx.text()
    assert "SCOPE-OMEGA" in text and "No spec.md" in text
    assert "Spec: not available" not in text


def test_brief_default_base_and_unset_branch(tmp_path):
    fx = Fixture(tmp_path, runner=True)
    fx.set_workspace(baseSha=None)
    fx.brief()
    assert f"Base: {fx.default_tip} (default)" in fx.text()
    fx.set_workspace(branch=None)
    proc = fx.brief(check=False)
    assert proc.returncode == 2 and "branch" in proc.stderr
    assert fx.brief(kind="explore", check=False).returncode == 0


def test_brief_verb_outputs(tmp_path):
    fx = Fixture(tmp_path, scope="src/upload.py", runner=True)
    out = json.loads(fx.brief().stdout)
    assert sorted(out) == ["baseSha", "baseSource", "localVerify", "nonce", "verifyCount"]
    assert out["baseSha"] == fx.task_base and out["baseSource"] == "task"
    commands = fx.verify_out.read_text().splitlines()
    # the plan names no existing test file: no bare runner call (it exits 2)
    assert out["verifyCount"] == len(commands) == 1
    assert "python3 plugins/axon/scripts/run_tests.py" not in commands
    assert commands == ["python3 plugins/axon/scripts/prose_budget.py --json"]
    assert len(out["localVerify"]) == 1
    assert out["localVerify"][0].startswith(
        "python3 plugins/axon/scripts/run_tests.py affected --changed src/upload.py")
    verify_block = fx.text().split("## Verify\n", 1)[1].split("\n## ", 1)[0]
    assert [line[3:-1] for line in verify_block.strip().splitlines()] == commands
    # an existing named test file keeps the first command
    (fx.repo / "plugins" / "axon" / "tests").mkdir(parents=True)
    (fx.repo / "plugins" / "axon" / "tests" / "test_upload.py").write_text("")
    named = json.loads(fx.brief().stdout)
    assert named["verifyCount"] == 2
    assert fx.verify_out.read_text().splitlines()[0] == (
        "python3 plugins/axon/scripts/run_tests.py plugins/axon/tests/test_upload.py")
    for path in (fx.out, fx.verify_out):
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    # re-running over wider existing files tightens the mode again
    os.chmod(fx.out, 0o644)
    fx.brief()
    assert stat.S_IMODE(os.stat(fx.out).st_mode) == 0o600


def test_cloud_verify_excludes_affected(tmp_path):
    fx = Fixture(tmp_path, scope="src/upload.py", runner=True)
    out = json.loads(fx.brief().stdout)
    assert "affected" not in fx.verify_out.read_text() and "affected --changed" not in fx.text()
    assert any("affected --changed" in c for c in out["localVerify"])
    explore = json.loads(fx.brief(kind="explore").stdout)
    assert explore["verifyCount"] == 1 and len(explore["localVerify"]) == 1


def test_project_rules_follow_policy(tmp_path):
    fx = Fixture(tmp_path, runner=True)
    fx.brief()
    plain = fx.text().split("## Project rules\n", 1)[1].split("\n## ", 1)[0]
    assert "Do not bump any version" in plain
    assert "language" not in plain
    for scope, value in (("lang.comment", "vi"),):
        run_cli(fx.repo, "policy", "rule", "add", "--id", "r-" + scope.replace(".", "-"), "--scope", scope,
                "--op", "lock", "--value", value, "--reason", "test", env=fx.env)
    fx.brief()
    rules = fx.text().split("## Project rules\n", 1)[1].split("\n## ", 1)[0]
    assert "comments in this language: vi." in rules
    assert "end-user strings" not in rules


def test_brief_verb_without_runner(tmp_path):
    fx = Fixture(tmp_path)
    explore = fx.brief(kind="explore")
    assert json.loads(explore.stdout)["verifyCount"] == 0 and fx.verify_out.read_text() == ""
    proc = fx.brief(check=False)
    assert proc.returncode == 2 and "verify" in proc.stderr.lower()


def test_brief_secret_and_bad_scope_exit_2(tmp_path):
    fx = Fixture(tmp_path, spec="## Requirements\ntoken ghp_" + "a" * 36 + "\n", runner=True)
    proc = fx.brief(check=False)
    assert proc.returncode == 2 and "secret" in proc.stderr


def load_runner():
    spec = importlib.util.spec_from_file_location("axon_runner_under_test", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runner_registers_new_test_file():
    runner = load_runner()
    new = "plugins/axon/tests/test_cloud_brief_engine.py"
    assert new in runner.FAST_FILES and new not in runner.SLOW_FILES
    assert runner.IMPACT_MAP[new] == (new,)
    assert new in runner.IMPACT_MAP["plugins/axon/scripts/cloud_launch.py"]
    assert runner.affected_files([new]) == (new,)
    # cloud_brief.py and task_state.py stay unmapped: a mapping would narrow a huge module
    for module in ("cloud_brief.py", "task_state.py"):
        path = f"plugins/axon/scripts/{module}"
        assert path not in runner.IMPACT_MAP, path
        assert runner.affected_files([path]) == runner.ALL_FILES, path


def test_cloud_session_record_get(tmp_path):
    fx = Fixture(tmp_path)

    def cli(*args, ok=True):
        proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(fx.repo), "cloud", "session", *args],
                              capture_output=True, text=True, env=fx.env)
        assert (proc.returncode == 0) == ok, proc.stderr or proc.stdout
        return proc

    state_before = (fx.repo / ".planning" / "state.json").read_text()
    url = "https://claude.ai/code/session_abc123"
    record = ["record", fx.tid, "--session", "session_abc123", "--url", url, "--kind", "write",
              "--nonce", "n1"]
    cli(*record)
    got = json.loads(cli("get", fx.tid, "--json").stdout)["sessions"]
    assert [(e["sessionId"], e["url"], e["kind"], e["nonce"]) for e in got] == [
        ("session_abc123", url, "write", "n1")]
    cli(*record[:-1], "n1", "--round", "2", "--state", "running")
    got = json.loads(cli("get", fx.tid, "--json").stdout)["sessions"]
    assert len(got) == 1 and got[0]["round"] == "2" and got[0]["state"] == "running"
    assert got[0]["state"] == "running"
    cli("record", fx.tid, "--session", "session_new", "--url", url + "2", "--kind", "write", "--nonce", "n")
    got = json.loads(cli("get", fx.tid, "--json").stdout)["sessions"]
    assert [e["state"] for e in got] == ["running", "launched"]
    cli(*record, "--state", "bogus", ok=False)
    cli(*record, "--state", "closed", ok=False)
    cli("close", fx.tid, "--session", "session_new", "--reason", "why")
    stamp = json.loads(cli("get", fx.tid, "--json").stdout)["sessions"][1]["recordedAt"]
    cli("record", fx.tid, "--session", "session_new", "--url", url + "2", "--kind", "write", "--nonce", "n",
        "--state", "running")
    after = json.loads(cli("get", fx.tid, "--json").stdout)["sessions"][1]
    assert after["state"] == "closed" and after["recordedAt"] == stamp
    text = cli("get", fx.tid).stdout
    assert "closedAt=" in text and "closeReason=why" in text
    cli("close", fx.tid, "--session", "session_new")
    data = json.loads((fx.repo / ".planning" / "runtime" / "cloud-sessions.json").read_text())
    data[fx.tid] = data[fx.tid][:1]
    (fx.repo / ".planning" / "runtime" / "cloud-sessions.json").write_text(json.dumps(data))
    cli("record", fx.tid, "--session", "bad id", "--url", url, "--kind", "write", "--nonce", "n", ok=False)
    cli("record", fx.tid, "--session", "session_x1", "--url", "http://evil/x", "--kind", "write",
        "--nonce", "n", ok=False)
    assert len(json.loads(cli("get", fx.tid, "--json").stdout)["sessions"]) == 1
    assert (fx.repo / ".planning" / "runtime" / "cloud-sessions.json").exists()
    assert (fx.repo / ".planning" / "state.json").read_text() == state_before
    assert "session_abc123" not in git(fx.repo, "ls-files", "-z") and \
        "cloud-sessions" not in git(fx.repo, "status", "--porcelain", "--ignored", "--", ".planning/tasks")


def session_cli(fx, *args, ok=True):
    proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(fx.repo), "cloud", "session", *args],
                          capture_output=True, text=True, env=fx.env)
    assert (proc.returncode == 0) == ok, proc.stderr or proc.stdout
    return proc


def session_record(fx, sid, tid=None, state=None):
    extra = ["--state", state] if state else []
    session_cli(fx, "record", tid or fx.tid, "--session", sid, "--url", f"https://claude.ai/code/{sid}",
                "--kind", "write", "--nonce", "n", *extra)


def session_states(fx, tid=None):
    got = json.loads(session_cli(fx, "get", tid or fx.tid, "--json").stdout)["sessions"]
    return {e["sessionId"]: e for e in got}


def registry(fx):
    return fx.repo / ".planning" / "runtime" / "cloud-sessions.json"


def test_cloud_session_scan(tmp_path):
    fx = Fixture(tmp_path)
    other = run_cli(fx.repo, "create", "--title", "Other", "--type", "feature", "--file-scope", "a.py",
                    env=fx.env).strip()
    session_record(fx, "session_b")
    session_record(fx, "session_a", tid=other)
    data = json.loads(registry(fx).read_text())
    data[fx.tid][0]["recordedAt"] = "2026-01-02T00:00:00+00:00"
    data[other][0]["recordedAt"] = "2026-01-01T00:00:00+00:00"
    registry(fx).write_text(json.dumps(data))
    before = (registry(fx).read_bytes(), (fx.repo / ".planning" / "state.json").read_bytes())
    env = fx.env
    fx.env = {**env, "PATH": ""}  # scan never runs claude or chrome
    lines = session_cli(fx, "scan").stdout.splitlines()
    assert [l.split()[1] for l in lines] == ["sessionId=session_a", "sessionId=session_b"]
    assert all("orphan" not in l for l in lines)
    assert session_cli(fx, "scan", fx.tid).stdout.count("session_") == 2  # id + url of one entry
    rows = json.loads(session_cli(fx, "scan", "--json").stdout)["sessions"]
    assert [r["sessionId"] for r in rows] == ["session_a", "session_b"] and rows[0]["orphan"] is False
    fx.env = env
    assert before == (registry(fx).read_bytes(), (fx.repo / ".planning" / "state.json").read_bytes())
    run_cli(fx.repo, "cancel", other, "--reason", "x", env=fx.env)
    session_cli(fx, "close", other)
    run_cli(fx.repo, "cancel", fx.tid, "--reason", "x", env=fx.env)
    assert session_cli(fx, "scan").stdout == ""  # auto-closed
    data = json.loads(registry(fx).read_text())
    data[fx.tid][0]["state"] = "running"  # recover: cancelled task, open session
    registry(fx).write_text(json.dumps(data))
    assert session_cli(fx, "scan").stdout.strip().endswith("orphan")
    session_cli(fx, "close", fx.tid)
    empty = session_cli(fx, "scan")
    assert empty.stdout == ""
    assert json.loads(session_cli(fx, "scan", "--json").stdout) == {"sessions": []}


def test_cloud_session_close(tmp_path):
    fx = Fixture(tmp_path)
    session_record(fx, "session_a")
    session_record(fx, "session_b")
    out = session_cli(fx, "close", fx.tid, "--session", "session_a", "--reason", "done-by-hand").stdout
    assert '"closed": 1' in out and "archive on claude.ai: https://claude.ai/code/session_a" in out
    got = session_states(fx)
    assert got["session_a"]["state"] == "closed" and got["session_a"]["closeReason"] == "done-by-hand"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", got["session_a"]["closedAt"])
    assert got["session_b"]["state"] == "launched"
    session_cli(fx, "close", fx.tid)
    assert session_states(fx)["session_b"]["closeReason"] == "manual"
    snap = registry(fx).read_bytes()
    again = session_cli(fx, "close", fx.tid)
    assert '"closed": 0' in again.stdout and "archive" not in again.stdout
    assert registry(fx).read_bytes() == snap
    session_cli(fx, "close", fx.tid, "--session", "session_zzz", ok=False)
    session_cli(fx, "close", "TASK-9999", ok=False)
    session_cli(fx, "close", fx.tid, "--reason", "bad reason!", ok=False)


def test_cloud_session_auto_close_cancel(tmp_path):
    fx = Fixture(tmp_path)
    session_record(fx, "session_a")
    session_record(fx, "session_b", state="running")
    run_cli(fx.repo, "cancel", fx.tid, "--reason", "x", env=fx.env)
    got = session_states(fx)
    assert {e["state"] for e in got.values()} == {"closed"}
    assert {e["closeReason"] for e in got.values()} == {"task-cancelled"}


def test_cloud_session_auto_close_terminal_reasons(tmp_path):
    # `ship` gates need a full workflow, so drive the shared hook through mutate_task directly.
    fx = Fixture(tmp_path)
    spec = importlib.util.spec_from_file_location("task_state_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SCRIPTS))
    spec.loader.exec_module(mod)
    assert mod._cloud_close_reason({"status": "completed", "result": "no-code-change"}) == "task-done"
    assert mod._cloud_close_reason({"status": "active"}) is None
    for result, status, reason in (("merged", "completed", "task-done"),
                                   ("discarded", "cancelled", "task-discarded")):
        session_record(fx, "session_" + result)

        def apply(task, state, status=status, result=result):
            task["status"], task["result"] = status, result
            if status == "completed":
                task["step"] = "done"

        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            mod.mutate_task(fx.repo, fx.tid, apply, "ship_outcome")
        assert out.getvalue() == "" and "archive on claude.ai" in err.getvalue()
        assert session_states(fx)["session_" + result]["closeReason"] == reason
        state_file = fx.repo / ".planning" / "state.json"
        state = json.loads(state_file.read_text())
        next(t for t in state["tasks"] if t["id"] == fx.tid).update(status="active", result=None)
        state_file.write_text(json.dumps(state, indent=2))


def test_cloud_session_auto_close_registry_fault(tmp_path):
    for variant in ("garbage", "directory"):
        fx = Fixture(tmp_path / variant)
        session_record(fx, "session_a")
        path = registry(fx)
        if variant == "garbage":
            path.write_text("not json")
        else:
            path.unlink()
            path.mkdir()
        proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(fx.repo), "cancel", fx.tid,
                               "--reason", "x"], capture_output=True, text=True, env=fx.env)
        assert proc.returncode == 0, proc.stderr
        assert "warning: cloud session registry" in proc.stderr
        state = json.loads((fx.repo / ".planning" / "state.json").read_text())
        assert next(t for t in state["tasks"] if t["id"] == fx.tid)["status"] == "cancelled"
        if variant == "garbage":
            assert path.read_text() == "not json"


# ---- purposes (TASK-361): head stamp, untracked guard, plan sha ----

def purpose_fixture(tmp_path, runner=True, **kwargs):
    """A fixture whose task branch is checked out in its own registered worktree."""
    fx = Fixture(tmp_path, runner=runner, **kwargs)
    fx.worktree = fx.repo / ".worktrees" / fx.tid
    git(fx.repo, "worktree", "add", "-q", "-b", BRANCH, str(fx.worktree), "HEAD")
    fx.set_workspace(executionScope="worktree", worktree=f".worktrees/{fx.tid}")
    return fx


def purpose_brief(fx, purpose, kind="explore", check=True, extra=()):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(fx.repo), "cloud", "brief", fx.tid,
         "--kind", kind, "--purpose", purpose, "--out", str(fx.out),
         "--verify-out", str(fx.verify_out), *extra],
        capture_output=True, text=True, env=fx.env)
    if check:
        assert proc.returncode == 0, proc.stderr or proc.stdout
    return proc


def test_api_backend_lifts_session_brief_cap(tmp_path):
    # TASK-449: a 50k spec+plan dead-ended plan-review on backend api.
    big_spec = SPEC + "\n" + "requirement line\n" * 1800
    big_plan = PLAN + "\n" + "plan detail line\n" * 1500
    fx = Fixture(tmp_path, spec=big_spec, plan=big_plan)
    proc = purpose_brief(fx, "plan-review", check=False)
    assert proc.returncode == 2 and "limit is 40000" in proc.stderr
    run_cli(fx.repo, "cloud", "set", "--field", "backend", "--value", "api", "--host", "claude",
            env=fx.env)
    assert purpose_brief(fx, "plan-review", check=False,
                         extra=("--host", "codex")).returncode == 2
    purpose_brief(fx, "plan-review", extra=("--host", "claude"))
    assert len(fx.out.read_text()) > 40000


def test_spec_check_carries_owner_answers(tmp_path):
    # TASK-447: answers reach the cloud through the brief; spec.md stays as the cloud wrote it.
    fx = Fixture(tmp_path)
    spec_before = (fx.dir / "spec.md").read_text()
    answers = tmp_path / "answers.md"
    answers.write_text("1. Keep the 30 s bound.\n")
    purpose_brief(fx, "spec-check", extra=("--answers", str(answers)))
    text = fx.out.read_text()
    assert "## Owner answers" in text and "Keep the 30 s bound." in text
    assert (fx.dir / "spec.md").read_text() == spec_before
    proc = purpose_brief(fx, "plan-review", check=False, extra=("--answers", str(answers)))
    assert proc.returncode == 2 and "--answers goes with --purpose spec-check" in proc.stderr


def test_cloud_brief_purpose_review(tmp_path):
    fx = purpose_fixture(tmp_path)
    head = git(fx.worktree, "rev-parse", "HEAD")
    out = json.loads(purpose_brief(fx, "review").stdout)
    assert out["headSha"] == head and out["purpose"] == "review"
    assert "planSha" not in out
    assert f"Head: {head}" in fx.text().splitlines()
    assert "affected" not in fx.verify_out.read_text()
    assert "prose_budget" not in fx.verify_out.read_text()
    assert "ROUND: <nonce>" in fx.text()
    verify = json.loads(purpose_brief(fx, "verify").stdout)
    assert verify["headSha"] == head and verify["purpose"] == "verify"
    assert "prose_budget" in fx.verify_out.read_text()
    assert f"Head: {head}" in fx.text().splitlines()


def test_cloud_brief_purpose_review_primary_scope(tmp_path):
    # A primary task has its branch on the control checkout and no worktree path.
    fx = Fixture(tmp_path, runner=True)
    git(fx.repo, "checkout", "-q", "-b", BRANCH)
    (fx.repo / "work.txt").write_text("work")
    git(fx.repo, "add", "work.txt", "plugins")
    git(fx.repo, "commit", "-q", "-m", "work")
    head = git(fx.repo, "rev-parse", "HEAD")
    fx.set_workspace(executionScope="primary", worktree=None)
    out = json.loads(purpose_brief(fx, "review").stdout)
    assert out["headSha"] == head and out["purpose"] == "review"
    assert f"Head: {head}" in fx.text().splitlines()


def test_cloud_brief_purpose_needs_explore(tmp_path):
    fx = purpose_fixture(tmp_path)
    proc = purpose_brief(fx, "review", kind="write", check=False)
    assert proc.returncode == 2 and "explore" in proc.stderr
    assert not fx.out.exists()


def test_cloud_brief_without_purpose_has_no_new_keys(tmp_path):
    fx = purpose_fixture(tmp_path)
    out = json.loads(fx.brief(kind="explore").stdout)
    assert sorted(out) == ["baseSha", "baseSource", "localVerify", "nonce", "verifyCount"]
    assert "Head:" not in fx.text()


def test_cloud_brief_refuses_untracked_for_review_and_verify(tmp_path):
    fx = purpose_fixture(tmp_path)
    (fx.worktree / "new_file.py").write_text("x = 1\n")
    for purpose in ("review", "verify"):
        proc = purpose_brief(fx, purpose, check=False)
        assert proc.returncode == 2, purpose
        assert "git add" in proc.stderr and "new_file.py" in proc.stderr
    assert purpose_brief(fx, "plan-review", check=False).returncode == 0
    git(fx.worktree, "add", "new_file.py")
    assert purpose_brief(fx, "review", check=False).returncode == 0
    assert purpose_brief(fx, "verify", check=False).returncode == 0


def test_plan_review_json_has_plan_sha(tmp_path):
    fx = purpose_fixture(tmp_path)
    out = json.loads(purpose_brief(fx, "plan-review").stdout)
    state = importlib.util.spec_from_file_location("task_state_under_test", SCRIPT)
    module = importlib.util.module_from_spec(state)
    sys.modules.setdefault("task_state_under_test", module)
    state.loader.exec_module(module)
    assert out["planSha"] == module.plan_md_sha(fx.repo, fx.tid)
    assert "headSha" not in out and out["purpose"] == "plan-review"
    text = fx.text()
    assert "NONGOAL-SKIPPED" in text and "Background nobody needs" in text
    assert "PLAN-DELTA" in text and "FIND-C1" not in text
    assert "Head:" not in text and fx.verify_out.read_text() == (
        "python3 plugins/axon/scripts/prose_budget.py --json\n")
    (fx.dir / "plan.md").unlink()
    proc = purpose_brief(fx, "plan-review", check=False)
    assert proc.returncode == 2 and "plan.md" in proc.stderr



PLAN_OUT = PLAN + "\n**Files:**\n- Modify: `src/upload.py:3`\n- Create: `outside/x.py`\n"


def test_plan_review_brief_lists_out_of_scope_plan_files(tmp_path):
    fx = purpose_fixture(tmp_path / "out", plan=PLAN_OUT)
    purpose_brief(fx, "plan-review")
    after = fx.text().split("## Plan scope check\n", 1)[1].split("\n## ", 1)[0]
    assert "- `outside/x.py`" in after and "src/upload.py" not in after
    fx = purpose_fixture(tmp_path / "none")
    purpose_brief(fx, "plan-review")
    after = fx.text().split("## Plan scope check\n", 1)[1].split("\n## ", 1)[0]
    assert after.rstrip().endswith("- none")
    for purpose in ("spec-check", "review"):
        fx = purpose_fixture(tmp_path / purpose, plan=PLAN_OUT)
        purpose_brief(fx, purpose)
        assert "## Plan scope check" not in fx.text()

# ---- authoring purposes (TASK-375): spec-check and plan-author ----

def set_task(fx, **fields):
    state_file = fx.repo / ".planning" / "state.json"
    state = json.loads(state_file.read_text())
    next(t for t in state["tasks"] if t["id"] == fx.tid).update(fields)
    state_file.write_text(json.dumps(state, indent=2))


def add_changes_events(fx, count, status="CHANGES"):
    with (fx.dir / "events.jsonl").open("a") as fh:
        for _ in range(count):
            fh.write(json.dumps({"type": "plan_review_recorded", "status": status}) + "\n")


def test_plan_author_brief_has_whole_documents_and_no_verify(tmp_path):
    fx = purpose_fixture(tmp_path)
    set_task(fx, fileScope=[])
    out = json.loads(purpose_brief(fx, "plan-author").stdout)
    text = fx.text()
    assert "NONGOAL-SKIPPED" in text and "Background nobody needs" in text and "PLAN-DELTA" in text
    assert "## Scope\nRead-only exploration. Look at these paths first:\n- `.`" in text
    assert fx.verify_out.read_text() == "" and out["localVerify"] == []
    assert out["purpose"] == "plan-author" and out["reviewRounds"] == 0
    assert "headSha" not in out and "planSha" not in out
    assert "FIND-C1" not in text and "Head:" not in text
    spec_check = json.loads(purpose_brief(fx, "spec-check").stdout)
    assert spec_check["purpose"] == "spec-check" and "reviewRounds" not in spec_check
    assert "NONGOAL-SKIPPED" in fx.text()


def test_spec_check_needs_a_spec(tmp_path):
    fx = purpose_fixture(tmp_path)
    (fx.dir / "spec.md").unlink()
    proc = purpose_brief(fx, "spec-check", check=False)
    assert proc.returncode == 2 and "spec.md" in proc.stderr
    assert not fx.out.exists()


def test_plan_author_revision_loop_stops_after_three_rounds(tmp_path):
    fx = purpose_fixture(tmp_path)
    (fx.dir / "plan-review-findings.md").write_text("FINDING-ROUND-TEXT must be fixed.\n")
    set_task(fx, planReview={"status": "PASS"})
    purpose_brief(fx, "plan-author")
    assert "FINDING-ROUND-TEXT" not in fx.text()
    set_task(fx, planReview={"status": "CHANGES"})
    add_changes_events(fx, 1, status="PASS")
    for rounds in (1, 2):
        add_changes_events(fx, 1)
        out = json.loads(purpose_brief(fx, "plan-author").stdout)
        assert out["reviewRounds"] == rounds and "FINDING-ROUND-TEXT" in fx.text()
    add_changes_events(fx, 1)
    proc = purpose_brief(fx, "plan-author", check=False)
    assert proc.returncode == 2 and "fourth round" in proc.stderr
    for purpose in ("spec-check", "plan-review"):
        assert purpose_brief(fx, purpose, check=False).returncode == 0, purpose


def test_plan_author_after_changes_needs_the_findings_file(tmp_path):
    fx = purpose_fixture(tmp_path)
    findings = fx.dir / "plan-review-findings.md"
    findings.unlink(missing_ok=True)
    set_task(fx, planReview={"status": "CHANGES"})
    proc = purpose_brief(fx, "plan-author", check=False)
    assert proc.returncode == 2 and "accept --purpose plan-review --doc-out" in proc.stderr
    assert "plan-review-findings.md" in proc.stderr and not fx.out.exists()
    findings.write_text("  \n")
    assert purpose_brief(fx, "plan-author", check=False).returncode == 2
    for status in ("PASS", None):
        set_task(fx, planReview={"status": status} if status else {})
        assert purpose_brief(fx, "plan-author", check=False).returncode == 0, status


def test_cloud_brief_steps_and_warning(tmp_path):
    fx = Fixture(tmp_path / "a", plan="# Plan\n\n## Step 1\nA.\n\n## Step 3b: Tests\nB.\n", runner=True)
    fx.brief()
    block = fx.out.read_text().split("## Steps", 1)[1].split("## Verify", 1)[0]
    first, one, tb, impl = (block.index(x) for x in (
        "Read the goal", 'Step 1. Do plan "Step 1"', 'Step 3b. Do plan "Step 3b: Tests"', "Implement"))
    assert first < one < tb < impl
    fx = Fixture(tmp_path / "b", plan="Just prose.\n", runner=True)
    proc = fx.brief()
    block = fx.out.read_text().split("## Steps", 1)[1].split("## Verify", 1)[0]
    assert all(f"{n}. " in block for n in "1234") and "Do plan" not in block
    assert proc.stderr == ""
    fx = Fixture(tmp_path / "c", plan="filler line\n" * 4000, runner=True)
    proc = fx.brief(check=False)
    assert proc.returncode == 2 and "plan does not fit" in proc.stderr
    fx = Fixture(tmp_path / "d", plan="# Plan\n\n## Step 1\n" + "body line\n" * 1500, runner=True)
    for i in range(3, 10):
        write_review(fx.dir / "reviews", f"REVIEW-2026020{i}-000000000001-code.md",
                     [{"id": f"F{i}-{j}", "summary": "x" * 300, "severity": "Critical",
                       "status": "open"} for j in range(20)])
    proc = fx.brief(check=False)
    assert proc.returncode == 0, proc.stderr
    warns = [l for l in proc.stderr.splitlines() if l.startswith("warning: brief over limit; dropped findings")]
    assert len(warns) == 1


def test_write_brief_commits_the_bundled_tree_first_and_takes_a_round_note(tmp_path):
    # TASK-537: round 2 re-carried round 1's accepted uncommitted patch in `format-patch -1`.
    fx = Fixture(tmp_path, plan="# Plan\n\n## Step 1\nA.\n\n## Step 2\nB.\n", runner=True)
    fx.brief()
    ret = fx.text().split("## Return\n", 1)[1]
    assert ret.index("axon: bundled base") < ret.index("git format-patch -1")
    assert "git status --porcelain" in ret
    fx.brief(extra=("--round-note", "Step 2 only; Step 1 is already in the tree."))
    block = fx.text().split("## Steps", 1)[1].split("## Verify", 1)[0]
    assert block.index("Read the goal") < block.index("2. This round only: Step 2 only") \
        < block.index('Do plan "Step 1"')
    proc = fx.brief(kind="explore", check=False, extra=("--round-note", "x"))
    assert proc.returncode == 2 and "--round-note" in proc.stderr
    proc = fx.brief(check=False, extra=("--round-note", "a\nb"))
    assert proc.returncode == 2 and "single line" in proc.stderr
    fx.brief(kind="explore")
    assert "bundled base" not in fx.text()


# --- TASK-378: --verify-cmd project verify list -------------------------------------------

def vc(*cmds):
    return [arg for c in cmds for arg in ("--verify-cmd", c)]


def test_verify_cmd_write_without_runner(tmp_path):
    fx = Fixture(tmp_path)
    proc = fx.brief(extra=vc("pytest tests/unit", "ruff check src"))
    out = json.loads(proc.stdout)
    assert fx.verify_out.read_text() == "pytest tests/unit\nruff check src\n"
    assert out["verifyCount"] == 2 and out["verifySource"] == "project"
    assert out["localVerify"] == ["pytest tests/unit", "ruff check src"]
    text = fx.text()
    assert "## Verify\n- `pytest tests/unit`\n- `ruff check src`\n" in text
    assert "affected command, except the commands under Verify." in text
    assert "RESULT: <command> | exit=<n>" in text


def test_verify_cmd_explore_and_purposes(tmp_path):
    fx = Fixture(tmp_path)
    out = json.loads(fx.brief(kind="explore", extra=vc("make test")).stdout)
    assert out["verifyCount"] == 1 and out["verifySource"] == "project"
    fx = purpose_fixture(tmp_path / "p", runner=False)
    for purpose in ("review", "verify"):
        out = json.loads(purpose_brief(fx, purpose, extra=vc("make test", "make lint")).stdout)
        assert out["verifySource"] == "project" and out["verifyCount"] == 2
        assert fx.verify_out.read_text() == "make test\nmake lint\n"
        assert "RESULT: <command>" in fx.text()
    purpose_brief(fx, "review", extra=vc("make test"))
    assert "single test files only, except the commands under Verify." in fx.text()


def test_verify_cmd_missing_list_and_explore_none(tmp_path):
    fx = Fixture(tmp_path)
    proc = fx.brief(check=False)
    assert proc.returncode == 2
    assert ('no verify list: plugins/axon/scripts/run_tests.py is not in this workspace; pass '
            '--verify-cmd "<command>" (repeatable, at most 5) with the project\'s test command'
            ) in proc.stderr
    out = json.loads(fx.brief(kind="explore").stdout)
    assert out["verifyCount"] == 0 and "verifySource" not in out


def test_verify_cmd_with_runner_is_refused_and_default_unchanged(tmp_path):
    fx = Fixture(tmp_path, runner=True)
    proc = fx.brief(check=False, extra=vc("pytest"))
    assert proc.returncode == 2
    assert ("--verify-cmd is only for a workspace without plugins/axon/scripts/run_tests.py"
            in proc.stderr)
    out = json.loads(fx.brief().stdout)
    assert sorted(out) == ["baseSha", "baseSource", "localVerify", "nonce", "verifyCount"]
    assert out["localVerify"] == [
        "python3 plugins/axon/scripts/run_tests.py affected --changed src/upload.py"]
    assert fx.verify_out.read_text() == "python3 plugins/axon/scripts/prose_budget.py --json\n"
    text = fx.text()
    assert "## Verify\n- `python3 plugins/axon/scripts/prose_budget.py --json`\n\n## Rules" in text
    assert "Do not run the full suite or the affected command. Do not run git push" in text
    assert "except the commands under Verify" not in text


def test_verify_cmd_author_purposes_refused(tmp_path):
    fx = purpose_fixture(tmp_path, runner=False)
    for purpose in ("spec-check", "plan-author"):
        proc = purpose_brief(fx, purpose, check=False, extra=vc("pytest"))
        assert proc.returncode == 2
        assert "--verify-cmd does not apply to --purpose spec-check|plan-author" in proc.stderr


def test_verify_cmd_invalid_exits_2(tmp_path):
    fx = Fixture(tmp_path)
    for bad in ("a | b", "pytest && x", "--flag first", "pytest  x", "x" * 201):
        proc = fx.brief(check=False, extra=vc(bad))
        assert proc.returncode == 2, bad
        assert "--verify-cmd[0]" in proc.stderr
    assert fx.brief(check=False, extra=vc(*[f"c{i}" for i in range(6)])).returncode == 2


class BuildCli(unittest.TestCase):
    """`cloud_brief.py build`: protected scope refusal and --out / --verify-out (TASK-557)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = pathlib.Path(self.temp.name)
        self.task = {"title": "Add retry", "goal": "Retry uploads.", "steps": ["Edit src/upload.py"],
                     "file_scope": ["src/upload.py"], "branch": "tmt/axon/TASK-9-retry",
                     "verify": ["python3 -m pytest tests/a.py", "python3 -m pytest tests/b.py"],
                     "kind": "write", "return_path": "teleport-patch"}

    def build(self, *extra, **over):
        path = self.dir / "input.json"
        path.write_text(json.dumps({**self.task, **over}))
        return subprocess.run([sys.executable, str(SCRIPTS / "cloud_brief.py"), "build",
                               "--input", str(path), *extra], capture_output=True, text=True)

    def test_protected_scope_entry_is_refused_by_name(self):
        for entry in (".agents/skills/x/SKILL.md", ".claude/settings.json", "app/.env"):
            with self.subTest(entry=entry):
                proc = self.build(file_scope=["src/upload.py", entry])
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertIn(entry, proc.stderr)
                self.assertIn("protected", proc.stderr)
                self.assertIn("edit it locally", proc.stderr)

    def test_normal_scope_entry_still_passes(self):
        proc = self.build(file_scope=["src/upload.py", "tests/", "docs/*.md", "app/.env.example"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("src/upload.py", proc.stdout)

    def test_out_and_verify_out_write_files_and_print_the_nonce(self):
        brief, verify = self.dir / "brief.md", self.dir / "verify.txt"
        proc = self.build("--out", str(brief), "--verify-out", str(verify))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        nonce = re.search(r"^Round: (\S+)", brief.read_text(), re.M).group(1)
        self.assertEqual(proc.stdout.splitlines()[0], f"nonce: {nonce}")
        self.assertIn(str(brief), proc.stdout)
        self.assertIn(str(verify), proc.stdout)
        self.assertNotIn("## ", proc.stdout)
        self.assertEqual(verify.read_text(), "python3 -m pytest tests/a.py\npython3 -m pytest tests/b.py\n")

    def test_existing_out_file_is_refused_unless_forced(self):
        brief = self.dir / "brief.md"
        brief.write_text("keep me")
        proc = self.build("--out", str(brief))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--force", proc.stderr)
        self.assertEqual(brief.read_text(), "keep me")
        proc = self.build("--out", str(brief), "--force")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Round: ", brief.read_text())
