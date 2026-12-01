"""#2300 (b): a third-party library's flat ``.for`` takes the X-Plane 12
forest its ``TREE`` rows read; what is not a forest of trees keeps its own
file, and the build log names every flat definition.  Synthetic files."""
from __future__ import annotations

from pathlib import Path

import pytest
from auto_patch import forest_stage as FS
from auto_patch_v2.airport import pack_forests as PF
from auto_patch_v2.airport.pack_climate import Climate
from auto_patch_v2.airport.pack_trees_library import library_forest_target

SOLID = "A\n1000\nFOREST\nSHADER_3D\nTREE 0 0 64 64 32 50 8 12 2 0\n"
V = "thelib/forests/trees/usa/coast/mixed_dense.for"
TARGET = "lib/g8/broad_sp_tmp_wet.for"


def _for(rows, spacing="15 15") -> str:
    return (f"A\n800\nFOREST\nTEXTURE t.png\nSPACING {spacing}\n" + "".join(
        f"TREE 0 0 {w} {h} 0 {f} 2 {top} 2 0\n" for w, h, f, top in rows))


MIXED = _for([(148, 113, 60, 24), (116, 78, 30, 8), (91, 77, 10, 4)])
PLACEHOLDER = "A\n800\nFOREST\n"


def _write(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return str(path)


@pytest.fixture
def install(tmp_path):
    xp = tmp_path / "X-Plane 12"
    ds = xp / "Resources" / "default scenery"
    lib = xp / "Custom Scenery" / "The Library"
    pack = xp / "Custom Scenery" / "Pack"
    index = {V: _write(lib / "coast" / "forest.for", MIXED),
             "thelib/grass/1m.for": _write(
                 lib / "g" / "forest.for", _for([(300, 60, 100, 1)], "1 1")),
             "thelib/none.for": _write(lib / "placeholder.for", PLACEHOLDER),
             "lib/own/trees.for": _write(ds / "900 forests" / "t.for", MIXED),
             TARGET: _write(ds / "g8" / "b.for", SOLID)}
    _write(pack / "Earth nav data" / "x", "")
    return str(pack), index, str(ds)


ROWS = [f"POLYGON_DEF {p}\n" for p in
        (V, "thelib/grass/1m.for", "thelib/none.for", "lib/own/trees.for")] + [
    "BEGIN_POLYGON 0 255 2\n", "END_POLYGON\n"]


def test_a_library_forest_is_offered_by_its_tree_rows(install):
    pack, index, ds = install
    assert PF.old_forests(pack, ROWS, index, ds) == (
        PF.OldForest(0, V, 1, TARGET),
        PF.OldForest(1, "thelib/grass/1m.for"),
        PF.OldForest(3, "lib/own/trees.for"),
    ), "grass and X-Plane's own unmapped file are kept; a placeholder is no tree"


def test_a_seasonal_export_still_wins_over_the_library_file(install):
    pack, index, ds = install
    got = PF.old_forests(pack, ROWS, index, ds, lambda: {V})
    assert V not in [f.path for f in got]


def test_the_climate_is_asked_for_a_library_forest(install):
    pack, index, ds = install
    index["lib/g8/broad_sp_wrm_sdry.for"] = index[TARGET]
    got = PF.old_forests(pack, ROWS, index, ds, None,
                         lambda: Climate("wrm", "sdry", "t"))
    assert got[0].target == "lib/g8/broad_sp_wrm_sdry.for"


def test_a_pack_already_upgraded_is_not_current(install):
    pack, index, ds = install
    old = PF.old_forests(pack, ROWS, index, ds)
    rename = PF.renames_of(old)
    assert rename == {V: TARGET}
    now = FS.PackForests("Pack", "p.dsf", old, rename, PF.UPGRADE_VERSION)
    assert now.current
    before = {"objects/own.for": TARGET}
    assert not now._replace(upgraded=before).current
    assert PF.decision_key("ab", rename) != PF.decision_key("ab", before)


def test_the_log_names_every_flat_definition(install):
    pack, index, ds = install
    lines = PF.target_lines(PF.old_forests(pack, ROWS, index, ds), None)
    assert lines[1:] == [f"{V} -> {TARGET}", "thelib/grass/1m.for -> kept",
                         "lib/own/trees.for -> kept"]
    assert PF.target_lines((), None) == []


@pytest.mark.parametrize("virtual,top,spacing", [
    ("l/forests/boats/dense.for", 25, "20 20"),      # drawn as billboards
    ("l/grass/tall/a.for", 20, "15 15"),             # giant reeds
    ("l/hedges/a.for", 12, "1 1"),
    ("l/trees/usa/desert/shrub.for", 15, "21 21"),
    ("l/crops/a.for", 12, "2 2"),
    ("l/trees/alpine/any.for", 27, "90 90"),         # scattered trees
    ("l/a/b.for", 8, "1.5 1.5"),                     # no plant above a shrub
    ("l/a/bush_like.for", 3, "1 1"),                 # low: no planter either
])
def test_what_is_no_forest_of_trees_keeps_its_file(tmp_path, virtual, top,
                                                   spacing):
    p = _write(tmp_path / "f.for", _for([(600, 600, 100, top)], spacing))
    assert library_forest_target(p, virtual, None) == ""


@pytest.mark.parametrize("virtual,want", [
    ("l/conifer/cold_dry.for", "lib/g8/coni_tmp_wet.for"),
    ("l/Conifers.for", "lib/g8/coni_tmp_wet.for"),
    ("l/conifer_mixed.for", "lib/g8/broad_tmp_wet.for"),
    ("l/trees/any.for", "lib/g8/broad_tmp_wet.for"),
    ("l/Palms.for", "lib/vegetation/trees/palm/date_palm_big.for"),
])
def test_the_virtual_path_names_the_tree(tmp_path, virtual, want):
    p = _write(tmp_path / "forest.for", _for([(600, 600, 100, 20)], "6 6"))
    assert library_forest_target(p, virtual, None) == want


def test_an_unreadable_file_has_no_target(tmp_path):
    assert library_forest_target(str(tmp_path / "no.for"), "l/a.for", None) == ""
