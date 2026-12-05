"""#2324 (owner 2026-11-29T15:50Z): every apt.dat row-102 helipad is a pad
graded flat at its own level; the apron it fronts is airside, never a car
park (``model/helipad``, ``airport/load``, ``classify/sources``,
``constraints/helipad``)."""
from __future__ import annotations

import importlib
import math
import types

from auto_patch_v2.classify import sources as S
from auto_patch_v2.constraints import helipad as H
from auto_patch_v2.law import Law
from auto_patch_v2.model.airport import Surface
from auto_patch_v2.model.constraints import Diff, Linear
from auto_patch_v2.model.helipad import (
    HELIPAD_PREFIX,
    helipad_ring,
    helipad_surface,
    is_helipad_ref,
)
from shapely.geometry import Polygon
from shapely.strtree import STRtree

L = importlib.import_module("auto_patch_v2.airport.load")


def test_the_footprint_is_the_heading_turned_rectangle():
    ring = helipad_ring((100.0, 50.0), 90.0, 20.0, 10.0)
    p = Polygon(ring)
    assert p.exterior.is_ccw and abs(p.area - 200.0) < 1e-9
    minx, miny, maxx, maxy = p.bounds
    # heading 090: the LENGTH runs east-west
    assert (round(maxx - minx, 6), round(maxy - miny, 6)) == (20.0, 10.0)
    assert p.centroid.coords[0] == (100.0, 50.0)


def test_a_transparent_pad_grades_as_concrete_and_a_water_pad_mints_none():
    assert helipad_surface(15, L.normalise_surface) == Surface.CONCRETE
    assert helipad_surface(1, L.normalise_surface) == Surface.ASPHALT
    assert helipad_surface(13, L.normalise_surface) is None


def test_load_mints_one_pad_pavement_per_helipad():
    hp = types.SimpleNamespace(name="H29", lat=1.0, lon=2.0, heading_deg=0.0,
                               length_m=12.0, width_m=12.0, surface=15)
    wet = types.SimpleNamespace(**{**hp.__dict__, "name": "W", "surface": 13})
    apt = types.SimpleNamespace(helipads=(hp, wet))
    pads = L._helipad_pavements(apt, lambda lo, la: (lo * 10.0, la * 10.0))
    assert [p.id for p in pads] == [HELIPAD_PREFIX + "H29"]
    assert is_helipad_ref(pads[0].id) and pads[0].surface == Surface.CONCRETE
    assert abs(Polygon(pads[0].outer).area - 144.0) < 1e-9


def _rec(cls="lot", startups=0):
    return S.SourceRecord("pav55", "heli1", 1000.0, 12.0, 600.0, 600.0, 0.0, 0, 2, 0,
                          0.0, 0.0, startups, 0.0, 0.0, cls, "OSM road inside")


def test_a_page_a_helipad_touches_is_a_stand_never_a_car_park():
    rules = types.SimpleNamespace(cells=types.SimpleNamespace(on_tol_m=0.5))
    page = Polygon([(0, 0), (100, 0), (100, 12), (0, 12)])
    pads = [Polygon(helipad_ring((10.0, 18.0), 0.0, 12.0, 12.0)),   # touches the edge
            Polygon(helipad_ring((10.0, 60.0), 0.0, 12.0, 12.0))]   # far
    got = S._helipad_rung(_rec(), page, STRtree(pads), rules)
    assert (got.cls, got.startups, got.helipads) == ("open", 1, 1)
    # every face of a helipad's page is apron on a CERTAIN witness (A1)
    from auto_patch_v2.classify.open_default import A1, apron_witness
    assert apron_witness(page, got, {}, None, 0.0, None)[0] == A1
    assert "helipad" in got.reason
    # no pad: the record is the ladder's own
    assert S._helipad_rung(_rec(), page, None, rules).cls == "lot"
    far = Polygon([(0, 200), (10, 200), (10, 210), (0, 210)])
    assert S._helipad_rung(_rec(), far, STRtree(pads), rules).cls == "lot"


def _face(ref, role, ring):
    return types.SimpleNamespace(ref=ref, role=role, ring=ring, holes=())


def _verts(xy):
    return {v: types.SimpleNamespace(xy=p) for v, p in xy.items()}


def test_a_pad_with_no_vertex_of_its_own_states_no_row():
    """#2352: every vertex of the pad is the taxi family's too."""
    faces = {1: _face("helipad:H1", "apron", (1, 2, 3)),
             2: _face("pav3", "stub", (1, 2, 3))}
    pm = types.SimpleNamespace(faces=faces, ring_vertices=lambda ring: list(ring),
                               vertices=_verts({1: (0, 0), 2: (12, 0), 3: (12, 12)}))
    law = Law.for_airport("KASE")
    assert H._helipad_groups(pm, law) == {"helipad:H1": ()}
    assert H.helipad_level(pm, law, None) == []


def test_each_pad_is_its_own_plane_and_leaves_the_taxi_edge_out():
    faces = {1: _face("helipad:H1", "apron", (1, 2, 3, 4)),
             2: _face("helipad:H1#1", "apron", (4, 5, 6)),
             3: _face("helipad:H2", "apron", (7, 8, 9, 10)),
             4: _face("pav3", "stub", (9, 10, 11)),
             5: _face("pav4", "apron", (1, 2, 12))}
    xy = {1: (0, 0), 2: (12, 0), 3: (12, 12), 4: (0, 12), 5: (-6, 12), 6: (-6, 0),
          7: (100, 0), 8: (112, 0), 9: (112, 12), 10: (100, 12), 11: (106, 20),
          12: (6, -6)}
    pm = types.SimpleNamespace(faces=faces, ring_vertices=lambda ring: list(ring),
                               vertices=_verts(xy))
    law = Law.for_airport("KASE")
    assert H._helipad_groups(pm, law) == {"helipad:H1": (1, 2, 3, 4, 5, 6),
                                        "helipad:H2": (7, 8)}
    rows = H.helipad_level(pm, law, None)
    by = {}
    for r in rows:
        by.setdefault(r.source.inputs[0], []).append(r)
    # H1: 3 non-basis vertices x 2 coplanar rows + the 16-direction cone
    assert sum(isinstance(r, Linear) for r in by["helipad:H1"]) == 3 * 2 + 16
    # H2 is a chord (its taxi edge left out): one capped pair
    assert [type(r) for r in by["helipad:H2"]] == [Diff]
    assert all(r.source.ruling.startswith(H.RULING) for r in rows)
    assert H.RULING in law.tables.emit.design.hard_rulings
    assert H.STATS[H.GEN] == {"pads": 2, "vertices": 8}


def _solve_pad(ground_grade: float):
    """A 12 m pad (one diagonal, two faces) on ground falling at
    ``ground_grade`` along x: the hard pad rows with the ground as a
    least-squares target."""
    import numpy as np
    from scipy.optimize import LinearConstraint, minimize
    faces = {1: _face("helipad:H1", "apron", (1, 2, 3)),
             2: _face("helipad:H1#1", "apron", (1, 3, 4, 5))}
    xy = {1: (0.0, 0.0), 2: (12.0, 0.0), 3: (12.0, 12.0), 4: (0.0, 12.0), 5: (6.0, 6.0)}
    pm = types.SimpleNamespace(faces=faces, ring_vertices=lambda ring: list(ring),
                               vertices=_verts(xy))
    rows = H.helipad_level(pm, Law.for_airport("ZZZZ"), None)
    vs = sorted(xy)
    col = {v: i for i, v in enumerate(vs)}
    A, lo, hi = [], [], []
    for r in rows:
        a = np.zeros(len(vs))
        for v, c in r.terms:
            a[col[v]] += c
        A.append(a)
        lo.append(-np.inf if r.lo is None else r.lo)
        hi.append(np.inf if r.hi is None else r.hi)
    # the ground falls along x, with a 0.3 m bump at the pad's centre
    ground = np.array([100.0 - ground_grade * xy[v][0] + 0.3 * (v == 5) for v in vs])
    res = minimize(lambda z: float(((z - ground) ** 2).sum()), ground,
                   jac=lambda z: 2 * (z - ground), method="SLSQP",
                   constraints=[LinearConstraint(np.array(A), lo, hi)],
                   options={"ftol": 1e-16, "maxiter": 5000})
    z = dict(zip(vs, res.x, strict=True))
    P = np.array([[xy[v][0], xy[v][1], 1.0] for v in vs])
    coef, *_ = np.linalg.lstsq(P, res.x, rcond=None)
    planarity = float(np.abs(P @ coef - res.x).max())
    return z, planarity, float(np.hypot(coef[0], coef[1]))


def test_a_pad_on_a_steeper_slope_is_one_plane_tilting_at_most_the_cap():
    z, planarity, slope = _solve_pad(0.018)
    assert planarity < 1e-6                   # one plane: the bump at 5 is gone
    # tilts WITH the ground, to the cap (the 16-direction cone is inscribed:
    # along a cone direction it binds at cap * cos(pi / 16))
    assert 0.015 * math.cos(math.pi / 16) - 1e-6 <= slope <= 0.015 + 1e-6


def test_a_pad_on_flat_ground_stays_flat():
    z, planarity, slope = _solve_pad(0.0)
    assert planarity < 1e-6 and slope < 1e-6


def test_the_level_generator_is_registered():
    from auto_patch_v2 import constraints as C
    assert ("helipad_level", H.helipad_level) in C.GENERATORS


def test_an_apron_a_helipad_fronts_is_never_beyond_aircraft_reach():
    """The #808 reach read demotes pavement aircraft cannot TAXI to; a
    helicopter reaches its pad, and the apron the pad fronts, by air."""
    from auto_patch_v2.classify.reachability import unreachable_aprons
    from auto_patch_v2.classify.rules import load_rules
    from shapely.geometry import box

    law = Law.for_airport("ZZZZ")
    lot = box(90.0, 125.0, 310.0, 205.0).difference(box(100.0, 125.0, 300.0, 155.0))

    def final():
        return [["primary_parallel", "twy", box(0.0, 0.0, 400.0, 25.0), "F", {}, "taxi"],
                ["apron", "apronA", box(0.0, 25.0, 400.0, 125.0), None, {}, "apron"],
                ["apron", "lotB", lot, None, {}, "apron"]]
    bare = final()
    unreachable_aprons(bare, [], law, load_rules())
    assert bare[2][0] != "apron"                       # the #808 control
    pad = helipad_ring((200.0, 211.0), 0.0, 12.0, 12.0)   # touches lotB's far edge
    kept = final()
    unreachable_aprons(kept, [], law, load_rules(), helipads=[pad])
    assert kept[2][0] == "apron"
