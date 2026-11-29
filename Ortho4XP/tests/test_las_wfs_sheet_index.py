"""SAOPAULO1M -- ``las_tile_index`` over a WFS grid of sheet codes.

The GeoSampa index (``geoportal:quadricula_folha_mds``) is a WFS
GetFeature GeoJSON whose features carry only the sheet code
(``cd_quadricula``); the tile URL is ``tile_url_template`` with
``{name}`` = that code.  The PMSP 2017 tiles are LAS 1.0 point format 3
with NO CRS record (``header_crs_required=False`` takes ``source_crs``).
The fixture is a three-feature excerpt of the real index (2026-11-29);
the WFS is served by a local HTTP server.  No network.
"""

import http.server
import os
import threading

import pytest

import O4_Airport_Elevation_Insets as INSETS
from elevation_access import base as ea_base
from elevation_access import capabilities as ea_capabilities
from elevation_access import definitions as ea_definitions
from elevation_access import las_tiles as ea_las_tiles
from elevation_access.strategies import las_tile_index as ea_las_tile_index

pytest.importorskip("osgeo.ogr")
import test_las_tile_index as LTI  # noqa: E402  (the synthetic tile)

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                       "geosampa_quadricula_folha_mds_excerpt.geojson")
TEMPLATE = "https://tiles.test/MDS_color_{name}.laz"
# Two adjacent sheets over Congonhas (3316-443 west of 3316-444).
SHEET_443 = (-46.65625, -23.62500002, -46.65104167, -23.61979169)
SHEET_444 = (-46.65104167, -23.62500002, -46.64583334, -23.61979168)


def _definition(index_url, **overrides):
    definition = LTI._definition(
        code="WFSTEST", index_format="ogr", index_url=index_url,
        index_name_field="cd_quadricula", tile_url_template=TEMPLATE)
    definition.pop("index_url_template", None)
    definition.update(overrides)
    return definition


def _inside(box, shrink=0.2):
    (west, south, east, north) = box
    dx, dy = (east - west) * shrink, (north - south) * shrink
    return (west + dx, south + dy, east - dx, north - dy)


def test_sheet_codes_take_their_url_from_the_template():
    strategy = ea_las_tile_index.LasTileIndexStrategy()
    box = (SHEET_443[0], SHEET_443[1], SHEET_444[2], SHEET_444[3])
    listing = strategy.discover(_definition(FIXTURE), _inside(box, 0.05))
    assert [source["source_id"] for source in listing] == [
        "3316-443", "3316-444"]
    assert [source["download_url"] for source in listing] == [
        "https://tiles.test/MDS_color_3316-443.laz",
        "https://tiles.test/MDS_color_3316-444.laz"]
    # the surgical footprint keeps only the sheet it meets
    from shapely.geometry import box as shapely_box

    core = INSETS._polygon_mapping(shapely_box(*_inside(SHEET_444)))
    surgical = _definition(FIXTURE, **{ea_las_tiles.LAS_FOOTPRINT_KEY: core})
    assert [source["source_id"] for source in strategy.discover(
        surgical, _inside(box, 0.05))] == ["3316-444"]


def test_no_url_attribute_and_no_template_is_transient():
    definition = _definition(FIXTURE)
    definition.pop("tile_url_template")
    with pytest.raises(ea_base.TransientFetchError,
                       match="no 'url'/'cd_quadricula' attribute"):
        ea_las_tile_index.LasTileIndexStrategy().discover(
            definition, _inside(SHEET_444))


class _WfsHandler(http.server.BaseHTTPRequestHandler):
    paths_seen = []

    def do_GET(self):  # noqa: N802 (http.server API)
        self.paths_seen.append(self.path)
        with open(FIXTURE, "rb") as handle:
            body = handle.read()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_wfs_getfeature_url_is_opened_as_a_service_response():
    handler = type("Handler", (_WfsHandler,), {"paths_seen": []})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = ("http://127.0.0.1:%d/geoserver/wfs?service=WFS&version=2.0.0"
               "&request=GetFeature&typeNames=geoportal:quadricula_folha_mds"
               "&outputFormat=application/json&srsName=EPSG:4326"
               % server.server_address[1])
        listing = ea_las_tile_index.LasTileIndexStrategy().discover(
            _definition(url), _inside(SHEET_444))
    finally:
        server.shutdown()
        server.server_close()
    assert [source["source_id"] for source in listing] == ["3316-444"]
    assert handler.paths_seen
    assert all("request=GetFeature" in path for path in handler.paths_seen)


def test_header_without_crs_takes_source_crs_only_when_declared(tmp_path):
    las = LTI._write_las(tmp_path / "t.las", epsg=None, point_format=3,
                         version="1.2")
    lenient = LTI._definition(point_formats="3", header_crs_required="False")
    assert ea_las_tile_index.validate_las_tile(las, lenient)["epsg"] == 6428
    with pytest.raises(ea_base.ProviderUnavailable,
                       match="declares CRS EPSG:None"):
        ea_las_tile_index.validate_las_tile(
            las, LTI._definition(point_formats="3"))
    # a header declaring ANOTHER CRS is refused either way
    other = LTI._write_las(tmp_path / "o.las", epsg=2232, point_format=3,
                           version="1.2")
    with pytest.raises(ea_base.ProviderUnavailable, match="EPSG:2232"):
        ea_las_tile_index.validate_las_tile(other, lenient)


def test_shipped_saopaulo1m_definition():
    providers = INSETS.initialize_elevation_providers_dict()
    definition = providers["SAOPAULO1M"]
    assert definition["access_strategy"] == "las_tile_index"
    assert definition["index_format"] == ea_las_tile_index.LAS_INDEX_FORMAT_OGR
    assert "request=GetFeature" in definition["index_url"]
    assert definition["index_name_field"] == "cd_quadricula"
    assert "{name}" in definition["tile_url_template"]
    assert definition["country"] == "BRA"
    assert definition["role"] == ea_definitions.ROLE_AIRPORT_INSET
    assert INSETS.provider_required_capabilities(definition) == [
        ea_capabilities.CAPABILITY_LAS, ea_capabilities.CAPABILITY_LAZ]
    assert definition["license"] == (
        "GNU General Public License v3.0 (GPL-3.0)")
    assert definition["license_note"] and definition["attribution"]
    assert definition["enabled"] is True
    # SBSP and SBMT inside the city; SBGR (Guarulhos) and three
    # controls outside every box
    for box in ((-46.67, -23.64, -46.645, -23.614),
                (-46.645, -23.515, -46.63, -23.50)):
        assert ea_definitions._coverage_bbox_intersects(definition, box)
    for box in ((-46.50, -23.445, -46.44, -23.42),
                (31.38, 30.10, 31.42, 30.14),
                (-80.96, 35.20, -80.92, 35.24),
                (-106.88, 39.21, -106.86, 39.23)):
        assert not ea_definitions._coverage_bbox_intersects(definition, box)
