"""Single source for the condensed command-hygiene rules.

The full rules live in ``skills/task-state/SKILL.md`` §"Command hygiene". That
section is long, and both places that need to *hand* the rules to an agent —
the session-start hook and every subagent dispatch surface — have a hard budget:
the hook's payload gets truncated by the host, and an agent definition nobody
reads is a pointer, not a rule.

So the condensed form is its own artifact, ``command-hygiene-digest.md``, and
this module is the only way to read it. Everything that embeds the digest is
compared against ``digest_text()`` by test, so the copies cannot drift.

Deliberately not an ``awk`` slice of SKILL.md: the hook already slices that file
by heading, which means renaming a heading breaks delivery silently. A digest
that is its own file cannot be broken by editing prose around it.
"""

from __future__ import annotations

import pathlib

DIGEST_FILENAME = "command-hygiene-digest.md"

#: There is deliberately no size constant here.
#:
#: Two versions of one existed and neither could ever fire: the digest's real
#: constraint is where its closing tag lands in the *raw* payload, and that
#: depends on the envelope in front of it and on JSON escaping expanding every
#: newline — none of which a bound on the source file can see. Both attempts sat
#: slack behind the offset check and only looked like a guard.
#:
#: `test_hygiene_digest_lands_inside_the_truncation_window` measures the raw
#: offset and is the single guard. It asserts the closing tag lands before byte
#: 1920 (2048 less a 128-byte margin), and today it lands at 1915 — **five bytes**
#: of slack against the test, ~130 against the preview itself. So any edit that
#: adds a line fails that test on purpose: re-measure and widen the margin
#: deliberately, or spend the words in the long form instead.

START_MARKER = "<!-- axon:hygiene-digest:start -->"
END_MARKER = "<!-- axon:hygiene-digest:end -->"


def plugin_root() -> pathlib.Path:
    """Root of the running plugin (the directory holding ``skills/``)."""
    return pathlib.Path(__file__).resolve().parent.parent.parent


def digest_path(root: pathlib.Path | None = None) -> pathlib.Path:
    base = root if root is not None else plugin_root()
    return base / "skills" / "task-state" / DIGEST_FILENAME


def digest_text(root: pathlib.Path | None = None) -> str:
    """The condensed rules, verbatim, with trailing whitespace normalised.

    Raises ``FileNotFoundError`` rather than returning a placeholder: a silently
    empty digest would make every embedding test pass against nothing, which is
    exactly the failure this module exists to prevent.
    """
    return digest_path(root).read_text(encoding="utf-8").strip() + "\n"


def embedded_block(text: str) -> str | None:
    """Return the digest embedded between the markers, or ``None`` if absent.

    Returns ``None`` for a missing *or* malformed pair (end before start) so a
    caller cannot mistake a broken embedding for an empty one.

    Some surfaces carry the digest inside an indented block (a subagent prompt
    quoted within a skill document), so the common indent is removed before
    comparing. Otherwise every indented copy would read as drifted forever.
    """
    start = text.find(START_MARKER)
    if start < 0:
        return None
    end = text.find(END_MARKER, start)
    if end < 0:
        return None
    return _dedent(text[start + len(START_MARKER):end])


def _dedent(block: str) -> str:
    lines = block.strip("\n").split("\n")
    indents = [len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()]
    cut = min(indents) if indents else 0
    return "\n".join(ln[cut:] if ln.strip() else "" for ln in lines).strip() + "\n"


def wrap(text: str, indent: str = "") -> str:
    """Wrap digest text in the markers, optionally indenting the whole block."""
    body = "\n".join(
        f"{indent}{ln}" if ln.strip() else "" for ln in text.strip().split("\n")
    )
    return f"{indent}{START_MARKER}\n{body}\n{indent}{END_MARKER}\n"
