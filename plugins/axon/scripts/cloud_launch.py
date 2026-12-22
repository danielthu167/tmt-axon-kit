#!/usr/bin/env python3
"""Helper for the cloud execute mode: start `claude --cloud` in a real terminal.

`claude --cloud` refuses to run without a TTY, so a coding agent cannot start it
from its own shell. This module opens (or reuses) a macOS Terminal window,
runs the command there, and reads the three banner lines back. Everything that
decides something is a pure function so it can be tested without a terminal;
`launch` takes its side effects (osascript, sleep, state file, subprocess) as
arguments for the same reason.

Nothing here is evidence that work happened in the cloud by itself: callers must
also pass the cloud's self-reported hostname/pwd through `proof_of_cloud`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

# `cloud_brief` lives next to this script; a spec-loaded copy has no sys.path entry for it.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from cloud_brief import (  # noqa: E402
    AUTHOR_PURPOSES, DOC_FENCES, DOC_SECTIONS, DOC_SHA_PREFIX, EFFORTS, FINDINGS_FENCE,
    PURPOSE_VERDICTS, QUESTIONS_PREFIX, REVIEWED_HEAD_PREFIX, VERDICT_PREFIX, _MODEL_RE, _scan)
import cloud_api

TERMINAL_TITLE = "axon-cloud"
STATE_FILE = os.path.join(tempfile.gettempdir(), "axon-cloud-terminal.json")


class BannerError(ValueError):
    """The launch banner is missing, truncated, stale, or points at a foreign host."""


_CREATED_RE = re.compile(r"^[ \t]*Created cloud session:[ \t]*(.+?)[ \t]*$", re.M)
_VIEW_RE = re.compile(
    r"^[ \t]*View:[ \t]*(https://claude\.ai/code/(session_[A-Za-z0-9]+)\S*)[ \t]*$", re.M)
_RESUME_RE = re.compile(
    r"^[ \t]*Resume with:[ \t]*claude --teleport[ \t]+(session_[A-Za-z0-9]+)[ \t]*$", re.M)


def parse_banner(text: str, ignore_ids=()) -> dict:
    """Parse the LAST banner in `text`; fail closed on anything unexpected.

    A reused terminal keeps earlier runs in its scrollback, so only the text from
    the last `Created cloud session:` line is read: lines of different runs are
    never mixed, and an unfinished new banner is never completed from an old one.
    Session ids in `ignore_ids` (seen before this launch) count as stale."""
    text = text or ""
    created = list(_CREATED_RE.finditer(text))
    if not created:
        raise BannerError("cloud banner incomplete: no Created line")
    last = created[-1]
    segment = text[last.end():]
    view = _VIEW_RE.search(segment)
    resume = _RESUME_RE.search(segment)
    if not (view and resume):
        raise BannerError("cloud banner incomplete: need View and Resume lines after the last Created line")
    if view.group(2) != resume.group(1):
        raise BannerError("cloud banner session ids disagree")
    if view.group(2) in set(ignore_ids):
        raise BannerError("only a banner from an earlier run is visible (stale)")
    return {"session_id": view.group(2), "url": view.group(1), "title": last.group(1)}


def _first_label(hostname: str) -> str:
    return hostname.strip().split(".")[0].lower()


def proof_of_cloud(report_hostname, report_pwd, local_hostname, local_cwd) -> bool:
    """True only when the cloud's self-reported host and cwd differ from this machine.

    Hostnames compare by first label (`mac` equals `mac.local`), and an unknown local
    hostname or cwd proves nothing."""
    if not all(isinstance(v, str) for v in (report_hostname, report_pwd, local_hostname, local_cwd)):
        return False
    host, cwd = _first_label(report_hostname), report_pwd.strip()
    local_host, local = _first_label(local_hostname), local_cwd.strip().rstrip("/")
    if not host or not cwd or not local_host or not local:
        return False
    if host == local_host:
        return False
    if cwd == local or cwd.startswith(local + "/"):
        return False
    return True


CLOUD_MODES = ("off", "prefer", "only")
# Hosts whose cloud launcher is implemented. A registry of shipped code, not host
# detection: the calling command always passes its own host id. Add a host here
# only together with the launcher that makes it true.
CLOUD_LAUNCHERS = {"claude"}
# `enabled` was mandatory cloud before `prefer` existed, so it maps to `only`.
_LEGACY_MODES = {"enabled": "only", "disabled": "off"}


def cloud_mode(policy_result) -> str:
    """Normalize one policy decision to `off`, `prefer` or `only`.

    Only a `lock` counts: a `default` or `filter` rule never enables cloud. The value
    comes from a file anyone can edit, so anything unknown fails closed to `off`."""
    if not isinstance(policy_result, dict) or policy_result.get("decision") != "lock":
        return "off"
    value = policy_result.get("value")
    if not isinstance(value, str):
        return "off"
    value = _LEGACY_MODES.get(value, value)
    return value if value in CLOUD_MODES else "off"


ROUTE_COMMANDS = ("execute", "plan-review", "review", "verify", "spec-check", "plan-author")
# Flags with no cloud version: under mode `only` they stop instead of running locally.
UNSUPPORTED_UNDER_ONLY = {
    "review": ("all", "mr", "loop", "independent", "perspective", "test"),
    "verify": ("changed",),
}


def unsupported_flags(command, flags) -> list:
    """The flags (without leading dashes) that have no cloud version for `command`."""
    table = UNSUPPORTED_UNDER_ONLY.get(command, ())
    return [f for f in dict.fromkeys(str(x).lstrip("-") for x in flags or ()) if f in table]


def route(mode, cloud_flag, inline_flag, tasks, capability_reason, command="execute", flags=()) -> dict:
    """Decide where a step runs: `cloud`, `local`, or `stop` with a reason.

    First matching row wins. `only` and an explicit `--cloud` never fall back to
    local; `prefer` falls back and says why. `plan-review`, `review`, `verify`, `spec-check` and
    `plan-author` route to the cloud under `only` alone; under `prefer` and `off` they stay local
    with no reason."""
    if command != "execute":
        if mode != "only":
            return {"action": "local", "reason": None}
        bad = unsupported_flags(command, flags)
        if bad:
            return {"action": "stop", "reason": (
                f"`--{bad[0]}` has no cloud version of /axon:{command}, and cloud mode is `only`. "
                "Run `/axon:cloud set prefer` (or `off`) to use it locally.")}
    if inline_flag:
        if mode == "only":
            return {"action": "stop", "reason": (
                "cloud mode is `only`: this work does not run on this machine. "
                "Run `/axon:cloud set prefer` (or `off`) to work locally.")}
        return {"action": "local", "reason": "cloud skipped on request"}
    if mode == "off":
        if cloud_flag:
            return {"action": "stop", "reason": (
                "execute.cloud is off. Enabling it is the consent to upload repository history "
                "to Anthropic infrastructure and to spend account usage; run `/axon:cloud set prefer` "
                "to enable it. AXON never enables it for you.")}
        return {"action": "local", "reason": None}
    hard = mode == "only" or cloud_flag
    if tasks > 1:
        if hard:
            return {"action": "stop", "reason": "cloud runs one task at a time"}
        return {"action": "local", "reason": "cloud runs one task at a time"}
    if capability_reason:
        if hard:
            return {"action": "stop",
                    "reason": f"cloud mode is not available on this host: {capability_reason}"}
        return {"action": "local", "reason": f"cloud unavailable: {capability_reason}"}
    return {"action": "cloud", "reason": None}


def capability(platform: str, has_cmd, signed_in: bool):
    """None when the host can run cloud mode, otherwise the first missing piece."""
    if platform != "darwin":
        return f"terminal launcher exists only for darwin (this host: {platform})"
    if not has_cmd("claude"):
        return "claude CLI not found on PATH"
    if not has_cmd("osascript"):
        return "osascript not found, cannot open a terminal"
    if not signed_in:
        return "claude is not signed in with a claude.ai account (API key and third-party providers do not support --cloud)"
    return None


_GITHUB_RE = re.compile(r"^(?:https?://(?:[^@/\s]+@)?|ssh://(?:[^@/\s]+@)?|[^@/\s]+@)github\.com[:/]")


def is_github_remote(url) -> bool:
    return isinstance(url, str) and bool(_GITHUB_RE.match(url.strip()))


def launch_env(origin_url) -> dict:
    """Extra environment for `claude --cloud`: bundle upload when the host is not GitHub."""
    return {} if is_github_remote(origin_url) else {"CCR_FORCE_BUNDLE": "1"}


def stage_untracked(repo: str, artifacts=None, run=subprocess.run) -> list:
    """`git add` the untracked, non-ignored source files so the launch bundle carries them.

    The bundle holds tracked changes only (P10), so a new file left untracked never reaches
    the cloud. Skipped: gitignored paths, the built-in and declared `artifacts` patterns
    (`cloud get`), and sensitive names (`.env`, keys), which never travel. Returns the staged
    paths; raises RuntimeError when git cannot list or stage them."""
    excludes = ["--exclude=" + p for p in (*cloud_api._ARTIFACTS, *cloud_api.artifact_patterns(artifacts))]
    listed = run(["git", "-C", repo, "ls-files", "--others", "--exclude-standard", "-z", *excludes],
                 capture_output=True, timeout=60)
    if listed.returncode:
        raise RuntimeError("cannot list untracked files to bundle")
    names = [n for n in listed.stdout.decode("utf-8", "replace").split("\0")
             if n and not cloud_api._sensitive(n)]
    if names:
        added = run(["git", "--literal-pathspecs", "-C", repo, "add", "--pathspec-from-file=-",
                     "--pathspec-file-nul"], input="\0".join(names).encode() + b"\0",
                    capture_output=True, timeout=60)
        if added.returncode:
            raise RuntimeError("cannot stage the untracked files for the bundle")
    return names


def build_command(brief_path: str, repo: str, origin_url: str, model=None, effort=None) -> str:
    """The shell line typed into the terminal.

    The brief is read from a file by the shell, never typed: it stays out of shell
    history and scrollback, and quoting cannot break on its content. Model and effort
    are flags at open, so they apply to the whole run; None leaves the cloud default.
    They come before `--cloud`, which takes an optional value. Raises ValueError on
    a model name or effort that does not pass the same checks as `/axon:cloud`."""
    if model is not None and (not isinstance(model, str) or not _MODEL_RE.fullmatch(model)):
        raise ValueError(f"invalid model name: {model!r}")
    if effort is not None and effort not in EFFORTS:
        raise ValueError(f"effort must be one of {EFFORTS}")
    flags = "".join(f" --{name} {shlex.quote(value)}"
                    for name, value in (("model", model), ("effort", effort)) if value is not None)
    prefix = " ".join(f"{k}={shlex.quote(v)}" for k, v in launch_env(origin_url).items())
    inner = f'claude{flags} --cloud "$(cat {shlex.quote(brief_path)})"'
    return f"cd {shlex.quote(repo)} && " + (prefix + " " if prefix else "") + inner


def _glob_to_regex(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        out.append("[^/]*" if ch == "*" else "[^/]" if ch == "?" else re.escape(ch))
        i += 1
    return re.compile("^" + "".join(out) + "$")


_BRACE_RENAME = re.compile(r"^(.*)\{(.*) => (.*)\}(.*)$")


def _touched_paths(entry: str) -> list:
    """Paths one diff entry touches: both ends of a rename (`a => b`, `d/{a => b}/x`)."""
    brace = _BRACE_RENAME.match(entry)
    if brace:
        pre, old, new, post = brace.groups()
        return [pre + old + post, pre + new + post]
    if " => " in entry:
        return [p.strip() for p in entry.split(" => ", 1)]
    return [entry]


def scope_violations(changed_files, file_scope) -> list:
    """Changed paths that fall outside the task's fileScope (empty scope allows nothing).

    Spellings are normalised first (`./src/a.py`, `src//a.py`), and a rename is checked
    at both ends. The original entry is reported."""
    patterns = [_glob_to_regex(p) for p in (file_scope or [])]
    # TASK-571: a plain entry (no glob characters) also covers everything below it, so naming a folder works.
    patterns += [_glob_to_regex(p.rstrip("/") + "/**") for p in (file_scope or [])
                 if p and not any(c in p for c in "*?[") and p.rstrip("/")]
    bad = []
    for entry in changed_files or []:
        for raw in _touched_paths(entry):
            path = posixpath.normpath(raw) if raw else raw
            parts = path.split("/")
            escapes = path.startswith("/") or path == ".." or parts[0] == ".."
            planning = parts[0] == ".planning"
            if escapes or planning or not any(p.match(path) for p in patterns):
                bad.append(entry)
                break
    return bad


class PatchError(ValueError):
    """The text is not a patch we can read (nothing there, binary, unreadable). Do not retry."""


class PatchIncomplete(PatchError):
    """It looks like a patch but is wrapped, cut off or missing files. Widening the tab and
    reading again can help."""


_HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
_FILE_HEADERS = ("index ", "--- ", "+++ ", "new file mode", "deleted file mode", "old mode", "new mode",
                 "similarity index", "rename from", "rename to", "copy from", "copy to")
_WRAP_HINT = ("the patch text is wrapped or truncated; fetch the report again headless from the same "
              "session (ask that session to print the whole `git format-patch` output unwrapped) "
              "and never repair a patch by hand")
_DIFFSTAT_RE = re.compile(r"\b(\d+) files? changed\b")
_GIT_VERSION_RE = re.compile(r"^\d+(\.\d+)+")


def _is_trailer(body: list, i: int) -> bool:
    """`git format-patch` ends a patch with `-- ` and a version line. A wrapped line that
    happens to be exactly `--` must not be mistaken for it."""
    return body[i] == "--" and (i + 1 >= len(body) or bool(_GIT_VERSION_RE.match(body[i + 1])))


def extract_patch(screen_text: str) -> str:
    """Rebuild a `git apply`-able patch from the report text of a teleported session.

    The report reaches us as terminal screen text: every line carries the UI's indent,
    rows are padded with spaces to the window width, a blank context line shows as an
    empty line, a narrow window wraps long lines, and only the visible rows are returned.
    Nothing is repaired; anything that does not add up is refused:
    each hunk's line counts must match its `@@ -a,b +c,d @@` header, no hunk text may sit
    above the first `diff --git` header or after the point where the scan stopped, and the
    number of files must equal the `N files changed` diffstat that `git format-patch` prints
    before the patch.

    Limit: trailing whitespace on a patch line is lost with the padding and nothing here can
    see it, so after applying run `verify-applied`, which compares the files on disk with the
    post-image blob ids on the patch's `index` lines."""
    lines = [line.rstrip("\r") for line in screen_text.split("\n")]
    start = next((i for i, line in enumerate(lines) if line.lstrip().startswith("diff --git ")), None)
    if start is None:
        raise PatchError("no diff found in the report text")
    lead = lines[start][: len(lines[start]) - len(lines[start].lstrip())]

    def unindent(raw: str) -> str:
        raw = raw.rstrip(" ")  # the terminal pads rows with spaces only; keep tabs and \f in content
        if not raw:
            return ""
        return raw[len(lead):] if raw.startswith(lead) else raw

    head = [unindent(line) for line in lines[:start]]
    if any(_HUNK_RE.match(line) for line in head):
        raise PatchIncomplete("the report starts mid-patch (hunk lines above the first diff header); "
                              + _WRAP_HINT)
    body = [unindent(line) for line in lines[start:]]
    out: list = []
    i = 0
    while i < len(body):
        line = body[i]
        if _is_trailer(body, i):
            break
        match = _HUNK_RE.match(line)
        if match is None:
            if line.startswith("Binary files") or line.startswith("GIT binary patch"):
                raise PatchError("binary patches cannot be read from the screen")
            if line.startswith("diff --git ") or any(line.startswith(p) for p in _FILE_HEADERS):
                out.append(line)
                i += 1
                continue
            break  # report text after the patch
        out.append(line)
        i += 1
        old_left = int(match.group(1)) if match.group(1) is not None else 1
        new_left = int(match.group(2)) if match.group(2) is not None else 1
        while old_left > 0 or new_left > 0:
            if i >= len(body):
                raise PatchIncomplete(_WRAP_HINT)
            row = body[i]
            if row == "":
                row = " "  # a blank context line shows as an empty line
            if row[0] == "\\":
                out.append(row)
                i += 1
                continue
            if row[0] not in " +-":
                raise PatchIncomplete(_WRAP_HINT)
            if row[0] in " -":
                old_left -= 1
            if row[0] in " +":
                new_left -= 1
            if old_left < 0 or new_left < 0:
                raise PatchIncomplete(_WRAP_HINT)
            out.append(row)
            i += 1
        while i < len(body) and body[i].startswith("\\"):
            out.append(body[i])
            i += 1
        # What may follow a counted hunk: the end, the real trailer, a blank line, another
        # hunk or file. Anything else glued to it is patch text that did not fit the counts
        # (leftover lines, or the continuation of a wrapped last line), so refuse it.
        if (i < len(body) and body[i] != "" and not _is_trailer(body, i)
                and not body[i].startswith(("diff --git ", "@@"))):
            raise PatchIncomplete(_WRAP_HINT)
    if any(line.startswith("diff --git ") or _HUNK_RE.match(line) for line in body[i:]):
        raise PatchIncomplete("more diff text follows where the scan stopped (a blank or foreign "
                              "line inside the patch); " + _WRAP_HINT)
    if not any(_HUNK_RE.match(line) for line in out):
        raise PatchError("no diff found in the report text")
    files = sum(1 for line in out if line.startswith("diff --git "))
    stat = next((int(m.group(1)) for m in map(_DIFFSTAT_RE.search, head) if m), None)
    if stat is None:
        raise PatchIncomplete("the report has no diffstat summary (`N files changed`) above the patch, "
                              "so there is no way to confirm every file was read; " + _WRAP_HINT)
    if stat != files:
        raise PatchIncomplete(f"the diffstat says {stat} file(s) changed but {files} diff(s) were read; "
                              + _WRAP_HINT)
    return "\n".join(out) + "\n"


def verify_applied(patch_text: str, repo: str = ".") -> list:
    """Files whose content on disk differs from the post-image the patch promised.

    Every `diff --git` block carries `index <old>..<new>`; after a faithful apply
    `git hash-object <file>` starts with `<new>`. This sees what `git apply --check` cannot:
    a changed added line (for example lost trailing whitespace). A deleted file must be gone.
    A whole-file mismatch (a rebase changed another line) passes only when the block rebuilds
    `<new>` from its own pre-image blob and its reverse check holds on disk."""
    bad: list = []
    blocks: list = []
    for line in patch_text.split("\n"):
        if line.startswith("diff --git "):
            blocks.append([])
        if blocks:
            blocks[-1].append(line)
    for lines in blocks:
        parts = lines[0].split(" b/", 1)
        path = parts[1] if len(parts) == 2 else None
        deleted = any(line.startswith("deleted file mode") for line in lines)
        index = next((line.split(" ") for line in lines if line.startswith("index ")), None)
        if not path or not index:
            continue
        ids = index[1] if len(index) > 1 else ""
        old, new = ids.split("..")[0], ids.split("..")[-1]
        mode = next((line.split(" ")[-1] for line in lines if line.startswith("old mode ")),
                    index[2] if len(index) > 2 else "100644")
        target = os.path.join(repo, path)
        if deleted or set(new) == {"0"}:
            if os.path.exists(target):
                bad.append({"path": path, "expected": "absent", "actual": "present"})
            continue
        if not os.path.exists(target):
            bad.append({"path": path, "expected": new, "actual": None})
            continue
        done = subprocess.run(["git", "-C", repo, "hash-object", "--", path],
                              capture_output=True, text=True)
        actual = done.stdout.strip() if done.returncode == 0 else None
        if actual and actual.startswith(new):
            continue
        reason = _rebased_apply_ok(repo, path, old, new, mode, "\n".join(lines) + "\n")
        if reason:
            bad.append({"path": path, "expected": new, "actual": actual, "reason": reason})
    return bad


def _rebased_apply_ok(repo, path, old, new, mode, block):
    """None when `block` rebuilds `new` from the `old` blob in a private index and
    `git apply -R --check` of it holds on disk, else the reason it does not."""
    if not old or set(old) == {"0"}:
        return "no pre-image blob"
    found = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", f"{old}^{{blob}}"],
                           capture_output=True, text=True)
    full = found.stdout.strip()
    if found.returncode != 0 or len(full.split()) != 1:
        return "pre-image blob not found or ambiguous"
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(tmp, "index")}
        steps = [(["update-index", "--add", "--cacheinfo", f"{mode},{full},{path}"], None),
                 (["apply", "--cached", "--unidiff-zero"], block),
                 (["rev-parse", f":{path}"], None)]
        for args, stdin in steps:
            step = subprocess.run(["git", "-C", repo, *args], input=stdin, env=env,
                                  capture_output=True, text=True)
            if step.returncode != 0:
                return "patch text does not give the post-image blob"
        if not step.stdout.strip().startswith(new):
            return "patch text does not give the post-image blob"
    check = subprocess.run(["git", "-C", repo, "apply", "-R", "--unidiff-zero", "--check"],
                           input=block, capture_output=True, text=True)
    if check.returncode != 0:
        return "the hunks are not applied on disk"
    return None


_PROOF_VALUE_RE = re.compile(r"^<.*>$")
_ROUND_PREFIX = "ROUND: "
_RESULT_RE = re.compile(r"^RESULT: (.+) \| exit=(\d+) \| tests=(\d+|n/a) \| (pass|fail)(?: \((.{1,200})\))?$")
PATCH_LIMIT_BYTES = 40000  # UTF-8 bytes of one returned patch; cloud_brief.py keeps its own copy


def _followup_next(kind: str) -> str:
    if kind not in ("patch", "reprint"):
        raise ValueError(f"unknown follow-up kind: {kind!r}")
    return ("send a follow-up to the same session: cloud_launch.py followup --session <id> "
            f"--kind {kind} --nonce <n2>, wait, then fetch-result and "
            "accept --followup-report/--followup-nonce")


_FOLLOWUP_NEXT = _followup_next("patch")
_PATCH_PATH_RE = re.compile(r"[\w./~-]+\.(?:patch|diff)\b", re.I)
_ABOVE_RE = re.compile(r"\babove\b", re.I)
_SESSION_RE = re.compile(r"session_[A-Za-z0-9]+")


def _report_lines(text: str) -> list:
    """Report text as extract_patch reads it: no CR, no indent, no row padding."""
    return [line.rstrip("\r").strip() for line in text.split("\n")]


def _proof_blocks(lines: list) -> list:
    """(line index, host, cwd) for every `hostname=` line directly followed by a `pwd=` line."""
    return [(i, lines[i][len("hostname="):].strip(), lines[i + 1][len("pwd="):].strip())
            for i in range(len(lines) - 1)
            if lines[i].startswith("hostname=") and lines[i + 1].startswith("pwd=")]


def parse_cloud_proof(text: str):
    """(host, cwd) of the last CLOUD-PROOF block in the report text, or None when there is none."""
    blocks = _proof_blocks(_report_lines(text))
    return (blocks[-1][1], blocks[-1][2]) if blocks else None


# Page-text markers for `check`. The English markers are still synthetic. No localized marker is
# recorded: the finished-page label and footer also appear on running pages (P13), so the nonce rule
# in `page_state(text, nonce)` is the language-independent signal. Matching is case-insensitive and
# anything unmatched stays `unknown`.
PAGE_DONE_MARKERS = ("session complete", "task completed", "ready for review",
                     "create pull request", "view pull request")
PAGE_RUNNING_MARKERS = ("claude is working", "working...", "working\u2026", "thinking...",
                        "thinking\u2026", "stop session", "stop generating")


_LOADING = "Đang tải"
_LOADINGS = (_LOADING, "Loading")
_ECHO_MARKER = "Bạn đã nói:"
_ECHO_MARKERS = (_ECHO_MARKER, "You said:")
# The reply label; when the brief echo is collapsed ("Load earlier messages") only the report's
# own ROUND line is on the page, and it must follow this label.
_REPLY_MARKERS = ("Claude đã phản hồi:", "Claude responded:")
_REL_TIME_RE = re.compile(r"^(?:\d+|an?|one) (?:seconds?|minutes?|hours?|days?) ago$"
                          r"|^\d+ (?:giây|phút|giờ|ngày) trước$|^just now$|^vừa xong$", re.IGNORECASE)


def page_state(text, nonce=None) -> dict:
    """Classify the saved text of a session page. Fail-closed: a loading page is `unknown`; without
    a nonce `done` needs a done marker and no running marker; with a nonce `done` needs the line
    `ROUND: <nonce>` (the `ROUND` word case-insensitive, the nonce exact) at least twice, the last
    after the echoed brief (a line starting with `Bạn đã nói:`, which may carry brief text)."""
    text = text or ""
    lines = [line.strip() for line in text.split("\n")]
    others = [line for line in lines if line and line not in _LOADINGS]
    if text.strip() in _LOADINGS or (any(line in _LOADINGS for line in lines) and len(others) < 2):
        return {"state": "unknown", "evidence": "loading"}
    low = text.lower()
    done = next((m for m in PAGE_DONE_MARKERS if m in low), None)
    running = next((m for m in PAGE_RUNNING_MARKERS if m in low), None)
    if nonce:
        cut = len(_ROUND_PREFIX)
        hits = [i for i, line in enumerate(lines)
                if line[:cut].upper() == _ROUND_PREFIX and line[cut:] == nonce]
        said = [i for i, line in enumerate(lines) if line.startswith(_ECHO_MARKERS)]
        after = said[-1] if said else (hits[0] if hits else 0)
        met = len(hits) >= 2 and hits[-1] > after
        if not met and not said and len(hits) == 1:
            # Brief echo collapsed: the single hit must be the finished report's, so it needs the
            # exact `ROUND: ` case, a RESULT line between the reply label and it, and the message's
            # relative time ("2 minutes ago" / "2 phút trước") after it: a reply still streaming
            # has no timestamp yet.
            hit = hits[0]
            replies = [i for i, line in enumerate(lines) if line.startswith(_REPLY_MARKERS)]
            met = (bool(replies) and hit > replies[0] and lines[hit].startswith(_ROUND_PREFIX)
                   and any(line.startswith("RESULT: ") for line in lines[replies[0]:hit])
                   and any(_REL_TIME_RE.search(line) for line in lines[hit + 1:]))
        evidence = f"ROUND nonce x{len(hits)}"
        if running:
            return {"state": "unknown" if met else "running",
                    "evidence": f"{evidence}; {running!r}" if met else running}
        return {"state": "done" if met else "unknown", "evidence": evidence}
    if running and done:
        return {"state": "unknown", "evidence": f"both markers: {done!r} and {running!r}"}
    if running:
        return {"state": "running", "evidence": running}
    if done:
        return {"state": "done", "evidence": done}
    return {"state": "unknown", "evidence": ""}


def patch_status(report_text) -> str:
    """`inline` when the report text carries a diff with at least one hunk, else `none`."""
    lines = [line.strip() for line in (report_text or "").split("\n")]
    start = next((i for i, line in enumerate(lines) if line.startswith("diff --git ")), None)
    if start is not None and any(_HUNK_RE.match(line) for line in lines[start:]):
        return "inline"
    return "none"


def patch_pointer(report_text) -> str:
    """`path` when the text names a .patch/.diff file, `above` for an "above" pointer, else `none`."""
    text = report_text or ""
    if _PATCH_PATH_RE.search(text):
        return "path"
    return "above" if _ABOVE_RE.search(text) else "none"


def _outside_patch(raw_lines: list) -> list:
    """Report lines (stripped) without the patch body: the text from the first `diff --git`
    line to the end of the patch, walked with the hunk counts as `extract_patch` does. RESULT,
    ROUND and proof lines are only counted in what this returns."""
    start = next((i for i, line in enumerate(raw_lines) if line.lstrip().startswith("diff --git ")), None)
    if start is None:
        return [line.strip() for line in raw_lines]
    first = raw_lines[start]
    lead = first[: len(first) - len(first.lstrip())]

    def unindent(raw: str) -> str:
        raw = raw.rstrip(" ")
        if not raw:
            return ""
        return raw[len(lead):] if raw.startswith(lead) else raw

    body = [unindent(line) for line in raw_lines[start:]]
    i = 0
    while i < len(body):
        line = body[i]
        if _is_trailer(body, i):
            i += 2 if i + 1 < len(body) else 1
            break
        match = _HUNK_RE.match(line)
        if match is None:
            if line.startswith("GIT binary patch"):
                while i < len(body) and body[i] != "":
                    i += 1
                continue
            if line.startswith(("diff --git ", "Binary files ")) or any(line.startswith(p) for p in _FILE_HEADERS):
                i += 1
                continue
            break
        i += 1
        old_left = int(match.group(1)) if match.group(1) is not None else 1
        new_left = int(match.group(2)) if match.group(2) is not None else 1
        while i < len(body) and (old_left > 0 or new_left > 0 or body[i].startswith("\\")):
            row = body[i] or " "
            if row[0] != "\\":
                if row[0] not in " +-":
                    break
                old_left -= row[0] in " -"
                new_left -= row[0] in " +"
            i += 1
    return [line.strip() for line in raw_lines[:start]] + [line.strip() for line in raw_lines[start + i:]]


def _write_private(path: str, text: str) -> None:
    fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        os.fchmod(fh.fileno(), 0o600)
        fh.write(text)


DOC_OUT_NAMES = ("spec.md", "plan.md", "plan-review-findings.md")


def doc_out_problem(path):
    """Why `path` is not an allowed --doc-out target, else None: it must be
    .planning/tasks/TASK-<n>/{spec.md,plan.md,plan-review-findings.md}, not a symlink."""
    if not path:
        return "the path is empty"
    full = os.path.abspath(path)
    parent = os.path.dirname(full)
    if os.path.basename(full) not in DOC_OUT_NAMES:
        return f"the file name must be one of {', '.join(DOC_OUT_NAMES)}"
    if not re.fullmatch(r"TASK-\d+", os.path.basename(parent)):
        return "the folder must be named TASK-<number>"
    tasks = os.path.dirname(parent)
    if os.path.basename(tasks) != "tasks" or os.path.basename(os.path.dirname(tasks)) != ".planning":
        return "the folder must sit in .planning/tasks"
    if os.path.islink(full) or os.path.islink(parent):
        return "the file and its folder must not be symlinks"
    return None


def _write_text(path: str, text: str) -> None:
    """Replace `path` with `text` through a new temp file next to it."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def _git_runner(repo: str):
    def run(args, input_text=None):
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, input=input_text)
    return run


def _numstat_paths(out: str) -> list:
    """Files named by `git apply --numstat -z`; a rename shows an empty path then both names."""
    tokens, paths, i = out.split("\0"), [], 0
    while i < len(tokens):
        parts = tokens[i].split("\t", 2)
        i += 1
        if len(parts) < 3:
            continue
        if parts[2] == "":
            paths.extend(t for t in tokens[i:i + 2] if t)
            i += 2
        else:
            paths.append(parts[2])
    return paths


def _rename_sources(patch: str) -> list:
    return [line.split(" from ", 1)[1] for line in patch.split("\n")
            if line.startswith(("rename from ", "copy from "))]


_SEVERITIES = ("Critical", "Important", "Minor")
_FINDING_STATUSES = ("open", "fixed", "wontfix")
_CRITICAL_RE = re.compile(r"^CRITICAL: (\d+)$")


def _line_values(lines, prefix) -> list:
    return [line[len(prefix):].strip() for line in lines if line.startswith(prefix)]


def _findings_block(lines):
    """The parsed `findings-json` block: (findings, None) or (None, why)."""
    opens = [i for i, line in enumerate(lines) if line == "```" + FINDINGS_FENCE]
    if len(opens) != 1:
        return None, f"expected exactly one ```{FINDINGS_FENCE} block, found {len(opens)}"
    end = next((i for i in range(opens[0] + 1, len(lines)) if lines[i] == "```"), None)
    if end is None:
        return None, f"the {FINDINGS_FENCE} block is not closed"
    try:
        items = json.loads("\n".join(lines[opens[0] + 1:end]))
    except ValueError as err:
        return None, f"the {FINDINGS_FENCE} block is not valid JSON: {err}"
    if not isinstance(items, list):
        return None, "the findings block must hold a JSON list"
    seen = set()
    for n, item in enumerate(items):
        if not isinstance(item, dict):
            return None, f"finding {n} is not an object"
        fid = item.get("id")
        if not isinstance(fid, str) or not fid.strip() or fid in seen:
            return None, f"finding {n} needs a unique non-empty string id"
        seen.add(fid)
        if not isinstance(item.get("summary"), str) or not item["summary"].strip():
            return None, f"finding {fid} needs a non-empty string summary"
        if item.get("status") not in _FINDING_STATUSES:
            return None, f"finding {fid} status must be one of {_FINDING_STATUSES}"
        canon = {s.lower(): s for s in _SEVERITIES}.get(str(item.get("severity")).lower())
        if canon is None:
            return None, f"finding {fid} severity must be one of {_SEVERITIES}"
        item["severity"] = canon
        if not isinstance(item.get("location", ""), str):
            return None, f"finding {fid} location must be a string"
    return items, None


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_BOLD_LEAD_RE = re.compile(r"^\s*(?:[-*+]\s+)?\*\*(.+?)\*\*")
_NUMBERING_RE = re.compile(r"^\d+[.)]\s*")


_NO_QUESTIONS = {"none", "n/a", "-", "\u2014"}


def _open_questions_listed(rows):
    """True when the Open questions section holds a line other than a bare none marker (one
    leading `- `, `* ` or `+ ` list marker is dropped first)."""
    inside = False
    for line, kind, _, title in rows:
        if kind == "heading":
            inside = bool(re.search(r"\bopen questions\b", _NUMBERING_RE.sub("", title), re.I))
            continue
        item = re.sub(r"^[-*+] ", "", line.strip(), count=1)
        if inside and kind in ("text", "code") and line.strip() \
                and item.removesuffix(".").strip().lower() not in _NO_QUESTIONS:
            return True
    return False


def _doc_problem(purpose, raw_text, lines, verdict):
    """(check, detail) for the first rule the authored document breaks, else None. The text is
    taken from the raw report lines (`_report_lines` would strip its indentation) and is added to
    the verdict as `doc`."""
    begin, end = DOC_FENCES[purpose]
    raw = [line.rstrip("\r") for line in (raw_text or "").split("\n")]
    starts = [i for i, line in enumerate(raw) if line.strip() == begin]
    stops = [i for i, line in enumerate(raw) if line.strip() == end]
    if len(starts) != 1 or len(stops) != 1 or starts[0] > stops[0]:
        return "doc", (f"expected exactly one `{begin}` line followed by exactly one `{end}` line, "
                       f"found {len(starts)} and {len(stops)}")
    body = [line.rstrip() for line in raw[starts[0] + 1:stops[0]]]
    while body and not body[0]:
        body.pop(0)
    while body and not body[-1]:
        body.pop()
    if not body:
        return "doc", f"the text between `{begin}` and `{end}` is empty"
    text = "\n".join(body) + "\n"
    outside = [line.strip() for line in raw[:starts[0]] + raw[stops[0] + 1:]]
    hashes = _line_values(outside, DOC_SHA_PREFIX)
    if len(hashes) != 1 or not _SHA256_RE.match(hashes[0]):
        return "doc-hash", f"expected exactly one `{DOC_SHA_PREFIX} <64 hex>` line, found {hashes or 'none'}"
    actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
    bare = hashlib.sha256(text[:-1].encode("utf-8")).hexdigest()
    if hashes[0] not in (actual, bare):
        return "doc-hash", f"{DOC_SHA_PREFIX} {hashes[0]} does not match the text, whose hash is {actual}"
    rows, closed = _scan(text.rstrip("\n"))
    if not closed:
        return "doc-structure", "a code fence in the document never closes"
    titles = [_NUMBERING_RE.sub("", title) for _, kind, _, title in rows if kind == "heading"]
    for line, kind, _, _ in rows:
        match = kind == "text" and _BOLD_LEAD_RE.match(line)
        if match:
            titles.append(_NUMBERING_RE.sub("", match.group(1).strip().rstrip(":").strip()))

    def has(pattern):
        return any(re.search(rf"\b(?:{pattern})\b", title, re.I) for title in titles)

    missing = [name for name, pattern in DOC_SECTIONS[purpose] if not has(pattern)]
    if missing:
        return "doc-structure", f"required section missing: {', '.join(missing)}"
    if purpose == "spec-check":
        counts = _line_values(outside, QUESTIONS_PREFIX)
        if len(counts) != 1 or not counts[0].isdigit():
            return "doc-structure", f"expected exactly one numeric `{QUESTIONS_PREFIX} <n>` line, found {counts or 'none'}"
        verdict["questions"] = int(counts[0])
        if verdict["questions"] and not has("open questions"):
            return "doc-structure", "QUESTIONS is above 0 but the document has no Open questions heading"
        if not verdict["questions"] and _open_questions_listed(rows):
            return "doc-structure", "QUESTIONS is 0 but the Open questions section lists questions"
    verdict["doc"] = text
    return None


def _purpose_problem(purpose, lines, head, verdict, raw=None):
    """(check, detail) for the first purpose rule the report breaks, else None. Adds `verdict`,
    `head` and `findings` to the accepted verdict dict."""
    verdict["purpose"] = purpose
    if purpose in AUTHOR_PURPOSES:
        return _doc_problem(purpose, raw, lines, verdict)
    if purpose in ("review", "verify"):
        reported = _line_values(lines, REVIEWED_HEAD_PREFIX)
        if len(reported) != 1 or not head or reported[0].lower() != head.lower():
            return "head", (f"expected exactly one `{REVIEWED_HEAD_PREFIX} {head}` line, "
                            f"found {reported or 'none'}")
        verdict["head"] = head
    allowed = PURPOSE_VERDICTS.get(purpose)
    if not allowed:
        return None
    found = [v for v in _line_values(lines, VERDICT_PREFIX) if v in allowed]
    if len(found) != 1:
        return "verdict", f"expected exactly one `{VERDICT_PREFIX} {'|'.join(allowed)}` line, found {len(found)}"
    word = verdict["verdict"] = found[0]
    if purpose == "plan-review":
        counts = _line_values(lines, "CRITICAL:")
        match = _CRITICAL_RE.match("CRITICAL: " + counts[0]) if len(counts) == 1 else None
        if not match:
            return "verdict", "expected exactly one `CRITICAL: <n>` line"
        critical = verdict["critical"] = int(match.group(1))
        if (word == "PASS") != (critical == 0):
            return "verdict", f"VERDICT {word} does not match CRITICAL: {critical}"
        return None
    items, why = _findings_block(lines)
    if why:
        return "findings", why
    verdict["findings"] = items
    blocking = [f["id"] for f in items
                if f["status"] == "open" and f["severity"] in ("Critical", "Important")]
    if word != "CHANGES_REQUIRED" and blocking:
        return "verdict", f"VERDICT {word} but open Critical/Important findings: {', '.join(blocking)}"
    if word == "CHANGES_REQUIRED" and not blocking:
        return "verdict", "VERDICT CHANGES_REQUIRED but no open Critical or Important finding"
    return None


def report_semantics(kind, report_text, verify_commands, nonce, evidence, round_before=None,
                     local_verify=False):
    """Validate nonce and measured/result claims independently of execution provenance.
    With `local_verify` (mode prefer, a platform the cloud lacks) a bad or missing RESULT does not
    fail: the verdict passes with `localVerifyRequired` and the caller re-runs verify locally."""
    def fail(check, detail):
        if check == "verify" and local_verify:
            return 0, {"pass": True, "kind": kind, "results": [], "localVerifyRequired": True,
                       "evidenceChecks": f"{evidence};cloud-verify-not-accepted",
                       "warnings": [f"cloud verify not accepted ({detail}); re-run verify locally"]}
        return 2, {"pass": False, "failedCheck": check, "detail": detail}

    lines = _outside_patch(report_text.split("\n"))
    rounds = [i for i, line in enumerate(lines) if line == _ROUND_PREFIX + nonce]
    late = bool(rounds and round_before is not None and rounds[0] > round_before)
    if len(rounds) != 1 or late:
        before = " before the CLOUD-PROOF block" if round_before is not None else ""
        return fail("nonce", f"expected exactly one `ROUND: {nonce}` line{before}, "
                             f"found {len(rounds)}" + (" (after it)" if late else ""))
    found: dict = {}
    for line in lines:
        match = _RESULT_RE.match(line)
        if match:
            found.setdefault(match.group(1), []).append(match.groups()[1:])
    stray = [c for c in found if c not in verify_commands]
    if stray:
        return fail("verify", f"RESULT line for a command outside the verify list: {stray[0]}")
    results, tests_total, warnings = [], 0, []
    for command in verify_commands:
        rows = found.get(command, [])
        if not rows:
            return fail("verify", f"no valid RESULT line for {command} (a RESULT line must end with "
                                  "| pass or | fail, optionally followed by (note))")
        if len(rows) != 1:
            return fail("verify", f"expected exactly one RESULT line for {command!r}, found {len(rows)}")
        code, tests, word, note = rows[0]
        if code != "0" or word != "pass":
            return fail("verify", f"{command!r} reported exit={code} {word}")
        tests_total += int(tests) if tests.isdigit() else 0
        row = {"command": command, "exit": 0, "tests": tests, "status": word}
        if note:
            row["note"] = note
            warnings.append(f"RESULT for {command} carried a note: {note}")
        results.append(row)
    verdict = {"pass": True, "kind": kind, "results": results,
               "evidenceChecks": f"{evidence};commands={len(results)};tests={tests_total}"}
    if warnings:
        verdict["warnings"] = warnings
    return 0, verdict


def accept_report(kind, report_text, session, local_host, local_cwd, verify_commands, nonce,
                  scope=None, repo=None, run=None, extract=None, verify_applied=None,
                  followup_report=None, followup_nonce=None, purpose=None, head=None,
                  local_verify=False):
    """Decide whether a returned cloud report is accepted. Returns (exit code, verdict dict).

    Checks run in order and stop at the first failure (exit 2, verdict names `failedCheck`):
    cloud-proof, host, cwd, nonce, verify; for kind `write` then patch / patch-incomplete, scope,
    apply-check, apply, verify-applied. Only `git apply` and `git apply -R` change the tree.

    With `followup_report` and `followup_nonce` the patch, a `ROUND: <followup_nonce>` line and a
    CLOUD-PROOF block come from the follow-up report (failedCheck `followup-nonce` or
    `followup-proof`); the RESULT lines still come from the first report.

    With `purpose` (explore only) the report must also pass `head` (REVIEWED-HEAD equals `head`,
    review and verify), `verdict` (exactly one valid VERDICT line, consistent with the findings
    or the CRITICAL count) and `findings` (review: one valid `findings-json` block); the
    validated findings come back in the verdict under `findings`. For `spec-check` and
    `plan-author` the report must carry a marked document block with a matching `DOC-SHA256` and
    the required sections (failedCheck `doc`, `doc-hash`, `doc-structure`); the text comes back
    in the verdict under `doc`, and `questions` for `spec-check`."""
    extract = extract or extract_patch
    verify_applied = verify_applied or globals()["verify_applied"]

    def fail(check, detail, **more):
        return 2, {"pass": False, "failedCheck": check, "detail": detail, **more}

    def proof_problem(lines):
        """(check, detail) when the last proof block is missing, foreign or this machine, else (at, None)."""
        blocks = _proof_blocks(lines)
        if not blocks or not blocks[-1][1] or not blocks[-1][2] or any(
                _PROOF_VALUE_RE.match(v) for v in blocks[-1][1:]):
            return "cloud-proof", "no CLOUD-PROOF block with a real hostname= and pwd= was found"
        at, host, cwd = blocks[-1]
        if _first_label(host) == _first_label(local_host):
            return "host", f"the report's host {host!r} is this machine"
        local = local_cwd.strip().rstrip("/")
        if cwd.strip() == local or cwd.strip().startswith(local + "/"):
            return "cwd", f"the report's pwd {cwd!r} is inside this machine's working directory"
        return at, None

    lines = _outside_patch(report_text.split("\n"))
    at, problem = proof_problem(lines)
    if problem:
        return fail(at, problem)
    code, verdict = report_semantics(kind, report_text, verify_commands, nonce,
                                     f"cloud-claimed;session={session}", round_before=at,
                                     local_verify=local_verify and kind == "write")
    if code:
        return code, verdict
    if kind != "write":
        if purpose:
            bad = _purpose_problem(purpose, lines, head, verdict, raw=report_text)
            if bad:
                return fail(*bad)
        return 0, verdict
    run = run or _git_runner(repo)
    patch_source = report_text
    if followup_report is not None:
        flines = _outside_patch(followup_report.split("\n"))
        frounds = [i for i, line in enumerate(flines) if line == _ROUND_PREFIX + followup_nonce]
        if len(frounds) != 1:
            return fail("followup-nonce", f"expected exactly one `ROUND: {followup_nonce}` line in the "
                                          f"follow-up report, found {len(frounds)}")
        fat, fproblem = proof_problem(flines)
        if fproblem:
            return fail("followup-proof", fproblem)
        if frounds[0] > fat:
            return fail("followup-nonce", f"`ROUND: {followup_nonce}` comes after the follow-up's CLOUD-PROOF block")
        patch_source = followup_report
    try:
        patch = extract(patch_source)
    except PatchIncomplete as err:
        return fail("patch-incomplete", str(err), next=_followup_next("patch"))
    except PatchError as err:
        if any(line.lstrip().startswith("diff --git ") for line in patch_source.split("\n")):
            return fail("patch", str(err))
        pointer = patch_pointer(patch_source)
        cause = "missing" if pointer == "none" else "pointer"
        return fail("patch", f"{err} (cause: {cause})", pointer=pointer, next=_followup_next("patch"))
    size = len(patch.encode("utf-8"))
    if size > PATCH_LIMIT_BYTES:
        verdict.setdefault("warnings", []).append(f"patch-large: {size} bytes")
    numstat = run(["apply", "--numstat", "-z"], patch)
    if numstat.returncode != 0:
        return fail("patch", f"git apply could not read the patch: {numstat.stderr.strip()}")
    files = _numstat_paths(numstat.stdout)
    touched = files + _rename_sources(patch)
    bad = scope_violations(touched, scope or [])
    if bad:
        return fail("scope", f"outside the task's file scope: {', '.join(bad)}", files=bad)
    checked = run(["apply", "--unidiff-zero", "--check"], patch)
    if checked.returncode != 0:
        return fail("apply-check", checked.stderr.strip(), next=_followup_next("reprint"))
    applied = run(["apply", "--unidiff-zero"], patch)
    if applied.returncode != 0:
        return fail("apply", applied.stderr.strip())
    mismatches = verify_applied(patch, repo)
    if mismatches:
        reverted = run(["apply", "-R", "--unidiff-zero"], patch)
        if reverted.returncode != 0:
            return fail("rollback-failed", "git apply -R failed; these files are left changed: "
                        + ", ".join(files), files=files)
        return fail("verify-applied", "files on disk differ from the post-image blob ids; "
                    "the patch was rolled back", mismatches=mismatches)
    verdict["files"] = files
    return 0, verdict


def _applescript_quote(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def build_applescript(command: str, window_id) -> str:
    """AppleScript that runs `command` in the reused tab, or in a new titled window.

    A new window's id is read from the tab `do script` returned, not from "the
    front window", which can change under a user who switches focus."""
    quoted = _applescript_quote(command)
    if window_id is not None:
        return ('tell application "Terminal"\n'
                f'  do script "{quoted}" in tab 1 of window id {int(window_id)}\n'
                f'  return {int(window_id)}\n'
                'end tell')
    return ('tell application "Terminal"\n'
            f'  set t to do script "{quoted}"\n'
            f'  set custom title of t to "{TERMINAL_TITLE}"\n'
            '  return id of (first window whose tabs contains t)\n'
            'end tell')


def choose_terminal(saved_window_id, window_exists: bool, tab_busy: bool):
    """Reuse the saved window only when it still exists and is idle."""
    if saved_window_id is not None and window_exists and not tab_busy:
        return ("reuse", saved_window_id)
    return ("new", None)


def _osascript(script: str) -> str:
    done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or "osascript failed")
    return done.stdout.strip()


def _load_window_id(state_file: str):
    try:
        with open(state_file, encoding="utf-8") as fh:
            value = json.load(fh).get("windowId")
        return value if isinstance(value, int) and not isinstance(value, bool) else None
    except (OSError, ValueError, AttributeError):
        return None


def _save_window_id(state_file: str, window_id: int) -> None:
    tmp = f"{state_file}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"windowId": window_id}, fh)
    os.replace(tmp, state_file)


def _probe_window(window_id, osascript):
    """(exists, busy) for the saved window; any osascript failure counts as gone."""
    if window_id is None:
        return (False, False)
    try:
        busy = osascript(f'tell application "Terminal" to get busy of tab 1 of window id {int(window_id)}')
    except (RuntimeError, subprocess.SubprocessError):
        return (False, False)
    return (True, busy.lower() == "true")


def _read_history(window_id: int, osascript) -> str:
    return osascript(f'tell application "Terminal" to get history of tab 1 of window id {int(window_id)}')


def _session_ids(text: str) -> set:
    return {m.group(0) for m in re.finditer(r"session_[A-Za-z0-9]+", text or "")}


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def launch(brief_path: str, repo: str, origin_url: str, model=None, effort=None,
           timeout: float = 90.0, osascript=_osascript, sleep=time.sleep,
           state_file: str = STATE_FILE, delete_brief: bool = False, stage_files=None) -> dict:
    """Run `claude --cloud` on the brief file in a terminal, wait for the new banner.

    `model` and `effort` are passed as flags when the session opens (None keeps the
    cloud default); nothing is queued after it starts. Raises ValueError on a bad
    model or effort, BannerError when the banner never shows up (a banner left over
    from an earlier run in a reused tab does not count) and RuntimeError when the
    terminal answers with no window id; nothing is retried or replaced by a local
    run. With `delete_brief` the brief file is removed on every exit: the shell
    reads it once at launch and it should not linger. Every raised error carries
    `stage`: `start` before the terminal is asked to run the command (safe to
    relaunch), `banner` from then on (a session may already exist). `stage_files`, when
    given, runs first (e.g. `stage_untracked`); its list is returned as `staged`."""
    stage = "start"
    try:
        command = build_command(brief_path, repo, origin_url, model=model, effort=effort)
        staged = stage_files() if stage_files else None
        saved = _load_window_id(state_file)
        exists, busy = _probe_window(saved, osascript)
        kind, reuse_id = choose_terminal(saved, exists, busy)
        seen = set()
        if kind == "reuse":
            try:
                seen = _session_ids(_read_history(reuse_id, osascript))
            except (RuntimeError, subprocess.SubprocessError):
                kind = "new"  # unreadable tab: a fresh window needs no history to diff
        # From the `do script` call on a session may exist, even when the call itself fails
        # (a later line of the script or the osascript timeout): a caller retry could duplicate it.
        stage = "banner"
        started = osascript(build_applescript(command, reuse_id if kind == "reuse" else None))
        try:
            window = int(started)
        except (TypeError, ValueError):
            raise RuntimeError(f"terminal did not return a window id: {started!r}") from None
        try:  # the state file only enables window reuse; never let it orphan a started session
            os.makedirs(os.path.dirname(state_file) or ".", exist_ok=True)
            _save_window_id(state_file, window)
        except OSError:
            pass
        deadline = time.time() + timeout
        banner, last_error = None, BannerError("no output yet")
        while True:
            try:
                banner = parse_banner(_read_history(window, osascript), ignore_ids=seen)
                break
            except BannerError as err:
                last_error = err
            except (RuntimeError, subprocess.SubprocessError) as err:
                last_error = err  # a transient osascript failure; the session keeps running
            if time.time() >= deadline:
                raise BannerError(f"banner not seen within {timeout:.0f}s: {last_error}")
            sleep(2)
        return banner if staged is None else {**banner, "staged": staged}
    except Exception as err:
        err.stage = stage
        raise
    finally:
        if delete_brief:
            _remove_quietly(brief_path)


def _heartbeat_argv(task, holder, context, ttl, repo=".") -> list:
    """The engine verb that refreshes the lease; every chunk repeats the same `--ttl`.
    No shell and no `--host` (the lease identity guard compares it with the acquire default)."""
    return [sys.executable, os.path.join(_HERE, "task_state.py"), "--repo", repo, "lease", task,
            "heartbeat", "--holder", holder, "--context", context, "--ttl", str(ttl)]


def _run_heartbeat(argv, run=subprocess.run):
    try:
        done = run(argv, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return 2, "heartbeat timed out"
    except OSError as exc:
        return 2, f"heartbeat could not run: {exc}"
    return done.returncode, (done.stderr or done.stdout).strip()


def wait_for(minutes, url=None, heartbeat_argv=None, every=240, sleep=time.sleep, clock=time.monotonic,
             heartbeat=_run_heartbeat) -> tuple:
    """Sleep in chunks of at most `every` seconds, never past `minutes` in total.

    Returns (exit code, JSON-able result). With `heartbeat_argv` the lease is refreshed before
    every chunk; a failed heartbeat stops at once with its reason and code 2."""
    total = minutes * 60
    start = clock()
    while True:
        waited = clock() - start
        if waited >= total:
            return 0, {"deadline": True, "url": url, "waitedSeconds": int(waited)}
        if heartbeat_argv:
            code, reason = heartbeat(heartbeat_argv)
            if code != 0:
                return 2, {"deadline": False, "url": url, "waitedSeconds": int(waited),
                           "error": reason or f"heartbeat failed (exit {code})"}
        sleep(max(0, min(every, total - waited)))


_SAVED_RE = re.compile(
    r"^[ \t]*Output too large \(\d+(?:\.\d+)?(?:KB|MB)\)\. Full output saved to: (/[^\n]*?)[ \t]*$", re.M)
_SAVED_MAX_BYTES = 16 * 1024 * 1024


def followup_message(kind: str, nonce2: str) -> str:
    """The text sent to the same session: kinds write, explore (no patch), patch, reprint."""
    # TASK-511: without the echo, `check --nonce` stays `unknown` on a finished session.
    closing = ["Do not run the full suite or the affected command.",
               f"Put the line `ROUND: {nonce2}` on its own line right before the CLOUD-PROOF block.",
               "End with the CLOUD-PROOF block (hostname= and pwd=)."]
    if kind == "patch":
        return "\n".join([
            f"ROUND: {nonce2}",
            'Your report had no patch in the message: a file path or a pointer such as "see above" is not a patch.',
            "Commit once if you have not. Run `git format-patch -1 -U0 --stdout` in the shell, copy the tool "
            "result character for character into one fenced block (never retype it), and print nothing else long.",
            f"If the patch is over {PATCH_LIMIT_BYTES} bytes, split the work into several commits and "
            "return the first one only."] + closing) + "\n"
    if kind == "reprint":
        return "\n".join([
            f"ROUND: {nonce2}",
            "`git apply --check` failed on the patch in your report.",
            "Run `git format-patch -1 -U0 --stdout` again without changing the commit, copy the tool result "
            "character for character into one fenced block, and never retype it."] + closing) + "\n"
    if kind not in ("write", "explore"):
        raise ValueError(f"unknown follow-up kind: {kind!r}")
    lines = [f"ROUND: {nonce2}",
             "Your report had no patch. Commit once if you have not, then print the full patch."]
    if kind == "write":
        lines.append("Print `git format-patch -1 -U0 --stdout` right after the RESULT lines.")
    lines += closing
    return "\n".join(lines) + "\n"


def build_followup(session: str, message: str) -> list:
    """argv (no shell) for a same-session follow-up; refuses a malformed session id."""
    if not isinstance(session, str) or not _SESSION_RE.fullmatch(session):
        raise ValueError(f"invalid session id: {session!r}")
    return ["claude", "-p", message, "--cloud", session]


def _saved_output_path(stdout: str, root: str, home=None):
    """File the harness saved a large output to, when stdout points at one under `root` or
    under `<home>/.claude/projects` (the harness project store); at most 16 MB."""
    roots = [os.path.realpath(root),
             os.path.realpath(os.path.join(home or os.path.expanduser("~"), ".claude", "projects"))]
    for match in _SAVED_RE.finditer(stdout):
        path = os.path.realpath(match.group(1))
        if (any(path.startswith(r + os.sep) for r in roots) and os.path.isfile(path)
                and os.path.getsize(path) <= _SAVED_MAX_BYTES):
            return path
    return None


def _round_state(text: str, nonce: str) -> str:
    stripped = (text or "").strip()
    if not stripped or stripped == "NO-MESSAGE":
        return "running"
    if not any(line.strip() == f"{_ROUND_PREFIX}{nonce}" for line in stripped.split("\n")):
        return "running"
    return "done"


def fetch_result(session, nonce, kind, out, repo, page_state_value=None, run=subprocess.run,
                 timeout=540, home=None) -> tuple:
    """Read a finished session headless from a clean detached scratch worktree.

    A write session must have a `done` page first: reading a running one destroys its
    uncommitted work (P13). An explore session given a page state must be `done` too. Returns (exit code, result); the worktree is always removed and
    a large output the harness saved to a file is copied out before that."""
    result = {"state": "unknown", "patchPresent": False, "bytes": 0, "out": out}
    if kind == "write" and page_state_value != "done":
        return 2, {**result, "error": "a write session is read only after its page check says done"}
    if kind == "explore" and page_state_value is not None and page_state_value != "done":
        return 2, {**result, "error": "an explore session with a page check is read only after it says done"}
    base = os.path.join(repo, ".claude", "worktrees")
    os.makedirs(base, exist_ok=True)
    tree = tempfile.mkdtemp(prefix="axon-read-", dir=base)
    os.rmdir(tree)
    added = False
    try:
        added = run(["git", "-C", repo, "worktree", "add", "--detach", tree, "HEAD"],
                    capture_output=True, text=True, timeout=120).returncode == 0
        if not added:
            return 0, {**result, "error": "cannot create the scratch worktree"}
        ask = ("If you have not finished the brief yet, continue it to the end and then give your final "
               "report. Otherwise print your last report again, exactly as written, including the line "
               f"ROUND: {nonce}.")
        try:
            done = run(["claude", "-p", ask, "--teleport", session], cwd=tree,
                       capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return 0, result
        if done.returncode != 0:
            return 0, result
        text = done.stdout or ""
        saved = _saved_output_path(text, tree, home)
        if saved:
            with open(saved, encoding="utf-8") as fh:
                text = fh.read()
        elif _SAVED_RE.search(text) and _round_state(text, nonce) != "done":
            return 0, result  # a pointer to saved output that is not a file we can read: unknown
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        state = _round_state(text, nonce)
        found = {"state": state, "patchPresent": patch_status(text) == "inline",
                 "bytes": len(text.encode("utf-8")), "out": out}
        if kind == "write" and state == "done" and not found["patchPresent"]:
            found["hint"] = _followup_next("patch")
        return 0, found
    finally:
        if added:
            removed = run(["git", "-C", repo, "worktree", "remove", "--force", tree],
                          capture_output=True, text=True, timeout=120)
            if removed.returncode != 0:
                shutil.rmtree(tree, ignore_errors=True)
                run(["git", "-C", repo, "worktree", "prune"], capture_output=True, text=True, timeout=120)
        shutil.rmtree(tree, ignore_errors=True)


def _signed_in() -> bool:
    done = subprocess.run(["claude", "auth", "status", "--json"], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        return False
    try:
        data = json.loads(done.stdout)
    except ValueError:
        return False
    # Shape verified against `claude auth status --json`: cloud sessions need a
    # claude.ai login on the first-party provider, not an API key or Bedrock.
    return (data.get("loggedIn") is True and data.get("authMethod") == "claude.ai"
            and data.get("apiProvider") == "firstParty")


def _machine_capability():
    """None when this machine can run `claude --cloud`, else the first missing piece.

    The sign-in probe is guarded: without a `claude` binary it would raise instead
    of reporting the missing binary."""
    return capability(sys.platform, lambda n: shutil.which(n) is not None,
                      _signed_in() if shutil.which("claude") else False)


def _api_capability(host: str, readiness: dict):
    """API dispatch needs a registered caller, CLI and usable credential only."""
    if host not in _known_hosts():
        return "unknown calling host"
    if not shutil.which("claude"):
        return "claude CLI not found on PATH"
    if readiness.get("status") not in ("present", "ok"):
        return readiness.get("reason") or "API key is not ready"
    return None


def _host_capability(host: str, backend="session", key_source=cloud_api.DEFAULT_KEY_SOURCE):
    """None when `host` can run cloud mode here, else why not.

    A host without a launcher is refused before the machine is looked at: Codex on a
    Mac that has `claude` installed must not be routed to `claude --cloud`."""
    if backend == "api":
        return _api_capability(host, cloud_api.key_status(key_source))
    if backend != "session":
        return "invalid cloud backend"
    if host not in CLOUD_LAUNCHERS:
        return f"no cloud launcher for host {host}"
    return _machine_capability()


def _known_hosts():
    # `axon_state` lives next to this script; a spec-loaded copy has no sys.path entry for it.
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    from axon_state.platforms import HOST_CAPABILITIES
    return sorted(HOST_CAPABILITIES)


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _session_id(text: str) -> str:
    if not _SESSION_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"invalid session id: {text!r}")
    return text


def _nonce_arg(text: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", text):
        raise argparse.ArgumentTypeError(f"invalid nonce: {text!r}")
    return text


def _model_name(text: str) -> str:
    """argparse type for `--model`: a bad name is a usage error (exit 3), not a traceback."""
    if not _MODEL_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"invalid model name: {text!r}")
    return text


class _Parser(argparse.ArgumentParser):
    """Usage errors exit 3, so for `route` exit 2 only ever means it decided to stop.

    An agent reads the exit code; a mistyped flag must not look like a decided `stop`
    (which always prints its JSON on stdout). The other subcommands keep their own
    runtime codes."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def main(argv=None) -> int:
    parser = _Parser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("capability", help="print `ok`, or the first missing capability")
    parse = sub.add_parser("parse-banner", help="read terminal text on stdin, print the banner JSON")
    parse.add_argument("--file")
    scope = sub.add_parser("scope-violations", help="print changed files outside the scope")
    scope.add_argument("--scope", required=True, help="comma-separated globs")
    scope.add_argument("files", nargs="*")
    extract_cmd = sub.add_parser(
        "extract-patch",
        help="rebuild a git-apply patch from teleported report text "
             "(exit 2: wrapped/cut/incomplete, widen the tab and read again; exit 4: not a patch or unreadable)")
    extract_cmd.add_argument("--file", required=True, help="text file with the screen contents")
    verify_cmd = sub.add_parser(
        "verify-applied",
        help="after applying a patch, compare each file with the post-image blob id on its `index` line "
             "(exit 2 on any mismatch, printing them as JSON)")
    verify_cmd.add_argument("--patch", required=True, help="the patch file that was applied")
    verify_cmd.add_argument("--repo", default=".")
    accept_cmd = sub.add_parser(
        "accept",
        help="decide whether a returned cloud report is accepted (exit 0 pass, 2 a check failed, 3 usage)")
    accept_cmd.add_argument("--kind", required=True, choices=("write", "explore"))
    accept_cmd.add_argument("--report", required=True, help="text file with the report")
    accept_cmd.add_argument("--session", required=True, type=_session_id)
    accept_cmd.add_argument("--local-host", required=True)
    accept_cmd.add_argument("--local-cwd", required=True)
    accept_cmd.add_argument("--verify", required=True, help="file with one verify command per line")
    accept_cmd.add_argument("--nonce", required=True)
    accept_cmd.add_argument("--scope", help="comma-separated globs (write)")
    accept_cmd.add_argument("--repo", help="repository root (write)")
    accept_cmd.add_argument("--followup-report", help="text file with the follow-up report (write): the patch, "
                            "its ROUND line and its CLOUD-PROOF block")
    accept_cmd.add_argument("--followup-nonce", help="the nonce asked of the follow-up (with --followup-report)")
    accept_cmd.add_argument("--purpose", choices=sorted(("spec-check", "plan-author", "plan-review", "review", "verify", "research")),
                            help="explore purpose of the brief: checks the verdict, head and findings lines")
    accept_cmd.add_argument("--head", help="the Head sha stamped in the brief (review and verify)")
    accept_cmd.add_argument("--findings-out", help="write the validated review findings here (mode 0600)")
    accept_cmd.add_argument("--doc-out", help="write the validated spec-check or plan-author text, or the "
                            "plan-review report lines, here (default permissions)")
    accept_cmd.add_argument("--local-verify", action="store_true",
                            help="write under mode prefer: a failed or missing cloud RESULT does not block "
                            "applying; the verdict says localVerifyRequired and verify re-runs locally")
    accept_cmd.add_argument("--json", action="store_true", help="accepted for callers; the verdict is always JSON")
    check_cmd = sub.add_parser(
        "check", help="classify saved session-page text (exit 0 done, 2 running, 3 unknown)")
    check_cmd.add_argument("--page-file", required=True, help="text file with the session page contents")
    check_cmd.add_argument("--nonce", help="the round nonce; the page is done only when "
                                           "`ROUND: <nonce>` appears at least twice")
    wait_cmd = sub.add_parser("wait", help="sleep in bounded chunks, heartbeating the lease; exit 0 at the deadline")
    wait_cmd.add_argument("--minutes", required=True, type=_positive_int)
    wait_cmd.add_argument("--url")
    wait_cmd.add_argument("--heartbeat-lease", metavar="TASK")
    wait_cmd.add_argument("--holder")
    wait_cmd.add_argument("--context")
    wait_cmd.add_argument("--ttl", type=_positive_int)
    wait_cmd.add_argument("--every", type=_positive_int, default=240)
    fetch_cmd = sub.add_parser(
        "fetch-result", help="read a session's report headless from a scratch worktree "
                             "(a write kind needs a done --page-file; exit 2 otherwise)")
    fetch_cmd.add_argument("--session", required=True, type=_session_id)
    fetch_cmd.add_argument("--nonce", required=True)
    fetch_cmd.add_argument("--kind", required=True, choices=("write", "explore"))
    fetch_cmd.add_argument("--out", required=True)
    fetch_cmd.add_argument("--page-file")
    fetch_cmd.add_argument("--repo", default=".")
    followup_cmd = sub.add_parser("followup", help="send a follow-up message to the same cloud session")
    followup_cmd.add_argument("--session", required=True, type=_session_id)
    source = followup_cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--message-file")
    source.add_argument("--kind", choices=("patch", "reprint"))
    followup_cmd.add_argument("--nonce", type=_nonce_arg)
    launch_cmd = sub.add_parser("launch", help="run `claude --cloud` on a brief file in a terminal")
    launch_cmd.add_argument("--brief", required=True, help="path to the brief file (read by the shell, not typed)")
    launch_cmd.add_argument("--repo", default=".")
    launch_cmd.add_argument("--origin", default="")
    launch_cmd.add_argument("--model", type=_model_name,
                            help="cloud model name passed to `claude --model` at open (omit for the default)")
    launch_cmd.add_argument("--effort", choices=EFFORTS,
                            help="effort passed to `claude --effort` at open (omit for the default)")
    launch_cmd.add_argument("--delete-brief", action="store_true",
                            help="remove the brief file once the launch finishes or fails")
    launch_cmd.add_argument("--artifacts", help="the `artifacts` value from `cloud get`: generated "
                            "paths left out when untracked files are staged for the bundle")
    route_cmd = sub.add_parser("route", help="decide cloud / local / stop for one execute run")
    route_cmd.add_argument("--host", required=True, choices=_known_hosts(),
                           help="the calling host's id (never guessed)")
    route_cmd.add_argument("--mode", required=True, choices=CLOUD_MODES)
    route_cmd.add_argument("--repo", default=".")
    route_cmd.add_argument("--backend", choices=("session", "api"))
    route_cmd.add_argument("--key-source")
    route_cmd.add_argument("--cloud", action="store_true", help="the user typed --cloud")
    route_cmd.add_argument("--inline", action="store_true", help="the user typed --inline/--parallel")
    route_cmd.add_argument("--command", choices=ROUTE_COMMANDS, default="execute",
                           help="the command being routed (default execute)")
    route_cmd.add_argument("--flag", action="append", default=[],
                           help="a flag the user typed (repeatable); checked against the unsupported table")
    route_cmd.add_argument("--tasks", type=_positive_int, default=1,
                           help="how many tasks this run covers (at least 1)")
    args = parser.parse_args(argv)

    if args.cmd == "capability":
        reason = _machine_capability()
        print("ok" if reason is None else reason)
        return 0 if reason is None else 2
    if args.cmd == "route":
        # The machine probe can take seconds (`claude auth status`); run it only when a row needs it.
        needs_probe = (not args.inline and args.mode != "off" and args.tasks <= 1
                       and (args.command == "execute" or args.mode == "only")
                       and not unsupported_flags(args.command, args.flag))
        reason = None
        if needs_probe:
            import pathlib
            import task_state
            root = task_state._cloud_project_root(pathlib.Path(args.repo).resolve())
            warnings = []
            backend = args.backend or task_state._cloud_extra(root, "backend", warnings, args.host) or "session"
            source = args.key_source or task_state._cloud_extra(root, "apikey", warnings, args.host) or cloud_api.DEFAULT_KEY_SOURCE
            reason = (_host_capability(args.host) if backend == "session" else
                      _host_capability(args.host, backend, source))
        decision = route(args.mode, args.cloud, args.inline, args.tasks, reason,
                         command=args.command, flags=args.flag)
        print(json.dumps(decision))
        return 2 if decision["action"] == "stop" else 0
    if args.cmd == "parse-banner":
        text = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        try:
            print(json.dumps(parse_banner(text)))
        except BannerError as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        return 0
    if args.cmd == "extract-patch":
        try:
            with open(args.file, encoding="utf-8") as fh:
                patch = extract_patch(fh.read())
        except PatchIncomplete as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        except (PatchError, OSError, ValueError) as err:  # ValueError covers a non-UTF-8 file
            print(f"error: {err}", file=sys.stderr)
            return 4
        sys.stdout.write(patch)
        return 0
    if args.cmd == "verify-applied":
        try:
            with open(args.patch, encoding="utf-8") as fh:
                mismatches = verify_applied(fh.read(), args.repo)
        except (OSError, ValueError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 4
        print(json.dumps(mismatches))
        return 2 if mismatches else 0
    if args.cmd == "accept":
        if args.kind == "write" and not (args.scope and args.repo):
            parser.error("--kind write needs --scope and --repo")
        if not args.local_host.strip() or not args.local_cwd.strip():
            parser.error("--local-host and --local-cwd must not be empty")
        if (args.followup_report is None) != (args.followup_nonce is None):
            parser.error("--followup-report and --followup-nonce go together")
        followup = None
        try:
            if args.followup_report is not None:
                with open(args.followup_report, encoding="utf-8") as fh:
                    followup = fh.read()
            with open(args.report, encoding="utf-8") as fh:
                report = fh.read()
            with open(args.verify, encoding="utf-8") as fh:
                commands = list(dict.fromkeys(line.strip() for line in fh.read().splitlines() if line.strip()))
        except (OSError, ValueError) as err:
            parser.error(f"cannot read input: {err}")
        if args.purpose and args.kind == "write":
            parser.error("--purpose goes with --kind explore")
        if args.purpose in ("review", "verify") and not args.head:
            parser.error(f"--purpose {args.purpose} needs --head")
        if args.findings_out and args.purpose != "review":
            parser.error("--findings-out goes with --purpose review")
        if args.doc_out and (args.kind == "write" or args.purpose not in (*AUTHOR_PURPOSES, "plan-review")):
            parser.error("--doc-out goes with --purpose spec-check, plan-author or plan-review")
        if args.doc_out and (problem := doc_out_problem(args.doc_out)):
            parser.error(f"bad --doc-out: {problem}")
        if not commands and (args.kind == "write" or args.purpose == "verify"):
            parser.error("--verify lists no commands")
        code, verdict = accept_report(
            args.kind, report, args.session, args.local_host, args.local_cwd, commands, args.nonce,
            scope=[s for s in (args.scope or "").split(",") if s],
            repo=os.path.abspath(args.repo) if args.repo else None,
            followup_report=followup, followup_nonce=args.followup_nonce,
            purpose=args.purpose, head=args.head, local_verify=args.local_verify)
        findings = verdict.pop("findings", None)
        doc = verdict.pop("doc", None)
        if code == 0 and args.doc_out:
            if args.purpose == "plan-review":
                marker = "ROUND: " + args.nonce
                rows = [line.rstrip() for line in report.split("\n")]
                cut = next((i for i, line in enumerate(rows) if line.strip() == marker), None)
                if cut is None:
                    parser.error(f"cannot write --doc-out: the report has no `{marker}` line")
                doc = "\n".join(rows[:cut]).rstrip() + "\n"
            try:
                _write_text(args.doc_out, doc)
            except OSError as err:
                parser.error(f"cannot write --doc-out: {err}")
            verdict["docOut"] = args.doc_out
            verdict["docBytes"] = len(doc.encode("utf-8"))
        if code == 0 and args.findings_out and findings is not None:
            try:
                _write_private(args.findings_out, json.dumps(findings, indent=2) + "\n")
            except OSError as err:
                parser.error(f"cannot write --findings-out: {err}")
            verdict["findingsOut"] = args.findings_out
        if findings is not None:
            verdict["findingCount"] = len(findings)
        print(json.dumps(verdict))
        return code
    if args.cmd == "check":
        try:
            with open(args.page_file, encoding="utf-8") as fh:
                result = page_state(fh.read(), args.nonce)
        except (OSError, ValueError):
            result = {"state": "unknown", "evidence": ""}
        print(json.dumps(result))
        return {"done": 0, "running": 2}.get(result["state"], 3)
    if args.cmd == "wait":
        hb = None
        if args.heartbeat_lease:
            if not (args.holder and args.context and args.ttl):
                parser.error("--heartbeat-lease needs --holder, --context and --ttl")
            hb = _heartbeat_argv(args.heartbeat_lease, args.holder, args.context, args.ttl)
        code, result = wait_for(args.minutes, args.url, hb, every=args.every)
        print(json.dumps(result))
        return code
    if args.cmd == "fetch-result":
        page = None
        if args.page_file:
            try:
                with open(args.page_file, encoding="utf-8") as fh:
                    page = page_state(fh.read(), args.nonce)["state"]
            except (OSError, ValueError):
                page = "unknown"
        try:
            code, result = fetch_result(args.session, args.nonce, args.kind, args.out,
                                        os.path.abspath(args.repo), page)
        except OSError as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        print(json.dumps(result))
        return code
    if args.cmd == "followup":
        if args.kind and not args.nonce:
            parser.error("--kind needs --nonce")
        if args.message_file and args.nonce:
            parser.error("--nonce goes with --kind")
        try:
            if args.kind:
                argv_ = build_followup(args.session, followup_message(args.kind, args.nonce))
            else:
                with open(args.message_file, encoding="utf-8") as fh:
                    argv_ = build_followup(args.session, fh.read())
            done = subprocess.run(argv_, capture_output=True, text=True, timeout=300)
        except (OSError, ValueError, subprocess.SubprocessError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        sys.stdout.write(done.stdout)
        return 0 if done.returncode == 0 else 2
    if args.cmd == "scope-violations":
        bad = scope_violations(args.files, [s for s in args.scope.split(",") if s])
        print(json.dumps(bad))
        return 1 if bad else 0
    reason = _machine_capability()
    if reason:
        print(f"error: cloud mode unavailable: {reason}", file=sys.stderr)
        return 2
    try:
        repo = os.path.abspath(args.repo)
        print(json.dumps(launch(os.path.abspath(args.brief), repo, args.origin,
                                model=args.model, effort=args.effort, delete_brief=args.delete_brief,
                                stage_files=lambda: stage_untracked(repo, args.artifacts))))
    except (BannerError, RuntimeError, OSError, subprocess.SubprocessError) as err:
        # stdout JSON so a caller that drops stderr still sees why; `banner` means a session
        # may already run: read the terminal before launching again.
        print(json.dumps({"error": str(err), "stage": getattr(err, "stage", "start")}))
        print(f"error: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
