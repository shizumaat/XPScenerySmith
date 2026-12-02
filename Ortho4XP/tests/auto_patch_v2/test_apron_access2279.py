"""APRON IS DECIDED BY AIRCRAFT ACCESS (owner RULINGS 2026-12-02b, PHLI
#2279; replaces lane lphlicls's 20 % share test).

The owner: "a small parking lot on the groundside of a hangar, has a
driveway connecting between it and the apron to allow cars and service
vehicles to drive onto the apron, but it's too narrow for aircraft. It
could be one piece of pavement include a massive apron, but because the
driveway is too narrow for aircraft, it's sliced at the airside frontage
line of the building and becomes a road and lot, leaving the front apron."

In the abstract: a letter-C taxiway (15 m, the airport's smallest code),
an apron along it, two hangars standing on the apron's far edge with a
driveway between them, and a lot behind.  Twins of
``classify/airside_edge._by_access`` and ``classify/reachability``."""
from __future__ import annotations

from auto_patch_v2.classify.airside_edge import airside_edge_flip
from auto_patch_v2.classify.reachability import (
    ACCESS_KEY,
    SERVICE_LANE_KEY,
    smallest_half_width,
    unreachable_aprons,
)
from auto_patch_v2.classify.rules import load_rules
from auto_patch_v2.law import Law
from auto_patch_v2.law.tables import role_side
from shapely.geometry import box
from shapely.ops import unary_union

LAW = Law.for_airport("SYNT")
RULES = load_rules()
TAXI = ["primary_parallel", "twy", box(0.0, 0.0, 400.0, 25.0), "C", {}, "taxi"]


def _final(lot):
    return [list(TAXI), ["apron", "apronA", box(0.0, 25.0, 400.0, 125.0), None, {}, "apron"],
            ["parking_lot", "lotB", lot, None, {"kind": "lot", "lot_evidence": "E3: 8 parked cars"},
             "lot"]]


def _behind(gap: float, front: float = 0.0):
    """The lot behind two hangars (x 100..300 on the apron's far edge,
    ``front`` m out from it), joined to the apron by a driveway ``gap`` m
    wide between them; with ``front`` the lot also holds that much apron in
    front of the hangars."""
    y0 = 125.0 + front
    drive = box(200.0 - gap / 2.0, y0, 200.0 + gap / 2.0, y0 + 20.0)
    parts = [drive, box(150.0, y0 + 20.0, 250.0, y0 + 80.0)]
    if front:
        parts.append(box(100.0, 125.0, 300.0, y0))
    return unary_union(parts)


def _roles(final):
    return {f[1]: f[0] for f in final}


def test_the_smallest_code_is_the_aircraft():
    assert smallest_half_width(LAW, ["D", "C", None, "F"]) == 7.5
    # 12-02c: never narrower than code B (10.5 m)
    assert smallest_half_width(LAW, ["D", "A"]) == 5.25
    assert smallest_half_width(LAW, ["B", "A"]) == 5.25
    assert smallest_half_width(LAW, [None]) == smallest_half_width(LAW, [])


def test_a_lot_behind_a_narrow_driveway_stays_a_lot():
    """12 m of driveway meets the apron end-on for 12 m: §27's edge alone
    would make the lot apron; an aircraft cannot get through."""
    final = _final(_behind(12.0))
    n, _r = airside_edge_flip(final, [], LAW, RULES)
    assert n == 0 and _roles(final)["lotB"] == "parking_lot"
    assert final[2][4][ACCESS_KEY] == 15.0


def test_a_wide_passage_stays_apron():
    final = _final(_behind(40.0))
    n, _r = airside_edge_flip(final, [], LAW, RULES)
    assert n == 1 and _roles(final)["lotB"] == "apron"


def test_one_shape_is_sliced_at_the_airside_frontage_line():
    """The lot holds 40 m of apron in front of the hangars (frontage line
    y = 165): that stays apron, the driveway and the lot go groundside."""
    cuts: dict = {}
    final = _final(_behind(12.0, front=40.0))
    airside_edge_flip(final, [], LAW, RULES, access_cuts=cuts)
    roles = _roles(final)
    assert roles["lotB"] == "parking_lot" and roles["lotB#apron1"] == "apron"
    apron = final[[f[1] for f in final].index("lotB#apron1")][2]
    lot = final[2][2]
    assert abs(apron.bounds[3] - 165.0) < 1.0           # cut on the frontage line
    assert lot.area > 0.95 * (12.0 * 20.0 + 100.0 * 60.0)
    assert abs(apron.area + lot.area - _behind(12.0, front=40.0).area) < 1.0
    assert list(cuts) == [2]


def test_a_lot_reached_only_across_a_fence_stays_a_lot():
    from auto_patch_v2.classify.fence_division import fence_band
    from shapely.geometry import LineString
    final = _final(_behind(40.0))
    fences = fence_band([("f1", LineString([(150.0, 125.5), (250.0, 125.5)]))], RULES)
    airside_edge_flip(final, [], LAW, RULES, fences=fences)
    assert _roles(final)["lotB"] == "parking_lot"


def test_a_born_apron_beyond_a_narrow_driveway_is_sliced():
    """The same shape drawn as ONE apron page: the reachability read slices
    it; the front stays apron, the lot behind goes groundside."""
    final = _final(_behind(12.0, front=40.0))
    final[2][0] = "apron"
    rep = unreachable_aprons(final, [], LAW, RULES, slice_beyond=True)
    assert rep["reach_sliced"] == 1
    assert final[2][0] == "apron" and abs(final[2][2].bounds[3] - 165.0) < 1.0
    beyond = [f for f in final if f[1].startswith("lotB#reach")]
    assert beyond and all(role_side(LAW, f[0]) == "groundside" for f in beyond)


def test_an_airside_service_lane_is_never_demoted():
    """12-02b (3): the lane along the retaining wall is no apron and no
    groundside -- reachability leaves it whatever room it has."""
    final = _final(_behind(12.0))
    final[2][0] = "apron"
    final[2][4] = {SERVICE_LANE_KEY: 1.0, "airside_edge_flip": 1.0}
    unreachable_aprons(final, [], LAW, RULES, slice_beyond=True)
    assert final[2][0] == "apron" and len(final) == 3


def test_an_island_apron_made_by_its_edge_alone_is_judged_for_reach():
    """(lphlicls, kept) ``classify/reachability``: an apron §27 made by its
    edge, cut off from the taxiways once the lot between them stays a lot,
    is pavement aircraft cannot reach; a born apron island is still the
    touch-chain ladder's."""
    taxi = box(0.0, 0.0, 400.0, 25.0)
    final = [["primary_parallel", "twy", taxi, "F", {}, "taxi"],
             ["apron", "apronA", box(0.0, 25.0, 400.0, 125.0), None, {}, "apron"],
             ["apron", "island", box(0.0, 300.0, 100.0, 400.0), None, {}, "apron"],
             ["apron", "flipped", box(100.0, 300.0, 200.0, 400.0), None,
              {"airside_edge_flip": 1.0}, "apron"]]
    rep = unreachable_aprons(final, [], Law.for_airport("ZZZZ"), RULES)
    roles = _roles(final)
    assert roles["apronA"] == "apron" and roles["island"] == "apron"
    assert role_side(LAW, roles["flipped"]) == "groundside"
    assert rep["reach_demoted"] == 1


def test_the_lane_along_the_wall_under_the_storey_is_an_airside_service_road():
    """12-02b (3), PHLI ``pav63#2``: the building's airside floor the knife
    cuts out of a unit's landside lot is the baggage-cart lane -- apron in
    every law (its level is right), labelled a service road, and its map
    region carries the mark to the patch."""
    import types

    from auto_patch_v2.classify.storey_edge import SERVICE_LANE_KIND, knife_storeys, storey_band
    from auto_patch_v2.planar.overlay import cell_region

    def part(x0, y0, x1, y1, base_y, feet=False):
        ring = ((y0, x0), (y0, x1), (y1, x1), (y1, x0))
        return types.SimpleNamespace(lon=0.5 * (x0 + x1), lat=0.5 * (y0 + y1), base_y=base_y,
                                     rings=(ring,), feet=((y0, x0, base_y),) if feet else (),
                                     line=False, scatter=False)

    def xy(lon, lat):
        return (lon, lat)

    unit = types.SimpleNamespace(members=[types.SimpleNamespace(parts=[
        part(100.0, -20.0, 140.0, -2.0, 0.0, feet=True), part(20.0, 0.0, 250.0, 60.0, 4.1)])])
    ap = types.SimpleNamespace(partition=types.SimpleNamespace(units=[unit]),
                               frame=types.SimpleNamespace(entry=lambda: xy),
                               dem=types.SimpleNamespace(z=lambda x, y: 46.0 + 4.6 * (y > 0)))
    final = [["apron", "apron0", box(-50.0, -100.0, 320.0, 0.0), None, {}, "apron"],
             ["parking_lot", "lot0", box(0.0, 0.0, 270.0, 100.0), None, {}, "parking_lot"]]
    band = storey_band(ap, LAW, [], final)
    cuts: dict = {}
    airside_edge_flip(final, [], LAW, RULES, storey=band, storey_cuts=cuts, to_xy=xy)
    knife_storeys(final, cuts, LAW, 1.0, band)
    lanes = [f for f in final[2:] if f[0] == "apron"]
    assert lanes and all(f[4][SERVICE_LANE_KEY] and f[5] == SERVICE_LANE_KIND for f in lanes)
    cell = types.SimpleNamespace(role="apron", ref=lanes[0][1],
                                 ring=list(lanes[0][2].exterior.coords),
                                 holes=[], code_number=None, code_letter=None, side="airside",
                                 evidence=lanes[0][4])
    assert cell_region(cell).service_lane and not cell_region(
        types.SimpleNamespace(**{**vars(cell), "evidence": {}})).service_lane
