"""Pure conflict detection between policy rules (no I/O, no fail()).

Two kinds of conflict are detected within ONE rule layer:

* ``decision``: two decision rules on the same scope whose ops contradict.
* ``chain``: two rules whose effective ``touches`` share a resource with an
  action pair listed in ``CONFLICTING_ACTIONS``.

Callers inject ``touches_of`` so this module never reads effect files itself.
Malformed input raises ``TouchesError``; the CLI layer turns it into exit 2.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable

TOUCH_ACTIONS: tuple[str, ...] = (
    "stop", "start", "start-if-running", "create", "delete",
    "enable", "disable", "write", "restore",
)

# One row per conflicting unordered action pair. Adding a kind is one row here;
# the detection loop below never names an action.
CONFLICTING_ACTIONS: dict[frozenset[str], str] = {
    frozenset({"stop", "start"}): "opposite actions",
    frozenset({"stop", "start-if-running"}):
        "state loss: relaunch sees nothing running",
    frozenset({"create", "delete"}): "opposite actions",
    frozenset({"enable", "disable"}): "opposite actions",
    frozenset({"write", "restore"}): "opposite actions",
}

TOUCHES_HEADER_LINES = 20
HEADER_RE = re.compile(r"^#\s*axon-touches:\s*(.*)$")
APPLIES_PATHS_HEADER_RE = re.compile(r"^#\s*axon-applies-paths:\s*(.*)$")
RESOURCE_RE = re.compile(r"^[A-Za-z0-9_.-]+:[^\s,]+$")
RULE_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class TouchesError(ValueError):
    """A malformed touches declaration or acceptedConflicts entry."""


def _check_entry(resource: Any, action: Any, where: str) -> dict[str, str]:
    if not isinstance(resource, str) or not RESOURCE_RE.match(resource):
        raise TouchesError(
            f"{where}: resource {resource!r} must look like namespace:name")
    if action not in TOUCH_ACTIONS:
        raise TouchesError(
            f"{where}: action {action!r} must be one of {', '.join(TOUCH_ACTIONS)}")
    return {"resource": resource, "action": action}


def parse_touches_spec(text: str) -> list[dict[str, str]]:
    """Parse ``<ns:name> <action>[, <ns:name> <action>…]`` (header and --touches)."""
    if not isinstance(text, str) or not text.strip():
        raise TouchesError("touches: empty declaration")
    entries: list[dict[str, str]] = []
    for raw in text.split(","):
        parts = raw.split()
        if len(parts) != 2:
            raise TouchesError(
                f"touches: entry {raw.strip()!r} must be '<ns:name> <action>'")
        entries.append(_check_entry(parts[0], parts[1], "touches"))
    return entries


def validate_touches(value: Any, where: str = "touches") -> list[dict[str, str]]:
    """Validate the stored JSON shape: a list of exactly {resource, action}."""
    if not isinstance(value, list):
        raise TouchesError(f"{where} must be an array")
    entries: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"resource", "action"}:
            raise TouchesError(
                f"{where}[] entries must be objects with exactly resource and action")
        entries.append(_check_entry(item["resource"], item["action"], where))
    return entries


def validate_accepted_conflicts(value: Any) -> None:
    """Validate ``acceptedConflicts: [{with, reason, at}]``."""
    if not isinstance(value, list):
        raise TouchesError("acceptedConflicts must be an array")
    for item in value:
        if not isinstance(item, dict) or set(item) != {"with", "reason", "at"}:
            raise TouchesError(
                "acceptedConflicts[] entries must be objects with exactly with, reason, at")
        if not isinstance(item["with"], str) or not RULE_ID_RE.match(item["with"]):
            raise TouchesError("acceptedConflicts[].with must be a kebab-case rule id")
        if not isinstance(item["reason"], str) or not item["reason"].strip():
            raise TouchesError("acceptedConflicts[].reason must be non-empty text")
        if not isinstance(item["at"], str) or not item["at"].strip():
            raise TouchesError("acceptedConflicts[].at must be a non-empty string")


def header_touches(source: bytes) -> list[dict[str, str]]:
    """Touches declared by ``# axon-touches:`` within the first 20 lines."""
    lines = source.decode("utf-8", errors="replace").splitlines()[:TOUCHES_HEADER_LINES]
    found = [m.group(1) for m in (HEADER_RE.match(line.strip()) for line in lines) if m]
    if not found:
        return []
    if len(found) > 1:
        raise TouchesError("more than one '# axon-touches:' header line")
    return parse_touches_spec(found[0])


def parse_applies_paths_spec(text: str) -> list[str]:
    """Parse ``<glob>[, <glob>…]`` for ``# axon-applies-paths:``."""
    if not isinstance(text, str) or not text.strip():
        raise TouchesError("applies-paths: empty declaration")
    globs = [part.strip() for part in text.split(",")]
    if not globs or not all(globs):
        raise TouchesError(
            "applies-paths: each entry must be a non-empty path glob")
    for glob in globs:
        # The path matcher only knows `**`, `*` and `?`. Anything else would be
        # matched literally, never hit, and waive the confirmation forever.
        # The same goes for a trailing comment, quotes, or a separator other
        # than the comma: they end up inside one glob.
        if glob.startswith("!") or any(
                char in glob for char in "{}[]#;'\"") or any(
                char.isspace() for char in glob):
            raise TouchesError(
                f"applies-paths: unsupported glob syntax in {glob!r} "
                "(only **, * and ? are wildcards; separate globs with commas; "
                "no spaces, quotes or trailing comment)")
    return globs


def header_applies_paths(source: bytes) -> list[str]:
    """Path globs from ``# axon-applies-paths:`` within the first 20 lines."""
    lines = source.decode("utf-8", errors="replace").splitlines()[:TOUCHES_HEADER_LINES]
    found = [
        m.group(1)
        for m in (APPLIES_PATHS_HEADER_RE.match(line.strip()) for line in lines)
        if m
    ]
    if not found:
        return []
    if len(found) > 1:
        raise TouchesError("more than one '# axon-applies-paths:' header line")
    return parse_applies_paths_spec(found[0])


def _forbid_values(rule: dict[str, Any]) -> list[str]:
    value = rule.get("value")
    return list(value) if isinstance(value, list) else []


def decision_conflict(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    """Detail string when two same-scope decision rules contradict, else None."""
    if "scope" not in a or "scope" not in b or a.get("scope") != b.get("scope"):
        return None
    scope = a["scope"]
    for x, y in ((a, b), (b, a)):
        op_x, op_y = x.get("op"), y.get("op")
        if op_x == "lock" and op_y == "lock" and x.get("value") != y.get("value"):
            return f"{scope}: lock {x.get('value')} vs lock {y.get('value')}"
        if op_x in {"lock", "default"} and op_y == "forbid" \
                and x.get("value") in _forbid_values(y):
            return f"{scope}: {op_x} {x.get('value')} is forbidden by the other rule"
    return None


def _accepted(a: dict[str, Any], b: dict[str, Any]) -> bool:
    def names(rule: dict[str, Any], other: dict[str, Any]) -> bool:
        return any(isinstance(item, dict) and item.get("with") == other.get("id")
                   for item in rule.get("acceptedConflicts", []) or [])
    return names(a, b) or names(b, a)


def _pair_findings(
    a: dict[str, Any], b: dict[str, Any],
    touches_of: Callable[[dict[str, Any]], list[dict[str, str]]],
    layer: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    base = {"rules": [a.get("id"), b.get("id")], "layer": layer,
            "accepted": _accepted(a, b)}
    detail = decision_conflict(a, b)
    if detail is not None:
        findings.append({"kind": "decision", **base, "detail": detail})
    seen: set[tuple[str, frozenset[str]]] = set()
    for ta in touches_of(a):
        for tb in touches_of(b):
            if ta["resource"] != tb["resource"]:
                continue
            pair = frozenset({ta["action"], tb["action"]})
            label = CONFLICTING_ACTIONS.get(pair)
            if label is None or (ta["resource"], pair) in seen:
                continue
            seen.add((ta["resource"], pair))
            finding = {"kind": "chain", **base, "resource": ta["resource"],
                       "actions": [ta["action"], tb["action"]],
                       "detail": f"{ta['resource']}: {ta['action']} vs "
                                 f"{tb['action']} ({label})"}
            if "when" in a and "when" in b:
                finding["events"] = [a["when"], b["when"]]
            findings.append(finding)
    return findings


def policy_conflicts(
    rules: Iterable[dict[str, Any]],
    candidate: dict[str, Any] | None = None,
    touches_of: Callable[[dict[str, Any]], list[dict[str, str]]] = lambda r: [],
    layer: str = "project",
) -> list[dict[str, Any]]:
    """Conflicts within one layer. With a candidate only its pairs are checked;
    a stored rule with the candidate's id is replaced by it (no self-conflict)."""
    pool = list(rules)
    findings: list[dict[str, Any]] = []
    if candidate is not None:
        others = [r for r in pool if r.get("id") != candidate.get("id")]
        for other in others:
            findings.extend(_pair_findings(candidate, other, touches_of, layer))
        return findings
    for i, a in enumerate(pool):
        for b in pool[i + 1:]:
            if a.get("id") != b.get("id"):
                findings.extend(_pair_findings(a, b, touches_of, layer))
    return findings
