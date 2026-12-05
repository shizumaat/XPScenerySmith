"""THE LOWER LEVEL OF A STEPPED UNIT'S PAD (owner RULINGS 2026-10-19ai, #809;
``planar/low_level``): a held pad whose pack unit carries parts a storey
under its frontage level is split into its high block, a lower level
``<ref>/p1`` over those parts and the riser strip between."""
from __future__ import annotations

import types

import pytest
from auto_patch_v2.law import Law
from auto_patch_v2.model.planar import plane_of, plane_origin_ref
from shapely.geometry import box


def _part(x0, y0, x1, y1, base_y):
    ring = ((y0, x0), (y0, x1), (y1, x1), (y1, x0))      # (lat, lon) = (y, x)
    return types.SimpleNamespace(lon=0.5 * (x0 + x1), lat=0.5 * (y0 + y1), base_y=base_y,
                                 rings=(ring,), feet=(), line=False)


def _stepped(x, y):
    """KATL's ground: a storey down landside (y < 85) of the apron's."""
    return 289.5 if y < 85.0 else 301.2


def _airport(parts, ground=_stepped):
    unit = types.SimpleNamespace(members=[types.SimpleNamespace(parts=parts)])
    return types.SimpleNamespace(
        partition=types.SimpleNamespace(units=[unit]),
        frame=types.SimpleNamespace(entry=lambda: (lambda lon, lat: (lon, lat))),
        dem=types.SimpleNamespace(z=ground))


@pytest.fixture(scope="module")
def law():
    return Law.load(ruleset="faa")


P = box(0.0, 0.0, 200.0, 100.0)          # the held pad; the apron north of it
AIR = box(0.0, 100.0, 200.0, 130.0)
FRONT = [_part(10.0 + 40.0 * i, 92.0, 40.0 + 40.0 * i, 100.0, 0.0) for i in range(4)]


def test_the_object_stage_folds_the_lower_level_into_its_block():
    assert plane_of("building31/b0/p1") == ("building31/b0", 1)
    assert plane_origin_ref("building31/b0/p1") == "building31/b0"
    assert plane_origin_ref("building31/b0/p1#strip") == "building31/b0"
    assert plane_origin_ref("building31/b0") == "building31/b0"
    assert plane_origin_ref("unit/p1/b2") == "unit/p1/b2"     # a block inside a plane pad


def test_the_bending_skips_the_riser():
    """The riser between a block and its lower level is a declared step:
    ``solve/wall_cut`` cuts every triangle edge from a lower-level vertex
    to a strip vertex off that level, and nothing else."""
    from auto_patch_v2.solve.wall_cut import wall_cut_edges
    F = types.SimpleNamespace
    faces = {0: F(ref="b/b0", ring=(0, 1), holes=()),
             1: F(ref="b/b0/p1#strip", ring=(1, 2, 3, 4), holes=()),
             2: F(ref="b/b0/p1", ring=(3, 4, 5), holes=())}
    planar = F(faces=faces, ring_vertices=lambda r: tuple(r), road_terrace={})
    tris = [(1, 2, 3), (2, 3, 4), (3, 4, 5), (0, 1, 2)]
    assert wall_cut_edges(planar, tris) == frozenset({(1, 3), (2, 3), (2, 4)})


def test_valid_area_reads_the_area_and_drops_the_precision_model():
    import shapely
    from auto_patch_v2.geom.valid_area import valid_area
    from shapely.geometry import Polygon
    bow = Polygon([(0, 0), (10, 0), (10, 10), (5, 5), (8, 10), (0, 10), (0, 0)])
    pinch = Polygon([(0, 0), (10, 0), (10, 10), (0, 10), (0, 5), (4, 4), (4, 6), (0, 5)])
    for g in (bow, pinch):
        v = valid_area(g)
        assert v.is_valid and v.geom_type in ("Polygon", "MultiPolygon")
        assert v.area > 0.0
    snapped = shapely.set_precision(box(0, 0, 3, 3), 0.5)
    assert shapely.get_precision(valid_area(snapped)) == 0.0
    ok = box(0, 0, 1, 1)
    assert valid_area(ok) is ok
    assert valid_area(None).is_empty


def test_the_lower_level_is_held_rigid_at_the_objects_lower_floor(monkeypatch, law):
    """#1141 (KATL east terminal): the lower level is a RIGID level tied
    to its block at the object's own lower floor, ``z = D + y_lo`` -- its
    own ground no longer chooses where in the storey it sits (it stood
    1.64 m over the floor and buried the roadway's towers)."""
    from auto_patch_v2.constraints import platform as CP
    from auto_patch_v2.model.registries import Registries
    monkeypatch.setattr(CP, "landing_vertices", lambda _p: {"b/p1": [1, 2, 3]})
    monkeypatch.setattr(CP, "datum_vertices", lambda _p, _l, **_k: {"b": 0})
    pm = types.SimpleNamespace(registries=Registries())
    pm.registries.landings["b/p1"] = {"kind": "low_level", "block": "b", "y_lo": -13.029,
                                      "y_hi": -3.0, "ground_z": 289.5}
    rows = CP.landing_rows(pm, law)
    assert len(rows) == 6                                   # two per vertex, no own-ground row
    for r in rows:
        (v, cv), (d, cd) = r.terms
        assert d == 0 and cv == -cd
        assert r.hi == pytest.approx(-13.029 * cv)          # z_v - D = y_lo, both ways


def _way(pts, **tags):
    return types.SimpleNamespace(points=tuple(pts), tags={"highway": "secondary", **tags})


def test_a_piece_a_kept_floor_cuts_off_the_frontage_is_the_level(law):
    """§19 S2: a piece of the host the level and another floor's ground (a
    road kept at the main floor) cut off from the airside frontage grows
    into the level (``low_level._with_orphans``)."""
    from auto_patch_v2.geom.valid_area import valid_area
    from auto_patch_v2.planar.low_level import _with_orphans
    Pd = box(0.0, 0.0, 100.0, 100.0)
    air = box(-40.0, 0.0, 0.0, 100.0)                    # the hall's airside frontage
    L = box(60.0, 0.0, 100.0, 100.0)                     # the garage
    road = box(30.0, 0.0, 40.0, 100.0)                   # kept at the main floor
    grown = _with_orphans(L, Pd, air, road, 2.0, 3.0, 0.5, True)
    aisle = box(43.0, 5.0, 57.0, 95.0)                   # between road and garage
    assert grown.intersection(aisle).area > 0.95 * aisle.area
    assert grown.intersection(road).area < 1e-6
    assert grown.intersection(box(0.0, 0.0, 28.0, 100.0)).area < 1e-6  # the hall side stays
    same = _with_orphans(L, Pd, air, None, 2.0, 3.0, 0.5, True)
    assert valid_area(same).intersection(aisle).area < 1e-6  # no kept floor: one block
