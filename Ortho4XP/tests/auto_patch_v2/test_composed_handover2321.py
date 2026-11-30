"""#2321: a tile the build composed is read by its run-ahead worker, not
composed again, at the same first read; a float32 raster answers the bits
of its float64 copy; a layer is baked only over the columns it can cover."""
from __future__ import annotations

import numpy as np
from pyproj import Transformer

from auto_patch_v2.airport import dem_shared
from auto_patch_v2.airport.dem_production import ProductionDem, _BakedTile


class _Frame:
    crs = "EPSG:32604"
    origin = (22.02, -159.78)

    def entry(self):
        return lambda lon, lat: (lon, lat)


def _dem(tiles):
    dem = ProductionDem.__new__(ProductionDem)
    dem.frame, dem.icao = _Frame(), "ZZZZ"
    dem.provenance, dem._tiles = {"a": "1"}, dict(tiles)
    dem._inv = Transformer.from_crs(dem.frame.crs, "EPSG:4326", always_xy=True)
    dem._compose = lambda lat, lon: (_ for _ in ()).throw(AssertionError("composed"))
    return dem


def _alt():
    return np.random.default_rng(1).normal(5.0, 3.0, (7, 9)).astype(np.float32)


def test_a_composed_tile_is_handed_not_composed(tmp_path):
    own = _BakedTile(22, -160, _alt(), 0, 1, 0, 1)
    other = _BakedTile(21, -160, _alt(), 0, 1, 0, 1, flat_site_decisions={"ZZZZ": {"v": 1}})
    build = _dem({(22, -160): own})
    known = dem_shared.composed_keys(build)
    build._tiles[(21, -160)] = other
    build.provenance["tile:x"] = "composed"
    rows = dem_shared.hand_over(build, str(tmp_path), "o4_stage1_hand_tile_", known)
    worker = _dem({(22, -160): own})
    dem_shared.take_over(worker, rows)
    assert worker.water_tile_keys() == ((22, -160),)      # not before its first read
    got = worker.tile(21, -160)
    assert np.array_equal(got.alt, other.alt) and got.flat_site_decisions == {"ZZZZ": {"v": 1}}
    assert worker.provenance["tile:x"] == "composed"
    assert worker.water_tile_keys() == ((21, -160), (22, -160))


def test_a_float32_raster_answers_the_float64_bits():
    alt = _alt()
    a, b = (_BakedTile(22, -160, x, 0, 1, 0, 1) for x in (alt, alt.astype(np.float64)))
    assert a.alt.dtype == np.float32
    la, lo = np.random.default_rng(2).random((2, 400))
    la, lo = la + 22, lo - 160
    assert a.sample(la, lo).tobytes() == b.sample(la, lo).tobytes()
    assert [a.sample_one(*p) for p in zip(la, lo, strict=True)] == \
        [b.sample_one(*p) for p in zip(la, lo, strict=True)]


def test_a_layers_columns_are_its_boxes_in_the_strip():
    import O4_Elevation_Level as level
    x = np.linspace(0.0, 1.0, 101)
    boxes = [(0.2, 0.5, 0.3, 0.6), (0.7, 0.0, 0.8, 0.1)]
    got = level._boxes_column_mask(boxes, x, 0.52, 0.55, 0.001, 0.001)
    assert got[20:31].all() and not got[:20].any() and not got[31:].any()
