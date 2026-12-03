"""ISSUE #10 [HECA-5] — A UNIT'S CONTENTS RIDE THE UNIT (lane
``interiors10``).

Measured on the HECA placement plan at main 0bc1a0ce: of the 2,491
written bodies whose part ids the plan-wide §16g map puts in a footprint
unit, 180 stood more than 0.5 m off that unit's datum, 140 of them CARRIED
— 118 by §16c (7)'s contact cluster, whose senior footed body was a kerb,
a sidewalk or a neighbour's wall, 20 by §15's "rests on it".  The windows,
doors and glass of a terminal rendered at the sidewalk's level.

The seat itself (``contents_seat``, the unit carry) was deleted by the
grouping stage 3 (RULINGS 2026-12-02a V6: a body is the placement x group,
seated by its group's zero); the contents census stays.
"""
from __future__ import annotations

from auto_patch_v2.airport import placement_plan as PP

import test_v2jetways31 as J


def test_the_contents_census_reads_the_stages_own_unit_map(tmp_path, monkeypatch):
    """``contents_census`` reads ``SplitSet.plan_wide`` — the map the stage
    seated by — and the records' own anchors: the jetway and the terminal
    of the #31 twin are one unit at the pad, nobody is apart; a body moved
    3 m off the datum is counted under the rule its reason names."""
    import dataclasses as dc
    import os, sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "tools"))
    import contents_census as CC

    # stage 4: the terminal and its jetway are ONE footprint-view group (the
    # fixture's parts carry no height or ring for the view to read)
    plan = dc.replace(J._plan(tmp_path), footprint_groups=((0, 0), (1, 0), (2, 0)))
    # the census reads WRITTEN bodies: the jetway, riding the terminal kept
    # on the same point, would be kept with it (#2377 ``kept_rider``)
    from auto_patch_v2.airport import kept_rider
    monkeypatch.setattr(kept_rider, "keep_riders", lambda splits, *a, **k: splits)
    ss = PP.build_splits(plan, J._terrain(), (J._pad(),),
                         write=False, **J._args())
    assert ss.plan_wide
    c = CC.census_unit_levels(ss)
    assert c["bodies"] >= 2 and c["off"] == 0
    s0 = ss.splits[0]
    b0 = s0.bodies[0]
    moved = dc.replace(b0, anchor=dc.replace(
        b0.anchor, y_zero=b0.anchor.y_zero - 3.0,
        reason="carried by kerb.obj (rests on it)"))
    ss2 = dc.replace(ss, splits=(dc.replace(s0, bodies=(moved,) + s0.bodies[1:]),)
                     + ss.splits[1:])
    c2 = CC.census_unit_levels(ss2)
    assert c2["off"] == 1 and c2["off_gt_2m"] == 1
    assert c2["by_rule"] == {"carried": (1, 3.0)} or \
        abs(c2["by_rule"]["carried"][1] - 3.0) < 1e-9
    assert CC.census_unit_levels_lines(c2)[0].startswith("CONTENTS APART")
