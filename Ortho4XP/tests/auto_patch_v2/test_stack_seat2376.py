"""#2376 / #2377 (owner sim read of 1.0.608, PHLI): three general rules,
hermetic twins (hand-built parts and records, no file, no network).

* ``stand_floor`` -- a unit's walls' base never stands above the lowest
  foot of a shorter part standing under a wall (a helicopter's skids under
  its body: the body's feet read the belly, +1.2 m, and buried the skids);
* ``written_group`` -- a kept placement sharing a group with a written
  one, or carrying a written rider at its point, is written too (owner
  RULINGS 2026-12-03b: the roof kept its TILTED authored row while its
  walls were written level at the group's zero, and tipped off them);
* ``stacked_contact`` -- a free line in stacked contact (a roof on its top)
  joins that piece's footprint group, and links nothing else."""
from __future__ import annotations

import itertools
from types import SimpleNamespace as NS

from auto_patch_v2.airport import footprint_unit as FU
from auto_patch_v2.airport import footprint_view as FV
from auto_patch_v2.airport.written_group import (follow_carriers, kept_in_written_groups,
                                                  release)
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


# ── written_group ────────────────────────────────────────────────────────

def _body(i, into="", res=None, root=None):
    return NS(body_id=i, merged_into=into, new_resource=res or f"x__b{i}.obj",
              root=root)


def _rec(pid, res, bodies, at=(LAT0, LON0)):
    return NS(index=int(pid.split(":")[1]), placement_id=pid, resource=res,
              lat=at[0], lon=at[1], bodies=tuple(bodies), files=())


def _root(b):
    return b.root


def test_a_kept_piece_of_a_written_group_is_written():
    walls = _rec("d:2", "walls.obj", [_body(7, root="g1")])
    roof = _rec("d:1", "roof.obj", [_body(0, root="g1")])       # same group, kept
    shed = _rec("d:3", "shed.obj", [_body(0, root="g2")])       # its own group
    loose = _rec("d:4", "lamp.obj", [_body(0)])                 # in no group
    assert kept_in_written_groups([walls], [roof, shed, loose], _root) == {"d:1"}


def test_a_carrier_of_a_written_rider_at_its_point_is_written():
    rider = _rec("d:2", "glass.obj", [_body(0, into="roof.obj")])
    roof = _rec("d:1", "roof.obj", [_body(0)])
    far = _rec("d:5", "roof.obj", [_body(0)], at=(LAT0 + 1, LON0))  # same OBJ, elsewhere
    assert kept_in_written_groups([rider], [roof, far], _root) == {"d:1"}


def test_a_kept_piece_written_writes_its_other_groups_and_carriers():
    walls = _rec("d:2", "walls.obj", [_body(7, root="g1")])
    # kept, in g1 and g2: written, so g2's kept piece and the file its own
    # rider body rides at its point are written too
    roof = _rec("d:1", "roof.obj", [_body(0, root="g1"), _body(1, root="g2"),
                                     _body(2, into="mast.obj")])
    annex = _rec("d:3", "annex.obj", [_body(0, root="g2")])
    mast = _rec("d:4", "mast.obj", [_body(0)])
    alone = _rec("d:5", "kiosk.obj", [_body(0, root="g3")])
    assert kept_in_written_groups([walls], [annex, mast, alone, roof], _root) == \
        {"d:1", "d:3", "d:4"}


def test_a_released_carrier_is_out_of_the_kept_lists_and_its_riders_follow_it():
    import dataclasses as dc

    @dc.dataclass(frozen=True)
    class A:
        reason: str

    @dc.dataclass(frozen=True)
    class B:
        body_id: int
        new_resource: str
        merged_into: str = ""
        merged_into_written: bool = False
        anchor: A = A("own ground")

    @dc.dataclass(frozen=True)
    class R:
        placement_id: str
        resource: str
        bodies: tuple
        lat: float = LAT0
        lon: float = LON0

    roof = _rec("d:1", "roof.obj", [B(0, "roof.obj")])
    keep = _rec("d:9", "kiosk.obj", [B(0, "kiosk.obj")])
    kept = [NS(placement_id="d:1", reason="authored_seat_lands"),
            NS(placement_id="d:9", reason="authored_seat_lands")]
    whole, tilted = [roof, keep], [(1, "roof.obj", ("TILTED",))]
    counts = {"kept": 2, "authored_seat_lands": 2, "tilted_kept_whole": 1}
    assert release(frozenset({"d:1"}), kept, whole, tilted, counts) == [roof]
    assert [k.placement_id for k in kept] == ["d:9"] and whole == [keep] and tilted == []
    assert counts == {"kept": 1, "authored_seat_lands": 1, "tilted_kept_whole": 0,
                      "written_group_placements": 1}
    note = " [carrier kept whole on its authored row]"
    wall = R("d:2", "walls.obj", (B(3, "walls__b3.obj", "roof.obj", False,
                                     A("carried by roof.obj (rests on it)" + note)),))
    written = R("d:1", "roof.obj", (B(0, "roof__b0_ab.obj"),))
    out = follow_carriers([wall, written], 1, {("d:2", 3): ("d:1", 0)}, counts)
    b = out[0].bodies[0]
    assert (b.merged_into, b.merged_into_written) == ("roof__b0_ab.obj", True)
    assert b.anchor.reason == "carried by roof.obj (rests on it)"
    assert out[1] is written and counts["written_group_riders"] == 1


def test_a_kept_rider_of_a_written_carrier_is_written():
    # the glass rides the walls; the walls ride the roof a written door
    # shares a group with: all of the building is written (#2377)
    door = _rec("d:4", "doors.obj", [_body(0, root="g1")])
    roof = _rec("d:1", "roof.obj", [_body(0, root="g1")])
    walls = _rec("d:2", "walls.obj", [_body(0, into="roof.obj")])
    glass = _rec("d:3", "glass.obj", [_body(0, into="walls.obj")])
    far = _rec("d:5", "glass.obj", [_body(0, into="walls.obj")], at=(LAT0 + 1, LON0))
    assert kept_in_written_groups([door], [glass, walls, roof, far], _root) == \
        {"d:1", "d:2", "d:3"}


def test_a_group_kept_whole_stays_kept():
    a = _rec("d:1", "a.obj", [_body(0, root="g1")])
    b = _rec("d:2", "b.obj", [_body(0, root="g1")])
    assert kept_in_written_groups([], [a, b], _root) == frozenset()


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
