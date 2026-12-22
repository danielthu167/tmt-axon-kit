#!/usr/bin/env python3
"""Project-local effect: cross-repo-link (TASK-102 Task 4).

Wired (via a rule) to `task.new` so that, whenever a task is created in a repo that
has linked peers (via the `link` CLI verbs / `links.json` manifest), the user is
advised which peers exist -- so the coordinator prose can then ask whether this task
should be split/linked across them. The engine has no UI: this effect never creates a
task and never prompts, it only reports ok/warn.

Contract (engine -> effect, JSON on stdin):
  {
    "event": "task.new",
    "repoRoot": "<abs path>",
    "requestText": "<raw task title/description>",
    "rule": {"params": { ... unused ... }}
  }

Result (stdout): {"status": "ok"|"warn", "message": str}
  - ok   : no `.planning/links.json` manifest, or it lists no peers. This is the
           silent/default case -- a repo that has never linked must behave exactly
           as it did before linking existed.
  - warn : peers are configured; message lists them in manifest order
           (`role:path, ...`), machine-parseable for the coordinator.

This effect is purely advisory: it is fail-*open* on the manifest. A missing OR
corrupt/unreadable links.json must NEVER block task creation -- a hand-edited broken
manifest degrades to "no peers" (ok), not a block. task.new is a warn-only gate on
the engine side regardless, but this script does not rely on that: it never emits
"block" for manifest content. The only thing this script *can* fail closed on is a
truly malformed effect payload (not valid JSON / not an object), matching the
defensive shape of check-multi-ai-support.py.

Canonical copy lives here under examples/effects/; activate by copying to a repo's
`.planning/effects/cross-repo-link.py` (this shadows the built-in of the same name,
so only do this if you need to customize behavior -- the built-in already covers the
default case with no extra setup).
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

LINKS_VERSION = 1
ROLE_ORDER = {"backend": 1, "esp": 1, "frontend": 2}


def _result(status: str, message: str) -> None:
    print(json.dumps({"status": status, "message": message}, ensure_ascii=False))
    sys.exit(0)


def _git_common_dir(repo: pathlib.Path) -> pathlib.Path | None:
    try:
        value = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--git-common-dir"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if not value:
        return None
    path = pathlib.Path(value)
    return path if path.is_absolute() else (repo / path).resolve()


def _control_root(repo: pathlib.Path) -> pathlib.Path:
    """Mirror task_state.control_root(): a worktree may point back at a dedicated
    control root via <git-common-dir>/axon-control-root; otherwise the repo itself."""
    try:
        repo = repo.resolve()
        common = _git_common_dir(repo)
        if common:
            pointer = common / "axon-control-root"
            if pointer.exists():
                candidate = pathlib.Path(pointer.read_text(encoding="utf-8").strip())
                if candidate.exists():
                    return candidate.resolve()
    except OSError:
        pass
    return repo


def _load_peers(control_root: pathlib.Path) -> list[dict]:
    """Load links.json and return its peers sorted by order (fallback: role, then
    declaration index). Any missing/corrupt/unexpected-shape manifest yields []
    rather than raising -- this effect is advisory and must never block on it."""
    path = control_root / ".planning" / "links.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        peers = data.get("peers", []) if isinstance(data, dict) else []
        if not isinstance(peers, list):
            return []
    except (OSError, ValueError):
        return []

    def sort_key(item: tuple[int, dict]) -> tuple[int, int]:
        index, peer = item
        order = peer.get("order") if isinstance(peer, dict) else None
        if order is None:
            order = ROLE_ORDER.get(peer.get("role") if isinstance(peer, dict) else None, 99)
        return (order, index)

    try:
        ordered = sorted(enumerate(peers), key=sort_key)
    except TypeError:
        return []
    return [peer for _, peer in ordered if isinstance(peer, dict)
            and "role" in peer and "path" in peer]


def main() -> None:
    try:
        ctx = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        _result("block", "cross-repo-link: payload was not valid JSON")
        return
    if not isinstance(ctx, dict):
        _result("block", "cross-repo-link: payload was not an object")
        return

    root = pathlib.Path(ctx.get("repoRoot", "."))
    peers = _load_peers(_control_root(root))
    if not peers:
        _result("ok", "no linked repos")
        return

    listed = ", ".join(f"{p['role']}:{p['path']}" for p in peers)
    _result("warn", f"linked repos available (do first→last): {listed}")


if __name__ == "__main__":
    main()
