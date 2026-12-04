"""RULINGS 2026-12-02a, stage 1: the footprint view's groups
(``airport/footprint_view``) on the spec's synthetic twins T1-T8
(``findings/grouping-20261202/SPEC-grouping.md``).  Hermetic: hand-built
plan units, no file, no network."""
from __future__ import annotations

import itertools

import pytest
from auto_patch_v2.airport import footprint_view as FV
from auto_patch_v2.geom.deg_metres import m_per_deg_exact
from auto_patch_v2.geom.place_matrix import authored_ll, xplane_m_per_deg
from auto_patch_v2.law import Law
from auto_patch_v2.model.rebake import Member, Part, RebakePlan, Unit

LAT0, LON0 = 22.0, 50.0
LAW = Law.load()
_PID = itertools.count()


def _part(ring_ll, *, h=3.0, base=0.0, area=None, line=False):
    """A part over the (lat, lon) ring ``ring_ll``, on feet at its corners;
    ``area`` its surface (default: the roof and four walls of a box)."""
    la = [a for a, _b in ring_ll]
    lo = [b for _a, b in ring_ll]
    m_lat, m_lon = m_per_deg_exact(LAT0)
    w = (max(lo) - min(lo)) * m_lon
    d = (max(la) - min(la)) * m_lat
    surf = area if area is not None else w * d + 2.0 * h * (w + d)
    return Part(next(_PID), 0, sum(la) / len(la), sum(lo) / len(lo), base, surf,
                (min(la), min(lo), max(la), max(lo)),
                tuple((a, b, base) for a, b in ring_ll), line, (tuple(ring_ll),), h)


def _rect(x0, y0, x1, y1, **kw):
    """A part over the local-metre rectangle about (LAT0, LON0)."""
    m_lat, m_lon = m_per_deg_exact(LAT0)
    ll = [(LAT0 + y / m_lat, LON0 + x / m_lon) for x, y in
          ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return _part(ll, **kw)


def _units(*parts, anchor=(LAT0, LON0)):
    """One unit holding one member per part."""
    ms = tuple(Member(f"m{p.pid}", f"objects/m{p.pid}.obj", f"/p/m{p.pid}.obj",
                      f"/p/m{p.pid}.obj", 0.0, parts=(p,)) for p in parts)
    return [Unit(f"unit:{anchor}", anchor, 0.0, ms)]


def _groups(v, *parts):
    g = v.group_of()
    return [g[p.pid] for p in parts]


def test_t1_a_visible_gap_parts_pieces_unless_both_are_solid():
    a, b = _rect(0, 0, 4, 4, h=1.0), _rect(4.09, 0, 8, 4, h=1.0)
    ga, gb = _groups(FV.view(_units(a, b), LAW), a, b)
    assert ga == gb == a.pid                              # 0.09 m: one object
    a, b = _rect(0, 0, 4, 4, h=1.0), _rect(4.11, 0, 8, 4, h=1.0)
    ga, gb = _groups(FV.view(_units(a, b), LAW), a, b)
    assert ga != gb                                       # 0.11 m: two
    a, b = _rect(0, 0, 4, 4, h=3.0), _rect(4.11, 0, 8, 4, h=3.0)
    ga, gb = _groups(FV.view(_units(a, b), LAW), a, b)
    assert ga == gb                                       # two solids within 1 m
    a, b = _rect(0, 0, 4, 4, h=3.0), _rect(5.2, 0, 9, 4, h=3.0)
    ga, gb = _groups(FV.view(_units(a, b), LAW), a, b)
    assert ga != gb                                       # 1.2 m: two


def test_t2_a_fence_between_two_buildings_links_neither():
    a, b = _rect(0, 0, 10, 10), _rect(15, 0, 25, 10)
    fence = _rect(9.9, 4.9, 15.1, 5.0, h=1.5, line=True)
    v = FV.view(_units(a, b, fence), LAW)
    ga, gb, gf = _groups(v, a, b, fence)
    assert ga != gb and gf == FV.FREE
    assert v.counts()["groups"] == 2 and v.counts()["free_lines"] == 1


def test_t3_a_closed_wall_ring_round_two_sheds_links_no_shed():
    ring = _rect(0, 0, 40, 40, h=2.6, area=160 * 2.6)      # walls, no roof
    s1, s2 = _rect(5, 5, 10, 10), _rect(25, 25, 30, 30)
    units = _units(ring, s1, s2)
    v = FV.view(units, LAW, shaped=lambda m, p: p.pid == ring.pid)
    g1, g2, gr = _groups(v, s1, s2, ring)
    assert g1 != g2 and gr == FV.FREE and v.counts()["wall_rings"] == 1
    # read without the files (no line verdict of its triangles) the ring is
    # a solid whose filled outline holds both sheds: one group
    g1, g2 = _groups(FV.view(units, LAW), s1, s2)
    assert g1 == g2
    # a canopy on posts (its triangles are no line) is no wall ring
    assert FV.view(units, LAW, shaped=lambda m, p: False).counts()["wall_rings"] == 0


def test_t4_a_ground_sheet_under_two_buildings_links_them_not():
    sheet = _rect(-5, -5, 55, 15, h=0.2)
    a, b = _rect(0, 0, 10, 10), _rect(40, 0, 50, 10)
    v = FV.view(_units(sheet, a, b), LAW)
    ga, gb, gs = _groups(v, a, b, sheet)
    assert ga != gb and gs not in (ga, gb)
    assert v.kind[list(v.pids).index(sheet.pid)] == FV.SHEET


def test_t5_a_roof_over_two_buildings_is_one_group():
    a, b = _rect(0, 0, 10, 10), _rect(15, 0, 25, 10)
    roof = _rect(-1, -1, 26, 11, h=0.5, base=4.0)
    ga, gb, gr = _groups(FV.view(_units(a, b, roof), LAW), a, b, roof)
    assert ga == gb == gr


def test_t6_a_chair_and_a_carpet_inside_a_hall_are_its_own():
    hall = _rect(0, 0, 30, 30, h=8.0)
    chair = _rect(10, 10, 10.5, 10.5, h=0.9)          # in its outline: no gap
    carpet = _rect(2, 2, 12, 8, h=0.02)               # a ground sheet: contents
    v = FV.view(_units(hall, chair, carpet), LAW)
    gh, gc, gk = _groups(v, hall, chair, carpet)
    assert gc == gh == gk and v.counts()["contents"] == 1
    # a sheet more than contents_min_fraction outside every group is its own
    rug = _rect(25, 2, 40, 8, h=0.02)
    v = FV.view(_units(hall, rug), LAW)
    assert len(set(_groups(v, hall, rug))) == 2


@pytest.mark.parametrize("gap, joined", [(0.04, True), (0.15, False)])
def test_t7_plates_of_two_anchors_400_m_apart_touch_where_x_plane_draws_them(gap, joined):
    a0 = (LAT0, LON0)
    a1 = (LAT0, LON0 + 400.0 / xplane_m_per_deg(LAT0)[1])

    def plate(anchor, x0, x1):
        ll = [authored_ll(anchor[0], anchor[1], 0.0, x, z)
              for x, z in ((x0, -5.0), (x1, -5.0), (x1, 5.0), (x0, 5.0))]
        return _part(ll, h=1.5)
    p0 = plate(a0, 180.0, 200.0 - gap)
    p1 = plate(a1, -200.0, -180.0)
    v = FV.view(_units(p0, anchor=a0) + _units(p1, anchor=a1), LAW)
    g0, g1 = _groups(v, p0, p1)
    assert (g0 == g1) is joined


def test_t8_a_sheet_2_5_km_wide_50_m_down_links_nothing():
    sheet = _rect(-1250, -1250, 1250, 1250, h=0.5, base=-50.0)
    a, b = _rect(0, 0, 10, 10), _rect(500, 0, 510, 10)
    v = FV.view(_units(sheet, a, b), LAW)
    ga, gb, gs = _groups(v, a, b, sheet)
    assert len({ga, gb, gs}) == 3


def test_ground_members_are_left_out_and_counted():
    a, b = _rect(0, 0, 10, 10), _rect(10.05, 0, 20, 10)
    units = _units(a, b)
    v = FV.view(units, LAW, ground={units[0].members[1].id})
    assert list(v.pids) == [a.pid] and v.ground == 1


def test_the_plan_carries_the_groups_and_the_line_names_them():
    a, b = _rect(0, 0, 10, 10), _rect(10.05, 0, 20, 10)
    v = FV.view(_units(a, b), LAW)
    plan = RebakePlan("ZZZZ", "pack", "/p", (), (), {},
                      footprint_groups=tuple(sorted(v.group_of().items())))
    assert RebakePlan.from_json(plan.to_json()).footprint_groups == (
        (a.pid, a.pid), (b.pid, a.pid))
    assert FV.log_line("ZZZZ", v).startswith("[groups] ZZZZ: 1 group(s) (1 of 2+ parts")
    assert "no footprint view" in FV.log_line("ZZZZ", None)


def test_a_cut_connector_parts_its_group_and_may_be_a_group_of_its_own():
    """V3 (#2381): the object stage parts a group at a CUT connector as the
    patch half does; ``own`` keeps the connector as its own group (the 17t
    deck between the two it parted) instead of dropping it."""
    a, b = _rect(0, 0, 10, 10), _rect(200, 0, 210, 10)
    rail = _rect(10, 4, 200, 6, h=2.0)
    plan = RebakePlan("ZZZZ", "pack", "/p", tuple(_units(a, b, rail)), (), {})
    one = {a.pid: 7, b.pid: 7, rail.pid: 7}
    got = FV.cut_groups(plan, one, {rail.pid}, 1.0)
    assert got[a.pid] != got[b.pid] and rail.pid not in got
    got = FV.cut_groups(plan, one, {rail.pid}, 1.0, own=[{rail.pid}])
    assert len({got[a.pid], got[b.pid], got[rail.pid]}) == 3
    assert FV.cut_groups(plan, {a.pid: 7, b.pid: 7}, {rail.pid}, 1.0,
                         own=[{rail.pid}]) == {a.pid: 7, b.pid: 7}


def test_a_deck_by_verdict_parts_the_pad_group_and_keeps_the_view():
    """#2383 R1: ``plan_clusters`` hands ``cut_groups`` the DECK bodies'
    parts with the connectors' -- the two halls a deck joins are two pad
    clusters -- while the view's own groups (the object stage's) are
    unchanged."""
    import dataclasses as dc

    from auto_patch_v2.airport.placement_family import plan_clusters
    a, b = _rect(0, 0, 40, 40, h=9.0), _rect(70, 0, 110, 40, h=9.0)
    deck = _rect(39, 10, 71, 30, h=1.0, base=6.0)
    us = _units(a, deck, b)
    ms = list(us[0].members)
    ms[1] = dc.replace(ms[1], deck_kind="signature")
    plan = RebakePlan("ZZZZ", "pack", "/p", (dc.replace(us[0], members=tuple(ms)),),
                      (), {})
    g = FV.plan_groups(plan, LAW)
    assert g[a.pid] == g[b.pid] == g[deck.pid]
    counts: dict = {}
    cl = plan_clusters(plan, 0.5, chain_min_height_m=2.5, counts=counts)
    assert counts["cluster_decks_cut_out"] == 1
    assert sorted(len(c.pids) for c in cl) == [1, 1, 1]
    assert FV.cut_groups(plan, g, {deck.pid}, 0.5)[a.pid] != \
        FV.cut_groups(plan, g, {deck.pid}, 0.5)[b.pid]
