"""TASK-485 / TASK-532: finish a task whose work reached the default branch
without the normal AXON MR flow.

* `ship TASK --outcome landed --commit <sha> --by user`: an inline task whose own
  commits were pushed straight to the default branch.
* `ship TASK --outcome pr-merged --pr-ref <url> --provider-state merged` with no
  create-mr/open-pr record: the provider merged the MR before AXON recorded it.
"""
import argparse
import contextlib
import io
import json
import pathlib
import subprocess
import sys
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"
sys.path.insert(0, str(SCRIPT.parent))
import task_state  # noqa: E402

PR_REF = "https://github.com/acme/project/pull/7"


def run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=True, check=True).stdout.strip()


def commit_file(repo, name, body, msg):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def read_task(repo, task_id):
    state = json.loads((repo / ".planning" / "state.json").read_text(encoding="utf-8"))
    return next(t for t in state["tasks"] if t["id"] == task_id)


def set_fields(repo, task_id, **fields):
    path = repo / ".planning" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    next(t for t in state["tasks"] if t["id"] == task_id).update(fields)
    path.write_text(json.dumps(state), encoding="utf-8")


def inline_task_with_remote(tmp_path):
    """An inline (default-branch) task at step=review on a repo with a bare origin."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "checkout", "-q", "-b", "main")
    (repo / ".git" / "info" / "exclude").write_text(".planning/\n")
    base = commit_file(repo, "src/app.py", "a\n", "base")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    assert run(repo, "init").returncode == 0
    run(repo, "config", "git", "set", "--account", "landed-test")
    task = run(repo, "create", "--title", "t",
               "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(repo, "default-branch", "set", "--branch", "main")
    res = run(repo, "lease", task, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    set_fields(repo, task, fileScope=["src/**"], step="review")
    assert read_task(repo, task)["workspace"]["preExecuteHeadSha"] == base
    return repo, task


# --- TASK-485: --outcome landed ---

def test_landed_accepts_task_commits_already_on_remote_default(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    # Precondition: the task's own commit makes its workspace invalid.
    validated = run(repo, "worktree", "validate", task, "--json")
    assert validated.returncode == 3, validated.stdout + validated.stderr

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha, "--by", "user")

    assert res.returncode == 0, res.stdout + res.stderr
    record = read_task(repo, task)
    assert (record["status"], record["step"], record["result"]) == (
        "completed", "done", "merged")
    assert record["shipGate"]["gateKind"] == "landed"
    assert record["shipGate"]["landedProof"]["commits"] == [sha]
    assert record["shipGate"]["finalTaskHeadSha"] == sha
    events = (repo / ".planning" / "tasks" / task / "events.jsonl").read_text()
    assert sha in events and "landedCommits" in events


def test_landed_refuses_commit_not_on_remote_default(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "local only, never pushed")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha, "--by", "user")

    assert res.returncode != 0
    assert "is not on origin/main" in res.stdout + res.stderr
    assert read_task(repo, task)["step"] == "review"


def test_landed_refuses_without_user_readiness(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha)

    assert res.returncode != 0
    assert "needs the user's approval" in res.stdout + res.stderr
    assert read_task(repo, task)["status"] != "completed"


def test_landed_closes_from_any_active_step(tmp_path):
    for step in ("plan", "executing"):
        (tmp_path / step).mkdir()
        repo, task = inline_task_with_remote(tmp_path / step)
        sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
        git(repo, "push", "-q", "origin", "main")
        set_fields(repo, task, step=step)

        res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha,
                  "--by", "user", "--context", "h1")

        assert res.returncode == 0, step + res.stdout + res.stderr
        record = read_task(repo, task)
        assert (record["status"], record["step"], record["result"]) == (
            "completed", "done", "merged")
        assert record["shipGate"]["closedFromStep"] == step
        journal = (repo / ".planning" / "tasks" / task / "journal.md").read_text()
        assert f"from={step}" in journal


def test_landed_before_review_refuses_another_holders_lease(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    set_fields(repo, task, step="executing")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha,
              "--by", "user", "--context", "someone-else")

    assert res.returncode != 0
    assert "leased by another holder" in res.stdout + res.stderr
    assert read_task(repo, task)["step"] == "executing"


def test_landed_before_review_refuses_without_a_pre_execute_baseline(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    state = json.loads((repo / ".planning" / "state.json").read_text(encoding="utf-8"))
    record = next(t for t in state["tasks"] if t["id"] == task)
    record["workspace"].pop("preExecuteHeadSha")
    record["step"] = "plan"
    (repo / ".planning" / "state.json").write_text(json.dumps(state), encoding="utf-8")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha,
              "--by", "user", "--context", "h1")

    assert res.returncode != 0
    assert "no pre-execute baseline" in res.stdout + res.stderr
    assert read_task(repo, task)["step"] == "plan"


def set_workspace(repo, task_id, drop=(), **fields):
    path = repo / ".planning" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    workspace = next(t for t in state["tasks"] if t["id"] == task_id)["workspace"]
    for key in drop:
        workspace.pop(key, None)
    workspace.update(fields)
    path.write_text(json.dumps(state), encoding="utf-8")


def test_ship_step_message_names_the_outcome_and_the_allowed_steps(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    set_fields(repo, task, step="executing")

    res = run(repo, "ship", task, "--outcome", "merge-local")

    assert res.returncode != 0
    text = res.stdout + res.stderr
    assert "--outcome merge-local" in text and "{ship}" in text and "step=executing" in text
    assert "requires step=ship" not in text


def test_transition_to_done_hint_names_landed(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    set_fields(repo, task, step="executing")

    res = run(repo, "transition", task, "--to", "done")

    assert res.returncode != 0
    assert "landed" in res.stdout + res.stderr


def test_landed_closes_a_worktree_task_whose_branch_and_worktree_are_gone(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    set_fields(repo, task, step="ready")
    set_workspace(repo, task, drop=("preExecuteHeadSha",), executionScope="worktree",
                  branch="gone/TASK-1-missing")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha,
              "--by", "user", "--context", "h1")

    assert res.returncode == 0, res.stdout + res.stderr
    record = read_task(repo, task)
    assert (record["status"], record["step"], record["result"]) == (
        "completed", "done", "merged")
    assert record["shipGate"]["closedFromStep"] == "ready"


def test_landed_closes_a_never_executed_task_whose_branch_and_worktree_are_gone(tmp_path):
    # TASK-593: a task created with a branch and a `worktree` path but never executed has
    # no executionScope; its work landed outside the lifecycle and both are gone.
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    set_fields(repo, task, step="draft")
    set_workspace(repo, task, drop=("preExecuteHeadSha", "executionScope"),
                  branch="gone/TASK-1-missing", worktree=".worktrees/TASK-1")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha,
              "--by", "user", "--context", "h1")

    assert res.returncode == 0, res.stdout + res.stderr
    record = read_task(repo, task)
    assert (record["status"], record["step"], record["result"]) == (
        "completed", "done", "merged")
    assert record["shipGate"]["closedFromStep"] == "draft"


def test_landed_refuses_a_never_executed_task_whose_worktree_folder_exists(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    (repo / ".worktrees" / "TASK-1").mkdir(parents=True)
    set_workspace(repo, task, drop=("executionScope",), branch="gone/TASK-1-missing",
                  worktree=".worktrees/TASK-1")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha,
              "--by", "user", "--context", "h1")

    assert res.returncode != 0
    assert "branch and worktree no longer exist" in res.stdout + res.stderr


def test_landed_still_refuses_a_worktree_task_whose_branch_exists(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "branch", "keep/TASK-1-alive")
    set_workspace(repo, task, executionScope="worktree", branch="keep/TASK-1-alive")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha,
              "--by", "user", "--context", "h1")

    assert res.returncode != 0
    assert "branch and worktree no longer exist" in res.stdout + res.stderr
    assert read_task(repo, task)["step"] == "review"


def test_landed_refuses_a_task_already_done(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    set_fields(repo, task, step="done", status="completed")

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha, "--by", "user")

    assert res.returncode != 0
    assert "shipGate" not in read_task(repo, task)


# --- TASK-532: pr-merged without a prior create-mr/open-pr record ---

def merged_feature(repo):
    """Merge a feature branch into main and push it, like a provider merge."""
    git(repo, "checkout", "-q", "-b", "feature")
    head = commit_file(repo, "src/app.py", "feature\n", "feature work")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge feature", "feature")
    merged = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "-q", "-D", "feature")
    git(repo, "push", "-q", "origin", "main")
    return head, merged


def provider_record(state, merged, head):
    return {"prRef": PR_REF, "provider": "github", "providerId": 7,
            "providerRepo": "acme/project", "providerUrl": PR_REF, "state": state,
            "mergedSha": merged, "headSha": head, "targetBranch": "main"}


def ship_pr_merged(repo, task, record):
    args = argparse.Namespace(
        repo=str(repo), task_id=task, outcome="pr-merged", pr_ref=PR_REF,
        provider_state="merged", provider_head_sha=None, provider_merged_sha=None,
        provider_pr_ref=None, reason=None, by="user", commit=None, ship_level=None)
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), \
            mock.patch.object(task_state, "query_provider_merge_record",
                              return_value=record):
        try:
            task_state.cmd_ship(args)
        except SystemExit as exc:
            return exc.code, err.getvalue()
    return 0, err.getvalue()


def test_pr_merged_without_open_pr_accepted_when_provider_merged(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    set_fields(repo, task, step="ship")
    head, merged = merged_feature(repo)

    code, err = ship_pr_merged(repo, task, provider_record("MERGED", merged, head))

    assert code == 0, err
    record = read_task(repo, task)
    assert (record["status"], record["step"], record["result"]) == (
        "completed", "done", "merged")
    assert record["prRef"] == PR_REF
    gate = record["shipGate"]
    assert gate["externallyMerged"] is True
    assert gate["bumpApplied"] is False
    assert gate["mergeProof"]["providerMergedSha"] == merged
    assert gate["mergeProof"]["mergeShaContained"] is True


def test_pr_merged_without_open_pr_refused_when_provider_not_merged(tmp_path):
    repo, task = inline_task_with_remote(tmp_path)
    set_fields(repo, task, step="ship")
    head, _merged = merged_feature(repo)

    code, err = ship_pr_merged(repo, task, provider_record("OPEN", None, head))

    assert code == 4
    assert "provider-state-not-merged" in err
    record = read_task(repo, task)
    assert record["status"] != "completed"
    assert "shipGate" not in record and not record.get("prRef")


def test_landed_closes_a_task_created_on_another_machine(tmp_path):
    """A task whose `origin` is another machine's path is healed inside the same
    mutation; that must not read as a changed task (ship_snapshot_stale)."""
    repo, task = inline_task_with_remote(tmp_path)
    sha = commit_file(repo, "src/app.py", "task work\n", "task work on main")
    git(repo, "push", "-q", "origin", "main")
    set_fields(repo, task, origin=str(tmp_path / "other-machine" / "repo"))

    res = run(repo, "ship", task, "--outcome", "landed", "--commit", sha, "--by", "user")

    assert res.returncode == 0, res.stdout + res.stderr
    assert read_task(repo, task)["step"] == "done"
