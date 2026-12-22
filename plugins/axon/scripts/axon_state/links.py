"""Read/write/resolve the per-repo multi-repo link manifest (links.json).

A ``links.json`` file lives at ``<control_root>/.planning/links.json`` and
lists peer repositories that belong to the same linked workspace group
(e.g. backend, frontend, esp firmware). This module owns the manifest
shape and is consumed by later CLI verbs, task-schema fields, and policy
effects — the shapes below are a stable contract for those consumers.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import tempfile
from typing import Any

LINKS_VERSION = 1
ROLE_ORDER = {"backend": 1, "esp": 1, "frontend": 2}


def links_path(control_root: pathlib.Path) -> pathlib.Path:
    """Return the manifest path for a control root (does not create it)."""
    return control_root / ".planning" / "links.json"


def load_links(control_root: pathlib.Path) -> dict[str, Any]:
    """Load the link manifest, defaulting to an empty one if missing."""
    path = links_path(control_root)
    if not path.exists():
        return {"version": LINKS_VERSION, "peers": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("version", LINKS_VERSION)
    data.setdefault("peers", [])
    return data


def save_links(control_root: pathlib.Path, data: dict[str, Any]) -> None:
    """Atomically write the link manifest (temp file + rename)."""
    path = links_path(control_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp_name)


def resolve_peer_path(control_root: pathlib.Path, raw: str) -> pathlib.Path:
    """Absolute-ify a peer path relative to the control root."""
    candidate = pathlib.Path(raw)
    if candidate.is_absolute():
        return candidate.resolve()
    return (control_root / candidate).resolve()


def add_peer(
    control_root: pathlib.Path,
    *,
    role: str,
    path: str,
    name: str,
    order: int | None = None,
) -> dict[str, Any]:
    """Add or update a peer record, idempotent by resolved path."""
    data = load_links(control_root)
    resolved = str(resolve_peer_path(control_root, path))
    record = {"role": role, "path": resolved, "name": name, "order": order}
    for index, existing in enumerate(data["peers"]):
        if existing.get("path") == resolved:
            data["peers"][index] = record
            break
    else:
        data["peers"].append(record)
    save_links(control_root, data)
    return record


def remove_peer(control_root: pathlib.Path, path: str) -> bool:
    """Remove a peer by resolved path. Returns True if a peer was removed."""
    data = load_links(control_root)
    resolved = str(resolve_peer_path(control_root, path))
    remaining = [p for p in data["peers"] if p.get("path") != resolved]
    if len(remaining) == len(data["peers"]):
        return False
    data["peers"] = remaining
    save_links(control_root, data)
    return True


def sorted_peers(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Sort peers by explicit order, falling back to role convention.

    Ties (including all peers missing an explicit order) are broken by
    stable declaration index, so equal-priority peers keep manifest order.
    """
    peers = data.get("peers", [])

    def sort_key(item: tuple[int, dict[str, Any]]) -> tuple[int, int]:
        index, peer = item
        order = peer.get("order")
        if order is None:
            order = ROLE_ORDER.get(peer.get("role"), 99)
        return (order, index)

    return [peer for _, peer in sorted(enumerate(peers), key=sort_key)]
