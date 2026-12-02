"""RULINGS 2026-11-14a (2) (#1884): a LINE object (fence, wall, barrier —
``Part.line``) forms no body with what it touches and never joins two
objects into one group.  LOWS: the perimeter fence touching Terminal_42 and
Terminal_35 glued a 1.1 km group into one height."""
from __future__ import annotations

import types

from auto_patch_v2.airport.open_frame_seat import (
    frame_root_boxes,
    merge_frame_roots,
    unchained_links,
)


def _sq(x0, y0, s=10.0):
    d = 1e-5                                        # ~1.1 m per unit in lat
    return ((y0 * d, x0 * d), (y0 * d, (x0 + s) * d), ((y0 + s) * d, (x0 + s) * d),
            ((y0 + s) * d, x0 * d))


def _part(pid, x0, s=10.0, line=False):
    r = _sq(x0, 0.0, s)
    box = (min(q[0] for q in r), min(q[1] for q in r), max(q[0] for q in r),
           max(q[1] for q in r))
    return types.SimpleNamespace(pid=pid, rings=(r,), box=box, line=line)


def _frame(bridge_is_line):
    # two buildings 13 m apart, a thin piece 0.5 m off each, spanning the gap
    return types.SimpleNamespace(id="f", anchor=(0.0, 0.0), members=[types.SimpleNamespace(
        parts=[_part(1, 0.0), _part(2, 10.5, 12.0, line=bridge_is_line), _part(3, 23.0)])])


def test_an_unchained_deck_still_joins_two_buildings():
    """22o stands for a thin deck (not a line): the two units move as one."""
    pw = {1: ("fu:1:1", 0.0), 3: ("fu:1:3", 0.0)}
    assert len(unchained_links(_frame(False), pw)) == 1


def test_an_unchained_fence_joins_nothing():
    pw = {1: ("fu:1:1", 0.0), 3: ("fu:1:3", 0.0)}
    assert unchained_links(_frame(True), pw) == {}


def test_a_fence_unit_never_merges_two_frame_roots():
    """A fence seated as its own unit: its boxes are not a frame root's, so
    ``merge_frame_roots`` (the lifted-frame touch merge) cannot chain
    through it either."""
    u = _frame(True)
    pw = {1: ("fu:1:1", 0.0), 2: ("fu:1:2", 0.0), 3: ("fu:1:3", 0.0)}
    boxes = frame_root_boxes(u, pw)
    assert set(boxes) == {"fu:1:1", "fu:1:3"}
    got = merge_frame_roots(boxes)
    assert got["fu:1:1"] != got["fu:1:3"]
    assert unchained_links(u, pw) == {}


def _rect(pid, x0, x1, height_m, depth=10.0, feet=((0.0, 0.0, 0.0),), y0=0.0):
    d = 1e-5
    r = tuple((y * d, x * d) for x, y in ((x0, y0), (x1, y0), (x1, y0 + depth), (x0, y0 + depth)))
    box = (y0 * d, x0 * d, (y0 + depth) * d, x1 * d)
    return types.SimpleNamespace(pid=pid, rings=(r,), box=box, line=False,
                                 height_m=height_m, feet=feet)


_PW = {1: ("fu:1:1", 4.3), 3: ("fu:1:3", 5.5)}
_TWO_FLOORS = {"fu:1:1|f": (4.3, 24), "fu:1:3|f": (5.5, 151)}


def _links(link, airside=_TWO_FLOORS, *more):
    u = types.SimpleNamespace(id="f", anchor=(0.0, 0.0), members=[types.SimpleNamespace(
        parts=[_rect(1, 0.0, 10.0, 8.0), link, _rect(3, 23.0, 33.0, 8.0), *more])])
    counts = {}
    return unchained_links(u, _PW, None, airside, counts), counts


def test_a_fence_panel_of_a_mixed_file_never_moves_a_terminal_to_anothers_floor():
    """#2266 (MMUN): a 2.4 m fence panel standing on the ground, in a file
    ``Part.line`` does not call a line, touches two airside-seated units:
    each keeps its own floor."""
    got, counts = _links(_rect(2, 10.5, 22.5, 2.4, depth=0.1))
    assert got == {} and counts == {}


def test_a_fence_joins_no_buildings_whichever_is_airside():
    """RULINGS 2026-12-01g: hedges and fences never link buildings."""
    link = _rect(2, 10.5, 22.5, 2.4, depth=0.1)
    for air in ({}, {"fu:1:3|f": (5.5, 151)}, _TWO_FLOORS):
        assert _links(link, air)[0] == {}


def test_a_wall_with_its_building_along_it_still_joins():
    wall = _rect(2, 10.5, 22.5, 2.4, depth=0.1)
    roof = _rect(4, 10.0, 23.0, 0.3)
    roof.base_y = 3.0
    assert len(_links(wall, {}, roof)[0]) == 1


def test_airside_units_a_deck_a_railing_or_a_tall_wall_joins_stay_one_group():
    """23e / LFPG T2: only a ground-standing low line part joins nothing."""
    for link in (_rect(2, 10.5, 22.5, 0.4), _rect(2, 10.5, 22.5, 1.1, depth=0.1, feet=()),
                 _rect(2, 10.5, 22.5, 8.0, depth=0.1)):
        assert _links(link) == ({"fu:1:1": "fu:1:3"}, {"unchained_airside_joined": 1})


def test_a_fence_beside_a_deck_parts_nothing():
    """Joined by the deck as well as by the fence: one group."""
    got, _ = _links(_rect(2, 10.5, 22.5, 2.4, depth=0.1), _TWO_FLOORS,
                         _rect(4, 10.5, 22.5, 0.4, y0=2.0, depth=4.0))
    assert got == {"fu:1:1": "fu:1:3"}
