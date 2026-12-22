#!/usr/bin/env python3
"""Build the self-contained brief handed to a Claude Code cloud session.

The cloud never sees `.planning`, so this brief is everything it learns about the
task. Free-text fields are checked for things that must not leave the machine
(local home paths, secret-like strings, planning content, speaker notes) and for
text that could forge brief structure; the fixed rules block is added afterwards,
so those rules may name `.planning`.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import secrets
import shlex
import sys

MAX_BRIEF_CHARS = 20000
LEGACY_CAP = 40000
API_BRIEF_CAP = 400000  # backend api: no paste limit, only a runaway guard
KINDS = ("write", "explore")
RETURN_PATHS = ("teleport-patch", "manual")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
_MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{0,40}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]*$")


class BriefError(ValueError):
    """The task cannot be turned into a safe brief."""


# Path patterns start at a path boundary: `src/Users/model.py` is a repository path,
# `/Users/alice/x` is somebody's home directory. Patterns are deliberately narrow
# where a path is harmless (`/private/tmp`, `/home/runner`): cloud mode is
# mandatory while enabled, so a false positive blocks real work.
_AT_START = r"(?:file://|(?<![\w./-]))"
_LOCAL_PATH = (_AT_START + r"/Users/[^\s]+|[a-z]:\\users\\"
               + r"|" + _AT_START + r"/home/(?!runner/)[A-Za-z0-9._-]+/"
               r"|" + _AT_START + r"/mnt/[a-z]/users/"
               r"|" + _AT_START + r"/var/home/(?!runner/)[A-Za-z0-9._-]+/"
               r"|(?<![\w])~/|" + _AT_START + r"/private/var/folders/|" + _AT_START + r"/var/folders/"
               r"|" + _AT_START + r"/root/")
_SECRET = (r"ghp_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_-]{15,}"
           r"|(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}"
           r"|github_pat_[A-Za-z0-9_]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}"
           r"|(?i:aws_secret_access_key)\s*[=:]\s*\S{20,}")
_PRIVATE_KEY = r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
_PLANNING_PATH = r"(?<![\w.-])\.planning/"
_SECRET_RE = re.compile(_SECRET)
_PRIVATE_KEY_RE = re.compile(_PRIVATE_KEY)
_FORBIDDEN = (
    (re.compile(_LOCAL_PATH, re.I), "a local path"),
    (_SECRET_RE, "a secret-like string"),
    (_PRIVATE_KEY_RE, "a private key"),
    (re.compile(_PLANNING_PATH), "a .planning path"),
    (re.compile(r"(?im)^\s*speaker\s+notes?\b"), "speaker notes"),
)
_LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85  "
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
_SETEXT_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_NOT_PARAGRAPH = re.compile(r"^(?: {4}|\t| {0,3}(?:[-*+]|\d+[.)])(?:[ \t]|$)| {0,3}>)")
_CLOSING_HASHES = re.compile(r"(?:^|[ \t]+)#+$")
_PATH_TAIL = r"[^\s`'\")\]>]*"
_LOCAL_PATH_RE = re.compile(f"(?:{_LOCAL_PATH}){_PATH_TAIL}", re.I)
_PLANNING_PATH_RE = re.compile(_PLANNING_PATH + _PATH_TAIL)


def _scan(text: str):
    """Classify the lines of `text`: rows of (line, kind, level, title) and whether every
    fence closed. Kind is heading (outside a fence), open, close, code, text or underline.
    A text line followed by a line of `=` or `-` is a setext heading; its underline row
    has kind underline."""
    rows = []
    fence = None
    for line in text.split("\n"):
        if fence:
            m = _FENCE_CLOSE.match(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
                rows.append((line, "close", 0, ""))
            else:
                rows.append((line, "code", 0, ""))
            continue
        m = _FENCE_OPEN.match(line)
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence = m.group(1)
            rows.append((line, "open", 0, ""))
            continue
        m = _HEADING.match(line)
        if m:
            rows.append((line, "heading", len(m.group(1)), _CLOSING_HASHES.sub("", m.group(2) or "").strip()))
        else:
            rows.append((line, "text", 0, ""))
    for i in range(1, len(rows)):
        line, kind = rows[i][:2]
        above = rows[i - 1][0]
        if (kind == "text" and rows[i - 1][1] == "text" and above.strip()
                and not _NOT_PARAGRAPH.match(above)):
            m = _SETEXT_UNDERLINE.match(line)
            if m:
                rows[i - 1] = (above, "heading", 1 if m.group(1)[0] == "=" else 2, above.strip())
                rows[i] = (line, "underline", 0, "")
    return rows, fence is None


def _has_heading_outside_fences(text: str) -> bool:
    """True when the text could forge brief structure.

    That is a Markdown heading outside a fence (`#123` is not one), or a fence
    that never closes, which would swallow every section after it."""
    rows, closed = _scan(text)
    return not closed or any(kind == "heading" for _, kind, _, _ in rows)


def _scanned(label: str, text: str, strict: bool = True):
    rows, closed = _scan(text)
    if strict and not closed:
        raise BriefError(f"{label} has a code fence that never closes")
    return rows


def demote_headings(text: str, strict: bool = True) -> str:
    """Turn Markdown headings into bold lines; fenced text stays byte-identical."""
    rows = _scanned("text", text, strict)
    return "\n".join((f"**{title}**" if title else "") if kind == "heading"
                     else "" if kind == "underline" else line for line, kind, _, title in rows)


def redact_paths(text: str) -> str:
    """Replace planning-directory paths and local absolute paths with the text <path>."""
    return _PLANNING_PATH_RE.sub("<path>", _LOCAL_PATH_RE.sub("<path>", text))


def _scan_secrets(label: str, text: str) -> None:
    if _SECRET_RE.search(text):
        raise BriefError(f"{label} contains a secret-like string")
    if _PRIVATE_KEY_RE.search(text):
        raise BriefError(f"{label} contains a private key")


_SLICE_TITLES = ("requirements", "design decisions")
NOTES: list[str] = []  # filled by build_brief when it shortens something; main prints them
STEP_TITLE_RE = re.compile(r"^(?:step\s+)?(\d+[a-z]?)\b[.):]?\s*(.*)$", re.I)


def spec_slice(spec: str) -> str:
    """The Requirements and Design decisions sections of a spec, or the whole spec when
    neither heading exists. A section runs to the next heading of the same or higher level."""
    rows = _scanned("spec", spec)
    taken, covered = [], 0
    for index, (line, kind, level, title) in enumerate(rows):
        if kind != "heading" or index < covered:
            continue
        if re.sub(r"^\d+\.\s*", "", title.lower()) not in _SLICE_TITLES:
            continue
        end = next((j for j in range(index + 1, len(rows))
                    if rows[j][1] == "heading" and rows[j][2] <= level), len(rows))
        taken.append("\n".join(r[0] for r in rows[index:end]).rstrip("\n") + "\n")
        covered = end
    return "".join(taken) if taken else spec


def compress_plan(plan: str) -> str:
    """Keep each heading and the first line under it; a fence that is started is closed."""
    out, pending, capture, skipping = [], True, False, False
    for line, kind, _, _ in _scanned("plan", plan):
        if kind == "heading":
            out.append(line)
            pending = True
        elif kind == "underline":
            out.append(line)
        elif kind == "open":
            if pending:
                out.append(line)
                capture = True
            else:
                skipping = True
        elif kind == "code":
            if capture is True and line.strip():
                out.append(line)
                capture = "done"
        elif kind == "close":
            if capture:
                out.append(line)
                pending = capture = False
            skipping = False
        elif pending and line.strip():
            out.append(line)
            pending = False
    return "\n".join(out) + "\n"


def plan_step_titles(plan) -> list[str]:
    """Headings of the plan (outside code fences) that start with a step label, in order."""
    return [title for _, kind, _, title in _scan(plan or "")[0]
            if kind == "heading" and STEP_TITLE_RE.match(title)]


def plan_step_line(title: str) -> str:
    return 'Do plan "' + _flat(title)[:120] + '"'


def _step_text(index: int, step: str) -> str:
    """Number a step with the plan's own label when it is a `Do plan "<title>"` line."""
    if step.startswith('Do plan "'):
        m = STEP_TITLE_RE.match(step[len('Do plan "'):].rstrip('"'))
        if m:
            return f"Step {m.group(1)}. {step}"
    return f"{index}. {step}"


def _clean(label: str, text, multiline: bool = False) -> str:
    """Validate one free-text field; one-line fields may not contain any line break."""
    if not isinstance(text, str) or not text.strip():
        raise BriefError(f"{label} must be a non-empty string")
    if not multiline and any(ch in text for ch in _LINE_BREAKS):
        raise BriefError(f"{label} must be a single line")
    if multiline and any(ch in text for ch in "\x0b\x0c\x1c\x1d\x1e\x85  "):
        raise BriefError(f"{label} contains an unusual line separator")
    if multiline and _has_heading_outside_fences(text.replace("\r\n", "\n").replace("\r", "\n")):
        raise BriefError(f"{label} contains a Markdown heading line, which could forge brief structure")
    for pattern, what in _FORBIDDEN:
        if pattern.search(text):
            raise BriefError(f"{label} contains {what}")
    return text.strip()


def _clean_list(label: str, items, allow_empty: bool = False) -> list:
    if not isinstance(items, (list, tuple)) or (not items and not allow_empty):
        raise BriefError(f"{label} must be a non-empty list")
    return [_clean(f"{label}[{i}]", item) for i, item in enumerate(items)]


def _clean_scope(items) -> list:
    scope = _clean_list("file_scope", items)
    for entry in scope:
        if entry.startswith("/") or ".." in entry.split("/"):
            raise BriefError(f"file_scope entry escapes the repository: {entry}")
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:  # loaded by path (tests, other tools): make the sibling module importable
        sys.path.insert(0, here)
    import cloud_api  # lazy, like cloud_api's own `import cloud_brief`; one shared path predicate
    for entry in scope:
        if entry.rstrip("/") in (".", ""):  # the whole repository (read-only explore briefs) is not a protected path
            continue
        if cloud_api._sensitive(entry):
            raise BriefError(f"file_scope entry {entry} is a protected path (.agents/, .claude/, "
                             "credential files); edit it locally, not through the runner")
    return scope


_PLAN_SCOPE_LEAD = ("Plan files outside the task scope, computed by the engine. Report each "
                    "as a High finding; do not run the check yourself.")


def _clean_branch(branch) -> str:
    text = _clean("branch", branch or "task-branch")
    parts = text.split("/")
    if (not _BRANCH_RE.match(text) or ".." in text or "//" in text or text.endswith(("/", "."))
            or any(p.startswith(".") or p.endswith(".lock") for p in parts)):
        raise BriefError(f"branch is not a plain git ref name: {text!r}")
    return text


_RULES = """\
- Do not run AXON commands, `axon-state`, policy effects or any workflow script; they do not exist here.
- Do not add remotes. Write runs contact no service outside the repository; explore runs may only use the web search / fetch tools for public facts.
- Report each step's result verbatim.
- End the final report with a fenced block named CLOUD-PROOF containing exactly two lines: `hostname=` and `pwd=`, filled with the output of `hostname` and `pwd`."""


_PROJECT_RULES = """\
- Do not bump any version number or release date unless a plan step asks for it; then make exactly that bump (TASK-573). Edit a changelog only when a plan step names that file and entry.
- Do not read or write `.planning`; it is not part of this repository copy.
- Flow scripts live in the axon package; do not add scratch scripts.
- Balance token cost: read only what the task needs and keep the final report short."""
_POLICY_RULES = (("lang.comment", "Write code comments in this language: {}."),
                 ("lang.content", "Write end-user strings in this language: {}."))


def project_rules(policy=None) -> str:
    """The Project rules text: policy values that a rule sets (unset ones are left out),
    then the fixed project lines. Policy values are checked like any other free text."""
    policy = policy or {}
    lines = [f"- {template.format(_clean(f'policy {scope}', policy[scope]))}"
             for scope, template in _POLICY_RULES if policy.get(scope) is not None]
    return "\n".join([*lines, _PROJECT_RULES])


VERDICT_PREFIX = "VERDICT:"
REVIEWED_HEAD_PREFIX = "REVIEWED-HEAD:"
FINDINGS_FENCE = "findings-json"
PURPOSE_VERDICTS = {"review": ("PASS", "PASS_WITH_WARNINGS", "CHANGES_REQUIRED"),
                    "plan-review": ("PASS", "CHANGES")}
HEAD_PURPOSES = ("review", "verify")
AUTHOR_PURPOSES = ("spec-check", "plan-author")
DOC_FENCES = {"spec-check": ("SPEC-BEGIN", "SPEC-END"), "plan-author": ("PLAN-BEGIN", "PLAN-END")}
DOC_SHA_PREFIX = "DOC-SHA256:"
QUESTIONS_PREFIX = "QUESTIONS:"
# Required structure of an authored document: (name, regex) pairs. Each regex is searched as
# `\b(?:...)\b`, case-insensitively, in the heading titles outside fences and in bold lead lines.
DOC_SECTIONS = {
    "spec-check": (("goal", r"goal"), ("requirements", r"requirements?"),
                   ("out of scope", r"out of scope"), ("success criteria", r"success criteria")),
    "plan-author": (("steps", r"steps?|tasks?|slices?"), ("files", r"files?"),
                    ("verification", r"verif\w*|tests?")),
}
# R1, the one list of cloud stages under mode `only`: (stage, kind, purpose). plan-review, review
# and verify belong to TASK-361 and are listed here, not redefined. The plan revision is the
# plan-author stage run again with the review findings.
CLOUD_STAGES = (
    ("spec-check", "explore", "spec-check"),
    ("plan-author", "explore", "plan-author"),
    ("plan-review", "explore", "plan-review"),
    ("write", "write", None),
    ("review", "explore", "review"),
    ("verify", "explore", "verify"),
)
_AGENTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "agents")
_PLAN_REVIEWER_END = "## Issuing shell commands"
_LIMITS = ("- Limits: do not run `all`, `fast`, `slow`, `affected` or any full test suite; "
           "you may run `--help` of repo scripts and single test files only.")
_LIMITS_PROJECT = _LIMITS[:-1] + ", except the commands under Verify."
_REVIEW_STEPS = [
    "Read the goal, plan and findings above.",
    "Read the change from Base up to Head and the scope paths it touches, and check it "
    "against the plan and the open findings.",
    "Report each finding with file paths, line numbers and short quotes, then the lines "
    "the Return section asks for.",
]
_VERIFY_STEPS = [
    "Read the goal and plan above.",
    "Run every command under Verify and report each result verbatim. Do not run anything else.",
    "Report the lines the Return section asks for.",
]
_RESEARCH_STEPS = [
    "Read the goal, plan and findings above.",
    "Read the scope paths and what they call.",
    "Report what you found with file paths, line numbers and short quotes.",
]
_SPEC_CHECK_STEPS = [
    "Read the spec above.",
    "Read the files it names and decide what the request leaves unclear.",
    "Write the complete updated spec: Goal, Context, Requirements, Design decisions, Out of "
    "scope, Success criteria, with no unresolved assumption; list each question you cannot "
    "decide under `Open questions`. Integrate every `Owner answers` item when that section is "
    "present and drop the questions it answers.",
]
_PLAN_AUTHOR_STEPS = [
    "Read the spec, the current plan and the review findings above.",
    "Open every file you cite.",
    "Write the complete plan: ordered steps, files per step, verification per step, every "
    "requirement traced to a step; address every Critical finding.",
]
# One row per purpose: steps (None = read from the plan-reviewer agent file), whether the spec
# and plan go in whole (no slice, no compression, no findings), `doc` (the cloud writes a whole
# document that the local side saves), the brief size cap, and the text asked for at the end of
# the report.
PURPOSES = {
    "plan-review": {"steps": None, "whole": True, "cap": 40000, "limits": True,
                    "report": ("VERDICT: PASS|CHANGES", "CRITICAL: <n>")},
    "spec-check": {"steps": _SPEC_CHECK_STEPS, "doc": True, "cap": 40000, "limits": True,
                   "report": ("QUESTIONS: <n>", "DOC-SHA256: <hex>")},
    "plan-author": {"steps": _PLAN_AUTHOR_STEPS, "doc": True, "cap": 40000, "limits": True,
                    "report": ("DOC-SHA256: <hex>",)},
    "review": {"steps": _REVIEW_STEPS, "whole": False, "cap": MAX_BRIEF_CHARS, "limits": True,
               "report": ("VERDICT: PASS|PASS_WITH_WARNINGS|CHANGES_REQUIRED",
                          "REVIEWED-HEAD: <sha>")},
    "verify": {"steps": _VERIFY_STEPS, "whole": False, "cap": MAX_BRIEF_CHARS, "limits": False,
               "report": ("REVIEWED-HEAD: <sha>",)},
    "research": {"steps": _RESEARCH_STEPS, "whole": False, "cap": MAX_BRIEF_CHARS,
                 "limits": True, "report": ()},
}


def plan_reviewer_steps() -> str:
    """The plan-reviewer agent's checklist: its body up to the shell-commands section."""
    path = os.path.join(_AGENTS_DIR, "plan-reviewer.md")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as err:
        raise BriefError(f"cannot read the plan-reviewer steps: {err}") from err
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        text = text[end + 5:] if end >= 0 else text
    head, found, _ = text.partition(_PLAN_REVIEWER_END)
    if not found:
        raise BriefError(f"plan-reviewer.md has no {_PLAN_REVIEWER_END!r} line")
    return head.strip("\n")


PATCH_LIMIT_BYTES = 40000  # UTF-8 bytes of one returned `git format-patch -1 -U0 --stdout`
# The bundle carries the local uncommitted tree (an earlier round's accepted patch); committing
# it first keeps that tree out of this round's `format-patch -1`.
BASE_COMMIT_LINE = ("Before you change any file, if `git status --porcelain` lists changes (the local "
                    "working tree sent with this session), commit them unchanged with the message "
                    "`axon: bundled base`; that commit is not your change and its patch is never printed.")


def _return_section(kind: str, branch: str, verify=(), nonce: str = "", purpose=None,
                    project: bool = False) -> str:
    if purpose in AUTHOR_PURPOSES:
        begin, end = DOC_FENCES[purpose]
        text = ("Put your findings in the final message: file paths, line numbers and short quotes. "
                "Do not modify, create or delete any file inside the repository copy; one scratch "
                "file outside it is allowed.\n\n"
                "Write the whole document to a scratch file outside the repository, with no leading "
                "or trailing blank line. Strip trailing spaces (`sed -i 's/[ \\t]*$//' <file>`) and "
                "run `sha256sum <file>`. In the final message put on their own lines "
                f"`{begin}`, the file's text unchanged, `{end}`. The hash goes on one of the closing lines below."
                "\n\nThe document must have a heading for each of these sections, with these words in "
                "the heading: " + ", ".join(f"`{name.capitalize()}`" for name, _ in DOC_SECTIONS[purpose])
                + ".")
    elif kind == "explore":
        text = ("Put your findings in the final message: file paths, line numbers and short quotes. "
                "Do not modify, create or delete any file.")
    else:
        text = (f"{BASE_COMMIT_LINE} "
                f"Commit your change on the branch `{branch}` with a clear message (one commit). "
                "Right after the RESULT lines below, run `git format-patch -1 -U0 --stdout` in the shell "
                "and copy the tool result character for character into one fenced block in your final "
                "message. Never retype the patch, and never give only a file path or say it is in the "
                f"tool output above. A patch is at most {PATCH_LIMIT_BYTES} bytes "
                "(`git format-patch -1 -U0 --stdout | wc -c`). If the planned change would be larger, "
                "say so in your first message before starting, do only the first part as one commit, "
                "print its patch, and end the round with the line `SPLIT: <done>/<total> parts`; the "
                "other parts follow in later rounds. Keep the final message compact. "
                "Do not run the full suite or the affected command"
                + (", except the commands under Verify. " if project else ". ") +
                "Do not run git push: this copy has no remote.")
    if verify:
        text += ("\n\nFor each command under Verify, put one line in your final report, "
                 "in this form:\nRESULT: <command> | exit=<n> | tests=<count or n/a> | <pass or fail>")
    report = PURPOSES[purpose]["report"] if purpose else ()
    if report:
        text += "\n\nEnd the report with these lines, each on its own line:\n" + "\n".join(report)
        if purpose in HEAD_PURPOSES:
            text += "\nUse the sha from the Head line at the top of this brief."
    if purpose == "review":
        text += (f"\n\nThen add one fenced block tagged `{FINDINGS_FENCE}` holding a JSON list, "
                 "empty when there are no findings:\n```" + FINDINGS_FENCE + "\n"
                 '[{"id": "F1", "summary": "...", "status": "open", '
                 '"severity": "Critical|Important|Minor", "location": "file:line"}]\n```')
    if nonce and (verify or purpose):
        text += ("\n\nBefore the CLOUD-PROOF block put one line in this form, with the nonce "
                 "from the Round line at the top of this brief:\nROUND: <nonce>")
    return text


_RUNNER = "plugins/axon/scripts/run_tests.py"
_TEST_PATH = re.compile(r"(?<![\w./-])((?:plugins/axon/)?tests/test_[A-Za-z0-9_]+\.py)(?!\w)")
_GLOB_CHARS = "*?["
MAX_GLOB_FILES = 50
_PROJECT_ONLY = ("--verify-cmd is only for a workspace without "
                 "plugins/axon/scripts/run_tests.py")


def _changed_files(root: str, file_scope) -> list:
    changed = []
    for entry in file_scope:
        hits = []
        if any(ch in entry for ch in _GLOB_CHARS):
            pattern = os.path.join(glob.escape(root), entry)
            hits = sorted(os.path.relpath(h, root) for h in glob.glob(pattern, recursive=True)
                          if os.path.isfile(h))
        if not hits or len(hits) > MAX_GLOB_FILES:
            hits = [entry]
        changed.extend(h for h in hits if h not in changed)
    return changed


MAX_PROJECT_VERIFY = 5
MAX_PROJECT_VERIFY_CHARS = 200
_PROG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./+-]*$")
_VERIFY_BAD = "|&;<>`$\\()"


def project_verify(commands) -> list:
    """Validate a project verify list (`--verify-cmd`): one plain command per entry."""
    if not isinstance(commands, (list, tuple)):
        raise BriefError("--verify-cmd accepts at most 5 commands, got 0")
    if not commands or len(commands) > MAX_PROJECT_VERIFY:
        raise BriefError(f"--verify-cmd accepts at most {MAX_PROJECT_VERIFY} commands, "
                         f"got {len(commands)}")
    done = []
    for i, cmd in enumerate(commands):
        label = f"--verify-cmd[{i}]"
        _clean(label, cmd)
        if len(cmd) > MAX_PROJECT_VERIFY_CHARS:
            raise BriefError(f"{label} is longer than {MAX_PROJECT_VERIFY_CHARS} characters")
        if cmd != " ".join(cmd.split()):
            raise BriefError(f"{label} must use single spaces only")
        for ch in cmd:
            if ch in _VERIFY_BAD:
                raise BriefError(
                    f"{label} contains '{ch}': a verify command must be one plain command "
                    "(no pipe, chain, redirect, substitution or subshell); a pipe would also "
                    "break the RESULT line format")
        try:
            tokens = shlex.split(cmd)
        except ValueError:
            raise BriefError(f"{label} has an unbalanced quote") from None
        if not tokens or not _PROG_RE.match(tokens[0]):
            raise BriefError(f"{label} must start with a program name")
        if cmd in done:
            raise BriefError(f"{label} repeats an earlier command")
        done.append(cmd)
    return done


def derive_verify(root, plan: str, file_scope, purpose=None, project=None) -> list | None:
    """Cloud verify commands for a task, or None when `root` has no AXON test runner.
    `affected` is not among them: see `local_verify`. A `review` purpose gets only the named
    test files: no prose budget run."""
    root = str(root)
    if not os.path.isfile(os.path.join(root, _RUNNER)):
        return None if project is None else project_verify(project)
    if project is not None:
        raise BriefError(_PROJECT_ONLY)
    named = []
    for match in _TEST_PATH.finditer(plan or ""):
        path = match.group(1)
        if not path.startswith("plugins/axon/"):
            path = "plugins/axon/" + path
        if path not in named and os.path.isfile(os.path.join(root, path)):
            named.append(path)
    tests = [" ".join(["python3", _RUNNER, *named])] if named else []
    if purpose == "review":
        return tests
    return tests + ["python3 plugins/axon/scripts/prose_budget.py --json"]


def local_verify(root, file_scope, project=None) -> list:
    """Commands the cloud must not run: `affected` selects the whole suite on a huge module,
    which is about an hour on the cloud VM. The local manager re-runs them."""
    root = str(root)
    if not os.path.isfile(os.path.join(root, _RUNNER)):
        return [] if project is None else project_verify(project)
    if project is not None:
        raise BriefError(_PROJECT_ONLY)
    return [" ".join(["python3", _RUNNER, "affected", "--changed",
                      *(shlex.quote(c) for c in _changed_files(root, file_scope))])]


def select_findings(merged: dict) -> list:
    """Open findings of severity Critical, Important or none, from an id -> finding map."""
    keep = []
    for finding in merged.values():
        severity = finding.get("severity")
        severity = severity.strip().lower() if isinstance(severity, str) else ""
        if (str(finding.get("status") or "").strip().lower() == "open"
                and severity in ("critical", "important", "")):
            keep.append(finding)
    return keep


def _flat(text) -> str:
    return " ".join(redact_paths(str(text or "")).split())


def _finding_line(finding: dict) -> str:
    summary = _flat(demote_headings(redact_paths(str(finding.get("summary") or "")), strict=False))
    parts = [f"[{_flat(finding.get('id'))}]"]
    if finding.get("severity"):
        parts.append(f"({_flat(finding['severity'])})")
    parts.append(summary)
    if finding.get("location"):
        parts.append(f"@ {_flat(finding['location'])}")
    return "- " + " ".join(parts)


_SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")
_NONCE_RE = re.compile(r"^[0-9a-f]{16,64}$")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$")


def _header(task: dict, spec, plan, purpose=None) -> list:
    task_id, sha, source, nonce = (task.get(k) for k in ("task_id", "base_sha", "base_source", "nonce"))
    if not (isinstance(task_id, str) and _TASK_ID_RE.match(task_id)
            and isinstance(sha, str) and _SHA_RE.match(sha) and source in ("task", "default")
            and isinstance(nonce, str) and _NONCE_RE.match(nonce)):
        raise BriefError("task_id, base_sha, base_source and nonce must be well formed")
    lines = [f"Task: {task_id}", f"Base: {sha} ({source})", f"Round: {nonce}"]
    if purpose in HEAD_PURPOSES:
        head = task.get("head_sha")
        if not (isinstance(head, str) and _SHA_RE.match(head)):
            raise BriefError(f"a {purpose} brief needs a well formed head_sha")
        lines.insert(2, f"Head: {head}")
    if spec is None:
        lines.append("Spec: not available")
    if plan is None:
        lines.append("Plan: not available")
    lines.append("Note: the planning directory was not delivered; paths into it appear as <path>.")
    return lines


def _planning_text(label: str, text):
    if not isinstance(text, str) or not text.strip():
        return None
    return redact_paths(text.replace("\r\n", "\n").replace("\r", "\n"))


def build_brief(task: dict) -> str:
    """Return the brief text for `task`, or raise BriefError.

    With `from_planning` the goal (spec slice), `plan` and `findings` are planning text: they
    are scanned for secrets, stripped of local paths and have their headings demoted, instead
    of being rejected. The size policy then drops findings, then cuts the goal to its spec slice
    (write and explore without a purpose never compress the plan); other purposes compress it."""
    kind = task.get("kind", "write")
    if kind not in KINDS:
        raise BriefError(f"kind must be one of {KINDS}")
    if task.get("return_path", "teleport-patch") not in RETURN_PATHS:
        raise BriefError(f"return_path must be one of {RETURN_PATHS}")
    planning = bool(task.get("from_planning"))
    purpose = task.get("purpose")
    if purpose is not None:
        if purpose not in PURPOSES:
            raise BriefError(f"purpose must be one of {tuple(PURPOSES)}")
        if kind != "explore":
            raise BriefError("a purpose needs kind explore")
        if not planning:
            raise BriefError("a purpose needs a brief built from planning text")
    row = PURPOSES.get(purpose) or {}
    whole = bool(row.get("whole"))
    docs = bool(row.get("doc"))
    full = whole or docs
    # The session cap fits a claude.ai paste; the api backend runs `claude --print` locally.
    cap = API_BRIEF_CAP if task.get("backend") == "api" else row.get("cap", LEGACY_CAP)
    legacy = purpose is None
    title = _clean("title", task.get("title"))
    steps_text = demote_headings(plan_reviewer_steps(), strict=False) if whole else None
    steps = [] if whole else _clean_list("steps", task.get("steps"))
    verify = _clean_list("verify", task.get("verify"), allow_empty=True)
    if kind == "write" and not verify:
        raise BriefError("a write brief needs a verify list and none was given")
    scope = _clean_scope(task.get("file_scope"))
    branch = _clean_branch(task.get("branch")) if kind == "write" else ""
    goal, plan, finding_lines, header = task.get("goal"), None, [], []
    review_text = answers = None
    if task.get("answers") is not None and purpose != "spec-check":
        raise BriefError("owner answers only go into a spec-check brief")
    if planning:
        findings = [] if full else task.get("findings") or []
        for label, raw in (("goal", goal), ("plan", task.get("plan")),
                           ("review findings", task.get("review_text") if docs else None),
                           ("owner answers", task.get("answers"))):
            _scan_secrets(label, raw or "")
        answers = _planning_text("owner answers", task.get("answers"))
        for item in findings:
            _scan_secrets("finding", " ".join(str(v) for v in item.values()))
        goal, plan = _planning_text("goal", goal), _planning_text("plan", task.get("plan"))
        finding_lines = [_clean(f"findings[{i}]", _finding_line(f)) for i, f in enumerate(findings)]
        review_text = _planning_text("review findings", task.get("review_text")) if docs else None
        header = _header(task, goal, plan, purpose)
    nonce = task.get("nonce") if planning else ""
    round_note = None
    if not planning and kind == "write":
        # TASK-511: a no-task /work write brief still needs a Round nonce, or
        # `check --nonce` / `fetch-result` can never call the session done.
        nonce = task.get("nonce") or secrets.token_hex(16)
        if not (isinstance(nonce, str) and _NONCE_RE.match(nonce)):
            raise BriefError("nonce must be 16-64 lowercase hex characters")
        header = [f"Round: {nonce}"]
        round_note = (f"nonce: {nonce} (pass it as --nonce to cloud_launch.py "
                      "check, followup and fetch-result)")
    rules_text = project_rules(task.get("policy"))
    project = task.get("verify_source")
    if project not in (None, "project"):
        raise BriefError("verify_source must be 'project' or absent")
    project = project == "project"
    rules = _RULES + ("\n" + (_LIMITS_PROJECT if project else _LIMITS) if row.get("limits") else "")

    plan_scope = task.get("plan_scope") if purpose == "plan-review" else None
    if plan_scope is not None:
        plan_scope = _clean_list("plan scope", plan_scope, allow_empty=True)
    scope_lead = ("Read-only exploration. Look at these paths first:" if kind == "explore"
                  else "Only change these paths (anything else is out of scope):")

    def render(goal_text, plan_text, found):
        sections = {}
        if goal_text is not None or not planning:
            sections["goal"] = _clean("goal", demote_headings(goal_text) if planning else goal_text,
                                      multiline=True)
        if plan_text is not None:
            sections["plan"] = _clean("plan", demote_headings(plan_text), multiline=True)
        if review_text is not None:
            sections["review findings"] = _clean(
                "review findings", demote_headings(review_text, strict=False), multiline=True)
        if answers is not None:
            sections["owner answers"] = _clean(
                "owner answers", demote_headings(answers, strict=False), multiline=True)
        if found:
            sections["findings"] = "\n".join(found)
        parts = ["\n".join([f"# {title}", *header])]
        for name, heading in (("goal", "Spec" if full else "Goal"), ("plan", "Plan"),
                              ("review findings", "Review findings"),
                              ("owner answers", "Owner answers"), ("findings", "Findings")):
            if name in sections:
                parts.append(f"## {heading}\n{sections[name]}")
        parts += [
            "## Scope\n" + scope_lead + "\n" + "\n".join(f"- `{p}`" for p in scope),
            *([] if plan_scope is None else [
                "## Plan scope check\n" + _PLAN_SCOPE_LEAD + "\n"
                + ("\n".join(f"- `{p}`" for p in plan_scope) if plan_scope else "- none")]),
            "## Steps\n" + (steps_text if whole else
                            "\n".join(_step_text(i, s) for i, s in enumerate(steps, 1))),
            "## Verify\n" + ("\n".join(f"- `{v}`" for v in verify) if verify else "- none"),
            "## Rules\n" + rules,
            "## Project rules\n" + rules_text,
            "## Return\n" + _return_section(kind, branch, verify, nonce, purpose, project),
        ]
        sections["steps"] = steps_text if whole else "\n".join(steps)
        sections["verify"] = "\n".join(verify)
        return "\n\n".join(parts) + "\n", sections

    NOTES.clear()
    if round_note:
        NOTES.append(round_note)
    stages = [(goal, plan, finding_lines)]
    if finding_lines:
        stages.append((goal, plan, []))
    if legacy and planning and goal is not None:
        cut = spec_slice(goal)
        if len(cut) < len(goal):
            stages.append((cut, plan, []))
    elif plan is not None and not full:
        stages.append((goal, compress_plan(plan), []))
    for stage in stages:
        text, sizes = render(*stage)
        if len(text) <= cap:
            if legacy:
                if finding_lines and not stage[2]:
                    dropped = len("\n".join(finding_lines))
                    NOTES.append(f"warning: brief over limit; dropped findings "
                                 f"({dropped} chars) to fit {cap} chars")
                if stage[0] is not goal:
                    NOTES.append(f"warning: brief over limit; shortened spec from {len(goal)} "
                                 f"to {len(stage[0])} chars to fit {cap} chars")
            return text
    worst = max(sizes, key=lambda name: len(sizes[name]))
    if worst == "goal" and (full or (legacy and planning)):
        worst = "spec"
    raise BriefError(f"brief is {len(text)} chars, limit is {cap}; "
                     f"the {worst} does not fit")


def main(argv=None) -> int:
    # Model and effort are not part of the brief: cloud_launch.py passes them as flags at open.
    parser = argparse.ArgumentParser(description="Build a cloud-session brief")
    sub = parser.add_subparsers(dest="cmd", required=True)
    build = sub.add_parser("build", help="print the brief for a task JSON file")
    build.add_argument("--input", required=True, help="JSON file with the task fields")
    build.add_argument("--out", help="write the brief to this file instead of stdout")
    build.add_argument("--verify-out", help="write the input's verify commands, one per line")
    build.add_argument("--force", action="store_true", help="overwrite an existing --out file")
    args = parser.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as fh:
            task = json.load(fh)
        text = build_brief(task)
        if not args.out:
            print(text, end="")
            for note in NOTES:
                print(note, file=sys.stderr)
            return 0
        if os.path.exists(args.out) and not args.force:
            raise BriefError(f"{args.out} exists; pass --force to overwrite it")
        if args.verify_out and os.path.exists(args.verify_out) and not args.force:
            raise BriefError(f"{args.verify_out} exists; pass --force to overwrite it")
        if args.verify_out:
            commands = [c for c in (task.get("verify") or []) if isinstance(c, str)]
            with open(args.verify_out, "w", encoding="utf-8") as fh:
                fh.write("".join(c + "\n" for c in commands))
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        match = re.search(r"^Round: (\S+)", text, re.M)
        print(f"nonce: {match.group(1) if match else 'none'}")
        print(f"brief: {args.out}")
        if args.verify_out:
            print(f"verify: {args.verify_out}")
        for note in NOTES:
            if not note.startswith("nonce: "):
                print(note, file=sys.stderr)
    except (BriefError, OSError, ValueError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
