"""RULINGS 2026-11-30h (#2348): a tunnel mouth HUNG from its scene's datum --
its foot, opening and back plates read off its own headwall
(``airport/hung_face``); the ground behind it welds to the plates, the strip
and a road crossing its top run on to them (``constraints/mouth_back``,
``planar/entrance_skirt``, ``planar/mouth_strip``).  Synthetic mouth: the
bore runs +x, the headwall at x = 0, the scene's zero 10 m over its top."""
from __future__ import annotations

import types

import numpy as np
import pytest
from auto_patch_v2.airport.hung_face import hung_face
from auto_patch_v2.airport.trench_objects import _decked_bores, _ground_ahead
from auto_patch_v2.constraints.mouth_back import back_pins, road_climb, strip_rows
from auto_patch_v2.geom.plates import plates_plan, plates_z
from auto_patch_v2.law import Law
from auto_patch_v2.model.structures import SKIRT_ROLE
from auto_patch_v2.planar.entrance_skirt import BACK_REF, back_road_zone, mouth_back, skirt_refs
from auto_patch_v2.planar.mouth_opening import halves_with_road
from auto_patch_v2.planar.mouth_strip import mouth_strips
from shapely.geometry import LineString, Polygon, box

INTO = (1.0, 0.0)
ZERO = 54.0


@pytest.fixture(scope="module")
def law():
    return Law.for_airport("ZZZZ")


def _quad(a, b, c, d):
    return [(a, b, c), (a, c, d)]


def _mouth(top=-10.0, foot=-18.0, half=5.0, plate_top=None, plate_drop=0.0, wing_foot=-20.0):
    """An arch drawn closed (the wall runs foot to top across the opening,
    its leg vertices at +-half), a plate 6 m deep behind it, a wing falling
    from the headwall's end to ``wing_foot``.  Corners as ``(x, y, height)``."""
    plate_top = top if plate_top is None else plate_top
    w = half + 1.0
    tris = []
    for y0, y1 in ((-w, -half), (-half, half), (half, w)):
        tris += _quad((0.0, y0, foot), (0.0, y1, foot), (0.0, y1, top), (0.0, y0, top))
    tris += _quad((0.0, -w, plate_top), (6.0, -w, plate_top - plate_drop),
                  (6.0, w, plate_top - plate_drop), (0.0, w, plate_top))
    # the wing: its wall falls out along the ramp, its bank slopes 1:1
    tris += _quad((0.0, w, foot), (-8.0, w + 8.0, wing_foot),
                  (-8.0, w + 8.0, wing_foot + 1.0), (0.0, w, top))
    tris += [((0.0, w, top), (-8.0, w + 8.0, wing_foot + 1.0), (6.0, w + 8.0, top - 8.0))]
    pts = [p for t in tris for p in t]
    # OBJ8: x east, y up, z south (heading 0)
    v = np.array([(x, h, -y) for x, y, h in pts], float)
    t = np.arange(len(pts)).reshape(-1, 3)
    g = types.SimpleNamespace(vertices=v, solid=t)
    return types.SimpleNamespace(xy=(0.0, 0.0), heading_deg=0.0), g


def test_the_foot_is_the_jambs_never_the_wings_lowest_vertex(law):
    o, g = _mouth()
    h = hung_face(o, g, (0.0, 0.0), INTO, 10.0, law)
    assert h.foot_y == pytest.approx(-18.0) and h.top_y == pytest.approx(-10.0)
    assert h.width_m == pytest.approx(10.0)
    assert sorted(e[1] for e in h.edges) == pytest.approx([-5.0, 5.0])
    assert h.front.bounds[2] - h.front.bounds[0] < 0.2          # at the wall, jamb to jamb
    assert h.front.bounds[1] == pytest.approx(-5.0, abs=0.1)


def test_the_back_is_the_level_plate_never_the_wings_bank(law):
    o, g = _mouth()
    h = hung_face(o, g, (0.0, 0.0), INTO, 10.0, law)
    assert plates_plan(h.plates).area == pytest.approx(6.0 * 12.0, rel=0.01)
    assert plates_z(h.plates, (6.0, 0.0)) == pytest.approx(-10.0)
    # the plate slopes: its own level at each point, the nearest beyond it
    o, g = _mouth(plate_drop=0.3)
    h = hung_face(o, g, (0.0, 0.0), INTO, 10.0, law)
    assert plates_z(h.plates, (3.0, 0.0)) == pytest.approx(-10.15)
    assert plates_z(h.plates, (20.0, 0.0)) == pytest.approx(-10.3)


@pytest.mark.parametrize("kw", [
    dict(top=0.0, foot=-8.0),                   # flush with its zero: 2026-11-06c (3)'s face
    dict(top=1.2, foot=-8.0),                   # a coping over its zero (EGLL)
    dict(plate_drop=2.0),                       # steeper than a road on it may be: a bank
    dict(plate_top=-12.5),                      # a floor plate, not the cover
    dict(half=1.5),                             # no opening a lane wide
    dict(foot=-11.0, wing_foot=-11.5),          # no wall's height
])
def test_no_hung_mouth(law, kw):
    o, g = _mouth(**kw)
    assert hung_face(o, g, (0.0, 0.0), INTO, 10.0, law) is None


def test_the_road_in_front_is_read_out_from_the_face(law):
    o, g = _mouth()
    h = hung_face(o, g, (0.0, 0.0), INTO, 10.0, law)
    assert _ground_ahead(h, INTO, 10.0, lambda x, y: 30.0 + x) == pytest.approx(24.5, abs=0.2)


def test_a_bore_the_pack_decks_is_a_bridge(law, monkeypatch):
    from auto_patch_v2.airport import trench_objects as to
    way = types.SimpleNamespace(id=-7, points=[(0.0, 0.0), (100.0, 0.0)])
    for share, want in ((0.4, False), (0.6, True)):
        monkeypatch.setattr(to, "solids_over", lambda *_a, s=share: (
            lambda region: region.intersection(box(0.0, -50.0, 100.0 * s, 50.0))))
        assert _decked_bores([way], [], None, law)(-7) is want


def test_the_ramp_spans_the_opening_and_the_road_beside_it():
    axis = LineString([(0.0, 0.0), (-50.0, 0.0)])
    assert halves_with_road(axis, ((0.0, -4.0), (0.0, 6.0)), 3.5) == pytest.approx((4.0, 6.0))
    # the mapped road 0.4 m beside the jamb: the opening to its far edge, the
    # road by its own half width
    assert halves_with_road(axis, ((0.0, 0.4), (0.0, 10.5)), 3.5) == pytest.approx((3.5, 10.5))


# ── the map: a runway edge at x = 60, the plates x 0..6 at 44.0 ─────────────

PLATES = (((0.0, -6.0, 44.0), (6.0, -6.0, 44.0), (6.0, 6.0, 44.0)),
          ((0.0, -6.0, 44.0), (6.0, 6.0, 44.0), (0.0, 6.0, 44.0)))


def _map():
    """Vertices: 0-3 the level piece, 4 a strip vertex half way, 5 a strip
    vertex beside the shadow, 6/7 the runway edge, 8/9 a road off the piece."""
    xy = {0: (1.6, -6.0), 1: (6.0, -6.0), 2: (6.0, 6.0), 3: (1.6, 6.0), 4: (33.0, 0.0),
          5: (33.0, 30.0), 6: (60.0, -40.0), 7: (60.0, 40.0), 8: (12.0, 40.0), 9: (6.0, 26.0)}
    tn = types.SimpleNamespace(mouth_back=PLATES, axis=((0.0, 0.0), (-30.0, 0.0)),
                               entrance_skirt=(44.0, BACK_REF + "t", "entrance_bank:t"))
    faces = {0: ("object_pad", BACK_REF + "t", (0, 1, 2, 3)), 1: ("graded_strip", "z", (4, 5, 1)),
             2: ("runway", "15/33", (6, 7)), 3: ("service_road", "small_roads:-1", (2, 8, 9))}
    fs = {k: types.SimpleNamespace(id=k, role=r, ref=ref, ring=ring, holes=(), side=None)
          for k, (r, ref, ring) in faces.items()}
    vs = {v: types.SimpleNamespace(xy=p, incident_faces=tuple(
        k for k, f in fs.items() if v in f.ring)) for v, p in xy.items()}
    return types.SimpleNamespace(vertices=vs, faces=fs, structures=(tn,),
                                 ring_vertices=lambda ring: list(ring)), tn


def test_the_level_piece_stands_on_the_plates(law):
    pm, tn = _map()
    got: dict = {}
    vf = {v: x.incident_faces for v, x in pm.vertices.items()}
    n = back_pins(pm, law, tn, (0, 1, 2, 3), vf,
                  lambda v, z, src, senior=False: got.__setitem__(v, (z, senior)), ())
    assert n == 4 and set(got.values()) == {(44.0, True)}
    pm.faces[2].ring = (6, 7, 2)                # the pavement carries it: airside is king
    pm.vertices[2].incident_faces += (2,)
    got.clear()
    assert back_pins(pm, law, tn, (0, 1, 2, 3), {v: x.incident_faces for v, x in
                                                 pm.vertices.items()},
                     lambda v, z, src, senior=False: got.__setitem__(v, z), ()) == 3
    assert 2 not in got


def test_the_strip_runs_uninterrupted_to_the_back(law):
    pm, tn = _map()
    tol = float(law.tables.structures.placement.split_tol_m)
    rows = {r.follows: r for r in strip_rows(pm, law, tn, ())}
    assert 4 in rows and 5 not in rows          # in the plates' reach along the bore only
    r = rows[4]
    z = {6: 45.0, 7: 45.0}
    # the line from the runway's edge (45.0 at x = 60) to the plates (44.0 at 6)
    floor = r.lo - sum(c * z[v] for v, c in r.terms if v != 4)
    assert floor == pytest.approx(44.0 + (33.0 - 6.0) / 54.0 - tol) and r.hi is None


def test_a_road_over_the_mouth_climbs_to_it(law):
    pm, _tn = _map()
    g = float(law.tables.structures.tunnel.ramp_max_grade)
    level, governed = road_climb(pm, law)
    assert level[9] == pytest.approx(44.0 - g * 20.0, abs=1e-3)
    assert {0, 1, 2, 3} <= governed and 4 in governed and 8 not in governed
    pm.structures = ()
    assert road_climb(pm, law) == ({}, frozenset())


def test_the_level_piece_is_the_plates_clear_of_the_ramp_and_the_pavement():
    pin = types.SimpleNamespace(back=PLATES)
    ramp = box(-30.0, -5.0, 0.0, 5.0)
    paved = types.SimpleNamespace(side="airside", role="apron", ref="a")
    core, bank, top = mouth_back(pin, ramp, [paved], [box(5.0, -20.0, 50.0, 20.0)], 1.6)
    assert bank.is_empty and top == 44.0
    assert core.bounds == pytest.approx((1.6, -6.0, 5.0, 6.0), abs=0.01) \
        or core.area == pytest.approx(5.0 * 12.0 - 1.6 * 12.0, rel=0.05)
    assert skirt_refs("t", True)[0] == BACK_REF + "t"


def test_the_strip_between_the_zone_and_the_road_is_one_ground(law):
    back = box(0.0, -6.0, 6.0, 6.0)
    cell = types.SimpleNamespace(ref=BACK_REF + "t")
    zone, step = back_road_zone([cell], [back], law)
    assert step > 0.0 and zone.contains(box(0.0, -10.0, 15.0, 10.0))
    road, strip = box(6.0, -40.0, 12.0, 40.0), box(14.5, -40.0, 60.0, 40.0)
    got = mouth_strips(zone, 3.0, [strip], [road], [road, strip, back], 0.01)
    assert len(got) == 1
    gap = got[0][1]
    assert gap.bounds[0] == pytest.approx(12.0) and gap.bounds[2] == pytest.approx(14.5)
    assert mouth_strips(None, 3.0, [strip], [road], [], 0.01) == []
    # no zone behind it: the road's outer side is no strip
    assert mouth_strips(zone, 3.0, [], [road], [road], 0.01) == []


def test_the_level_pieces_of_the_map():
    from auto_patch_v2.model.mouth_back import level_pieces
    pm, tn = _map()
    assert level_pieces(pm) == [(tn, frozenset({0, 1, 2, 3}))]
    assert pm.faces[0].role == SKIRT_ROLE
    assert Polygon([p[:2] for p in PLATES[0]]).area > 0.0
