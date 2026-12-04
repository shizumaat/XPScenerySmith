"""ONE ZERO PER GROUP, NOTHING AFTER IT (spec one-seat-mechanism-20261204
§6 A1; RULINGS 2026-12-04a/b/c/d): ``airport/one_zero`` and its wiring in
``placement_plan.build_splits``."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from auto_patch_v2.airport import anchor_rule as AR  # noqa: E402
from auto_patch_v2.airport import one_zero as OZ  # noqa: E402
from auto_patch_v2.airport import placement_plan as PP  # noqa: E402
from auto_patch_v2.airport.placement_record import Split  # noqa: E402
from auto_patch_v2.model.rebake import Member, Part, RebakePlan, Unit  # noqa: E402

from test_v2objsplit import _elev_args, _two_boxes  # noqa: E402


class _P:
    def __init__(self, seats):
        self.group_seats = seats


def test_published_group_seats_read_in_every_shape():
    """B1's ``group_seats`` (spec §5: ``GroupSeat {gid, z0, source}``) is
    read as dict rows, ``[gid, z0, source]`` rows or a ``gid -> z0`` map;
    an absent or unreadable table is no seat."""
    want = {"fu:g7": 12.5, "fu:g9": 3.0}
    for raw in ([{"gid": 7, "z0": 12.5, "source": "airside"}, {"gid": 9, "z0": 3.0}],
                [[7, 12.5, "airside"], [9, 3.0]],
                {7: 12.5, "9": {"z0": 3.0, "source": "median"}},
                {7: (12.5, "airside"), 9: 3.0}):
        got = OZ.published(_P(raw))
        assert {k: v.z0 for k, v in got.items()} == want
        assert all(v.source.startswith("published") for v in got.values())
    assert OZ.published(_P(None)) == {} and OZ.published(object()) == {}
    assert OZ.published(_P([{"gid": "x", "z0": 1.0}])) == {}


def _plan(units, groups):
    return RebakePlan(icao="TEST", pack_name="pack", pack_root="/nonexistent",
                      units=tuple(units), skipped=(), counts={},
                      footprint_groups=tuple(groups))


def _part(pid, lat, lon, base_y=0.0, foot_y=0.0, half=5.0):
    ml, mo = AR._m_per_deg(lat)
    return Part(pid=pid, comp=pid, lat=lat, lon=lon, base_y=base_y, area_m2=4 * half * half,
                box=(lat - half / ml, lon - half / mo, lat + half / ml, lon + half / mo),
                feet=((lat, lon, foot_y),), height_m=8.0)


def _member(i, parts, path=""):
    return Member(id=f"dsf:obj{i + 1}", resource=f"objects/m{i}.obj",
                  authored_path=str(path), live_path=str(path), heading_deg=0.0,
                  parts=tuple(parts))


def test_reduced_order_airside_then_dominant_frame():
    """Today's share zeros reduced to ONE per group: the airside share with
    the most contact feet wins; else the frame holding most of its parts."""
    ps = [_part(i, 40.0, -3.0) for i in range(5)]
    plan = _plan((Unit("u0", (40.0, -3.0), 0.0, (_member(0, ps[:3]),)),
                  Unit("u1", (40.0, -3.0), 0.0, (_member(1, ps[3:]),))),
                 [(i, 1) for i in range(5)])
    gw = {i: ("fu:g1", None) for i in range(5)}
    zeros = {"fu:g1|u0": (10.0, 0.0), "fu:g1|u1": (12.0, 0.0)}
    assert OZ.reduced(plan, gw, zeros, {}, {})["fu:g1"] == OZ.GroupSeat(10.0, "dominant")
    air = {"fu:g1|u1": (12.0, 4)}
    assert OZ.reduced(plan, gw, zeros, air, {})["fu:g1"] == OZ.GroupSeat(12.0, "airside")
    assert OZ.keyed(OZ.reduced(plan, gw, zeros, air, {})) == {"fu:g1|": (12.0, 0.0)}
    assert OZ.solo_keys(plan, gw) == set()


def test_an_isolated_share_seats_over_a_dominant_frame_only():
    """11-13y (5) via 12-04b (3): a group's isolated share keeps its
    lowest-foot zero over rule 3's dominant frame, never over an airside
    zero."""
    class _S:
        def __init__(self, pids, z):
            self.pids, self.anchor = frozenset(pids), AR.Anchor(
                AR.OTHER, 40.0, -3.0, 0.0, "isolated", z)
    ps = [_part(i, 40.0, -3.0) for i in range(5)]
    plan = _plan((Unit("u0", (40.0, -3.0), 0.0, (_member(0, ps[:3]),)),
                  Unit("u1", (40.0, -3.0), 0.0, (_member(1, ps[3:]),))),
                 [(i, 1) for i in range(5)])
    gw = {i: ("fu:g1", None) for i in range(5)}
    zeros = {"fu:g1|u0": (10.0, 0.0), "fu:g1|u1": (12.0, 0.0)}
    s = _S((3, 4), 11.5)
    iso = {3: s, 4: s}
    assert OZ.seats(plan, gw, zeros, {}, {}, isolated=iso)["fu:g1"] == \
        OZ.GroupSeat(11.5, "isolated")
    assert OZ.seats(plan, gw, zeros, {"fu:g1|u1": (12.0, 4)}, {},
                    isolated=iso)["fu:g1"].source == "airside"


def test_a_grouped_piece_rides_no_foreign_group():
    """12-04b (1): a carried piece whose group stands on the ground keeps
    only its own group's carriers (or ungrouped ones); a group that only
    rides keeps every carrier (spec section 7, riders)."""
    over = [("A", "a"), ("B", "b"), ("N", "n")]
    root = {"A": "fu:g1", "B": "fu:g2", "N": None}.get
    one = {"fu:g1"}
    counts: dict = {}
    assert OZ.own_group_carriers(over, "fu:g1", one, root, counts) == \
        [("A", "a"), ("N", "n")]
    assert counts == {"one_zero_foreign_carrier_refused": 1}
    assert OZ.own_group_carriers(over, "fu:g3", one, root) == over
    assert OZ.own_group_carriers(over, None, one, root) == over


def test_median_ground_reads_standing_parts_only():
    """12-04b (2)'s last rule: a group with no other zero stands at the
    median of ``ground - y`` over its STANDING parts' contact feet; a deck
    5 m up does not vote, and a group of only elevated parts gets none."""
    parts = (_part(0, 40.0, -3.0), _part(1, 40.0001, -3.0), _part(2, 40.0002, -3.0),
             _part(3, 40.0003, -3.0, base_y=5.0, foot_y=5.0),
             _part(4, 40.01, -3.0, base_y=5.0, foot_y=5.0))
    plan = _plan((Unit("u0", (40.0, -3.0), 0.0, (_member(0, parts),)),),
                 [(0, 1), (1, 1), (2, 1), (3, 1), (4, 2)])
    gw = {p: ("fu:g1", None) for p in range(4)} | {4: ("fu:g2", None)}
    got = OZ.median_ground(plan, gw, {"fu:g1", "fu:g2"},
                           lambda la, lo: 100.0 + (la - 40.0) * 1e4,
                           band_m=1.0, contact_tol_m=0.3, standing_m=0.5)
    assert set(got) == {"fu:g1"} and abs(got["fu:g1"].z0 - 101.0) < 1e-6


def test_tag_marks_a_routed_body_once():
    """A grouped body routed by class carries the census marker, once."""
    rec = Split(1, "dsf:obj1", "a.obj", "", 40.0, -3.0, 0.0, ())
    assert OZ.tagged(rec, "soft", lambda b: True) is rec
    reason = "carried by x" + OZ.OWN_SEAT.format(cls="long_connector",
                                                 why=OZ.CLASSES["long_connector"])
    assert OZ.tag_of(reason) == "long_connector" and OZ.tag_of("carried by x") == ""


def test_two_placements_of_one_group_on_two_terrains_take_one_zero(tmp_path):
    """12-04b (1): two placements on two rows (frames), one group, over
    ground 3 m apart -- each seated at its own ground before A1 -- stand at
    the group's ONE zero, and no pass after it moves either."""
    a_path, _t = _two_boxes(tmp_path, with_anim=False)
    ml, _mo = AR._m_per_deg(40.0)
    lat1 = 40.0 + 8.0 / ml
    plan = _plan((Unit("u0", (40.0, -3.0), 0.0, (_member(0, [_part(0, 40.0, -3.0)], a_path),)),
                  Unit("u1", (lat1, -3.0), 0.0, (_member(1, [_part(1, lat1, -3.0)], a_path),))),
                 [(0, 7), (1, 7)])

    def surface(lat, lon):
        return 100.0 if (lat - 40.0) * ml < 4.0 else 103.0
    ss = PP.build_splits(plan, surface, write=False, **_elev_args())
    zs = {round(float(b.anchor.surface_z) - float(b.anchor.y_zero), 6)
          for s in ss.splits for b in s.bodies}
    assert len(zs) == 1, zs
    assert ss.counts.get("one_zero_groups_median_ground") == 1
