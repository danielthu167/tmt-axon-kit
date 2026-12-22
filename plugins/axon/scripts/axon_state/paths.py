"""Filesystem path resolution for the AXON state engine.

Pure path computation extracted verbatim from ``task_state.py``: locate the
control root and derive every ``.planning`` sub-path from it. Depends only on the
standard library and ``axon_state.core.check_task_id``; it must not import
``task_state`` (avoids a cycle).

**File IO exception.** Path *derivation* here does no IO beyond git rev-parse, but the
control-root pointer itself is owned by this module, so the family that reads, proves
and writes that one file lives here too: ``control_root`` and
``read_control_root_pointer`` (read), ``write_control_root_pointer``,
``register_control_root`` and ``ensure_control_root_pointer`` (write), and
``control_root_pointer``, ``absolute_git_dir``, ``git_toplevel``,
``is_linked_worktree``, ``path_present``,
``control_root_target_usable`` and ``infer_control_root_from_worktree`` (probe).
Nothing else in this module may touch the filesystem.
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import tempfile
import time

from axon_state.core import check_task_id
from axon_state.gitio import _git, _git_dir

CONTROL_ROOT_POINTER = "axon-control-root"
# Windows only: `os.replace` fails while another process holds the destination open.
POINTER_REPLACE_ATTEMPTS = 4


def git_common_dir(repo: pathlib.Path) -> pathlib.Path | None:
    """The repository's common Git dir, answered from disk when possible.

    This sits under `control_root` -> `planning_root` -> `load_state`, so it is one of
    the hottest calls in the engine: a single `ship` gate reached it ~660 times, and it
    used to spawn `git rev-parse --git-common-dir` every time (TASK-169 measured 3945
    spawns across six tests, ~26ms each).

    `gitio._git_dir()` already computes the same pair -- worktree git dir and common
    git dir -- in pure Python, handling both the `.git` directory case and the
    `gitdir:` file a linked worktree gets, including its `commondir` pointer. Ask it
    first and keep `rev-parse` only as the fallback for layouts it declines to read
    (an unreadable or malformed `.git` file), so no repository that resolved before
    stops resolving now.
    """
    # Only after proving the directory is actually there. `_git_dir` walks parents, so
    # for a path that does not exist it would happily return the ENCLOSING repository's
    # git dir -- while `git -C <missing> rev-parse` exits 128 and the old code answered
    # `None`. `task_state.py` turns that answer into `git_repository`, so the
    # difference is "this directory is a repo" about a directory that is not there.
    # Anything we cannot stat (permission denied, unreachable mount) falls through to
    # the Git fallback, which reproduces the previous behaviour exactly.
    try:
        present = repo.is_dir()
    except OSError:
        present = False
    if present:
        resolved = _git_dir(repo)
        if resolved is not None:
            return resolved[1]
    try:
        result = _git(
            repo,
            "rev-parse",
            "--git-common-dir",
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    path = pathlib.Path(value)
    return (repo / path).resolve() if not path.is_absolute() else path.resolve()


def read_control_root_pointer(pointer: pathlib.Path) -> str:
    """Pointer contents, or "" when it is absent, empty, or unreadable.

    The pointer file is **untrusted input**: it lives in `.git`, it can be edited by
    hand, and on a shared checkout it can belong to another uid. Every read degrades to
    "" so a hostile or unreadable pointer behaves exactly like an absent one, instead of
    killing an unrelated command with an unhandled `PermissionError`.
    """
    with contextlib.suppress(OSError):
        return pointer.read_text(encoding="utf-8").strip()
    return ""


def path_present(target: pathlib.Path) -> bool:
    """True unless `target` is provably absent.

    `Path.exists()` answers False for permission-denied ancestors and unreachable
    network mounts, which would let a live-but-unreachable control root read as gone --
    and that is the one condition under which the repair path overwrites a pointer. Only
    ENOENT/ENOTDIR mean "absent"; every other error means "cannot tell, hands off". A
    dangling symlink is genuinely ENOENT, which is the answer we want there.
    """
    try:
        os.stat(target)
    except FileNotFoundError:
        return False
    except NotADirectoryError:
        return False
    except OSError:
        return True
    return True


def control_root(repo: pathlib.Path) -> pathlib.Path:
    repo = repo.resolve()
    common = git_common_dir(repo)
    if common:
        # An EMPTY pointer must fall back, not resolve. `Path("")` is `Path(".")`,
        # whose `.exists()` is always true, so without this guard a truncated pointer
        # silently makes the control root the *process working directory* -- a
        # different wrong answer on every invocation.
        raw = read_control_root_pointer(common / CONTROL_ROOT_POINTER)
        if raw:
            # `path_present`, not `.exists()`: `.exists()` ignores ENOENT/ENOTDIR but
            # RAISES on EACCES, which would kill every command over a transient mount or
            # ACL problem. "Cannot tell" resolves to the named root rather than silently
            # becoming a different workspace -- callers that then fail to read
            # `.planning` are expected to say so; `doctor_data` reports that case as
            # `control_root_unreachable`.
            candidate = pathlib.Path(raw)
            if path_present(candidate):
                return candidate.resolve()
    return repo


def write_control_root_pointer(pointer: pathlib.Path, target: pathlib.Path) -> None:
    """Write the pointer atomically. A half-written pointer is worse than none.

    `write_text` truncates first, so a crash or a full disk leaves a zero-byte file --
    exactly the empty-pointer case `control_root` has to defend against. Same directory
    so `os.replace` stays on one filesystem.

    Two details that are not incidental:

    * `mkstemp` creates 0600. Every user of a shared checkout has to be able to read this
      file, so the mode is set to 0644 outright -- deliberately ignoring the umask, which
      on a umask-077 host would otherwise hide the pointer from everyone but its author.
      It names a directory; it is not a secret.
    * `os.replace` on Windows raises `PermissionError` while another process holds the
      destination open -- a concurrent `control_root()` read does exactly that -- so a
      few short retries turn a routine collision into a non-event.

    A `SIGKILL` between `mkstemp` and `replace` can leave a `.axon-control-root.XXXXXX`
    sibling behind. Accepted: it is inert, git ignores it, and reaping it would mean
    racing a concurrent writer's live temp file for no benefit.
    """
    handle, tmp = tempfile.mkstemp(dir=str(pointer.parent),
                                   prefix=f".{CONTROL_ROOT_POINTER}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(str(target) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o644)
        for attempt in range(POINTER_REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, pointer)
                return
            except PermissionError:
                if attempt == POINTER_REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(0.05)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def register_control_root(repo: pathlib.Path) -> None:
    common = git_common_dir(repo)
    if common:
        write_control_root_pointer(common / CONTROL_ROOT_POINTER, repo.resolve())


def control_root_pointer(repo: pathlib.Path) -> pathlib.Path | None:
    """Path of the pointer file, or None when the git common dir is unresolvable.

    The pointer lives in the **shared** git dir, so one file serves the primary
    checkout and every linked worktree.
    """
    common = git_common_dir(repo)
    return (common / CONTROL_ROOT_POINTER) if common else None


def absolute_git_dir(repo: pathlib.Path) -> pathlib.Path | None:
    """This checkout's *own* git dir, as opposed to the shared one."""
    try:
        result = _git(repo, "rev-parse", "--absolute-git-dir", check=False)
    except OSError:
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return pathlib.Path(result.stdout.strip()).resolve()


def git_toplevel(repo: pathlib.Path) -> pathlib.Path | None:
    """The work-tree root of ``repo``'s checkout, or None when git cannot say."""
    try:
        result = _git(repo, "rev-parse", "--show-toplevel", check=False)
    except OSError:
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return pathlib.Path(result.stdout.strip()).resolve()


def is_linked_worktree(repo: pathlib.Path) -> bool:
    """True only for a `git worktree add` checkout.

    The tempting shortcut -- "``.git`` is a file" -- is a **proxy, and a wrong one**: a
    submodule and a ``--separate-git-dir`` checkout also have a ``.git`` file while being
    perfectly ordinary primary checkouts with their own self-contained git dir. Using the
    shortcut to gate registration made `init` impossible in both layouts.

    A linked worktree is the only case where the checkout's own git dir differs from the
    shared common dir, so compare them directly. Costs a `git rev-parse`, which is why
    callers on a hot path check the cheap conditions first.

    **Fails open**: "cannot tell" (git absent, adapter blocked, repo gone) answers False,
    same as "definitely not linked". Every caller must therefore have a second reason to
    be safe -- at the write sites that reason is that nothing can be written without a
    resolvable common dir, and at the message sites a wrong vantage costs only wording.
    """
    own = absolute_git_dir(repo)
    common = git_common_dir(repo)
    return own is not None and common is not None and own != common


def control_root_target_usable(target: pathlib.Path) -> bool:
    """True when ``target`` can actually serve as a control root."""
    with contextlib.suppress(OSError):
        return (target / ".planning" / "state.json").exists()
    return False


def ensure_control_root_pointer(repo: pathlib.Path) -> bool:
    """Register the control-root pointer when it is provably missing. Heal-forward.

    ``register_control_root`` used to be called only from ``init``, so a workspace
    created before the pointer existed never got one. From the primary checkout the
    ``control_root`` fallback (``return repo``) is right by accident, but from a linked
    worktree it resolves ``.planning`` to ``<worktree>/.planning`` -- which never exists,
    so every ledger read (the ``docs-debt`` escape hatch above all) silently comes back
    empty.

    Writing the pointer is only safe where the answer is provable, so this refuses
    unless **all** of the following hold, ordered cheapest-first so the overwhelmingly
    common case -- ordinary checkout, pointer already there -- costs two stat calls and
    no subprocess at all:

    1. no pointer exists yet (an existing one, including a deliberate ``--control-path``
       pointer, is never overwritten here);
    2. ``repo`` holds ``.planning/state.json`` -- proof it really is the control root,
       and what keeps ``--control-path`` mode (where the primary checkout deliberately
       has no ``.planning``) untouched;
    3. ``repo`` is not a linked worktree -- one must never register *itself*, which would
       cement the wrong root into the shared git dir for every worktree at once;
    4. ``repo`` is the checkout's work-tree root. This heal runs unattended on every CLI
       invocation against whatever ``--repo`` it is handed, so a mis-typed path into a
       *subdirectory* that happens to hold planning state must not silently rewrite shared
       `.git` state for the whole repository. Registering a subdirectory is a thing
       ``init --repo <subdir>`` may do deliberately; it is not a thing to infer.

    Returns True only when a pointer was written. Never raises.
    """
    with contextlib.suppress(OSError):
        repo = repo.resolve()
        git_dir = repo / ".git"
        # Fast path for the ordinary layout: `.git` is a directory and holds the pointer,
        # so we are done without asking git anything.
        if git_dir.is_dir() and (git_dir / CONTROL_ROOT_POINTER).exists():
            return False
        # Still free, and it short-circuits every checkout that has nothing to register --
        # including a submodule or `--separate-git-dir` repo that merely has no planning
        # state, which must not cost a subprocess on every command.
        if not control_root_target_usable(repo):
            return False
        common = git_common_dir(repo)
        if common is None or (common / CONTROL_ROOT_POINTER).exists():
            return False
        if is_linked_worktree(repo):
            return False
        if git_toplevel(repo) != repo:
            return False
        # `common` is already resolved -- write through it rather than calling
        # `register_control_root`, which would spawn another `git rev-parse`.
        write_control_root_pointer(common / CONTROL_ROOT_POINTER, repo)
        return True
    return False


def infer_control_root_from_worktree(repo: pathlib.Path) -> pathlib.Path | None:
    """Derive the control root from anywhere in the workspace, or None if unprovable.

    This is the *repair target*: what a pointer would be given if one were written
    now. It works from a linked worktree -- exactly where a missing pointer bites, so
    repair has to be possible there -- and, because the common dir of a primary
    checkout is its own ``.git``, it returns that checkout when called from there.
    ``doctor`` uses "does this return something" as its test for whether a pointer
    fault is repairable at all, which is why the answer must be the same one
    ``doctor --fix`` would write.

    The shared git dir of a normal layout is ``<primary-checkout>/.git``; that
    checkout is the control root when it holds ``.planning/state.json``. Anything
    else (a bare repo, a separate git dir, a checkout without planning state) is
    unprovable and returns None -- fail closed rather than guess a root.
    """
    with contextlib.suppress(OSError):
        common = git_common_dir(repo)
        if common is None or common.name != ".git":
            return None
        candidate = common.parent.resolve()
        return candidate if control_root_target_usable(candidate) else None
    return None


def planning_root(repo: pathlib.Path) -> pathlib.Path:
    return control_root(repo) / ".planning"


def state_path(repo: pathlib.Path) -> pathlib.Path:
    return planning_root(repo) / "state.json"


def config_path(repo: pathlib.Path) -> pathlib.Path:
    # Per-repo ship/default-branch config. Read by the ship/finishing skills and,
    # since the default-branch work, by the engine for the canonical default branch.
    return planning_root(repo) / "config.json"

def task_dir(repo: pathlib.Path, task_id: str) -> pathlib.Path:
    return planning_root(repo) / "tasks" / check_task_id(task_id)


def archive_path(repo: pathlib.Path, task_id: str) -> pathlib.Path:
    return planning_root(repo) / "archive" / f"{check_task_id(task_id)}.json"


def project_root(repo: pathlib.Path) -> pathlib.Path:
    return planning_root(repo) / "project"


def policy_path(repo: pathlib.Path) -> pathlib.Path:
    return project_root(repo) / "policy.json"
