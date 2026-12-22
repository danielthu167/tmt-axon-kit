#!/usr/bin/env python3
"""Example project-local effect: bump-version (TASK-15).

A *project-local effect* is trusted code (same trust level as a git hook) that the
axon rule engine runs by subprocess. It reads a JSON payload on stdin and writes a
JSON result on stdout. This one is wired to the `ship.l3` event so the repo bumps its
version and stamps the README release date only when a task ships at L3 and merges to the
default branch.

It runs in **two phases** because a subprocess cannot show an interactive menu:

  1. PROPOSE — when no segment has been decided yet (`params.segment == "ask"` and the
     payload carries no `decision.segment`). It returns `status: "warn"` plus a
     `proposedSegment`, and changes nothing. The ship command shows the menu, the user
     picks major/minor/patch, then re-invokes the effect with the decision.
  2. APPLY — when a segment is decided (`params.segment` is concrete, or the payload
     carries `decision.segment`). It bumps that segment of the SemVer core (resetting the
     lower segments), keeps the pre-release suffix, and stamps today's local date into the
     README. It returns `status: "ok"` with `appliedChanges`.

`params.segment == "auto"` skips the confirm round-trip entirely: it applies the same
heuristic used for `proposedSegment` (`propose_segment`) immediately in one pass, no
`decision` needed. Use `"ask"` when a human should confirm major/minor/patch each ship;
use `"auto"` to bump unattended. `"auto"` reuses the `propose_segment` heuristic, which only
ever yields `minor` or `patch` — it can never trigger a major bump. A concrete
`"major"|"minor"|"patch"` always forces that segment (including `"major"`, for breaking
releases).

Payload (stdin):
  {
    "event": "ship.l3",
    "repoRoot": "<abs path>",
    "shipLevel": "L3",
    "changedFiles": ["..."],
    "decision": { "segment": "minor" },        # present only in APPLY phase
    "rule": { "params": {
        "versionFile": "<rel path to file containing X.Y.Z[-suffix]>",
        "readmeFile": "README.md",
        "readmeDatePattern": "Release date: <DATE>",  # <DATE> = YYYY-MM-DD placeholder
        "segment": "ask",                       # ask | auto | major | minor | patch
        "keepSuffix": "-beta"
    } }
  }

Result (stdout): { "status": "ok"|"warn"|"block", "message": str,
                   "proposedSegment"?: str, "appliedChanges"?: [str] }
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import sys

SEGMENTS = ("major", "minor", "patch")
SEMVER_RE = re.compile(r"(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?P<suffix>-[0-9A-Za-z.]+)?")


def out(status: str, message: str, **extra: object) -> None:
    print(json.dumps({"status": status, "message": message, **extra}, ensure_ascii=False))
    sys.exit(0)


def propose_segment(changed: list[str]) -> str:
    """A hint only — the human confirms at ship. Bigger change surface → suggest minor."""
    return "minor" if len(changed) > 10 else "patch"


def bump(core: tuple[int, int, int], segment: str) -> tuple[int, int, int]:
    major, minor, patch = core
    if segment == "major":
        return major + 1, 0, 0
    if segment == "minor":
        return major, minor + 1, 0
    return major, minor, patch + 1


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        out("block", "bump-version: invalid payload")

    repo = pathlib.Path(payload.get("repoRoot", "."))
    params = payload.get("rule", {}).get("params", {})
    version_rel = params.get("versionFile")
    if not isinstance(version_rel, str):
        out("block", "bump-version: rule.params.versionFile is required")

    decided = params.get("segment")
    if decided == "ask":
        decided = payload.get("decision", {}).get("segment")
    elif decided == "auto":
        decided = propose_segment(payload.get("changedFiles", []))
    if decided is None:
        # PROPOSE phase — suggest a segment, change nothing.
        out("warn", "segment not decided yet; awaiting confirmation at ship",
            proposedSegment=propose_segment(payload.get("changedFiles", [])))
    if decided not in SEGMENTS:
        out("block", f"bump-version: segment must be one of {SEGMENTS}, got {decided!r}")

    version_path = repo / version_rel
    if not version_path.exists():
        out("block", f"bump-version: versionFile not found: {version_rel}")
    text = version_path.read_text(encoding="utf-8")
    m = SEMVER_RE.search(text)
    if not m:
        out("block", f"bump-version: no X.Y.Z version found in {version_rel}")

    core = (int(m["major"]), int(m["minor"]), int(m["patch"]))
    new_core = bump(core, decided)
    suffix = params.get("keepSuffix")
    if suffix is None:
        suffix = m["suffix"] or ""
    old_version = m.group(0)
    new_version = f"{new_core[0]}.{new_core[1]}.{new_core[2]}{suffix}"
    # Splice by the matched span, not a textual replace — a JSON file can hold several
    # version-like strings and the first textual occurrence may not be the matched one.
    version_path.write_text(text[:m.start()] + new_version + text[m.end():], encoding="utf-8")
    applied = [f"{version_rel}: {old_version} -> {new_version}"]

    # Stamp the README release date with today's LOCAL date.
    readme_rel = params.get("readmeFile")
    pattern = params.get("readmeDatePattern")
    if isinstance(readme_rel, str) and isinstance(pattern, str):
        readme_path = repo / readme_rel
        if readme_path.exists():
            today = dt.date.today().isoformat()
            prefix = pattern.split("<DATE>")[0]
            rtext = readme_path.read_text(encoding="utf-8")
            line_re = re.compile(rf"({re.escape(prefix)})\d{{4}}-\d{{2}}-\d{{2}}")
            new_rtext, n = line_re.subn(rf"\g<1>{today}", rtext)
            if n:
                readme_path.write_text(new_rtext, encoding="utf-8")
                applied.append(f"{readme_rel}: release date -> {today}")

    out("ok", f"bumped {decided}: {old_version} -> {new_version}", appliedChanges=applied)


if __name__ == "__main__":
    main()
