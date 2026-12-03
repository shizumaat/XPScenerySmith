"""#2381 (RULINGS 2026-12-02a V6): a piece rides the footed body of its
group it STANDS OVER; the group's senior (most-footed) body only where none
of the group's stands under it.  Hermetic: hand-built candidates."""
from __future__ import annotations

from auto_patch_v2.airport import anchor_rule as AR
from auto_patch_v2.airport import placement_carrier as PC


def _cand(i, lat, lon, feet, root):
    a = AR.Anchor(AR.OTHER, lat, lon, 0.0, "", 100.0)
    box = (lat, lon, lat + 0.0005, lon + 0.0005)
    c = PC.Candidate(i, f"objects/c{i}__b0.obj", a, frozenset({i}), feet, box,
                     part_boxes=(box,), group=0, body_class=AR.OTHER, fill=1.0,
                     ground_off=0.0)
    return c, root


def test_a_piece_rides_the_group_body_under_it_not_the_senior_800_m_off():
    hangar, _ = _cand(0, 40.0, -3.0, 40, "g1")          # the senior, far off
    hall, _ = _cand(1, 40.0072, -3.0, 8, "g1")          # under the piece
    other, _ = _cand(2, 40.0072, -3.0, 50, "g2")        # under it, other group
    roots = {0: "g1", 1: "g1", 2: "g2"}
    index = PC.CandidateIndex([hangar, hall, other], 40.0)
    box = (40.0073, -2.9999, 40.0074, -2.9998)
    root_of = lambda c: roots[c.member]                  # noqa: E731
    assert PC.group_carrier(hangar, index, "g1", box, (box,), root_of) is hall
    # nothing of the group under it: the senior carries it, as before
    far = (40.02, -2.9999, 40.0201, -2.9998)
    assert PC.group_carrier(hangar, index, "g1", far, (far,), root_of) is hangar
    assert PC.group_carrier(None, index, "g1", box, (box,), root_of) is None
    assert PC.group_carrier(hangar, None, "g1", box, (box,), root_of) is hangar


def test_a_cut_deck_and_what_it_carries_take_no_group_zero():
    """#2381 (12-02a V3 with 29q): ``group_zero`` reads no group for a body
    of a CUT connector's own group nor for one its files carry (they keep
    their own seats); any other body keeps :func:`body_root`."""
    from types import SimpleNamespace as NS
    from auto_patch_v2.airport import open_frame_seat as OFS
    roots = {"rail.obj": "fu:g9", "hall.obj": "fu:g2"}
    seats = {1: ("fu:g2", 0.0), 5: ("fu:g9", 0.0)}
    rider = NS(merged_into="rail.obj", pids=(1,))
    other = NS(merged_into="hall.obj", pids=(1,))
    rail = NS(merged_into="", pids=(5,))
    assert OFS._group_of(rider, seats, roots, {"fu:g9"}) is None
    assert OFS._group_of(rail, seats, roots, {"fu:g9"}) is None
    assert OFS._group_of(other, seats, roots, {"fu:g9"}) == "fu:g2"
    assert OFS._group_of(rider, seats, roots, frozenset()) == "fu:g2"
