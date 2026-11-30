"""lkden5 (owner KDEN 2026-11-18T01:11Z): a ROAD OVERPASS deck warps too —
held over the road it spans, its landing end graded (``deck_profile``)."""
from __future__ import annotations

from types import SimpleNamespace as NS

from auto_patch_v2.airport import deck_profile as DP

OVERPASS = ("airside deck on the road beneath the overpass 1627.91..1631.25 over 30 "
            "stations (its zero on the road, y +0.00; RULINGS 2026-10-30f (5)): flush "
            "at zero 1630.20 (RULINGS 2026-10-22n; was: low-side foot)")
AIRSIDE = ("airside deck on the solved airside surface at its end lines 101.20 / 101.30 "
           "(RULINGS 2026-10-22n)")


def _piece(reason, cls="deck", stations=((39.0, -104.0), (39.0001, -104.0)), zero=1630.2,
           key=(0, 0), name="deck.obj", member=None):
    body = NS(body_class=cls, anchor=NS(reason=reason), elevated=False, geom_pts=(),
              merged_into=None, band=None)
    return DP._Piece(key, "unit:1", name, zero, [], True, False, body,
                     member or NS(plate_stations=stations))


def test_an_overpass_deck_is_a_group_of_its_own():
    groups = DP._groups([_piece(OVERPASS)], walled_m=2.0)
    assert list(groups) == ["unit:1|overpass:0"]


def test_an_overpass_placement_moves_as_one_group():
    """lkden7: the deck and its pier bodies (one placement) are ONE group,
    its crossing read once; another placement's deck is its own."""
    m = NS(plate_stations=((39.0, -104.0), (39.0001, -104.0)))
    ps = [_piece(OVERPASS, key=(0, 0), name="deck.obj", member=m),
          _piece(OVERPASS, key=(0, 1), name="pier.obj", member=m),
          _piece(OVERPASS, key=(1, 0), name="other.obj")]
    groups = DP._groups(ps, walled_m=2.0)
    assert groups == {"unit:1|overpass:0": [0, 1], "unit:1|overpass:1": [2]}
    xy = lambda la, lo: ((lo + 104.0) * 85000.0, (la - 39.0) * 111000.0)  # noqa: E731
    assert len(DP._crossing_nodes(ps, [0, 1], xy)) == 1


def test_a_body_the_overpass_seat_placed_is_overpass_seated_whatever_its_class():
    assert DP._overpass_seated(_piece(OVERPASS, cls="other"))
    assert not DP._is_overpass(_piece(OVERPASS, cls="other"))
    assert not DP._overpass_seated(_piece(AIRSIDE))


def test_an_overpass_is_not_refused_as_an_airside_deck_but_class_a_still_is():
    assert DP._refusal([_piece(OVERPASS)], [0]) == ""
    assert DP._refusal([_piece(AIRSIDE)], [0]) == "airside_deck"


def test_no_stations_no_overpass_group():
    assert DP._groups([_piece(OVERPASS, stations=())], walled_m=2.0) == {}


def test_the_crossing_holds_the_zero_over_the_road_stations():
    xy = lambda la, lo: ((lo + 104.0) * 85000.0, (la - 39.0) * 111000.0)  # noqa: E731
    (node,) = DP._crossing_nodes([_piece(OVERPASS)], [0], xy)
    d, geom, c = node
    assert d == 0.0 and c == -1
    assert geom.contains(geom.centroid)
    assert geom.bounds[3] - geom.bounds[1] >= 11.0      # the two stations, 11 m apart


def test_a_building_of_roofs_and_glass_is_no_deck_and_a_deck_takes_its_group():
    """#2349 (RULINGS 2026-11-18h (1)/(3)): a connected group whose elevated
    pieces are a building's roofs, glass and standing walls seats straight; one
    of class ``deck`` among them, or no standing wall, keeps it a deck."""
    reason = "one connected group fu:1:8 at 52.14 (RULINGS 2026-10-22o/q); was: x"
    roofs = [_piece(reason, cls="other", key=(0, k), name=f"roof{k}.obj") for k in range(2)]
    for p in roofs:
        p.body.elevated = True
        p.walled = False
    assert DP._groups(roofs, walled_m=2.0) == {"unit:1|fu:1:8": [0, 1]}
    roofs[0].walled = True
    assert DP._groups(roofs, walled_m=2.0) == {}
    deck = _piece(reason, cls="deck", key=(0, 2), name="deck.obj")
    assert DP._groups([*roofs, deck], walled_m=2.0) == {"unit:1|fu:1:8": [0, 1, 2]}
