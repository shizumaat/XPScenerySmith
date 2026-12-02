"""RULINGS 2026-12-02a Q5 (stage 2): until stage 4 a group's zero may put
a standing part under the ground (22o), never more than ``split_bar_m``
over it.  Read by :func:`open_frame_seat._floor`: the highest zero at which
no standing part's low feet float over the bar."""
from __future__ import annotations

import types

from auto_patch_v2.airport import anchor_rule as AR
from auto_patch_v2.airport import open_frame_seat as OFS
from auto_patch_v2.airport import touch_graph as TG
from auto_patch_v2.airport.placement_record import Body, Split

BAR = (0.5, 0.3)


def _member(*grounds):
    """One standing part per body (component i), its four feet at y 0."""
    parts = tuple(types.SimpleNamespace(pid=i, comp=i, base_y=0.0, feet=tuple(
        (40.0 + 1e-5 * i, -3.0 + 1e-5 * k, 0.0) for k in range(4)))
        for i in range(len(grounds)))
    return types.SimpleNamespace(resource="objects/t.obj", zero_y=0.0, parts=parts)


def _surface(grounds):
    return lambda la, lo: grounds[int(round((la - 40.0) / 1e-5))]


def _body(i, zero, carried="", pids=None):
    a = AR.Anchor(AR.OTHER, 40.0, -3.0, 100.0 - zero, "own", 100.0,
                  offset=(0.0, 100.0 - zero, 0.0))
    return Body(i, AR.OTHER, (i,), a, f"objects/t__b{i}.obj",
                pids=(i,) if pids is None else pids, merged_into=carried)


def _split(*bodies):
    return Split(0, "dsf:obj0", "objects/t.obj", "/x/objects/t.obj", 40.0, -3.0, 0.0,
                 tuple(bodies))


def _zeros(rec):
    return [round(b.anchor.surface_z - b.anchor.y_zero, 2) for b in rec.bodies]


def test_the_floor_is_the_zero_that_puts_the_highest_low_foot_on_the_bar():
    m, s = _member(10.0, 12.0), _surface([10.0, 12.0])
    assert OFS._floor(_body(0, 11.0), m, s, *BAR) == 10.5
    assert OFS._floor(_body(1, 11.0), m, s, *BAR) == 12.5


def test_a_grouped_body_left_afloat_goes_down_to_its_floor_with_its_rider():
    """KCHS: a fence piece on its unit's median ground 1.4 m over its own;
    the rider it carries keeps with it; an ungrouped body is not asked."""
    m, s = _member(10.0, 10.0, 10.0), _surface([10.0, 10.0, 10.0])
    seats = {0: ("fu:g1", 11.4), 1: ("fu:g1", 11.4)}
    zeros = {OFS.group_key("fu:g1", "u"): (11.4, 0.0)}
    # body 1 rides body 0 (no part of its own in a group); body 2 is in none
    rec = _split(_body(0, 11.4), _body(1, 11.4, carried="objects/t__b0.obj", pids=()),
                 _body(2, 11.4))
    counts: dict = {}
    out = OFS.group_zero(rec, m, seats, zeros, counts, "u", surface=s, float_bar=BAR,
                         file_root={"objects/t__b0.obj": "fu:g1"})
    assert _zeros(out) == [10.5, 10.5, 11.4]
    assert counts["group_zero_floored"] == 2
    # disarmed: as before
    assert _zeros(OFS.group_zero(rec, m, seats, zeros, {}, "u", surface=s)) == [11.4, 11.4, 11.4]


def test_an_open_set_takes_no_zero_over_its_floor():
    """LGAV's cars: the set's lowest body still floats them over a sloping
    lot -- the one zero goes down to the set's floor."""
    m, s = _member(76.0, 76.5), _surface([76.0, 76.5])
    rec = _split(_body(0, 78.6), _body(1, 77.9))
    out = OFS.rigid_open(rec, m, True, lambda b: "fu:g0", s, BAR, {})
    assert _zeros(out) == [76.5, 76.5]
    assert _zeros(OFS.rigid_open(rec, m, True, lambda b: "fu:g0")) == [77.9, 77.9]


def test_one_view_group_is_one_touch_group_across_its_frames():
    """OTHH's fuel farm: one view group over two plan frames ties as one."""
    def node(i, frame):
        return types.SimpleNamespace(unit="fu:g7", frame=frame, fixed=False,
                                     kind=TG.BUILDING, carrier="")
    groups = TG.groups_of([node(0, "unit:1"), node(1, "unit:2"), node(2, "unit:2")], {})
    assert [sorted(g) for g in groups] == [[0, 1, 2]]
