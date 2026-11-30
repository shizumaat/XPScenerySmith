"""Unit tests for the airport elevation inset feature (Phase A).

No network is used anywhere: the Transactional National Map (TNM) discovery
responses are replaced by dummy strategies, and every raster is a synthetic
in-memory / temporary GeoTIFF built with ``osgeo.gdal``.  Tests that need
GDAL are skipped cleanly when the ``osgeo`` bindings are unavailable.

Covered:
  * ``.elv`` provider-definition parsing (valid, invalid, role field).
  * inset-provider selection excludes ``role=base`` definitions.
  * access-strategy registry dispatch -- a second dummy strategy plugs in
    with zero orchestration change.
  * ``index.json`` negative-result caching (no re-query without refresh).
  * composite-source assembly determinism between the step-1 and step-2
    code paths.
  * the ``.alt`` raster bake with a feathered blend band (the G2 proof).
"""

import json
import math
import os
import types

import numpy
from inset_relief import with_relief  # noqa: E402
import pytest

import O4_File_Names as FNAMES
import O4_Airport_Elevation_Insets as INSETS
from tests.inset_code import inset_code_source, patch_inset_code
from elevation_access import base as ea_base
from elevation_access import capabilities as ea_capabilities
from elevation_access import definitions as ea_definitions
from elevation_access import discovery as ea_discovery
from elevation_access import failures as ea_failures
from elevation_access import registry as ea_registry
from elevation_access import stac_assets as ea_stac_assets
from elevation_access.strategies import degree_named_cog as ea_degree_named_cog
from elevation_access.strategies import os_grid_bucket as ea_os_grid_bucket
from elevation_access.strategies import stac as ea_stac
from elevation_access.strategies import static_stac as ea_static_stac
from elevation_access.strategies import wcs as ea_wcs
from elevation_access import warp as ea_warp

try:
    from osgeo import gdal, osr

    HAS_GDAL = True
except Exception:
    HAS_GDAL = False

requires_gdal = pytest.mark.skipif(
    not HAS_GDAL, reason="osgeo (GDAL python bindings) not available"
)


# =====================================================================
# Helpers
# =====================================================================
def _write_elv(directory, code, lines):
    path = os.path.join(directory, code + ".elv")
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


def _write_constant_geotiff(
    path, west, south, east, north, value, columns=40, rows=40
):
    """Write a constant-value EPSG:4326 float32 GeoTIFF with nodata set."""
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(path, columns, rows, 1, gdal.GDT_Float32)
    pixel_width = (east - west) / columns
    pixel_height = (south - north) / rows  # negative
    dataset.SetGeoTransform((west, pixel_width, 0, north, 0, pixel_height))
    spatial_reference = osr.SpatialReference()
    spatial_reference.ImportFromEPSG(4326)
    dataset.SetProjection(spatial_reference.ExportToWkt())
    band = dataset.GetRasterBand(1)
    band.SetNoDataValue(-32768.0)
    band.WriteArray(with_relief(
        numpy.full((rows, columns), value, dtype=numpy.float32), -32768.0))
    band.FlushCache()
    dataset = None
    return path


# =====================================================================
# .elv parsing
# =====================================================================
def test_parse_valid_and_invalid_elv(tmp_path):
    providers_directory = tmp_path / "Elevation"
    providers_directory.mkdir()
    _write_elv(
        str(providers_directory),
        "GOOD",
        [
            "# a valid definition",
            "access_strategy=tnm_cog",
            "role=airport_inset",
            "native_resolution_m=1",
            "coverage_bbox=-180.0,15.0,-64.0,72.0  # continental US",
            "priority=100",
            "enabled=True",
            "attribution=Some Agency",
        ],
    )
    # Missing the mandatory access_strategy key -> skipped, not fatal.
    _write_elv(
        str(providers_directory),
        "BROKEN",
        ["role=airport_inset", "priority=5"],
    )
    # A .txt file must be ignored by the extension filter.
    (providers_directory / "NOTES.txt").write_text("access_strategy=tnm_cog\n", encoding="utf-8", newline="")

    parsed = INSETS.initialize_elevation_providers_dict(
        str(providers_directory)
    )

    assert "GOOD" in parsed
    assert "BROKEN" not in parsed
    good = parsed["GOOD"]
    assert good["access_strategy"] == "tnm_cog"
    assert good["role"] == "airport_inset"
    assert good["priority"] == 100.0
    assert good["enabled"] is True
    assert good["native_resolution_m"] == 1.0
    # inline comment stripped, parsed to a 4-tuple
    assert good["coverage_bbox"] == (-180.0, 15.0, -64.0, 72.0)
    # unknown-but-present keys are preserved verbatim
    assert good["attribution"] == "Some Agency"


def test_role_defaults_to_airport_inset_when_absent(tmp_path):
    providers_directory = tmp_path / "Elevation"
    providers_directory.mkdir()
    _write_elv(
        str(providers_directory),
        "NOROLE",
        ["access_strategy=tnm_cog", "enabled=True"],
    )
    parsed = INSETS.initialize_elevation_providers_dict(
        str(providers_directory)
    )
    assert parsed["NOROLE"]["role"] == ea_definitions.ROLE_AIRPORT_INSET


def test_base_role_excluded_from_inset_selection(tmp_path):
    """A role=base definition parses but is never an inset provider."""
    providers_directory = tmp_path / "Elevation"
    providers_directory.mkdir()
    _write_elv(
        str(providers_directory),
        "INSET",
        ["access_strategy=tnm_cog", "role=airport_inset", "priority=100"],
    )
    _write_elv(
        str(providers_directory),
        "BASEONLY",
        ["access_strategy=viewfinder_zip", "role=base", "priority=999"],
    )
    parsed = INSETS.initialize_elevation_providers_dict(
        str(providers_directory)
    )
    # Both parse into the registry...
    assert set(parsed) == {"INSET", "BASEONLY"}
    # ...but auto inset selection returns only the airport_inset one,
    # despite BASEONLY's higher priority, and with no warning.
    selected = INSETS.select_provider_definitions("auto")
    assert [definition["code"] for definition in selected] == ["INSET"]
    # Explicitly naming the base provider on the inset path drops it silently.
    assert INSETS.select_provider_definitions("BASEONLY") == []


# =====================================================================
# Strategy registry dispatch
# =====================================================================
def test_second_strategy_plugs_in_without_orchestration_change(tmp_path):
    """A dummy strategy registers and is dispatched by fetch_inset.

    Orchestration (ensure_airport_insets / fetch_inset) is untouched -- it
    only looks the strategy up in the registry -- proving new strategies
    are additive.
    """
    calls = {"discover": 0, "fetch": 0}

    @ea_registry.register_access_strategy("dummy_test_strategy")
    class _DummyStrategy:
        def discover(self, definition, bounding_box_wgs84):
            calls["discover"] += 1
            return [{"note": "always covers"}]

        def fetch(
            self,
            definition,
            bounding_box_wgs84,
            target_resolution_m,
            destination_path,
        ):
            calls["fetch"] += 1
            os.makedirs(os.path.dirname(destination_path), exist_ok=True)
            with open(destination_path, "wb") as handle:
                handle.write(b"synthetic-raster")
            return {"provider": definition["code"], "strategy": "dummy"}

    try:
        definition = {
            "code": "DUMMY",
            "access_strategy": "dummy_test_strategy",
            "role": ea_definitions.ROLE_AIRPORT_INSET,
            "enabled": True,
            "priority": 1.0,
        }
        destination = str(tmp_path / "dummy.tif")
        provenance = INSETS.fetch_inset(
            definition, (-1.0, -1.0, 1.0, 1.0), 3.0, destination
        )
        # The strategy's own keys pass through untouched; the seam adds
        # the boxes (the raster here is not a GeoTIFF, so only the ask).
        assert provenance == {
            "provider": "DUMMY", "strategy": "dummy",
            "requested_bounding_box_wgs84": [-1.0, -1.0, 1.0, 1.0],
        }
        assert calls["fetch"] == 1
        assert os.path.isfile(destination)
        # discover is also dispatched through the registry
        assert INSETS.discover_inset(definition, (-1.0, -1.0, 1.0, 1.0)) == [
            {"note": "always covers"}
        ]
        assert calls["discover"] == 1
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("dummy_test_strategy", None)


# =====================================================================
# index.json negative-result caching
# =====================================================================
@requires_gdal
def test_negative_result_is_cached_and_not_requeried(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    discover_calls = {"count": 0}

    @ea_registry.register_access_strategy("no_coverage_strategy")
    class _NoCoverageStrategy:
        def discover(self, definition, bounding_box_wgs84):
            discover_calls["count"] += 1
            return None

        def fetch(self, definition, bbox, resolution_m, destination_path):
            discover_calls["count"] += 1
            return None

    try:
        definition = {
            "code": "NOCOV",
            "access_strategy": "no_coverage_strategy",
            "role": ea_definitions.ROLE_AIRPORT_INSET,
            "enabled": True,
            "priority": 1.0,
        }
        boxes = {"KJFK": (-73.82, 40.62, -73.75, 40.68)}

        first = INSETS.ensure_airport_insets(
            36, -87, boxes, [definition], 3.0
        )
        assert first["KJFK"]["NOCOV"] == INSETS.NO_COVERAGE
        assert "checked" in first["KJFK"]
        calls_after_first = discover_calls["count"]
        assert calls_after_first >= 1

        # A second run without refresh must NOT re-query the strategy.
        INSETS.ensure_airport_insets(36, -87, boxes, [definition], 3.0)
        assert discover_calls["count"] == calls_after_first

        # ...but refresh=True does re-query.
        INSETS.ensure_airport_insets(
            36, -87, boxes, [definition], 3.0, refresh=True
        )
        assert discover_calls["count"] > calls_after_first

        # index.json is on disk at the tile's inset directory.
        assert os.path.isfile(FNAMES.airport_inset_index(36, -87))
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("no_coverage_strategy", None)


# =====================================================================
# Margin-aware cache invalidation (bounding-box staleness)
# =====================================================================
_SMALL_BOX = (-135.06, 60.69, -135.04, 60.72)
_LARGE_BOX = (-135.10, 60.65, -135.00, 60.76)


def _register_box_recording_strategy(name, calls, fail_when=None):
    """Register a dummy strategy whose fetches record the requested box.

    ``calls`` collects one ``(west, south, east, north)`` tuple per fetch.
    ``fail_when(bounding_box)`` returning True makes that fetch report no
    coverage (after possibly leaving a partial file behind, like a broken
    ``gdal.Warp`` would).
    """

    @ea_registry.register_access_strategy(name)
    class _BoxRecordingStrategy:
        def discover(self, definition, bounding_box_wgs84):
            if fail_when is not None and fail_when(bounding_box_wgs84):
                return None
            return [{"note": "covers"}]

        def fetch(
            self,
            definition,
            bounding_box_wgs84,
            target_resolution_m,
            destination_path,
        ):
            calls.append(tuple(bounding_box_wgs84))
            os.makedirs(os.path.dirname(destination_path), exist_ok=True)
            if fail_when is not None and fail_when(bounding_box_wgs84):
                with open(destination_path, "wb") as handle:
                    handle.write(b"partial-garbage")
                return None
            with open(destination_path, "wb") as handle:
                handle.write(repr(tuple(bounding_box_wgs84)).encode())
            return {
                "provider": definition["code"],
                "bounding_box_wgs84": list(bounding_box_wgs84),
            }

    return _BoxRecordingStrategy


def _box_definition(code, strategy_name):
    return {
        "code": code,
        "access_strategy": strategy_name,
        "role": ea_definitions.ROLE_AIRPORT_INSET,
        "enabled": True,
        "priority": 1.0,
    }


@requires_gdal
def test_margin_growth_refetches_cached_inset(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_calls = []
    _register_box_recording_strategy("box_growth_strategy", fetch_calls)
    try:
        definition = _box_definition("BOXGROW", "box_growth_strategy")
        destination = FNAMES.airport_inset_dem(60, -136, "CYXY", "BOXGROW")

        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX]

        # Same box again: the cache holds, nothing is refetched.
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX]

        # A larger box (margin grew) outreaches the recorded fetch:
        # the inset is refetched and the raster now covers the large box.
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _LARGE_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX, _LARGE_BOX]
        with open(destination, "rb") as handle:
            assert handle.read() == repr(_LARGE_BOX).encode()
        assert not os.path.isfile(destination + ".refetch")

        # The enlarged cache is fresh in its turn.
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _LARGE_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX, _LARGE_BOX]
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("box_growth_strategy", None)


@requires_gdal
def test_margin_shrink_reuses_superset_inset(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_calls = []
    _register_box_recording_strategy("box_shrink_strategy", fetch_calls)
    try:
        definition = _box_definition("BOXSHRINK", "box_shrink_strategy")
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _LARGE_BOX}, [definition], 3.0
        )
        # A smaller request is inside the cached raster: no refetch.
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_LARGE_BOX]
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("box_shrink_strategy", None)


@requires_gdal
def test_failed_refetch_keeps_previous_inset(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_calls = []
    _register_box_recording_strategy(
        "box_fail_large_strategy",
        fetch_calls,
        fail_when=lambda box: tuple(box) == _LARGE_BOX,
    )
    try:
        definition = _box_definition("BOXFAIL", "box_fail_large_strategy")
        destination = FNAMES.airport_inset_dem(60, -136, "CYXY", "BOXFAIL")

        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        index = INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _LARGE_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX, _LARGE_BOX]
        # The enlargement failed: the smaller raster survives untouched,
        # stays recorded as usable, and no scratch file is left behind.
        with open(destination, "rb") as handle:
            assert handle.read() == repr(_SMALL_BOX).encode()
        assert index["CYXY"]["BOXFAIL"] == "ok"
        assert not os.path.isfile(destination + ".refetch")

        # The surviving cache is still smaller than requested, so the next
        # run tries the enlargement again (self-healing after outages).
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _LARGE_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX, _LARGE_BOX, _LARGE_BOX]
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("box_fail_large_strategy", None)


@requires_gdal
def test_margin_growth_rechecks_negative_results(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_calls = []
    _register_box_recording_strategy(
        "box_small_no_coverage_strategy",
        fetch_calls,
        fail_when=lambda box: tuple(box) == _SMALL_BOX,
    )
    try:
        definition = _box_definition(
            "BOXNEG", "box_small_no_coverage_strategy"
        )
        first = INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert first["CYXY"]["BOXNEG"] == INSETS.NO_COVERAGE
        assert first["CYXY"]["bounding_box"] == list(_SMALL_BOX)

        # Same box: the negative result caches, no re-query.
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX]

        # A larger box outgrows the box the negative was evaluated
        # against, so the provider is re-checked and now delivers.
        second = INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _LARGE_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX, _LARGE_BOX]
        assert second["CYXY"]["BOXNEG"] == "ok"
    finally:
        ea_registry.ACCESS_STRATEGIES.pop(
            "box_small_no_coverage_strategy", None
        )


def test_legacy_caches_without_recorded_box_are_reused(
    tmp_path, monkeypatch
):
    """Pre-margin-aware caches carry no box anywhere: never refetched.

    A cached GeoTIFF without a provenance sidecar and an index record
    without ``"bounding_box"`` predate this bookkeeping; both are
    grandfathered as covering whatever is requested (only ``refresh``
    renews them), and the record heals by gaining the current box.
    """
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_calls = []
    _register_box_recording_strategy("box_legacy_strategy", fetch_calls)
    try:
        definition = _box_definition("BOXLEGACY", "box_legacy_strategy")
        destination = FNAMES.airport_inset_dem(
            60, -136, "CYXY", "BOXLEGACY"
        )
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        with open(destination, "wb") as handle:
            handle.write(b"legacy-raster")
        # CYYY's negative carries THIS engine's stamp: the box
        # grandfathering is what this twin measures, and an UNSTAMPED
        # capability-free negative is re-asked once per version by law
        # (owner RULINGS 2026-09-15aq (4)), which would fetch here.
        INSETS._write_index(
            60, -136, {"CYXY": {"BOXLEGACY": "ok"}, "CYYY": {
                "BOXLEGACY": INSETS.NO_COVERAGE,
                "capabilities": {"BOXLEGACY": {
                    "engine": INSETS.engine_version(),
                    "capabilities": [],
                    "negative_law": INSETS.NEGATIVE_LAW}}}}
        )

        index = INSETS.ensure_airport_insets(
            60,
            -136,
            {"CYXY": _LARGE_BOX, "CYYY": _LARGE_BOX},
            [definition],
            3.0,
        )
        assert fetch_calls == []
        with open(destination, "rb") as handle:
            assert handle.read() == b"legacy-raster"
        assert index["CYXY"]["bounding_box"] == list(_LARGE_BOX)
        assert index["CYYY"]["BOXLEGACY"] == INSETS.NO_COVERAGE
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("box_legacy_strategy", None)


def test_the_index_is_not_rewritten_when_its_content_is_unchanged(
    tmp_path, monkeypatch
):
    """``ensure_airport_insets`` writes the index at the end of EVERY pass,
    warm or cold.  A settled warm pass produces identical content, and
    rewriting it is still a write into the shared data repo — which a
    build may not make (owner ruling e9daef5: a cache regeneration is an
    explicit, locked, hash-stamped event, never a build side effect).
    Measured 2026-08-08: two mesh-only tile runs rewrote five of these
    manifests with unchanged content.
    """
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    INSETS._write_index(60, -136, {"CYXY": {"BOXLEGACY": "ok"}})
    path = FNAMES.airport_inset_index(60, -136)
    os.utime(path, ns=(10**9, 10**9))   # 1 s: representable on NTFS (100 ns ticks, #92)

    # Identical content: nothing is touched, not even the mtime.
    INSETS._write_index(60, -136, {"CYXY": {"BOXLEGACY": "ok"}})
    assert os.stat(path).st_mtime_ns == 10**9

    # Changed content IS a corpus change, and still lands.
    INSETS._write_index(
        60, -136, {"CYXY": {"BOXLEGACY": INSETS.NO_COVERAGE}}
    )
    assert os.stat(path).st_mtime_ns != 1
    assert INSETS._read_index(60, -136) == {
        "CYXY": {"BOXLEGACY": INSETS.NO_COVERAGE}
    }


# =====================================================================
# Composite-source assembly determinism (step 1 == step 2)
# =====================================================================
class _FakeTile:
    def __init__(self, lat, lon, custom_dem=""):
        self.lat = lat
        self.lon = lon
        self.dem = None
        self.custom_dem = custom_dem
        self.airport_elevation_insets = True
        self.airport_elevation_providers = "auto"
        self.airport_elevation_level = "auto"
        self.airport_elevation_inset_margin_m = 1000.0
        self.airport_elevation_inset_feather_m = 60.0
        self.working_grid_arc_seconds = "auto"


def test_composite_assembly_is_deterministic_across_steps(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    # Reload the shipped USGS3DEP definition for a real provider code.
    INSETS.initialize_elevation_providers_dict()

    # Two cached inset files on disk (as if a prior fetch had run).
    # Nonempty: a zero-byte cache is the poison class the listing now
    # excludes (a hard-killed fetch's relic), never a valid cache.
    inset_directory = FNAMES.airport_inset_directory(36, -87)
    os.makedirs(inset_directory, exist_ok=True)
    for icao in ("KBNA", "KJWN"):
        with open(
            FNAMES.airport_inset_dem(36, -87, icao, "USGS3DEP"), "wb"
        ) as handle:
            handle.write(b"synthetic-raster")

    tile = _FakeTile(36, -87, custom_dem="")

    # The step-1 hook and the step-2 hook call the SAME helper on the SAME
    # disk state -> byte-identical composite string.
    step_one = INSETS.assemble_inset_composite_source(tile, tile.custom_dem)
    step_two = INSETS.assemble_inset_composite_source(tile, tile.custom_dem)
    assert step_one == step_two

    tokens = step_one.split(";")
    # base is the first token (so step 2's split[0] yields the base dims)...
    assert tokens[0] == ""
    # ...and both cached insets are appended, deterministically sorted.
    assert tokens[1:] == sorted(tokens[1:])
    assert len(tokens) == 3
    assert all(token.endswith("_usgs3dep.tif") for token in tokens[1:])


def test_composite_puts_the_highest_priority_inset_last(tmp_path, monkeypatch):
    """The composite's LAST token wins at query time, so the gap-fill
    Copernicus inset (priority 1) must come BEFORE the 2 m ArcticDEM
    strips (priority 50) although its file name sorts after them — BGGH
    1.0.476 drew its runway on Copernicus with ARCTICDEM2M on disk; the
    bake (`bake_candidate_inset_paths`) baked them in the same order."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    inset_directory = FNAMES.airport_inset_directory(64, -52)
    os.makedirs(inset_directory, exist_ok=True)
    for code in ("ARCTICDEM2M", "COPERNICUSGLO30"):
        with open(FNAMES.airport_inset_dem(64, -52, "BGGH", code), "wb") as handle:
            handle.write(b"synthetic-raster")
    tile = _FakeTile(64, -52, custom_dem="")
    tokens = INSETS.assemble_inset_composite_source(tile, "").split(";")
    assert [os.path.basename(t) for t in tokens[1:]] == [
        "BGGH_copernicusglo30.tif", "BGGH_arcticdem2m.tif"]
    # the bake reads the SAME listing: a later bake overwrites an earlier one
    assert INSETS.bake_candidate_inset_paths(tile) == tokens[1:]


def test_composite_assembly_is_noop_when_gate_off(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    tile = _FakeTile(36, -87, custom_dem="SRTM;/some/local.tif")
    tile.airport_elevation_insets = False
    # Gate off -> the source is returned untouched (byte-identical build).
    assert (
        INSETS.assemble_inset_composite_source(tile, tile.custom_dem)
        == "SRTM;/some/local.tif"
    )


# =====================================================================
# The .alt raster bake with feathering (G2 proof)
# =====================================================================
@requires_gdal
def test_alt_bake_applies_inset_with_feather(tmp_path, monkeypatch):
    import O4_DEM_Utils as DEM

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()

    tile_latitude, tile_longitude = 0, 0

    # Flat 0 m base raster covering the whole tile-relative unit square.
    base_path = str(tmp_path / "base.tif")
    _write_constant_geotiff(
        base_path, 0.0, 0.0, 1.0, 1.0, 0.0, columns=301, rows=301
    )
    base_dem = DEM.DEM(
        tile_latitude, tile_longitude, base_path, fill_nodata=False
    )

    # Flat 100 m inset over an inner window, placed in the tile cache dir.
    inset_directory = FNAMES.airport_inset_directory(
        tile_latitude, tile_longitude
    )
    os.makedirs(inset_directory, exist_ok=True)
    inset_path = FNAMES.airport_inset_dem(
        tile_latitude, tile_longitude, "TEST", "USGS3DEP"
    )
    _write_constant_geotiff(
        inset_path, 0.35, 0.35, 0.65, 0.65, 100.0, columns=120, rows=120
    )

    tile = _FakeTile(tile_latitude, tile_longitude)
    tile.dem = base_dem
    tile.airport_elevation_inset_feather_m = 2000.0

    INSETS.bake_airport_insets_into_alt_dem(tile)

    # Write the .alt exactly as the pipeline does, then read it back raw so
    # we prove the values reach the WRITTEN raster (the mesher's input).
    alt_path = str(tmp_path / "baked.alt")
    base_dem.write_to_file(alt_path)
    written = numpy.fromfile(alt_path, dtype=numpy.float32).reshape(
        (base_dem.nydem, base_dem.nxdem)
    )

    number_of_columns = base_dem.nxdem
    number_of_rows = base_dem.nydem

    def cell(longitude_fraction, latitude_fraction):
        column = int(
            round(
                (longitude_fraction - base_dem.x0)
                / (base_dem.x1 - base_dem.x0)
                * (number_of_columns - 1)
            )
        )
        row = int(
            round(
                (base_dem.y1 - latitude_fraction)
                / (base_dem.y1 - base_dem.y0)
                * (number_of_rows - 1)
            )
        )
        return written[row, column]

    # Interior of the inset -> full inset value.
    assert cell(0.50, 0.50) == pytest.approx(100.0, abs=0.5)
    # Well outside the inset -> untouched base.
    assert cell(0.10, 0.10) == pytest.approx(0.0, abs=0.03)
    assert cell(0.90, 0.90) == pytest.approx(0.0, abs=0.03)
    # A cell just inside the inset edge sits in the feather ramp:
    # strictly between base and inset value.
    ramp_value = cell(0.355, 0.50)
    assert 0.0 < ramp_value < 100.0

    # The whole raster stays within [base, inset] -- no overshoot / cliff.
    assert written.min() >= -0.001
    assert written.max() <= 100.03


def _bake_tile_with_insets(tmp_path, monkeypatch, insets):
    """Bake constant-value insets over a flat 0 m base; return the tile.

    ``insets`` is a list of ``(icao, provider_code, west, south, east,
    north, value_m)`` tuples written into the tile's inset cache
    directory before the bake.
    """
    import O4_DEM_Utils as DEM

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()

    base_path = str(tmp_path / "base.tif")
    _write_constant_geotiff(
        base_path, 0.0, 0.0, 1.0, 1.0, 0.0, columns=301, rows=301
    )
    tile = _FakeTile(0, 0)
    tile.dem = DEM.DEM(0, 0, base_path, fill_nodata=False)
    tile.airport_elevation_inset_feather_m = 2000.0

    inset_directory = FNAMES.airport_inset_directory(0, 0)
    os.makedirs(inset_directory, exist_ok=True)
    for (icao, provider_code, west, south, east, north, value) in insets:
        _write_constant_geotiff(
            FNAMES.airport_inset_dem(0, 0, icao, provider_code),
            west, south, east, north, value, columns=60, rows=60,
        )
    INSETS.bake_airport_insets_into_alt_dem(tile)
    return tile


@requires_gdal
def test_canopy_scale_offset_bakes_without_warning(
    tmp_path, monkeypatch, capsys
):
    # A ~5 m offset is the normal surface-vs-bare-earth gap (the coarse
    # base reads canopy): it must bake silently.  Two insets from one
    # provider stay below the systematic minimum of three.
    _bake_tile_with_insets(
        tmp_path,
        monkeypatch,
        [
            ("AAAA", "USGS3DEP", 0.10, 0.10, 0.25, 0.25, -5.0),
            ("BBBB", "USGS3DEP", 0.60, 0.60, 0.75, 0.75, -5.0),
        ],
    )
    assert "WARNING" not in capsys.readouterr().out


@requires_gdal
def test_datum_scale_offset_warns_per_inset(tmp_path, monkeypatch, capsys):
    _bake_tile_with_insets(
        tmp_path,
        monkeypatch,
        [("AAAA", "USGS3DEP", 0.10, 0.10, 0.25, 0.25, 25.0)],
    )
    output = capsys.readouterr().out
    assert "check vertical datum" in output


@requires_gdal
def test_systematic_provider_offset_warns_once(tmp_path, monkeypatch, capsys):
    # Three insets from ONE provider, all ~5 m below the base: each is
    # under the per-inset threshold, but the agreement in sign across
    # airports is the datum-bug signature and warns once for the provider.
    _bake_tile_with_insets(
        tmp_path,
        monkeypatch,
        [
            ("AAAA", "USGS3DEP", 0.10, 0.10, 0.22, 0.22, -5.0),
            ("BBBB", "USGS3DEP", 0.40, 0.40, 0.52, 0.52, -5.0),
            ("CCCC", "USGS3DEP", 0.70, 0.70, 0.82, 0.82, -5.0),
        ],
    )
    output = capsys.readouterr().out
    assert output.count("provider-wide vertical-datum problem") == 1
    assert "usgs3dep" in output
    # ...while the per-inset datum warning stays quiet at this magnitude.
    assert "check vertical datum" not in output


@requires_gdal
def test_alt_bake_is_noop_without_cached_insets(tmp_path, monkeypatch):
    import O4_DEM_Utils as DEM

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()

    base_path = str(tmp_path / "base.tif")
    _write_constant_geotiff(
        base_path, 0.0, 0.0, 1.0, 1.0, 42.0, columns=50, rows=50
    )
    base_dem = DEM.DEM(0, 0, base_path, fill_nodata=False)
    before = base_dem.alt_dem.copy()

    tile = _FakeTile(0, 0)
    tile.dem = base_dem
    # No inset files cached -> bake must leave the raster untouched.
    INSETS.bake_airport_insets_into_alt_dem(tile)
    assert numpy.array_equal(base_dem.alt_dem, before)


# =====================================================================
# Automatic per-airport smoothing radius (spec section 3.4)
# =====================================================================
def test_smoothing_radius_rule_arithmetic():
    rule = INSETS.smoothing_radius_pixels_for_source
    working = 30.9
    # 30 m-class source (or the capped base path) -> unchanged.
    assert rule(8, 30.9, working) == 8
    assert rule(8, 30.0, working) == 8
    # 10 m source -> 3 pixels of 8.
    assert rule(8, 10.0, working) == 3
    # 3 m inset -> 1 pixel.
    assert rule(8, 3.0, working) == 1
    # 1 m inset -> 0 pixels (no blur -- the case measured to be harmful).
    assert rule(8, 1.0, working) == 0
    # Never exceeds today's radius, whatever the source claims.
    assert rule(8, 300.0, working) == 8
    # Degenerate inputs stay sane.
    assert rule(0, 3.0, working) == 0
    assert rule(8, 3.0, 0.0) == 8


class _RadiusTile(_FakeTile):
    def __init__(self, lat, lon):
        super().__init__(lat, lon)
        self.apt_smoothing_pix = 8
        self.apt_smoothing_auto = True


def test_override_precedence_beats_auto(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    tile = _RadiusTile(0, 0)
    # The explicit per-airport override wins over the automatic rule...
    (radius, source_pixel, coverage) = INSETS.resolve_airport_smoothing_radius(
        tile, {"smoothing_pix": 13}, 30.9, None
    )
    assert (radius, source_pixel, coverage) == (13, None, None)
    # ...including an override of zero (explicitly no smoothing).
    assert INSETS.resolve_airport_smoothing_radius(
        tile, {"smoothing_pix": 0}, 30.9, None
    ) == (0, None, None)


def test_auto_gate_off_gives_legacy_radius(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    tile = _RadiusTile(0, 0)
    tile.apt_smoothing_auto = False
    assert INSETS.resolve_airport_smoothing_radius(
        tile, {}, 30.9, None
    ) == (8, None, None)
    # Insets gated off -> also the legacy radius, even with auto on.
    tile.apt_smoothing_auto = True
    tile.airport_elevation_insets = False
    assert INSETS.resolve_airport_smoothing_radius(
        tile, {}, 30.9, None
    ) == (8, None, None)


@requires_gdal
def test_coverage_threshold_behaviour(tmp_path, monkeypatch):
    from shapely import geometry as shapely_geometry

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    tile = _RadiusTile(0, 0)
    working_pixel_m = 30.9

    # A 3 m-pixel inset covering [0.40, 0.60]^2 (tile-relative degrees).
    inset_directory = FNAMES.airport_inset_directory(0, 0)
    os.makedirs(inset_directory, exist_ok=True)
    inset_path = FNAMES.airport_inset_dem(0, 0, "COVR", "USGS3DEP")
    three_metres_in_degrees = 3.0 / 111120.0
    columns = int(round(0.2 / three_metres_in_degrees))
    _write_constant_geotiff(
        inset_path, 0.40, 0.40, 0.60, 0.60, 100.0,
        columns=columns, rows=columns,
    )

    # Mask fully inside the inset -> coverage 100 % -> 3 m rule -> 1 pixel.
    inner_mask = shapely_geometry.box(0.45, 0.45, 0.55, 0.55)
    (radius, source_pixel, coverage) = INSETS.resolve_airport_smoothing_radius(
        tile, {}, working_pixel_m, inner_mask
    )
    assert coverage == pytest.approx(1.0, abs=0.01)
    assert source_pixel == pytest.approx(3.0, abs=0.2)
    assert radius == 1

    # Mask half inside (50 % < the 80 % threshold) -> base path -> 8.
    straddling_mask = shapely_geometry.box(0.50, 0.45, 0.70, 0.55)
    (radius, source_pixel, coverage) = INSETS.resolve_airport_smoothing_radius(
        tile, {}, working_pixel_m, straddling_mask
    )
    assert coverage == pytest.approx(0.5, abs=0.02)
    assert source_pixel == pytest.approx(working_pixel_m)
    assert radius == 8

    # Mask 90 % inside (>= threshold) -> the inset rule applies.
    mostly_inside_mask = shapely_geometry.box(0.42, 0.45, 0.62, 0.55)
    (radius, source_pixel, coverage) = INSETS.resolve_airport_smoothing_radius(
        tile, {}, working_pixel_m, mostly_inside_mask
    )
    assert coverage == pytest.approx(0.9, abs=0.02)
    assert radius == 1


# =====================================================================
# Coarse data is never dressed up as fine (2026-07-24 OTHH report)
# =====================================================================
# Copernicus GLO-30 is the only elevation source in Qatar, yet OTHH was
# smoothed at radius 2 -- 31 m of blur over 30 m data, leaving the pixel
# staircase bare -- because (a) neighbouring OTBD's inset had been warped
# onto a 3 m grid by an airport_elevation_level pin, and (b) the radius
# rule took the finest pixel of any raster whose EXTENT clipped OTHH's
# mask.  Both halves are fixed, and each is pinned separately below.
def _degrees_for_metres(metres):
    return metres / 111120.0


def _write_inset_posted_at(path, west, south, east, north, resolution_m):
    """A constant GeoTIFF posted at ``resolution_m`` in BOTH directions.

    The radius rule reads the NORTH-SOUTH pixel size, so rows must follow
    the latitude span and columns the longitude span; a square pixel count
    over a non-square box posts the two axes at different resolutions.
    The boxes here are deliberately small (~200 m) so a 1 m posting stays
    a few hundred pixels rather than a multi-gigabyte array.
    """
    degrees = _degrees_for_metres(resolution_m)
    return _write_constant_geotiff(
        path, west, south, east, north, 10.0,
        columns=max(1, int(round((east - west) / degrees))),
        rows=max(1, int(round((north - south) / degrees))),
    )


def test_inset_target_resolution_never_finer_than_native():
    resolve = INSETS._inset_target_resolution_m
    coarse = {"code": "GLO30", "native_resolution_m": 30}
    # A pin FINER than native is raised to native: no interpolation.
    assert resolve(coarse, 3.0) == 30.0
    assert resolve(coarse, 0.5) == 30.0
    # A pin COARSER than native is a real trade and is honoured.
    assert resolve(coarse, 50.0) == 50.0
    # Auto still means best-available for the provider.
    assert resolve(coarse, None) == 30.0
    assert resolve({"code": "LIDAR", "native_resolution_m": 1}, None) == 1.0
    # A provider that declares nothing cannot be clamped; the pin stands.
    assert resolve({"code": "UNKNOWN"}, 2.0) == 2.0


@requires_gdal
def test_ensure_airport_insets_clamps_a_finer_pin_to_native(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    recorded = []

    def _record_fetch(
        definition, bounding_box, target_resolution_m, destination,
        footprint_prefetch=None,
        resolution_ladder=False,
    ):
        recorded.append(target_resolution_m)
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        with open(destination, "wb") as handle:
            handle.write(b"synthetic-raster")
        return {"provider": definition["code"]}

    monkeypatch.setattr(INSETS, "fetch_inset", _record_fetch)
    definition = {
        "code": "COARSEONLY",
        "access_strategy": "tnm_cog",
        "role": ea_definitions.ROLE_AIRPORT_INSET,
        "enabled": True,
        "priority": 1.0,
        "native_resolution_m": 30,
    }
    # airport_elevation_level=3 over a 30 m source must fetch at 30 m.
    INSETS.ensure_airport_insets(
        25, 51, {"OTHH": (51.58, 25.25, 51.63, 25.30)}, [definition], 3.0
    )
    assert recorded == [30.0]


@requires_gdal
def test_honest_inset_resolution_prefers_native_over_posting(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    INSETS.initialize_elevation_providers_dict()
    inset_directory = FNAMES.airport_inset_directory(25, 51)
    os.makedirs(inset_directory, exist_ok=True)

    # A 30 m source stored on a 3 m grid reads as 30 m, from the sidecar...
    upsampled = FNAMES.airport_inset_dem(25, 51, "OTBD", "COPERNICUSGLO30")
    span = 0.02
    columns = int(round(span / _degrees_for_metres(3.0)))
    _write_constant_geotiff(
        upsampled, 51.55, 25.22, 51.55 + span, 25.22 + span, 10.0,
        columns=columns, rows=columns,
    )
    with open(os.path.splitext(upsampled)[0] + ".json", "w", encoding="utf-8", newline="") as handle:
        json.dump({"native_resolution_m": 30.0, "resolution_m": 3.0}, handle)
    assert INSETS._honest_inset_resolution_m(upsampled) == 30.0

    # ...and, for a sidecar-less relic, from the provider the name records.
    os.remove(os.path.splitext(upsampled)[0] + ".json")
    assert INSETS._honest_inset_resolution_m(upsampled) == 30.0

    # A warp to a COARSER posting is real coarsening: the posting wins.
    coarsened = FNAMES.airport_inset_dem(25, 51, "KBNA", "USGS3DEP")
    columns = int(round(span / _degrees_for_metres(5.0)))
    _write_constant_geotiff(
        coarsened, 51.55, 25.22, 51.55 + span, 25.22 + span, 10.0,
        columns=columns, rows=columns,
    )
    assert INSETS._honest_inset_resolution_m(coarsened) == pytest.approx(
        5.0, abs=0.1
    )


def _sidecar_only_inset(directory, code, sidecar):
    """A GDAL-free inset stand-in: only the sidecar exists, the stored
    pixel is handed to the reader directly."""
    os.makedirs(str(directory), exist_ok=True)
    inset_path = os.path.join(str(directory), f"KXXX_{code}.tif")
    with open(os.path.splitext(inset_path)[0] + ".json", "w", encoding="utf-8",
              newline="\n") as handle:
        json.dump(sidecar, handle)
    return inset_path


def test_honest_inset_resolution_reads_resolution_m_for_a_nondeclaring_provider(
    tmp_path, monkeypatch
):
    """RULINGS 2026-09-16e (the 16a chip): a sidecar stating only
    ``resolution_m`` -- the fetchers' key -- from a provider whose
    definition declares no native resolution must NOT fall through to the
    stored pixel: it is the second step of the §45 (18) precedence."""
    monkeypatch.setattr(INSETS, "elevation_providers_dict", {"NODECL": {}})
    inset = _sidecar_only_inset(tmp_path, "NODECL", {"resolution_m": 2.0})
    # Stored finer than fetched: the fetched figure is the honest one.
    assert INSETS._honest_inset_resolution_m(inset, stored_pixel_m=0.5) == 2.0
    # Stored coarser: real coarsening, the posting still wins.
    assert INSETS._honest_inset_resolution_m(inset, stored_pixel_m=5.0) == 5.0


def test_honest_inset_resolution_native_key_outranks_resolution_m(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(INSETS, "elevation_providers_dict", {"NODECL": {}})
    inset = _sidecar_only_inset(
        tmp_path, "NODECL", {"native_resolution_m": 30.0, "resolution_m": 3.0}
    )
    assert INSETS._honest_inset_resolution_m(inset, stored_pixel_m=3.0) == 30.0


def test_honest_inset_resolution_sidecar_outranks_the_definition(
    tmp_path, monkeypatch
):
    """The sidecar answers before the name-derived definition; the
    definition is the fallback for a sidecar that states neither key."""
    monkeypatch.setattr(
        INSETS, "elevation_providers_dict",
        {"DECL": {"native_resolution_m": 30.0}},
    )
    stated = _sidecar_only_inset(tmp_path / "a", "DECL", {"resolution_m": 10.0})
    assert INSETS._honest_inset_resolution_m(stated, stored_pixel_m=1.0) == 10.0
    silent = _sidecar_only_inset(
        tmp_path / "b", "DECL",
        {"native_resolution_m": None, "resolution_m": None},
    )
    assert INSETS._honest_inset_resolution_m(silent, stored_pixel_m=1.0) == 30.0


def test_honest_inset_resolution_hand_dropped_stays_at_face_value(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(INSETS, "elevation_providers_dict", {})
    inset = _sidecar_only_inset(tmp_path, "UNKNOWN", {"resolution_m": "junk"})
    assert INSETS._honest_inset_resolution_m(inset, stored_pixel_m=0.5) == 0.5
    assert INSETS._honest_inset_resolution_m(
        os.path.join(str(tmp_path), "KXXX_NOSIDECAR.tif"), stored_pixel_m=0.5
    ) == 0.5


@requires_gdal
def test_upsampled_inset_does_not_shrink_the_radius(tmp_path, monkeypatch):
    """A 30 m source on a 3 m grid must still smooth like 30 m data."""
    from shapely import geometry as shapely_geometry

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    tile = _RadiusTile(0, 0)
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)
    # Covers the mask completely, but is interpolated 30 m radar.
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30"),
        0.0040, 0.0040, 0.0060, 0.0060, 3.0,
    )
    mask = shapely_geometry.box(0.0045, 0.0045, 0.0055, 0.0055)
    (radius, source_pixel, coverage) = INSETS.resolve_airport_smoothing_radius(
        tile, {}, 30.9, mask
    )
    assert coverage == pytest.approx(1.0, abs=0.01)
    # 30 m honest resolution -> the full legacy radius, not the 1 pixel a
    # naive read of the 3 m posting produced.
    assert source_pixel == pytest.approx(30.0, abs=0.5)
    assert radius == 8


@requires_gdal
def test_neighbouring_fine_inset_does_not_set_this_airports_radius(
    tmp_path, monkeypatch
):
    """Each airport gets the finest resolution that BLANKETS its own mask."""
    from shapely import geometry as shapely_geometry

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    tile = _RadiusTile(0, 0)
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)

    # This airport's own source is 30 m and covers all of its mask.  The
    # latitude span is an exact multiple of 30 m so the stored posting
    # lands on 30 m rather than a rounded-up 31.8 m.
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30"),
        0.0040, 0.0035, 0.0060, 0.0062, 30.0,
    )
    # A neighbour has genuine 1 m lidar whose extent clips 30 % of the
    # mask (the 2 km inset margin makes such overlaps routine).
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "OTBD", "USGS3DEP"),
        0.0038, 0.0040, 0.0048, 0.0060, 1.0,
    )
    mask = shapely_geometry.box(0.0045, 0.0045, 0.0055, 0.0055)

    (radius, source_pixel, coverage) = INSETS.resolve_airport_smoothing_radius(
        tile, {}, 30.9, mask
    )
    assert coverage == pytest.approx(1.0, abs=0.01)
    # 1 m covers only 30 % of this mask, so 30 m -- what actually
    # blankets it -- governs the radius.
    assert source_pixel == pytest.approx(30.0, abs=0.5)
    assert radius == 8

    # The neighbour, whose mask the 1 m lidar DOES blanket, still gets it.
    neighbour_mask = shapely_geometry.box(0.0040, 0.0045, 0.0047, 0.0055)
    (radius, source_pixel, coverage) = INSETS.resolve_airport_smoothing_radius(
        tile, {}, 30.9, neighbour_mask
    )
    assert source_pixel == pytest.approx(1.0, abs=0.1)
    assert radius == 0


@requires_gdal
def test_mixed_coverage_resolves_to_the_finest_blanket(tmp_path, monkeypatch):
    """Candidates are cumulative: finest that blankets, not finest present."""
    from shapely import geometry as shapely_geometry

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    tile = _RadiusTile(0, 0)
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)
    # 1 m over the mask's west 56 %, 3 m over its east 56 %: neither
    # reaches the 80 % threshold alone, but "3 m or finer" blankets it.
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "APTA", "USGS3DEP"),
        0.0040, 0.0040, 0.0051, 0.0060, 1.0,
    )
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "APTB", "ENGLAND1M"),
        0.0049, 0.0040, 0.0060, 0.0060, 3.0,
    )
    mask = shapely_geometry.box(0.0042, 0.0045, 0.0058, 0.0055)
    (radius, source_pixel, coverage) = INSETS.resolve_airport_smoothing_radius(
        tile, {}, 30.9, mask
    )
    assert coverage == pytest.approx(1.0, abs=0.01)
    # Not 1 m (56 % of the mask) and not 30 m: 3 m is the finest blanket.
    assert source_pixel == pytest.approx(3.0, abs=0.1)
    assert radius == 1


@requires_gdal
def test_oversampled_cache_is_regenerated_at_native_posting(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    definition = {
        "code": "COARSEONLY",
        "access_strategy": "tnm_cog",
        "role": ea_definitions.ROLE_AIRPORT_INSET,
        "enabled": True,
        "priority": 1.0,
        "native_resolution_m": 30,
    }
    inset_directory = FNAMES.airport_inset_directory(25, 51)
    os.makedirs(inset_directory, exist_ok=True)
    destination = FNAMES.airport_inset_dem(25, 51, "OTBD", "COARSEONLY")
    span = 0.05
    columns = int(round(span / _degrees_for_metres(3.0)))
    _write_constant_geotiff(
        destination, 51.55, 25.22, 51.55 + span, 25.22 + span, 10.0,
        columns=columns, rows=columns,
    )
    # A 3 m posting from a 30 m source is over-sampled...
    assert INSETS._cached_inset_oversamples(destination, definition) is True
    # ...while native posting (and an undeclared provider) is left alone.
    native_posted = FNAMES.airport_inset_dem(25, 51, "OTHH", "COARSEONLY")
    columns = int(round(span / _degrees_for_metres(29.95)))
    _write_constant_geotiff(
        native_posted, 51.55, 25.22, 51.55 + span, 25.22 + span, 10.0,
        columns=columns, rows=columns,
    )
    assert INSETS._cached_inset_oversamples(native_posted, definition) is False
    undeclared = {"code": "X"}
    assert INSETS._cached_inset_oversamples(destination, undeclared) is False

    # ...and the fetch pass refetches the over-sampled one at native.
    recorded = []

    def _record_fetch(
        definition, bounding_box, target_resolution_m, destination,
        footprint_prefetch=None,
        resolution_ladder=False,
    ):
        recorded.append(target_resolution_m)
        with open(destination, "wb") as handle:
            handle.write(b"synthetic-raster")
        return {"provider": definition["code"]}

    monkeypatch.setattr(INSETS, "fetch_inset", _record_fetch)
    INSETS.ensure_airport_insets(
        25, 51, {"OTBD": (51.55, 25.22, 51.60, 25.27)}, [definition], None
    )
    assert recorded == [30.0]


# =====================================================================
# Regression: empty base token in a composite resolves the default base
# (caught by the KBNA acceptance run: custom_dem="" plus inset
# augmentation produced ";inset1;..." whose empty first token fell
# through to read_elevation_from_file("") and an ALL-ZERO base raster).
# =====================================================================
@requires_gdal
def test_composite_with_empty_base_token_resolves_default_base(
    tmp_path, monkeypatch
):
    import O4_DEM_Utils as DEM

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    # The default base resolves to a synthetic 42 m raster.
    base_path = str(tmp_path / "base.tif")
    _write_constant_geotiff(
        base_path, 0.0, 0.0, 1.0, 1.0, 42.0, columns=60, rows=60
    )
    monkeypatch.setattr(
        DEM,
        "resolve_default_base_source",
        lambda lat, lon, elevation_level="auto": base_path,
    )
    # One cached inset at 100 m.
    inset_path = str(tmp_path / "inset.tif")
    _write_constant_geotiff(
        inset_path, 0.4, 0.4, 0.6, 0.6, 100.0, columns=40, rows=40
    )

    # The composite the step hooks assemble when custom_dem is "".
    dem = DEM.DEM(0, 0, ";" + inset_path, fill_nodata=False)
    # The BASE grid must be the resolved default, not zeros.
    assert dem.alt_dem.max() == pytest.approx(42.0, abs=0.03)
    assert dem.alt_dem.min() == pytest.approx(42.0)
    # And the composite query path overlays the inset.
    assert dem.alt((0.5, 0.5)) == pytest.approx(100.0, abs=0.5)
    assert dem.alt((0.1, 0.1)) == pytest.approx(42.0, abs=0.5)


# =====================================================================
# Airport elevation detail level ("auto" best-available + numeric pins)
# =====================================================================
@pytest.mark.parametrize(
    "value,expected",
    [
        ("auto", None),
        ("AUTO", None),
        ("", None),
        (None, None),
        ("0.5", 0.5),
        ("1", 1.0),
        ("30", 30.0),
        (5, 5.0),
    ],
)
def test_parse_airport_elevation_level(value, expected):
    assert INSETS.parse_airport_elevation_level(value) == expected


@pytest.mark.parametrize("value", ["garbage", "-1", "0"])
def test_parse_airport_elevation_level_warns_on_bad_value(value, capsys):
    # An unrecognised or non-positive value degrades to auto WITH a warning.
    assert INSETS.parse_airport_elevation_level(value) is None
    assert "WARNING" in capsys.readouterr().out


@pytest.mark.parametrize(
    "definition,expected",
    [
        ({"native_resolution_m": 0.4}, 0.5),     # floored at 0.5 m
        ({"native_resolution_m": 1}, 1.0),
        ({"code": "X"}, 1.0),                    # undeclared -> meter class
        ({"resolution_arc_seconds": 1}, 30.0),   # ~30 m per arc-second
    ],
)
def test_auto_inset_target_resolution_m(definition, expected):
    assert INSETS._auto_inset_target_resolution_m(definition) == expected


@requires_gdal
def test_ensure_airport_insets_auto_target_uses_native_resolution(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    recorded = []

    def _record_fetch(
        definition,
        bounding_box,
        target_resolution_m,
        destination,
        footprint_prefetch=None,
        resolution_ladder=False,
    ):
        recorded.append((definition["code"], target_resolution_m))
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        with open(destination, "wb") as handle:
            handle.write(b"synthetic-raster")
        return {"provider": definition["code"]}

    monkeypatch.setattr(INSETS, "fetch_inset", _record_fetch)
    definition = {
        "code": "AUTOTGT",
        "access_strategy": "tnm_cog",
        "role": ea_definitions.ROLE_AIRPORT_INSET,
        "enabled": True,
        "priority": 1.0,
        "native_resolution_m": 0.4,
    }
    # target_resolution_m=None ("auto"): each provider warps at its own
    # best-available native target, floored at 0.5 m.
    INSETS.ensure_airport_insets(
        36, -87, {"KJFK": (-73.82, 40.62, -73.75, 40.68)}, [definition], None
    )
    assert recorded == [("AUTOTGT", 0.5)]
    # An explicit numeric target pins the warp resolution instead.
    recorded.clear()
    INSETS.ensure_airport_insets(
        36, -87, {"KLGA": (-73.89, 40.75, -73.85, 40.79)}, [definition], 5.0
    )
    assert recorded == [("AUTOTGT", 5.0)]


def test_ensure_insets_for_tile_reads_airport_elevation_level(monkeypatch):
    patch_inset_code(monkeypatch, "has_gdal", True)
    monkeypatch.setattr(
        INSETS,
        "select_provider_definitions",
        lambda config, role=ea_definitions.ROLE_AIRPORT_INSET: [
            {"code": "DUMMY", "role": ea_definitions.ROLE_AIRPORT_INSET}
        ],
    )
    monkeypatch.setattr(
        INSETS,
        "_airport_bounding_boxes",
        lambda tile, dico_airports, only=None: {
            "KJFK": (-73.82, 40.62, -73.75, 40.68)
        },
    )
    recorded = []

    def _fake_ensure_airport_insets(lat, lon, boxes, defs, resolution_m,
                                    refresh=False, fetch_counter=None,
                                    fetch_failures=None,
                                    airport_countries=None,
                                    inset_downgrades=None):
        recorded.append(resolution_m)
        if fetch_counter is not None:
            fetch_counter[0] += 2

    monkeypatch.setattr(
        INSETS, "ensure_airport_insets", _fake_ensure_airport_insets
    )

    class _Tile:
        lat = 36
        lon = -87
        airport_elevation_insets = True
        airport_elevation_providers = "auto"
        airport_elevation_level = "auto"

    tile = _Tile()
    # "auto" -> None passes through (each provider warps at its own target).
    INSETS.ensure_insets_for_tile(tile, {"KJFK": {}})
    assert recorded == [None]
    # The fetch count lands on the tile for the build record
    # (features.insets_fetched -> tools/check_build_time.py qualifier).
    assert tile.insets_fetched_last_build == 2
    # A numeric level pins the warp target for every provider.
    recorded.clear()
    tile.airport_elevation_level = "5"
    INSETS.ensure_insets_for_tile(tile, {"KJFK": {}})
    assert recorded == [5.0]


def test_ensure_insets_for_tile_zeroes_fetch_count_when_gated_off():
    # A stale count from a previous build of the same tile object must
    # not leak into the next build record when the feature is disabled.
    class _Tile:
        lat = 36
        lon = -87
        airport_elevation_insets = False

    tile = _Tile()
    tile.insets_fetched_last_build = 7
    INSETS.ensure_insets_for_tile(tile, {})
    assert tile.insets_fetched_last_build == 0


# =====================================================================
# Phase C1: densified working grid over inset tiles
# =====================================================================
def test_parse_working_grid_arc_seconds():
    parse = INSETS.parse_working_grid_arc_seconds
    assert parse("auto") == "auto"
    assert parse("") == "auto"
    assert parse("garbage") == "auto"
    assert parse("1") == 1
    assert parse("1/2") == 2
    assert parse("0.5") == 2
    assert parse("1/3") == 3
    assert parse("3") == 3


def test_resample_grid_by_factor_preserves_nodes_and_shape():
    grid = numpy.array(
        [[0.0, 3.0, 6.0], [9.0, 12.0, 15.0], [18.0, 21.0, 24.0]],
        dtype=numpy.float32,
    )
    # factor 1 is an exact identity (byte-path safety).
    assert numpy.array_equal(INSETS.resample_grid_by_factor(grid, 1), grid)
    dense = INSETS.resample_grid_by_factor(grid, 2)
    assert dense.shape == (5, 5)  # (n-1)*factor + 1
    # Every original node survives at its densified position...
    assert dense[0, 0] == 0.0 and dense[0, 4] == 6.0
    assert dense[4, 0] == 18.0 and dense[4, 4] == 24.0
    assert dense[2, 2] == pytest.approx(12.0)  # original centre node
    # ...and interpolated points are the linear midpoints (no new relief).
    assert dense[0, 1] == pytest.approx(1.5)
    assert dense[1, 0] == pytest.approx(4.5)
    dense3 = INSETS.resample_grid_by_factor(grid, 3)
    assert dense3.shape == (7, 7)


def test_smoothing_radius_preserves_physical_footprint_when_densified():
    """The densified path keeps the physical blur footprint via the
    reference pixel: a base-covered airport gets factor x apt_smoothing_pix
    pixels at the finer grid (same metres), an inset airport is unchanged."""
    rule = INSETS.smoothing_radius_pixels_for_source
    reference = 30.9  # one 1 arc-second pixel
    # Non-densified: reference defaults to working -> byte-identical.
    assert rule(8, 30.9, 30.9) == 8
    assert rule(8, 300.0, 30.9) == 8  # cap via min(source, reference)
    # Densified 1/3 (working 10.3 m) base source: the resolver passes the
    # reference pixel as the source for a base-covered airport, so the
    # radius is 24 pixels == 8 * 30.9 m (same physical footprint).
    working_dense = 30.9 / 3
    assert rule(8, reference, working_dense, reference) == 24
    # An inset source stays a small physical footprint at either grid.
    assert rule(8, 3.0, 30.9, 30.9) == 1
    assert rule(8, 3.0, working_dense, reference) == 2


def _fake_inset_tile(lat, lon, tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    return _FakeTile(lat, lon)


class _GeometryDem:
    """Minimal stand-in for a loaded base DEM (geometry only)."""

    def __init__(self, alt_dem=None, combined=True):
        if combined:
            self.x0 = self.y0 = -0.01
            self.x1 = self.y1 = 1.01
            self.nxdem = self.nydem = 3673
        else:
            self.x0 = self.y0 = 0.0
            self.x1 = self.y1 = 1.0
            self.nxdem = self.nydem = 3601
        self.alt_dem = alt_dem


def test_working_grid_factor_is_one_without_insets(tmp_path, monkeypatch):
    """Byte-path posture: auto resolves to 1 arc-second with no insets."""
    tile = _fake_inset_tile(0, 0, tmp_path, monkeypatch)
    # No cached inset directory at all -> factor 1 (byte-identical path).
    assert INSETS.resolve_working_grid_factor(tile, _GeometryDem()) == 1
    # Gate off -> factor 1 even if a stray inset were present.
    tile.airport_elevation_insets = False
    assert INSETS.resolve_working_grid_factor(tile, _GeometryDem()) == 1


@requires_gdal
def test_working_grid_factor_auto_picks_coarsest_passing(tmp_path, monkeypatch):
    """A seeded probe over a modelled scarp: auto picks the coarsest grid
    whose ideal-bake error is within tolerance, and an explicit pin wins."""
    tile = _fake_inset_tile(36, -87, tmp_path, monkeypatch)
    inset_directory = FNAMES.airport_inset_directory(36, -87)
    os.makedirs(inset_directory, exist_ok=True)
    inset_path = FNAMES.airport_inset_dem(36, -87, "KBNA", "USGS3DEP")
    # A step scarp inside the KBNA seed-probe footprint: west half low,
    # east half high, so a coarse grid straddling it smears the probes.
    driver = gdal.GetDriverByName("GTiff")
    columns = rows = 400
    west, south, east, north = -86.72, 36.10, -86.62, 36.16
    dataset = driver.Create(inset_path, columns, rows, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform(
        (west, (east - west) / columns, 0, north, 0, (south - north) / rows)
    )
    spatial_reference = osr.SpatialReference()
    spatial_reference.ImportFromEPSG(4326)
    dataset.SetProjection(spatial_reference.ExportToWkt())
    band = dataset.GetRasterBand(1)
    band.SetNoDataValue(-32768.0)
    values = numpy.full((rows, columns), 150.0, dtype=numpy.float32)
    scarp_column = int((-86.676 - west) / (east - west) * columns)
    values[:, scarp_column:] = 167.0
    band.WriteArray(values)
    band.FlushCache()
    dataset = None

    factor = INSETS.resolve_working_grid_factor(tile, _GeometryDem())
    # A 1 m lidar inset is finer than the base grid, so factor 1 is never
    # even a candidate (see the base-class gate below) -> always densified.
    assert factor in (2, 3)
    # Explicit pins bypass the ideal check entirely.
    tile.working_grid_arc_seconds = "1"
    assert INSETS.resolve_working_grid_factor(tile, _GeometryDem()) == 1
    tile.working_grid_arc_seconds = "1/3"
    assert INSETS.resolve_working_grid_factor(tile, _GeometryDem()) == 3


@requires_gdal
def test_ideal_bake_error_decreases_with_finer_grid(tmp_path, monkeypatch):
    """The modelled error is monotone in the grid: finer never worse."""
    _fake_inset_tile(0, 0, tmp_path, monkeypatch)
    inset_path = str(tmp_path / "scarp.tif")
    driver = gdal.GetDriverByName("GTiff")
    columns = rows = 300
    _make = _write_constant_geotiff  # reuse extent conventions
    _make(inset_path, 0.30, 0.30, 0.70, 0.70, 150.0, columns=columns, rows=rows)
    dataset = gdal.Open(inset_path, gdal.GA_Update)
    array = dataset.GetRasterBand(1).ReadAsArray()
    array[:, columns // 2 :] = 170.0  # a 20 m scarp down the middle
    dataset.GetRasterBand(1).WriteArray(array)
    dataset.FlushCache()
    dataset = None
    probe_lat, probe_lon = 0.50, 0.5003  # a few metres east of the scarp
    probes = [(probe_lon, probe_lat, probe_lon, probe_lat)]
    geometry = (-0.01, 1.01, -0.01, 1.01, 3673, 3673)
    error1 = INSETS.ideal_bake_error_at_probes(inset_path, probes, 1, geometry)
    error2 = INSETS.ideal_bake_error_at_probes(inset_path, probes, 2, geometry)
    error3 = INSETS.ideal_bake_error_at_probes(inset_path, probes, 3, geometry)
    assert error1 >= error2 >= error3


# =====================================================================
# Nodata must never masquerade as elevation error (2026-07-24 KCLT)
# =====================================================================
# Insets routinely cover only part of their airport box -- a 3DEP fetch
# over one Charlotte-area strip came back 96.4% nodata, and four insets on
# that tile are 100% nodata.  The probe sampler blended the -32768
# sentinel with real metres, so the working-grid decision saw "elevation
# errors" of 21848 m at one factor and 0.010 m at the next.  Because the
# actionable filter only tests the FINEST factor, such a probe passed as
# actionable and then vetoed every coarser grid -- biasing tiles toward
# the maximum grid on the strength of a hole in the data.
def _write_geotiff_with_nodata_band(path, west, south, east, north,
                                    value, nodata_north_of):
    """A constant raster whose rows north of a latitude are nodata."""
    resolution_deg = 3.0 / 111120.0
    columns = max(2, int(round((east - west) / resolution_deg)))
    rows = max(2, int(round((north - south) / resolution_deg)))
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(path, columns, rows, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform(
        (west, (east - west) / columns, 0, north, 0, (south - north) / rows)
    )
    spatial_reference = osr.SpatialReference()
    spatial_reference.ImportFromEPSG(4326)
    dataset.SetProjection(spatial_reference.ExportToWkt())
    band = dataset.GetRasterBand(1)
    band.SetNoDataValue(-32768.0)
    array = numpy.full((rows, columns), value, dtype=numpy.float32)
    latitudes = north + (numpy.arange(rows) + 0.5) * (south - north) / rows
    array[latitudes > nodata_north_of, :] = -32768.0
    band.WriteArray(with_relief(array, -32768.0))
    band.FlushCache()
    dataset = None
    return path


@requires_gdal
def test_windowed_samples_return_nan_over_nodata(tmp_path):
    path = _write_geotiff_with_nodata_band(
        str(tmp_path / "holed.tif"), 0.500, 0.500, 0.502, 0.502,
        250.0, nodata_north_of=0.501,
    )
    dataset = gdal.Open(path)
    band = dataset.GetRasterBand(1)
    geotransform = dataset.GetGeoTransform()
    args = (band, geotransform, dataset.RasterYSize, dataset.RasterXSize,
            [0.5010, 0.5010], [0.5005, 0.5015])  # south=valid, north=nodata
    # Nodata-aware: the sentinel never blends into a returned elevation.
    aware = INSETS._windowed_bilinear_samples(*args, nodata=-32768.0)
    assert aware[0] == pytest.approx(250.0, abs=0.03)
    assert numpy.isnan(aware[1])
    # Omitted, the historic raw blend is unchanged (the bug, pinned so a
    # caller that has no nodata value still behaves as before).
    raw = INSETS._windowed_bilinear_samples(*args)
    assert raw[0] == pytest.approx(250.0, abs=0.03)
    assert raw[1] < -1000.0


@requires_gdal
def test_ideal_bake_error_ignores_nodata_contaminated_probes(tmp_path):
    path = _write_geotiff_with_nodata_band(
        str(tmp_path / "holed.tif"), 0.4990, 0.4990, 0.5030, 0.5030,
        250.0, nodata_north_of=0.501,
    )
    geometry = (0.0, 1.0, 0.0, 1.0, 3601, 3601)
    # A probe 5 m south of the hole: at 1 arc-second (30.9 m nodes) the
    # node above it lands IN the hole; at 1/2 arc-second it does not.
    probe = (0.50095, 0.50095, 0.50095, 0.50095)
    per_probe_1 = INSETS.ideal_bake_errors_per_probe(
        path, [probe], 1, geometry)
    per_probe_2 = INSETS.ideal_bake_errors_per_probe(
        path, [probe], 2, geometry)
    assert math.isnan(per_probe_1[0])       # not measurable, not 21848 m
    assert not math.isnan(per_probe_2[0])
    # The list stays aligned with `probes` so callers can zip them.
    assert len(INSETS.ideal_bake_errors_per_probe(
        path, [probe, probe], 1, geometry)) == 2
    # The worst-error helper skips what it cannot measure.
    assert INSETS.ideal_bake_error_at_probes(path, [probe], 1, geometry) == 0.0


# =====================================================================
# Densification is offered only where an inset is finer than the base
# =====================================================================
@requires_gdal
def test_working_grid_candidates_gate_factor_one_on_inset_resolution(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    INSETS.initialize_elevation_providers_dict()
    geometry = (0.0, 1.0, 0.0, 1.0, 3601, 3601)  # ~30.87 m base posting
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)
    shipped = tuple(INSETS.WORKING_GRID_CANDIDATE_FACTORS)

    # No insets -> the shipped set (the caller returns 1 before this).
    assert INSETS._working_grid_candidate_factors([], geometry) == shipped

    # A 30 m radar inset carries nothing the base grid could not hold, so
    # "keep 1 arc-second" joins the ballot.
    radar = FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30")
    _write_inset_posted_at(radar, 0.40, 0.40, 0.60, 0.60, 30.0)
    assert INSETS._working_grid_candidate_factors([radar], geometry) == \
        (1,) + shipped

    # Adding a 1 m lidar inset withdraws it again -- one finer inset on the
    # tile is enough, since the working grid is tile-wide.
    lidar = FNAMES.airport_inset_dem(0, 0, "KCLT", "USGS3DEP")
    _write_inset_posted_at(lidar, 0.40, 0.40, 0.45, 0.45, 1.0)
    assert INSETS._working_grid_candidate_factors([lidar], geometry) == shipped
    assert INSETS._working_grid_candidate_factors(
        [radar, lidar], geometry) == shipped

    # An unreadable inset cannot be vouched for as base-class.
    missing = FNAMES.airport_inset_dem(0, 0, "GONE", "COPERNICUSGLO30")
    assert INSETS._working_grid_candidate_factors(
        [radar, missing], geometry) == shipped


@requires_gdal
def test_working_grid_factor_declines_densification_for_flat_radar_inset(
    tmp_path, monkeypatch
):
    """A base-class inset with no relief to lose keeps 1 arc-second."""
    tile = _fake_inset_tile(0, 0, tmp_path, monkeypatch)
    INSETS.initialize_elevation_providers_dict()
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)
    # Flat 30 m radar: every candidate models zero error, so the coarsest
    # (now including 1) wins and the tile skips a 4x .alt for nothing.
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30"),
        0.40, 0.40, 0.60, 0.60, 30.0,
    )
    assert INSETS.resolve_working_grid_factor(tile, _GeometryDem()) == 1
    # An explicit pin still governs outright.
    tile.working_grid_arc_seconds = "1/3"
    assert INSETS.resolve_working_grid_factor(tile, _GeometryDem()) == 3


@requires_gdal
def test_densify_tile_dem_noop_and_active(tmp_path, monkeypatch):
    """densify_tile_dem_for_insets is a byte-identity no-op without insets
    and resamples to the dense grid (updating nxdem/nydem) with one."""
    import O4_DEM_Utils as DEM

    tile = _fake_inset_tile(0, 0, tmp_path, monkeypatch)
    base_path = str(tmp_path / "base.tif")
    _write_constant_geotiff(
        base_path, 0.0, 0.0, 1.0, 1.0, 10.0, columns=101, rows=101
    )
    # No inset -> factor 1, grid and array untouched (byte-path posture).
    tile.dem = DEM.DEM(0, 0, base_path, fill_nodata=False)
    original_columns = tile.dem.nxdem
    original_rows = tile.dem.nydem
    before = tile.dem.alt_dem.copy()
    assert INSETS.densify_tile_dem_for_insets(tile) == 1
    assert tile.dem.nxdem == original_columns
    assert tile.dem.nydem == original_rows
    assert numpy.array_equal(tile.dem.alt_dem, before)

    # With a cached inset the grid is densified to the pinned factor.
    inset_directory = FNAMES.airport_inset_directory(0, 0)
    os.makedirs(inset_directory, exist_ok=True)
    _write_constant_geotiff(
        FNAMES.airport_inset_dem(0, 0, "TEST", "USGS3DEP"),
        0.4, 0.4, 0.6, 0.6, 100.0, columns=60, rows=60,
    )
    tile.working_grid_arc_seconds = "1/2"
    tile.dem = DEM.DEM(0, 0, base_path, fill_nodata=False)
    factor = INSETS.densify_tile_dem_for_insets(tile)
    assert factor == 2
    assert tile.dem.nxdem == (original_columns - 1) * 2 + 1
    assert tile.dem.nydem == (original_rows - 1) * 2 + 1
    assert tile.dem.alt_dem.shape == (tile.dem.nydem, tile.dem.nxdem)
    # The upsampled base still reads its flat 10 m value at the corners.
    assert tile.dem.alt_dem[0, 0] == pytest.approx(10.0)


# =====================================================================
# Phase C2: second provider family (STAC), no network
# =====================================================================
# A fixture STAC ItemCollection like the Natural Resources Canada HRDEM
# datacube returns for a bbox search: two items, the first exposing both a
# bare-earth DTM and a surface DSM, the second only a generically-named
# GeoTIFF data asset.
_STAC_ITEMCOLLECTION_FIXTURE = {
    "type": "FeatureCollection",
    "features": [
        {
            "id": "hrdem-lidar-item-a",
            "properties": {"gsd": 1.0},
            "assets": {
                "dsm": {
                    "href": "https://example.ca/tile_a_dsm.tif",
                    "type": "image/tiff; application=geotiff; profile=cloud-optimized",
                    "roles": ["data", "dsm"],
                },
                "dtm": {
                    "href": "https://example.ca/tile_a_dtm.tif",
                    "type": "image/tiff; application=geotiff; profile=cloud-optimized",
                    "roles": ["data", "dtm"],
                },
            },
        },
        {
            "id": "hrdem-lidar-item-b",
            "properties": {"resolution": 2.0},
            "assets": {
                "data": {
                    "href": "s3://hrdem-bucket/tile_b.tif",
                    "type": "image/tiff; application=geotiff",
                    "roles": ["data"],
                }
            },
        },
    ],
}


def test_stac_search_payload_parsing():
    parse = ea_stac.StacCloudOptimizedGeoTiffStrategy._parse_search_payload
    items = parse(_STAC_ITEMCOLLECTION_FIXTURE)
    assert [item["id"] for item in items] == [
        "hrdem-lidar-item-a",
        "hrdem-lidar-item-b",
    ]
    # An empty / malformed response yields no items (no coverage).
    assert parse({"type": "FeatureCollection", "features": []}) is None
    assert parse({}) is None
    assert parse("not a dict") is None
    # A server that keys the list "items" instead of "features" still parses.
    assert (
        parse({"items": _STAC_ITEMCOLLECTION_FIXTURE["features"]})[0]["id"]
        == "hrdem-lidar-item-a"
    )


def test_stac_asset_selection_prefers_dtm():
    items = _STAC_ITEMCOLLECTION_FIXTURE["features"]
    selected = ea_stac_assets._select_stac_dtm_assets(items, ["dtm"])
    # Item A: the DTM wins over the DSM by explicit preference.
    assert selected[0][0] == "https://example.ca/tile_a_dtm.tif"
    assert selected[0][1] == 1.0  # gsd carried through
    # Item B: no dtm key -> falls back to the generic GeoTIFF data asset.
    assert selected[1][0] == "s3://hrdem-bucket/tile_b.tif"
    assert selected[1][1] == 2.0  # resolution property carried through
    # With no preference given, a DTM-roled/keyed asset is still chosen.
    fallback = ea_stac_assets._select_stac_dtm_assets(items, [])
    assert fallback[0][0] == "https://example.ca/tile_a_dtm.tif"


def test_stac_asset_href_to_vsicurl():
    convert = ea_stac_assets._stac_asset_href_to_vsicurl
    assert convert("https://x/y.tif") == "/vsicurl/https://x/y.tif"
    assert convert("http://x/y.tif") == "/vsicurl/http://x/y.tif"
    assert convert("s3://bucket/key.tif") == "/vsis3/bucket/key.tif"
    assert convert("/vsicurl/https://x/y.tif") == "/vsicurl/https://x/y.tif"


@requires_gdal
def test_stac_strategy_registered_and_dispatches(tmp_path, monkeypatch):
    """The REAL second strategy is in the registry and is dispatched by the
    orchestration's fetch_inset with zero orchestration change -- discovery
    and the warp core are stubbed so no network / GDAL is touched."""
    assert "stac" in ea_registry.ACCESS_STRATEGIES

    monkeypatch.setattr(
        ea_stac.StacCloudOptimizedGeoTiffStrategy,
        "discover",
        lambda self, definition, bbox: _STAC_ITEMCOLLECTION_FIXTURE[
            "features"
        ],
    )
    patch_inset_code(monkeypatch, "has_gdal", True)

    warp_calls = {}

    def _fake_warp(
        vsicurl_inputs, bbox, resolution_m, destination_path, **keyword_arguments
    ):
        warp_calls["inputs"] = list(vsicurl_inputs)
        with open(destination_path, "wb") as handle:
            handle.write(b"stub-geotiff")
        return True

    patch_inset_code(
        monkeypatch, "warp_vsicurl_sources_to_geotiff", _fake_warp
    )

    definition = {
        "code": "HRDEM",
        "access_strategy": "stac",
        "role": ea_definitions.ROLE_AIRPORT_INSET,
        "enabled": True,
        "priority": 90.0,
        "collections": "hrdem-lidar",
        "dtm_asset_keys": "dtm",
        "license": "Open Government Licence - Canada",
        "attribution": "Natural Resources Canada",
        "vertical_datum": "CGVD2013",
    }
    destination = str(tmp_path / "CYVR_hrdem.tif")
    provenance = INSETS.fetch_inset(
        definition, (-123.20, 49.18, -123.16, 49.21), 3.0, destination
    )
    assert provenance is not None
    assert provenance["provider"] == "HRDEM"
    assert provenance["access_strategy"] == "stac"
    assert provenance["attribution"] == "Natural Resources Canada"
    assert provenance["vertical_datum"] == "CGVD2013"
    assert provenance["native_resolution_m"] == 1.0  # finest selected asset
    assert os.path.isfile(destination)
    # The DTM (item A) and the fallback data asset (item B) were mosaicked,
    # the DTM's vsicurl and the s3 vsis3 path both present.
    assert "/vsicurl/https://example.ca/tile_a_dtm.tif" in warp_calls["inputs"]
    assert "/vsis3/hrdem-bucket/tile_b.tif" in warp_calls["inputs"]


def _stac_page(item_ids, next_link=None):
    """A minimal STAC ItemCollection page, optionally with a next link."""
    payload = {
        "type": "FeatureCollection",
        "features": [
            {"id": item_id, "assets": {}} for item_id in item_ids
        ],
    }
    if next_link is not None:
        payload["links"] = [next_link]
    return payload


def test_stac_discover_follows_post_token_pagination(monkeypatch):
    """A multi-page search (SWISSALTI3D's km-square items over a large
    airport box) accumulates EVERY page via the POST token convention
    data.geo.admin.ch uses -- one page used to be silently truncated to
    an inset with holes recorded as "ok"."""
    import types
    import requests

    pages = [
        _stac_page(
            ["swissalti-a", "swissalti-b"],
            {
                "rel": "next",
                "href": "https://stac.test/search",
                "method": "POST",
                "merge": True,
                "body": {"token": "page-2"},
            },
        ),
        # The boundary item "swissalti-b" repeats across the page break.
        _stac_page(["swissalti-b", "swissalti-c"]),
    ]
    posted_bodies = []

    def _fake_post(url, json=None, timeout=None):
        posted_bodies.append(json)
        payload = pages[len(posted_bodies) - 1]
        return types.SimpleNamespace(status_code=200, json=lambda: payload)

    monkeypatch.setattr(requests, "post", _fake_post)
    strategy = ea_registry.ACCESS_STRATEGIES["stac"]()
    definition = {
        "code": "SWISSALTI3D",
        "access_strategy": "stac",
        "discovery_url_template": "https://stac.test/search",
        "collections": "ch.swisstopo.swissalti3d",
    }
    items = strategy.discover(definition, (6.05, 46.20, 6.15, 46.26))
    # Both pages accumulated, the page-boundary duplicate dropped.
    assert [item["id"] for item in items] == [
        "swissalti-a",
        "swissalti-b",
        "swissalti-c",
    ]
    # The continuation merged the token over the ORIGINAL search body,
    # so bbox and collections survive servers that send only the token.
    assert posted_bodies[1]["token"] == "page-2"
    assert posted_bodies[1]["bbox"] == posted_bodies[0]["bbox"]
    assert posted_bodies[1]["collections"] == ["ch.swisstopo.swissalti3d"]


def test_stac_discover_follows_get_next_href(monkeypatch):
    """The other pagination convention: a plain rel=next GET href."""
    import types
    import requests

    first_page = _stac_page(
        ["item-1"],
        {"rel": "next", "href": "https://stac.test/search?cursor=xyz"},
    )
    second_page = _stac_page(["item-2"])
    get_urls = []

    monkeypatch.setattr(
        requests,
        "post",
        lambda url, json=None, timeout=None: types.SimpleNamespace(
            status_code=200, json=lambda: first_page
        ),
    )

    def _fake_get(url, timeout=None):
        get_urls.append(url)
        return types.SimpleNamespace(
            status_code=200, json=lambda: second_page
        )

    monkeypatch.setattr(requests, "get", _fake_get)
    strategy = ea_registry.ACCESS_STRATEGIES["stac"]()
    definition = {
        "code": "TESTSTAC",
        "access_strategy": "stac",
        "discovery_url_template": "https://stac.test/search",
    }
    items = strategy.discover(definition, (6.05, 46.20, 6.15, 46.26))
    assert [item["id"] for item in items] == ["item-1", "item-2"]
    assert get_urls == ["https://stac.test/search?cursor=xyz"]


def test_stac_discover_pagination_failure_raises_transient(monkeypatch):
    """A continuation page lost to throttling is a TRANSIENT failure:
    returning the partial first page would record an inset with holes as
    a durable "ok"."""
    import types
    import requests

    first_page = _stac_page(
        ["item-1"],
        {
            "rel": "next",
            "href": "https://stac.test/search",
            "method": "POST",
            "body": {"token": "page-2"},
        },
    )
    responses = [
        types.SimpleNamespace(status_code=200, json=lambda: first_page),
        types.SimpleNamespace(status_code=429, json=lambda: {}),
    ]

    monkeypatch.setattr(
        requests,
        "post",
        lambda url, json=None, timeout=None: responses.pop(0),
    )
    strategy = ea_registry.ACCESS_STRATEGIES["stac"]()
    definition = {
        "code": "TESTSTAC",
        "access_strategy": "stac",
        "discovery_url_template": "https://stac.test/search",
    }
    with pytest.raises(ea_base.TransientFetchError):
        strategy.discover(definition, (6.05, 46.20, 6.15, 46.26))


def test_stac_discover_pagination_is_capped(monkeypatch):
    """A server whose next links never terminate is bounded by the page
    cap (and the truncation is warned about, never silent)."""
    import types
    import requests

    post_count = {"count": 0}

    def _endless_post(url, json=None, timeout=None):
        post_count["count"] += 1
        payload = _stac_page(
            ["item-%d" % post_count["count"]],
            {
                "rel": "next",
                "href": "https://stac.test/search",
                "method": "POST",
                "body": {"token": "page-%d" % (post_count["count"] + 1)},
            },
        )
        return types.SimpleNamespace(status_code=200, json=lambda: payload)

    monkeypatch.setattr(requests, "post", _endless_post)
    strategy = ea_registry.ACCESS_STRATEGIES["stac"]()
    definition = {
        "code": "TESTSTAC",
        "access_strategy": "stac",
        "discovery_url_template": "https://stac.test/search",
    }
    items = strategy.discover(definition, (6.05, 46.20, 6.15, 46.26))
    cap = ea_stac.StacCloudOptimizedGeoTiffStrategy._SEARCH_MAX_PAGES
    assert post_count["count"] == cap
    assert len(items) == cap


def test_hrdem_definition_ships_and_is_selectable():
    """The shipped HRDEM.elv parses with role=airport_inset + stac strategy
    and is picked up by auto inset selection alongside USGS3DEP."""
    INSETS.initialize_elevation_providers_dict()
    assert "HRDEM" in INSETS.elevation_providers_dict
    hrdem = INSETS.elevation_providers_dict["HRDEM"]
    assert hrdem["access_strategy"] == "stac"
    assert hrdem["role"] == ea_definitions.ROLE_AIRPORT_INSET
    assert hrdem["collections"] == "hrdem-lidar"
    codes = [d["code"] for d in INSETS.select_provider_definitions("auto")]
    assert "HRDEM" in codes and "USGS3DEP" in codes
    # USGS3DEP (100) outranks HRDEM (90) in the auto ordering.
    assert codes.index("USGS3DEP") < codes.index("HRDEM")


# =====================================================================
# Inset-derived water supplement (hydro-flat basins)
# =====================================================================


def _write_terrain_geotiff(path, west, south, east, north, values):
    """Write an arbitrary float32 terrain array as an EPSG:4326 GeoTIFF."""
    rows, columns = values.shape
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(path, columns, rows, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform((
        west, (east - west) / columns, 0,
        north, 0, (south - north) / rows,
    ))
    spatial_reference = osr.SpatialReference()
    spatial_reference.ImportFromEPSG(4326)
    dataset.SetProjection(spatial_reference.ExportToWkt())
    band = dataset.GetRasterBand(1)
    band.SetNoDataValue(-32768.0)
    band.WriteArray(values.astype(numpy.float32))
    band.FlushCache()
    dataset = None
    return path


def _basin_terrain(pond_value=95.0, ground_value=100.0, noise_amplitude=0.0):
    """200x200 cell terrain at ``ground_value`` with a 60x60 basin whose
    floor sits at ``pond_value`` (optionally with deterministic noise),
    plus a same-size flat PAD at ground level in the opposite corner
    (level with its surroundings — must never become water)."""
    values = numpy.full((200, 200), ground_value, dtype=numpy.float64)
    values[40:100, 40:100] = pond_value
    if noise_amplitude:
        rng = numpy.random.default_rng(20260714)
        values[40:100, 40:100] += rng.uniform(
            -noise_amplitude, noise_amplitude, (60, 60))
    values[140:190, 140:190] = ground_value  # the pad (a no-op by value)
    return values


@requires_gdal
def test_strict_tier_detects_basin_and_ignores_level_pad(tmp_path):
    # ~1.1 m cells: 200 cells over 0.002 degrees.
    path = str(tmp_path / "airport_provider.tif")
    _write_terrain_geotiff(
        path, -87.001, 36.099, -86.999, 36.101, _basin_terrain())
    rings = INSETS.detect_hydro_flat_water_rings(path)
    assert len(rings) == 1
    ring, water_elevation = rings[0]
    assert water_elevation == pytest.approx(95.0, abs=0.01)
    longitudes = [point[0] for point in ring]
    latitudes = [point[1] for point in ring]
    # The ring sits inside the basin (drawn one cell inside the shore).
    assert min(longitudes) >= -87.001 + 40 * 1e-5 - 1e-6
    assert max(longitudes) <= -87.001 + 100 * 1e-5 + 1e-6
    assert min(latitudes) >= 36.101 - 100 * 1e-5 - 1e-6
    assert max(latitudes) <= 36.101 - 40 * 1e-5 + 1e-6


@requires_gdal
def test_noisy_basin_needs_the_facility_scope(tmp_path):
    from shapely.geometry import box as shapely_box

    path = str(tmp_path / "airport_provider.tif")
    _write_terrain_geotiff(
        path, -87.001, 36.099, -86.999, 36.101,
        _basin_terrain(noise_amplitude=0.2))
    # The noisy working pond fails the strict tier...
    assert INSETS.detect_hydro_flat_water_rings(path) == []
    # ...and is traced by the facility-scoped tier inside its outline.
    loaded = INSETS._load_inset_raster(path)
    values, valid, geotransform = loaded
    facility = shapely_box(-87.0008, 36.0997, -86.9993, 36.1008)
    mask = INSETS._facility_restrict_mask(
        [facility], values.shape, geotransform)
    assert mask is not None and mask.any()
    rings = INSETS._detect_water_components(
        values, valid, geotransform,
        minimum_area_m2=INSETS.INSET_WATER_FACILITY_MINIMUM_AREA_M2,
        local_flatness_m=INSETS.INSET_WATER_FACILITY_LOCAL_FLATNESS_M,
        component_range_m=INSETS.INSET_WATER_FACILITY_COMPONENT_RANGE_M,
        rim_rise_m=INSETS.INSET_WATER_FACILITY_RIM_RISE_M,
        plausibility_band_m=INSETS.INSET_WATER_PLAUSIBILITY_BAND_M,
        restrict_mask=mask)
    assert len(rings) == 1
    assert rings[0][1] == pytest.approx(95.0, abs=0.3)


@requires_gdal
def test_void_fill_plateau_is_rejected(tmp_path):
    # An exact-flat plateau 60 m below everything (the KBNA 40 m void
    # artefact class) must never become water.
    path = str(tmp_path / "airport_provider.tif")
    _write_terrain_geotiff(
        path, -87.001, 36.099, -86.999, 36.101,
        _basin_terrain(pond_value=40.0))
    assert INSETS.detect_hydro_flat_water_rings(path) == []


@requires_gdal
def test_supplement_written_and_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    # No network in tests: the facility fetch is stubbed empty.
    monkeypatch.setattr(
        INSETS, "_facility_outline_polygons", lambda lat, lon: [])
    directory = FNAMES.airport_inset_directory(36, -87)
    os.makedirs(directory)
    _write_terrain_geotiff(
        os.path.join(directory, "KTST_provider.tif"),
        -87.001, 36.099, -86.999, 36.101, _basin_terrain())
    supplement = INSETS.ensure_inset_water_supplement(36, -87)
    assert supplement and os.path.isfile(supplement)
    import bz2

    content = bz2.open(supplement, "rt").read()
    assert content.count("<way") == 1
    assert 'k="natural" v="water"' in content
    # Cached: a second call reuses the file (same mtime).
    first_mtime = os.path.getmtime(supplement)
    assert INSETS.ensure_inset_water_supplement(36, -87) == supplement
    assert os.path.getmtime(supplement) == first_mtime


@requires_gdal
def test_supplement_refuses_surface_model_and_upsampled_rasters(
        tmp_path, monkeypatch):
    """The SPJC live regression (2026-07-18): Copernicus GLO-30 insets —
    a 30 m surface model fetched at 3 m with building footprints
    interpolated away — produced 1060 phantom water basins over urban
    Lima and Callao.  A raster whose provenance sidecar declares
    surface-model building masking, or an upsampled fetch (native
    resolution coarser than the fetched one), is excluded from water
    detection outright; a downsampled lidar raster keeps it."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(
        INSETS, "_facility_outline_polygons", lambda lat, lon: [])
    directory = FNAMES.airport_inset_directory(36, -87)
    os.makedirs(directory)
    tif_path = os.path.join(directory, "KTST_provider.tif")
    sidecar_path = os.path.join(directory, "KTST_provider.json")
    _write_terrain_geotiff(
        tif_path, -87.001, 36.099, -86.999, 36.101, _basin_terrain())

    # Surface-model building masking declared: refused.
    with open(sidecar_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({INSETS.SURFACE_MODEL_BUILDING_MASKING: {
            "masked_fraction": 0.29}}, handle)
    assert not INSETS._water_detection_trusts_inset_raster(tif_path)
    assert INSETS.ensure_inset_water_supplement(36, -87) is None
    assert not os.path.isfile(FNAMES.inset_water(36, -87))

    # Upsampled fetch (30 m native at 3 m): refused.
    with open(sidecar_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"native_resolution_m": 30.0, "resolution_m": 3.0},
                  handle)
    assert not INSETS._water_detection_trusts_inset_raster(tif_path)
    assert INSETS.ensure_inset_water_supplement(36, -87) is None

    # Downsampled lidar (1 m native at 3 m): trusted, basin detected.
    with open(sidecar_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"native_resolution_m": 1.0, "resolution_m": 3.0},
                  handle)
    assert INSETS._water_detection_trusts_inset_raster(tif_path)
    assert INSETS.ensure_inset_water_supplement(36, -87) is not None


@requires_gdal
def test_old_schema_supplement_regenerates_despite_fresh_mtime(
        tmp_path, monkeypatch):
    """A poisoned supplement written UNDER OLD RULES can be newer than
    every raster (it is written after them in the same build) — the
    schema stamp in the generator attribute must force regeneration."""
    import bz2

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(
        INSETS, "_facility_outline_polygons", lambda lat, lon: [])
    directory = FNAMES.airport_inset_directory(36, -87)
    os.makedirs(directory)
    tif_path = os.path.join(directory, "KTST_provider.tif")
    _write_terrain_geotiff(
        tif_path, -87.001, 36.099, -86.999, 36.101, _basin_terrain())
    # A pre-schema supplement carrying a phantom ring, newer than the
    # raster.
    supplement_path = FNAMES.inset_water(36, -87)
    with bz2.open(supplement_path, "wt", encoding="utf-8") as handle:
        handle.write(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<osm version="0.6" generator="O4_Airport_Elevation_Insets">\n'
            "</osm>\n")
    assert not INSETS._inset_water_supplement_schema_current(
        supplement_path)
    regenerated = INSETS.ensure_inset_water_supplement(36, -87)
    assert regenerated == supplement_path
    content = bz2.open(supplement_path, "rt").read()
    assert INSETS.INSET_WATER_SUPPLEMENT_SCHEMA in content
    assert content.count("<way") == 1
    # And the freshly written schema-current supplement is reused as-is.
    first_mtime = os.path.getmtime(supplement_path)
    assert INSETS.ensure_inset_water_supplement(36, -87) == supplement_path
    assert os.path.getmtime(supplement_path) == first_mtime


@requires_gdal
def test_supplement_removed_when_nothing_qualifies(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(
        INSETS, "_facility_outline_polygons", lambda lat, lon: [])
    directory = FNAMES.airport_inset_directory(36, -87)
    os.makedirs(directory)
    tif_path = os.path.join(directory, "KTST_provider.tif")
    _write_terrain_geotiff(
        tif_path, -87.001, 36.099, -86.999, 36.101, _basin_terrain())
    supplement = INSETS.ensure_inset_water_supplement(36, -87)
    assert supplement is not None
    # Flatten the basin away and touch the raster: the stale supplement
    # is regenerated to nothing and removed.
    _write_terrain_geotiff(
        tif_path, -87.001, 36.099, -86.999, 36.101,
        numpy.full((200, 200), 100.0))
    os.utime(tif_path, None)
    assert INSETS.ensure_inset_water_supplement(36, -87) is None
    assert not os.path.isfile(FNAMES.inset_water(36, -87))


# =====================================================================
# The wcs access strategy (OGC Web Coverage Service national coverages)
# =====================================================================
def _wcs_definition(**overrides):
    definition = {
        "code": "TESTWCS",
        "access_strategy": "wcs",
        "wcs_service_url": "https://example.test/wcs",
        "wcs_version": "2.0.1",
        "wcs_coverage": "national__DTM_1m",
        "native_resolution_m": "1",
        "license": "test licence",
        "attribution": "test agency",
        "vertical_datum": "TESTDATUM",
    }
    definition.update(overrides)
    return definition


def test_wcs_dataset_name_construction():
    strategy = ea_registry.ACCESS_STRATEGIES["wcs"]()
    assert strategy.dataset_name(_wcs_definition()) == (
        "WCS:https://example.test/wcs"
        "?version=2.0.1&coverage=national__DTM_1m"
    )
    # A service URL already carrying a query string continues with '&'
    # (the MapServer style, e.g. the Geonorge endpoints).
    assert strategy.dataset_name(
        _wcs_definition(wcs_service_url="https://example.test/wcs?map=dtm")
    ) == (
        "WCS:https://example.test/wcs?map=dtm"
        "&version=2.0.1&coverage=national__DTM_1m"
    )


def test_wcs_discover_honours_coverage_bbox():
    strategy = ea_registry.ACCESS_STRATEGIES["wcs"]()
    definition = _wcs_definition(coverage_bbox=(-6.5, 49.8, 1.9, 55.9))
    heathrow = (-0.49, 51.44, -0.41, 51.49)
    doha = (51.55, 25.24, 51.65, 25.29)
    assert strategy.discover(definition, heathrow) == [
        {
            "dataset": "WCS:https://example.test/wcs"
            "?version=2.0.1&coverage=national__DTM_1m"
        }
    ]
    assert strategy.discover(definition, doha) is None


def _stub_wcs_open(monkeypatch, open_calls=None):
    """Replace ``gdal.OpenEx`` with a network-free stub for WCS tests.

    Returns the sentinel object the stub hands back, so tests can assert
    the opened dataset (not the connection string) reaches the warp.
    """
    opened_dataset = object()

    def _fake_open(dataset_name, flags=0, open_options=None, **_keywords):
        if open_calls is not None:
            open_calls.append(
                {"dataset_name": dataset_name, "open_options": open_options}
            )
        return opened_dataset

    monkeypatch.setattr(INSETS.gdal, "OpenEx", _fake_open)
    return opened_dataset


def _stub_wcs_translate(
    monkeypatch, calls, grid_error_on_call=None, returns_dataset=True
):
    """Replace ``gdal.Translate`` with a network-free stub for WCS tests.

    ``grid_error_on_call`` (1-based) raises the GDAL WCS driver's
    returned-grid refusal on that call -- the live failure the explicit
    window size cures -- and ``returns_dataset=False`` models a driver
    that answers ``None`` (the strategy then falls back to the direct
    warp, the behaviour every already-cached inset was fetched with).
    """
    def _fake_translate(destination, source, **keyword_arguments):
        calls.append(dict(keyword_arguments, destination=destination,
                          source=source))
        if grid_error_on_call is not None and len(calls) == grid_error_on_call:
            raise RuntimeError(
                "Returned tile does not match expected configuration.\n"
                "Got 1111x823 instead of 1112x824."
            )
        if not returns_dataset:
            return None
        with open(destination, "wb") as handle:
            handle.write(b"")
        return object()

    monkeypatch.setattr(INSETS.gdal, "Translate", _fake_translate)


@requires_gdal
def test_wcs_window_is_read_with_an_explicit_size(tmp_path, monkeypatch):
    # THE Spanish-server defect (measured live 2026-08-24, tile +40-004):
    # handing the open WCS dataset to the warp makes GDAL read the window
    # 1:1, and a 1:1 read states no size in the request -- so the server's
    # own grid arithmetic decides the cell count and the driver refuses
    # the answer when it differs by one row.  The strategy must state the
    # size it wants and warp the materialised window.
    patch_inset_code(monkeypatch, "has_gdal", True)
    # one band: the band-wise read (#2098) has its own twin
    from elevation_access.strategies import wcs as _wcs
    monkeypatch.setattr(_wcs, "WCS_BAND_ROWS", 10 ** 6)
    _stub_wcs_open(monkeypatch)
    translate_calls = []
    _stub_wcs_translate(monkeypatch, translate_calls)
    warp_calls = {}

    def _fake_warp(inputs, bounding_box, resolution, destination,
                   **keyword_arguments):
        warp_calls["inputs"] = list(inputs)
        (west, south, east, north) = bounding_box
        _write_constant_geotiff(destination, west, south, east, north, 7.0)
        return True

    patch_inset_code(monkeypatch, "warp_vsicurl_sources_to_geotiff", _fake_warp)
    destination = str(tmp_path / "EGLL_testwcs.tif")
    provenance = INSETS.fetch_inset(
        _wcs_definition(), (-0.49, 51.44, -0.41, 51.49), 1.0, destination
    )
    assert provenance is not None
    assert len(translate_calls) == 1
    call = translate_calls[0]
    # The airport window, and an explicit cell count at the effective
    # 1 m posting (pinned: 0.08 deg of longitude at 51.465 N and 0.05 deg
    # of latitude, in metres).
    assert call["projWin"] == [-0.49, 51.49, -0.41, 51.44]
    assert call["projWinSRS"] == "EPSG:4326"
    assert (call["width"], call["height"]) == (5548, 5566)
    # ... and the warp reads the materialised window, not the connection.
    assert warp_calls["inputs"] == [destination + ".getcoverage.tif"]
    # The scratch file never survives the fetch.
    assert not os.path.exists(destination + ".getcoverage.tif")


@requires_gdal
def test_wcs_window_read_retries_once_with_one_extra_cell(
    tmp_path, monkeypatch
):
    # A stated size that happens to equal the source window is a 1:1 read
    # again -- the one shape that carries no size.  One extra cell per
    # axis can never be 1:1 and never asks the server to downsample.
    patch_inset_code(monkeypatch, "has_gdal", True)
    # one band: the band-wise read (#2098) has its own twin
    from elevation_access.strategies import wcs as _wcs
    monkeypatch.setattr(_wcs, "WCS_BAND_ROWS", 10 ** 6)
    _stub_wcs_open(monkeypatch)
    translate_calls = []
    _stub_wcs_translate(monkeypatch, translate_calls, grid_error_on_call=1)

    def _fake_warp(inputs, bounding_box, resolution, destination,
                   **keyword_arguments):
        (west, south, east, north) = bounding_box
        _write_constant_geotiff(destination, west, south, east, north, 7.0)
        return True

    patch_inset_code(monkeypatch, "warp_vsicurl_sources_to_geotiff", _fake_warp)
    provenance = INSETS.fetch_inset(
        _wcs_definition(),
        (-0.49, 51.44, -0.41, 51.49),
        1.0,
        str(tmp_path / "EGLL_testwcs.tif"),
    )
    assert provenance is not None
    assert len(translate_calls) == 2
    assert (translate_calls[0]["width"], translate_calls[0]["height"]) == (
        5548, 5566
    )
    assert (translate_calls[1]["width"], translate_calls[1]["height"]) == (
        5549, 5567
    )


@requires_gdal
def test_wcs_window_read_failure_falls_back_to_direct_warp(
    tmp_path, monkeypatch
):
    # A driver that cannot serve the explicit window must not lose the
    # provider: the fetch falls back to the driver's own windowing, the
    # behaviour every inset already in the cache was fetched with.
    patch_inset_code(monkeypatch, "has_gdal", True)
    opened_dataset = _stub_wcs_open(monkeypatch)
    translate_calls = []
    _stub_wcs_translate(monkeypatch, translate_calls, returns_dataset=False)
    warp_calls = {}

    def _fake_warp(inputs, bounding_box, resolution, destination,
                   **keyword_arguments):
        warp_calls["inputs"] = list(inputs)
        (west, south, east, north) = bounding_box
        _write_constant_geotiff(destination, west, south, east, north, 7.0)
        return True

    patch_inset_code(monkeypatch, "warp_vsicurl_sources_to_geotiff", _fake_warp)
    provenance = INSETS.fetch_inset(
        _wcs_definition(),
        (-0.49, 51.44, -0.41, 51.49),
        1.0,
        str(tmp_path / "EGLL_testwcs.tif"),
    )
    assert provenance is not None
    assert warp_calls["inputs"] == [opened_dataset]


def test_grid_configuration_classifier_matches_the_driver_refusal():
    # The exact GDAL WCS driver text from the shipped app's Spanish
    # fetches; a coverage answer ("no data here") must stay durable.
    classify = ea_failures.error_message_indicates_grid_configuration_failure
    assert classify(
        "Returned tile does not match expected configuration.\n"
        "Got 1111x823 instead of 1112x824."
    )
    assert classify("Returned tile does not match expected band count.")
    assert not classify("HTTP error code : 404")
    assert not classify("Unsupported band data type")


@requires_gdal
def test_grid_configuration_warp_failure_is_transient(tmp_path, monkeypatch):
    # It says NOTHING about coverage, so it must never be recorded as a
    # durable no-coverage negative (the poisoning that took SPAIN5M off
    # all thirteen airports of tile +40-004, Madrid Barajas included).
    def _grid_mismatch_warp(*arguments, **keyword_arguments):
        raise RuntimeError(
            "Returned tile does not match expected configuration.\n"
            "Got 1111x823 instead of 1112x824."
        )

    monkeypatch.setattr(INSETS.gdal, "Warp", _grid_mismatch_warp)
    with pytest.raises(ea_base.TransientFetchError):
        ea_warp.warp_vsicurl_sources_to_geotiff(
            ["/vsicurl/https://example.test/tile.tif"],
            (-3.38, 40.74, -3.33, 40.78),
            5.0,
            str(tmp_path / "out.tif"),
        )


@requires_gdal
def test_wcs_fetch_writes_inset_and_provenance(tmp_path, monkeypatch):
    patch_inset_code(monkeypatch, "has_gdal", True)
    open_calls = []
    _stub_wcs_open(monkeypatch, open_calls)
    _stub_wcs_translate(monkeypatch, [])
    warp_calls = {}

    def _fake_warp(inputs, bounding_box, resolution, destination, **keyword_arguments):
        warp_calls["inputs"] = list(inputs)
        (west, south, east, north) = bounding_box
        _write_constant_geotiff(
            destination, west, south, east, north, 42.0
        )
        return True

    patch_inset_code(
        monkeypatch, "warp_vsicurl_sources_to_geotiff", _fake_warp
    )
    definition = _wcs_definition()
    destination = str(tmp_path / "EGLL_testwcs.tif")
    provenance = INSETS.fetch_inset(
        definition, (-0.49, 51.44, -0.41, 51.49), 1.0, destination
    )
    assert provenance is not None
    assert os.path.isfile(destination)
    # The strategy opens the coverage itself (to pass the request-timeout
    # open option) and warps the window it materialised from it.
    assert open_calls[0]["dataset_name"] == (
        "WCS:https://example.test/wcs"
        "?version=2.0.1&coverage=national__DTM_1m"
    )
    assert open_calls[0]["open_options"] == [
        "TIMEOUT=%d" % ea_wcs.WCS_REQUEST_TIMEOUT_SECONDS
    ]
    assert warp_calls["inputs"] == [destination + ".getcoverage.tif"]
    assert provenance["provider"] == "TESTWCS"
    assert provenance["access_strategy"] == "wcs"
    assert provenance["wcs_coverage"] == "national__DTM_1m"
    assert provenance["vertical_datum"] == "TESTDATUM"


@requires_gdal
def test_wcs_all_nodata_window_is_no_coverage(tmp_path, monkeypatch):
    # An airport inside the coverage_bbox but outside the national data
    # extent warps to all nodata: the strategy must delete the file and
    # report no coverage (so the orchestration caches the negative).
    patch_inset_code(monkeypatch, "has_gdal", True)
    _stub_wcs_open(monkeypatch)

    def _fake_warp(inputs, bounding_box, resolution, destination, **keyword_arguments):
        (west, south, east, north) = bounding_box
        _write_constant_geotiff(
            destination, west, south, east, north, -32768.0
        )
        return True

    patch_inset_code(
        monkeypatch, "warp_vsicurl_sources_to_geotiff", _fake_warp
    )
    destination = str(tmp_path / "EGXX_testwcs.tif")
    provenance = INSETS.fetch_inset(
        _wcs_definition(), (-3.0, 52.0, -2.9, 52.1), 1.0, destination
    )
    assert provenance is None
    assert not os.path.exists(destination)


@requires_gdal
def test_wcs_failed_warp_is_no_coverage(tmp_path, monkeypatch):
    patch_inset_code(monkeypatch, "has_gdal", True)
    _stub_wcs_open(monkeypatch)
    patch_inset_code(
        monkeypatch,
        "warp_vsicurl_sources_to_geotiff",
        lambda *arguments, **keyword_arguments: False,
    )
    destination = str(tmp_path / "EGLL_testwcs.tif")
    assert (
        INSETS.fetch_inset(
            _wcs_definition(), (-0.49, 51.44, -0.41, 51.49), 1.0, destination
        )
        is None
    )


@requires_gdal
def test_wcs_open_timeout_raises_transient_fetch_error(tmp_path, monkeypatch):
    # The exact libcurl total-transfer timeout message from the EGLL /
    # ENGLAND1M failure: a transient network answer, never a durable
    # no-coverage one.
    patch_inset_code(monkeypatch, "has_gdal", True)

    def _timeout_open(*arguments, **keyword_arguments):
        raise RuntimeError(
            "HTTP error: Operation timed out after 30000 milliseconds"
            " with 20607784 bytes received"
        )

    monkeypatch.setattr(INSETS.gdal, "OpenEx", _timeout_open)
    with pytest.raises(ea_base.TransientFetchError):
        INSETS.fetch_inset(
            _wcs_definition(),
            (-0.49, 51.44, -0.41, 51.49),
            1.0,
            str(tmp_path / "EGLL_testwcs.tif"),
        )


@requires_gdal
def test_wcs_durable_open_failure_is_no_coverage(tmp_path, monkeypatch):
    patch_inset_code(monkeypatch, "has_gdal", True)

    def _broken_open(*arguments, **keyword_arguments):
        raise RuntimeError("Unable to parse coverage description")

    monkeypatch.setattr(INSETS.gdal, "OpenEx", _broken_open)
    assert (
        INSETS.fetch_inset(
            _wcs_definition(),
            (-0.49, 51.44, -0.41, 51.49),
            1.0,
            str(tmp_path / "EGLL_testwcs.tif"),
        )
        is None
    )


@requires_gdal
def test_warp_curl_timeout_raises_transient_fetch_error(tmp_path, monkeypatch):
    def _timeout_warp(*arguments, **keyword_arguments):
        raise RuntimeError(
            "Operation timed out after 30000 milliseconds with"
            " 20607784 bytes received"
        )

    monkeypatch.setattr(INSETS.gdal, "Warp", _timeout_warp)
    with pytest.raises(ea_base.TransientFetchError):
        ea_warp.warp_vsicurl_sources_to_geotiff(
            ["/vsicurl/https://example.test/tile.tif"],
            (-0.49, 51.44, -0.41, 51.49),
            1.0,
            str(tmp_path / "out.tif"),
        )


def test_transient_classifier_treats_429_rate_limit_as_transient():
    # A 429 says "come back later", never "no data here" -- without this
    # a throttled warp recorded a durable NO_COVERAGE for the airport,
    # the exact poisoning the search path was already cured of.
    classify = ea_failures.error_message_indicates_transient_network_failure
    # GDAL's formatting of an HTTP status surfaced from /vsicurl.
    assert classify("HTTP error code : 429")
    assert classify("HTTP error code: 429")
    assert classify("429 Too Many Requests")
    # 5xx and timeouts stay transient as before ...
    assert classify("HTTP error code : 503")
    assert classify("Operation timed out after 30000 milliseconds")
    # ... while genuinely durable answers stay durable.
    assert not classify("HTTP error code : 404")
    assert not classify("Unsupported band data type")


@requires_gdal
def test_warp_http_429_raises_transient_fetch_error(tmp_path, monkeypatch):
    def _throttled_warp(*arguments, **keyword_arguments):
        raise RuntimeError(
            "HTTP error code : 429 - "
            "/vsicurl/https://data.geo.admin.ch/tile.tif"
        )

    monkeypatch.setattr(INSETS.gdal, "Warp", _throttled_warp)
    with pytest.raises(ea_base.TransientFetchError):
        ea_warp.warp_vsicurl_sources_to_geotiff(
            ["/vsicurl/https://data.geo.admin.ch/tile.tif"],
            (6.05, 46.20, 6.15, 46.26),
            1.0,
            str(tmp_path / "out.tif"),
        )


@requires_gdal
def test_warp_durable_failure_still_returns_false(tmp_path, monkeypatch):
    def _broken_warp(*arguments, **keyword_arguments):
        raise RuntimeError("Unsupported band data type")

    monkeypatch.setattr(INSETS.gdal, "Warp", _broken_warp)
    assert (
        ea_warp.warp_vsicurl_sources_to_geotiff(
            ["/vsicurl/https://example.test/tile.tif"],
            (-0.49, 51.44, -0.41, 51.49),
            1.0,
            str(tmp_path / "out.tif"),
        )
        is False
    )


@requires_gdal
def test_transient_fetch_failure_is_not_cached_as_negative(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_calls = {"count": 0}

    @ea_registry.register_access_strategy("transient_failure_strategy")
    class _TransientFailureStrategy:
        def discover(self, definition, bounding_box_wgs84):
            return [{}]

        def fetch(self, definition, bbox, resolution_m, destination_path):
            fetch_calls["count"] += 1
            raise ea_base.TransientFetchError(
                "Operation timed out after 30000 milliseconds"
            )

    try:
        definition = {
            "code": "FLAKY",
            "access_strategy": "transient_failure_strategy",
            "role": ea_definitions.ROLE_AIRPORT_INSET,
            "enabled": True,
            "priority": 1.0,
        }
        boxes = {"EGLL": (-0.49, 51.44, -0.41, 51.49)}

        first = INSETS.ensure_airport_insets(51, -1, boxes, [definition], 3.0)
        # No durable record: neither "ok" nor a no-coverage negative.
        assert first["EGLL"].get("FLAKY") is None
        assert fetch_calls["count"] == 1

        # A later run retries the fetch (a no-coverage negative would
        # have blocked it, as test_negative_result_is_cached... proves).
        INSETS.ensure_airport_insets(51, -1, boxes, [definition], 3.0)
        assert fetch_calls["count"] == 2
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("transient_failure_strategy", None)


# =====================================================================
# STAC asset selection: filename-keyed multi-resolution assets
# =====================================================================
def test_stac_asset_selection_picks_finest_geotiff():
    # swisstopo-shaped item: no "dtm" asset key, two GeoTIFF assets of
    # the same tile at different ground sample distances, keyed by file
    # name and carrying their own eo:gsd.  The 2 m asset deliberately
    # comes FIRST so dictionary order alone would pick the wrong one.
    items = [
        {
            "id": "swissalti3d_2020_2683-1257",
            "properties": {},
            "assets": {
                "tile_2_2056.tif": {
                    "href": "https://example.test/tile_2.tif",
                    "type": (
                        "image/tiff; application=geotiff; "
                        "profile=cloud-optimized"
                    ),
                    "eo:gsd": 2.0,
                },
                "tile_0.5_2056.tif": {
                    "href": "https://example.test/tile_05.tif",
                    "type": (
                        "image/tiff; application=geotiff; "
                        "profile=cloud-optimized"
                    ),
                    "eo:gsd": 0.5,
                },
                "tile_0.5_2056.xyz.zip": {
                    "href": "https://example.test/tile_05.xyz.zip",
                    "type": "application/x.ascii-xyz+zip",
                    "eo:gsd": 0.5,
                },
            },
        }
    ]
    chosen = ea_stac_assets._select_stac_dtm_assets(items, prefer_asset_keys=[])
    assert chosen == [("https://example.test/tile_05.tif", 0.5)]


def _multi_resolution_item():
    return {
        "id": "swissalti3d_2020_2683-1257",
        "properties": {},
        "assets": {
            "tile_2_2056.tif": {
                "href": "https://example.test/tile_2.tif",
                "type": "image/tiff; application=geotiff; "
                        "profile=cloud-optimized",
                "eo:gsd": 2.0,
            },
            "tile_0.5_2056.tif": {
                "href": "https://example.test/tile_05.tif",
                "type": "image/tiff; application=geotiff; "
                        "profile=cloud-optimized",
                "eo:gsd": 0.5,
            },
        },
    }


def test_stac_asset_selection_takes_coarsest_sufficient_for_target():
    # A 3 m inset target: the 2 m asset oversamples it at ~1/16th the
    # bytes of the 0.5 m one (the 2026-07-23 field finding — ~100 MB of
    # half-metre data per airport resampled straight down to 3 m).
    chosen = ea_stac_assets._select_stac_dtm_assets(
        [_multi_resolution_item()], prefer_asset_keys=[],
        target_resolution_m=3.0)
    assert chosen == [("https://example.test/tile_2.tif", 2.0)]


def test_stac_asset_selection_keeps_finest_when_target_needs_it():
    # A 1 m target: only the 0.5 m asset oversamples it.
    chosen = ea_stac_assets._select_stac_dtm_assets(
        [_multi_resolution_item()], prefer_asset_keys=[],
        target_resolution_m=1.0)
    assert chosen == [("https://example.test/tile_05.tif", 0.5)]


def test_stac_asset_selection_best_effort_when_nothing_sufficient():
    # A 0.25 m target no asset satisfies: the finest is the best effort.
    chosen = ea_stac_assets._select_stac_dtm_assets(
        [_multi_resolution_item()], prefer_asset_keys=[],
        target_resolution_m=0.25)
    assert chosen == [("https://example.test/tile_05.tif", 0.5)]


def test_stac_asset_selection_prefers_named_dtm_key():
    # The HRDEM shape is untouched: an explicit "dtm" key wins even when
    # a finer GeoTIFF asset exists under another key.
    items = [
        {
            "id": "hrdem-item",
            "properties": {"gsd": 1.0},
            "assets": {
                "dsm-finer": {
                    "href": "https://example.test/dsm.tif",
                    "type": "image/tiff; application=geotiff",
                    "eo:gsd": 0.5,
                },
                "dtm": {
                    "href": "https://example.test/dtm.tif",
                    "type": "image/tiff; application=geotiff",
                },
            },
        }
    ]
    chosen = ea_stac_assets._select_stac_dtm_assets(items, prefer_asset_keys=["dtm"])
    assert chosen == [("https://example.test/dtm.tif", 1.0)]


# =====================================================================
# The direct_cog strategy (fixed country-wide GeoTIFF URLs)
# =====================================================================
@requires_gdal
def test_direct_cog_fetch_and_bbox_gate(tmp_path, monkeypatch):
    patch_inset_code(monkeypatch, "has_gdal", True)
    warp_calls = {}

    def _fake_warp(inputs, bounding_box, resolution, destination, **keyword_arguments):
        warp_calls["inputs"] = list(inputs)
        (west, south, east, north) = bounding_box
        _write_constant_geotiff(destination, west, south, east, north, 60.0)
        return True

    patch_inset_code(
        monkeypatch, "warp_vsicurl_sources_to_geotiff", _fake_warp
    )
    definition = {
        "code": "TESTCOG",
        "access_strategy": "direct_cog",
        "cog_urls": "https://example.test/a.tif, s3://bucket/b.tif",
        "coverage_bbox": (-5.5, 51.3, -2.6, 53.5),
        "vertical_datum": "ODN",
    }
    cardiff = (-3.35, 51.39, -3.33, 51.40)
    doha = (51.55, 25.24, 51.65, 25.29)
    strategy = ea_registry.ACCESS_STRATEGIES["direct_cog"]()
    assert strategy.discover(definition, doha) is None
    destination = str(tmp_path / "EGFF_testcog.tif")
    provenance = INSETS.fetch_inset(definition, cardiff, 1.0, destination)
    assert provenance is not None
    # Both URL forms map onto GDAL virtual paths, order preserved.
    assert warp_calls["inputs"] == [
        "/vsicurl/https://example.test/a.tif",
        "/vsis3/bucket/b.tif",
    ]


# =====================================================================
# The static_stac strategy (catalog walking + persistent index)
# =====================================================================
_STATIC_ROOT = "https://static.test/catalog.json"
_STATIC_TREE = {
    _STATIC_ROOT: {
        "links": [
            {"rel": "child", "href": "./north/dem_1m/collection.json"},
            {"rel": "child", "href": "./north/dsm_1m/collection.json"},
            {"rel": "child", "href": "./south/dem_1m/collection.json"},
        ]
    },
    "https://static.test/north/dem_1m/collection.json": {
        "extent": {"spatial": {"bbox": [[174.0, -37.2, 175.0, -36.0]]}},
        "links": [
            {"rel": "item", "href": "./tile_a.json"},
            {"rel": "item", "href": "./tile_b.json"},
        ],
    },
    "https://static.test/south/dem_1m/collection.json": {
        "extent": {"spatial": {"bbox": [[167.0, -47.0, 169.0, -44.0]]}},
        "links": [{"rel": "item", "href": "./far.json"}],
    },
    "https://static.test/north/dem_1m/tile_a.json": {
        "bbox": [174.7, -37.1, 174.9, -36.9],
        "assets": {
            "visual": {
                "href": "./tile_a.tiff",
                "type": "image/tiff; application=geotiff",
            }
        },
    },
    "https://static.test/north/dem_1m/tile_b.json": {
        "bbox": [174.0, -36.5, 174.2, -36.3],
        "assets": {
            "visual": {
                "href": "./tile_b.tiff",
                "type": "image/tiff; application=geotiff",
            }
        },
    },
}


def _static_stac_definition():
    return {
        "code": "TESTSTATIC",
        "access_strategy": "static_stac",
        "catalog_url": _STATIC_ROOT,
        "collection_filter": "/dem_1m/",
        "dtm_asset_keys": "",
        "coverage_bbox": (166.0, -48.0, 179.0, -34.0),
    }


def test_static_stac_walks_and_memoises(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_log = []

    def _fake_fetch_json(self, session, url):
        fetch_log.append(url)
        return _STATIC_TREE.get(url)

    monkeypatch.setattr(
        ea_static_stac.StaticStacCatalogStrategy, "_fetch_json", _fake_fetch_json
    )
    strategy = ea_registry.ACCESS_STRATEGIES["static_stac"]()
    definition = _static_stac_definition()
    auckland = (174.78, -37.01, 174.80, -36.99)
    sources = strategy.discover(definition, auckland)
    assert sources == [
        {
            "bbox": [174.7, -37.1, 174.9, -36.9],
            "href": "https://static.test/north/dem_1m/tile_a.tiff",
            "resolution": None,
        }
    ]
    # The dsm_1m sibling was filtered out; the south survey's items were
    # never fetched (its collection box misses the request).
    assert (
        "https://static.test/north/dsm_1m/collection.json" not in fetch_log
    )
    assert "https://static.test/south/dem_1m/far.json" not in fetch_log
    assert os.path.isfile(strategy.index_path(definition))
    # Second discovery answers ENTIRELY from the persisted index.
    def _forbidden(self, session, url):
        raise AssertionError("catalog re-walked despite the index")

    monkeypatch.setattr(
        ea_static_stac.StaticStacCatalogStrategy, "_fetch_json", _forbidden
    )
    strategy_two = ea_registry.ACCESS_STRATEGIES["static_stac"]()
    assert strategy_two.discover(definition, auckland) == sources


# =====================================================================
# The xyz_text_tiles strategy (Japan GSI slippy text tiles)
# =====================================================================
class _FakeTileSession:
    """Serves synthetic 256x256 elevation text tiles per URL prefix."""

    def __init__(self, responses):
        # responses: {url_substring: (status, body)} — first match wins.
        self._responses = responses

    def get(self, url, timeout=None):
        import types

        for (token, (status, body)) in self._responses.items():
            if token in url:
                return types.SimpleNamespace(
                    status_code=status, content=body.encode("utf-8"))
        return types.SimpleNamespace(status_code=404, text="")


def _text_tile(value):
    row = ",".join([str(value)] * 256)
    return "\n".join([row] * 256)


def _xyz_definition(**overrides):
    definition = {
        "code": "TESTXYZ",
        "access_strategy": "xyz_text_tiles",
        "tile_url_template": "https://tiles.test/primary/{zoom}/{x}/{y}.txt",
        "tile_zoom": "15",
        "fallback_url_template": (
            "https://tiles.test/fallback/{zoom}/{x}/{y}.txt"
        ),
        "fallback_zoom": "14",
        "native_resolution_m": "5",
        "vertical_datum": "TESTDATUM",
    }
    definition.update(overrides)
    return definition


@requires_gdal
def test_xyz_tiles_primary_layer_serves(tmp_path, monkeypatch):
    import requests

    patch_inset_code(monkeypatch, "has_gdal", True)
    monkeypatch.setattr(
        requests,
        "Session",
        lambda: _FakeTileSession({"/primary/": (200, _text_tile(42.5))}),
    )
    destination = str(tmp_path / "RJXX_testxyz.tif")
    provenance = INSETS.fetch_inset(
        _xyz_definition(), (139.77, 35.545, 139.79, 35.56), 5.0, destination
    )
    assert provenance is not None
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    valid = values[values > -32768]
    assert valid.size and abs(float(valid.mean()) - 42.5) < 0.01


@requires_gdal
def test_xyz_tiles_fall_back_to_composite(tmp_path, monkeypatch):
    import requests

    # every ask reaches the fake server: nothing is kept between them
    monkeypatch.setenv("O4_NATIVE_STORE_DIR", "")
    patch_inset_code(monkeypatch, "has_gdal", True)
    # The 5 m layer has no tiles here; the nationwide composite does.
    monkeypatch.setattr(
        requests,
        "Session",
        lambda: _FakeTileSession(
            {
                "/primary/": (404, ""),
                "/fallback/": (200, _text_tile(7.25)),
            }
        ),
    )
    destination = str(tmp_path / "RJYY_testxyz.tif")
    provenance = INSETS.fetch_inset(
        _xyz_definition(), (139.77, 35.545, 139.79, 35.56), 5.0, destination
    )
    assert provenance is not None
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    valid = values[values > -32768]
    assert valid.size and abs(float(valid.mean()) - 7.25) < 0.01
    # Nothing anywhere: honest no-coverage.
    monkeypatch.setattr(
        requests, "Session", lambda: _FakeTileSession({})
    )
    assert (
        INSETS.fetch_inset(
            _xyz_definition(),
            (139.77, 35.545, 139.79, 35.56),
            5.0,
            str(tmp_path / "RJZZ_testxyz.tif"),
        )
        is None
    )


@requires_gdal
def test_xyz_tiles_fill_nodata_cells_inside_fetched_tiles(
    tmp_path, monkeypatch
):
    """#1733: every primary tile exists but its western half is ``e``
    (reclaimed land, piers): the fallback composite fills those cells,
    the primary still wins where it has data, and the provenance names
    both layers."""
    import requests

    patch_inset_code(monkeypatch, "has_gdal", True)
    half_row = ",".join(["e"] * 128 + ["42.5"] * 128)
    half_tile = "\n".join([half_row] * 256)
    monkeypatch.setattr(
        requests,
        "Session",
        lambda: _FakeTileSession(
            {
                "/primary/": (200, half_tile),
                "/fallback/": (200, _text_tile(7.25)),
            }
        ),
    )
    destination = str(tmp_path / "RJXX_testxyz.tif")
    provenance = INSETS.fetch_inset(
        _xyz_definition(), (139.77, 35.545, 139.79, 35.56), 5.0, destination
    )
    assert provenance is not None
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    assert not (values <= -32768).any()
    assert (abs(values - 42.5) < 0.01).any()
    assert (abs(values - 7.25) < 0.01).any()
    assert provenance["source_urls"] == [
        "https://tiles.test/primary/{zoom}/{x}/{y}.txt",
        "https://tiles.test/fallback/{zoom}/{x}/{y}.txt",
    ]


# =====================================================================
# The xyz_archive_drop strategy (Taiwan manual archives)
# =====================================================================
@requires_gdal
def test_xyz_archive_drop_converts_and_serves(tmp_path, monkeypatch):
    import zipfile

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    definition = {
        "code": "TESTTWN",
        "access_strategy": "xyz_archive_drop",
        "drop_directory_name": "Taiwan_test_drop",
        "source_epsg": "3826",
        "xyz_column_order": "YXZ",
        "native_resolution_m": "20",
        "vertical_datum": "TWVD2001",
    }
    # A sheet of N,E,H points (northing first) on a 20 m TWD97 grid
    # covering the requested WGS84 window.
    bbox = (121.226, 25.076, 121.238, 25.084)
    strategy = ea_registry.ACCESS_STRATEGIES["xyz_archive_drop"]()
    (x_min, y_min, x_max, y_max) = strategy._bounding_box_in_source_crs(
        definition, bbox
    )
    x0 = (int(x_min) // 20 - 4) * 20
    y0 = (int(y_min) // 20 - 4) * 20
    columns = int((x_max - x0) / 20) + 8
    rows = int((y_max - y0) / 20) + 8
    lines = []
    for row in range(rows):
        for column in range(columns):
            lines.append(
                "%d,%d,%s" % (y0 + row * 20, x0 + column * 20, "77.0")
            )
    drop_directory = strategy.drop_directory(definition)
    os.makedirs(drop_directory)
    with zipfile.ZipFile(
        os.path.join(drop_directory, "county.zip"), "w"
    ) as archive:
        archive.writestr("sheets/94191001dem.grd", "\n".join(lines))
        archive.writestr("sheets/94191001dem.hdr", "metadata, skipped")
    destination = str(tmp_path / "RCXX_testtwn.tif")
    provenance = INSETS.fetch_inset(definition, bbox, 20.0, destination)
    assert provenance is not None
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    valid = values[values > -32768]
    assert valid.size and abs(float(valid.mean()) - 77.0) < 0.01
    # The conversion is memoised: the sheet GeoTIFF and index exist.
    assert os.path.isfile(strategy.index_path(definition))
    # A second airport far away on the sheet's county still resolves
    # without re-conversion, and an uncovered window is no-coverage.
    assert (
        INSETS.fetch_inset(
            definition,
            (121.5, 25.2, 121.51, 25.21),
            20.0,
            str(tmp_path / "RCYY_testtwn.tif"),
        )
        is None
    )


def test_xyz_archive_drop_instructions_when_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    definition = {
        "code": "TESTTWN",
        "access_strategy": "xyz_archive_drop",
        "drop_directory_name": "Taiwan_test_drop",
        "source_epsg": "3826",
    }
    strategy = ea_registry.ACCESS_STRATEGIES["xyz_archive_drop"]()
    assert strategy.discover(definition, (121.2, 25.0, 121.3, 25.1)) is None


# =====================================================================
# The wfs_tile_index strategy (France LiDAR HD)
# =====================================================================
@requires_gdal
def test_wfs_tile_index_discovers_and_fetches(tmp_path, monkeypatch):
    import types
    import requests

    patch_inset_code(monkeypatch, "has_gdal", True)
    # A real (tiny) GeoTIFF is served as the tile payload.
    tile_path = str(tmp_path / "payload.tif")
    _write_constant_geotiff(tile_path, 1.35, 43.62, 1.38, 43.64, 150.0)
    with open(tile_path, "rb") as handle:
        tile_bytes = handle.read()
    calls = []

    def _fake_get(url, timeout=None):
        calls.append(url)
        if "GetFeature" in url:
            assert "43.62" in url  # latitude-first bbox
            return types.SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "features": [
                        {
                            "properties": {
                                "name": "LHD_TEST_TILE",
                                "url": "https://tiles.test/one.tif",
                            }
                        }
                    ]
                },
            )
        return types.SimpleNamespace(status_code=200, content=tile_bytes)

    monkeypatch.setattr(requests, "get", _fake_get)
    definition = {
        "code": "TESTWFS",
        "access_strategy": "wfs_tile_index",
        "wfs_service_url": "https://wfs.test/ows",
        "wfs_type_name": "TEST:dalle",
        "native_resolution_m": "0.5",
        "vertical_datum": "NGF-IGN69",
    }
    destination = str(tmp_path / "LFXX_testwfs.tif")
    provenance = INSETS.fetch_inset(
        definition, (1.358, 43.625, 1.372, 43.635), 1.0, destination
    )
    assert provenance is not None
    assert provenance["source_urls"] == ["LHD_TEST_TILE"]
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    valid = values[values > -32768]
    assert valid.size and abs(float(valid.mean()) - 150.0) < 0.01


def test_wfs_tile_index_empty_featureset_is_no_coverage(monkeypatch):
    import types
    import requests

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, timeout=None: types.SimpleNamespace(
            status_code=200, json=lambda: {"features": []}
        ),
    )
    strategy = ea_registry.ACCESS_STRATEGIES["wfs_tile_index"]()
    definition = {
        "code": "TESTWFS",
        "access_strategy": "wfs_tile_index",
        "wfs_service_url": "https://wfs.test/ows",
        "wfs_type_name": "TEST:dalle",
    }
    assert strategy.discover(definition, (1.0, 43.0, 1.1, 43.1)) is None


# =====================================================================
# The wcs_kvp strategy (Hesse-style spelled-out GetCoverage)
# =====================================================================
@requires_gdal
def test_wcs_kvp_instantiates_bbox_and_fetches(tmp_path, monkeypatch):
    import requests

    patch_inset_code(monkeypatch, "has_gdal", True)
    payload_path = str(tmp_path / "payload.tif")
    _write_constant_geotiff(payload_path, 8.56, 50.02, 8.59, 50.04, 105.0)
    with open(payload_path, "rb") as handle:
        payload = handle.read()
    seen = {}

    def _fake_get(url, timeout=None, headers=None):
        import types

        seen["url"] = url
        return types.SimpleNamespace(status_code=200, content=payload)

    monkeypatch.setattr(requests, "get", _fake_get)
    definition = {
        "code": "TESTKVP",
        "access_strategy": "wcs_kvp",
        "wcs_getcoverage_template": (
            "https://wcs.test/ows?REQUEST=GetCoverage"
            "&SUBSET=E({xmin},{xmax})&SUBSET=N({ymin},{ymax})"
        ),
        "source_epsg": "25832",
        "vertical_datum": "DHHN2016",
    }
    destination = str(tmp_path / "EDDF_testkvp.tif")
    provenance = INSETS.fetch_inset(
        definition, (8.565, 50.028, 8.580, 50.037), 1.0, destination
    )
    assert provenance is not None
    # The placeholders were filled with padded EPSG:25832 metres.
    assert "SUBSET=E(4" in seen["url"] and "SUBSET=N(55" in seen["url"]
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    valid = values[values > -32768]
    assert valid.size and abs(float(valid.mean()) - 105.0) < 0.01


# =====================================================================
# tile_grid_http refinements (offsets, HTML index)
# =====================================================================
@requires_gdal
def test_tile_grid_odd_easting_offset(monkeypatch):
    # Baden-Wuerttemberg's 2 km tiles anchor at ODD easting km.
    strategy = ea_registry.ACCESS_STRATEGIES["tile_grid_http"]()
    definition = {
        "code": "TESTBW",
        "access_strategy": "tile_grid_http",
        "tile_url_template": "https://bw.test/dgm1_32_{easting_km}_{northing_km}_2_bw.zip",
        "tile_size_km": "2",
        "grid_easting_offset_km": "1",
        "source_epsg": "25832",
        "probe_mode": "none",
    }
    sources = strategy.discover(definition, (9.215, 48.687, 9.228, 48.695))
    names = [entry["url"].rsplit("/", 1)[-1] for entry in sources]
    # Stuttgart (516200, 5392900): odd-anchored easting 515, even 5392.
    assert "dgm1_32_515_5392_2_bw.zip" in names
    for name in names:
        easting = int(name.split("_")[2])
        northing = int(name.split("_")[3])
        assert easting % 2 == 1 and northing % 2 == 0


def test_tile_grid_html_index_resolution(tmp_path, monkeypatch):
    import types
    import requests

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    listing = (
        '<html><a href="dgm1_32_375_5534_1_rp_2023.tif">x</a>'
        '<a href="dgm1_32_375_5535_1_rp_2021.tif">y</a></html>'
    )

    def _fake_get(url, timeout=None, headers=None, verify=True):
        response = types.SimpleNamespace(status_code=200, text=listing)
        response.json = lambda: (_ for _ in ()).throw(ValueError())
        return response

    monkeypatch.setattr(requests, "get", _fake_get)
    strategy = ea_registry.ACCESS_STRATEGIES["tile_grid_http"]()
    definition = {
        "code": "TESTRLP",
        "access_strategy": "tile_grid_http",
        "tile_url_template": "https://rlp.test/tif/{file_name}",
        "index_url": "https://rlp.test/tif/",
        "tile_size_km": "1",
        "source_epsg": "25832",
    }
    names = strategy._tile_names_from_index(definition)
    assert "dgm1_32_375_5534_1_rp_2023.tif" in names
    # Cached: a second call must not need the network.
    monkeypatch.setattr(
        requests,
        "get",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-fetched")),
    )
    assert strategy._tile_names_from_index(definition) == names


# =====================================================================
# xyz_archive_drop: loose (non-zip) dropped files (Hamburg)
# =====================================================================
@requires_gdal
def test_xyz_archive_drop_converts_loose_file(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    definition = {
        "code": "TESTHH",
        "access_strategy": "xyz_archive_drop",
        "drop_directory_name": "Hamburg_test_drop",
        "source_epsg": "25832",
        "xyz_column_order": "AUTO",
        "native_resolution_m": "1",
    }
    strategy = ea_registry.ACCESS_STRATEGIES["xyz_archive_drop"]()
    bbox = (9.985, 53.628, 9.995, 53.635)
    (x_min, y_min, x_max, y_max) = strategy._bounding_box_in_source_crs(
        definition, bbox
    )
    x0 = (int(x_min) // 10 - 4) * 10
    y0 = (int(y_min) // 10 - 4) * 10
    columns = int((x_max - x0) / 10) + 8
    rows = int((y_max - y0) / 10) + 8
    lines = [
        "%d %d 11.5" % (x0 + column * 10, y0 + row * 10)
        for row in range(rows)
        for column in range(columns)
    ]
    drop_directory = strategy.drop_directory(definition)
    os.makedirs(drop_directory)
    with open(os.path.join(drop_directory, "dgm1_city.xyz"), "w", encoding="utf-8", newline="") as f:
        f.write("\n".join(lines))
    destination = str(tmp_path / "EDDH_testhh.tif")
    provenance = INSETS.fetch_inset(definition, bbox, 10.0, destination)
    assert provenance is not None
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    valid = values[values > -32768]
    assert valid.size and abs(float(valid.mean()) - 11.5) < 0.01


# =====================================================================
# Warp sentinel sanitization (undeclared float-max nodata, PDOK case)
# =====================================================================
@requires_gdal
def test_warp_sanitizes_undeclared_sentinel_values(tmp_path):
    import numpy as numpy_module

    source_path = str(tmp_path / "sentinel_source.tif")
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(source_path, 40, 40, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform((4.75, 0.001, 0, 52.32, 0, -0.001))
    reference = osr.SpatialReference()
    reference.ImportFromEPSG(4326)
    dataset.SetProjection(reference.ExportToWkt())
    values = numpy_module.full((40, 40), -3.5, dtype=numpy_module.float32)
    values[:10, :] = 3.4028235e38  # float-max fill, NO nodata declared
    dataset.GetRasterBand(1).WriteArray(values)
    dataset = None
    destination = str(tmp_path / "sanitized.tif")
    assert ea_warp.warp_vsicurl_sources_to_geotiff(
        [source_path], (4.75, 52.28, 4.79, 52.32), 100.0, destination
    )
    # Hold the dataset reference: chaining Open().GetRasterBand() lets
    # the dataset be garbage-collected mid-expression and orphans the
    # band (the classic GDAL Python pitfall).
    dataset = gdal.Open(destination)
    result = dataset.GetRasterBand(1).ReadAsArray()
    valid = result[result > -32768]
    assert valid.size and float(valid.max()) < 12000.0
    assert float(result.min()) == -32768.0  # the garbage became nodata


# =====================================================================
# Warp vertical-datum passthrough (compound-CRS source, Sweden case)
# =====================================================================
@requires_gdal
def test_warp_keeps_compound_crs_heights_unshifted(tmp_path):
    """A source declaring a compound CRS must NOT get a geoid shift.

    Lantmateriet's Cloud-Optimized GeoTIFFs declare EPSG:5845 (SWEREF99
    TM + RH2000 height); without -novshift GDAL converted their
    orthometric heights to ellipsoidal during the warp, lifting every
    Swedish airport by the 23-36 m geoid separation.  The provenance
    datum_note promises heights pass through in the source vertical
    datum, so a constant-10 raster must still read 10 after the warp.
    """
    import numpy as numpy_module

    source_path = str(tmp_path / "compound_crs_source.tif")
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(source_path, 100, 100, 1, gdal.GDT_Float32)
    # The real m658_66 national-grid tile window (SWEREF99 TM metres,
    # Stockholm area) at 100 m pixels.
    dataset.SetGeoTransform((660000.0, 100.0, 0, 6590000.0, 0, -100.0))
    reference = osr.SpatialReference()
    reference.ImportFromEPSG(5845)  # SWEREF99 TM + RH2000 height
    dataset.SetProjection(reference.ExportToWkt())
    dataset.GetRasterBand(1).WriteArray(
        numpy_module.full((100, 100), 10.0, dtype=numpy_module.float32)
    )
    dataset = None
    destination = str(tmp_path / "unshifted.tif")
    assert ea_warp.warp_vsicurl_sources_to_geotiff(
        [source_path], (17.93, 59.35, 17.95, 59.36), 100.0, destination
    )
    dataset = gdal.Open(destination)
    result = dataset.GetRasterBand(1).ReadAsArray()
    valid = result[result > -32768]
    # ~33.2 here would mean the RH2000 -> ellipsoid shift was applied.
    assert valid.size and abs(float(valid.mean()) - 10.0) < 0.01


# =====================================================================
# Remote-read efficiency: sidecar-probe suppression around the warp
# =====================================================================
def test_gdal_guard_defaults_suppress_remote_sidecar_probes():
    # The measured cost these defaults remove: one HTTPS round trip per
    # sidecar probe per opened /vsicurl COG (~30% of a SWISSALTI3D warp).
    defaults = INSETS._GDAL_HTTP_GUARD_DEFAULTS
    assert defaults["GDAL_DISABLE_READDIR_ON_OPEN"] == "EMPTY_DIR"
    assert defaults["VSI_CACHE"] == "TRUE"


def test_vsicurl_allowed_extensions_derived_from_inputs():
    allowed = ea_warp._vsicurl_allowed_extensions(
        [
            "/vsicurl/https://data.test/tiles/swissalti3d_2024.tif",
            "/vsis3/bucket/dem/n47_e008.TIFF",
        ]
    )
    # Derived from the inputs, lower-cased, plus a .vrt's referenced
    # .tif/.tiff members; sidecars (.met, .aux.xml, .ovr) are absent.
    assert allowed == ".tif,.tiff,.vrt"
    # A presigned URL's query string is not mistaken for the extension.
    assert (
        ea_warp._vsicurl_allowed_extensions(
            ["/vsicurl/https://s3.test/dem.tif?X-Amz-Signature=abc.def"]
        )
        == ".tif,.tiff,.vrt"
    )
    # An unusual raster extension joins the list rather than locking the
    # provider out of its own fetch.
    assert ".asc" in ea_warp._vsicurl_allowed_extensions(
        ["/vsicurl/https://data.test/sheet.asc"]
    ).split(",")


def test_vsicurl_allowed_extensions_omitted_when_unsafe():
    # Local scratch files and open Dataset handles (the wcs strategy)
    # never go through curl: no curl input, no allowlist.
    assert (
        ea_warp._vsicurl_allowed_extensions(["/tmp/mosaic.tif", object()])
        is None
    )
    # A chained virtual path reads an underlying URL whose extension
    # differs from the path's -- the option must be omitted, not guessed.
    assert (
        ea_warp._vsicurl_allowed_extensions(
            ["/vsizip//vsicurl/https://data.test/pack.zip/dem.tif"]
        )
        is None
    )
    # No usable extension on a curl input: omitted.
    assert (
        ea_warp._vsicurl_allowed_extensions(
            ["/vsicurl/https://data.test/coverage/42"]
        )
        is None
    )


# =====================================================================
# The geojson_tile_index strategy (Uruguay's national catalog)
# =====================================================================
@requires_gdal
def test_geojson_tile_index_caches_and_fetches(tmp_path, monkeypatch):
    import types
    import requests

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    catalog = {
        "features": [
            {
                "properties": {"MDT_geoT": "https://tiles.test/J29C3.tif"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[
                        [-56.06, -34.86], [-56.00, -34.86],
                        [-56.00, -34.82], [-56.06, -34.82],
                        [-56.06, -34.86],
                    ]],
                },
            },
            {
                "properties": {"MDT_geoT": "https://tiles.test/FAR.tif"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[
                        [-54.0, -33.0], [-53.9, -33.0],
                        [-53.9, -32.9], [-54.0, -32.9], [-54.0, -33.0],
                    ]],
                },
            },
        ]
    }
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, timeout=None: types.SimpleNamespace(
            status_code=200, json=lambda: catalog
        ),
    )
    definition = {
        "code": "TESTUY",
        "access_strategy": "geojson_tile_index",
        "index_url": "https://catalog.test/grid.geojson",
        "url_property": "MDT_geoT",
    }
    strategy = ea_registry.ACCESS_STRATEGIES["geojson_tile_index"]()
    montevideo = (-56.038, -34.845, -56.022, -34.833)
    sources = strategy.discover(definition, montevideo)
    assert [entry["url"] for entry in sources] == [
        "https://tiles.test/J29C3.tif"
    ]
    # Memoised: a second discovery never touches the network.
    monkeypatch.setattr(
        requests,
        "get",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-fetch")),
    )
    assert strategy.discover(definition, montevideo) == sources
    assert (
        strategy.discover(definition, (-58.0, -34.0, -57.9, -33.9)) is None
    )


# =====================================================================
# The arcgis_lerc_tiles strategy (Rio's tiles-only image service)
# =====================================================================
# imagecodecs' LERC codec and the osgeo libraries abort a shared
# process (the reason the strategy decodes in a subprocess) -- so the
# TEST must generate its LERC fixture in a subprocess as well.
def _lerc_blob_via_subprocess(tmp_path):
    import subprocess
    import sys

    blob_path = str(tmp_path / "fixture.lerc")
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys\n"
                "import numpy\n"
                "import imagecodecs\n"
                "values = numpy.full((257, 257), 12.5,"
                " dtype=numpy.float32)\n"
                "open(sys.argv[1], 'wb').write("
                "imagecodecs.lerc_encode(values))\n"
            ),
            blob_path,
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if completed.returncode != 0:
        return None
    with open(blob_path, "rb") as handle:
        return handle.read()


@requires_gdal
def test_arcgis_lerc_tiles_decodes_and_serves(tmp_path, monkeypatch):
    import types
    import requests

    blob = _lerc_blob_via_subprocess(tmp_path)
    if blob is None:
        pytest.skip("imagecodecs with LERC not available")
    patch_inset_code(monkeypatch, "has_gdal", True)
    monkeypatch.setattr(
        requests,
        "Session",
        lambda: types.SimpleNamespace(
            get=lambda url, timeout=None: types.SimpleNamespace(
                status_code=200, content=blob
            )
        ),
    )
    definition = {
        "code": "TESTRIO",
        "access_strategy": "arcgis_lerc_tiles",
        "tile_url_template": (
            "https://tiles.test/ImageServer/tile/{level}/{row}/{col}"
        ),
        "tile_level": "15",
        "native_resolution_m": "5",
        "vertical_datum": "Imbituba",
    }
    destination = str(tmp_path / "SBGL_testrio.tif")
    provenance = INSETS.fetch_inset(
        definition, (-43.255, -22.820, -43.245, -22.812), 5.0, destination
    )
    assert provenance is not None
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    valid = values[values > -32768]
    assert valid.size and abs(float(valid.mean()) - 12.5) < 0.01


@requires_gdal
def test_arcgis_lerc_tiles_missing_tiles_are_no_coverage(
    tmp_path, monkeypatch
):
    import types
    import requests

    patch_inset_code(monkeypatch, "has_gdal", True)
    monkeypatch.setattr(
        requests,
        "Session",
        lambda: types.SimpleNamespace(
            get=lambda url, timeout=None: types.SimpleNamespace(
                status_code=404, content=b""
            )
        ),
    )
    definition = {
        "code": "TESTRIO",
        "access_strategy": "arcgis_lerc_tiles",
        "tile_url_template": (
            "https://tiles.test/ImageServer/tile/{level}/{row}/{col}"
        ),
        "tile_level": "15",
    }
    assert (
        INSETS.fetch_inset(
            definition,
            (-43.255, -22.820, -43.245, -22.812),
            5.0,
            str(tmp_path / "SBXX_testrio.tif"),
        )
        is None
    )


@requires_gdal
def test_arcgis_lerc_tiles_projected_pyramid_grid(tmp_path, monkeypatch):
    # Estonia-style cache: a projected CRS with its own origin and
    # per-level resolution instead of the global Web Mercator grid.
    import types
    import requests

    blob = _lerc_blob_via_subprocess(tmp_path)
    if blob is None:
        pytest.skip("imagecodecs with LERC not available")
    patch_inset_code(monkeypatch, "has_gdal", True)
    requested = []

    def _get(url, timeout=None):
        requested.append(url)
        return types.SimpleNamespace(status_code=200, content=blob)

    monkeypatch.setattr(
        requests, "Session", lambda: types.SimpleNamespace(get=_get)
    )
    definition = {
        "code": "TESTEE",
        "access_strategy": "arcgis_lerc_tiles",
        "tile_url_template": (
            "https://tiles.test/ImageServer/tile/{level}/{row}/{col}"
        ),
        "tile_level": "12",
        "tile_epsg": "3301",
        "tile_origin_x": "40500.0",
        "tile_origin_y": "7017000.0",
        "tile_resolution": "0.9765625",
        "native_resolution_m": "1",
    }
    destination = str(tmp_path / "EETN_testee.tif")
    provenance = INSETS.fetch_inset(
        definition, (24.955, 59.408, 24.960, 59.412), 1.0, destination
    )
    assert provenance is not None
    # Tallinn in EPSG:3301 is roughly (542000, 6588000): with a 250 m
    # tile span from origin (40500, 7017000) the columns sit near 2000
    # and the rows near 1700 -- prove the projected grid math was used
    # (the global-mercator indices would be vastly different).
    first = requested[0]
    column = int(first.rsplit("/", 1)[-1])
    row = int(first.rsplit("/", 2)[-2])
    assert 1900 < column < 2200
    assert 1600 < row < 1900
    dataset = gdal.Open(destination)
    values = dataset.GetRasterBand(1).ReadAsArray()
    valid = values[values > -32768]
    assert valid.size and abs(float(valid.mean()) - 12.5) < 0.01


# =====================================================================
# Ordnance Survey grid-square arithmetic (Scotland's lidar bucket)
# =====================================================================
def test_ordnance_survey_square_extents():
    # 100 km anchors: NS (Glasgow) and HY (Orkney).
    assert ea_os_grid_bucket._ordnance_survey_square_extent("NS16") == (
        210000, 660000, 220000, 670000
    )
    assert ea_os_grid_bucket._ordnance_survey_square_extent("HY20") == (
        320000, 1000000, 330000, 1010000
    )
    # Quadrants halve to 5 km.
    assert ea_os_grid_bucket._ordnance_survey_square_extent("NS16NE") == (
        215000, 665000, 220000, 670000
    )
    assert ea_os_grid_bucket._ordnance_survey_square_extent("NS16SW") == (
        210000, 660000, 215000, 665000
    )
    # Four digits address a 1 km square.
    assert ea_os_grid_bucket._ordnance_survey_square_extent("NR5712") == (
        157000, 612000, 158000, 613000
    )
    # Garbage returns None.
    assert ea_os_grid_bucket._ordnance_survey_square_extent("1234") is None
    assert ea_os_grid_bucket._ordnance_survey_square_extent("NSXY") is None


# =====================================================================
# The arcgis_feature_tiles strategy (Ireland's DATA_URL catalogs)
# =====================================================================
@requires_gdal
def test_arcgis_feature_tiles_catalog_and_fills(tmp_path, monkeypatch):
    import io
    import types
    import zipfile
    import requests

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    # Archive payload: one DTM GeoTIFF whose fill is -99 but whose
    # band DECLARES nodata 0.0 (the broken Irish campaign shape).
    import numpy as numpy_module

    tif_path = str(tmp_path / "TII_TEST_DTM.tif")
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(tif_path, 40, 40, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform((-6.262, 0.0005, 0, 53.429, 0, -0.0004))
    reference = osr.SpatialReference()
    reference.ImportFromEPSG(4326)
    dataset.SetProjection(reference.ExportToWkt())
    values = numpy_module.full((40, 40), 62.0, dtype=numpy_module.float32)
    values[:8, :] = -99.0
    band = dataset.GetRasterBand(1)
    band.SetNoDataValue(0.0)
    band.WriteArray(values)
    dataset = None
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.write(tif_path, "TII_TEST/TII_TEST_DTM.tif")
    archive_bytes = buffer.getvalue()

    def _fake_get(url, timeout=None):
        if url.endswith("/Lidar?f=json"):
            payload = {
                "services": [
                    {"name": "Lidar/IE_Coverage_TEST", "type": "MapServer"}
                ]
            }
        elif url.endswith("/MapServer?f=json"):
            payload = {"layers": [{"id": 4}]}
        elif url.endswith("/MapServer/4?f=json"):
            payload = {"fields": [{"name": "DATA_URL"}]}
        elif "/query?" in url:
            payload = {
                "features": [
                    {"attributes": {"DATA_URL": "https://dl.test/a.zip"}}
                ]
            }
        elif url.endswith(".zip"):
            return types.SimpleNamespace(
                status_code=200, content=archive_bytes
            )
        else:
            return types.SimpleNamespace(status_code=404, content=b"")
        return types.SimpleNamespace(
            status_code=200, json=lambda: payload, content=b""
        )

    monkeypatch.setattr(
        requests,
        "Session",
        lambda: types.SimpleNamespace(get=_fake_get),
    )
    monkeypatch.setattr(requests, "get", _fake_get)
    definition = {
        "code": "TESTIE",
        "access_strategy": "arcgis_feature_tiles",
        "catalog_folder_url": "https://gsi.test/server/rest/services/Lidar",
        "url_field": "DATA_URL",
        "member_filter": "dtm",
        "source_nodata": "-99",
    }
    destination = str(tmp_path / "EIDW_testie.tif")
    provenance = INSETS.fetch_inset(
        definition, (-6.260, 53.418, -6.245, 53.428), 100.0, destination
    )
    assert provenance is not None
    result_dataset = gdal.Open(destination)
    values_out = result_dataset.GetRasterBand(1).ReadAsArray()
    valid = values_out[values_out > -32768]
    # The -99 fill was excluded BEFORE interpolation despite the wrong
    # declared nodata; real values survive untouched.
    assert valid.size and float(valid.min()) > 0
    assert abs(float(valid.max()) - 62.0) < 0.5
    # The layer catalog was cached.
    strategy = ea_registry.ACCESS_STRATEGIES["arcgis_feature_tiles"]()
    assert os.path.isfile(strategy.index_path(definition))


# =====================================================================
# xyz_archive_drop: in-place indexing of GeoTIFF members (Wallonia)
# =====================================================================
@requires_gdal
def test_xyz_archive_drop_indexes_geotiffs_in_place(tmp_path, monkeypatch):
    import zipfile
    import numpy as numpy_module

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    definition = {
        "code": "TESTWAL",
        "access_strategy": "xyz_archive_drop",
        "drop_directory_name": "Wallonia_test_drop",
        "source_epsg": "3812",
        "native_resolution_m": "1",
    }
    strategy = ea_registry.ACCESS_STRATEGIES["xyz_archive_drop"]()
    # A georeferenced GeoTIFF member (carries its own CRS): must be
    # indexed THROUGH the zip, without an extracted converted copy.
    bbox = (4.44, 50.455, 4.46, 50.468)
    (x_min, y_min, x_max, y_max) = strategy._bounding_box_in_source_crs(
        definition, bbox
    )
    tif_path = str(tmp_path / "province_sheet.tif")
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(tif_path, 50, 50, 1, gdal.GDT_Float32)
    span_x = (x_max - x_min) * 1.5
    span_y = (y_max - y_min) * 1.5
    dataset.SetGeoTransform(
        (x_min - span_x * 0.2, span_x / 50, 0,
         y_max + span_y * 0.2, 0, -span_y / 50)
    )
    reference = osr.SpatialReference()
    reference.ImportFromEPSG(3812)
    dataset.SetProjection(reference.ExportToWkt())
    dataset.GetRasterBand(1).WriteArray(
        numpy_module.full((50, 50), 185.0, dtype=numpy_module.float32)
    )
    dataset = None
    drop_directory = strategy.drop_directory(definition)
    os.makedirs(drop_directory)
    with zipfile.ZipFile(
        os.path.join(drop_directory, "PROVINCE.zip"), "w"
    ) as archive:
        archive.write(tif_path, "MNT/province_sheet.tif")
    destination = str(tmp_path / "EBCI_testwal.tif")
    provenance = INSETS.fetch_inset(definition, bbox, 5.0, destination)
    assert provenance is not None
    assert provenance["source_urls"][0].startswith("/vsizip/")
    result_dataset = gdal.Open(destination)
    result = result_dataset.GetRasterBand(1).ReadAsArray()
    valid = result[result > -32768]
    assert valid.size and abs(float(valid.mean()) - 185.0) < 0.01
    # No extracted per-sheet copy was created.
    converted = os.path.join(drop_directory, "converted")
    copies = [
        name for name in os.listdir(converted) if name.endswith(".tif")
    ]
    assert copies == []


# =====================================================================
# The degree_named_cog access strategy (deterministic per-degree COGs,
# e.g. the Copernicus GLO-30 global surface model on AWS Open Data)
# =====================================================================
class _FakeHeadResponse:
    """Minimal stand-in for a ``requests`` HEAD response."""

    def __init__(self, status_code):
        self.status_code = status_code


def _fake_head_from_status_map(status_by_url, recorded_urls):
    """Build a ``requests.head`` replacement over a URL->status map.

    Each call appends the probed URL to ``recorded_urls`` (so the test can
    count real probes vs. memo hits) and returns the mapped status,
    defaulting unmapped URLs to 404.
    """

    def _fake_head(url, timeout=None):
        recorded_urls.append(url)
        return _FakeHeadResponse(status_by_url.get(url, 404))

    return _fake_head


_DEGREE_URL_TEMPLATE = (
    "https://example.test/cog/{latitude_token}_{longitude_token}.tif"
)


def _degree_cell_url(cell_latitude, cell_longitude):
    latitude_token, longitude_token = (
        ea_degree_named_cog.DegreeNamedCogStrategy.degree_cell_tokens(
            cell_latitude, cell_longitude
        )
    )
    return _DEGREE_URL_TEMPLATE.format(
        latitude_token=latitude_token, longitude_token=longitude_token
    )


def _degree_definition(**overrides):
    definition = {
        "code": "COPERTEST",
        "access_strategy": "degree_named_cog",
        "role": ea_definitions.ROLE_AIRPORT_INSET,
        "enabled": True,
        "priority": 1.0,
        "url_template": _DEGREE_URL_TEMPLATE,
        "coverage_bbox": (-180.0, -90.0, 180.0, 90.0),
        "native_resolution_m": 30.0,
    }
    definition.update(overrides)
    return definition


def test_degree_cell_tokens_encode_hemispheres_and_zero_padding():
    tokens = ea_degree_named_cog.DegreeNamedCogStrategy.degree_cell_tokens
    # Northern / eastern positives, zero-padded to 2 and 3 digits.
    assert tokens(25, 51) == ("N25", "E051")
    assert tokens(5, 7) == ("N05", "E007")
    # Southern / western negatives take S / W on the magnitude.
    assert tokens(-14, -29) == ("S14", "W029")
    assert tokens(-5, -7) == ("S05", "W007")
    # The origin cell is N/E (zero is non-negative).
    assert tokens(0, 0) == ("N00", "E000")


def test_degree_cells_of_bounding_box_enumeration():
    cells = ea_degree_named_cog.DegreeNamedCogStrategy.degree_cells_of_bounding_box
    # A box wholly inside one degree cell -> exactly that cell.
    assert cells((51.1, 25.1, 51.9, 25.9)) == [(25, 51)]
    # A box straddling both integer boundaries -> the four cells it spans.
    assert sorted(cells((50.5, 24.5, 51.5, 25.5))) == [
        (24, 50),
        (24, 51),
        (25, 50),
        (25, 51),
    ]
    # A box whose edges land exactly on integer degrees does NOT pull in
    # the cell beyond the top/right edge -> a single containing cell.
    assert cells((51.0, 25.0, 52.0, 26.0)) == [(25, 51)]
    # A degenerate (zero-area) box still yields at least its cell.
    assert cells((51.5, 25.5, 51.5, 25.5)) == [(25, 51)]


def test_degree_discover_filters_by_head_probe_and_memoises(monkeypatch):
    import requests

    # A fresh per-test memo dict (monkeypatch restores the class attribute).
    monkeypatch.setattr(
        ea_degree_named_cog.DegreeNamedCogStrategy, "_cell_exists_by_url", {}
    )
    # Four cells span the box; two objects exist, two are absent (ocean).
    present = {
        _degree_cell_url(25, 51): 200,
        _degree_cell_url(24, 50): 200,
    }
    probed = []
    monkeypatch.setattr(
        requests, "head", _fake_head_from_status_map(present, probed)
    )

    strategy = ea_degree_named_cog.DegreeNamedCogStrategy()
    definition = _degree_definition()
    box = (50.5, 24.5, 51.5, 25.5)
    sources = strategy.discover(definition, box)

    # Only the two existing cells survive, each prefixed for /vsicurl/ warp.
    survivor_urls = {entry["source"] for entry in sources}
    assert survivor_urls == {
        "/vsicurl/" + _degree_cell_url(25, 51),
        "/vsicurl/" + _degree_cell_url(24, 50),
    }
    # Every source carries its integer SW-corner cell.
    cells = {tuple(entry["cell"]) for entry in sources}
    assert cells == {(25, 51), (24, 50)}

    # All four definitive 200/404 answers are memoised on the class dict.
    memo = ea_degree_named_cog.DegreeNamedCogStrategy._cell_exists_by_url
    assert memo[_degree_cell_url(25, 51)] is True
    assert memo[_degree_cell_url(24, 50)] is True
    assert memo[_degree_cell_url(24, 51)] is False
    assert memo[_degree_cell_url(25, 50)] is False

    # A second discover over the same box is served entirely from the memo:
    # no further HEAD probes are issued.
    probes_after_first = len(probed)
    strategy.discover(definition, box)
    assert len(probed) == probes_after_first


def test_degree_discover_all_absent_returns_none(monkeypatch):
    import requests

    monkeypatch.setattr(
        ea_degree_named_cog.DegreeNamedCogStrategy, "_cell_exists_by_url", {}
    )
    probed = []
    # Empty status map -> every cell probes 404 (absent from the bucket).
    monkeypatch.setattr(
        requests, "head", _fake_head_from_status_map({}, probed)
    )
    strategy = ea_degree_named_cog.DegreeNamedCogStrategy()
    assert (
        strategy.discover(_degree_definition(), (51.1, 25.1, 51.9, 25.9))
        is None
    )


def test_degree_discover_transient_status_is_not_memoised(monkeypatch):
    import requests

    monkeypatch.setattr(
        ea_degree_named_cog.DegreeNamedCogStrategy, "_cell_exists_by_url", {}
    )
    probed = []
    # A 5xx is transient: it RAISES (issue #124) and is NOT memoised, so
    # a network blip cannot poison later airports of the run.  It used to
    # be "treated as absent for this call", which made ``discover``
    # answer ``None`` -- and a returned ``None`` is exactly what the
    # module records as a DURABLE no-coverage.
    monkeypatch.setattr(
        requests,
        "head",
        _fake_head_from_status_map({_degree_cell_url(25, 51): 500}, probed),
    )
    strategy = ea_degree_named_cog.DegreeNamedCogStrategy()
    definition = _degree_definition()
    box = (51.1, 25.1, 51.9, 25.9)

    with pytest.raises(ea_base.TransientFetchError):
        strategy.discover(definition, box)
    memo = ea_degree_named_cog.DegreeNamedCogStrategy._cell_exists_by_url
    assert _degree_cell_url(25, 51) not in memo
    # A second run re-probes (the 500 left nothing cached).
    probes_after_first = len(probed)
    with pytest.raises(ea_base.TransientFetchError):
        strategy.discover(definition, box)
    assert len(probed) > probes_after_first


def test_degree_discover_empty_url_template_returns_none(monkeypatch):
    import requests

    monkeypatch.setattr(
        ea_degree_named_cog.DegreeNamedCogStrategy, "_cell_exists_by_url", {}
    )
    probed = []
    monkeypatch.setattr(
        requests, "head", _fake_head_from_status_map({}, probed)
    )
    strategy = ea_degree_named_cog.DegreeNamedCogStrategy()
    assert (
        strategy.discover(
            _degree_definition(url_template=""), (51.1, 25.1, 51.9, 25.9)
        )
        is None
    )
    # No probe was even attempted without a URL template.
    assert probed == []


def test_degree_discover_coverage_miss_returns_none(monkeypatch):
    import requests

    monkeypatch.setattr(
        ea_degree_named_cog.DegreeNamedCogStrategy, "_cell_exists_by_url", {}
    )
    probed = []
    monkeypatch.setattr(
        requests, "head", _fake_head_from_status_map({}, probed)
    )
    strategy = ea_degree_named_cog.DegreeNamedCogStrategy()
    # A coverage_bbox that does not intersect the requested box short-circuits.
    definition = _degree_definition(coverage_bbox=(0.0, 0.0, 10.0, 10.0))
    assert (
        strategy.discover(definition, (51.1, 25.1, 51.9, 25.9)) is None
    )
    assert probed == []


@requires_gdal
def test_degree_fetch_provenance_strips_vsicurl_and_records_warp_inputs(
    tmp_path, monkeypatch
):
    import requests

    patch_inset_code(monkeypatch, "has_gdal", True)
    monkeypatch.setattr(
        ea_degree_named_cog.DegreeNamedCogStrategy, "_cell_exists_by_url", {}
    )
    # Two of the four spanned cells exist; the other two are ocean (absent).
    present = {
        _degree_cell_url(25, 51): 200,
        _degree_cell_url(24, 50): 200,
    }
    probed = []
    monkeypatch.setattr(
        requests, "head", _fake_head_from_status_map(present, probed)
    )

    warp_calls = {}

    def _fake_warp(
        vsicurl_inputs,
        bounding_box_wgs84,
        target_resolution_m,
        destination_path,
        **keyword_arguments,
    ):
        warp_calls["inputs"] = list(vsicurl_inputs)
        (west, south, east, north) = bounding_box_wgs84
        _write_constant_geotiff(
            destination_path, west, south, east, north, 10.0
        )
        return True

    patch_inset_code(
        monkeypatch, "warp_vsicurl_sources_to_geotiff", _fake_warp
    )

    strategy = ea_degree_named_cog.DegreeNamedCogStrategy()
    definition = _degree_definition()
    box = (50.5, 24.5, 51.5, 25.5)
    destination = str(tmp_path / "copernicus.tif")
    provenance = strategy.fetch(definition, box, 30.0, destination)

    assert provenance is not None
    assert provenance["provider"] == "COPERTEST"
    # source_urls are the surviving cells with the /vsicurl/ prefix stripped.
    assert set(provenance["source_urls"]) == {
        _degree_cell_url(25, 51),
        _degree_cell_url(24, 50),
    }
    assert all(
        not url.startswith("/vsicurl/") for url in provenance["source_urls"]
    )
    assert provenance["bounding_box_wgs84"] == list(box)
    # The warp core received exactly the surviving /vsicurl/ inputs.
    assert set(warp_calls["inputs"]) == {
        "/vsicurl/" + _degree_cell_url(25, 51),
        "/vsicurl/" + _degree_cell_url(24, 50),
    }
    assert os.path.isfile(destination)


# =====================================================================
# Surface-model building-footprint masking (post-fetch pass)
# =====================================================================
_MASK_PIXEL_DEGREES = 0.00027  # ~30 m at the equator; exact value unimportant
_MASK_WEST = -87.0
_MASK_NORTH = 36.0
_MASK_COLUMNS = 60
_MASK_ROWS = 60
_MASK_EAST = _MASK_WEST + _MASK_COLUMNS * _MASK_PIXEL_DEGREES
_MASK_SOUTH = _MASK_NORTH - _MASK_ROWS * _MASK_PIXEL_DEGREES
_MASK_BOX = (_MASK_WEST, _MASK_SOUTH, _MASK_EAST, _MASK_NORTH)


def _write_surface_model_with_building_bump(path):
    """~60x60, ~30 m flat 10 m ground with a 45 m building bump and a
    nodata corner far from the bump.  Returns the footprint polygon (in
    absolute lon/lat) covering the bump for the masking test to inject."""
    from shapely import geometry as shapely_geometry

    values = numpy.full((_MASK_ROWS, _MASK_COLUMNS), 10.0, dtype=numpy.float32)
    # A rectangular rooftop bump in the interior (rows/cols 25..34).
    values[25:35, 25:35] = 45.0
    # A genuine-nodata corner far from the building (rows/cols 0..7).
    values[0:8, 0:8] = -32768.0
    _write_terrain_geotiff(
        path, _MASK_WEST, _MASK_SOUTH, _MASK_EAST, _MASK_NORTH, values
    )
    longitude_min = _MASK_WEST + 25 * _MASK_PIXEL_DEGREES
    longitude_max = _MASK_WEST + 35 * _MASK_PIXEL_DEGREES
    latitude_max = _MASK_NORTH - 25 * _MASK_PIXEL_DEGREES
    latitude_min = _MASK_NORTH - 35 * _MASK_PIXEL_DEGREES
    footprint = shapely_geometry.box(
        longitude_min, latitude_min, longitude_max, latitude_max
    )
    return footprint


@requires_gdal
def test_masking_replaces_building_bump_and_preserves_ground_and_nodata(
    tmp_path, monkeypatch
):
    patch_inset_code(monkeypatch, "has_gdal", True)
    path = str(tmp_path / "surface_model.tif")
    footprint = _write_surface_model_with_building_bump(path)
    monkeypatch.setattr(
        INSETS,
        "openstreetmap_building_footprints",
        lambda bounding_box_wgs84, footprint_prefetch=None: [footprint],
    )
    # Hermetic: never scan a real X-Plane install for package footprints.
    monkeypatch.setattr(
        INSETS, "package_object_footprints", lambda box, defn: []
    )

    definition = {"code": "COPERTEST", "footprint_mask_buffer_m": 35}
    summary = INSETS.mask_building_footprints_in_surface_model(
        path, _MASK_BOX, definition
    )

    # The pass reports its work, not a skip.
    assert "skipped" not in summary
    assert summary["footprint_source"] == "OpenStreetMap building footprints"
    assert summary["footprint_count"] == 1
    assert summary["masked_pixel_count"] > 0
    assert summary["footprint_mask_buffer_m"] == 35

    dataset = gdal.Open(path)
    result = dataset.GetRasterBand(1).ReadAsArray()
    dataset = None
    # The rooftop bump was interpolated back down to the surrounding ground.
    bump = result[27:33, 27:33]
    assert numpy.all(numpy.abs(bump - 10.0) < 0.5)
    # A pixel far from the footprint is byte-for-byte the original ground.
    assert result[50, 50] == numpy.float32(10.0)
    # The genuine-nodata corner is restored verbatim (never a fill source).
    assert numpy.all(result[0:8, 0:8] == numpy.float32(-32768.0))


@requires_gdal
def test_masking_skips_when_no_footprints_and_leaves_raster_unchanged(
    tmp_path, monkeypatch
):
    patch_inset_code(monkeypatch, "has_gdal", True)
    path = str(tmp_path / "surface_model.tif")
    _write_surface_model_with_building_bump(path)
    monkeypatch.setattr(
        INSETS,
        "openstreetmap_building_footprints",
        lambda bounding_box_wgs84, footprint_prefetch=None: [],
    )
    # Hermetic: never scan a real X-Plane install for package footprints.
    monkeypatch.setattr(
        INSETS, "package_object_footprints", lambda box, defn: []
    )

    dataset = gdal.Open(path)
    before = dataset.GetRasterBand(1).ReadAsArray().copy()
    dataset = None

    # Residual structure masking OFF: with no footprints either, the
    # pass must skip and leave the raster untouched (the pre-2026-07-18
    # contract; residual masking default-ON handles the no-footprint
    # case separately — see tests/test_dsm_residual_mask.py).
    summary = INSETS.mask_building_footprints_in_surface_model(
        path, _MASK_BOX,
        {"code": "COPERTEST", INSETS.RESIDUAL_STRUCTURE_MASKING: False}
    )
    # No footprints -> an explicit skip carrying a zero count...
    assert "skipped" in summary
    assert summary["footprint_count"] == 0

    dataset = gdal.Open(path)
    after = dataset.GetRasterBand(1).ReadAsArray()
    dataset = None
    # ...and the raster is left exactly as it was fetched.
    assert numpy.array_equal(after, before)


@requires_gdal
def test_fetch_inset_runs_masking_only_when_flag_true(tmp_path, monkeypatch):
    """The dispatcher runs the masking pass and stores its summary iff the
    definition opts in, and never calls it otherwise."""
    patch_inset_code(monkeypatch, "has_gdal", True)
    mask_calls = {"count": 0}
    mask_summary = {"masked_pixel_count": 7, "footprint_count": 1}

    def _fake_mask(
        inset_path, bounding_box_wgs84, definition, footprint_prefetch=None
    ):
        mask_calls["count"] += 1
        return mask_summary

    monkeypatch.setattr(
        INSETS, "mask_building_footprints_in_surface_model", _fake_mask
    )

    class _FlagStrategy:
        def discover(self, definition, bounding_box_wgs84):
            return [{"note": "covers"}]

        def fetch(
            self,
            definition,
            bounding_box_wgs84,
            target_resolution_m,
            destination_path,
        ):
            os.makedirs(os.path.dirname(destination_path), exist_ok=True)
            with open(destination_path, "wb") as handle:
                handle.write(b"synthetic-surface-model")
            return {"provider": definition["code"]}

    monkeypatch.setitem(
        ea_registry.ACCESS_STRATEGIES, "flag_test_strategy", _FlagStrategy
    )
    box = (-1.0, -1.0, 1.0, 1.0)

    # Flag ON -> masking runs and its summary lands under the flag key.
    definition_on = {
        "code": "MASKON",
        "access_strategy": "flag_test_strategy",
        "role": ea_definitions.ROLE_AIRPORT_INSET,
        "enabled": True,
        "priority": 1.0,
        INSETS.SURFACE_MODEL_BUILDING_MASKING: True,
    }
    provenance_on = INSETS.fetch_inset(
        definition_on, box, 30.0, str(tmp_path / "on.tif")
    )
    assert provenance_on[INSETS.SURFACE_MODEL_BUILDING_MASKING] is mask_summary
    assert mask_calls["count"] == 1

    # Flag OFF -> no masking, no key, no call.
    definition_off = dict(definition_on)
    definition_off["code"] = "MASKOFF"
    definition_off[INSETS.SURFACE_MODEL_BUILDING_MASKING] = False
    provenance_off = INSETS.fetch_inset(
        definition_off, box, 30.0, str(tmp_path / "off.tif")
    )
    assert INSETS.SURFACE_MODEL_BUILDING_MASKING not in provenance_off
    assert mask_calls["count"] == 1


# =====================================================================
# The shipped COPERNICUSGLO30 definition (global surface-model fallback)
# =====================================================================
def test_copernicus_glo30_ships_with_masking_flag_and_ranks_last():
    INSETS.initialize_elevation_providers_dict()
    assert "COPERNICUSGLO30" in INSETS.elevation_providers_dict
    copernicus = INSETS.elevation_providers_dict["COPERNICUSGLO30"]
    # The surface-model masking flag parses to a real boolean True.
    assert copernicus[INSETS.SURFACE_MODEL_BUILDING_MASKING] is True
    assert copernicus["access_strategy"] == "degree_named_cog"
    assert copernicus["role"] == ea_definitions.ROLE_AIRPORT_INSET
    assert copernicus["priority"] == 1.0

    # It is the global fallback: LAST among the enabled airport_inset
    # providers in the auto ordering (every real source outranks it).
    selected = INSETS.select_provider_definitions("auto")
    codes = [definition["code"] for definition in selected]
    assert "COPERNICUSGLO30" in codes
    assert codes[-1] == "COPERNICUSGLO30"


# =====================================================================
# Distance-transform masked-hole fill (vectorized inpaint replacement)
# =====================================================================
def test_distance_transform_fill_fills_holes_from_nearest_ground():
    """Every masked (non-source) cell takes a nearest-ground value; the
    trusted-ground (source) cells stay byte-identical."""
    values = numpy.array(
        [
            [10.0, 10.0, 10.0, 10.0, 10.0],
            [10.0, 999.0, 999.0, 999.0, 10.0],
            [10.0, 999.0, 999.0, 999.0, 10.0],
            [10.0, 10.0, 10.0, 10.0, 10.0],
        ]
    )
    source_mask = values == 10.0  # the ring of ground; the 999 block is holes
    filled = INSETS._fill_masked_by_distance_transform(
        values, source_mask, smoothing_iterations=0
    )
    # No sentinel/rooftop value survives anywhere.
    assert not numpy.any(filled == 999.0)
    # Holes are filled from the surrounding ground (all 10.0 here).
    assert numpy.allclose(filled[~source_mask], 10.0)
    # Source cells are untouched, exactly.
    assert numpy.array_equal(filled[source_mask], values[source_mask])


def test_distance_transform_fill_is_deterministic():
    rng = numpy.random.default_rng(1234)
    values = rng.normal(size=(37, 41)) * 5.0 + 100.0
    source_mask = rng.random((37, 41)) > 0.3  # ~70% ground, 30% holes
    first = INSETS._fill_masked_by_distance_transform(
        values, source_mask, smoothing_iterations=2
    )
    second = INSETS._fill_masked_by_distance_transform(
        values, source_mask, smoothing_iterations=2
    )
    # Bit-for-bit identical across repeated runs (no order/thread dependence).
    assert numpy.array_equal(first, second)


def test_distance_transform_fill_preserves_source_cells_with_smoothing():
    """Smoothing passes never modify a single source (unmasked) cell."""
    rng = numpy.random.default_rng(7)
    values = rng.normal(size=(25, 25)) + 50.0
    source_mask = numpy.ones((25, 25), dtype=bool)
    source_mask[8:16, 8:16] = False  # a central hole
    filled = INSETS._fill_masked_by_distance_transform(
        values, source_mask, smoothing_iterations=5
    )
    assert numpy.array_equal(filled[source_mask], values[source_mask])


def test_distance_transform_fill_stays_within_ground_range():
    """A nearest-ground fill never overshoots the surrounding ground values
    (no ringing / no rooftop leakage), even on a sloped ground."""
    # Ground is a smooth ramp; a rectangular hole sits in the middle.
    yy, xx = numpy.mgrid[0:30, 0:30]
    values = 100.0 + 0.5 * xx + 0.3 * yy
    values_with_holes = values.copy()
    source_mask = numpy.ones((30, 30), dtype=bool)
    source_mask[10:20, 10:20] = False
    values_with_holes[~source_mask] = 5000.0  # rooftop contamination
    filled = INSETS._fill_masked_by_distance_transform(
        values_with_holes, source_mask, smoothing_iterations=2
    )
    ground_min = values[source_mask].min()
    ground_max = values[source_mask].max()
    filled_holes = filled[~source_mask]
    assert filled_holes.min() >= ground_min - 1e-9
    assert filled_holes.max() <= ground_max + 1e-9


def test_distance_transform_fill_no_sources_returns_unchanged():
    values = numpy.array([[1.0, 2.0], [3.0, 4.0]])
    source_mask = numpy.zeros((2, 2), dtype=bool)  # nothing trusted
    filled = INSETS._fill_masked_by_distance_transform(
        values, source_mask, smoothing_iterations=2
    )
    assert numpy.array_equal(filled, values)


def test_inset_fill_method_env_gate(monkeypatch):
    monkeypatch.delenv("O4_INSET_FILL_METHOD", raising=False)
    assert (
        INSETS._inset_fill_method()
        == INSETS.INSET_FILL_METHOD_DISTANCE_TRANSFORM
    )
    monkeypatch.setenv("O4_INSET_FILL_METHOD", "gdal_fillnodata")
    assert INSETS._inset_fill_method() == INSETS.INSET_FILL_METHOD_LEGACY
    monkeypatch.setenv("O4_INSET_FILL_METHOD", "distance_transform")
    assert (
        INSETS._inset_fill_method()
        == INSETS.INSET_FILL_METHOD_DISTANCE_TRANSFORM
    )


def test_collect_footprints_is_source_agnostic_union(monkeypatch):
    """The mask sourcing is a package + OSM union; today package is empty
    so the union is exactly the OSM set (behaviour preserved), but the
    collector shape supports the union without touching the fill."""
    sentinel_osm = ["osm-polygon-a", "osm-polygon-b"]
    monkeypatch.setattr(
        INSETS, "openstreetmap_building_footprints",
        lambda box, footprint_prefetch=None: list(sentinel_osm),
    )
    monkeypatch.setattr(
        INSETS, "package_object_footprints", lambda box, defn: [],
    )
    footprints, label = INSETS._collect_inset_building_footprints(
        (0.0, 0.0, 1.0, 1.0), {"code": "X"}
    )
    assert footprints == sentinel_osm
    assert "OpenStreetMap" in label

    # With a package source present, the union carries both and labels it.
    monkeypatch.setattr(
        INSETS, "package_object_footprints",
        lambda box, defn: ["pkg-1"],
    )
    footprints, label = INSETS._collect_inset_building_footprints(
        (0.0, 0.0, 1.0, 1.0), {"code": "X"}
    )
    assert footprints == ["pkg-1"] + sentinel_osm
    assert "package" in label and "OpenStreetMap" in label


# =====================================================================
# Package (installed airport scenery) object-footprint sourcing
# =====================================================================
# A box strictly inside tile (+35, -087): group +30-090.
_PACK_BOX = (-86.98, 35.90, -86.94, 35.94)
_PACK_TILE_DSF = os.path.join("+30-090", "+35-087.dsf")


def _write_fake_custom_scenery(root):
    """A fake X-Plane root exercising every pack-scan filter.

    ``Test Airport``: an enabled airport pack (apt.dat + tile DSF) -- the
    one the scan must select.  ``Disabled Airport``: identical but marked
    SCENERY_PACK_DISABLED.  ``Ortho Tiles``: a tile DSF but no apt.dat
    (not an airport pack).  ``Global Airports``: excluded by name.
    """
    custom_scenery = os.path.join(root, "Custom Scenery")
    for pack_name in (
        "Test Airport",
        "Disabled Airport",
        "Ortho Tiles",
        "Global Airports",
    ):
        nav_data = os.path.join(custom_scenery, pack_name, "Earth nav data")
        os.makedirs(os.path.dirname(os.path.join(nav_data, _PACK_TILE_DSF)))
        with open(os.path.join(nav_data, _PACK_TILE_DSF), "w", encoding="utf-8", newline="") as handle:
            handle.write("")
        if pack_name != "Ortho Tiles":
            with open(os.path.join(nav_data, "apt.dat"), "w", encoding="utf-8", newline="") as handle:
                handle.write("")
    with open(
        os.path.join(custom_scenery, "scenery_packs.ini"), "w", encoding="utf-8", newline=""
    ) as handle:
        handle.write(
            "I\n1000 Version\nSCENERY\n\n"
            "SCENERY_PACK Custom Scenery/Test Airport/\n"
            "SCENERY_PACK_DISABLED Custom Scenery/Disabled Airport/\n"
        )
    return custom_scenery


def _configuration_module(monkeypatch, **attributes):
    """Install a stand-in ``O4_Config_Utils`` for the sys.modules idiom."""
    import sys
    import types

    values = {"cifp_data_path": "", "custom_scenery_dir": ""}
    values.update(attributes)
    module = types.SimpleNamespace(**values)
    monkeypatch.setitem(sys.modules, "O4_Config_Utils", module)
    return module


def test_airport_pack_scan_selects_enabled_airport_packs(tmp_path):
    root = str(tmp_path / "X-Plane 12")
    _write_fake_custom_scenery(root)
    dsf_paths = INSETS._airport_pack_dsf_paths(root, _PACK_BOX)
    assert dsf_paths == [
        os.path.join(
            root, "Custom Scenery", "Test Airport", "Earth nav data",
            _PACK_TILE_DSF,
        )
    ]


def test_dsf_tile_enumeration_covers_corner_straddling_boxes():
    assert INSETS._dsf_tile_coordinates_for_bounding_box(_PACK_BOX) == [
        (35, -87)
    ]
    # A box across a tile corner touches all four tiles.
    corner_box = (-87.01, 35.99, -86.99, 36.01)
    assert sorted(
        INSETS._dsf_tile_coordinates_for_bounding_box(corner_box)
    ) == [(35, -88), (35, -87), (36, -88), (36, -87)]


def test_xplane_root_resolution_prefers_cifp_then_custom_scenery(
    tmp_path, monkeypatch
):
    root = str(tmp_path / "X-Plane 12")
    os.makedirs(os.path.join(root, "Custom Scenery"))
    cifp_directory = os.path.join(root, "Custom Data", "CIFP")
    os.makedirs(cifp_directory)
    # CIFP inside the install wins.
    _configuration_module(monkeypatch, cifp_data_path=cifp_directory)
    assert INSETS._xplane_root_for_package_footprints() == root
    # A CIFP folder outside any install (no Custom Scenery two levels up,
    # e.g. a Navigraph download) falls through to custom_scenery_dir.
    navigraph_directory = str(tmp_path / "Navigraph" / "CIFP")
    os.makedirs(navigraph_directory)
    _configuration_module(
        monkeypatch,
        cifp_data_path=navigraph_directory,
        custom_scenery_dir=os.path.join(root, "Custom Scenery"),
    )
    assert INSETS._xplane_root_for_package_footprints() == root
    # No configuration at all: no root.
    _configuration_module(monkeypatch)
    assert INSETS._xplane_root_for_package_footprints() is None


def test_package_footprints_read_pack_objects_and_clip_to_box(
    tmp_path, monkeypatch
):
    from shapely.geometry import Polygon

    from auto_patch import dsf_reader

    root = str(tmp_path / "X-Plane 12")
    _write_fake_custom_scenery(root)
    _configuration_module(
        monkeypatch, custom_scenery_dir=os.path.join(root, "Custom Scenery")
    )
    inside_ring = [
        (-86.961, 35.920), (-86.959, 35.920),
        (-86.959, 35.922), (-86.961, 35.922),
    ]
    outside_ring = [
        (-87.500, 35.500), (-87.499, 35.500),
        (-87.499, 35.501), (-87.500, 35.501),
    ]
    read_paths = []

    def _fake_read(dsf_path, cache_dir=None, xplane_root=None):
        read_paths.append((dsf_path, xplane_root))
        return [
            (inside_ring, [], "object"),
            (outside_ring, [], "object"),
            ([], [], "object"),  # degenerate ring: skipped, never raises
        ]

    monkeypatch.setattr(dsf_reader, "read_dsf_object_buildings", _fake_read)
    footprints = INSETS.package_object_footprints(_PACK_BOX, {"code": "X"})
    # Only the enabled airport pack was read, with the resolved root.
    assert read_paths == [
        (
            os.path.join(
                root, "Custom Scenery", "Test Airport", "Earth nav data",
                _PACK_TILE_DSF,
            ),
            root,
        )
    ]
    # Only the in-box footprint survives, as a plain lon/lat polygon.
    assert len(footprints) == 1
    assert footprints[0].equals(Polygon(inside_ring))


def test_package_footprints_disabled_by_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("O4_INSET_PACKAGE_FOOTPRINTS", "0")

    def _must_not_run():
        raise AssertionError("root resolution ran despite the kill switch")

    monkeypatch.setattr(
        INSETS, "_xplane_root_for_package_footprints", _must_not_run
    )
    assert INSETS.package_object_footprints(_PACK_BOX, {"code": "X"}) == []


def test_package_footprints_never_fail_the_fetch(tmp_path, monkeypatch):
    # No configured root: empty, no exception.
    _configuration_module(monkeypatch)
    assert INSETS.package_object_footprints(_PACK_BOX, {"code": "X"}) == []
    # Configured root but the DSF reader blows up: the pack is skipped.
    from auto_patch import dsf_reader

    root = str(tmp_path / "X-Plane 12")
    _write_fake_custom_scenery(root)
    _configuration_module(
        monkeypatch, custom_scenery_dir=os.path.join(root, "Custom Scenery")
    )

    def _broken_read(dsf_path, cache_dir=None, xplane_root=None):
        raise RuntimeError("corrupt DSF")

    monkeypatch.setattr(dsf_reader, "read_dsf_object_buildings", _broken_read)
    assert INSETS.package_object_footprints(_PACK_BOX, {"code": "X"}) == []
    # Even the pack scan itself failing degrades to empty.
    def _broken_scan(xplane_root, bounding_box_wgs84):
        raise OSError("unreadable Custom Scenery")

    monkeypatch.setattr(INSETS, "_airport_pack_dsf_paths", _broken_scan)
    assert INSETS.package_object_footprints(_PACK_BOX, {"code": "X"}) == []


# =====================================================================
# Tile-level building-footprint prefetch (one extract pass per tile)
# =====================================================================
def _shapely_box(west, south, east, north):
    from shapely.geometry import box as box_geometry

    return box_geometry(west, south, east, north)


def test_prefetch_loads_once_and_clips_per_airport(monkeypatch):
    """Two airports' queries share ONE extract pass carrying BOTH boxes
    (never their bounding rectangle), and each query gets only its own
    box's footprints back."""
    load_calls = {"count": 0, "boxes": None}
    building_a = _shapely_box(0.40, 10.40, 0.45, 10.45)  # inside box A
    building_b = _shapely_box(2.40, 12.40, 2.45, 12.45)  # inside box B
    between = _shapely_box(1.50, 11.50, 1.55, 11.55)  # in neither box

    def _fake_load(osm_layer, boxes):
        load_calls["count"] += 1
        load_calls["boxes"] = boxes
        return True

    monkeypatch.setattr(
        INSETS, "_load_building_layer_from_extracts", _fake_load
    )
    monkeypatch.setattr(
        INSETS,
        "_building_footprint_polygons_from_layer",
        lambda osm_layer: [building_a, building_b, between],
    )
    box_a = (0.0, 10.0, 1.0, 11.0)  # (west, south, east, north)
    box_b = (2.0, 12.0, 3.0, 13.0)
    prefetch = INSETS.TileBuildingFootprintPrefetch([box_a, box_b])
    # Lazy: constructing the prefetch reads nothing.
    assert load_calls["count"] == 0

    assert prefetch.footprints_intersecting_box(box_a) == [building_a]
    assert prefetch.footprints_intersecting_box(box_b) == [building_b]
    # ONE extract pass served both airports...
    assert load_calls["count"] == 1
    # ...and it carried BOTH boxes, in the extracts backend's
    # (south, west, north, east) order.
    assert load_calls["boxes"] == [
        (10.0, 0.0, 11.0, 1.0),
        (12.0, 2.0, 13.0, 3.0),
    ]


def test_prefetch_uncovered_box_answers_none_without_loading(monkeypatch):
    def _must_not_load(osm_layer, boxes):
        raise AssertionError("an uncovered box must never trigger a load")

    monkeypatch.setattr(
        INSETS, "_load_building_layer_from_extracts", _must_not_load
    )
    prefetch = INSETS.TileBuildingFootprintPrefetch([(0.0, 10.0, 1.0, 11.0)])
    assert prefetch.footprints_intersecting_box((5.0, 5.0, 6.0, 6.0)) is None


def test_prefetch_failure_falls_back_to_per_box_path(monkeypatch):
    """When the extracts cannot serve the batched request, the per-box
    path (extracts, then Overpass) runs exactly as without a prefetch."""
    import O4_OSM_Utils as OSM

    monkeypatch.setattr(
        INSETS,
        "_load_building_layer_from_extracts",
        lambda osm_layer, boxes: False,
    )
    per_box_queries = {"count": 0}

    def _fake_overpass_query(statements, bbox, osm_layer):
        per_box_queries["count"] += 1
        return True

    monkeypatch.setattr(OSM, "OSM_query_to_OSM_layer", _fake_overpass_query)
    sentinel = [_shapely_box(0.4, 10.4, 0.5, 10.5)]
    monkeypatch.setattr(
        INSETS,
        "_building_footprint_polygons_from_layer",
        lambda osm_layer: list(sentinel),
    )
    box = (0.0, 10.0, 1.0, 11.0)
    prefetch = INSETS.TileBuildingFootprintPrefetch([box])
    result = INSETS.openstreetmap_building_footprints(
        box, footprint_prefetch=prefetch
    )
    assert result == sentinel
    assert per_box_queries["count"] == 1


def test_prefetch_serves_and_per_box_path_never_runs(monkeypatch):
    """A served prefetch answer bypasses the per-box fetch entirely."""
    import O4_OSM_Utils as OSM

    building = _shapely_box(0.40, 10.40, 0.45, 10.45)
    monkeypatch.setattr(
        INSETS,
        "_load_building_layer_from_extracts",
        lambda osm_layer, boxes: True,
    )
    monkeypatch.setattr(
        INSETS,
        "_building_footprint_polygons_from_layer",
        lambda osm_layer: [building],
    )

    def _must_not_query(statements, bbox, osm_layer):
        raise AssertionError("per-box Overpass must not run")

    monkeypatch.setattr(OSM, "OSM_query_to_OSM_layer", _must_not_query)
    box = (0.0, 10.0, 1.0, 11.0)
    prefetch = INSETS.TileBuildingFootprintPrefetch([box])
    result = INSETS.openstreetmap_building_footprints(
        box, footprint_prefetch=prefetch
    )
    assert result == [building]


@requires_gdal
def test_ensure_airport_insets_threads_one_prefetch_to_masking(
    tmp_path, monkeypatch
):
    """The orchestration hands the SAME tile-level prefetch (carrying
    every airport's box) to each airport's masking pass."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    seen_prefetches = []

    def _fake_mask(
        inset_path, bounding_box_wgs84, definition, footprint_prefetch=None
    ):
        seen_prefetches.append(footprint_prefetch)
        return {"masked_pixel_count": 0, "footprint_count": 0}

    monkeypatch.setattr(
        INSETS, "mask_building_footprints_in_surface_model", _fake_mask
    )

    @ea_registry.register_access_strategy("prefetch_thread_test_strategy")
    class _Strategy:
        def discover(self, definition, bounding_box_wgs84):
            return [{"note": "covers"}]

        def fetch(
            self,
            definition,
            bounding_box_wgs84,
            target_resolution_m,
            destination_path,
        ):
            os.makedirs(os.path.dirname(destination_path), exist_ok=True)
            with open(destination_path, "wb") as handle:
                handle.write(b"synthetic-surface-model")
            return {"provider": definition["code"]}

    try:
        definition = {
            "code": "PREFTEST",
            "access_strategy": "prefetch_thread_test_strategy",
            "role": ea_definitions.ROLE_AIRPORT_INSET,
            "enabled": True,
            "priority": 1.0,
            INSETS.SURFACE_MODEL_BUILDING_MASKING: True,
        }
        boxes = {
            "AAAA": (0.0, 10.0, 1.0, 11.0),
            "BBBB": (2.0, 12.0, 3.0, 13.0),
        }
        INSETS.ensure_airport_insets(10, 0, boxes, [definition], 3.0)
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("prefetch_thread_test_strategy", None)

    assert len(seen_prefetches) == 2
    assert all(
        isinstance(prefetch, INSETS.TileBuildingFootprintPrefetch)
        for prefetch in seen_prefetches
    )
    # ONE shared prefetch, carrying both airports' boxes.
    assert seen_prefetches[0] is seen_prefetches[1]
    assert sorted(seen_prefetches[0]._boxes) == [
        (0.0, 10.0, 1.0, 11.0),
        (2.0, 12.0, 3.0, 13.0),
    ]


def test_rescale_wms_tile_url_requests_target_resolution():
    from elevation_access.strategies.wfs_tile_index import _rescale_wms_tile_url

    definition = {"native_resolution_m": 0.5}
    url = ("https://data.geopf.fr/wms-r?SERVICE=WMS&REQUEST=GetMap"
           "&CRS=EPSG:2154&BBOX=567999.75,6282000.25,568999.75,6283000.25"
           "&WIDTH=2000&HEIGHT=2000&FORMAT=image/geotiff&FILENAME=t.tif")
    rescaled = _rescale_wms_tile_url(url, definition, 3.0)
    assert "WIDTH=333" in rescaled and "HEIGHT=333" in rescaled
    assert "FILENAME=t.tif" in rescaled
    # Target at/below native: untouched.
    assert _rescale_wms_tile_url(url, definition, 0.5) == url
    # Geographic-degree bbox: extents are not metres — untouched.
    geographic = url.replace(
        "BBOX=567999.75,6282000.25,568999.75,6283000.25",
        "BBOX=1.35,43.62,1.36,43.63")
    assert _rescale_wms_tile_url(geographic, definition, 3.0) == geographic
    # Non-WMS URL shape: untouched.
    plain = "https://example.com/tiles/t.tif"
    assert _rescale_wms_tile_url(plain, definition, 3.0) == plain


def test_wcs_kvp_requests_target_resolution_pixels():
    from elevation_access.strategies.wcs_kvp import WcsKvpStrategy

    definition = {
        "source_epsg": "4326",
        "native_resolution_m": "1.0",
        "wcs_getcoverage_template": (
            "https://example/wcs?bbox={xmin},{ymin},{xmax},{ymax}"
            "&w={width}&h={height}"),
    }
    strategy = WcsKvpStrategy()
    box = (0.0, 0.0, 0.01, 0.01)
    native_url = strategy._request_url(definition, box)
    coarse_url = strategy._request_url(definition, box,
                                       target_resolution_m=3.0)
    def pixels(url):
        import re
        return int(re.search(r"w=(\d+)", url).group(1))
    assert pixels(coarse_url) < pixels(native_url)
    assert pixels(native_url) // pixels(coarse_url) == 3
    # A target finer than native never upsizes the request.
    fine_url = strategy._request_url(definition, box,
                                     target_resolution_m=0.5)
    assert fine_url == native_url


def test_france1m_is_the_rge_alti_fallback_getmap():
    """#1217: RGE ALTI 1 m backs FRANCE50CM up in France, as a WMS
    GetMap tiled to the server's 5010 px MaxWidth (no network)."""
    pytest.importorskip("osgeo.gdal")  # the warp needs GDAL; CI's mac/linux legs drop it
    import re
    from elevation_access.strategies.wcs_kvp import WcsKvpStrategy

    parsed = INSETS.initialize_elevation_providers_dict(
        _SHIPPED_PROVIDERS_DIR
    )
    rge, lidar = parsed["FRANCE1M"], parsed["FRANCE50CM"]
    assert rge["country"] == lidar["country"] == "FRA"
    assert float(rge["priority"]) < float(lidar["priority"])
    box = (2.50, 48.98, 2.62, 49.03)  # ~9 x 5.5 km
    assert ea_definitions._coverage_bbox_intersects(rge, box)
    urls = WcsKvpStrategy()._request_urls(rge, box)
    assert all("REQUEST=GetMap" in u and "FORMAT=image/geotiff" in u
               for u in urls)
    def size(url):
        return tuple(int(re.search(key + r"=(\d+)", url).group(1))
                     for key in ("WIDTH", "HEIGHT"))
    def bbox(url):
        return [float(v) for v in
                re.search(r"BBOX=([^&]+)", url).group(1).split(",")]
    # Tiled at the native 1 m, every request within MaxWidth/MaxHeight,
    # pixels exactly 1 m: nothing is silently coarsened.
    assert len(urls) > 1
    for url in urls:
        (w, h), (x0, y0, x1, y1) = size(url), bbox(url)
        assert 0 < w <= 5010 and 0 < h <= 5010
        assert abs((x1 - x0) / w - 1.0) < 1e-3
        assert abs((y1 - y0) / h - 1.0) < 1e-3
    # A 4 m target needs one request.
    assert len(WcsKvpStrategy()._request_urls(
        rge, box, target_resolution_m=4.0)) == 1


@requires_gdal
def test_zero_byte_cached_inset_is_swept_and_refetched(tmp_path, monkeypatch):
    """A hard-killed fetch's 0-byte relic (2026-07-23: LSZC_italy10m.tif)
    is deleted at pass start — index record scrubbed — and the provider
    refetches instead of blessing the poison as a valid cache."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_calls = []
    _register_box_recording_strategy("box_sweep_strategy", fetch_calls)
    try:
        definition = _box_definition("BOXSWEEP", "box_sweep_strategy")
        destination = FNAMES.airport_inset_dem(60, -136, "CYXY", "BOXSWEEP")

        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX]

        # Kill the cache the way a dead process does: file truncated to
        # nothing, provenance sidecar and index record still in place.
        with open(destination, "wb"):
            pass
        assert INSETS.list_cached_inset_dems(60, -136) == []

        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert fetch_calls == [_SMALL_BOX, _SMALL_BOX]
        with open(destination, "rb") as handle:
            assert handle.read() == repr(_SMALL_BOX).encode()
        assert INSETS.list_cached_inset_dems(60, -136) == [destination]
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("box_sweep_strategy", None)


# =====================================================================
# DISCOVERY OUTAGES ARE NOT NO-COVERAGE ANSWERS (small-queue spec SQ3)
# =====================================================================
#
# The defect: every HTTP ``discover()`` answered ``None`` for a timeout, a
# 503/504 and an error page, and ``None`` is the module's DURABLE
# "no coverage here" answer -- so one outage wrote a permanent negative
# into index.json and no later run re-queried the provider.  The law:
# a failure that says nothing about coverage RAISES TransientFetchError;
# only a real answer (a 4xx about this request, or a successful response
# with no usable items) stays ``None``.
def _fake_response(status_code=200, payload=None, body_is_json=True):
    """A requests-shaped response object (no network, no requests import)."""
    import types

    def _json():
        if not body_is_json:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return payload if payload is not None else {}

    return types.SimpleNamespace(status_code=status_code, json=_json)


def test_discovery_status_classifier_splits_transient_from_durable():
    transient = ea_discovery.discovery_status_is_transient
    # Says nothing about coverage: the server broke, or told us to wait.
    for status in (500, 502, 503, 504, 429):
        assert transient(status) is True, status
    # The server ANSWERED about this request: durable.
    for status in (200, 204, 400, 401, 403, 404, 410, 418):
        assert transient(status) is False, status


def test_discovery_json_payload_classifies_every_shape():
    payload = ea_discovery.discovery_json_payload
    # A real answer comes back as the parsed body.
    assert payload(_fake_response(200, {"items": []}), "probe") == {
        "items": []
    }
    # 5xx / 429 -> transient.
    for status in (500, 503, 504, 429):
        with pytest.raises(ea_base.TransientFetchError):
            payload(_fake_response(status), "probe")
    # 404 / 410 -> durable no-coverage.
    for status in (404, 410):
        assert payload(_fake_response(status), "probe") is None
    # Any other 4xx is a REFUSED query (#1328): a provider error, never
    # no-coverage.
    for status in (400, 401, 403, 405):
        with pytest.raises(ea_base.ProviderQueryError) as raised:
            payload(_fake_response(status), "probe")
        assert raised.value.status == status
        assert isinstance(raised.value, ea_base.ProviderUnavailable)
    # An error page served with a 200 is an outage artefact, not a catalog.
    with pytest.raises(ea_base.TransientFetchError):
        payload(_fake_response(200, body_is_json=False), "probe")


def _tnm_definition():
    return {
        "code": "USGS3DEP",
        "access_strategy": "tnm_cog",
        "discovery_url_template": "https://tnm.test/search?bbox={west}",
    }


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
def test_tnm_discovery_server_failure_raises_transient(monkeypatch, status):
    import requests

    monkeypatch.setattr(
        requests, "get", lambda url, timeout=None: _fake_response(status)
    )
    strategy = ea_registry.ACCESS_STRATEGIES["tnm_cog"]()
    with pytest.raises(ea_base.TransientFetchError):
        strategy.discover(_tnm_definition(), (-95.0, 39.7, -94.9, 39.8))


def test_tnm_discovery_transport_failure_raises_transient(monkeypatch):
    import requests

    def _boom(url, timeout=None):
        raise OSError("Operation timed out after 30000 milliseconds")

    monkeypatch.setattr(requests, "get", _boom)
    strategy = ea_registry.ACCESS_STRATEGIES["tnm_cog"]()
    with pytest.raises(ea_base.TransientFetchError):
        strategy.discover(_tnm_definition(), (-95.0, 39.7, -94.9, 39.8))


def test_tnm_discovery_non_json_body_raises_transient(monkeypatch):
    import requests

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, timeout=None: _fake_response(200, body_is_json=False),
    )
    strategy = ea_registry.ACCESS_STRATEGIES["tnm_cog"]()
    with pytest.raises(ea_base.TransientFetchError):
        strategy.discover(_tnm_definition(), (-95.0, 39.7, -94.9, 39.8))


def test_tnm_discovery_empty_catalog_stays_durable_none(monkeypatch):
    """The ONE durable negative: the provider answered, with no data."""
    import requests

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, timeout=None: _fake_response(200, {"items": []}),
    )
    strategy = ea_registry.ACCESS_STRATEGIES["tnm_cog"]()
    assert (
        strategy.discover(_tnm_definition(), (-95.0, 39.7, -94.9, 39.8))
        is None
    )


def test_tnm_discovery_404_stays_durable_none(monkeypatch):
    import requests

    monkeypatch.setattr(
        requests, "get", lambda url, timeout=None: _fake_response(404)
    )
    strategy = ea_registry.ACCESS_STRATEGIES["tnm_cog"]()
    assert (
        strategy.discover(_tnm_definition(), (-95.0, 39.7, -94.9, 39.8))
        is None
    )


# =====================================================================
# A 200 IS NOT AN ANSWER ABOUT COVERAGE (KPHX, 2026-09-15)
# =====================================================================
#
# The measured defect: while TNM answered 504 for 28 of 48 discovery
# requests across the owner's +33-113 / +33-112 build, it answered the
# other 20 with an HTTP 200 whose body was JSON but was NOT a product
# listing.  ``payload.get("items") or []`` read each of those as a
# complete "zero products here" catalog, ``discover`` returned ``None``
# with no log line at all, and ``ensure_airport_insets`` wrote a DURABLE
# ``USGS3DEP: no-coverage`` -- KPHX among them, where TNM in fact
# publishes four 1 m products (AZ_MaricopaPinal_2020_B20).  The bytes
# below are the response classes; none of these tests touch a network.
_KPHX_BOX = (-112.0554376825878, 33.40368279431761,
             -111.9586439174122, 33.46186130568239)


def _fake_byte_response(status_code, body):
    """A requests-shaped response over FIXTURE BYTES (json parsed here)."""
    import types

    def _json():
        return json.loads(body.decode("utf-8"))

    return types.SimpleNamespace(status_code=status_code, json=_json)


def _tnm_discover_with_body(monkeypatch, body, status_code=200):
    import requests

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, timeout=None: _fake_byte_response(status_code, body),
    )
    strategy = ea_registry.ACCESS_STRATEGIES["tnm_cog"]()
    return strategy.discover(_tnm_definition(), _KPHX_BOX)


@pytest.mark.parametrize(
    "body",
    [
        # The gateway's own error envelope, served with a 200.
        b'{"message": "Internal Server Error"}',
        # A listing that reports its failure inside the 200.
        b'{"total": 0, "items": [], "errors": "backend request timed out"}',
        # A truncated listing: it says there are products and lists none.
        b'{"total": 4, "items": []}',
        # Not a mapping at all.
        b'["Service Unavailable"]',
        # Products with no download URL: a listing that lost its fields.
        b'{"total": 1, "items": [{"title": "AZ_MaricopaPinal_2020_B20"}]}',
    ],
)
def test_tnm_degraded_200_body_is_transient_not_no_coverage(
    monkeypatch, body
):
    """None of these may become a durable negative for KPHX."""
    with pytest.raises(ea_base.TransientFetchError):
        _tnm_discover_with_body(monkeypatch, body)


def test_tnm_complete_empty_listing_is_still_no_coverage(monkeypatch):
    """CONTROL: a genuine, well-formed zero-products answer is durable."""
    assert _tnm_discover_with_body(
        monkeypatch, b'{"total": 0, "items": []}'
    ) is None


def test_tnm_complete_listing_with_products_is_discovered(monkeypatch):
    """CONTROL: the real shape still parses into sources."""
    body = json.dumps(
        {
            "total": 1,
            "items": [
                {
                    "title": "USGS 1 Meter x40y370 AZ_MaricopaPinal_2020_B20",
                    "sourceId": "abc",
                    "publicationDate": "2020-01-01",
                    "downloadURL": "https://prd-tnm.test/x40y370.tif",
                }
            ],
        }
    ).encode("utf-8")
    sources = _tnm_discover_with_body(monkeypatch, body)
    assert [source["download_url"] for source in sources] == [
        "https://prd-tnm.test/x40y370.tif"
    ]


@requires_gdal
def test_degraded_tnm_200_leaves_the_index_record_absent(
    tmp_path, monkeypatch
):
    """The index-level twin: nothing durable is written, so the next run
    asks again (the +33-113 record carried ``USGS3DEP: no-coverage``)."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))

    class _DiscoveryOnlyTnm:
        """tnm_cog's discovery, with the warp cut off after it."""

        supports_wide_area = True

        def discover(self, definition, bounding_box_wgs84):
            return ea_registry.ACCESS_STRATEGIES["tnm_cog"]().discover(
                definition, bounding_box_wgs84
            )

        def fetch(self, definition, bounding_box_wgs84,
                  target_resolution_m, destination_path):
            sources = self.discover(definition, bounding_box_wgs84)
            if not sources:
                return None
            raise AssertionError("the fixture never reaches a warp")

    ea_registry.ACCESS_STRATEGIES["tnm_cog_discovery_only"] = _DiscoveryOnlyTnm
    try:
        definition = dict(
            _box_definition("USGS3DEP", "tnm_cog_discovery_only"),
            discovery_url_template="https://tnm.test/search?bbox={west}",
        )
        import requests

        monkeypatch.setattr(
            requests,
            "get",
            lambda url, timeout=None: _fake_byte_response(
                200, b'{"message": "Internal Server Error"}'
            ),
        )
        index = INSETS.ensure_airport_insets(
            33, -113, {"KPHX": _KPHX_BOX}, [definition], 3.0
        )
        assert "USGS3DEP" not in index["KPHX"]
        # The envelope is a SERVER's refusal: the provider rests a day.
        from elevation_access import refusal_rest as ea_refusal_rest
        assert ea_refusal_rest.resting_refusal("USGS3DEP") is not None
        ea_refusal_rest._STORE.memory.clear()

        # CONTROL: the well-formed empty answer DOES record no-coverage.
        monkeypatch.setattr(
            requests,
            "get",
            lambda url, timeout=None: _fake_byte_response(
                200, b'{"total": 0, "items": []}'
            ),
        )
        index = INSETS.ensure_airport_insets(
            33, -113, {"KPHX": _KPHX_BOX}, [definition], 3.0
        )
        assert index["KPHX"]["USGS3DEP"] == INSETS.NO_COVERAGE
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("tnm_cog_discovery_only", None)


def _wfs_definition():
    return {
        "code": "WFSTEST",
        "access_strategy": "wfs_tile_index",
        "wfs_service_url": "https://wfs.test/geoplateforme",
        "wfs_type_name": "lidar:tiles",
        "url_property": "url",
    }


@pytest.mark.parametrize("status", [503, 429])
def test_wfs_tile_index_server_failure_raises_transient(monkeypatch, status):
    import requests

    monkeypatch.setattr(
        requests, "get", lambda url, timeout=None: _fake_response(status)
    )
    strategy = ea_registry.ACCESS_STRATEGIES["wfs_tile_index"]()
    with pytest.raises(ea_base.TransientFetchError):
        strategy.discover(_wfs_definition(), (6.0, 46.2, 6.1, 46.3))


def test_wfs_tile_index_non_json_raises_transient(monkeypatch):
    import requests

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, timeout=None: _fake_response(200, body_is_json=False),
    )
    strategy = ea_registry.ACCESS_STRATEGIES["wfs_tile_index"]()
    with pytest.raises(ea_base.TransientFetchError):
        strategy.discover(_wfs_definition(), (6.0, 46.2, 6.1, 46.3))


def test_wfs_tile_index_empty_feature_set_stays_durable_none(monkeypatch):
    import requests

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, timeout=None: _fake_response(200, {"features": []}),
    )
    strategy = ea_registry.ACCESS_STRATEGIES["wfs_tile_index"]()
    assert strategy.discover(_wfs_definition(), (6.0, 46.2, 6.1, 46.3)) is None


@requires_gdal
def test_transient_discovery_failure_is_not_cached_as_negative(
    tmp_path, monkeypatch
):
    """THE CALLER-LEVEL PROOF: a raise from DISCOVERY records nothing.

    ``ensure_airport_insets`` writes a durable ``no-coverage`` for a
    returned ``None``; a raised failure must leave the record untouched so
    the next run re-queries.  This is the whole point of the change --
    the classifier is only correct if the layer above honours it.
    """
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    discover_calls = {"count": 0}

    @ea_registry.register_access_strategy("transient_discovery_strategy")
    class _TransientDiscoveryStrategy:
        def discover(self, definition, bounding_box_wgs84):
            discover_calls["count"] += 1
            ea_discovery.raise_transient_discovery_failure(
                "test discovery request", "status 504"
            )

        def fetch(self, definition, bbox, resolution_m, destination_path):
            return self.discover(definition, bbox)

    try:
        definition = {
            "code": "OUTAGE",
            "access_strategy": "transient_discovery_strategy",
            "role": ea_definitions.ROLE_AIRPORT_INSET,
            "enabled": True,
            "priority": 1.0,
        }
        boxes = {"KSTJ": (-94.95, 39.74, -94.87, 39.80)}

        first = INSETS.ensure_airport_insets(39, -95, boxes, [definition], 3.0)
        assert first["KSTJ"].get("OUTAGE") is None
        assert first["KSTJ"].get("OUTAGE") != INSETS.NO_COVERAGE
        assert discover_calls["count"] == 1

        # The next run asks again — a durable negative would have blocked it.
        INSETS.ensure_airport_insets(39, -95, boxes, [definition], 3.0)
        assert discover_calls["count"] == 2
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("transient_discovery_strategy", None)


# ── THE INDEX IS NOT REWRITTEN FOR FRESHNESS (2026-09-10) ─────────────
#
# A CYXY mesh-only run on a fully warm corpus was REFUSED outright: the
# shared-repo guard blocked `N60W136_airport_insets/index.json` because
# ``_write_index``'s byte comparison saw a difference no consumer reads.
# A build is not a refresh event (owner ruling e9daef5), so the
# comparison is MATERIAL — and a real change still writes, naming what
# moved.
def test_index_records_differ_ignores_freshness(tmp_path):
    import O4_Airport_Elevation_Insets as INS

    base = {"HRDEM": "ok", "checked": "2026-07-25",
            "bounding_box": [1.0, 2.0, 3.0, 4.0], "probes": [[1.0, 2.0]]}
    same_day = dict(base, checked="2026-09-10")
    assert INS._index_records_differ(base, same_day) == []

    noise = dict(base, bounding_box=[1.0 + 1e-9, 2.0, 3.0, 4.0])
    assert INS._index_records_differ(base, noise) == []

    moved = dict(base, bounding_box=[1.1, 2.0, 3.0, 4.0])
    assert INS._index_records_differ(base, moved) == ["bounding_box"]

    lost = dict(base, HRDEM="no-coverage")
    assert INS._index_records_differ(base, lost) == ["HRDEM"]


def test_write_index_skips_a_freshness_only_pass(tmp_path, monkeypatch):
    import json
    import O4_Airport_Elevation_Insets as INS
    import O4_File_Names as FNAMES

    target = tmp_path / "index.json"
    monkeypatch.setattr(FNAMES, "airport_inset_index",
                        lambda lat, lon: str(target))
    first = {"CYXY": {"HRDEM": "ok", "checked": "2026-07-25",
                      "bounding_box": [1.0, 2.0, 3.0, 4.0]}}
    INS._write_index(60, -136, first)
    stamp = target.stat().st_mtime_ns

    INS._write_index(60, -136, {"CYXY": dict(first["CYXY"],
                                             checked="2026-09-10")})
    assert target.stat().st_mtime_ns == stamp           # not rewritten
    assert json.loads(target.read_text(encoding="utf-8"))["CYXY"]["checked"] == "2026-07-25"

    INS._write_index(60, -136, {"CYXY": dict(first["CYXY"],
                                             HRDEM="no-coverage")})
    assert json.loads(target.read_text(encoding="utf-8"))["CYXY"]["HRDEM"] == "no-coverage"


# =====================================================================
# THE CAPABILITY SKIP IS NOT A COVERAGE ANSWER (owner RULINGS 2026-09-13b)
# =====================================================================
#
# NZQN, 2026-09-12: the packaged 1.0.324 engine could not decode LERC, so
# ``_decode_lerc_sources`` returned ``[]``, ``fetch`` had nothing to warp
# and answered ``None`` -- and ``None`` is recorded as a DURABLE
# no-coverage.  "NEWZEALAND1M has no coverage at NZQN" went into
# ``index.json``, ``complete.json`` marked the cache settled around it,
# and every build since has cut the inset from 30 m COPERNICUS while 1 m
# LiDAR sat behind a permanent negative.  These are the twins for the
# four rules that close it.
_LERC_DEFINITION = {
    "code": "LERCPROVIDER",
    "access_strategy": "capability_probe_strategy",
    "asset_compression": "lerc",
    "role": ea_definitions.ROLE_AIRPORT_INSET,
    "enabled": True,
    "priority": 90.0,
    "coverage_bbox": (-180.0, -90.0, 180.0, 90.0),
}


def _capability_strategy(outcome):
    """Register a strategy whose fetch enacts ``outcome`` and count calls."""
    calls = {"count": 0}

    @ea_registry.register_access_strategy("capability_probe_strategy")
    class _Strategy:
        def discover(self, definition, bounding_box_wgs84):
            return [{"href": "https://example.invalid/a.tif"}]

        def fetch(self, definition, bbox, resolution_m, destination_path):
            calls["count"] += 1
            return outcome()

    return calls


def test_an_empty_decode_result_never_writes_no_coverage(monkeypatch):
    """RULE (1), at the fetcher: no decoder is not "no data here".

    The exact 1.0.324 condition -- discovery found assets, the decoder is
    absent -- must raise :class:`ProviderUnavailable`, never return the
    empty list whose emptiness became a durable negative.
    """
    patch_inset_code(monkeypatch, "lerc_decode_available", lambda: False)
    strategy = ea_registry.ACCESS_STRATEGIES["static_stac"]()
    with pytest.raises(ea_base.ProviderUnavailable) as raised:
        strategy._decode_lerc_sources(
            _LERC_DEFINITION,
            [{"href": "https://example.invalid/a.tif"}],
            "/tmp/unused",
        )
    assert "LERC decoder" in str(raised.value)


@requires_gdal
def test_unavailable_is_a_status_class_of_its_own(tmp_path, monkeypatch):
    """RULE (1), at the index: ``unavailable:`` is not no-coverage.

    It is recorded (so a human reading the file sees WHY the tier is
    degraded), it never short-circuits a later run, and no reader counts
    it as a coverage answer.
    """
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "lerc_decode_available", lambda: True)
    calls = _capability_strategy(
        lambda: (_ for _ in ()).throw(
            ea_base.ProviderUnavailable("the LERC decoder is not available")
        )
    )
    try:
        boxes = {"NZQN": (168.70, -45.05, 168.79, -44.99)}
        index = INSETS.ensure_airport_insets(
            -45, 168, boxes, [_LERC_DEFINITION], 3.0
        )
        status = index["NZQN"]["LERCPROVIDER"]
        assert INSETS.status_is_unavailable(status)
        assert status != INSETS.NO_COVERAGE
        assert "LERC decoder" in INSETS.unavailable_reason(status)
        assert calls["count"] == 1
        # It is NOT a durable negative: the next run asks again.
        INSETS.ensure_airport_insets(
            -45, 168, boxes, [_LERC_DEFINITION], 3.0
        )
        assert calls["count"] == 2
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("capability_probe_strategy", None)


@requires_gdal
def test_a_legacy_lerc_negative_is_re_probed_exactly_once(
    tmp_path, monkeypatch
):
    """RULE (2): the honest discriminator is the MISSING capability record.

    A ``no-coverage`` for a capability-gated provider with no capability
    stamp is UNVERIFIED -- it may be 1.0.324's.  It is re-probed once;
    the probe stamps the capability set; and the run after that leaves it
    alone.
    """
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "lerc_decode_available", lambda: True)
    monkeypatch.setattr(INSETS, "_engine_version", lambda: "1.50.1772")
    index_path = FNAMES.airport_inset_index(-45, 168)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path, "w", encoding="utf-8", newline="") as handle:
        # The record 1.0.324 left behind, verbatim in shape.
        json.dump({"NZQN": {"LERCPROVIDER": INSETS.NO_COVERAGE,
                            "checked": "2026-09-12",
                            "bounding_box": [168.70, -45.05, 168.79,
                                             -44.99]}}, handle)
    calls = _capability_strategy(lambda: None)   # the provider answers: none
    try:
        boxes = {"NZQN": (168.70, -45.05, 168.79, -44.99)}
        assert INSETS.unverified_capability_negatives(
            -45, 168, [_LERC_DEFINITION]) == [
                ("NZQN", "LERCPROVIDER", ["lerc"])]

        index = INSETS.ensure_airport_insets(
            -45, 168, boxes, [_LERC_DEFINITION], 3.0
        )
        assert calls["count"] == 1, "the unverified negative was not re-probed"
        record = index["NZQN"]
        assert record["LERCPROVIDER"] == INSETS.NO_COVERAGE
        stamp = dict(record["capabilities"]["LERCPROVIDER"])
        assert stamp.pop("checked") and stamp.pop("provider_version")
        assert stamp == {
            "engine": "1.50.1772", "capabilities": ["lerc"],
            "negative_law": INSETS.NEGATIVE_LAW}
        # EXACTLY ONCE: the stamp is what makes the negative verified.
        assert INSETS.unverified_capability_negatives(
            -45, 168, [_LERC_DEFINITION]) == []
        INSETS.ensure_airport_insets(
            -45, 168, boxes, [_LERC_DEFINITION], 3.0
        )
        assert calls["count"] == 1
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("capability_probe_strategy", None)


def test_a_genuine_recorded_negative_is_never_re_probed(tmp_path, monkeypatch):
    """RULE (2), the other side: a VERIFIED negative is left alone.

    The provider answered and had zero pixels, and the run that heard it
    recorded the capability it had.  Nothing re-probes that.
    """
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "lerc_decode_available", lambda: True)
    index_path = FNAMES.airport_inset_index(-45, 168)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"NZQN": {
            "LERCPROVIDER": INSETS.NO_COVERAGE,
            "checked": "2026-09-13",
            "bounding_box": [168.70, -45.05, 168.79, -44.99],
            "capabilities": {"LERCPROVIDER": {
                "engine": "1.50.1772", "capabilities": ["lerc"],
                "negative_law": INSETS.NEGATIVE_LAW}},
        }}, handle)
    calls = _capability_strategy(lambda: None)
    try:
        assert INSETS.unverified_capability_negatives(
            -45, 168, [_LERC_DEFINITION]) == []
        INSETS.ensure_airport_insets(
            -45, 168, {"NZQN": (168.70, -45.05, 168.79, -44.99)},
            [_LERC_DEFINITION], 3.0,
        )
        assert calls["count"] == 0
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("capability_probe_strategy", None)


def test_an_out_of_box_negative_is_never_unverified(tmp_path, monkeypatch):
    """A negative that only says "my coverage box does not reach here"
    needed no capability to write, so New Zealand's LiDAR never calls a
    tile in Madrid into question."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    elsewhere = dict(_LERC_DEFINITION, coverage_bbox=(166.3, -47.4, 178.6,
                                                      -34.3))
    record = {"LERCPROVIDER": INSETS.NO_COVERAGE,
              "bounding_box": [-3.7, 40.4, -3.5, 40.6]}
    assert not INSETS.negative_is_unverified(record, "LERCPROVIDER",
                                             elsewhere)


def test_a_provider_needing_no_capability_is_never_re_probed():
    """Only capability-GATED providers are in doubt."""
    plain = {"code": "PLAIN", "access_strategy": "static_stac"}
    record = {"PLAIN": INSETS.NO_COVERAGE}
    assert INSETS.provider_required_capabilities(plain) == []
    assert not INSETS.negative_is_unverified(record, "PLAIN", plain)
    assert INSETS.provider_required_capabilities(_LERC_DEFINITION) == ["lerc"]
    assert INSETS.provider_required_capabilities(
        {"code": "RIO", "access_strategy": "arcgis_lerc_tiles"}) == ["lerc"]


def test_provider_statuses_ignores_every_bookkeeping_key():
    """ONE list of the non-provider keys.  The tile-report site had its
    own, which omitted ``probes_for`` and counted a probe identity as a
    provider status."""
    record = {"HRDEM": "ok", "NZ": INSETS.NO_COVERAGE,
              "checked": "2026-09-13", "probes": [[1.0, 2.0]],
              "probes_for": ["x.tif", 12, 34], "bounding_box": [0, 0, 1, 1],
              "capabilities": {"NZ": {"engine": "1.50.1772",
                                      "capabilities": ["lerc"]}}}
    assert INSETS.provider_statuses(record) == {
        "HRDEM": "ok", "NZ": INSETS.NO_COVERAGE}


def test_a_tile_with_an_unverified_negative_is_not_settled(
    tmp_path, monkeypatch
):
    """``complete.json`` marked NZQN's cache complete AROUND the bad
    negative, so the pass that would re-probe never ran."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(INSETS, "select_provider_definitions",
                        lambda *a, **k: [_LERC_DEFINITION])
    monkeypatch.setattr(INSETS, "insets_enabled_for_tile", lambda tile: True)
    monkeypatch.setattr(INSETS, "_inset_completion_key",
                        lambda tile: {"schema": "x", "airports_layer": [1, 2]})

    class _Tile:
        lat, lon = -45, 168
        airport_elevation_providers = "auto"

    tile = _Tile()
    stamp_path = INSETS.inset_completion_stamp_path(-45, 168)
    os.makedirs(os.path.dirname(stamp_path), exist_ok=True)
    with open(stamp_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"schema": "x", "airports_layer": [1, 2], "insets": []},
                  handle)
    index_path = FNAMES.airport_inset_index(-45, 168)
    with open(index_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"NZQN": {"COPERNICUSGLO30": "ok",
                            "bounding_box": [168.70, -45.05, 168.79,
                                             -44.99]}}, handle)
    assert INSETS.is_cached(tile) is True

    with open(index_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"NZQN": {"COPERNICUSGLO30": "ok",
                            "LERCPROVIDER": INSETS.NO_COVERAGE,
                            "bounding_box": [168.70, -45.05, 168.79,
                                             -44.99]}}, handle)
    assert INSETS.is_cached(tile) is False


def test_a_stamp_that_records_the_MISSING_capability_verifies_nothing():
    """A capability record is not a rubber stamp: one that says the run
    lacked LERC records the 1.0.324 condition rather than ruling it out,
    so the negative stays unverified."""
    record = {
        "LERCPROVIDER": INSETS.NO_COVERAGE,
        "bounding_box": [168.70, -45.05, 168.79, -44.99],
        "capabilities": {"LERCPROVIDER": {
            "engine": "1.50.1771", "capabilities": [],
            "negative_law": INSETS.NEGATIVE_LAW}},
    }
    assert INSETS.negative_is_unverified(record, "LERCPROVIDER",
                                         _LERC_DEFINITION)
    record["capabilities"]["LERCPROVIDER"]["capabilities"] = ["lerc"]
    assert not INSETS.negative_is_unverified(record, "LERCPROVIDER",
                                             _LERC_DEFINITION)


# =====================================================================
# A CAPABILITY-FREE NEGATIVE IS RE-ASKED ONCE PER ENGINE VERSION
# (owner RULINGS 2026-09-15aq (4))
# =====================================================================
#
# The TNM outage of 2026-09-15 answered discovery with an HTTP 200 error
# envelope; ``items`` was absent, the strategy returned ``None``, and 20
# durable ``no-coverage`` records landed on the two Phoenix tiles
# (RULINGS 2026-09-15q fixed the WRITER).  USGS3DEP declares NO required
# capability, so 13b's re-probe door could never reach them: they were
# PERMANENT.  15aq (4) made the ENGINE VERSION the discriminator; the
# owner replaced it on 2026-11-04 with the RECHECK AGE
# (``elevation_recheck_days``) and the PROVIDER's own version: a release
# no longer re-asks anything, and the probe stamps the day it asked.
_PLAIN_DEFINITION = {
    "code": "PLAINPROVIDER",
    "access_strategy": "capability_probe_strategy",
    "role": ea_definitions.ROLE_AIRPORT_INSET,
    "enabled": True,
    "priority": 90.0,
    "coverage_bbox": (-180.0, -90.0, 180.0, 90.0),
}
_PHOENIX_BOX = {"KPHX": (-112.05, 33.41, -111.98, 33.45)}


def _write_phoenix_negative(engine=None, checked="2026-09-15",
                            stamp_checked=None, provider_version=None):
    """The record the TNM outage left behind, optionally stamped."""
    record = {"PLAINPROVIDER": INSETS.NO_COVERAGE,
              "checked": checked,
              "bounding_box": [-112.05, 33.41, -111.98, 33.45]}
    if engine is not None:
        stamp = {"engine": engine, "capabilities": [],
                 "negative_law": INSETS.NEGATIVE_LAW}
        if stamp_checked is not None:
            stamp["checked"] = stamp_checked
        if provider_version is not None:
            stamp["provider_version"] = provider_version
        record["capabilities"] = {"PLAINPROVIDER": stamp}
    index_path = FNAMES.airport_inset_index(33, -112)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"KPHX": record}, handle)


def _today():
    import datetime
    return datetime.date.today().isoformat()


@requires_gdal
def test_a_capability_free_negative_is_re_probed_past_the_recheck_age(
    tmp_path, monkeypatch
):
    """(a) A negative older than elevation_recheck_days is asked again
    ONCE, and the probe dates the stamp."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    _write_phoenix_negative(engine="1.0.340", stamp_checked="2026-09-15")
    calls = _capability_strategy(lambda: None)   # the provider: still none
    try:
        why = INSETS.version_stale_capability_free_negatives(
            33, -112, [_PLAIN_DEFINITION])
        assert [row[:2] for row in why] == [("KPHX", "PLAINPROVIDER")]
        assert "2026-09-15" in why[0][2] and "days" in why[0][2]

        index = INSETS.ensure_airport_insets(
            33, -112, _PHOENIX_BOX, [_PLAIN_DEFINITION], 3.0
        )
        assert calls["count"] == 1, "the old negative was not re-probed"
        record = index["KPHX"]
        # A genuine empty listing STAYS no-coverage, dated today and
        # stamped with the provider's version.
        assert record["PLAINPROVIDER"] == INSETS.NO_COVERAGE
        stamp = record["capabilities"]["PLAINPROVIDER"]
        assert stamp["checked"] == _today()
        assert stamp["provider_version"] == INSETS.run_capability_record(
            _PLAIN_DEFINITION)["provider_version"]
        # EXACTLY ONCE.
        assert INSETS.version_stale_capability_free_negatives(
            33, -112, [_PLAIN_DEFINITION]) == []
        INSETS.ensure_airport_insets(
            33, -112, _PHOENIX_BOX, [_PLAIN_DEFINITION], 3.0
        )
        assert calls["count"] == 1
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("capability_probe_strategy", None)


def test_a_recent_negative_is_never_asked_whatever_engine_wrote_it(
    tmp_path, monkeypatch
):
    """(b) Asked within the recheck age: nothing asks again -- and a NEW
    ENGINE is no reason to (owner 2026-11-04)."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(INSETS, "_engine_version", lambda: "1.0.341")
    _write_phoenix_negative(engine="1.0.340", stamp_checked=_today())
    calls = _capability_strategy(lambda: None)
    try:
        assert INSETS.version_stale_capability_free_negatives(
            33, -112, [_PLAIN_DEFINITION]) == []
        INSETS.ensure_airport_insets(
            33, -112, _PHOENIX_BOX, [_PLAIN_DEFINITION], 3.0
        )
        assert calls["count"] == 0
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("capability_probe_strategy", None)


def test_the_recheck_age_is_the_setting(monkeypatch):
    """``elevation_recheck_days`` is read from the loaded config."""
    import sys
    record = {"PLAINPROVIDER": INSETS.NO_COVERAGE,
              "bounding_box": [-112.05, 33.41, -111.98, 33.45],
              "capabilities": {"PLAINPROVIDER": dict(
                  INSETS.run_capability_record(_PLAIN_DEFINITION),
                  checked="2026-01-01")}}
    cfg = types.SimpleNamespace(elevation_recheck_days=100000.0)
    monkeypatch.setitem(sys.modules, "O4_Config_Utils", cfg)
    assert not INSETS.negative_is_version_stale(
        record, "PLAINPROVIDER", _PLAIN_DEFINITION)
    cfg.elevation_recheck_days = 30.0
    assert INSETS.negative_is_version_stale(
        record, "PLAINPROVIDER", _PLAIN_DEFINITION)


def test_a_moved_provider_version_asks_again_at_once():
    """The provider's OWN version -- its definition, its capabilities,
    the query law -- is the other door; the engine's is not."""
    current = INSETS.run_capability_record(_PLAIN_DEFINITION)
    record = {"PLAINPROVIDER": INSETS.NO_COVERAGE,
              "bounding_box": [-112.05, 33.41, -111.98, 33.45],
              "capabilities": {"PLAINPROVIDER": dict(
                  current, checked=_today(), engine="0.0.1")}}
    assert not INSETS.negative_is_version_stale(
        record, "PLAINPROVIDER", _PLAIN_DEFINITION)
    edited = dict(_PLAIN_DEFINITION, wfs_type_name="A_NEW_LAYER")
    assert INSETS.negative_is_version_stale(record, "PLAINPROVIDER", edited)
    assert "definition" in INSETS._negative_recheck_reason(
        record, "PLAINPROVIDER", edited)
    # The user's ranking and switch are not the question asked.
    reranked = dict(_PLAIN_DEFINITION, priority=1.0, enabled=False)
    assert not INSETS.negative_is_version_stale(
        record, "PLAINPROVIDER", reranked)


@requires_gdal
def test_a_schema_change_migrates_in_place_without_a_probe(
    tmp_path, monkeypatch
):
    """A stamp from before ``checked`` / ``provider_version`` existed is
    read as asked under the current version on the record's own date:
    no probe, and no index rewrite for the new fields alone."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    _write_phoenix_negative(engine="1.50.1900", checked=_today())
    index_path = FNAMES.airport_inset_index(33, -112)
    with open(index_path, "rb") as handle:
        before = handle.read()
    calls = _capability_strategy(lambda: None)
    try:
        INSETS.ensure_airport_insets(
            33, -112, _PHOENIX_BOX, [_PLAIN_DEFINITION], 3.0
        )
        assert calls["count"] == 0
        with open(index_path, "rb") as handle:
            assert handle.read() == before
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("capability_probe_strategy", None)


def test_the_two_reprobe_doors_never_read_each_others_records():
    """(c) A capability-GATED negative is 13b's door ONLY.

    Its verification question is the capability stamp, not the version —
    a LERC negative stamped by an engine that HAD the decoder is settled
    forever, and no engine release calls it into question again.
    """
    gated = dict(_LERC_DEFINITION,
                 coverage_bbox=(-180.0, -90.0, 180.0, 90.0))
    record = {"LERCPROVIDER": INSETS.NO_COVERAGE,
              "bounding_box": [168.70, -45.05, 168.79, -44.99],
              "capabilities": {"LERCPROVIDER": {
                  "engine": "1.50.1772", "capabilities": ["lerc"],
                  "negative_law": INSETS.NEGATIVE_LAW}}}
    assert not INSETS.negative_is_unverified(record, "LERCPROVIDER", gated)
    assert not INSETS.negative_is_version_stale(record, "LERCPROVIDER", gated)
    # And an UNSTAMPED capability-free negative is 15aq's door only.
    plain = {"PLAINPROVIDER": INSETS.NO_COVERAGE,
             "bounding_box": [-112.05, 33.41, -111.98, 33.45]}
    assert not INSETS.negative_is_unverified(
        plain, "PLAINPROVIDER", _PLAIN_DEFINITION)
    assert INSETS.negative_is_version_stale(
        plain, "PLAINPROVIDER", _PLAIN_DEFINITION)


def test_an_out_of_box_capability_free_negative_is_never_version_stale():
    """No engine release churns every index on earth: a negative that
    only says "my declared box does not reach here" is re-derived from
    the boxes, needs no query, and is short-circuited before any fetch."""
    elsewhere = dict(_PLAIN_DEFINITION,
                     coverage_bbox=(-125.0, 24.0, -66.0, 50.0))
    record = {"PLAINPROVIDER": INSETS.NO_COVERAGE,
              "bounding_box": [168.70, -45.05, 168.79, -44.99]}
    assert not INSETS.negative_is_version_stale(
        record, "PLAINPROVIDER", elsewhere)


def test_a_tile_with_a_version_stale_negative_is_not_settled(
    tmp_path, monkeypatch
):
    """``is_cached`` must not call such a tile settled, or the pass that
    would re-probe never runs."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(INSETS, "_engine_version", lambda: "1.0.341")
    monkeypatch.setattr(
        INSETS, "insets_enabled_for_tile", lambda tile: True)
    monkeypatch.setattr(
        INSETS, "unverified_capability_negatives",
        lambda lat, lon, defs=None: [])
    monkeypatch.setattr(
        INSETS, "select_provider_definitions",
        lambda spec, role=None: [_PLAIN_DEFINITION])
    monkeypatch.setattr(
        INSETS, "_inset_completion_key",
        lambda tile: {"airports_layer": "x"})
    stamp_path = INSETS.inset_completion_stamp_path(33, -112)
    os.makedirs(os.path.dirname(stamp_path), exist_ok=True)
    with open(stamp_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"airports_layer": "x", "insets": []}, handle)
    _write_phoenix_negative(engine="1.0.340", stamp_checked="2026-09-15")

    tile = types.SimpleNamespace(lat=33, lon=-112)
    assert INSETS.is_cached(tile) is False
    # Asked today -- by whichever engine -- the same tile is settled.
    _write_phoenix_negative(engine="1.0.340", stamp_checked=_today())
    assert INSETS.is_cached(tile) is True


def test_a_due_negative_below_the_cached_inset_is_not_a_pending_re_probe(
    tmp_path, monkeypatch
):
    """The fetch loop stops at the best inset the airport HAS (its
    ``break`` on a sound cached raster), so a due negative ranked below
    it is never re-asked -- and a ``--refresh-data dem`` that runs that
    loop can never clear it.  The pre-flight predicates must not name it
    (2026-11-26: a FRANCE1M negative below a cached LUXEMBOURG50CM
    inset refused every closing build of the tile).  A due negative
    ranked ABOVE the cached inset is still named."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    finer = dict(_PLAIN_DEFINITION, code="FINERPROVIDER", priority=95.0)
    coarser = dict(_PLAIN_DEFINITION, code="COARSERPROVIDER", priority=80.0)
    ranking = [finer, _PLAIN_DEFINITION, coarser]
    stale = {"engine": "1.0.340", "capabilities": [],
             "negative_law": INSETS.NEGATIVE_LAW, "checked": _today(),
             "provider_version": "not-the-current-one"}
    record = {"FINERPROVIDER": INSETS.NO_COVERAGE,
              "PLAINPROVIDER": "ok",
              "COARSERPROVIDER": INSETS.NO_COVERAGE,
              "checked": _today(),
              "bounding_box": [-112.05, 33.41, -111.98, 33.45],
              "capabilities": {"FINERPROVIDER": dict(stale),
                               "COARSERPROVIDER": dict(stale)}}
    index_path = FNAMES.airport_inset_index(33, -112)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"KPHX": record}, handle)
    raster = FNAMES.airport_inset_dem(33, -112, "KPHX", "PLAINPROVIDER")
    os.makedirs(os.path.dirname(raster), exist_ok=True)
    with open(raster, "wb") as handle:
        handle.write(b"cached")

    rows = INSETS.version_stale_capability_free_negatives(33, -112, ranking)
    assert [(icao, code) for (icao, code, _why) in rows] == [
        ("KPHX", "FINERPROVIDER")]
    # Without the cached raster the loop walks the whole ranking.
    os.remove(raster)
    rows = INSETS.version_stale_capability_free_negatives(33, -112, ranking)
    assert [(icao, code) for (icao, code, _why) in rows] == [
        ("KPHX", "FINERPROVIDER"), ("KPHX", "COARSERPROVIDER")]


# =====================================================================
# Multi-box coverage declarations (owner RULINGS 2026-09-16c)
# =====================================================================
#: The shipped providers directory, so the twins below judge the REAL
#: declarations rather than a fixture copy of them.
_SHIPPED_PROVIDERS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "Providers",
    "Elevation",
)


def _tiny_box(latitude, longitude, margin=0.02):
    """An airport-sized WGS84 box around a point."""
    return (
        longitude - margin,
        latitude - margin,
        longitude + margin,
        latitude + margin,
    )


def test_repeated_coverage_bbox_lines_parse_as_a_list(tmp_path):
    """Repeated lines accumulate; every other key keeps last-line-wins."""
    providers_directory = tmp_path / "Elevation"
    providers_directory.mkdir()
    _write_elv(
        str(providers_directory),
        "TWOREGION",
        [
            "access_strategy=tnm_cog",
            "# the mainland",
            "coverage_bbox=-125.0,24.0,-66.0,49.5",
            "# and an island group a Pacific away",
            "coverage_bbox=-161.0,18.5,-154.5,22.5  # Hawaii",
            "priority=1",
            "priority=2",
        ],
    )
    definition = INSETS.initialize_elevation_providers_dict(
        str(providers_directory)
    )["TWOREGION"]
    assert definition["coverage_bboxes"] == (
        (-125.0, 24.0, -66.0, 49.5),
        (-161.0, 18.5, -154.5, 22.5),
    )
    # coverage_bbox stays ONE box -- the hull -- for the consumers that
    # want a single extent.
    assert definition["coverage_bbox"] == (-161.0, 18.5, -66.0, 49.5)
    # A non-multi-value key is unchanged: the last line still wins.
    assert definition["priority"] == 2.0
    # Between the two regions (mid-Pacific) is NOT covered, though the
    # hull contains it.
    assert (
        ea_definitions._coverage_bbox_intersects(definition, _tiny_box(25.0, -140.0))
        is False
    )
    assert ea_definitions._coverage_bbox_intersects(
        definition, _tiny_box(21.3, -157.9)
    )
    assert ea_definitions._coverage_bbox_intersects(
        definition, _tiny_box(32.9, -97.0)
    )


def test_semicolon_separated_coverage_bbox_parses_as_a_list(tmp_path):
    """One line with ``;`` is the same declaration as repeated lines."""
    providers_directory = tmp_path / "Elevation"
    providers_directory.mkdir()
    _write_elv(
        str(providers_directory),
        "ONELINE",
        [
            "access_strategy=tnm_cog",
            "coverage_bbox=-125.0,24.0,-66.0,49.5;-161.0,18.5,-154.5,22.5",
        ],
    )
    definition = INSETS.initialize_elevation_providers_dict(
        str(providers_directory)
    )["ONELINE"]
    assert definition["coverage_bboxes"] == (
        (-125.0, 24.0, -66.0, 49.5),
        (-161.0, 18.5, -154.5, 22.5),
    )


def test_single_box_provider_is_unchanged_by_the_list_parser(tmp_path):
    """Control: one box parses exactly as it always did."""
    providers_directory = tmp_path / "Elevation"
    providers_directory.mkdir()
    _write_elv(
        str(providers_directory),
        "ONEBOX",
        [
            "access_strategy=tnm_cog",
            "coverage_bbox=-9.6,36.9,-6.1,42.2",
        ],
    )
    definition = INSETS.initialize_elevation_providers_dict(
        str(providers_directory)
    )["ONEBOX"]
    assert definition["coverage_bbox"] == (-9.6, 36.9, -6.1, 42.2)
    assert definition["coverage_bboxes"] == ((-9.6, 36.9, -6.1, 42.2),)
    assert ea_definitions.coverage_boxes(definition) == (
        (-9.6, 36.9, -6.1, 42.2),
    )
    # Lisbon in, Madrid out -- the pre-filter is what it was.
    assert ea_definitions._coverage_bbox_intersects(
        definition, _tiny_box(38.77, -9.13)
    )
    assert (
        ea_definitions._coverage_bbox_intersects(
            definition, _tiny_box(40.47, -3.56)
        )
        is False
    )
    # A provider declaring nothing still covers everywhere.
    assert ea_definitions.coverage_boxes({"code": "X"}) == ()
    assert ea_definitions._coverage_bbox_intersects(
        {"code": "X"}, _tiny_box(0.0, 0.0)
    )


def test_every_shipped_provider_normalises_to_a_box_list():
    """Twin over the REAL Providers/Elevation tree.

    Each definition either declares no coverage at all, or its
    ``coverage_bbox`` is the hull of a non-empty ``coverage_bboxes``.
    """
    parsed = INSETS.initialize_elevation_providers_dict(
        _SHIPPED_PROVIDERS_DIR
    )
    assert parsed
    multi = []
    for code, definition in parsed.items():
        if "coverage_bbox" not in definition:
            assert "coverage_bboxes" not in definition, code
            continue
        boxes = definition["coverage_bboxes"]
        assert boxes, code
        for box in boxes:
            assert len(box) == 4, code
        assert definition["coverage_bbox"] == INSETS._bounding_box_hull(
            boxes
        ), code
        if len(boxes) > 1:
            multi.append(code)
    # The providers the ruling split, and no others by accident.
    assert sorted(multi) == [
        # ArcticDEM strips: north of 60 N, Alaska below it, Kamchatka.
        "ARCTICDEM2M",
        # #154 lasidx154: one box per 0.25-degree row of the 2015 Western
        # Colorado tiles (the hull would reach KASE, which it does not
        # cover).
        "CWCB7V2LAS",
        # Saba, Sint Eustatius and Bonaire: one lidar file per island.
        "DUTCHCARIBBEAN50CM",
        # #2272: RGE ALTI overseas, one box per territory (the hull would
        # span the Atlantic and the Indian Ocean).
        "FRANCEDOM1M",
        "FRANCEDOMTIDAL",
        # #1923: Hamburg's city box plus its North Sea exclave Neuwerk.
        "HAMBURG1M",
        "HRDEM",
        "HRDEMTIDAL",
        "NEWZEALAND1M",
        "NEWZEALANDTIDAL",
        # Sao Paulo city lidar: two boxes that hold the sheets and keep
        # clear of SBGR (Guarulhos is outside the city index).
        "SAOPAULO1M",
        "USGS3DEP",
        # #153: the OPR / LPC rungs carry USGS3DEP's own US-only boxes.
        "USGSLPC",
        "USGSOPR",
    ]


def test_usgs3dep_coverage_is_united_states_only():
    """Owner RULINGS 2026-09-16c: the box was the defect, not the door.

    CYXY (Whitehorse) is out of box, so its ``no-coverage`` is never
    re-asked; the US campaign airports are unchanged.
    """
    parsed = INSETS.initialize_elevation_providers_dict(
        _SHIPPED_PROVIDERS_DIR
    )
    usgs = parsed["USGS3DEP"]
    covered = {
        "KCLT": (35.214, -80.943),
        "KDFW": (32.897, -97.038),
        "KPHX": (33.434, -112.012),
        "KMCI": (39.298, -94.714),
        "PANC": (61.174, -149.996),
        "PAJN": (58.355, -134.576),   # the southeast panhandle
        "PADK": (51.878, -176.646),   # Aleutians east of the antimeridian
        "PASY": (52.712, 174.114),    # Aleutians WEST of it
        "PHNL": (21.319, -157.922),
        "TJSJ": (18.439, -66.002),
        "PGUM": (13.484, 144.796),
        "NSTU": (-14.331, -170.710),
    }
    for icao, (latitude, longitude) in covered.items():
        assert ea_definitions._coverage_bbox_intersects(
            usgs, _tiny_box(latitude, longitude)
        ), icao
    outside = {
        "CYXY": (60.710, -135.067),   # Whitehorse, Yukon -- the ruling's site
        "CYVR": (49.194, -123.184),
        "CYQT": (48.372, -89.324),    # Thunder Bay, Ontario
        "MMBT": (16.569, -95.094),    # Oaxaca, Mexico
        "MROC": (9.994, -84.209),     # Costa Rica
        "MKJP": (17.936, -76.787),    # Jamaica
        "HECA": (30.112, 31.400),
        "LEMD": (40.472, -3.561),
    }
    for icao, (latitude, longitude) in outside.items():
        assert (
            ea_definitions._coverage_bbox_intersects(
                usgs, _tiny_box(latitude, longitude)
            )
            is False
        ), icao
    # NAMED RESIDUAL, not a bug: an axis-aligned box cannot follow the
    # Great Lakes / St Lawrence border, so southern Ontario and the
    # Montreal corridor stay inside the CONUS-east box.  Discovery is
    # authoritative there.  Pinned so the residual is visible if the
    # boxes are ever re-cut.
    for icao, (latitude, longitude) in {
        "CYYZ": (43.677, -79.631),
        "CYUL": (45.470, -73.741),
    }.items():
        assert ea_definitions._coverage_bbox_intersects(
            usgs, _tiny_box(latitude, longitude)
        ), icao


def test_hrdem_coverage_is_canada_only():
    """The Canada box no longer reaches 41 N across the continent."""
    parsed = INSETS.initialize_elevation_providers_dict(
        _SHIPPED_PROVIDERS_DIR
    )
    hrdem = parsed["HRDEM"]
    for icao, (latitude, longitude) in {
        "CYXY": (60.710, -135.067),
        "CYVR": (49.194, -123.184),
        "CYYZ": (43.677, -79.631),
        "CYUL": (45.470, -73.741),
        "CYHZ": (44.881, -63.509),
    }.items():
        assert ea_definitions._coverage_bbox_intersects(
            hrdem, _tiny_box(latitude, longitude)
        ), icao
    for icao, (latitude, longitude) in {
        "KPDX": (45.589, -122.597),   # nine stale negatives on N45W123
        "KSEA": (47.450, -122.309),
        "KBOS": (42.363, -71.006),
        "KDEN": (39.862, -104.673),
    }.items():
        assert (
            ea_definitions._coverage_bbox_intersects(
                hrdem, _tiny_box(latitude, longitude)
            )
            is False
        ), icao
    # NAMED RESIDUAL, mirror image of the CONUS one: southern Ontario
    # (Toronto 43.7 N) lies SOUTH of Minneapolis, so no small set of
    # axis-aligned boxes holds Canada without the upper Midwest and the
    # Great Lakes states.  Pinned so it stays visible.
    for icao, (latitude, longitude) in {
        "KMSP": (44.882, -93.222),
        "KDTW": (42.212, -83.353),
    }.items():
        assert ea_definitions._coverage_bbox_intersects(
            hrdem, _tiny_box(latitude, longitude)
        ), icao


def test_new_zealand_covers_the_chatham_islands():
    """The second box the old comment said was not representable."""
    parsed = INSETS.initialize_elevation_providers_dict(
        _SHIPPED_PROVIDERS_DIR
    )
    for code in ("NEWZEALAND1M", "NEWZEALANDTIDAL"):
        definition = parsed[code]
        assert ea_definitions._coverage_bbox_intersects(
            definition, _tiny_box(-43.810, -176.457)   # NZCI
        ), code
        assert ea_definitions._coverage_bbox_intersects(
            definition, _tiny_box(-43.489, 172.534)    # NZCH
        ), code
        assert (
            ea_definitions._coverage_bbox_intersects(
                definition, _tiny_box(-33.946, 151.177)   # YSSY
            )
            is False
        ), code


def test_out_of_box_negative_is_never_version_stale_for_cyxy():
    """The ruling's whole point: no corpus edit, the record goes inert.

    The record is CYXY's real one (``Elevation_data/+60-140/
    N60W136_airport_insets/index.json``): a ``no-coverage`` with NO
    capability stamp, which is version-stale for as long as the
    provider's box reaches it.
    """
    parsed = INSETS.initialize_elevation_providers_dict(
        _SHIPPED_PROVIDERS_DIR
    )
    record = {
        "FRANCE50CM": "no-coverage",
        "HRDEM": "ok",
        "SOUTHTYROL50CM": "no-coverage",
        "SWISSALTI3D": "no-coverage",
        "USGS3DEP": "no-coverage",
        "bounding_box": [
            -135.099940135663,
            60.6863164471588,
            -135.035911064337,
            60.7329847528412,
        ],
        "checked": "2026-07-25",
    }
    usgs = parsed["USGS3DEP"]
    assert (
        ea_definitions._coverage_bbox_intersects(usgs, tuple(record["bounding_box"]))
        is False
    )
    assert (
        INSETS.negative_is_version_stale(record, "USGS3DEP", usgs) is False
    )
    # The pre-ruling declaration is what made it stale, so the twin
    # cannot pass by accident.
    old_box = dict(usgs)
    old_box.pop("coverage_bboxes", None)
    old_box["coverage_bbox"] = (-180.0, 15.0, -64.0, 72.0)
    assert INSETS.negative_is_version_stale(record, "USGS3DEP", old_box)
    # A US airport's negative is untouched by the ruling.
    dfw = {
        "USGS3DEP": "no-coverage",
        "bounding_box": [-97.06, 32.87, -97.01, 32.93],
    }
    assert INSETS.negative_is_version_stale(dfw, "USGS3DEP", usgs)


# =====================================================================
# footprint_packs: the manifest records WHICH packs served the mask
# (owner ruling 2026-09-17c (1), lane insetbounds)
# =====================================================================
def test_footprint_pack_names_are_the_enabled_airport_packs(
    tmp_path, monkeypatch
):
    root = str(tmp_path / "X-Plane 12")
    _write_fake_custom_scenery(root)
    monkeypatch.setattr(
        INSETS, "_xplane_root_for_package_footprints", lambda: root
    )
    # Exactly the packs the scan selects: the disabled one, the
    # non-airport ortho pack and Global Airports are all out.
    assert INSETS.package_footprint_pack_names(_PACK_BOX) == ["Test Airport"]
    # No configured root, and a scan that raises, both degrade to [].
    monkeypatch.setattr(
        INSETS, "_xplane_root_for_package_footprints", lambda: None
    )
    assert INSETS.package_footprint_pack_names(_PACK_BOX) == []

    def _broken(*_args, **_kwargs):
        raise RuntimeError("scan exploded")

    monkeypatch.setattr(
        INSETS, "_xplane_root_for_package_footprints", lambda: root
    )
    monkeypatch.setattr(INSETS, "_airport_pack_dsf_paths", _broken)
    assert INSETS.package_footprint_pack_names(_PACK_BOX) == []


def _write_masking_sidecar(lat, lon, icao, code, summary):
    path = FNAMES.airport_inset_provenance(lat, lon, icao, code)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        json.dump(
            {
                "provider": code,
                INSETS.SURFACE_MODEL_BUILDING_MASKING: summary,
            },
            handle,
        )
    return path


def test_footprint_pack_set_mismatch_is_by_set_and_unknown_is_reusable(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path / "elev"))
    monkeypatch.setattr(
        INSETS, "package_footprint_pack_names",
        lambda _box: ["Beta Pack", "Test Airport"],
    )
    args = (36, -87, "KBNA", "COPERNICUSGLO30")
    # Same SET, different order: not a mismatch.
    _write_masking_sidecar(
        *args, {INSETS.FOOTPRINT_PACKS: ["Test Airport", "Beta Pack"]}
    )
    assert INSETS._sidecar_footprint_packs_mismatch(*args, _PACK_BOX) is False
    # A pack gone (disabled in scenery_packs.ini, or uninstalled): stale.
    _write_masking_sidecar(
        *args, {INSETS.FOOTPRINT_PACKS: ["Test Airport"]}
    )
    assert INSETS._sidecar_footprint_packs_mismatch(*args, _PACK_BOX) is True
    # NO key at all: unknown, and unknown is REUSABLE -- the whole point
    # of the leave-alone policy is that no existing manifest goes stale.
    _write_masking_sidecar(*args, {"footprint_count": 12})
    assert INSETS._sidecar_footprint_packs_mismatch(*args, _PACK_BOX) is False
    # No masking block, and no sidecar at all: likewise reusable.
    path = FNAMES.airport_inset_provenance(*args)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"provider": "COPERNICUSGLO30"}, handle)
    assert INSETS._sidecar_footprint_packs_mismatch(*args, _PACK_BOX) is False
    os.remove(path)
    assert INSETS._sidecar_footprint_packs_mismatch(*args, _PACK_BOX) is False


def test_our_own_pack_rewrite_and_side_files_do_not_move_the_signature(
    tmp_path, monkeypatch
):
    """ATTRIBUTION TWIN (2026-09-18, the +17-063 refetch).

    The pack-set signature is DIRECTORY NAMES: a ``Custom Scenery``
    listing, an ``apt.dat`` stat, a tile-DSF stat and the
    ``scenery_packs.ini`` disabled set.  Nothing the v2 object stage
    writes into a pack may enter it — not the rewritten DSF's bytes, not
    its ``.anchor_bak``, not a §12a ``.anchor_bak.superseded-<UTC>``, not
    ``o4_placement_provenance.json``.  A regression here refetches every
    inset of a tile the moment a pack is rebaked.
    """
    root = str(tmp_path / "X-Plane 12")
    custom_scenery = _write_fake_custom_scenery(root)
    monkeypatch.setattr(
        INSETS, "_xplane_root_for_package_footprints", lambda: root
    )
    before = INSETS.package_footprint_pack_names(_PACK_BOX)
    assert before == ["Test Airport"]

    nav = os.path.join(custom_scenery, "Test Airport", "Earth nav data")
    dsf = os.path.join(nav, _PACK_TILE_DSF)
    # ...the object stage rewrites the DSF, keeps the original beside it,
    # retires a superseded backup and drops its per-DSF record
    with open(dsf, "w", encoding="utf-8", newline="") as handle:
        handle.write("PROPERTY o4/placement_rewrite 1.0.352\n")
    for side in (dsf + ".anchor_bak",
                 dsf + ".anchor_bak.superseded-20260918T195300Z",
                 os.path.join(os.path.dirname(dsf),
                              "o4_placement_provenance.json"),
                 os.path.join(custom_scenery, "Test Airport", "objects",
                              "a__b0.obj")):
        os.makedirs(os.path.dirname(side), exist_ok=True)
        with open(side, "w", encoding="utf-8", newline="") as handle:
            handle.write("x")
    assert INSETS.package_footprint_pack_names(_PACK_BOX) == before


def test_a_toggled_or_added_pack_DOES_move_the_signature(
    tmp_path, monkeypatch
):
    """The other half: the signal the reuse test exists for.  MEASURED
    2026-09-18 — the owner's ``scenery_packs.ini`` was rewritten at 19:53
    disabling two TFFJ packs, and all four airports of +17-063 correctly
    reported a different pack set on the next build."""
    root = str(tmp_path / "X-Plane 12")
    custom_scenery = _write_fake_custom_scenery(root)
    monkeypatch.setattr(
        INSETS, "_xplane_root_for_package_footprints", lambda: root
    )
    assert INSETS.package_footprint_pack_names(_PACK_BOX) == ["Test Airport"]
    ini = os.path.join(custom_scenery, "scenery_packs.ini")
    # ENABLED -> DISABLED: the name leaves the set
    with open(ini, "w", encoding="utf-8", newline="") as handle:
        handle.write("I\n1000 Version\nSCENERY\n\n"
                     "SCENERY_PACK_DISABLED Custom Scenery/Test Airport/\n"
                     "SCENERY_PACK_DISABLED Custom Scenery/Disabled Airport/\n")
    assert INSETS.package_footprint_pack_names(_PACK_BOX) == []
    # DISABLED -> ENABLED, for a pack that was out: the name joins it
    with open(ini, "w", encoding="utf-8", newline="") as handle:
        handle.write("I\n1000 Version\nSCENERY\n\n"
                     "SCENERY_PACK Custom Scenery/Test Airport/\n"
                     "SCENERY_PACK Custom Scenery/Disabled Airport/\n")
    assert INSETS.package_footprint_pack_names(_PACK_BOX) == [
        "Disabled Airport", "Test Airport"]


@requires_gdal
def test_pack_set_change_refetches_a_cached_inset(tmp_path, monkeypatch):
    """The reuse test's teeth: a cached inset whose recorded pack set no
    longer matches the installed one is refetched, and one whose set is
    unchanged is not."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    packs = ["Test Airport"]
    monkeypatch.setattr(
        INSETS, "package_footprint_pack_names", lambda _box: list(packs)
    )
    # Masking is ON, so every fetch reaches the footprint sources; the
    # OpenStreetMap one is a live extract download + Overpass POST, which
    # hung Windows CI to the 600 s timeout (issue #122).  This test judges
    # the pack-set stamp, not the footprints: no footprints.
    monkeypatch.setattr(
        INSETS, "openstreetmap_building_footprints",
        lambda *_args, **_kwargs: [],
    )
    fetch_calls = []
    _register_box_recording_strategy("pack_set_strategy", fetch_calls)
    try:
        definition = _box_definition("PACKSET", "pack_set_strategy")
        definition[INSETS.SURFACE_MODEL_BUILDING_MASKING] = True
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert len(fetch_calls) == 1
        # The strategy stub writes no masking block; stamp the one the
        # real mask pass writes, so the sidecar is judgeable.
        _write_masking_sidecar(
            60, -136, "CYXY", "PACKSET",
            {INSETS.FOOTPRINT_PACKS: ["Test Airport"], "footprint_count": 3},
        )
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert len(fetch_calls) == 1          # settled: no refetch
        packs.append("New Airport Pack")
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        assert len(fetch_calls) == 2          # the pack set moved
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("pack_set_strategy", None)


# =====================================================================
# The manifest records the REQUESTED and the DELIVERED box
# (lane insetbounds; the manifest overstates the raster by up to one
# source pixel, measured over 559 pairs on the corpus)
# =====================================================================
@requires_gdal
def test_delivered_bounding_box_comes_from_the_rasters_geotransform(
    tmp_path,
):
    path = str(tmp_path / "KBNA_USGS3DEP.tif")
    _write_constant_geotiff(path, -86.9, 36.16, -86.85, 36.2, 100.0,
                            columns=5, rows=4)
    delivered = INSETS.delivered_inset_bounding_box(path)
    assert delivered is not None
    (west, south, east, north) = delivered
    assert round(west, 6) == -86.9
    assert round(north, 6) == 36.2
    assert round(east, 6) == -86.85
    assert round(south, 6) == 36.16
    # Unopenable: no answer, never a guess.
    assert INSETS.delivered_inset_bounding_box(
        str(tmp_path / "absent.tif")) is None


@requires_gdal
def test_fetch_inset_records_requested_and_delivered_boxes(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    fetch_calls = []
    _register_box_recording_strategy("both_boxes_strategy", fetch_calls)
    try:
        definition = _box_definition("BOTHBOX", "both_boxes_strategy")
        monkeypatch.setattr(
            INSETS, "delivered_inset_bounding_box",
            lambda _path: (-135.061, 60.689, -135.039, 60.721),
        )
        INSETS.ensure_airport_insets(
            60, -136, {"CYXY": _SMALL_BOX}, [definition], 3.0
        )
        with open(
            FNAMES.airport_inset_provenance(60, -136, "CYXY", "BOTHBOX"), encoding="utf-8"
        ) as handle:
            manifest = json.load(handle)
        # The ask is unchanged and still under its historic key.
        assert manifest["bounding_box_wgs84"] == list(_SMALL_BOX)
        assert manifest["requested_bounding_box_wgs84"] == list(_SMALL_BOX)
        # What the file carries is recorded beside it, and it is NOT the ask.
        assert manifest["delivered_bounding_box_wgs84"] == [
            -135.061, 60.689, -135.039, 60.721
        ]
    finally:
        ea_registry.ACCESS_STRATEGIES.pop("both_boxes_strategy", None)


# =====================================================================
# A coverage shortfall is LOUD, not a silent fall-through (gap (ii))
# =====================================================================
@requires_gdal
def test_partial_inset_coverage_warns_loudly_and_names_the_inset(
    tmp_path, monkeypatch
):
    from shapely import geometry as shapely_geometry

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    tile = _RadiusTile(0, 0)
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)
    # OTHH's own inset reaches only the western third of its mask.
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30"),
        0.0040, 0.0040, 0.00483, 0.0060, 30.0,
    )
    mask = shapely_geometry.box(0.0045, 0.0045, 0.0055, 0.0055)
    warnings = []
    monkeypatch.setattr(
        INSETS.UI, "loud_warning", lambda *args: warnings.append(" ".join(
            str(arg) for arg in args))
    )
    (_radius, _source_pixel, coverage) = (
        INSETS.resolve_airport_smoothing_radius(
            tile, {}, 30.9, mask, icao="OTHH"
        )
    )
    assert coverage < INSETS.INSET_COVERAGE_THRESHOLD
    assert len(warnings) == 1
    assert "OTHH_copernicusglo30.tif" in warnings[0]
    assert "OTHH" in warnings[0]
    assert "BASE elevation source" in warnings[0]

    # A neighbour's inset clipping this mask is NOT this airport's
    # shortfall: an airport with no inset of its own stays silent (the
    # ordinary base-source case, and a tile of airstrips must not shout).
    warnings.clear()
    INSETS.resolve_airport_smoothing_radius(
        tile, {}, 30.9, mask, icao="OTBD"
    )
    assert warnings == []
    # And no icao at all keeps the historic silence.
    INSETS.resolve_airport_smoothing_radius(tile, {}, 30.9, mask)
    assert warnings == []


@requires_gdal
def test_full_inset_coverage_says_nothing(tmp_path, monkeypatch):
    from shapely import geometry as shapely_geometry

    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    tile = _RadiusTile(0, 0)
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30"),
        0.0040, 0.0035, 0.0060, 0.0062, 30.0,
    )
    mask = shapely_geometry.box(0.0045, 0.0045, 0.0055, 0.0055)
    warnings = []
    monkeypatch.setattr(
        INSETS.UI, "loud_warning", lambda *args: warnings.append(args)
    )
    INSETS.resolve_airport_smoothing_radius(tile, {}, 30.9, mask, icao="OTHH")
    assert warnings == []


# =====================================================================
# THE TWO NAMED RULES (session ruling 2026-09-17 on the corpus census)
#   RE-CUT: required today not inside REQUESTED at cut time
#   WARN  : DELIVERED raster short of boundary + INSET_FUNCTIONAL_MARGIN_M
# =====================================================================
def test_recut_rule_judges_the_requested_box_and_prefers_the_new_key(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    args = (60, -136, "CYXY", "HRDEM")
    path = FNAMES.airport_inset_provenance(*args)
    os.makedirs(os.path.dirname(path), exist_ok=True)

    def _write(payload):
        with open(path, "w", encoding="utf-8", newline="") as handle:
            json.dump(payload, handle)

    # Historic manifests carry only bounding_box_wgs84, and that IS the
    # requested box.
    _write({"bounding_box_wgs84": list(_LARGE_BOX)})
    assert INSETS.requested_inset_bounding_box(*args) == _LARGE_BOX
    assert INSETS.inset_recut_is_needed(*args, _SMALL_BOX) is False
    assert INSETS.inset_recut_is_needed(*args, _LARGE_BOX) is False
    # A box reaching outside what was asked for: re-asking WILL do better.
    bigger = (_LARGE_BOX[0] - 0.01, _LARGE_BOX[1], _LARGE_BOX[2],
              _LARGE_BOX[3])
    assert INSETS.inset_recut_is_needed(*args, bigger) is True
    # The new key wins when both are present.
    _write({"bounding_box_wgs84": list(_SMALL_BOX),
            "requested_bounding_box_wgs84": list(_LARGE_BOX)})
    assert INSETS.requested_inset_bounding_box(*args) == _LARGE_BOX
    assert INSETS.inset_recut_is_needed(*args, _LARGE_BOX) is False
    # UNJUDGEABLE => REUSABLE, whatever is required.
    _write({"provider": "HRDEM"})
    assert INSETS.requested_inset_bounding_box(*args) is None
    assert INSETS.inset_recut_is_needed(*args, bigger) is False
    os.remove(path)
    assert INSETS.inset_recut_is_needed(*args, bigger) is False


def test_recut_rule_is_not_the_delivered_box(tmp_path, monkeypatch):
    """The whole point of the ruling: a raster warp-snapped a hair inside
    the box it was granted is NOT stale.  Judging the delivered box would
    have marked 453 of 565 corpus rasters stale, every battery airport
    among them, for shortfalls under a metre."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    args = (60, -136, "CYXY", "HRDEM")
    path = FNAMES.airport_inset_provenance(*args)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        json.dump({"bounding_box_wgs84": list(_LARGE_BOX),
                   # a tenth of a 30 m pixel inside the request
                   "delivered_bounding_box_wgs84": [
                       _LARGE_BOX[0] + 3e-5, _LARGE_BOX[1] + 3e-5,
                       _LARGE_BOX[2] - 3e-5, _LARGE_BOX[3] - 3e-5]},
                  handle)
    assert INSETS.inset_recut_is_needed(*args, _LARGE_BOX) is False


@requires_gdal
def test_warn_rule_fires_on_a_clipped_delivery_and_never_recuts(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    tile = _RadiusTile(0, 0)
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)
    boundary = (0.0048, 0.0048, 0.0052, 0.0052)
    margin = INSETS.INSET_FUNCTIONAL_MARGIN_M / 111120.0
    # Delivered with the full functional margin on three edges and only a
    # third of it on the east: a provider whose data stops.
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30"),
        boundary[0] - margin, boundary[1] - margin,
        boundary[2] + margin / 3.0, boundary[3] + margin, 30.0,
    )
    inset_path = FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30")
    shortfalls = INSETS.inset_delivery_shortfall(inset_path, boundary, 0.5)
    assert set(shortfalls) == {"east"}
    # less the one DELIVERED 30 m pixel the rule tolerates
    assert shortfalls["east"] == pytest.approx(
        2.0 * INSETS.INSET_FUNCTIONAL_MARGIN_M / 3.0 - 30.0, rel=0.05)

    warnings = []
    monkeypatch.setattr(
        INSETS.UI, "loud_warning",
        lambda *args: warnings.append(" ".join(str(a) for a in args)))
    assert INSETS.warn_if_delivered_inset_clips_airport(
        tile, "OTHH", boundary) == 1
    assert "OTHH_copernicusglo30.tif" in warnings[0]
    assert "east short" in warnings[0]
    assert "re-cut would NOT help" in warnings[0]
    # AND IT IS NOT A STALENESS TEST: with no manifest at all the re-cut
    # rule still says reusable, so the clipped raster is never refetched.
    assert INSETS.inset_recut_is_needed(
        0, 0, "OTHH", "COPERNICUSGLO30",
        (boundary[0] - margin, boundary[1] - margin,
         boundary[2] + margin, boundary[3] + margin)) is False


@requires_gdal
def test_warn_rule_is_silent_on_a_fully_delivered_inset(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    patch_inset_code(monkeypatch, "has_gdal", True)
    INSETS.initialize_elevation_providers_dict()
    tile = _RadiusTile(0, 0)
    os.makedirs(FNAMES.airport_inset_directory(0, 0), exist_ok=True)
    boundary = (0.0049, 0.0049, 0.0051, 0.0051)
    margin = INSETS.INSET_FUNCTIONAL_MARGIN_M / 111120.0
    _write_inset_posted_at(
        FNAMES.airport_inset_dem(0, 0, "OTHH", "COPERNICUSGLO30"),
        boundary[0] - margin, boundary[1] - margin,
        boundary[2] + margin, boundary[3] + margin, 30.0,
    )
    warnings = []
    monkeypatch.setattr(INSETS.UI, "loud_warning",
                        lambda *args: warnings.append(args))
    assert INSETS.warn_if_delivered_inset_clips_airport(
        tile, "OTHH", boundary) == 0
    assert warnings == []
    # An unopenable raster is never judged, never guessed.
    assert INSETS.inset_delivery_shortfall(
        str(tmp_path / "absent.tif"), boundary, 0.5) is None


def test_every_strategy_stamps_native_resolution_beside_the_target():
    """A manifest carrying only ``resolution_m`` (the WARP TARGET) leaves
    every reader to call a 1 m lidar cut coarse — the 2026-08-15 N32W098
    class — and makes a manifest-side pixel tolerance uncomputable
    (measured 2026-09-17: 229 usgs3dep manifests on the corpus had no
    ``native_resolution_m``).  Read structurally so a NEW strategy cannot
    reintroduce the omission."""
    import re

    source = inset_code_source()
    # Every manifest literal that states the warp target must state the
    # source's own resolution too; they are three lines apart at most.
    blocks = [match.start() for match in
              re.finditer(r'"resolution_m": target_resolution_m,', source)]
    assert blocks, "the manifest literals moved; fix this twin"
    for start in blocks:
        window = source[max(0, start - 900):start + 200]
        assert '"native_resolution_m"' in window, (
            "a manifest states the warp target without the source's "
            "native resolution near offset %d" % start)



def _stamp_writer_fixture(tmp_path, monkeypatch, insets_on_disk):
    """A tile whose key matches a pre-§B.2 stamp (schema 2026-07-30, no
    ``selection_mode`` / ``selected``) — the shape of every stamp on the
    shared corpus (issue #78)."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(INSETS, "insets_enabled_for_tile", lambda tile: True)
    monkeypatch.setattr(INSETS, "select_provider_definitions",
                        lambda *a, **k: [])
    monkeypatch.setattr(
        INSETS, "_inset_completion_key",
        lambda tile: {"schema": INSETS.INSET_COMPLETION_SCHEMA,
                      "margin_m": 2000.0, "providers": "auto",
                      "level": "auto", "airports_layer": [179210, 1.5],
                      "selection_mode": "All"})
    directory = FNAMES.airport_inset_directory(40, -4)
    os.makedirs(directory, exist_ok=True)
    for name in insets_on_disk:
        with open(os.path.join(directory, name), "wb") as handle:
            handle.write(b"x")
    monkeypatch.setattr(
        INSETS, "list_cached_inset_dems",
        lambda lat, lon: [os.path.join(directory, n) for n in insets_on_disk])
    stamp_path = INSETS.inset_completion_stamp_path(40, -4)
    legacy = json.dumps({
        "schema": INSETS.INSET_COMPLETION_SCHEMA, "margin_m": 2000.0,
        "providers": "auto", "level": "auto",
        "airports_layer": [179210, 1.5],
        "insets": ["LEMD_copernicusglo30.tif", "LEMD_spain5m.tif"],
    }, indent=2, sort_keys=True)
    with open(stamp_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(legacy)

    class _Tile:
        lat, lon = 40, -4
        airport_elevation_providers = "auto"
        inset_selection_keys = ["LEMD"]

    return _Tile(), stamp_path, legacy


def test_a_validating_pre_B2_stamp_is_NOT_rewritten(tmp_path, monkeypatch):
    """Issue #78: the §B.2 payload keys made every pass rewrite a stamp
    ``is_cached`` already accepts — a shared-repo write the guarded
    ``--tile`` build refused.  A stamp-only rewrite is a real data write,
    not churn: the writer must skip it."""
    tile, stamp_path, legacy = _stamp_writer_fixture(
        tmp_path, monkeypatch,
        ["LEMD_copernicusglo30.tif", "LEMD_spain5m.tif"])
    assert INSETS.is_cached(tile) is True
    before = os.stat(stamp_path).st_mtime_ns
    INSETS._write_inset_completion_stamp(tile)
    with open(stamp_path, encoding="utf-8") as handle:
        assert handle.read() == legacy
    assert os.stat(stamp_path).st_mtime_ns == before
    assert not os.path.exists(stamp_path + ".tmp")


def test_a_stamp_missing_an_inset_IS_rewritten(tmp_path, monkeypatch):
    """The skip is for key-field-valid stamps over the SAME inset set: a
    pass that settled a new inset still records it."""
    tile, stamp_path, legacy = _stamp_writer_fixture(
        tmp_path, monkeypatch,
        ["LEMD_copernicusglo30.tif", "LEMD_spain5m.tif", "LETO_spain5m.tif"])
    INSETS._write_inset_completion_stamp(tile)
    with open(stamp_path, encoding="utf-8") as handle:
        stamp = json.load(handle)
    assert stamp["insets"] == ["LEMD_copernicusglo30.tif",
                               "LEMD_spain5m.tif", "LETO_spain5m.tif"]
    assert stamp["selection_mode"] == "All"
    assert stamp["selected"] == ["LEMD"]


def test_a_stamp_with_a_changed_key_field_IS_rewritten(tmp_path, monkeypatch):
    tile, stamp_path, legacy = _stamp_writer_fixture(
        tmp_path, monkeypatch,
        ["LEMD_copernicusglo30.tif", "LEMD_spain5m.tif"])
    with open(stamp_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(legacy.replace("2000.0", "1500.0"))
    assert INSETS.is_cached(tile) is False
    INSETS._write_inset_completion_stamp(tile)
    with open(stamp_path, encoding="utf-8") as handle:
        assert json.load(handle)["margin_m"] == 2000.0
    assert INSETS.is_cached(tile) is True
