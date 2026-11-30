"""Every elevation provider at 10 m or better serves the coastline band
(owner 2026-11-29T19:36Z; ``docs/specs/coastline-band-providers.md``).

For each access strategy flipped to ``supports_wide_area``: one shipped
provider reads windows (so a band, ring or tile-overlay cell may ask it),
and a box past the strategy's size cap answers UNAVAILABLE (marked
``declined_by_cap``) before any byte moves -- never a durable
no-coverage.  Synthetic: no network.
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src")
)

import O4_Airport_Elevation_Insets as INSETS  # noqa: E402
import O4_Elevation_Ladder as LADDER  # noqa: E402
from elevation_access.base import ProviderUnavailable  # noqa: E402
from elevation_access.gdal_support import has_gdal  # noqa: E402
from elevation_access.registry import ACCESS_STRATEGIES  # noqa: E402

SHIPPED = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "Providers",
    "Elevation"))

needs_gdal = pytest.mark.skipif(not has_gdal, reason="requires GDAL")

#: strategy -> one shipped provider it serves.
FLIPPED = {
    "wcs_kvp": "HESSE1M",
    "tile_grid_http": "BAVARIA1M",
    "static_stac": "CUDEMHAWAII",
    "arcgis_lerc_tiles": "ZAGREB1M",
    "arcgis_export_image": "HILLSBOROUGHNATIVE",
    "arcgis_feature_tiles": "IRELAND1M",
    "xyz_text_tiles": "JAPAN5M",
    "stac_dated_strips": "ARCTICDEM2M",
}


@pytest.fixture(scope="module")
def registry():
    return INSETS.initialize_elevation_providers_dict(SHIPPED)


#: A whole 1 degree tile inside each provider's coverage.
WHOLE_TILE = {
    "HESSE1M": (8, 50, 9, 51),
    "BAVARIA1M": (11, 48, 12, 49),
    "CUDEMHAWAII": (-156, 19, -155, 20),
    "HILLSBOROUGHNATIVE": (-83, 27, -82, 28),
    "IRELAND1M": (-8, 53, -7, 54),
    "FRANCE50CM": (2, 48, 3, 49),
    "JAPAN5M": (139, 35, 140, 36),
    "ARCTICDEM2M": (-52, 64, -51, 65),
}


def _whole_tile(definition):
    return WHOLE_TILE[definition["code"]]


def _assert_declined(definition, box, tmp_path, resolution_m=1.0):
    strategy = ACCESS_STRATEGIES[definition["access_strategy"]]()
    with pytest.raises(ProviderUnavailable) as caught:
        strategy.fetch(definition, box, resolution_m,
                       str(tmp_path / "out.tif"))
    assert getattr(caught.value, "declined_by_cap", False), caught.value


@pytest.mark.parametrize("strategy,code", sorted(FLIPPED.items()))
def test_the_provider_reads_windows(registry, strategy, code):
    definition = registry[code]
    assert definition["access_strategy"] == strategy
    assert LADDER.reads_windows(definition)


@needs_gdal
@pytest.mark.parametrize("code", ["HESSE1M", "BAVARIA1M",
                                  "HILLSBOROUGHNATIVE", "JAPAN5M",
                                  "ARCTICDEM2M"])
def test_a_whole_tile_is_declined_before_any_request(
        registry, code, tmp_path, monkeypatch):
    import requests

    def no_network(*_args, **_kwargs):
        raise AssertionError("the cap must answer before any request")

    monkeypatch.setattr(requests, "get", no_network)
    monkeypatch.setattr(requests.Session, "get", no_network)
    monkeypatch.setattr(requests.Session, "head", no_network)
    definition = registry[code]
    _assert_declined(definition, _whole_tile(definition), tmp_path)


@needs_gdal
def test_a_lerc_pyramid_whole_tile_is_declined(registry, tmp_path,
                                               monkeypatch):
    from elevation_access.strategies import arcgis_lerc_tiles

    monkeypatch.setattr(arcgis_lerc_tiles, "lerc_decode_available",
                        lambda: True)
    definition = registry["ZAGREB1M"]
    _assert_declined(definition, (15.5, 45.5, 16.5, 46.5), tmp_path)


def _many_sources(count, **extra):
    return [dict({"url": "https://example.invalid/%d.zip" % number,
                  "href": "https://example.invalid/%d.tif" % number,
                  "bbox": [0, 0, 1, 1]}, **extra)
            for number in range(count)]


@needs_gdal
@pytest.mark.parametrize("code,count", [("CUDEMHAWAII", 401),
                                        ("IRELAND1M", 9)])
def test_a_listing_past_the_cap_is_declined(registry, code, count,
                                            tmp_path, monkeypatch):
    definition = registry[code]
    strategy_class = ACCESS_STRATEGIES[definition["access_strategy"]]
    monkeypatch.setattr(strategy_class, "discover",
                        lambda self, *a, **k: _many_sources(count))
    _assert_declined(definition, _whole_tile(definition), tmp_path)


@needs_gdal
def test_a_truncated_wfs_listing_is_declined(registry, tmp_path,
                                             monkeypatch):
    import requests
    from elevation_access.strategies import wfs_tile_index

    monkeypatch.setattr(requests, "get", lambda *a, **k: object())
    monkeypatch.setattr(
        wfs_tile_index, "discovery_json_payload",
        lambda response, label: {"numberMatched": 5000,
                                 "features": [{"properties": {"url": "u"}}]
                                 * 120})
    # No shipped provider reads a WFS index since #2335: FRANCE50CM's
    # coverage and keys stand in for one.
    definition = dict(
        registry["FRANCE50CM"], access_strategy="wfs_tile_index",
        wfs_service_url="https://wfs.test/ows", wfs_type_name="T:tiles",
        url_property="url")
    _assert_declined(definition, _whole_tile(definition), tmp_path)


@needs_gdal
def test_a_band_cell_fits_the_tile_grid_cap(registry):
    """A 0.1 degree cell of 1 km grid tiles (the worst case over 47-55 N
    in EPSG:25832) stays under the tile cap: the band is served, not
    declined."""
    from elevation_access.definitions import transform_bounding_box_to_epsg

    cap = ACCESS_STRATEGIES["tile_grid_http"].MAXIMUM_TILES_PER_FETCH
    worst = 0
    for tenth in range(470, 551, 8):
        for lon in (6, 9, 12):
            box = (lon, tenth / 10.0, lon + 0.1, tenth / 10.0 + 0.1)
            (x0, y0, x1, y1) = transform_bounding_box_to_epsg(box, 25832)
            worst = max(worst, (int(x1 // 1000) - int(x0 // 1000) + 1)
                        * (int(y1 // 1000) - int(y0 // 1000) + 1))
    assert worst <= cap


@needs_gdal
def test_an_arcticdem_band_cell_is_not_declined(registry, tmp_path,
                                                monkeypatch):
    """A 0.1 degree cell at 2 m passes the strip composite's pixel cap: it
    reaches the search (here answering nothing -> no coverage)."""
    definition = registry["ARCTICDEM2M"]
    strategy_class = ACCESS_STRATEGIES["stac_dated_strips"]
    monkeypatch.setattr(strategy_class, "discover",
                        lambda self, *a, **k: None)
    strategy = strategy_class()
    assert strategy.fetch(definition, (-51.8, 64.1, -51.7, 64.2), 2.0,
                          str(tmp_path / "cell.tif")) is None
