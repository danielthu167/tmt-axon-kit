"""Detect repeated shipped work a project-local skill could cover. No model call."""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
from typing import Any

WINDOW_TASKS = 20
MIN_TASKS = 3
MIN_OVERLAP = 0.25
LOG_COMMITS = 400
SHOWN_TASKS = 3
STATE_FILE = pathlib.PurePosixPath(".planning/project/skill-proposals.json")
# Hosts with a documented project skill directory; any other host reports none.
PROJECT_SKILL_DIRS = {"claude": ".claude/skills", "codex": ".agents/skills"}

_SUBJECT = re.compile(r"^(?P<type>[a-z]+)\((?P<scope>[A-Za-z0-9._,/-]+)\)!?:.*"
                      r"\((?P<task>TASK-\d+)\)(\s*\(#\d+\))?\s*$")


def shipped_tasks(repo: pathlib.Path, branch: str) -> dict[str, dict[str, set[str]]]:
    """Last WINDOW_TASKS task ids on `branch`, each mapping a commit prefix to its files."""
    log = subprocess.run(
        ["git", "-C", str(repo), "log", branch, "--no-merges", f"-n{LOG_COMMITS}",
         "--format=%x00%s", "--name-only"],
        capture_output=True, text=True, check=False)
    tasks: dict[str, dict[str, set[str]]] = {}
    if log.returncode:
        return tasks
    for record in log.stdout.split("\0")[1:]:
        lines = [line for line in record.splitlines() if line.strip()]
        match = _SUBJECT.match(lines[0]) if lines else None
        if match is None or match["type"] == "chore":
            continue
        task = match["task"]
        if task not in tasks:
            if len(tasks) == WINDOW_TASKS:
                break
            tasks[task] = {}
        prefix = f"{match['type']}({match['scope'].lower()})"
        tasks[task].setdefault(prefix, set()).update(lines[1:])
    return tasks


def _overlap(left: set[str], right: set[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _slug(prefix: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", prefix).strip("-")


def _task_number(task: str) -> int:
    return int(task.split("-", 1)[1])


def load_state(root: pathlib.Path, strict: bool = False) -> dict[str, Any]:
    """Read dismissals and acceptances; `strict` refuses a corrupt file before a write."""
    path = root / STATE_FILE
    empty: dict[str, Any] = {"dismissed": [], "accepted": {}}
    if not path.exists():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("dismissed", []), list) \
                or not isinstance(data.get("accepted", {}), dict):
            raise ValueError("unexpected shape")
    except (OSError, ValueError) as error:
        if strict:
            raise ValueError(f"cannot read {STATE_FILE}: {error}") from error
        return empty
    return {"dismissed": [item for item in data.get("dismissed", []) if isinstance(item, str)],
            "accepted": {slug: [task for task in tasks if isinstance(task, str)]
                         for slug, tasks in data.get("accepted", {}).items()
                         if isinstance(tasks, list)}}


def existing_skill(repo: pathlib.Path, branch: str, slug: str) -> str | None:
    """Read the default branch ref so every checkout gets the same answer."""
    for base in PROJECT_SKILL_DIRS.values():
        relative = f"{base}/{slug}/SKILL.md"
        probe = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{branch}:{relative}"],
                               capture_output=True, check=False)
        if probe.returncode == 0:
            return relative
    return None


def find_candidates(repo: pathlib.Path, root: pathlib.Path, branch: str) -> list[dict[str, Any]]:
    tasks = shipped_tasks(repo, branch)
    state = load_state(root)
    found: list[dict[str, Any]] = []
    for prefix in sorted({p for task in tasks.values() for p in task}):
        slug = _slug(prefix)
        if slug in state["dismissed"]:
            continue
        members = [tid for tid, task in tasks.items() if prefix in task]
        best: list[str] = []
        for seed in members:
            similar = [tid for tid in members
                       if _overlap(tasks[seed][prefix], tasks[tid][prefix]) >= MIN_OVERLAP]
            if len(similar) > len(best):
                best = similar
        if len(best) < MIN_TASKS or set(best) <= set(state["accepted"].get(slug, [])):
            continue
        found.append({"slug": slug, "prefix": prefix,
                      "tasks": sorted(best, key=_task_number),
                      "sharedFiles": sorted(set.intersection(*(tasks[t][prefix] for t in best))),
                      "existingSkill": existing_skill(repo, branch, slug)})
    return sorted(found, key=lambda item: (-len(item["tasks"]), item["slug"]))


def proposal_line(candidate: dict[str, Any]) -> str:
    tasks = candidate["tasks"]
    shown = ", ".join(tasks[-SHOWN_TASKS:])
    extra = f" +{len(tasks) - SHOWN_TASKS}" if len(tasks) > SHOWN_TASKS else ""
    verb = "update skill" if candidate["existingSkill"] else "new skill"
    slug = candidate["slug"]
    return (f"Ask the user: repeated {candidate['prefix']} work "
            f"({shown}{extra}): {verb}? "
            f"skill-proposal accept --slug {slug} --host <host> | dismiss --slug {slug}")


def accept_preview(root: pathlib.Path, candidate: dict[str, Any], host: str,
                   no_task_branch: bool) -> dict[str, Any]:
    """What the agent drafts and shows the user. Writes nothing."""
    base = PROJECT_SKILL_DIRS.get(host)
    existing = candidate["existingSkill"]
    path = (existing or f"{base}/{candidate['slug']}/SKILL.md") if base else None
    preview = {**candidate, "action": "update" if existing else "create", "targetRoot": str(root),
               "skillPath": path, "pointer": pointer_line(candidate["slug"], path) if path else None,
               "supported": path is not None}
    if path is None:
        preview["reason"] = f"host {host} has no project skill directory"
    elif no_task_branch:
        preview["instructions"] = ("Skills ship like any change: create a task, then rerun "
                                   "accept in its worktree.")
    else:
        preview["instructions"] = ("Show the draft and pointer. After approval write skillPath "
                                   "under targetRoot, rerun with --apply, and commit both on "
                                   "this task branch.")
    return preview


def pointer_line(slug: str, path: str) -> str:
    return f"- Project skill `{slug}`: `{path}`"


def add_pointer(root: pathlib.Path, slug: str, path: str) -> bool:
    """Add the AGENTS.md pointer once; only after the approved skill file exists."""
    if not (root / path).is_file():
        raise FileNotFoundError(path)
    # Resolve first: replacing a symlinked guide would drop the link and miss its target.
    link = root / "AGENTS.md"
    guide = link.resolve()
    if link.is_symlink() and (not guide.exists() or not guide.is_relative_to(root.resolve())):
        raise ValueError(f"AGENTS.md links to {guide}, which is missing or outside the repository")
    text = guide.read_text(encoding="utf-8") if guide.exists() else ""
    pointer = pointer_line(slug, path)
    if pointer in text.splitlines():
        return False
    draft = guide.with_name(f"{guide.name}.tmp")
    try:
        draft.write_text(text + ("" if not text or text.endswith("\n") else "\n") + pointer + "\n",
                         encoding="utf-8")
        draft.replace(guide)
    finally:
        draft.unlink(missing_ok=True)
    return True
