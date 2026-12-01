"""The coast's rocks (#2351, RULINGS 2026-12-01a;
docs/specs/lidar-shoreline-spec.md section 6).  Synthetic 2 m grids; OSM
land is every column < 100, the sea beyond it."""

from __future__ import annotations

import json
import os
import sys
import types

import numpy
import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src")
)

import O4_Coast_Rocks as ROCKS  # noqa: E402
import O4_Lidar_Shoreline as LS  # noqa: E402

N = 400
P = 2.0
(ROWS, COLS) = numpy.mgrid[0:N, 0:N]
SEA = COLS >= 100
ZONE = numpy.abs(COLS - 100) * P <= LS.REACH_M
EVERYWHERE = numpy.ones((N, N), dtype=bool)
FAR = (200, 300)                            # 400 m offshore


def _coast(*lumps, sea_level=None):
    """Lidar: land at 10 m, nodata at sea (or ``sea_level``), and cones
    ``(row, col, height, slope)``."""
    values = numpy.where(SEA, -32768.0 if sea_level is None else sea_level,
                         10.0)
    for (row, col, height, slope) in lumps:
        cone = height - slope * P * numpy.hypot(ROWS - row, COLS - col)
        values = numpy.where(cone > 0.5, numpy.maximum(values, cone), values)
    return values, values != -32768.0


def _find(values, valid, survey=None, sea=SEA, zone=ZONE, extent=EVERYWHERE,
          islets=~EVERYWHERE):
    return ROCKS.find_rocks(values, valid, extent, survey, sea, zone, islets,
                            (P, P))


def test_a_steep_body_is_land_at_any_offshore_distance():
    (values, valid) = _coast((*FAR, 20.0, 1.0))
    (rock,) = _find(values, valid)
    assert rock["small"] and not rock["hole"].any()
    assert (rock["land"] == rock["body"]).all()
    assert rock["body"].sum() * P * P >= ROCKS.MIN_M2
    # only its footprint above 2.5 m: the low skirt is sand or surf
    assert values[rock["window"]][rock["land"]].min() > ROCKS.FOOT_M
    mask = numpy.zeros((N, N), dtype=bool)
    mask[rock["window"]] = rock["land"]
    (_, before) = LS._classify(values, valid, SEA, ZONE, P)
    (_, after) = LS._classify(values, valid, SEA, ZONE, P, mask)
    assert not before.any() and not after.any()      # 400 m: the reach holds


@pytest.mark.parametrize("what, lump", [
    ("a low-tide sand bank", (*FAR, 5.0, 0.05)),
    ("too low", (*FAR, 3.9, 0.2)),
    ("too small", (*FAR, 6.0, 1.0)),
])
def test_what_is_not_a_rock_keeps_the_reach(what, lump):
    for sea_level in (None, 0.2):
        assert _find(*_coast(lump, sea_level=sea_level)) == []


def test_ground_joined_to_the_coast_is_not_a_separate_body():
    (values, valid) = _coast((*FAR, 20.0, 1.0))
    pier = (numpy.abs(ROWS - FAR[0]) <= 2) & (COLS < FAR[1])
    values = numpy.where(pier & SEA, 6.0, values)
    assert _find(values, values != -32768.0) == []


def test_a_body_cut_by_the_survey_edge_is_not_known_to_be_separate():
    (values, valid) = _coast((*FAR, 20.0, 1.0))
    extent = COLS <= FAR[1]
    assert _find(values, valid & extent, extent=extent) == []


def _survey(*lumps):
    (values, valid) = _coast(*lumps)
    return numpy.where(valid, values, -8.0)


def test_a_hole_over_a_rock_takes_the_survey():
    (values, valid) = _coast()
    (rock,) = _find(values, valid, _survey((*FAR, 20.0, 1.0)))
    assert (rock["hole"] == rock["body"]).all() and rock["land"].any()
    # a smooth shoal in the same hole is not a rock
    assert _find(values, valid, _survey((*FAR, 5.0, 0.05))) == []
    # and without the survey there is nothing to know it by
    assert _find(values, valid, None) == []


def test_a_cliff_the_survey_draws_seaward_is_not_a_rock():
    """The survey's coast 24 m seaward of the lidar's, a strip of wet
    sand between: that strip is the survey's mainland, not a body."""
    (values, valid) = _coast()
    wet = (COLS >= 100) & (COLS < 104)
    values = numpy.where(wet, 0.8, values)
    survey = numpy.where(COLS < 112, 30.0 + 2.0 * (ROWS % 7), -8.0)
    assert _find(values, valid | wet, survey) == []


def test_lidar_stands_where_it_answers():
    lump = (*FAR, 20.0, 1.0)
    (values, valid) = _coast(lump)
    (rock,) = _find(values, valid, _survey((*FAR, 60.0, 1.0)))
    inside = valid[rock["window"]] & rock["body"]
    assert inside.any() and not rock["hole"][inside].any()
    # speckle inside it is no hole: under the rule's own 100 m2
    speckled = valid & ~((ROWS % 5 == 0) & (COLS % 5 == 0))
    (rock,) = _find(values, speckled, _survey(lump))
    assert not rock["hole"].any()


def test_a_mapped_islet_with_a_hole_stays_land():
    """OSM's islet, nodata in the lidar, inside the reach of valid ground:
    without the rock it turned to sea."""
    islet = numpy.hypot(ROWS - 200, COLS - 110) <= 8
    sea = SEA & ~islet
    (values, valid) = _coast()
    (rock,) = _find(values, valid, _survey((200, 110, 20.0, 1.0)), sea,
                    ZONE | islet)
    mask = numpy.zeros((N, N), dtype=bool)
    mask[rock["window"]] = rock["land"]
    (before, _) = LS._classify(values, valid, sea, ZONE, P)
    (after, _) = LS._classify(values, valid, sea, ZONE, P, mask)
    assert (before & islet).any() and not (after & mask).any()


def test_a_mapped_islet_keeps_its_height_however_smooth_it_reads():
    """Drawn because OSM maps it: points, but no land the lidar gives."""
    islet = numpy.hypot(ROWS - FAR[0], COLS - FAR[1]) <= 40
    (values, valid) = _coast((*FAR, 12.0, 0.15))
    assert _find(values, valid, sea=SEA & ~islet, zone=ZONE | islet) == []
    (rock,) = _find(values, valid, sea=SEA & ~islet, zone=ZONE | islet,
                    islets=islet)
    assert rock["small"]
    assert not rock["land"].any() and not rock["hole"].any()


def test_a_coast_without_a_rock_is_untouched(tmp_path, monkeypatch):
    """No rock, no row: the same two grids, the same product keys, the
    same identity, no mesh point, no height."""
    (values, valid) = _coast()
    assert _find(values, valid, _survey()) == []
    from shapely import geometry

    nothing = {"rings": [], "land": [], "fills": []}
    shore = (geometry.box(0.4, 0.4, 0.5, 0.5), geometry.MultiPolygon())
    (tile, written) = _ensured(tmp_path, monkeypatch, (*shore, nothing))
    assert sorted(written) == ["key", "to_land", "to_sea"]
    assert LS.fill_rock_holes(tile) == 0
    assert LS.insert_rock_points(None, tile) == 0


def _ensured(tmp_path, monkeypatch, product):
    monkeypatch.setattr(LS, "_band_key", lambda tile: ("band.vrt", "k"))
    monkeypatch.setattr(LS, "_derive", lambda tile, vrt: product)
    tile = types.SimpleNamespace(lat=10, lon=20, build_dir=str(tmp_path),
                                 custom_dem="")
    LS.ensure_lidar_shoreline(tile)
    return tile, json.loads(
        (tmp_path / LS.PRODUCT_NAME).read_text(encoding="utf-8"))


def test_only_what_a_patch_reads_moves_its_key(tmp_path, monkeypatch):
    """A rock that is only drawn better (mesh points) rebuilds no patch; a
    hole that took a height does."""
    from shapely import geometry

    shore = (geometry.MultiPolygon(), geometry.box(0.4, 0.4, 0.5, 0.5))
    ring = geometry.box(0.41, 0.41, 0.42, 0.42)
    fill = ROCKS.packed_fill(
        numpy.full((N, N), 9.0), numpy.ones((3, 3), dtype=bool),
        (slice(5, 8), slice(5, 8)), (20.0, 1e-4, 0.0, 11.0, 0.0, -1e-4))
    keys = []
    for (rings, fills) in (([], []), ([ring], []), ([ring], [fill])):
        rocks = {"rings": rings, "land": [], "fills": fills}
        (tile, _) = _ensured(tmp_path, monkeypatch, (*shore, rocks))
        keys.append(LS.product_identity(tile))
    assert keys[0] == keys[1] != keys[2]


def _dem(n=41):
    """A working grid of ``n`` x ``n`` nodes over tile-relative 0..0.02."""
    from O4_DEM_Utils import DEM

    dem = types.SimpleNamespace(
        x0=0.0, y0=0.0, x1=0.02, y1=0.02, nxdem=n, nydem=n, nodata=-32768,
        alt_dem=numpy.zeros((n, n), dtype=numpy.float32))
    dem.alt_vec = types.MethodType(DEM.alt_vec_baked, dem)
    return dem


def test_a_fill_writes_its_hole_and_nothing_else():
    dem = _dem()
    posting = 0.02 / 40
    heights = numpy.full((8, 8), 30.0, dtype=numpy.float32)
    hole = numpy.zeros((8, 8), dtype=bool)
    hole[2:6, 2:6] = True                # 2 grid postings wide, 4 cells
    fill = ROCKS.packed_fill(heights, hole, (slice(0, 8), slice(0, 8)), (
        20.0 + 10.25 * posting, posting / 2, 0.0,
        10.02 - 20.25 * posting, 0.0, -posting / 2))
    assert ROCKS.apply_fills(dem, 10, 20, [json.loads(json.dumps(fill))]) == 4
    (rows, cols) = numpy.nonzero(dem.alt_dem)
    assert set(rows) == {22, 23} and set(cols) == {12, 13}
    assert (dem.alt_dem[rows, cols] == 30.0).all()


def test_the_mesh_gets_the_grid_nodes_inside_a_ring_clear_of_edges():
    import O4_Vector_Utils as VECT
    from shapely import geometry

    dem = _dem()
    posting = 0.02 / 40
    dem.alt_dem[:] = numpy.arange(41)[None, :]
    tile = types.SimpleNamespace(lat=10, lon=20, dem=dem)
    ring = geometry.box(10.1 * posting, 10.1 * posting,
                        15.9 * posting, 15.9 * posting)
    vector_map = VECT.Vector_Map()
    vector_map.insert_way(numpy.array(
        [[x, y, 0.0] for (x, y) in ring.exterior.coords]), "SEA", True)
    before = set(vector_map.dico_nodes)
    edges = dict(vector_map.dico_edges)
    assert ROCKS.insert_mesh_points(vector_map, tile, [ring]) == 25
    added = set(vector_map.dico_nodes) - before
    assert vector_map.dico_edges == edges            # free nodes, no edge
    for (x, y) in added:
        assert (x, y) == (round(x, 9), round(y, 9))
        assert vector_map.data_nodes[vector_map.dico_nodes[(x, y)]] == (
            pytest.approx(x / posting, abs=1e-4))
    # a constrained edge keeps its half posting, the patch its ground
    crossed = VECT.Vector_Map()
    crossed.insert_way(numpy.array([[12.3 * posting, 0.0, 0.0],
                                    [12.3 * posting, 0.02, 0.0]]),
                       "DUMMY", True)
    half = geometry.box(0.0, 0.0, 1.0, 13.5 * posting)
    assert ROCKS.insert_mesh_points(crossed, tile, [ring], half) == 2 * 4
    assert ROCKS.insert_mesh_points(crossed, tile, []) == 0


def test_the_raster_takes_the_survey_between_the_rings_and_the_insets():
    """Over a ring's coarse sea, under the airports; in both places the
    raster is composed (step 1 and the mesh's refinement)."""
    import inspect

    import O4_Mesh_Utils as MESH
    import O4_Vector_Map as VMAP

    for (composer, above) in (
            (VMAP.compose_tile_dem_from_disk, "smooth_raster_over_airports("),
            (MESH.build_mesh, "bake_airport_insets_into_alt_dem(")):
        source = inspect.getsource(composer)
        assert source.index("bake_approach_rings_into_alt_dem(") < \
            source.index("fill_rock_holes(") < source.index(above)
    build = inspect.getsource(VMAP.build_poly_file)
    assert build.index("weld_hairlines(") < build.index(
        "insert_rock_points(") < build.index("write_node_file(")


# --- the coast survey: disk only, one answer whenever the prefetch runs ---


def _survey_tile(tmp_path, monkeypatch, definition, gatings, setting="auto"):
    import O4_Airport_Elevation_Insets as INSETS
    import O4_Bathymetry_Band as BAND

    definition = dict({"code": "COAST", "native_resolution_m": 3.4},
                      **definition)
    monkeypatch.setattr(INSETS, "select_bathymetry_definitions",
                        lambda lat, lon: [definition])
    monkeypatch.setattr(BAND, "has_gdal", True)
    monkeypatch.setattr(BAND.FNAMES, "bathymetry_band_index",
                        lambda lat, lon: str(tmp_path / "index.json"))
    monkeypatch.setattr(BAND.FNAMES, "bathymetry_band_directory",
                        lambda lat, lon: str(tmp_path))
    stem = "cell_00_00_coast_10m"
    (tmp_path / (stem + ".tif")).write_bytes(b"x")
    (tmp_path / "index.json").write_text(json.dumps({
        "cells": {stem: "ok"},
        "gatings": {key: {"provider": "COAST", "reached": ["COAST"],
                          "mosaic": [stem]} for key in gatings},
    }), encoding="utf-8", newline="\n")
    tile = types.SimpleNamespace(lat=10, lon=20, bathymetry_band_km=5.0,
                                 masks_use_DEM_too=setting)
    return BAND, tile, [str(tmp_path / (stem + ".tif"))]


SETTLED = "[true, false, 5.0]"


@pytest.mark.parametrize("definition, gatings, setting, answers", [
    ({}, [SETTLED], "auto", True),
    ({}, [], "auto", False),                      # still to be asked
    ({}, ["[false, false, 5.0]"], "auto", False),  # another pass's cells
    ({}, [SETTLED], "False", False),
    ({"native_resolution_m": 450.0}, [SETTLED], "auto", False),
    ({"intertidal": True}, [SETTLED], "auto", False),
    ({"stereo_surface_model": True}, [SETTLED], "auto", False),
])
def test_which_survey_answers(tmp_path, monkeypatch, definition, gatings,
                              setting, answers):
    (band, tile, cells) = _survey_tile(
        tmp_path, monkeypatch, definition, gatings, setting)
    assert band.coast_survey_cells(tile) == (cells if answers else [])


def test_the_survey_waits_for_the_prefetch_and_leaves_it_to_the_masks(
        tmp_path, monkeypatch):
    from concurrent.futures import Future

    (band, tile, cells) = _survey_tile(tmp_path, monkeypatch, {}, [])
    key = (10, 20, True, False)
    prefetch = Future()

    def settle():                 # the prefetch writes its stamp, then ends
        stamp = json.loads((tmp_path / "index.json").read_text("utf-8"))
        stamp["gatings"] = {SETTLED: {
            "provider": "COAST", "reached": ["COAST"],
            "mosaic": ["cell_00_00_coast_10m"]}}
        (tmp_path / "index.json").write_text(
            json.dumps(stamp), encoding="utf-8", newline="\n")
        return "band.vrt"

    prefetch.result = settle
    monkeypatch.setattr(band, "_prefetch_futures", {key: prefetch})
    assert band.coast_survey_cells(tile) == cells
    assert band._prefetch_futures == {key: prefetch}
    failed = Future()
    failed.set_exception(RuntimeError("network"))
    monkeypatch.setattr(band, "_prefetch_futures", {key: failed})
    assert band.coast_survey_cells(tile) == cells     # what the disk holds
