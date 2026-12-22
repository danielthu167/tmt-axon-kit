#!/usr/bin/env python3
"""Offline task-quality evaluator. Imported run artifacts are never executed."""
from __future__ import annotations

import argparse
import ast
import copy
import datetime
import hashlib
import json
import math
import pathlib
import statistics
import sys

FIXTURE_ROOT = pathlib.Path(__file__).resolve().parents[1] / "tests/bench/model"
METRICS = ("inputTokens", "outputTokens", "cachedTokens", "reasoningTokens",
           "elapsedSeconds", "retries", "toolCalls")
QUALITY = ("correctness", "acceptance", "regressions", "review", "lifecycle")
KINDS = ("live", "simulated", "engine_replay")


def _object(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"{label}: expected exactly {sorted(keys)}")


def _text(value, label, nullable=False):
    if nullable and value is None:
        return
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: expected nonempty text")


def _number(value, label, integer=False, nullable=True):
    if nullable and value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label}: expected number")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or value < 0 or (integer and not isinstance(value, int)):
        raise ValueError(f"{label}: expected finite nonnegative {'integer' if integer else 'number'}")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(path):
    def reject(value):
        raise ValueError(f"nonfinite JSON number: {value}")
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"),
                      object_pairs_hook=_unique_pairs, parse_constant=reject)


def fixtures():
    try:
        rubric = read_json(FIXTURE_ROOT / "rubric.json")
    except (OSError, ValueError) as exc:
        raise ValueError(f"fixture rubric unavailable/invalid at {FIXTURE_ROOT / 'rubric.json'}; use --fixtures PATH to a complete repository fixture set: {exc}") from exc
    _object(rubric, ("revision", "scores", "provenance", "limitations"), "rubric")
    _text(rubric["revision"], "rubric.revision")
    _object(rubric["scores"], QUALITY, "rubric.scores")
    for score, description in rubric["scores"].items():
        _text(description, f"rubric.scores.{score}")
    if rubric["provenance"] != ["unavailable", "self_reported", "independently_verified"]:
        raise ValueError("rubric.provenance: unsupported evidence levels")
    _text(rubric["limitations"], "rubric.limitations")
    result = {}
    for path in sorted((FIXTURE_ROOT / "fixtures").glob("*.json")):
        fixture = read_json(path)
        _object(fixture, ("id", "fixtureRevision", "rubricRevision", "category", "scope", "input", "acceptance", "expectedArtifacts"), f"fixture {path.name}")
        for key in ("id", "fixtureRevision", "rubricRevision", "category"):
            _text(fixture[key], f"fixture.{key}")
        if fixture["id"] in result or fixture["rubricRevision"] != rubric["revision"]:
            raise ValueError("fixture catalog has duplicate ID or mismatched rubric revision")
        for key in ("scope", "acceptance"):
            values = fixture[key]
            if not isinstance(values, list) or not values or any(not isinstance(v, str) or not v.strip() for v in values) or len(set(values)) != len(values):
                raise ValueError(f"fixture.{key}: expected nonempty unique text array")
        for artifact_path in fixture["scope"]:
            pure = pathlib.PurePosixPath(artifact_path)
            if pure.is_absolute() or ".." in pure.parts or "\\" in artifact_path or pure.as_posix() != artifact_path or pure.suffix not in (".py", ".json"):
                raise ValueError(f"fixture.scope: unsupported or unsafe path {artifact_path}")
        _object(fixture["input"], ("task", "files", "samples"), "fixture.input")
        _text(fixture["input"]["task"], "fixture.input.task")
        if not isinstance(fixture["input"]["samples"], list) or not fixture["input"]["samples"]:
            raise ValueError("fixture.input.samples: expected nonempty array")
        for key, files in (("input.files", fixture["input"]["files"]), ("expectedArtifacts", fixture["expectedArtifacts"])):
            if not isinstance(files, dict) or not files or not set(files).issubset(fixture["scope"]):
                raise ValueError(f"fixture.{key}: expected scoped path-to-content object")
            for artifact_path, content in files.items():
                _text(content, f"fixture.{key}.{artifact_path}")
        if set(fixture["expectedArtifacts"]) != set(fixture["scope"]):
            raise ValueError("fixture.expectedArtifacts: each scoped output needs a reference")
        payload = json.dumps(fixture["input"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        fixture["inputHash"] = hashlib.sha256(payload.encode()).hexdigest()
        result[fixture["id"]] = fixture
    if set(result) != {"mechanical", "integration", "debugging", "risky-change"}:
        raise ValueError("four repository/development fixtures unavailable; use a source checkout or --fixtures PATH to its tests/bench/model directory")
    return result


def _conformance(run, fixture):
    artifacts = run["artifacts"]
    if not isinstance(artifacts, dict):
        raise ValueError("artifacts: expected path-to-content object")
    for path, content in artifacts.items():
        if not isinstance(path, str) or path not in fixture["scope"]:
            raise ValueError(f"artifact outside declared scope: {path}")
        pure = pathlib.PurePosixPath(path)
        if pure.is_absolute() or ".." in pure.parts or "\\" in path or pure.as_posix() != path:
            raise ValueError(f"invalid artifact path: {path}")
        _text(content, f"artifact {path}")
    checks = {}
    for path, expected in fixture["expectedArtifacts"].items():
        actual = artifacts.get(path)
        if actual is None:
            checks[path] = "missing"
            continue
        try:
            if path.endswith(".py"):
                matched = ast.dump(ast.parse(actual), include_attributes=False) == ast.dump(ast.parse(expected), include_attributes=False)
            elif path.endswith(".json"):
                parsed = json.loads(actual, object_pairs_hook=_unique_pairs,
                                    parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
                matched = json.dumps(parsed, sort_keys=True, allow_nan=False) == json.dumps(json.loads(expected), sort_keys=True, allow_nan=False)
            else:
                raise ValueError(f"unsupported checker path: {path}")
        except (SyntaxError, ValueError, RecursionError) as exc:
            raise ValueError(f"malformed checker input {path}: {exc}") from exc
        checks[path] = "matched" if matched else "unsupported"
    status = "matched" if all(v == "matched" for v in checks.values()) else (
        "unsupported" if "unsupported" in checks.values() else "missing")
    return {"status": status, "checks": checks, "evidenceLevel": "output_reference_conformance",
            "provesCodeTests": False}


def _cost(run):
    pricing = run["pricing"]
    if pricing is None:
        return None
    _object(pricing, ("currency", "unit", "input", "cached", "output", "provenance", "source", "date"), "pricing")
    for key in ("currency", "source", "date"):
        _text(pricing[key], f"pricing.{key}")
    if len(pricing["currency"]) != 3 or not pricing["currency"].isalpha() or not pricing["currency"].isupper():
        raise ValueError("pricing.currency: expected uppercase currency code")
    try:
        if datetime.date.fromisoformat(pricing["date"]).isoformat() != pricing["date"]:
            raise ValueError()
    except ValueError as exc:
        raise ValueError("pricing.date: expected ISO date") from exc
    if pricing["unit"] != "per_million_tokens" or pricing["provenance"] not in ("supplied", "verified"):
        raise ValueError("pricing: explicit supported units and provenance required")
    for key in ("input", "cached", "output"):
        _number(pricing[key], f"pricing.{key}", nullable=False)
    metrics = run["metrics"]
    # Input/output are inclusive totals. Cached is a subset of input; reasoning
    # is a subset of output and is not billed again. Null subset data stays unknown.
    if any(metrics[k] is None for k in ("inputTokens", "cachedTokens", "outputTokens")):
        return None
    cost = ((metrics["inputTokens"] - metrics["cachedTokens"]) * pricing["input"] +
            metrics["cachedTokens"] * pricing["cached"] + metrics["outputTokens"] * pricing["output"]) / 1_000_000
    _number(cost, "computed cost", nullable=False)
    return cost


def validate(runs):
    if not isinstance(runs, list) or not runs:
        raise ValueError("runs: expected nonempty JSON array")
    fixed = fixtures()
    seen = set()
    checked = []
    for original in runs:
        run = copy.deepcopy(original)
        _object(run, ("schemaVersion", "runId", "fixtureId", "fixtureRevision", "inputHash", "rubricRevision",
                      "metadata", "evidenceKind", "status", "metrics", "telemetryProvenance", "estimates",
                      "quality", "artifacts", "pricing"), "run")
        if type(run["schemaVersion"]) is not int or run["schemaVersion"] != 1:
            raise ValueError("unsupported schemaVersion")
        for key in ("runId", "fixtureId", "fixtureRevision", "inputHash", "rubricRevision"):
            _text(run[key], key)
        if run["runId"] in seen:
            raise ValueError(f"duplicate runId: {run['runId']}")
        seen.add(run["runId"])
        fixture = fixed.get(run["fixtureId"])
        if fixture is None or any(run[key] != fixture[key] for key in ("fixtureRevision", "inputHash", "rubricRevision")):
            raise ValueError("run does not bind to fixed fixture input and rubric")
        _object(run["metadata"], ("host", "model", "modelVersion", "reasoning", "axonRevision", "capabilities"), "metadata")
        for key in ("host", "model", "axonRevision"):
            _text(run["metadata"][key], f"metadata.{key}")
        for key in ("modelVersion", "reasoning"):
            _text(run["metadata"][key], f"metadata.{key}", nullable=True)
        capabilities = run["metadata"]["capabilities"]
        if not isinstance(capabilities, list) or any(not isinstance(v, str) or not v.strip() for v in capabilities) or len(set(capabilities)) != len(capabilities):
            raise ValueError("metadata.capabilities: expected unique text array")
        if run["evidenceKind"] not in KINDS or run["status"] not in ("success", "failed", "unsupported"):
            raise ValueError("unsupported evidenceKind or status")
        _object(run["metrics"], METRICS, "metrics")
        for key in METRICS:
            _number(run["metrics"][key], key, integer=key != "elapsedSeconds")
        for subset, total in (("cachedTokens", "inputTokens"), ("reasoningTokens", "outputTokens")):
            if all(run["metrics"][k] is not None for k in (subset, total)) and run["metrics"][subset] > run["metrics"][total]:
                raise ValueError(f"{subset} exceeds inclusive {total}")
        _text(run["telemetryProvenance"], "telemetryProvenance", nullable=True)
        if any(v is not None for v in run["metrics"].values()) and run["telemetryProvenance"] is None:
            raise ValueError("observed metrics require telemetryProvenance")
        _object(run["estimates"], ("inputBytes", "outputBytes", "estimatedTokens", "method"), "estimates")
        for key in ("inputBytes", "outputBytes", "estimatedTokens"):
            _number(run["estimates"][key], key, integer=True)
        _text(run["estimates"]["method"], "estimates.method", nullable=True)
        if any(run["estimates"][k] is not None for k in ("inputBytes", "outputBytes", "estimatedTokens")) and run["estimates"]["method"] is None:
            raise ValueError("estimates require a labeled method")
        _object(run["quality"], QUALITY, "quality")
        for key, assessment in run["quality"].items():
            _object(assessment, ("value", "provenance", "evidence"), f"quality.{key}")
            _number(assessment["value"], f"quality.{key}")
            if assessment["value"] is not None and assessment["value"] > 1:
                raise ValueError("quality scores must be in [0, 1]")
            if assessment["provenance"] not in ("unavailable", "self_reported", "independently_verified"):
                raise ValueError("invalid quality provenance")
            if not isinstance(assessment["evidence"], list) or any(not isinstance(v, str) or not v.strip() for v in assessment["evidence"]):
                raise ValueError("quality evidence must be text array")
            if (assessment["value"] is None) != (assessment["provenance"] == "unavailable"):
                raise ValueError("quality null must remain unavailable")
            if assessment["provenance"] == "independently_verified" and not assessment["evidence"]:
                raise ValueError("independent quality requires evidence references; references are not proof")
        run["conformance"] = _conformance(run, fixture)
        run["cost"] = _cost(run)
        checked.append(run)
    return checked


def _summary(values):
    known = [v for v in values if v is not None]
    result = {"available": len(known), "missing": len(values) - len(known),
            "mean": statistics.mean(known) if known else None,
            "median": statistics.median(known) if known else None,
            "min": min(known) if known else None, "max": max(known) if known else None,
            "stdev": statistics.pstdev(known) if known else None}
    for key in ("mean", "median", "min", "max", "stdev"):
        _number(result[key], f"aggregate.{key}")
    return result


def _binding(run):
    return (run["fixtureId"], run["fixtureRevision"], run["inputHash"], run["rubricRevision"], run["evidenceKind"],
            None if run["pricing"] is None else run["pricing"]["currency"])


def _identity(run):
    return json.dumps(run["metadata"], sort_keys=True)


def report(runs):
    checked = validate(runs)
    groups = {}
    for run in checked:
        groups.setdefault((_binding(run), _identity(run)), []).append(run)
    cohorts = []
    for (binding, _), group in sorted(groups.items(), key=lambda item: repr(item[0])):
        cohorts.append({"binding": list(binding), "evidenceKind": binding[4], "metadata": group[0]["metadata"],
                        "sampleCount": len(group), "failed": sum(r["status"] == "failed" for r in group),
                        "unsupported": sum(r["status"] == "unsupported" for r in group),
                        "failureRate": sum(r["status"] == "failed" for r in group) / len(group),
                        "unsupportedRate": sum(r["status"] == "unsupported" for r in group) / len(group),
                        "success": sum(r["status"] == "success" for r in group),
                        "metrics": {k: _summary([r["metrics"][k] for r in group]) for k in METRICS},
                        "totalTokens": _summary([None if any(r["metrics"][k] is None for k in ("inputTokens", "outputTokens"))
                                                 else r["metrics"]["inputTokens"] + r["metrics"]["outputTokens"] for r in group]),
                        "quality": {k: _summary([r["quality"][k]["value"] for r in group]) for k in QUALITY},
                        "qualityProvenance": {k: {p: sum(r["quality"][k]["provenance"] == p for r in group)
                                                   for p in ("unavailable", "self_reported", "independently_verified")} for k in QUALITY},
                        "cost": _summary([r["cost"] for r in group]),
                        "conformance": {k: sum(r["conformance"]["status"] == k for r in group) for k in ("matched", "missing", "unsupported")}})
    return {"schemaVersion": 1, "parityClaim": False, "cohorts": cohorts, "runs": checked,
            "limitations": ["JSON validation does not authenticate telemetry or evidence references.",
                            "Reference conformance does not prove code correctness, tests, review or lifecycle.",
                            "Simulated and engine replay records are not live model evidence."]}


def compare(baseline, candidate):
    left, right = report(baseline), report(candidate)
    comparisons = []
    for old in left["cohorts"]:
        for new in right["cohorts"]:
            if old["binding"] != new["binding"]:
                continue
            complete = all(c["qualityProvenance"][k]["independently_verified"] == c["sampleCount"]
                           for c in (old, new) for k in QUALITY)
            regression = any(new["quality"][k]["mean"] < old["quality"][k]["mean"]
                             for k in QUALITY if new["quality"][k]["mean"] is not None and old["quality"][k]["mean"] is not None)
            elapsed = [c["metrics"]["elapsedSeconds"] for c in (old, new)]
            elapsed_complete = all(c["available"] == cohort["sampleCount"] for c, cohort in zip(elapsed, (old, new)))
            faster = elapsed[1]["mean"] < elapsed[0]["mean"] if elapsed_complete else None
            deltas = {}
            for key in (*METRICS, "totalTokens", "cost"):
                summaries = [c[key] if key in ("totalTokens", "cost") else c["metrics"][key] for c in (old, new)]
                deltas[key] = (summaries[1]["mean"] - summaries[0]["mean"]
                               if all(s["available"] == c["sampleCount"] for s, c in zip(summaries, (old, new))) else None)
                if deltas[key] is not None and not math.isfinite(deltas[key]):
                    raise ValueError(f"nonfinite comparison delta: {key}")
            verdict = "quality_regression" if regression else "incomplete"
            if complete and elapsed_complete and not regression and all(c["failed"] == c["unsupported"] == 0 for c in (old, new)):
                verdict = "faster_with_reported_quality_preserved" if faster else "no_speed_improvement"
            comparisons.append({"binding": old["binding"], "baseline": old["metadata"], "candidate": new["metadata"],
                                "baselineSamples": old["sampleCount"], "candidateSamples": new["sampleCount"],
                                "faster": faster, "verdict": verdict, "unconditionalImprovement": False,
                                "metricDeltas": deltas,
                                "qualityEvidence": "supplied verification claims; evaluator does not authenticate evidence",
                                "repeatEvidence": "single_sample" if min(old["sampleCount"], new["sampleCount"]) < 2 else "repeated_samples"})
    return {"schemaVersion": 1, "parityClaim": False, "comparisons": comparisons,
            "unmatchedBaselineCohorts": sum(not any(c["binding"] == n["binding"] for n in right["cohorts"]) for c in left["cohorts"]),
            "unmatchedCandidateCohorts": sum(not any(c["binding"] == n["binding"] for n in left["cohorts"]) for c in right["cohorts"])}


def main():
    global FIXTURE_ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("fixtures", "validate", "report", "compare"):
        sub = subs.add_parser(name)
        if name != "fixtures":
            sub.add_argument("runs")
        if name == "compare":
            sub.add_argument("candidate")
        sub.add_argument("--output", help="only this explicitly selected path is written")
        sub.add_argument("--fixtures", help="repository fixture-set directory containing fixtures/ and rubric.json")
    args = parser.parse_args()
    if args.fixtures:
        FIXTURE_ROOT = pathlib.Path(args.fixtures)
    try:
        if args.command == "fixtures":
            result = {"schemaVersion": 1, "fixtures": fixtures()}
        elif args.command == "validate":
            result = {"schemaVersion": 1, "runs": validate(read_json(args.runs))}
        elif args.command == "report":
            result = report(read_json(args.runs))
        else:
            result = compare(read_json(args.runs), read_json(args.candidate))
        output = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.output:
            pathlib.Path(args.output).write_text(output, encoding="utf-8")
        else:
            print(output, end="")
        return 0
    except (ValueError, OSError, TypeError) as exc:
        print(f"model_bench: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
