import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from axon_state.codebase_map import FOCUS_AREAS, classify, ship_range


def test_ship_range_prefers_l3_marker_then_l2_proof():
    l3 = {"authorizedBaseSha": "b3", "finalTaskHeadSha": "h3"}
    l2 = {"authorizedBaseSha": "b2", "finalTaskHeadSha": "h2"}
    assert ship_range(l3, l2) == "b3..h3"
    assert ship_range(None, l2) == "b2..h2"          # L2 merge-local has no shipGate
    assert ship_range({"authorizedBaseSha": "b3"}, l2) == "b2..h2"
    assert ship_range(None, None) is None


def test_plain_edit_is_not_structural():
    out = classify(["src/app/util.py"], {"src", "src/app"}, {"src", "src/app"})
    assert out["areas"] == []


def test_manifest_change_maps_tech():
    out = classify(["web/package.json"], {"web"}, {"web"})
    assert out["areas"] == ["tech"] and out["manifests"] == ["web/package.json"]


def test_requirements_variant_is_manifest():
    assert classify(["requirements-dev.txt"], set(), set())["areas"] == ["tech"]


def test_lockfile_is_not_structural():
    assert classify(["package-lock.json", "poetry.lock"], set(), set())["areas"] == []


def test_new_directory_maps_arch():
    out = classify(["src/billing/a.py"], {"src"}, {"src", "src/billing"})
    assert out["areas"] == ["arch"] and out["newDirs"] == ["src/billing"]


def test_removed_directory_maps_arch():
    out = classify(["old/x.py"], {"old", "src"}, {"src"})
    assert out["areas"] == ["arch"] and out["removedDirs"] == ["old"]


def test_entrypoint_maps_arch():
    out = classify(["cli/__main__.py"], {"cli"}, {"cli"})
    assert out["areas"] == ["arch"] and out["entrypoints"] == ["cli/__main__.py"]


def test_planning_paths_ignored():
    out = classify([".planning/codebase/STACK.md", ".planning/x/package.json"],
                   {".planning"}, {".planning", ".planning/new"})
    assert out["areas"] == []


def test_both_areas_in_canonical_order():
    out = classify(["pyproject.toml", "pkg/new/m.py"], {"pkg"}, {"pkg", "pkg/new"})
    assert out["areas"] == ["tech", "arch"]
    assert FOCUS_AREAS == ("tech", "arch", "quality", "concerns")


def test_split_generated():
    from axon_state.codebase_map import split_generated
    assert split_generated(["a", "b"], None) == (["a", "b"], [])
    assert split_generated(["a", "b"], {"a"}) == (["a"], ["b"])
    assert split_generated(["a"], set()) == ([], ["a"])
