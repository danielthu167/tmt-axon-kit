import importlib.util
import json
import pathlib
import subprocess
import sys

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"
SHA_FAKE = "0" * 40


def run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=True, check=True).stdout.strip()


def engine():
    sys.path.insert(0, str(SCRIPT.parent))
    import task_state
    return task_state


def commit_file(repo, name, body, msg):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def read_state(repo):
    return json.loads((repo / ".planning" / "state.json").read_text(encoding="utf-8"))


def read_task(repo, task_id):
    return next(t for t in read_state(repo)["tasks"] if t["id"] == task_id)


def set_fields(repo, task_id, **fields):
    path = repo / ".planning" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    next(t for t in state["tasks"] if t["id"] == task_id).update(fields)
    path.write_text(json.dumps(state), encoding="utf-8")


def inline_task(tmp_path, file_scope=("src/**",)):
    repo = tmp_path
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / ".git" / "info" / "exclude").write_text(".planning/\n")
    base = commit_file(repo, "src/app.py", "a\n", "base")
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    run(repo, "init")
    run(repo, "config", "git", "set", "--account", "accept-base-test")
    task = run(repo, "create", "--title", "t",
               "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(repo, "default-branch", "set", "--branch", branch)
    res = run(repo, "lease", task, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stderr
    set_fields(repo, task, fileScope=list(file_scope))
    assert read_task(repo, task)["workspace"]["preExecuteHeadSha"] == base
    return {"repo": repo, "task": task, "base": base, "branch": branch}


def validate(ctx):
    res = run(ctx["repo"], "worktree", "validate", ctx["task"], "--json")
    return res, json.loads(res.stdout)


def offending(payload):
    issue = next((i for i in payload["issues"]
                  if i["code"] == "default_branch_code_commit_detected"), None)
    return None if issue is None else issue["commits"]


# --- classification ---

def test_disjoint_foreign_commit_is_not_an_offence(tmp_path):
    ctx = inline_task(tmp_path)
    commit_file(ctx["repo"], "rules/other.md", "x\n", "other session")
    res, payload = validate(ctx)
    assert res.returncode == 0, res.stdout + res.stderr
    assert payload["valid"] is True


def test_overlapping_commit_is_flagged(tmp_path):
    ctx = inline_task(tmp_path)
    sha = commit_file(ctx["repo"], "src/app.py", "changed\n", "touches scope")
    res, payload = validate(ctx)
    assert res.returncode == 3
    assert offending(payload) == [sha]


def test_empty_scope_fails_closed(tmp_path):
    ctx = inline_task(tmp_path, file_scope=())
    sha = commit_file(ctx["repo"], "rules/other.md", "x\n", "other session")
    res, payload = validate(ctx)
    assert res.returncode == 3
    assert offending(payload) == [sha]


def test_broad_scope_fails_closed(tmp_path):
    ctx = inline_task(tmp_path, file_scope=("**",))
    sha = commit_file(ctx["repo"], "rules/other.md", "x\n", "other session")
    res, payload = validate(ctx)
    assert offending(payload) == [sha]


def test_rename_source_inside_scope_is_flagged(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    (repo / "rules").mkdir()
    git(repo, "mv", "src/app.py", "rules/app.py")
    git(repo, "commit", "-q", "-m", "move out of scope")
    sha = git(repo, "rev-parse", "HEAD")
    res, payload = validate(ctx)
    assert offending(payload) == [sha]


def test_rename_destination_inside_scope_is_flagged(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    commit_file(repo, "rules/moved.md", "same body\n", "add outside")
    ctx["base"] = git(repo, "rev-parse", "HEAD")
    set_fields(repo, ctx["task"], workspace={
        **read_task(repo, ctx["task"])["workspace"], "preExecuteHeadSha": ctx["base"]})
    (repo / "src").mkdir(exist_ok=True)
    git(repo, "mv", "rules/moved.md", "src/moved.md")
    git(repo, "commit", "-q", "-m", "move into scope")
    sha = git(repo, "rev-parse", "HEAD")
    res, payload = validate(ctx)
    assert offending(payload) == [sha]


def test_out_of_scope_commit_on_shared_dirty_path_is_not_an_offence(tmp_path):
    # TASK-488: on a shared checkout another session keeps editing the file it
    # committed; a dirty path outside the task's scope is not this task's work.
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    commit_file(repo, "rules/other.md", "x\n", "other session")
    (repo / "rules" / "other.md").write_text("dirty\n")
    res, payload = validate(ctx)
    assert offending(payload) is None, res.stdout + res.stderr


def test_attached_paths_alone_classify_a_disjoint_commit(tmp_path):
    ctx = inline_task(tmp_path, file_scope=())
    set_fields(ctx["repo"], ctx["task"], attachedPaths=["src/app.py"])
    commit_file(ctx["repo"], "rules/other.md", "x\n", "other session")
    res, payload = validate(ctx)
    assert offending(payload) is None, res.stdout + res.stderr


def test_attached_path_overlap_is_still_flagged(tmp_path):
    ctx = inline_task(tmp_path, file_scope=())
    set_fields(ctx["repo"], ctx["task"], attachedPaths=["rules/other.md"])
    sha = commit_file(ctx["repo"], "rules/other.md", "x\n", "other session")
    res, payload = validate(ctx)
    assert offending(payload) == [sha]


def test_disjoint_foreign_merge_is_not_an_offence(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    git(repo, "checkout", "-q", "-b", "side")
    commit_file(repo, "rules/side.md", "s\n", "side")
    git(repo, "checkout", "-q", ctx["branch"])
    commit_file(repo, "rules/main.md", "m\n", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    res, payload = validate(ctx)
    assert offending(payload) is None, res.stdout + res.stderr


def test_foreign_merge_bringing_scoped_code_is_flagged(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    git(repo, "checkout", "-q", "-b", "side")
    side = commit_file(repo, "src/side.py", "s\n", "side")
    git(repo, "checkout", "-q", ctx["branch"])
    commit_file(repo, "rules/main.md", "m\n", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    res, payload = validate(ctx)
    # The merge commit itself never reaches the classifier (`git show --name-only` lists
    # no file for a merge), so the scoped code it brought in is caught through `side`.
    assert offending(payload) == [side]


def other_task(ctx):
    return run(ctx["repo"], "create", "--title", "other",
               "--preset", "fast-track").stdout.strip().splitlines()[-1]


def test_other_task_ship_generated_commit_is_not_an_offence(tmp_path):
    # TASK-528: another task's recorded AXON bump commit on the default branch
    # touches the scoped file, yet it is not this task's work.
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    bump = commit_file(repo, "src/app.py", "version 1.2.3\n", "chore(release): bump")
    other = other_task(ctx)
    set_fields(repo, other, shipGeneratedCommits=[
        {"preShipHeadSha": ctx["base"], "generatedHeadSha": bump}])
    res, payload = validate(ctx)
    assert offending(payload) is None, res.stdout + res.stderr


def test_unrecorded_bump_commit_is_still_flagged(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    bump = commit_file(repo, "src/app.py", "version 1.2.3\n", "chore(release): bump")
    other = other_task(ctx)
    set_fields(repo, other, shipGeneratedCommits=[
        {"preShipHeadSha": ctx["base"], "generatedHeadSha": SHA_FAKE}])
    res, payload = validate(ctx)
    assert offending(payload) == [bump]


def test_ship_step_keeps_accept_base_for_foreign_overlap(tmp_path):
    # TASK-486: at step=ship a scoped foreign commit that does not name the task
    # must still offer accept-base, not the "do not retry ship" dead end.
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    set_fields(repo, ctx["task"], step="ship")
    sha = commit_file(repo, "src/app.py", "changed\n", "another session's fix")
    res, payload = validate(ctx)
    issue = next(i for i in payload["issues"]
                 if i["code"] == "default_branch_code_commit_detected")
    assert issue["commits"] == [sha]
    assert "workspace accept-base" in issue["remediation"]
    assert "externally untracked merge" not in issue["remediation"]
    assert "untrackedExternalMerge" not in issue
    preflight = json.loads(run(repo, "preflight", ctx["task"]).stdout)
    assert preflight["requestedTask"]["waitingOn"] != "external-inline-merge"
    assert accept(ctx, sha).returncode == 0
    res, payload = validate(ctx)
    assert offending(payload) is None


def test_ship_step_commit_naming_the_task_stays_a_dead_end(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    set_fields(repo, ctx["task"], step="ship")
    commit_file(repo, "src/app.py", "changed\n", f"{ctx['task']}: merged by hand")
    res, payload = validate(ctx)
    issue = next(i for i in payload["issues"]
                 if i["code"] == "default_branch_code_commit_detected")
    assert "externally untracked merge" in issue["remediation"]
    assert issue["untrackedExternalMerge"] is True


def test_merge_commit_fails_closed(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    git(repo, "checkout", "-q", "-b", "side")
    commit_file(repo, "rules/side.md", "s\n", "side")
    git(repo, "checkout", "-q", ctx["branch"])
    commit_file(repo, "rules/main.md", "m\n", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    ts = engine()
    assert ts.single_commit_paths(repo, git(repo, "rev-parse", "HEAD")) is None


def test_classifier_fails_closed_on_git_failure(tmp_path):
    ctx = inline_task(tmp_path)
    ts = engine()
    task = read_task(ctx["repo"], ctx["task"])
    assert ts.commit_is_unrelated_to_task(ctx["repo"], task, SHA_FAKE) is False
    assert ts.commit_mainline_paths(ctx["repo"], SHA_FAKE) is None
    assert ts.commit_names_task(ctx["repo"], SHA_FAKE, ctx["task"]) is True


# --- accept-base ---

def accept(ctx, sha, by="user", task=None):
    args = ["workspace", "accept-base", task or ctx["task"], "--commit", sha]
    if by is not None:
        args += ["--by", by]
    return run(ctx["repo"], *args)


def state_bytes(repo):
    return (repo / ".planning" / "state.json").read_bytes()


def snapshot(repo):
    return (git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain"),
            git(repo, "write-tree"))


def test_accept_base_clears_guard_and_preserves_baseline(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    sha = commit_file(repo, "src/app.py", "changed\n", "ambiguous")
    (repo / "src" / "wip.py").write_text("wip\n")
    before = snapshot(repo)
    evidence_before = read_task(repo, ctx["task"]).get("evidence")
    res = accept(ctx, sha)
    assert res.returncode == 0, res.stderr
    assert snapshot(repo) == before
    task = read_task(repo, ctx["task"])
    assert task["workspace"]["preExecuteHeadSha"] == ctx["base"]
    accepted = task["workspace"]["acceptedBaseCommits"]
    assert [item["sha"] for item in accepted] == [sha]
    assert accepted[0]["by"] == "user"
    assert task.get("evidence") == evidence_before
    events = (repo / ".planning" / "tasks" / ctx["task"] / "events.jsonl").read_text()
    assert "workspace_base_accepted" in events and sha in events
    res, payload = validate(ctx)
    assert res.returncode == 0, res.stdout
    assert payload["valid"] is True


def test_accept_base_exempts_only_that_commit(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    first = commit_file(repo, "src/a.py", "1\n", "first")
    second = commit_file(repo, "src/b.py", "2\n", "second")
    assert accept(ctx, first).returncode == 0
    res, payload = validate(ctx)
    assert offending(payload) == [second]
    assert accept(ctx, second).returncode == 0
    res, payload = validate(ctx)
    assert payload["valid"] is True


def test_accept_base_takes_several_commits_in_one_call(tmp_path):
    # TASK-487: repeat --commit or comma-separate; one mutation, all or nothing.
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    first = commit_file(repo, "src/a.py", "1\n", "first")
    second = commit_file(repo, "src/b.py", "2\n", "second")
    third = commit_file(repo, "src/c.py", "3\n", "third")
    before = state_bytes(repo)
    bad = run(repo, "workspace", "accept-base", ctx["task"], "--commit", first,
              "--commit", SHA_FAKE, "--by", "user")
    assert bad.returncode != 0
    assert state_bytes(repo) == before
    res = run(repo, "workspace", "accept-base", ctx["task"], "--commit", first,
              "--commit", f"{second},{third}", "--by", "user")
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert [e["sha"] for e in out["acceptedCommits"]] == [first, second, third]
    accepted = read_task(repo, ctx["task"])["workspace"]["acceptedBaseCommits"]
    assert [item["sha"] for item in accepted] == [first, second, third]
    res, payload = validate(ctx)
    assert payload["valid"] is True


def test_accept_base_rejections_do_not_mutate(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    sha = commit_file(repo, "src/app.py", "changed\n", "ambiguous")
    before = state_bytes(repo)
    cases = [
        accept(ctx, sha, by=None),
        accept(ctx, sha, by="agent"),
        accept(ctx, sha[:12]),
        accept(ctx, SHA_FAKE),
        accept(ctx, ctx["base"]),
        accept(ctx, sha, task="TASK-999"),
    ]
    for res in cases:
        assert res.returncode != 0, res.stdout
    assert state_bytes(repo) == before
    assert accept(ctx, sha).returncode == 0
    again = state_bytes(repo)
    assert accept(ctx, sha).returncode != 0
    assert state_bytes(repo) == again


def test_accept_base_rejects_without_baseline_worktree_and_terminal(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    sha = commit_file(repo, "src/app.py", "changed\n", "ambiguous")
    original = read_task(repo, ctx["task"])

    set_fields(repo, ctx["task"], workspace={
        k: v for k, v in original["workspace"].items() if k != "preExecuteHeadSha"})
    before = state_bytes(repo)
    assert accept(ctx, sha).returncode != 0
    assert state_bytes(repo) == before

    set_fields(repo, ctx["task"], workspace={**original["workspace"],
                                             "executionScope": "worktree"})
    before = state_bytes(repo)
    assert accept(ctx, sha).returncode != 0
    assert state_bytes(repo) == before

    set_fields(repo, ctx["task"], workspace=original["workspace"], status="done")
    before = state_bytes(repo)
    assert accept(ctx, sha).returncode != 0
    assert state_bytes(repo) == before


def test_accept_base_rejects_unreachable_commit(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    git(repo, "checkout", "-q", "-b", "elsewhere")
    stray = commit_file(repo, "src/x.py", "x\n", "elsewhere")
    git(repo, "checkout", "-q", ctx["branch"])
    commit_file(repo, "src/app.py", "changed\n", "ambiguous")
    before = state_bytes(repo)
    assert accept(ctx, stray).returncode != 0
    assert state_bytes(repo) == before


def test_accept_base_keeps_other_task_merge_protection(tmp_path):
    ctx = inline_task(tmp_path)
    repo = ctx["repo"]
    git(repo, "checkout", "-q", "-b", "task-b")
    side = commit_file(repo, "src/feature.py", "b\n", "task b work")
    git(repo, "checkout", "-q", ctx["branch"])
    git(repo, "merge", "-q", "--no-ff", "-m", "merge b", "task-b")
    res, payload = validate(ctx)
    assert offending(payload) == [side]
    assert accept(ctx, side).returncode == 0
    res, payload = validate(ctx)
    assert payload["valid"] is True
