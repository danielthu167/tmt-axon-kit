#!/usr/bin/env python3
"""Publish a clean snapshot of this repository to a separate public Git remote.

The private repository keeps the full history. The public one only gets one
"Release v<version>" commit per publish, built from `git archive <ref>` (so paths marked
`export-ignore` in .gitattributes never leave), after a hygiene check of the exported tree.

Dry run by default: prints what would be published. `--yes` commits and pushes (never a
force push). Run it only when the owner asks for a public release.

  python3 plugins/axon/scripts/publish_public.py --remote <url> --author "Name <email>"
  python3 plugins/axon/scripts/publish_public.py --remote <url> --author "Name <email>" --yes
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

VERSION_FILE = "plugins/axon/.claude-plugin/plugin.json"
# The private patterns stay on the maintainer's disk, in the planning folder that the source
# repository never tracks: a file that is not in git cannot reach a release bundle either.
DEFAULT_DENY_FILE = ".planning/public-export-deny"
# Internal-only paths: a publish refuses when one of them reaches the exported tree, which
# means its `export-ignore` line is missing from .gitattributes.
INTERNAL_PATHS = (".planning", "docs/superpowers", ".gitattributes")
# Matched case-insensitively against every path component, folders included.
SECRET_NAMES = (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa", "id_ed25519",
                "id_ecdsa", ".npmrc", ".netrc", "credentials.json")
# Token shapes that are never legitimate in a public tree, whatever the deny file says.
TOKEN_PATTERNS = (
    r"\b(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{36,}",
    r"\bgithub_pat_[A-Za-z0-9_]{40,}",
    r"\bglpat-[A-Za-z0-9_-]{20,}",
    r"\bsk-ant-[A-Za-z0-9_-]{20,}",
    r"\bAKIA[A-Z0-9]{16}\b",
)
# A key header followed by key material (real newlines, or the escaped `\n` of a JSON key
# file); the bare header alone is a common test fixture.
KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:\\[nr]|\s)*[A-Za-z0-9+/=]{40,}")
RELEASE_PREFIX = "Release v"
STATUS_CAP = 4000
# Variables that point git at a repository other than the one in `cwd` (the list that
# `git rev-parse --local-env-vars` prints). A caller such as a git hook sets them; inherited,
# they would make the public work tree commands act on the private repository.
GIT_LOCAL_ENV = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE", "GIT_INTERNAL_SUPER_PREFIX", "GIT_NAMESPACE", "GIT_NO_REPLACE_OBJECTS",
    "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_QUARANTINE_PATH", "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE", "GIT_WORK_TREE",
)


class PublishError(Exception):
    pass


def redact(text):
    """Hide `user:secret@` in URLs before anything is printed."""
    return re.sub(r"(?<=://)\S*@", "<redacted>@", text)


def git_env(extra=None):
    env = {key: value for key, value in os.environ.items() if key not in GIT_LOCAL_ENV}
    env.update(extra or {})
    return env


def run(cmd, cwd, env=None):
    """Run a command and return its stdout; stderr is only ever used in an error message."""
    result = subprocess.run(cmd, cwd=cwd, env=git_env(env), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise PublishError(redact(f"failed: {' '.join(cmd)}\n{detail}"))
    return result.stdout


def neutral_git(tmp):
    """`git` plus overrides, for every command on the public side.

    The maintainer's own config must not mark or change what is published: no hooks, no
    signing, no commit template, no line-ending or attribute-driven conversion. Credential
    helpers stay, the push needs them.
    """
    hooks = os.path.join(tmp, "no-hooks")
    os.makedirs(hooks, exist_ok=True)
    attributes = os.path.join(tmp, "no-attributes")
    with open(attributes, "a", encoding="utf-8"):
        pass
    overrides = {
        "core.hooksPath": hooks, "core.attributesFile": attributes, "core.autocrlf": "false",
        "core.safecrlf": "false", "core.excludesFile": attributes, "commit.gpgsign": "false",
        "commit.template": "", "i18n.commitEncoding": "utf-8", "status.branch": "false",
    }
    cmd = ["git"]
    for key, value in overrides.items():
        cmd += ["-c", f"{key}={value}"]
    return cmd


def export_tree(git, repo, ref, dest):
    archive = os.path.join(dest, "src.tar")
    # Neutral config here too: archive applies checkout conversion and global attributes
    # (line endings, smudge filters, export-ignore, export-subst) from the maintainer's config.
    run([*git, "archive", "--format=tar", "-o", archive, ref], repo)
    tree = os.path.join(dest, "tree")
    os.makedirs(tree)
    try:
        with tarfile.open(archive) as tar:
            if hasattr(tarfile, "data_filter"):
                tar.extractall(tree, filter="data")
            else:
                tar.extractall(tree)
    except (tarfile.TarError, OSError) as exc:
        # The message of the exception can name a private path or link target.
        raise PublishError(f"cannot unpack the export of {ref} ({type(exc).__name__}); "
                           "look for a symlink that leaves the tree") from None
    os.remove(archive)
    return tree


def read_version(tree):
    path = os.path.join(tree, VERSION_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            version = json.load(handle)["version"]
    except (OSError, ValueError, KeyError) as exc:
        raise PublishError(f"cannot read the version from {VERSION_FILE}: {exc}") from exc
    if not isinstance(version, str) or not version.strip():
        raise PublishError(f"{VERSION_FILE} has no version")
    return version.strip()


def read_deny_patterns(repo, deny_file):
    """Private patterns, read from disk (a path relative to the repository, or absolute).

    A missing or empty file is an error: a mistyped name must never switch the check off.
    """
    try:
        with open(os.path.join(repo, deny_file), encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise PublishError(f"cannot read the deny file {deny_file} ({type(exc).__name__}); "
                           "pass --no-deny-file to publish without private patterns") from None
    patterns = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            patterns.append((f"deny pattern on line {number}", re.compile(line, re.IGNORECASE)))
        except re.error as exc:
            raise PublishError(f"{deny_file}:{number}: bad pattern: {exc}") from exc
    if not patterns:
        raise PublishError(f"the deny file {deny_file} has no pattern; "
                           "pass --no-deny-file to publish without private patterns")
    return patterns


def tree_entries(tree):
    """Yield (relative path, full path) for every file and every symlink, directories too."""
    for folder, dirs, names in os.walk(tree):
        links = [name for name in dirs if os.path.islink(os.path.join(folder, name))]
        for name in sorted([*names, *links]):
            full = os.path.join(folder, name)
            yield os.path.relpath(full, tree).replace(os.sep, "/"), full


def internal_hits(tree, repo, deny_file):
    """Internal paths present in the export, the deny file included when it sits in the tree."""
    paths = list(INTERNAL_PATHS)
    inside = os.path.relpath(os.path.join(repo, deny_file), repo).replace(os.sep, "/")
    if not inside.startswith("../") and not os.path.isabs(inside) and inside not in paths:
        paths.append(inside)
    return [rel for rel in paths if os.path.lexists(os.path.join(tree, rel))]


def display_path(rel, patterns):
    """The path as it may be printed: a private name never appears in a refusal message."""
    parts = ["<hidden>" if any(pattern.search(part) for _label, pattern in patterns) else part
             for part in rel.split("/")]
    shown = "/".join(parts)
    # A pattern can span components (`group/project`): what is left must match nothing.
    if any(pattern.search(shown) for _label, pattern in patterns):
        return "<hidden path>"
    return shown


def _texts(data):
    """Decodings of a file worth scanning: UTF-8 text, or several views of a binary."""
    if b"\0" not in data:
        return [("text", data.decode("utf-8", "replace"))]
    return [("binary", data.decode("latin-1")), ("binary", data.decode("utf-8", "ignore")),
            ("binary", data.decode("utf-16-le", "ignore")),
            ("binary", data.decode("utf-16-be", "ignore"))]


def hygiene_hits(tree, patterns):
    """Return hits as `path:line (rule)`. Matched text and private names are never printed."""
    rules = [*patterns, *((f"token shape {index}", re.compile(pattern))
                          for index, pattern in enumerate(TOKEN_PATTERNS, 1))]
    hits = []
    for rel, full in tree_entries(tree):
        shown = display_path(rel, patterns)
        seen = set()
        if any(fnmatch.fnmatch(part.lower(), pattern)
               for part in rel.split("/") for pattern in SECRET_NAMES):
            seen.add(f"{shown} (secret-like file name)")
        for label, pattern in patterns:
            if pattern.search(rel):
                seen.add(f"{shown} (path matches {label})")
        if os.path.islink(full):
            target = os.readlink(full)
            for label, pattern in rules:
                if pattern.search(target):
                    seen.add(f"{shown} (symlink target matches {label})")
            hits.extend(sorted(seen))
            continue
        with open(full, "rb") as handle:
            data = handle.read()
        for kind, text in _texts(data):
            for match in KEY_BLOCK.finditer(text):
                number = text.count("\n", 0, match.start()) + 1
                where = f"{shown}:{number}" if kind == "text" else f"{shown} (binary)"
                seen.add(f"{where} (private key block)")
            for number, line in enumerate(text.splitlines(), 1):
                for label, pattern in rules:
                    if pattern.search(line):
                        where = f"{shown}:{number}" if kind == "text" else f"{shown} (binary)"
                        seen.add(f"{where} ({label})")
        hits.extend(sorted(seen))
    return hits


def pending_commits(git, work):
    """Public commits newer than the last release: community work not yet ported back."""
    pending = []
    for line in run([*git, "log", "--format=%h %s"], work).splitlines():
        if line.split(" ", 1)[-1].startswith(RELEASE_PREFIX):
            break
        pending.append(line)
    return pending


def parse_author(author):
    match = re.fullmatch(r"\s*([^<>]+?)\s*<([^<>\s]+@[^<>\s]+)>\s*", author or "")
    if not match:
        raise PublishError('--author must look like "Name <email>"')
    return match.group(1), match.group(2)


def prepare_work(git, tmp, remote, branch, ported):
    """Return (work tree, public tip or None for a first publish)."""
    work = os.path.join(tmp, "public")
    # ls-remote fails on network and auth errors: never mistake those for an empty repository.
    refs = run([*git, "ls-remote", remote], tmp)
    if not refs.strip():
        run([*git, "init", "--quiet", "--object-format=sha1", "-b", branch, work], tmp)
        return work, None
    if f"refs/heads/{branch}" not in refs.split():
        raise PublishError(redact(f"{remote} has no branch {branch}; refusing to create it"))
    run([*git, "clone", "--quiet", "--branch", branch, remote, work], tmp)
    pending = pending_commits(git, work)
    if pending and not ported:
        raise PublishError(
            "the public repository has commits since the last release that are not ported:\n  "
            + "\n  ".join(pending)
            + "\nPort them into the private repository first, then re-run with --ported.")
    return work, run([*git, "rev-parse", "HEAD"], work).strip()


def replace_tree(work, tree):
    for entry in os.listdir(work):
        if entry == ".git":
            continue
        path = os.path.join(work, entry)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
    shutil.copytree(tree, work, dirs_exist_ok=True, symlinks=True)


def blob_id(full):
    data = os.readlink(full).encode("utf-8", "surrogateescape") if os.path.islink(full) \
        else open(full, "rb").read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def assert_staged_equals_scanned(git, work, tree):
    """What git staged must be byte for byte what the hygiene check read.

    A clean filter, a line-ending conversion or an ignore rule would otherwise publish
    content that was never scanned, or drop a file without a word.
    """
    staged = {}
    for record in run([*git, "ls-files", "-s", "-z"], work).split("\0"):
        if record:
            meta, path = record.split("\t", 1)
            staged[path] = meta.split()[1]
    scanned = {rel: blob_id(full) for rel, full in tree_entries(tree)}
    if staged != scanned:
        count = len(set(staged.items()) ^ set(scanned.items()))
        raise PublishError(f"git staged content that differs from the scanned export "
                           f"({count} entries); a filter or line-ending setting is active")


def push_command(git, remote, branch):
    """The push never carries a force flag and names the remote URL, not a remote alias."""
    return [*git, "push", remote, f"HEAD:refs/heads/{branch}"]


def banner(ref, version, remote, branch):
    return f"Publishing {ref} (v{version}) -> {redact(remote)} [{branch}]"


def assert_isolated(git, work):
    """The commands that follow must act on the throwaway public clone and nothing else."""
    git_dir = run([*git, "rev-parse", "--absolute-git-dir"], work).strip()
    if os.path.realpath(git_dir) != os.path.realpath(os.path.join(work, ".git")):
        raise PublishError("git is not acting on the public work tree; refusing to continue")


def assert_release_commit(git, work, tip, message, name, email):
    """Check the commit about to be pushed: one parent at most, no extra header or text."""
    raw = run([*git, "cat-file", "commit", "HEAD"], work)
    header, _, body = raw.partition("\n\n")
    parents = [line.split(" ", 1)[1] for line in header.splitlines() if line.startswith("parent ")]
    if parents != ([tip] if tip else []):
        raise PublishError("the release commit does not sit directly on the public tip")
    allowed = ("tree ", "parent ", "author ", "committer ")
    if any(not line.startswith(allowed) for line in header.splitlines()):
        raise PublishError("the release commit carries an unexpected header (signature?)")
    identity = f"{name} <{email}> "
    for role in ("author ", "committer "):
        if not any(line.startswith(role + identity) for line in header.splitlines()):
            raise PublishError(f"the release commit has the wrong {role.strip()}")
    if body.strip() != message:
        raise PublishError("the release commit message was changed by a hook or template")


def publish(args):
    name, email = parse_author(args.author)
    repo = os.path.abspath(args.repo)
    tmp = tempfile.mkdtemp(prefix="axon-publish-")
    try:
        git = neutral_git(tmp)
        tree = export_tree(git, repo, args.ref, tmp)
        version = read_version(tree)
        leaked = internal_hits(tree, repo, args.deny_file)
        if leaked:
            raise PublishError("internal-only paths are in the export; add export-ignore lines "
                               "to .gitattributes:\n  " + "\n  ".join(leaked))
        patterns = [] if args.no_deny_file else read_deny_patterns(repo, args.deny_file)
        hits = hygiene_hits(tree, patterns)
        if hits:
            raise PublishError("public hygiene check failed:\n  " + "\n  ".join(hits))

        work, tip = prepare_work(git, tmp, args.remote, args.branch, args.ported)
        assert_isolated(git, work)
        replace_tree(work, tree)
        # Empty index first: on a case-insensitive file system a case-only rename would
        # otherwise keep the old spelling. -f: a tracked file that an ignore rule matches
        # still belongs to the snapshot.
        run([*git, "read-tree", "--empty"], work)
        run([*git, "add", "-A", "-f"], work)
        assert_staged_equals_scanned(git, work, tree)
        status = run([*git, "status", "--porcelain"], work)
        files = run([*git, "ls-files"], work).splitlines()
        print(banner(args.ref, version, args.remote, args.branch))
        print(f"{len(files)} files, {len(status.splitlines())} changed")
        if not status.strip():
            print("Nothing changed since the last publish.")
            return 0
        if not args.yes:
            print(status if len(status) <= STATUS_CAP else status[:STATUS_CAP] + "\n...")
            print("Dry run. Re-run with --yes to commit and push.")
            return 0
        message = f"{RELEASE_PREFIX}{version}"
        identity = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
                    "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
        run([*git, "commit", "--quiet", "--no-verify", "--cleanup=verbatim", "-m", message],
            work, env=identity)
        assert_isolated(git, work)
        assert_release_commit(git, work, tip, message, name, email)
        run(push_command(git, args.remote, args.branch), work)
        print(f"Pushed {message}.")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".", help="private repository (default: .)")
    parser.add_argument("--ref", default="main", help="ref to publish (default: main)")
    parser.add_argument("--remote", required=True, help="public remote URL")
    parser.add_argument("--branch", default="main", help="public branch (default: main)")
    parser.add_argument("--author", required=True, help='public identity, "Name <email>"')
    parser.add_argument("--deny-file", default=DEFAULT_DENY_FILE,
                        help="file of private regex patterns, on disk, relative to --repo")
    parser.add_argument("--no-deny-file", action="store_true",
                        help="publish without private patterns (token shapes are still checked)")
    parser.add_argument("--yes", action="store_true", help="commit and push (default: dry run)")
    parser.add_argument("--ported", action="store_true",
                        help="public commits since the last release are already in --ref")
    args = parser.parse_args(argv)
    try:
        return publish(args)
    except PublishError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"publish failed: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
