import contextlib, io, json, subprocess, sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from task_state_test_helpers import init_temp_repo, task_state
from test_ship_inline_to_l3 import install_cached_github_identity

TS = Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def cli(repo, *args):
    return subprocess.run([sys.executable, str(TS), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=True, check=True).stdout.strip()


def confirmed(tmp_path):
    repo = init_temp_repo(tmp_path, "r")
    assert cli(repo, "default-branch", "set", "--branch", "main").returncode == 0
    return repo


def target(repo):
    res = cli(repo, "ship", "work", "target", "--json")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_target_fails_closed_without_default_branch(tmp_path):
    repo = init_temp_repo(tmp_path, "r")
    res = cli(repo, "ship", "work", "target", "--json")
    assert res.returncode == 2 and "no default branch configured" in res.stderr


def test_target_fails_closed_uninitialized_and_writes_nothing(tmp_path):
    repo = tmp_path / "plain"; repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    res = cli(repo, "ship", "work", "target", "--json")
    assert res.returncode == 2 and "no default branch configured" in res.stderr
    assert not (repo / ".planning").exists()


def test_target_stay_on_default(tmp_path):
    repo = confirmed(tmp_path)
    out = target(repo)
    assert out == {"defaultBranch": "main", "currentBranch": "main", "dirty": False, "action": "stay"}


def test_target_switch_when_clean_off_default(tmp_path):
    repo = confirmed(tmp_path)
    git(repo, "switch", "-c", "feature")
    assert target(repo)["action"] == "switch"


def test_target_blocked_when_dirty_off_default(tmp_path):
    repo = confirmed(tmp_path)
    git(repo, "switch", "-c", "feature")
    (repo / "dirty.txt").write_text("x"); git(repo, "add", "dirty.txt")
    out = target(repo)
    assert out["action"] == "blocked" and out["dirty"] is True


def test_target_untracked_files_do_not_block(tmp_path):
    repo = confirmed(tmp_path)
    git(repo, "switch", "-c", "feature")
    (repo / "new.txt").write_text("x")
    assert target(repo)["action"] == "switch"


def test_target_dirty_on_default_still_stays(tmp_path):
    repo = confirmed(tmp_path)
    (repo / "dirty.txt").write_text("x"); git(repo, "add", "dirty.txt")
    out = target(repo)
    assert out["action"] == "stay" and out["dirty"] is True


def test_target_detached_head_is_off_default(tmp_path):
    repo = confirmed(tmp_path)
    git(repo, "switch", "--detach", "HEAD")
    assert target(repo)["action"] == "switch"
    (repo / "dirty.txt").write_text("x"); git(repo, "add", "dirty.txt")
    assert target(repo)["action"] == "blocked"


AXON = Path(__file__).resolve().parents[1]


def test_work_doc_commits_to_default_branch():
    work = (AXON / "commands/work.md").read_text()
    assert "ship work target --json" in work
    assert "no push" in work.lower()
    assert "default-branch candidate" in work
    assert "never auto-stash" in work.lower()
    assert "current working tree" not in work
    # target check happens before any edit; commit is the last step before the menu
    assert work.index("ship work target --json") < work.index("git commit -F")
    # Shipping goes through adoption: dry run, confirm, apply with the dry-run head,
    # then the normal ship flow. The old redirect to /do or /orchestrate is gone.
    assert "ship work adopt --dry-run" in work
    assert "--yes --head" in work
    shipping = work[work.index("## Shipping /work commits"):]
    assert shipping.index("ship work adopt --dry-run") < shipping.index("/axon:ship TASK-")
    assert "--scope default-branch" in work and "transition TASK-NNN --to executing" in work
    assert "TASK-274" not in work
    # One command per fence: no chained recovery hints.
    assert "&&" not in work


# --- ship work adopt ---------------------------------------------------------

def commit(repo, name, subject):
    (repo / name).write_text(subject + "\n")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", subject)
    return git(repo, "rev-parse", "HEAD")


def adoptable(tmp_path, n=2):
    """Confirmed repo with a bare origin at the initial commit and `n` local commits."""
    repo = confirmed(tmp_path)
    install_cached_github_identity(repo)
    for i in range(n):
        commit(repo, f"w{i}.txt", f"work {i}")
    return repo


def snap(repo):
    """Everything adopt must not touch on refusal: branches, HEAD, task state."""
    head = subprocess.run(["git", "-C", str(repo), "symbolic-ref", "-q", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    state = repo / ".planning" / "state.json"
    return (git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads"),
            head, state.read_bytes() if state.exists() else None)


def ref_snap(repo):
    return snap(repo)[:2]


def adopt(repo, *extra):
    return cli(repo, "ship", "work", "adopt", *extra)


def dry_run(repo):
    res = adopt(repo, "--dry-run", "--json")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def apply_adopt(repo, head):
    res = adopt(repo, "--yes", "--head", head, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout)


def adopt_in_process(repo, *argv):
    """Run `ship work adopt` in this process so refusals keep their reason."""
    args = task_state.parser().parse_args(
        ["--repo", str(repo), "ship", "work", "adopt", *argv])
    task_state.cmd_ship_route(args)


def tasks(repo):
    return json.loads((repo / ".planning/state.json").read_text())["tasks"]


def injected(*_a, **_k):
    task_state.fail("injected", reason="work.adopt")


def test_adopt_dry_run_lists_commits_and_changes_nothing(tmp_path):
    repo = adoptable(tmp_path)
    before = snap(repo)
    out = dry_run(repo)
    assert out["status"] == "dry-run"
    assert [c["subject"] for c in out["commits"]] == ["work 0", "work 1"]
    assert out["headSha"] == git(repo, "rev-parse", "HEAD")
    assert out["remoteSha"] == git(repo, "rev-parse", "origin/main")
    assert out["commits"][-1]["sha"] == out["headSha"]
    assert out["defaultBranch"] == "main"
    assert out["title"] == "work 1"
    assert out["task"]["predictedTaskId"] and out["predictedBranch"]
    assert out["task"]["type"] == "work" and out["task"]["preset"] == "fast-track"
    assert f"--head {out['headSha']}" in out["nextCommand"]
    assert snap(repo) == before


def test_adopt_apply_moves_commits_to_task_branch(tmp_path):
    repo = adoptable(tmp_path)
    head = git(repo, "rev-parse", "HEAD")
    origin = git(repo, "rev-parse", "origin/main")
    predicted = dry_run(repo)
    out = apply_adopt(repo, head)
    branch = out["branch"]
    assert out["status"] == "ok" and branch == predicted["predictedBranch"]
    assert out["task"] == predicted["task"]["predictedTaskId"]
    assert git(repo, "rev-parse", "refs/heads/main") == origin
    assert git(repo, "rev-parse", f"refs/heads/{branch}") == head
    assert git(repo, "symbolic-ref", "HEAD") == f"refs/heads/{branch}"
    assert git(repo, "status", "--porcelain") == ""
    task = next(t for t in tasks(repo) if t["id"] == out["task"])
    assert task["type"] == "work" and task["preset"] == "fast-track"
    assert task["step"] == "review" and task["status"] == "active"
    # No review/verify evidence yet: the next step is review, not ship.
    assert out["nextCommand"] == f"/axon:review {out['task']}"
    assert task["adoptedCommits"] == [c["sha"] for c in predicted["commits"]]
    assert task["adoptedFrom"] == {"defaultBranch": "main", "remoteSha": origin,
                                   "headSha": head}
    assert task["workspace"]["executionScope"] == "primary"
    assert task["workspace"]["branch"] == branch
    # Baseline = origin default, so base..head is exactly the adopted commits.
    assert task["workspace"]["preExecuteHeadSha"] == origin
    for gate in ("scope", "design", "spec", "plan", "beforeExecute"):
        assert task["approvals"][gate]["decision"] == "approved"
        assert task["approvals"][gate]["by"] == "user"
    validate = cli(repo, "worktree", "validate", out["task"], "--json")
    assert validate.returncode == 0, validate.stdout + validate.stderr
    assert json.loads(validate.stdout)["valid"] is True


def test_adopt_refusals_are_usage_kind(tmp_path):
    def no_default(base):
        return init_temp_repo(base, "r")

    def off_default(base):
        repo = adoptable(base)
        git(repo, "switch", "-q", "-c", "feature")
        return repo

    def dirty(base):
        # A dirty file the adopted commits change still refuses (TASK-500).
        repo = adoptable(base)
        (repo / "w0.txt").write_text("changed")
        return repo

    def no_remote(base):
        repo = confirmed(base)
        commit(repo, "w.txt", "work")
        return repo

    def not_ahead(base):
        repo = confirmed(base)
        install_cached_github_identity(repo)
        return repo

    def diverged(base):
        repo = adoptable(base)
        other = base / "other"
        subprocess.run(["git", "clone", "-q", "-b", "main", str(base / "r-origin.git"),
                        str(other)], check=True)
        commit(other, "peer.txt", "peer work")
        git(other, "push", "-q", "origin", "HEAD:main")
        return repo

    cases = {"no default": no_default, "off default": off_default, "dirty": dirty,
             "no remote": no_remote, "not ahead": not_ahead, "diverged": diverged}
    for name, build in cases.items():
        base = tmp_path / name.replace(" ", "-")
        base.mkdir()
        repo = build(base)
        before = snap(repo)
        head = git(repo, "rev-parse", "HEAD")
        for argv in (["--dry-run"], ["--yes", "--head", head]):
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    adopt_in_process(repo, *argv)
            except task_state.axon_core.AxonRefusal as exc:
                assert exc.reason == "work.adopt", (name, exc.reason, exc.message)
                assert task_state.axon_core.is_usage_refusal(exc.reason), name
            else:
                raise AssertionError(f"{name}: adopt {argv} did not refuse")
            assert snap(repo) == before, name


def test_adopt_leaves_unrelated_dirty_files_alone(tmp_path):
    # TASK-500: adopt only moves refs, so another session's dirty tracked file
    # that the adopted commits do not touch no longer blocks it.
    # Fails before TASK-500: preflight refused any dirty tracked file.
    repo = adoptable(tmp_path)
    (repo / "base.txt").write_text("foreign edit")
    head = git(repo, "rev-parse", "HEAD")
    assert dry_run(repo)["headSha"] == head
    out = apply_adopt(repo, head)
    assert out["leftDirty"] == ["base.txt"]
    assert git(repo, "symbolic-ref", "HEAD") == f"refs/heads/{out['branch']}"
    assert git(repo, "rev-parse", "HEAD") == head
    assert (repo / "base.txt").read_text() == "foreign edit"
    assert git(repo, "status", "--porcelain", "--untracked-files=no") == "M base.txt"
    task = next(t for t in tasks(repo) if t["id"] == out["task"])
    assert task["step"] == "review" and task["status"] == "active"


def test_adopt_refuses_head_moved_since_dry_run(tmp_path):
    repo = adoptable(tmp_path)
    old = dry_run(repo)["headSha"]
    commit(repo, "late.txt", "late work")
    before = snap(repo)
    res = adopt(repo, "--yes", "--head", old, "--json")
    assert res.returncode == 2 and "HEAD moved" in res.stderr
    assert snap(repo) == before
    assert tasks(repo) == []


def test_adopt_rollback_restores_refs(tmp_path):
    for point in ("_adopt_enter_review", "_adopt_require_valid_workspace"):
        repo = adoptable(tmp_path / point)
        head = git(repo, "rev-parse", "HEAD")
        before = ref_snap(repo)
        with mock.patch.object(task_state, point, injected), \
                contextlib.redirect_stderr(io.StringIO()):
            try:
                adopt_in_process(repo, "--yes", "--head", head)
            except SystemExit:
                pass
            else:
                raise AssertionError(f"{point}: injected failure did not propagate")
        assert ref_snap(repo) == before, point
        assert git(repo, "rev-parse", "refs/heads/main") == head
        [task] = tasks(repo)
        assert task["status"] == "cancelled", point
        assert "rolled back" in task["cancelReason"]


def test_adopt_rollback_keeps_branch_when_default_restore_fails(tmp_path):
    repo = adoptable(tmp_path)
    head = git(repo, "rev-parse", "HEAD")
    real_restore = task_state._restore_branch_tip

    def restore(repo_, branch, tip):
        if branch == "main":
            return  # simulated CAS mismatch: default is left where adopt moved it
        real_restore(repo_, branch, tip)

    err = io.StringIO()
    with mock.patch.object(task_state, "_adopt_enter_review", injected), \
            mock.patch.object(task_state, "_restore_branch_tip", restore), \
            contextlib.redirect_stderr(err):
        try:
            adopt_in_process(repo, "--yes", "--head", head)
        except SystemExit:
            pass
    [task] = tasks(repo)
    branch = task["workspace"]["branch"]
    assert git(repo, "rev-parse", f"refs/heads/{branch}") == head
    assert git(repo, "symbolic-ref", "HEAD") == f"refs/heads/{branch}"
    assert "[rollback] kept" in err.getvalue()
    assert task["status"] == "cancelled"


def test_adopt_policy_block_moves_no_ref(tmp_path):
    repo = adoptable(tmp_path)
    added = cli(repo, "policy", "rule", "add", "--id", "always-plan-review",
                "--scope", "plan.review", "--op", "lock", "--value", "required")
    assert added.returncode == 0, added.stderr
    head = git(repo, "rev-parse", "HEAD")
    before = ref_snap(repo)
    res = adopt(repo, "--yes", "--head", head, "--json")
    assert res.returncode == 2, res.stdout + res.stderr
    assert "plan_review_missing" in res.stderr
    assert ref_snap(repo) == before
    [task] = tasks(repo)
    assert task["status"] == "cancelled"


def test_adopt_dry_run_refuses_under_plan_review_lock(tmp_path):
    # TASK-475: the preview gives the --yes refusal instead of a nextCommand
    # that cannot succeed; nothing is created or moved.
    repo = adoptable(tmp_path)
    assert "shipBlocked" not in json.loads(cli(repo, "ship", "work", "target").stdout)
    added = cli(repo, "policy", "rule", "add", "--id", "always-plan-review",
                "--scope", "plan.review", "--op", "lock", "--value", "required")
    assert added.returncode == 0, added.stderr
    before = ref_snap(repo)
    res = adopt(repo, "--dry-run", "--json")
    assert res.returncode == 2, res.stdout + res.stderr
    assert "plan_review_missing" in res.stderr
    assert ref_snap(repo) == before
    assert tasks(repo) == []
    target = json.loads(cli(repo, "ship", "work", "target").stdout)
    assert target["shipBlocked"]["code"] == "plan_review_missing"


def test_adopt_dry_run_into_task_refuses_under_plan_review_lock(tmp_path):
    # TASK-475 review F1: the --task branch makes the same call as --yes.
    repo = adoptable(tmp_path)
    task = open_task(repo)
    added = cli(repo, "policy", "rule", "add", "--id", "always-plan-review",
                "--scope", "plan.review", "--op", "lock", "--value", "required")
    assert added.returncode == 0, added.stderr
    res = adopt(repo, "--dry-run", "--task", task["id"], "--json")
    assert res.returncode == 2, res.stdout + res.stderr
    assert "plan_review_missing" in res.stderr


def test_adopt_interrupted_run_is_detected(tmp_path):
    repo = adoptable(tmp_path)
    head = git(repo, "rev-parse", "HEAD")
    # State as a killed run leaves it after recording adoptedFrom, before any ref move.
    pre = task_state.work_adopt_preflight(repo)
    create = task_state.adopt_create_args(repo, pre, None, None)
    tid = task_state.create_task(create)
    task_state._adopt_record(repo, tid, pre)
    before = snap(repo)
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            adopt_in_process(repo, "--yes", "--head", head)
    except task_state.axon_core.AxonRefusal as exc:
        assert exc.reason == "work.adopt"
        assert tid in exc.message and "git branch -D" in exc.message
    else:
        raise AssertionError("interrupted adopt was not detected")
    assert snap(repo) == before


def test_adopted_task_can_iterate_after_review(tmp_path):
    """review -> executing -> review, as review.md's fix loop drives it."""
    repo = adoptable(tmp_path)
    out = apply_adopt(repo, git(repo, "rev-parse", "HEAD"))
    tid, branch = out["task"], out["branch"]
    lease = cli(repo, "lease", tid, "acquire", "--holder", "h1",
                "--scope", "default-branch")
    assert lease.returncode == 0, lease.stdout + lease.stderr
    to_exec = cli(repo, "transition", tid, "--to", "executing")
    assert to_exec.returncode == 0, to_exec.stdout + to_exec.stderr
    fix = commit(repo, "fix.txt", "review fix")
    assert git(repo, "rev-parse", f"refs/heads/{branch}") == fix
    assert git(repo, "rev-parse", "refs/heads/main") == out["remoteSha"]
    to_review = cli(repo, "transition", tid, "--to", "review")
    assert to_review.returncode == 0, to_review.stdout + to_review.stderr
    task = next(t for t in tasks(repo) if t["id"] == tid)
    assert task["workspace"]["executionScope"] == "primary"
    validate = cli(repo, "worktree", "validate", tid, "--json")
    assert json.loads(validate.stdout)["valid"] is True


# --- ship work adopt --task (TASK-465) ---------------------------------------

def open_task(repo, title="Fix the widget"):
    made = cli(repo, "create", "--title", title, "--type", "bugfix",
               "--preset", "fast-track")
    assert made.returncode == 0, made.stdout + made.stderr
    [task] = [t for t in tasks(repo) if t["title"] == title]
    return task


def test_adopt_into_existing_task_keeps_its_id(tmp_path):
    repo = adoptable(tmp_path)
    before = open_task(repo)
    tid, step = before["id"], before["step"]
    head = git(repo, "rev-parse", "HEAD")
    origin = git(repo, "rev-parse", "origin/main")
    res = adopt(repo, "--dry-run", "--task", tid, "--json")
    assert res.returncode == 0, res.stderr
    plan = json.loads(res.stdout)
    assert plan["task"]["taskId"] == tid and "predictedTaskId" not in plan["task"]
    assert plan["task"]["step"] == step
    assert plan["nextCommand"] == f"ship work adopt --yes --head {head} --task {tid}"
    res = adopt(repo, "--yes", "--head", head, "--task", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert out["task"] == tid and out["nextCommand"] == f"/axon:review {tid}"
    assert out["branch"] == before["workspace"]["branch"]
    [task] = tasks(repo)  # no new task was created
    assert task["id"] == tid and task["type"] == "bugfix"
    assert task["step"] == "review" and task["status"] == "active"
    assert task["adoptedFrom"]["headSha"] == head
    assert task["adoptedFrom"]["intoExisting"] is True
    assert git(repo, "rev-parse", "refs/heads/main") == origin
    assert git(repo, "rev-parse", f"refs/heads/{out['branch']}") == head
    assert git(repo, "symbolic-ref", "HEAD") == f"refs/heads/{out['branch']}"
    for gate in ("scope", "design", "spec", "plan", "beforeExecute"):
        assert task["approvals"][gate]["decision"] == "approved"
    validate = cli(repo, "worktree", "validate", tid, "--json")
    assert json.loads(validate.stdout)["valid"] is True


def test_adopt_into_existing_task_refusals(tmp_path):
    def unknown(repo, _t):
        return "TASK-999"

    def cancelled(repo, t):
        assert cli(repo, "cancel", t["id"], "--reason", "x").returncode == 0
        return t["id"]

    def branch_exists(repo, t):
        git(repo, "branch", t["workspace"]["branch"], "HEAD~1")
        return t["id"]

    def started(repo, t):
        for gate in ("scope", "beforeExecute"):
            assert cli(repo, "approval", t["id"], "--gate", gate, "--decision",
                       "approved", "--by", "user").returncode == 0
        assert cli(repo, "lease", t["id"], "acquire", "--holder", "h",
                   "--scope", "default-branch").returncode == 0
        moved = cli(repo, "transition", t["id"], "--to", "executing")
        assert moved.returncode == 0, moved.stdout + moved.stderr
        return t["id"]

    def already_adopted(repo, t):
        pre = task_state.work_adopt_preflight(repo)
        task_state._adopt_record(repo, t["id"], pre, into_existing=False)
        # Move HEAD so the record is no interrupted run of this head.
        commit(repo, "later.txt", "later work")
        return t["id"]

    def leased(repo, t):
        got = cli(repo, "lease", t["id"], "acquire", "--holder", "other",
                  "--scope", "default-branch")
        assert got.returncode == 0, got.stdout + got.stderr
        return t["id"]

    for name, build in {"unknown": unknown, "cancelled": cancelled,
                        "branch exists": branch_exists, "started": started,
                        "already adopted": already_adopted, "leased": leased}.items():
        repo = adoptable(tmp_path / name.replace(" ", "-"))
        ref = build(repo, open_task(repo))
        before = snap(repo)
        head = git(repo, "rev-parse", "HEAD")
        for argv in (["--dry-run"], ["--yes", "--head", head]):
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    adopt_in_process(repo, *argv, "--task", ref)
            except task_state.axon_core.AxonRefusal as exc:
                assert exc.reason == "work.adopt", (name, exc.reason, exc.message)
            else:
                raise AssertionError(f"{name}: adopt {argv} --task did not refuse")
            assert snap(repo) == before, name


def test_adopt_into_existing_task_rollback_never_cancels(tmp_path):
    repo = adoptable(tmp_path)
    before = open_task(repo)
    head = git(repo, "rev-parse", "HEAD")
    refs = ref_snap(repo)
    with mock.patch.object(task_state, "_adopt_enter_review", injected), \
            contextlib.redirect_stderr(io.StringIO()):
        try:
            adopt_in_process(repo, "--yes", "--head", head, "--task", before["id"])
        except SystemExit:
            pass
        else:
            raise AssertionError("injected failure did not propagate")
    assert ref_snap(repo) == refs
    [task] = tasks(repo)
    assert task["status"] == "active" and task["step"] == before["step"]
    assert "adoptedFrom" not in task and "adoptedCommits" not in task
    assert task["workspace"] == before["workspace"]
    assert task.get("approvals") == before.get("approvals")


def test_adopt_into_existing_task_interrupted_run(tmp_path):
    repo = adoptable(tmp_path)
    tid = open_task(repo)["id"]
    head = git(repo, "rev-parse", "HEAD")
    pre = task_state.work_adopt_preflight(repo, tid)
    task_state._adopt_record(repo, tid, pre, into_existing=True)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            adopt_in_process(repo, "--yes", "--head", head)
    except task_state.axon_core.AxonRefusal as exc:
        assert tid in exc.message and f"--task {tid}" in exc.message
        assert "cancel " not in exc.message
    else:
        raise AssertionError("interrupted --task adopt was not detected")
    res = adopt(repo, "--yes", "--head", head, "--task", tid, "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    assert json.loads(res.stdout)["task"] == tid


def test_adopt_into_existing_task_interrupted_after_branch_created(tmp_path):
    # A killed --task run that already made the task branch must get the
    # recovery steps, not the generic "branch already exists" refusal.
    repo = adoptable(tmp_path)
    task = open_task(repo)
    tid = task["id"]
    pre = task_state.work_adopt_preflight(repo, tid)
    task_state._adopt_record(repo, tid, pre, into_existing=True)
    git(repo, "branch", task["workspace"]["branch"], "HEAD")
    res = adopt(repo, "--dry-run", "--task", tid, "--json")
    assert res.returncode == 2, res.stdout + res.stderr
    assert "branch -D" in res.stdout + res.stderr
    assert "already exists" not in res.stdout + res.stderr
