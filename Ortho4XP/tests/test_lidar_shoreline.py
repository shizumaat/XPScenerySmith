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
import pytest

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
    to_sea, to_land = LS._classify(values, valid, OSM_SEA, NEAR, P)
    assert not to_sea.any()
    assert to_land.sum() == N * 8 and to_land[:, 50:58].all()


def test_beach_lidar_sea_landward_of_osm_turns_sea():
    values, valid = _lidar(44)          # nodata starts 10 m inland of OSM
    to_sea, to_land = LS._classify(values, valid, OSM_SEA, NEAR, P)
    assert not to_land.any()
    assert to_sea[:, 45:50].all() and to_sea.sum() == N * 5


def test_zero_metre_valid_cells_are_sea():
    values, valid = _lidar(60)
    values[:, 45:61] = -0.3             # topobathy returns below 0 m
    to_sea, to_land = LS._classify(values, valid, OSM_SEA, NEAR, P)
    assert to_sea[:, 45:50].all() and not to_land.any()


def test_seam_beyond_reach_keeps_osm():
    values, valid = _lidar(10)          # lidar ends 80 m inland: beyond S
    to_sea, _ = LS._classify(values, valid, OSM_SEA, NEAR, P)
    assert not to_sea.any()             # a survey edge, not a shore
    values, valid = _lidar(30)          # lidar sea 40 m inland: inside S
    to_sea, _ = LS._classify(values, valid, OSM_SEA, NEAR, P)
    assert to_sea[:, 31:50].all() and to_sea.sum() == N * 19


def test_an_airport_on_a_lidar_coast_takes_the_lidar_line():
    """Owner 2026-11-29: no aerodrome box keeps OSM any more -- the
    classifier has no airport input, and a seawall shore 16 m seaward of
    OSM (a reclaimed apron edge) is land wherever it lies."""
    import inspect

    assert "airport" not in inspect.getsource(LS).lower().replace(
        "airport patch", "").replace("o4_airport_elevation_insets", "")
    values, valid = _lidar(57)
    _, to_land = LS._classify(values, valid, OSM_SEA, NEAR, P)
    assert to_land[:, 50:58].all()


def test_land_hole_and_pier_noise_do_not_move_the_shore():
    values, valid = _lidar(49)
    valid[40:45, 20:25] = False         # a nodata hole on land, closed
    values[~valid] = -32768.0
    valid[10:15, 70:75] = True          # a 100 m2 pier deck return
    values[10:15, 70:75] = 2.0
    to_sea, to_land = LS._classify(values, valid, OSM_SEA, NEAR, P)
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
    (tmp_path / LS.PRODUCT_NAME).write_text(json.dumps(product), encoding="utf-8",
                                         newline="\n")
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
    pytest.importorskip("osgeo")
    grid = numpy.zeros((50, 50), dtype=bool)
    grid[10:20, 5:45] = True            # a 20 x 80 m strip
    grid[30, 30] = True                 # one 4 m2 speck: below 4 P^2, dropped
    step = P / LS.GEO.lat_to_m
    polygons = LS._polygons(grid, (0.0, step, 0.0, 0.0, 0.0, -step),
                            LS.GEO.lat_to_m ** 2, P)
    areas = sorted(p.area * LS.GEO.lat_to_m ** 2 for p in polygons.geoms)
    # corners rounded off by the stair smoothing: a few % of a small strip
    assert len(areas) == 1 and abs(areas[0] - 1600.0) < 100.0


def test_a_diagonal_shore_is_a_line_not_stairs():
    """Owner 2026-11-29 (LESO, 5 m band): the cells' staircase is
    smoothed into a straight edge."""
    pytest.importorskip("osgeo")
    n = 60
    grid = numpy.tri(n, n, dtype=bool)          # a 45-degree staircase
    step = P / LS.GEO.lat_to_m
    polygons = LS._polygons(grid, (0.0, step, 0.0, 0.0, 0.0, -step),
                            LS.GEO.lat_to_m ** 2, P)
    (polygon,) = polygons.geoms
    # the raw staircase has ~2n vertices; smoothed, a handful remain
    assert len(polygon.exterior.coords) < 20


def _product_tile(tmp_path, monkeypatch, to_sea, key="k"):
    from shapely import geometry

    product = {"key": key, "to_sea": to_sea.wkb_hex,
               "to_land": geometry.MultiPolygon().wkb_hex}
    (tmp_path / LS.PRODUCT_NAME).write_text(json.dumps(product), encoding="utf-8",
                                         newline="\n")
    monkeypatch.setattr(LS, "_band_key", lambda tile: ("vrt", "k"))
    return types.SimpleNamespace(lat=22, lon=-160, build_dir=str(tmp_path))


def test_the_product_keys_the_patch_dem_fingerprint(tmp_path, monkeypatch):
    """A moved shore rebuilds the patch; the same shore re-derived (new
    key, same geometry) keeps it; no product adds no row."""
    from auto_patch import provenance as PROV
    from shapely import geometry

    bare = types.SimpleNamespace(lat=22, lon=-160, build_dir=None)
    assert LS.product_identity(bare) == ""
    one = _product_tile(tmp_path, monkeypatch, geometry.box(0.49, 0.2, 0.5, 0.3))
    first = PROV.dem_fingerprint(one)
    assert first != PROV.dem_fingerprint(bare)
    again = _product_tile(tmp_path, monkeypatch,
                          geometry.box(0.49, 0.2, 0.5, 0.3), key="k")
    assert PROV.dem_fingerprint(again) == first
    moved = _product_tile(tmp_path, monkeypatch,
                          geometry.box(0.48, 0.2, 0.5, 0.3))
    assert PROV.dem_fingerprint(moved) != first


def test_the_product_exists_before_any_coastline_consumer():
    """First build: DEM prep derives the product before it returns, the
    patches run only after DEM prep, and the patch selection (the one
    step before it) reads no coastline."""
    import inspect

    import O4_Vector_Map as VMAP
    from auto_patch import selection

    prep = inspect.getsource(VMAP.load_airports_and_prepare_dem)
    assert prep.index("ensure_lidar_shoreline(") < prep.index(
        "compose_tile_dem_from_disk(")
    assert prep.index("derive_auto_patch_selection(") < prep.index(
        "ensure_lidar_shoreline(")
    for reader in ("coastline_multilinestring", "include_sea",
                   "cached_tile_water", "constrained_shore"):
        assert reader not in inspect.getsource(selection)
        assert reader not in inspect.getsource(
            VMAP.derive_auto_patch_selection)
    assert "generate_auto_patches(" in inspect.getsource(
        VMAP.run_auto_patch_generation)
    build = inspect.getsource(VMAP.include_airports)
    assert build.index("= load_airports_and_prepare_dem(tile)") < \
        build.index("run_auto_patch_generation(")
    assert "_constrained_shore" in LS._MEMOS


# --- RULINGS 2026-11-30a: a surface model never sets the shoreline -------

PROVIDERS = {
    "GROUND": {"code": "GROUND"},
    "GROUND_DSM": {"code": "GROUND_DSM", "stereo_surface_model": True},
    "RADAR": {"code": "RADAR", "surface_model_building_masking": True},
}


@pytest.mark.parametrize("name, sets", [
    ("cell_03_07_ground_1m_1.00m.tif", True),
    ("cell_03_07_ground_dsm_2m_2.00m.tif", False),   # the longest code
    ("cell_03_07_radar_2.00m.tif", False),
    ("cell_03_07_unknown_1m_1.00m.tif", False),      # nobody's: OSM stands
])
def test_only_a_ground_model_cell_sets_the_shore(name, sets):
    assert LS._sets_the_shore(os.path.join("band", name), PROVIDERS) is sets


def test_the_shipped_surface_models_are_excluded():
    import O4_Airport_Elevation_Insets as INSETS

    INSETS.initialize_elevation_providers_dict(os.path.join(
        os.path.dirname(os.path.dirname(__file__)), "Providers", "Elevation"))
    out = {code for code in INSETS.elevation_providers_dict
           if not LS._sets_the_shore("cell_00_00_%s_x.tif" % code.lower(),
                                     INSETS.elevation_providers_dict)}
    assert out == {"ARCTICDEM2M", "COPERNICUSGLO30"}


def _band_of(tmp_path, monkeypatch, names):
    """``_derive`` over a band of two cells side by side (edge at lon
    0.10): 5 m land reaching 16 m past an OSM shore along lat 0.975."""
    import O4_Airport_Elevation_Insets as INSETS
    import O4_Vector_Map as VMAP
    pytest.importorskip("osgeo")
    from osgeo import gdal, osr
    from shapely import geometry

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    step = P / LS.GEO.lat_to_m
    files = []
    for k, name in enumerate(names):
        path = str(tmp_path / name)
        raster = gdal.GetDriverByName("GTiff").Create(
            path, 200, 100, 1, gdal.GDT_Float32)
        raster.SetGeoTransform((20.1 + (k - 1) * 200 * step, step, 0.0,
                                10.975 + 50 * step, 0.0, -step))
        raster.SetProjection(srs.ExportToWkt())
        band = raster.GetRasterBand(1)
        band.SetNoDataValue(-32768.0)
        values = numpy.full((100, 200), 5.0)
        values[:42, :] = -32768.0              # the sea, north of the shore
        band.WriteArray(values)
        band = raster = None
        files.append(path)
    vrt = str(tmp_path / "band.vrt")
    gdal.BuildVRT(vrt, files).FlushCache()
    line = geometry.MultiLineString([[(0.0, 0.975), (1.0, 0.975)]])
    monkeypatch.setattr(VMAP, "cached_coastline_multilinestring",
                        lambda tile: (line, False))
    monkeypatch.setattr(VMAP, "sea_area_from_coastline",
                        lambda *a: geometry.box(0.0, 0.975, 1.0, 1.0))
    monkeypatch.setattr(INSETS, "elevation_providers_dict", PROVIDERS)
    product = LS._derive(types.SimpleNamespace(lat=10, lon=20), vrt)
    return None if product is None else product[:2]


def test_a_surface_model_band_derives_no_product(tmp_path, monkeypatch):
    assert _band_of(tmp_path, monkeypatch, [
        "cell_00_00_ground_dsm_2.00m.tif", "cell_01_00_radar_2.00m.tif",
    ]) is None


def test_a_surface_model_band_leaves_the_osm_coast(tmp_path, monkeypatch):
    """The whole step: a product of an earlier rule is removed, none is
    written, the coastline is returned untouched."""
    from shapely import geometry

    (tmp_path / LS.PRODUCT_NAME).write_text(
        "{}", encoding="utf-8", newline="\n")
    monkeypatch.setattr(LS, "_band_key", lambda tile: ("band.vrt", "k"))
    monkeypatch.setattr(LS, "_derive", lambda tile, vrt: None)
    tile = types.SimpleNamespace(lat=10, lon=20, build_dir=str(tmp_path))
    assert LS.ensure_lidar_shoreline(tile) is None
    assert not (tmp_path / LS.PRODUCT_NAME).exists()
    line = geometry.MultiLineString([[(0.0, 0.5), (1.0, 0.5)]])
    assert LS.apply_lidar_shoreline(line, tile) is line
    assert LS.product_identity(tile) == ""


def test_a_ground_neighbour_sets_the_shore_up_to_the_cell_edge(
        tmp_path, monkeypatch):
    both = _band_of(tmp_path, monkeypatch, [
        "cell_00_00_ground_2.00m.tif", "cell_01_00_ground_2.00m.tif"])
    _, land = _band_of(tmp_path, monkeypatch, [
        "cell_00_00_ground_2.00m.tif", "cell_01_00_radar_2.00m.tif"])
    assert not land.is_empty
    edge = P / LS.GEO.lat_to_m
    assert land.bounds[2] <= 0.1 + edge < both[1].bounds[2]
    assert land.area == pytest.approx(both[1].area / 2, rel=0.05)
    west = both[1].intersection(land.envelope)
    assert land.symmetric_difference(west).area < 0.02 * land.area
