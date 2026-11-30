"""#2337 (GEML): a provider's 0 that is true sea AND fill over the next
country's mountains.  The border is mostly shore, so the border step is
silent; the base land tells the two apart."""

import os
import sys

import numpy
import pytest

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import O4_DEM_Utils as DEM
import O4_Land_Witness as LAND
from elevation_access import provider_fill as PF

SIZE = 300
RADIUS = (6, 6)


def _scene():
    """``(values, base)``: sea in the west (0), real ground from a low
    shore in the south-east, 0 over the base's 300 m in the north-east."""
    base = numpy.zeros((SIZE, SIZE), numpy.float32)
    base[:, 100:] = numpy.minimum(
        5.0 * numpy.arange(1, SIZE - 99), 300.0)[None, :]
    values = numpy.repeat(numpy.maximum(
        0.1 * (numpy.arange(SIZE) - 99), 0.0)[None, :], SIZE,
        axis=0).astype(numpy.float32)
    values[:130, 100:] = 0.0
    values[130:, 100:] += 0.25
    return values, base


def _reader(base):
    return lambda rows, columns: base[rows, columns]


def test_the_fill_over_base_land_goes_and_the_sea_stays():
    values, base = _scene()
    valid = numpy.ones(values.shape, bool)
    assert PF.provider_fill_region(values, valid)[0] is None  # step silent
    mask, fill, over_base = PF.provider_fill_region(
        values, valid, (), _reader(base), RADIUS)
    assert over_base and fill == 0.0
    assert mask[:130, 100:].all()
    assert not mask[:, :100].any()                         # the sea
    assert not mask[130 + PF.PROVIDER_FILL_SMEAR_PX:].any()
    # nothing more the second time
    assert PF.provider_fill_region(
        values, valid & ~mask, (), _reader(base), RADIUS, True)[0] is None


@pytest.mark.parametrize("base_height", [-3.0, 0.0, 12.0, numpy.nan])
def test_zero_ground_the_base_does_not_read_clearly_above_stays(base_height):
    values, _base = _scene()                   # a polder, a salt lake, a void
    base = numpy.full(values.shape, base_height, numpy.float32)
    valid = numpy.ones(values.shape, bool)
    assert PF.provider_fill_region(
        values, valid, (), _reader(base), RADIUS)[0] is None
    assert PF.provider_fill_region(
        values, valid, (), lambda *_w: None, RADIUS)[0] is None


def test_a_cliff_the_base_smears_into_the_sea_is_no_land():
    values, _base = _scene()
    values[:130, 100:] = values[130:131, 100:]
    base = numpy.zeros(values.shape, numpy.float32)
    base[:, 92:] = 80.0                        # 8 pixels of smeared cliff
    assert PF.provider_fill_region(
        values, numpy.ones(values.shape, bool), (), _reader(base),
        RADIUS)[0] is None


def test_a_cached_raster_heals_once(tmp_path):
    gdal = pytest.importorskip("osgeo.gdal")
    values, base = _scene()
    path = str(tmp_path / "cell.tif")
    step = 1.0 / 3600.0
    dataset = gdal.GetDriverByName("GTiff").Create(
        path, SIZE, SIZE, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform((-3.0, step, 0.0, 35.3, 0.0, -step))
    dataset.GetRasterBand(1).SetNoDataValue(-32768.0)
    # a sea cliff with low ground behind it: the cliff alone borders the
    # sea that is left, where condition 5 would fire on the next build
    values[130:, 100:108] = 60.0
    values[130:, 108:] = 2.0
    dataset.GetRasterBand(1).WriteArray(values)
    dataset = None

    def base_at(longitudes, latitudes):
        columns = numpy.rint((longitudes + 3.0) / step - 0.5).astype(int)
        rows = numpy.rint((35.3 - latitudes) / step - 0.5).astype(int)
        return base[numpy.ix_(rows, columns)]

    before = []
    record = PF.mask_provider_fill(path, (), before.append, base_at)
    assert record["fill_value"] == 0.0 and before == [path]
    once = gdal.Open(path).ReadAsArray()
    assert (once[:120, 120:] == -32768.0).all()
    assert (once[:, :60] == 0.0).all()
    for _build in range(2):
        assert PF.mask_provider_fill(path, (), before.append, base_at) is None
    assert before == [path]
    left = gdal.Open(path).ReadAsArray()
    assert PF.provider_fill_region(left, left != -32768.0)[0] is not None
    copy = str(tmp_path / "copy.tif")
    gdal.Translate(copy, path, creationOptions=["COMPRESS=DEFLATE"])
    plain = gdal.Open(copy, gdal.GA_Update)
    plain.SetMetadataItem(PF._WITNESSED_ITEM, None)
    plain = None
    PF.carry_base_witness(path, copy)
    assert gdal.Open(copy).GetMetadataItem(PF._WITNESSED_ITEM) == "1"


def test_condition_5_asks_a_witnessed_raster_no_more():
    values, _base = _scene()
    values[:, 100:] = 90.0
    valid = numpy.ones(values.shape, bool)
    assert PF.provider_fill_region(values, valid)[0] is not None
    assert PF.provider_fill_region(values, valid, witnessed=True)[0] is None


def test_base_heights_reads_the_cached_cells_bilinear(tmp_path, monkeypatch):
    posts = numpy.zeros((1201, 1201), dtype=">i2")
    posts[:] = numpy.arange(1201)[None, :]
    path = tmp_path / "N35W003.hgt"
    posts.tofile(str(path))
    monkeypatch.setattr(DEM, "tile_is_land", lambda lat, lon: lon == -3)
    monkeypatch.setattr(LAND, "_elevation_paths",
                        lambda lat, lon: (str(path),))
    LAND._base_posts.cache_clear()
    try:
        heights = LAND.base_heights(
            numpy.array([-3.2, -2.75, -2.5]), numpy.array([35.6, 35.4]))
        assert numpy.isnan(heights[:, 0]).all()            # an ocean cell
        assert heights[:, 1] == pytest.approx([300.0] * 2, abs=0.6)
        assert heights[:, 2] == pytest.approx([600.0] * 2, abs=0.6)
        assert LAND.base_heights(
            numpy.array([-4.5]), numpy.array([35.5])) is None
    finally:
        LAND._base_posts.cache_clear()


def test_every_fetched_raster_is_read_against_the_base(tmp_path, monkeypatch):
    """The one pass every caller shares passes the base in."""
    import O4_Airport_Elevation_Insets as INSETS

    path = tmp_path / "x.tif"
    path.write_bytes(b"x")
    asked = []
    monkeypatch.setattr(INSETS, "_mask_fetched_sentinel_smear",
                        lambda *_a: None)
    monkeypatch.setattr(
        LAND, "base_heights",
        lambda lons, lats, fetch=False: asked.append(fetch))
    monkeypatch.setattr(
        INSETS, "mask_provider_fill",
        lambda _p, _d, before_write=None, base_at=None: base_at([0], [0]))
    INSETS.mask_fetched_provider_fill(str(path), {"code": "X"})
    INSETS.mask_fetched_provider_fill(str(path), {"code": "X"},
                                      fetch_base=True)
    assert asked == [False, True]
