import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def install_cached_github_identity(repo):
    """Configure a hermetic remote and cached provider identity."""
    remote_repo = repo.parent / f"{repo.name}-origin.git"
    subprocess.run(
        ["git", "init", "--bare", "-q", str(remote_repo)],
        check=True)
    subprocess.run(
        ["git", "-C", str(repo), "remote", "add", "origin",
         str(remote_repo)],
        check=True)
    branch = subprocess.run(
        ["git", "-C", str(repo), "branch", "--show-current"],
        check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(
        ["git", "-C", str(repo), "push", "-q", "-u", "origin",
         f"HEAD:refs/heads/{branch}"],
        check=True)
    configured = run(
        repo, "config", "git", "set",
        "--provider", "github",
        "--host", "github.com",
        "--cli", "gh",
        "--remote-name", "origin",
        "--account", "axon-test")
    assert configured.returncode == 0, configured.stdout + configured.stderr


def run(repo, *args, env=None):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True, env=env)


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], check=check,
                          capture_output=True, text=True)


def read_task(repo, task_id):
    data = json.loads((repo / ".planning/state.json").read_text(encoding="utf-8"))
    return next(task for task in data["tasks"] if task["id"] == task_id)


def bootstrap_inline_task(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "README.md").write_text("hi\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    branch = git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    run(tmp_path, "init")
    install_cached_github_identity(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", branch)
    # Materialize commits only fileScope ∪ attachedPaths and refuses an empty
    # scope (TASK-476); `**` keeps every path these tests write in scope.
    tid = run(tmp_path, "create", "--title", "inline fix", "--file-scope", "**",
             "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    for kind in ("review", "verify"):
        res = run(tmp_path, "evidence", tid, "record", "--kind", kind, "--status", "PASS")
        assert res.returncode == 0, res.stderr
    run(tmp_path, "transition", tid, "--to", "ready", "--force")
    run(tmp_path, "transition", tid, "--to", "executing", "--force")
    run(tmp_path, "transition", tid, "--to", "review", "--force")
    readiness = run(tmp_path, "approval", tid, "--gate", "userReadiness",
                    "--decision", "approved", "--by", "user")
    assert readiness.returncode == 0, readiness.stdout + readiness.stderr
    run(tmp_path, "transition", tid, "--to", "ship", "--force")
    return tid


def assert_inline_ship_materializes_primary_then_create_mr_succeeds(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    task = read_task(tmp_path, tid)
    branch = task["workspace"]["branch"]
    target_branch = git(
        tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    authorized_base = git(
        tmp_path, "rev-parse", f"origin/{target_branch}").stdout.strip()

    materialize = run(tmp_path, "ship", "materialize-inline", tid, "--json")
    assert materialize.returncode == 0, materialize.stdout + materialize.stderr
    # Live primary window: HEAD on task branch, no worktree.
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert not git(tmp_path, "status", "--porcelain").stdout.strip()
    worktree_root = tmp_path / ".worktrees" / tid
    assert not worktree_root.exists()
    assert read_task(tmp_path, tid)["workspace"]["executionScope"] == "primary"

    proposal = run(
        tmp_path, "policy", "propose",
        "--when", "ship.step.before:create-mr",
        "--task-id", tid,
        "--ship-choice", "create-mr",
        "--ship-level", "L3",
        "--authorized-base-sha", authorized_base,
        "--remote", "origin",
        "--target-branch", target_branch,
        "--json")
    assert proposal.returncode == 0, proposal.stdout + proposal.stderr
    fingerprint = json.loads(proposal.stdout)["proposalFingerprint"]
    create_mr = run(
        tmp_path, "ship", "create-mr", tid,
        "--authorized-base-sha", authorized_base,
        "--remote", "origin",
        "--target-branch", target_branch,
        "--proposal-fingerprint", fingerprint,
        "--json")
    assert create_mr.returncode == 0, create_mr.stdout + create_mr.stderr
    payload = json.loads(create_mr.stdout.strip())
    assert payload["status"] == "ok"

    # After create-MR with no pending bump: HEAD back on default branch.
    assert git(tmp_path, "rev-parse",
               "--abbrev-ref", "HEAD").stdout.strip() == target_branch
    assert not worktree_root.exists()
    # Issue B: default-branch porcelain must not retain untracked copies of
    # paths that lived in the materialize commit (blocks later pr-merged sync).
    assert not git(tmp_path, "status", "--porcelain").stdout.strip(), (
        "default branch must be clean of materialized leftovers after "
        "create-mr return-to-default")

    task_after = read_task(tmp_path, tid)
    assert task_after["shipGate"]["event"] == "ship.step.before:create-mr"
    assert task_after["workspace"]["executionScope"] == "primary"
    assert "worktree" not in task_after["workspace"]
    assert task_after["approvals"]["userReadiness"]["headSha"] == task_after["shipGate"]["verifyHeadSha"]
    assert task_after["approvals"]["userReadiness"]["executionScope"] == "primary"

    # Post-shipGate primary inspect must still validate with HEAD on default.
    validate = run(tmp_path, "worktree", "validate", tid, "--json")
    assert validate.returncode == 0, validate.stdout + validate.stderr
    assert json.loads(validate.stdout)["valid"] is True

    status = json.loads(run(tmp_path, "evidence", tid, "status").stdout)
    assert status["fresh"] is True

    keep = run(tmp_path, "ship", tid, "--outcome", "keep", "--json")
    assert keep.returncode == 0, keep.stdout + keep.stderr


def assert_create_mr_needs_confirmation_keeps_head_on_task_branch(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    target_branch = git(
        tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    authorized_base = git(
        tmp_path, "rev-parse", f"origin/{target_branch}").stdout.strip()

    assert run(tmp_path, "ship", "materialize-inline", tid, "--json").returncode == 0
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch

    # Missing proposal fingerprint → exit 4 needs-confirmation; stay on task branch.
    create_mr = run(
        tmp_path, "ship", "create-mr", tid,
        "--authorized-base-sha", authorized_base,
        "--remote", "origin",
        "--target-branch", target_branch,
        "--json")
    assert create_mr.returncode == 4, create_mr.stdout + create_mr.stderr
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch


def assert_create_mr_hard_fail_returns_head_to_default(tmp_path):
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    target_branch = git(
        tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    assert run(tmp_path, "ship", "materialize-inline", tid, "--json").returncode == 0
    tip_before_mr = git(tmp_path, "rev-parse", branch).stdout.strip()
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch

    # Open ship-l3-debt blocks create-mr hard (exit 2) after workspace validation
    # → restore HEAD to default while preserving the task tip.
    debt_path = tmp_path / ".planning" / "ship-l3-debt.json"
    debt_path.write_text(json.dumps({
        "schemaVersion": 1,
        "entries": [{
            "id": "SHIPL3-1",
            "taskId": "TASK-OTHER",
            "reason": "prior unpaid debt",
            "results": None,
            "attempts": 1,
            "createdAt": "2020-01-01T00:00:00Z",
            "lastAttemptAt": "2020-01-01T00:00:00Z",
        }],
    }, indent=2) + "\n", encoding="utf-8")

    authorized_base = git(
        tmp_path, "rev-parse", f"origin/{target_branch}").stdout.strip()
    proposal = run(
        tmp_path, "policy", "propose",
        "--when", "ship.step.before:create-mr",
        "--task-id", tid,
        "--ship-choice", "create-mr",
        "--ship-level", "L3",
        "--authorized-base-sha", authorized_base,
        "--remote", "origin",
        "--target-branch", target_branch,
        "--json")
    assert proposal.returncode == 0, proposal.stdout + proposal.stderr
    fingerprint = json.loads(proposal.stdout)["proposalFingerprint"]
    create_mr = run(
        tmp_path, "ship", "create-mr", tid,
        "--authorized-base-sha", authorized_base,
        "--remote", "origin",
        "--target-branch", target_branch,
        "--proposal-fingerprint", fingerprint,
        "--json")
    assert create_mr.returncode == 2, create_mr.stdout + create_mr.stderr
    assert "ship-l3-debt-open" in (create_mr.stdout + create_mr.stderr)
    assert git(tmp_path, "rev-parse",
               "--abbrev-ref", "HEAD").stdout.strip() == target_branch
    assert git(tmp_path, "rev-parse", branch).stdout.strip() == tip_before_mr
    assert not (tmp_path / ".worktrees" / tid).exists()


def assert_dirty_hard_fail_restore_keeps_head_on_task_branch(tmp_path):
    """Dirty primary hard-fail must NOT symbolic-ref onto defaultBranch.

    Uncommitted effect dirt on the primary checkout must stay under the task
    branch HEAD (same posture as exit 4) — never claim default while dirty.
    """
    import importlib.util
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    target_branch = git(
        tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    assert run(tmp_path, "ship", "materialize-inline", tid, "--json").returncode == 0
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    tip = git(tmp_path, "rev-parse", branch).stdout.strip()

    (tmp_path / "effect-dirt.txt").write_text("uncommitted effect\n")

    spec = importlib.util.spec_from_file_location("task_state_restore", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import contextlib, io
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        module._restore_primary_head_on_hard_failure(
            tmp_path, target_branch, branch, was_on_task_branch=True)
    # TASK-539: the hint keeps the agent on the task branch for the retry.
    assert f"stay on {branch}" in err.getvalue()
    assert f"`git checkout {target_branch}`" not in err.getvalue()

    assert git(tmp_path, "rev-parse",
               "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert git(tmp_path, "rev-parse", branch).stdout.strip() == tip
    assert (tmp_path / "effect-dirt.txt").is_file()


def assert_policy_propose_survives_inline_task_without_worktree(tmp_path):
    """The engine tolerates a host that calls propose out of order.

    `commands/ship.md` now materializes in step 2 and asks for the proposal in step 3, so
    a compliant host never reaches propose with an unmaterialized inline task. A host that gets
    the order wrong still must not crash: it has to degrade to a plain fingerprint mismatch.
    Regression for the TypeError raised by dereferencing a None worktree; `cmd_ship_create_mr` has
    carried the same main-checkout fallback since TASK-96."""
    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    target_branch = git(
        tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    authorized_base = git(
        tmp_path, "rev-parse", f"origin/{target_branch}").stdout.strip()

    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "default-branch"
    assert not (tmp_path / ".worktrees" / tid).exists()

    proposal = run(
        tmp_path, "policy", "propose",
        "--when", "ship.step.before:create-mr",
        "--task-id", tid,
        "--ship-choice", "create-mr",
        "--ship-level", "L3",
        "--authorized-base-sha", authorized_base,
        "--remote", "origin",
        "--target-branch", target_branch,
        "--json")
    assert "TypeError" not in proposal.stderr, proposal.stderr
    assert proposal.returncode == 0, proposal.stdout + proposal.stderr
    payload = json.loads(proposal.stdout)
    assert payload["proposalFingerprint"]
    assert payload["authorizationEnvelope"]["taskId"] == tid


def assert_worktree_from_start_still_uses_worktree_path(tmp_path):
    """Worktree-from-start tasks never go through materialize-inline; mode-switch
    / worktree execute still create `.worktrees/`."""
    git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text(".worktrees/\n")
    (tmp_path / "README.md").write_text("hi\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    default_branch = git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    run(tmp_path, "init")
    install_cached_github_identity(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", default_branch)
    tid = run(tmp_path, "create", "--title", "wt task",
             "--preset", "fast-track").stdout.strip().splitlines()[-1]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1", "--scope", "default-branch")
    (tmp_path / "feature.py").write_text("print('x')\n")
    switched = run(tmp_path, "mode", "switch", tid, "--to", "worktree")
    assert switched.returncode == 0, switched.stdout + switched.stderr
    task = read_task(tmp_path, tid)
    assert task["workspace"]["executionScope"] == "worktree"
    wt = tmp_path / ".worktrees" / tid
    assert wt.is_dir()
    assert git(tmp_path, "rev-parse",
               "--abbrev-ref", "HEAD").stdout.strip() == default_branch


def load_helpers():
    import importlib.util

    helpers_path = pathlib.Path(__file__).resolve().parent / "task_state_test_helpers.py"
    helpers_spec = importlib.util.spec_from_file_location(
        "task_state_test_helpers_primary_bump", helpers_path)
    helpers = importlib.util.module_from_spec(helpers_spec)
    helpers_spec.loader.exec_module(helpers)
    return helpers


LINK_BUMP_EFFECT = """import json, os, sys
payload = json.loads(sys.stdin.read() or "{}")
seg = (payload.get("decision") or {}).get("segment")
if seg is None:
    print(json.dumps({"status": "warn", "message": "choose segment",
                      "proposedSegment": "minor"}))
else:
    os.symlink("README.md", os.path.join(payload["repoRoot"], "BUMPED.txt"))
    print(json.dumps({"status": "ok", "message": f"linked {seg}",
                      "appliedChanges": ["BUMPED.txt"]}))
"""


def require_symlinks(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        raise unittest.SkipTest(f"platform cannot create symlinks: {exc}")


def bump_create_mr(tmp_path, effect_source, *, rule_id="bump",
                   effect_name="bumper", prepare=None):
    """Run materialize-inline, propose and create-mr with one bump effect.

    ``prepare(tmp_path)`` adds task content before materialize-inline commits it.
    """
    task_state = load_helpers().task_state

    tid = bootstrap_inline_task(tmp_path)
    (tmp_path / "app.py").write_text("print('hi')\n")
    if prepare is not None:
        prepare(tmp_path)
    branch = read_task(tmp_path, tid)["workspace"]["branch"]
    target_branch = git(
        tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    authorized_base = git(
        tmp_path, "rev-parse", f"origin/{target_branch}").stdout.strip()

    effects = tmp_path / ".planning" / "effects"
    effects.mkdir(parents=True, exist_ok=True)
    (effects / f"{effect_name}.py").write_text(effect_source, encoding="utf-8")
    rule = {
        "id": rule_id,
        "when": "ship.step.before:create-mr",
        "effect": effect_name,
        "reason": "test bump",
        "params": {"segment": "ask"},
    }
    kind, _handler = task_state.resolve_effect(
        tmp_path, task_state.rule_effect(rule))
    assert kind == "project", kind
    rule["standingAuthorization"] = (
        task_state.project_effect_authorization_record(
            tmp_path, rule, by="test"))
    task_state.save_policy_rules(tmp_path, [rule])

    assert run(tmp_path, "ship", "materialize-inline", tid, "--json").returncode == 0
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch
    pre_effect_head = git(tmp_path, "rev-parse", "HEAD").stdout.strip()

    effect_decisions = json.dumps({rule_id: {"segment": "minor"}})
    proposal = run(
        tmp_path, "policy", "propose",
        "--when", "ship.step.before:create-mr",
        "--task-id", tid,
        "--ship-choice", "create-mr",
        "--ship-level", "L3",
        "--authorized-base-sha", authorized_base,
        "--remote", "origin",
        "--target-branch", target_branch,
        "--effect-decisions", effect_decisions,
        "--json")
    assert proposal.returncode == 0, proposal.stdout + proposal.stderr
    fingerprint = json.loads(proposal.stdout)["proposalFingerprint"]
    create_mr = run(
        tmp_path, "ship", "create-mr", tid,
        "--authorized-base-sha", authorized_base,
        "--remote", "origin",
        "--target-branch", target_branch,
        "--proposal-fingerprint", fingerprint,
        "--effect-decisions", effect_decisions,
        "--json")
    return tid, branch, target_branch, pre_effect_head, create_mr


def assert_primary_bump_applied_defers_return_until_ship_commit(tmp_path):
    """create-mr with bumpApplied keeps HEAD on task branch until ship-commit.

    Then evidence ship-commit must return HEAD to project.defaultBranch and leave
    post-shipGate primary inspect valid.
    """
    tid, branch, target_branch, pre_effect_head, create_mr = bump_create_mr(
        tmp_path, load_helpers().BUMP_EFFECT)
    assert create_mr.returncode == 0, create_mr.stdout + create_mr.stderr
    payload = json.loads(create_mr.stdout.strip())
    assert payload["bumpApplied"] is True, payload
    assert git(tmp_path, "rev-parse",
               "--abbrev-ref", "HEAD").stdout.strip() == branch
    assert (tmp_path / "BUMPED.txt").is_file()
    assert git(tmp_path, "status", "--porcelain").stdout.strip()

    git(tmp_path, "add", "--", "BUMPED.txt")
    git(tmp_path, "commit", "-q", "-m", "chore(release): bump")
    generated = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    ship_commit = run(
        tmp_path, "evidence", tid, "ship-commit",
        "--pre", pre_effect_head,
        "--generated", generated)
    assert ship_commit.returncode == 0, ship_commit.stdout + ship_commit.stderr

    assert git(tmp_path, "rev-parse",
               "--abbrev-ref", "HEAD").stdout.strip() == target_branch
    assert not (tmp_path / ".worktrees" / tid).exists()
    assert not git(tmp_path, "status", "--porcelain").stdout.strip(), (
        "default branch must be clean after ship-commit return-to-default")
    task_after = read_task(tmp_path, tid)
    assert task_after["workspace"]["executionScope"] == "primary"
    assert task_after["shipGate"]["contentAuthorized"] is True
    validate = run(tmp_path, "worktree", "validate", tid, "--json")
    assert validate.returncode == 0, validate.stdout + validate.stderr
    assert json.loads(validate.stdout)["valid"] is True


def assert_create_mr_accepts_committed_symlink_in_task_diff(tmp_path):
    """TASK-405: a committed symlink is task-diff content, not effect output."""
    def prepare(repo):
        (repo / "skills/kicad-part").mkdir(parents=True)
        (repo / "skills/kicad-part/SKILL.md").write_text("# kicad\n")
        (repo / ".claude/skills").mkdir(parents=True)
        require_symlinks(repo / ".claude/skills/kicad-part", "../../skills/kicad-part")
        with (repo / ".gitignore").open("a", encoding="utf-8") as handle:
            handle.write("build/\n")
        (repo / "build").mkdir()
        (repo / "build/out.txt").write_text("ignored\n")

    tid, _branch, _target, _pre, create_mr = bump_create_mr(
        tmp_path, load_helpers().BUMP_EFFECT, prepare=prepare)
    assert create_mr.returncode == 0, create_mr.stdout + create_mr.stderr
    payload = json.loads(create_mr.stdout.strip())
    assert payload["status"] == "ok", payload
    assert payload["bumpApplied"] is True, payload
    tree = read_task(tmp_path, tid)["shipGate"]["changedExpectedTree"]
    link_blob = git(
        tmp_path, "rev-parse", "HEAD:.claude/skills/kicad-part").stdout.strip()
    assert tree[".claude/skills/kicad-part"] == {
        "mode": "120000", "blob": link_blob}, tree
    assert "build/out.txt" not in tree, tree
    # reconcile-head reads the head commit; it must see the same entry.
    assert load_helpers().task_state.commit_tree_entry(
        tmp_path, "HEAD", ".claude/skills/kicad-part",
        strict=False) == tree[".claude/skills/kicad-part"]


def assert_create_mr_refuses_symlink_effect_output_with_rule(tmp_path):
    """TASK-405: effect output stays a regular file or deletion; refusal names the rule."""
    require_symlinks(tmp_path / "probe-link", "probe")
    os.unlink(tmp_path / "probe-link")
    _tid, _branch, _target, _pre, create_mr = bump_create_mr(
        tmp_path, LINK_BUMP_EFFECT, rule_id="link-bump", effect_name="linker")
    assert create_mr.returncode != 0, create_mr.stdout + create_mr.stderr
    assert "regular file or deletion" in create_mr.stderr, create_mr.stderr
    assert "BUMPED.txt" in create_mr.stderr, create_mr.stderr
    assert "(rule link-bump)" in create_mr.stderr, create_mr.stderr


def assert_adopted_work_passes_create_mr(tmp_path):
    """/axon:work commits adopted by `ship work adopt` ship through the unchanged
    create-mr flow, with an auto bump segment that stays `patch` for type=work."""
    import importlib.util
    helpers_path = pathlib.Path(__file__).resolve().parent / "task_state_test_helpers.py"
    helpers_spec = importlib.util.spec_from_file_location(
        "task_state_test_helpers_adopt", helpers_path)
    helpers = importlib.util.module_from_spec(helpers_spec)
    helpers_spec.loader.exec_module(helpers)
    task_state = helpers.task_state

    git(tmp_path, "init", "-q")
    (tmp_path / "README.md").write_text("hi\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    default = git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    run(tmp_path, "init")
    install_cached_github_identity(tmp_path)
    run(tmp_path, "default-branch", "set", "--branch", default)
    # 12 files: the file-count heuristic alone would say `minor`.
    for i in range(12):
        (tmp_path / f"f{i}.txt").write_text(f"{i}\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "work change")
    authorized_base = git(tmp_path, "rev-parse", f"origin/{default}").stdout.strip()

    dry = run(tmp_path, "ship", "work", "adopt", "--dry-run", "--json")
    assert dry.returncode == 0, dry.stdout + dry.stderr
    head = json.loads(dry.stdout)["headSha"]
    applied = run(tmp_path, "ship", "work", "adopt", "--yes", "--head", head, "--json")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    tid = json.loads(applied.stdout)["task"]
    run(tmp_path, "lease", tid, "acquire", "--holder", "h1")
    for kind in ("review", "verify"):
        res = run(tmp_path, "evidence", tid, "record", "--kind", kind, "--status", "PASS")
        assert res.returncode == 0, res.stdout + res.stderr
    readiness = run(tmp_path, "approval", tid, "--gate", "userReadiness",
                    "--decision", "approved", "--by", "user")
    assert readiness.returncode == 0, readiness.stdout + readiness.stderr
    to_ship = run(tmp_path, "transition", tid, "--to", "ship")
    assert to_ship.returncode == 0, to_ship.stdout + to_ship.stderr

    effects = tmp_path / ".planning" / "effects"
    effects.mkdir(parents=True, exist_ok=True)
    (effects / "bump-all.py").write_text(helpers.BUMP_EFFECT, encoding="utf-8")
    rule = {"id": "bump", "when": "ship.step.before:create-mr", "effect": "bump-all",
            "reason": "test bump", "params": {"segment": "auto"}}
    kind, _handler = task_state.resolve_effect(tmp_path, task_state.rule_effect(rule))
    assert kind == "project", kind
    rule["standingAuthorization"] = task_state.project_effect_authorization_record(
        tmp_path, rule, by="test")
    task_state.save_policy_rules(tmp_path, [rule])

    common = ["--authorized-base-sha", authorized_base, "--remote", "origin",
              "--target-branch", default]
    proposal = run(tmp_path, "policy", "propose", "--when", "ship.step.before:create-mr",
                   "--task-id", tid, "--ship-choice", "create-mr", "--ship-level", "L3",
                   *common, "--json")
    assert proposal.returncode == 0, proposal.stdout + proposal.stderr
    proposed = json.loads(proposal.stdout)
    create_mr = run(tmp_path, "ship", "create-mr", tid, *common,
                    "--proposal-fingerprint", proposed["proposalFingerprint"],
                    "--effect-decisions", json.dumps(proposed["effectDecisions"]),
                    "--json")
    assert create_mr.returncode == 0, create_mr.stdout + create_mr.stderr
    payload = json.loads(create_mr.stdout.strip())
    assert payload["status"] == "ok" and payload["bumpApplied"] is True, payload
    assert (tmp_path / "BUMPED.txt").read_text() == "bumped patch\n"
    task_after = read_task(tmp_path, tid)
    assert task_after["shipGate"]["event"] == "ship.step.before:create-mr"
    assert task_after["workspace"]["executionScope"] == "primary"


class ShipInlineToL3Test(unittest.TestCase):
    def test_adopted_work_passes_create_mr(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_adopted_work_passes_create_mr(pathlib.Path(temp))

    def test_inline_ship_materializes_primary_then_create_mr_succeeds(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_inline_ship_materializes_primary_then_create_mr_succeeds(
                pathlib.Path(temp))

    def test_create_mr_needs_confirmation_keeps_head_on_task_branch(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_create_mr_needs_confirmation_keeps_head_on_task_branch(
                pathlib.Path(temp))

    def test_create_mr_hard_fail_returns_head_to_default(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_create_mr_hard_fail_returns_head_to_default(
                pathlib.Path(temp))

    def test_dirty_hard_fail_restore_keeps_head_on_task_branch(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_dirty_hard_fail_restore_keeps_head_on_task_branch(
                pathlib.Path(temp))

    def test_policy_propose_survives_inline_task_without_worktree(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_policy_propose_survives_inline_task_without_worktree(
                pathlib.Path(temp))

    def test_worktree_from_start_still_uses_worktree_path(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_worktree_from_start_still_uses_worktree_path(
                pathlib.Path(temp))

    def test_primary_bump_applied_defers_return_until_ship_commit(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_primary_bump_applied_defers_return_until_ship_commit(
                pathlib.Path(temp))

    def test_create_mr_accepts_committed_symlink_in_task_diff(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_create_mr_accepts_committed_symlink_in_task_diff(
                pathlib.Path(temp))

    def test_create_mr_refuses_symlink_effect_output_with_rule(self):
        with tempfile.TemporaryDirectory() as temp:
            assert_create_mr_refuses_symlink_effect_output_with_rule(
                pathlib.Path(temp))
