"""#2376 / #2377 (owner sim read of 1.0.608, PHLI): three general rules,
hermetic twins (hand-built parts and records, no file, no network).

* ``stand_floor`` -- a unit's walls' base never stands above the lowest
  foot of a shorter part standing under a wall (a helicopter's skids under
  its body: the body's feet read the belly, +1.2 m, and buried the skids);
* ``kept_rider`` -- a written placement every body of which rides a carrier
  kept on its authored row of the same point is kept there too (the walls
  of a building whose roof kept its TILTED authored row stood at another
  point, level: the roof tipped off them);
* ``stacked_contact`` -- a free line in stacked contact (a roof on its top)
  joins that piece's footprint group, and links nothing else."""
from __future__ import annotations

import itertools
from types import SimpleNamespace as NS

from auto_patch_v2.airport import footprint_unit as FU
from auto_patch_v2.airport import footprint_view as FV
from auto_patch_v2.airport.kept_rider import REASON, keep_riders
from auto_patch_v2.airport.stand_floor import floor_under_walls
from auto_patch_v2.geom.deg_metres import m_per_deg_exact
from auto_patch_v2.law import Law
from auto_patch_v2.model.rebake import Member, Part, Unit

LAT0, LON0 = 22.0, -160.0
LAW = Law.load()
_PID = itertools.count(1)
BOX = (LAT0, LON0, LAT0 + 1e-4, LON0 + 1e-4)
IN = (LAT0 + 5e-5, LON0 + 5e-5)


def _p(h, ys, box=BOX, at=IN, line=False):
    return NS(pid=next(_PID), height_m=h, box=box, line=line,
              feet=tuple((at[0], at[1], y) for y in ys), base_y=min(ys))


# ── stand_floor ──────────────────────────────────────────────────────────

def test_skids_under_the_body_set_the_base():
    body = _p(2.9, (0.345, 1.341, 0.798, 1.206))          # the walled fuselage
    skid = _p(0.3, (0.145, -0.006))
    parts = {p.pid: p for p in (body, skid)}
    assert floor_under_walls(parts, parts, 2.5, 0.05) == -0.006
    un = NS(id="fu:1:1", pids=frozenset(parts))
    # the median of the walls' feet (1.206) buried the skids 1.2 m
    assert FU._wall_base(un, [un], parts, 2.5, {}) == -0.006


def test_a_sump_under_the_floor_and_a_part_outside_never_lower_it():
    wall = _p(4.0, (0.3, 0.3, 0.3, 0.3))
    sump = _p(1.0, (-3.0,))                                # authored underground
    away = _p(0.3, (0.0,), at=(LAT0 + 1e-3, LON0 + 1e-3))  # not under a wall
    parts = {p.pid: p for p in (wall, sump, away)}
    assert floor_under_walls(parts, parts, 2.5, 0.05) is None
    un = NS(id="fu:2:1", pids=frozenset(parts))
    assert FU._wall_base(un, [un], parts, 2.5, {}) == 0.3


def test_the_walls_own_feet_keep_their_median():
    wall = _p(4.0, (0.0, 0.5, 0.5, 0.5))
    parts = {wall.pid: wall}
    assert floor_under_walls(parts, parts, 2.5, 0.05) is None
    un = NS(id="fu:3:1", pids=frozenset(parts))
    assert FU._wall_base(un, [un], parts, 2.5, {}) == 0.5


# ── kept_rider ───────────────────────────────────────────────────────────

def _body(i, into, res=None):
    return NS(body_id=i, merged_into=into, new_resource=res or f"x__b{i}.obj")


def _rec(pid, res, bodies, at=(LAT0, LON0)):
    return NS(index=int(pid.split(":")[1]), placement_id=pid, resource=res,
              lat=at[0], lon=at[1], bodies=tuple(bodies), files=())


def _plan(*ids):
    return NS(units=[NS(members=[NS(id=i) for i in ids])])


def test_a_rider_of_a_carrier_kept_on_its_row_is_kept_with_it():
    roof = _rec("d:1", "roof.obj", [_body(0, "")])
    walls = _rec("d:2", "walls.obj", [_body(7, "roof.obj", "walls__b7.obj")])
    sill = _rec("d:3", "sill.obj", [_body(0, "walls__b7.obj")])   # rides the walls
    own = _rec("d:4", "glass.obj", [_body(0, "roof.obj"), _body(1, "")])
    far = _rec("d:5", "sign.obj", [_body(0, "roof.obj")], at=(LAT0 + 1, LON0))
    kept, whole, counts = [], [roof], {"kept": 1, "split": 4, "files": 5}
    out = keep_riders([walls, sill, own, far], kept, whole,
                      _plan("d:1", "d:2", "d:3", "d:4", "d:5"), counts)
    assert [r.placement_id for r in out] == ["d:4", "d:5"]
    assert [(k.placement_id, k.reason) for k in kept] == [("d:2", REASON), ("d:3", REASON)]
    assert counts[REASON] == 2 and counts["kept"] == 3 and counts["split"] == 2


def test_a_rider_of_a_written_carrier_stays_written():
    walls = _rec("d:2", "walls.obj", [_body(7, "roof__b0.obj")])
    assert keep_riders([walls], [], [], _plan("d:2"), {}) == [walls]


# ── stacked_contact ──────────────────────────────────────────────────────

def _rect(x0, y0, x1, y1, *, h, base=0.0, line=False):
    m_lat, m_lon = m_per_deg_exact(LAT0)
    ll = [(LAT0 + y / m_lat, LON0 + x / m_lon) for x, y in
          ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    la = [a for a, _b in ll]
    lo = [b for _a, b in ll]
    return Part(next(_PID), 0, sum(la) / len(la), sum(lo) / len(lo), base, 10.0,
                (min(la), min(lo), max(la), max(lo)),
                tuple((a, b, base) for a, b in ll), line, (tuple(ll),), h)


def _units(*parts):
    ms = tuple(Member(f"m{p.pid}", f"objects/m{p.pid}.obj", f"/p/m{p.pid}.obj",
                      f"/p/m{p.pid}.obj", 0.0, parts=(p,)) for p in parts)
    return [Unit("unit:0", (LAT0, LON0), 0.0, ms)]


def test_walls_read_as_a_line_join_the_roof_standing_on_them():
    walls = _rect(0, 0, 10, 0.3, h=4.0, line=True)
    roof = _rect(0, -5, 10, 5, h=0.4, base=4.0)
    g = FV.view(_units(walls, roof), LAW).group_of()
    assert g[walls.pid] == g[roof.pid] != FV.FREE


def test_a_fence_beside_a_building_stays_free_and_links_nothing():
    a, b = _rect(0, 0, 10, 10, h=3.0), _rect(15, 0, 25, 10, h=3.0)
    fence = _rect(9.9, 4.9, 15.1, 5.0, h=1.5, line=True)
    g = FV.view(_units(a, b, fence), LAW).group_of()
    assert g[fence.pid] == FV.FREE and g[a.pid] != g[b.pid]


def test_a_stacked_line_joins_one_group_and_bridges_none():
    a, b = _rect(0, 0, 10, 10, h=3.0), _rect(15, 0, 25, 10, h=3.0)
    rail = _rect(9.9, 4.9, 15.1, 5.0, h=3.0, line=True)   # top level with both roofs
    lid = _rect(0, 0, 10, 10, h=0.2, base=3.0)             # stands on a's top
    g = FV.view(_units(a, b, rail, lid), LAW).group_of()
    assert g[rail.pid] != FV.FREE and g[a.pid] != g[b.pid]
