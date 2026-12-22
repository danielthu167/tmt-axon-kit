#!/usr/bin/env python3
"""Machine-local registry of AXON-initialized workspaces (~/.axon/registry.json).

Written by `cmd_init` on every successful `.planning` init; read by the
`workspaces` CLI subcommand group so a single command can list every repo on
this machine that has used AXON, and the cross-repo links between them.

Machine-local by design: workspaces differ per machine and must never be
committed. Uses the same global-home resolution as the rest of
`task_state.py` (`AXON_KIT_HOME` env var, falling back to `~/.axon`) rather
than `install_registry.py`'s `AXON_COMMON_HOME` -- that module is a
separate installer concern with its own convention.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import tempfile


def resolve_registry_path(common_root: str | None = None) -> pathlib.Path:
    base = pathlib.Path(
        common_root
        or os.environ.get("AXON_KIT_HOME")
        or (pathlib.Path.home() / ".axon")
    )
    return base / "registry.json"


def load_registry(common_root: str | None = None) -> list[dict]:
    path = resolve_registry_path(common_root)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    entries = data.get("workspaces") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    return [e for e in entries if isinstance(e, dict)]


def _write(entries: list[dict], common_root: str | None = None) -> pathlib.Path:
    path = resolve_registry_path(common_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"schema": 1, "workspaces": entries}, ensure_ascii=False, indent=2)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path


def record_workspace(
    control_root, repo_root, default_branch: str | None, common_root: str | None = None,
) -> pathlib.Path:
    """Upsert one workspace entry, keyed by resolved controlRoot."""
    resolved_control = str(pathlib.Path(control_root).resolve())
    resolved_repo = str(pathlib.Path(repo_root).resolve())
    entries = [
        e for e in load_registry(common_root) if e.get("controlRoot") != resolved_control
    ]
    entries.append({
        "controlRoot": resolved_control,
        "repoRoot": resolved_repo,
        "defaultBranch": default_branch,
        "lastSeen": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
    })
    return _write(entries, common_root)


def live_entries(common_root: str | None = None) -> list[dict]:
    """Lazy-prune read: entries whose controlRoot still exists on disk.

    Never mutates the file -- a repo temporarily unmounted (external drive,
    detached worktree) is not silently dropped from the registry, only from
    this one read's output.
    """
    return [
        e for e in load_registry(common_root)
        if pathlib.Path(e.get("controlRoot", "")).exists()
    ]
