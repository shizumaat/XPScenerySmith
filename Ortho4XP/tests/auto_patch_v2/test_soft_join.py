"""RULINGS 2026-12-03d (#2382): the bodies of one placement made only of soft
parts (plants, props with no solid part) or free lines join last where §9
joins pieces; a body with a solid part, a carrier or a rider stays as it is.
Synthetic frames of ``test_split_bar2119j``."""
from __future__ import annotations

import dataclasses as dc

from auto_patch_v2.airport import soft_join as SJ
from test_split_bar2119j import _Plan, _zeros


def _run(p, soft):
    counts: dict = {}
    out = SJ.join_soft(p.records, p.plan(), counts, soft=frozenset(soft), tol_m=0.3,
                       reach_m=100.0, cut_log=p.log(), write=False)
    return out, counts


def test_soft_bodies_on_one_ground_are_one_file_and_a_solid_body_stays():
    p = _Plan()
    r = p.placement("trees", [((0, 0, 5, 5), 431.0), ((20, 0, 25, 5), 431.2),
                              ((40, 0, 45, 5), 431.1), ((60, 0, 70, 10), 431.15)])
    soft = {1, 2, 3}                           # the fourth body is a solid part
    out, counts = _run(p, soft)
    bs = out[r].bodies
    assert len(bs) == 2 and counts["soft_bodies_joined"] == 2
    assert _zeros(out[r]) == [431.0, 431.15]
    assert bs[0].components == (0, 1, 2) and "2026-12-03d" in bs[0].anchor.reason
    assert bs[1].components == (3,) and bs[1].anchor == p.records[r].bodies[3].anchor


def test_a_ground_step_past_the_tolerance_stays_apart():
    p = _Plan()
    r = p.placement("trees", [((0, 0, 5, 5), 431.0), ((20, 0, 25, 5), 431.5)])
    out, counts = _run(p, {1, 2})
    assert out[r] is p.records[r] and not counts


def test_a_carrier_and_a_rider_stay_apart():
    p = _Plan()
    r = p.placement("props", [((0, 0, 5, 5), 431.0), ((20, 0, 25, 5), 431.1),
                              ((40, 0, 45, 5), 431.1)])
    rec = p.records[r]
    b2 = dc.replace(rec.bodies[2], merged_into=rec.bodies[0].new_resource)
    p.records[r] = dc.replace(rec, bodies=(rec.bodies[0], rec.bodies[1], b2))
    out, counts = _run(p, {1, 2, 3})
    assert out[r] is p.records[r] and not counts


def test_an_isolated_seat_is_not_joined():
    """RULINGS 2026-11-13y (4)/(5): an isolated object seats individually."""
    p = _Plan()
    r = p.placement("aircraft", [((0, 0, 5, 5), 431.0), ((20, 0, 25, 5), 431.04)])
    rec = p.records[r]
    bs = tuple(dc.replace(b, anchor=dc.replace(b.anchor, isolated=f"iso:{k}@0"))
               for k, b in enumerate(rec.bodies))
    p.records[r] = dc.replace(rec, bodies=bs)
    out, counts = _run(p, {1, 2})
    assert out[r] is p.records[r] and not counts
