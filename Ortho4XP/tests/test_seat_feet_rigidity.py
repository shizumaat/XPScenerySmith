"""The rigidity census (``tools/seat_feet_census.py --rigidity``; spec
one-seat-mechanism-20261204 §6 A0): zero = surface_z − y_zero, a body
joins the group most of its components' pids carry, spread per share."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "tools"))
import seat_feet_census as S  # noqa: E402


def _body(z, comps, **kw):
    return {"surface_z": z, "y_zero": 0.0, "components": comps, **kw}


def test_spread_per_group_and_unit():
    rebake = {"footprint_groups": [[1, 7], [2, 7], [3, 9]],
              "units": [{"id": "unit:0", "members": [
                  {"id": "m0", "parts": [[1, 0], [2, 1], [3, 2]]}]}]}
    placement = {"splits": [{"placement": {"index": 0}, "bodies": [
        _body(10.0, [0]), _body(11.0, [1], anchor_reason="soft joined"), _body(40.0, [1], bridge_of=3), _body(5.0, [2]),
        _body(4.0, [5])]}]}
    shares = S.rigidity_shares(placement, rebake)
    assert sorted(shares) == [(7, "unit:0"), (9, "unit:0")]
    s = S.rigidity_summary(shares)
    assert (s["bodies"], s["multi"], s["over_05"], s["over_05_bodies"]) == (4, 1, 1, 2)
    assert s["over_2"] == 0 and s["declared_over_05"] == {"soft": 1, "long_connector": 1}
    assert s["declared"]["long_connector"] == 1
    assert s["worst"] == [(7, "unit:0", 2, 10.0, 11.0)]
