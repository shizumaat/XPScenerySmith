"""The coastline band reaches the mesh (#2326, #2317).

Spec ``docs/specs/coastline-band-mesh-detail-spec.md``: (1) a fine layer
is fitted to the one shoreline before the bake (``O4_Layer_Shore_Fill``:
speckle holes filled, the OSM sea at sea level, no hand-back along the
waterline); (2) a pinned band tier falls through to the provider's other
rungs; (3) a grid raised past its historic factor adds no curvature where
the data is coarser (``O4_Curv_Data_Posting``).  Headless, synthetic.
"""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import numpy
import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src")
)

import O4_Curv_Data_Posting as DATA_POSTING
import O4_Elevation_Level as ELEVATION_LEVEL
import O4_Layer_Shore_Fill as SHORE_FILL

try:
    from osgeo import gdal

    HAS_GDAL = True
except Exception:  # pragma: no cover
    HAS_GDAL = False

NODATA = -32768.0


# --- (1) the shore fill, pure arrays --------------------------------------
def _plane(shape, gx=0.3, gy=-0.2, z0=50.0):
    rows, cols = numpy.mgrid[0:shape[0], 0:shape[1]]
    return (z0 + gx * cols + gy * rows).astype(numpy.float32)


def test_speckle_holes_fill_to_the_surface_they_interrupt():
    surface = _plane((60, 60))
    rng = numpy.random.default_rng(7)
    valid = rng.random(surface.shape) > 0.43     # Saba: 57 % valid
    values = numpy.where(valid, surface, NODATA)
    out, filled = SHORE_FILL._normalized_fill(values, valid, reach_cells=4)
    inner = (slice(5, -5), slice(5, -5))
    assert filled[inner][~valid[inner]].all()
    assert not filled[valid].any()
    # the box mean alone is biased by one-sided support; relaxed, the
    # fill is the plane (harmonic interpolation is plane-exact)
    assert numpy.abs(out[inner] - surface[inner]).max() > 0.1
    relaxed, covered = SHORE_FILL.reconcile(
        values, valid, numpy.ones_like(valid), None, reach_cells=4)
    assert covered[inner].all()
    assert numpy.abs(relaxed[inner] - surface[inner]).max() < 0.01


def test_a_hole_wider_than_the_reach_stays_open_in_its_middle():
    valid = numpy.ones((80, 80), dtype=bool)
    valid[20:60, 20:60] = False
    out, filled = SHORE_FILL._normalized_fill(
        numpy.where(valid, 10.0, NODATA), valid, reach_cells=4)
    assert filled[20:24, 30].all()             # its rim is filled
    assert not filled[40, 40]                   # its middle is not


def _cliff_strip(width=120, shore_col=60, lidar_edge_col=56):
    """Rows of a sea cliff: 55 m plateau to a cliff at the shore, the
    lidar ending ``shore_col - lidar_edge_col`` cells short of the OSM
    shoreline, the sea (OSM) east of ``shore_col``."""
    cols = numpy.arange(width)
    profile = numpy.where(cols < shore_col - 8, 55.0,
                          numpy.clip((shore_col - cols) * 55.0 / 8, 0, 55))
    values = numpy.tile(profile.astype(numpy.float32), (20, 1))
    valid = numpy.tile(cols < lidar_edge_col, (20, 1))
    sea = numpy.tile(cols >= shore_col, (20, 1))
    inside = numpy.ones_like(valid)
    return values, valid, sea, inside


def test_reconcile_carries_the_land_to_the_osm_shore_and_levels_the_sea():
    values, valid, sea, inside = _cliff_strip()
    out, covered = SHORE_FILL.reconcile(
        numpy.where(valid, values, NODATA), valid, inside, sea,
        reach_cells=10)
    # land between the lidar edge and the OSM coast: covered, from lidar
    assert covered[:, 56:60].all()
    assert (out[:, 56:60] > 0).all() and (out[:, 56:60] < 55).all()
    # the sea within the reach: sea level
    assert covered[:, 60:66].all() and (out[:, 60:66] == 0.0).all()
    # beyond the reach of any covered cell: left to the hand-back
    assert not covered[:, 100:].any()


def test_reconcile_never_fills_outside_the_footprint():
    values, valid, sea, inside = _cliff_strip()
    inside[:, 50:] = False
    _out, covered = SHORE_FILL.reconcile(
        numpy.where(valid, values, NODATA), valid, inside, sea, 10)
    assert not covered[:, 56:].any()


def test_footprint_mask_marks_cell_centres_inside_boxes():
    grid_x = numpy.linspace(0.0, 1.0, 11)
    grid_y = numpy.linspace(1.0, 0.0, 11)
    mask = SHORE_FILL.footprint_mask([(0.2, 0.0, 0.4, 0.3)], grid_x, grid_y)
    assert mask[10, 2] and mask[7, 4] and not mask[6, 3] and not mask[8, 5]


# --- (1) the shore rule inside the real strip bake ----------------------
def _write_geotiff(path, west, north, step, array):
    driver = gdal.GetDriverByName("GTiff")
    data = driver.Create(str(path), array.shape[1], array.shape[0], 1,
                         gdal.GDT_Float32)
    data.SetGeoTransform((west, step, 0.0, north, 0.0, -step))
    from osgeo import osr

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    data.SetProjection(srs.ExportToWkt())
    band = data.GetRasterBand(1)
    band.SetNoDataValue(NODATA)
    band.WriteArray(array.astype(numpy.float32))
    data = None


def _bake_cliff(tmp_path, monkeypatch, shore):
    """A whole synthetic tile: west of lon 0.5 is land with a 55 m plateau
    and a cliff ending at the OSM shoreline; the band (1 lidar raster,
    nodata over the sea and in 30 % speckle) is baked over a flat 20 m
    base.  Returns ``(baked, truth, grid_x)``."""
    n = 401                                     # 0.0025 deg posting
    tile_lat, tile_lon = 10, 20
    lon = numpy.linspace(0.0, 1.0, n)
    truth_row = numpy.where(lon < 0.48, 55.0,
                            numpy.clip((0.5 - lon) / 0.02 * 55.0, 0, 55))
    truth = numpy.tile(truth_row, (n, 1)).astype(numpy.float32)
    rng = numpy.random.default_rng(3)
    lidar = truth.copy()
    holes = rng.random(lidar.shape) < 0.3
    lidar[holes] = NODATA
    lidar[:, lon >= 0.497] = NODATA            # the lidar stops short
    step = 1.0 / (n - 1)
    path = tmp_path / "band.tif"
    _write_geotiff(path, tile_lon - step / 2, tile_lat + 1 + step / 2,
                   step, lidar)
    sea = ("POLYGON((%r %r, %r %r, %r %r, %r %r, %r %r))" % (
        tile_lon + 0.5, tile_lat - 1, tile_lon + 2, tile_lat - 1,
        tile_lon + 2, tile_lat + 2, tile_lon + 0.5, tile_lat + 2,
        tile_lon + 0.5, tile_lat - 1))
    monkeypatch.setattr(ELEVATION_LEVEL, "_tile_sea_wkt", lambda tile: sea)
    dem = SimpleNamespace(nxdem=n, nydem=n, x0=0.0, x1=1.0, y0=0.0, y1=1.0,
                          nodata=NODATA,
                          alt_dem=numpy.full((n, n), 20.0, numpy.float32))
    tile = SimpleNamespace(lat=tile_lat, lon=tile_lon, dem=dem)
    feather_m = 3 * step * 111_000            # three postings
    ELEVATION_LEVEL.bake_overlay_layer_into_alt_dem(
        tile, str(path), feather_m=feather_m, shore=shore)
    return dem.alt_dem, truth, lon


@pytest.mark.skipif(not HAS_GDAL, reason="requires the GDAL bindings")
def test_the_bake_keeps_the_cliff_to_the_waterline(tmp_path, monkeypatch):
    old, truth, lon = _bake_cliff(tmp_path, monkeypatch, shore=False)
    new, _truth, _lon = _bake_cliff(tmp_path, monkeypatch, shore=True)
    rows = slice(40, -40)
    land = (lon > 0.1) & (lon < 0.5)
    err_old = numpy.abs(old[rows][:, land] - truth[rows][:, land])
    err_new = numpy.abs(new[rows][:, land] - truth[rows][:, land])
    # the old bake hands the speckled layer and the waterline back to the
    # base (12 % of nodes have a fully valid support); the shore rule
    # keeps the lidar, the cliff ramping down to the sea-levelled shore
    assert numpy.median(err_old) > 15.0
    assert numpy.percentile(err_new, 99) < 1.0
    assert err_new.max() < 5.0
    # the OSM sea within the reach is sea level, not the base's 20 m
    assert numpy.abs(new[rows][:, (lon > 0.5) & (lon < 0.505)]).max() < 1e-3


@pytest.mark.skipif(not HAS_GDAL, reason="requires the GDAL bindings")
def test_the_shore_rule_is_inert_on_a_layer_without_holes(tmp_path,
                                                          monkeypatch):
    n = 101
    step = 1.0 / (n - 1)
    lidar = _plane((n, n))
    path = tmp_path / "full.tif"
    _write_geotiff(path, 20 - step / 2, 11 + step / 2, step, lidar)
    monkeypatch.setattr(ELEVATION_LEVEL, "_tile_sea_wkt", lambda tile: None)
    baked = []
    for shore in (False, True):
        dem = SimpleNamespace(nxdem=n, nydem=n, x0=0.0, x1=1.0, y0=0.0,
                              y1=1.0, nodata=NODATA,
                              alt_dem=numpy.zeros((n, n), numpy.float32))
        tile = SimpleNamespace(lat=10, lon=20, dem=dem)
        ELEVATION_LEVEL.bake_overlay_layer_into_alt_dem(
            tile, str(path), feather_m=2000.0, shore=shore)
        baked.append(dem.alt_dem)
    assert numpy.array_equal(baked[0], baked[1])


# --- (2) a pinned tier falls through to the provider's other rungs ------
def test_a_pinned_cell_falls_through_finer_then_coarser(monkeypatch):
    rungs = [ELEVATION_LEVEL.SurroundRung(label, None, native, label)
             for (label, native) in (("1 meter", 1.0),
                                     ("1/9 arc-second", 3.43),
                                     ("1/3 arc-second", 10.29))]
    monkeypatch.setattr(ELEVATION_LEVEL, "_surround_rungs",
                        lambda definition: iter(rungs))
    first = rungs[1]
    order = ELEVATION_LEVEL._coastline_cell_fallbacks({}, first, 5.0)
    assert [(rung.label, m) for (rung, m) in order] == [
        ("1 meter", 5.0), ("1/3 arc-second", 10.29)]
    assert ELEVATION_LEVEL._coastline_cell_fallbacks({}, first, None) == []


# --- (3) the data posting weights -----------------------------------------
def _posting_tile():
    return SimpleNamespace(lat=22, lon=-160)


def test_a_grid_raised_past_its_history_reads_base_ground_at_its_history():
    tile = _posting_tile()
    band_box = (-159.5, 22.2, -159.4, 22.3)
    mult = DATA_POSTING._posting_multiplier(tile, 9, 3, [(band_box, 1.0)])
    assert mult.shape == (1001, 1001)
    assert mult[500, 100] == pytest.approx(1.0 / 3.0, rel=1e-5)
    rows, cols = DATA_POSTING.box_cell_slices(tile, band_box)
    assert numpy.all(mult[rows, cols] == 1.0)


def test_data_at_an_intermediate_posting_gets_its_own_ratio():
    tile = _posting_tile()
    mult = DATA_POSTING._posting_multiplier(
        tile, 9, 1, [((-160.0, 22.0, -159.9, 22.1), 10.29)])
    assert mult[950, 50] == pytest.approx(1.0 / 3.0, rel=5e-3)
    assert mult[100, 900] == pytest.approx(1.0 / 9.0, rel=1e-3)


def test_a_grid_at_its_history_is_untouched():
    tile = _posting_tile()
    assert DATA_POSTING._posting_multiplier(tile, 3, 3, []) is None
    weights = numpy.full((1001, 1001), 2.0, numpy.float32)
    tile.working_grid_factor = 3
    tile.historic_working_grid_factor = 3
    assert DATA_POSTING.apply_data_posting_weights(tile, weights) == 0
    assert numpy.all(weights == 2.0)
    del tile.historic_working_grid_factor
    assert DATA_POSTING.apply_data_posting_weights(tile, weights) == 0
