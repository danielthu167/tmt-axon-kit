"""TASK-503: `wip push` saves a session's own files of an unfinished task on its branch.

No MR, no merge, never --force; the checkout, its index and HEAD stay as they were."""
import importlib.util, json, pathlib, subprocess, sys, unittest

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def setup(tmp_path):
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    (repo / "shared.txt").write_text("one\ntwo\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "seed")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    run(repo, "init")
    run(repo, "config", "git", "set", "--account", "axon-wip-test")
    run(repo, "default-branch", "set", "--branch", "main")
    tid = run(repo, "create", "--title", "wip work",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    res = run(repo, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    assert res.returncode == 0, res.stdout + res.stderr
    return repo, remote, tid


def task(repo, tid):
    state = json.loads((repo / ".planning/state.json").read_text(encoding="utf-8"))
    return next(t for t in state["tasks"] if t["id"] == tid)


def push(repo, tid, *args):
    res = run(repo, "wip", "push", tid, *args, "--json")
    return res, (json.loads(res.stdout) if res.stdout.strip().startswith("{") else None)


def test_pushes_only_named_paths_and_leaves_checkout_alone(tmp_path):
    repo, remote, tid = setup(tmp_path)
    (repo / "a.txt").write_text("mine\n", encoding="utf-8")
    (repo / "foreign.txt").write_text("other session\n", encoding="utf-8")
    head = git(repo, "rev-parse", "HEAD").stdout
    index = git(repo, "ls-files", "-s").stdout
    res, out = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 0, res.stdout + res.stderr
    assert out["pushed"] is True and out["paths"] == ["a.txt"]
    files = git(remote, "ls-tree", "-r", "--name-only", out["branch"]).stdout.split()
    assert "a.txt" in files and "foreign.txt" not in files
    assert git(remote, "show", f"{out['branch']}:a.txt").stdout == "mine\n"
    assert git(repo, "rev-parse", "HEAD").stdout == head
    assert git(repo, "ls-files", "-s").stdout == index
    assert (repo / "foreign.txt").read_text(encoding="utf-8") == "other session\n"
    assert task(repo, tid)["wipPush"]["sha"] == out["sha"]


def test_patch_commits_only_its_hunks(tmp_path):
    repo, remote, tid = setup(tmp_path)
    (repo / "shared.txt").write_text("ONE\ntwo\nforeign\n", encoding="utf-8")
    patch = tmp_path / "mine.patch"
    patch.write_text("--- a/shared.txt\n+++ b/shared.txt\n@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n",
                     encoding="utf-8")
    res, out = push(repo, tid, "--path", "shared.txt", "--patch", str(patch))
    assert res.returncode == 0, res.stdout + res.stderr
    assert git(remote, "show", f"{out['branch']}:shared.txt").stdout == "ONE\ntwo\n"
    assert (repo / "shared.txt").read_text(encoding="utf-8") == "ONE\ntwo\nforeign\n"


def test_refuses_clean_path_and_foreign_owned_path(tmp_path):
    repo, _, tid = setup(tmp_path)
    clean = run(repo, "wip", "push", tid, "--path", "a.txt")
    assert clean.returncode != 0 and "not changed" in clean.stdout + clean.stderr
    other = run(repo, "create", "--title", "other",
                "--preset", "fast-track").stdout.strip().splitlines()[-1]
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    owned = run(repo, "update", other, "--attach", "b.txt")
    assert owned.returncode == 0, owned.stdout + owned.stderr
    res = run(repo, "wip", "push", tid, "--path", "b.txt")
    assert res.returncode != 0 and other in res.stdout + res.stderr


def test_second_run_stacks_and_unchanged_tree_reuses_the_tip(tmp_path):
    repo, remote, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    _, first = push(repo, tid, "--path", "a.txt")
    (repo / "a.txt").write_text("v2\n", encoding="utf-8")
    _, second = push(repo, tid, "--path", "a.txt")
    assert second["sha"] != first["sha"]
    assert git(remote, "rev-parse", f"{second['sha']}^").stdout.strip() == first["sha"]
    res, again = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 0, res.stdout + res.stderr
    assert again["sha"] == second["sha"] and again["pushed"] is True


def test_diverged_remote_is_refused_without_force(tmp_path):
    repo, remote, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    _, first = push(repo, tid, "--path", "a.txt")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "-b", first["branch"], str(remote), str(clone)],
                   check=True)
    (clone / "z.txt").write_text("z\n", encoding="utf-8")
    git(clone, "add", "-A")
    git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "someone else")
    git(clone, "push", "-q", "origin", first["branch"])
    (repo / "a.txt").write_text("v2\n", encoding="utf-8")
    res, out = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 1 and out["pushed"] is False and "rejected" in out["error"]
    assert "z.txt" in git(remote, "ls-tree", "-r", "--name-only", first["branch"]).stdout


def test_file_scope_never_widens_the_staging_set(tmp_path):
    # Review finding F1: a task whose fileScope covers another session's files.
    repo, remote, tid = setup(tmp_path)
    assert run(repo, "update", tid, "--file-scope", "*.txt").returncode == 0
    (repo / "a.txt").write_text("mine\n", encoding="utf-8")
    (repo / "shared.txt").write_text("FOREIGN SESSION EDIT\n", encoding="utf-8")
    (repo / "foreign.txt").write_text("other\n", encoding="utf-8")
    res, out = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 0, res.stdout + res.stderr
    tree = git(remote, "ls-tree", "-r", "--name-only", out["branch"]).stdout.split()
    assert "foreign.txt" not in tree
    assert git(remote, "show", f"{out['branch']}:shared.txt").stdout == "one\ntwo\n"


def test_patch_rerun_is_safe_and_patched_file_is_not_attached(tmp_path):
    # F2 + F4: a second /axon:stop on the same shared file must not fail, and the
    # shared file must not join this task's scope.
    repo, _, tid = setup(tmp_path)
    (repo / "shared.txt").write_text("ONE\ntwo\nforeign\n", encoding="utf-8")
    patch = tmp_path / "mine.patch"
    patch.write_text("--- a/shared.txt\n+++ b/shared.txt\n@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n",
                     encoding="utf-8")
    first, one = push(repo, tid, "--path", "shared.txt", "--patch", str(patch))
    second, two = push(repo, tid, "--path", "shared.txt", "--patch", str(patch))
    assert first.returncode == 0 and second.returncode == 0, second.stdout + second.stderr
    assert two["sha"] == one["sha"] and two["patchedPaths"] == ["shared.txt"]
    assert "shared.txt" not in (task(repo, tid).get("attachedPaths") or [])


def test_patched_file_owned_by_another_task_is_refused(tmp_path):
    # F3: ownership covers the files the patch touches, not only --path.
    repo, _, tid = setup(tmp_path)
    other = run(repo, "create", "--title", "other",
                "--preset", "fast-track").stdout.strip().splitlines()[-1]
    (repo / "shared.txt").write_text("ONE\ntwo\n", encoding="utf-8")
    assert run(repo, "update", other, "--attach", "shared.txt").returncode == 0
    (repo / "a.txt").write_text("mine\n", encoding="utf-8")
    patch = tmp_path / "p.patch"
    patch.write_text("--- a/shared.txt\n+++ b/shared.txt\n@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n",
                     encoding="utf-8")
    res = run(repo, "wip", "push", tid, "--path", "a.txt", "--patch", str(patch))
    assert res.returncode != 0 and other in res.stdout + res.stderr


def test_outside_path_refused_unleased_task_saved_worktree_task_hinted(tmp_path):
    # F5: a task /axon:stop just created (no lease) saves from HEAD; a worktree task
    # gets the route instead of a bare failure.
    repo, remote, tid = setup(tmp_path)
    assert run(repo, "wip", "push", tid, "--path", "../x.txt").returncode != 0
    bare = run(repo, "create", "--title", "no lease",
               "--preset", "fast-track").stdout.strip().splitlines()[-1]
    (repo / "a.txt").write_text("x\n", encoding="utf-8")
    res, out = push(repo, bare, "--path", "a.txt")
    assert res.returncode == 0 and out["pushed"], res.stdout + res.stderr
    assert git(remote, "show", f"{out['branch']}:a.txt").stdout == "x\n"
    wt = run(repo, "create", "--title", "wt", "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(repo, "lease", wt, "acquire", "--holder", "h2", "--scope", "worktree")
    res = run(repo, "wip", "push", wt, "--path", "a.txt")
    assert res.returncode != 0 and "worktree" in res.stdout + res.stderr


def test_checkpoint_chain_with_foreign_files_is_never_published(tmp_path):
    # Round 2 C1: `progress` checkpoints of an inline task may hold other sessions'
    # files; the WIP chain must not build on them.
    repo, remote, tid = setup(tmp_path)
    for step in ("ready", "executing"):
        run(repo, "transition", tid, "--to", step, "--force")
    (repo / "a.txt").write_text("mine\n", encoding="utf-8")
    (repo / "foreign.txt").write_text("other session\n", encoding="utf-8")
    assert run(repo, "progress", tid, "--subtask-id", "s1", "--status", "completed").returncode == 0
    res, out = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 0, res.stdout + res.stderr
    tree = git(remote, "ls-tree", "-r", "--name-only", out["branch"]).stdout.split()
    assert "foreign.txt" not in tree and "a.txt" in tree
    subject = git(remote, "log", "-1", "--format=%s", out["branch"]).stdout.strip()
    assert subject.startswith(f"wip({tid}):")


def test_grown_patch_still_applies_on_rerun(tmp_path):
    # Round 2 I1: the second /axon:stop builds the patch from `git diff`, so it
    # holds the first hunk again plus new lines.
    repo, remote, tid = setup(tmp_path)
    first = tmp_path / "1.patch"
    first.write_text("--- a/shared.txt\n+++ b/shared.txt\n@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n",
                     encoding="utf-8")
    (repo / "shared.txt").write_text("ONE\ntwo\nforeign\n", encoding="utf-8")
    assert push(repo, tid, "--path", "shared.txt", "--patch", str(first))[0].returncode == 0
    grown = tmp_path / "2.patch"
    grown.write_text("--- a/shared.txt\n+++ b/shared.txt\n@@ -1,2 +1,2 @@\n-one\n-two\n+ONE\n+TWO\n",
                     encoding="utf-8")
    (repo / "shared.txt").write_text("ONE\nTWO\nforeign\n", encoding="utf-8")
    res, out = push(repo, tid, "--path", "shared.txt", "--patch", str(grown))
    assert res.returncode == 0, res.stdout + res.stderr
    assert git(remote, "show", f"{out['branch']}:shared.txt").stdout == "ONE\nTWO\n"


def test_non_ascii_patched_name_and_dry_run(tmp_path):
    # Round 2 m2 + m4: Vietnamese file names survive; dry-run writes nothing and
    # refuses a patch that does not apply.
    repo, remote, tid = setup(tmp_path)
    name = "tài-liệu.txt"
    (repo / name).write_text("x\n", encoding="utf-8")
    git(repo, "add", name)
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "vi")
    (repo / name).write_text("y\n", encoding="utf-8")
    patch = tmp_path / "vi.patch"
    patch.write_text(f"--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-x\n+y\n", encoding="utf-8")
    before = (repo / ".planning/state.json").read_text(encoding="utf-8")
    dry = run(repo, "wip", "push", tid, "--path", name, "--patch", str(patch), "--dry-run")
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert (repo / ".planning/state.json").read_text(encoding="utf-8") == before
    bad = tmp_path / "bad.patch"
    bad.write_text(f"--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-zzz\n+y\n", encoding="utf-8")
    assert run(repo, "wip", "push", tid, "--path", name, "--patch", str(bad),
               "--dry-run").returncode != 0
    res, out = push(repo, tid, "--path", name, "--patch", str(patch))
    assert res.returncode == 0 and out["patchedPaths"] == [name], res.stdout + res.stderr
    assert git(remote, "show", f"{out['branch']}:{name}").stdout == "y\n"


def test_hunks_another_session_staged_never_enter(tmp_path):
    # Round 3 I-A: the other session staged its hunk in the real index.
    repo, remote, tid = setup(tmp_path)
    (repo / "shared.txt").write_text("one\ntwo\nFOREIGN\n", encoding="utf-8")
    git(repo, "add", "shared.txt")
    (repo / "shared.txt").write_text("ONE\ntwo\nFOREIGN\n", encoding="utf-8")
    patch = tmp_path / "mine.patch"
    patch.write_text("--- a/shared.txt\n+++ b/shared.txt\n@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n",
                     encoding="utf-8")
    res, out = push(repo, tid, "--path", "shared.txt", "--patch", str(patch))
    assert res.returncode == 0, res.stdout + res.stderr
    assert git(remote, "show", f"{out['branch']}:shared.txt").stdout == "ONE\ntwo\n"


def test_branch_outside_wip_is_refused(tmp_path):
    # Round 3 I-B: unreviewed WIP must never reach main or the task branch.
    repo, remote, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    main_before = git(remote, "rev-parse", "main").stdout
    res = run(repo, "wip", "push", tid, "--path", "a.txt", "--branch", "main")
    assert res.returncode != 0 and "wip/" in res.stdout + res.stderr
    assert git(remote, "rev-parse", "main").stdout == main_before


def test_deletion_and_rename_are_saved(tmp_path):
    repo, remote, tid = setup(tmp_path)
    (repo / "a.txt").unlink()
    git(repo, "mv", "shared.txt", "moved.txt")
    res, out = push(repo, tid, "--path", "a.txt", "--path", "shared.txt", "--path", "moved.txt")
    assert res.returncode == 0, res.stdout + res.stderr
    tree = git(remote, "ls-tree", "-r", "--name-only", out["branch"]).stdout.split()
    assert "a.txt" not in tree and "shared.txt" not in tree and "moved.txt" in tree


def test_unchanged_rerun_writes_nothing(tmp_path):
    repo, _, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    push(repo, tid, "--path", "a.txt")
    log = repo / ".planning" / "tasks" / tid / "events.jsonl"
    before = log.read_text(encoding="utf-8")
    state_before = (repo / ".planning/state.json").read_text(encoding="utf-8")
    res, out = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 0 and out["unchanged"] is True, res.stdout + res.stderr
    assert log.read_text(encoding="utf-8") == before
    assert (repo / ".planning/state.json").read_text(encoding="utf-8") == state_before


def test_acceptance_wip_push_then_end_leaves_a_paused_task(tmp_path):
    # Spec "Acceptance": unfinished inline task + foreign dirty file -> WIP branch with
    # only the session's path, foreign file untouched, task paused, no lease.
    repo, remote, tid = setup(tmp_path)
    (repo / "a.txt").write_text("mine\n", encoding="utf-8")
    (repo / "foreign.txt").write_text("other\n", encoding="utf-8")
    res, out = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 0, res.stdout + res.stderr
    # The fixture lease belongs to holder h1, not a session context: `end` skips a task
    # another holder leases, so release it as /axon:stop's own session would hold it.
    assert run(repo, "lease", tid, "release", "--holder", "h1").returncode == 0
    ended = run(repo, "end", tid, "--note", "Next steps: resume and finish")
    assert ended.returncode == 0, ended.stdout + ended.stderr
    assert task(repo, tid)["status"] == "paused"
    shown = run(repo, "show", tid).stdout
    assert "Lease          : —" in shown and out["branch"] in shown
    assert "foreign.txt" not in git(remote, "ls-tree", "-r", "--name-only", out["branch"]).stdout
    assert (repo / "foreign.txt").read_text(encoding="utf-8") == "other\n"


def test_show_prints_the_wip_row(tmp_path):
    repo, _, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    push(repo, tid, "--path", "a.txt")
    shown = run(repo, "show", tid).stdout
    assert "WIP push" in shown and task(repo, tid)["wipPush"]["branch"] in shown


def _committed_events(repo, tid):
    log = repo / ".planning" / "tasks" / tid / "events.jsonl"
    return [e for e in map(json.loads, log.read_text(encoding="utf-8").splitlines())
            if e.get("type") == "wip_committed"]


def test_push_reason_keeps_the_cause(tmp_path):
    # Round 4 F22: the old reason kept only the LAST fatal line ("Could not read from
    # remote repository"), so the cause — the missing remote's own fatal line, or the
    # SSH `Permission denied` line — never reached state.
    spec = importlib.util.spec_from_file_location("task_state_wip_reason", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ssh = ("git@host: Permission denied (publickey).\n"
           "fatal: Could not read from remote repository.\n\nPlease make sure ...\n")
    assert "Permission denied (publickey)" in mod._push_reason(tmp_path, ssh)
    repo, _, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    res, out = push(repo, tid, "--path", "a.txt", "--remote", "nope")
    assert res.returncode == 1 and out["pushed"] is False
    assert "does not appear to be a git repository" in out["error"], out["error"]


def test_invalid_branch_name_is_refused_and_never_recorded(tmp_path):
    # Round 4 F30: `wip/bad..name` passes the prefix guard; the old code committed and
    # recorded it in state, and only the push failed.
    repo, remote, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    res = run(repo, "wip", "push", tid, "--path", "a.txt", "--branch", "wip/bad..name")
    assert res.returncode != 0 and "not a valid branch name" in res.stdout + res.stderr
    assert "wipPush" not in task(repo, tid)
    assert not _committed_events(repo, tid)


def test_other_remote_with_nothing_new_is_pushed_not_a_noop(tmp_path):
    # Round 4 F31: the old no-op compared only the branch, so the same WIP to a second
    # remote printed "nothing new" and never reached it.
    repo, _, tid = setup(tmp_path)
    backup = tmp_path / "backup.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(backup)], check=True)
    git(repo, "remote", "add", "backup", str(backup))
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    _, first = push(repo, tid, "--path", "a.txt")
    res, out = push(repo, tid, "--path", "a.txt", "--remote", "backup")
    assert res.returncode == 0 and not out.get("unchanged"), res.stdout + res.stderr
    assert out["sha"] == first["sha"] and out["remote"] == "backup"
    assert git(backup, "rev-parse", first["branch"]).stdout.strip() == first["sha"]


def test_retry_with_nothing_new_adds_no_second_commit_event(tmp_path):
    # Round 4 F32: a retry after a failed push re-used the tip but the old code still
    # appended a second `wip_committed` for the same sha.
    repo, _, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    _, first = push(repo, tid, "--path", "a.txt", "--remote", "nope")
    res, again = push(repo, tid, "--path", "a.txt", "--remote", "nope")
    assert res.returncode == 1 and again["sha"] == first["sha"]
    assert len(_committed_events(repo, tid)) == 1
    res, landed = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 0 and landed["pushed"] and landed["sha"] == first["sha"]
    assert len(_committed_events(repo, tid)) == 1


def test_wip_from_another_machine_is_fetched_outside_the_lock(tmp_path):
    # Round 4 F13: the last WIP is only on the remote (saved on another machine); it is
    # fetched so the chain does not fork. (F33 lock order is not probed here: the engine
    # pins --upload-pack, so a remote.uploadpack probe never runs.)
    repo, remote, tid = setup(tmp_path)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    _, first = push(repo, tid, "--path", "a.txt")
    git(repo, "update-ref", "-d", f"refs/remotes/origin/{first['branch']}")
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")
    assert git(repo, "cat-file", "-e", first["sha"]).returncode != 0
    (repo / "a.txt").write_text("v2\n", encoding="utf-8")
    res, out = push(repo, tid, "--path", "a.txt")
    assert res.returncode == 0 and out["pushed"], res.stdout + res.stderr
    assert git(remote, "rev-parse", f"{out['sha']}^").stdout.strip() == first["sha"]
