"""A PAD SLICED AT ITS GROUP'S FLAT UNDERSIDE LEVELS (``airport/
underside_levels``, ``planar/underside_slices``; owner RULINGS 2026-12-03e,
2026-12-04a (2)/(3), 2026-12-04f; spec one-seat-mechanism-20261204 B2)."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from auto_patch_v2.airport import underside_levels as ul
from auto_patch_v2.geom.underside_map import Layers
from auto_patch_v2.law import Law
from auto_patch_v2.model import slice_levels as sl
from auto_patch_v2.model.planar import level_pad_ref
from auto_patch_v2.model.registries import Registries
from auto_patch_v2.planar import underside_slices as us
from auto_patch_v2.planar.overlay import Region
from shapely.geometry import box

G = 0.5


def _cells(x0, x1, y0, y1, h, floored=True, step=1.0):
    xs, ys = np.meshgrid(np.arange(x0 + step / 2, x1, step), np.arange(y0 + step / 2, y1, step))
    e, n = xs.ravel(), ys.ravel()
    return e, n, np.full(len(e), float(h)), np.full(len(e), floored), np.full(len(e), step * step)


def _contacts(*parts, foot=None):
    e, n, h, f, a = (np.concatenate(z) for z in zip(*parts, strict=True))
    fe, fn, _h, _f, fa = foot if foot is not None else (e, n, h, f, a)
    return ul.Contacts(e, n, h, f, a, fe, fn, fa)


def test_levels_read_floors_and_join_small_ones():
    c = _contacts(_cells(0, 20, 0, 20, 0.0), _cells(20, 30, 0, 20, -2.0),
                  _cells(30, 35, 0, 5, 1.5))
    lv = ul.read_levels(c.h, c.floored, c.area)
    assert [x.y for x in lv] == [0.0, -2.0]               # the 25 m2 floor joins no level
    assert [x.area_m2 for x in lv] == [400.0, 200.0]
    lab = ul.level_labels(c.h, lv)
    assert set(lab[c.h == 1.5]) == {-1} and set(lab[c.h == -2.0]) == {1}


def test_walls_alone_make_no_level():
    """12-04a (2)/(3): a U-shaped basement (walls, no floor) is no level."""
    c = _contacts(_cells(0, 30, 0, 1, -3.0, floored=False), _cells(0, 1, 0, 30, -3.0, False))
    assert ul.read_levels(c.h, c.floored, c.area) == []


def test_steps_past_half_a_metre_part_levels():
    """12-03e: a footed-floor step over floor_split_m (0.5 m) is a new level."""
    c = _contacts(_cells(0, 20, 0, 10, 0.0), _cells(0, 20, 10, 20, 0.75))
    assert [x.y for x in ul.read_levels(c.h, c.floored, c.area)] == [0.0, 0.75]
    c = _contacts(_cells(0, 20, 0, 10, 0.0), _cells(0, 20, 10, 20, 0.25))
    assert len(ul.read_levels(c.h, c.floored, c.area)) == 1


def _two_levels():
    P = box(0, 0, 40, 20)
    c = _contacts(_cells(0, 20, 0, 20, 0.0), _cells(20, 40, 0, 20, -2.0))
    lv = ul.read_levels(c.h, c.floored, c.area)
    return P, c, lv


def test_two_levels_two_slices_and_a_riser_inside():
    P, c, lv = _two_levels()
    at = np.ones(len(c.e), dtype=bool)
    base, slices, strips, _out = us._slice_one(P, c, at, lv, G, None)
    assert len(slices) == 1 and len(strips) == 1
    (q, S), (_q, R) = slices[0], strips[0]
    assert {base, q} == {0, 1}
    # the riser: one lattice cell wide (12-04f (3): up to 0.5 m), on the
    # lower slice's side of the line the floor changes level at (x = 20)
    assert abs(R.area - G * 20.0) < 1e-6
    assert R.bounds[0] >= 20.0 - 1e-9 and R.bounds[2] <= 20.0 + G + 1e-9
    # the two slices never share a vertex: the riser stands between them
    rest = P.difference(S).difference(R)
    assert rest.distance(S) >= G - 1e-9
    assert abs(rest.area + S.area + R.area - P.area) < 1e-6


def test_one_level_stays_whole():
    P = box(0, 0, 40, 20)
    c = _contacts(_cells(0, 40, 0, 20, 0.0))
    lv = ul.read_levels(c.h, c.floored, c.area)
    assert us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None) is None


def test_the_rim_keeps_the_pad_level_and_every_step_is_inside_an_object():
    """12-04f (3): ground no object covers keeps the pad's level, so every
    step is at an object's edge -- inside the lower object, or inside the
    higher one when the lower side is that open ground."""
    P = box(0, 0, 50, 20)
    # the pad's level is the higher one (most of the footprint): the step
    # stands inside the lower object
    c = _contacts(_cells(0, 24, 0, 20, 0.0), _cells(30, 50, 0, 20, -2.0))
    lv = ul.read_levels(c.h, c.floored, c.area)
    base, slices, strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None)
    (q, S), (_r, R) = slices[0], strips[0]
    assert lv[base].y == 0.0 and lv[q].y == -2.0
    assert S.bounds[0] >= 30.0 - 1e-9 and R.bounds[0] >= 30.0 - 1e-9 and R.bounds[2] <= 30.5 + 1e-9
    # the pad's level is the lower one: the open gap takes it, and the step
    # moves into the higher object's edge
    c = _contacts(_cells(0, 16, 0, 20, 0.0), _cells(30, 50, 0, 20, -2.0))
    lv = ul.read_levels(c.h, c.floored, c.area)
    base, slices, strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None)
    (q, S), (_r, R) = slices[0], strips[0]
    assert lv[base].y == -2.0 and lv[q].y == 0.0
    assert S.bounds[2] <= 16.0 + 1e-9 and R.bounds[0] >= 15.5 - 1e-9 and R.bounds[2] <= 16.0 + 1e-9
    assert _out == 0.0


def test_a_lower_level_stays_inside_its_object():
    """12-04f (3): the pad's rim beyond a LOWER object keeps the pad's own
    level; the lower slice stays inside the lower object's footprint."""
    P = box(0, 0, 60, 20)
    c = _contacts(_cells(0, 40, 0, 20, 0.0), _cells(40, 50, 0, 20, -2.0))
    lv = ul.read_levels(c.h, c.floored, c.area)
    base, slices, strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None)
    (q, S), (_r, R) = slices[0], strips[0]
    assert lv[base].y == 0.0 and lv[q].y == -2.0
    assert S.bounds[0] >= 40.0 - 1e-9 and S.bounds[2] <= 50.0 + 1e-9   # inside the object
    assert R.bounds[0] >= 40.0 - 1e-9 and R.bounds[2] <= 50.0 + 1e-9   # so is each riser


def test_stacked_floors_the_ground_meets_the_lowest():
    """Two units' floors over the same plan (an upper deck's underside resting
    on a lower unit): the ground meets the lowest, whichever map came first."""
    P = box(0, 0, 40, 20)
    for order in (1, -1):
        parts = [_cells(0, 40, 0, 20, -3.0), _cells(0, 40, 0, 20, 0.0)][::order]
        c = _contacts(*parts)
        lv = ul.read_levels(c.h, c.floored, c.area)
        assert len(lv) == 2
        assert us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None) is None
        # the upper floor reaches past the lower one: that ground is its slice
        c = _contacts(*parts, _cells(40, 60, 0, 20, 0.0))
        P2 = box(0, 0, 60, 20)
        base, slices, _strips, _out = us._slice_one(P2, c, np.ones(len(c.e), bool), lv, G, None)
        (q, S), = slices
        assert lv[base].y == -3.0 and lv[q].y == 0.0 and S.bounds[0] >= 40.0 - 1e-9


def test_the_airside_band_keeps_one_level():
    """No riser reaches an airside ring: within pad_frontage_m of the
    airside the pad is the band's level, and that slice keeps the ref."""
    P = box(0, 0, 40, 20)
    c = _contacts(_cells(0, 30, 0, 20, -2.0), _cells(30, 40, 0, 20, 0.0))
    lv = ul.read_levels(c.h, c.floored, c.area)
    band = box(37, 0, 40, 20)
    base, slices, strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, band)
    assert lv[base].y == 0.0
    assert all(g.distance(box(40, 0, 41, 20)) >= 3.0 - 1e-9 for _q, g in slices + strips)


def _airport(c_parts, unit="c1"):
    """One group (gid 7) of one cluster whose underside map carries the cells."""
    e, n, h, f, _a = (np.concatenate(z) for z in zip(*c_parts, strict=True))
    i, j = (n - 0.5).astype(int), (e - 0.5).astype(int)
    shape = (int(i.max()) + 1, int(j.max()) + 1)
    nan = np.full(shape, np.nan)
    tread, foot, top = nan.copy(), nan.copy(), nan.copy()
    tread[i[f], j[f]] = h[f]
    foot[i, j] = h
    top[i, j] = h + 5.0
    lay = Layers(0.0, 0.0, 1.0, top, nan, nan, foot, tread)
    m = SimpleNamespace(unit=unit, layers=lay, plan=np.isfinite(foot))
    view = SimpleNamespace(group_of=lambda: {1: 7})
    return SimpleNamespace(partition=SimpleNamespace(footprint=view),
                           clusters=[SimpleNamespace(id=unit, pids=(1,))],
                           undersides={("r1",): m})


def _region(ref, poly, side="groundside", role="building"):
    return Region(role, ref, poly, None, None, side, "cell")


def test_slice_pads_registers_each_slice_for_the_seat():
    law = Law.for_airport("CYXY")
    ap = _airport([_cells(0, 25, 0, 20, 0.0), _cells(25, 40, 0, 20, -2.0)])
    reg, counts = Registries(), {}
    pads = [_region("building9", box(0, 0, 40, 20))]
    out = us.slice_pads(pads, [], ap, law, G, reg, counts)
    refs = sorted({r.ref for r in out})
    assert refs == ["building9", "building9/p1", "building9/p1#strip"]
    assert reg.underside_levels == {"building9": 0.0, "building9/p1": -2.0}
    rec = reg.landings["building9/p1"]
    assert rec["kind"] == sl.UNDERSIDE_KIND and rec["block"] == "building9"
    assert rec["y"] == -2.0 and rec["y_feet"] == -2.0 and rec["gid"] == 7
    assert abs(sum(r.polygon.area for r in out) - 800.0) < 1e-6
    assert counts["underside_slices"] == 1
    assert counts["underside_riser_outside_m2"] == 0.0      # 12-04f: the step is inside
    assert sl.levels_of(SimpleNamespace(registries=reg)) == reg.underside_levels


def test_a_u_basement_keeps_one_pad():
    law = Law.for_airport("CYXY")
    walls = [_cells(0, 30, 0, 1, -3.0, False), _cells(0, 1, 0, 30, -3.0, False),
             _cells(29, 30, 0, 30, -3.0, False)]
    ap = _airport(walls)
    reg = Registries()
    pads = [_region("building3", box(0, 0, 30, 30))]
    assert us.slice_pads(pads, [], ap, law, G, reg, {}) == pads
    assert reg.underside_levels == {} and reg.landings == {}


def test_the_next_plane_of_a_level_pad_is_its_units():
    assert us._next_plane("building1", ["building1/p1", "building1/p1#strip", "x/p4"]) == 2
    assert level_pad_ref("building1/p1#strip") is None and level_pad_ref("b#2") == "b"


def test_the_seat_reads_each_slice_at_the_level_the_slicer_read():
    """12-04f: a sliced pad's level is the slicer's, whatever its cells'
    plurality floor or its block's level say (``constraints/group_pads``)."""
    from auto_patch_v2.constraints import group_pads as gp
    hs = np.array([0.0] * 60 + [0.4] * 80)
    assert gp._level(hs)[0] == 0.4                          # today: the plurality floor
    assert gp._level(hs, -0.02) == (-0.02, 60)              # sliced: the slicer's level
    assert gp._registered({}, {"block": "a", "y": 1.0}, 7.0) == 8.0


def test_no_other_piece_of_the_pad_touches_a_slice():
    """A shared vertex is a riser vertex (the seat leaves both faces
    unpinned): the strip takes the part cells a slanted outline cuts."""
    from shapely.geometry import Polygon
    P = Polygon([(0, 0), (40, 0), (40, 20.3), (0, 19.1)])
    c = _contacts(_cells(0, 20, 0, 20, 0.0), _cells(20, 40, 0, 20, -2.0))
    lv = ul.read_levels(c.h, c.floored, c.area)
    base, slices, strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None)
    (q, S), = slices
    R = strips[0][1]
    # the pad's own piece as slice_pads cuts it: clear of the slice's grown outline
    rest = P.difference(S.buffer(G, join_style=2)).difference(R)
    assert abs(rest.area + S.area + R.area - P.area) < 1e-6
    assert rest.distance(S) >= G - 1e-6


def test_no_row_spans_two_slices_and_a_slice_of_a_lower_level_keeps_its_riser():
    """12-04f: the step between two slices (or a slice of a lower level and
    the lower level's block) is the object's, never a pavement row."""
    from auto_patch_v2.constraints import riser
    from auto_patch_v2.model.constraints import Diff, Source

    def face(i, ref, ring):
        return SimpleNamespace(id=i, ref=ref, role="building", ring=ring, holes=())
    faces = {0: face(0, "c", (1, 2)), 1: face(1, "c/p1", (3, 4)), 2: face(2, "c/p1#strip", (2, 3)),
             3: face(3, "d", (10, 11)), 4: face(4, "d/p1", (12, 13)),
             5: face(5, "c/p2", (5, 6)), 6: face(6, "c/p1#strip", (2, 5))}
    reg = SimpleNamespace(landings={
        "c/p1": {"block": "c", "kind": "low_level", "y_lo": -5.0},
        "c/p2": {"block": "c/p1", "kind": sl.UNDERSIDE_KIND, "y": 2.0},
        "d/p1": {"block": "d", "kind": sl.UNDERSIDE_KIND, "y": -2.0}},
        underside_levels={"c/p1": -3.0, "c/p2": -1.0, "d": 0.0, "d/p1": -2.0})
    pm = SimpleNamespace(faces=faces, registries=reg, ring_vertices=lambda ring: ring)
    src = Source("g", "r")
    rows = [Diff(11, 12, 0.05, 0.5, src),           # slice to slice: withdrawn
            Diff(2, 5, 0.05, 0.5, src),             # the block to its lower level's slice
            Diff(12, 13, 0.05, 0.5, src),           # inside one slice: kept
            Diff(10, 11, 0.05, 0.5, src)]           # kept
    counts: dict = {}
    assert riser.riser_exempt(rows, pm, counts) == rows[2:]
    assert counts["riser_rows_withdrawn"] == 2


def test_a_floor_reaches_behind_m_and_a_wall_anchors_nothing():
    """A slice is where its floor is: a pad cell farther than the map's own
    BEHIND_M from every floor keeps the pad's level, and a wall's foot at a
    level's height (no floor) anchors no slice (12-04a (3))."""
    P = box(0, 0, 80, 20)
    c = _contacts(_cells(0, 30, 0, 20, 0.0), _cells(60, 70, 0, 20, -2.0),
                  _cells(30, 60, 0, 1, -2.0, floored=False))      # a wall's foot at -2
    lv = ul.read_levels(c.h, c.floored, c.area)
    base, slices, _strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None)
    (q, S), = slices
    assert lv[base].y == 0.0 and lv[q].y == -2.0
    reach = us.BEHIND_M
    assert S.bounds[0] >= 60.0 - reach - 1e-9 and S.bounds[2] <= 70.0 + reach + 1e-9


def test_two_slices_never_touch_at_the_outline():
    """Two slices side by side under a slanted outline: the lower gives up
    what lies within a cell of the higher (its partial cells too)."""
    from shapely.geometry import Polygon
    P = Polygon([(0, 0), (60, 0), (60, 20.3), (0, 19.1)])
    c = _contacts(_cells(0, 30, 0, 20, 0.0), _cells(30, 45, 0, 20, -2.0),
                  _cells(45, 60, 0, 20, 1.5))
    lv = ul.read_levels(c.h, c.floored, c.area)
    _base, slices, _strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None)
    (_q1, S1), (_q2, S2) = slices
    assert S1.distance(S2) >= G - 1e-6


def test_a_slice_never_meets_another_feature_at_the_outline():
    """12-04f (3): the step stays inside the object -- a slice keeps a belt
    of the pad's own level (two cells: its riser and one more) along every
    other pad, collar or pavement the pad meets, so no row of that feature
    reaches a slice."""
    P, c, lv = _two_levels()
    road = box(30, -5, 40, 0)                               # meets the -2 m slice's edge
    near = (__import__("shapely").strtree.STRtree([road]), [road], [-1])
    keep = us._belt(P, (), near, G)
    _base, slices, strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None, keep)
    (_q, S), = slices
    assert S.distance(road) >= 2 * G - 1e-6
    assert all(R.distance(road) >= G - 1e-6 for _q, R in strips)


def test_the_pads_own_level_is_the_one_the_pavement_meets():
    """12-04b (2): a groundside pad's own level is the at-grade one its road
    reaches; a deeper, larger basement is a slice cut down to its own y."""
    P = box(0, 0, 40, 20)
    c = _contacts(_cells(0, 30, 0, 20, -7.5), _cells(30, 40, 0, 20, 0.3))
    lv = ul.read_levels(c.h, c.floored, c.area)
    assert lv[0].y == -7.5                                   # the basement is the largest
    road = box(40, 0, 50, 20)
    near = (__import__("shapely").strtree.STRtree([road]), [road], [-1])
    base, slices, _strips, _out = us._slice_one(P, c, np.ones(len(c.e), bool), lv, G, None,
                                                None, us._paved_band(P, near, 3.0))
    assert lv[base].y == 0.3 and [lv[q].y for q, _s in slices] == [-7.5]


def test_the_outline_is_kept_vertex_for_vertex_and_a_slice_is_a_hole():
    """MEASURED CYYZ: re-cutting a held block's whole piece through the
    overlay collapsed a thin spike of its outline, where the apron was
    welded, and the apron moved 1.16 m.  A rim RIM_CELLS deep keeps the
    pad's level: the basement under the objects reaching the outline is a
    hole in its piece, and every ring of the piece is kept as it was."""
    from shapely.geometry import Polygon
    law = Law.for_airport("CYXY")
    ap = _airport([_cells(0, 25, 0, 20, 0.0), _cells(25, 40, 0, 20, -2.0)])
    ring = [(0, 0), (40, 0), (40, 20), (12.5, 20), (12.0, 31.0), (11.5, 20), (0, 20)]
    pad = _region("building9", Polygon(ring))
    out = us.slice_pads([pad], [], ap, law, G, Registries(), {})
    base = [r.polygon for r in out if r.ref == "building9"]
    S = [r.polygon for r in out if r.ref == "building9/p1"]
    assert len(base) == 1 and len(S) == 1
    assert list(base[0].exterior.coords) == list(pad.polygon.exterior.coords)
    assert len(base[0].interiors) == 1                      # the slice and its riser
    assert S[0].distance(pad.polygon.exterior) >= (us.RIM_CELLS - 1) * G - 1e-9
    assert abs(sum(r.polygon.area for r in out) - pad.polygon.area) < 1e-6


def test_a_cut_that_reaches_a_ring_is_the_overlays():
    P = box(0, 0, 40, 20)
    assert us._cut_out(P, box(50, 0, 60, 20)) is None
    assert us._cut_out(P, box(40, 0, 60, 20)) is None       # a touch reaches nothing
    (q,) = us._cut_out(P, box(30, 0, 50, 20))
    assert abs(q.area - 600.0) < 1e-9 and not q.interiors
    ring = box(10, 5, 30, 15).difference(box(15, 8, 25, 12))
    got = us._cut_out(P, ring)
    assert len(got) == 2 and abs(sum(p.area for p in got) - (800.0 - ring.area)) < 1e-9


def test_a_held_blocks_datum_column_is_never_a_slice_vertex():
    """A slice cut out of a held block is a hole in it; the hole's vertex
    is no column of the block (MEASURED KMCI/KATL: a hole vertex farther from
    the weld than the outline's became the column and moved stage 1)."""
    from auto_patch_v2.model.platform import datum_vertices
    xy = {0: (0, 0), 1: (10, 0), 2: (10, 20), 3: (0, 20),
          4: (6, 8), 5: (9, 8), 6: (9, 12), 7: (6, 12)}
    def F(ref, ring, holes=()):
        return SimpleNamespace(ref=ref, ring=ring, holes=holes, role="building")
    reg = SimpleNamespace(held={"building1"}, landings={})
    planar = SimpleNamespace(
        registries=reg, ring_vertices=lambda ring: list(ring),
        vertices={v: SimpleNamespace(xy=p) for v, p in xy.items()},
        faces={1: F("building1", (0, 1, 2, 3), ((4, 5, 6, 7),)),
               2: F("building1/p1", (4, 5, 6, 7))})
    law = Law.for_airport("CYXY")
    assert datum_vertices(planar, law, {0, 3}) == {"building1": 5}       # unsliced reading
    reg.landings["building1/p1"] = {"kind": sl.UNDERSIDE_KIND, "block": "building1"}
    assert datum_vertices(planar, law, {0, 3}) == {"building1": 1}
