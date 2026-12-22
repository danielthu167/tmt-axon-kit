#!/usr/bin/env python3
"""Project-local effect: check-multi-ai-support (TASK-27).

Wired (via a rule) to the spec/plan approval gates so that any change touching the
multi-AI surface (agents / skills / commands / platforms) cannot have its spec.md /
plan.md approved unless that artifact carries an explicit "Multi-AI support check"
section naming every supported host.

Contract (engine → effect, JSON on stdin):
  {
    "event": "spec.before:approve" | "plan.before:approve" | ...,
    "repoRoot": "<abs path>",
    "changedFiles": ["...", ...],   # caller passes artifact path + the task fileScope
    "rule": {"params": { ... optional overrides ... }}
  }

The engine has no task/git awareness, so trigger + artifact are derived purely from
`changedFiles`:
  - TRIGGER if any changed path contains one of `triggerDirs` (default agents/skills/
    commands/platforms).
  - ARTIFACT = the first changed path whose basename matches the event family
    (`spec.*` -> spec.md, `plan.*` -> plan.md; otherwise either).

Result (stdout): {"status": "ok"|"block", "message": str}
  - ok    : not triggered, or the artifact has the required section + all hosts.
  - block : triggered but the artifact is missing / lacks the section / omits a host.

Fail-closed: any unexpected input yields a block (a broken guard must not pass silently).

Canonical copy lives here under examples/effects/; activate by copying to a repo's
`.planning/effects/check-multi-ai-support.py`.
"""

from __future__ import annotations

import json
import os
import sys

DEFAULT_TRIGGER_DIRS = ["agents/", "skills/", "commands/", "platforms/"]
# Canonical display labels — kept in sync with axon_state.core.HOST_LABELS by
# tests/test_check_multi_ai_effect.py. This effect is a trusted standalone script
# (run by subprocess) and cannot rely on importing axon_state, so the list is
# duplicated here and guarded by that test instead.
DEFAULT_HOSTS = ["Claude", "Codex", "Cursor", "Antigravity", "Gemini", "Copilot"]
DEFAULT_MARKER = "Multi-AI support check"


def _result(status: str, message: str) -> None:
    print(json.dumps({"status": status, "message": message}))
    sys.exit(0)


def main() -> None:
    try:
        ctx = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        _result("block", "check-multi-ai-support: payload was not valid JSON")

    if not isinstance(ctx, dict):
        _result("block", "check-multi-ai-support: payload was not an object")

    params = (ctx.get("rule") or {}).get("params") or {}
    trigger_dirs = params.get("triggerDirs") or DEFAULT_TRIGGER_DIRS
    hosts = params.get("hosts") or DEFAULT_HOSTS
    marker = params.get("marker") or DEFAULT_MARKER

    event = ctx.get("event", "")
    repo_root = ctx.get("repoRoot", ".")
    changed = ctx.get("changedFiles") or []
    if not isinstance(changed, list):
        _result("block", "check-multi-ai-support: changedFiles was not a list")

    # Normalise to forward slashes for matching.
    norm = [str(p).replace("\\", "/") for p in changed]

    triggered = any(d in p for p in norm for d in trigger_dirs)
    if not triggered:
        _result("ok", "not a multi-AI surface change; no spec/plan AI-support check required")

    # Pick the artifact to inspect based on the event family.
    if event.startswith("spec"):
        wanted = "spec.md"
    elif event.startswith("plan"):
        wanted = "plan.md"
    else:
        wanted = None

    artifact = None
    for p in norm:
        base = p.rsplit("/", 1)[-1]
        if wanted and base == wanted:
            artifact = p
            break
        if wanted is None and base in ("spec.md", "plan.md"):
            artifact = p
            break

    if artifact is None:
        _result(
            "block",
            "multi-AI change but no {} in changedFiles to verify the support check".format(
                wanted or "spec.md/plan.md"),
        )

    path = artifact if os.path.isabs(artifact) else os.path.join(repo_root, artifact)
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        _result("block", "cannot read {}: {}".format(artifact, exc))

    low = text.lower()
    if marker.lower() not in low:
        _result(
            "block",
            "multi-AI change: {} must contain a '## {}' section".format(artifact, marker),
        )

    missing = [h for h in hosts if h.lower() not in low]
    if missing:
        _result(
            "block",
            "multi-AI support check in {} omits host(s): {}".format(
                artifact, ", ".join(missing)),
        )

    _result("ok", "multi-AI support check present for {} ({})".format(
        artifact, ", ".join(hosts)))


if __name__ == "__main__":
    main()
