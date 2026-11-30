"""The coarse depth fill: follows depth, stays off fine data and land."""
import os
import sys
from types import SimpleNamespace

import numpy
import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src"))

gdal = pytest.importorskip("osgeo.gdal")
import O4_Airport_Elevation_Insets as INSETS  # noqa: E402
import O4_Bathymetry_Coarse as COARSE  # noqa: E402
import O4_Bathymetry_Source_Revision as REVISION  # noqa: E402
import O4_File_Names as FNAMES  # noqa: E402
import O4_Geo_Utils as GEO  # noqa: E402
from osgeo import osr  # noqa: E402

LAT, LON, ZOOM = 24, -78, 14


def _raster(path, values, west, north, step):
    driver = gdal.GetDriverByName("GTiff")
    data = driver.Create(str(path), values.shape[1], values.shape[0], 1,
                         gdal.GDT_Float32)
    data.SetGeoTransform((west, step, 0, north, 0, -step))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    data.SetProjection(srs.ExportToWkt())
    band = data.GetRasterBand(1)
    band.SetNoDataValue(-32768.0)
    band.WriteArray(values)
    data = None
    return str(path)


def _square():
    (til_x, til_y) = GEO.wgs84_to_orthogrid(LAT + 0.5, LON + 0.5, ZOOM)
    return (til_x, til_y)


def _tile(**extra):
    return SimpleNamespace(lat=LAT, lon=LON, mask_zl=ZOOM,
                           reef_visibility_depth=25.0,
                           masks_use_DEM_too="auto", **extra)


def _all_sea():
    return numpy.ones((6144, 6144), dtype=bool)


def test_bank_far_from_any_shore_shows_and_deep_water_stays_zero(tmp_path):
    values = numpy.full((300, 300), -2000.0, dtype=numpy.float32)
    values[:, :150] = -5.0                     # a bank, west half
    path = _raster(tmp_path / "c.tif", values, LON - 0.1, LAT + 1.1, 0.004)
    alpha = COARSE.square_alpha(*_square(), _tile(),
                                COARSE.CoarseFill(path, None), _all_sea())
    assert alpha is not None
    (til_x, _) = _square()
    (_, west) = GEO.gtile_to_wgs84(til_x, _square()[1], ZOOM)
    (_, east) = GEO.gtile_to_wgs84(til_x + 16, _square()[1], ZOOM)
    edge = LON - 0.1 + 150 * 0.004
    column = int(4096 * (edge - west) / (east - west))
    assert alpha[2048, max(column - 900, 0)] > 100
    if column + 900 < 4096:
        assert alpha[2048, column + 900] == 0
    assert alpha.max() <= round(255 * COARSE.BAND.SHALLOW_WATER_OPACITY)


def test_all_deep_square_adds_nothing(tmp_path):
    values = numpy.full((300, 300), -2000.0, dtype=numpy.float32)
    path = _raster(tmp_path / "c.tif", values, LON - 0.1, LAT + 1.1, 0.004)
    assert COARSE.square_alpha(*_square(), _tile(),
                               COARSE.CoarseFill(path, None),
                               _all_sea()) is None


def test_alpha_is_zero_on_fine_data_and_off_the_sea(tmp_path):
    coarse = numpy.full((300, 300), -3.0, dtype=numpy.float32)
    path = _raster(tmp_path / "c.tif", coarse, LON - 0.1, LAT + 1.1, 0.004)
    fine = numpy.full((300, 300), -32768.0, dtype=numpy.float32)
    fine[:, :150] = -3.0
    fine_path = _raster(tmp_path / "f.tif", fine, LON - 0.1, LAT + 1.1, 0.004)
    from O4_Bathymetry_Band import read_band_window

    alpha = COARSE.square_alpha(*_square(), _tile(),
                                COARSE.CoarseFill(path, fine_path), _all_sea())
    window = read_band_window(*_square(), ZOOM, fine_path)
    valid = window[1024:5120, 1024:5120] > -32000.0
    assert valid.any() and not valid.all()
    assert alpha[valid].max() == 0
    assert alpha[~valid].max() > 100
    land = _all_sea()
    land[:] = False
    assert COARSE.square_alpha(*_square(), _tile(),
                               COARSE.CoarseFill(path, None), land) is None


@pytest.fixture
def provider(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path / "e"))
    monkeypatch.setattr(FNAMES, "OSM_dir", str(tmp_path / "o"))
    definition = {"code": "COARSETEST", "role": "bathymetry",
                  "native_resolution_m": 450.0, "source_revision": "2"}
    monkeypatch.setattr(INSETS, "select_bathymetry_definitions",
                        lambda lat, lon: [definition])
    return definition


def test_raster_is_fetched_once_and_keys_the_step(provider, monkeypatch):
    calls = []

    def fetch(definition, box, resolution, path):
        calls.append((box, resolution))
        _raster(path, numpy.full((10, 10), -3.0, dtype=numpy.float32),
                box[0], box[3], 0.12)
        return {"ok": True}

    monkeypatch.setattr(INSETS, "fetch_inset", fetch)
    tile = _tile()
    assert COARSE.fill_state(tile) is None      # no coastline cached yet
    fill = COARSE.ensure_coarse_fill(tile, None)
    assert fill is not None and os.path.isfile(fill.coarse_path)
    assert COARSE.ensure_coarse_fill(tile, None) == fill
    assert len(calls) == 1 and calls[0][1] == 450.0
    state = COARSE.fill_state(tile)
    assert state not in (None, REVISION.PENDING)


def test_durable_no_data_is_not_asked_again(provider, monkeypatch):
    calls = []
    monkeypatch.setattr(INSETS, "fetch_inset",
                        lambda *a, **k: calls.append(a))
    tile = _tile()
    assert COARSE.ensure_coarse_fill(tile, None) is None
    assert COARSE.ensure_coarse_fill(tile, None) is None
    assert len(calls) == 1 and COARSE.fill_state(tile) is None


def test_never_asked_coastal_tile_keeps_its_key_but_is_not_settled(
        provider, monkeypatch):
    import O4_Bathymetry_Band as BAND

    cached = FNAMES.osm_cached(LAT, LON, "coastline")
    os.makedirs(os.path.dirname(cached), exist_ok=True)
    open(cached, "wb").close()
    monkeypatch.setattr(BAND, "_cached_coastline_is_empty", lambda tile: False)
    assert COARSE.fill_state(_tile()) is None
    assert not COARSE.fill_is_settled(_tile())


def test_failed_fetch_is_pending_until_it_succeeds(provider, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("network")

    monkeypatch.setattr(INSETS, "fetch_inset", fail)
    tile = _tile()
    assert COARSE.ensure_coarse_fill(tile, None) is None
    assert COARSE.fill_state(tile) == REVISION.PENDING

    def fetch(definition, box, resolution, path):
        _raster(path, numpy.full((10, 10), -3.0, dtype=numpy.float32),
                box[0], box[3], 0.12)
        return {"ok": True}

    monkeypatch.setattr(INSETS, "fetch_inset", fetch)
    assert COARSE.ensure_coarse_fill(tile, None) is not None
    assert COARSE.fill_state(tile) not in (None, REVISION.PENDING)


def test_fine_only_mode_settings_have_no_fill_state(provider):
    assert COARSE.fill_state(_tile(
    ).__class__(**{**vars(_tile()), "masks_use_DEM_too": "True"})) is None


def _inland_strip():
    """No sea; a band of inland water across the square's middle rows."""
    inland = numpy.zeros((6144, 6144), dtype=bool)
    inland[2800:3300, :] = True
    return inland


def test_inland_water_measured_at_sea_level_takes_the_depth_alpha(tmp_path):
    """A tidal lagoon (owner 2026-11-24T13:52Z, the Ria Formosa): intertidal
    flats read just above zero, a channel at or below it; the whole body
    takes the sea's depth alpha, capped at the shallow-water opacity."""
    values = numpy.full((300, 300), 2.0, dtype=numpy.float32)
    values[:, 140:145] = -0.5                  # the channel
    path = _raster(tmp_path / "c.tif", values, LON - 0.1, LAT + 1.1, 0.004)
    inland = _inland_strip()
    alpha = COARSE.square_alpha(*_square(), _tile(),
                                COARSE.CoarseFill(path, None),
                                numpy.zeros_like(inland), inland)
    assert alpha is not None
    body = inland[1024:5120, 1024:5120]
    assert alpha[body].min() >= 200
    assert alpha.max() == round(255 * 0.85)
    assert alpha[~body].max() == 0


def test_inland_water_above_sea_level_keeps_its_mask(tmp_path):
    """A lake the source reads at its surface elevation carries no depth."""
    values = numpy.full((300, 300), 300.0, dtype=numpy.float32)
    path = _raster(tmp_path / "c.tif", values, LON - 0.1, LAT + 1.1, 0.004)
    inland = _inland_strip()
    assert COARSE.square_alpha(*_square(), _tile(),
                               COARSE.CoarseFill(path, None),
                               numpy.zeros_like(inland), inland) is None


def _shoal_square(tmp_path, values, read=True, reefs=(), **extra):
    """The alpha over open sea west of a mapped shore, whose coarse posts
    are ``values`` by column (a post is 0.004 degrees, about 450 m)."""
    posts = numpy.broadcast_to(values, (300, 300)).astype(numpy.float32)
    path = _raster(tmp_path / "c.tif", posts, LON - 0.1, LAT + 1.1, 0.004)
    (til_x, til_y) = _square()
    (_, west) = GEO.gtile_to_wgs84(til_x, til_y, ZOOM)
    (_, east) = GEO.gtile_to_wgs84(til_x + 16, til_y, ZOOM)
    sea = _all_sea()
    shore = 1024 + int(4096 * (LON + 0.5 - west) / (east - west))
    sea[:, shore:] = False
    alpha = COARSE.square_alpha(
        til_x, til_y, _tile(), COARSE.CoarseFill(path, None, reefs), sea,
        **extra)
    if not read:
        return alpha
    post_px = 0.004 * 4096 / (east - west)
    return (alpha, lambda posts_off_shore: int(alpha[
        2048, int(shore - 1024 - posts_off_shore * post_px)]))


def _columns(shoal_posts, depth, shoal=2.0):
    columns = numpy.full(300, depth, dtype=numpy.float32)
    columns[150 - shoal_posts:] = shoal        # the shore is column 150
    return columns


def test_posts_above_sea_level_over_mapped_sea_raise_nothing(tmp_path):
    """#2345: 'land' posts far off the mapped shore, by no sounding."""
    (alpha, at) = _shoal_square(tmp_path, _columns(5, -8.0))
    assert at(0.5) == at(1.5) == at(2.5) == 0
    assert at(9) > 100                         # the soundings keep theirs
    rows = alpha[2048].astype(int)
    sea = rows[:numpy.flatnonzero(rows)[-1]]
    assert abs(numpy.diff(sea)).max() <= 6     # no step at the boundary


def test_the_post_straddling_a_true_shore_keeps_its_alpha(tmp_path):
    (_, at) = _shoal_square(tmp_path, _columns(0, -3.0, 40.0))
    assert min(at(d) for d in (0.2, 0.5, 1, 2, 4, 8)) > 190


def test_a_lone_drying_post_on_a_bank_stays_visible(tmp_path):
    columns = _columns(0, -2.0, 40.0)
    columns[144] = 0.4
    (_, at) = _shoal_square(tmp_path, columns)
    assert min(at(d) for d in (3, 4, 5, 5.5, 6, 7, 8)) > 190


def test_a_lone_post_in_deep_water_raises_nothing(tmp_path):
    columns = _columns(0, -300.0, 40.0)
    columns[144] = 0.4
    assert _shoal_square(tmp_path, columns, read=False) is None


def test_land_read_as_sea_for_want_of_a_mesh_changes_nothing(tmp_path):
    columns = _columns(5, -8.0)
    (_, at) = _shoal_square(tmp_path, columns, mesh_tiles=[(LAT + 5, LON)])
    assert at(2.5) > 200


def test_a_reef_atlas_keeps_the_flats_it_covers(tmp_path):
    box = (LON - 1.0, LAT - 1.0, LON + 2.0, LAT + 2.0)
    (_, at) = _shoal_square(tmp_path, _columns(5, -8.0), reefs=(box,))
    assert at(0.5) > 200 and at(2.5) > 200
    boxes = COARSE._reef_boxes()               # the registry's own atlas
    assert any(w <= -172.0 and e >= 0.0 and s <= -14.0 and n >= 22.0
               for (w, s, e, n) in boxes)
    assert not any(n >= 60.0 for (_w, _s, _e, n) in boxes)
