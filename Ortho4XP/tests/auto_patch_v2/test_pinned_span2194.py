"""RULINGS 2026-11-20o (#2194): the stretch of a mapped bore between two
mouths one pack entrance object pins is kept off the zones
(``planar/pinned_span``)."""
from __future__ import annotations

import types

import pytest
from shapely.geometry import box
from auto_patch_v2.planar.pinned_span import pinned_spans


def _t(cap, portal="dsf:obj1", floor=True, ways=(-1, -2), half=18.0):
    return types.SimpleNamespace(portal=portal, portal_floor=floor, cap_centre=cap,
                                 ways=ways, half_width_m=half)


def _decked(span):
    return span


def test_both_mouths_pinned_by_one_object_keep_the_span_off_the_zones():
    got = pinned_spans([_t((0.0, 0.0)), _t((84.0, 0.0), half=19.0)], _decked)
    assert len(got) == 1 and got[0].area == pytest.approx(84.0 * 38.0)


def test_one_pinned_mouth_or_two_objects_is_no_span():
    assert pinned_spans([_t((0.0, 0.0))], _decked) == []
    assert pinned_spans([_t((0.0, 0.0)), _t((84.0, 0.0), portal="dsf:obj2")], _decked) == []
    assert pinned_spans([_t((0.0, 0.0)), _t((84.0, 0.0), floor=False)], _decked) == []


@pytest.mark.parametrize("plan, kept", [
    (box(0.0, -18.0, 84.0, 18.0), 1),                      # a deck over the whole span
    (box(0.0, -18.0, 44.0, 18.0), 1),                      # over more than half of it
    (box(-2.0, -18.0, 2.0, 18.0).union(box(82.0, -18.0, 86.0, 18.0)), 0),
    (box(0.0, 0.0, 0.0, 0.0), 0),                          # no solid over it
])
def test_a_span_its_object_does_not_deck_stays_the_zones(plan, kept):
    """#2348: one resource carrying both headwalls of a bored tunnel is no
    bridge -- the runway's strip runs on over the bore."""
    got = pinned_spans([_t((0.0, 0.0)), _t((84.0, 0.0))], plan.intersection)
    assert len(got) == kept
