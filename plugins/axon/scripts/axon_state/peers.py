"""TASK-272: cross-repo sibling visibility.

The one home for peer logic: mirrored reverse links, the sibling listing shown by
`list`/`session-brief`/`preflight`, doctor link checks, and the post-merge note to
downstream peers.

Leaf module by design. It never imports `task_state` (that file runs as `__main__`,
and a second import would load a second copy of the engine). Everything it needs
from the engine arrives through one `PeerPorts` value built per invocation.

Safety contract: every peer write happens after the local mutation has returned
(repo locks are never nested), and every per-peer failure is turned into a warning
string -- nothing here may change the caller's exit code.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import pathlib
from dataclasses import dataclass
from typing import Any, Callable

from .core import OPEN_STATUSES

#: Upper bound on repos scanned for externalRef siblings, so a machine with a huge
#: workspace registry never turns `list` into a crawl.
MAX_EXTERNAL_REPOS = 32
#: Upper bound on a warning's reason text.
_REASON_LIMIT = 200


class NoChange(Exception):
    """Raised inside a mutation callback when nothing needs writing: the engine's
    mutation aborts before `save_state`, so no write and no event happen."""


@dataclass(frozen=True)
class PeerPorts:
    control_root: Callable[[pathlib.Path], pathlib.Path]
    read_link: Callable[..., dict[str, Any]]          # resolve_link_target(repo, link, cache=)
    load_state_quiet: Callable[[pathlib.Path], dict[str, Any]]
    mutate_task: Callable[..., None]                   # mutate_task(root, id, fn, event, sync_command=)
    append_note: Callable[..., None]                   # append_note(root, id, message, key, **fields)
    registry_roots: Callable[[], list[str]]
    peer_roots: Callable[[pathlib.Path], list[str]]    # links.json peers of a control root
    next_command: Callable[[dict[str, Any]], str]
    shim: str


class PeerReader:
    """Memoized peer reads for one invocation.

    Shares its dict with `resolve_link_target`'s cache so `list` reads each peer
    repo once for both the blocker column and the sibling rows. Unreadable roots
    are memoized too (as None) so a broken repo costs one read, not one per task.
    """

    def __init__(self, ports: PeerPorts, cache: dict[str, Any] | None = None):
        self.ports = ports
        self.cache = cache if cache is not None else {}
        self._bad: set[str] = set()

    def state(self, root: str) -> dict[str, Any] | None:
        if root in self._bad:
            return None
        if root in self.cache:
            return self.cache[root]
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                value = self.ports.load_state_quiet(pathlib.Path(root))
        except (SystemExit, Exception):
            self._bad.add(root)
            return None
        if not isinstance(value, dict):
            self._bad.add(root)
            return None
        self.cache[root] = value
        return value

    def link(self, repo: pathlib.Path, link: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.ports.read_link(repo, link, cache=self.cache)
        except (SystemExit, Exception) as exc:  # the port promises not to raise
            return {"available": False, "reasonCode": "peer-state-corrupt",
                    "reason": str(exc)[:_REASON_LIMIT]}


# ---------------------------------------------------------------- link shapes

def is_gating_link(link: Any) -> bool:
    """The ONE gate predicate: a mirrored reverse entry never gates ordering,
    evidence or ship. Non-dict entries return True so the existing fail-closed
    `link-malformed` handling downstream still sees them."""
    if not isinstance(link, dict):
        return True
    return not link.get("mirrored")


def invert_direction(direction: Any) -> str | None:
    return {"upstream": "downstream", "downstream": "upstream"}.get(direction)


def link_key(link: dict[str, Any]) -> tuple[str, str]:
    return (str(link.get("repo")), str(link.get("taskId")))


def reverse_link(local_root: str, local_task: str, link: dict[str, Any],
                 role: str | None) -> dict[str, Any]:
    """The mirror entry written on the peer for a local `link`."""
    return {"repo": local_root, "taskId": local_task,
            "direction": invert_direction(link.get("direction")),
            "role": role, "scopeSnapshotHash": None,
            # Kept for display only: a mirror never gates, so this cannot pull the
            # peer into `affected_repositories`.
            "contractDependency": link.get("contractDependency") is True,
            "gates": None, "mirrored": True}


def _agrees(existing: dict[str, Any], wanted: dict[str, Any]) -> bool:
    return (existing.get("direction") == wanted.get("direction")
            and (existing.get("contractDependency") is True)
            == (wanted.get("contractDependency") is True))


def fix_link_command(shim: str, peer_root: str, peer_task: str, local_root: str,
                     local_task: str, link: dict[str, Any]) -> str:
    spec = f"{local_root}|{local_task}|{invert_direction(link.get('direction'))}"
    if link.get("contractDependency") is True:
        spec += "|contract"
    return f"{shim} --repo {peer_root} update {peer_task} --link-to \"{spec}\""


def fix_unlink_command(shim: str, peer_root: str, peer_task: str, local_root: str,
                       local_task: str) -> str:
    return (f"{shim} --repo {peer_root} update {peer_task} "
            f"--unlink \"{local_root}|{local_task}\"")


def _reason(exc: BaseException, stderr: str) -> str:
    lines = [line for line in stderr.splitlines() if line.startswith("ERROR:")]
    text = lines[-1][len("ERROR:"):].strip() if lines else (
        f"{type(exc).__name__}: {exc}")
    return text[:_REASON_LIMIT]


# ---------------------------------------------------------------- writes

def sync_reverse_links(repo: pathlib.Path, task_id: str, links: list[Any],
                       ports: PeerPorts,
                       roles: dict[str, str | None] | None = None) -> list[str]:
    """Write (or replace) the mirror of each local link on its peer task.

    Returns warning lines; never raises."""
    warnings: list[str] = []
    local_root = str(ports.control_root(repo))
    for link in links or []:
        if not isinstance(link, dict) or link.get("mirrored"):
            continue
        if invert_direction(link.get("direction")) is None:
            continue
        peer_root, peer_task = link_key(link)
        wanted = reverse_link(local_root, task_id, link, (roles or {}).get(peer_root))
        hand_authored: list[bool] = []

        def apply(task: dict[str, Any], _state: dict[str, Any]) -> None:
            entries = task.setdefault("links", [])
            for index, entry in enumerate(entries):
                if not isinstance(entry, dict) or link_key(entry) != (local_root, task_id):
                    continue
                if not entry.get("mirrored"):
                    if not _agrees(entry, wanted):
                        hand_authored.append(True)
                    raise NoChange()
                if all(entry.get(k) == v for k, v in wanted.items()):
                    raise NoChange()
                entries[index] = wanted
                return
            entries.append(wanted)

        err = io.StringIO()
        try:
            if not (pathlib.Path(peer_root) / ".planning" / "state.json").exists():
                # Never let the write path initialize a stray `.planning` on the peer.
                raise FileNotFoundError("peer is not axon-initialized")
            with contextlib.redirect_stderr(err):
                ports.mutate_task(pathlib.Path(peer_root), peer_task, apply,
                                  "task_updated", sync_command="task link mirror")
        except NoChange:
            pass
        except (SystemExit, Exception) as exc:
            warnings.append(
                f"warning: reverse link not written on {pathlib.Path(peer_root).name} "
                f"{peer_task}: {_reason(exc, err.getvalue())}")
            warnings.append("  fix: " + fix_link_command(
                ports.shim, peer_root, peer_task, local_root, task_id, link))
            continue
        if hand_authored:
            warnings.append(
                f"warning: reverse link on {pathlib.Path(peer_root).name} {peer_task} "
                "is hand-authored; left unchanged")
            warnings.append("  fix: " + fix_link_command(
                ports.shim, peer_root, peer_task, local_root, task_id, link))
    return warnings


def remove_reverse_links(repo: pathlib.Path, task_id: str,
                         targets: list[tuple[str, str]], ports: PeerPorts) -> list[str]:
    """Remove this task's mirror from each unlinked peer. A hand-authored entry is
    left alone and reported with the exact unlink command."""
    warnings: list[str] = []
    local_root = str(ports.control_root(repo))
    for peer_root, peer_task in targets:
        hand_authored: list[bool] = []

        def apply(task: dict[str, Any], _state: dict[str, Any]) -> None:
            entries = task.get("links") or []
            kept = []
            removed = False
            for entry in entries:
                if isinstance(entry, dict) and link_key(entry) == (local_root, task_id):
                    if entry.get("mirrored"):
                        removed = True
                        continue
                    hand_authored.append(True)
                kept.append(entry)
            if not removed:
                raise NoChange()
            task["links"] = kept

        if not (pathlib.Path(peer_root) / ".planning" / "state.json").exists():
            # The peer workspace is gone: nothing is left to link back, and a write
            # attempt would only create a stray `.planning` there.
            continue
        err = io.StringIO()
        fix = fix_unlink_command(ports.shim, peer_root, peer_task, local_root, task_id)
        try:
            with contextlib.redirect_stderr(err):
                ports.mutate_task(pathlib.Path(peer_root), peer_task, apply,
                                  "task_updated", sync_command="task link mirror")
        except NoChange:
            pass
        except (SystemExit, Exception) as exc:
            warnings.append(
                f"warning: reverse link not removed on {pathlib.Path(peer_root).name} "
                f"{peer_task}: {_reason(exc, err.getvalue())}")
            warnings.append("peer still links back: " + fix)
            continue
        if hand_authored:
            warnings.append("peer still links back: " + fix)
    return warnings


# ---------------------------------------------------------------- reads

def _peer_entry(root: str, task_id: str, record: dict[str, Any] | None, *,
                direction: str | None, contract: bool, mirrored: bool,
                source: str, visibility: str, reason_code: str | None = None,
                unlinked: bool = False) -> dict[str, Any]:
    record = record or {}
    entry = {"repo": root, "repoName": pathlib.Path(root).name, "taskId": task_id,
             "title": record.get("title"), "status": record.get("status"),
             "step": record.get("step"), "direction": direction,
             "contract": contract, "mirrored": mirrored, "source": source,
             "visibility": visibility}
    if reason_code:
        entry["reasonCode"] = reason_code
    if unlinked:
        entry["unlinked"] = True
    return entry


def linked_peers(repo: pathlib.Path, task: dict[str, Any], reader: PeerReader,
                 external: bool = True) -> list[dict[str, Any]]:
    """Siblings of `task` in other repos. `direction` is the PEER's position
    relative to this task (the inverse of the stored link direction)."""
    peers: list[dict[str, Any]] = []
    covered: set[tuple[str, str]] = set()
    for link in task.get("links") or []:
        if not isinstance(link, dict):
            continue
        direction = invert_direction(link.get("direction"))
        if direction is None or not link.get("repo") or not link.get("taskId"):
            continue
        root, peer_id = link_key(link)
        covered.add((root, peer_id))
        readback = reader.link(repo, link)
        available = bool(readback.get("available"))
        peers.append(_peer_entry(
            root, peer_id, readback.get("task") if available else None,
            direction=direction, contract=link.get("contractDependency") is True,
            mirrored=bool(link.get("mirrored")), source="link",
            visibility="visible" if available else "unknown",
            reason_code=None if available else readback.get("reasonCode")))
    norm = task.get("externalRefNormalized")
    if not external or not norm:
        return peers
    ports = reader.ports
    self_root = str(ports.control_root(repo))
    roots: list[str] = []
    seen: set[str] = {self_root}
    candidates: list[str] = []
    for source in (lambda: ports.peer_roots(repo), ports.registry_roots):
        try:
            candidates.extend(str(x) for x in source())
        except (SystemExit, Exception):
            continue
    for raw in candidates:
        try:
            root = str(ports.control_root(pathlib.Path(raw)))
        except (SystemExit, Exception):
            continue
        if root in seen:
            continue
        seen.add(root)
        roots.append(root)
    skipped = max(0, len(roots) - MAX_EXTERNAL_REPOS)
    for root in roots[:MAX_EXTERNAL_REPOS]:
        state = reader.state(root)
        if state is None:
            peers.append(_peer_entry(root, None, None, direction=None, contract=False,
                                     mirrored=False, source="externalRef",
                                     visibility="unknown",
                                     reason_code="peer-state-corrupt", unlinked=True))
            continue
        for record in state.get("tasks") or []:
            if not isinstance(record, dict):
                continue
            if record.get("externalRefNormalized") != norm:
                continue
            if record.get("status") not in OPEN_STATUSES:
                continue
            if (root, str(record.get("id"))) in covered:
                continue
            peers.append(_peer_entry(root, record.get("id"), record, direction=None,
                                     contract=False, mirrored=False,
                                     source="externalRef", visibility="visible",
                                     unlinked=True))
    if skipped:
        peers.append({"source": "externalRef", "visibility": "unknown",
                      "truncated": True, "skipped": skipped})
    return peers


def downstream_open(peers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Downstream peers still open, plus ones we could not read (never hide an
    unknown peer from a coordinator about to ship)."""
    return [p for p in peers if p.get("direction") == "downstream"
            and (p.get("visibility") == "unknown" or p.get("status") in OPEN_STATUSES)]


def peer_row(peer: dict[str, Any]) -> str:
    """One indented sibling line for the `list` table."""
    if peer.get("truncated"):
        return f"↳ … {peer.get('skipped')} more repo(s) not scanned"
    name = peer.get("repoName") or "?"
    task_id = peer.get("taskId") or "?"
    step = peer.get("step") or "?"
    if peer.get("visibility") == "unknown":
        step = f"unknown ({peer.get('reasonCode') or 'unreadable'})"
    glyph = ""
    if peer.get("direction") == "downstream":
        glyph = "⇢"
    elif peer.get("direction") == "upstream":
        glyph = "⇠"
    if glyph and peer.get("contract"):
        glyph += "contract"
    parts = ["↳", name, task_id, step]
    if glyph:
        parts.append(glyph)
    if peer.get("unlinked"):
        parts.append("[unlinked]")
    return " ".join(parts)


def link_issues(repo: pathlib.Path, tasks: list[dict[str, Any]],
                reader: PeerReader) -> list[dict[str, Any]]:
    """Read-only doctor checks over each task's links (warnings only)."""
    issues: list[dict[str, Any]] = []
    local_root = str(reader.ports.control_root(repo))
    for task in tasks:
        if not isinstance(task, dict) or task.get("status") == "archived":
            continue
        for link in task.get("links") or []:
            if not isinstance(link, dict) or not link.get("repo") or not link.get("taskId"):
                continue
            peer_root, peer_task = link_key(link)
            readback = reader.link(repo, link)
            where = f"{task.get('id')} -> {pathlib.Path(peer_root).name} {peer_task}"
            if not readback.get("available"):
                issues.append({"severity": "warning", "code": "link-peer-unreadable",
                               "message": f"{where}: peer unavailable "
                                          f"({readback.get('reasonCode')})"})
                continue
            back = [e for e in (readback.get("task") or {}).get("links") or []
                    if isinstance(e, dict) and link_key(e) == (local_root, task.get("id"))]
            if not back:
                issues.append({"severity": "warning", "code": "link-one-sided",
                               "message": f"{where}: peer has no reverse link",
                               "fix": fix_link_command(reader.ports.shim, peer_root,
                                                       peer_task, local_root,
                                                       str(task.get("id")), link)})
                continue
            wanted = reverse_link(local_root, str(task.get("id")), link, None)
            if not any(_agrees(e, wanted) for e in back):
                issues.append({"severity": "warning", "code": "link-mismatch",
                               "message": f"{where}: peer direction/contract "
                                          "disagrees with this side"})
    return issues


# ---------------------------------------------------------------- notify

def notify_key(local_root: str, task_id: str, pr_ref: str | None) -> str:
    digest = hashlib.sha256(f"{local_root}|{task_id}|{pr_ref}".encode("utf-8"))
    return "notify:" + digest.hexdigest()[:16]


def notify_downstream_peers(repo: pathlib.Path, task: dict[str, Any], ports: PeerPorts,
                            reader: PeerReader, pr_ref: str | None,
                            contract_path: str | None) -> dict[str, Any]:
    """Append one idempotent note to each visible open downstream peer. Never
    touches the peer's step, gates or approvals."""
    notified: list[dict[str, Any]] = []
    warnings: list[str] = []
    local_root = str(ports.control_root(repo))
    key = notify_key(local_root, str(task.get("id")), pr_ref)
    message = (f"upstream {pathlib.Path(local_root).name} {task.get('id')} merged "
               f"{pr_ref or 'unknown'}; contract: {contract_path or 'none'}")
    for peer in downstream_open(linked_peers(repo, task, reader, external=False)):
        if peer.get("visibility") != "visible":
            continue
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                ports.append_note(pathlib.Path(peer["repo"]), peer["taskId"], message,
                                  key, upstreamRepo=local_root,
                                  upstreamTask=task.get("id"), mrRef=pr_ref)
        except (SystemExit, Exception) as exc:
            warnings.append(f"warning: could not notify {peer['repoName']} "
                            f"{peer['taskId']}: {_reason(exc, err.getvalue())}")
            continue
        record = {"id": peer["taskId"], "status": peer.get("status"),
                  "step": peer.get("step")}
        try:
            next_cmd = ports.next_command(record)
        except (SystemExit, Exception):
            next_cmd = None
        notified.append({"repo": peer["repo"], "taskId": peer["taskId"],
                         "step": peer.get("step"), "nextCommand": next_cmd})
    return {"notified": notified, "warnings": warnings}
