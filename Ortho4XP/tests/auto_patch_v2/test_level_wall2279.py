"""#2279 THE RETAINING WALL BETWEEN A UNIT'S TWO FLOORS (owner
2026-11-29T15:48Z): the airside floor runs straight up to the wall the pack
draws, everything past it is one flat level at the storey's rise, its pads
landings of the unit's block, and nothing is cut under it unless an object
reaches below it.  Synthetic; no airport."""
from __future__ import annotations

import types

import pytest
from auto_patch_v2.airport import level_wall as lw
from auto_patch_v2.airport.unit_storey import Storey
from auto_patch_v2.airport.wall_class import WallComponent
from auto_patch_v2.classify import storey_edge as se
from auto_patch_v2.classify.rules import load_rules
from auto_patch_v2.law import Law
from auto_patch_v2.model.registries import LANDSIDE_KERB
from auto_patch_v2.planar import upper_level as ul
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

LAW = Law.for_airport("SYNT")
CFG = load_rules().service


def XY(lon, lat):
    return (lon, lat)


def _part(x0, y0, x1, y1, base_y, feet=False):
    ring = ((y0, x0), (y0, x1), (y1, x1), (y1, x0))      # (lat, lon) = (y, x)
    return types.SimpleNamespace(lon=0.5 * (x0 + x1), lat=0.5 * (y0 + y1), base_y=base_y,
                                 rings=(ring,), feet=((y0, x0, base_y),) if feet else (),
                                 line=False, scatter=False, height_m=4.0)


def _unit(extra=(), upper=((0.0, 30.0, 300.0, 80.0),)):
    """A terminal on the apron (y < 0): columns of the airside floor to
    y 24, upper parts +4.1 from y 30, a kerb slab to y 110."""
    parts = [_part(100.0, 2.0, 140.0, 24.0, 0.0, feet=True),
             *[_part(*b, 4.1) for b in upper], _part(250.0, 80.0, 300.0, 110.0, 2.0), *extra]
    m = types.SimpleNamespace(id="dsf:obj1", parts=parts)
    unit = types.SimpleNamespace(members=[m])
    ap = types.SimpleNamespace(partition=types.SimpleNamespace(units=[unit]),
                               frame=types.SimpleNamespace(entry=lambda: XY),
                               dem=types.SimpleNamespace(z=lambda x, y: 46.0 + 4.6 * (y > 0)))
    up = tuple(p for p in parts if p.base_y >= 3.0)
    st = Storey(0, 0.0, up, unary_union([box(*b) for b in upper]))
    return ap, m, st


def _walls(monkeypatch, member, *boxes, height=4.8, base=0.0):
    import auto_patch_v2.airport.wall_class as wc
    got = [WallComponent((box(*b),), height, "w.obj", k, top_y=base + height, member=member)
           for k, b in enumerate(boxes)]
    monkeypatch.setattr(wc, "wall_class_components", lambda a, c: got)


ENDS = ((0.0, 25.0, 28.0, 25.7), (270.0, 25.1, 300.0, 25.8))


def test_two_pieces_on_one_straight_line_are_one_wall(monkeypatch):
    ap, m, st = _unit()
    _walls(monkeypatch, m, *ENDS, (75.0, 25.5, 83.0, 33.0))          # a niche's box
    w = lw.level_wall(st, ap, LAW, CFG)
    assert w is not None and w.n[1] == pytest.approx(1.0, abs=1e-3)
    floor = w.floor_side(box(0.0, 0.0, 300.0, 80.0))
    assert floor.area == pytest.approx(300.0 * 25.05, rel=0.01)      # the wall's airside face
    # the level is everything of the unit past it, the kerb slab too
    assert w.level.covers(Point(280.0, 100.0)) and not w.level.covers(Point(150.0, 20.0))


def test_a_wall_that_divides_nothing_is_none(monkeypatch):
    ap, m, st = _unit()
    _walls(monkeypatch, m, ENDS[0])                                   # spans a tenth of it
    assert lw.level_wall(st, ap, LAW, CFG) is None
    _walls(monkeypatch, m, *ENDS, height=2.5)                         # no storey tall
    assert lw.level_wall(st, ap, LAW, CFG) is None
    _walls(monkeypatch, m, *ENDS, base=4.1)                           # on the upper floor
    assert lw.level_wall(st, ap, LAW, CFG) is None
    _walls(monkeypatch, types.SimpleNamespace(), *ENDS)               # another unit's
    assert lw.level_wall(st, ap, LAW, CFG) is None
    # the airside floor stands on both sides of it
    ap, m, st = _unit(extra=(_part(100.0, 40.0, 160.0, 70.0, 0.0, feet=True),))
    _walls(monkeypatch, m, *ENDS)
    assert lw.level_wall(st, ap, LAW, CFG) is None


def _lot(monkeypatch, walls):
    ap, m, st = _unit()
    _walls(monkeypatch, m, *walls)
    final = [["apron", "apron0", box(-50.0, -100.0, 350.0, 0.0), None, {}, "apron"],
             ["parking_lot", "lot0", box(0.0, 0.0, 300.0, 200.0), None, {}, "parking_lot"]]
    band = se.storey_band(ap, LAW, [], final, CFG)
    # §27's verdict, as ``airside_edge._landside_of_storey`` records it
    final[1][4].update({se.STOREY_LANDSIDE_KEY: 1.0, se.STOREY_Y_KEY: 4.1})
    monkeypatch.setattr(se, "_storeys_met", lambda f, run, b, w: list(b.storeys))
    return ap, final, band, {1: LineString([(0.0, 0.0), (300.0, 0.0)])}


def test_the_airside_floor_runs_to_the_wall_and_the_lot_is_cut_at_the_level(monkeypatch):
    ap, final, band, cuts = _lot(monkeypatch, ENDS)
    assert se.knife_storeys(final, cuts, LAW, 1.0, band) == 1
    lots = [f for f in final if f[0] == "parking_lot"]
    level = [f for f in lots if f[2].distance(Point(150.0, 60.0)) == 0.0]
    far = [f for f in lots if f[2].distance(Point(150.0, 190.0)) == 0.0]
    assert len(level) == len(far) == 1 and level[0] is not far[0]
    assert level[0][4][se.STOREY_BASE_KEY] == pytest.approx(4.1)
    wall = box(100.0, 2.0, 140.0, 25.7)                 # the floor, up to the wall and it
    assert not any(f[2].intersects(wall) for f in lots)
    cell = types.SimpleNamespace(evidence=level[0][4])
    past = ul.past_wall([cell])
    assert past.levels[0][1:] == (4.1, (0,)) and not past.floor.covers(Point(150.0, 60.0))
    assert ul.past_wall([types.SimpleNamespace(evidence={})]) is None


def test_no_wall_keeps_the_storey_edge(monkeypatch):
    _ap, final, band, cuts = _lot(monkeypatch, ())
    se.knife_storeys(final, cuts, LAW, 1.0, band)
    assert se.STOREY_LEVEL_KEY not in final[1][4]


def test_a_deck_on_the_level_is_cut_only_where_an_object_reaches_below_it(monkeypatch):
    ap, _m, _st = _unit()
    cell = types.SimpleNamespace(evidence={
        se.STOREY_LEVEL_KEY: (tuple(box(0, 30, 300, 80).exterior.coords),),
        se.STOREY_BASE_KEY: 4.1, se.STOREY_UNIT_KEY: (0,)})
    up = ul.upper_levels([cell], ap, LAW)
    deck = box(50.0, 20.0, 250.0, 80.0)
    assert ul.on_upper_level(up, "dsf:obj1", deck, 4.1)
    assert not ul.on_upper_level(up, "dsf:obj1", deck, -1.0)         # its road runs under it
    assert not ul.on_upper_level(up, "dsf:obj9", deck, 4.1)          # another unit's
    assert not ul.on_upper_level(up, "dsf:obj1", box(0, -50, 9, -20), 4.1)
    assert ul.upper_levels([], ap, LAW) == []


def test_a_pad_past_the_wall_is_the_level_whole():
    floor, level = box(0.0, 0.0, 300.0, 25.0), box(0.0, 25.0, 300.0, 80.0)
    past = ul._PastWall(floor, ((level, 4.1, (0,)),))
    ap, _m, _st = _unit()
    pads = {"a": box(90.0, 2.0, 200.0, 60.0), "b": box(10.0, 30.0, 60.0, 60.0),
            "c": box(0.0, 300.0, 40.0, 340.0)}
    reg = types.SimpleNamespace(held={"a": {}})
    got = ul.past_the_wall(pads, {}, past, ap, LAW, 0.5, reg, lambda P: box(-50, -90, 350, 0))
    assert set(got) == {"b"}                   # a keeps its floor, c is not on the level
    _U, _S, rec = got["b"]
    assert rec["block"] == "a" and rec["y"] == 4.1
    assert ul.past_the_wall(pads, {"b": []}, past, ap, LAW, 0.5, reg,
                            lambda P: box(-50, -90, 350, 0)) == {}


def test_plan_up_runs_to_the_wall():
    from auto_patch_v2.planar.low_level import plan_up
    P, floor = box(0.0, 0.0, 100.0, 60.0), box(0.0, 0.0, 100.0, 25.0)
    level = box(0.0, 25.0, 100.0, 60.0)
    H, U, _S, rec = plan_up(P, box(0, -50, 100, 25), level, 4.1, LAW, 0.5, floor=floor)
    assert rec["y"] == 4.1 and U.bounds[1] == pytest.approx(26.0)
    assert H.bounds[3] == pytest.approx(25.0)


def test_every_groundside_vertex_on_the_level_is_the_levels(monkeypatch):
    import auto_patch_v2.model.platform as mp
    from auto_patch_v2.constraints import kerb_frontage as kf
    monkeypatch.setattr(mp, "stage_air_vertices", lambda pm, law: set())
    xy = {1: (0.0, 40.0), 2: (0.0, 82.0), 3: (0.0, 120.0)}
    face = types.SimpleNamespace(id=0, ref="lot0", role="parking_lot", ring=(1, 2, 3), holes=())
    rec = {"lot": "lot0", "y": 4.1, "plan": box(-50, 0, 50, 25), "air_z": 46.0,
           "level": box(-50, 25, 50, 80)}
    pm = types.SimpleNamespace(
        faces={0: face}, ring_vertices=lambda ring: ring,
        vertices={v: types.SimpleNamespace(xy=p, dem_z=46.5 if v == 1 else 49.0)
                  for v, p in xy.items()},
        registries=types.SimpleNamespace(held={"b": {LANDSIDE_KERB: (rec,)}}, landings={}))
    kerb, _wall = kf.kerb_vertices(pm, LAW)
    # 1: on the level, whatever its own ground; 2: the kerb within 3 m; 3: the lot's own
    assert set(kerb) == {1, 2}


def test_a_pad_split_at_the_wall_hangs_its_level_on_the_units_main_block():
    """RULINGS 2026-12-01i (3), #2356 L0 at PHLI: a held pad with a pad's
    worth on the floor AND a piece past the wall is split at the wall, and
    its piece is the unit's ONE level -- a landing of the unit's main block,
    never of its own smaller block (whose datum tilted the piece 4 m)."""
    from auto_patch_v2.planar import low_level as ll
    from auto_patch_v2.planar.overlay import Region
    from shapely.strtree import STRtree
    floor, level = box(0.0, 0.0, 300.0, 25.0), box(0.0, 25.0, 300.0, 80.0)
    past = ul._PastWall(floor, ((level, 4.1, (0,)),))
    ap, _m, _st = _unit()
    pads = {"a": box(90.0, 2.0, 200.0, 60.0), "d": box(210.0, 2.0, 260.0, 60.0)}

    def reg_of(ref, g):
        return Region("building", ref, g, None, None, "groundside", "cell")
    out = [reg_of(k, g) for k, g in pads.items()]
    groups = {k: [r] for k, r in zip(pads, out, strict=True)}
    air = [box(-50.0, -90.0, 350.0, 0.0)]
    reg = types.SimpleNamespace(held={"a": {}, "d": {}}, landings={})
    ll._upper_split(groups, {}, out, STRtree(air), air, [], LAW, 0.5, reg, ap, past)
    assert reg.landings["a/p1"]["block"] == "a"
    rec = reg.landings["d/p1"]
    assert rec["block"] == "a" and rec["split_at_wall"] == "d" and rec["y"] == 4.1
    assert ul.unit_blocks(pads, past, ap, LAW, reg) == [(-pads["a"].area, "a", 0),
                                                       (-pads["d"].area, "d", None)]
    assert ul.level_block([], [(0,)]) is None


@pytest.mark.parametrize("key", ["past_wall", "split_at_wall"])
def test_a_level_past_the_wall_is_spanned_by_its_landing_rows_only(key):
    """RULINGS 2026-12-01i Q3 / SPEC-L0c G3: the storey's plane never tilts;
    a pad row across the riser at the wall is withdrawn, the landing row and
    the rows inside the level are kept."""
    from auto_patch_v2.constraints import riser
    from auto_patch_v2.model.constraints import Diff, Linear, Source

    def face(i, ref, role, ring):
        return types.SimpleNamespace(id=i, ref=ref, role=role, ring=ring, holes=())
    faces = {0: face(0, "d", "building", (1, 2)), 1: face(1, "d/p1#strip", "building", (2, 3)),
             2: face(2, "d/p1", "building", (3, 4))}
    src = Source("pad_slope", "r")
    land = Source("landing_rows", "r", ("landing:d/p1", "d/p1", "platform:a"))
    rows = [Diff(2, 3, 0.01, 1.0, src), Diff(3, 4, 0.01, 1.0, src),
            Linear(((3, 1.0), (1, -1.0)), 4.1, 4.1, land)]
    rec = {"block": "a", "kind": "upper_level", "y": 4.1, key: "d"}
    pm = types.SimpleNamespace(faces=faces, ring_vertices=lambda ring: ring,
                               registries=types.SimpleNamespace(landings={"d/p1": rec}))
    assert riser.riser_exempt(list(rows), pm, {}) == rows[1:]


def _split_levels(pads, held):
    from auto_patch_v2.planar import low_level as ll
    from auto_patch_v2.planar.overlay import Region
    from shapely.strtree import STRtree
    floor, level = box(0.0, 0.0, 300.0, 25.0), box(0.0, 25.0, 300.0, 80.0)
    past = ul._PastWall(floor, ((level, 4.1, (0,)),))
    ap, _m, _st = _unit()
    out = [Region("building", k, g, None, None, "groundside", "cell") for k, g in pads.items()]
    groups = {r.ref: [r] for r in out if r.ref in held}
    air = [box(-50.0, -90.0, 350.0, 0.0)]
    reg = types.SimpleNamespace(held={k: {} for k in held}, landings={})
    done: dict = {}
    ll._upper_split(groups, done, out, STRtree(air), air, [], LAW, 0.5, reg, ap, past)
    level = unary_union([r.polygon for rs in done.values() for r in rs
                         if r.ref.endswith("/p1")])
    return reg.landings, level


def test_a_units_level_does_not_depend_on_how_its_plan_is_cut_into_pads():
    """SPEC-L0c G2 (#2356 L0): one unit cut into pads two ways -- a pad
    straddling the wall, or the same ground as a floor pad and a pad wholly
    past the wall -- stands on ONE level, of the same block, the riser on the
    same line."""
    a = box(90.0, 2.0, 200.0, 60.0)
    one, lv1 = _split_levels({"a": a, "d": box(210.0, 2.0, 260.0, 60.0)}, ("a", "d"))
    two, lv2 = _split_levels({"a": a, "d1": box(210.0, 2.0, 260.0, 25.0),
                              "d2": box(210.0, 25.0, 260.0, 60.0)}, ("a", "d1"))
    for got in (one, two):
        assert {r["block"] for r in got.values()} == {"a"}
        assert {r["y"] for r in got.values()} == {4.1}
    assert lv1.bounds[1] == pytest.approx(lv2.bounds[1], abs=0.01)
    assert lv1.area == pytest.approx(lv2.area, rel=0.01)
