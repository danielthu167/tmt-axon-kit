#!/usr/bin/env python3
"""Machine-local record of where the AXON plugin's SOURCE checkout lives.

The runtime mirror (`~/.axon/<host>/axon`, the host plugin cache) is not the
place kit bugs get fixed. From an application repo an agent needs the
development checkout -- the repo `plugins/axon` is committed in -- so it can
open a tracked task against the right control root. Install time is the only
moment that path is known for certain, so it is recorded then.

Stored in the same machine-wide `~/.axon/config.json` the other machine settings use,
under its own keys. Deliberately NOT added to
`task_state.GLOBAL_CONFIG_ALLOWED_FIELDS`: that allow-list drives
`save_global_config`, which deletes managed keys absent from the dict it is
handed, so listing these there would make one global config write erase them.
Unmanaged keys are preserved by both writers instead.

Machine-local by design: it differs per machine, must survive a plugin update,
and must never be committed.

Known limit, by contract: when an installer runs from a host's runtime mirror
(`~/.axon/<host>/axon`) rather than the source checkout, that copy is not a Git
checkout and resolution answers `None` -- nothing is recorded, and `doctor`
keeps reporting `plugin_source_unknown`. That is the honest answer: the mirror
genuinely does not know where the source lives. The cure is running the
installer from the checkout, which is what the doctor message says.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import tempfile

from . import paths

SCHEMA_VERSION = 1
ROOT_KEY = "pluginSourceRoot"
PACKAGE_KEY = "pluginSourcePackage"
URL_KEY = "pluginSourceUrl"
RECORDED_AT_KEY = "pluginSourceRecordedAt"

# `scheme://userinfo@host/...`. SCP-style `git@host:path` has no scheme and no
# password, so it is left intact -- a bare username is not a credential.
_USERINFO = re.compile(r"\A([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@]*@")


def redact_url(url: str) -> str:
    """Drop `user:pass@` userinfo from a URL before it is written to disk."""
    return _USERINFO.sub(r"\1", url)


def config_path(common_root: str | None = None) -> pathlib.Path:
    """Exactly `task_state.global_config_path()`'s resolution -- deliberately.

    The installer ledger next door resolves its own home through
    `AXON_COMMON_HOME`; this file is read by `task_state`, which looks only at
    `AXON_KIT_HOME`. A writer must write where the reader looks, so this
    mirrors the reader and NOT its neighbour. The install and refresh paths
    therefore call the recorder with NO `common_root` at all -- the parameter
    exists so tests can isolate, not so an installer can redirect the fact
    somewhere no reader will look.
    """
    base = pathlib.Path(
        common_root
        or os.environ.get("AXON_KIT_HOME")
        or (pathlib.Path.home() / ".axon")
    )
    return base / "config.json"


def _plugin_root(plugin_root: pathlib.Path | None) -> pathlib.Path:
    # `scripts/axon_state/source_home.py` -> `plugins/axon`.
    return (plugin_root or pathlib.Path(__file__).resolve().parents[2])


def _remote_url(repo: pathlib.Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=15)
    except Exception:
        # Runs on the install path: a missing or wedged `git` must degrade to
        # "no URL", never abort an installation.
        return None
    if result.returncode != 0:
        return None
    url = result.stdout.strip()
    return redact_url(url) if url else None


def resolve_source_home(plugin_root: pathlib.Path | None = None) -> dict | None:
    """Where this plugin's source checkout is, as seen from the plugin itself.

    Answers with the MAIN worktree root. `/axon:ship` runs the refresh effect
    from a task worktree that the next ship step deletes, so a linked worktree
    path must never be what gets persisted -- the same hazard
    `install_wizard.marketplace_root()` exists for.
    """
    plugin = _plugin_root(plugin_root).resolve()
    common = paths.git_common_dir(plugin)
    if common is None or common.name != ".git":
        return None
    root = common.parent.resolve()
    # `package` must be measured against the checkout the plugin actually sits in,
    # not against `root`. From a linked worktree those differ, and measuring against
    # `root` is wrong in both layouts: a worktree inside the repo yields
    # ".worktrees/TASK-N/plugins/axon" (wrong, and it reaches disk), one outside
    # raises ValueError (nothing recorded at all).
    checkout = paths.git_toplevel(plugin)
    if checkout is None:
        return None
    try:
        package = plugin.relative_to(checkout).as_posix()
    except ValueError:
        # The plugin is not under the checkout Git named -- refuse to guess.
        return None
    # Guard the "mirror inside some unrelated repo" case: a runtime copy under a
    # directory that happens to be a Git checkout would otherwise record that
    # stranger as AXON's source. The answer is only usable if the SOURCE tree
    # really carries the plugin at `package`.
    if not (root / package / ".claude-plugin" / "plugin.json").is_file():
        return None
    return {"root": str(root), "package": package, "url": _remote_url(root)}


def _atomic_write(path: pathlib.Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        # Only ever fires on the error path: after a successful `os.replace`
        # the temp name no longer exists.
        if os.path.exists(tmp):
            os.unlink(tmp)


def _read_raw(common_root: str | None) -> dict:
    path = config_path(common_root)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def record_source_home(plugin_root: pathlib.Path | None = None,
                       common_root: str | None = None) -> dict | None:
    """Persist the resolved source home, preserving every other key on disk.

    Never raises: this is called from the install path, where a read-only or
    unwritable home must not fail an otherwise good installation."""
    resolved = resolve_source_home(plugin_root)
    if resolved is None:
        return None
    payload = _read_raw(common_root)
    recorded_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    payload[ROOT_KEY] = resolved["root"]
    payload[PACKAGE_KEY] = resolved["package"]
    payload[URL_KEY] = resolved["url"]
    payload[RECORDED_AT_KEY] = recorded_at
    payload.setdefault("schemaVersion", SCHEMA_VERSION)
    try:
        _atomic_write(config_path(common_root), payload)
    except OSError:
        return None
    return {**resolved, "recordedAt": recorded_at}


def load_source_home(common_root: str | None = None) -> dict | None:
    """The stored source home plus `present` (does the path still exist?).

    `present: False` is the move-the-repo case: the fact is stale, and the cure
    is re-running the installer, not guessing a new path."""
    data = _read_raw(common_root)
    root = data.get(ROOT_KEY)
    if not isinstance(root, str) or not root.strip():
        return None
    try:
        present = pathlib.Path(root).is_dir()
    except OSError:
        present = False
    package = data.get(PACKAGE_KEY)
    url = data.get(URL_KEY)
    recorded_at = data.get(RECORDED_AT_KEY)
    return {
        "root": root,
        "package": package if isinstance(package, str) else None,
        "url": url if isinstance(url, str) else None,
        "recordedAt": recorded_at if isinstance(recorded_at, str) else None,
        "present": present,
    }
