"""The route through a startup-refused apron is taxiway up to the stands
(``classify/throat``; owner RULINGS 2026-11-30i, GEML #2349)."""
from types import SimpleNamespace

from auto_patch_v2.classify import load_rules
from auto_patch_v2.classify.open_default import A1, A3, apron_witness
from auto_patch_v2.classify.roles import TAXI_FAMILY
from auto_patch_v2.classify.throat import REST_KEY, THROAT_KEY, split_throats
from auto_patch_v2.law import Law
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

RULES = load_rules()
LAW = Law.for_airport("GEML")               # ICAO: A/B 3 %, C-F 1.5 %
RUNWAY = box(-200, -30, 400, 0)
# a 20 m throat up from the runway into a 160 x 100 m stand apron
FACE = unary_union([box(0, 0, 20, 120), box(0, 120, 160, 220)])
ROUTE = LineString([(0, -15), (0, 125)])


def _run(letter="B", stands=((80, 180),), route=ROUTE, evid=None, taxi=()):
    chain = SimpleNamespace(id=1, line=route, letter=letter)
    scored = [(FACE, "apron", "pav1", None,
               {"startup_refused_corridor": 1.0} if evid is None else evid, True)]
    stats = split_throats(scored, TAXI_FAMILY, lambda _f: [chain], [RUNWAY], FACE,
                          STRtree([Point(p) for p in stands]), LAW, RULES)
    return scored, stats


def test_the_throat_is_a_junction_at_the_routes_letter():
    scored, stats = _run()
    assert stats["apron_throats"] == 1
    throat = [r for r in scored if r[1] == "junction"]
    rest = [r for r in scored if r[1] == "apron"]
    assert len(throat) == len(rest) == 1
    assert throat[0][3] == "B" and throat[0][4][THROAT_KEY] and throat[0][2] == "pav1"
    # the 17.25 m band (B 5.25 + shoulder 12) and the 2.75 m strip beside it
    assert abs(throat[0][0].area - (17.25 * 125 + 2.75 * 120)) < 30.0
    assert rest[0][4][REST_KEY] and rest[0][0].contains(Point(80, 180))
    # nothing is lost, and the two share the cut edge
    assert abs(throat[0][0].area + rest[0][0].area - FACE.area) < 0.1
    assert throat[0][0].intersection(rest[0][0]).length > 10.0


def test_a_letter_with_no_more_slope_than_the_apron_is_no_throat():
    for letter in ("C", "F", None):
        assert _run(letter)[1]["apron_throats"] == 0


def test_no_route_no_split():
    far = LineString([(300, -15), (300, 125)])
    assert _run(route=far)[1]["apron_throats"] == 0


def test_a_stand_abeam_the_route_stops_it():
    # stands all along the route: the route is at the stands, no throat
    row = tuple((15, y) for y in (20, 60, 100)) + ((80, 180),)
    assert _run(stands=row)[1]["apron_throats"] == 0


def test_only_a_startup_refused_cell_is_read():
    assert _run(evid={})[1]["apron_throats"] == 0


def test_a_cell_whose_throat_leads_to_no_stand_is_left_whole():
    scored, stats = _run(stands=((500, 500),))
    assert stats["apron_throats"] == 0 and scored[0][1] == "apron"


def test_the_rest_is_still_apron_where_no_stand_is_left_on_it():
    face = box(0, 0, 200, 20)                       # a lane: no lobe, no startup
    assert apron_witness(face, None, {"n_taxi": 1.0}, None, 0.0, RULES)[0] == A3
    assert apron_witness(face, None, {"n_taxi": 1.0, REST_KEY: 1.0}, None, 0.0,
                         RULES)[0] == A1
