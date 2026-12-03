"""#2381 (RULINGS 2026-12-02a V3 with 09-29q): a CUT connector's own group
and what its files carry take no group zero.  Hermetic."""
from __future__ import annotations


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
