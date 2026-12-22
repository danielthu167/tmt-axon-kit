import json, subprocess, sys, pathlib

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"

def run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True)

def setup(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    run(tmp_path, "init")
    # Cached non-secret git identity keeps task creation hermetic: no origin
    # remote / authenticated CLI probe needed in this throwaway temp repo.
    run(tmp_path, "config", "git", "set", "--account", "axon-scope-test")
    return run(tmp_path, "create", "--title", "t",
               "--preset", "fast-track").stdout.strip().splitlines()[-1]

def test_multi_allowed_when_single_on_default(tmp_path):
    # A worktree task branches off the default branch's committed SHA (or a
    # freshly fetched origin ref), never the dirty local checkout of an inline
    # task -- so an active default-branch lease must not block a multi-task
    # (worktree) run from starting.
    tid = setup(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    # Anchor the precondition: the lease must actually be live, or this test
    # would pass trivially the same as an idle repo (test_multi_allowed_when_idle).
    sys.path.insert(0, str(SCRIPT.parent))
    import task_state
    leases = task_state.active_leases(pathlib.Path(tmp_path))
    assert any(l.get("taskId") == tid and l.get("executionScope") == "default-branch"
              for l in leases), "precondition failed: default-branch lease is not live"
    res = json.loads(run(tmp_path, "execution-guard", "--mode", "multi", "--json").stdout)
    assert res["allowed"] is True
    assert res["conflicting"] == []

def test_multi_allowed_when_idle(tmp_path):
    setup(tmp_path)
    res = json.loads(run(tmp_path, "execution-guard", "--mode", "multi", "--json").stdout)
    assert res["allowed"] is True

def test_single_blocked_when_worktree_active(tmp_path):
    tid = setup(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    res = json.loads(run(tmp_path, "execution-guard", "--mode", "single", "--json").stdout)
    assert res["allowed"] is False

def test_single_allowed_when_idle(tmp_path):
    setup(tmp_path)
    res = json.loads(run(tmp_path, "execution-guard", "--mode", "single", "--json").stdout)
    assert res["allowed"] is True
    assert res["conflicting"] == []


def test_multi_allowed_with_existing_worktree_lease(tmp_path):
    tid = setup(tmp_path)
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    res = json.loads(run(tmp_path, "execution-guard", "--mode", "multi", "--json").stdout)
    assert res["allowed"] is True
    assert res["conflicting"] == []


def test_worktree_evidence_ignores_default_branch_lease(tmp_path):
    worktree_tid = setup(tmp_path)
    inline_tid = run(tmp_path, "create", "--title", "inline",
                     "--preset", "fast-track").stdout.strip().splitlines()[-1]
    # Evidence now validates the declared worktree branch against a concrete
    # commit. Build that real branch instead of relying on an unborn-HEAD repo.
    (tmp_path / "README.md").write_text("base\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "README.md"], check=True)
    subprocess.run([
        "git", "-C", str(tmp_path),
        "-c", "user.name=axon-test",
        "-c", "user.email=axon@test.local",
        "commit", "-q", "-m", "base",
    ], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "checkout", "-b", "task/worktree"],
                   check=True)
    state_path = tmp_path / ".planning" / "state.json"
    data = json.loads(state_path.read_text(encoding="utf-8"))
    for task in data["tasks"]:
        if task["id"] == worktree_tid:
            task["workspace"] = {
                "branch": "task/worktree",
                "worktree": str(tmp_path),
                "executionScope": "worktree",
            }
    state_path.write_text(json.dumps(data), encoding="utf-8")
    run(tmp_path, "lease", inline_tid, "acquire", "--holder", "h1",
        "--scope", "default-branch")

    res = run(tmp_path, "evidence", worktree_tid, "record",
              "--kind", "review", "--status", "PASS")

    assert res.returncode == 0, res.stdout + res.stderr


def setup_with_commit(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True)
    branch = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    run(tmp_path, "init")
    run(tmp_path, "config", "git", "set", "--account", "axon-scope-test")
    run(tmp_path, "default-branch", "set", "--branch", branch)
    # Cached non-secret git identity keeps task creation hermetic: no origin
    # remote / authenticated CLI probe needed in this throwaway temp repo.
    run(tmp_path, "config", "git", "set", "--account", "axon-scope-test")
    tid = run(tmp_path, "create", "--title", "t",
             "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    return tid


def test_evidence_record_blocks_code_commit_on_default_branch(tmp_path):
    tid = setup_with_commit(tmp_path)
    # Simulate the exact bug: a code commit landing directly on default during execute.
    (tmp_path / "app.py").write_text("print('hi')\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "oops, direct commit"], check=True)
    res = run(tmp_path, "evidence", tid, "record", "--kind", "review", "--status", "PASS")
    assert res.returncode == 3, res.stdout + res.stderr
    payload = json.loads(res.stderr.strip().splitlines()[-1])
    assert payload["issues"][0]["code"] == "default_branch_code_commit_detected"
    # With default-branch as the ordinary placement this trap is hit often, so the
    # issue has to name the way out instead of only naming the error.
    assert "mode switch" in payload["issues"][0]["remediation"]
    assert "--to worktree" in payload["issues"][0]["remediation"]


def test_ship_step_labels_unproven_default_branch_commit_as_external_merge(tmp_path):
    tid = setup_with_commit(tmp_path)
    state_path = tmp_path / ".planning" / "state.json"
    data = json.loads(state_path.read_text(encoding="utf-8"))
    task = next(task for task in data["tasks"] if task["id"] == tid)
    task["step"] = "ship"
    state_path.write_text(json.dumps(data), encoding="utf-8")

    (tmp_path / "app.py").write_text("print('externally merged')\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q",
                    "-m", "externally merged without AXON proof"], check=True)

    res = run(tmp_path, "evidence", tid, "record", "--kind", "review", "--status", "PASS")

    assert res.returncode == 3, res.stdout + res.stderr
    payload = json.loads(res.stderr.strip().splitlines()[-1])
    issue = payload["issues"][0]
    assert issue["code"] == "default_branch_code_commit_detected"
    assert "externally untracked merge" in issue["remediation"]
    assert "/axon:verify" in issue["remediation"]
    assert "/axon:ship" in issue["remediation"]
    assert "cannot safely reconcile" in issue["remediation"]
    assert "git reset" not in issue["remediation"]
    assert "mode switch" not in issue["remediation"]
    assert payload["nextCommand"] == f"/axon:task show {tid}"

    preflight = json.loads(run(tmp_path, "preflight", tid).stdout)
    assert preflight["requestedTask"]["waitingOn"] == "external-inline-merge"
    assert preflight["requestedTask"]["nextCommand"] == f"/axon:task show {tid}"


def test_ship_step_with_partial_ship_proof_is_still_untracked_external_merge(tmp_path):
    tid = setup_with_commit(tmp_path)
    state_path = tmp_path / ".planning" / "state.json"
    data = json.loads(state_path.read_text(encoding="utf-8"))
    task = next(task for task in data["tasks"] if task["id"] == tid)
    task["step"] = "ship"
    task["prRef"] = "!42"
    state_path.write_text(json.dumps(data), encoding="utf-8")

    (tmp_path / "app.py").write_text("print('partial ship proof')\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q",
                    "-m", "partial ship proof"], check=True)

    res = run(tmp_path, "evidence", tid, "record", "--kind", "review", "--status", "PASS")

    assert res.returncode == 3, res.stdout + res.stderr
    payload = json.loads(res.stderr.strip().splitlines()[-1])
    issue = payload["issues"][0]
    assert "externally untracked merge" in issue["remediation"]
    assert payload["nextCommand"] == f"/axon:task show {tid}"


def test_ship_step_with_ship_gate_only_marks_external_inline_merge_in_text_report(tmp_path):
    tid = setup_with_commit(tmp_path)
    state_path = tmp_path / ".planning" / "state.json"
    data = json.loads(state_path.read_text(encoding="utf-8"))
    task = next(task for task in data["tasks"] if task["id"] == tid)
    task["step"] = "ship"
    task["shipGate"] = {"gateKind": "external-mr"}
    state_path.write_text(json.dumps(data), encoding="utf-8")

    (tmp_path / "app.py").write_text("print('ship gate only')\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q",
                    "-m", "ship gate without provider reference"], check=True)

    res = run(tmp_path, "evidence", tid, "record", "--kind", "review", "--status", "PASS")

    assert res.returncode == 3, res.stdout + res.stderr
    payload = json.loads(res.stderr.strip().splitlines()[-1])
    assert "externally untracked merge" in payload["issues"][0]["remediation"]
    assert payload["nextCommand"] == f"/axon:task show {tid}"

    report = run(tmp_path, "report")
    assert report.returncode == 0, report.stdout + report.stderr
    assert "external-inline" in report.stdout


def test_evidence_record_blocks_when_pre_execute_baseline_missing(tmp_path):
    # Fail-closed: a default-branch-scoped task with no recorded preExecuteHeadSha
    # baseline (e.g. legacy state predating this guard) must be blocked rather than
    # silently trusted -- we cannot vouch that no code commit landed during execution
    # without a starting point to compare against.
    tid = setup_with_commit(tmp_path)
    state_path = tmp_path / ".planning" / "state.json"
    data = json.loads(state_path.read_text(encoding="utf-8"))
    for task in data["tasks"]:
        if task["id"] == tid:
            del task["workspace"]["preExecuteHeadSha"]
    state_path.write_text(json.dumps(data), encoding="utf-8")
    res = run(tmp_path, "evidence", tid, "record", "--kind", "review", "--status", "PASS")
    assert res.returncode == 3, res.stdout + res.stderr
    payload = json.loads(res.stderr.strip().splitlines()[-1])
    assert payload["issues"][0]["code"] == "missing_pre_execute_baseline"
    assert f"mode switch {tid} --to worktree" in payload["issues"][0]["remediation"]


def test_detect_default_branch_code_commits_ignores_planning_only_commit(tmp_path):
    # A commit touching only .planning/ (e.g. journal/state sync) must NOT count as a
    # code commit. Exercised in a scratch repo without `init` — the real repo's
    # `.planning` is a nested git repo and can't be embedded as plain files (see the
    # equivalent note in test_task_state_evidence.py::test_planning_only_commit_is_not_code).
    sys.path.insert(0, str(SCRIPT.parent))
    import task_state
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "t@t.co"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "t"], check=True)
    (tmp_path / "app.py").write_text("x")
    subprocess.run(["git", "-C", str(tmp_path), "add", "app.py"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "code"], check=True)
    baseline = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()
    (tmp_path / ".planning").mkdir()
    (tmp_path / ".planning" / "notes.md").write_text("note")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-f", ".planning/notes.md"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "planning sync"], check=True)
    head = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    task = {"workspace": {"preExecuteHeadSha": baseline}}
    offending = task_state.detect_default_branch_code_commits(tmp_path, task, "main", head)
    assert offending == []


# ---------------------------------------------------------------------------
# TASK-163 -- `execution-guard --mode single --task TASK-NNN` decides PLACEMENT
# (default-branch vs worktree) instead of hard-blocking. The `--task`-less shape
# keeps its legacy behaviour; every new key lives behind the flag.
# ---------------------------------------------------------------------------


def _task_state():
    sys.path.insert(0, str(SCRIPT.parent))
    import task_state
    return task_state


def setup_scoped(tmp_path, file_scope):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    run(tmp_path, "init")
    run(tmp_path, "config", "git", "set", "--account", "axon-scope-test")
    return run(tmp_path, "create", "--title", "t", "--preset", "fast-track",
               "--file-scope", file_scope).stdout.strip().splitlines()[-1]


def make_task(tmp_path, title):
    return run(tmp_path, "create", "--title", title,
               "--preset", "fast-track").stdout.strip().splitlines()[-1]


def guard(repo, *extra):
    return json.loads(
        run(repo, "execution-guard", "--mode", "single", "--json", *extra).stdout)


def test_file_scope_matches_exact_file():
    ts = _task_state()
    assert ts.file_scope_matches(["a/b.py"], ["a/b.py"]) == ["a/b.py"]


def test_file_scope_matches_glob():
    ts = _task_state()
    assert ts.file_scope_matches(["docs/vi/05-commands.md"],
                                 ["docs/vi/**"]) == ["docs/vi/05-commands.md"]


def test_file_scope_matches_bare_directory():
    # A fileScope entry is routinely a plain directory. `docs_path_matches` uses
    # fullmatch, so without a segment-boundary prefix branch this returns [] and
    # the overlap guard silently stops guarding the most common scope shape.
    ts = _task_state()
    assert ts.file_scope_matches(["plugins/axon/tests/test_x.py"],
                                 ["plugins/axon/tests"]) == ["plugins/axon/tests/test_x.py"]


def test_file_scope_rejects_sibling_prefix():
    # A bare `startswith` would match `tests` against `testsuite` and stop a run
    # that has no real conflict.
    ts = _task_state()
    assert ts.file_scope_matches(["plugins/axon/testsuite/x.py"],
                                 ["plugins/axon/tests"]) == []


def test_file_scope_empty_patterns_match_nothing():
    ts = _task_state()
    assert ts.file_scope_matches(["a.py"], []) == []


def test_file_scope_matches_a_glob_shaped_directory_entry():
    # `plugins/*/tests` used to fall between both branches: fullmatch misses the
    # file inside, and startswith("plugins/*/tests/") misses too, so overlap
    # returned [] and the guard stopped guarding.
    ts = _task_state()
    assert ts.file_scope_matches(["plugins/axon/tests/test_x.py"],
                                 ["plugins/*/tests"]) == ["plugins/axon/tests/test_x.py"]


def test_file_scope_glob_entry_does_not_swallow_its_whole_static_prefix():
    # The tempting fix -- reuse `static_scope_prefix` -- is wrong on this side:
    # it answers "which subtree could this pattern touch", so `plugins/*/tests`
    # collapses to `plugins` and every file under plugins/ counts as overlap.
    # Rung (1) is a HARD STOP, so over-matching does not "fail safe": it refuses
    # to start a task that should merely degrade to a worktree.
    ts = _task_state()
    assert ts.file_scope_matches(["plugins/axon/scripts/x.py"],
                                 ["plugins/*/tests"]) == []


def test_file_scope_glob_entry_does_not_swallow_neighbouring_file_types():
    # Same over-match, the shape most likely to be written by hand: a dirty PNG
    # must not block a task scoped to markdown.
    ts = _task_state()
    assert ts.file_scope_matches(["docs/vi/img/a.png"], ["docs/**/*.md"]) == []
    assert ts.file_scope_matches(["docs/vi/a.md"], ["docs/**/*.md"]) == ["docs/vi/a.md"]


def test_file_scope_matches_a_leading_glob_directory_entry():
    # `**/tests` has no static prefix at all, so a prefix-based branch skips it
    # entirely and the entry silently guards nothing.
    ts = _task_state()
    assert ts.file_scope_matches(["a/tests/x.py"], ["**/tests"]) == ["a/tests/x.py"]
    assert ts.file_scope_matches(["a/scripts/x.py"], ["**/tests"]) == []


def test_placement_is_default_branch_when_idle_and_clean(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True
    assert res["placement"] == "default-branch"
    assert res["reasonCode"] == "clean"


def test_cross_repo_coordinator_forces_worktree_when_peer_is_clean(tmp_path):
    peer = tmp_path / "peer"
    coordinator = tmp_path / "coordinator"
    peer.mkdir()
    coordinator.mkdir()
    tid = setup_scoped(peer, "src")
    setup_scoped(coordinator, "frontend")

    result = run(peer, "execution-guard", "--mode", "single", "--task", tid,
                 "--coordinator-root", str(coordinator), "--json")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["allowed"] is True
    assert payload["placement"] == "worktree"
    assert payload["coordinatorRoot"] == str(coordinator.resolve())
    assert "another repository" in payload["reason"]
    assert payload["reasonCode"] == "external-coordinator"


def test_same_repo_coordinator_keeps_normal_placement_ladder(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    result = run(tmp_path, "execution-guard", "--mode", "single", "--task", tid,
                 "--coordinator-root", str(tmp_path / "."), "--json")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["placement"] == "default-branch"
    assert payload["coordinatorRoot"] == str(tmp_path.resolve())


def test_cross_repo_coordinator_must_be_initialized(tmp_path):
    peer = tmp_path / "peer"
    missing = tmp_path / "missing"
    peer.mkdir()
    missing.mkdir()
    tid = setup_scoped(peer, "src")

    result = run(peer, "execution-guard", "--mode", "single", "--task", tid,
                 "--coordinator-root", str(missing), "--json")

    assert result.returncode == 2
    assert "axon-initialized workspace" in result.stderr


def test_cross_repo_worktree_task_resumes_in_its_worktree(tmp_path):
    peer = tmp_path / "peer"
    coordinator = tmp_path / "coordinator"
    peer.mkdir()
    coordinator.mkdir()
    tid = setup_scoped(peer, "src")
    setup_scoped(coordinator, "frontend")
    run(peer, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")

    payload = json.loads(run(
        peer, "execution-guard", "--mode", "single", "--task", tid,
        "--coordinator-root", str(coordinator), "--json").stdout)

    assert payload["allowed"] is True
    assert payload["placement"] == "worktree"
    assert payload["resuming"] is True


def test_cross_repo_inline_task_requires_explicit_mode_switch(tmp_path):
    peer = tmp_path / "peer"
    coordinator = tmp_path / "coordinator"
    peer.mkdir()
    coordinator.mkdir()
    tid = setup_scoped(peer, "src")
    setup_scoped(coordinator, "frontend")
    run(peer, "lease", tid, "acquire", "--holder", "h1",
        "--scope", "default-branch")

    payload = json.loads(run(
        peer, "execution-guard", "--mode", "single", "--task", tid,
        "--coordinator-root", str(coordinator), "--json").stdout)

    assert payload["allowed"] is False
    assert payload["placement"] is None
    assert payload["resuming"] is True
    assert payload["reasonCode"] == "resuming"


def test_placement_falls_back_when_other_task_holds_default_branch_lease(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    other = make_task(tmp_path, "other")
    run(tmp_path, "lease", other, "acquire", "--holder", "h1",
        "--scope", "default-branch")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True
    assert res["placement"] == "worktree"
    assert other in json.dumps(res["conflicting"])
    assert res["reasonCode"] == "foreign-inline-lease"


def test_placement_falls_back_when_other_task_holds_worktree_lease(tmp_path):
    # Today this is a hard block. With --task it degrades instead: the reason the
    # block existed (the default branch moving under in-flight worktree tasks) is
    # served better by putting this task in a worktree too.
    tid = setup_scoped(tmp_path, "src")
    other = make_task(tmp_path, "other")
    run(tmp_path, "lease", other, "acquire", "--holder", "h1", "--scope", "worktree")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True
    assert res["placement"] == "worktree"
    assert res["reasonCode"] == "foreign-worktree-lease"


def test_placement_falls_back_on_unrelated_dirty_file(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "unrelated.txt").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True
    assert res["placement"] == "worktree"
    assert "unrelated.txt" in res["dirty"]


def test_placement_stops_when_dirty_file_overlaps_file_scope(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is False
    assert res["overlap"] == ["src/a.py"]
    assert res["owned"] == []
    assert res["reasonCode"] == "scope-overlap"


def test_placement_ignores_planning_dirt(tmp_path):
    # `.planning` is the control plane AXON itself writes constantly. Counting it
    # as dirt would mean placement is never default-branch in a real repo.
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / ".planning" / "scratch.txt").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True
    assert res["placement"] == "default-branch"


# ---------------------------------------------------------------------------
# TASK-288: `attachedPaths` -- dirty files a task explicitly owns.
# ---------------------------------------------------------------------------


def _task_record(repo, task_id):
    state = json.loads((repo / ".planning" / "state.json").read_text())
    return next(t for t in state["tasks"] if t["id"] == task_id)


def test_attach_adds_exact_paths_and_extends_file_scope(tmp_path):
    # Fails before TASK-288: `--attach` is an unrecognized argument.
    tid = setup_scoped(tmp_path, "src")
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf,./public/b.pdf")
    assert res.returncode == 0, res.stderr
    task = _task_record(tmp_path, tid)
    assert task["attachedPaths"] == ["public/a.pdf", "public/b.pdf"]
    assert task["fileScope"] == ["src", "public/a.pdf", "public/b.pdf"]
    res = run(tmp_path, "update", tid, "--detach", "public/a.pdf")
    assert res.returncode == 0, res.stderr
    task = _task_record(tmp_path, tid)
    assert task["attachedPaths"] == ["public/b.pdf"]
    assert "public/a.pdf" in task["fileScope"]


def test_attach_on_create(tmp_path):
    # Fails before TASK-288: `create --attach` is unrecognized.
    tid = setup_scoped(tmp_path, "src")
    other = run(tmp_path, "create", "--title", "o", "--preset", "fast-track",
                "--attach", "docs/x.pdf").stdout.strip().splitlines()[-1]
    assert _task_record(tmp_path, other)["attachedPaths"] == ["docs/x.pdf"]
    assert tid != other


def test_repeated_attach_on_update_keeps_every_path(tmp_path):
    # Fails before TASK-400: argparse keeps only the last `--attach`.
    tid = setup_scoped(tmp_path, "src")
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf",
              "--attach", "public/b.pdf,public/c.pdf")
    assert res.returncode == 0, res.stderr
    task = _task_record(tmp_path, tid)
    assert task["attachedPaths"] == ["public/a.pdf", "public/b.pdf", "public/c.pdf"]
    assert {"public/a.pdf", "public/b.pdf", "public/c.pdf"} <= set(task["fileScope"])


def test_repeated_attach_on_create_keeps_every_path(tmp_path):
    # Fails before TASK-400: only `docs/y.pdf` survives.
    setup_scoped(tmp_path, "src")
    other = run(tmp_path, "create", "--title", "o", "--preset", "fast-track",
                "--attach", "docs/x.pdf", "--attach", "docs/y.pdf"
                ).stdout.strip().splitlines()[-1]
    assert _task_record(tmp_path, other)["attachedPaths"] == ["docs/x.pdf", "docs/y.pdf"]


def test_repeated_detach_removes_every_path(tmp_path):
    # Fails before TASK-400: only the last `--detach` is applied and logged.
    tid = setup_scoped(tmp_path, "src")
    assert run(tmp_path, "update", tid, "--attach",
               "public/a.pdf,public/b.pdf,public/c.pdf").returncode == 0
    res = run(tmp_path, "update", tid, "--detach", "public/a.pdf",
              "--detach", "public/b.pdf")
    assert res.returncode == 0, res.stderr
    assert _task_record(tmp_path, tid)["attachedPaths"] == ["public/c.pdf"]
    path = tmp_path / ".planning" / "tasks" / tid / "events.jsonl"
    updates = [e for e in (json.loads(line) for line in
                           path.read_text(encoding="utf-8").splitlines() if line.strip())
               if e.get("type") == "task_updated"]
    assert updates[-1]["detached"] == ["public/a.pdf", "public/b.pdf"]


def _edit_task(repo, task_id, mutate):
    path = repo / ".planning" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    mutate(next(t for t in state["tasks"] if t["id"] == task_id))
    path.write_text(json.dumps(state), encoding="utf-8")


def _other_with_scope(repo, scope):
    return run(repo, "create", "--title", "o", "--preset", "fast-track",
               "--file-scope", scope).stdout.strip().splitlines()[-1]


# TASK-329: a fileScope on a task that has not started is a plan, not a claim.


def test_attach_accepts_a_path_in_an_unstarted_tasks_file_scope(tmp_path):
    # Fails before TASK-329: an idle task's fileScope counted as ownership.
    tid = setup_scoped(tmp_path, "src")
    _other_with_scope(tmp_path, "public")
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode == 0, res.stderr
    assert _task_record(tmp_path, tid)["attachedPaths"] == ["public/a.pdf"]


def test_create_attach_accepts_a_path_in_an_unstarted_tasks_file_scope(tmp_path):
    setup_scoped(tmp_path, "src")
    res = run(tmp_path, "create", "--title", "o", "--preset", "fast-track",
              "--attach", "src/a.py")
    assert res.returncode == 0, res.stderr


def test_attach_refuses_a_path_in_a_persisted_started_tasks_file_scope(tmp_path):
    # Kills "never treat fileScope as ownership": the persisted signal alone refuses.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].update(executionScope="default-branch"))
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode != 0
    assert other in res.stderr and "started" in res.stderr
    assert "public/a.pdf" in res.stderr
    task = _task_record(tmp_path, tid)
    assert "attachedPaths" not in task and task["fileScope"] == ["src"]


def test_attach_refuses_a_path_in_a_live_leased_tasks_file_scope(tmp_path):
    # Kills "only read the persisted scope": the lease is the sole signal here.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    assert run(tmp_path, "lease", other, "acquire", "--holder", "h1",
               "--scope", "worktree").returncode == 0
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].pop("executionScope", None))
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode != 0 and other in res.stderr
    assert "started" in res.stderr


def test_create_attach_refuses_a_path_a_started_task_holds(tmp_path):
    # `create --attach` shares the rule and must leave no half-created task.
    setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].update(executionScope="default-branch"))
    before = json.loads((tmp_path / ".planning" / "state.json").read_text())
    res = run(tmp_path, "create", "--title", "n", "--preset", "fast-track",
              "--attach", "public/a.pdf")
    assert res.returncode != 0
    assert other in res.stderr and "started" in res.stderr
    after = json.loads((tmp_path / ".planning" / "state.json").read_text())
    assert [t["id"] for t in after["tasks"]] == [t["id"] for t in before["tasks"]]


def test_attach_refuses_a_path_in_a_worktree_registered_tasks_file_scope(tmp_path):
    # Third start signal: a registered worktree on the other task's own branch.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    (tmp_path / "README.md").write_text("base\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "README.md"], check=True)
    _commit(tmp_path, "base")
    run(tmp_path, "default-branch", "set", "--branch",
        subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD"],
                       capture_output=True, text=True).stdout.strip())
    worktree = tmp_path / ".worktrees" / other
    branch = _task_record(tmp_path, other)["workspace"]["branch"]

    def register(task):
        task["workspace"]["worktree"] = str(worktree)
        task["workspace"].pop("executionScope", None)
    _edit_task(tmp_path, other, register)
    subprocess.run(["git", "-C", str(tmp_path), "worktree", "add", "-q",
                    "-b", branch, str(worktree)], check=True)
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode != 0 and other in res.stderr
    assert "started" in res.stderr


# TASK-527: a recorded worktree scope with nothing on disk claims nothing.


def test_attach_accepts_a_path_of_a_worktree_task_never_materialized(tmp_path):
    # Fails before TASK-527: persisted executionScope=worktree alone refused,
    # though the task had no lease, no worktree directory and no branch.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].update(executionScope="worktree"))
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    # The guard agrees with the verb: offered, not foreign-owned.
    res = guard(tmp_path, "--task", tid)
    assert res["foreignOwned"] == {} and "public/a.pdf" in res["attachable"]
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode == 0, res.stderr
    assert _task_record(tmp_path, tid)["attachedPaths"] == ["public/a.pdf"]


def test_attach_still_refuses_a_worktree_task_with_an_open_cloud_write(tmp_path):
    # TASK-538: a live cloud write session is real work on the fileScope even
    # though nothing exists on disk here; only a closed one releases the claim.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].update(executionScope="worktree"))
    registry = tmp_path / ".planning" / "runtime" / "cloud-sessions.json"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps({other: [
        {"sessionId": "session_x", "kind": "write", "state": "running"}]}))
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode != 0 and other in res.stderr
    registry.write_text(json.dumps({other: [
        {"sessionId": "session_x", "kind": "write", "state": "closed"}]}))
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode == 0, res.stderr


def test_attach_still_refuses_a_worktree_task_whose_directory_exists(tmp_path):
    # Kills "only probe the branch": the worktree directory alone is a start.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    worktree = tmp_path / ".worktrees" / other
    worktree.mkdir(parents=True)

    def mutate(task):
        task["workspace"]["executionScope"] = "worktree"
        task["workspace"]["worktree"] = f".worktrees/{other}"
    _edit_task(tmp_path, other, mutate)
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode != 0 and other in res.stderr
    assert "started" in res.stderr


def test_attach_still_refuses_a_worktree_task_with_a_lease_missing_its_scope(tmp_path):
    # Kills "gate on the lease's executionScope": a live lease file whose
    # executionScope is missing still means the task is running.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    assert run(tmp_path, "lease", other, "acquire", "--holder", "h1",
               "--scope", "worktree").returncode == 0
    lease = tmp_path / ".planning" / "runtime" / "leases" / f"{other}.json"
    record = json.loads(lease.read_text(encoding="utf-8"))
    record.pop("executionScope", None)
    lease.write_text(json.dumps(record), encoding="utf-8")
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].update(executionScope="worktree"))
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode != 0 and other in res.stderr
    assert "started" in res.stderr


def test_attach_still_refuses_a_worktree_task_whose_branch_exists(tmp_path):
    # Kills "skip every persisted worktree scope": an existing task branch
    # may carry the task's work, so the fileScope stays a claim.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    (tmp_path / "README.md").write_text("base\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "README.md"], check=True)
    _commit(tmp_path, "base")
    branch = _task_record(tmp_path, other)["workspace"]["branch"]
    subprocess.run(["git", "-C", str(tmp_path), "branch", branch], check=True)
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].update(executionScope="worktree"))
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode != 0 and other in res.stderr
    assert "started" in res.stderr


def test_attach_fails_closed_on_another_tasks_malformed_workspace(tmp_path):
    # state.json is untrusted input: one bad record must not crash `--attach`
    # or the guard for every other task. An unreadable workspace cannot prove
    # the task idle, so its fileScope counts as started.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    for bad in (["x"], "worktree", 7):
        _edit_task(tmp_path, other, lambda t: t.update(workspace=bad))
        res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
        assert res.returncode != 0, bad
        assert "Traceback" not in res.stderr, res.stderr
        assert other in res.stderr and "started" in res.stderr, bad
        payload = guard(tmp_path, "--task", tid)
        assert payload["reasonCode"] == "unowned-dirty", bad
        assert payload["foreignOwned"] == {"public/a.pdf": other}, bad
        assert payload["attachable"] == [], bad


def test_attach_survives_malformed_scope_lists_on_another_task(tmp_path):
    # A non-list fileScope / attachedPaths on another task claims nothing.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")

    def corrupt(task):
        task["fileScope"] = "public"
        task["attachedPaths"] = "public/a.pdf"
        task["workspace"]["executionScope"] = "default-branch"
    _edit_task(tmp_path, other, corrupt)
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert "Traceback" not in res.stderr, res.stderr
    assert res.returncode == 0, res.stderr


def test_guard_reports_a_started_tasks_file_scope_as_foreign_owned(tmp_path):
    # `foreignOwned` through the started-fileScope claim, not only attachedPaths.
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    # default-branch: a bare `worktree` scope with nothing on disk no longer
    # claims (TASK-527).
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].update(executionScope="default-branch"))
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    (tmp_path / "notes.txt").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["foreignOwned"] == {"public/a.pdf": other}
    assert res["attachable"] == ["notes.txt"]


# TASK-334: a task parked inline on the default branch is named before the next starts.


def _park_inline(repo, task_id, scope="default-branch", step="ship"):
    def mutate(task):
        task["workspace"]["executionScope"] = scope
        task["step"] = step
    _edit_task(repo, task_id, mutate)


def _parked_warnings(res):
    return [w for w in res["warnings"] if "parked inline" in w]


def _parked_fixture(tmp_path, dirty=True):
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    if dirty:
        (tmp_path / "notes.txt").write_text("x\n")
    return tid, other


def test_guard_warns_about_a_parked_inline_task(tmp_path):
    tid, other = _parked_fixture(tmp_path)
    _park_inline(tmp_path, other)
    res = guard(tmp_path, "--task", tid)
    parked = _parked_warnings(res)
    assert len(parked) == 1, res["warnings"]
    assert parked[0].startswith(f"{other} looks parked inline (step=ship, no live lease)")
    # A hypothesis, not a verdict: nothing proves which dirty file is whose.
    assert "may have uncommitted work on the default branch" in parked[0]
    assert "Confirm with `foreignOwned` / `git status`" in parked[0]
    assert f"`mode switch {other} --to worktree`" in parked[0]
    assert "clean main checkout" in parked[0]
    # Advisory only: the placement decision is exactly what it was.
    assert res["allowed"] is True
    assert res["placement"] == "worktree"
    assert res["reasonCode"] == "unowned-dirty"


def test_no_parked_warning_on_a_clean_tree(tmp_path):
    tid, other = _parked_fixture(tmp_path, dirty=False)
    _park_inline(tmp_path, other)
    res = guard(tmp_path, "--task", tid)
    assert _parked_warnings(res) == []
    assert res["placement"] == "default-branch"


def test_no_parked_warning_for_worktree_scope(tmp_path):
    tid, other = _parked_fixture(tmp_path)
    _park_inline(tmp_path, other, scope="worktree")
    assert _parked_warnings(guard(tmp_path, "--task", tid)) == []


def test_no_parked_warning_for_primary_scope(tmp_path):
    # `primary` = already materialized into a commit; nothing is left dirty by it.
    tid, other = _parked_fixture(tmp_path)
    _park_inline(tmp_path, other, scope="primary")
    assert _parked_warnings(guard(tmp_path, "--task", tid)) == []


def test_no_parked_warning_when_the_inline_lease_is_live(tmp_path):
    tid, other = _parked_fixture(tmp_path)
    leased = run(tmp_path, "lease", other, "acquire", "--holder", "h1",
                 "--scope", "default-branch")
    assert leased.returncode == 0, leased.stderr
    res = guard(tmp_path, "--task", tid)
    assert _parked_warnings(res) == []
    assert res["reasonCode"] == "foreign-inline-lease"


def test_no_parked_warning_for_a_lease_that_never_led_to_execution(tmp_path):
    # `lease acquire` persists the scope before any edit; a task still short of
    # `executing` has no work to park, whatever else is dirty.
    tid, other = _parked_fixture(tmp_path)
    assert run(tmp_path, "lease", other, "acquire", "--holder", "h1",
               "--scope", "default-branch").returncode == 0
    assert run(tmp_path, "lease", other, "release", "--holder", "h1").returncode == 0
    res = guard(tmp_path, "--task", tid)
    assert _parked_warnings(res) == []
    assert res["attachable"] == ["notes.txt"]


def test_parked_warning_covers_every_started_step(tmp_path):
    tid, other = _parked_fixture(tmp_path)
    for step in ("executing", "review", "ship"):
        _park_inline(tmp_path, other, step=step)
        parked = _parked_warnings(guard(tmp_path, "--task", tid))
        assert len(parked) == 1 and f"step={step}" in parked[0], (step, parked)


def test_no_parked_warning_under_remote_planning_sync(tmp_path):
    # A teammate's inline task has no lease file on this machine and no diff in this
    # checkout, so the engine stays silent instead of naming it.
    ts = _task_state()
    tid, other = _parked_fixture(tmp_path)
    _park_inline(tmp_path, other)
    state = ts.load_state(tmp_path)
    assert len(ts.parked_inline_warnings(state, tid, [])) == 1
    config = tmp_path / ".planning" / "config.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    data.setdefault("planning", {})["sync"] = "remote"
    config.write_text(json.dumps(data), encoding="utf-8")
    assert ts.planning_sync_mode(tmp_path) == "remote"
    assert _parked_warnings(guard(tmp_path, "--task", tid)) == []


def test_no_parked_warning_for_a_cancelled_task(tmp_path):
    tid, other = _parked_fixture(tmp_path)
    _park_inline(tmp_path, other)
    cancelled = run(tmp_path, "cancel", other, "--reason", "test")
    assert cancelled.returncode == 0, cancelled.stderr
    assert _parked_warnings(guard(tmp_path, "--task", tid)) == []


def test_parked_check_survives_a_malformed_workspace(tmp_path):
    tid, other = _parked_fixture(tmp_path)
    _edit_task(tmp_path, other, lambda t: t.update(workspace="broken"))
    res = run(tmp_path, "execution-guard", "--mode", "single", "--json", "--task", tid)
    assert res.returncode == 0, res.stderr
    assert "Traceback" not in res.stderr
    assert _parked_warnings(json.loads(res.stdout)) == []


def test_no_parked_warning_about_the_guarded_task_itself(tmp_path):
    tid, _other = _parked_fixture(tmp_path)
    _park_inline(tmp_path, tid, step="executing")
    res = guard(tmp_path, "--task", tid)
    assert res["resuming"] is True
    assert _parked_warnings(res) == []


def test_attach_fails_closed_when_a_lease_file_is_unreadable(tmp_path):
    # Kills deleting `lease_unreadable or`: `other` has no start signal left
    # once its lease is corrupt, so only the fail-closed branch can refuse.
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    other = _other_with_scope(tmp_path, "public")
    run(tmp_path, "lease", other, "acquire", "--holder", "h1", "--scope", "worktree")
    _edit_task(tmp_path, other,
               lambda t: t["workspace"].pop("executionScope", None))
    directory = ts.lease_directory(pathlib.Path(tmp_path), create=False)
    target = next(p for p in directory.glob("*.json") if other in p.name)
    target.write_text("{not json", encoding="utf-8")
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode != 0 and other in res.stderr
    assert "started" in res.stderr


def test_attach_rejects_non_exact_paths(tmp_path):
    # Fails before TASK-288: stderr says "unrecognized arguments", not our message.
    tid = setup_scoped(tmp_path, "src")
    for bad in ("/abs/a.pdf", "../a.pdf", "public/*.pdf", ".", "docs/./x.pdf",
                "C:/x.pdf", "\\x.pdf"):
        res = run(tmp_path, "update", tid, "--attach", bad)
        assert res.returncode != 0
        assert "--attach" in res.stderr and "exact repo-relative" in res.stderr, bad


def test_attach_expands_a_directory_to_its_dirty_files(tmp_path):
    # `git status` shows an untracked folder as `?? public/`. A bare directory in
    # attachedPaths would join fileScope without ever landing in `owned`, so the
    # directory is stored as the files under it (TASK-525).
    # Fails before TASK-525: `--attach <dir>` was refused.
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "public" / "img").mkdir(parents=True)
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    (tmp_path / "public" / "img" / "b.png").write_text("y\n")
    for spelling in ("public/", "public"):
        res = run(tmp_path, "update", tid, "--attach", spelling)
        assert res.returncode == 0, (spelling, res.stderr)
        task = _task_record(tmp_path, tid)
        assert task["attachedPaths"] == ["public/a.pdf", "public/img/b.png"], spelling
        assert "public" not in task["fileScope"] and "public/" not in task["fileScope"]


def test_attach_refuses_a_directory_without_dirty_files(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "empty").mkdir()
    res = run(tmp_path, "update", tid, "--attach", "empty")
    assert res.returncode != 0 and "no dirty or untracked files" in res.stderr
    assert "attachedPaths" not in _task_record(tmp_path, tid)


def test_attach_directory_still_checks_ownership_per_file(tmp_path):
    # One file under the directory is another open task's claim: the whole
    # attach is refused and names that file.
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    (tmp_path / "public" / "b.pdf").write_text("y\n")
    other = make_task(tmp_path, "other")
    assert run(tmp_path, "update", other, "--attach", "public/b.pdf").returncode == 0
    res = run(tmp_path, "update", tid, "--attach", "public")
    assert res.returncode != 0 and "public/b.pdf" in res.stderr and other in res.stderr
    assert "attachedPaths" not in _task_record(tmp_path, tid)


def test_attach_refuses_a_path_attached_to_another_open_task(tmp_path):
    # The conflict check must read the other task's `attachedPaths`, not just fileScope.
    tid = setup_scoped(tmp_path, "src")
    other = make_task(tmp_path, "other")
    assert run(tmp_path, "update", other, "--attach", "docs/x.pdf").returncode == 0
    task = _task_record(tmp_path, other)
    task_state_path = tmp_path / ".planning" / "state.json"
    state = json.loads(task_state_path.read_text())
    # Keep only the attachedPaths claim so a fileScope match cannot mask the check.
    for t in state["tasks"]:
        if t["id"] == other:
            t["fileScope"] = []
    task_state_path.write_text(json.dumps(state))
    res = run(tmp_path, "update", tid, "--attach", "docs/x.pdf")
    assert res.returncode != 0 and other in res.stderr
    # The explicit claim holds although `other` never started.
    assert "attached" in res.stderr
    assert task["attachedPaths"] == ["docs/x.pdf"]
    assert "attachedPaths" not in _task_record(tmp_path, tid)


def test_attach_ignores_terminal_tasks(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    other = run(tmp_path, "create", "--title", "o", "--preset", "fast-track",
                "--file-scope", "public").stdout.strip().splitlines()[-1]
    assert run(tmp_path, "cancel", other, "--reason", "done").returncode == 0
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode == 0, res.stderr


def test_attach_survives_a_null_file_scope(tmp_path):
    # state.json is untrusted input: a hand-edited `"fileScope": null` must not crash.
    tid = setup_scoped(tmp_path, "src")
    path = tmp_path / ".planning" / "state.json"
    state = json.loads(path.read_text())
    for t in state["tasks"]:
        if t["id"] == tid:
            t["fileScope"] = None
    path.write_text(json.dumps(state))
    res = run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    assert res.returncode == 0, res.stderr
    assert _task_record(tmp_path, tid)["fileScope"] == ["public/a.pdf"]


def test_placement_stays_inline_when_every_dirty_file_is_attached(tmp_path):
    # Without the ownership split rung (1) blocks (the path is now in fileScope).
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True
    assert res["placement"] == "default-branch"
    assert res["owned"] == ["public/a.pdf"] and res["unowned"] == []
    assert res["dirty"] == ["public/a.pdf"] and res["dirtyTotal"] == 1
    assert "attached" in res["reason"]


def test_placement_goes_worktree_for_unowned_dirt_and_warns_about_attached(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    (tmp_path / "unrelated.txt").write_text("x\n")
    run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    res = guard(tmp_path, "--task", tid)
    assert res["placement"] == "worktree"
    assert res["unowned"] == ["unrelated.txt"] and res["unownedTotal"] == 1
    assert "copy them into the worktree" in res["reason"]


# TASK-329: the guard names its rung and says what `--attach` would take.


def test_unowned_dirt_names_its_rung_and_splits_attachable(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    _other_with_scope(tmp_path, "public")            # unstarted: does not own
    holder = make_task(tmp_path, "holder")
    assert run(tmp_path, "update", holder, "--attach", "docs/x.pdf").returncode == 0
    for name in ("public/a.pdf", "docs/x.pdf", "notes.txt"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True and res["placement"] == "worktree"
    assert res["reasonCode"] == "unowned-dirty"
    assert res["attachable"] == ["notes.txt", "public/a.pdf"]
    assert res["attachableTotal"] == 2
    assert res["foreignOwned"] == {"docs/x.pdf": holder}
    assert res["foreignOwnedTotal"] == 1
    refused = run(tmp_path, "update", tid, "--attach", "docs/x.pdf")
    assert refused.returncode != 0 and holder in refused.stderr


def test_attaching_everything_attachable_brings_the_task_inline(tmp_path):
    # The guard's `attachable` must be exactly what `--attach` accepts.
    tid = setup_scoped(tmp_path, "src")
    _other_with_scope(tmp_path, "public")
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    (tmp_path / "notes.txt").write_text("x\n")
    first = guard(tmp_path, "--task", tid)
    res = run(tmp_path, "update", tid, "--attach", ",".join(first["attachable"]))
    assert res.returncode == 0, res.stderr
    after = guard(tmp_path, "--task", tid)
    assert after["placement"] == "default-branch"
    assert after["reasonCode"] == "clean"
    assert after["attachable"] == [] and after["foreignOwned"] == {}


def test_paths_the_verb_cannot_take_are_unattachable_not_attachable(tmp_path):
    # Kills "attachable = unowned minus owners": one bracketed or comma-bearing
    # path would make the single CSV `--attach` call fail for every path.
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "app" / "[id]").mkdir(parents=True)
    (tmp_path / "app" / "[id]" / "page.tsx").write_text("x\n")
    (tmp_path / "a,b.txt").write_text("x\n")
    (tmp_path / "notes.txt").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["attachable"] == ["notes.txt"]
    assert sorted(res["unattachable"]) == ["a,b.txt", "app/[id]/page.tsx"]
    assert res["unattachableTotal"] == 2
    assert res["foreignOwned"] == {}
    done = run(tmp_path, "update", tid, "--attach", ",".join(res["attachable"]))
    assert done.returncode == 0, done.stderr


def test_attachable_is_capped_with_a_real_total(tmp_path):
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    count = ts.DIRTY_PAYLOAD_LIMIT + 2
    for i in range(count):
        (tmp_path / f"n{i:03}.txt").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert len(res["attachable"]) == ts.DIRTY_PAYLOAD_LIMIT
    assert res["attachableTotal"] == count


def test_unattachable_is_capped_with_a_real_total(tmp_path):
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    count = ts.DIRTY_PAYLOAD_LIMIT + 2
    for i in range(count):
        (tmp_path / f"[n{i:03}].txt").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert len(res["unattachable"]) == ts.DIRTY_PAYLOAD_LIMIT
    assert res["unattachableTotal"] == count
    assert res["attachable"] == []


def test_foreign_inline_lease_still_wins_over_attached_dirt(tmp_path):
    # Kills a mutation that drops the copy note from rung (2).
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    other = make_task(tmp_path, "other")
    run(tmp_path, "lease", other, "acquire", "--holder", "h1",
        "--scope", "default-branch")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True and res["placement"] == "worktree"
    assert "copy them into the worktree" in res["reason"]


def test_worktree_lease_rung_also_carries_the_copy_note(tmp_path):
    # Kills a mutation that drops the copy note from rung (3).
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "a.pdf").write_text("x\n")
    run(tmp_path, "update", tid, "--attach", "public/a.pdf")
    other = make_task(tmp_path, "other")
    run(tmp_path, "lease", other, "acquire", "--holder", "h1", "--scope", "worktree")
    res = guard(tmp_path, "--task", tid)
    assert res["placement"] == "worktree"
    assert "copy them into the worktree" in res["reason"]


def test_overlap_stop_lists_only_unattached_files(tmp_path):
    # Kills a mutation that keeps returning the full `overlap` on rung (1).
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "mine.py").write_text("x\n")
    (tmp_path / "src" / "theirs.py").write_text("x\n")
    run(tmp_path, "update", tid, "--attach", "src/mine.py")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is False
    assert res["overlap"] == ["src/theirs.py"]
    assert res["owned"] == ["src/mine.py"]


def test_resuming_task_reports_ownership_and_caps_it(tmp_path):
    # Rung (0) carries the ownership split, capped like `dirty` with real totals.
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    names = [f"public/f{i:03}.pdf" for i in range(ts.DIRTY_PAYLOAD_LIMIT + 3)]
    (tmp_path / "public").mkdir()
    for name in names:
        (tmp_path / name).write_text("x\n")
    run(tmp_path, "update", tid, "--attach", ",".join(names))
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    res = guard(tmp_path, "--task", tid)
    assert res["resuming"] is True
    assert res["reasonCode"] == "resuming"
    assert res["ownedTotal"] == len(names)
    assert len(res["owned"]) == ts.DIRTY_PAYLOAD_LIMIT
    assert res["unowned"] == [] and res["unownedTotal"] == 0


def test_guard_without_task_keeps_legacy_block(tmp_path):
    tid = setup_scoped(tmp_path, "src")
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    res = guard(tmp_path)
    assert res["allowed"] is False
    assert "placement" not in res


def test_task_flag_is_rejected_for_multi_mode(tmp_path):
    # Multi is always worktree, so a placement question does not exist there.
    # Silently ignoring the flag would read as "answered", which it is not.
    tid = setup_scoped(tmp_path, "src")
    res = run(tmp_path, "execution-guard", "--mode", "multi", "--task", tid, "--json")
    assert res.returncode != 0
    assert "--mode single" in res.stderr


def test_placement_is_fail_closed_when_git_cannot_be_read(tmp_path):
    # `git_worktree_dirty` reads a broken probe as "clean" on purpose. Inheriting
    # that here would put the task on the default branch while we know nothing --
    # the one failure mode this guard exists to prevent.
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    task = {"id": tid, "fileScope": ["src"]}
    original = ts.dirty_code_paths
    try:
        ts.dirty_code_paths = lambda repo: None
        res = ts.resolve_execution_placement(pathlib.Path(tmp_path), task)
    finally:
        ts.dirty_code_paths = original
    assert res["allowed"] is False
    assert res["placement"] is None
    assert res["reasonCode"] == "tree-unreadable"


def _commit(repo, message):
    subprocess.run([
        "git", "-C", str(repo),
        "-c", "user.name=axon-test",
        "-c", "user.email=axon@test.local",
        "commit", "-q", "-m", message,
    ], check=True)


def test_placement_resumes_a_worktree_task_instead_of_flipping_it(tmp_path):
    # A task that already started is not an open placement question. `foreign`
    # drops this task's OWN live lease, so without a started-already rung the
    # ladder answers `default-branch` for a task whose work lives in
    # `.worktrees/`. The caller then obeys `never omit --scope` and
    # `lease acquire` rewrites `workspace.executionScope` -- a `mode switch
    # --to inline` with none of that command's guards (no diff copy, no
    # `apply --check`, no clean-tree check), orphaning the branch and worktree.
    tid = setup_scoped(tmp_path, "src")
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True
    assert res["placement"] == "worktree"
    assert res["resuming"] is True


def test_placement_resumes_an_inline_task_holding_its_own_dirty_files(tmp_path):
    # `default-branch` placement MEANS the whole task is an uncommitted diff in
    # the main checkout until ship. So on every resume its own files are dirty
    # and inside its own fileScope -- the overlap rung would block every second
    # `/execute` of the new default path. Worse, its reason says "commit or
    # stash them", and committing is exactly what trips
    # `default_branch_code_commit_detected`.
    tid = setup_scoped(tmp_path, "src")
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1",
        "--scope", "default-branch")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "work_in_progress.py").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is True
    assert res["placement"] == "default-branch"
    assert res["resuming"] is True


def test_placement_still_answers_for_a_task_that_has_not_started(tmp_path):
    # The resume rung keys off "this task already started". A freshly created
    # task has no persisted executionScope and no lease, so the ladder must
    # still run in full -- otherwise the rung would swallow every task.
    tid = setup_scoped(tmp_path, "src")
    res = guard(tmp_path, "--task", tid)
    assert res["resuming"] is False
    assert res["placement"] == "default-branch"


def test_dirty_code_paths_keeps_the_rename_source(tmp_path):
    # In `-z` porcelain a rename record carries the destination, and the SOURCE
    # follows in the next record. The source is genuinely dirty -- it vanished
    # from the working tree -- so dropping it hides a real conflict.
    ts = _task_state()
    setup_scoped(tmp_path, "src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "work_in_progress.py").write_text("x\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "src/work_in_progress.py"],
                   check=True)
    _commit(tmp_path, "seed")
    subprocess.run(["git", "-C", str(tmp_path), "mv",
                    "src/work_in_progress.py", "moved_out.py"], check=True)
    dirty = ts.dirty_code_paths(pathlib.Path(tmp_path))
    assert "moved_out.py" in dirty
    assert "src/work_in_progress.py" in dirty


def test_placement_stops_when_a_rename_empties_a_scoped_file(tmp_path):
    # End-to-end shape of the same bug: the file being renamed away lives INSIDE
    # the task's fileScope, so this is the "cannot degrade" rung -- a private
    # worktree branches off the committed SHA where that file still exists, and
    # the two flows then fight over it.
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "work_in_progress.py").write_text("x\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "src/work_in_progress.py"],
                   check=True)
    _commit(tmp_path, "seed")
    subprocess.run(["git", "-C", str(tmp_path), "mv",
                    "src/work_in_progress.py", "moved_out.py"], check=True)
    res = guard(tmp_path, "--task", tid)
    assert res["allowed"] is False
    assert "src/work_in_progress.py" in res["overlap"]


def test_placement_is_fail_closed_on_a_malformed_status_record(tmp_path):
    # `git_worktree_status` fails closed on a record whose third byte is not a
    # space. Parsing it anyway yields a garbage path that silently misses the
    # real overlap.
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    task = {"id": tid, "fileScope": ["src"]}

    class _Probe:
        returncode = 0
        stdout = "XXsrc/a.py\0"

    original = ts._git
    try:
        ts._git = lambda *a, **k: _Probe()
        res = ts.resolve_execution_placement(pathlib.Path(tmp_path), task)
    finally:
        ts._git = original
    assert res["allowed"] is False
    assert res["placement"] is None


def test_placement_is_fail_closed_when_git_is_missing(tmp_path):
    # `_git` raises FileNotFoundError when no trusted git resolves. An uncaught
    # traceback is not fail-closed; it is no answer at all.
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    task = {"id": tid, "fileScope": ["src"]}

    def _boom(*a, **k):
        raise FileNotFoundError("git")

    original = ts._git
    try:
        ts._git = _boom
        res = ts.resolve_execution_placement(pathlib.Path(tmp_path), task)
    finally:
        ts._git = original
    assert res["allowed"] is False
    assert res["placement"] is None


def test_placement_is_fail_closed_when_a_lease_file_is_unreadable(tmp_path):
    # `active_leases` quarantines a corrupt lease and returns nothing for it, so
    # the ladder would read "nobody holds anything" off a lock it could not open
    # -- while this function's own docstring promises fail-closed.
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    other = make_task(tmp_path, "other")
    run(tmp_path, "lease", other, "acquire", "--holder", "h1", "--scope", "worktree")
    directory = ts.lease_directory(pathlib.Path(tmp_path), create=False)
    target = next(p for p in directory.glob("*.json") if other in p.name)
    target.write_text("{not json", encoding="utf-8")
    task = {"id": tid, "fileScope": ["src"]}
    res = ts.resolve_execution_placement(pathlib.Path(tmp_path), task)
    assert res["allowed"] is False
    assert res["placement"] is None
    assert res["reasonCode"] == "lease-unreadable"


def test_task_flag_rejects_an_archived_task(tmp_path):
    # `read_only=True` accepts archived ids, so the guard would hand back a
    # placement for a task nobody can execute.
    tid = setup_scoped(tmp_path, "src")
    run(tmp_path, "cancel", tid, "--reason", "done with it")
    run(tmp_path, "archive", tid)
    res = run(tmp_path, "execution-guard", "--mode", "single", "--task", tid, "--json")
    assert res.returncode != 0


def test_dirty_list_is_capped_but_says_what_it_dropped(tmp_path):
    # `--untracked-files=all` on a repo with an un-ignored build dir can push
    # thousands of paths into the JSON payload. Capping is fine; capping
    # silently is not -- a truncated list reads as "that was everything".
    tid = setup_scoped(tmp_path, "src")
    noise = tmp_path / "build"
    noise.mkdir()
    for index in range(60):
        (noise / f"artifact-{index}.o").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["placement"] == "worktree"
    assert len(res["dirty"]) < 60
    assert res["dirtyTotal"] == 60


def test_resuming_reports_the_tree_it_actually_looked_at(tmp_path):
    # The resume rung short-circuits the ladder, but it must not ANSWER for a
    # tree it never inspected. Returning dirty=[]/overlap=[] is indistinguishable
    # from a genuinely clean tree, so a caller told to "show overlap" shows zero
    # while another flow's edit sits inside this task's fileScope -- and
    # `ship materialize-inline` later commits the whole working tree onto this
    # task's branch, carrying that edit off with it.
    tid = setup_scoped(tmp_path, "src")
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1",
        "--scope", "default-branch")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "foreign_edit.py").write_text("x\n")
    res = guard(tmp_path, "--task", tid)
    assert res["resuming"] is True
    assert res["allowed"] is True
    assert res["placement"] == "default-branch"
    assert "src/foreign_edit.py" in res["dirty"]
    assert "src/foreign_edit.py" in res["overlap"]
    assert res["dirtyTotal"] == 1


def test_resuming_still_lists_who_else_holds_a_lease(tmp_path):
    # Same root cause as the payload above: a resuming task reported
    # conflicting=[] even while another task held the default branch, so the
    # preview said nothing and `lease acquire` was the first thing to complain.
    tid = setup_scoped(tmp_path, "src")
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "worktree")
    other = make_task(tmp_path, "other")
    run(tmp_path, "lease", other, "acquire", "--holder", "h2",
        "--scope", "default-branch")
    res = guard(tmp_path, "--task", tid)
    assert res["resuming"] is True
    assert res["placement"] == "worktree"
    assert other in json.dumps(res["conflicting"])


def test_a_registered_worktree_counts_as_started(tmp_path):
    # C1's remaining shape: no lease and no persisted executionScope, but a real
    # registered worktree on the task's own branch. Answering `default-branch`
    # here is the same silent relocation, just reached from a different input.
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    (tmp_path / "README.md").write_text("base\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "README.md"], check=True)
    _commit(tmp_path, "base")
    # `infer_execution_scope` compares the task branch against the canonical
    # default branch, and `resolve_default_branch` returns None until one is
    # persisted -- so without this the third source can never fire.
    run(tmp_path, "default-branch", "set", "--branch",
        subprocess.run(["git", "-C", str(tmp_path), "rev-parse",
                        "--abbrev-ref", "HEAD"],
                       capture_output=True, text=True).stdout.strip())
    state_path = tmp_path / ".planning" / "state.json"
    data = json.loads(state_path.read_text(encoding="utf-8"))
    task = next(t for t in data["tasks"] if t["id"] == tid)
    branch = task["workspace"]["branch"]
    worktree = tmp_path / ".worktrees" / tid
    task["workspace"]["worktree"] = str(worktree)
    task["workspace"].pop("executionScope", None)
    state_path.write_text(json.dumps(data), encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "worktree", "add", "-q",
                    "-b", branch, str(worktree)], check=True)
    res = ts.resolve_execution_placement(
        pathlib.Path(tmp_path), ts.get_task(ts.load_state(pathlib.Path(tmp_path)), tid))
    assert res["placement"] == "worktree"
    assert res["resuming"] is True


def test_an_unreadable_lease_keeps_failing_closed_on_a_second_call(tmp_path):
    # Quarantining on the decision path renames the file out of the glob, so the
    # very next call reads the same situation as "nobody holds anything". The
    # natural human reaction to a fail-closed message is to run it again, and
    # running it again must not be what unlocks it.
    ts = _task_state()
    tid = setup_scoped(tmp_path, "src")
    other = make_task(tmp_path, "other")
    run(tmp_path, "lease", other, "acquire", "--holder", "h1", "--scope", "worktree")
    directory = ts.lease_directory(pathlib.Path(tmp_path), create=False)
    target = next(p for p in directory.glob("*.json") if other in p.name)
    target.write_text("{not json", encoding="utf-8")
    task = {"id": tid, "fileScope": ["src"]}
    first = ts.resolve_execution_placement(pathlib.Path(tmp_path), task)
    second = ts.resolve_execution_placement(pathlib.Path(tmp_path), task)
    assert first["allowed"] is False
    assert second["allowed"] is False, "re-running must not unlock an unreadable lease"


def test_default_branch_lease_holder_fails_closed_on_an_unreadable_lease(tmp_path):
    # This is THE single-inline chokepoint. `active_leases` stays lenient on
    # purpose (doctor/listing must not die on one bad file), so the fail-closed
    # duty lands here: an unopenable lock must never read as "free", or a second
    # task acquires the default branch inline alongside the first.
    ts = _task_state()
    setup_scoped(tmp_path, "src")
    other = make_task(tmp_path, "other")
    run(tmp_path, "lease", other, "acquire", "--holder", "h1",
        "--scope", "default-branch")
    directory = ts.lease_directory(pathlib.Path(tmp_path), create=False)
    target = next(p for p in directory.glob("*.json") if other in p.name)
    target.write_text("{not json", encoding="utf-8")
    raised = False
    try:
        ts.default_branch_lease_holder(pathlib.Path(tmp_path))
    except SystemExit:
        raised = True
    assert raised, "an unreadable lease must not read as 'nobody holds the default branch'"


# --- TASK-194 Step 7 (R11, R12): execution-guard --task reads links[] -----------

def _helpers():
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    import task_state_test_helpers as helpers
    return helpers


def _linked_pair(tmp_path, peer_link=None):
    """(repo_a, env_a, task_a, repo_b, peer_id); A carries a downstream link to B."""
    helpers = _helpers()
    a, b = helpers.make_temp_repos(str(tmp_path), 2)
    env_a = helpers.install_fake_github_identity(a)
    env_b = helpers.install_fake_github_identity(b)
    helpers.run_cli(b, "create", "--title", "filler", "--type", "feature",
                    "--preset", "full", env=env_b)
    peer = helpers.run_cli(b, "create", "--title", "up", "--type", "feature",
                           "--preset", "full", env=env_b).strip()
    mine = helpers.run_cli(a, "create", "--title", "down", "--type", "feature",
                           "--preset", "fast-track", env=env_a).strip()
    target = peer_link or f"{pathlib.Path(b).resolve()}|{peer}|downstream"
    helpers.run_cli(a, "update", mine, "--link-to", target, env=env_a)
    return a, env_a, mine, b, peer


def _complete(repo, task_id):
    ts = _task_state()
    state = ts.load_state(repo)
    task = ts.get_task(state, task_id)
    task["status"], task["step"], task["result"] = "completed", "done", "merged"
    ts.save_state(repo, state, state["revision"])


def test_guard_blocks_on_unfinished_downstream_peer(tmp_path):
    a, _, mine, _, peer = _linked_pair(tmp_path)
    res = guard(a, "--task", mine)
    assert res["allowed"] is False
    assert [b["taskId"] for b in res["crossRepoBlockers"]] == [peer]
    assert res["crossRepoBlockers"][0]["reasonCode"] == "peer-gate-unmet"
    assert res["reasonCode"] == "cross-repo-blocked"
    assert peer in res["reason"]
    assert res["warnings"] == []


def test_guard_blocks_completed_predicate_until_peer_done(tmp_path):
    """Explicit gates:completed→executing restores legacy completed-only block."""
    a, _, mine, b, peer = _linked_pair(tmp_path)
    ts = _task_state()
    state = ts.load_state(a)
    ts.get_task(state, mine)["links"][0]["gates"] = {"executing": "completed"}
    ts.save_state(a, state, state["revision"])
    # Peer at ready still blocks under completed predicate.
    state_b = ts.load_state(b)
    ts.get_task(state_b, peer)["step"] = "ready"
    ts.save_state(b, state_b, state_b["revision"])
    res = guard(a, "--task", mine)
    assert res["allowed"] is False
    assert res["crossRepoBlockers"][0]["reasonCode"] == "peer-not-completed"
    _complete(b, peer)
    res2 = guard(a, "--task", mine)
    assert res2["allowed"] is True
    assert res2["crossRepoBlockers"] == []


def test_guard_allows_completed_downstream_peer(tmp_path):
    a, _, mine, b, peer = _linked_pair(tmp_path)
    _complete(b, peer)
    res = guard(a, "--task", mine)
    assert res["allowed"] is True
    assert res["placement"] is not None
    assert res["crossRepoBlockers"] == []


def test_guard_warns_but_allows_missing_peer_repo(tmp_path):
    missing = tmp_path / "nowhere"
    a, _, mine, _, _ = _linked_pair(tmp_path, f"{missing}|TASK-9|downstream")
    res = guard(a, "--task", mine)
    assert res["allowed"] is True
    assert res["crossRepoBlockers"] == []
    assert len(res["warnings"]) == 1
    assert "peer-repo-missing" in res["warnings"][0]


def test_guard_blocks_malformed_link(tmp_path):
    a, _, mine, _, _ = _linked_pair(tmp_path)
    ts = _task_state()
    state = ts.load_state(a)
    ts.get_task(state, mine)["links"][0]["taskId"] = "task9"
    ts.save_state(a, state, state["revision"])
    res = guard(a, "--task", mine)
    assert res["allowed"] is False
    assert res["crossRepoBlockers"][0]["reasonCode"] == "link-malformed"


def test_guard_blocks_non_object_link_entry(tmp_path):
    a, _, mine, _, _ = _linked_pair(tmp_path)
    ts = _task_state()
    state = ts.load_state(a)
    ts.get_task(state, mine)["links"].append("garbage")
    ts.save_state(a, state, state["revision"])
    res = guard(a, "--task", mine)
    assert res["allowed"] is False
    assert "link-malformed" in [b["reasonCode"] for b in res["crossRepoBlockers"]]


def test_force_transition_still_blocked_by_downstream_link(tmp_path):
    """*[guard]* — xanh ngay trên revision gốc: --force không vượt link downstream."""
    helpers = _helpers()
    a, env_a, mine, b, _ = _linked_pair(tmp_path)
    for gate in ("scope", "beforeExecute"):
        helpers.run_cli(a, "approval", mine, "--gate", gate, "--decision",
                        "approved", "--by", "user", env=env_a)
    proc = run(a, "transition", mine, "--to", "executing", "--force")
    assert proc.returncode != 0, proc.stdout
    assert str(pathlib.Path(b).resolve()) in proc.stderr
    ts = _task_state()
    assert ts.get_task(ts.load_state(a), mine)["step"] == "ready"


def test_guard_of_context_a_does_not_touch_context_b(tmp_path):
    """R12: execution-guard của phiên A không đổi focus/lease của phiên B."""
    helpers = _helpers()
    ts = _task_state()
    a, env_a, mine, _, _ = _linked_pair(tmp_path)
    theirs = helpers.run_cli(a, "create", "--title", "b", "--type", "feature",
                             "--preset", "fast-track", env=env_a).strip()
    helpers.run_cli(a, "select", theirs, "--context", "ctx-b", env=env_a)
    helpers.run_cli(a, "lease", theirs, "acquire", "--holder", "ctx-b",
                    "--context", "ctx-b", env=env_a)
    before_lease = ts.active_lease(a, theirs)
    assert before_lease is not None
    helpers.run_cli(a, "select", mine, "--context", "ctx-a", env=env_a)
    guard(a, "--task", mine)
    assert ts.focus_contexts(ts.load_state(a)).get("ctx-b") == theirs
    assert ts.active_lease(a, theirs) == before_lease


def _corrupt_links(repo, task_id, mutate):
    ts = _task_state()
    state = ts.load_state(repo)
    mutate(ts.get_task(state, task_id)["links"])
    ts.save_state(repo, state, state["revision"])


BAD_LINKS = {
    "non-object": lambda links: links.append("garbage"),
    "missing-direction": lambda links: links[0].pop("direction"),
    "unknown-direction": lambda links: links[0].__setitem__("direction", "sideways"),
}


def test_malformed_links_block_transition_guard_and_preflight_alike(tmp_path):
    """Một nguồn sự thật: cross_repo_blockers -> transition, guard, preflight."""
    helpers = _helpers()
    for name, mutate in BAD_LINKS.items():
        case = tmp_path / name
        case.mkdir()
        a, env_a, mine, b, peer = _linked_pair(case)
        _complete(b, peer)  # the valid link alone would never block
        for gate in ("scope", "beforeExecute"):
            helpers.run_cli(a, "approval", mine, "--gate", gate, "--decision",
                            "approved", "--by", "user", env=env_a)
        helpers.run_cli(a, "lease", mine, "acquire", "--holder", "t", env=env_a)
        _corrupt_links(a, mine, mutate)
        for extra in ((), ("--force",)):
            proc = run(a, "transition", mine, "--to", "executing", *extra)
            assert proc.returncode != 0, (name, extra, proc.stdout)
            assert "link-malformed" in proc.stderr, (name, extra, proc.stderr)
        res = guard(a, "--task", mine)
        assert res["allowed"] is False, name
        assert [x["reasonCode"] for x in res["crossRepoBlockers"]] == ["link-malformed"], name
        pre = json.loads(run(a, "preflight", mine, "--include", "crossRepo").stdout)
        codes = [x["reasonCode"] for x in pre["crossRepo"]["blockers"] if x["blocking"]]
        assert codes == ["link-malformed"], name
        assert pre["crossRepo"]["changedFilesConsidered"] is False
