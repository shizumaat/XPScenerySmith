"""#2274 A FIXED-ON-GROUND BUILDING IS SEATED BY ITS GROUND: the seat plane a
draped ``.agp`` building's foot line authored (``airport/fixed_body``,
``geom/foot_outline``, ``geom/seat_plane``; read from the OBJ's own edges,
RULINGS 2026-12-01h (4)), on synthetic OBJ8 boxes."""
from __future__ import annotations

import math
import types

import numpy as np
import pytest
from auto_patch_v2.airport import agp_pieces as AP
from auto_patch_v2.airport import fixed_body as FB
from auto_patch_v2.airport import obj8
from auto_patch_v2.constraints import pads
from auto_patch_v2.geom import pad_base_slope as PBS
from auto_patch_v2.geom import seat_plane as SP
from auto_patch_v2.law import Law
from auto_patch_v2.model.constraints import Source
from shapely.geometry import Polygon

LAW = Law.for_airport("KXYZ")
TOP = 6.0


def _quad(a, b, c, d):
    return [(a, b, c), (a, c, d)]


def _wall(x0, z0, x1, z1, lo0, lo1, top=TOP, seg=None):
    """A wall quad, meshed in pieces at most ``seg`` long when given."""
    k = 1 if seg is None else max(1, int(math.ceil(math.hypot(x1 - x0, z1 - z0) / seg)))
    out = []
    for i in range(k):
        a, b = i / k, (i + 1) / k
        xa, za, la = x0 + a * (x1 - x0), z0 + a * (z1 - z0), lo0 + a * (lo1 - lo0)
        xb, zb, lb = x0 + b * (x1 - x0), z0 + b * (z1 - z0), lo0 + b * (lo1 - lo0)
        out += _quad((xa, la, za), (xb, lb, zb), (xb, top, zb), (xa, top, za))
    return out


def _flat(x0, z0, x1, z1, y):
    return _quad((x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1))


def _box(x0=-24.0, x1=6.0, z0=-6.0, z1=14.0, north=(0.0, 0.0), other=0.0, floor=None,
         seg=None):
    """A walled box: its north wall's foot from ``north[0]`` (west) to
    ``north[1]`` (east), every other foot at ``other``."""
    t = _wall(x0, z0, x1, z0, *north, seg=seg)
    for a, b, c, d in ((x1, z0, x1, z1), (x1, z1, x0, z1), (x0, z1, x0, z0)):
        t += _wall(a, b, c, d, other, other, seg=seg)
    t += _flat(x0, z0, x1, z1, TOP)
    if floor is not None:
        t += _flat(x0, z0, x1, z1, floor)
    return t


def _geom(tris):
    v = np.asarray(tris, dtype=float).reshape(-1, 3)
    n = len(v) // 3
    return obj8.ObjGeometry("x.obj", v, np.arange(3 * n).reshape(n, 3),
                            np.zeros(n, dtype=np.int8), np.zeros((0, 3), dtype=np.int64))


def _seat(tris):
    return FB._read_body(_geom(tris), LAW).seat


def _hill(seg=None, floor=0.6, dy=0.0):
    """One wall foot climbing west at 2.3 %, skirts elsewhere, a floor at
    +0.6 and an annex on +0.6 at the uphill end; every level ``dy`` up."""
    g = 0.023
    t = (_box(north=(24.0 * g, -6.0 * g), other=-0.9, floor=floor, seg=seg)
         + _box(-34.0, -24.0, -4.0, 8.0, (0.6, 0.6), 0.6, seg=seg))
    return [tuple((x, y + dy, z) for x, y, z in tri) for tri in t]


def test_a_climbing_wall_foot_gives_the_seat_plane():
    s = _seat(_hill())
    assert s is not None
    assert s.gx == pytest.approx(-0.023, abs=0.0005)
    assert s.gn == pytest.approx(0.0, abs=0.0005)
    assert s.run_m >= 20.0 and s.dev_m <= 0.05 and s.float_max_m <= 0.05


def test_level_feet_give_none():
    r = FB._read_body(_geom(_box(floor=0.0)), LAW)
    assert r.body and r.seat is None and r.rings == ()


@pytest.mark.parametrize("north", [(1.2, 1.2), (30 * 0.005, 0.0), (30 * 0.09, 0.0)],
                         ids=["a raised dock", "under the pad's 1 %", "a 9 % run"])
def test_no_plane_outside_the_grade_band(north):
    assert _seat(_box(north=north, other=-0.5)) is None


def test_a_run_under_the_least_extent_gives_none():
    t = _box(x0=-24.0, x1=-9.0, north=(0.35, 0.0), other=0.0, floor=0.0)
    assert _seat(t) is None


def test_a_level_foot_with_one_step_is_no_slope():
    t = _box(north=(0.15, 0.15), other=-0.5, floor=0.6)[2:]
    t += _wall(-24.0, -6.0, -9.0, -6.0, 0.17, 0.17) + _wall(-9.0, -6.0, 6.0, -6.0, 0.0, 0.0)
    assert _seat(t) is None


def test_outside_stairs_give_none():
    t = _box(other=0.0, floor=0.0)
    for k in range(40):                 # 0.3 m treads rising 0.17: 57 %
        t += _wall(-20.0 + 0.3 * k, -8.0, -19.7 + 0.3 * k, -8.0, 0.17 * k, 0.17 * k,
                   0.17 * k + 0.2)
    assert _seat(t) is None


def test_a_wall_floating_over_the_plane_refuses_it():
    t = _hill() + _box(8.0, 30.0, -4.0, 8.0, (0.6, 0.6), 0.6)   # downhill, on +0.6
    assert _seat(t) is None


def test_the_feet_bound_the_ground_at_the_run_and_at_a_wall_over_the_seat():
    s = _seat(_hill())
    annex = [f for f in s.feet if f[0] < -30.0]
    assert annex and all(hi == pytest.approx(1.1, abs=0.02) for _e, _n, _lo, hi in annex)
    skirts = [f for f in s.feet if f[1] < -13.0]
    assert skirts and all(math.isinf(f[3]) for f in skirts)
    run = [f for f in s.feet if f[1] > 5.0 and abs(f[2] + 0.023 * f[0] + 0.05) <= 0.01]
    assert {round(f[0]) for f in run} == {-24, 6}          # the run's two ends


def test_a_small_piece_and_a_bare_roof_are_no_building():
    assert not FB._read_body(_geom(_box(-5.0, 5.0, -5.0, 5.0)), LAW).body
    assert not FB._read_body(_geom(_flat(-20.0, -20.0, 20.0, 20.0, 4.0)), LAW).body
    assert not FB._read_body(None, LAW).body


# ── the placed body and the pad ──────────────────────────────────────────

def _to_xy(lon, lat):
    from auto_patch_v2.model.frame import m_per_deg_exact
    ml, mo = m_per_deg_exact(0.0)
    return (lon * mo, lat * ml)


def _body(heading=0.0):
    r = FB._read_body(_geom(_hill()), LAW)
    return FB._placed("dsf:obj1", AP._Piece("t.obj", 0.0, 0.0, heading, 0.0), r)


def _airport(*bodies):
    return types.SimpleNamespace(clusters=(), partition=None, fixed_bodies=bodies,
                                 frame=types.SimpleNamespace(entry=lambda: _to_xy))


PAD = Polygon([(-20, -10), (0, -10), (0, 4), (-20, 4)])


def test_a_pad_under_a_fixed_body_takes_its_plane():
    f = PBS.sloped_pads([("building1", PAD)], _airport(_body()), LAW)["building1"]
    assert f.offset(-20.0, 0.0) == pytest.approx(0.46, abs=0.02)
    assert len(f.feet) == len(_body().feet) > 0


def test_the_plane_turns_with_the_heading():
    P = Polygon([(-10, 0), (4, 0), (4, 20), (-10, 20)])
    f = PBS.sloped_pads([("building1", P)], _airport(_body(90.0)), LAW)["building1"]
    # authored east points south at heading 90: the pad climbs north
    assert f.gx == pytest.approx(0.0, abs=1e-3) and f.gy == pytest.approx(0.023, abs=1e-3)


def test_a_body_with_no_plane_or_half_a_pad_changes_nothing():
    import dataclasses as dc
    flat = dc.replace(_body(), seat=None)
    assert PBS.sloped_pads([("building1", PAD)], _airport(flat), LAW) == {}
    far = Polygon([(-20, -10), (30, -10), (30, 40), (-20, 40)])
    assert PBS.sloped_pads([("building1", far)], _airport(_body()), LAW) == {}
    assert not PBS.has_bases(_airport())


def test_the_feet_rows_read_the_pads_own_plane():
    xy = {1: (-20.0, 0.0), 2: (20.0, 0.0), 3: (0.0, 10.0), 4: (0.0, -30.0)}
    field = PBS.SlopeField(-0.02, 0.0, 0.0, 0.0, 0.02, 0.02, "t",
                           ((-10.0, 5.0, 0.15, 0.7), (10.0, 5.0, -0.25, math.inf)))
    rows = pads._feet_rows(xy, [1, 2, 3, 4], [1, 2, 3], field, Source("t", "r", ()), 0.02)
    z = {v: 100.0 - 0.02 * x + 0.01 * y for v, (x, y) in xy.items()}
    got = [(sum(k * z[v] for v, k in r.terms), r.hi) for r in rows]
    assert [v for v, _ in got] == pytest.approx([-0.25, 0.25, 0.15])
    assert [h for _, h in got] == pytest.approx([-0.17, 0.68, 0.23])
    assert all(v != 4 for r in rows for v, _k in r.terms)      # the airside rim's plane


@pytest.mark.parametrize("seg", [0.3, 1.0, 5.0])
def test_the_read_does_not_move_with_the_mesh(seg):
    s = _seat(_hill(seg=seg))
    assert s is not None and s.gx == pytest.approx(-0.023, abs=0.0001)
    assert s.run_m == pytest.approx(30.0, abs=0.05)


@pytest.mark.parametrize("dy", [1.0, -2.0], ids=["a deck over the point", "a sheet under it"])
def test_a_run_off_the_seat_is_no_plane(dy):
    """X-Plane puts y = 0 on the ground at the body's point: a graded run
    whose line passes a metre over it or two under it is not a foot."""
    assert _seat(_hill(dy=dy)) is None


def test_a_walled_body_with_no_floor_reads_its_outline_from_the_walls():
    s = _seat(_hill(floor=None))
    assert s is not None and s.gx == pytest.approx(-0.023, abs=0.0005)


def test_an_eave_over_a_sloped_foot_is_not_the_foot():
    t = _hill() + _flat(-25.0, -7.5, 7.0, 15.0, 3.5)       # overhangs every wall
    s = _seat(t)
    assert s is not None and s.gx == pytest.approx(-0.023, abs=0.0005)


def test_the_plane_turns_with_the_body():
    c, d = math.cos(math.radians(37.0)), math.sin(math.radians(37.0))
    t = [tuple((x * c - z * d, y, x * d + z * c) for x, y, z in tri) for tri in _hill()]
    s = _seat(t)
    assert s is not None and s.grade == pytest.approx(0.023, abs=0.0005)
    # authored east turned by 37 degrees about y (x east, z south)
    assert (s.gx, s.gn) == pytest.approx((-0.023 * c, 0.023 * d), abs=0.0005)


# ── the .agp read ────────────────────────────────────────────────────────

AGP = ("A\n1000\nAG_POINT\n\nTEXTURE t.dds\nTEXTURE_SCALE 256 256\nTEXTURE_WIDTH 256\n"
       "OBJECT a.obj\nOBJECT b.obj\nTILE 0 0 256 256\nANCHOR_PT 128 64\n"
       "OBJ_DRAPED 128 64 0 1\nOBJ_DELTA 130 64 90 2.5 0\nOBJ_DRAPED 128 74 90 0\n")


def test_the_draped_rows_are_read_and_placed_at_their_own_point(tmp_path):
    p = tmp_path / "t.agp"
    p.write_text(AGP, encoding="utf-8", newline="\n")
    agp = AP.read_agp(str(p))
    assert agp.draped == ((128.0, 64.0, 0.0, 1), (128.0, 74.0, 90.0, 0))
    assert agp.deltas == ((130.0, 64.0, 90.0, 2.5, 0),)
    one, two = AP.draped_pieces(agp, 10.0, 0.0, 30.0)
    assert (one.lon, one.lat, one.heading_deg, one.height) == (10.0, 0.0, 30.0, 0.0)
    assert two.obj.endswith("a.obj") and two.heading_deg == 120.0 and two.lat > 0.0
    assert [q.height for q in AP.placed_pieces(agp, 10.0, 0.0, 30.0)] == [2.5]
    assert "OBJ_DRAPED 128 64 0 1" in AP.lifted_text(AGP, 1.0, "# note")


def test_the_attach_reads_a_pack_rows_draped_building(tmp_path, monkeypatch):
    (tmp_path / "t.agp").write_text(AGP, encoding="utf-8", newline="\n")
    (tmp_path / "b.obj").write_text("x", encoding="utf-8", newline="\n")
    import dataclasses as dc

    from auto_patch_v2.airport import agp_group
    m = types.SimpleNamespace(row="dsf:obj7", agp=AP.read_agp(str(tmp_path / "t.agp")),
                              lon=0.0, lat=0.0, heading_deg=0.0)
    monkeypatch.setattr(agp_group, "members_of", lambda a: [m])
    monkeypatch.setattr(obj8, "parse_obj8", lambda p: _geom(_hill()))

    @dc.dataclass(frozen=True)
    class _A:
        fixed_bodies: tuple = ()
    got = FB.attach_fixed_bodies(_A(), LAW, types.SimpleNamespace(pre={}, files=None))
    (b,) = got.fixed_bodies                 # a.obj is not on disk
    assert b.row == "dsf:obj7" and b.seat is not None and len(b.feet) == len(b.seat.feet)
    assert "1 with a seat plane" in FB.log_line("KXYZ", got.fixed_bodies)
