import json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from task_state_test_helpers import init_temp_repo

TS = Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def cli(repo, *args):
    return subprocess.run([sys.executable, str(TS), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=True, check=True).stdout.strip()


def check(repo, *extra):
    res = cli(repo, "codebase-map", "check", *extra, "--json")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def with_map(repo):
    d = repo / ".planning" / "codebase"; d.mkdir(parents=True, exist_ok=True)
    (d / "STACK.md").write_text("# stack\n")


def commit(repo, rel, text="x"):
    p = repo / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)
    git(repo, "add", rel); git(repo, "commit", "-qm", f"add {rel}")
    return git(repo, "rev-parse", "HEAD")


def test_missing_map_requests_all_areas(tmp_path):
    repo = init_temp_repo(tmp_path, "r")
    out = check(repo)
    assert out["reason"] == "missing" and out["exists"] is False
    assert out["areas"] == ["tech", "arch", "quality", "concerns"]


def test_empty_codebase_dir_counts_as_missing(tmp_path):
    repo = init_temp_repo(tmp_path, "r")  # helper already creates an EMPTY .planning/codebase/
    assert (repo / ".planning" / "codebase").is_dir()
    assert check(repo)["reason"] == "missing"


def test_present_map_without_range_is_none(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    out = check(repo)
    assert out["reason"] == "none" and out["areas"] == []


def test_range_plain_edit_triggers_nothing(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    base = commit(repo, "src/a.py", "1"); head = commit(repo, "src/a.py", "2")
    out = check(repo, "--range", f"{base}..{head}")
    assert out["areas"] == [] and out["reason"] == "none"


def test_range_new_dir_and_manifest(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    base = commit(repo, "src/a.py")
    commit(repo, "src/billing/b.py"); head = commit(repo, "pyproject.toml")
    out = check(repo, "--range", f"{base}..{head}")
    assert out["reason"] == "structural" and out["areas"] == ["tech", "arch"]
    assert "src/billing" in out["newDirs"]


def test_bad_revision_fails_closed(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    res = cli(repo, "codebase-map", "check", "--range", "nope..HEAD", "--json")
    assert res.returncode == 2 and "nope" in res.stderr


def make_task(repo):
    # Probed: prints just the id (`TASK-1`), rc 0; stderr may warn about the missing origin remote.
    created = cli(repo, "create", "--title", "demo task", "--owner", "tester")
    assert created.returncode == 0, created.stderr
    return created.stdout.strip()


def seed_task(repo, task_id, **fields):
    path = repo / ".planning" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    task = next(t for t in state["tasks"] if t["id"] == task_id)
    task.update(fields)
    path.write_text(json.dumps(state), encoding="utf-8")


def rec(base, head):
    return {"authorizedBaseSha": base, "finalTaskHeadSha": head}


def test_task_without_ship_marker_fails_closed(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    res = cli(repo, "codebase-map", "check", "--task", make_task(repo), "--json")
    assert res.returncode == 2 and "no ship range" in res.stderr


def test_task_l2_local_merge_proof_resolves_range(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    task_id = make_task(repo)
    base = commit(repo, "src/a.py"); head = commit(repo, "src/billing/b.py")
    seed_task(repo, task_id, localMergeProof=rec(base, head))
    out = check(repo, "--task", task_id)
    assert out["range"] == f"{base}..{head}"
    assert out["reason"] == "structural" and out["areas"] == ["arch"]


def test_task_l3_marker_wins_over_l2_proof(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    task_id = make_task(repo)
    base = commit(repo, "src/a.py", "1"); edit = commit(repo, "src/a.py", "2")
    moved = commit(repo, "pkg/new/m.py")
    # Marker range is a plain edit; proof range adds a dir. Swapped precedence flips the answer.
    seed_task(repo, task_id, shipGate=rec(base, edit), localMergeProof=rec(edit, moved))
    out = check(repo, "--task", task_id)
    assert out["range"] == f"{base}..{edit}" and out["areas"] == []


def test_task_with_missing_map_bootstraps_instead_of_failing(tmp_path):
    repo = init_temp_repo(tmp_path, "r")  # empty codebase dir, task has no ship range
    out = check(repo, "--task", make_task(repo))
    assert out["reason"] == "missing" and out["areas"] == ["tech", "arch", "quality", "concerns"]


def test_range_and_task_together_fail_closed(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    res = cli(repo, "codebase-map", "check", "--range", "HEAD..HEAD", "--task", "TASK-1", "--json")
    assert res.returncode == 2 and "not both" in res.stderr


def test_malformed_range_fails_closed(tmp_path):
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    for bad in ("HEAD", "HEAD.."):
        res = cli(repo, "codebase-map", "check", "--range", bad, "--json")
        assert res.returncode == 2 and "<base>..<head>" in res.stderr, bad


def chain(pre, gen):
    return [{"preShipHeadSha": pre, "generatedHeadSha": gen}]


def ship_fixture(tmp_path):
    # Every later file lives in an existing directory, so `arch` stays silent.
    repo = init_temp_repo(tmp_path, "r"); with_map(repo)
    task_id = make_task(repo)
    commit(repo, "src/a.py", "1")
    base = commit(repo, "plugin.json", '{"version":"1.0.0"}')
    return repo, task_id, base


def test_task_ship_bump_commit_does_not_flag_tech(tmp_path):
    repo, task_id, base = ship_fixture(tmp_path)
    pre = commit(repo, "src/a.py", "2")
    gen = commit(repo, "plugin.json", '{"version":"1.0.1"}')
    seed_task(repo, task_id, shipGate=rec(base, gen), shipGeneratedCommits=chain(pre, gen))
    out = check(repo, "--task", task_id)
    assert out["areas"] == [] and out["reason"] == "none" and out["manifests"] == []
    assert out["generatedOnly"] == ["plugin.json"]


def test_task_authored_manifest_still_flags_tech_despite_bump(tmp_path):
    # Exclusion is per commit, not per path: an authored manifest edit still counts.
    repo, task_id, base = ship_fixture(tmp_path)
    pre = commit(repo, "plugin.json", '{"version":"1.0.0","deps":1}')
    gen = commit(repo, "plugin.json", '{"version":"1.0.1","deps":1}')
    seed_task(repo, task_id, shipGate=rec(base, gen), shipGeneratedCommits=chain(pre, gen))
    out = check(repo, "--task", task_id)
    assert out["areas"] == ["tech"] and out["manifests"] == ["plugin.json"]
    assert out["generatedOnly"] == []


def test_task_without_ship_chain_classifies_as_today(tmp_path):
    repo, task_id, base = ship_fixture(tmp_path)
    head = commit(repo, "plugin.json", "v2")
    seed_task(repo, task_id, shipGate=rec(base, head))
    out = check(repo, "--task", task_id)
    assert out["areas"] == ["tech"] and out["manifests"] == ["plugin.json"]
    assert out["generatedOnly"] == []
