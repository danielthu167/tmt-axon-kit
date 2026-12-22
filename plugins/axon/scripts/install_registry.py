#!/usr/bin/env python3
"""Machine-local registry of AXON plugin install targets (~/.axon/installs.json).

Written by the installers on every successful install; read by
`refresh_all.py --all-registered` and the ship.l3 refresh effect so a post-ship
refresh knows every place this machine installed the plugin.

Machine-local by design: install targets differ per machine, must survive a
`/plugin update`, and must never be committed. The file lives under the same user
common root the adapters already use (`common_root -> AXON_COMMON_HOME -> ~/.axon`).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sys
import tempfile

# Make the axon_state package importable regardless of how this module is loaded.
_SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from axon_state import core, source_home

# Derived from the canonical registry so the recognised install hosts never drift.
HOSTS = core.HOSTS
SCOPES = ("global", "project")


def resolve_registry_path(common_root: str | None = None) -> pathlib.Path:
    base = pathlib.Path(
        common_root
        or os.environ.get("AXON_COMMON_HOME")
        or (pathlib.Path.home() / ".axon")
    )
    return base / "installs.json"


def load_registry(common_root: str | None = None) -> list[dict]:
    path = resolve_registry_path(common_root)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    entries = data.get("installs") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    return [e for e in entries if isinstance(e, dict)]


def _write(entries: list[dict], common_root: str | None = None) -> pathlib.Path:
    path = resolve_registry_path(common_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"schema": 1, "installs": entries}, ensure_ascii=False, indent=2)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path


def record_install(host: str, scope: str, path, common_root: str | None = None) -> pathlib.Path:
    """Upsert one install target, keyed by (host, path). Project paths are resolved to
    an absolute path so the same target is deduped regardless of how it was spelled."""
    if host not in HOSTS:
        raise ValueError(f"unknown host: {host}")
    if scope not in SCOPES:
        raise ValueError(f"unknown scope: {scope}")
    resolved = str(pathlib.Path(path).resolve()) if scope == "project" else str(path)
    entries = [
        e for e in load_registry(common_root)
        if not (e.get("host") == host and e.get("path") == resolved)
    ]
    entries.append({
        "host": host,
        "scope": scope,
        "path": resolved,
        "installedAt": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
    })
    path_written = _write(entries, common_root)
    # Install is the one moment the source checkout is known for certain, and every
    # installer funnels through here -- recording at the four installer modules
    # instead would be four places to forget. Best-effort by contract: a home we
    # cannot write must not fail an install that otherwise succeeded.
    try:
        # Deliberately WITHOUT common_root. That parameter is this module's home
        # (the `AXON_COMMON_HOME` family) and governs `installs.json`; the source
        # home is read back by `task_state`, whose home is the `AXON_KIT_HOME`
        # family. Forwarding an explicit `--common-root X` would write the fact to
        # `X/config.json` while every reader looks at `$AXON_KIT_HOME/config.json`
        # -- recorded and permanently invisible. A writer writes where the reader
        # looks; `record_source_home`'s `common_root` stays a test-only seam.
        source_home.record_source_home()
    except Exception:
        pass
    return path_written


def prune(common_root: str | None = None) -> list[dict]:
    """Drop project entries whose path no longer exists. Global entries are always kept
    (marketplace hosts have no filesystem path). Returns the removed entries."""
    entries = load_registry(common_root)
    kept: list[dict] = []
    removed: list[dict] = []
    for e in entries:
        if e.get("scope") == "global" or pathlib.Path(e.get("path", "")).exists():
            kept.append(e)
        else:
            removed.append(e)
    if removed:
        _write(kept, common_root)
    return removed
