import json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from task_state_test_helpers import init_temp_repo
import skill_proposals

TS = Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"
SKILL = Path(".claude/skills/fix-cloud/SKILL.md")


def cli(repo, *args):
    return subprocess.run([sys.executable, str(TS), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def ship_like(repo, task, subject="fix(cloud): x", name="cloud.py", suffix=""):
    path = repo / "src" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(path.read_text() + task if path.exists() else task)
    git(repo, "add", f"src/{name}")
    git(repo, "commit", "-qm", f"{subject} ({task}){suffix}")


def candidates(repo):
    res = cli(repo, "skill-proposal", "check")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)["candidates"]


def fresh(tmp_path):
    repo = init_temp_repo(tmp_path, "r")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    res = cli(repo, "default-branch", "set", "--branch", git(repo, "branch", "--show-current"))
    assert res.returncode == 0, res.stderr
    return repo


def repeated(tmp_path, count=3):
    repo = fresh(tmp_path)
    for number in range(count):
        ship_like(repo, f"TASK-{number + 1}")
    return repo


def write_skill(repo):
    (repo / SKILL).parent.mkdir(parents=True)
    (repo / SKILL).write_text("x")


def accept(repo, *extra):
    return cli(repo, "skill-proposal", "accept", "--slug", "fix-cloud", "--host", "claude", *extra)


def test_three_similar_tasks_propose_and_two_do_not(tmp_path):
    repo = repeated(tmp_path, 2)
    assert candidates(repo) == []
    ship_like(repo, "TASK-3")
    found = candidates(repo)
    assert [c["slug"] for c in found] == ["fix-cloud"]
    assert found[0]["tasks"] == ["TASK-1", "TASK-2", "TASK-3"]


def test_task_ids_sort_numerically(tmp_path):
    repo = fresh(tmp_path)
    for task in ("TASK-9", "TASK-10", "TASK-11"):
        ship_like(repo, task)
    assert candidates(repo)[0]["tasks"] == ["TASK-9", "TASK-10", "TASK-11"]


def test_same_prefix_with_disjoint_files_does_not_propose(tmp_path):
    repo = fresh(tmp_path)
    for number in range(3):
        ship_like(repo, f"TASK-{number + 1}", name=f"file{number}.py")
    assert candidates(repo) == []
    for number in range(3, 6):
        ship_like(repo, f"TASK-{number + 1}")
    assert [c["slug"] for c in candidates(repo)] == ["fix-cloud"]


def test_release_chores_do_not_count_but_fixes_do(tmp_path):
    repo = fresh(tmp_path)
    for number in range(3):
        ship_like(repo, f"TASK-{number + 1}", "chore(release): bump")
    assert candidates(repo) == []
    for number in range(3):
        ship_like(repo, f"TASK-{number + 1}")
    assert candidates(repo)


def test_common_subject_shapes_are_read(tmp_path):
    repo = fresh(tmp_path)
    ship_like(repo, "TASK-1", "fix(Cloud): x", suffix=" (#12)")
    ship_like(repo, "TASK-2", "fix(cloud)!: x")
    ship_like(repo, "TASK-3")
    assert [c["slug"] for c in candidates(repo)] == ["fix-cloud"]


def test_dismissed_candidate_stays_silent_across_checkouts(tmp_path):
    repo = repeated(tmp_path)
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(linked))
    assert cli(linked, "skill-proposal", "dismiss", "--slug", "fix-cloud").returncode == 0
    assert candidates(repo) == []


def test_dismiss_refuses_unknown_slug(tmp_path):
    repo = repeated(tmp_path)
    assert cli(repo, "skill-proposal", "dismiss", "--slug", "typo").returncode != 0
    assert candidates(repo)


def test_corrupt_state_is_refused_not_overwritten(tmp_path):
    repo = repeated(tmp_path)
    state = repo / str(skill_proposals.STATE_FILE)
    state.parent.mkdir(exist_ok=True)
    state.write_text("{broken")
    assert cli(repo, "skill-proposal", "dismiss", "--slug", "fix-cloud").returncode != 0
    assert state.read_text() == "{broken"


def test_off_switch_silences(tmp_path):
    repo = repeated(tmp_path)
    assert candidates(repo)
    res = cli(repo, "policy", "rule", "add", "--id", "off", "--scope", "ship.skillProposal",
              "--op", "lock", "--value", "off")
    assert res.returncode == 0, res.stderr
    assert candidates(repo) == []


def test_accept_preview_writes_nothing(tmp_path):
    repo = repeated(tmp_path)
    before = git(repo, "status", "--short")
    res = accept(repo)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["action"] == "create"
    assert git(repo, "status", "--short") == before
    assert not (repo / ".claude").exists()


def test_existing_skill_on_default_branch_proposes_update_from_any_checkout(tmp_path):
    repo = repeated(tmp_path)
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(linked))
    write_skill(repo)
    git(repo, "add", str(SKILL))
    git(repo, "commit", "-qm", "add skill")
    assert candidates(linked)[0]["existingSkill"] == str(SKILL)
    assert json.loads(accept(linked).stdout)["action"] == "update"
    import task_state
    assert "update skill" in task_state.skill_proposal_field(repo)["skillProposal"]


def task_checkout(repo, tmp_path):
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-qb", "task-branch", str(linked))
    return linked


def test_apply_writes_to_the_task_checkout_only(tmp_path):
    repo = repeated(tmp_path)
    linked = task_checkout(repo, tmp_path)
    assert accept(linked, "--apply").returncode != 0
    write_skill(linked)
    preview = json.loads(accept(linked, "--apply").stdout)
    assert preview["pointerAdded"] is True and preview["targetRoot"] == str(linked.resolve())
    assert "`.claude/skills/fix-cloud/SKILL.md`" in (linked / "AGENTS.md").read_text()
    assert git(repo, "status", "--short") == ""


def test_default_branch_preview_routes_to_a_task_and_apply_refuses(tmp_path):
    repo = repeated(tmp_path)
    assert "create a task" in json.loads(accept(repo).stdout)["instructions"]
    write_skill(repo)
    res = accept(repo, "--apply")
    assert res.returncode != 0 and "default branch" in res.stderr
    assert not (repo / "AGENTS.md").exists() or "Project skill" not in (repo / "AGENTS.md").read_text()


def test_control_branch_and_detached_head_route_to_a_task_and_refuse(tmp_path):
    repo = repeated(tmp_path)
    detached = tmp_path / "detached"
    control = tmp_path / "control"
    git(repo, "worktree", "add", "-q", "--detach", str(detached))
    git(repo, "worktree", "add", "-qb", "tmt/control", str(control))
    for checkout in (detached, control):
        write_skill(checkout)
        assert "create a task" in json.loads(accept(checkout).stdout)["instructions"]
        res = accept(checkout, "--apply")
        assert res.returncode != 0 and "task branch" in res.stderr
        assert not (checkout / "AGENTS.md").exists()
    assert candidates(repo)


def test_apply_keeps_a_symlinked_guide(tmp_path):
    repo = repeated(tmp_path)
    linked = task_checkout(repo, tmp_path)
    write_skill(linked)
    (linked / "GUIDE.md").write_text("# guide\n")
    (linked / "AGENTS.md").symlink_to("GUIDE.md")
    assert accept(linked, "--apply").returncode == 0
    assert (linked / "AGENTS.md").is_symlink()
    assert "Project skill" in (linked / "GUIDE.md").read_text()
    assert not (linked / "GUIDE.md.tmp").exists()


def test_apply_refuses_a_dangling_or_external_guide_link(tmp_path):
    repo = repeated(tmp_path)
    linked = task_checkout(repo, tmp_path)
    write_skill(linked)
    outside = tmp_path / "outside.md"
    outside.write_text("# outside\n")
    for target in (linked / "nope" / "GUIDE.md", outside):
        (linked / "AGENTS.md").symlink_to(target)
        res = accept(linked, "--apply")
        assert res.returncode != 0 and "AGENTS.md" in res.stderr
        assert "Traceback" not in res.stderr
        (linked / "AGENTS.md").unlink()
    assert outside.read_text() == "# outside\n"
    assert candidates(repo)


def test_corrupt_state_stops_apply_before_agents_md_changes(tmp_path):
    repo = repeated(tmp_path)
    linked = task_checkout(repo, tmp_path)
    write_skill(linked)
    state = repo / str(skill_proposals.STATE_FILE)
    state.parent.mkdir(exist_ok=True)
    state.write_text("{broken")
    assert accept(linked, "--apply").returncode != 0
    assert not (linked / "AGENTS.md").exists() or "Project skill" not in (linked / "AGENTS.md").read_text()


def test_malformed_accepted_entries_do_not_crash_check(tmp_path):
    repo = repeated(tmp_path)
    state = repo / str(skill_proposals.STATE_FILE)
    state.parent.mkdir(exist_ok=True)
    state.write_text(json.dumps({"accepted": {"fix-cloud": [{"a": 1}]}}))
    assert candidates(repo)


def test_dedicated_control_worktree_can_finish_accept(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    control = tmp_path / "ctl"
    git(repo, "worktree", "add", "-qb", "tmt/control", str(control))
    res = cli(control, "init", "--base-branch", "main")
    assert res.returncode == 0, res.stderr
    res = cli(control, "default-branch", "set", "--branch", "main")
    assert res.returncode == 0, res.stderr
    for number in range(3):
        ship_like(repo, f"TASK-{number + 1}")
    linked = task_checkout(repo, tmp_path)
    write_skill(linked)
    res = accept(linked, "--apply")
    assert res.returncode == 0, res.stderr
    assert candidates(repo) == []


def test_accepted_candidate_stays_silent_until_a_new_task(tmp_path):
    repo = repeated(tmp_path)
    linked = task_checkout(repo, tmp_path)
    write_skill(linked)
    assert accept(linked, "--apply").returncode == 0
    assert candidates(repo) == []
    ship_like(repo, "TASK-4")
    assert candidates(repo)[0]["tasks"][-1] == "TASK-4"


def test_ship_line_is_bounded_and_names_both_answers(tmp_path):
    import task_state
    repo = fresh(tmp_path)
    for number in range(20):
        ship_like(repo, f"TASK-{number + 1}")
    line = task_state.skill_proposal_field(repo)["skillProposal"]
    assert "fix(cloud)" in line and "TASK-20 +17" in line
    assert "accept --slug fix-cloud" in line and "dismiss --slug fix-cloud" in line
    assert line.startswith("Ask the user") and len(line) < 190


def test_accept_requires_host_and_unsupported_host_reports_honestly(tmp_path):
    repo = repeated(tmp_path)
    assert cli(repo, "skill-proposal", "accept", "--slug", "fix-cloud").returncode != 0
    res = cli(repo, "skill-proposal", "accept", "--slug", "fix-cloud", "--host", "gemini")
    preview = json.loads(res.stdout)
    assert preview["slug"] == "fix-cloud" and preview["supported"] is False
    assert "gemini" in preview["reason"]
