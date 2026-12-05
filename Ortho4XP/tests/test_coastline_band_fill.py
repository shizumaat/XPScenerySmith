"""A cell is answered by DATA, however its raster was obtained, and a cell
its first source covers only in part is completed by the next (#2351)."""

from __future__ import annotations

import os
import sys
import types

import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src")
)

import O4_Airport_Elevation_Insets as INSETS  # noqa: E402
import O4_Coastline_Band_Fill as FILL  # noqa: E402
import O4_Elevation_Level as LEVEL  # noqa: E402
import O4_File_Names as FNAMES  # noqa: E402
import O4_Lidar_Shoreline as SHORE  # noqa: E402
from elevation_access import cell_flight as CELL  # noqa: E402

pytest.importorskip("osgeo")

NODATA = -32768.0
BOX = (0.0, 0.0, 0.1, 0.1)
METRES = 111.0                   # a 0.001 degree pixel: 100 per cell


def _raster(path, *spans, area=None):
    """A cell raster holding a ramp over the column ``spans`` (0..100)."""
    import numpy
    from osgeo import gdal, osr

    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = gdal.GetDriverByName("GTiff").Create(
        path, 100, 100, 1, gdal.GDT_Float32)
    data.SetGeoTransform((0.0, 0.001, 0.0, 0.1, 0.0, -0.001))
    wgs84 = osr.SpatialReference()
    wgs84.ImportFromEPSG(4326)
    data.SetProjection(wgs84.ExportToWkt())
    values = numpy.full((100, 100), NODATA, dtype=numpy.float32)
    for (first, last) in spans:
        values[:, first:last] = numpy.arange(100)[:, None] + 1.0
    data.GetRasterBand(1).SetNoDataValue(NODATA)
    data.GetRasterBand(1).WriteArray(values)
    if area is not None:
        data.SetMetadataItem(CELL.AREA_ITEM, area.wkt)
    data = None
    return {"provider": "P"}


def _strip(west=0, east=100):
    from shapely.geometry import box

    return box(west / 1000.0, 0.0, east / 1000.0, 0.1)


def _path(tmp_path, code, metres, folder="_coastline_band"):
    return str(tmp_path / ("N00E000" + folder) / (
        "cell_00_00_%s_r_%gm.tif" % (code, metres)))


def _source(tmp_path, code, metres, native=1.0, folder="_coastline_band"):
    path = _path(tmp_path, code, metres, folder)
    return {"code": code, "path": path, "resolution_m": metres,
            "stem": os.path.splitext(os.path.basename(path))[0],
            "source_rung": types.SimpleNamespace(
                definition={"code": code}, native_resolution_m=native)}


@pytest.fixture
def asked(monkeypatch, tmp_path):
    """The requests made: ``answers[code]`` the columns a provider holds,
    ``None`` no coverage; a fetch writes the needed ones."""
    from elevation_access import needed_area

    class Asked(list):
        answers: dict = {}

    log = Asked()
    log.answers = {}

    def fetch(definition, _box, _metres, destination):
        log.append(definition["code"])
        span = log.answers.get(definition["code"])
        if isinstance(span, Exception):
            raise span
        if span is None:
            return None
        wanted = [c for c in range(span[0], span[1], 10)
                  if needed_area.box_needed(
                      (c / 1000 + 1e-6, 0, (c + 10) / 1000 - 1e-6, 0.1))]
        return _raster(destination, *((c, c + 10) for c in wanted))

    monkeypatch.setattr(INSETS, "fetch_inset", fetch)
    monkeypatch.setattr(INSETS, "mask_fetched_provider_fill",
                        lambda *a, **k: None)
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(LEVEL, "_stands_in", lambda code: code == "stand")
    return log


def _walk(sources, outcomes, need):
    """The band's walk of one cell: the stem that answers."""
    cell = {"column": 0, "row": 0, "needed_area": need}
    return next((s["stem"] for s in sources if LEVEL._band_cell_answered(
        s, cell, 0, 0, outcomes, lambda *a: None)), None)


# ----- an empty raster is not data -------------------------------------

@pytest.mark.parametrize("need", [None, _strip()])
def test_an_empty_finer_raster_hands_the_cell_to_the_next_source(
        tmp_path, asked, need):
    _raster(_path(tmp_path, "first", 1))
    _raster(_path(tmp_path, "second", 1), (0, 100))
    sources = [_source(tmp_path, code, 111) for code in ("first", "second")]
    outcomes = {}
    assert _walk(sources, outcomes, need) == sources[1]["stem"]
    assert outcomes[sources[0]["stem"]] == INSETS.NO_COVERAGE
    assert not os.path.exists(sources[0]["path"])
    # both answers came from the disk, and a second build asks nobody too
    stamp = os.stat(sources[1]["path"]).st_mtime_ns
    assert _walk(sources, outcomes, need) == sources[1]["stem"]
    assert asked == [] and os.stat(
        sources[1]["path"]).st_mtime_ns == stamp


def test_an_empty_raster_is_not_held(tmp_path, asked):
    need = _strip()

    def held(metres):
        sources = [_source(tmp_path, c, metres) for c in ("first", "second")]
        is_held = LEVEL._held_sources(
            sources, lambda s: s["path"], need, BOX,
            lambda path: LEVEL._cell_too_sparse(path, need))
        return [is_held(source) for source in sources]

    _raster(_path(tmp_path, "first", 1))
    _raster(_path(tmp_path, "second", 1), (0, 100))
    assert held(1) == [False, True]             # the rasters themselves
    assert held(111) == [False, True]           # what they are cut into


def test_a_near_empty_cut_is_judged_over_its_strip(tmp_path, asked):
    _raster(_path(tmp_path, "first", 1), (0, 1))
    source = _source(tmp_path, "first", 111)
    assert _walk([source], {}, _strip()) is None
    assert asked == []


def test_a_negative_is_learnt_once_for_every_resolution(tmp_path, asked):
    outcomes = {_source(tmp_path, "first", 1)["stem"]: INSETS.NO_COVERAGE}
    assert _walk([_source(tmp_path, "first", 111)], outcomes, None) is None
    assert asked == []
    asked.answers["other"] = (0, 100)
    assert _walk([_source(tmp_path, "other", 111)], outcomes, None)


def test_a_sparse_held_cell_is_not_completed_by_every_build(tmp_path, asked):
    source = _source(tmp_path, "first", 111)
    _raster(source["path"], area=_strip(0, 10))
    outcomes = {}
    for _build in range(2):
        assert _walk([source], outcomes, _strip()) is None
    assert asked == ["first"]


@pytest.mark.parametrize("area", [None, _strip(0, 10)])
def test_an_empty_band_raster_is_no_ring(tmp_path, asked, area):
    """Held whole (copied) or a strip (merged) in the band's cache."""
    band = _path(tmp_path, "first", 111)
    ring = _path(tmp_path, "first", 111, FNAMES.APPROACH_RING_DIR_SUFFIX)
    _raster(band, area=area)
    os.makedirs(os.path.dirname(ring))
    (outcome, _detail) = LEVEL._fetch_cell(
        {"code": "first"}, BOX, METRES, ring, partial=band)
    assert outcome == INSETS.NO_COVERAGE and not os.path.exists(ring)


def test_a_cell_another_flight_wrote_is_judged_too(tmp_path, monkeypatch):
    path = _path(tmp_path, "first", 111)
    _raster(path, (0, 1))
    monkeypatch.setattr(CELL, "obtain_cell", lambda *a, **k: (CELL.OK, None))
    for (need, outcome) in ((_strip(), INSETS.NO_COVERAGE),
                            (_strip(0, 10), "ok")):
        assert LEVEL._fetch_cell({}, BOX, METRES, path, need)[0] == outcome


def test_a_strips_cut_holds_that_strip_only(tmp_path, asked):
    _raster(_path(tmp_path, "first", 1), (0, 50), area=_strip(0, 50))
    source = _source(tmp_path, "first", 111)
    assert _walk([source], {}, _strip(0, 50))
    assert CELL.is_partial(source["path"])


def test_no_data_over_one_area_does_not_answer_another(tmp_path, asked):
    path = _path(tmp_path, "first", 111)
    os.makedirs(os.path.dirname(path))
    for need in (_strip(0, 10), _strip(0, 10), _strip(0, 50)):
        LEVEL._fetch_cell({"code": "first"}, BOX, METRES, path, need)
    assert asked == ["first", "first"]


# ----- a cell covered in part ------------------------------------------

def _build(tmp_path, stamp, codes, need=None, land=None, monkeypatch=None):
    """One band build's walk and completion of one cell, from its stamp."""
    need = _strip() if need is None else need
    sources = [_source(tmp_path, code, 111) for code in codes]
    negatives = {stem: o for stem, o in stamp.get("cells", {}).items()
                 if o == INSETS.NO_COVERAGE}
    cell = {"column": 0, "row": 0, "needed_area": need, "tier": "near"}
    cell["sources"] = sources
    stem = _walk(sources, negatives, need)
    cell.update(next(s for s in sources if s["stem"] == stem))
    tile = types.SimpleNamespace(lat=0, lon=0, _shore_sea_wkt=land and
                                 need.difference(land).wkt)
    asked_fills = dict(stamp.get("fills_asked", {}))
    LEVEL._fill_band_cells(tile, [cell], negatives, asked_fills)
    stamp.update(cells=negatives, fills_asked=asked_fills)
    return cell


def test_a_partial_first_source_is_completed(tmp_path, asked):
    from osgeo import gdal
    from shapely import unary_union

    asked.answers = {"first": (0, 20), "second": (10, 60), "third": (0, 100),
                     "fourth": (0, 100)}
    stamp = {}
    codes = ("first", "second", "third", "fourth")
    cell = _build(tmp_path, stamp, codes)
    assert [fill["code"] for fill in cell["fills"]] == ["second", "third"]
    # each was asked for the hole alone (rounded out to whole blocks)
    second = CELL._held_area(cell["fills"][0]["path"])
    assert second.bounds[0] == pytest.approx(0.02, abs=0.002)
    third = CELL._held_area(cell["fills"][1]["path"])
    assert third.bounds[0] == pytest.approx(0.06, abs=0.002)
    assert unary_union(list(cell["parts"].values())).area == \
        pytest.approx(0.01)
    # what is baked of each is the hole it was asked for
    for (fill, first) in zip(cell["fills"], (20, 60), strict=True):
        valid = gdal.Open(fill["cut"]).ReadAsArray()[50] != NODATA
        assert not valid[:first - 2].any() and valid[first + 2:60].all()
    assert asked == ["first", "second", "third"]
    # the second build: same fills, nobody asked, nothing rewritten
    def written(one):
        return [os.stat(f[key]).st_mtime_ns for f in one["fills"]
                for key in ("path", "cut")]

    stamps = written(cell)
    again = _build(tmp_path, stamp, codes)
    assert asked == ["first", "second", "third"]
    assert [f["stem"] for f in again["fills"]] == [
        f["stem"] for f in cell["fills"]]
    assert stamps == written(again)


def test_a_whole_cell_is_left_alone(tmp_path, asked):
    asked.answers = {"first": (0, 100), "second": (0, 100)}
    cell = _build(tmp_path, {}, ("first", "second"))
    assert "fills" not in cell and "parts" not in cell
    assert asked == ["first"]


def test_a_lidars_speckle_is_no_hole(tmp_path, asked):
    """Half the samples void, no block without data (#2326's own case)."""
    _raster(_path(tmp_path, "first", 111),
            *((column, column + 1) for column in range(0, 100, 2)))
    asked.answers = {"second": (0, 100)}
    cell = _build(tmp_path, {}, ("first", "second"))
    assert "fills" not in cell and asked == []


def test_the_seas_margin_is_not_missing(tmp_path, asked):
    asked.answers = {"first": (0, 50), "second": (0, 100)}
    cell = _build(tmp_path, {}, ("first", "second"), land=_strip(0, 50))
    assert "fills" not in cell


def test_an_empty_hole_is_asked_about_once(tmp_path, asked):
    """No data in the hole is kept apart from the cell's own negatives."""
    asked.answers = {"first": (0, 20)}
    stamp = {}
    for _build_number in range(2):
        cell = _build(tmp_path, stamp, ("first", "second"))
    assert cell["fills"] == [] and asked == ["first", "second"]
    assert set(stamp["cells"]) == {cell["stem"]}


def test_a_fill_that_failed_is_asked_again(tmp_path, asked):
    asked.answers = {"first": (0, 20), "second": RuntimeError("down")}
    stamp = {}
    assert _build(tmp_path, stamp, ("first", "second"))["fills"] == []
    asked.answers["second"] = (0, 100)
    assert _build(tmp_path, stamp, ("first", "second"))["fills"]


def test_a_stand_in_fills_nothing(tmp_path, asked):
    asked.answers = {"first": (0, 20), "stand": (0, 100)}
    cell = _build(tmp_path, {}, ("first", "stand"))
    assert cell["fills"] == [] and asked == ["first"]


def test_a_recorded_negative_fills_nothing(tmp_path, asked):
    asked.answers = {"first": (0, 20), "second": (0, 100)}
    stamp = {"cells": {_source(tmp_path, "second", 1)["stem"]:
                       INSETS.NO_COVERAGE}}
    assert _build(tmp_path, stamp, ("first", "second"))["fills"] == []
    assert asked == ["first"]


# ----- the readers of a filled cell -------------------------------------

def test_the_shore_reads_the_uppermost_source_and_its_voids(tmp_path):
    (under, top, whole) = [str(tmp_path / name) for name in (
        "cell_00_00_second_r_2m.tif", "cell_00_00_first_r_2m.tif",
        "cell_00_01_first_r_2m.tif")]
    assert SHORE._members_by_cell([under, top, whole]) == {
        top: [under], whole: []}
    assert SHORE._members_by_cell([whole]) == {whole: []}


def test_a_ring_is_trimmed_by_the_part_a_cell_answers(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    stem = "cell_00_00_first_r_2m"
    LEVEL._write_coastline_band_stamp(
        FNAMES.coastline_band_index(0, 0),
        {"cells": {stem: "ok", "cell_01_00_first_r_2m": "ok"},
         "parts": {stem: _strip(0, 20).wkt}})
    tile = types.SimpleNamespace(lat=0, lon=0, _band_shore_strip=None)
    trim = LEVEL._coastline_band_finer_footprint(tile, 10.0)
    assert trim.area == pytest.approx(0.002 + 0.01, rel=1e-6)
    assert not trim.contains(_strip(30, 40))


def test_one_hole_is_one_question():
    assert FILL.question(_strip(0, 20)) == FILL.question(_strip(0, 20))
    assert FILL.question(_strip(0, 20)) != FILL.question(_strip(0, 30))
