#!/usr/bin/env python3
"""API credential sources and explicit, sanitized readiness checks."""
from __future__ import annotations

import os
import re
import argparse
import contextlib
import fnmatch
import hashlib
import json
from pathlib import Path, PurePosixPath
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import urllib.error
import urllib.request

DEFAULT_KEY_SOURCE = "env:ANTHROPIC_API_KEY"
_SOURCE_RE = re.compile(r"env:([A-Za-z_][A-Za-z0-9_]*)", re.ASCII)


def valid_key_source(source) -> bool:
    return isinstance(source, str) and _SOURCE_RE.fullmatch(source) is not None


_ARTIFACT_RE = re.compile(r"[A-Za-z0-9._*?/\-]+", re.ASCII)


def artifact_patterns(value) -> tuple:
    """Project-declared generated paths (comma-separated gitignore patterns), else ()."""
    return tuple(value.split(",")) if valid_artifacts(value) else ()


def valid_artifacts(value) -> bool:
    if not isinstance(value, str) or not value:
        return False
    for pattern in value.split(","):
        parts = PurePosixPath(pattern.rstrip("/")).parts
        if (not _ARTIFACT_RE.fullmatch(pattern) or pattern.startswith("/") or not parts
                or ".." in parts or any(p.lower() in _HIDDEN for p in parts)):
            return False
    return True


def read_key(source) -> str | None:
    """Read only a named environment variable; reject empty or malformed values."""
    if not valid_key_source(source):
        return None
    value = os.environ.get(source[4:])
    if not value or any(ord(ch) < 33 or ord(ch) > 126 for ch in value):
        return None
    return value


def _models_probe(key: str) -> bool:
    request = urllib.request.Request("https://api.anthropic.com/v1/models?limit=1",
                                     headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            if response.status == 200:
                return True
            if response.status in (401, 403):
                return False
            raise RuntimeError("API service unavailable")
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            return False
        raise RuntimeError("API service unavailable") from None


def key_status(source=DEFAULT_KEY_SOURCE, live=False, *, probe=None) -> dict:
    """Report metadata only. Network access requires an explicit live request."""
    valid = valid_key_source(source)
    result = {"source": source if valid else None, "present": False, "status": "malformed",
              "check": "live" if live else "local", "reason": "invalid API key source; use env:NAME"}
    if not valid:
        return result
    raw = os.environ.get(source[4:])
    key = read_key(source)
    result["present"] = raw is not None and raw != ""
    if key is None:
        status = "unset" if raw is None else "empty" if raw == "" else "malformed"
        reason = f"API key is {status}"
        if status in ("unset", "empty"):
            reason += (f": {source} has {'no value' if status == 'unset' else 'an empty value'}; "
                       "export it, or point AXON at the variable that holds the key: "
                       "cloud set --field apikey --value env:<NAME> --host <id> --global")
        result.update(status=status, reason=reason)
        return result
    result.update(status="present", reason=None)
    if live:
        try:
            accepted = (probe or _models_probe)(key)
            result.update(status="ok" if accepted else "rejected",
                          reason=None if accepted else "API credential check was rejected")
        except Exception:
            result.update(status="unreachable", reason="API credential check could not reach the service")
    return result


class RunProblem(ValueError):
    """An intentionally sanitized refusal; never carry process output here."""
    def __init__(self, check, detail, code=2):
        self.check, self.detail, self.code = check, detail, code


_HIDDEN = {".planning", ".git", ".aws", ".ssh", ".claude", ".codex", ".agents",
           ".azure", ".gcloud", ".config", ".docker", ".kube"}
_CREDENTIALS = {"credentials", "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml",
                ".netrc", ".npmrc", ".pypirc", ".git-credentials", ".gitconfig", "id_rsa", "id_ed25519",
                "service-account.json", "application_default_credentials.json", ".envrc", ".vault-token"}
_ARTIFACTS = ("node_modules/", ".venv/", "venv/", "__pycache__/", ".pytest_cache/", ".mypy_cache/",
              ".ruff_cache/", ".next/", ".cache/", ".worktrees/", "build/", "dist/", "coverage/",
              "htmlcov/", "target/", ".coverage", "*.pyc")


def _sensitive(name):
    parts = PurePosixPath(name).parts
    if not parts or name.startswith("/") or any(p in ("..", ".") for p in parts):
        return True
    for part in parts:
        lower = part.lower()
        if lower in _HIDDEN or lower in _CREDENTIALS or lower.endswith((".pem", ".p12", ".pfx", ".key")):
            return True
        if lower == ".env" or lower.startswith(".env."):
            if not lower.endswith((".example", ".template", ".sample")):
                return True
    return False


def _environment(home, tmp, key_source, key):
    """Start from an allowlist so auth, Git and provider settings cannot leak."""
    source_name = key_source[4:]
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL")
           if k in os.environ and k != source_name and os.environ[k] != key}
    env.update(HOME=str(home), TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp),
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ATTR_NOSYSTEM="1")
    if key in env.values():
        raise RunProblem("readiness", "the selected API credential conflicts with required runner environment values")
    return env


def _git_timeout() -> int:
    """Seconds one Git call may take. The snapshot reads every tracked blob (cat-file --batch) and adds the whole
    copy, so a large repo needs minutes: a fixed 60 s stopped on a repository with a 1.9 GiB pack:
    "TimeoutExpired: git exceeded 60s" (TASK-564). AXON_API_GIT_TIMEOUT overrides; never under 60."""
    try:
        return max(60, int(os.environ.get("AXON_API_GIT_TIMEOUT", "900")))
    except ValueError:
        return 900


def _worker_timeout():
    """Optional safety cap on the worker, in seconds, or None. The API worker is the runner's own subprocess and
    ends by itself, so it is NOT bound by waitBudgetMinutes (that budget is for the session backend, which has no
    completion trigger). AXON_API_WORKER_TIMEOUT (minutes, a positive number) sets a cap; unset, invalid, non-finite
    or <= 0 means no cap (TASK-569: a 60 min budget killed a large write run and lost all its edits)."""
    try:
        minutes = float(os.environ.get("AXON_API_WORKER_TIMEOUT", ""))
    except ValueError:
        return None
    return minutes * 60 if 0 < minutes < float("inf") else None


def _verify_timeout():
    """Seconds one verification command may take, independent of worker time. AXON_API_VERIFY_TIMEOUT (minutes)
    overrides the default 60; never below 1."""
    try:
        minutes = float(os.environ.get("AXON_API_VERIFY_TIMEOUT", "60"))
    except ValueError:
        return 3600.0
    return max(1.0, minutes) * 60 if minutes == minutes and minutes < float("inf") else 3600.0


def _git(repo, args, env, data=None):
    result = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True,
                            env=env, timeout=_git_timeout())
    if result.returncode:
        raise RunProblem("snapshot", "Git could not prepare or validate the isolated source; check repository integrity")
    return result.stdout


def _path_ok(name):
    if _sensitive(name) or any(ord(c) < 32 for c in name):
        raise RunProblem("sensitive", "a returned path is sensitive or unsupported")


def _file(tree, name):
    path = tree / name
    ancestors = [tree / p for p in path.relative_to(tree).parents]
    if not path.resolve().is_relative_to(tree.resolve()) or any(p.is_symlink() for p in (path, *ancestors)):
        raise RunProblem("snapshot", "source symlinks are unsupported; replace the link before retry")
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise RunProblem("snapshot", "source contains an unsupported file type")
    return (0o100755 if mode & 0o111 else 0o100644, path.read_bytes())


def _worker_reason(response, key):
    """A short, credential-free reason for a failed worker: the JSON envelope's subtype/result,
    else the last stderr line. Empty when nothing safe can be shown: the secret check runs on the
    whole raw output before any cut, so a key straddling the cut can never leave a prefix."""
    import cloud_brief
    if _has_secret(f"{response.stdout or ''}\n{response.stderr or ''}", key):
        return ""
    reason = ""
    try:
        envelope = json.loads(response.stdout or "")
        if isinstance(envelope, dict):
            reason = " ".join(str(envelope.get(k)) for k in ("subtype", "result")
                              if isinstance(envelope.get(k), str))
    except ValueError:
        pass
    if not reason:
        lines = [line.strip() for line in (response.stderr or "").splitlines() if line.strip()]
        reason = lines[-1] if lines else ""
    reason = " ".join(cloud_brief.redact_paths(reason).split())[:200]
    if not reason:
        return ""
    return f" (worker: exit {response.returncode}: {reason})"


def _entry_lifts(entry, pattern):
    """True when scope `entry` is matched by artifact `pattern` itself or sits inside it,
    gitignore-style: a pattern with a `/` matches from the root (the entry or an ancestor),
    one without matches any single path part."""
    p = pattern.rstrip("/")
    parts = PurePosixPath(entry.rstrip("/")).parts
    if "/" in p:
        return any(fnmatch.fnmatchcase("/".join(parts[:i]), p) for i in range(1, len(parts) + 1))
    return any(fnmatch.fnmatchcase(part, p) for part in parts)


def _untracked_source(repo, env, scope=None, artifacts=(), ignored=False):
    """Find omitted source with the same artifact/scope policy before and after execution.

    `artifacts` are the project's declared generated paths (cloud setting `artifacts`).
    Gitignored files are not source for the snapshot (TASK-561); `ignored=True` (post-worker and
    post-verify checks) still sees them, so a green verify never rests on a file the patch lacks."""
    std = [] if ignored else ["--exclude-standard"]
    excludes = ["--exclude=" + p for p in (*_ARTIFACTS, *artifacts)]
    untracked = _git(repo, ["ls-files", "--others", *std, "-z", *excludes], env).decode("utf-8").split("\0")
    # A generated directory is not source unless the caller explicitly scopes it.
    explicit = [s for s in (scope or []) if not any(c in s for c in "*?[") or any(
        s.startswith(p) or s.rstrip("/") == p.rstrip("/") for p in _ARTIFACTS if p.endswith("/"))]
    for entry in explicit:
        # Only the artifact patterns the entry itself matches (or sits inside) are lifted; a scoped
        # source folder keeps skipping the generated paths nested in it (e.g. golden failures).
        kept = ["--exclude=" + p for p in (*_ARTIFACTS, *artifacts) if not _entry_lifts(entry, p)]
        untracked += _git(repo, ["ls-files", "--others", *std, "-z", *kept, "--", entry],
                          env).decode("utf-8").split("\0")
    return [name for name in untracked if name and not _sensitive(name)]


def _unsupported_detail(repo, bad):
    """Name each tracked path the snapshot cannot carry (up to 5) and what it is."""
    names = sorted(bad)
    try:
        declared = set(re.findall(r"^\s*path\s*=\s*(\S.*?)\s*$",
                                  (Path(repo) / ".gitmodules").read_text(errors="replace"), re.M))
    except OSError:
        declared = set()
    shown = [f"{name} ({bad[name]})" for name in names[:5]]
    more = f" (+{len(names) - 5} more)" if len(names) > 5 else ""
    detail = "resolve conflicts, symlinks and submodules before retry: " + ", ".join(shown) + more
    stray = [n for n in names if bad[n] == "gitlink/submodule" and n not in declared]
    if stray:
        detail += ("; a gitlink missing from .gitmodules is not a real submodule: "
                   + "; ".join(f"`git rm --cached {shlex.quote(n)}`" for n in stray[:5]))
    return detail


def _capture(repo, env, scope=None, artifacts=()):
    """Read the current tracked working tree, including staged additions and deletions."""
    untracked = sorted(set(_untracked_source(repo, env, scope, artifacts)))
    if untracked:
        more = f" (+{len(untracked) - 5} more)" if len(untracked) > 5 else ""
        raise RunProblem("snapshot", "untracked source is not dispatched: " + ", ".join(untracked[:5]) + more
                         + "; `git add` them, or declare generated paths with "
                         "`cloud set --field artifacts --value <comma list>`")
    entries = _git(repo, ["ls-files", "--stage", "-z"], env)
    files, bad = {}, {}
    for row in entries.decode("utf-8").split("\0"):
        if not row:
            continue
        meta, name = row.split("\t", 1)
        mode, _, stage = meta.split()
        if _sensitive(name):
            continue
        _path_ok(name)
        if stage != "0" or mode not in ("100644", "100755"):
            kind = ("conflict" if stage != "0" else "symlink" if mode == "120000"
                    else "gitlink/submodule" if mode == "160000" else f"unsupported mode {mode}")
            bad.setdefault(name, kind)
            continue
        value = _file(repo, name)
        if value is not None:
            files[name] = value
    if bad:
        raise RunProblem("snapshot", _unsupported_detail(repo, bad))
    head = _git(repo, ["rev-parse", "HEAD"], env).decode().strip()
    fingerprint = hashlib.sha256(head.encode() + entries)
    index = Path(_git(repo, ["rev-parse", "--git-path", "index"], env).decode().strip())
    if not index.is_absolute():
        index = repo / index
    fingerprint.update(hashlib.sha256(index.read_bytes()).digest())
    for name, (mode, data) in sorted(files.items()):
        fingerprint.update(name.encode() + b"\0" + str(mode).encode() + b"\0" + hashlib.sha256(data).digest())
    return head, files, fingerprint.digest()


def _base_tree(repo, sha, env):
    """Export one tree in bulk without ever copying historical objects or config."""
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
        raise RunProblem("snapshot", "the brief Base must name a valid commit SHA")
    sha = _git(repo, ["rev-parse", "--verify", sha + "^{commit}"], env).decode().strip()
    files = {}
    records = _git(repo, ["ls-tree", "-rz", sha], env)
    objects = []
    for row in records.decode("utf-8").split("\0"):
        if not row:
            continue
        meta, name = row.split("\t", 1)
        mode, kind, oid = meta.split()
        if _sensitive(name):
            continue
        _path_ok(name)
        if mode not in ("100644", "100755") or kind != "blob":
            raise RunProblem("snapshot", "Base contains unsupported symlinks or submodules")
        objects.append((name, int(mode, 8), oid))
    # One batch exports exact blobs, including paths marked export-ignore by .gitattributes.
    if objects:
        blobs = _git(repo, ["cat-file", "--batch"], env, "".join(oid + "\n" for _, _, oid in objects).encode())
        offset = 0
        for name, mode, oid in objects:
            end = blobs.index(b"\n", offset)
            returned, kind, size = blobs[offset:end].decode().split()
            size = int(size)
            if returned != oid or kind != "blob":
                raise RunProblem("snapshot", "Git returned an invalid source object")
            files[name] = (mode, blobs[end + 1:end + 1 + size])
            offset = end + size + 2
    return files


@contextlib.contextmanager
def _private_dir(tries=6, pause=0.5):
    """The run's private folder. Removing it never fails the run (TASK-566): a process that verification left
    behind (a test spawning a detached child) can still write into the TMPDIR / HOME inside it, and rmtree then
    raised "errno 66 Directory not empty" after a finished, verified run. Retry a few times, then leave it."""
    path = tempfile.mkdtemp(prefix="axon-api-")
    try:
        yield path
    finally:
        for attempt in range(tries):
            try:
                shutil.rmtree(path)
                break
            except FileNotFoundError:
                break
            except OSError:
                if attempt + 1 < tries:
                    time.sleep(pause)
        else:
            shutil.rmtree(path, ignore_errors=True)


def _materialize(tree, files):
    for path in tree.iterdir():
        if path.name != ".git":
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    for name, (mode, data) in files.items():
        path = tree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode & 0o777)


def _commit(tree, env, label):
    _git(tree, ["add", "--all", "--force"], env)
    _git(tree, ["-c", "user.name=AXON snapshot", "-c", "user.email=snapshot@invalid",
                "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", label], env)
    return _git(tree, ["rev-parse", "HEAD"], env).decode().strip()


def _commands(text):
    """Use project_verify lexical safety, without its project-only length/count caps."""
    import cloud_brief
    commands = []
    for command in text.splitlines():
        if not command.strip():
            continue
        if command != " ".join(command.split()) or any(c in cloud_brief._VERIFY_BAD or ord(c) < 32 for c in command):
            raise RunProblem("arguments", "verification must contain plain commands without shell operators", 3)
        try:
            argv = shlex.split(command)
        except ValueError:
            raise RunProblem("arguments", "verification contains an unbalanced quote", 3) from None
        if not argv or not cloud_brief._PROG_RE.fullmatch(argv[0]) or command in [c for c, _ in commands]:
            raise RunProblem("arguments", "verification contains an invalid or duplicate command", 3)
        _keyless_command(argv)
        commands.append((command, argv))
    return commands


def _keyless_command(argv):
    """Create an exact Bash permission without interpreting permission-rule globs."""
    command = shlex.join(["env", "-u", "ANTHROPIC_API_KEY", *argv])
    if any(ch in command for ch in "*?[]"):
        raise RunProblem("arguments", "verification permissions require explicit test paths/plain commands", 3)
    return command


def _has_secret(text, key):
    import cloud_brief
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    return (key in text or cloud_brief._SECRET_RE.search(text) is not None
            or cloud_brief._PRIVATE_KEY_RE.search(text) is not None)


def _output_problem(path, repo, document=False):
    import cloud_launch
    if document:
        if cloud_launch.doc_out_problem(str(path)):
            return True
    else:
        resolved = path.resolve()
        if resolved.is_relative_to(repo) or not any(resolved.is_relative_to(root.resolve()) for root in
                                                    (Path(tempfile.gettempdir()), Path("/tmp"), Path("/private/tmp"))):
            return True
        if path.exists() and (not path.is_file() or path.stat().st_size or path.stat().st_uid != os.getuid()):
            return True
    return not path.parent.is_dir() or any(p.is_symlink() for p in (path, *path.parents) if str(p) not in ("/tmp", "/var"))


def _save_outputs(items):
    """Publish private artifacts together; restore earlier targets if a later save fails."""
    import cloud_launch
    backups = []
    try:
        for path, text in items:
            backups.append((path, path.read_bytes() if path.exists() else None))
            cloud_launch._write_text(str(path), text)
    except OSError:
        for path, previous in reversed(backups):
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                fd, temporary = tempfile.mkstemp(prefix=".axon-api-", dir=path.parent)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(previous)
                    os.replace(temporary, path)
                finally:
                    if os.path.lexists(temporary):
                        os.unlink(temporary)
        raise


def _prompt(brief, kind, purpose, nonce, base, current, original_base, head, scratch, tree, shell_commands):
    import cloud_brief
    # The session Return contract asks for commits, model RESULTs and remote proof. Replace it.
    body = re.split(r"(?m)^## Return\s*$", brief, maxsplit=1)[0]
    body = body.replace(cloud_brief._RULES.splitlines()[-1], "- The API runner owns execution provenance; do not emit cloud hostname proof.")
    if not re.search(r"(?m)^Round:", body):
        body = f"Round: {nonce}\n" + body
    guides = sorted(p.relative_to(tree).as_posix() for p in tree.rglob("AGENTS.md"))
    guides += [name for name in ("CLAUDE.md", "GEMINI.md", ".cursorrules", ".github/copilot-instructions.md")
               if (tree / name).is_file()]
    guides += sorted(p.relative_to(tree).as_posix() for pattern in (".cursor/rules/**/*.mdc", ".github/instructions/**/*.instructions.md")
                     for p in tree.glob(pattern))
    network = ("Do not access network or original checkout paths." if kind == "write" else
               "You may use WebSearch and WebFetch for public facts the brief asks for; put no repository content, "
               "file paths, internal names or secrets in queries or URLs; no other network access (no shell network, "
               "no remotes). Do not access original checkout paths.")
    text = (f"{body}\n\n## API runner contract\nRead explicitly all applicable source guides: "
            f"{', '.join(guides) or '(none)'}. safe mode does not load them.\n"
            f"Original Base {original_base} maps to snapshot {base}; original Head {head} maps to snapshot {current}.\n"
            "Use the exact keyless Git diff commands listed below to review Base to Head.\n"
            f"REVIEWED-HEAD must remain the ORIGINAL SHA {head}, never a snapshot SHA.\n"
            "Do not commit or print patches. You may run the exact keyless verification commands below "
            "to inspect failures and fix source within scope before returning. The runner independently "
            "reruns all declared verification commands and owns acceptance. "
            f"Do not emit RESULT lines or CLOUD-PROOF. {network}\n\n"
            "Permitted shell commands (only these exact keyless wrappers):\n"
            + "\n".join(f"- `{command}`" for command in shell_commands) + "\n\n## Return\n")
    if purpose in cloud_brief.AUTHOR_PURPOSES:
        author = cloud_brief._return_section(kind, "", verify=(), purpose=purpose)
        author = author.replace("Strip trailing spaces (`sed -i 's/[ \\t]*$//' <file>`) and ",
                                "Strip trailing spaces while writing and ")
        author = author.replace("run `sha256sum <file>`", f"run `{_keyless_command(['shasum', '-a', '256', str(scratch)])}`")
        text += f"Your only permitted scratch document is {scratch}.\n{author}\n"
    elif purpose:
        text += cloud_brief._return_section("explore", "", verify=(), purpose=purpose) + "\n"
    elif kind == "write":
        text += "Edit source in this snapshot. Report changed paths and a short explanation.\n"
    else:
        text += "Do not modify, create or delete source files. Report findings in the final message.\n"
    return text + f"End with exactly one line:\nROUND: {nonce}\n"


VERIFY_LINE = re.compile(r"^(?:FAILED|ERROR)\s+\S+|^FAIL:\s+\S+|^E\s{2,}\S.*|^=+ .*(?:failed|error).* =+$")


# The runner checkout holds tracked files only: no installed dependencies, no untracked or
# ignored fixtures, no protected paths (.agents/, .claude/).
VERIFY_ENVIRONMENT = re.compile(
    r"ERR_MODULE_NOT_FOUND|Cannot find (?:module|package)|ModuleNotFoundError|FileNotFoundError"
    r"|No such file or directory|command not found")


def _verify_environment_hint(output: str) -> str:
    """Say so when a failed verification looks like the checkout, not the patch."""
    if not VERIFY_ENVIRONMENT.search(output):
        return ""
    return ("; likely environment, not the patch: the runner checkout has tracked files only "
            "(no installed dependencies, untracked fixtures or protected paths), so apply the "
            "rejected patch and run this command locally")


def _verify_summary(output: str, limit: int = 6, width: int = 160) -> str:
    """': ' + the failing test lines of a verification output (pytest FAILED / ERROR ids, unittest FAIL:, the
    final summary), capped; "" when none. The caller has already refused output with credential-like content."""
    lines = [line.strip() for line in output.splitlines() if VERIFY_LINE.match(line.strip())]
    picked = [line[:width] for line in lines if not line.startswith("E ")][:limit]
    if not picked:
        picked = [line[:width] for line in lines][:limit]
    return (": " + " | ".join(picked)) if picked else ""


def _runtime_cause(error) -> str:
    """Short, safe cause of a runtime failure: the exception class and only fixed facts (program,
    limit, errno), never its message text, which can carry paths, file content or worker output."""
    name = type(error).__name__
    if isinstance(error, subprocess.TimeoutExpired):
        cmd = error.cmd if isinstance(error.cmd, (list, tuple)) else [error.cmd]
        program = os.path.basename(str(cmd[0])) if cmd else "?"
        return f"{name}: {program} exceeded {error.timeout:g}s"
    if isinstance(error, subprocess.CalledProcessError):
        cmd = error.cmd if isinstance(error.cmd, (list, tuple)) else [error.cmd]
        return f"{name}: {os.path.basename(str(cmd[0])) if cmd else '?'} exited {error.returncode}"
    if isinstance(error, UnicodeError):
        return f"{name}: output or file is not valid UTF-8"
    if isinstance(error, OSError):
        return f"{name}: errno {error.errno} {error.strerror or ''}".rstrip()
    return name


def _collect_write(tree, env, current, scope, generated, key):
    """Stage the worker's edits in the temp tree and return (patch, files) against `current`. Raises RunProblem for
    a sensitive path, an unsafe path, a credential-like file or patch, or a change outside the scope. Shared by the
    success path and the worker-cap partial save."""
    import cloud_launch
    untracked = _git(tree, ["ls-files", "--others", "-z"], env).decode().split("\0")
    if any(name and _sensitive(name) for name in untracked):
        raise RunProblem("sensitive", "worker created a sensitive path; nothing was applied")
    new_source = _untracked_source(tree, env, scope, generated, True)
    _git(tree, ["add", "--update"], env)
    if new_source:
        _git(tree, ["--literal-pathspecs", "add", "--force", "--pathspec-from-file=-", "--pathspec-file-nul"],
             env, "\0".join(new_source).encode() + b"\0")
    changed = _git(tree, ["diff", "--cached", "--name-only", "--no-renames", "-z", current], env)
    files = [p for p in changed.decode().split("\0") if p]
    for name in files:
        _path_ok(name)
        if (tree / name).exists() or (tree / name).is_symlink():
            data = _file(tree, name)
            if data and _has_secret(data[1], key):
                raise RunProblem("secret", "returned source contains credential-like content; nothing was applied")
    outside = sorted(set(cloud_launch.scope_violations(files, scope)))
    if outside:
        more = f" (+{len(outside) - 5} more)" if len(outside) > 5 else ""
        raise RunProblem("scope", "returned changes exceed the declared file scope: "
                         + ", ".join(outside[:5]) + more)
    patch = _git(tree, ["diff", "--cached", "--binary", "--full-index", "--no-ext-diff", "--no-textconv", "--no-renames", current], env)
    if _has_secret(patch, key):
        raise RunProblem("secret", "returned patch contains credential-like content; nothing was applied")
    return patch, files


def run_api(repo, host, brief, verify, kind, nonce=None, *, purpose=None, head=None, scope=None,
            doc_out=None, findings_out=None, out=None, delete_brief=False, worker=None):
    """Execute an API stage and accept only runner-measured, validated results."""
    import cloud_launch
    import cloud_brief
    import task_state  # Deliberately lazy: settings imports this module too.
    repo = Path(repo).resolve()
    brief, verify = Path(brief), Path(verify)
    key = None
    delete_owned = False
    try:
        gate = task_state._cloud_gate(repo, host)
        if delete_brief:
            if brief.resolve().is_relative_to(repo) or brief.is_symlink() or not brief.is_file() or brief.stat().st_uid != os.getuid():
                raise RunProblem("arguments", "delete-brief requires an owned temporary input outside the repository", 3)
            delete_owned = True
        if kind not in ("write", "explore") or purpose not in (None, *cloud_brief.PURPOSES):
            raise RunProblem("arguments", "unknown kind or purpose", 3)
        if purpose and kind != "explore":
            raise RunProblem("arguments", "purpose requires kind explore", 3)
        if gate.get("mode") not in ("prefer", "only") or gate.get("backend") != "api" or gate.get("route", {}).get("action") != "cloud":
            raise RunProblem("readiness", "the requested host must enable cloud with backend api: "
                             f"cloud set --field runner --value api --host {host} --global")
        key = read_key(gate.get("apikey", DEFAULT_KEY_SOURCE))
        generated = artifact_patterns(gate.get("artifacts"))
        cli = shutil.which("claude")
        if not key or not cli:
            raise RunProblem("readiness", "the requested host needs a configured API key and Claude CLI")
        text = brief.read_text(encoding="utf-8")
        commands = _commands(verify.read_text(encoding="utf-8"))
        if _has_secret(text, key) or _has_secret("\n".join(c for c, _ in commands), key):
            raise RunProblem("secret", "input contains credential-like content; remove it before retry")
        if not commands and (kind == "write" or purpose == "verify"):
            raise RunProblem("arguments", "write and verify require nonempty verification commands", 3)
        rounds = re.findall(r"(?m)^Round: ([^\r\n]+)$", text)
        if len(rounds) > 1 or (re.search(r"(?m)^Task: TASK-\d+", text) and not rounds) or (rounds and nonce and rounds[0] != nonce):
            raise RunProblem("nonce", "the brief Round must match the explicit nonce")
        nonce = nonce or (rounds[0] if rounds else uuid.uuid4().hex)
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", nonce):
            raise RunProblem("arguments", "nonce must be 8 to 128 letters, digits, underscores or hyphens", 3)
        if kind == "write" and not scope:
            raise RunProblem("arguments", "write requires an explicit file scope: add --scope <path>[,<path>]", 3)
        if scope is not None and (kind != "write" or any(not isinstance(s, str) or not s or s.startswith("/") or ".." in PurePosixPath(s).parts for s in scope)):
            raise RunProblem("arguments", "scope requires relative write paths", 3)
        for entry in scope or ():
            if _sensitive(entry):
                raise RunProblem("scope", f"scope entry {entry} is a protected path (.agents/, .claude/, "
                                 "credential files); edit it locally, not through the runner", 3)
        if head is not None and purpose not in cloud_brief.HEAD_PURPOSES:
            raise RunProblem("arguments", "head requires review or verify; drop --head on this run", 3)
        if purpose in cloud_brief.HEAD_PURPOSES and not head:
            raise RunProblem("arguments", "review and verify require the current head", 3)
        brief_heads = re.findall(r"(?m)^Head: ([^\r\n]+)$", text)
        if purpose in cloud_brief.HEAD_PURPOSES and brief_heads and brief_heads != [head]:
            raise RunProblem("head", "the brief Head must match the requested head")
        if doc_out and purpose not in (*cloud_brief.AUTHOR_PURPOSES, "plan-review"):
            raise RunProblem("arguments", "doc-out requires an author or plan-review purpose", 3)
        if findings_out and purpose != "review":
            raise RunProblem("arguments", "findings-out requires review", 3)
        outputs = [(Path(p), document) for p, document in ((doc_out, True), (findings_out, False), (out, False)) if p]
        if len({p.absolute() for p, _ in outputs}) != len(outputs) or any(_output_problem(p, repo, doc) for p, doc in outputs):
            raise RunProblem("arguments", "output path must satisfy the private report or task document contract: "
                             "a new or empty file of yours under the temp dir, outside the repo, each path once", 3)
        if _has_secret("\n".join([host, *[str(p) for p, _ in outputs]]), key):
            raise RunProblem("secret", "output metadata contains credential-like content; nothing was saved")
        if any(p.resolve() in (brief.resolve(), verify.resolve()) for p, _ in outputs):
            raise RunProblem("arguments", "outputs must differ from runner inputs", 3)
        with _private_dir() as temporary:
            private = Path(temporary)
            tree, home, artifacts = (private / name for name in ("source", "home", "artifacts"))
            for directory in (tree, home, artifacts):
                directory.mkdir(mode=0o700)
            env = _environment(home, artifacts, gate.get("apikey", DEFAULT_KEY_SOURCE), key)
            original_head, source, fingerprint = _capture(repo, env, scope, generated)
            if head and head.lower() != original_head.lower():
                raise RunProblem("head", "requested head is stale; regenerate the brief at the current HEAD")
            bases = re.findall(r"(?m)^Base: ([^\s]+)", text)
            if len(bases) > 1:
                raise RunProblem("snapshot", "the brief has more than one Base")
            original_base = bases[0] if bases else original_head
            base_source = _base_tree(repo, original_base, env)
            # Existing test fixtures may resemble tokens. Never materialize the selected real key.
            if any(key.encode() in data for _, data in (*source.values(), *base_source.values())):
                raise RunProblem("secret", "filtered source contains the selected credential; remove it before retry")
            _git(tree, ["init", "-q"], env)
            _materialize(tree, base_source)
            base = _commit(tree, env, "Filtered Base")
            _materialize(tree, source)
            current = _commit(tree, env, "Filtered current source")
            scratch = artifacts / "document.md"
            shell_commands = [_keyless_command(["git", "diff", base, current]),
                              _keyless_command(["git", "diff", "--stat", base, current])]
            if purpose in cloud_brief.AUTHOR_PURPOSES:
                shell_commands.append(_keyless_command(["shasum", "-a", "256", str(scratch)]))
            shell_commands.extend(_keyless_command(command_argv) for _, command_argv in commands)
            prompt = _prompt(text, kind, purpose, nonce, base, current, original_base, original_head, scratch, tree, shell_commands)
            tools = ["Read", "Glob", "Grep"]
            allowed = tools.copy()
            if kind == "write":
                tools += ["Edit", "Write"]
                allowed += ["Edit", "Write"]
            elif purpose in cloud_brief.AUTHOR_PURPOSES:
                tools += ["Edit", "Write"]
                allowed += [f"Edit({scratch})", f"Write({scratch})"]
            if kind != "write":
                # --safe-mode keeps the built-in tools named by --tools (--bare dropped all but
                # Bash/Read), so web research is named explicitly. Only explore runs get it; a
                # write run never reaches the network with source loaded.
                tools += ["WebSearch", "WebFetch"]
                allowed += ["WebSearch", "WebFetch"]
            tools.append("Bash")
            allowed += [f"Bash({command})" for command in shell_commands]
            argv = [cli, "--safe-mode", "--restricted", "--print", "--output-format", "json",
                    "--no-session-persistence", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                    "--disable-slash-commands", "--no-chrome", "--permission-mode", "acceptEdits",
                    "--permission-prompts", "none", "--tools", ",".join(tools), "--allowedTools", *allowed]
            if purpose in cloud_brief.AUTHOR_PURPOSES:
                argv.extend(("--add-dir", str(artifacts)))
            for field in ("model", "effort"):
                if gate.get(field):
                    argv.extend(("--" + field, str(gate[field])))
            worker_env = dict(env, ANTHROPIC_API_KEY=key)
            cap = _worker_timeout()
            try:
                response = (worker or subprocess.run)(argv, cwd=str(tree), input=prompt, text=True,
                                                       capture_output=True, env=worker_env, timeout=cap)
            except subprocess.TimeoutExpired as error:
                if cap is None:
                    raise RunProblem("worker", "Claude API execution failed or timed out; check readiness and retry ("
                                     + _runtime_cause(error) + ")") from None
                detail = f"worker exceeded AXON_API_WORKER_TIMEOUT ({cap / 60:g} min)"
                partial = Path(str(out) + ".partial.patch") if out else None
                saved = None
                if kind == "write":
                    try:
                        if _git(tree, ["rev-parse", "HEAD"], env).decode().strip() == current:
                            patch, _ = _collect_write(tree, env, current, scope, generated, key)
                            if patch and partial and not _output_problem(partial, repo):
                                _save_outputs([(partial, patch.decode("utf-8", "replace"))])
                                saved = partial
                    except (RunProblem, OSError, subprocess.SubprocessError):
                        pass
                raise RunProblem("worker", detail + (f"; partial work saved to {saved}, not applied" if saved
                                                      else "; no partial work to save")) from None
            except (OSError, subprocess.SubprocessError) as error:
                raise RunProblem("worker", "Claude API execution failed or timed out; check readiness and retry ("
                                 + _runtime_cause(error) + ")") from None
            if response.returncode:
                raise RunProblem("worker", "Claude API execution failed; check readiness and retry"
                                 + _worker_reason(response, key))
            try:
                envelope = json.loads(response.stdout)
                report = envelope["result"]
                if not isinstance(report, str) or envelope.get("is_error") or envelope.get("type") != "result":
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                raise RunProblem("worker", "Claude returned invalid or failed JSON; retry with a supported CLI") from None
            if _has_secret(response.stdout, key) or _has_secret(response.stderr or "", key):
                raise RunProblem("secret", "worker output contains credential-like content; nothing was saved")
            if re.search(r"(?mi)^\s*(?:RESULT:|CLOUD-PROOF|diff --git )", report):
                raise RunProblem("report", "worker emitted runner-owned evidence or a patch; nothing was applied")
            if re.findall(r"(?m)^ROUND: ([^\r\n]+)$", report) != [nonce]:
                raise RunProblem("nonce", "worker report must contain exactly the requested ROUND")
            worker_head = _git(tree, ["rev-parse", "HEAD"], env).decode().strip()
            untracked = _git(tree, ["ls-files", "--others", "-z"], env).decode().split("\0")
            if any(name and _sensitive(name) for name in untracked):
                raise RunProblem("sensitive", "worker created a sensitive path; nothing was applied")
            readonly_changes = kind == "explore" and (
                _git(tree, ["diff", "HEAD", "--name-only"], env) or _untracked_source(tree, env, scope, generated, True))
            if worker_head != current or readonly_changes:
                raise RunProblem("readonly" if kind == "explore" else "worker", "worker changed source or created a commit outside its contract")
            patch, files = b"", []
            if kind == "write":
                patch, files = _collect_write(tree, env, current, scope, generated, key)
            # Verification is owned by the runner and receives no API or inherited provider keys.
            measured = []
            for number, (command, command_argv) in enumerate(commands, 1):
                limit = _verify_timeout()
                try:
                    checked = subprocess.run(command_argv, cwd=tree, capture_output=True, text=True,
                                             env=env, timeout=limit)
                except subprocess.TimeoutExpired:
                    raise RunProblem("verify", f"verification command {number} of {len(commands)} exceeded "
                                     f"AXON_API_VERIFY_TIMEOUT ({limit / 60:g} min); nothing was applied") from None
                except (OSError, subprocess.SubprocessError):
                    raise RunProblem("verify", "verification failed to run or timed out; nothing was applied") from None
                output = checked.stdout + checked.stderr
                if _has_secret(output, key):
                    raise RunProblem("secret", "verification output contains credential-like content; nothing was saved")
                if checked.returncode:
                    # TASK-565: name the command, its exit and the failing tests, and keep the paid work for review
                    detail = (f"verification command {number} of {len(commands)} failed (exit {checked.returncode})"
                              + _verify_summary(output) + "; nothing was applied"
                              + _verify_environment_hint(output))
                    rejected = Path(str(out) + ".rejected.patch") if out else None
                    if patch and rejected and not _output_problem(rejected, repo):
                        try:
                            _save_outputs([(Path(out), report), (rejected, patch.decode("utf-8", "replace"))])
                            detail += f"; report saved to {out}, rejected patch (not applied) to {rejected}"
                        except OSError:
                            pass
                    raise RunProblem("verify", detail)
                counts = re.findall(r"(?:Ran\s+(\d+)\s+tests?\b|\b(\d+)\s+passed\b)", output)
                count = str(sum(int(a or b) for a, b in counts)) if counts else "n/a"
                measured.append(f"RESULT: {command} | exit=0 | tests={count} | pass")
            # A test may generate ignored artifacts, but it must not change an explore source tree.
            if kind == "explore":
                tracked_changes = _git(tree, ["diff", "HEAD", "--name-only"], env)
                untracked_changes = _untracked_source(tree, env, scope, generated, True)
                if tracked_changes or untracked_changes or _git(tree, ["rev-parse", "HEAD"], env).decode().strip() != current:
                    raise RunProblem("readonly", "verification changed the explore source tree")
            if kind == "write":
                after_patch = _git(tree, ["diff", "--cached", "--binary", "--full-index", "--no-ext-diff", "--no-textconv", "--no-renames", current], env)
                if after_patch != patch or _git(tree, ["diff", "--name-only"], env) or _untracked_source(tree, env, scope, generated, True) or _git(tree, ["rev-parse", "HEAD"], env).decode().strip() != current:
                    raise RunProblem("verify", "verification changed source; nothing was applied")
            marker = "ROUND: " + nonce
            report = re.sub(r"(?m)^" + re.escape(marker) + r"$", lambda _: "\n".join([*measured, marker]), report)
            run_id = uuid.uuid4().hex
            code, verdict = cloud_launch.report_semantics(kind, report, [c for c, _ in commands], nonce,
                                                          f"api-claimed;host={host};run={run_id}")
            if code:
                raise RunProblem(verdict["failedCheck"], "report failed nonce or verification validation")
            if purpose:
                problem = cloud_launch._purpose_problem(purpose, cloud_launch._report_lines(report), head, verdict, raw=report)
                if problem:
                    # Keep the paid report so a rejected document can be read and fixed.
                    detail = "report failed the purpose-specific " + problem[0] + " contract: " + problem[1]
                    if out:
                        try:
                            _save_outputs([(Path(out), report)])
                            detail += "; report saved to " + str(out)
                        except OSError:
                            pass
                    raise RunProblem(problem[0], detail)
            try:
                fresh = _capture(repo, env, scope, generated)[2]
            except RunProblem:
                raise RunProblem("stale", "coordinator source changed during execution; regenerate the brief") from None
            if fresh != fingerprint:
                raise RunProblem("stale", "coordinator HEAD, index or source changed during execution; regenerate the brief")
            if any(_output_problem(p, repo, doc) for p, doc in outputs):
                raise RunProblem("output", "an output path changed during execution; nothing was saved")
            doc = verdict.pop("doc", None)
            findings = verdict.pop("findings", None)
            saves = []
            if doc_out:
                if purpose == "plan-review":
                    doc = report.split("RESULT:", 1)[0].split(marker, 1)[0].rstrip() + "\n"
                saves.append((Path(doc_out), doc))
                verdict.update(docOut=str(doc_out), docBytes=len(doc.encode()))
            if findings_out:
                saves.append((Path(findings_out), json.dumps(findings, indent=2) + "\n"))
                verdict["findingsOut"] = str(findings_out)
            if findings is not None:
                verdict["findingCount"] = len(findings)
            if out:
                saves.append((Path(out), report))
                verdict["reportOut"] = str(out)
            verdict.update(report=report, host=host, run=run_id, files=files)
            if _has_secret(json.dumps(verdict), key):
                raise RunProblem("secret", "result contains credential-like content; nothing was returned")
            if patch:
                check = subprocess.run(["git", "-C", str(repo), "apply", "--check"], input=patch, capture_output=True, env=env)
                if check.returncode:
                    # TASK-572: say why (git's first lines, paths masked) and keep the verified work for review
                    reason = " ".join(check.stderr.decode("utf-8", "replace").split())[:300]
                    if _has_secret(reason, key):
                        reason = ""
                    reason = re.sub(r"/(?:Users|home|private|tmp|var)/\S+", "<path>", reason)
                    detail = "generated patch does not apply cleanly" + (f" ({reason})" if reason else "") + \
                             "; nothing was applied"
                    rejected = Path(str(out) + ".rejected.patch") if out else None
                    if rejected and not _output_problem(rejected, repo):
                        try:
                            _save_outputs([(Path(out), report), (rejected, patch.decode("utf-8", "replace"))])
                            detail += f"; report saved to {out}, rejected patch (not applied) to {rejected}"
                        except OSError:
                            pass
                    raise RunProblem("apply-check", detail)
                applied = subprocess.run(["git", "-C", str(repo), "apply"], input=patch, capture_output=True, env=env)
                if applied.returncode:
                    raise RunProblem("apply", "generated patch could not be applied")
                try:
                    matches = all(_file(repo, name) == _file(tree, name) for name in files)
                except (OSError, RunProblem):
                    matches = False
                if not matches:
                    rollback = subprocess.run(["git", "-C", str(repo), "apply", "-R"], input=patch, capture_output=True, env=env)
                    if rollback.returncode:
                        raise RunProblem("rollback-failed", "post-image validation and rollback failed; inspect the declared source scope")
                    raise RunProblem("verify-applied", "post-image validation failed; generated patch was rolled back")
            try:
                _save_outputs(saves)
            except OSError:
                if patch:
                    rollback = subprocess.run(["git", "-C", str(repo), "apply", "-R"], input=patch, capture_output=True, env=env)
                    if rollback.returncode:
                        raise RunProblem("rollback-failed", "artifact save and source rollback failed; inspect the declared source scope") from None
                raise RunProblem("output", "could not save private artifacts; source changes were rolled back") from None
            return 0, verdict
    except RunProblem as error:
        return error.code, {"pass": False, "failedCheck": error.check, "detail": error.detail}
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return 2, {"pass": False, "failedCheck": "runtime",
                   "detail": "API runner could not complete safely; check inputs and repository integrity ("
                   + _runtime_cause(error) + ")"}
    finally:
        if delete_owned:
            try:
                brief.unlink()
            except OSError:
                pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise RunProblem("arguments", "invalid API runner arguments; run with --help", 3)


def main(argv=None):
    import cloud_launch
    parser = _Parser(description="Run an isolated, host-scoped Claude API stage")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    for name in ("repo", "host", "brief", "verify", "kind"):
        run.add_argument("--" + name, required=True)
    for name in ("nonce", "purpose", "head", "scope", "doc-out", "findings-out", "out"):
        run.add_argument("--" + name)
    run.add_argument("--delete-brief", action="store_true")
    try:
        args = vars(parser.parse_args(argv))
        args.pop("command")
        if args["host"] not in cloud_launch._known_hosts():
            raise RunProblem("arguments", "unknown AXON host", 3)
        args["scope"] = args["scope"].split(",") if args["scope"] else None
        code, result = run_api(**args)
    except RunProblem as error:
        code, result = error.code, {"pass": False, "failedCheck": error.check, "detail": error.detail}
    print(json.dumps(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
