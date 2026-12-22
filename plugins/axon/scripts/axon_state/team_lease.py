"""Committed team lease records for planning.sync=remote (TASK-264).

The record lives in git-tracked `.planning/leases/`, so it rides the normal
planning commit+push: whoever pushes first holds the lease."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import random
from typing import Any, Callable, Iterator


def team_lease_path(planning_root: pathlib.Path, task_id: str) -> pathlib.Path:
    return planning_root / "leases" / f"{task_id}.json"


def read_team_lease(path: pathlib.Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _iso(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def team_lease_live(record: dict[str, Any] | None, now: dt.datetime) -> bool:
    if not record:
        return False
    try:
        beat = dt.datetime.fromisoformat(str(record.get("heartbeatAt")).replace("Z", "+00:00"))
    except ValueError:
        return False
    ttl = record.get("ttlSeconds")
    if not isinstance(ttl, int) or ttl <= 0:
        return False
    return (now - beat).total_seconds() <= ttl


def build_team_lease(task_id: str, holder: str, host: str, ttl_seconds: int,
                     now: dt.datetime, previous: dict[str, Any] | None = None, *,
                     session: str | None = None) -> dict[str, Any]:
    same = bool(previous) and previous.get("holder") == holder
    record: dict[str, Any] = {
        "taskId": task_id, "holder": holder, "host": host, "session": session,
        "acquiredAt": previous.get("acquiredAt") if same else _iso(now),
        "heartbeatAt": _iso(now), "ttlSeconds": ttl_seconds,
    }
    if previous and not same:
        record["takenOverFrom"] = {"holder": previous.get("holder"), "host": previous.get("host"),
                                   "heartbeatAt": previous.get("heartbeatAt")}
    return record


def backoff_delays(base: float = 5.0, cap: float = 60.0,
                   rand: Callable[[], float] = random.random) -> Iterator[float]:
    delay = base
    while True:
        yield min(delay, cap) * (0.8 + 0.4 * rand())
        delay = min(delay * 2, cap)
