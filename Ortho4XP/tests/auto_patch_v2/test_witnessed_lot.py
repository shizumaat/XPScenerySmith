"""#2279 PHLI (owner sim read 2026-12-02T14:08Z): A LOT ON A WITNESS IS NOT
AIRSIDE BY EDGE.  ``pav58`` ("parking6", eight of the pack's parked cars on
it, OSM roads inside) ran 779 m along the apron and §27 made it apron; the
owner: "pav58 is not apron, it's mostly groundside lot".  The roads beyond
it (``pav59``, ``dsf:pol27``) flipped only through it.  Twins of
``classify/airside_edge.witnessed_lot``."""
from __future__ import annotations

from auto_patch_v2.classify.airside_edge import (
    WITNESS_KEPT_KEY,
    airside_edge_flip,
    witnessed_lot,
)
from auto_patch_v2.classify.rules import load_rules
from auto_patch_v2.law import Law
from shapely.geometry import box

LAW = Law.for_airport("SYNT")
RULES = load_rules()


def _final(lot_role, lot_evid, long_m=400.0):
    """An apron, a lot ``long_m`` long meeting it along its 100 m end (a
    share of 100 / (2 x (100 + long_m)) of its perimeter), a road beyond."""
    x1 = 100.0 + long_m
    return [["apron", "pav1", box(0, 0, 100, 100), None, {}, "apron"],
            [lot_role, "pav2", box(100, 0, x1, 100), None,
             dict({"kind": "lot"}, **lot_evid), "lot"],
            ["groundside_pavement", "pav3", box(x1, 0, x1 + 30, 100), None,
             {"kind": "apron", "default_road": 1.0}, "apron"]]


def test_a_lot_on_any_witness_keeps_its_verdict_along_an_apron():
    for w in ("E1: amenity=parking covers 60%", "E2: OSM parking aisle 40 m inside",
              "E3: 8 parked cars on it"):
        final = _final("parking_lot", {"lot_evidence": w})
        n, _r = airside_edge_flip(final, [], LAW, RULES)
        assert (n, final[1][0]) == (0, "parking_lot"), w
        assert final[1][4][WITNESS_KEPT_KEY] >= RULES.lot.airside_edge_min_m


def test_the_road_beyond_a_witnessed_lot_is_not_reached_by_propagation():
    final = _final("parking_lot", {"lot_evidence": "E3: 8 parked cars on it"})
    airside_edge_flip(final, [], LAW, RULES)
    assert final[2][0] == "groundside_pavement"


def test_a_witnessed_lot_that_sits_against_airside_still_flips():
    """§37 (2)'s share: 100 m of a 400 m perimeter (25 %) is a lot SITTING
    against the apron -- it flips, witness or not (12c)."""
    final = _final("parking_lot", {"lot_evidence": "E3: 8 parked cars on it"}, long_m=100.0)
    airside_edge_flip(final, [], LAW, RULES)
    assert final[1][0] == "apron"


def test_a_lot_with_no_witness_still_flips_and_propagates():
    """12c's own case (LEMD shape 81) carried no witness: it flips, and the
    default road beyond it follows (12f's propagation)."""
    final = _final("parking_lot", {})
    n, _r = airside_edge_flip(final, [], LAW, RULES)
    assert final[1][0] == "apron" and final[2][0] == "apron" and n == 2


def test_only_a_lot_reads_the_witness():
    assert witnessed_lot("parking_lot", {"lot_evidence": "E3: 3 parked cars on it"})
    assert not witnessed_lot("parking_lot", {"lot_evidence": ""})
    assert not witnessed_lot("service_road", {"lot_evidence": "E3: 3 parked cars on it"})


def test_an_island_apron_made_by_its_edge_alone_is_judged_for_reach():
    """``classify/reachability`` (#2279 PHLI ``pav57``): an apron §27 made by
    its edge, cut off from the taxiways once the lot between them stays a
    lot, is pavement aircraft cannot reach; a born apron island is still the
    touch-chain ladder's."""
    from auto_patch_v2.classify.reachability import unreachable_aprons
    from auto_patch_v2.law.tables import role_side
    taxi = box(0.0, 0.0, 400.0, 25.0)
    final = [["primary_parallel", "twy", taxi, "F", {}, "taxi"],
             ["apron", "apronA", box(0.0, 25.0, 400.0, 125.0), None, {}, "apron"],
             ["apron", "island", box(0.0, 300.0, 100.0, 400.0), None, {}, "apron"],
             ["apron", "flipped", box(100.0, 300.0, 200.0, 400.0), None,
              {"airside_edge_flip": 1.0}, "apron"]]
    rep = unreachable_aprons(final, [], Law.for_airport("ZZZZ"), RULES)
    roles = {f[1]: f[0] for f in final}
    assert roles["apronA"] == "apron" and roles["island"] == "apron"
    assert role_side(LAW, roles["flipped"]) == "groundside"
    assert rep["reach_demoted"] == 1
