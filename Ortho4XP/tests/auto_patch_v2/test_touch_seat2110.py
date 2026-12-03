"""#2110 R3 (owner RULINGS 2026-11-16k/u/v; spec 2110-R3 §5 step 1):
touching buildings form ONE group moved by ONE rigid seat, at the LOWER.

Synthetic frames: square buildings in metres about one anchor, each body
its own placement record, every record logged as written
(``placement_file._cut_and_file``'s ``cut_log``) so the pass may re-cut.
The groups are the footprint view's (owner RULINGS 2026-12-02a, stage 2),
read over the synthetic plan unless a test hands its own relation.
"""
from __future__ import annotations

import math
import types

from auto_patch_v2.airport import anchor_rule as AR
from auto_patch_v2.airport import touch_seat as TS
from auto_patch_v2.airport.placement_record import Body, Split
from auto_patch_v2.model.rebake import Part

LA0, LO0 = 47.0, 13.0
LAW = TS._TouchLaw(touch_m=0.1, tol_m=0.05, min_share=0.10, walled_m=2.5)
SURFACE = 430.0


def _ll(x: float, y: float) -> tuple[float, float]:
    return (LA0 + y / 111132.0, LO0 + x / (111320.0 * math.cos(math.radians(LA0))))


def _ring(x0, y0, x1, y1):
    return tuple(_ll(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))


class _World:
    """A plan of one-member placements and their records."""

    def __init__(self):
        self.units: dict[str, list] = {}
        self.records: list[Split] = []
        self.pid = 0

    def body(self, name, box, zero, *, h=8.0, base=0.0, feet=True, frame="unit:1",
             merged_into="", reason="§16g unit", plate_kind="", line=False):
        """One body (one placement): plan ``box`` (x0, y0, x1, y1) metres,
        seated at ``zero``; returns its record index."""
        self.pid += 1
        la, lo = _ll((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        part = Part(self.pid, 0, la, lo, base, 1.0, (0, 0, 0, 0),
                    rings=(_ring(*box),), height_m=h, line=line)
        m = types.SimpleNamespace(id=f"dsf:{name}", resource=f"objects/{name}.obj",
                                  zero_y=0.0, plate_kind=plate_kind, parts=(part,))
        self.units.setdefault(frame, []).append(m)
        y0 = SURFACE - zero
        a = AR.Anchor(AR.BUILDING, la, lo, y0, reason, SURFACE, offset=(0.0, y0, 0.0))
        b = Body(0, AR.BUILDING, (0,), a, f"objects/{name}__b0.obj", pids=(self.pid,),
                 merged_into=merged_into, feet=((la, lo, zero),) if feet else ())
        self.records.append(Split(len(self.records), m.id, m.resource, "", la, lo, 0.0, (b,)))
        return len(self.records) - 1

    def run(self, law=LAW, fixed=None, plan_wide=None):
        plan = types.SimpleNamespace(units=[
            types.SimpleNamespace(id=k, members=tuple(v), anchor=(LA0, LO0), agl_m=0.0)
            for k, v in self.units.items()])
        if plan_wide is None:
            from auto_patch_v2.airport import footprint_view as FV
            from auto_patch_v2.law import Law
            plan_wide = FV.group_seats(FV.view(plan.units, Law.load()).group_of(), {})
        members = {m.id: m for v in self.units.values() for m in v}
        log = {i: (members[r.placement_id], True, frozenset(), None)
               for i, r in enumerate(self.records)}
        counts: dict = {}
        out, table = TS.seat_touching(self.records, plan, plan_wide, counts,
                                      law=law, fixed=fixed, cut_log=log, write=False)
        return out, table, counts


def _zero(rec):
    a = rec.bodies[0].anchor
    return round(a.surface_z - a.y_zero, 3)


def test_one_view_share_is_not_revoted_a_held_member_keeps_its_own_seat():
    """Stage 4 R1 (RULINGS 2026-12-02a), T-a: three touching buildings of
    ONE view group share, two at the share's rule zero 6.16 and one the Q5
    guard held at 5.63 -- the share stays at 6.16, the held member keeps
    5.63 (MMUN g208 sank 0.53 m to the lowest vote); the class is listed."""
    w = _World()
    a = w.body("a", (0, 0, 20, 20), 6.16)
    b = w.body("b", (20.05, 0, 40, 20), 6.16)
    c = w.body("c", (40.05, 0, 60, 20), 5.63)
    out, table, counts = w.run()
    assert [_zero(out[i]) for i in (a, b, c)] == [6.16, 6.16, 5.63]
    assert counts.get("touch_bodies_moved", 0) == 0
    assert "touch_groups_seat" not in counts and counts["touch_shares_seat"] == 1
    (row,) = table["groups"]
    assert row["share"] and row["class"] == "seat" and row["S"] == 0.53
    assert row["kept_low"] == row["kept_high"] == 0 and row["small_low"] == []
    assert all(x is y for x, y in zip(out, w.records, strict=True))


def test_two_shares_joined_by_a_carried_connector_still_seat_at_the_lower():
    """§1.3 (b): a connector carried with evidence joins its carrier's
    group; where that joins TWO view group shares the group is not one
    share and seats at its lower vote (16v)."""
    w = _World()
    a = w.body("a", (0, 0, 20, 20), 431.0)
    b = w.body("b", (40, 0, 60, 20), 431.6)
    sky = w.body("sky", (20.05, 5, 39.95, 10), 431.6, h=3.0, base=4.0, feet=False,
                 merged_into="objects/b__b0.obj",
                 reason="carried by objects/b__b0.obj (largest plan overlap)")
    pw = {1: ("fu:g1", 0.0), 2: ("fu:g2", 0.0), 3: ("fu:g1", 0.0)}
    out, _t, counts = w.run(plan_wide=pw)
    assert [_zero(out[i]) for i in (a, b, sky)] == [431.0, 431.0, 431.0]
    assert counts["touch_groups_seat"] == 1


def test_1_5_and_2_5_are_left_and_listed():
    """16v: 1-2 m is a case-by-case reading, over 2 m separate pads —
    neither moves; both are listed (the pads with the level each needs)."""
    w = _World()
    a = w.body("a", (0, 0, 20, 20), 431.0)
    b = w.body("b", (20.05, 0, 40, 20), 432.5)
    c = w.body("c", (100, 0, 120, 20), 431.0, frame="unit:2")
    d = w.body("d", (120.05, 0, 140, 20), 433.5, base=-0.5, frame="unit:2")
    out, table, counts = w.run()
    assert [_zero(out[i]) for i in (a, b, c, d)] == [431.0, 432.5, 431.0, 433.5]
    cls = {g["class"]: g for g in table["groups"]}
    assert cls["judge"]["S"] == 1.5 and cls["pads"]["S"] == 2.5
    assert sorted(z for _n, z in cls["pads"]["pads"]) == [430.5, 431.0]
    assert counts.get("touch_bodies_moved", 0) == 0


def test_a_fence_between_joins_nothing():
    """16u: "a fence does not join them" — a line part touches nothing (the
    two buildings stand 2 m apart: within a metre two solids are one group)."""
    w = _World()
    a = w.body("a", (0, 0, 20, 20), 431.0)
    w.body("fence", (20.0, 0, 22.0, 20), 431.3, h=2.0, line=True)
    b = w.body("b", (22.0, 0, 40, 20), 431.6)
    out, table, _c = w.run()
    assert (_zero(out[a]), _zero(out[b])) == (431.0, 431.6)
    assert not table["groups"]


def test_a_truck_under_a_canopy_is_vetoed():
    """§1.2: parts whose authored spans lie more than 1 m apart do not
    touch — a 3 m truck under a canopy 5 m up is not its group."""
    w = _World()
    t = w.body("truck", (5, 5, 10, 8), 431.0, h=3.0)
    hall = w.body("hall", (20.05, 0, 40, 20), 431.6, h=10.0)
    w.body("canopy", (0, 0, 20.05, 20), 431.6, h=1.0, base=5.0, feet=False)
    out, _t, _c = w.run()
    assert (_zero(out[t]), _zero(out[hall])) == (431.0, 431.6)


def test_fixed_kinds_are_never_moved():
    """§1.3 FIXED: a plate member and a gated frame keep their seats; a
    group needs a non-fixed partner."""
    w = _World()
    w.body("a", (0, 0, 20, 20), 431.0)
    p = w.body("plate", (20.05, 0, 40, 20), 431.6, plate_kind="wall_top")
    w.body("c", (100, 0, 120, 20), 431.0, frame="unit:2")
    d = w.body("d", (120.05, 0, 140, 20), 431.6, frame="unit:2")
    out, _t, counts = w.run(fixed=TS.Fixed(frames={"unit:2": "open_frame"}))
    assert (_zero(out[p]), _zero(out[d])) == (431.6, 431.6)
    assert counts["touch_fixed_plate_wall_top"] == 1
    assert counts["touch_fixed_open_frame"] == 2


def test_no_touch_no_change():
    """No moved body: the records come back as they were."""
    w = _World()
    w.body("a", (0, 0, 20, 20), 431.0)
    w.body("b", (30, 0, 50, 20), 431.6)
    out, table, counts = w.run()
    assert all(x is y for x, y in zip(out, w.records, strict=True))
    assert not table["groups"] and not counts


def test_a_shared_file_name_is_read_in_its_riders_frame():
    """One file is shared by every placement baking the same offset (KDEN's
    escalators): a rider follows the carrier OF ITS FRAME, never a body of
    another frame that happens to bake the same file."""
    w = _World()
    w.body("a", (0, 0, 20, 20), 431.0)
    w.body("b", (20.05, 0, 40, 20), 431.6)
    w.body("b2", (200, 0, 220, 20), 431.6, frame="unit:2")
    import dataclasses
    i = len(w.records) - 1
    rec = w.records[i]
    w.records[i] = dataclasses.replace(rec, bodies=(dataclasses.replace(
        rec.bodies[0], new_resource="objects/b__b0.obj"),))
    r = w.body("sign", (260, 0, 261, 1), 433.6, feet=False, frame="unit:2",
               merged_into="objects/b__b0.obj",
               reason="carried by objects/b__b0.obj (nearest footed body of the unit)")
    out, _t, _c = w.run()
    assert _zero(out[r]) == 433.6
    assert out[r].bodies[0].merged_into == "objects/b__b0.obj"
