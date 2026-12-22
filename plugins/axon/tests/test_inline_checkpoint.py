import importlib.util, json, os, pathlib, subprocess, sys

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"
_ENGINE = None


def engine():
    """Nạp task_state trong tiến trình để chọc thẳng vào write_inline_checkpoint.

    Cần cho hai thứ CLI không dựng nổi: bơm một race có kiểm soát vào giữa
    "đọc ref" và "ghi ref", và gọi thẳng bộ lọc stderr."""
    global _ENGINE
    if _ENGINE is None:
        spec = importlib.util.spec_from_file_location("task_state_inline_cp", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader
        spec.loader.exec_module(module)
        _ENGINE = module
    return _ENGINE


def run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


def read_state(repo):
    return json.loads((repo / ".planning/state.json").read_text(encoding="utf-8"))


def read_task(repo, task_id):
    return next(t for t in read_state(repo)["tasks"] if t["id"] == task_id)


def write_task(repo, task_id, **fields):
    """Sửa thẳng state.json (không đụng revision) để dựng tiền đề cho test."""
    state = read_state(repo)
    task = next(t for t in state["tasks"] if t["id"] == task_id)
    for key, value in fields.items():
        if key == "workspace":
            task.setdefault("workspace", {}).update(value)
        else:
            task[key] = value
    (repo / ".planning/state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def drop_workspace_key(repo, task_id, key):
    """Xoá một field workspace khỏi state.json — dựng lại đúng hiện trường một
    lượt mutate chết giữa chừng sau khi ref đã nhích."""
    state = read_state(repo)
    task = next(t for t in state["tasks"] if t["id"] == task_id)
    task.get("workspace", {}).pop(key, None)
    (repo / ".planning/state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def events(repo, task_id, event_type="progress_updated"):
    path = repo / ".planning" / "tasks" / task_id / "events.jsonl"
    records = [json.loads(line) for line in
               path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [e for e in records if e.get("type") == event_type]


def seed_repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    (tmp_path / "seed.txt").write_text("seed\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-m", "seed")
    run(tmp_path, "init")
    run(tmp_path, "config", "git", "set", "--account", "axon-cp-test")
    run(tmp_path, "default-branch", "set", "--branch", "main")



def enter_executing(repo, tid):
    """Inline progress checkpoints require step=executing (TASK-211)."""
    for step in ("ready", "executing"):
        res = run(repo, "transition", tid, "--to", step, "--force")
        assert res.returncode == 0, res.stdout + res.stderr


def inline_task(tmp_path):
    seed_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "inline work",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    enter_executing(tmp_path, tid)
    return tid


def worktree_task_with_real_commit(tmp_path):
    """Task chạy ở worktree, branch của nó đã mang một commit thật của người dùng."""
    seed_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "wt work",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    workspace = read_task(tmp_path, tid)["workspace"]
    root = pathlib.Path(workspace["worktree"])
    if not root.is_absolute():
        root = tmp_path / root
    git(tmp_path, "worktree", "add", "-b", workspace["branch"], str(root), "main")
    (root / "wt.py").write_text("print('wt')\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-m", "real work on the task branch")
    return tid, workspace["branch"], root


def test_checkpoint_writes_commit_on_task_branch(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", "--verify", branch).returncode == 0


def test_checkpoint_includes_untracked_files(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout
    assert "new.txt" in listing


def test_checkpoint_does_not_move_default_branch_head(tmp_path):
    tid = inline_task(tmp_path)
    before = git(tmp_path, "rev-parse", "main").stdout.strip()
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert git(tmp_path, "rev-parse", "main").stdout.strip() == before
    assert git(tmp_path, "branch", "--show-current").stdout.strip() == "main"


def test_checkpoint_leaves_working_tree_dirty(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    # Mã porcelain CHÍNH XÁC, không phải substring: nếu checkpoint lỡ stage vào
    # index thật thì dòng này thành "A  new.txt" và test phải đỏ.
    assert "?? new.txt" in git(tmp_path, "status", "--porcelain").stdout.splitlines()
    assert (tmp_path / "new.txt").read_text(encoding="utf-8") == "work\n"


def test_checkpoint_does_not_touch_the_real_index(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "staged.txt").write_text("staged\n", encoding="utf-8")
    git(tmp_path, "add", "staged.txt")
    staged_before = git(tmp_path, "diff", "--cached", "--name-only").stdout
    tree_before = git(tmp_path, "write-tree").stdout.strip()
    assert staged_before.split() == ["staged.txt"]

    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")

    assert git(tmp_path, "diff", "--cached", "--name-only").stdout == staged_before
    assert git(tmp_path, "write-tree").stdout.strip() == tree_before
    assert "?? new.txt" in git(tmp_path, "status", "--porcelain").stdout.splitlines()
    # …nhưng checkpoint vẫn phải bắt được file mới, tức nó dựng cây ở index tạm.
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert "new.txt" in git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout


def test_default_branch_guard_stays_quiet_after_a_checkpoint(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert read_task(tmp_path, tid)["workspace"].get("inlineCheckpointSha")

    res = run(tmp_path, "worktree", "validate", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    payload = json.loads(res.stdout)
    assert payload["valid"] is True, payload
    assert payload["issues"] == []


def test_checkpoint_captures_a_modified_tracked_file(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "seed.txt").write_text("seed changed\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    blob = git(tmp_path, "show", f"{branch}:seed.txt").stdout
    assert blob == "seed changed\n"
    assert (tmp_path / "seed.txt").read_text(encoding="utf-8") == "seed changed\n"


def test_checkpoint_captures_a_deleted_tracked_file(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "seed.txt").unlink()
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert "seed.txt" not in listing
    assert not (tmp_path / "seed.txt").exists()


def test_second_checkpoint_chains_on_the_first(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    first = read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"]
    (tmp_path / "b.txt").write_text("b\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s2", "--status", "completed")
    second = read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"]
    assert second != first
    assert git(tmp_path, "rev-parse", f"{second}^").stdout.strip() == first


def test_third_checkpoint_keeps_extending_the_same_chain(tmp_path):
    tid = inline_task(tmp_path)
    shas = []
    for index, name in enumerate(("a.txt", "b.txt", "c.txt"), start=1):
        (tmp_path / name).write_text(f"{name}\n", encoding="utf-8")
        res = run(tmp_path, "progress", tid,
                  "--subtask-id", f"s{index}", "--status", "completed")
        assert res.returncode == 0, res.stderr
        shas.append(read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"])
    assert len(set(shas)) == 3
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", branch).stdout.strip() == shas[2]
    assert git(tmp_path, "rev-parse", f"{shas[2]}^").stdout.strip() == shas[1]
    assert git(tmp_path, "rev-parse", f"{shas[2]}^^").stdout.strip() == shas[0]
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert {"a.txt", "b.txt", "c.txt"} <= set(listing)


# --- ba nhánh của quyết định "ref này có phải của ta không" ---------------------


def test_first_checkpoint_creates_the_branch_ref_that_did_not_exist(tmp_path):
    tid = inline_task(tmp_path)
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", "--verify", "--quiet",
               f"refs/heads/{branch}").returncode != 0
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    sha = read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"]
    assert git(tmp_path, "rev-parse", f"refs/heads/{branch}").stdout.strip() == sha
    assert "axon inline checkpoint" in git(
        tmp_path, "reflog", "show", f"refs/heads/{branch}").stdout


def test_checkpoint_refuses_a_branch_that_moved_off_the_recorded_chain(tmp_path):
    tid = inline_task(tmp_path)
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    workspace = read_task(tmp_path, tid)["workspace"]
    first, branch = workspace["inlineCheckpointSha"], workspace["branch"]

    # Ai đó đẩy branch task sang chỗ khác — chuỗi checkpoint không còn là của ta.
    foreign = git(tmp_path, "rev-parse", "main").stdout.strip()
    git(tmp_path, "update-ref", f"refs/heads/{branch}", foreign)

    (tmp_path / "b.txt").write_text("b\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s2", "--status", "completed")
    assert res.returncode == 0, res.stderr
    assert git(tmp_path, "rev-parse", f"refs/heads/{branch}").stdout.strip() == foreign
    assert read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"] == first
    latest = events(tmp_path, tid)[-1]
    assert "inlineCheckpointSha" not in latest
    assert "inlineCheckpointError" not in latest
    # Từ chối = lưới an toàn TẮT tới hết đời task. Nó phải để lại dấu vết đọc
    # được trong events.jsonl, không được im lặng y hệt "không có gì để làm".
    skipped = latest["inlineCheckpointSkipped"]
    assert skipped["reason"] == "branch-not-ours"
    assert skipped["observedSha"] == foreign
    assert skipped["recordedSha"] == first


def test_progress_after_mode_switch_to_inline_keeps_the_task_branch(tmp_path):
    """Original bug: a branch the switch could not retire (here its backup ref is
    locked) was overwritten by the next `progress`, moving its worktree's HEAD too."""
    tid, branch, worktree = worktree_task_with_real_commit(tmp_path)
    existing = git(tmp_path, "rev-parse", branch).stdout.strip()
    lock = tmp_path / ".git" / "refs" / "axon" / "mode-switch" / tid / f"{existing[:12]}.lock"
    lock.parent.mkdir(parents=True)
    lock.touch()

    res = run(tmp_path, "mode", "switch", tid, "--to", "inline")
    assert res.returncode == 0, res.stderr
    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "default-branch"
    assert task["workspace"]["branch"] == branch

    enter_executing(tmp_path, tid)
    (tmp_path / "more.txt").write_text("more\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr
    assert f"git branch -D {branch}" in res.stderr

    assert git(tmp_path, "rev-parse", branch).stdout.strip() == existing
    assert git(tmp_path, "merge-base", "--is-ancestor",
               existing, branch).returncode == 0
    assert "wt.py" in git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout
    assert "inlineCheckpointSha" not in read_task(tmp_path, tid)["workspace"]
    # Worktree liên kết đang checkout branch đó cũng không bị dịch HEAD.
    assert git(worktree, "rev-parse", "HEAD").stdout.strip() == existing
    # …và người vận hành phải biết là từ đây task inline chạy KHÔNG có lưới.
    skipped = events(tmp_path, tid)[-1]["inlineCheckpointSkipped"]
    assert skipped["observedSha"] == existing
    assert skipped["recordedSha"] == ""


def test_checkpoint_adopts_a_ref_that_ran_ahead_of_state(tmp_path):
    """Cửa sổ "update-ref xong, state chưa kịp ghi": ref chạy trước state vĩnh
    viễn (append event hỏng, lệnh bỏ dở). Chuỗi vẫn là của ta, nên lượt progress
    sau phải NHẬN LẠI ref và nối tiếp, chứ không chết câm tới hết đời task."""
    tid = inline_task(tmp_path)
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    workspace = read_task(tmp_path, tid)["workspace"]
    orphan, branch = workspace["inlineCheckpointSha"], workspace["branch"]
    drop_workspace_key(tmp_path, tid, "inlineCheckpointSha")

    (tmp_path / "b.txt").write_text("b\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s2", "--status", "completed")
    assert res.returncode == 0, res.stderr

    adopted = read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"]
    assert adopted != orphan
    assert git(tmp_path, "rev-parse", f"{adopted}^").stdout.strip() == orphan
    assert git(tmp_path, "rev-parse", f"refs/heads/{branch}").stdout.strip() == adopted
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert {"a.txt", "b.txt"} <= set(listing)
    latest = events(tmp_path, tid)[-1]
    assert latest["inlineCheckpointSha"] == adopted
    assert "inlineCheckpointSkipped" not in latest
    assert "inlineCheckpointError" not in latest


def test_checkpoint_recreates_a_deleted_ref_on_top_of_the_recorded_chain(tmp_path):
    """State nhớ sha nhưng ref bị xoá: commit cũ vẫn còn nên chuỗi phải được nối
    tiếp và branch dựng lại, không phải bắt đầu lại từ baseline."""
    tid = inline_task(tmp_path)
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    workspace = read_task(tmp_path, tid)["workspace"]
    first, branch = workspace["inlineCheckpointSha"], workspace["branch"]
    git(tmp_path, "update-ref", "-d", f"refs/heads/{branch}")
    assert git(tmp_path, "rev-parse", "--verify", "--quiet",
               f"refs/heads/{branch}").returncode != 0

    (tmp_path / "b.txt").write_text("b\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s2", "--status", "completed")
    assert res.returncode == 0, res.stderr

    second = read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"]
    assert second != first
    assert git(tmp_path, "rev-parse", f"{second}^").stdout.strip() == first
    assert git(tmp_path, "rev-parse", f"refs/heads/{branch}").stdout.strip() == second
    latest = events(tmp_path, tid)[-1]
    assert "inlineCheckpointSkipped" not in latest
    assert "inlineCheckpointError" not in latest


def test_unresolvable_recorded_sha_falls_back_to_the_pre_execute_baseline(tmp_path):
    """Branch bị xoá và commit đã prune: giữ nguyên sha đã ghi thì read-tree hỏng
    ở MỌI lượt progress còn lại. Phải rơi về baseline pre-execute và chạy tiếp."""
    tid = inline_task(tmp_path)
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    workspace = read_task(tmp_path, tid)["workspace"]
    branch, base = workspace["branch"], workspace["preExecuteHeadSha"]
    assert base
    git(tmp_path, "update-ref", "-d", f"refs/heads/{branch}")
    write_task(tmp_path, tid, workspace={"inlineCheckpointSha": "0" * 40})

    (tmp_path / "b.txt").write_text("b\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s2", "--status", "completed")
    assert res.returncode == 0, res.stderr

    sha = read_task(tmp_path, tid)["workspace"]["inlineCheckpointSha"]
    assert sha != "0" * 40
    assert git(tmp_path, "rev-parse", f"{sha}^").stdout.strip() == base
    assert git(tmp_path, "rev-parse", f"refs/heads/{branch}").stdout.strip() == sha
    latest = events(tmp_path, tid)[-1]
    assert "inlineCheckpointError" not in latest
    assert "inlineCheckpointSkipped" not in latest


def test_create_path_refuses_a_ref_that_appeared_after_the_read(tmp_path):
    """Đường TẠO phải mang old-value rỗng ("phải chưa tồn tại"). Bỏ đối số đó đi
    thì một ref xuất hiện giữa lúc đọc và lúc ghi sẽ bị đè mất — đúng thứ CAS
    sinh ra để chặn. Race được bơm có kiểm soát nên test không phập phù."""
    tid = inline_task(tmp_path)
    task = read_task(tmp_path, tid)
    ref = f"refs/heads/{task['workspace']['branch']}"
    foreign = git(tmp_path, "rev-parse", "main").stdout.strip()
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")

    module = engine()
    real_git = module._git

    def racing_git(repo, *args, **kwargs):
        result = real_git(repo, *args, **kwargs)
        if args[:2] == ("rev-parse", "--verify") and args[-1] == ref \
                and result.returncode != 0:
            # Ref ra đời NGAY SAU khi hàm kết luận "chưa tồn tại".
            real_git(repo, "update-ref", ref, foreign)
        return result

    outcome = {}
    module._git = racing_git
    try:
        sha = module.write_inline_checkpoint(tmp_path, task, outcome)
    finally:
        module._git = real_git

    assert sha is None
    assert outcome["error"]["step"] == "update-ref"
    assert git(tmp_path, "rev-parse", ref).stdout.strip() == foreign


# --- thứ tự event/state và tín hiệu hỏng ---------------------------------------


def test_checkpoint_event_precedes_state_and_carries_the_revision(tmp_path):
    tid = inline_task(tmp_path)
    write_task(tmp_path, tid, updatedAt="2000-01-01T00:00:00Z",
               lastActivityAt="2000-01-01T00:00:00Z")
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr

    state = read_state(tmp_path)
    task = next(t for t in state["tasks"] if t["id"] == tid)
    latest = events(tmp_path, tid)[-1]
    assert latest["inlineCheckpointSha"] == task["workspace"]["inlineCheckpointSha"]
    # stateRevision phải khớp revision canonical: reconcile_events_ahead_of_state
    # chỉ nhìn thấy lượt nhích state này qua đúng field đó.
    assert latest["stateRevision"] == state["revision"]
    assert task["updatedAt"] != "2000-01-01T00:00:00Z"
    assert task["lastActivityAt"] == task["updatedAt"]


def test_progress_without_a_checkpoint_omits_the_checkpoint_fields(tmp_path):
    tid = inline_task(tmp_path)
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr
    latest = events(tmp_path, tid)[-1]
    assert "inlineCheckpointSha" not in latest
    assert "inlineCheckpointError" not in latest
    assert "stateRevision" not in latest


def test_failed_checkpoint_is_recorded_instead_of_silently_null(tmp_path):
    tid = inline_task(tmp_path)
    # Baseline không còn giải quyết được -> read-tree hỏng ở MỌI lượt progress:
    # đúng loại hỏng vĩnh viễn mà "inlineCheckpointSha: null" từng giấu đi.
    write_task(tmp_path, tid, workspace={"preExecuteHeadSha": "0" * 40})
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr

    # Sổ event một mình là chưa đủ: loại hỏng này lặp lại ở MỌI lượt progress
    # còn lại, nên nó phải kêu ra stderr ít nhất một lần — mà không đổi exit code.
    assert "[axon] inline checkpoint failed at step read-tree" in res.stderr

    latest = events(tmp_path, tid)[-1]
    assert latest["inlineCheckpointError"]["step"] == "read-tree"
    stderr = latest["inlineCheckpointError"]["stderr"]
    assert stderr
    # Sổ event này được push đi nơi khác: một dòng lỗi, không đường dẫn tuyệt đối.
    assert stderr.startswith("fatal:")
    assert "\n" not in stderr and len(stderr) <= 160
    assert str(tmp_path) not in stderr
    assert "inlineCheckpointSha" not in latest
    assert "inlineCheckpointSha" not in read_task(tmp_path, tid)["workspace"]
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", "--verify", "--quiet",
               f"refs/heads/{branch}").returncode != 0


def test_recorded_git_stderr_drops_paths_and_keeps_one_line(tmp_path):
    """`.planning` là repo git có đường push riêng, nên stderr chép nguyên xi là
    rò đường dẫn tuyệt đối + username ra khỏi máy."""
    module = engine()
    home = os.path.expanduser("~")

    identity = ("\n*** Please tell me who you are.\n\nRun\n\n"
                '  git config --global user.email "you@example.com"\n'
                "  git config --global user.name \"Your Name\"\n\n"
                "to set your account's default identity.\n\n"
                f"fatal: unable to auto-detect email address at {tmp_path}/wt\n")
    scrubbed = module._redact_git_stderr(tmp_path, identity)
    assert scrubbed.startswith("fatal: unable to auto-detect email address")
    assert "Please tell me who you are" not in scrubbed
    assert "you@example.com" not in scrubbed
    assert str(tmp_path) not in scrubbed

    housed = module._redact_git_stderr(
        tmp_path, f"error: could not lock config file {home}/.gitconfig")
    assert housed.startswith("error: could not lock config file")
    assert home not in housed

    assert len(module._redact_git_stderr(tmp_path, "fatal: " + "x" * 400)) <= 160
    assert module._redact_git_stderr(tmp_path, "") == ""
    # Không có dòng fatal:/error: thì vẫn phải giữ tín hiệu (ca "unexpected").
    assert module._redact_git_stderr(
        tmp_path, "TypeError: boom") == "TypeError: boom"


def test_checkpoint_never_targets_the_default_branch(tmp_path):
    """Tiền đề trung tâm của cả thiết kế: KHÔNG BAO GIỜ dời ref default branch.

    Hôm nay ca này bị chặn như hệ quả phụ của luật "range rỗng" trong
    `inline_checkpoint_chain_extends` — sửa luật đó là mất chốt chặn mà không ai
    biết. Nên test soi ĐÚNG lý do từ chối: bỏ guard tường minh đi thì reason rơi
    về "branch-not-ours" và test này đỏ."""
    tid = inline_task(tmp_path)
    before = git(tmp_path, "rev-parse", "refs/heads/main").stdout.strip()
    # Dựng tiền đề bằng cách ghi thẳng state.json (state sửa tay / migrate hỏng /
    # default branch bị đổi giữa chừng đều ra đúng hình dạng này).
    write_task(tmp_path, tid, workspace={"branch": "main"})
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr

    assert git(tmp_path, "rev-parse", "refs/heads/main").stdout.strip() == before
    latest = events(tmp_path, tid)[-1]
    assert "inlineCheckpointSha" not in latest
    assert latest["inlineCheckpointSkipped"]["reason"] == "branch-is-default-branch"
    assert "inlineCheckpointSha" not in read_task(tmp_path, tid)["workspace"]
    # Lưới an toàn tắt thì người dùng phải nghe thấy, không chỉ nằm trong sổ event.
    assert "[axon] inline checkpoint skipped" in res.stderr


def test_failing_status_probe_is_recorded_not_read_as_a_clean_tree(tmp_path):
    """Probe `status` hỏng KHÁC hẳn "cây sạch", và đây là lệnh git đầu tiên của
    checkpoint với task inline mới — đọc nhầm nó là tắt lưới an toàn cho MỌI lượt
    progress của cả run mà không nói một câu nào.

    Dựng bằng đúng cơ chế thật: repo mang `core.alternateRefsCommand` thì `_git`
    từ chối chạy và trả kết quả TỔNG HỢP (`returncode=128`, `stdout=""`)."""
    tid = inline_task(tmp_path)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    git(tmp_path, "config", "core.alternateRefsCommand", "true")

    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr

    latest = events(tmp_path, tid)[-1]
    assert latest["inlineCheckpointError"]["step"] == "status"
    assert "[axon] inline checkpoint failed at step status" in res.stderr
    assert "inlineCheckpointSha" not in latest
    assert "inlineCheckpointSha" not in read_task(tmp_path, tid)["workspace"]


def test_status_probe_failure_is_surfaced_when_injected_directly(tmp_path):
    """Cùng một luật, chọc thẳng vào hàm: bất kỳ returncode khác 0 nào của
    `status` cũng phải đi ra kênh `error` kèm tên step, chứ không phải im lặng —
    không phụ thuộc vào việc gitio chặn bằng cơ chế nào."""
    tid = inline_task(tmp_path)
    task = read_task(tmp_path, tid)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")

    module = engine()
    real_git = module._git

    def failing_status(repo, *args, **kwargs):
        if args[:1] == ("status",):
            return subprocess.CompletedProcess(
                ["git", "status"], 128, "",
                "fatal: detected dubious ownership in repository\n")
        return real_git(repo, *args, **kwargs)

    outcome = {}
    module._git = failing_status
    try:
        sha = module.write_inline_checkpoint(tmp_path, task, outcome)
    finally:
        module._git = real_git

    assert sha is None
    assert outcome["error"]["step"] == "status"
    assert outcome["error"]["stderr"].startswith("fatal:")
    assert "skipped" not in outcome
    branch = task["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", "--verify", "--quiet",
               f"refs/heads/{branch}").returncode != 0


def test_missing_baseline_is_reported_instead_of_a_silent_no_op(tmp_path):
    """Repo chưa xác nhận `project.defaultBranch` thì `lease acquire --scope
    default-branch` không đóng dấu `preExecuteHeadSha`, nên checkpoint không có
    parent để nối. Không có gì để CHẠY, nhưng có rất nhiều thứ để MẤT: lưới tắt
    suốt đời task trong khi working tree đầy việc chưa lưu."""
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    (tmp_path / "seed.txt").write_text("seed\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-m", "seed")
    run(tmp_path, "init")
    run(tmp_path, "config", "git", "set", "--account", "axon-cp-test")
    # Cố ý KHÔNG chạy `default-branch set`.
    tid = run(tmp_path, "create", "--title", "inline work",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1",
              "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    assert not read_task(tmp_path, tid)["workspace"].get("preExecuteHeadSha")

    enter_executing(tmp_path, tid)
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr

    latest = events(tmp_path, tid)[-1]
    assert latest["inlineCheckpointSkipped"]["reason"] == "no-checkpoint-baseline"
    assert "inlineCheckpointSha" not in latest
    assert "inlineCheckpointError" not in latest
    assert "[axon] inline checkpoint skipped (no-checkpoint-baseline)" in res.stderr
    # Đường từ chối vẫn phải KHÔNG ghi gì: không ref, không reflog.
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", "--verify", "--quiet",
               f"refs/heads/{branch}").returncode != 0


def test_clean_tree_records_no_checkpoint(tmp_path):
    tid = inline_task(tmp_path)
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert "inlineCheckpointSha" not in read_task(tmp_path, tid)["workspace"]


def test_worktree_scoped_task_records_no_checkpoint(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    (tmp_path / "seed.txt").write_text("seed\n", encoding="utf-8")
    git(tmp_path, "add", "seed.txt")
    git(tmp_path, "commit", "-m", "seed")
    run(tmp_path, "init")
    run(tmp_path, "config", "git", "set", "--account", "axon-cp-test")
    tid = run(tmp_path, "create", "--title", "wt work",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    (tmp_path / "new.txt").write_text("work\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert "inlineCheckpointSha" not in read_task(tmp_path, tid)["workspace"]


def test_progress_rejects_default_branch_code_commit_without_mutating_ledger(tmp_path):
    tid = inline_task(tmp_path)
    progress_path = tmp_path / ".planning" / "tasks" / tid / "progress.json"
    events_path = tmp_path / ".planning" / "tasks" / tid / "events.jsonl"
    progress_before = progress_path.read_text(encoding="utf-8")
    events_before = events_path.read_text(encoding="utf-8")

    (tmp_path / "committed.py").write_text("print('wrong branch')\n", encoding="utf-8")
    git(tmp_path, "add", "committed.py")
    git(tmp_path, "commit", "-m", "direct default branch commit")

    result = run(tmp_path, "progress", tid, "--subtask-id", "s1",
                 "--status", "completed", "--commit", "HEAD")

    assert result.returncode == 3
    payload = json.loads(result.stderr.strip().splitlines()[-1])
    assert payload["issues"][0]["code"] == "default_branch_code_commit_detected"
    assert progress_path.read_text(encoding="utf-8") == progress_before
    assert events_path.read_text(encoding="utf-8") == events_before


# TASK-303: file bẩn của phiên khác (ngoài fileScope) không được lên branch task.

def test_checkpoint_skips_dirty_files_outside_file_scope(tmp_path):
    tid = inline_task(tmp_path)
    write_task(tmp_path, tid, fileScope=["src"])
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a\n", encoding="utf-8")
    (tmp_path / "foreign.txt").write_text("other session\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert "src/a.py" in listing
    assert "foreign.txt" not in listing
    assert (tmp_path / "foreign.txt").exists()
    assert events(tmp_path, tid)[-1]["inlineCheckpointForeignPaths"] == ["foreign.txt"]
    assert "foreign.txt" in res.stderr


def test_checkpoint_keeps_foreign_tracked_edit_out_of_the_tree(tmp_path):
    tid = inline_task(tmp_path)
    write_task(tmp_path, tid, fileScope=["src"])
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a\n", encoding="utf-8")
    (tmp_path / "seed.txt").write_text("foreign edit\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "show", f"{branch}:seed.txt").stdout == "seed\n"


def test_checkpoint_after_a_deleted_tracked_file_keeps_working(tmp_path):
    # TASK-443: the 2nd checkpoint passed the already-removed path to `add` literally,
    # failed "pathspec did not match", and every later checkpoint failed the same way.
    tid = inline_task(tmp_path)
    write_task(tmp_path, tid, fileScope=["src", "seed.txt"])
    (tmp_path / "seed.txt").unlink()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    (tmp_path / "src" / "b.py").write_text("b\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s2", "--status", "completed")
    assert res.returncode == 0, res.stderr
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert "src/b.py" in listing and "seed.txt" not in listing


def test_checkpoint_drops_a_deleted_untracked_file_from_the_chain(tmp_path):
    # TASK-445: a new file checkpointed once, then deleted, stayed in the branch tree.
    tid = inline_task(tmp_path)
    write_task(tmp_path, tid, fileScope=["src"])
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "old.py").write_text("old\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    (tmp_path / "src" / "old.py").unlink()
    (tmp_path / "src" / "new.py").write_text("new\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s2", "--status", "completed")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert "src/new.py" in listing and "src/old.py" not in listing


def test_checkpoint_with_only_foreign_dirt_records_no_commit(tmp_path):
    tid = inline_task(tmp_path)
    write_task(tmp_path, tid, fileScope=["src"])
    (tmp_path / "foreign.txt").write_text("other session\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    assert git(tmp_path, "rev-parse", "--verify", "--quiet", branch).returncode != 0
    assert "inlineCheckpointSha" not in read_task(tmp_path, tid)["workspace"]


def test_unexcluded_planning_dir_is_not_counted_as_foreign(tmp_path):
    tid = inline_task(tmp_path)
    task = read_task(tmp_path, tid)
    task["fileScope"] = ["src"]
    git(tmp_path, "config", "core.excludesFile", "/dev/null")
    (tmp_path / ".git" / "info" / "exclude").write_text("", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a\n", encoding="utf-8")
    in_scope, foreign = engine().inline_scoped_dirty_paths(tmp_path, task)
    assert in_scope == ["src/a.py"]
    assert foreign == []


def test_attached_only_dirty_path_is_in_scope(tmp_path):
    # Fails before TASK-400: scope was fileScope only -> ([], ["notes.txt"]).
    seed_repo(tmp_path)
    (tmp_path / "notes.txt").write_text("n\n", encoding="utf-8")
    task = {"fileScope": ["src"], "attachedPaths": ["notes.txt"]}
    in_scope, foreign = engine().inline_scoped_dirty_paths(tmp_path, task)
    assert in_scope == ["notes.txt"]
    assert foreign == []


def test_attached_paths_alone_still_scope(tmp_path):
    # Fails before TASK-400: empty fileScope returned None (no scoping at all).
    seed_repo(tmp_path)
    (tmp_path / "notes.txt").write_text("n\n", encoding="utf-8")
    (tmp_path / "foreign.txt").write_text("f\n", encoding="utf-8")
    task = {"fileScope": [], "attachedPaths": ["./notes.txt"]}
    scoped = engine().inline_scoped_dirty_paths(tmp_path, task)
    assert scoped is not None
    assert scoped == (["notes.txt"], ["foreign.txt"])


def test_checkpoint_stages_attached_only_dirty_path(tmp_path):
    # Fails before TASK-400: notes.txt counted as foreign, no checkpoint branch.
    tid = inline_task(tmp_path)
    write_task(tmp_path, tid, fileScope=["src"], attachedPaths=["notes.txt"])
    (tmp_path / "notes.txt").write_text("n\n", encoding="utf-8")
    res = run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert res.returncode == 0, res.stderr
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert "notes.txt" in listing
    assert "notes.txt" not in (events(tmp_path, tid)[-1].get(
        "inlineCheckpointForeignPaths") or [])


def test_checkpoint_without_file_scope_still_captures_everything(tmp_path):
    tid = inline_task(tmp_path)
    write_task(tmp_path, tid, fileScope=[])
    (tmp_path / "foreign.txt").write_text("x\n", encoding="utf-8")
    run(tmp_path, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    listing = git(tmp_path, "ls-tree", "--name-only", "-r", branch).stdout.split()
    assert "foreign.txt" in listing
