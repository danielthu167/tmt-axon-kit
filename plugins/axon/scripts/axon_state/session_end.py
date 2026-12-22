"""Text helpers for `end` (TASK-244). No engine imports: task_state imports this."""
from __future__ import annotations

import pathlib
from typing import Any

SUMMARY_START = "<!-- axon:summary:start -->"
SUMMARY_END = "<!-- axon:summary:end -->"
HEADING = "## Handoff"


def one_line(value: Any) -> str:
    # Newlines/markers in a note must not open a fence or fake the owned block.
    return " ".join(str(value).split()).replace("<!--", "<!-")


def interrupted_label(step: str, attempts: int) -> str:
    return f"interrupted: {step} (attempt {attempts}) must be rerun"


def artifact_entries(paths: list[str], base: pathlib.Path) -> list[str]:
    out = []
    for raw in paths:
        path = pathlib.Path(raw).expanduser()
        found = (path if path.is_absolute() else base / path).exists()
        out.append(raw if found else f"{raw} (missing)")
    return out


def ahead_text(count: Any) -> str:
    # None when no defaultBranch is configured: say unknown, never "+None".
    return f"+{count} commits" if isinstance(count, int) else "+? commits"


def git_text(entry: dict[str, Any]) -> str:
    where = entry.get("worktree") or "?"
    if entry.get("state") == "missing":
        return f"{entry.get('branch') or '?'} · worktree missing ({where})"
    dirty = (f"dirty ({entry.get('changedFiles')} files)"
             if entry.get("state") == "dirty" else entry.get("state") or "unknown")
    return (f"{entry.get('branch') or '?'} @ {entry.get('head') or '?'} · base "
            f"{entry.get('base') or '?'} {ahead_text(entry.get('commitsSinceBase'))} · "
            f"{dirty} · {where}")


def render_handoff(*, at: str, context: str | None, git: list[dict[str, Any]],
                   interrupted: str | None, note: str | None,
                   artifacts: list[str], resume: str) -> str:
    lines = [HEADING, "", f"- At: {at}", f"- Ended by: {context or 'no session context'}"]
    lines += [f"- Git: {git_text(entry)}" for entry in git] or ["- Git: no worktree recorded"]
    if interrupted:
        lines.append(f"- Run: {interrupted}")
    if note:
        lines.append(f"- Note: {one_line(note)}")
    lines += [f"- Artifact: {one_line(item)}" for item in artifacts]
    lines.append(f"- Resume: `/axon:tasks` then pick, or `{resume}`")
    return "\n".join(lines) + "\n"


def upsert_handoff(text: str, section: str) -> str:
    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    inside_block = skipping = False
    for line in lines:
        bare = line.rstrip("\r\n")
        if bare == SUMMARY_START:
            inside_block, skipping = True, False
        elif bare == SUMMARY_END:
            inside_block = False
        elif not inside_block and bare.strip() == HEADING:
            skipping = True
            continue
        elif skipping and bare.startswith("#"):
            skipping = False
        if not skipping:
            kept.append(line)
    body = "".join(kept).rstrip("\n")
    return body + "\n\n" + section.rstrip("\n") + "\n"


def recap_lines(row: dict[str, Any]) -> list[str]:
    head = f"{row.get('taskId')} · {row.get('title') or '?'} · {row.get('step') or '?'}"
    if row.get("outcome") != "ended":
        head += f" · {row.get('outcome')}"
        if row.get("error"):
            head += f": {row['error']}"
    git = "; ".join(git_text(entry) for entry in row.get("git") or []) or "no worktree"
    return [head, f"  git: {git}", f"  resume: {row.get('resumeCommand') or '-'}"]
