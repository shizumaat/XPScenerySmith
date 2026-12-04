"""#1884 round 2 (A): A WALLED BUILDING AUTHORED ON ITS AUTHOR'S TERRAIN
STANDS ON OURS (``airport/terrain_base``), at both sites — §16 (3)'s own
ground (``placement_file._own_ground_file``) and a footless unit's wall
base (``footprint_unit._wall_base``).

LOWS ``domiki_lows_14`` (47.74974, 13.00860): a hilltop house authored
33.6 m over its placement's zero, nothing under it, floated 33.6 m.
Synthetic and hermetic: one OBJ8 holding a walled house 60 m north of the
origin, authored 20 m up, read through the engine's own parser; the
surface is a hill under the house."""
from __future__ import annotations

import os
import types

import pytest
from auto_patch_v2.airport import anchor_rule as AR
from auto_patch_v2.airport import footprint_unit as FU
from auto_patch_v2.airport import obj8
from auto_patch_v2.airport import placement_plan as PP
from auto_patch_v2.airport import terrain_base as TB
from auto_patch_v2.model.rebake import Member, Part, RebakePlan, Unit
from test_v2objsplit import _box, _write_obj  # noqa: E402

LAT, LON = 40.0, -3.0
ARGS = dict(split_tol_m=0.3, elevated_base_m=0.5, bind_ground_m=0.5,
            coarsen_reach_m=100.0, chain_min_height_m=2.5)
NORTH = 30.0 / 111000.0           # the hill starts 30 m north of the origin


def _prism(x0, z0, w, y0, y1):
    v, t = _box(x0, z0, side=w, h=1.0)
    return [(x, y0 + y * (y1 - y0), z) for x, y, z in v], t


def _obj(tmp_path, shapes):
    verts, tris = [], []
    for v, t in shapes:
        tris += [(a + len(verts), b + len(verts), c + len(verts)) for a, b, c in t]
        verts += v
    return _write_obj(tmp_path / "house.obj", verts, [("", tris)])


def _plan(path, lift=0.0):
    g = obj8.parse_obj8(str(path))
    ml, mo = AR._m_per_deg(LAT)
    parts = []
    for ci, c in enumerate(obj8.solid_components(g)):
        v = g.vertices[sorted({int(i) for i in c.tris.reshape(-1)})]
        x0, x1 = float(v[:, 0].min()), float(v[:, 0].max())
        z0, z1 = float(v[:, 2].min()), float(v[:, 2].max())
        y0, y1 = float(v[:, 1].min()), float(v[:, 1].max())
        box = (LAT - z1 / ml, LON + x0 / mo, LAT - z0 / ml, LON + x1 / mo)
        la, lo = 0.5 * (box[0] + box[2]), 0.5 * (box[1] + box[3])
        feet = ((la, lo, y0),) if y0 <= 0.5 else ()
        parts.append(Part(pid=ci, comp=ci, lat=la, lon=lo, base_y=y0,
                          area_m2=(x1 - x0) * (z1 - z0), box=box, feet=feet,
                          height_m=y1 - y0))
    m = Member(id="dsf:obj1", resource="objects/house.obj", authored_path=str(path),
               live_path=str(path), heading_deg=0.0, parts=tuple(parts))
    return RebakePlan(icao="TEST", pack_name="pack", pack_root=os.path.dirname(str(path)),
                      units=(Unit("u0", (LAT, LON), lift, (m,)),), skipped=(), counts={})


def _hill(top):
    """10 m at the origin; north of ``NORTH`` the hill, ``top`` m rising
    0.1 m per metre further east (a slope under the house)."""
    def z(lat, lon):
        if lat < LAT + NORTH:
            return 10.0
        return top + (lon - LON) * AR._m_per_deg(LAT)[1] * 0.1
    return z


HOUSE = _prism(0.0, -68.0, 8.0, 20.0, 26.0)          # walled, 20 m up, 60-68 m north
#: #2077 rule C: a PIECE -- walled, but no building (witness 5: 1 x 1 m)
POLE = _prism(0.0, -68.0, 1.0, 20.0, 26.0)


def _house(ss):
    for s in ss.all:
        for b in s.bodies:
            if b.plan_box and b.plan_box[0] > LAT + NORTH:
                return b
    raise AssertionError("no house body")


def test_a_house_on_its_authors_hill_stands_on_ours(tmp_path):
    """The rigid row would bury it (10 + 20 under a 40 m hill): its base
    plane (y 20) stands on the ground at the low side."""
    ss = PP.build_splits(_plan(_obj(tmp_path, [HOUSE])), _hill(40.0), write=False, **ARGS)
    b = _house(ss)
    assert TB.TERRAIN_CARRIED in b.anchor.reason and "under this ground" in b.anchor.reason
    assert b.anchor.y_zero == pytest.approx(20.0, abs=1e-6)
    # the LOW SIDE: the ring's west edge (the slope rises east)
    assert b.anchor.surface_z == pytest.approx(40.0, abs=0.05)
    assert b.anchor.offset[1] == pytest.approx(20.0, abs=1e-6)
    assert ss.counts.get("terrain_carried_bodies") == 1
    assert not ss.counts.get("terrain_carried_over_ground")


def test_a_piece_whose_rigid_base_clears_our_ground_keeps_its_authored_height(tmp_path):
    """RULINGS 2026-11-14a (1) (``terrain_base_over_ground = false``): only
    a base at or under our ground is put on our terrain; a PIECE whose rigid
    base clears it keeps §16 (3)'s own ground with its authored y — the
    case counted for the owner's read (docs/findings/1884-in-air-pieces.md)."""
    ss = PP.build_splits(_plan(_obj(tmp_path, [POLE])), _hill(12.0), write=False, **ARGS)
    b = _house(ss)
    assert TB.TERRAIN_CARRIED not in b.anchor.reason
    assert b.anchor.y_zero == pytest.approx(0.0, abs=1e-9)
    assert ss.counts.get("terrain_carried_refused_over_ground") == 1
    assert not ss.counts.get("terrain_carried_over_ground")


def test_a_building_whose_rigid_base_clears_our_ground_stands_on_it(tmp_path):
    """#2077 rule C (witness 5): a BUILDING nothing carries stands on our
    terrain however far its base is from it -- the 64 m2 house 8 m over a
    12 m hill takes its base plane (y 20) on the ground, counted
    ``terrain_carried_building_over_ground``; the pole beside it does not."""
    ss = PP.build_splits(_plan(_obj(tmp_path, [HOUSE])), _hill(12.0), write=False, **ARGS)
    b = _house(ss)
    assert TB.TERRAIN_CARRIED in b.anchor.reason
    assert b.anchor.y_zero == pytest.approx(20.0, abs=1e-6)
    assert b.anchor.surface_z == pytest.approx(12.0, abs=0.05)
    assert ss.counts.get("terrain_carried_building_over_ground") == 1
    assert not ss.counts.get("terrain_carried_refused_over_ground")


def test_witness_5_reads_the_walled_union_box():
    """At least 25 m2 with a shorter side of at least 4 m (``[placement]
    terrain_building_min_area_m2`` / ``_min_side_m``); 0 disarms it."""
    import dataclasses as dc
    law = _law([_p(1, 20.0, 6.0, BOX)], _hill(0.0))
    assert (law.building_area_m2, law.building_side_m) == (25.0, 4.0)
    ml, mo = AR._m_per_deg(LAT)
    one = lambda e, n: (LAT, LON, LAT + n / ml, LON + e / mo)  # noqa: E731
    assert TB._is_building([_p(1, 20.0, 6.0, one(6.0, 5.0))], law)
    assert not TB._is_building([_p(1, 20.0, 6.0, one(12.0, 2.5))], law)   # a fence
    assert not TB._is_building([_p(1, 20.0, 6.0, one(4.5, 4.5))], law)    # 20 m2
    # two walls' union is the box
    assert TB._is_building([_p(1, 20.0, 6.0, one(6.0, 1.0)),
                           _p(2, 20.0, 6.0, (LAT + 4.0 / ml, LON, LAT + 5.0 / ml,
                                             LON + 6.0 / mo))], law)
    assert not TB._is_building([_p(1, 20.0, 6.0, one(6.0, 5.0))],
                              dc.replace(law, building_area_m2=0.0))
    # a thin sign turned 45 degrees: its lat/lon box reads 70 m2, its plan 12 x 1 m
    # (KDEN ``HS_30m_Bridge_Directions``, the census's one false building)
    import math as _m
    c, s_ = _m.cos(_m.radians(45.0)), _m.sin(_m.radians(45.0))
    ring = [(LAT + (x * s_ + z * c) / ml, LON + (x * c - z * s_) / mo)
            for x, z in ((0, 0), (12, 0), (12, 1), (0, 1))]
    sign = types.SimpleNamespace(pid=1, base_y=20.0, height_m=6.0, rings=(ring,), feet=(),
                                 line=False, scatter=False,
                                 box=(min(a for a, _b in ring), min(b for _a, b in ring),
                                      max(a for a, _b in ring), max(b for _a, b in ring)))
    assert not TB._is_building([sign], law)


def test_the_over_ground_switch_refuses_and_counts():
    """``[placement] terrain_base_over_ground = false``: the spec's witness
    3 — a base clearing our ground stays on its own ground, counted."""
    import dataclasses as dc
    walls = [_p(1, 20.0, 6.0, BOX_POLE)]
    law = dc.replace(_law(walls, _hill(12.0)), over_ground=False)
    counts: dict = {}
    assert TB.seat(walls, None, FR[0], 0.0, law, counts) is None
    assert counts == {"terrain_carried_refused_over_ground": 1}
    on = dc.replace(law, over_ground=True)
    assert TB.seat(walls, None, FR[0], 0.0, on, counts) is not None


def test_a_thin_piece_in_the_air_keeps_its_authored_y(tmp_path):
    """13y (3): no walled part — §16 (3)'s own ground, authored y kept."""
    plate = _prism(0.0, -68.0, 8.0, 20.0, 20.5)
    ss = PP.build_splits(_plan(_obj(tmp_path, [plate])), _hill(40.0), write=False, **ARGS)
    b = _house(ss)
    assert TB.TERRAIN_CARRIED not in b.anchor.reason
    assert b.anchor.y_zero == pytest.approx(0.0, abs=1e-9)
    assert not ss.counts.get("terrain_carried_bodies")


def test_a_lifted_frame_is_not_read(tmp_path):
    """Witness (2): a frame with an authored lift stands on its author's
    ground already (``_wall_base``'s R5 clause)."""
    ss = PP.build_splits(_plan(_obj(tmp_path, [HOUSE]), lift=5.0), _hill(40.0),
                         write=False, **ARGS)
    assert TB.TERRAIN_CARRIED not in _house(ss).anchor.reason


def test_disarmed_without_the_wall_height(tmp_path):
    args = dict(ARGS, chain_min_height_m=0.0)
    ss = PP.build_splits(_plan(_obj(tmp_path, [HOUSE])), _hill(40.0), write=False, **args)
    assert _house(ss).anchor.y_zero == pytest.approx(0.0, abs=1e-9)


def _p(pid, base, h, box, feet=(), line=False):
    return types.SimpleNamespace(pid=pid, base_y=base, height_m=h, box=box, rings=(),
                                 feet=feet, line=line, scatter=False, lat=box[0], lon=box[1])


BOX = (LAT + 0.0006, LON, LAT + 0.0007, LON + 0.0001)
#: a pole's box, about 1 x 1 m (no building, witness 5)
BOX_POLE = (LAT + 0.0006, LON, LAT + 0.000609, LON + 0.0000133)
FR = ((LAT, LON), 0.0)


def _law(parts, surface):
    plan = types.SimpleNamespace(
        authored_seats=(),
        units=(types.SimpleNamespace(anchor=FR[0], agl_m=0.0, members=(
            types.SimpleNamespace(parts=tuple(parts)),)),))
    return TB.law_of(surface, plan, 2.5, 0.5, 0.3)


def test_a_structure_under_it_is_a_carrier():
    """Witness (4): an upper storey on its own ground floor (LOWS
    ``domiki_lows_34``) is carried by that floor, never dropped onto the
    terrain through it."""
    upper = _p(1, 3.8, 5.0, BOX)
    floor = _p(2, 0.0, 11.0, BOX, feet=((BOX[0], BOX[1], 0.0),))
    law = _law([upper, floor], _hill(40.0))
    assert TB._supported([upper], 3.8, FR, {1}, law)
    assert TB.seat([upper], None, FR[0], 0.0, law, {}) is None
    # ...and a body's OWN lower piece (a floatplane's float under its fuselage)
    float_ = _p(5, 1.0, 1.0, BOX)
    hull = _p(6, 2.3, 3.0, BOX)
    assert TB.seat([hull, float_], None, FR[0], 0.0, _law([hull, float_], _hill(40.0)), {}) is None
    # a roof ABOVE it is no carrier, nor is a slab whose top stays under it
    roof = _p(3, 9.0, 0.5, BOX)
    slab = _p(4, 0.0, 0.2, BOX, feet=((BOX[0], BOX[1], 0.0),))
    law = _law([upper, roof, slab], _hill(40.0))
    assert not TB._supported([upper], 3.8, FR, {1}, law)
    # another frame overlapping is doubt (13r)
    other = types.SimpleNamespace(pid=9, base_y=50.0, height_m=0.0, box=BOX, rings=(),
                                  feet=(), line=False, scatter=False)
    plan = types.SimpleNamespace(authored_seats=(), units=(
        types.SimpleNamespace(anchor=FR[0], agl_m=0.0, members=(
            types.SimpleNamespace(parts=(upper,)),)),
        types.SimpleNamespace(anchor=(LAT + 1e-3, LON), agl_m=0.0, members=(
            types.SimpleNamespace(parts=(other,)),))))
    assert TB._supported([upper], 3.8, FR, {1}, TB.law_of(_hill(40.0), plan, 2.5, 0.5, 0.3))


def test_a_rotated_neighbour_down_the_hill_is_no_structure_under_it():
    """#2250 (LGKR ``tile_AP3`` / ``HD7`` / ``HD1-2``): houses stepping down
    a slope at 45 degrees -- their lat/lon BOXES overlap, their footprints
    do not.  The lower one carries nothing, and the house stands on our
    terrain; a footprint that does overlap still refuses (13r)."""
    ml, mo = AR._m_per_deg(LAT)

    def diamond(pid, n, e, base, r=8.0):
        la, lo = LAT + 0.0006 + n / ml, LON + e / mo
        p = _p(pid, base, 8.0, (la - r / ml, lo - r / mo, la + r / ml, lo + r / mo))
        p.rings = (((la + r / ml, lo), (la, lo + r / mo), (la - r / ml, lo),
                    (la, lo - r / mo)),)
        return p
    house = diamond(1, 0.0, 0.0, 22.0)
    beside, under = diamond(2, 9.0, 9.0, 20.0), diamond(3, 4.0, 4.0, 20.0)
    touching = diamond(4, 7.95, 7.95, 20.0)        # a shared wall, 7 cm deep
    for other, held in ((beside, False), (touching, False), (under, True)):
        assert TB._overlap(house.box, other.box)
        law = _law([house, other], _hill(40.0))
        assert TB._supported([house], 22.0, FR, {1}, law) is held
        seat = TB.seat([house], None, FR[0], 0.0, law, {})
        assert (seat is None) is held
    assert TB.seat([house], None, FR[0], 0.0, _law([house, beside], _hill(40.0)),
                   {})[2] == pytest.approx(22.0)
    # a PIECE (no building, witness 5) keeps the box reading: a column
    # over the slab it stands on (KTUL's terminal)
    post = diamond(6, 2.0, 2.0, 22.0, r=0.3)
    assert TB._supported([post], 22.0, FR, {6}, _law([post, beside], _hill(40.0)))
    # a neighbour that stands on the ground is doubt: its box counts (LOWS
    # domiki_lows_34, an upper storey beside its ground floor)
    floor = diamond(5, 9.0, 9.0, 0.0)
    floor.height_m = 30.0
    for feet, base in ((((LAT, LON, 1.0),), 1.0), ((), 0.0)):
        floor.feet, floor.base_y = feet, base
        assert TB._supported([house], 22.0, FR, {1}, _law([house, floor], _hill(40.0)))


def test_site1_a_footless_unit_stands_on_its_walls_base():
    """``_wall_base``'s footless branch: an unlifted unit with no foot and
    walls at y 33.6 takes base 33.6 (LOWS fu:1:263 floated 31.95 m)."""
    walls = {1: _p(1, 33.6, 6.0, BOX), 2: _p(2, 34.0, 3.0, BOX)}
    un = types.SimpleNamespace(id="fu:1:263", pids=frozenset({1, 2}))
    frame_of = {1: FR, 2: FR}
    law = _law(list(walls.values()), _hill(50.0))   # rigid base 43.6 under a 50 m hill
    counts: dict = {}
    assert FU._wall_base(un, [un], walls, 2.5, {}, frame_of,
                         (law, {}, counts)) == pytest.approx(33.6)
    assert counts == {"terrain_carried_units": 1}
    # no terrain law: the pre-round reading (0.0, the zero on the ground)
    assert FU._wall_base(un, [un], walls, 2.5, {}, frame_of) == 0.0
    # a unit with a foot anywhere is not footless: unchanged
    footed = dict(walls)
    footed[3] = _p(3, 0.0, 1.0, BOX, feet=((BOX[0], BOX[1], 0.0),))
    un3 = types.SimpleNamespace(id="fu:1:264", pids=frozenset({1, 2, 3}))
    assert FU._wall_base(un3, [un3], footed, 2.5, {}, {**frame_of, 3: FR},
                         (law, {}, {})) == 0.0
    # its own unwalled piece under the walls (a floatplane's float) carries it
    floats = {**walls, 5: _p(5, 32.0, 1.0, BOX)}
    un5 = types.SimpleNamespace(id="fu:1:265", pids=frozenset({1, 2, 5}))
    assert FU._wall_base(un5, [un5], floats, 2.5, {}, {**frame_of, 5: FR},
                         (law, {}, {})) == 0.0
    # a lifted frame keeps R5's reading
    lifted = {1: ((LAT, LON), 5.0), 2: ((LAT, LON), 5.0)}
    assert FU._wall_base(un, [un], walls, 2.5, {}, lifted, (law, {}, {})) == 0.0


def _margin(ss):
    return ss.counts.get("terrain_carried_within_ground"), ss.counts.get(
        "terrain_carried_refused_over_ground")


def test_a_house_within_2m_over_our_ground_stands_on_it(tmp_path):
    """RULINGS 2026-11-14c (1) (``terrain_base_within_m = 2.0``): LOWS
    ``domiki_lows_13`` stood 35.1 m in the air on a rigid base 1.50 m over
    our ground.  Rigid base 10 + 20 = 30 over a hill near 28.5: seated on our
    terrain at the low side, counted ``terrain_carried_within_ground``."""
    ss = PP.build_splits(_plan(_obj(tmp_path, [HOUSE])), _hill(28.1), write=False, **ARGS)
    b = _house(ss)
    assert TB.TERRAIN_CARRIED in b.anchor.reason
    assert b.anchor.y_zero == pytest.approx(20.0, abs=1e-6)
    assert b.anchor.surface_z == pytest.approx(28.1, abs=0.05)
    assert _margin(ss) == (1, None)
    assert ss.counts.get("terrain_carried_bodies") == 1


def test_a_piece_2_5m_over_our_ground_keeps_its_authored_height(tmp_path):
    """Above ``terrain_base_within_m`` 14a (1) stands for a piece: authored
    y, counted (a building stands on our terrain, #2077 rule C)."""
    ss = PP.build_splits(_plan(_obj(tmp_path, [POLE])), _hill(27.1), write=False, **ARGS)
    b = _house(ss)
    assert TB.TERRAIN_CARRIED not in b.anchor.reason
    assert b.anchor.y_zero == pytest.approx(0.0, abs=1e-9)
    assert _margin(ss) == (None, 1)


def test_the_within_reach_is_the_law_key():
    """1.5 m over → terrain; 2.5 m over → refused; at/under → terrain, not
    counted as within (the margin is frame zero + b − G)."""
    import dataclasses as dc
    walls = [_p(1, 20.0, 6.0, BOX_POLE)]
    law = _law(walls, _hill(0.0))
    assert law.within_m == pytest.approx(2.0)
    for top, seated, key in ((28.1, True, "terrain_carried_within_ground"),
                             (27.1, False, "terrain_carried_refused_over_ground"),
                             (40.0, True, None)):
        counts: dict = {}
        got = TB.seat(walls, None, FR[0], 0.0, dc.replace(law, surface=_hill(top)), counts)
        assert (got is not None) is seated, top
        assert counts.get(key, 0) == (1 if key else 0)
        assert "terrain_carried_within_ground" not in counts or key
    # 0 = no reach: 14a (1) alone
    assert TB.seat(walls, None, FR[0], 0.0,
                   dc.replace(law, surface=_hill(28.1), within_m=0.0), {}) is None


# ── #2077: a roof of ANOTHER resource rides its terrain-carried walls ──

ROOF = _prism(-1.0, -69.0, 10.0, 25.5, 25.6)    # overhangs the walls 1 m


def _two(tmp_path, top_shape=ROOF, walls=HOUSE):
    """The house and its roof as two resources of one frame (LOWS
    ``domiki_lows_13`` walls, ``domiki_lows_37`` roof)."""
    hp, rp = tmp_path / "walls", tmp_path / "roof"
    hp.mkdir()
    rp.mkdir()
    house = _plan(_obj(hp, [walls])).units[0].members[0]
    roof = _plan(_obj(rp, [top_shape])).units[0].members[0]
    import dataclasses as dc
    roof = dc.replace(roof, id="dsf:obj2", resource="objects/roof.obj",
                      parts=tuple(dc.replace(p, pid=100 + p.pid) for p in roof.parts))
    return RebakePlan(icao="TEST", pack_name="pack", pack_root=str(tmp_path),
                      units=(Unit("u0", (LAT, LON), 0.0, (house, roof)),),
                      skipped=(), counts={})


def _of(ss, res):
    return next(b for s in ss.all if s.resource == res for b in s.bodies)


def test_a_roof_rides_its_terrain_carried_walls(tmp_path):
    """#2077 (LOWS ``domiki_lows_37`` b21, 40 m in the air): the walls go on
    the hill (14a/14c); the roof — no walled part, no footed carrier, eaves
    overhanging — takes the walls' seat, not own ground + authored y."""
    ss = PP.build_splits(_two(tmp_path), _hill(40.0), write=False, **ARGS)
    w, r = _of(ss, "objects/house.obj"), _of(ss, "objects/roof.obj")
    assert TB.TERRAIN_CARRIED in w.anchor.reason
    assert TB.TERRAIN_CARRIED in r.anchor.reason and "#2077" in r.anchor.reason
    zero = lambda b: b.anchor.surface_z - b.anchor.y_zero  # noqa: E731
    assert zero(r) == pytest.approx(zero(w), abs=1e-9)
    assert (r.anchor.lat, r.anchor.lon) == (w.anchor.lat, w.anchor.lon)
    assert ss.counts.get("terrain_carried_riders") == 1


def test_a_building_far_over_our_ground_seats_with_its_roof(tmp_path):
    """#2077 rule C: walls 20 m over a 10 m ground with a roof rider -- the
    building stands on our terrain at its base plane and the roof rides it."""
    ss = PP.build_splits(_two(tmp_path), _hill(10.0), write=False, **ARGS)
    w, r = _of(ss, "objects/house.obj"), _of(ss, "objects/roof.obj")
    assert TB.TERRAIN_CARRIED in w.anchor.reason and TB.TERRAIN_CARRIED in r.anchor.reason
    zero = lambda b: b.anchor.surface_z - b.anchor.y_zero  # noqa: E731
    assert zero(r) == pytest.approx(zero(w), abs=1e-9)
    assert ss.counts.get("terrain_carried_building_over_ground") == 1
    assert ss.counts.get("terrain_carried_riders") == 1


def test_a_roof_on_walls_left_at_authored_height_stays_with_them(tmp_path):
    """Walls refused by 14a (1) (a piece, not a building) keep own ground +
    authored y; the roof (it never takes a seat its walls did not) is one
    group with them and stands at their one zero (RULINGS 2026-12-04b (1))."""
    ss = PP.build_splits(_two(tmp_path, walls=POLE), _hill(12.0), write=False, **ARGS)
    w, r = _of(ss, "objects/house.obj"), _of(ss, "objects/roof.obj")
    assert TB.TERRAIN_CARRIED not in r.anchor.reason
    assert TB.TERRAIN_CARRIED not in w.anchor.reason
    assert w.anchor.y_zero == pytest.approx(0.0, abs=1e-9)
    zero = lambda b: b.anchor.surface_z - b.anchor.y_zero  # noqa: E731
    assert zero(r) == pytest.approx(zero(w), abs=1e-9)
    assert not ss.counts.get("terrain_carried_riders")


def test_a_plate_above_the_walls_is_no_rider(tmp_path):
    """Above the walls' span (more than ``split_tol_m`` over their top) a
    piece rests on nothing of them: §16 (3) as before (13y (3))."""
    high = _prism(-1.0, -69.0, 10.0, 30.0, 30.1)
    ss = PP.build_splits(_two(tmp_path, high), _hill(40.0), write=False, **ARGS)
    r = _of(ss, "objects/roof.obj")
    assert TB.TERRAIN_CARRIED not in r.anchor.reason
    assert not ss.counts.get("terrain_carried_riders")
