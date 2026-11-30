"""What an elevation provider's outage or empty answer costs a build:
the image catalog beside the TNM search (#2325), a cell that holds no
data (#2315), footprints over open sea (#2331), one outage record per
service (#2306) and the coarser LERC level (#2335).  Offline."""

import os
import types

import O4_Airport_Elevation_Insets as INSETS
import O4_Elevation_Level as LEVEL
import O4_File_Names as FNAMES
import pytest
import requests
from elevation_access import fetch_retry as FETCH_RETRY
from elevation_access import provider_outage as OUTAGE
from elevation_access import recheck
from elevation_access.gdal_support import gdal, has_gdal
from elevation_access.image_catalog import catalog_sources
from elevation_access.registry import ACCESS_STRATEGIES
from elevation_access.rest_file import RestFile

needs_gdal = pytest.mark.skipif(not has_gdal, reason="requires GDAL")
_BOX = (-118.42, 33.92, -118.38, 33.96)
_S3 = "https://example.test/1m/Projects/"
_SHIPPED = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "Providers",
    "Elevation"))


def _item(title, url, pubdate=20250811):
    return {"attributes": {"title": title, "URL": url, "pubdate": pubdate}}


#: KLAX's own catalog: one record carries its date where its URL belongs.
_ITEMS = [
    _item("USGS one meter x37y376 CA 2016",
          _S3 + "CA_2016/TIFF/USGS_one_meter_x37y376_CA_2016.tif", 20200330),
    _item("USGS 1 Meter 11 x36y376 CA_B23", "20250811", 0),
    _item("USGS 1 Meter 11 x37y376 CA_B23",
          _S3 + "CA_B23/TIFF/USGS_1M_11_x37y376_CA_B23.tif"),
]


class _Net:
    """``requests.get``: the search answers ``search``, the catalog the
    ``catalog`` status and features; every URL asked is kept."""

    def __init__(self, search=504, catalog=200, features=_ITEMS):
        (self.search, self.catalog) = (search, catalog)
        self.features = features
        self.asked = []

    def __call__(self, url, **_options):
        self.asked.append(url)
        is_catalog = url.startswith("https://catalog.test/")
        status = self.catalog if is_catalog else self.search
        body = ({"features": self.features} if is_catalog
                else {"total": 0, "items": []})
        return types.SimpleNamespace(status_code=status, url=url,
                                     json=lambda: body)

    def count(self, host):
        return sum(host in url for url in self.asked)


def _definition(**more):
    return dict({"code": "FAKETNM", "access_strategy": "tnm_cog",
                 "native_resolution_m": 1.0,
                 "discovery_url_template": "https://search.test/?b={west}",
                 "catalog_query_url": "https://catalog.test/query"}, **more)


@pytest.fixture
def net(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(OUTAGE, "_STORE",
                        RestFile(OUTAGE._FILE_NAME, OUTAGE.OUTAGE_S))
    monkeypatch.setattr(OUTAGE, "_NOTED", {})
    monkeypatch.setattr(FETCH_RETRY, "OUTAGE_RETRY_DELAYS_S", (0.0, 0.0))
    answers = _Net()
    monkeypatch.setattr(requests, "get", answers)
    return answers


def test_the_catalog_stands_in_while_the_search_is_down(net):
    for _cell in range(3):
        sources = INSETS.discover_inset(_definition(), _BOX)
        assert {source["download_url"].rsplit("/", 1)[-1]
                for source in sources} == {
            "USGS_one_meter_x37y376_CA_2016.tif",
            "USGS_1M_11_x36y376_CA_B23.tif",
            "USGS_1M_11_x37y376_CA_B23.tif"}
        assert sources[0]["listed_by"] == "https://catalog.test/query"
        assert sources[0]["publication_date"] == "2025-08-11"
    assert net.count("search.test") == 3       # one outage, its retries
    assert net.count("catalog.test") == 3


def test_a_search_that_answers_never_asks_the_catalog(net):
    net.search = 200
    assert INSETS.discover_inset(_definition(), _BOX) is None
    assert net.count("catalog.test") == 0


def test_an_empty_catalog_is_no_coverage_answer_and_rests_no_rung(net):
    net.features = []
    with pytest.raises(OUTAGE.ProviderOutage):
        INSETS.discover_inset(_definition(), _BOX)
    net.features = _ITEMS[:1]
    assert INSETS.discover_inset(_definition(), _BOX)
    assert net.count("search.test") == 3


def test_a_catalog_that_is_down_too_is_tried_once(net):
    net.catalog = 502
    for _cell in range(3):
        with pytest.raises(INSETS.TransientFetchError):
            INSETS.discover_inset(_definition(), _BOX)
    assert (net.count("search.test"), net.count("catalog.test")) == (3, 1)


def test_a_raster_the_catalog_cannot_name_refuses_its_list(net):
    # no neighbour of the same project: the newest ground would be lost
    net.features = _ITEMS[:2]
    assert catalog_sources(_definition(), _BOX) is None


def test_the_shipped_keys_change_no_question_already_answered():
    plain = _definition()
    plain.pop("catalog_query_url")
    assert (recheck.provider_version(plain)
            == recheck.provider_version(_definition(outage_code="X")))


def test_two_definitions_of_one_service_share_its_outage(net):
    registry = INSETS.initialize_elevation_providers_dict(_SHIPPED)
    for (inset, base) in (("FABDEM", "FABDEMBASE"),
                          ("COPERNICUSGLO30", "COPERNICUSGLO30BASE")):
        assert OUTAGE.outage_code(registry[base]) == inset
        assert OUTAGE.outage_code(registry[inset]) == inset


def _raster(path, rows, box=(0.0, 0.0, 0.1, 0.1)):
    import numpy

    values = numpy.asarray(rows, dtype="float32")
    dataset = gdal.GetDriverByName("GTiff").Create(
        str(path), values.shape[1], values.shape[0], 1, gdal.GDT_Float32)
    (west, south, east, north) = box
    dataset.SetGeoTransform((west, (east - west) / values.shape[1], 0.0,
                             north, 0.0, (south - north) / values.shape[0]))
    dataset.GetRasterBand(1).SetNoDataValue(-32768.0)
    dataset.GetRasterBand(1).WriteArray(values)
    dataset = None


def _fetching(monkeypatch, values):
    def fetch(_definition, _box, _resolution, path, **_options):
        _raster(path, values)
        return {"provider": "X"}
    monkeypatch.setattr(INSETS, "fetch_inset", fetch)


@needs_gdal
def test_a_cell_of_nodata_is_no_coverage(tmp_path, monkeypatch):
    import numpy

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    path = str(tmp_path / "cell.tif")
    _fetching(monkeypatch, numpy.full((100, 100), -32768.0))
    (outcome, _detail) = LEVEL._fetch_cell({}, (0, 0, .1, .1), 1.0, path)
    assert outcome == INSETS.NO_COVERAGE
    assert not os.path.exists(path)


@needs_gdal
@pytest.mark.parametrize("columns, kept", [(1, False), (20, True)])
def test_a_cell_is_judged_over_its_shore_strip(tmp_path, monkeypatch,
                                               columns, kept):
    import numpy
    from shapely.geometry import box

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    values = numpy.full((100, 100), -32768.0)
    values[:, :columns] = numpy.arange(100)[:, None]
    _fetching(monkeypatch, values)
    (outcome, _detail) = LEVEL._fetch_cell(
        {}, (0, 0, .1, .1), 1.0, str(tmp_path / "cell.tif"),
        needed_area=box(0, 0, 0.04, 0.1))
    assert (outcome == "ok") is kept


@needs_gdal
def test_a_held_cell_of_nodata_hands_over_to_the_next_source(
        tmp_path, monkeypatch):
    import numpy

    path = str(tmp_path / "cell.tif")
    _raster(path, numpy.full((20, 20), -32768.0))
    source = {"path": path, "stem": "cell", "resolution_m": 1.0,
              "source_rung": types.SimpleNamespace(definition={})}
    outcomes = {}
    assert not LEVEL._band_cell_answered(
        source, {"column": 0, "row": 0}, 0, 0, outcomes, None)
    assert outcomes == {"cell": INSETS.NO_COVERAGE}


@needs_gdal
@pytest.mark.parametrize("relief, asked", [(0.0, 0), (9.0, 1)])
def test_footprints_are_read_only_for_a_surface_with_relief(
        tmp_path, monkeypatch, relief, asked):
    import numpy

    values = numpy.zeros((20, 20))
    values[3, 3] = relief

    class _Surface:
        def fetch(self, _definition, _box, _resolution, path):
            _raster(path, values)
            return {}

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setitem(ACCESS_STRATEGIES, "fake_surface", _Surface)
    reads = []
    monkeypatch.setattr(
        INSETS, "_collect_inset_building_footprints",
        lambda *a, **k: (reads.append(a), ([], "none"))[1])
    INSETS.fetch_inset(
        {"code": "SURFACE", "access_strategy": "fake_surface",
         INSETS.SURFACE_MODEL_BUILDING_MASKING: True},
        (0, 0, .1, .1), 30.0, str(tmp_path / "cell.tif"))
    assert len(reads) == asked


@pytest.mark.parametrize("target, drop", [(1.0, 0), (1.9, 0), (2.5, 1),
                                          (10.0, 3)])
def test_lerc_takes_the_coarsest_level_at_the_resolution_asked(
        monkeypatch, target, drop):
    lerc = ACCESS_STRATEGIES["arcgis_lerc_tiles"]
    asked = []
    monkeypatch.setattr(
        lerc, "_fetch_level",
        lambda self, *a: asked.append(a[-1]) or {"drop": a[-1]})
    definition = {"tile_level": 12, "tile_resolution": 0.9765625}
    lerc().fetch(definition, (0, 0, 1, 1), target, "x.tif")
    assert asked == [drop]


def test_a_level_the_service_does_not_cache_asks_the_native_one(monkeypatch):
    lerc = ACCESS_STRATEGIES["arcgis_lerc_tiles"]
    asked = []
    monkeypatch.setattr(
        lerc, "_fetch_level",
        lambda self, *a: asked.append(a[-1]) or (None if a[-1] else {}))
    definition = {"tile_level": 12, "tile_resolution": 1.0}
    assert lerc().fetch(definition, (0, 0, 1, 1), 10.0, "x.tif") == {}
    assert asked == [3, 0]


@needs_gdal
@pytest.mark.parametrize("wrapper", ["%s", "vrt://%s?a_srs=EPSG:4326"])
def test_a_cog_is_read_from_its_overview(tmp_path, wrapper):
    """direct_cog's warp already reads the overview at the posting asked
    (#2335): an overview carrying another value is what arrives."""
    import numpy
    from elevation_access.warp import warp_vsicurl_sources_to_geotiff
    from osgeo import osr

    path = str(tmp_path / "cog.tif")
    dataset = gdal.GetDriverByName("GTiff").Create(
        path, 1024, 1024, 1, gdal.GDT_Float32, options=["TILED=YES"])
    dataset.SetGeoTransform((0, 0.1 / 1024, 0, 0.1, 0, -0.1 / 1024))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    dataset.SetProjection(srs.ExportToWkt())
    dataset.GetRasterBand(1).WriteArray(numpy.full((1024, 1024), 5.0))
    dataset.BuildOverviews("NEAREST", [2, 4, 8])
    for level in range(3):
        overview = dataset.GetRasterBand(1).GetOverview(level)
        overview.WriteArray(numpy.full(
            (overview.YSize, overview.XSize), 50.0 + level))
    dataset = None
    out = str(tmp_path / "out.tif")
    assert warp_vsicurl_sources_to_geotiff(
        [wrapper % path], (0, 0, 0.1, 0.1), 0.1 / 256 * 111120, out)
    assert gdal.Open(out).ReadAsArray()[100, 100] in (51.0, 52.0)
