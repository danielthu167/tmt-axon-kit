"""Git + subprocess helpers for the AXON state engine.

Pure, low-coupling primitives extracted verbatim from ``task_state.py`` so the
façade can shrink without any behaviour change. Depends only on the standard
library and ``axon_state.core.fail``; it must not import ``task_state`` (avoids a
cycle) or touch planning/state paths.

Security boundary: inherited environment, PATH entries, and pre-existing
repository configuration are untrusted and are scrubbed or shadowed below.
AXON is not an OS sandbox; the repository's ``.git`` metadata must remain stable
for the duration of one ``_git`` call. An active same-UID process can replace
config, refs, the index, or objects after validation and is outside this
boundary. Closing that race requires process isolation or a non-executing Git
library, not advisory locks or post-execution fingerprints.
"""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import urllib.parse
from typing import Any

from axon_state.core import fail


# These command-scope values are the non-negotiable floor for every engine Git
# invocation. Repository-specific command keys (for example
# ``remote.origin.uploadpack`` or ``filter.lfs.process``) are discovered below
# and shadowed at command scope as well.
_GIT_HERMETIC_OVERRIDES = [
    "-c", "core.fsmonitor=false",
    "-c", f"core.hooksPath={os.devnull}",
    "-c", f"core.alternateRefsCommand={os.devnull}",
    "-c", f"core.askPass={os.devnull}",
    "-c", "core.pager=cat",
    "-c", f"core.editor={os.devnull}",
    "-c", f"sequence.editor={os.devnull}",
    "-c", "credential.helper=",
    "-c", "credential.interactive=false",
    "-c", "diff.external=",
    "-c", "interactive.diffFilter=",
    "-c", "commit.gpgsign=false",
    "-c", "tag.gpgsign=false",
    "-c", "push.gpgsign=false",
    "-c", "merge.verifySignatures=false",
    "-c", "log.showSignature=false",
    "-c", "format.pretty=medium",
    "-c", f"gpg.program={os.devnull}",
    "-c", f"gpg.openpgp.program={os.devnull}",
    "-c", f"gpg.x509.program={os.devnull}",
    "-c", f"gpg.ssh.program={os.devnull}",
    "-c", f"gpg.ssh.defaultKeyCommand={os.devnull}",
    "-c", "http.proxy=",
    "-c", "https.proxy=",
    "-c", "fetch.recurseSubmodules=false",
    "-c", "submodule.recurse=false",
    "-c", "push.recurseSubmodules=no",
    "-c", "maintenance.auto=false",
    "-c", "gc.auto=0",
    "-c", "help.autoCorrect=never",
    "-c", "protocol.allow=never",
    "-c", "protocol.file.allow=always",
    "-c", "protocol.http.allow=always",
    "-c", "protocol.https.allow=always",
    "-c", "protocol.ssh.allow=always",
    "-c", "protocol.git.allow=never",
    "-c", "protocol.ext.allow=never",
    "-c", "safe.bareRepository=all",
]


_PROXY_ENV = {
    "ALL_PROXY",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
}
_SAFE_PROTOCOLS = {"file", "http", "https", "ssh"}
_IDENTITY_GIT_ENV = {
    "GIT_AUTHOR_DATE",
    "GIT_AUTHOR_EMAIL",
    "GIT_AUTHOR_NAME",
    "GIT_COMMITTER_DATE",
    "GIT_COMMITTER_EMAIL",
    "GIT_COMMITTER_NAME",
}


def _path_under(path: pathlib.Path, root: pathlib.Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except (OSError, ValueError):
        return False


# TASK-169. The PATH scrub below is correct but was recomputed from scratch on every
# single Git call -- three times, in fact (`_trusted_executable("git")`,
# `_safe_ssh_command` -> `_trusted_executable("ssh")`, and `_safe_path`), each walking
# every PATH entry against every untrusted root. Measured on six `ShipGateTest` cases:
# 1,047,370 `_path_under` calls, 44s in `pathlib.relative_to`, ~11ms of pure overhead
# per Git call.
#
# The answer depends on exactly three things: `cwd`, the `PATH` environment variable,
# and which ancestors of `cwd` are repositories. The first two are in the key. The
# third is filesystem state, so `_git` drops the whole memo after any command that can
# bring a repository into existence (see `_TOPOLOGY_COMMANDS`).
#
# What this deliberately does NOT defend against is another process creating a `.git`
# under `cwd` mid-command. That is already outside the engine's stated trust boundary
# (`skills/task-state/references/engine-and-git.md` § Git subprocess trust boundary: a concurrent process
# running as the same user is not covered), so the memo widens no window that was
# closed before.
_PATH_SCRUB_CACHE: dict[tuple, object] = {}
_MISSING = object()
# Git commands that can turn a directory into a repository (or take one apart), i.e.
# change the only cache input that is not part of the key. `worktree` and `submodule`
# are split by subcommand on purpose: `worktree list` is a query that
# `git_worktree_entries` runs on ordinary workflow paths, and treating the whole verb
# as a mutation would throw the memo away over and over for a read.
_TOPOLOGY_COMMANDS = frozenset({"init", "clone"})
# Listed the other way round — the subcommands known NOT to change topology. An
# unrecognised or absent subcommand therefore invalidates: guessing "harmless" about a
# verb nobody enumerated is what leaves a stale deny-list behind.
_TOPOLOGY_SAFE_SUBCOMMANDS = {
    "worktree": frozenset({"list"}),
    "submodule": frozenset({"status", "summary"}),
}


def _changes_repository_topology(args: tuple[str, ...]) -> bool:
    if not args:
        return False
    if args[0] in _TOPOLOGY_COMMANDS:
        return True
    safe = _TOPOLOGY_SAFE_SUBCOMMANDS.get(args[0])
    if safe is None:
        return False
    following = [arg for arg in args[1:] if not arg.startswith("-")]
    return not following or following[0] not in safe


def reset_path_scrub_cache() -> None:
    """Drop the PATH-scrub memo. Called by `_git` and by tests."""
    _PATH_SCRUB_CACHE.clear()


def _untrusted_roots(cwd: pathlib.Path) -> frozenset[pathlib.Path]:
    # Frozen, not a live set: this is the deny-list the whole PATH scrub rests on, and
    # handing out the cached object would let one caller's mutation rewrite it for
    # every later call in the process.
    key = ("roots", str(cwd))
    cached = _PATH_SCRUB_CACHE.get(key, _MISSING)
    if cached is not _MISSING:
        return cached  # type: ignore[return-value]
    roots = {
        pathlib.Path(tempfile.gettempdir()).resolve(),
        pathlib.Path("/tmp").resolve(),
        pathlib.Path("/private/tmp").resolve(),
    }
    resolved = cwd.resolve()
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            roots.add(candidate)
    frozen = frozenset(roots)
    _PATH_SCRUB_CACHE[key] = frozen
    return frozen


def _trusted_executable(name: str, cwd: pathlib.Path) -> str | None:
    """Resolve a host tool without accepting a repo/tmp PATH shadow."""
    key = ("exe", name, str(cwd), os.environ.get("PATH", ""))
    cached = _PATH_SCRUB_CACHE.get(key, _MISSING)
    if cached is not _MISSING:
        return cached  # type: ignore[return-value]
    resolved_executable = _resolve_trusted_executable(name, cwd)
    _PATH_SCRUB_CACHE[key] = resolved_executable
    return resolved_executable


def _resolve_trusted_executable(name: str, cwd: pathlib.Path) -> str | None:
    roots = _untrusted_roots(cwd)
    for directory in os.get_exec_path():
        if not directory or not os.path.isabs(directory):
            continue
        candidate = shutil.which(name, path=directory)
        if not candidate:
            continue
        lexical = pathlib.Path(candidate).absolute()
        resolved = lexical.resolve()
        try:
            mode = resolved.stat().st_mode
        except OSError:
            continue
        if not stat.S_ISREG(mode) or not os.access(resolved, os.X_OK):
            continue
        if any(
            _path_under(lexical, root) or _path_under(resolved, root)
            for root in roots
        ):
            continue
        return str(resolved)
    return None


def _safe_ssh_command(cwd: pathlib.Path) -> str:
    key = ("ssh", str(cwd), os.environ.get("PATH", ""))
    cached = _PATH_SCRUB_CACHE.get(key, _MISSING)
    if cached is not _MISSING:
        return cached  # type: ignore[return-value]
    command = _build_safe_ssh_command(cwd)
    _PATH_SCRUB_CACHE[key] = command
    return command


def _build_safe_ssh_command(cwd: pathlib.Path) -> str:
    ssh = _trusted_executable("ssh", cwd)
    if not ssh:
        return os.devnull
    # Do not inherit ~/.ssh/config: ProxyCommand/LocalCommand can execute
    # arbitrary programs even after Git's own core.sshCommand is shadowed.
    return " ".join(
        (
            shlex.quote(ssh),
            "-F",
            # Not os.devnull: Git for Windows' ssh cannot open `nul`, while both it
            # and Windows OpenSSH accept this spelling.
            "/dev/null",
            "-oBatchMode=yes",
            "-oPermitLocalCommand=no",
            "-oProxyCommand=none",
        )
    )


def _safe_path(cwd: pathlib.Path) -> str:
    key = ("path", str(cwd), os.environ.get("PATH", ""))
    cached = _PATH_SCRUB_CACHE.get(key, _MISSING)
    if cached is not _MISSING:
        return cached  # type: ignore[return-value]
    value = _build_safe_path(cwd)
    _PATH_SCRUB_CACHE[key] = value
    return value


def _build_safe_path(cwd: pathlib.Path) -> str:
    roots = _untrusted_roots(cwd)
    directories: list[str] = []
    seen: set[str] = set()
    for raw in os.get_exec_path():
        if not raw or not os.path.isabs(raw):
            continue
        resolved = pathlib.Path(raw).resolve()
        if any(_path_under(resolved, root) for root in roots):
            continue
        value = str(resolved)
        if value not in seen:
            seen.add(value)
            directories.append(value)
    return os.pathsep.join(directories)


def _hermetic_git_env(cwd: pathlib.Path) -> dict[str, str]:
    env = dict(os.environ)
    identity = {
        name: value
        for name, value in env.items()
        if name in _IDENTITY_GIT_ENV
    }
    for name in tuple(env):
        upper = name.upper()
        if (
            upper.startswith("GIT_")
            or upper in _PROXY_ENV
        ):
            env.pop(name, None)
    env.update(identity)
    env.update(
        {
            "LC_ALL": "C",
            "LANGUAGE": "C",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": os.devnull,
            "SSH_ASKPASS": os.devnull,
            "GIT_EDITOR": os.devnull,
            "GIT_SEQUENCE_EDITOR": os.devnull,
            "GIT_PAGER": "cat",
            "GIT_ALLOW_PROTOCOL": ":".join(sorted(_SAFE_PROTOCOLS)),
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_PROTOCOL_FROM_USER": "0",
            "GIT_SSH_COMMAND": _safe_ssh_command(cwd),
            "GIT_SSH_VARIANT": "ssh",
            "PATH": _safe_path(cwd),
        }
    )
    return env


def _git_dir(cwd: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path] | None:
    """Return (worktree git dir, common git dir) without spawning Git."""
    resolved = cwd.resolve()
    for root in (resolved, *resolved.parents):
        dot_git = root / ".git"
        if dot_git.is_dir():
            return dot_git.resolve(), dot_git.resolve()
        if dot_git.is_file():
            try:
                declaration = dot_git.read_text(encoding="utf-8").strip()
            except OSError:
                return None
            if not declaration.lower().startswith("gitdir:"):
                return None
            raw = declaration.split(":", 1)[1].strip()
            git_dir = pathlib.Path(raw)
            if not git_dir.is_absolute():
                git_dir = dot_git.parent / git_dir
            git_dir = git_dir.resolve()
            common_dir = git_dir
            common_pointer = git_dir / "commondir"
            if common_pointer.is_file():
                try:
                    raw_common = common_pointer.read_text(encoding="utf-8").strip()
                    common_dir = pathlib.Path(raw_common)
                    if not common_dir.is_absolute():
                        common_dir = git_dir / common_dir
                    common_dir = common_dir.resolve()
                except OSError:
                    return None
            return git_dir, common_dir
        if (root / "HEAD").is_file() and (root / "config").is_file():
            return root, root
    return None


def _worktree_root(cwd: pathlib.Path) -> pathlib.Path | None:
    resolved = cwd.resolve()
    for root in (resolved, *resolved.parents):
        if (root / ".git").exists():
            return root
        if (root / "HEAD").is_file() and (root / "config").is_file():
            return None
    # `git init` runs before .git exists; anchoring core.worktree to its -C
    # directory is the safe and intended interpretation.
    return resolved


def _command_scope_overrides(cwd: pathlib.Path, env: dict[str, str]) -> list[str]:
    overrides = [
        *_GIT_HERMETIC_OVERRIDES,
        "-c",
        f"core.sshCommand={env['GIT_SSH_COMMAND']}",
    ]
    worktree = _worktree_root(cwd)
    if worktree is not None:
        overrides.extend(("-c", f"core.worktree={worktree}"))
    return overrides


def _effective_config_names(
    executable: str,
    cwd: pathlib.Path,
    env: dict[str, str],
    overrides: list[str],
) -> set[str]:
    """Ask Git's own parser for local/include/worktree key names, safely.

    `git config --list` never runs helpers, filters, hooks, transport, editors,
    or pagers. Using Git's parser avoids gaps around continuation syntax,
    includeIf matching and included path expansion.
    """
    if _git_dir(cwd) is None:
        return set()
    result = subprocess.run(
        [
            executable,
            "--no-pager",
            "-C",
            str(cwd),
            *overrides,
            "config",
            "--includes",
            "--null",
            "--name-only",
            "--show-scope",
            "--list",
        ],
        text=True,
        capture_output=True,
        check=False,
        env=env,
        timeout=5,
    )
    if result.returncode != 0:
        raise OSError(
            "cannot safely parse repository Git config: "
            + (result.stderr.strip() or f"exit {result.returncode}")
        )
    fields = [field for field in result.stdout.split("\0") if field]
    if len(fields) % 2:
        raise OSError("cannot safely parse scoped repository Git config")
    return {
        name
        for scope, name in zip(fields[0::2], fields[1::2])
        if scope in {"local", "worktree"}
    }


def _dynamic_config_overrides(config_names: set[str]) -> list[str]:
    """Shadow subsection-specific executable settings from local/includes."""
    overrides: list[str] = []
    seen: set[str] = set()
    for key in config_names:
        low = key.lower()
        replacement: str | None = None
        if low.startswith("filter.") and low.rsplit(".", 1)[-1] in {
            "clean",
            "smudge",
            "process",
        }:
            replacement = ""
        elif low.startswith("diff.") and low.rsplit(".", 1)[-1] in {
            "command",
            "textconv",
        }:
            replacement = ""
        elif low.startswith("merge.") and low.endswith(".driver"):
            replacement = os.devnull
        elif low.startswith("credential.") and low.endswith(".helper"):
            replacement = ""
        elif low.startswith("remote.") and low.rsplit(".", 1)[-1] in {
            "proxy",
            "proxyauthmethod",
            "vcs",
        }:
            replacement = ""
        elif low.startswith("url.") and low.rsplit(".", 1)[-1] in {
            "insteadof",
            "pushinsteadof",
        }:
            replacement = "axon-disabled://"
        elif low.startswith("protocol.") and low.endswith(".allow"):
            parts = low.split(".")
            protocol = parts[1] if len(parts) == 3 else ""
            replacement = "always" if protocol in _SAFE_PROTOCOLS else "never"
        elif low.startswith("pager."):
            replacement = "false"
        elif low.startswith(("http.", "https.")) and low.endswith("proxy"):
            replacement = ""
        elif low.startswith("gpg.") and (
            low.endswith(".program") or low == "gpg.program"
        ):
            replacement = os.devnull
        elif low.startswith(("difftool.", "mergetool.", "browser.", "tar.")) and (
            low.endswith((".cmd", ".path", ".command"))
        ):
            replacement = os.devnull
        elif low.startswith("submodule.") and low.endswith(".update"):
            replacement = "checkout"
        if replacement is None or low in seen:
            continue
        seen.add(low)
        overrides.extend(("-c", f"{key}={replacement}"))
    return overrides


def _safe_git_args(cwd: pathlib.Path, args: tuple[str, ...]) -> list[str]:
    result = list(args)
    if not result:
        return result
    subcommand = result[0]
    if subcommand in {"diff", "log", "show"}:
        result[1:1] = ["--no-ext-diff", "--no-textconv"]
    elif subcommand in {"fetch", "pull", "ls-remote"}:
        # A remote.<name>.uploadpack value is a multi-valued execution surface
        # where another `-c` entry does not replace the earlier value. The
        # porcelain option has final precedence. Its value names a helper on the
        # remote end, so an absolute local path would break portable SSH/HTTP
        # remotes. File transports remain protected by the hermetic local PATH.
        result.insert(1, "--upload-pack=git-upload-pack")
    elif subcommand == "push":
        # Like upload-pack above, this is resolved on the remote end. Keep the
        # standard portable name; the hermetic PATH protects local transports.
        result.insert(1, "--receive-pack=git-receive-pack")
    elif subcommand == "commit":
        result.insert(1, "--no-gpg-sign")
    elif subcommand == "merge":
        result[1:1] = ["--no-gpg-sign", "--no-verify-signatures", "--no-edit"]
    elif subcommand == "tag":
        result.insert(1, "--no-sign")
    return result


def _blocked_git_result(
    command: list[str],
    *,
    check: bool,
    detail: str,
) -> subprocess.CompletedProcess:
    result = subprocess.CompletedProcess(
        command,
        128,
        stdout="",
        stderr="axon: blocked unsafe Git configuration: " + detail,
    )
    if check:
        raise subprocess.CalledProcessError(
            result.returncode,
            command,
            output=result.stdout,
            stderr=result.stderr,
        )
    return result


def _network_config_is_unsafe(config_names: set[str]) -> bool:
    for key in config_names:
        low = key.lower()
        if (
            (
                low.startswith("url.")
                and low.rsplit(".", 1)[-1] in {"insteadof", "pushinsteadof"}
            )
            or low == "core.gitproxy"
            or (low.startswith("remote.") and low.endswith(".vcs"))
        ):
            return True
    return False


def _repository_routing_config_is_unsafe(config_names: set[str]) -> bool:
    unsafe = {
        "core.alternaterefscommand",
        "core.worktree",
    }
    return any(key.lower() in unsafe for key in config_names)


def _git(
    cwd: pathlib.Path,
    *args: str,
    check: bool = True,
    input: str | None = None,
    index_file: pathlib.Path | str | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """Run engine Git without inheriting executable behavior from user state.

    `index_file` trỏ Git sang một index tạm do engine tự cấp. Đây là khe DUY
    NHẤT được phép đặt biến `GIT_*` sau khi môi trường đã bị scrub, và nó chỉ
    nhận một đường dẫn — không mở đường cho biến nào khác. Cần nó để dựng cây
    commit mà không đụng index thật của người dùng."""
    if _changes_repository_topology(args):
        # This call can make a directory become (or stop being) a repository, which is
        # the one input to `_untrusted_roots` that is not in the PATH-scrub cache key.
        # Drop the memo on both sides: before, so this call itself sees current state;
        # after, so nothing later answers from a pre-`init` view of the filesystem.
        reset_path_scrub_cache()
        try:
            return _git_scrubbed(cwd, *args, check=check, input=input,
                                 index_file=index_file, timeout=timeout)
        finally:
            reset_path_scrub_cache()
    return _git_scrubbed(cwd, *args, check=check, input=input, index_file=index_file,
                         timeout=timeout)


def _git_scrubbed(
    cwd: pathlib.Path,
    *args: str,
    check: bool = True,
    input: str | None = None,
    index_file: pathlib.Path | str | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    cwd = cwd.resolve()
    executable = _trusted_executable("git", cwd)
    if not executable:
        raise FileNotFoundError("trusted git executable not found outside repo/tmp")
    env = _hermetic_git_env(cwd)
    if index_file is not None:
        env["GIT_INDEX_FILE"] = str(index_file)
    overrides = _command_scope_overrides(cwd, env)
    base_command = [
        executable,
        "--no-pager",
        "-C",
        str(cwd),
        *overrides,
    ]
    try:
        config_names = _effective_config_names(executable, cwd, env, overrides)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _blocked_git_result(
            [*base_command, *args],
            check=check,
            detail=str(exc),
        )
    if _repository_routing_config_is_unsafe(config_names):
        return _blocked_git_result(
            [*base_command, *args],
            check=check,
            detail="repository worktree or alternate-refs command override",
        )
    if args and args[0] in {"fetch", "pull", "push", "ls-remote"} \
            and _network_config_is_unsafe(config_names):
        return _blocked_git_result(
            [*base_command, *args],
            check=check,
            detail="URL rewrite, Git proxy, or remote VCS helper",
        )
    command = [
        *base_command,
        *_dynamic_config_overrides(config_names),
        *_safe_git_args(cwd, args),
    ]
    try:
        return subprocess.run(
            command,
            text=True,
            capture_output=True,
            check=check,
            env=env,
            input=input,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        result = subprocess.CompletedProcess(
            command, 124, stdout="",
            stderr=f"axon: git {args[0] if args else ''} timed out after {timeout:g}s")
        if check:
            raise subprocess.CalledProcessError(
                result.returncode, command, output=result.stdout, stderr=result.stderr)
        return result


_SANDBOX_DENIAL_PATTERNS = (
    "operation not permitted",
    "eperm",
    "permission denied",
    "sandbox denied",
    "denied by sandbox",
    "sandbox violation",
    "read-only file system",
    "denied by seccomp",
)
_NETWORK_FAILURE_PATTERNS = (
    "could not resolve host",
    "name resolution",
    "network is unreachable",
    "could not connect",
    "failed to connect",
    "connection timed out",
    "operation timed out",
    "connection refused",
    "ssl_error",
    "temporary failure",
    "no route to host",
)


def classify_subprocess_failure(returncode: int, stderr: str) -> str:
    """Classify a non-zero subprocess result into one of three host-agnostic buckets.

    'sandbox_denied' — the host sandbox blocked the syscall (permission/EPERM/read-only).
    'network'        — the operation could not reach the network (offline/DNS/timeout).
    'genuine'        — a real logical error (bad auth, missing ref, existing branch, ...).

    Reads only returncode + stderr; never inspects or guesses the host. stderr is expected
    under LC_ALL=C so patterns match untranslated messages (see _git hermetic env).
    """
    text = (stderr or "").lower()
    if re.search(r"permission denied \([^)]*\bpublickey\b[^)]*\)", text):
        return "genuine"
    if any(p in text for p in _SANDBOX_DENIAL_PATTERNS):
        return "sandbox_denied"
    if any(p in text for p in _NETWORK_FAILURE_PATTERNS):
        return "network"
    return "genuine"


def sandbox_remediation_hint(kind: str, genuine_hint: str) -> str:
    """Build a host-agnostic remediation line for a classified failure."""
    if kind == "sandbox_denied":
        return ("thao tác bị chặn — có thể do sandbox của host. Cho phép thao tác này "
                "hoặc chạy ngoài sandbox rồi thử lại. Nếu vẫn lỗi: " + genuine_hint)
    if kind == "network":
        return ("không truy cập được mạng — có thể offline hoặc sandbox chặn network. "
                "Bật network / chạy ngoài sandbox rồi thử lại. Nếu vẫn lỗi: " + genuine_hint)
    return genuine_hint


def git_provider_for_remote(remote: str,
                            declared: str | None = None) -> tuple[str, str]:
    """(provider, host) cho một remote — không bao giờ từ chối.

    Trước đây hàm này `fail` với mọi host ngoài gitlab.com/github.com, và nó bị gọi
    từ đường đặt tên branch lúc `create`. Hệ quả: repo dùng bare repo cục bộ hoặc
    GitLab self-hosted không tạo nổi task. `local` là câu trả lời trung thực cho
    "không có forge nào để hỏi", không phải một lỗi.

    `declared` là `git.provider` trong `.planning/config.json`. Nó chỉ được dùng
    khi dò tự động KHÔNG nhận ra host — đó là cách duy nhất nhận diện self-hosted.
    Cho nó thắng cả một host đã nhận ra sẽ giết guard "provider/host không khớp
    remote": khai `gitlab` cho một remote `github.com` khiến hai vế cùng ra
    `gitlab`, guard so thấy bằng nhau, và AXON đi gọi `glab` vào GitHub. Không có
    host thì lời khai cũng không dựng ra được một forge không tồn tại.
    """
    remote = remote.strip()
    host = ""
    if "://" in remote:
        parsed = urllib.parse.urlparse(remote)
        host = parsed.hostname or ""
    else:
        match = re.match(r"^[^@\s]+@([^:\s]+):.+$", remote)
        if match:
            host = match.group(1)
    host = host.lower()
    if host == "gitlab.com":
        return "gitlab", host
    if host == "github.com":
        return "github", host
    if declared in {"gitlab", "github"} and host:
        return declared, host
    return "local", host


def normalize_account_segment(account: Any) -> str:
    value = str(account).strip() if account is not None else ""
    if (not value or value in {".", ".."} or "/" in value or "\\" in value
            or any(ch.isspace() for ch in value)):
        fail("authenticated git account is not safe for branch naming")
    return value
