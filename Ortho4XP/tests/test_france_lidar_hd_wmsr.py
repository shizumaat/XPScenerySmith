"""France's LiDAR HD is read through windows of the GeoPF WMS-R (#2335).

The WFS tile index (#1944) pulled whole 1 km tiles at native 0.5 m for
every cell and inset, whatever posting was asked.  FRANCE50CM and its
intertidal twin FRANCETIDAL now ask the box at the requested posting
(the server resamples).  A window the campaign has not flown, or open
sea, answers nodata -9999 everywhere and reads as no coverage.  The
fixtures are two live 40 x 40 px answers (2026-11-29): land near
Toulouse and open sea off Arcachon.  No network: ``requests.get`` is
stubbed with them.
"""

import os
import re
import types

import O4_Airport_Elevation_Insets as INSETS
import pytest
from elevation_access import registry as ea_registry

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROVIDERS = os.path.normpath(
    os.path.join(_HERE, "..", "Providers", "Elevation"))
_FIXTURES = os.path.join(_HERE, "fixtures", "france_lidar_hd_wmsr")
_LAYER = "IGNF_LIDAR-HD_MNT_ELEVATION.ELEVATIONGRIDCOVERAGE.LAMB93"
#: Inside each fixture's 40 m Lambert-93 square (WGS84 degrees).
_LAND_BOX = (1.43975, 43.60790, 1.44010, 43.60815)
_SEA_BOX = (-2.04214, 44.58416, -2.04179, 44.58443)


@pytest.fixture
def shipped():
    INSETS.initialize_elevation_providers_dict(_PROVIDERS)
    return INSETS.elevation_providers_dict


def _answer(monkeypatch, name):
    import requests

    with open(os.path.join(_FIXTURES, name), "rb") as handle:
        body = handle.read()
    seen = []

    def _get(url, timeout=None, **_kwargs):
        seen.append(url)
        return types.SimpleNamespace(status_code=200, content=body)

    monkeypatch.setattr(requests, "get", _get)
    return seen


@pytest.mark.parametrize("code", ["FRANCE50CM", "FRANCETIDAL"])
def test_lidar_hd_is_a_windowed_getmap(shipped, code):
    definition = shipped[code]
    assert definition["access_strategy"] == "wcs_kvp"
    assert "LAYERS=" + _LAYER in definition["wcs_getcoverage_template"]
    assert "FORMAT=image/geotiff" in definition["wcs_getcoverage_template"]
    assert float(definition["max_request_pixels"]) == 5010
    assert float(definition["source_nodata"]) == -9999


def test_a_1m_ask_requests_1m_pixels_not_native(shipped):
    pytest.importorskip("osgeo.osr")   # the request grid reprojects
    strategy = ea_registry.ACCESS_STRATEGIES["wcs_kvp"]()
    box = (1.435, 43.605, 1.441, 43.609)  # ~480 x 440 m
    (x0, _y0, x1, _y1, pixel_m, width, _h) = strategy._request_grid(
        shipped["FRANCE50CM"], box, 1.0)
    assert pixel_m == 1.0 and abs(width - (x1 - x0)) <= 1
    assert strategy._request_grid(shipped["FRANCE50CM"], box, None)[4] \
        == 0.5


def test_a_window_over_land_reads_heights(shipped, tmp_path, monkeypatch):
    pytest.importorskip("osgeo.gdal")
    seen = _answer(monkeypatch, "land.tif")
    strategy = ea_registry.ACCESS_STRATEGIES["wcs_kvp"]()
    result = strategy.fetch(shipped["FRANCE50CM"], _LAND_BOX, 1.0,
                            str(tmp_path / "land_out.tif"))
    assert result and result["provider"] == "FRANCE50CM"
    assert seen and all(re.search("WIDTH=\\d+&HEIGHT=\\d+", u) for u in seen)
    from osgeo import gdal

    dataset = gdal.Open(str(tmp_path / "land_out.tif"))
    values = dataset.GetRasterBand(1).ReadAsArray()
    assert 130.0 < values.min() and values.max() < 150.0


@pytest.mark.parametrize("code", ["FRANCE50CM", "FRANCETIDAL"])
def test_a_window_outside_coverage_is_no_coverage_never_0m(
        shipped, tmp_path, monkeypatch, code):
    pytest.importorskip("osgeo.gdal")
    _answer(monkeypatch, "sea.tif")
    strategy = ea_registry.ACCESS_STRATEGIES["wcs_kvp"]()
    destination = tmp_path / "sea_out.tif"
    assert strategy.fetch(shipped[code], _SEA_BOX, 1.0,
                          str(destination)) is None
    assert not destination.exists()
