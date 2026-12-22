"""TASK-287: tell a clone-installed teammate that origin carries a newer AXON.

Fail-open by contract: every error path returns status "unknown" and an empty notice.
Never pulls -- `/axon:project update` does that after the user confirms."""
from __future__ import annotations

import json
import os
import pathlib
import re
import signal
import subprocess
import time

from axon_state import source_home

CACHE_TTL_SECONDS = 86400
# A failed fetch (offline, VPN not up yet) retries sooner, or one bad session start
# would silence the notice for a whole day.
FAILURE_TTL_SECONDS = 3600
LOCAL_GIT_TIMEOUT = 2.0
CACHE_NAME = "update-check.json"
_VERSION = re.compile(r"^\s*(\d+)\.(\d+)\.(\d+)")


def parse_version(text: str) -> tuple[int, ...] | None:
    match = _VERSION.match(text or "")
    return tuple(int(x) for x in match.groups()) if match else None


def _read_json(path: pathlib.Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def installed_version(plugin_root: pathlib.Path) -> str | None:
    version = _read_json(pathlib.Path(plugin_root) / ".claude-plugin" / "plugin.json").get("version")
    return version if isinstance(version, str) else None


def cache_path(common_root: str | None = None) -> pathlib.Path:
    return source_home.config_path(common_root).parent / CACHE_NAME


def _git(root: str, *args: str, timeout: float = LOCAL_GIT_TIMEOUT) -> str | None:
    # A fetch over SSH forks `ssh`, which inherits our pipes. Killing only `git` on
    # timeout would leave `ssh` holding stdout open and hang the session start, so the
    # child gets its own process group and the whole group dies. No credential prompt
    # may ever block a session hook either.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0",
           "GIT_SSH_COMMAND": os.environ.get("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")}
    try:
        proc = subprocess.Popen(["git", "-C", root, *args], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, env=env, start_new_session=True)
    except OSError:
        return None
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # POSIX only
        except (AttributeError, OSError):
            proc.kill()
        proc.communicate()
        return None
    return out.strip() if proc.returncode == 0 else None


def _enabled(common_root: str | None) -> bool:
    raw = _read_json(source_home.config_path(common_root)).get("updateCheck")
    return not (isinstance(raw, dict) and raw.get("enabled") is False)


def _current_branch(root: str) -> str | None:
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    return branch if branch and branch != "HEAD" else None


def _fetch_latest(root: str, branch: str | None, package: str,
                  timeout: float) -> tuple[str | None, str | None]:
    if not branch:
        return None, None
    if _git(root, "fetch", "--quiet", "origin", branch, timeout=timeout) is None:
        return None, branch
    text = _git(root, "show", f"origin/{branch}:{package}/.claude-plugin/plugin.json")
    try:
        version = json.loads(text).get("version") if text else None
    except (ValueError, AttributeError):
        version = None
    return (version if isinstance(version, str) else None), branch


def _write_cache(path: pathlib.Path, data: dict) -> None:
    # Temp file + rename: two sessions starting together never leave a torn file.
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _cache_fresh(cache: dict, now: float, branch: str | None) -> bool:
    checked_at = cache.get("checkedAt")
    if not isinstance(checked_at, (int, float)) or cache.get("branch") != branch:
        return False
    ttl = FAILURE_TTL_SECONDS if cache.get("failed") else CACHE_TTL_SECONDS
    return 0 <= now - checked_at < ttl


def check(plugin_root: pathlib.Path, common_root: str | None = None, *,
          now: float | None = None, fetch_timeout: float = 3.0,
          fetch: bool = True) -> dict:
    """Compare the running plugin's version with origin's. Never raises.

    fetch=False reads the cache whatever its age and runs no git at all -- the
    session-start path, which leaves the fetch to a detached background refresh."""
    installed = installed_version(pathlib.Path(plugin_root))
    result = {"status": "unknown", "installed": installed, "latest": None,
              "branch": None, "root": None}
    try:
        if not _enabled(common_root):
            return {**result, "status": "disabled"}
        home = source_home.load_source_home(common_root)
        if not home or not home.get("present") or not home.get("package"):
            return result
        result["root"] = home["root"]
        now = time.time() if now is None else now
        path = cache_path(common_root)
        cache = _read_json(path)
        latest, branch = cache.get("latest"), cache.get("branch")
        if fetch:
            current_branch = _current_branch(home["root"])
            if not _cache_fresh(cache, now, current_branch):
                fetched, branch = _fetch_latest(home["root"], current_branch,
                                                home["package"], fetch_timeout)
                failed = fetched is None
                if failed and cache.get("branch") != branch:
                    latest = None  # another branch's answer is no answer for this one
                # A failure keeps the last known answer rather than erasing it.
                latest = latest if failed else fetched
                _write_cache(path, {"checkedAt": now, "latest": latest,
                                    "branch": branch, "failed": failed})
        result.update(latest=latest if isinstance(latest, str) else None,
                      branch=branch if isinstance(branch, str) else None)
        current, remote = parse_version(installed or ""), parse_version(result["latest"] or "")
        if current is None or remote is None:
            return result
        result["status"] = "newer" if remote > current else "current"
    except Exception:  # fail-open: a session must never break on this
        return result
    return result


def notice(result: dict) -> str:
    if result.get("status") != "newer":
        return ""
    return (f"AXON {result['installed']} → {result['latest']} available — "
            "run /axon:project update")
