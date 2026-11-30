"""OLD FLAT TREES that are not library forests (issue #1710): flat tree
OBJECTS become X-Plane 12 3D point forests, a pack's own flat ``.for``
maps by its trees, ground cover stays.

Synthetic ``tmp_path`` packs and installs only; no corpus, no X-Plane,
no DSFTool.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from auto_patch_v2.airport import pack_forests as PF
from auto_patch_v2.airport import pack_trees as PT
from auto_patch_v2.airport.pack_climate import g8_forest
from auto_patch_v2.airport.pack_trees_map import FAMILIES

FIR = "lib/vegetation/trees/coniferous/fir_*.for"
SOLID = "A\n1200\nFOREST\nSHADER_3D\nMESH 0 3 3\n"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return path


def _billboards(trees, width=2.0, tex="trees.dds", extra="") -> str:
    """An OBJ8 of crossed quads: one cross (two quads) per (x, z, h)."""
    vt: list[str] = []
    idx: list[int] = []
    for x, z, h in trees:
        w = width / 2
        for (ax, az, bx, bz) in ((x - w, z, x + w, z), (x, z - w, x, z + w)):
            n = len(vt)
            vt += [f"VT {ax} {h} {az} 0 1 0 0 1", f"VT {bx} {h} {bz} 0 1 0 1 1",
                   f"VT {bx} 0 {bz} 0 1 0 1 0", f"VT {ax} 0 {az} 0 1 0 0 0"]
            idx += [n, n + 1, n + 2, n, n + 2, n + 3]
    body = "\n".join(vt) + "\n" + "\n".join(f"IDX {i}" for i in idx)
    return (f"I\n800\nOBJ\nTEXTURE {tex}\n{extra}POINT_COUNTS {len(vt)} 0 0 "
            f"{len(idx)}\n{body}\nTRIS 0 {len(idx)}\n")


def _mesh() -> str:
    """A real 3D object: triangles that are not quads."""
    return ("I\n800\nOBJ\nTEXTURE tree.dds\nPOINT_COUNTS 3 0 0 3\n"
            "VT 0 0 0 0 1 0 0 0\nVT 1 5 0 0 1 0 1 0\nVT 0 5 1 0 1 0 0 1\n"
            "IDX 0\nIDX 1\nIDX 2\nTRIS 0 3\n")


# ── THE CHECK OF AN OBJECT ──────────────────────────────────────────────

def test_a_flat_tree_object_reads_its_trees_and_species(tmp_path):
    p = _write(tmp_path / "Veg" / "Pack_Veg_Fir_01.obj",
               _billboards([(0, 0, 6), (10, 0, 18), (0, 30, 25)]))
    ft = PT.flat_trees(str(p))
    assert ft is not None and ft.family == FIR
    assert sorted(round(h) for _x, _z, h in ft.trees) == [6, 18, 25], \
        "a crossed pair is ONE tree"


@pytest.mark.parametrize("width,height,family", [
    (2.0, 12, "coniferous/spruce_*.for"),        # narrow: a conifer
    (10.0, 12, "deciduous/broadleaf_*.for"),     # wide: broadleaf
    (2.0, 2, "deciduous/shrubs_*.for"),          # wide for its height, low
])
def test_an_unnamed_tree_takes_its_kind_from_its_shape(tmp_path, width, height,
                                                       family):
    p = _write(tmp_path / "Tree_07.obj",
               _billboards([(0, 0, height)], width=width))
    assert PT.flat_trees(str(p)).family.endswith(family)


@pytest.mark.parametrize("name,text", [
    ("Hangar_01.obj", _billboards([(0, 0, 10)], tex="hangar.dds")),  # no tree word
    ("Tree_3D.obj", _mesh()),                           # a real 3D tree
    ("Tree_anim.obj", _billboards([(0, 0, 10)]) + "ANIM_begin\nTRIS 0 6\nANIM_end\n"),
])
def test_what_is_not_a_flat_tree_object(tmp_path, name, text):
    assert PT.flat_trees(str(_write(tmp_path / name, text))) is None


def test_a_tree_texture_names_it_too(tmp_path):
    p = _write(tmp_path / "obj_01.obj", _billboards([(0, 0, 10)],
                                                     tex="birch_trees.dds"))
    assert PT.flat_trees(str(p)).family.endswith("deciduous/birch_*.for")


def test_the_size_is_the_nearest_height():
    assert PT._size_for(FIR, 6).endswith("fir_small.for")
    assert PT._size_for(FIR, 15).endswith("fir_big.for")
    assert PT._size_for(FIR, 40).endswith("fir_tall.for")


def _with_triangles(text: str, at: int, *more: str) -> str:
    """``text`` with one stray triangle (``IDX`` rows) after ``at`` rows."""
    head, _, tail = text.partition("IDX ")
    idx = ("IDX " + tail).splitlines()[:-1]
    n = len(idx)
    idx[at:at] = [f"IDX {i}" for i in more]
    return (head.replace(f" 0 0 {n}\n", f" 0 0 {len(idx)}\n") + "\n".join(idx)
            + f"\nTRIS 0 {len(idx)}\n")


@pytest.mark.parametrize("trees,at,flat", [
    (40, 0, True), (40, 84, True),      # a sliver, first or mid-list
    (1, 0, False),                      # a big share of what it draws
])
def test_a_few_stray_triangles_do_not_make_it_a_3d_tree(tmp_path, trees, at, flat):
    """#2300 (3S7 ``deciduous_8bushes_8ft.obj``, 108 quads, 10 strays): a
    stray shifts no later quad and is in no tree."""
    text = _with_triangles(_billboards([(10 * i, 0, 10) for i in range(trees)]),
                           at, "0", "4", "2")
    ft = PT.flat_trees(str(_write(tmp_path / "bush_group.obj", text)))
    assert (len(ft.trees) if ft else 0) == (trees if flat else 0)


def test_a_buried_plate_is_not_what_the_object_draws(tmp_path):
    """#2300 (3S7 ``Tree_group_4mixed.obj``): a flat plate under the
    object's own ground is never seen."""
    text = _billboards([(0, 0, 10), (9, 0, 10)])
    plate = [f"VT {x} {{y}} {z} 0 1 0 0 0" for x, z in ((0, 0), (99, 0), (99, 99), (0, 99))]
    for y, want in ((-2, 2), (2, 0)):
        t = text.replace("IDX 0\n", "\n".join(plate).format(y=y) + "\nIDX 0\n", 1)
        t = t.replace("POINT_COUNTS 16 ", "POINT_COUNTS 20 ")
        t = _with_triangles(t, 24, "16", "17", "18", "16", "18", "19")
        ft = PT.flat_trees(str(_write(tmp_path / f"tree_{want}.obj", t)))
        assert (len(ft.trees) if ft else 0) == want


def test_two_half_billboards_and_the_one_they_cross_are_one_tree(tmp_path):
    """#2300: 3S7's bush is a whole quad crossed by two halves."""
    vt, idx = [], []
    for x in (0, 30):
        for (ax, az, bx, bz) in ((x - 2, 0, x, 0), (x, 0, x + 2, 0), (x, -2, x, 2)):
            n = len(vt)
            vt += [f"VT {ax} 2 {az} 0 1 0 0 1", f"VT {bx} 2 {bz} 0 1 0 1 1",
                   f"VT {bx} 0 {bz} 0 1 0 1 0", f"VT {ax} 0 {az} 0 1 0 0 0"]
            idx += [n, n + 1, n + 2, n, n + 2, n + 3]
    text = (f"I\n800\nOBJ\nTEXTURE t.png\nPOINT_COUNTS {len(vt)} 0 0 {len(idx)}\n"
            + "\n".join(vt) + "\n" + "\n".join(f"IDX {i}" for i in idx)
            + f"\nTRIS 0 {len(idx)}\n")
    t = _with_triangles(text, 0, "0", "1", "0")
    ft = PT.flat_trees(str(_write(tmp_path / "bushes.obj", t)))
    assert sorted((round(x), round(z)) for x, z, _h in ft.trees) == [(0, 0), (30, 0)]


def test_a_box_of_upright_faces_is_no_crossed_billboard(tmp_path):
    """#2300 (a wooden pole or post: four faces around its centre)."""
    t = _with_triangles(_billboards([(0, 0, 10), (0.4, 0.4, 10)], width=0.4),
                        0, "0", "4", "2")
    assert PT.flat_trees(str(_write(tmp_path / "wood_pole.obj", t))) is None


def test_a_palm_of_fronds_or_a_palm_tower_is_no_billboard(tmp_path):
    """#2300 (MisterX ``3D_Trees/Palm_Tree_2.obj``, Doha's ``PalmTower``):
    quads that do not span their tree, with a stray, stay a 3D object."""
    n = 40
    text = _billboards([(0, 0, 10)])
    vt = "".join(f"VT {x} {y} 0 0 1 0 0 0\n" for k in range(n)
                 for x, y in ((-1, k / 4), (1, k / 4), (1, k / 4 + 2), (-1, k / 4 + 2)))
    idx = [i for k in range(n) for b in (8 + 4 * k,)
           for i in (b, b + 1, b + 2, b, b + 2, b + 3)]
    t = text.replace("IDX 0\n", vt + "IDX 0\n", 1).replace(
        "POINT_COUNTS 8 ", f"POINT_COUNTS {8 + 4 * n} ")
    t = _with_triangles(t, 12, *map(str, idx))
    assert PT.flat_trees(str(_write(tmp_path / "palm_a.obj", t))) is not None
    t = _with_triangles(t, 0, "0", "4", "2")
    assert PT.flat_trees(str(_write(tmp_path / "palm_b.obj", t))) is None


# ── A PACK'S OWN .for ───────────────────────────────────────────────────

def _for(rows, spacing="5 5") -> str:
    return ("A\n800\nFOREST\nTEXTURE t.png\nSCALE_X 2048\nSCALE_Y 2048\n"
            f"SPACING {spacing}\n" + "".join(
                f"TREE 0 0 {w} {h} 0 {f} {lo} {hi} 2 1\n"
                for w, h, f, lo, hi in rows))


@pytest.mark.parametrize("rows,spacing,want", [
    ([(577, 618, 20, 7, 15), (499, 514, 20, 7, 15)], "4.5 5", ("broad", False)),
    ([(200, 618, 50, 7, 15)], "4.5 5", ("coni", False)),
    ([(200, 618, 50, 7, 15), (600, 600, 50, 7, 15)], "14 14", ("mixed", True)),
])
def test_a_local_forest_maps_by_its_trees(tmp_path, rows, spacing, want):
    p = _write(tmp_path / "forest.for", _for(rows, spacing))
    assert PT.local_forest_target(str(p)) == g8_forest(*want, None)
    assert g8_forest(*want, None).endswith("_tmp_wet.for")


@pytest.mark.parametrize("rows,want", [
    ([(600, 600, 100, 1, 3)], "shrubs_red_1"),          # shrubs, 1-3 m
    ([(450, 128, 70, 0.6, 1.5)], "shrubs_red_1"),       # unnamed, to 1.5 m
    ([(316, 231, 5, 1.0, 1.5), (400, 231, 25, 1.9, 2.5)], "shrubs_red_1"),
])
def test_low_vegetation_is_never_mapped_to_trees(tmp_path, rows, want):
    # #1920: X-Plane 12's shrb_* forests are 2-13 m trees; a pack's own
    # low vegetation takes a ground planter (test_pack_trees_planters)
    p = _write(tmp_path / "low.for", _for(rows, "3 3"))
    got = PT.local_forest_target(str(p))
    assert got == f"lib/vegetation/planters/ground/{want}.for"
    assert "lib/g8/" not in got


def test_ground_cover_keeps_its_own_file(tmp_path):
    # owner 2026-11-07: no 3D grass planter until Beta 8 (KDAL frame rate)
    grass = _write(tmp_path / "grass.for",
                   _for([(300, 60, 100, 0.1, 0.4)], "0.4 0.4"))
    assert PT.local_forest_target(str(grass)) == ""


# ── THE CHECK IN A PACK, AND THE REWRITE ────────────────────────────────

DUMP = ("PROPERTY sim/west -113\nPROPERTY sim/south 43\n"
        "PROPERTY sim/east -112\nPROPERTY sim/north 44\n"
        "OBJECT_DEF objects/hangar.obj\n"
        "OBJECT_DEF Veg/Pack_Veg_Fir_01.obj\n"
        "POLYGON_DEF vegetation/local.for\n"
        "OBJECT 0 -112.5 43.5 0.0\n"
        "OBJECT 1 -112.5 43.5 90.0\n"
        "BEGIN_POLYGON 0 255 2\n"
        "BEGIN_WINDING\nPOLYGON_POINT -112.4 43.4\nEND_WINDING\n"
        "END_POLYGON\n")


def _install(tmp_path: Path):
    xp = tmp_path / "X-Plane 12"
    ds = xp / "Resources" / "default scenery"
    index = {}
    for fam in FAMILIES.values():
        for vpath, _h in fam:
            index[vpath] = str(_write(ds / "1200 forests" / vpath, SOLID))
    index["lib/g8/broad_tmp_wet.for"] = str(_write(ds / "g8" / "b.for", SOLID))
    pack = xp / "Custom Scenery" / "Pack"
    _write(pack / "objects" / "hangar.obj",
           _billboards([(0, 0, 10)], tex="hangar.dds"))
    _write(pack / "Veg" / "Pack_Veg_Fir_01.obj",
           _billboards([(0, 0, 6), (0, 20, 25)]))
    _write(pack / "vegetation" / "local.for",
           _for([(577, 618, 20, 7, 15)]))
    return pack, index, str(ds)


def test_the_check_offers_tree_objects_and_the_local_forest(tmp_path):
    pack, index, ds = _install(tmp_path)
    got = PF.old_forests(str(pack), DUMP.splitlines(True), index, ds)
    assert got == (
        PF.OldForest(0, "vegetation/local.for", 1, "lib/g8/broad_tmp_wet.for",
                     True),
        PF.OldForest(1, "Veg/Pack_Veg_Fir_01.obj", 1, FIR, True, "object"),
    ), "a hangar with no tree word is not a tree"


def test_an_install_without_the_3d_trees_offers_nothing(tmp_path):
    pack, _index, ds = _install(tmp_path)
    got = PF.old_forests(str(pack), DUMP.splitlines(True), {}, ds)
    assert got and not PF.renames_of(got)


def test_the_rewrite_turns_each_placement_into_point_forests(tmp_path):
    pack, index, ds = _install(tmp_path)
    renames = PF.renames_of(PF.old_forests(str(pack), DUMP.splitlines(True),
                                           index, ds))
    # the placement write split the tree object into a body: same tree
    edited = DUMP.replace("OBJECT_DEF Veg/Pack_Veg_Fir_01.obj\n",
                          "OBJECT_DEF Veg/Pack_Veg_Fir_01__b0_1a2b3c4d.obj\n")
    out, n = PF.apply_upgrade(edited, DUMP, renames, str(pack))
    assert n == 2
    assert "Pack_Veg_Fir_01" not in out, "the object and its body are gone"
    assert "OBJECT 0 -112.5 43.5 0.0" in out, "the hangar stays"
    assert "POLYGON_DEF lib/g8/broad_tmp_wet.for\n" in out
    defs = [r.split()[1] for r in out.splitlines() if r.startswith("POLYGON_DEF")]
    assert defs[1:] == ["lib/vegetation/trees/coniferous/fir_small.for",
                        "lib/vegetation/trees/coniferous/fir_tall.for"]
    rows = out.splitlines()
    k = rows.index("BEGIN_POLYGON 1 767 2")
    lon, lat = map(float, rows[k + 2].split()[1:])
    assert (lon, lat) == pytest.approx((-112.5, 43.5))
    k = rows.index("BEGIN_POLYGON 2 767 2")
    lon, lat = map(float, rows[k + 2].split()[1:])
    # heading 90: authored +z (south) turns to the west, 20 m
    assert lat == pytest.approx(43.5, abs=1e-7)
    assert (lon + 112.5) * 111195 * 0.7254 == pytest.approx(-20, abs=0.2)


def test_trees_off_the_tile_are_not_placed(tmp_path):
    pack, index, ds = _install(tmp_path)
    dump = DUMP.replace("OBJECT 1 -112.5 43.5 90.0", "OBJECT 1 -112.0 43.5 270.0")
    renames = {"Veg/Pack_Veg_Fir_01.obj": FIR}
    out, _n = PF.apply_upgrade(dump, dump, renames, str(pack))
    pts = [r for r in out.splitlines() if r.startswith("POLYGON_POINT")]
    assert all(float(r.split()[1]) <= -112.0 for r in pts)


def test_no_upgrade_is_the_text_unchanged(tmp_path):
    pack, _index, _ds = _install(tmp_path)
    assert PF.apply_upgrade(DUMP, DUMP, {}, str(pack)) == (DUMP, 0)


def test_the_new_forest_defs_go_ahead_of_the_network(tmp_path):
    """#2291 (CYYZ): a dump declaring a road network gets its new tree
    POLYGON_DEFs after its last POLYGON_DEF, where DSFTool lists them --
    never after the NETWORK_DEF, which the round trip refused."""
    pack, index, ds = _install(tmp_path)
    dump = DUMP.replace("POLYGON_DEF vegetation/local.for\n",
                        "POLYGON_DEF vegetation/local.for\n"
                        "NETWORK_DEF lib/g10/roads.net\n")
    renames = {"Veg/Pack_Veg_Fir_01.obj": FIR}
    out, _n = PF.apply_upgrade(dump, dump, renames, str(pack))
    rows = out.splitlines()
    defs = [r.split()[0] for r in rows if r.split()[0].endswith("_DEF")]
    assert defs[-1] == "NETWORK_DEF" and defs.count("POLYGON_DEF") == 3
    first_poly = next(k for k, r in enumerate(rows) if r.startswith("BEGIN_POLYGON"))
    assert rows.index("NETWORK_DEF lib/g10/roads.net") < first_poly
