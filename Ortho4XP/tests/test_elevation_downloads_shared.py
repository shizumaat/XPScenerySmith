"""Two tiles never download the same elevation twice (#2258, RULINGS
2026-11-30e): real second processes, each asking for one shared native file
and one shared cell.  Every request is counted in a log file; no network.
"""

import os
import subprocess
import sys
import time

import O4_Download_Manager as DOWNLOADS
import O4_Elevation_Level as RINGS
import O4_File_Names as FNAMES
import O4_UI_Utils as UI
import pytest
from elevation_access import cell_flight as CELL
from elevation_access import native_store as STORE
from elevation_access import needed_area as NEEDED
from elevation_access import provider_outage as OUTAGE
from elevation_access.base import ProviderUnavailable, TransientFetchError

_SRC = os.path.dirname(os.path.abspath(DOWNLOADS.__file__))
_URL = "https://server.test/sheet_7.zip"
_BOX = (0.0, 0.0, 0.1, 0.1)

#: One tile's process: (what, mode, root, tag).  ``ok`` takes a second to
#: answer, ``fail`` fails after one, ``hang`` never ends.
_TILE = r"""
import os, sys, time, types
what, mode, root, tag, src = sys.argv[1:6]
sys.path.insert(0, src)
os.environ["O4_NATIVE_STORE_DIR"] = os.path.join(root, "store")
import O4_File_Names as FNAMES
FNAMES.Tmp_dir = os.path.join(root, "tmp")
from elevation_access import cell_flight as CELL, native_store as STORE
from elevation_access.base import TransientFetchError
import O4_UI_Utils as UI

def asked():
    with open(os.path.join(root, "requests.log"), "a") as log:
        log.write(tag + "\n")
    if mode == "hang":
        time.sleep(300)
    if mode == "stop":
        time.sleep(1.0)
        UI.red_flag = True
        raise TransientFetchError("stopped")
    time.sleep(1.0)
    if mode == "fail":
        raise TransientFetchError("died")

def get(url, **_options):
    asked()
    return types.SimpleNamespace(status_code=404 if mode == "none" else 200,
                                 content=b"PK native", headers={})

def fetch(path):
    asked()
    if mode == "none":
        return None
    with open(path, "wb") as raster:
        raster.write(b"raster")
    return {"provider": tag}

if what == "native":
    try:
        print(STORE.fetch_url("https://server.test/sheet_7.zip",
                              os.path.join(root, tag, "x.zip"), get=get))
    except Exception as error:
        print("raised", type(error).__name__)
else:
    print(CELL.obtain_cell(os.path.join(root, "cell_01_02_p_r_10.0m.tif"),
                           fetch, (0.0, 0.0, 0.1, 0.1), 10.0,
                           lambda _p: False)[0])
"""


def _tile(tmp_path, what, mode, tag):
    script = tmp_path / "tile.py"
    script.write_text(_TILE, encoding="utf-8", newline="\n")
    return subprocess.Popen(
        [sys.executable, str(script), what, mode, str(tmp_path), tag, _SRC],
        stdout=subprocess.PIPE, text=True, encoding="utf-8")


def _requests(tmp_path):
    try:
        return (tmp_path / "requests.log").read_text(
            encoding="utf-8").split()
    except OSError:
        return []


def _leader(tmp_path, what, mode):
    process = _tile(tmp_path, what, mode, "a")
    deadline = time.monotonic() + 60
    while not _requests(tmp_path) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert _requests(tmp_path) == ["a"]
    return process


def _answer(process):
    return process.communicate(timeout=60)[0].split()[-1]


@pytest.mark.parametrize("what, mode, answer", [
    ("native", "ok", "True"), ("cell", "ok", "ok"),
    ("native", "none", "False"), ("cell", "none", "no-data"),
    ("native", "fail", "TransientFetchError"), ("cell", "fail", "raised")])
def test_two_tiles_ask_for_one_resource_once(tmp_path, what, mode, answer):
    """The waiter takes the leader's file, its no-coverage or its failure."""
    leader = _leader(tmp_path, what, mode)
    waiter = _tile(tmp_path, what, mode, "b")
    assert [_answer(leader), _answer(waiter)] == [answer, answer]
    assert _requests(tmp_path) == ["a"]
    folder = tmp_path / "store" / ("cells" if what == "cell" else
                                   ".download_manager")
    states = [FNAMES.read_json_dict(str(path))
              for path in folder.glob("*.json")]
    assert [state["requests"] for state in states] == [1]


@pytest.mark.parametrize("what, answer", [("native", "True"), ("cell", "ok")])
@pytest.mark.parametrize("end", ["kill", "stop"])
def test_a_killed_or_stopped_leader_is_taken_over(tmp_path, what, answer, end):
    leader = _leader(tmp_path, what, "hang" if end == "kill" else "stop")
    waiter = _tile(tmp_path, what, "ok", "b")
    if end == "kill":
        time.sleep(0.5)
        leader.kill()
    leader.communicate(timeout=60)
    assert _answer(waiter) == answer
    assert _requests(tmp_path) == ["a", "b"]


def _get(body=b"PK bytes", status=200, headers=None, log=None):
    import types

    def get(url, **_options):
        if log is not None:
            log.append(url)
        return types.SimpleNamespace(status_code=status, content=body,
                                     headers=headers or {})
    return get


def test_a_native_file_is_kept_and_outlives_its_readers(tmp_path):
    log = []
    for name in ("cell_a", "cell_b"):
        path = str(tmp_path / name / "t.zip")
        assert STORE.fetch_url(_URL, path, get=_get(log=log))
        assert open(path, "rb").read() == b"PK bytes"
        os.remove(path)                     # each reader removes its own
    assert len(log) == 1
    STORE.forget(_URL)
    assert STORE.fetch_url(_URL, str(tmp_path / "c.zip"), get=_get(log=log))
    assert len(log) == 2


def test_the_store_holds_its_bound_oldest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(STORE, "MAX_BYTES", 20)
    monkeypatch.setitem(STORE._STATE, "trimmed", time.time())
    for n in range(4):
        path = str(tmp_path / ("%d.zip" % n))
        STORE.fetch_url("%s?%d" % (_URL, n), path, get=_get())
        stored = STORE._target(STORE.store_root(), "%s?%d" % (_URL, n))
        os.utime(stored, (time.time() - 100 + n,) * 2)
    monkeypatch.setitem(STORE._STATE, "trimmed", 0.0)
    STORE._trim(STORE.store_root())
    kept = [n for n in range(4) if os.path.isfile(
        STORE._target(STORE.store_root(), "%s?%d" % (_URL, n)))]
    assert kept == [2, 3]
    assert os.path.isfile(str(tmp_path / "0.zip"))    # a reader's own link


def test_a_refresh_takes_nothing_older(tmp_path, monkeypatch):
    monkeypatch.setitem(STORE._STATE, "not_before", 0.0)
    log = []
    path = str(tmp_path / "t.zip")
    STORE.fetch_url(_URL, path, get=_get(log=log))
    os.utime(STORE._target(STORE.store_root(), _URL),
             (time.time() - 60,) * 2)
    STORE.refresh_from_now()
    STORE.fetch_url(_URL, path, get=_get(log=log))
    STORE.refresh_from_now()                # the same refresh's next pass
    STORE.fetch_url(_URL, path, get=_get(log=log))
    assert len(log) == 2


@pytest.mark.parametrize("answer, error", [
    ({"status": 503}, TransientFetchError),
    ({"status": 403}, ProviderUnavailable),
    ({"body": b"<html>busy"}, TransientFetchError),
    ({"headers": {"Content-Length": "99"}}, TransientFetchError)])
def test_a_bad_answer_is_never_kept(tmp_path, answer, error):
    with pytest.raises(error):
        STORE.fetch_url(_URL, str(tmp_path / "t.zip"), get=_get(**answer))
    assert STORE.fetch_url(_URL, str(tmp_path / "t.zip"), get=_get())


def test_an_unusable_store_still_downloads(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8", newline="\n")
    monkeypatch.setenv(STORE.STORE_ENV, str(blocker / "under"))
    assert STORE.fetch_url(_URL, str(tmp_path / "t.zip"), get=_get())


def test_a_flights_no_coverage_answers_who_comes_after(tmp_path):
    path = str(tmp_path / "cell_00_00_p_r_10.0m.tif")
    asked = []

    def none(_destination):
        asked.append(1)

    for _build in range(2):
        assert CELL.obtain_cell(path, none, _BOX, 10.0, lambda _p: False)[
            0] == CELL.NO_DATA
    assert asked == [1]
    CELL.obtain_cell(path, none, _BOX, 10.0, lambda _p: False, refresh=True)
    assert asked == [1, 1]                  # a refresh asks again


# ----- the area a held cell covers, and the finer one (GDAL) ------------

def _raster(path, value, west=0.0, east=0.1, pixels=20):
    """A cell raster holding ``value`` between two meridians."""
    gdal = pytest.importorskip("osgeo.gdal")
    import numpy

    data = gdal.GetDriverByName("GTiff").Create(
        path, pixels, pixels, 1, gdal.GDT_Float32)
    step = 0.1 / pixels
    data.SetGeoTransform((0.0, step, 0.0, 0.1, 0.0, -step))
    from osgeo import osr

    wgs84 = osr.SpatialReference()
    wgs84.ImportFromEPSG(4326)
    data.SetProjection(wgs84.ExportToWkt())
    columns = numpy.arange(pixels) * step + step / 2
    values = numpy.full((pixels, pixels), -32768.0, dtype=numpy.float32)
    values[:, (columns > west) & (columns < east)] = value
    data.GetRasterBand(1).SetNoDataValue(-32768.0)
    data.GetRasterBand(1).WriteArray(values)
    return {"provider": "P"}


def _strip(west, east):
    from shapely.geometry import box

    return box(west, 0.0, east, 0.1)


def _read(path):
    from osgeo import gdal

    return gdal.Open(path).ReadAsArray()


def _provider(asked, value):
    """A strategy that fetches four sub-requests, the needed ones only."""
    def fetch(destination):
        wanted = [n for n in range(4)
                  if NEEDED.box_needed((n * 0.025 + 1e-6, 0.0,
                                        (n + 1) * 0.025 - 1e-6, 0.1))]
        asked.append(wanted)
        return _raster(destination, value, wanted[0] * 0.025,
                       (wanted[-1] + 1) * 0.025)
    return fetch


def _obtain(path, fetch, needed, **options):
    return CELL.obtain_cell(path, fetch, _BOX, 10.0, lambda _p: False,
                            needed=needed, **options)


def test_only_the_missing_part_of_a_held_cell_is_fetched(tmp_path):
    pytest.importorskip("osgeo")
    path = str(tmp_path / "cell_00_00_p_r_10.0m.tif")
    asked = []
    for needed in (_strip(0.0, 0.05), _strip(0.0, 0.05), _strip(0.0, 0.1)):
        assert _obtain(path, _provider(asked, 7.0 + len(asked)),
                       needed)[0] == CELL.OK
    assert asked == [[0, 1], [2, 3]]
    values = _read(path)
    assert (values[:, :10] == 7.0).all() and (values[:, 10:] == 8.0).all()
    assert CELL.missing_area(path, None, _BOX) is None


def test_the_missing_part_had_no_data_is_not_asked_again(tmp_path):
    pytest.importorskip("osgeo")
    path = str(tmp_path / "cell_00_00_p_r_10.0m.tif")
    asked = []
    _obtain(path, _provider(asked, 7.0), _strip(0.0, 0.05))

    def nothing(_destination):
        asked.append("rest")

    for _build in range(2):
        assert _obtain(path, nothing, _strip(0.0, 0.1))[0] == CELL.OK
    assert asked == [[0, 1], "rest"]
    assert (_read(path)[:, :10] == 7.0).all()


def test_a_failed_completion_keeps_the_held_cell(tmp_path):
    pytest.importorskip("osgeo")
    path = str(tmp_path / "cell_00_00_p_r_10.0m.tif")
    _obtain(path, _provider([], 7.0), _strip(0.0, 0.05))
    before = open(path, "rb").read()

    def died(_destination):
        raise TransientFetchError("died")

    assert _obtain(path, died, _strip(0.0, 0.1))[0] == CELL.RAISED
    assert open(path, "rb").read() == before


def test_a_cell_with_no_record_is_held_whole(tmp_path):
    """Legacy cells, and strategies that fetch the whole box anyway."""
    pytest.importorskip("osgeo")
    path = str(tmp_path / "cell_00_00_p_r_10.0m.tif")
    _obtain(path, lambda d: _raster(d, 5.0), _strip(0.0, 0.05))
    assert not CELL.is_partial(path)
    assert CELL.missing_area(path, None, _BOX) is None


def test_a_ring_never_takes_a_shore_strip_for_its_cell(tmp_path):
    pytest.importorskip("osgeo")
    band = str(tmp_path / "N00E000_coastline_band" / "cell_00_00_p_r_10.0m.tif")
    ring = str(tmp_path / "N00E000_approach_rings" / "cell_00_00_p_r_10.0m.tif")
    asked = []
    _obtain(band, _provider(asked, 7.0), _strip(0.0, 0.05))
    cell = {"path": ring, "band_path": band}
    assert RINGS.approach_ring_cell_source(cell) is None
    assert _obtain(ring, _provider(asked, 8.0), None,
                   partial=band)[0] == CELL.OK
    assert asked == [[0, 1], [2, 3]]
    assert RINGS.approach_ring_cell_source(cell) == ring


def test_a_finer_held_cell_answers_a_coarser_one(tmp_path):
    pytest.importorskip("osgeo")
    folder = tmp_path / "N00E000_approach_rings"
    folder.mkdir()
    _raster(str(folder / "cell_00_00_p_r_10.31m.tif"), 5.0, pixels=90)
    path = str(folder / "cell_00_00_p_r_30.92m.tif")

    def never(_destination):
        raise AssertionError("a download")

    (outcome, record) = CELL.obtain_cell(path, never, _BOX, 30.92,
                                         lambda _p: False)
    assert outcome == CELL.OK
    assert record["derived_from"] == "cell_00_00_p_r_10.31m.tif"
    assert _read(path).mean() == pytest.approx(5.0)
    other = str(folder / "cell_00_00_p_other_30.92m.tif")
    assert CELL.finer_held(other, None, _BOX) is None


# ----- FABDEM: an unreadable archive is an outage ----------------------

@pytest.mark.parametrize("text, outage", [
    ("HTTP error code: 0 - https://server.test/a.zip", True),
    ("cpl_unzOpenCurrentFile() failed", True),
    ("HTTP response code: 429", False)])
def test_an_unreadable_archive_is_heard_as_an_outage(
        tmp_path, monkeypatch, text, outage):
    pytest.importorskip("osgeo")
    from elevation_access.strategies import degree_named_cog as NAMED
    from elevation_access.strategies.degree_zipped_cog import (
        DegreeZippedCogStrategy as Zipped,
    )

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(UI, "red_flag", False)
    monkeypatch.setattr(OUTAGE, "_STORE", OUTAGE.RestFile(
        "provider_outages.json", OUTAGE.OUTAGE_S))
    asked = []

    def fetch(self, *_args):
        asked.append(1)
        raise TransientFetchError("elevation warp failed: " + text)

    monkeypatch.setattr(NAMED.DegreeNamedCogStrategy, "fetch", fetch)
    for _cell in range(3):
        with pytest.raises(TransientFetchError), \
                OUTAGE.asking_provider("FABDEM"):
            Zipped().fetch({}, _BOX, 30.0, str(tmp_path / "x.tif"))
    assert len(asked) == (1 if outage else 3)
