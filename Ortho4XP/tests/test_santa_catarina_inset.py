"""The Santa Catarina (Brazil) state MDT-2012 1 m inset.

SANTACATARINA1M asks the SIGSC GeoServer WCS 2.0.1 for a SUBSET in
EPSG:31982 rendered at the inset grid (SCALESIZE).  The answer carries no
nodata tag: sea, voids and land outside the state read exactly 0.0, so the
definition declares ``source_nodata=0`` and the warp masks it.  No
network: ``requests.get`` answers a 40 x 40 px GetCoverage recorded from
the live service on 2026-11-29 (E 739000-742000, N 6935500-6938500, the
Florianopolis runway and the bay west of it).
"""

import os
import re
import types

import O4_Airport_Elevation_Insets as INSETS
import pytest
from elevation_access.definitions import provider_serves_country
from elevation_access.gdal_support import has_gdal
from elevation_access.strategies.wcs_kvp import WcsKvpStrategy

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROVIDERS = os.path.normpath(os.path.join(_HERE, "..", "Providers",
                                           "Elevation"))
_RECORDED = os.path.join(_HERE, "fixtures", "sigsc_mdt2012_sbfl_40px.tif")

#: An airport-sized box over the recorded answer (lon/lat; a fixture
#: window, not code).
_BOX = (-48.565, -27.680, -48.545, -27.660)


@pytest.fixture(scope="module")
def shipped():
    return INSETS.initialize_elevation_providers_dict(_PROVIDERS)


def _subset(url, axis):
    return [float(v) for v in
            re.search(r"subset=%s\(([^)]+)\)" % axis, url).group(1)
            .split(",")]


def _scalesize(url):
    return [int(v) for v in
            re.search(r"scalesize=i\((\d+)\),j\((\d+)\)", url).groups()]


def test_definition_is_an_enabled_state_wcs_inset(shipped):
    sc = shipped["SANTACATARINA1M"]
    assert sc["role"] == "airport_inset"
    assert sc["access_strategy"] == "wcs_kvp"
    assert sc["enabled"] is True
    assert float(sc["native_resolution_m"]) == 1.0
    assert float(sc["source_nodata"]) == 0.0
    assert sc["priority"] > shipped["FABDEM"]["priority"]
    assert provider_serves_country(sc, "BRA")
    assert not provider_serves_country(sc, "ARG")


@pytest.mark.skipif(not has_gdal, reason="GDAL required")
def test_request_is_a_projected_subset_at_the_target_grid(shipped):
    urls = WcsKvpStrategy()._request_urls(shipped["SANTACATARINA1M"], _BOX,
                                          1.0)
    assert len(urls) == 1
    (east_min, east_max) = _subset(urls[0], "E")
    (north_min, north_max) = _subset(urls[0], "N")
    # EPSG:31982 metres, inside the coverage envelope.
    assert 214794 < east_min < east_max < 766209
    assert 6751541 < north_min < north_max < 7128978
    (width, height) = _scalesize(urls[0])
    assert width == pytest.approx(east_max - east_min, abs=1)
    assert height == pytest.approx(north_max - north_min, abs=1)


@pytest.mark.skipif(not has_gdal, reason="GDAL required")
def test_large_box_tiles_within_max_request_pixels(shipped):
    box = (-48.60, -27.71, -48.50, -27.63)  # ~10 x 9 km
    urls = WcsKvpStrategy()._request_urls(shipped["SANTACATARINA1M"], box,
                                          1.0)
    assert len(urls) == 9  # 3 x 3 at 4000 px
    for url in urls:
        (width, height) = _scalesize(url)
        assert 0 < width <= 4000 and 0 < height <= 4000
    # The tiles abut: the second column starts where the first ends.
    assert _subset(urls[0], "E")[1] == pytest.approx(
        _subset(urls[1], "E")[0], abs=0.01)


def test_outside_the_state_asks_nothing(shipped):
    # Curitiba (Parana) lies north of the coverage envelope.
    assert WcsKvpStrategy().discover(
        shipped["SANTACATARINA1M"], (-49.24, -25.42, -49.22, -25.40)) is None


def _fetch(definition, destination, monkeypatch):
    gdal = pytest.importorskip("osgeo.gdal")
    import requests

    with open(_RECORDED, "rb") as handle:
        payload = handle.read()

    def _fake_get(url, timeout=None, headers=None):
        return types.SimpleNamespace(status_code=200, content=payload)

    monkeypatch.setattr(requests, "get", _fake_get)
    record = WcsKvpStrategy().fetch(definition, _BOX, 75.0, destination)
    assert record and record["provider"] == "SANTACATARINA1M"
    dataset = gdal.Open(destination)
    band = dataset.GetRasterBand(1)
    return (band.ReadAsArray(), band.GetNoDataValue())


def test_fetch_masks_the_untagged_zero_sea(shipped, tmp_path, monkeypatch):
    (data, nodata) = _fetch(shipped["SANTACATARINA1M"],
                            str(tmp_path / "inset.tif"), monkeypatch)
    valid = data[data != nodata]
    assert valid.size and (data == nodata).any()  # the bay is no data
    assert valid.max() < 80.0
    # No false sea level: no 0 m cell and no coast blended toward it.
    assert valid.min() > 0.0
    # Without the key the same answer bakes the bay as 0 m ground.
    bare = dict(shipped["SANTACATARINA1M"])
    del bare["source_nodata"]
    (leaky, leaky_nodata) = _fetch(bare, str(tmp_path / "leaky.tif"),
                                   monkeypatch)
    assert (leaky[leaky != leaky_nodata] == 0.0).any()
