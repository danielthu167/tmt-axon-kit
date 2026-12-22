import json
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import install_fake_github_identity

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def run(repo, *args, env=None):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True, env=env)


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], check=check,
                          capture_output=True, text=True)


def read_task(repo, task_id):
    data = json.loads((repo / ".planning/state.json").read_text(encoding="utf-8"))
    return next(task for task in data["tasks"] if task["id"] == task_id)


def bootstrap_inline_task(tmp_path, *, checkpoint_relpath=None, checkpoint_text="work\n",
                          file_scope="**"):
    """Bring an inline task to step=ship.

    Inline progress checkpoints are only legal during ``executing`` (TASK-211).
    Pass ``checkpoint_relpath`` to write that file and record progress before
    leaving ``executing``. Materialize refuses an empty scope (TASK-476), so
    the default scope covers every path; ``file_scope=None`` leaves it empty.
    """
    git(tmp_path, "init", "-q")
    (tmp_path / "README.md").write_text("hi\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    branch = git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    env = install_fake_github_identity(tmp_path)
    run(tmp_path, "init")
    run(tmp_path, "default-branch", "set", "--branch", branch)
    tid = run(tmp_path, "create", "--title", "inline fix",
             "--preset", "fast-track", env=env).stdout.strip().splitlines()[-1]
    if file_scope is not None:
        assert run(tmp_path, "update", tid, "--file-scope", file_scope).returncode == 0
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    for kind in ("review", "verify"):
        res = run(tmp_path, "evidence", tid, "record", "--kind", kind, "--status", "PASS")
        assert res.returncode == 0, res.stderr
    for step in ("ready", "executing"):
        transitioned = run(
            tmp_path, "transition", tid, "--to", step, "--force")
        assert transitioned.returncode == 0, transitioned.stdout + transitioned.stderr
    if checkpoint_relpath is not None:
        (tmp_path / checkpoint_relpath).write_text(checkpoint_text)
        prog = run(tmp_path, "progress", tid, "--subtask-id", "s1",
                   "--status", "completed")
        assert prog.returncode == 0, prog.stdout + prog.stderr
    for step in ("review",):
        transitioned = run(
            tmp_path, "transition", tid, "--to", step, "--force")
        assert transitioned.returncode == 0, transitioned.stdout + transitioned.stderr
    readiness = run(
        tmp_path, "approval", tid,
        "--gate", "userReadiness",
        "--decision", "approved",
        "--by", "user")
    assert readiness.returncode == 0, readiness.stdout + readiness.stderr
    transitioned = run(
        tmp_path, "transition", tid, "--to", "ship", "--force")
    assert transitioned.returncode == 0, transitioned.stdout + transitioned.stderr
    return tid


def test_materialize_inline_commits_diff_onto_task_branch(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    task = read_task(tmp_path, tid)
    branch = task["workspace"]["branch"]
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    payload = json.loads(res.stdout.strip())
    assert payload["status"] == "ok"
    assert payload["branch"] == branch
    assert payload.get("executionScope") == "primary"
    # HEAD stays on the task branch (primary window); no worktree created.
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert not git(tmp_path, "status", "--porcelain").stdout.strip()
    worktree_root = tmp_path / ".worktrees" / tid
    assert not worktree_root.exists()
    log = git(tmp_path, "log", "--oneline", branch).stdout.strip().splitlines()
    assert log[0].split(" ", 1)[1] == f"{tid}: inline fix"
    task_after = read_task(tmp_path, tid)
    assert task_after["workspace"]["executionScope"] == "primary"
    assert task_after["workspace"]["branch"] == branch
    assert "worktree" not in task_after["workspace"]


def test_materialize_inline_restamps_review_verify_evidence(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    run(tmp_path, "ship", "materialize-inline", tid, "--json")
    task_after = read_task(tmp_path, tid)
    new_head = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    assert task_after["evidence"]["review"]["headSha"] == new_head
    assert task_after["evidence"]["verify"]["headSha"] == new_head
    assert task_after["evidence"]["review"]["executionScope"] == "primary"
    status = json.loads(run(tmp_path, "evidence", tid, "status").stdout)
    assert status["fresh"] is True


def test_materialize_inline_blocks_when_working_tree_clean(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 2, res.stdout + res.stderr
    payload = json.loads(res.stderr.strip().splitlines()[-1])
    assert payload["error"] == "no_inline_diff"


def test_materialize_inline_blocks_on_stray_default_branch_commit(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "oops direct commit")
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode != 0


def test_materialize_accepts_branch_owned_by_checkpoint_chain(tmp_path):
    tid = bootstrap_inline_task(tmp_path, checkpoint_relpath="new.txt")
    (tmp_path / "extra.txt").write_text("more\n")
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["status"] == "ok"


def test_materialize_still_refuses_foreign_branch(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    git(tmp_path, "branch", branch)
    (tmp_path / "new.txt").write_text("work\n")
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 2
    assert "branch_already_exists" in (res.stdout + res.stderr)
    assert "git branch -D" in res.stderr


def test_materialize_refuses_branch_carrying_someone_elses_commit(tmp_path):
    """Chuỗi checkpoint của ta cộng thêm MỘT commit thật của người khác trên cùng
    branch: đó không còn là branch của task này, phải từ chối y như trước."""
    tid = bootstrap_inline_task(tmp_path, checkpoint_relpath="new.txt")
    (tmp_path / "extra.txt").write_text("more\n")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    tip = git(tmp_path, "rev-parse", branch).stdout.strip()
    tree = git(tmp_path, "rev-parse", f"{branch}^{{tree}}").stdout.strip()
    foreign = git(tmp_path, "commit-tree", tree, "-p", tip,
                  "-m", "someone else's work").stdout.strip()
    git(tmp_path, "update-ref", f"refs/heads/{branch}", foreign)
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 2, res.stdout + res.stderr
    assert "branch_already_exists" in (res.stdout + res.stderr)
    assert "git branch -D" in res.stderr
    # Từ chối phải sạch: không đụng branch, không đổi scope của task.
    assert git(tmp_path, "rev-parse", branch).stdout.strip() == foreign
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"


def test_materialize_accepts_a_chain_that_ran_ahead_of_state(tmp_path):
    """Lượt mutate chết sau `update-ref`: ref mang chuỗi checkpoint của ta nhưng
    state không kịp nhớ sha. Checkpoint kế tiếp vẫn nhận lại ref đó và ghi tiếp,
    nên ship BẮT BUỘC phải nhận cùng branch — lệch nhau là task kẹt vĩnh viễn."""
    tid = bootstrap_inline_task(tmp_path, checkpoint_relpath="new.txt")
    state_path = tmp_path / ".planning/state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    task = next(t for t in state["tasks"] if t["id"] == tid)
    assert task["workspace"].pop("inlineCheckpointSha")
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    (tmp_path / "extra.txt").write_text("more\n")

    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    assert json.loads(res.stdout)["status"] == "ok"


def test_materialize_refuses_branch_held_by_another_worktree(tmp_path):
    """Branch của chính ta, nhưng đang bị một worktree khác giữ (thư mục đã bị xoá
    tay, registration còn nguyên). Chặn trước khi ghi — không để commit materialize
    lên branch rồi mới hỏng."""
    tid = bootstrap_inline_task(tmp_path, checkpoint_relpath="new.txt")
    default_branch = git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    (tmp_path / "extra.txt").write_text("more\n")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    tip_before = git(tmp_path, "rev-parse", branch).stdout.strip()

    stale = tmp_path / ".worktrees" / "stale"
    git(tmp_path, "worktree", "add", "-q", str(stale), branch)
    shutil.rmtree(stale)  # người dùng xoá thư mục thay vì `git worktree remove`
    assert branch in git(tmp_path, "worktree", "list", "--porcelain").stdout
    reflog_before = git(tmp_path, "reflog", "show", branch, check=False).stdout

    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 2, res.stdout + res.stderr
    combined = res.stdout + res.stderr
    assert git(tmp_path, "reflog", "show", branch,
               check=False).stdout == reflog_before, combined
    assert git(tmp_path, "rev-parse", branch).stdout.strip() == tip_before
    assert "checked out by worktree" in combined, combined
    assert str(stale) in combined, combined
    subjects = git(tmp_path, "log", "--format=%s",
                   f"{default_branch}..{branch}").stdout.splitlines()
    assert subjects and all(line == f"{tid}: checkpoint" for line in subjects), subjects
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"


def test_materialize_failure_after_head_move_restores_default_branch(tmp_path):
    """On materialize failure AFTER the commit and the HEAD move, restore the
    tip and HEAD, and leave the working tree exactly as it was.

    The pre-move ``branch_already_exists`` refusal path is covered elsewhere; this
    case fails the last step (``ensure_control_root_pointer``) so the SystemExit
    rollback runs with ``moved_head`` true and the commit already on the ref.
    """
    import importlib.util
    from unittest import mock

    tid = bootstrap_inline_task(tmp_path, checkpoint_relpath="new.txt")
    default_branch = git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    (tmp_path / "extra.txt").write_text("more\n")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    tip_before = git(tmp_path, "rev-parse", branch).stdout.strip()
    task = read_task(tmp_path, tid)
    status_before = git(tmp_path, "status", "--porcelain").stdout

    spec = importlib.util.spec_from_file_location("task_state_mat_restore", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def boom(_repo):
        module.fail("simulated late failure")

    with mock.patch.object(module, "ensure_control_root_pointer", side_effect=boom):
        try:
            module._materialize_inline_on_primary(
                tmp_path, task, branch, default_branch)
            raise AssertionError("expected SystemExit from materialize failure")
        except SystemExit:
            pass

    assert git(tmp_path, "rev-parse",
               "--abbrev-ref", "HEAD").stdout.strip() == default_branch
    assert git(tmp_path, "rev-parse", branch).stdout.strip() == tip_before
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"
    assert (tmp_path / "extra.txt").read_text() == "more\n"
    assert git(tmp_path, "status", "--porcelain").stdout == status_before


def test_materialized_branch_keeps_checkpoint_history(tmp_path):
    tid = bootstrap_inline_task(tmp_path, checkpoint_relpath="a.txt",
                                checkpoint_text="a\n")
    default_branch = git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    (tmp_path / "b.txt").write_text("b\n")
    run(tmp_path, "ship", "materialize-inline", tid, "--json")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    count = git(tmp_path, "rev-list", "--count",
                f"{default_branch}..{branch}").stdout.strip()
    assert int(count) >= 2
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert {"a.txt", "b.txt"} <= set(listing)
    # Primary window: clean tree on the task branch (not default).
    assert git(tmp_path, "status", "--porcelain").stdout.strip() == ""
    assert git(tmp_path, "rev-parse",
               "--abbrev-ref", "HEAD").stdout.strip() == branch


def test_lease_reacquire_preserves_primary_scope(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    assert run(tmp_path, "ship", "materialize-inline", tid, "--json").returncode == 0
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "primary"
    lease = run(tmp_path, "lease", tid, "acquire", "--holder", "h1",
                "--scope", "default-branch")
    assert lease.returncode == 0, lease.stderr
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "primary"
    payload = json.loads(lease.stdout)
    assert payload["executionScope"] == "default-branch"


def test_inspect_primary_valid_while_on_task_branch(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    run(tmp_path, "ship", "materialize-inline", tid, "--json")
    res = run(tmp_path, "worktree", "validate", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    payload = json.loads(res.stdout)
    assert payload["valid"] is True
    assert payload["executionScope"] == "primary"
    assert payload["worktree"] is None


def test_materialize_inline_commits_only_scope_and_leaves_foreign_dirt(tmp_path):
    # TASK-303/476/525: another session's files never reach the task branch, and
    # they no longer block it: they stay dirty (and staged) in the working tree.
    # Fails before TASK-476: materialize refused on README.md / other.txt.
    tid = bootstrap_inline_task(tmp_path, file_scope="src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hi')\n")
    (tmp_path / "README.md").write_text("foreign edit\n")
    (tmp_path / "other.txt").write_text("foreign new\n")
    git(tmp_path, "add", "other.txt")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    payload = json.loads(res.stdout)
    assert payload["leftDirty"] == ["README.md", "other.txt"]
    assert "left dirty" in res.stderr and "README.md" in res.stderr
    files = git(tmp_path, "diff", "--name-only", "HEAD~1", branch).stdout.split()
    assert files == ["src/app.py"]
    assert git(tmp_path, "show", f"{branch}:README.md").stdout == "hi\n"
    assert (tmp_path / "README.md").read_text() == "foreign edit\n"
    status = git(tmp_path, "status", "--porcelain").stdout.splitlines()
    assert sorted(status) == [" M README.md", "A  other.txt"]
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch


def test_materialize_inline_refuses_an_empty_scope(tmp_path):
    # Fails before TASK-476: with no fileScope/attachedPaths it ran `add -A` and
    # committed the whole dirty tree, another session's files included.
    tid = bootstrap_inline_task(tmp_path, file_scope=None)
    (tmp_path / "app.py").write_text("print('hi')\n")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode != 0, res.stdout + res.stderr
    assert "attach the task's files first" in res.stderr
    assert git(tmp_path, "rev-parse", "--verify", "--quiet", branch,
               check=False).returncode != 0
    assert (tmp_path / "app.py").exists()


def test_materialize_inline_blocks_when_only_foreign_files_are_dirty(tmp_path):
    tid = bootstrap_inline_task(tmp_path, file_scope="src")
    (tmp_path / "README.md").write_text("foreign edit\n")
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 2, res.stdout + res.stderr
    payload = json.loads(res.stderr.strip().splitlines()[-1])
    assert payload["error"] == "no_inline_diff"
    assert payload["leftDirty"] == ["README.md"]


def test_materialize_inline_takes_an_attached_directory(tmp_path):
    # TASK-525: one `--attach <dir>` instead of one call per file.
    # Fails before: `--attach` refused a directory.
    tid = bootstrap_inline_task(tmp_path, file_scope="src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hi')\n")
    (tmp_path / "docs" / "sub").mkdir(parents=True)
    (tmp_path / "docs" / "a.md").write_text("a\n")
    (tmp_path / "docs" / "sub" / "b.md").write_text("b\n")
    res = run(tmp_path, "update", tid, "--attach", "docs/")
    assert res.returncode == 0, res.stderr
    assert read_task(tmp_path, tid)["attachedPaths"] == ["docs/a.md", "docs/sub/b.md"]
    # The wider fileScope stales the evidence; re-record it and re-approve
    # userReadiness here at ship, with no ship -> review -> ship trip.
    for kind in ("review", "verify"):
        res = run(tmp_path, "evidence", tid, "record", "--kind", kind, "--status", "PASS")
        assert res.returncode == 0, res.stderr
    res = run(tmp_path, "approval", tid, "--gate", "userReadiness",
              "--decision", "approved", "--by", "user")
    assert res.returncode == 0, res.stdout + res.stderr
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "leftDirty" not in json.loads(res.stdout)
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "show", f"{branch}:docs/sub/b.md").stdout == "b\n"


def test_materialize_inline_accepts_attached_path_dropped_from_file_scope(tmp_path):
    # Fails before TASK-400: inline scope read only fileScope, so a path still
    # in attachedPaths after `--file-scope` replaced fileScope was foreign.
    tid = bootstrap_inline_task(tmp_path, file_scope="src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hi')\n")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "plan.txt").write_text("plan\n")
    assert run(tmp_path, "update", tid, "--attach", "notes/plan.txt").returncode == 0
    assert run(tmp_path, "update", tid, "--file-scope", "src").returncode == 0
    task = read_task(tmp_path, tid)
    assert task["fileScope"] == ["src"]
    assert task["attachedPaths"] == ["notes/plan.txt"]
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "show", f"{branch}:notes/plan.txt").stdout == "plan\n"


def test_evidence_record_warns_on_dirty_paths_outside_scope(tmp_path):
    # Fails before TASK-438: evidence bound silently, and the later `--attach`
    # that materialize demanded made it stale although the code was unchanged.
    tid = bootstrap_inline_task(tmp_path, file_scope="src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hi')\n")
    res = run(tmp_path, "evidence", tid, "record", "--kind", "review", "--status", "PASS")
    assert res.returncode == 0, res.stderr
    assert "outside fileScope" not in res.stderr
    (tmp_path / "README.md").write_text("late edit\n")
    res = run(tmp_path, "evidence", tid, "record", "--kind", "review", "--status", "PASS")
    assert res.returncode == 0, res.stderr
    assert "outside fileScope/attachedPaths: README.md" in res.stderr
    assert f"update {tid} --attach" in res.stderr


def test_evidence_record_warning_caps_the_path_list(tmp_path):
    # Many stray dirty paths must not make an unbounded warning line.
    tid = bootstrap_inline_task(tmp_path, file_scope="src")
    for i in range(7):
        (tmp_path / f"stray{i}.txt").write_text("x\n")
    res = run(tmp_path, "evidence", tid, "record", "--kind", "review", "--status", "PASS")
    assert res.returncode == 0, res.stderr
    assert "(+2 more)" in res.stderr
    assert "stray6.txt" not in res.stderr


def test_materialize_inline_in_scope_dirt_still_materializes(tmp_path):
    tid = bootstrap_inline_task(tmp_path, file_scope="src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hi')\n")
    res = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
