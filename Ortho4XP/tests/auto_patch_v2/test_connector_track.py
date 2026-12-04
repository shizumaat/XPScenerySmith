"""Owner RULINGS 2026-12-04c/d/g, round A1 r2: a long thin connector (12-04g
(1)-(4)) is cut only when its end step exceeds what a rigid group absorbs
(5), and parts out with its supports; a line lower than a wall stands free
beside a building unless a roof is over it."""
from __future__ import annotations

import types

from auto_patch_v2.airport import connector_track as CT
from auto_patch_v2.airport import free_line as FL
from auto_patch_v2.airport.footprint_connector import ConnectorVerdict
from auto_patch_v2.airport.footprint_view import FREE

D = 1e-5                                           # ~1.1 m


def _verdict(pids, walled=False, solid=False, thin=True):
    return ConnectorVerdict(tuple(pids), "r.obj", 400.0, "u/c0", "u/c1", 0.0, 120.0, walled,
                            False, solid, thin=thin)


def _member(parts):
    return types.SimpleNamespace(id="m", elevated_deck=True, parts=parts,
                                 deck_kind="", plate_kind="", resource="r.obj")


def _bar(pid, lat0, lat1, h, base=0.0, lon1=4.0):
    return types.SimpleNamespace(pid=pid, line=False, scatter=False, height_m=h,
                                 base_y=base, box=(lat0 * D, 0.0, lat1 * D, lon1 * D),
                                 rings=(), feet=((0, 0, 0),))


def _conn(parts, a="u/c0", b="u/c1"):
    return types.SimpleNamespace(pids=frozenset(p.pid for p in parts), resource="r.obj",
                                 span_m=400.0, end_a=a, end_b=b, own_a=(), own_b=())


LAW = CT.LongThinLaw(8.0, 2.5, 20.0, 4.95)
JUDGE = dict(visual_m=0.5, chain_min_height_m=2.5, gap_max_m=20.0, step_max_m=4.95,
             thin_ratio=8.0)


def _track():
    """A deck 4 m wide on piers every 60 m over 400 m (12-04g (1)-(4))."""
    piers = [_bar(i, 60.0 * i, 60.0 * i + 4.0, 8.0) for i in range(7)]
    return piers + [_bar(10, 0.0, 400.0, 0.5, base=8.0)]


def test_the_five_criteria_of_a_long_thin_connector():
    t = _track()
    assert CT.long_thin(_conn(t), t, LAW)
    assert not CT.long_thin(_conn(t, b=""), t, LAW)                      # (2) open end
    assert not CT.long_thin(_conn(t, b="u/c0"), t, LAW)                  # (2) one unit
    walls = [_bar(i, 30.0 * i, 30.0 * i + 30.0, 8.0) for i in range(14)]
    assert not CT.long_thin(_conn(walls), walls, LAW)                    # (3) a wall
    wide = [_bar(i, 60.0 * i, 60.0 * i + 4.0, 8.0, lon1=80.0) for i in range(7)]
    assert not CT.long_thin(_conn(wide), wide, LAW)                      # (1) not thin
    roofed = t + [_bar(11, 0.0, 400.0, 0.5, base=12.0)]
    assert not CT.long_thin(_conn(roofed), roofed, LAW)                  # (4) enclosed


def test_the_slope_decides_cut_or_rigid():
    t = _track()
    parts = {p.pid: (p, _member(t)) for p in t}
    flat = CT.judge([_conn(t)], parts, lambda la, lo: 10.0, **JUDGE)
    assert len(flat) == 1 and flat[0].solid and flat[0].thin            # (5) no need: rigid
    slope = CT.judge([_conn(t)], parts, lambda la, lo: la / D * 0.05, **JUDGE)
    assert len(slope) == 1 and not slope[0].solid and slope[0].thin     # 20 m drop: cut


def test_a_cut_long_thin_connector_parts_out_with_each_stretch_of_its_member():
    ps = [types.SimpleNamespace(pid=q, line=False) for q in (1, 2, 3, 4, 5)]
    plan = types.SimpleNamespace(units=[types.SimpleNamespace(members=[_member(ps)])])
    groups = {1: 10, 2: 10, 3: 20, 4: 30, 5: FREE}
    got = CT.track_parts(plan, [_verdict((1, 2))], groups)
    assert got == [frozenset({1, 2}), frozenset({3}), frozenset({4})]
    assert CT.track_parts(plan, [_verdict((1, 2), thin=False)], groups) == [frozenset({1, 2})]
    assert CT.track_parts(plan, [_verdict((1, 2), solid=True)], groups) == []


def _part(pid, x0, x1, y0, y1, h, base=0.0):
    r = ((y0 * D, x0 * D), (y0 * D, x1 * D), (y1 * D, x1 * D), (y1 * D, x0 * D))
    return types.SimpleNamespace(pid=pid, rings=(r,), box=(y0 * D, x0 * D, y1 * D, x1 * D),
                                 line=False, height_m=h, base_y=base, feet=((0.0, 0.0, 0.0),),
                                 scatter=False)


def _free(*parts):
    u = types.SimpleNamespace(id="f", anchor=(0.0, 0.0),
                              members=[types.SimpleNamespace(parts=parts)])
    return FL.free_line_pids(u, 1.0)


def test_a_fence_along_a_hall_stands_free_and_a_wall_or_a_door_does_not():
    hall = _part(1, 0.0, 230.0, 0.0, 20.0, 11.5)
    fence = [_part(2 + k, 23.0 * k, 23.0 * k + 23.0, 20.3, 20.4, 0.9)
             for k in range(10)]                     # 0.3 m off the wall, 230 m
    assert _free(hall, *fence) == {2 + k for k in range(10)}
    assert _free(hall, *fence[:5]) == frozenset()            # 115 m: a trim, no fence
    door = _part(20, 10.0, 12.0, 20.0, 20.2, 2.2)            # in the hall's wall
    assert _free(hall, door) == frozenset()
    wall = _part(30, 0.0, 230.0, 20.3, 20.4, 4.0)            # a wall's height: the hall's
    assert _free(hall, wall) == frozenset()
    roof = _part(40, -1.0, 231.0, -1.0, 21.0, 0.3, base=3.0)  # a roof over the fence
    assert _free(hall, *fence, roof) == frozenset()
