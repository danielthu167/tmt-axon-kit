"""Shared bundle-sync helper for the Cursor and Antigravity global installers.

Both installers need to keep a copy of the plugin's runtime bundle
(commands/skills/scripts/agents/platforms/hooks plus the Claude/Codex/Copilot manifests)
mirrored into a user-level "common bundle" directory. Recomputing that copy on
every refresh is expensive (megabytes of files) even when nothing changed, so
this module hashes the source content and skips the copy when the hash matches
the last refresh.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import time
import uuid

DEFAULT_RUNTIME_DIRS = (
    "commands",
    "skills",
    "scripts",
    "agents",
    "platforms",
    "hooks",
)
DEFAULT_MANIFEST_DIRS = (
    ".claude-plugin",
    ".codex-plugin",
    ".copilot-plugin",
)
# Interpreter bytecode is not a release payload, and any process importing the
# scripts rewrites it concurrently (TASK-441: parallel test workers made the
# walk hit a vanished `.pyc` or stage a tree whose hash no longer matched).
def _is_bytecode(name: str) -> bool:
    return name == "__pycache__" or name.endswith((".pyc", ".pyo"))


def _ignore_bytecode(_directory: str, names: list[str]) -> set[str]:
    return {name for name in names if _is_bytecode(name)}


_CURRENT_OPERATION_ID = re.compile(r"[0-9]{20}-[0-9]+-[0-9a-f]{32}")
_LEGACY_OPERATION_ID = re.compile(r"[0-9a-f]{32}")
_WINDOWS_LOCK_RETRY_DELAY_SECONDS = 0.1
_WINDOWS_REPARSE_POINT_ATTRIBUTE = getattr(
    stat,
    "FILE_ATTRIBUTE_REPARSE_POINT",
    0x0400,
)


def _checked_bundle_entry_mode(
    path: pathlib.Path,
    root: pathlib.Path,
) -> int:
    """Return lstat mode for a regular file/directory; reject unsafe entry types."""
    metadata = path.lstat()
    mode = metadata.st_mode
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        relative = str(path)
    if stat.S_ISLNK(mode):
        raise RuntimeError(f"AXON bundle tree contains symlink entry: {relative}")
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction) and is_junction():
        raise RuntimeError(f"AXON bundle tree contains junction entry: {relative}")
    file_attributes = getattr(metadata, "st_file_attributes", 0)
    if (
        isinstance(file_attributes, int)
        and file_attributes & _WINDOWS_REPARSE_POINT_ATTRIBUTE
    ):
        raise RuntimeError(
            f"AXON bundle tree contains reparse-point entry: {relative}"
        )
    if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
        raise RuntimeError(f"AXON bundle tree contains special entry: {relative}")
    return mode


def compute_source_hash(
    plugin_root: pathlib.Path,
    runtime_dirs: tuple[str, ...] = DEFAULT_RUNTIME_DIRS,
    manifest_dirs: tuple[str, ...] = DEFAULT_MANIFEST_DIRS,
) -> str:
    """Hash path, lstat type, permissions, and regular-file content.

    Stable across runs when nothing changed; deliberately content-based (not
    mtime-based), since mtimes are not preserved reliably across `git
    checkout`. Symlinks and special entries are not release payloads and fail
    closed instead of producing a stable hash for mutable external content.
    """
    hasher = hashlib.sha256()
    root_mode = _checked_bundle_entry_mode(plugin_root, plugin_root)
    if not stat.S_ISDIR(root_mode):
        raise RuntimeError(f"AXON bundle source is not a directory: {plugin_root}")

    def update(part: bytes) -> None:
        hasher.update(len(part).to_bytes(8, "big"))
        hasher.update(part)

    def entries(root: pathlib.Path):
        pending = [root]
        while pending:
            path = pending.pop()
            mode = _checked_bundle_entry_mode(path, plugin_root)
            yield path, mode
            if stat.S_ISDIR(mode):
                pending.extend(
                    sorted(
                        (child for child in path.iterdir()
                         if not _is_bytecode(child.name)),
                        reverse=True,
                    )
                )

    for name in (*runtime_dirs, *manifest_dirs):
        source = plugin_root / name
        if not os.path.lexists(source):
            continue
        for path, mode in entries(source):
            rel = path.relative_to(plugin_root)
            update(rel.as_posix().encode("utf-8", "surrogateescape"))
            if stat.S_ISDIR(mode):
                update(b"directory")
                update(str(stat.S_IMODE(mode)).encode("ascii"))
            else:
                update(b"file")
                update(str(stat.S_IMODE(mode)).encode("ascii"))
                update(path.read_bytes())
    return hasher.hexdigest()


@contextlib.contextmanager
def _bundle_lock(lock_path: pathlib.Path):
    """Hold an OS-released interprocess lock for one common-bundle path."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            _acquire_windows_lock(handle, msvcrt)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _acquire_windows_lock(handle, msvcrt_module) -> None:
    """Wait for a Windows byte-range lock without msvcrt's short retry limit."""
    contention_codes = {
        errno.EACCES,
        errno.EAGAIN,
        errno.EDEADLK,
        33,  # ERROR_LOCK_VIOLATION
        36,  # ERROR_SHARING_BUFFER_EXCEEDED
    }
    while True:
        handle.seek(0)
        try:
            msvcrt_module.locking(
                handle.fileno(),
                msvcrt_module.LK_NBLCK,
                1,
            )
            return
        except OSError as exc:
            code = exc.errno if exc.errno is not None else getattr(exc, "winerror", None)
            if code not in contention_codes:
                raise
            time.sleep(_WINDOWS_LOCK_RETRY_DELAY_SECONDS)


def _fsync_directory(directory: pathlib.Path) -> None:
    """Persist directory entries where the platform exposes directory fsync."""
    if os.name == "nt":
        # Windows has no portable directory-fsync primitive. Files are flushed
        # recursively before the atomic rename; NTFS/ReFS journal the rename.
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _fsync_staged_tree(root: pathlib.Path) -> None:
    """Flush every copied regular file, then directories from leaves to root."""
    directories: list[pathlib.Path] = []
    for current, dirnames, filenames in os.walk(
        root,
        topdown=False,
        followlinks=False,
    ):
        directory = pathlib.Path(current)
        directories.append(directory)
        for name in filenames:
            path = directory / name
            mode = path.lstat().st_mode
            if not stat.S_ISREG(mode):
                continue
            # Windows _commit requires a writable descriptor; O_RDONLY raises
            # EBADF there even though the staged file only needs flushing.
            flags = os.O_RDWR if os.name == "nt" else os.O_RDONLY
            if hasattr(os, "O_CLOEXEC"):
                flags |= os.O_CLOEXEC
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            descriptor = os.open(path, flags)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        # Symlinked directories are listed in dirnames but are deliberately not
        # traversed or opened as directories.
        dirnames[:] = [
            name for name in dirnames
            if not (directory / name).is_symlink()
        ]
    if os.name != "nt":
        for directory in directories:
            _fsync_directory(directory)


def _validate_release_source(
    plugin_root: pathlib.Path,
    runtime_dirs: tuple[str, ...],
    manifest_dirs: tuple[str, ...],
) -> None:
    """Fail before a swap when release roots are missing, empty, or unsafe."""
    if not os.path.lexists(plugin_root):
        raise RuntimeError(f"AXON bundle source is not a directory: {plugin_root}")
    root_mode = _checked_bundle_entry_mode(plugin_root, plugin_root)
    if not stat.S_ISDIR(root_mode):
        raise RuntimeError(f"AXON bundle source is not a directory: {plugin_root}")
    names = (*runtime_dirs, *manifest_dirs)
    if not names:
        raise RuntimeError("AXON bundle source declares no release roots")
    for name in names:
        pure = pathlib.PurePath(name)
        if (
            not name
            or pure.is_absolute()
            or len(pure.parts) != 1
            or pure.parts[0] in {".", ".."}
        ):
            raise RuntimeError(f"invalid AXON release root: {name!r}")
        source = plugin_root / name
        if not os.path.lexists(source):
            raise RuntimeError(f"missing AXON release root: {name}")
        source_mode = _checked_bundle_entry_mode(source, plugin_root)
        if not stat.S_ISDIR(source_mode):
            raise RuntimeError(f"missing AXON release root: {name}")
        pending = [source]
        has_payload = False
        while pending:
            directory = pending.pop()
            for child in directory.iterdir():
                if _is_bytecode(child.name):
                    continue
                mode = _checked_bundle_entry_mode(child, plugin_root)
                if stat.S_ISDIR(mode):
                    pending.append(child)
                else:
                    has_payload = True
        if not has_payload:
            raise RuntimeError(f"empty AXON release root: {name}") from None


def _atomic_write_text(path: pathlib.Path, value: str) -> None:
    temporary = path.parent / f".{path.name}.tmp-{uuid.uuid4().hex}"
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        _fsync_directory(path.parent)
    finally:
        with contextlib.suppress(FileNotFoundError):
            temporary.unlink()


def _operation_id() -> str:
    return f"{time.time_ns():020d}-{os.getpid()}-{uuid.uuid4().hex}"


def _hash_if_valid(
    root: pathlib.Path,
    runtime_dirs: tuple[str, ...],
    manifest_dirs: tuple[str, ...],
) -> str | None:
    if root.is_symlink() or not root.is_dir():
        return None
    try:
        return compute_source_hash(root, runtime_dirs, manifest_dirs)
    except (OSError, RuntimeError, ValueError):
        return None


def _valid_hash(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _transaction_path(bundle: pathlib.Path, operation_id: str) -> pathlib.Path:
    return bundle.parent / f".{bundle.name}.swap-{operation_id}.json"


def _write_transaction(
    bundle: pathlib.Path,
    operation_id: str,
    staging: pathlib.Path,
    backup: pathlib.Path,
    previous_hash: str | None,
    target_hash: str,
) -> pathlib.Path:
    transaction = _transaction_path(bundle, operation_id)
    payload = {
        "operationId": operation_id,
        "staging": staging.name,
        "backup": backup.name,
        "previousHash": previous_hash,
        "targetHash": target_hash,
    }
    _atomic_write_text(
        transaction,
        json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n",
    )
    return transaction


def _read_transaction(
    bundle: pathlib.Path,
    transaction: pathlib.Path,
) -> tuple[pathlib.Path, pathlib.Path, str | None, str] | None:
    try:
        payload = json.loads(transaction.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    operation_id = payload.get("operationId")
    previous_hash = payload.get("previousHash")
    target_hash = payload.get("targetHash")
    if (
        not isinstance(operation_id, str)
        or _CURRENT_OPERATION_ID.fullmatch(operation_id) is None
        or (previous_hash is not None and not _valid_hash(previous_hash))
        or not _valid_hash(target_hash)
    ):
        return None
    expected_transaction = _transaction_path(bundle, operation_id)
    expected_staging = f".{bundle.name}.refresh-{operation_id}"
    expected_backup = f".{bundle.name}.backup-{operation_id}"
    if (
        transaction != expected_transaction
        or payload.get("staging") != expected_staging
        or payload.get("backup") != expected_backup
    ):
        return None
    return (
        bundle.parent / expected_staging,
        bundle.parent / expected_backup,
        previous_hash,
        target_hash,
    )


def _read_hash_marker(hash_marker: pathlib.Path) -> str | None:
    try:
        value = hash_marker.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value if _valid_hash(value) else None


def _legacy_artifact(
    bundle: pathlib.Path,
    path: pathlib.Path,
    kind: str,
) -> bool:
    prefix = f".{bundle.name}.{kind}-"
    if not path.name.startswith(prefix):
        return False
    operation_id = path.name[len(prefix):]
    return _LEGACY_OPERATION_ID.fullmatch(operation_id) is not None


def _valid_transaction_records(
    bundle: pathlib.Path,
) -> list[tuple[pathlib.Path, pathlib.Path, pathlib.Path, str | None, str]]:
    records = []
    for transaction in sorted(
        bundle.parent.glob(f".{bundle.name}.swap-*.json"),
        reverse=True,
    ):
        parsed = _read_transaction(bundle, transaction)
        if parsed is None:
            continue
        staging, backup, previous_hash, target_hash = parsed
        records.append(
            (transaction, staging, backup, previous_hash, target_hash)
        )
    return records


def _recover_last_valid_backup(
    bundle: pathlib.Path,
    hash_marker: pathlib.Path,
    runtime_dirs: tuple[str, ...],
    manifest_dirs: tuple[str, ...],
) -> pathlib.Path | None:
    """Restore the newest transaction-owned valid backup when the live path vanished."""
    if os.path.lexists(bundle):
        return None
    for transaction, _staging, backup, previous_hash, _target_hash in (
        _valid_transaction_records(bundle)
    ):
        if previous_hash is None:
            continue
        if _hash_if_valid(backup, runtime_dirs, manifest_dirs) != previous_hash:
            continue
        backup.rename(bundle)
        _fsync_directory(bundle.parent)
        return transaction

    # Recover backups made by a pre-transaction release when their content still
    # matches the last durable marker.
    marked_hash = _read_hash_marker(hash_marker)
    if marked_hash is None:
        return None
    def modified_at(path: pathlib.Path) -> int:
        try:
            return path.lstat().st_mtime_ns
        except OSError:
            return -1

    legacy_backups = sorted(
        bundle.parent.glob(f".{bundle.name}.backup-*"),
        key=modified_at,
        reverse=True,
    )
    for backup in legacy_backups:
        if not _legacy_artifact(bundle, backup, "backup"):
            continue
        if _hash_if_valid(backup, runtime_dirs, manifest_dirs) != marked_hash:
            continue
        backup.rename(bundle)
        _fsync_directory(bundle.parent)
        return None
    return None


def _remove_path(path: pathlib.Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def _remove_stale_staging(
    bundle: pathlib.Path,
    runtime_dirs: tuple[str, ...],
    manifest_dirs: tuple[str, ...],
) -> None:
    """Remove only staging trees owned by a valid transaction record."""
    for _transaction, staging, _backup, _previous_hash, target_hash in (
        _valid_transaction_records(bundle)
    ):
        if (
            os.path.lexists(staging)
            and _hash_if_valid(staging, runtime_dirs, manifest_dirs)
            == target_hash
        ):
            _remove_path(staging)


def _cleanup_verified_transactions(
    bundle: pathlib.Path,
    installed_hash: str,
    runtime_dirs: tuple[str, ...],
    manifest_dirs: tuple[str, ...],
) -> None:
    """Delete only exact, hash-valid artifacts owned by transaction records."""
    for transaction, staging, backup, previous_hash, target_hash in (
        _valid_transaction_records(bundle)
    ):
        staging_valid = (
            not os.path.lexists(staging)
            or _hash_if_valid(staging, runtime_dirs, manifest_dirs)
            == target_hash
        )
        backup_valid = (
            not os.path.lexists(backup)
            or (
                previous_hash is not None
                and _hash_if_valid(backup, runtime_dirs, manifest_dirs)
                == previous_hash
            )
        )
        if not (staging_valid and backup_valid):
            continue
        if os.path.lexists(staging):
            _remove_path(staging)
        if os.path.lexists(backup):
            _remove_path(backup)
        transaction.unlink(missing_ok=True)

    # Pre-transaction releases used a bare UUID suffix. Clean only artifacts
    # whose strict legacy name and content match the now-verified live bundle.
    for kind in ("refresh", "backup"):
        for path in bundle.parent.glob(f".{bundle.name}.{kind}-*"):
            if (
                _legacy_artifact(bundle, path, kind)
                and _hash_if_valid(path, runtime_dirs, manifest_dirs)
                == installed_hash
            ):
                _remove_path(path)
    _fsync_directory(bundle.parent)


def _restore_owned_backup(
    bundle: pathlib.Path,
    backup: pathlib.Path,
    expected_hash: str | None,
    transaction: pathlib.Path,
    runtime_dirs: tuple[str, ...],
    manifest_dirs: tuple[str, ...],
) -> bool:
    if (
        expected_hash is None
        or _hash_if_valid(backup, runtime_dirs, manifest_dirs) != expected_hash
    ):
        return False
    if os.path.lexists(bundle):
        _remove_path(bundle)
    backup.rename(bundle)
    _fsync_directory(bundle.parent)
    transaction.unlink(missing_ok=True)
    return True


def refresh_common_bundle(
    plugin_root: pathlib.Path,
    bundle: pathlib.Path,
    runtime_dirs: tuple[str, ...] = DEFAULT_RUNTIME_DIRS,
    manifest_dirs: tuple[str, ...] = DEFAULT_MANIFEST_DIRS,
) -> bool:
    """Mirror plugin_root's runtime dirs into bundle, skipping the copy only
    when the source marker and the installed bundle content both match.

    Returns True if the bundle was (re)copied, False if the existing bundle
    was already up to date and left untouched.

    Refreshes are serialized across processes. A transaction record owns each
    unique staging/backup pair so a later process can recover a crash that
    occurred between the two directory renames.
    """
    bundle.parent.mkdir(parents=True, exist_ok=True)
    lock_path = bundle.parent / f".{bundle.name}.lock"
    hash_marker = bundle.parent / f".{bundle.name}.hash"
    with _bundle_lock(lock_path):
        _recover_last_valid_backup(
            bundle,
            hash_marker,
            runtime_dirs,
            manifest_dirs,
        )
        _validate_release_source(plugin_root, runtime_dirs, manifest_dirs)
        new_hash = compute_source_hash(plugin_root, runtime_dirs, manifest_dirs)
        installed_hash = _hash_if_valid(bundle, runtime_dirs, manifest_dirs)
        if installed_hash == new_hash:
            _fsync_staged_tree(bundle)
            _atomic_write_text(hash_marker, new_hash + "\n")
            _cleanup_verified_transactions(
                bundle,
                new_hash,
                runtime_dirs,
                manifest_dirs,
            )
            return False

        # Staging belongs to a process that no longer holds the lock. Backups are
        # retained until a replacement has been verified and its marker persisted.
        _remove_stale_staging(bundle, runtime_dirs, manifest_dirs)

        operation_id = _operation_id()
        staging = bundle.parent / f".{bundle.name}.refresh-{operation_id}"
        backup = bundle.parent / f".{bundle.name}.backup-{operation_id}"
        transaction = _transaction_path(bundle, operation_id)
        staging.mkdir()
        previous_moved = False
        try:
            for name in (*runtime_dirs, *manifest_dirs):
                source = plugin_root / name
                if os.path.lexists(source):
                    shutil.copytree(
                        source,
                        staging / name,
                        symlinks=True,
                        ignore=_ignore_bytecode,
                    )
            if _hash_if_valid(staging, runtime_dirs, manifest_dirs) != new_hash:
                raise RuntimeError("staged AXON bundle failed source-integrity verification")
            _fsync_staged_tree(staging)

            _write_transaction(
                bundle,
                operation_id,
                staging,
                backup,
                installed_hash,
                new_hash,
            )
            if os.path.lexists(bundle):
                bundle.rename(backup)
                previous_moved = True
                _fsync_directory(bundle.parent)
            try:
                staging.rename(bundle)
                _fsync_directory(bundle.parent)
            except BaseException:
                if previous_moved:
                    _restore_owned_backup(
                        bundle,
                        backup,
                        installed_hash,
                        transaction,
                        runtime_dirs,
                        manifest_dirs,
                    )
                raise

            if _hash_if_valid(bundle, runtime_dirs, manifest_dirs) != new_hash:
                raise RuntimeError("installed AXON bundle failed post-swap verification")
            _atomic_write_text(hash_marker, new_hash + "\n")
            _cleanup_verified_transactions(
                bundle,
                new_hash,
                runtime_dirs,
                manifest_dirs,
            )
            return True
        except BaseException:
            if os.path.lexists(staging):
                _remove_path(staging)
            if previous_moved:
                _restore_owned_backup(
                    bundle,
                    backup,
                    installed_hash,
                    transaction,
                    runtime_dirs,
                    manifest_dirs,
                )
            raise
