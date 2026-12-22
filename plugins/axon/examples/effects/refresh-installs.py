#!/usr/bin/env python3
"""Project-local effect: refresh-installs (TASK-103).

Wired to the `ship.l3` event (fires only after an L3 MR/PR merges into the default
branch). It shells out to `refresh_all.py --all-registered --prune` so every install
target this machine recorded in ~/.axon/installs.json is refreshed after the plugin
version ships:

  - Adapter hosts (Cursor / Antigravity) are re-copied fully.
  - Marketplace hosts (Claude / Codex / Copilot) are pulled into cache; their residual
    reload reminders (restart / new thread / new CLI session) are surfaced in the result.

Trusted code (same trust level as a git hook). It fails **closed to `warn`** and never
`block`s: a refresh hiccup must not fail a ship that already merged. Because the registry
is machine-local, this refreshes only the machine that ran the ship — other machines pick
up the new version on their next install/refresh.

To activate in a repo, copy this file to `.planning/effects/refresh-installs.py` and add a
rule wiring effect `refresh-installs` to `when: ship.l3` via `/axon:rule`.

Payload (stdin): { "event": "ship.l3", "repoRoot": "<abs path>", ... }
Result (stdout): { "status": "ok"|"warn", "message": str, "appliedChanges"?: [str] }
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys


def out(status: str, message: str, **extra: object) -> None:
    print(json.dumps({"status": status, "message": message, **extra}, ensure_ascii=False))
    sys.exit(0)


def find_refresh_all(repo_root: str) -> pathlib.Path | None:
    here = pathlib.Path(__file__).resolve()
    candidates = [
        here.parents[2] / "scripts" / "refresh_all.py",                 # inside the plugin tree
        pathlib.Path(repo_root) / "plugins/axon/scripts/refresh_all.py",  # repo-local plugin
    ]
    return next((c for c in candidates if c.exists()), None)


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        out("warn", "refresh-installs: invalid payload; skipped")

    refresh = find_refresh_all(payload.get("repoRoot", "."))
    if refresh is None:
        out("warn", "refresh-installs: refresh_all.py not found; skipped")

    try:
        proc = subprocess.run(
            [sys.executable, str(refresh), "--all-registered", "--prune", "--yes"],
            text=True,
            capture_output=True,
            timeout=180,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        out("warn", f"refresh-installs: refresh failed ({exc}); ship not affected")

    if proc.returncode != 0:
        out(
            "warn",
            f"refresh-installs: refresh exited {proc.returncode}; ship not affected",
            appliedChanges=[proc.stdout.strip()[:500]] if proc.stdout.strip() else [],
        )

    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    out(
        "ok",
        "refreshed installed AXON plugin across registered targets",
        appliedChanges=lines[-10:],
    )


if __name__ == "__main__":
    main()
