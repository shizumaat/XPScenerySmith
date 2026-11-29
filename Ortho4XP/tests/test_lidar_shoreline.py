"""The lidar shoreline (#2328, docs/specs/lidar-shoreline-spec.md):
inside a 1 m band the lidar's own water edge replaces OSM's, at one
derivation site both coastline readers apply.  Synthetic grids at a 2 m
posting; OSM sea is every column >= 50 (the OSM line at column 50).
"""

from __future__ import annotations

import json
import os
import sys
import types

import numpy

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src")
)

import O4_Lidar_Shoreline as LS  # noqa: E402

N = 100
P = 2.0
COLS = numpy.tile(numpy.arange(N), (N, 1))
OSM_SEA = COLS >= 50
NEAR = numpy.abs(COLS - 50) * P <= LS.REACH_M
NONE = numpy.zeros((N, N), dtype=bool)


def _lidar(last_land_col, height=5.0):
    """Valid land up to ``last_land_col``, nodata (the sea) beyond."""
    valid = COLS <= last_land_col
    values = numpy.where(valid, height, -32768.0)
    return values, valid


def test_cliff_lidar_land_seaward_of_osm_turns_land():
    values, valid = _lidar(57)          # the cliff foot 16 m past OSM
    to_sea, to_land = LS._classify(values, valid, OSM_SEA, NEAR, NONE, P)
    assert not to_sea.any()
    assert to_land.sum() == N * 8 and to_land[:, 50:58].all()


def test_beach_lidar_sea_landward_of_osm_turns_sea():
    values, valid = _lidar(44)          # nodata starts 10 m inland of OSM
    to_sea, to_land = LS._classify(values, valid, OSM_SEA, NEAR, NONE, P)
    assert not to_land.any()
    assert to_sea[:, 45:50].all() and to_sea.sum() == N * 5


def test_zero_metre_valid_cells_are_sea():
    values, valid = _lidar(60)
    values[:, 45:61] = -0.3             # topobathy returns below 0 m
    to_sea, to_land = LS._classify(values, valid, OSM_SEA, NEAR, NONE, P)
    assert to_sea[:, 45:50].all() and not to_land.any()


def test_seam_beyond_reach_and_airport_keep_osm():
    values, valid = _lidar(10)          # lidar ends 80 m inland: beyond S
    to_sea, _ = LS._classify(values, valid, OSM_SEA, NEAR, NONE, P)
    assert not to_sea.any()             # a survey edge, not a shore
    values, valid = _lidar(30)          # lidar sea 40 m inland: inside S
    to_sea, _ = LS._classify(values, valid, OSM_SEA, NEAR, NONE, P)
    assert to_sea[:, 31:50].all() and to_sea.sum() == N * 19
    airport = numpy.zeros((N, N), dtype=bool)
    airport[:50, :] = True
    to_sea, _ = LS._classify(values, valid, OSM_SEA, NEAR, airport, P)
    assert not to_sea[:50].any() and to_sea[50:, 31:50].all()


def test_land_hole_and_pier_noise_do_not_move_the_shore():
    values, valid = _lidar(49)
    valid[40:45, 20:25] = False         # a nodata hole on land, closed
    values[~valid] = -32768.0
    valid[10:15, 70:75] = True          # a 100 m2 pier deck return
    values[10:15, 70:75] = 2.0
    to_sea, to_land = LS._classify(values, valid, OSM_SEA, NEAR, NONE, P)
    assert not to_sea.any() and not to_land.any()


def _sea_square():
    from shapely import geometry

    sea = geometry.box(0.5, 0.0, 1.0, 1.0)                # frame-touching
    island = geometry.box(0.7, 0.4, 0.8, 0.5)
    lagoon = geometry.box(0.1, 0.1, 0.2, 0.2)              # interior sea
    return sea.difference(island).union(lagoon)


def test_coastline_round_trip_rebuilds_the_sea():
    import O4_Vector_Map as VMAP

    sea = _sea_square()
    line = LS._sea_to_coastline(sea)
    rebuilt = VMAP.sea_area_from_coastline(line, 22, -160, False)
    assert rebuilt.symmetric_difference(sea).area < 1e-9


def test_apply_reads_the_product_and_rewrites_the_line(tmp_path, monkeypatch):
    import O4_Vector_Map as VMAP
    from shapely import geometry

    sea = geometry.box(0.5, 0.0, 1.0, 1.0)
    osm_line = LS._sea_to_coastline(sea)
    to_sea = geometry.box(0.49, 0.2, 0.5, 0.3)
    to_land = geometry.box(0.5, 0.6, 0.51, 0.7)
    product = {"key": "k", "to_sea": to_sea.wkb_hex,
               "to_land": to_land.wkb_hex}
    (tmp_path / LS.PRODUCT_NAME).write_text(json.dumps(product))
    monkeypatch.setattr(LS, "_band_key", lambda tile: ("vrt", "k"))
    tile = types.SimpleNamespace(lat=22, lon=-160, build_dir=str(tmp_path))
    line = LS.apply_lidar_shoreline(osm_line, tile)
    rebuilt = VMAP.sea_area_from_coastline(line, 22, -160, False)
    expected = sea.union(to_sea).difference(to_land)
    assert rebuilt.symmetric_difference(expected).area < 1e-9
    stale = types.SimpleNamespace(lat=22, lon=-160, build_dir=str(tmp_path))
    monkeypatch.setattr(LS, "_band_key", lambda tile: ("vrt", "other"))
    assert LS.apply_lidar_shoreline(osm_line, stale) is osm_line


def test_polygons_are_the_true_cells_simplified():
    grid = numpy.zeros((50, 50), dtype=bool)
    grid[10:20, 5:45] = True            # a 20 x 80 m strip
    grid[30, 30] = True                 # one 4 m2 speck: below 4 P^2, dropped
    step = P / LS.GEO.lat_to_m
    polygons = LS._polygons(grid, (0.0, step, 0.0, 0.0, 0.0, -step),
                            LS.GEO.lat_to_m ** 2, P)
    areas = sorted(p.area * LS.GEO.lat_to_m ** 2 for p in polygons.geoms)
    assert len(areas) == 1 and abs(areas[0] - 1600.0) < 40.0
