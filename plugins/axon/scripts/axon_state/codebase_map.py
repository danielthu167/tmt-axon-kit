"""Decide which codebase-map focus areas a diff makes stale.

Pure and deterministic: callers supply the changed paths and the directory sets
before/after, so the heuristic is testable without git. Lockfiles are excluded on
purpose — they churn on every install and would re-map for nothing.

Only `tech` and `arch` are diff-triggered. `quality` and `concerns` describe
conventions and debt, which no structural signal predicts reliably, so they are
mapped on bootstrap (missing map) or by an explicit `/axon:project map`.

`--task` callers pass authored paths, so AXON ship-effect commits (version bumps)
never flag an area."""
from __future__ import annotations

import fnmatch
import posixpath

FOCUS_AREAS: tuple[str, ...] = ("tech", "arch", "quality", "concerns")

MANIFESTS = frozenset({
    "package.json", "pyproject.toml", "setup.py", "setup.cfg", "go.mod", "Cargo.toml",
    "Gemfile", "pom.xml", "build.gradle", "build.gradle.kts", "composer.json",
    "platformio.ini", "library.properties", "plugin.json", "marketplace.json",
})
MANIFEST_GLOBS = ("requirements*.txt",)
ENTRYPOINTS = frozenset({
    "__main__.py", "main.py", "app.py", "manage.py", "main.go", "main.ts", "main.js",
    "index.ts", "index.js", "main.cpp", "Dockerfile",
})


def ship_range(marker: dict | None, proof: dict | None) -> str | None:
    """L3 ships leave a shipGate marker; L2 merge-local leaves only localMergeProof."""
    for rec in (marker, proof):
        rec = rec or {}
        base, head = rec.get("authorizedBaseSha"), rec.get("finalTaskHeadSha")
        if base and head:
            return f"{base}..{head}"
    return None


def split_generated(paths: list[str], authored: set[str] | None) -> tuple[list[str], list[str]]:
    """(kept, dropped). authored=None means no ship-generated chain: keep everything."""
    if authored is None:
        return list(paths), []
    return [p for p in paths if p in authored], sorted(p for p in paths if p not in authored)


def _ignored(path: str) -> bool:
    return path == ".planning" or path.startswith(".planning/")


def _is_manifest(name: str) -> bool:
    return name in MANIFESTS or any(fnmatch.fnmatch(name, g) for g in MANIFEST_GLOBS)


def classify(paths: list[str], base_dirs: set[str], head_dirs: set[str]) -> dict:
    kept = [p for p in paths if not _ignored(p)]
    manifests = sorted(p for p in kept if _is_manifest(posixpath.basename(p)))
    entrypoints = sorted(p for p in kept if posixpath.basename(p) in ENTRYPOINTS)
    new_dirs = sorted(d for d in head_dirs - base_dirs if not _ignored(d))
    removed_dirs = sorted(d for d in base_dirs - head_dirs if not _ignored(d))
    hit = set()
    if manifests:
        hit.add("tech")
    if entrypoints or new_dirs or removed_dirs:
        hit.add("arch")
    return {
        "areas": [a for a in FOCUS_AREAS if a in hit],
        "manifests": manifests,
        "entrypoints": entrypoints,
        "newDirs": new_dirs,
        "removedDirs": removed_dirs,
    }
