"""The Mexico INEGI elevation providers (CEM 15 m WCS, 1:10 000 sheets).

All headless: the INEGI POST endpoints are monkeypatched with answers
recorded live on 2026-11-29 (trimmed to the fields the strategy reads),
and the sheet archive is a tiny EHdr BIL zipped with the BACKSLASH member
paths INEGI's zips carry.  No test touches the network.
"""

import json
import os
import shutil
import sys
import types
import zipfile

import numpy
import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src")
)

import O4_Airport_Elevation_Insets as INSETS  # noqa: E402
import O4_File_Names as FNAMES  # noqa: E402
from elevation_access import registry as ea_registry  # noqa: E402
from elevation_access.gdal_support import gdal, has_gdal  # noqa: E402
from elevation_access.strategies import inegi_sheets  # noqa: E402
from elevation_access.strategies.wcs_kvp import WcsKvpStrategy  # noqa: E402

SHIPPED_PROVIDERS_DIRECTORY = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "Providers",
    "Elevation"))

#: Recorded 2026-11-29: ``getFormato10k.do`` res=1.5&mod=T, two entries.
RECORDED_LISTING = [
    {"cve": "E14A39C3", "x": -1.1029906207943011E7, "y": 2202824.52117178},
    {"cve": "D14B16C1", "x": -1.080726722507629E7, "y": 1801104.4203067322},
]

#: Recorded 2026-11-29: ``getF10KDescarga.do`` res=5&mod=T&cve=F12B44C4.
RECORDED_DETAIL = [{
    "cve_carta": "F12B44C4", "res": "5", "mod": "T", "datum": "ITRF08",
    "url_descarga": "https://www.inegi.org.mx/contenidos/productos/"
                    "prod_serv/contenidos/espanol/bvinegi/productos/"
                    "geografia/imagen_cartografica/1_10_000/lidar/"
                    "Terreno_ASCII/889463089483",
    "archivo": "|_b.zip,4.63 MB|_as.zip,8.77 MB|_gr.zip,3.31 MB",
}]


def _definition(**extra):
    definition = {
        "code": "TESTINEGI",
        "access_strategy": "inegi_sheets",
        "sheet_list_url": "https://inegi.test/getFormato10k.do",
        "sheet_detail_url": "https://inegi.test/getF10KDescarga.do",
        "sheet_list_form": "res=5&mod=T",
        "archive_suffix": "_b.zip",
        "native_resolution_m": "5",
        "vertical_datum": "MSL",
    }
    definition.update(extra)
    return definition


def _fake_post(monkeypatch, listing, detail):
    import requests

    calls = []

    def _post(url, data=None, timeout=None, headers=None):
        calls.append((url, data))
        payload = listing if "Formato10k" in url else detail
        return types.SimpleNamespace(status_code=200, json=lambda: payload)

    monkeypatch.setattr(requests, "post", _post)
    return calls


def test_sheet_box_from_the_recorded_centroid():
    """E14A39C3's centroid sits at (2k+1)/36 deg lon, (2k+1)/32 deg lat:
    the 1:10 000 sheet is 1/18 x 1/16 degree around it."""
    entry = RECORDED_LISTING[0]
    box = inegi_sheets._sheet_box_from_centroid(
        entry["x"], entry["y"], 1.0 / 18.0, 1.0 / 16.0, 0.0)
    assert box[0] == pytest.approx(-99.1111111, abs=1e-6)
    assert box[2] == pytest.approx(-99.0555556, abs=1e-6)
    assert box[1] == pytest.approx(19.375, abs=1e-5)
    assert box[3] == pytest.approx(19.4375, abs=1e-5)


def test_discovery_lists_once_and_picks_the_intersecting_sheet(
        tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    calls = _fake_post(monkeypatch, RECORDED_LISTING, RECORDED_DETAIL)
    strategy = inegi_sheets.InegiSheetsStrategy()
    box = (-99.09, 19.40, -99.06, 19.42)
    found = strategy.discover(_definition(), box)
    assert [entry["source_id"] for entry in found] == ["E14A39C3"]
    assert calls == [("https://inegi.test/getFormato10k.do", "res=5&mod=T")]
    # The listing is cached: a second discovery asks nothing.
    assert strategy.discover(_definition(), box)
    assert len(calls) == 1
    index_file = tmp_path / "testinegi_sheet_index.json"
    with open(index_file, encoding="utf-8") as handle:
        assert set(json.load(handle)["sheets"]) == {"E14A39C3", "D14B16C1"}
    # Outside every sheet: an honest no-coverage.
    assert strategy.discover(_definition(), (-100.5, 25.0, -100.4, 25.1)) \
        is None


def test_archive_url_is_url_descarga_plus_the_bil_suffix(
        tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    calls = _fake_post(monkeypatch, RECORDED_LISTING, RECORDED_DETAIL)
    strategy = inegi_sheets.InegiSheetsStrategy()
    index = {}
    url = strategy._archive_url(_definition(), index, "F12B44C4")
    assert url == RECORDED_DETAIL[0]["url_descarga"] + "_b.zip"
    assert calls[-1] == ("https://inegi.test/getF10KDescarga.do",
                         "res=5&mod=T&cve=F12B44C4")
    assert strategy._archive_url(_definition(), index, "F12B44C4") == url
    assert len(calls) == 1
    # A product offering no BIL archive for the sheet answers None.
    assert strategy._archive_url(
        _definition(archive_suffix="_xx.zip"), {}, "F12B44C4") is None


def _write_sheet_zip(path, west, north, pixel_deg, size, value):
    """A float32 EHdr BIL in INEGI's own header layout (recorded from
    F12B44C4_b.zip), in EPSG:4326, zipped under BACKSLASH member paths;
    its first row is the float32 nodata."""
    values = numpy.full((size, size), value, dtype="<f4")
    values[0, :] = numpy.float32(-3.4028231e38)
    header = "\n".join([
        "BYTEORDER      I", "LAYOUT         BIL",
        "NROWS          %d" % size, "NCOLS          %d" % size,
        "NBANDS         1", "NBITS          32",
        "BANDROWBYTES   %d" % (4 * size),
        "TOTALROWBYTES  %d" % (4 * size), "PIXELTYPE      FLOAT",
        "ULXMAP         %r" % (west + pixel_deg / 2.0),
        "ULYMAP         %r" % (north - pixel_deg / 2.0),
        "XDIM           %r" % pixel_deg, "YDIM           %r" % pixel_deg,
        "NODATA         -3.4028231e+038", ""])
    projection = ('GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID['
                  '"WGS_1984",6378137.0,298.257223563]],PRIMEM["Greenwich",'
                  '0.0],UNIT["Degree",0.0174532925199433]]')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("conjunto_de_datos\\e14a39c3_mt.bil",
                         values.tobytes())
        archive.writestr("conjunto_de_datos\\e14a39c3_mt.hdr", header)
        archive.writestr("conjunto_de_datos\\e14a39c3_mt.prj", projection)
        archive.writestr("metadatos\\metadato_mdt.txt", "Title: test")


@pytest.mark.skipif(not has_gdal, reason="GDAL required")
def test_fetch_downloads_the_sheet_and_warps_its_bil(tmp_path, monkeypatch):
    """Under the engine's EMPTY_DIR readdir policy (live MM15 2026-11-29:
    the warp could not open the .bil without its .hdr sibling)."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    previous = gdal.GetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN")
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    try:
        _fetch_one_sheet(tmp_path, monkeypatch)
    finally:
        gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", previous)


def _fetch_one_sheet(tmp_path, monkeypatch):
    _fake_post(monkeypatch, RECORDED_LISTING, [dict(
        RECORDED_DETAIL[0], cve_carta="E14A39C3")])
    fixture = str(tmp_path / "fixture_b.zip")
    _write_sheet_zip(fixture, -99.12, 19.44, 0.0005, 140, 2230.5)
    downloads = []

    def _download(definition, source, scratch_path, member, label):
        downloads.append(source["download_url"])
        shutil.copy(fixture, scratch_path)
        return True

    monkeypatch.setattr(inegi_sheets, "download_zip_whole", _download)
    destination = str(tmp_path / "insets" / "MMMX_testinegi.tif")
    os.makedirs(os.path.dirname(destination))
    provenance = inegi_sheets.InegiSheetsStrategy().fetch(
        _definition(), (-99.09, 19.40, -99.06, 19.42), 5.0, destination)
    assert provenance is not None
    assert provenance["source_ids"] == ["E14A39C3"]
    assert downloads == [RECORDED_DETAIL[0]["url_descarga"] + "_b.zip"]
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    dataset = None
    valid = values[values > -1000]
    assert valid.size and float(valid.mean()) == pytest.approx(2230.5,
                                                               abs=0.01)


@pytest.mark.skipif(not has_gdal, reason="GDAL required")
def test_fetch_over_the_sheet_cap_is_unavailable(tmp_path, monkeypatch):
    from elevation_access.base import ProviderUnavailable

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    _fake_post(monkeypatch, RECORDED_LISTING, RECORDED_DETAIL)
    with pytest.raises(ProviderUnavailable):
        inegi_sheets.InegiSheetsStrategy().fetch(
            _definition(max_sheets_per_airport="0"),
            (-99.09, 19.40, -99.06, 19.42), 5.0,
            str(tmp_path / "MMMX_testinegi.tif"))


def test_shipped_inegi_providers_parse_and_ladder():
    registry = INSETS.initialize_elevation_providers_dict(
        SHIPPED_PROVIDERS_DIRECTORY)
    for code in ("INEGICEM15M", "INEGIMDT5M", "INEGIMDT1M5"):
        definition = registry[code]
        assert definition["role"] == "airport_inset", code
        assert definition["access_strategy"] in ea_registry.ACCESS_STRATEGIES
        assert "MEX" in str(definition["country"]), code
        assert definition["license"].startswith("INEGI"), code
    # 1.5 m preferred, then 5 m, then CEM; all above the FABDEM floor.
    assert (registry["INEGIMDT1M5"]["priority"]
            > registry["INEGIMDT5M"]["priority"]
            > registry["INEGICEM15M"]["priority"]
            > registry["FABDEM"]["priority"])
    # CEM 15 m is a rung only (measured worse than FABDEM at MMUN).
    assert INSETS.definition_is_ladder_only(registry["INEGICEM15M"])
    assert "INEGICEM15M" not in [
        definition["code"] for definition in
        INSETS.select_provider_definitions("auto")]
    rungs = [rung.get("provider") for rung in
             registry["INEGIMDT1M5"]["resolution_ladder_rungs"]]
    assert rungs == ["INEGIMDT5M", "INEGICEM15M"]


def test_cem_request_is_a_wcs_1_0_0_getcoverage_in_degrees():
    registry = INSETS.initialize_elevation_providers_dict(
        SHIPPED_PROVIDERS_DIRECTORY)
    definition = registry["INEGICEM15M"]
    urls = WcsKvpStrategy()._request_urls(
        definition, (-109.73, 23.14, -109.70, 23.17), 15.0)
    assert len(urls) == 1
    url = urls[0]
    assert "coverage=cem4_workespace:cem15m_3857" in url
    assert "crs=epsg:4326" in url
    query = dict(part.split("=", 1) for part in url.split("?", 1)[1]
                 .split("&"))
    (west, south, east, north) = [float(v) for v in query["bbox"].split(",")]
    assert west < -109.73 and east > -109.70 and south < 23.14
    # ~3.3 km padded box at 15 m: a few hundred pixels, never degrees.
    assert 200 < int(query["width"]) < 400
    assert 200 < int(query["height"]) < 400


def test_the_sheets_serve_coastline_band_cells():
    """Owner 2026-11-29T19:24Z: INEGI serves the coastline band (and the
    tile overlay) as well as airport insets."""
    import O4_Elevation_Ladder as LADDER
    registry = INSETS.initialize_elevation_providers_dict(
        SHIPPED_PROVIDERS_DIRECTORY)
    assert LADDER.reads_windows(registry["INEGIMDT5M"])
    assert LADDER.reads_windows(registry["INEGIMDT1M5"])
