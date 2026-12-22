import importlib.util, json, os, subprocess, sys, pathlib, tempfile

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"
_ENGINE = None


def engine():
    """Nạp task_state trong tiến trình để chọc thẳng vào hàm dịch policy.

    Cần vì qua CLI không phân biệt được "policy trả worktree" với "policy im
    lặng, lease rơi về fallback worktree" — hai thứ đó cho ra cùng một payload."""
    global _ENGINE
    if _ENGINE is None:
        spec = importlib.util.spec_from_file_location("task_state_exec_scope", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader
        spec.loader.exec_module(module)
        _ENGINE = module
    return _ENGINE

def run(repo, *args):
    # Isolated AXON home: direct runs must not inherit machine-wide configuration.
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, AXON_KIT_HOME=home)
        return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                              capture_output=True, text=True, env=env)

def init_task(repo):
    run(repo, "init")
    # Cached non-secret git identity keeps task creation hermetic: no origin
    # remote / authenticated CLI probe needed in this throwaway temp repo.
    run(repo, "config", "git", "set", "--account", "axon-scope-test")
    out = run(repo, "create", "--title", "t", "--preset", "fast-track").stdout.strip()
    return out.splitlines()[-1]

def test_lease_records_execution_scope(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    lease = json.loads(res.stdout)
    assert lease["executionScope"] == "default-branch"

def test_lease_defaults_to_worktree_scope(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    lease = json.loads(run(tmp_path, "lease", tid, "acquire", "--holder", "h1").stdout)
    assert lease["executionScope"] == "worktree"

def read_task(repo, task_id):
    data = json.loads((repo / ".planning/state.json").read_text(encoding="utf-8"))
    return next(task for task in data["tasks"] if task["id"] == task_id)


def test_lease_scope_persists_on_task_workspace(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"


def test_default_lease_scope_persists_worktree_on_task_workspace(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1")
    assert res.returncode == 0, res.stderr
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "worktree"


def test_reacquire_without_scope_preserves_default_branch(tmp_path):
    import subprocess, json, sys, pathlib
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    lease = json.loads(run(tmp_path, "lease", tid, "acquire", "--holder", "h1").stdout)
    assert lease["executionScope"] == "default-branch"


def test_reacquire_after_release_without_scope_preserves_default_branch(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    run(tmp_path, "lease", tid, "release", "--holder", "h1")

    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h2")
    assert res.returncode == 0, res.stderr
    lease = json.loads(res.stdout)
    assert lease["executionScope"] == "default-branch"
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "default-branch"


def test_reacquire_after_release_without_scope_still_defaults_to_worktree(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    run(tmp_path, "lease", tid, "release", "--holder", "h1")

    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h2")
    assert res.returncode == 0, res.stderr
    lease = json.loads(res.stdout)
    assert lease["executionScope"] == "worktree"
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "worktree"


def test_default_branch_lease_records_pre_execute_head(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True)
    branch = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    tid = init_task(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", branch)
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    head = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    assert read_task(tmp_path, tid)["workspace"]["preExecuteHeadSha"] == head


def test_worktree_scope_lease_does_not_record_pre_execute_head(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    assert res.returncode == 0, res.stderr
    assert "preExecuteHeadSha" not in read_task(tmp_path, tid)["workspace"]


def test_reacquire_of_live_lease_does_not_move_pre_execute_baseline(tmp_path):
    # A same-holder re-acquire while the lease is still live (no release in between)
    # must NOT move the baseline forward, even if the default branch advanced in the
    # meantime -- otherwise a stray code commit landing during that window would be
    # silently absorbed into the new baseline and the guard would miss it.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True)
    branch = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    tid = init_task(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", branch)
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    original_baseline = read_task(tmp_path, tid)["workspace"]["preExecuteHeadSha"]

    # Advance the default branch (simulating a stray commit landing while the lease
    # is still live) and re-acquire without releasing.
    (tmp_path / "app.py").write_text("print('hi')\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "stray"], check=True)
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    assert read_task(tmp_path, tid)["workspace"]["preExecuteHeadSha"] == original_baseline


def test_fresh_acquire_after_release_moves_pre_execute_baseline(tmp_path):
    # A genuinely fresh acquire (previous lease released) legitimately re-baselines --
    # this is how the default branch advancing between separate sessions (e.g. another
    # task's ship) is absorbed without falsely blocking a later resume.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True)
    branch = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    tid = init_task(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", branch)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    run(tmp_path, "lease", tid, "release", "--holder", "h1")

    (tmp_path / "other.py").write_text("print('other task shipped')\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "other task ship"], check=True)
    new_head = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()

    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    assert read_task(tmp_path, tid)["workspace"]["preExecuteHeadSha"] == new_head


def test_executing_task_reacquire_after_release_preserves_original_baseline(tmp_path):
    """A lost lease must not launder commits made during inline execution."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("base\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "base"], check=True)
    branch = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True, check=True).stdout.strip()
    tid = init_task(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", branch)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    original_baseline = read_task(tmp_path, tid)["workspace"]["preExecuteHeadSha"]

    state_path = tmp_path / ".planning" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    next(task for task in state["tasks"] if task["id"] == tid)["step"] = "executing"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    run(tmp_path, "lease", tid, "release", "--holder", "h1")

    offending = []
    for index in range(2):
        path = tmp_path / f"app_{index}.py"
        path.write_text(f"print({index})\n")
        subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(tmp_path), "commit", "-q", "-m", f"stray {index}"],
            check=True)
        offending.append(subprocess.run(
            ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True).stdout.strip())

    reacquire = run(tmp_path, "lease", tid, "acquire", "--holder", "h2",
                    "--scope", "default-branch")
    assert reacquire.returncode == 0, reacquire.stderr
    assert read_task(tmp_path, tid)["workspace"]["preExecuteHeadSha"] == original_baseline

    validation = run(tmp_path, "worktree", "validate", tid, "--json")
    assert validation.returncode == 3, validation.stderr
    payload = json.loads(validation.stdout)
    assert payload["valid"] is False
    issue = next(item for item in payload["issues"]
                 if item["code"] == "default_branch_code_commit_detected")
    assert issue["commits"] == offending


def test_executing_inline_task_without_baseline_cannot_reacquire(tmp_path):
    """A resumed inline task cannot adopt the current HEAD as invented history."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("base\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "base"], check=True)
    branch = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True, check=True).stdout.strip()
    tid = init_task(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", branch)

    state_path = tmp_path / ".planning" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    task = next(task for task in state["tasks"] if task["id"] == tid)
    task["step"] = "executing"
    task["workspace"]["executionScope"] = "default-branch"
    task["workspace"].pop("preExecuteHeadSha", None)
    state_path.write_text(json.dumps(state), encoding="utf-8")

    reacquire = run(tmp_path, "lease", tid, "acquire", "--holder", "h2",
                    "--scope", "default-branch")
    assert reacquire.returncode != 0
    assert "missing_pre_execute_baseline" in reacquire.stderr
    # Từ chối phải chỉ ra đường thoát có thật, không chỉ nói "sửa state".
    assert f"mode switch {tid} --to worktree" in reacquire.stderr
    assert not (tmp_path / ".planning" / "runtime" / "leases" / f"{tid}.json").exists()


def test_missing_baseline_remediation_is_followable(tmp_path):
    """The recovery path the refusal advertises must actually work end to end."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("base\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "base"], check=True)
    branch = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True, check=True).stdout.strip()
    tid = init_task(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", branch)

    state_path = tmp_path / ".planning" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    task = next(task for task in state["tasks"] if task["id"] == tid)
    task["step"] = "executing"
    task["workspace"]["executionScope"] = "default-branch"
    task["workspace"].pop("preExecuteHeadSha", None)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    (tmp_path / "README.md").write_text("work in progress\n")

    refused = run(tmp_path, "lease", tid, "acquire", "--holder", "h2",
                  "--scope", "default-branch")
    assert refused.returncode != 0
    assert f"mode switch {tid} --to worktree" in refused.stderr
    # Lệnh được khuyên phải chạy được nguyên văn: `lease` bắt buộc --holder.
    assert f"lease {tid} acquire --holder <holder> --scope worktree" in refused.stderr

    switched = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert switched.returncode == 0, switched.stderr
    acquired = run(tmp_path, "lease", tid, "acquire", "--holder", "h2",
                   "--scope", "worktree")
    assert acquired.returncode == 0, acquired.stderr
    assert json.loads(acquired.stdout)["executionScope"] == "worktree"
    status = subprocess.run(["git", "-C", str(tmp_path), "status", "--short",
                             "--", "README.md"],
                            capture_output=True, text=True, check=True).stdout
    assert status == ""


def test_second_task_acquire_default_branch_blocked_while_first_live(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid1 = init_task(tmp_path)
    tid2 = run(tmp_path, "create", "--title", "t2", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    res1 = run(tmp_path, "lease", tid1, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res1.returncode == 0, res1.stderr
    res2 = run(tmp_path, "lease", tid2, "acquire", "--holder", "h2", "--scope", "default-branch")
    assert res2.returncode != 0
    assert "inline" in res2.stderr.lower() or "default-branch" in res2.stderr.lower()


def test_second_task_acquire_default_branch_allowed_after_release(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid1 = init_task(tmp_path)
    tid2 = run(tmp_path, "create", "--title", "t2", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid1, "acquire", "--holder", "h1", "--scope", "default-branch")
    run(tmp_path, "lease", tid1, "release", "--holder", "h1")
    res2 = run(tmp_path, "lease", tid2, "acquire", "--holder", "h2", "--scope", "default-branch")
    assert res2.returncode == 0, res2.stderr


def test_same_task_reacquire_default_branch_still_allowed_while_live(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr


def test_worktree_validate_flags_lease_scope_mismatch(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True)
    branch = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    tid = init_task(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", branch)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    # Force a foreign/stale lease claiming worktree scope, diverging from persisted
    # task workspace.executionScope=default-branch.
    lease_dir = tmp_path / ".planning" / "runtime" / "leases"
    lease_file = lease_dir / f"{tid}.json"
    lease = json.loads(lease_file.read_text())
    lease["executionScope"] = "worktree"
    lease_file.write_text(json.dumps(lease))

    res = run(tmp_path, "worktree", "validate", tid, "--json")
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout)
    assert payload["leaseScopeMismatch"] == {
        "code": "lease_scope_mismatch", "persisted": "default-branch", "live": "worktree"}


def test_show_text_output_includes_execution_mode(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    res = run(tmp_path, "show", tid)
    assert res.returncode == 0, res.stderr
    assert "Execution mode" in res.stdout
    assert "default-branch" in res.stdout


def test_show_text_output_flags_lease_scope_divergence(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    lease_file = tmp_path / ".planning" / "runtime" / "leases" / f"{tid}.json"
    lease = json.loads(lease_file.read_text())
    lease["executionScope"] = "worktree"
    lease_file.write_text(json.dumps(lease))

    res = run(tmp_path, "show", tid)
    assert res.returncode == 0, res.stderr
    assert "live lease: worktree" in res.stdout


def test_preflight_candidate_includes_execution_scope(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    res = run(tmp_path, "preflight", tid)
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout)
    assert payload["requestedTask"]["executionScope"] == "default-branch"


def test_lease_rescope_to_default_branch_blocked_while_other_task_inline_live(tmp_path):
    # Task 2 holds a live *worktree* lease and re-acquires with --scope
    # default-branch while task 1 already holds a live default-branch lease.
    # This must be refused just like a fresh acquire would be -- otherwise the
    # fail-closed single-inline guard is bypassable by rescoping an existing
    # worktree lease instead of acquiring a brand new one.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid1 = init_task(tmp_path)
    tid2 = run(tmp_path, "create", "--title", "t2", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid1, "acquire", "--holder", "h1", "--scope", "default-branch")
    run(tmp_path, "lease", tid2, "acquire", "--holder", "h2", "--scope", "worktree")

    res = run(tmp_path, "lease", tid2, "acquire", "--holder", "h2", "--scope", "default-branch")
    assert res.returncode != 0
    assert read_task(tmp_path, tid2)["workspace"]["executionScope"] == "worktree"


def test_inline_lease_blocks_second_inline_but_not_worktree(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    a = init_task(tmp_path)
    run(tmp_path, "lease", a, "acquire", "--holder", "h1", "--scope", "default-branch")
    # A live worktree run must NOT block a single inline guard is asymmetric:
    single = json.loads(run(tmp_path, "execution-guard", "--mode", "single").stdout)
    assert single["allowed"] is True
    # Multi (worktree) start is allowed alongside an inline lease.
    multi = json.loads(run(tmp_path, "execution-guard", "--mode", "multi").stdout)
    assert multi["allowed"] is True


def test_single_inline_blocked_while_worktree_run_active(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    a = init_task(tmp_path)
    run(tmp_path, "lease", a, "acquire", "--holder", "h1", "--scope", "worktree")
    single = json.loads(run(tmp_path, "execution-guard", "--mode", "single").stdout)
    assert single["allowed"] is False
    assert single["conflicting"][0]["executionScope"] == "worktree"


def _import_task_state():
    sys.path.insert(0, str(SCRIPT.parent))
    import task_state
    return task_state


def test_relative_worktree_without_origin_resolves_against_repo_control_root(tmp_path):
    # BACK-COMPAT: a task with no `origin` field (every pre-existing task) must
    # resolve its relative worktree path against the running repo's control root,
    # byte-for-byte identical to the pre-origin behaviour.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    ts = _import_task_state()
    repo = tmp_path.resolve()
    task = {"id": "TASK-1", "workspace": {"branch": "task/x",
                                          "worktree": ".worktrees/TASK-1"}}
    expected = (ts.control_root(repo) / ".worktrees/TASK-1").resolve()
    assert ts.declared_task_worktree_root(repo, task) == expected
    assert ts.task_worktree_root(repo, task) is None  # path does not exist yet
    # And the exact same as if we hand-rolled the legacy resolution.
    legacy = pathlib.Path(".worktrees/TASK-1")
    legacy = (ts.control_root(repo) / legacy).resolve()
    assert ts.declared_task_worktree_root(repo, task) == legacy


def test_relative_worktree_with_matching_origin_resolves_against_repo(tmp_path):
    # `origin` == current control root -> unchanged code path (no new branch).
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    ts = _import_task_state()
    repo = tmp_path.resolve()
    task = {"id": "TASK-1",
            "origin": str(ts.control_root(repo)),
            "workspace": {"branch": "task/x", "worktree": ".worktrees/TASK-1"}}
    expected = (ts.control_root(repo) / ".worktrees/TASK-1").resolve()
    assert ts.declared_task_worktree_root(repo, task) == expected


def test_relative_worktree_with_peer_origin_resolves_against_loaded_repo(tmp_path):
    # A record loaded via `--repo running` whose `origin` still points at a
    # different control root must resolve the relative worktree under running,
    # never under the foreign origin (the invoking-session bug).
    running = tmp_path / "running"
    origin = tmp_path / "origin"
    running.mkdir(); origin.mkdir()
    subprocess.run(["git", "init", "-q", str(running)], check=True)
    subprocess.run(["git", "init", "-q", str(origin)], check=True)
    ts = _import_task_state()
    running = running.resolve(); origin = origin.resolve()
    task = {"id": "TASK-1",
            "origin": str(ts.control_root(origin)),
            "workspace": {"branch": "task/x", "worktree": ".worktrees/TASK-1"}}
    resolved = ts.declared_task_worktree_root(running, task)
    assert resolved == (ts.control_root(running) / ".worktrees/TASK-1").resolve()
    assert resolved != (ts.control_root(origin) / ".worktrees/TASK-1").resolve()


def lock_mode(repo, value, rule_id="test-execute-mode"):
    return run(repo, "policy", "rule", "add", "--id", rule_id,
               "--scope", "execute.mode", "--op", "lock", "--value", value,
               "--by", "user")


def test_locked_inline_mode_makes_lease_default_to_default_branch(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    add = lock_mode(tmp_path, "inline")
    assert add.returncode == 0, add.stderr
    lease = json.loads(run(tmp_path, "lease", tid, "acquire", "--holder", "h1").stdout)
    assert lease["executionScope"] == "default-branch"


def test_locked_parallel_mode_makes_lease_default_to_worktree(tmp_path):
    """Phải cắn được vào ĐÚNG dòng `parallel -> worktree` của bảng map.

    Chỉ assert `lease["executionScope"] == "worktree"` là vô nghĩa: `worktree`
    cũng chính là fallback cứng khi policy không nói gì, nên xoá sạch
    `execution_scope_from_policy` thì assert đó vẫn xanh. Hỏi thẳng hàm dịch:
    nó phải TRẢ LỜI "worktree", không phải None ("không có ý kiến")."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    lock_mode(tmp_path, "parallel")
    assert engine().execution_scope_from_policy(tmp_path) == "worktree"
    lease = json.loads(run(tmp_path, "lease", tid, "acquire", "--holder", "h1").stdout)
    assert lease["executionScope"] == "worktree"


def test_locked_cloud_mode_resolves_to_worktree(tmp_path):
    """A cloud run lands in the task worktree, so the map must answer "worktree".

    The engine accepts any locked value, so asserting only the lease scope would
    pass on the old map too (worktree is also the hard fallback). Ask the
    translation function directly: None means the map has no `cloud` key."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    init_task(tmp_path)
    lock_mode(tmp_path, "cloud")
    assert engine().EXECUTE_MODE_SCOPE_MAP.get("cloud") == "worktree"
    assert engine().execution_scope_from_policy(tmp_path) == "worktree"


def test_explicit_scope_still_beats_locked_mode(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    lock_mode(tmp_path, "inline")
    lease = json.loads(run(tmp_path, "lease", tid, "acquire", "--holder", "h1",
                           "--scope", "worktree").stdout)
    assert lease["executionScope"] == "worktree"


def test_non_lock_rule_does_not_change_default(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "policy", "rule", "add", "--id", "test-execute-mode-default",
        "--scope", "execute.mode", "--op", "default", "--value", "inline",
        "--by", "user")
    lease = json.loads(run(tmp_path, "lease", tid, "acquire", "--holder", "h1").stdout)
    assert lease["executionScope"] == "worktree"


def test_live_lease_scope_beats_locked_mode(tmp_path):
    # Tier 2 (live lease's existing executionScope) must outrank tier 4 (a
    # locked execute.mode rule). Acquire worktree scope first so the lease is
    # live and holding "worktree", then lock execute.mode=inline -- which
    # would translate to the OPPOSITE scope (default-branch) if the rule ever
    # won. Re-acquiring with no --scope must still see "worktree" from the
    # live lease. If the rule-lock rung were ever moved above the live-lease
    # check in cmd_lease, this would silently flip to "default-branch".
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    lock_mode(tmp_path, "inline")
    lease = json.loads(run(tmp_path, "lease", tid, "acquire", "--holder", "h1").stdout)
    assert lease["executionScope"] == "worktree"


def test_persisted_workspace_scope_beats_locked_mode(tmp_path):
    # Tier 3 (task record's stored workspace.executionScope) must outrank
    # tier 4 (a locked execute.mode rule). Acquire and release worktree scope
    # so the live lease is gone but the persisted record still says
    # "worktree", then lock execute.mode=inline -- which would translate to
    # the OPPOSITE scope (default-branch) if the rule ever won. Re-acquiring
    # with no --scope and no live lease must still see "worktree" from the
    # persisted record.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tid = init_task(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    run(tmp_path, "lease", tid, "release", "--holder", "h1")
    lock_mode(tmp_path, "inline")

    res = run(tmp_path, "lease", tid, "acquire", "--holder", "h2")
    assert res.returncode == 0, res.stderr
    lease = json.loads(res.stdout)
    assert lease["executionScope"] == "worktree"
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "worktree"


def test_absolute_worktree_is_healed_onto_the_tasks_own_control_root(tmp_path):
    """Path tuyệt đối trong state là path của MỘT máy, và không phải máy này.

    Trước đây giá trị đó được giữ nguyên, nên copy repo sang máy khác là `doctor`
    và mọi bước đọc worktree đều trỏ vào một thư mục không tồn tại. Giờ đường đọc
    lấy đuôi `.worktrees/TASK-NNN` rồi nối lại vào control root của chính task.
    """
    running = tmp_path / "running"
    origin = tmp_path / "origin"
    running.mkdir(); origin.mkdir()
    subprocess.run(["git", "init", "-q", str(running)], check=True)
    subprocess.run(["git", "init", "-q", str(origin)], check=True)
    ts = _import_task_state()
    running = running.resolve(); origin = origin.resolve()
    origin_root = pathlib.Path(ts.control_root(origin))
    foreign = "/Users/someone-else/repo/.worktrees/TASK-1"
    task = {"id": "TASK-1",
            "origin": str(origin_root),
            "workspace": {"branch": "task/x", "worktree": foreign}}
    assert ts.declared_task_worktree_root(running, task) == \
        (ts.control_root(running) / ".worktrees" / "TASK-1").resolve()


def test_absolute_worktree_without_the_worktrees_tail_reads_as_inline(tmp_path):
    """Không có đuôi `.worktrees/TASK-NNN` thì giá trị đó vốn trỏ chính repo root.

    Đó là hình dạng của một task chạy inline, nên nó phải resolve về control root
    chứ không phải về một thư mục lạ của máy khác.
    """
    running = tmp_path / "running"
    origin = tmp_path / "origin"
    running.mkdir(); origin.mkdir()
    subprocess.run(["git", "init", "-q", str(running)], check=True)
    subprocess.run(["git", "init", "-q", str(origin)], check=True)
    ts = _import_task_state()
    running = running.resolve(); origin = origin.resolve()
    origin_root = pathlib.Path(ts.control_root(origin))
    task = {"id": "TASK-1",
            "origin": str(origin_root),
            "workspace": {"branch": "task/x",
                          "worktree": "/Users/someone-else/repo"}}
    assert ts.declared_task_worktree_root(running, task) == ts.control_root(running)


# --- TASK-294: another task's recorded ship merge is not an inline offence ---

def _git_out(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def _commit_file(repo, name, body, msg):
    (repo / name).write_text(body)
    subprocess.run(["git", "-C", str(repo), "add", name], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", msg], check=True)
    return _git_out(repo, "rev-parse", "HEAD")


def _inline_with_other_task_merge(tmp_path):
    """Inline task A stamps its baseline; then worktree task B's branch is merged
    --no-ff into the default branch (the legit L2 ship shape). Returns ids/shas;
    no ship proof is recorded yet -- each test decides what B (or A) records."""
    repo = tmp_path
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".git" / "info" / "exclude").write_text(".planning/\n")
    base = _commit_file(repo, "README.md", "base\n", "base")
    branch = _git_out(repo, "rev-parse", "--abbrev-ref", "HEAD")
    task_a = init_task(repo)
    run(repo, "default-branch", "set", "--branch", branch)
    res = run(repo, "lease", task_a, "acquire", "--holder", "h1",
              "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    assert read_task(repo, task_a)["workspace"]["preExecuteHeadSha"] == base
    task_b = run(repo, "create", "--title", "b",
                 "--preset", "fast-track").stdout.strip().splitlines()[-1]

    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b", "task-b"], check=True)
    side = _commit_file(repo, "feature.py", "print('b')\n", "task b work")
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", branch], check=True)
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "--no-ff", "-m",
                    "merge task b", "task-b"], check=True)
    merge = _git_out(repo, "rev-parse", "HEAD")
    return {"repo": repo, "a": task_a, "b": task_b, "base": base,
            "side": side, "merge": merge, "branch": branch}


def _set_task_fields(repo, task_id, **fields):
    state_path = repo / ".planning" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    next(t for t in state["tasks"] if t["id"] == task_id).update(fields)
    state_path.write_text(json.dumps(state), encoding="utf-8")


def _local_merge_proof(ctx):
    return {"kind": "no-ff", "authorizedBaseSha": ctx["base"],
            "mergeCommitSha": ctx["merge"]}


def _validate(ctx):
    res = run(ctx["repo"], "worktree", "validate", ctx["a"], "--json")
    return res, json.loads(res.stdout)


def _offending(payload):
    issue = next((item for item in payload["issues"]
                  if item["code"] == "default_branch_code_commit_detected"), None)
    return None if issue is None else issue["commits"]


def test_inline_guard_ignores_other_tasks_recorded_local_merge(tmp_path):
    ctx = _inline_with_other_task_merge(tmp_path)
    _set_task_fields(ctx["repo"], ctx["b"], localMergeProof=_local_merge_proof(ctx))
    res, payload = _validate(ctx)
    assert res.returncode == 0, res.stdout + res.stderr
    assert payload["valid"] is True


def test_inline_guard_still_flags_stray_commit_next_to_other_tasks_merge(tmp_path):
    ctx = _inline_with_other_task_merge(tmp_path)
    _set_task_fields(ctx["repo"], ctx["b"], localMergeProof=_local_merge_proof(ctx))
    stray = _commit_file(ctx["repo"], "stray.py", "print('x')\n", "stray")
    res, payload = _validate(ctx)
    assert res.returncode == 3, res.stdout + res.stderr
    assert _offending(payload) == [stray]


def test_inline_guard_flags_merge_without_recorded_proof(tmp_path):
    ctx = _inline_with_other_task_merge(tmp_path)
    res, payload = _validate(ctx)
    assert res.returncode == 3, res.stdout + res.stderr
    assert _offending(payload) == [ctx["side"]]


def test_inline_guard_ignores_other_tasks_provider_merge_proof(tmp_path):
    ctx = _inline_with_other_task_merge(tmp_path)
    _set_task_fields(ctx["repo"], ctx["b"],
                     shipGate={"mergeProof": {"providerMergedSha": ctx["merge"]}})
    res, payload = _validate(ctx)
    assert res.returncode == 0, res.stdout + res.stderr
    assert payload["valid"] is True


def test_inline_guard_ignores_own_task_proof(tmp_path):
    ctx = _inline_with_other_task_merge(tmp_path)
    _set_task_fields(ctx["repo"], ctx["a"], localMergeProof=_local_merge_proof(ctx))
    res, payload = _validate(ctx)
    assert res.returncode == 3, res.stdout + res.stderr
    assert _offending(payload) == [ctx["side"]]


def test_inline_guard_noop_local_merge_proof_exempts_nothing(tmp_path):
    ctx = _inline_with_other_task_merge(tmp_path)
    proof = dict(_local_merge_proof(ctx), kind="no-op")
    _set_task_fields(ctx["repo"], ctx["b"], localMergeProof=proof)
    res, payload = _validate(ctx)
    assert res.returncode == 3, res.stdout + res.stderr
    assert _offending(payload) == [ctx["side"]]


def test_inline_guard_does_not_launder_stray_commit_before_other_tasks_merge(tmp_path):
    """Stray direct commit X lands on main, then B merges --no-ff on top with a
    proof whose authorizedBaseSha is the older base: X is the merge's first
    parent side and must stay flagged (base..merge would have laundered it)."""
    repo = tmp_path
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".git" / "info" / "exclude").write_text(".planning/\n")
    base = _commit_file(repo, "README.md", "base\n", "base")
    branch = _git_out(repo, "rev-parse", "--abbrev-ref", "HEAD")
    task_a = init_task(repo)
    run(repo, "default-branch", "set", "--branch", branch)
    assert run(repo, "lease", task_a, "acquire", "--holder", "h1",
               "--scope", "default-branch").returncode == 0
    task_b = run(repo, "create", "--title", "b",
                 "--preset", "fast-track").stdout.strip().splitlines()[-1]
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b", "task-b"], check=True)
    side = _commit_file(repo, "feature.py", "print('b')\n", "task b work")
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", branch], check=True)
    stray = _commit_file(repo, "stray.py", "print('x')\n", "stray")
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "--no-ff", "-m",
                    "merge task b", "task-b"], check=True)
    merge = _git_out(repo, "rev-parse", "HEAD")
    _set_task_fields(repo, task_b, localMergeProof={
        "kind": "no-ff", "authorizedBaseSha": base, "mergeCommitSha": merge})
    res = run(repo, "worktree", "validate", task_a, "--json")
    assert res.returncode == 3, res.stdout + res.stderr
    offending = _offending(json.loads(res.stdout))
    assert stray in offending, offending
    assert side in offending, offending  # proof does not match the merge shape


# TASK-393: repo with no commits yet (unborn HEAD).
GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@t"]


def _unborn_repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "symbolic-ref", "HEAD", "refs/heads/main"],
                   check=True)
    return tmp_path, init_task(tmp_path)


def _unborn_inline_task(tid):
    return {"id": tid, "workspace": {"executionScope": "default-branch",
                                     "branch": "task/x", "preExecuteBaseline": "unborn"}}


def test_default_branch_set_accepts_unborn_head(tmp_path):
    repo, _ = _unborn_repo(tmp_path)
    res = run(repo, "default-branch", "set", "--branch", "main")
    assert res.returncode == 0, res.stderr
    assert run(repo, "default-branch", "get").stdout.strip() == "main"


def test_default_branch_set_refuses_other_unborn_name(tmp_path):
    repo, _ = _unborn_repo(tmp_path)
    res = run(repo, "default-branch", "set", "--branch", "other")
    assert res.returncode != 0
    assert "default-branch set --branch main" in res.stderr


def test_unborn_fresh_default_branch_lease_records_unborn_baseline(tmp_path):
    repo, tid = _unborn_repo(tmp_path)
    assert run(repo, "default-branch", "set", "--branch", "main").returncode == 0
    res = run(repo, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    ws = read_task(repo, tid)["workspace"]
    assert ws.get("preExecuteBaseline") == "unborn"
    assert "preExecuteHeadSha" not in ws
    validation = run(repo, "worktree", "validate", tid, "--json")
    assert validation.returncode == 0, validation.stdout + validation.stderr
    assert "null_head" not in validation.stdout


def test_unborn_executing_task_without_baseline_reacquires(tmp_path):
    repo, tid = _unborn_repo(tmp_path)
    assert run(repo, "default-branch", "set", "--branch", "main").returncode == 0
    state_path = repo / ".planning" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    task = next(task for task in state["tasks"] if task["id"] == tid)
    task["step"] = "executing"
    task.setdefault("workspace", {})["executionScope"] = "default-branch"
    task["workspace"].pop("preExecuteHeadSha", None)
    task["workspace"].pop("preExecuteBaseline", None)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    res = run(repo, "lease", tid, "acquire", "--holder", "h2", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    assert "mode switch" not in res.stderr
    assert read_task(repo, tid)["workspace"].get("preExecuteBaseline") == "unborn"


def _git_out(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=True, check=True).stdout.strip()


def test_unborn_inline_checkpoint_makes_root_commit(tmp_path):
    repo, tid = _unborn_repo(tmp_path)
    (repo / "app.py").write_text("x = 1\n")
    outcome = {}
    sha = engine().write_inline_checkpoint(repo, _unborn_inline_task(tid), outcome)
    assert sha, outcome
    assert "skipped" not in outcome
    assert "parent " not in _git_out(repo, "cat-file", "-p", sha)
    assert engine().unborn_head_branch(repo) == "main"


def test_unborn_inline_checkpoint_second_call_extends_root(tmp_path):
    repo, tid = _unborn_repo(tmp_path)
    task = _unborn_inline_task(tid)
    (repo / "app.py").write_text("x = 1\n")
    first = engine().write_inline_checkpoint(repo, task, {})
    assert first
    (repo / "app.py").write_text("x = 2\n")
    outcome = {}
    second = engine().write_inline_checkpoint(repo, task, outcome)
    assert second and second != first, outcome
    assert _git_out(repo, "rev-parse", f"{second}^") == first
    assert engine().inline_checkpoint_owns_branch(repo, task)


def test_unborn_foreign_commit_on_task_branch_is_not_owned(tmp_path):
    repo, tid = _unborn_repo(tmp_path)
    task = _unborn_inline_task(tid)
    (repo / "app.py").write_text("x = 1\n")
    first = engine().write_inline_checkpoint(repo, task, {})
    assert first and engine().inline_checkpoint_owns_branch(repo, task)
    tree = _git_out(repo, "rev-parse", f"{first}^{{tree}}")
    foreign = subprocess.run(["git", *GIT_ID, "-C", str(repo), "commit-tree", tree,
                              "-p", first, "-m", "someone else's work"],
                             capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/heads/task/x", foreign],
                   check=True)
    assert not engine().inline_checkpoint_owns_branch(repo, task)


def test_unborn_work_target_and_root_commit_flagged(tmp_path):
    repo, tid = _unborn_repo(tmp_path)
    res = run(repo, "ship", "work", "target", "--json")
    assert res.returncode == 2
    assert "default-branch set --branch main" in res.stderr
    assert run(repo, "default-branch", "set", "--branch", "main").returncode == 0
    res = run(repo, "ship", "work", "target", "--json")
    assert res.returncode == 0, res.stderr
    target = json.loads(res.stdout)
    assert target["unborn"] is True
    assert target["action"] == "stay"
    assert target["currentBranch"] == "main"
    acquire = run(repo, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert acquire.returncode == 0, acquire.stderr
    (repo / "app.py").write_text("x = 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
    subprocess.run(["git", *GIT_ID, "-C", str(repo), "commit", "-q", "-m", "root"], check=True)
    root = _git_out(repo, "rev-parse", "HEAD")
    validation = run(repo, "worktree", "validate", tid, "--json")
    assert validation.returncode == 3, validation.stdout + validation.stderr
    issue = next(item for item in json.loads(validation.stdout)["issues"]
                 if item["code"] == "default_branch_code_commit_detected")
    assert issue["commits"] == [root]
    after = json.loads(run(repo, "ship", "work", "target", "--json").stdout)
    assert "unborn" not in after


def test_unborn_repo_inline_flow_end_to_end(tmp_path):
    """TASK-434: a zero-commit repo runs inline from set to review entry without
    `no-checkpoint-baseline`, `missing_default_branch` or `missing_pre_execute_baseline`."""
    repo, tid = _unborn_repo(tmp_path)
    res = run(repo, "default-branch", "set", "--branch", "main")
    assert res.returncode == 0, res.stderr
    guard = run(repo, "execution-guard", "--mode", "single", "--task", tid, "--json")
    assert guard.returncode == 0, guard.stderr
    assert json.loads(guard.stdout)["placement"] == "default-branch"
    acquire = run(repo, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert acquire.returncode == 0, acquire.stderr
    for step in ("ready", "executing"):
        res = run(repo, "transition", tid, "--to", step, "--force")
        assert res.returncode == 0, res.stdout + res.stderr
    (repo / "app.py").write_text("x = 1\n")
    progress = run(repo, "progress", tid, "--subtask-id", "s1", "--status", "completed")
    assert progress.returncode == 0, progress.stderr
    assert "no-checkpoint-baseline" not in progress.stderr
    sha = read_task(repo, tid)["workspace"].get("inlineCheckpointSha")
    assert sha, progress.stderr
    assert "parent " not in _git_out(repo, "cat-file", "-p", sha)
    validation = run(repo, "worktree", "validate", tid, "--json")
    assert validation.returncode == 0, validation.stdout + validation.stderr
    assert json.loads(validation.stdout)["issues"] == []
    review = run(repo, "transition", tid, "--to", "review")
    assert review.returncode == 0, review.stdout + review.stderr
    assert read_task(repo, tid)["step"] == "review"
