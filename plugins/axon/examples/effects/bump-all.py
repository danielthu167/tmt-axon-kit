#!/usr/bin/env python3
"""Project-local effect: bump-all (TASK-19).

Multi-file version bump + multi-file release-date stamp, wired to the
`ship.step.before:create-mr` event so the repo bumps EVERY version marker and stamps
EVERY date marker into one commit *before* the MR/PR is created.

Two-phase like `bump-version` (a subprocess cannot show a menu):

  1. PROPOSE — segment undecided (`params.segment == "ask"` and no `decision.segment`):
     return `status:"warn"` + `proposedSegment`, change nothing.
  2. APPLY — segment decided: bump the SemVer core of every `versionFiles[]` marker
     (resetting lower segments), keep the pre-release suffix (`-beta`), regenerate a
     `+codex.<timestamp>` build suffix when present, and stamp today's LOCAL date into
     every `dateStamps[]` marker.

`params.segment == "auto"` skips the confirm round-trip entirely: it takes the segment the
engine already decided and applies it in one pass, no human confirmation needed. The engine
derives that from the **task type** (`feature` → minor, everything else → patch) and never
proposes `major`. Only when a payload arrives with no `decision` at all — a standalone run
outside a ship — does this effect fall back to its own `propose_segment` file-count hint.

Recomputing the segment here when a decision was supplied would be a bug, not a shortcut: the
bump commit this effect is about to write inflates `changedFiles`, so a file-count answer at
apply time disagrees with the one at propose time and the ship jams on a drifted snapshot.

Use `"ask"` when a human should confirm major/minor/patch each ship; use `"auto"` to bump
unattended. A concrete `"major"|"minor"|"patch"` always forces that segment (including
`"major"`, for breaking releases).

Each marker is anchored by a `{file, pattern}` entry where `<VER>`/`<DATE>` mark the slot,
so prose mentions of the version are never touched (span-splice of one occurrence).

Payload (stdin):
  {
    "event": "ship.step.before:create-mr",
    "repoRoot": "<abs path>",
    "changedFiles": ["..."],
    "decision": {"segment": "minor"},          # present only in APPLY phase
    "rule": {"params": {
        "segment": "ask",                       # ask | auto | major | minor | patch
        "keepSuffix": "-beta",
        "versionFiles": [{"file": "...", "pattern": "\"version\": \"<VER>\""}, ...],
        "dateStamps":   [{"file": "...", "pattern": "Release date: <DATE>"}, ...]
    }}
  }

Result (stdout): {"status": "ok"|"warn"|"block", "message": str,
                  "proposedSegment"?: str, "appliedChanges"?: [str]}

This effect never shells out to git; the ship skill creates the commit.

This file is the **canonical, distributed** copy (committed under the plugin's
examples/effects/). To activate it in a repo, copy it to that repo's
`.planning/effects/bump-all.py` (the gitignored, repo-local control plane where the rule
engine resolves project effects) — exactly like the example `bump-version` effect. The
`bump-before-mr` rule that references it is likewise repo-local; seed it only once the
engine that understands the `ship.step.before:create-mr` event is the one running (i.e.
after this change reaches the active plugin), otherwise an older validator rejects the
event and breaks state ops.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import sys

SEGMENTS = ("major", "minor", "patch")
# core X.Y.Z + optional pre-release (-...) + optional build (+...). The build group
# is what lets us tolerate (and regenerate) the .codex-plugin `+codex.<ts>` suffix.
SEMVER_RE = re.compile(
    r"(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?P<pre>-[0-9A-Za-z.]+)?(?P<build>\+[0-9A-Za-z.]+)?"
)


def out(status: str, message: str, **extra: object) -> None:
    print(json.dumps({"status": status, "message": message, **extra}, ensure_ascii=False))
    sys.exit(0)


def propose_segment(changed: list[str]) -> str:
    """Last-resort hint for a standalone run with no engine decision in the payload.

    Counting files is a poor proxy and the engine no longer uses it: it derives the
    segment from the task's type (feature → minor, everything else → patch). This
    stays only for an invocation that carries no `decision` at all.
    """
    return "minor" if len(changed) > 10 else "patch"


def bump(core: tuple[int, int, int], segment: str) -> tuple[int, int, int]:
    major, minor, patch = core
    if segment == "major":
        return major + 1, 0, 0
    if segment == "minor":
        return major, minor + 1, 0
    return major, minor, patch + 1


def new_codex_build() -> str:
    return "+codex." + dt.datetime.now().strftime("%Y%m%d%H%M%S")


def marker_regex(pattern: str) -> tuple[str, str, "re.Pattern[str]"]:
    """Split a `<VER>` pattern into prefix/suffix and build an anchored marker regex."""
    prefix, suffix = pattern.split("<VER>", 1)
    rx = re.compile(re.escape(prefix) + SEMVER_RE.pattern + re.escape(suffix))
    return prefix, suffix, rx


def render_version(core: tuple[int, int, int], keep_suffix: str | None,
                   old_inner: "re.Match[str]") -> str:
    # Preserve the pre-release suffix *if the old version had one*; keepSuffix
    # overrides the text but never injects a suffix where there wasn't one (so a
    # future stable `1.0.0` is not silently turned back into `-beta`).
    old_pre = old_inner["pre"] or ""
    pre = (keep_suffix if keep_suffix is not None else old_pre) if old_pre else ""
    build = ""
    if old_inner["build"]:
        build = new_codex_build() if "codex" in old_inner["build"] else old_inner["build"]
    return f"{core[0]}.{core[1]}.{core[2]}{pre}{build}"


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        out("block", "bump-all: invalid payload")

    repo = pathlib.Path(payload.get("repoRoot", "."))
    params = payload.get("rule", {}).get("params", {})
    version_files = params.get("versionFiles")
    if not isinstance(version_files, list) or not version_files:
        out("block", "bump-all: rule.params.versionFiles is required")
    keep_suffix = params.get("keepSuffix")

    decided = params.get("segment")
    if decided == "ask":
        decided = payload.get("decision", {}).get("segment")
    elif decided == "auto":
        # Obey the engine's decision when it sent one. It derives the segment from
        # the task type, which does not move while a ship is in flight; recomputing
        # from changedFiles here would disagree with the proposal, because the bump
        # commit this effect is about to produce inflates that very list. Falling
        # back to the local heuristic is only for a standalone run with no decision.
        decided = (payload.get("decision") or {}).get("segment") \
            or propose_segment(payload.get("changedFiles", []))
    if decided is None:
        out("warn", "segment not decided yet; awaiting confirmation at ship",
            proposedSegment=propose_segment(payload.get("changedFiles", [])))
    if decided not in SEGMENTS:
        out("block", f"bump-all: segment must be one of {SEGMENTS}, got {decided!r}")

    # Pass 1 — locate and validate EVERY marker before writing anything. This keeps
    # the bump transactional: a missing file/marker or out-of-sync version blocks with
    # nothing written, so the repo never ends up half-bumped.
    plans: list[dict[str, Any]] = []  # type: ignore[name-defined]
    base_core: tuple[int, int, int] | None = None
    for vf in version_files:
        file = vf.get("file", "")
        pattern = vf.get("pattern", "")
        path = repo / file
        if not path.exists():
            out("block", f"bump-all: versionFile not found: {file}")
        if "<VER>" not in pattern:
            out("block", f"bump-all: pattern must contain <VER>: {pattern!r}")
        prefix, suffix, rx = marker_regex(pattern)
        text = path.read_text(encoding="utf-8")
        m = rx.search(text)
        if not m:
            out("block", f"bump-all: marker not found in {file}: {pattern}")
        inner = SEMVER_RE.search(m.group(0))
        core = (int(inner["major"]), int(inner["minor"]), int(inner["patch"]))
        if base_core is None:
            base_core = core
        elif core != base_core:
            out("block", f"bump-all: version markers out of sync — {file} is "
                         f"{core[0]}.{core[1]}.{core[2]}, expected "
                         f"{base_core[0]}.{base_core[1]}.{base_core[2]}")
        plans.append({"file": file, "path": path, "text": text, "match": m,
                      "prefix": prefix, "suffix": suffix, "inner": inner})

    new_core = bump(base_core, decided)  # base_core is set (versionFiles is non-empty)

    # Pass 2 — apply all writes now that every marker is known-good.
    applied: list[str] = []
    for p in plans:
        rebuilt = p["prefix"] + render_version(new_core, keep_suffix, p["inner"]) + p["suffix"]
        m = p["match"]
        p["path"].write_text(p["text"][:m.start()] + rebuilt + p["text"][m.end():],
                             encoding="utf-8")
        applied.append(f"{p['file']}: version -> {new_core[0]}.{new_core[1]}.{new_core[2]}")

    today = dt.date.today().isoformat()
    for ds in params.get("dateStamps") or []:
        path = repo / ds.get("file", "")
        pattern = ds.get("pattern", "")
        if not path.exists() or "<DATE>" not in pattern:
            continue
        prefix = pattern.split("<DATE>")[0]
        line_re = re.compile(rf"({re.escape(prefix)})\d{{4}}-\d{{2}}-\d{{2}}")
        new_text, n = line_re.subn(rf"\g<1>{today}", path.read_text(encoding="utf-8"))
        if n:
            path.write_text(new_text, encoding="utf-8")
            applied.append(f"{ds['file']}: release date -> {today}")

    out("ok", f"bumped {decided} to {new_core[0]}.{new_core[1]}.{new_core[2]}; stamped {today}",
        appliedChanges=applied)


if __name__ == "__main__":
    main()
