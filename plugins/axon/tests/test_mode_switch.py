import json, subprocess, sys, pathlib

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, check=check)


def setup_repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("hi\n")
    (tmp_path / ".gitignore").write_text(".worktrees/\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    branch = git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    run(tmp_path, "init")
    run(tmp_path, "default-branch", "set", "--branch", branch)
    # Cached non-secret git identity keeps task creation hermetic: no origin
    # remote / authenticated CLI probe needed in this throwaway temp repo.
    run(tmp_path, "config", "git", "set", "--account", "axon-scope-test")
    return branch


def read_task(repo, task_id):
    data = json.loads((repo / ".planning/state.json").read_text(encoding="utf-8"))
    return next(task for task in data["tasks"] if task["id"] == task_id)


def worktree_path_of(repo, task):
    """`workspace.worktree` trong state là đường TƯƠNG ĐỐI so với control root.

    `state.json` được commit và push, nên nó không được mang path của một máy cụ
    thể. Test phải nối lại vào repo của mình: `Path(".worktrees/TASK-1")` là
    tương đối so với cwd của tiến trình test, và ở đó nó không bao giờ tồn tại.
    """
    value = task["workspace"]["worktree"]
    path = pathlib.Path(value)
    return path if path.is_absolute() else repo / value


def enter_executing(repo, tid):
    """Inline progress checkpoints require step=executing (TASK-211)."""
    for step in ("ready", "executing"):
        res = run(repo, "transition", tid, "--to", step, "--force")
        assert res.returncode == 0, res.stdout + res.stderr


def test_inline_to_worktree_copies_diff_and_cleans_main_workspace(tmp_path):
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")

    (tmp_path / "feature.py").write_text("print('feature')\n")

    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert res.returncode == 0, res.stderr

    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "worktree"
    worktree_path = worktree_path_of(tmp_path, task)
    assert worktree_path.exists()
    assert (worktree_path / "feature.py").read_text() == "print('feature')\n"

    # main workspace returned to clean default branch
    assert git(tmp_path, "status", "--porcelain").stdout.strip() == ""
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert not (tmp_path / "feature.py").exists()


def test_worktree_to_inline_refuses_when_main_workspace_dirty(tmp_path):
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    task = read_task(tmp_path, tid)
    worktree_path = worktree_path_of(tmp_path, task)
    if not worktree_path.is_absolute():
        worktree_path = tmp_path / worktree_path
    git(tmp_path, "worktree", "add", "-b", task["workspace"]["branch"], str(worktree_path), branch)
    (worktree_path / "wt.py").write_text("print('wt')\n")
    git(worktree_path, "add", "-A")
    git(worktree_path, "commit", "-q", "-m", "wt change")

    (tmp_path / "dirty.py").write_text("dirty\n")

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode != 0
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "worktree"


def test_worktree_to_inline_adopts_a_never_materialized_task_with_dirty_main(tmp_path):
    # TASK-479/480: scope says worktree, but no worktree or branch exists and the
    # task's own work sits dirty on main. The switch flips the mode and keeps it.
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "worktree"
    path = worktree_path_of(tmp_path, task)
    assert not (path if path.is_absolute() else tmp_path / path).exists()
    # A baseline recorded before work landed on main must be kept, not moved to HEAD.
    first = git(tmp_path, "rev-parse", branch).stdout.strip()
    state_file = tmp_path / ".planning/state.json"
    data = json.loads(state_file.read_text(encoding="utf-8"))
    next(t for t in data["tasks"] if t["id"] == tid)["workspace"]["preExecuteHeadSha"] = first
    state_file.write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "landed.py").write_text("x\n")
    git(tmp_path, "add", "landed.py")
    git(tmp_path, "commit", "-q", "-m", "task work on main")
    (tmp_path / "own.py").write_text("print('own')\n")

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stdout + res.stderr
    out = json.loads(res.stdout)
    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "default-branch"
    assert task["workspace"]["preExecuteHeadSha"] == first
    assert (tmp_path / "own.py").read_text() == "print('own')\n"
    assert git(tmp_path, "branch", "--list", task["workspace"]["branch"]).stdout.strip() == ""
    # The task has no fileScope, so the dirty file is reported, not silently owned.
    assert any("own.py" in w for w in out.get("warnings", [])), out
    lease = json.loads((tmp_path / ".planning/runtime/leases" / f"{tid}.json").read_text())
    assert lease["executionScope"] == "default-branch"


def test_worktree_to_inline_never_materialized_without_baseline_warns(tmp_path):
    # TASK-479 review F9: no recorded baseline -> adopt HEAD and say to check git log.
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    state_file = tmp_path / ".planning/state.json"
    data = json.loads(state_file.read_text(encoding="utf-8"))
    next(t for t in data["tasks"] if t["id"] == tid)["workspace"].pop("preExecuteHeadSha", None)
    state_file.write_text(json.dumps(data), encoding="utf-8")
    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert any("git log" in w for w in out.get("warnings", [])), out
    head = git(tmp_path, "rev-parse", branch).stdout.strip()
    assert read_task(tmp_path, tid)["workspace"]["preExecuteHeadSha"] == head


def test_worktree_to_inline_copies_diff_when_clean(tmp_path):
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    task = read_task(tmp_path, tid)
    worktree_path = worktree_path_of(tmp_path, task)
    if not worktree_path.is_absolute():
        worktree_path = tmp_path / worktree_path
    git(tmp_path, "worktree", "add", "-b", task["workspace"]["branch"], str(worktree_path), branch)
    (worktree_path / "wt.py").write_text("print('wt')\n")
    git(worktree_path, "add", "-A")
    git(worktree_path, "commit", "-q", "-m", "wt change")

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stderr

    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "default-branch"
    assert (tmp_path / "wt.py").read_text() == "print('wt')\n"
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch


def _switchable_task(tmp_path):
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    task = read_task(tmp_path, tid)
    worktree_path = worktree_path_of(tmp_path, task)
    git(tmp_path, "worktree", "add", "-b", task["workspace"]["branch"], str(worktree_path), branch)
    (worktree_path / "wt.py").write_text("print('wt')\n")
    git(worktree_path, "add", "-A")
    git(worktree_path, "commit", "-q", "-m", "wt change")
    with (tmp_path / ".git" / "info" / "exclude").open("a") as exclude:
        exclude.write("ignored.env\n")
    (worktree_path / "ignored.env").write_text("secret\n")
    return tid, task["workspace"]["branch"], worktree_path


def test_worktree_to_inline_retires_the_branch_so_checkpoints_keep_working(tmp_path):
    tid, task_branch, worktree_path = _switchable_task(tmp_path)
    old_head = git(tmp_path, "rev-parse", task_branch).stdout.strip()

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stderr
    result = json.loads(res.stdout)
    assert result["retiredRef"] == f"refs/axon/mode-switch/{tid}/{old_head[:12]}"
    assert "warning" not in result
    assert git(tmp_path, "rev-parse", result["retiredRef"]).stdout.strip() == old_head
    assert git(tmp_path, "rev-parse", "--verify", "-q", task_branch, check=False).returncode != 0
    # Only detached: anything the copied diff missed stays where it was.
    assert (worktree_path / "ignored.env").read_text() == "secret\n"
    assert git(worktree_path, "rev-parse", "HEAD").stdout.strip() == old_head
    assert git(worktree_path, "symbolic-ref", "-q", "HEAD", check=False).returncode != 0

    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    enter_executing(tmp_path, tid)
    progressed = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "in_progress")
    assert progressed.returncode == 0, progressed.stderr
    assert "checkpoint skipped" not in progressed.stderr
    subject = git(tmp_path, "log", "-1", "--format=%s", task_branch).stdout
    assert "checkpoint" in subject


def test_worktree_to_inline_warns_when_the_branch_cannot_be_retired(tmp_path):
    tid, task_branch, worktree_path = _switchable_task(tmp_path)
    old_head = git(tmp_path, "rev-parse", task_branch).stdout.strip()
    lock = tmp_path / ".git" / "refs" / "axon" / "mode-switch" / tid / f"{old_head[:12]}.lock"
    lock.parent.mkdir(parents=True)
    lock.touch()

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stderr
    result = json.loads(res.stdout)
    assert "retiredRef" not in result
    assert f"git -C {worktree_path.resolve()} checkout --detach" in result["warning"]
    assert f"git branch -D {task_branch}" in result["warning"]
    # No backup means no destructive step: branch and worktree stay as they were.
    assert git(tmp_path, "rev-parse", task_branch).stdout.strip() == old_head
    assert git(worktree_path, "symbolic-ref", "-q", "HEAD", check=False).returncode == 0
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"
    assert (tmp_path / "wt.py").exists()


def test_worktree_to_inline_keeps_a_branch_checked_out_elsewhere(tmp_path):
    tid, task_branch, worktree_path = _switchable_task(tmp_path)
    other = tmp_path.parent / f"{tmp_path.name}-other copy"
    git(worktree_path, "checkout", "-q", "--detach")
    git(tmp_path, "worktree", "add", "-q", "--force", str(other), task_branch)

    result = json.loads(run(tmp_path, "mode", "switch", tid, "--to", "inline").stdout)
    assert "not the task worktree" in result["warning"] and "retiredRef" not in result
    assert f"git -C '{other.resolve()}' checkout --detach" in result["warning"]
    assert git(other, "symbolic-ref", "--short", "HEAD").stdout.strip() == task_branch


def test_worktree_to_inline_keeps_a_worktree_with_commits_outside_the_branch(tmp_path):
    tid, task_branch, worktree_path = _switchable_task(tmp_path)
    git(worktree_path, "checkout", "-q", "--detach")
    git(worktree_path, "commit", "-q", "--allow-empty", "-m", "extra")

    result = json.loads(run(tmp_path, "mode", "switch", tid, "--to", "inline").stdout)
    assert "outside it" in result["warning"] and "retiredRef" not in result
    assert git(tmp_path, "rev-parse", "--verify", "-q", task_branch, check=False).returncode == 0


def test_retire_never_touches_the_default_branch(tmp_path):
    branch = setup_repo(tmp_path)
    head = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    module = _task_state_module()
    result = module._retire_switched_branch(tmp_path, "TASK-1", branch, head,
                                            tmp_path / "nope", branch)
    assert "default branch" in result["warning"]
    assert git(tmp_path, "symbolic-ref", "--short", "HEAD").stdout.strip() == branch


def test_cleanup_hint_prunes_a_stale_worktree(tmp_path):
    tid, task_branch, worktree_path = _switchable_task(tmp_path)
    import shutil
    shutil.rmtree(worktree_path)
    hint = _task_state_module().branch_cleanup_hint(tmp_path, task_branch)
    assert "`git worktree prune`, then" in hint and "checkout --detach" not in hint


def test_worktree_to_inline_refuses_when_other_task_inline_live(tmp_path):
    branch = setup_repo(tmp_path)
    tid1 = run(tmp_path, "create", "--title", "t1", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    tid2 = run(tmp_path, "create", "--title", "t2", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid1, "acquire", "--holder", "h1", "--scope", "worktree")
    task1 = read_task(tmp_path, tid1)
    worktree_path = worktree_path_of(tmp_path, task1)
    if not worktree_path.is_absolute():
        worktree_path = tmp_path / worktree_path
    git(tmp_path, "worktree", "add", "-b", task1["workspace"]["branch"], str(worktree_path), branch)

    run(tmp_path, "lease", tid2, "acquire", "--holder", "h2", "--scope", "worktree")
    task2 = read_task(tmp_path, tid2)
    worktree2_path = worktree_path_of(tmp_path, task2)
    if not worktree2_path.is_absolute():
        worktree2_path = tmp_path / worktree2_path
    git(tmp_path, "worktree", "add", "-b", task2["workspace"]["branch"], str(worktree2_path), branch)

    tid3 = run(tmp_path, "create", "--title", "t3", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid3, "acquire", "--holder", "h3", "--scope", "default-branch")

    res = run(tmp_path, "mode", "switch", tid1, "--to", "inline")
    assert res.returncode != 0
    assert read_task(tmp_path, tid1)["workspace"]["executionScope"] == "worktree"


def test_worktree_to_inline_copies_untracked_file_in_worktree(tmp_path):
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    task = read_task(tmp_path, tid)
    worktree_path = worktree_path_of(tmp_path, task)
    if not worktree_path.is_absolute():
        worktree_path = tmp_path / worktree_path
    git(tmp_path, "worktree", "add", "-b", task["workspace"]["branch"], str(worktree_path), branch)
    # Never-committed, never-staged file in the worktree.
    (worktree_path / "untracked.py").write_text("print('untracked')\n")

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stderr
    assert (tmp_path / "untracked.py").read_text() == "print('untracked')\n"


def test_worktree_to_inline_keeps_crlf_line_endings(tmp_path):
    branch = setup_repo(tmp_path)
    git(tmp_path, "config", "core.autocrlf", "false")
    (tmp_path / "win.xml").write_bytes(b"<a>\r\n  <b/>\r\n  <c/>\r\n</a>\r\n")
    git(tmp_path, "add", "win.xml")
    git(tmp_path, "commit", "-q", "-m", "crlf file")
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    task = read_task(tmp_path, tid)
    worktree_path = worktree_path_of(tmp_path, task)
    git(tmp_path, "worktree", "add", "-b", task["workspace"]["branch"], str(worktree_path), branch)
    edited = b"<a>\r\n  <b/>\r\n</a>\r\n"
    (worktree_path / "win.xml").write_bytes(edited)
    git(worktree_path, "add", "win.xml")
    git(worktree_path, "commit", "-q", "-m", "edit crlf file")
    # A new CRLF file that was never committed in the worktree.
    untracked = b"one\r\ntwo\r\n"
    (worktree_path / "new.txt").write_bytes(untracked)

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stderr

    assert (tmp_path / "win.xml").read_bytes() == edited
    assert (tmp_path / "new.txt").read_bytes() == untracked
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"


def test_switch_to_worktree_accepts_checkpointed_branch(tmp_path):
    """Sau Task 5, branch của task inline đã tồn tại (chuỗi checkpoint) trước khi
    switch. Branch tồn tại không còn là xung đột nếu chính engine tạo ra nó."""
    setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    enter_executing(tmp_path, tid)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    prog = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert prog.returncode == 0, prog.stdout + prog.stderr
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", "--verify", branch, check=False).returncode == 0

    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert res.returncode == 0, res.stderr
    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "worktree"
    worktree_path = worktree_path_of(tmp_path, task)
    assert (worktree_path / "new.txt").read_text(encoding="utf-8") == "work\n"


def test_switch_to_worktree_still_refuses_foreign_branch(tmp_path):
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    task_branch = read_task(tmp_path, tid)["workspace"]["branch"]
    git(tmp_path, "branch", task_branch)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")

    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert res.returncode != 0
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"
    assert git(tmp_path, "rev-parse", task_branch).stdout.strip() == \
        git(tmp_path, "rev-parse", branch).stdout.strip()
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert (tmp_path / "new.txt").read_text(encoding="utf-8") == "work\n"


def test_switch_to_inline_clears_stale_checkpoint(tmp_path):
    """Chiều worktree -> inline phải bỏ `inlineCheckpointSha` của lần chạy inline
    TRƯỚC, nếu không checkpoint kế tiếp nối nhầm parent."""
    setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    enter_executing(tmp_path, tid)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    prog = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert prog.returncode == 0, prog.stdout + prog.stderr
    stale = read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"]
    assert stale

    # Chuyển scope bằng lease (đường giữ nguyên các field workspace khác), rồi dọn
    # main workspace: đây là hiện trường thật để `inlineCheckpointSha` sống sót
    # sang mode worktree.
    run(tmp_path, "lease", tid, "release", "--holder", "h1")
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    assert read_task(tmp_path, tid)["workspace"].get("inlineCheckpointSha") == stale
    (tmp_path / "new.txt").unlink()

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stdout + res.stderr
    workspace = read_task(tmp_path, tid)["workspace"]
    assert workspace["executionScope"] == "default-branch"
    assert "inlineCheckpointSha" not in workspace


def test_inline_to_worktree_rolls_back_on_commit_failure(tmp_path):
    import importlib.util
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")

    (tmp_path / "feature.py").write_text("print('feature')\n")

    spec = importlib.util.spec_from_file_location("task_state_inproc", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    real_git = module._git

    def failing_git(cwd, *args, check=True):
        if args and args[0] == "commit":
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="simulated commit failure")
        return real_git(cwd, *args, check=check)

    module._git = failing_git
    try:
        try:
            module._switch_inline_to_worktree(tmp_path, tid)
            assert False, "expected fail() to raise SystemExit"
        except SystemExit:
            pass
    finally:
        module._git = real_git

    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    task_branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", "--verify", task_branch, check=False).returncode != 0
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"
    assert (tmp_path / "feature.py").read_text() == "print('feature')\n"


def test_inline_to_worktree_rolls_back_on_commit_failure_owned_branch(tmp_path):
    """Ca `moved_head and not wrote_commit and owns_existing`: branch ĐÃ mang chuỗi
    checkpoint của chính task này, HEAD đã được trỏ sang nó bằng `symbolic-ref`, rồi
    commit hỏng. Rollback phải trả HEAD về bằng thao tác NGƯỢC LẠI — `checkout` ở đây
    sẽ kéo working tree theo tip checkpoint và xoá sạch phần việc đang dở."""
    import importlib.util
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    enter_executing(tmp_path, tid)
    (tmp_path / "feature.py").write_text("print('feature')\n")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    # Việc làm SAU checkpoint cuối: chỉ tồn tại trong working tree, không ref nào giữ.
    (tmp_path / "later.py").write_text("print('sau checkpoint cuoi')\n")
    task_branch = read_task(tmp_path, tid)["workspace"]["branch"]
    tip_before = git(tmp_path, "rev-parse", task_branch).stdout.strip()

    spec = importlib.util.spec_from_file_location("task_state_inproc", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    real_git = module._git

    def failing_git(cwd, *args, check=True):
        if args and args[0] == "commit":
            return subprocess.CompletedProcess(args, 1, stdout="",
                                               stderr="simulated commit failure")
        return real_git(cwd, *args, check=check)

    module._git = failing_git
    try:
        try:
            module._switch_inline_to_worktree(tmp_path, tid)
            assert False, "expected fail() to raise SystemExit"
        except SystemExit:
            pass
    finally:
        module._git = real_git

    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    # Branch có sẵn KHÔNG bị xoá và không nhích.
    assert git(tmp_path, "rev-parse", task_branch).stdout.strip() == tip_before
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"
    # Diff đang dở còn nguyên: cả phần đã checkpoint lẫn phần làm sau đó.
    assert (tmp_path / "feature.py").read_text() == "print('feature')\n"
    assert (tmp_path / "later.py").read_text() == "print('sau checkpoint cuoi')\n"


def test_switch_refuses_when_worktree_registration_unverifiable(tmp_path):
    """Tiền đề "không worktree nào khác đang giữ branch" phải fail-closed: đọc sổ
    worktree hỏng thì TỪ CHỐI, không được coi là "không ai giữ" rồi ghi tiếp."""
    import importlib.util
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    enter_executing(tmp_path, tid)
    (tmp_path / "feature.py").write_text("print('feature')\n")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    task_branch = read_task(tmp_path, tid)["workspace"]["branch"]
    tip_before = git(tmp_path, "rev-parse", task_branch).stdout.strip()
    worktree_root = worktree_path_of(tmp_path, read_task(tmp_path, tid))

    spec = importlib.util.spec_from_file_location("task_state_inproc", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    real_git = module._git

    def failing_git(cwd, *args, check=True):
        if args[:2] == ("worktree", "list"):
            return subprocess.CompletedProcess(args, 128, stdout="",
                                               stderr="simulated worktree list failure")
        return real_git(cwd, *args, check=check)

    module._git = failing_git
    try:
        try:
            module._switch_inline_to_worktree(tmp_path, tid)
            assert False, "expected fail() to raise SystemExit"
        except SystemExit:
            pass
    finally:
        module._git = real_git

    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert git(tmp_path, "rev-parse", task_branch).stdout.strip() == tip_before
    assert not worktree_root.exists()
    assert (tmp_path / "feature.py").read_text() == "print('feature')\n"
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"


def test_rollback_never_fast_forwards_default_branch(tmp_path):
    """`git reset --hard <branch>` dời BRANCH MÀ HEAD ĐANG TRỎ, không phải branch
    được nêu tên. Nếu `symbolic-ref` repoint hỏng (một cú khựng máy đủ: `_git` trả
    128 tổng hợp khi probe config timeout) mà reset vẫn chạy, DEFAULT BRANCH bị
    fast-forward lên commit của task — đúng loại commit lạc mà
    `detect_default_branch_code_commits` sinh ra để bắt."""
    import importlib.util
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    (tmp_path / "feature.py").write_text("print('feature')\n")
    task_branch = read_task(tmp_path, tid)["workspace"]["branch"]
    default_before = git(tmp_path, "rev-parse", branch).stdout.strip()

    spec = importlib.util.spec_from_file_location("task_state_inproc", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    real_git = module._git
    state = {"rolling_back": False}

    def failing_git(cwd, *args, check=True):
        if args[:2] == ("worktree", "add"):
            # Hỏng SAU khi commit đã đáp xuống branch -> vào đúng nhánh rollback
            # `wrote_commit`.
            state["rolling_back"] = True
            return subprocess.CompletedProcess(args, 128, stdout="",
                                               stderr="simulated worktree add failure")
        if state["rolling_back"] and args[:3] == ("symbolic-ref", "HEAD",
                                                  f"refs/heads/{task_branch}"):
            # Y hệt cái `_git` tự trả về khi probe `git config --list` timeout:
            # returncode 128 mà lệnh git THẬT chưa hề chạy -> HEAD vẫn ở default.
            return subprocess.CompletedProcess(args, 128, stdout="",
                                               stderr="simulated transient git failure")
        return real_git(cwd, *args, check=check)

    module._git = failing_git
    try:
        try:
            module._switch_inline_to_worktree(tmp_path, tid)
            assert False, "expected fail() to raise SystemExit"
        except SystemExit:
            pass
    finally:
        module._git = real_git

    assert git(tmp_path, "rev-parse", branch).stdout.strip() == default_before, \
        "rollback fast-forwarded the DEFAULT branch onto the task commit"
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"


def test_inline_to_worktree_rolls_back_when_worktree_add_fails(tmp_path):
    """`worktree add` hỏng SAU khi commit đã ghi: branch phải về đúng tip cũ,
    branch có sẵn KHÔNG bị xoá, và diff đang dở phải còn nguyên trong main
    workspace — nếu không, phần việc làm sau checkpoint cuối mất thật."""
    import importlib.util
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    enter_executing(tmp_path, tid)
    (tmp_path / "feature.py").write_text("print('feature')\n")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    (tmp_path / "later.py").write_text("print('sau checkpoint cuoi')\n")
    task_branch = read_task(tmp_path, tid)["workspace"]["branch"]
    tip_before = git(tmp_path, "rev-parse", task_branch).stdout.strip()

    spec = importlib.util.spec_from_file_location("task_state_inproc", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    real_git = module._git

    def failing_git(cwd, *args, check=True):
        if args[:2] == ("worktree", "add"):
            return subprocess.CompletedProcess(args, 128, stdout="",
                                               stderr="simulated worktree add failure")
        return real_git(cwd, *args, check=check)

    module._git = failing_git
    try:
        try:
            module._switch_inline_to_worktree(tmp_path, tid)
            assert False, "expected fail() to raise SystemExit"
        except SystemExit:
            pass
    finally:
        module._git = real_git

    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert git(tmp_path, "rev-parse", "--verify", task_branch,
               check=False).returncode == 0
    assert git(tmp_path, "rev-parse", task_branch).stdout.strip() == tip_before
    assert (tmp_path / "feature.py").exists()
    assert (tmp_path / "later.py").read_text() == "print('sau checkpoint cuoi')\n"
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"


# --- TASK-199: mode switch keeps bindingHash armed ------------------------------

def _task_state_module():
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    from task_state_test_helpers import task_state
    return task_state


def _seed_pass_evidence(repo, tid, *, with_hash=True):
    """Write PASS review/verify records bound to the task's current state."""
    ts = _task_state_module()
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    with ts.planning_mutation(repo, "test") as ctx:
        st = ts.load_state(repo)
        ctx.task_id = tid
        task = ts.get_task(st, tid)
        scope = ts.normalize_execution_scope(task["workspace"].get("executionScope"))
        evidence = task.setdefault("evidence", {})
        for kind in ("review", "verify"):
            record = {"status": "PASS", "headSha": head, "baseSha": head,
                      "executionScope": scope, "checks": []}
            if with_hash:
                record["bindingHash"] = ts.evidence_binding_hash(
                    repo, task, ts.evidence_workspace_from_record(record), [])
            evidence[kind] = record
        ts.save_state(repo, st, st["revision"])


def _binding_stale(repo, task):
    ts = _task_state_module()
    return {kind: ts.evidence_binding_stale(repo, task, task["evidence"][kind])
            for kind in ("review", "verify")}


def _assert_fresh_then_stale_on_scope_change(repo, task):
    for kind in ("review", "verify"):
        assert task["evidence"][kind].get("bindingHash"), kind
    assert _binding_stale(repo, task) == {"review": False, "verify": False}
    task["fileScope"] = list(task.get("fileScope") or []) + ["new/scope/**"]
    assert _binding_stale(repo, task) == {"review": True, "verify": True}


def _inline_task_with_diff(tmp_path):
    setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    (tmp_path / "feature.py").write_text("print('feature')\n")
    return tid


def _worktree_task_with_commit(tmp_path):
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    task = read_task(tmp_path, tid)
    worktree_path = worktree_path_of(tmp_path, task)
    git(tmp_path, "worktree", "add", "-b", task["workspace"]["branch"], str(worktree_path), branch)
    (worktree_path / "wt.py").write_text("print('wt')\n")
    git(worktree_path, "add", "-A")
    git(worktree_path, "commit", "-q", "-m", "wt change")
    return tid


def test_inline_to_worktree_keeps_binding_hash_armed(tmp_path):
    tid = _inline_task_with_diff(tmp_path)
    _seed_pass_evidence(tmp_path, tid)
    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert res.returncode == 0, res.stderr
    task = read_task(tmp_path, tid)
    assert task["evidence"]["review"]["executionScope"] == "worktree"
    _assert_fresh_then_stale_on_scope_change(tmp_path, task)


def test_worktree_to_inline_keeps_binding_hash_armed(tmp_path):
    tid = _worktree_task_with_commit(tmp_path)
    _seed_pass_evidence(tmp_path, tid)
    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stderr
    task = read_task(tmp_path, tid)
    assert task["evidence"]["review"]["executionScope"] == "default-branch"
    _assert_fresh_then_stale_on_scope_change(tmp_path, task)


def test_mode_switch_does_not_launder_already_stale_binding(tmp_path):
    tid = _inline_task_with_diff(tmp_path)
    _seed_pass_evidence(tmp_path, tid)
    ts = _task_state_module()
    with ts.planning_mutation(tmp_path, "test") as ctx:
        st = ts.load_state(tmp_path)
        ctx.task_id = tid
        task = ts.get_task(st, tid)
        # feature.py must stay in scope: TASK-303 refuses foreign dirt on materialize.
        task["fileScope"] = list(task.get("fileScope") or []) + ["feature.py", "drift/**"]
        ts.save_state(tmp_path, st, st["revision"])
    before = read_task(tmp_path, tid)["evidence"]["review"]["bindingHash"]
    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert res.returncode == 0, res.stderr
    task = read_task(tmp_path, tid)
    assert task["evidence"]["review"]["bindingHash"] == before
    assert _binding_stale(tmp_path, task) == {"review": True, "verify": True}


def test_mode_switch_to_worktree_refuses_dirty_files_outside_file_scope(tmp_path):
    # TASK-303: không mang việc dở của phiên khác sang branch task.
    tid = _inline_task_with_diff(tmp_path)
    assert run(tmp_path, "update", tid, "--file-scope", "src").returncode == 0
    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert res.returncode != 0, res.stdout + res.stderr
    assert "feature.py" in res.stderr
    assert (tmp_path / "feature.py").read_text() == "print('feature')\n"
    assert not (tmp_path / ".worktrees" / tid).exists()


def test_mode_switch_legacy_record_gains_no_binding_hash(tmp_path):
    tid = _inline_task_with_diff(tmp_path)
    _seed_pass_evidence(tmp_path, tid, with_hash=False)
    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert res.returncode == 0, res.stderr
    task = read_task(tmp_path, tid)
    for kind in ("review", "verify"):
        assert task["evidence"][kind]["executionScope"] == "worktree"
        assert "bindingHash" not in task["evidence"][kind]


# TASK-492: `--adopt-existing` re-homes an inline task whose code already sits as a
# commit on its task branch in the canonical worktree.
def _inline_task_with_existing_worktree(tmp_path, *, commit=True):
    branch = setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stdout + res.stderr
    task = read_task(tmp_path, tid)
    worktree_path = worktree_path_of(tmp_path, task)
    git(tmp_path, "worktree", "add", "-b", task["workspace"]["branch"], str(worktree_path), branch)
    if commit:
        (worktree_path / "wt.py").write_text("print('wt')\n")
        git(worktree_path, "add", "-A")
        git(worktree_path, "commit", "-q", "-m", "task change")
    return tid, worktree_path


def _lease_scope(repo, tid):
    lease = json.loads((repo / ".planning/runtime/leases" / f"{tid}.json").read_text())
    return lease["executionScope"]


def test_adopt_existing_worktree_succeeds_with_dirty_primary(tmp_path):
    tid, worktree_path = _inline_task_with_existing_worktree(tmp_path)
    _seed_pass_evidence(tmp_path, tid, with_hash=False)
    (tmp_path / "other_session.py").write_text("unrelated\n")
    before_status = git(tmp_path, "status", "--porcelain").stdout
    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree", "--adopt-existing")
    assert res.returncode == 0, res.stdout + res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out["status"] == "ok" and out["adopted"] is True
    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "worktree"
    assert worktree_path_of(tmp_path, task).resolve() == worktree_path.resolve()
    head = git(worktree_path, "rev-parse", "HEAD").stdout.strip()
    for kind in ("review", "verify"):
        assert task["evidence"][kind]["headSha"] == head
        assert task["evidence"][kind]["executionScope"] == "worktree"
    # The primary checkout is untouched: the unrelated dirty file stays.
    assert git(tmp_path, "status", "--porcelain").stdout == before_status
    assert (tmp_path / "other_session.py").read_text() == "unrelated\n"


def test_adopt_existing_worktree_updates_own_lease_scope(tmp_path):
    tid, _ = _inline_task_with_existing_worktree(tmp_path)
    assert _lease_scope(tmp_path, tid) == "default-branch"
    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree", "--adopt-existing")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _lease_scope(tmp_path, tid) == "worktree"


def test_adopt_existing_worktree_refused_when_worktree_missing(tmp_path):
    setup_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "t", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree", "--adopt-existing")
    assert res.returncode != 0
    assert "does not exist" in res.stderr, res.stdout + res.stderr
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"
    assert _lease_scope(tmp_path, tid) == "default-branch"


def test_adopt_existing_worktree_refused_when_branch_has_no_own_commit(tmp_path):
    tid, _ = _inline_task_with_existing_worktree(tmp_path, commit=False)
    res = run(tmp_path, "mode", "switch", tid, "--to", "worktree", "--adopt-existing")
    assert res.returncode != 0
    assert "no commit outside" in res.stderr, res.stdout + res.stderr
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"
    assert _lease_scope(tmp_path, tid) == "default-branch"
