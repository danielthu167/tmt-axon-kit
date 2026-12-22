import contextlib
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile


# Hermetic git for the whole suite: the runner's global/system config (gpgsign, hooks,
# file-protocol policy) must not change test outcomes. Neutralize it and pin an identity
# so raw fixture git calls behave identically on every machine.
os.environ.setdefault("GIT_CONFIG_GLOBAL", os.devnull)
os.environ.setdefault("GIT_CONFIG_SYSTEM", os.devnull)
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_SYSTEM"] = os.devnull
os.environ.setdefault("GIT_AUTHOR_NAME", "axon-test")
os.environ.setdefault("GIT_AUTHOR_EMAIL", "axon@test.local")
os.environ.setdefault("GIT_COMMITTER_NAME", "axon-test")
os.environ.setdefault("GIT_COMMITTER_EMAIL", "axon@test.local")
# Isolate the global profile so a developer's real ~/.axon/profile.json never leaks a
# nickname (which would inject an `actor`/default `owner`) into these tests.
_AXON_HOME = tempfile.mkdtemp(prefix="axon-home-")
os.environ["AXON_KIT_HOME"] = _AXON_HOME

SCRIPT = pathlib.Path(__file__).parents[1] / "scripts" / "task_state.py"
spec = importlib.util.spec_from_file_location("task_state", SCRIPT)
task_state = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(task_state)
REAL_BUILD_TASK_BRANCH = task_state.build_task_branch
REAL_RESOLVE_AUTHENTICATED_GIT_ACCOUNT = task_state.resolve_authenticated_git_account

# Most lifecycle tests exercise state transitions, not external provider authentication.
# Keep them hermetic; dedicated git-identity tests cover the real resolver and creation
# boundary explicitly.
task_state.resolve_authenticated_git_account = lambda _repo: "axon-test"
# Stub phải mang đúng chữ ký hàm thật, kể cả `slug`: một stub nuốt mất tham số
# sẽ để test xanh trong khi đường thật đã gãy.
task_state.build_task_branch = (
    lambda _repo, account, task_id, title, task_type=None, slug=None:
    task_state.render_branch_template(
        task_state.DEFAULT_BRANCH_TEMPLATE,
        {"account": account, "tool": "axon", "type": task_type or "task",
         "id": task_id,
         "slug": (task_state.normalize_explicit_slug(slug) if slug is not None
                  else task_state.slugify(title))}))


def install_fake_github_identity(repo):
    """Configure a hermetic cached provider identity for CLI subprocess tests."""
    subprocess.run(
        ["git", "-C", str(repo), "remote", "add", "origin",
         "https://github.com/acme/project.git"],
        check=True)
    task_state.save_git_config(pathlib.Path(repo), {
        "provider": "github",
        "host": "github.com",
        "cli": "gh",
        "remoteName": "origin",
        "account": "axon-test",
    })
    return dict(os.environ)


def configure_task_worktree(repo, task_id):
    """Create and persist the dedicated worktree required by tracked evidence."""
    def git(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True, text=True)
    git("config", "user.email", "t@t.co")
    git("config", "user.name", "t")
    if subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", "HEAD"],
                      capture_output=True).returncode != 0:
        (repo / "base.txt").write_text("base")
        git("add", "base.txt"); git("commit", "-q", "-m", "base")
    branch = subprocess.run(["git", "-C", str(repo), "branch", "--show-current"],
                            capture_output=True, text=True).stdout.strip() or "main"
    task_state.persist_default_branch(repo, branch)
    state = json.loads((repo / ".planning/state.json").read_text())
    task = next(t for t in state["tasks"] if t["id"] == task_id)
    task_branch = task["workspace"]["branch"]
    if task_branch == branch:
        task_branch = f"task/{task_id}-test"
    if subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", task_branch],
                      capture_output=True).returncode != 0:
        git("branch", task_branch)
    worktree = task["workspace"].get("worktree")
    if not isinstance(worktree, str) or not worktree or worktree == ".":
        worktree = f".worktrees/{task_id}"
    wt_path = (repo / worktree).resolve()
    registered = {
        pathlib.Path(entry["path"]).resolve()
        for entry in task_state.git_worktree_entries(pathlib.Path(repo))
    }
    if wt_path not in registered:
        wt_path.parent.mkdir(parents=True, exist_ok=True)
        git("worktree", "add", "-q", str(wt_path), task_branch)
    with task_state.planning_mutation(repo, "scope") as ctx:
        st = task_state.load_state(repo)
        ctx.task_id = task_id
        workspace = task_state.get_task(st, task_id).setdefault("workspace", {})
        workspace["branch"] = task_branch
        workspace["executionScope"] = "worktree"
        workspace["worktree"] = worktree
        task_state.save_state(repo, st, st["revision"])
    return wt_path


def run_cli(repo, *args, env=None):
    """Invoke the task_state CLI as a subprocess against `repo` and return stdout.

    Mirrors the pattern in test_session_brief.py's SessionBriefTest.run_cli, lifted
    to a standalone helper so any test module can drive the real argv/argparse path
    (as opposed to calling cmd_* functions directly with a hand-built Namespace).
    """
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(repo), *args],
        capture_output=True, text=True, env=env or dict(os.environ),
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def init_temp_repo(base_dir, name):
    """Create + initialize one hermetic repo under `base_dir/name`, return its path.

    Sets up a real git repo (identity, initial commit on main) then runs the axon
    `init` CLI verb, matching the setUp pattern used across test_task_state_misc.py.
    """
    repo = pathlib.Path(base_dir) / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.co"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b", "main"], check=True)
    (repo / "base.txt").write_text("base")
    subprocess.run(["git", "-C", str(repo), "add", "base.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    run_cli(repo, "init")
    return repo


def make_temp_repos(base_dir, count):
    """Create `count` hermetic initialized repos under `base_dir`, return their paths."""
    return [init_temp_repo(base_dir, f"repo{i}") for i in range(count)]


def advance_to_review(repo, task_id, preset="full"):
    """Walk a freshly `create`d task from `draft` to `step=review` inline on the
    current default branch (mirrors `ShipGateTest.drive_to_ship` in
    test_task_state_misc.py, generalized for an arbitrary repo/task so cross-repo
    fixtures can drive both sides of a link to review independently)."""
    repo = pathlib.Path(repo)

    def ns(**values):
        return task_state.argparse.Namespace(
            repo=str(repo), task_id=task_id, **values)

    def approve(*gates):
        for gate in gates:
            with contextlib.redirect_stdout(io.StringIO()):
                task_state.cmd_approval(
                    ns(gate=gate, decision="approved", by="test", note=None))

    def transition(step, force=False):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_transition(
                ns(to=step, status=None, result=None, force=force))

    with task_state.planning_mutation(repo, "test") as ctx:
        state = task_state.load_state(repo)
        ctx.task_id = task_id
        task_state.get_task(state, task_id)["workspace"] = {
            "branch": "main",
            "worktree": ".",
        }
        task_state.save_state(repo, state, state["revision"])

    task_dir = repo / ".planning" / "tasks" / task_id
    approve("scope")
    transition("discuss")
    (task_dir / "spec.md").write_text("# Spec\n")
    approve("design", "spec")
    transition("plan")
    (task_dir / "plan.md").write_text("# Plan\n")
    if preset == "full":
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_plan_review(
                ns(action="record", status="PASS", by="test", findings=0, note=None))
    approve("plan")
    transition("ready")
    approve("beforeExecute")
    with contextlib.redirect_stdout(io.StringIO()):
        task_state.cmd_lease(
            ns(action="acquire", holder="s", host="h", ttl=300, force=False))
    transition("executing")
    transition("review")


def make_shippable(repo, task_id):
    """Give a task real, fresh review+verify evidence and user readiness."""
    configure_task_worktree(repo, task_id)
    for kind in ("review", "verify"):
        with contextlib.redirect_stdout(io.StringIO()):
            task_state.cmd_evidence(task_state.argparse.Namespace(
                repo=str(repo), task_id=task_id, action="record", kind=kind,
                status="PASS", checks=None, pre=None, generated=None))
    with contextlib.redirect_stdout(io.StringIO()):
        task_state.cmd_approval(task_state.argparse.Namespace(
            repo=str(repo), task_id=task_id, gate="userReadiness",
            decision="approved", by="test", note=None))


BLOCK_EFFECT = """import json, sys
print(json.dumps({"status": "block", "message": "blocked by test rule"}))
"""

BUMP_EFFECT = """import json, sys
from pathlib import Path
payload = json.loads(sys.stdin.read() or "{}")
seg = (payload.get("decision") or {}).get("segment")
if seg is None:
    print(json.dumps({"status": "warn", "message": "choose segment",
                      "proposedSegment": "minor"}))
else:
    Path(payload["repoRoot"], "BUMPED.txt").write_text(f"bumped {seg}\\n")
    print(json.dumps({"status": "ok", "message": f"bumped {seg}",
                      "appliedChanges": ["BUMPED.txt"]}))
"""

NOOP_BUMP_EFFECT = """import json, sys
payload = json.loads(sys.stdin.read() or "{}")
seg = (payload.get("decision") or {}).get("segment")
if seg is None:
    print(json.dumps({"status": "warn", "message": "choose segment",
                      "proposedSegment": "minor"}))
else:
    print(json.dumps({"status": "ok", "message": f"pretended {seg}",
                      "appliedChanges": ["nothing changed"]}))
"""
