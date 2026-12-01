"""#2363 R1w: a finer layer's samples over a river the sea fills are not
ground (:mod:`elevation_access.tidal_water`)."""
import types

import numpy
from elevation_access import tidal_water as TIDAL
from shapely.geometry import MultiPolygon, box

import O4_Airport_Elevation_Insets as INSETS

ND = -32768.0
SEA = MultiPolygon([box(0.0, 0.0, 1.0, 0.2)])
RIVER = box(0.4, 0.2, 0.6, 0.6)                # meets the sea
POND = box(0.1, 0.5, 0.3, 0.7)                 # does not


def _dem(base):
    n = 101
    alt = numpy.full((n, n), base, dtype=numpy.float32)
    return types.SimpleNamespace(alt_dem=alt, nodata=ND, x0=0.0, y0=0.0, x1=1.0, y1=1.0,
                                 nxdem=n, nydem=n)


def _at(dem, x, y):
    return float(dem.alt_dem[round((1.0 - y) * 100), round(x * 100)])


def test_a_raised_river_takes_the_base_and_its_bank_stays():
    dem = _dem(0.0)
    TIDAL.plan(dem, SEA, MultiPolygon([RIVER, POND]))
    dem.alt_dem[:] = 4.1
    assert TIDAL.apply(dem) > 0
    assert _at(dem, 0.5, 0.4) == 0.0
    assert numpy.isclose(_at(dem, 0.7, 0.4), 4.1)       # the bank
    assert numpy.isclose(_at(dem, 0.2, 0.6), 4.1)       # a pond meets no sea


def test_the_base_value_is_capped(monkeypatch):
    monkeypatch.setattr(TIDAL, "BLOCK_M", 5000.0)       # some postings of this coarse grid
    dem = _dem(0.0)
    dem.alt_dem[60, 50] = 2.0                           # base noise inside the river
    dem.alt_dem[61, 50] = -20.0                         # a base void's spike
    TIDAL.plan(dem, SEA, MultiPolygon([RIVER]))
    dem.alt_dem[:] = 4.1
    TIDAL.apply(dem)
    assert _at(dem, 0.5, 0.4) == TIDAL.TIDAL_CAP_M and _at(dem, 0.5, 0.39) == 0.0


def test_a_river_the_base_reads_above_the_sea_keeps_its_layers():
    dem = _dem(3.0)
    assert TIDAL.plan(dem, SEA, MultiPolygon([RIVER])) is None
    dem.alt_dem[:] = 8.0
    assert TIDAL.apply(dem) == 0 and _at(dem, 0.5, 0.4) == 8.0


def test_a_river_is_tidal_only_where_the_base_reads_the_sea():
    dem = _dem(0.0)
    dem.alt_dem[:60, :] = 20.0                          # upstream of y = 0.4
    TIDAL.plan(dem, SEA, MultiPolygon([RIVER]))
    dem.alt_dem[:60, :] = 24.0
    dem.alt_dem[60:, :] = 4.1
    TIDAL.apply(dem)
    assert _at(dem, 0.5, 0.5) == 24.0 and _at(dem, 0.5, 0.3) == 0.0


def test_an_airport_s_own_ground_stays():
    dem = _dem(0.0)
    TIDAL.plan(dem, SEA, MultiPolygon([RIVER]), [box(0.45, 0.35, 0.65, 0.45)])
    dem.alt_dem[:] = 4.1
    TIDAL.apply(dem)
    assert numpy.isclose(_at(dem, 0.5, 0.4), 4.1) and _at(dem, 0.5, 0.3) == 0.0


def test_the_bank_s_own_cells_keep_their_corners():
    dem = _dem(0.0)
    (rows, columns, _base) = TIDAL.plan(dem, SEA, MultiPolygon([RIVER]))
    assert columns.min() > 40 and columns.max() < 60 and rows.min() > 40


def test_no_finer_layer_and_sea_level_samples_are_untouched():
    dem = _dem(0.0)
    dem.alt_dem[60, 50] = 2.0
    TIDAL.plan(dem, SEA, MultiPolygon([RIVER]))
    before = dem.alt_dem.copy()
    assert TIDAL.apply(dem) == 0
    numpy.testing.assert_array_equal(dem.alt_dem, before)
    dem.alt_dem[:] = 0.4
    assert TIDAL.apply(dem) == 0


def test_an_island_in_the_river_stays():
    dem = _dem(0.0)
    TIDAL.plan(dem, SEA, MultiPolygon([RIVER.difference(box(0.47, 0.37, 0.53, 0.43))]))
    dem.alt_dem[:] = 4.1
    TIDAL.apply(dem)
    assert numpy.isclose(_at(dem, 0.5, 0.4), 4.1) and _at(dem, 0.5, 0.3) == 0.0


def test_no_water_layer_is_no_plan():
    dem = _dem(0.0)
    assert TIDAL.plan(dem, None, None) is None and TIDAL.apply(dem) == 0


def test_the_tile_glue_reads_the_cached_water_and_says_one_line(monkeypatch):
    import O4_Vector_Map as VMAP
    lines = []
    monkeypatch.setattr(VMAP, "cached_tile_water", lambda t: (SEA, MultiPolygon([RIVER])))
    monkeypatch.setattr(INSETS.UI, "vprint", lambda *a: lines.append(a[1]))
    tile = types.SimpleNamespace(dem=_dem(0.0))
    INSETS.plan_tidal_water(tile, {"XXXX": {"boundary": box(0.0, 0.0, 0.1, 0.1)}, "YYYY": {}})
    INSETS.cap_tidal_water(tile)
    assert lines == []
    tile.dem.alt_dem[:] = 4.1
    INSETS.cap_tidal_water(tile)
    assert len(lines) == 1 and "#2363" in lines[0]
    INSETS.plan_tidal_water(types.SimpleNamespace(dem=None))
