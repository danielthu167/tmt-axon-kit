#!/usr/bin/env python3
"""Measure the instruction prose AXON commands load, and hold core skills to a byte budget."""
from __future__ import annotations

import argparse
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]

BUDGETS = {"task-state": 26000, "interaction-contract": 30000,
           "finishing-a-development-branch": 30991,  # TASK-364: lang.git guidance, measured 30991
           "lean-core": 7300}
TASK_FLOW = ["discuss", "plan", "execute", "review", "verify", "ship"]

# Ceilings = measured load * 1.03, rounded up to 500 B. Measured 2026-10-03 (TASK-305);
# ship/orchestrate/task/taskLoad lowered by TASK-306 (finishing skill split into references).
# Raise only with a reason in the commit message; lower them when prose is cut.
TASK_LOAD_BUDGET = 607000
SESSION_START_BUDGET = 12500  # TASK-383: SessionStart payload, measured 12029 B (x1.03, up to 500 B); re-measure with token_baseline.py
COMMAND_BUDGETS = {
    "about": 3500,
    "axon": 75000,
    "clarify": 46500,
    "cloud": 20480,  # TASK-353: light command, same hard 20 KiB cap as rule
    "debug": 121500,  # TASK-356: shared cloud-dispatch skill now loaded by the cloud gate paragraph, measured 117772
    "diff": 61000,
    "discuss": 76500,  # TASK-356: cloud gate paragraph and shared cloud-dispatch skill, measured 73939
    "do": 100000,  # TASK-355: cloud result read-back procedure in executing-tasks, measured 94638; TASK-356: cloud gate and shared skill, measured 96743
    "execute": 129500,
    "explore": 109500,  # TASK-356: cloud gate paragraph and shared cloud-dispatch skill, measured 106240
    "orchestrate": 197000,  # TASK-352 cloud execute text, 194267; TASK-355 result read-back procedure, measured 196054
    "plan": 106500,  # TASK-370: cloud mode fragment sentence + mode-line.md reference, measured 106114 (was TASK-356: 106000/102835)
    "project": 83000,  # TASK-371: map gate paragraph and the shared cloud-dispatch skill it loads, measured 80375
    "quick": 46000,  # TASK-356: cloud gate paragraph and shared cloud-dispatch skill, measured 44602
    "report": 20480,  # TASK-307 hard 20 KiB cap for light commands (2026-10-08)
    "review": 110000,  # TASK-361: review is an own-gate command and now names the shared cloud-dispatch skill (4573 B), measured 106508
    "rule": 20480,  # TASK-307 hard 20 KiB cap for light commands (2026-10-08)
    "ship": 128384,  # TASK-364: lang.git guidance after rebase, measured 128384
    "stop": 20480,  # TASK-503: light command, same hard 20 KiB cap as tasks/report
    "task": 114500,
    "tasks": 20480,  # TASK-307 hard 20 KiB cap for light commands (2026-10-08)
    "verify": 87000,  # TASK-361: verify is an own-gate command and now names the shared cloud-dispatch skill (4573 B), measured 84331
    "work": 76000,  # TASK-356: cloud gate paragraph and shared cloud-dispatch skill, measured 73326
}

MARKER = re.compile(r"<!-- axon-ref: (references/[a-z0-9-]+\.md) -->")
REFERENCE_PATH = re.compile(
    r"skills/(?:task-state|interaction-contract|finishing-a-development-branch)"
    r"/references/[a-z0-9-]+\.md")
SKILL_NAME = re.compile(r"axon:([a-z0-9-]+)")


def _size(path: pathlib.Path) -> int:
    return path.stat().st_size if path.is_file() else 0


def core_sizes() -> dict[str, int]:
    return {name: _size(ROOT / "skills" / name / "SKILL.md") for name in BUDGETS}


def _scanned_files() -> list[pathlib.Path]:
    files = list((ROOT / "commands").glob("*.md"))
    files += list((ROOT / "skills").glob("*/SKILL.md"))
    files += list((ROOT / "skills").glob("*/references/*.md"))
    files += [p for p in (ROOT / "platforms").rglob("*") if p.is_file()]
    return files


def named_reference_paths() -> set[str]:
    found: set[str] = set()
    for path in _scanned_files():
        found.update(REFERENCE_PATH.findall(path.read_text(encoding="utf-8", errors="ignore")))
    return found


def command_load(command: str) -> int:
    doc = ROOT / "commands" / f"{command}.md"
    text = doc.read_text(encoding="utf-8")
    total = _size(doc)
    for name in sorted(set(SKILL_NAME.findall(text))):
        total += _size(ROOT / "skills" / name / "SKILL.md")
    for rel in sorted(set(REFERENCE_PATH.findall(text))):
        total += _size(ROOT / rel)
    return total


def task_load() -> int:
    return sum(command_load(c) for c in TASK_FLOW)


def potential_load(command: str) -> dict:
    """Conservatively traverse named prose references once, including conditional edges.

    This graph is a potential byte load, never observed reads or runtime tokens.
    References outside the bundle remain unresolved and are never opened.
    """
    start = ROOT / "commands" / f"{command}.md"
    pending = [start]
    visited = set()
    unresolved = set()
    edges = []
    root = ROOT.resolve()
    # Commands and helper prose use the same bundle-root convention as skills;
    # Markdown links may instead be relative to the referring document.
    explicit = re.compile(r"(?:commands|skills|platforms)/[A-Za-z0-9_./-]+\.md(?:#[A-Za-z0-9_.-]+)?")
    relative = re.compile(r"(?:references/[a-z0-9-]+\.md(?:#[A-Za-z0-9_.-]+)?|\[[^\]]+\]\(([^)]+\.md(?:#[^)]+)?)\))")
    while pending:
        path = pending.pop().resolve()
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            unresolved.add(str(path))
            continue
        if rel in visited:
            continue
        if not path.is_file():
            unresolved.add(rel)
            continue
        visited.add(rel)
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line in text.splitlines():
            targets = {ROOT / "skills" / name / "SKILL.md" for name in SKILL_NAME.findall(line)}
            relative_matches = list(relative.finditer(line))
            # A linked relative path must not also be reinterpreted as a root
            # path just because its suffix contains commands/ or skills/.
            link_spans = [match.span() for match in relative_matches if match.group(1)]
            explicit_matches = [match for match in explicit.finditer(line)
                                if not any(begin <= match.start() < end for begin, end in link_spans)]
            targets.update(ROOT / match.group(0).split("#", 1)[0] for match in explicit_matches)
            explicit_spans = [match.span() for match in explicit_matches]
            for match in relative_matches:
                if any(begin <= match.start() < end for begin, end in explicit_spans):
                    continue
                raw = match.group(1) or match.group(0)
                if raw.startswith(("https:", "http:", "skill:")):
                    unresolved.add(raw)
                elif raw.startswith(("commands/", "skills/", "platforms/")):
                    targets.add(ROOT / raw.split("#", 1)[0])
                else:
                    targets.add(path.parent / raw.split("#", 1)[0])
            conditional = bool(re.search(r"\b(if|when|optional|conditional|needed)\b", line, re.I))
            for target in sorted(targets):
                target = target.resolve()
                try:
                    target_rel = target.relative_to(root).as_posix()
                except ValueError:
                    target_rel = str(target)
                edges.append({"from": rel, "to": target_rel, "conditional": conditional})
                pending.append(target)
    return {"measurement": "potential_bytes_not_runtime_tokens", "potentialBytes": sum(_size(ROOT / p) for p in visited),
            "files": sorted(visited), "unresolved": sorted(unresolved), "edges": edges,
            "limitations": "Named references only; conditional classification is heuristic; dynamic instruction discovery may be absent."}


def report(potential: str | None = None) -> dict:
    commands = sorted(p.stem for p in (ROOT / "commands").glob("*.md"))
    data = {
        "coreSizes": core_sizes(),
        "budgets": BUDGETS,
        "commandLoad": {c: command_load(c) for c in commands},
        "taskLoad": task_load(),
    }
    if potential is not None:
        if potential != "all" and potential not in commands:
            raise ValueError(f"unknown command for potential instruction graph: {potential}")
        selected = commands if potential == "all" else [potential]
        data["potentialInstructionLoad"] = {c: potential_load(c) for c in selected}
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument("--output", help="write the report to this path")
    parser.add_argument("--potential", nargs="?", const="all", metavar="COMMAND",
                        help="opt in to potential graph for COMMAND; omitted selector or 'all' explicitly requests every command")
    args = parser.parse_args()
    try:
        data = report(potential=args.potential)
    except ValueError as exc:
        parser.error(str(exc))
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if args.output:
        pathlib.Path(args.output).write_text(text, encoding="utf-8")
    elif args.json or args.potential is not None:
        print(text, end="")
    else:
        for name, size in data["coreSizes"].items():
            print(f"{name}: {size} / {BUDGETS[name]}")
        print(f"taskLoad: {data['taskLoad']} / {TASK_LOAD_BUDGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
