"""Tile-wide elevation detail level (the elevation analogue of imagery zoom).

Implements ``docs/specs/elevation-level-spec.md``: the per-tile
``elevation_level`` configuration value ("auto", "30", "10", "5", "1")
selects a tile-wide elevation overlay fetched through the declarative
provider registry of :mod:`O4_Airport_Elevation_Insets`, and drives the
working-grid densification factor.  ``auto`` is byte-inert: every entry
point returns immediately and the historic behaviour is untouched.

Import discipline: :mod:`O4_Airport_Elevation_Insets` is imported lazily
inside functions (it lazily imports this module from
``resolve_working_grid_factor``; keeping both directions lazy avoids any
import-order trap).  No GUI toolkit imports, per the core-module rule.
"""

import collections
import contextlib
import datetime
import json
import os
import threading

import numpy

try:
    from osgeo import gdal

    has_gdal = True
    gdal.UseExceptions()
except Exception:
    has_gdal = False

import O4_Coastline_Band_Detail as BAND_DETAIL
import O4_Coastline_Band_Fill as BAND_FILL
import O4_Coastline_Band_Strip as STRIP
import O4_Elevation_Ladder as LADDER
import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_UI_Utils as UI
from elevation_access import native_store

# Level (metres) -> working-grid densification factor (grid spacing is
# 1/factor arc-seconds).  The "1" level carries meter-class sources on a
# 1/9 arc-second grid (~3.4 m posting), the practical whole-tile ceiling
# for the in-memory raster architecture (spec section 2, honesty rule).
LEVEL_GRID_FACTORS = {30: 1, 10: 3, 5: 6, 1: 9}

# Factors a numeric level may select, coarsest first, for the data cap.
_CAP_CANDIDATE_FACTORS = (1, 3, 6, 9)

# Tolerated posting-vs-source slack in the data cap: a 1/3 arc-second
# grid (10.3 m posting) is allowed to carry a 10 m source.
_POSTING_SLACK = 1.15

# Cells of blend payload per bake strip (bounds bake memory at any grid
# factor); module-level so tests can force multi-strip processing on
# small synthetic rasters.
STRIP_CELL_BUDGET = 4_000_000

# The "90" level selects the 90 m (3 arc-second) BASE class rather than
# a wide-area overlay: it is what "auto" does by default, pinned
# explicitly.  It carries no grid factor and fetches nothing extra, so
# the numeric-level machinery treats it like auto.
BASE_90M_VALUE = "90"

# --- "Auto + coastline" mode (spec section 3.4) -----------------------
COASTLINE_MODE_VALUE = "coastline"

# Band decomposition: the coastline band is fetched as 0.1 degree cells
# of the tile whose centre lies within the configured band width (plus
# the cell half-diagonal) of the OpenStreetMap coastline.
COASTLINE_CELL_DEGREES = 0.1

# Approach-visibility ladder: per-cell warp resolution from the distance
# to the nearest airport bounding box on the tile.  On a 3 degree
# glideslope, 20 km out is roughly 11 nautical miles / 3,400 feet above
# ground (10 m detail plainly visible), 50 km out is roughly 8,500 feet,
# and beyond that sits the 15,000-feet-and-above regime where 1
# arc-second posting suffices -- far cells still buy lidar's vertical
# accuracy on the shoreline, where global bases are at their worst.
COASTLINE_NEAR_AIRPORT_KM = 10.0  # owner 2026-11-29T23:12Z (was 20)
COASTLINE_MID_AIRPORT_KM = 30.0   # owner 2026-11-29T23:12Z (was 50)
COASTLINE_MID_RESOLUTION_M = 20.0


def is_coastline_mode(value):
    """True when an ``elevation_level`` value selects "Auto + coastline"."""
    return (
        isinstance(value, str)
        and value.strip().lower() == COASTLINE_MODE_VALUE
    )


def parse_elevation_level(value):
    """Parse an ``elevation_level`` configuration value.

    Returns the level in metres (one of ``LEVEL_GRID_FACTORS``' keys) or
    ``None`` for "auto" (the default), empty, or anything unrecognised
    (with one warning, so a typo degrades to today's behaviour instead of
    failing the build).
    """
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip().lower()
        # "coastline" is a mode of its own (is_coastline_mode), and "90"
        # is a base-class pin (base_resolution_preference), not numeric
        # levels -- the numeric machinery treats both like auto.
        if value in ("", "auto", COASTLINE_MODE_VALUE, BASE_90M_VALUE):
            return None
    try:
        level = int(float(value))
    except (TypeError, ValueError):
        level = None
    if level not in LEVEL_GRID_FACTORS:
        UI.vprint(
            1,
            "   WARNING: unrecognised elevation_level",
            repr(value),
            "- using auto.",
        )
        return None
    return level


def base_prefers_coarse(value):
    """True when an ``elevation_level`` value wants the 90 m base class.

    "auto" (and its explicit pin "90", and "Auto + coastline") take the
    3 arc-second base tier: small downloads, with the visible detail
    carried by the airport lidar insets (and, for coastline mode, the
    shoreline band).  Numeric levels "30" and finer instead restore the
    historic 1 arc-second base-class preference underneath their
    wide-area overlay.  Unrecognised values degrade to auto (with
    :func:`parse_elevation_level`'s one warning) and therefore prefer
    coarse too.  An explicit non-auto ``base_elevation_source`` always
    overrides this preference at the selection site.
    """
    return parse_elevation_level(value) is None


def grid_posting_metres(factor):
    """North-south posting of the working grid at a densification factor."""
    return GEO.lat_to_m / (3600.0 * factor)


# --- The approach-visibility grading ladder (one function, two tables)
# (approach-graded-elevation-rings-spec §1/§3.1; owner RULINGS 2026-10-01g:
# the coastline level's grading is THE RULE TO GENERALISE, not a parallel
# one).  A rung is (reach in metres from the reference geometry, warp
# resolution in metres, label).  Rungs are listed FINEST FIRST and the
# first rung whose reach covers the distance wins.
ApproachRung = collections.namedtuple(
    "ApproachRung", ("reach_m", "resolution_m", "label")
)

#: Reach of each approach ring, measured from the AERODROME BOUNDARY
#: polygon (owner ruling 2026-10-01g, radii CONFIRMED).
APPROACH_RING_1_REACH_M = 10_000.0
APPROACH_RING_2_REACH_M = 20_000.0

#: A feather is a number of POSTINGS OF THE COARSER SIDE, never a fixed
#: metre count (spec §1: the 60 m feather was sized for the 1 m -> 10 m
#: seam and then reused at a 10 m -> 90 m seam where it is 0.65 of one
#: posting -- that is the defect this mechanism fixes).
APPROACH_RING_FEATHER_POSTINGS = 10

#: Feather widths are rounded to this multiple so the law reads as a
#: round number of metres (10 x 30.92 m -> 300 m, 10 x 92.77 m -> 900 m).
APPROACH_RING_FEATHER_ROUNDING_M = 100.0

#: The BASE elevation class a ring 2 hands back to: 3 arc-second posting.
BASE_CLASS_ARC_SECONDS = 3.0

#: The PER-DEFINITION ring opt-in (owner RULINGS 2026-10-02c, spec §9 Q1).
#: A ``.elv`` carrying ``approach_ring_class=<rung label>`` (``ring2``)
#: may serve approach-ring cells of THAT rung and coarser ones even though
#: its access strategy is not wide-area -- Copernicus GLO-30, a SURFACE
#: model, serving ring 2 (1 arc-second to 20 km) only.  It is eligible
#: only where NO wide-area candidate covers the cell (it ranks after every
#: one of them), it never serves a finer rung (the 1 m core and the 10 m
#: ring are never a DSM), and it never enters
#: :func:`_wide_area_candidate_definitions` -- the tile-wide overlay, the
#: coastline band and the working-grid data cap stay blind to it.
APPROACH_RING_CLASS_KEY = "approach_ring_class"


def approach_rung_ladder():
    """The ring ladder: 10 m to 10 km, 1 arc-second to 20 km, base beyond."""
    return (
        ApproachRung(
            APPROACH_RING_1_REACH_M, round(grid_posting_metres(3), 2), "ring1"
        ),
        ApproachRung(
            APPROACH_RING_2_REACH_M, round(grid_posting_metres(1), 2), "ring2"
        ),
    )


def coastline_rung_ladder():
    """The coastline band's own ladder, VALUES UNCHANGED (spec §9 Q2: keep
    both tables, one function, until a coastline-mode sim read)."""
    return (
        ApproachRung(
            COASTLINE_NEAR_AIRPORT_KM * 1000.0,
            round(grid_posting_metres(3), 2),
            "near",
        ),
        ApproachRung(
            COASTLINE_MID_AIRPORT_KM * 1000.0,
            float(COASTLINE_MID_RESOLUTION_M),
            "mid",
        ),
        ApproachRung(
            float("inf"), round(grid_posting_metres(1), 2), "far"
        ),
    )


#: The provenance-sidecar key recording the ladder rung a graded cell was
#: fetched from (owner RULINGS 2026-10-02f).
SURROUND_RUNG_PROVENANCE_KEY = "ring_rung"

#: One chosen ladder rung: its label, the definition to fetch THROUGH, its
#: native resolution in metres, and its filename token.
SurroundRung = collections.namedtuple(
    "SurroundRung",
    ("label", "definition", "native_resolution_m", "token"),
)


def surround_rung_for_class(definition, class_m):
    """THE one derivation of the ladder RUNG a graded cell of ``class_m``
    is fetched from -- shared by the approach rings and the coastline band
    (owner RULINGS 2026-10-02f, the ruling this function exists for).

    A ring or band cell is a SURROUND: one seamless whole-cell raster of
    the cell's class.  Fetching it through the provider's own definition
    takes RUNG 0 -- for USGS3DEP the 1 m lidar PROJECTS resampled to the
    class, which carry the #130 Aspen hole: KASE's ring-1 cells read
    0.0003-0.99 valid and the bake handed the holes back to the 90 m base.

    THE RULE: the rung is the COARSEST rung whose native resolution is at
    most the class, among the rungs that can be a surround
    (:func:`O4_Airport_Elevation_Insets._rung_can_be_surround` -- never a
    point-cloud tile index, never an AOI polygon POST, never a rung judged
    by airport cover: each lists or serves the AIRPORT, not the cell).
    For USGS3DEP that is the ``1/3 arc-second`` rung at BOTH classes --
    ring 1 (10.29 m) because it is the coarsest rung at or under the
    class, and ring 2 (30.87 m) because it is the coarsest rung the
    provider HAS, which is the ruling's "the same product at 30.87 m":
    one product, one datum, one vintage across the 10 m -> 30 m seam
    (spec section 2).

    The ladder is read WITHOUT a bounding box on purpose: the box turns on
    GLOBAL ASSEMBLY (RULINGS 2026-09-30bm), which would join a global 30 m
    member to the chain and make it the coarsest rung under the ring-2
    class -- handing ring 2 to a DIFFERENT product, datum and vintage than
    ring 1, which is exactly what spec section 2 forbids.  "The provider's
    ladder rung" is the provider's own chain.

    Returns a :class:`SurroundRung`, or ``None`` when the provider has no
    surround-capable rung at or under the class -- it is then not a ring
    source for that class, and the caller walks on to the next candidate
    (the collapse rule, unchanged).
    """
    if definition is None or class_m is None:
        return None
    limit_m = float(class_m)
    best = None
    for rung in _surround_rungs(definition):
        if rung.native_resolution_m > limit_m:
            continue
        if best is not None and \
                rung.native_resolution_m <= best.native_resolution_m:
            # Strictly coarser wins, so a tie keeps the FINEST-FIRST
            # ladder's own order (the file's rung before a cross-provider
            # rung of the same resolution).
            continue
        best = rung
    return best


def _surround_rungs(definition):
    """Every surround-capable rung of the provider's own ladder that
    declares a native resolution, as :class:`SurroundRung`, ladder order."""
    import O4_Airport_Elevation_Insets as INSETS

    for label, rung_definition in INSETS._ladder_rung_definitions(definition):
        if not INSETS._rung_can_be_surround(rung_definition):
            continue
        native_m = INSETS._definition_resolution_m(rung_definition)
        if native_m is None:
            continue
        yield SurroundRung(
            label, rung_definition, native_m, FNAMES.rung_path_token(label)
        )


# --- The coastline band's detail per tier (O4_Coastline_Band_Detail) ----
#: "auto" grades the band by the approach-visibility ladder above.
COASTLINE_LEVEL_AUTO = "auto"
#: The label of a one-rung ladder reaching every cell (the tile overlay's).
COASTLINE_FIXED_TIER = "fixed"


def _coastline_band_level_m(tile):
    """The older single setting's pinned level in metres, or ``None`` for
    "auto" (it pins every tier left at "auto": :func:`_coastline_band_levels`).

    Same values and parsing as ``airport_elevation_level`` (one parser).
    """
    import O4_Airport_Elevation_Insets as INSETS

    return INSETS.parse_airport_elevation_level(
        getattr(tile, "coastline_elevation_level", COASTLINE_LEVEL_AUTO),
        setting="coastline_elevation_level",
    )


def _coastline_band_levels(tile):
    """``{tier: pinned level m, or None for the tier's graded class}``:
    the per-tier settings, the older single setting under them."""
    return BAND_DETAIL.tier_levels(tile, _coastline_band_level_m(tile))


def _coastline_band_ladder(levels):
    """The ladder grading the band: the graded table, its reaches fixed,
    each tier at its pinned level (a tier at "auto" keeps its class)."""
    return tuple(
        rung if levels.get(rung.label) is None
        else rung._replace(resolution_m=float(levels[rung.label]))
        for rung in coastline_rung_ladder()
    )


def _coastline_cell_source(definition, rung, level_m):
    """``(SurroundRung, warp resolution m)`` for one band cell, or
    ``(None, None)`` when the provider has no surround rung for it.

    "auto": the rung at or under the tier's class, warped at the class
    (unchanged).  A pinned level follows ``airport_elevation_level``'s
    rule: never warped finer than the source publishes -- a level finer
    than every surround rung takes the finest one at its native posting.
    """
    source = surround_rung_for_class(definition, rung.resolution_m)
    if level_m is None:
        return (source, rung.resolution_m) if source else (None, None)
    if source is None:
        source = min(
            _surround_rungs(definition) if definition else (),
            key=lambda candidate: candidate.native_resolution_m,
            default=None,
        )
    if source is None:
        return None, None
    return source, max(float(level_m), source.native_resolution_m)


def _coastline_cell_fallbacks(definition, first, level_m):
    """The provider's OTHER surround rungs a pinned band cell falls through
    to when ``first`` (:func:`_coastline_cell_source`) has no coverage
    there: ``[(SurroundRung, warp resolution m)]`` -- the finer rungs
    first (coarsest of them first: each still delivers the level asked),
    then the coarser ones (finest first) -- each warped at
    ``max(level, native)``, never finer than the source publishes.

    "auto" (``level_m`` None) has no fall-through rungs (unchanged).
    MEASURED (+22-160, near / mid / far 1 / 5 / 10 m): the mid and far
    tiers asked USGS3DEP's 1/9 arc-second rung, which has no Hawaii
    coverage, and those cells stood on the 90 m base -- the sea cliffs
    east of Kilauea Point among them.
    """
    if level_m is None or definition is None or first is None:
        return []
    others = [rung for rung in _surround_rungs(definition)
              if rung.label != first.label]
    finer = sorted((r for r in others
                    if r.native_resolution_m <= first.native_resolution_m),
                   key=lambda r: -r.native_resolution_m)
    coarser = sorted((r for r in others
                      if r.native_resolution_m > first.native_resolution_m),
                     key=lambda r: r.native_resolution_m)
    return [(rung, max(float(level_m), rung.native_resolution_m))
            for rung in finer + coarser]


def _coastline_band_grid_factor(cells, levels):
    """Working-grid factor the band stamp records: the larger of the
    "auto" tiers' and the pinned tiers'.

    "auto": 3 when any near-tier cell exists, else 1 (unchanged).  A pinned
    tier densifies like the tile-wide level of the same detail, capped by
    the finest pinned cell actually fetched (:func:`grid_factor_for_level`).
    """
    auto_factor = 3 if any(
        cell["tier"] == "near" and levels.get("near") is None
        for cell in cells) else 1
    pinned = [cell["resolution_m"] for cell in cells
              if levels.get(cell["tier"]) is not None]
    if not pinned:
        return auto_factor
    finest_m = min(pinned)
    level_key = min(
        (key for key in LEVEL_GRID_FACTORS if key >= finest_m),
        default=max(LEVEL_GRID_FACTORS),
    )
    return max(auto_factor, grid_factor_for_level(level_key, finest_m))


def approach_class(distance_m, ladder):
    """The ladder rung serving a point ``distance_m`` from the reference.

    THE one grading function behind both the coastline band's
    approach-visibility tiers and the approach rings (spec §6 row 5).
    Returns the finest rung whose reach covers the distance, or ``None``
    when every rung is out of reach (the ring ladder's "beyond" case --
    the tile's base DEM stands there).
    """
    for rung in ladder:
        if distance_m <= rung.reach_m:
            return rung
    return None


def approach_ring_feather_m(coarser_posting_m):
    """Feather width for a seam whose COARSER side has this posting.

    :data:`APPROACH_RING_FEATHER_POSTINGS` postings of the coarser class,
    rounded to :data:`APPROACH_RING_FEATHER_ROUNDING_M`.
    """
    raw_m = APPROACH_RING_FEATHER_POSTINGS * float(coarser_posting_m)
    return APPROACH_RING_FEATHER_ROUNDING_M * round(
        raw_m / APPROACH_RING_FEATHER_ROUNDING_M
    )


def approach_ring_feathers_m():
    """``{"ring1_m": 300.0, "ring2_m": 900.0}`` -- each ring's OUTER feather,
    sized on the class it hands back to (ring 1 -> ring 2, ring 2 -> base)."""
    ladder = approach_rung_ladder()
    return {
        "ring1_m": approach_ring_feather_m(ladder[1].resolution_m),
        "ring2_m": approach_ring_feather_m(
            BASE_CLASS_ARC_SECONDS * grid_posting_metres(1)
        ),
    }


def grid_factor_for_level(level_m, finest_source_resolution_m):
    """Working-grid factor for a level, capped by the available data.

    The cap keeps memory honest: densifying the grid finer than the
    finest source covering the tile buys nothing (spec section 2).  A
    ``None`` resolution means no wide-area source covers the tile at all,
    in which case the level cannot help and the historic factor 1 grid is
    kept (the caller still applies the max() rule against the airport
    inset auto factor).
    """
    if level_m not in LEVEL_GRID_FACTORS:
        return 1
    if finest_source_resolution_m is None:
        return 1
    effective_resolution_m = max(
        float(level_m), float(finest_source_resolution_m)
    )
    level_factor = LEVEL_GRID_FACTORS[level_m]
    for factor in _CAP_CANDIDATE_FACTORS:
        if grid_posting_metres(factor) <= effective_resolution_m * (
            _POSTING_SLACK
        ):
            return min(factor, level_factor)
    return level_factor


def select_tile_overlay_definition(lat, lon, level_m, providers_config="auto"):
    """Pick the provider definition serving the tile-wide overlay.

    THE ONE LADDER (owner RULINGS 2026-11-27e): the first provider of
    :func:`O4_Elevation_Ladder.providers_for_tile` -- the airport inset
    ranking (``airport_elevation_providers``), the providers whose coverage
    reaches the tile and whose reader reads windows (fetching a whole tile
    through a tile-download strategy would pull an entire national
    campaign at native resolution).  So a tile built at 1 m takes the
    source its airports take.  ``level_m`` chooses only the resolution.
    Returns the winning definition dict or ``None``.
    """
    candidates = _wide_area_candidate_definitions(lat, lon, providers_config)
    return candidates[0] if candidates else None


def _wide_area_candidate_definitions(lat, lon, providers_config="auto"):
    """The ladder's providers that may serve a whole tile, ladder order."""
    return LADDER.providers_for_tile(lat, lon, providers_config)


def finest_wide_area_resolution_m(lat, lon, providers_config="auto"):
    """Native resolution (metres) of the source the tile-wide overlay is
    fetched from (:func:`select_tile_overlay_definition`); used by the
    working-grid data cap.  Returns ``None`` when nothing covers.
    """
    import O4_Airport_Elevation_Insets as INSETS

    definition = select_tile_overlay_definition(
        lat, lon, None, providers_config
    )
    if definition is None:
        return None
    return INSETS._definition_resolution_m(definition)


def resolve_tile_overlay_plan(tile):
    """The single source of truth mapping a tile to its overlay artefact.

    Purely offline and deterministic from the tile configuration and the
    provider registry, so the fetch (step 1) and the bake (steps 1 and 2)
    always agree on the same cache path.  Returns ``None`` when the level
    is auto, GDAL is unavailable, a ``custom_dem`` pins the raster, or no
    wide-area provider covers the tile; otherwise a dict with keys
    ``definition``, ``factor``, ``target_resolution_m``, ``path``.
    """
    raw_value = getattr(tile, "elevation_level", "auto")
    if is_coastline_mode(raw_value):
        return resolve_coastline_band_plan(tile)
    level = parse_elevation_level(raw_value)
    if level is None:
        return None
    if not has_gdal:
        UI.vprint(
            1,
            "   INFO: elevation_level",
            level,
            "requires the GDAL python bindings; keeping auto behaviour.",
        )
        return None
    if getattr(tile, "custom_dem", ""):
        UI.vprint(
            1,
            "   INFO: custom_dem is set; elevation_level",
            level,
            "keeps the custom raster and only densifies the grid.",
        )
        return None
    providers_config = getattr(tile, "airport_elevation_providers", "auto")
    definition = select_tile_overlay_definition(
        tile.lat, tile.lon, level, providers_config
    )
    if definition is None:
        UI.vprint(
            1,
            "   INFO: no wide-area elevation source finer than the base",
            "covers this tile; elevation_level",
            level,
            "has no effect.",
        )
        return None
    import O4_Airport_Elevation_Insets as INSETS

    finest = INSETS._definition_resolution_m(definition)
    factor = grid_factor_for_level(level, finest)
    if factor < LEVEL_GRID_FACTORS[level]:
        UI.vprint(
            1,
            "   INFO: finest source covering this tile is",
            definition["code"],
            "(",
            finest,
            "m ); elevation_level",
            level,
            "capped to a 1/%d arc-second grid." % factor,
        )
    target_resolution_m = round(grid_posting_metres(factor), 2)
    path = FNAMES.tile_overlay_dem(
        tile.lat, tile.lon, definition["code"], target_resolution_m
    )
    plan = {
        "definition": definition,
        "factor": factor,
        "target_resolution_m": target_resolution_m,
        "path": path,
    }
    # A BORDER tile (or a whole-tile no coverage) is fetched per cell
    # through the band's ladder walk (RULINGS 2026-11-27e).
    import O4_Elevation_Overlay_Cells as OVERLAY_CELLS

    cells_path = OVERLAY_CELLS.cellular_overlay_path(
        tile.lat, tile.lon, definition,
        _wide_area_candidate_definitions(
            tile.lat, tile.lon, providers_config),
        target_resolution_m, path,
    )
    if cells_path is not None:
        plan.update(path=cells_path, cellular=True)
    return plan


def ensure_tile_overlay(tile, dico_airports=None):
    """Fetch (or recycle) the tile-wide overlay artefact for the tile.

    Numeric levels: follows the airport-inset orchestration conventions —
    recycle an existing artefact, honour a cached no-coverage negative in
    the overlay ``index.json``, otherwise fetch through
    :func:`O4_Airport_Elevation_Insets.fetch_inset` with the whole-tile
    bounding box ``(lon, lat, lon + 1, lat + 1)``, write the provenance
    sidecar, and record the outcome in the index.  Logs the estimated
    raster size before fetching.  Returns the cached path or ``None``.

    "Auto + coastline" mode dispatches to :func:`ensure_coastline_band`
    instead; ``dico_airports`` (the step-1 airport dictionary) feeds its
    approach-visibility ladder and is unused by numeric levels.
    """
    if is_coastline_mode(getattr(tile, "elevation_level", "auto")):
        return ensure_coastline_band(tile, dico_airports)
    plan = resolve_tile_overlay_plan(tile)
    if plan is None:
        return None
    overlay_path = plan["path"]
    if os.path.isfile(overlay_path):
        UI.vprint(
            2,
            "   Recycling cached tile elevation overlay",
            os.path.basename(overlay_path),
        )
        return overlay_path

    import O4_Airport_Elevation_Insets as INSETS
    import O4_Elevation_Overlay_Cells as OVERLAY_CELLS

    if plan.get("cellular"):
        return OVERLAY_CELLS.ensure_cellular_overlay(tile, plan)
    lat = tile.lat
    lon = tile.lon
    definition = plan["definition"]
    target_resolution_m = plan["target_resolution_m"]
    # Key the index by the artefact's basename stem so different levels
    # (different target resolutions -> different cache files) each carry
    # their own positive/negative record.
    index_key = os.path.splitext(os.path.basename(overlay_path))[0]
    index_path = FNAMES.tile_overlay_index(lat, lon)
    # A recorded no-coverage for the whole tile made the plan cellular
    # (:func:`O4_Elevation_Overlay_Cells.cellular_overlay_path`).
    index = _read_overlay_index(index_path)

    level = parse_elevation_level(
        getattr(tile, "elevation_level", "auto")
    )
    centre_latitude = lat + 0.5
    estimated_columns = max(
        int(GEO.lon_to_m(centre_latitude) / target_resolution_m), 1
    )
    estimated_rows = max(int(GEO.lat_to_m / target_resolution_m), 1)
    estimated_megabytes = (
        estimated_columns * estimated_rows * 4 / (1024.0 * 1024.0)
    )
    UI.vprint(
        1,
        "   Fetching tile elevation overlay from",
        definition["code"],
        "at",
        target_resolution_m,
        "m (about",
        round(estimated_megabytes, 1),
        "MB uncompressed float32 raster).",
    )

    bounding_box = (lon, lat, lon + 1, lat + 1)
    fetch_raised = False
    try:
        provenance = INSETS.fetch_inset(
            definition, bounding_box, target_resolution_m, overlay_path
        )
    except Exception as error:
        # Network/GDAL failures must never abort the build; degrade to the
        # base elevation source instead.  A raised failure is NOT recorded
        # as a no-coverage negative (it may be a transient outage).
        provenance = None
        fetch_raised = True
        UI.vprint(2, "   Tile elevation overlay fetch error:", str(error))
        if getattr(error, "declined_by_cap", False):
            # Too big to ask whole (a cell-sized cap): the tile is asked
            # per cell instead, through the same ladder walk.
            index[index_key] = OVERLAY_CELLS.DECLINED_BY_CAP
            _write_overlay_index(index_path, index)
            cellular = resolve_tile_overlay_plan(tile)
            if cellular is not None and cellular.get("cellular"):
                return OVERLAY_CELLS.ensure_cellular_overlay(tile, cellular)

    if provenance is None:
        if not fetch_raised:
            # A clean "no usable coverage" answer is a durable fact; cache
            # it so a rebuild never re-queries the discovery service --
            # and the tile falls through to the ladder per cell.
            index[index_key] = INSETS.NO_COVERAGE
            _write_overlay_index(index_path, index)
            cellular = resolve_tile_overlay_plan(tile)
            if cellular is not None and cellular.get("cellular"):
                return OVERLAY_CELLS.ensure_cellular_overlay(tile, cellular)
        UI.lvprint(
            0,
            "   WARNING: elevation_level",
            level,
            "was requested but the tile-wide elevation overlay fetch"
            " failed; the build continues on the base elevation source.",
        )
        return None

    provenance = dict(provenance)
    provenance["fetch_date"] = datetime.date.today().isoformat()
    provenance_path = FNAMES.tile_overlay_provenance(
        lat, lon, definition["code"], target_resolution_m
    )
    os.makedirs(os.path.dirname(provenance_path), exist_ok=True)
    with open(provenance_path, "w", newline="\n") as handle:
        json.dump(provenance, handle, indent=2, sort_keys=True)
    index[index_key] = "ok"
    _write_overlay_index(index_path, index)
    return overlay_path


def ensure_coastline_band(tile, dico_airports):
    """Fetch (or recycle) the coastline lidar band for the tile.

    Spec section 3.4.  Loads the tile's OpenStreetMap coastline through
    the pipeline's shared cache (``cached_suffix="coastline"``), selects
    the 0.1 degree cells whose centre lies within
    ``tile.elevation_coastline_band_km`` (plus the cell half-diagonal) of
    the coastline, grades each cell's warp resolution by the
    approach-visibility ladder (distance from the cell centre to the
    nearest airport bounding box from ``dico_airports``), fetches each
    missing cell through the wide-area provider machinery, mosaics the
    cells into a single band VRT, and writes the ``index.json`` stamp
    recording the chosen working-grid factor (3 when any near-airport
    cell exists, else 1) plus per-cell outcomes.  A cell whose raster is
    one constant value everywhere (a fill some providers serve beyond
    their true extent instead of nodata) fails the plausibility probe in
    :func:`O4_Airport_Elevation_Insets.geotiff_is_constant_value` and is
    recorded as no-coverage -- cached and freshly fetched cells alike --
    so the bake keeps the base elevation source there.  Returns the band VRT
    path, or ``None`` when the mode is inactive, GDAL is missing,
    ``custom_dem`` is set, no wide-area provider covers the tile, the
    tile has no coastline, or nothing could be fetched.  Failures never
    raise; they degrade loudly like the numeric-level fetch.
    """
    if not is_coastline_mode(getattr(tile, "elevation_level", "auto")):
        return None
    if not has_gdal:
        UI.vprint(
            1,
            "   INFO: elevation_level coastline requires the GDAL python"
            " bindings; keeping auto behaviour.",
        )
        return None
    if getattr(tile, "custom_dem", ""):
        UI.vprint(
            1,
            "   INFO: custom_dem is set; the coastline elevation band is"
            " skipped (the custom raster is kept).",
        )
        return None

    lat = tile.lat
    lon = tile.lon
    providers_config = getattr(tile, "airport_elevation_providers", "auto")
    # THE ONE LADDER (RULINGS 2026-11-27e): every cell walks the airport
    # inset list; nothing in it that may serve a cell reaches the tile ->
    # nothing to fetch (checked before the coastline download).
    if not _band_cell_providers(
        (lon, lat, lon + 1, lat + 1), float("inf"), providers_config
    ):
        UI.vprint(
            1,
            "   INFO: no elevation source that can serve a 0.1 degree cell"
            " covers this tile; the coastline elevation band has no"
            " effect.",
        )
        return None

    # Coastline geometry through the pipeline's shared cache (the vector
    # step prefetches the very same query, so no extra download here).
    import O4_OSM_Utils as OSM

    coastline_layer = OSM.OSM_layer()
    if not OSM.OSM_queries_to_OSM_layer(
        ['way["natural"="coastline"]'],
        coastline_layer,
        lat,
        lon,
        [],
        cached_suffix="coastline",
    ):
        UI.lvprint(
            0,
            "   WARNING: the coastline download for the elevation band"
            " failed; the band is skipped and the build continues.",
        )
        return None
    coastline = OSM.OSM_to_MultiLineString(coastline_layer, lat, lon)
    # OSM_to_MultiLineString subtracts (lon, lat) from every node, so the
    # geometry is in TILE-RELATIVE degree offsets (x = longitude offset,
    # y = latitude offset, each roughly 0..1 within the tile).
    if coastline.is_empty:
        UI.vprint(
            1,
            "   INFO: this tile has no coastline; the elevation band is"
            " skipped.",
        )
        return None

    from shapely.affinity import scale as _scale_geometry
    from shapely.geometry import Point

    metres_per_degree_longitude = GEO.lon_to_m(lat + 0.5)
    metres_per_degree_latitude = GEO.lat_to_m
    # Work in a metre-scaled plane so shapely's .distance is metric.
    scaled_coastline = _scale_geometry(
        coastline,
        xfact=metres_per_degree_longitude,
        yfact=metres_per_degree_latitude,
        origin=(0.0, 0.0),
    )
    cell_half_diagonal_m = 0.5 * (
        (COASTLINE_CELL_DEGREES * metres_per_degree_longitude) ** 2
        + (COASTLINE_CELL_DEGREES * metres_per_degree_latitude) ** 2
    ) ** 0.5
    band_reach_m = (
        float(getattr(tile, "elevation_coastline_band_km", 5.0)) * 1000.0
        + cell_half_diagonal_m
    )

    # Airport bounding boxes (west, south, east, north) drive the
    # approach-visibility ladder; none -> every cell is a far-tier cell.
    import O4_Airport_Elevation_Insets as INSETS

    if dico_airports:
        # The SETTING's box, not the trimmed inset box (RULINGS
        # 2026-10-26t trims the fetch; the band's tiers are not its
        # subject).
        airport_boxes = list(
            INSETS._airport_bounding_boxes(
                tile,
                dico_airports,
                # The tile's own inset selection (ICAO-only by default):
                # the band's near/mid tiers follow the same airports the
                # insets do, never every ULM strip in the tile (owner
                # 2026-11-30T00:02Z, LESO: 12 cells at 1 m).
                only=INSETS.inset_keys(
                    dico_airports, INSETS.resolved_inset_mode(tile)),
                margin_m=getattr(
                    tile, "airport_elevation_inset_margin_m", 2000.0
                ),
            ).values()
        )
    else:
        airport_boxes = []

    # THE shared grading function (spec section 6 row 5): the band's own
    # ladder table, graded by :func:`approach_class` -- the same function
    # the approach rings use, values unchanged (section 9 Q2).
    # Each tier's pinned detail (coastline_detail_*_m, the older single
    # coastline_elevation_level under them) replaces that tier's class.
    band_levels = _coastline_band_levels(tile)
    band_ladder = _coastline_band_ladder(band_levels)
    # #2335: each cell is fetched only over the band's shore strip.
    shore_strip = _coastline_band_strip(tile)

    def _nearest_airport_distance_m(cell_centre_lon, cell_centre_lat):
        """Metre distance to the nearest airport box (0 inside), inf if none.

        True point-to-rectangle distance under axis-aligned metre scaling:
        the nearest point on an axis-aligned box is the per-axis clamp, and
        independent axis scaling preserves that, so each axis gap is scaled
        by its own metres-per-degree factor before combining.
        """
        best = float("inf")
        for west, south, east, north in airport_boxes:
            gap_longitude_deg = max(
                west - cell_centre_lon, 0.0, cell_centre_lon - east
            )
            gap_latitude_deg = max(
                south - cell_centre_lat, 0.0, cell_centre_lat - north
            )
            distance_m = (
                (gap_longitude_deg * metres_per_degree_longitude) ** 2
                + (gap_latitude_deg * metres_per_degree_latitude) ** 2
            ) ** 0.5
            if distance_m < best:
                best = distance_m
        return best

    # Select coastal cells and grade each by the approach ladder.
    cells = []
    #: Cells whose class the provider has no surround-capable rung for
    #: (RULINGS 2026-10-02f): the base elevation source stands there.
    cells_without_a_rung = 0
    #: Cells the shore strip misses entirely (#2335): nothing is fetched.
    cells_off_the_strip = 0
    cell_count = 10  # a 1 degree tile is a 10 x 10 grid of 0.1 degree cells
    for cell_column in range(cell_count):
        for cell_row in range(cell_count):
            centre_offset_longitude = (
                cell_column + 0.5
            ) * COASTLINE_CELL_DEGREES
            centre_offset_latitude = (
                cell_row + 0.5
            ) * COASTLINE_CELL_DEGREES
            distance_to_coast_m = scaled_coastline.distance(
                Point(
                    centre_offset_longitude * metres_per_degree_longitude,
                    centre_offset_latitude * metres_per_degree_latitude,
                )
            )
            if distance_to_coast_m > band_reach_m:
                continue
            centre_longitude = lon + centre_offset_longitude
            centre_latitude = lat + centre_offset_latitude
            airport_distance_m = _nearest_airport_distance_m(
                centre_longitude, centre_latitude
            )
            rung = approach_class(airport_distance_m, band_ladder)
            tier = rung.label
            # THE SAME RULING AS THE RINGS (2026-10-02f): a band cell is a
            # SURROUND of its tier's class, so it is fetched from the
            # ladder rung whose native resolution is at most that class --
            # one derivation site, shared (the band took the ring's defect
            # through the very same no-ladder ``fetch_inset`` call).
            needed_area = STRIP.cell_strip(shore_strip, approach_ring_cell_box(
                lat, lon, cell_column, cell_row))
            sources = _band_cell_sources(
                lat, lon, cell_column, cell_row, rung, band_levels[tier],
                providers_config, needed_area=needed_area,
            )
            if not sources:
                cells_without_a_rung += 1
                continue
            if needed_area is not None and needed_area.is_empty:
                cells_off_the_strip += 1
                continue
            cells.append(
                dict(
                    sources[0],
                    column=cell_column,
                    row=cell_row,
                    tier=tier,
                    sources=sources,
                    needed_area=needed_area,
                )
            )

    if cells_without_a_rung:
        UI.vprint(
            1,
            "   INFO:",
            cells_without_a_rung,
            "coastline band cell(s) have no provider of the elevation"
            " ladder with a rung at or under their class (owner rulings"
            " 2026-10-02f, 2026-11-27e); the base elevation source stands"
            " there.",
        )
    if cells_off_the_strip:
        UI.vprint(
            2, "   INFO:", cells_off_the_strip, "coastline band cell(s) hold"
            " none of the shore strip; nothing is fetched there (#2335).")
    if not cells:
        UI.vprint(
            1,
            "   INFO: no tile cell lies within the coastline band; the"
            " elevation band is skipped.",
        )
        return None

    code = _band_provider_code(cells)
    pinned = any(level is not None for level in band_levels.values())
    if pinned:
        UI.vprint(
            1,
            "   Coastline elevation band from",
            code,
            "-",
            len(cells),
            "cell(s), detail near / mid / far (m):",
            " / ".join("auto" if band_levels[tier] is None
                       else "%g" % band_levels[tier]
                       for tier, _name in BAND_DETAIL.TIER_SETTINGS),
        )
    fine_warning = BAND_DETAIL.fine_cell_warning(cells)
    if fine_warning:
        UI.vprint(1, fine_warning)
    near_tier_cells = sum(1 for cell in cells if cell["tier"] == "near")
    mid_tier_cells = sum(1 for cell in cells if cell["tier"] == "mid")
    far_tier_cells = sum(1 for cell in cells if cell["tier"] == "far")
    UI.vprint(
        2 if pinned else 1,
        "   Coastline elevation band from",
        code,
        "-",
        len(cells),
        "cell(s) (",
        near_tier_cells,
        "near /",
        mid_tier_cells,
        "mid /",
        far_tier_cells,
        "far ).",
    )

    band_directory = FNAMES.coastline_band_directory(lat, lon)
    os.makedirs(band_directory, exist_ok=True)
    stamp_path = FNAMES.coastline_band_index(lat, lon)
    previous_stamp = _read_coastline_band_stamp(stamp_path)
    # Preserve every previously recorded per-cell negative when rewriting.
    cell_outcomes = {
        stem: outcome
        for stem, outcome in previous_stamp.get("cells", {}).items()
        if outcome == INSETS.NO_COVERAGE
    }

    def _discard_implausible_cell(cell_path, stem):
        """Delete a constant-value cell and record a durable negative.

        Some providers fill windows beyond their true data extent with a
        constant value instead of nodata (the Spanish PNOA Web Coverage
        Service serves 0.0 over Portugal), which would bake the coast
        flat to that constant; recording no-coverage makes the bake fall
        back to the base elevation source there.
        """
        try:
            os.remove(cell_path)
        except OSError:
            pass
        cell_outcomes[stem] = INSETS.NO_COVERAGE
        UI.vprint(
            1,
            "   INFO: coastline band cell",
            stem,
            "is one constant value everywhere (a fill served beyond the"
            " provider's true extent); recording no coverage so the base"
            " elevation source is kept there.",
        )

    for cell in cells:
        # THE LADDER'S FALL-THROUGH (RULINGS 2026-11-27e): a provider
        # answering no coverage, a fill or a failure gives the cell to the
        # next one, as an airport inset's ranking does.
        for source in cell["sources"]:
            if _band_cell_answered(
                source, cell, lat, lon, cell_outcomes,
                _discard_implausible_cell,
            ):
                cell.update(source)
                cell["answered"] = True
                break
    asked_fills = dict(previous_stamp.get("fills_asked", {}))
    _fill_band_cells(tile, [cell for cell in cells if cell.get("answered")],
                     cell_outcomes, asked_fills)

    existing_cells = [cell for cell in cells if cell.get("answered")]
    unanswered = len(cells) - len(existing_cells)
    if unanswered and existing_cells:
        UI.vprint(
            1, "   INFO: %d of %d coastline band cell(s) got no data from"
            " any rung of the elevation ladder; the base elevation source"
            " stands there." % (unanswered, len(cells)))
    coarse = [cell for cell in existing_cells
              if band_levels[cell["tier"]] is not None and
              cell["source_rung"].native_resolution_m > max(
                  band_levels[cell["tier"]],
                  cell["sources"][0]["source_rung"].native_resolution_m)]
    if coarse:
        UI.vprint(
            1, "   INFO: no source at the detail asked holds data in these"
            " coastline band cells; a coarser one stands there:",
            ", ".join("%02d_%02d (%s, %g m)" % (
                cell["column"], cell["row"], cell["code"],
                cell["resolution_m"]) for cell in coarse))
    if existing_cells:
        code = _band_provider_code(existing_cells)
    if not existing_cells:
        stamp = {
            "provider": code,
            "factor": 1,
            "cells": cell_outcomes,
            "checked": datetime.date.today().isoformat(),
        }
        if asked_fills:
            stamp["fills_asked"] = asked_fills
        _write_coastline_band_stamp(stamp_path, stamp)
        UI.lvprint(
            0,
            "   WARNING: no coastline band cell could be fetched for this"
            " tile; the build continues on the base elevation source.",
        )
        return None

    vrt_path = FNAMES.coastline_band_vrt(lat, lon, code)
    mosaic = gdal.BuildVRT(
        vrt_path,
        # the fills first: each lies under the sources before it
        [fill["cut"] for cell in existing_cells
         for fill in reversed(cell.get("fills", []))]
        + [cell["path"] for cell in existing_cells],
        options=gdal.BuildVRTOptions(
            resolution="highest",
            resampleAlg="bilinear",
            srcNodata=-32768,
            VRTNodata=-32768,
        ),
    )
    # Release the handle so the virtual mosaic is flushed to disk.
    mosaic = None

    band_factor = _coastline_band_grid_factor(existing_cells, band_levels)
    stamp = {
        "provider": code,
        "factor": band_factor,
        "finest_resolution_m": min(
            cell["resolution_m"] for cell in existing_cells
        ),
        "vrt": os.path.basename(vrt_path),
        "cells": cell_outcomes,
        "checked": datetime.date.today().isoformat(),
    }
    parts = {stem: part.wkt for cell in existing_cells
             for (stem, part) in cell.get("parts", {}).items()}
    if parts:
        stamp["parts"] = parts
    if asked_fills:
        stamp["fills_asked"] = asked_fills
    _write_coastline_band_stamp(stamp_path, stamp)
    return vrt_path


def _fill_band_cells(tile, cells, outcomes, asked):
    """Complete every answered band cell its source covers only in part
    (:mod:`O4_Coastline_Band_Fill`)."""
    import O4_Airport_Elevation_Insets as INSETS
    from shapely import wkt as shapely_wkt
    from shapely.geometry import box as shapely_box

    sea = None
    for cell in cells:
        if cell.get("needed_area") is None:
            continue
        if sea is None:
            sea = shapely_wkt.loads(
                _tile_sea_wkt(tile) or "POLYGON EMPTY")
        box = approach_ring_cell_box(
            tile.lat, tile.lon, cell["column"], cell["row"])

        def ask(source, hole, cell=cell):
            answers = {}
            if _band_cell_answered(
                    source, dict(cell, needed_area=hole), tile.lat, tile.lon,
                    answers, lambda _path, stem: answers.update(
                        {stem: INSETS.NO_COVERAGE}),
                    label="Coastline band fill"):
                return True
            return False if answers else None

        BAND_FILL.complete_cell(
            cell, box, shapely_box(*box).difference(sea),
            ask, lambda source: _stands_in(source["code"])
            or _recorded_negative(outcomes, source["stem"]), asked)
        for fill in cell.get("fills", []):
            outcomes[fill["stem"]] = _CELL_OK
            UI.vprint(1, "   INFO: coastline band cell", cell["stem"],
                      "covers its shore only in part;", fill["stem"],
                      "fills what is missing.")


def _band_cell_providers(box, class_m, providers_config):
    """The elevation ladder's providers that may serve a band cell."""
    return LADDER.providers_for_cell(box, class_m, providers_config)


def _band_cell_sources(lat, lon, column, row, rung, level_m,
                       providers_config, cell_path=None, needed_area=None):
    """Every ladder provider that can serve one band cell of ``rung``, in
    ladder order: ``{code, source_rung, resolution_m, path, stem}``.
    ``cell_path`` names the cache (default the band's own cells; the
    cellular tile overlay passes its own)."""
    box = approach_ring_cell_box(lat, lon, column, row)
    sources = []
    for definition in _band_cell_providers(
        box, rung.resolution_m, providers_config
    ):
        source_rung, resolution_m = _coastline_cell_source(
            definition, rung, level_m
        )
        if source_rung is None:
            continue
        for (one_rung, one_m) in [(source_rung, resolution_m)] + \
                _coastline_cell_fallbacks(definition, source_rung, level_m):
            path = (cell_path or FNAMES.coastline_band_cell_dem)(
                lat, lon, column, row, definition["code"], one_m,
                one_rung.token,
            )
            sources.append({
                "code": definition["code"],
                "source_rung": one_rung,
                "resolution_m": one_m,
                "path": path,
                "stem": os.path.splitext(os.path.basename(path))[0],
            })
    # #2335: the tier's level (pinned, else its class) picks the source
    # closest to it without being coarser, before the ladder's priority.
    return LADDER.prefer_requested_level(
        sources, rung.resolution_m if level_m is None else level_m,
        lambda source: source["source_rung"].native_resolution_m,
        lambda source: _stands_in(source["code"]),
        _held_sources(
            sources, lambda source: source["path"], needed_area,
            approach_ring_cell_box(lat, lon, column, row),
            lambda path: _cell_too_sparse(path, needed_area)),
    )


def _held_sources(sources, path_of, needed, box, sparse=None):
    """The ``held`` predicate of one cell's sources (RULINGS 2026-11-30e):
    the rasters on disk that cover the need; none, the sources whose finer
    raster of the same rung does (cut from it without a request).  A raster
    ``sparse`` says holds too little is not held (#2351); the rings pass
    none: their stamp's answers stand until a refresh."""
    from elevation_access import cell_flight

    def covers(source):
        path = path_of(source)
        return bool(path) and os.path.isfile(path) and \
            cell_flight.missing_area(path, needed, box) is None and not (
                sparse is not None and sparse(path))

    def finer(source):
        return cell_flight.finer_held(
            source["path"], needed, box, sparse) is not None

    return covers if any(covers(source) for source in sources) else finer


def _stands_in(code):
    """Does provider ``code`` only stand in where no ground survey serves:
    a GLOBAL one, or a surface model (a stereo or building-masked model)?"""
    import O4_Airport_Elevation_Insets as INSETS

    definition = INSETS.elevation_providers_dict.get(code) or {}
    return bool(
        str(definition.get("country", "")).strip().upper() == "GLOBAL"
        or definition.get(INSETS.SURFACE_MODEL_BUILDING_MASKING)
        or definition.get(INSETS.STEREO_SURFACE_MODEL))


def _band_provider_code(cells):
    """The provider most band cells come from (ladder order breaks a
    tie): it names the band's mosaic and stamp."""
    counts = collections.Counter(cell["code"] for cell in cells)
    best = max(counts.values())
    return next(cell["code"] for cell in cells if counts[cell["code"]] == best)


def _band_cell_answered(source, cell, lat, lon, cell_outcomes, discard,
                        label="Coastline band cell"):
    """Ask one provider for one band cell; True when it holds data.

    A cached raster is recycled after the same plausibility probes a
    fresh fetch gets (#1340 provider fill, the constant-value fill); a
    durable no-coverage negative is honoured without a query; a clean
    "no usable coverage" answer is recorded durable; a raised failure is
    NOT (it may be a transient outage) -- every one of them hands the
    cell to the next provider of the ladder.
    """
    import O4_Airport_Elevation_Insets as INSETS

    path = source["path"]
    stem = source["stem"]
    definition = source["source_rung"].definition
    box = approach_ring_cell_box(lat, lon, cell["column"], cell["row"])
    if os.path.isfile(path):
        INSETS.mask_fetched_provider_fill(path, definition, label=stem)
        if INSETS.geotiff_is_constant_value(path):
            discard(path, stem)
            return False
        if cell_outcomes.get(stem) != INSETS.NO_COVERAGE:
            _complete_held_cell(source, cell, box, label)
        if _cell_too_sparse(path, cell.get("needed_area")):
            # recorded "ok" by an older engine: no coverage, asked no more
            UI.vprint(1, "   INFO:", label.lower(), stem, "holds (almost) no"
                      " data; it falls through to the next source.")
            cell_outcomes[stem] = INSETS.NO_COVERAGE
            return False
        cell_outcomes[stem] = "ok"
        return True
    if _recorded_negative(cell_outcomes, stem):
        return False
    outcome, detail = _fetch_cell(
        definition,
        box,
        source["resolution_m"],
        path,
        needed_area=cell.get("needed_area"),
    )
    if outcome == _CELL_RAISED:
        UI.vprint(2, "   " + label + " fetch error at", stem, ":",
                  str(detail))
        return False
    if outcome == _CELL_CONSTANT:
        discard(path, stem)
        return False
    if outcome != _CELL_OK:
        cell_outcomes[stem] = INSETS.NO_COVERAGE
        return False
    cell_outcomes[stem] = _CELL_OK
    return True


def _recorded_negative(cell_outcomes, stem):
    """Is ``stem`` a recorded no-coverage -- under its own name or another
    resolution's: the warp size changes nothing about what the provider's
    rung holds over the cell, so it is learnt once."""
    import O4_Airport_Elevation_Insets as INSETS

    (rung, _, _metres) = stem.rpartition("_")
    return any(outcome == INSETS.NO_COVERAGE and (
        other == stem or rung and other.rpartition("_")[0] == rung)
        for other, outcome in cell_outcomes.items())


#: ``{(path, mtime, size, area): bool}`` of :func:`_cell_too_sparse`: one
#: build's walk asks it of the same held cell several times.
_sparse_cache = {}


def _cell_too_sparse(path, needed_area):
    """:func:`_holds_too_little`, read once per file state and area."""
    try:
        state = os.stat(path)
    except OSError:
        return False
    key = (path, state.st_mtime_ns, state.st_size,
           None if needed_area is None else hash(needed_area.wkb))
    if key not in _sparse_cache:
        _sparse_cache[key] = _holds_too_little(path, needed_area)
    return _sparse_cache[key]


def _holds_too_little(path, needed_area):
    """Does a cell raster hold too little to answer its cell (#2315)?  No
    valid sample at all; or, where the shore strip is known, under the
    airport inset's own minimum share (``INSET_MIN_VALID_FRAC``) of it --
    the rest of the cell is sea nobody asked for."""
    import O4_Airport_Elevation_Insets as INSETS
    from elevation_access import warp

    if not has_gdal or not os.path.isfile(path):
        return False
    if not warp._geotiff_has_valid_data(path):
        return True
    if needed_area is None or needed_area.is_empty:
        return False
    return warp.valid_fraction_within(
        path, needed_area) < INSETS.INSET_MIN_VALID_FRAC


def _complete_held_cell(source, cell, box, label):
    """A held cell fetched for another strip (RULINGS 2026-11-30e): only
    what it lacks of this need is fetched and merged; a failure keeps the
    held cell."""
    from elevation_access import cell_flight

    if cell_flight.missing_area(
            source["path"], cell.get("needed_area"), box) is None:
        return
    outcome, detail = _fetch_cell(
        source["source_rung"].definition, box, source["resolution_m"],
        source["path"], needed_area=cell.get("needed_area"))
    if outcome == _CELL_RAISED:
        UI.vprint(2, "   " + label, source["stem"],
                  "keeps the part it holds:", str(detail))


#: :func:`_fetch_cell`'s outcomes beside ``NO_COVERAGE``.
_CELL_OK = "ok"
_CELL_CONSTANT = "constant"
_CELL_RAISED = "raised"


def _fetch_cell(definition, box, resolution_m, path, needed_area=None,
                refresh=False, partial=None):
    """Ask one provider for one 0.1 degree cell -- THE one fetch every
    graded-cell walk shares (coastline band, approach rings, the cellular
    tile overlay).  Returns ``(outcome, detail)``:

    * ``(_CELL_OK, provenance)`` -- data written to ``path``;
    * ``(NO_COVERAGE, None)`` -- a clean "no usable coverage" (durable);
    * ``(_CELL_CONSTANT, None)`` -- one constant value everywhere, a fill
      served beyond the provider's true extent (the caller discards the
      raster; durable);
    * ``(_CELL_RAISED, error)`` -- a raised failure, never durable (it may
      be a transient outage).

    Every one but ``_CELL_OK`` hands the cell to the next ladder provider.
    ``needed_area`` (EPSG:4326 geometry, the band's shore strip in the
    cell, #2335) limits the fetch to the sub-requests and index tiles that
    meet it (:mod:`elevation_access.needed_area`); the rest is nodata.
    One flight per raster, held data first and only the missing part asked
    for (:mod:`elevation_access.cell_flight`): an ``OK`` whose detail is
    ``None`` was written by another flight.
    """
    import O4_Airport_Elevation_Insets as INSETS
    from elevation_access import cell_flight

    outcome, detail = cell_flight.obtain_cell(
        path, lambda written: INSETS.fetch_inset(definition, box,
                                                 resolution_m, written),
        box, resolution_m, INSETS.geotiff_is_constant_value,
        needed=needed_area, refresh=refresh, partial=partial,
        sparse=lambda written: _cell_too_sparse(written, needed_area))
    if outcome == cell_flight.OK:
        # no detail: another flight wrote it, for a need of its own
        if detail is None and _cell_too_sparse(path, needed_area):
            return INSETS.NO_COVERAGE, None
        return _CELL_OK, detail
    if outcome == cell_flight.CONSTANT:
        return _CELL_CONSTANT, None
    if outcome == cell_flight.RAISED:
        return _CELL_RAISED, detail
    return INSETS.NO_COVERAGE, None


def _held_whole(path):
    """Is ``path`` on disk, holding its WHOLE cell (not a shore strip)?"""
    from elevation_access import cell_flight

    return os.path.isfile(path) and not cell_flight.is_partial(path)


def resolve_coastline_band_plan(tile):
    """Plan-shaped view of the cached coastline band (stamp-driven).

    The coastline analogue of :func:`resolve_tile_overlay_plan`: purely
    disk-state-driven (the ``index.json`` stamp written by
    :func:`ensure_coastline_band`), so both build steps agree without a
    fetch.  Returns ``None`` when the mode is inactive, GDAL is missing,
    ``custom_dem`` is set, or no stamp/VRT exists; otherwise a dict with
    the same keys the bake consumes: ``definition`` (a minimal
    ``{"code": ...}`` from the stamp), ``factor``,
    ``target_resolution_m`` (the finest cell resolution in the band) and
    ``path`` (the band VRT).
    """
    if not is_coastline_mode(getattr(tile, "elevation_level", "auto")):
        return None
    if not has_gdal:
        return None
    if getattr(tile, "custom_dem", ""):
        return None
    stamp_path = FNAMES.coastline_band_index(tile.lat, tile.lon)
    stamp = _read_coastline_band_stamp(stamp_path)
    if not stamp:
        return None
    vrt_name = stamp.get("vrt")
    if not vrt_name:
        return None
    vrt_path = os.path.join(
        FNAMES.coastline_band_directory(tile.lat, tile.lon), vrt_name
    )
    if not os.path.isfile(vrt_path):
        return None
    return {
        "definition": {"code": stamp["provider"]},
        "factor": int(stamp["factor"]),
        "target_resolution_m": stamp["finest_resolution_m"],
        "path": vrt_path,
    }


def coastline_grid_factor(tile):
    """Working-grid factor recorded in the coastline band stamp.

    Returns 1 when no stamp exists (band never fetched -- the grid stays
    historic, keeping the mode inert until step 1 has run).
    """
    stamp = _read_coastline_band_stamp(
        FNAMES.coastline_band_index(tile.lat, tile.lon)
    )
    try:
        return int(stamp["factor"])
    except (KeyError, TypeError, ValueError):
        return 1


def _read_coastline_band_stamp(stamp_path):
    """Read the coastline band ``index.json`` stamp (factor + cell outcomes).

    Returns an empty dictionary when the stamp does not exist yet or cannot
    be parsed, mirroring :func:`_read_overlay_index`.
    """
    if not os.path.isfile(stamp_path):
        return {}
    try:
        with open(stamp_path, "r") as handle:
            return json.load(handle)
    except Exception:
        return {}


def _write_coastline_band_stamp(stamp_path, stamp):
    """Write the coastline band stamp, creating its directory."""
    os.makedirs(os.path.dirname(stamp_path), exist_ok=True)
    with open(stamp_path, "w", newline="\n") as handle:
        json.dump(stamp, handle, indent=2, sort_keys=True)


def _read_overlay_index(index_path):
    """Read the tile-overlay discovery index (positives and negatives).

    Returns an empty dictionary when the index does not exist yet or cannot
    be parsed, mirroring the airport-inset ``_read_index`` conventions.
    """
    if not os.path.isfile(index_path):
        return {}
    try:
        with open(index_path, "r") as handle:
            return json.load(handle)
    except Exception:
        return {}


def _write_overlay_index(index_path, index):
    """Write the tile-overlay discovery index, creating its directory."""
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path, "w", newline="\n") as handle:
        json.dump(index, handle, indent=2, sort_keys=True)


def bake_tile_overlay_into_alt_dem(tile):
    """Blend the cached tile-wide numeric-level overlay into ``alt_dem``.

    The numeric-``elevation_level`` caller of
    :func:`bake_overlay_layer_into_alt_dem`: ONE layer, the whole tile as
    its region (none), feathered over
    ``airport_elevation_inset_feather_m``.  Byte-identical to the
    pre-refactor behaviour (spec section 6 row 4; twin
    ``test_elevation_level.py``).

    Returns ``True`` when at least one strip blended overlay data.
    """
    plan = resolve_tile_overlay_plan(tile)
    if plan is None:
        return False
    if tile.dem is None or tile.dem.alt_dem is None:
        return False
    overlay_path = plan["path"]
    if not os.path.isfile(overlay_path):
        return False
    outcome = bake_overlay_layer_into_alt_dem(
        tile,
        overlay_path,
        feather_m=float(
            getattr(tile, "airport_elevation_inset_feather_m", 60.0)
        ),
        region=None,
        label="tile elevation overlay",
        shore=True,
    )
    if outcome["blended"]:
        tile.dem.tile_overlay_provenance = {
            "provider": plan["definition"]["code"],
            "path": overlay_path,
            "target_resolution_m": plan["target_resolution_m"],
        }
        if plan.get("cellular"):
            import O4_Elevation_Overlay_Cells as OVERLAY_CELLS

            tile.dem.tile_overlay_provenance["cell_providers"] = (
                OVERLAY_CELLS.recorded_cell_providers(overlay_path))
        UI.vprint(
            1,
            "   Tile elevation overlay baked:",
            plan["definition"]["code"],
            "at",
            plan["target_resolution_m"],
            "m.",
        )
    return outcome["blended"]


def _region_strip_mask(
    region_wkt, grid_x, grid_y, row_start, row_stop, x_step, y_step
):
    """Boolean mask of the working-grid rows ``[row_start, row_stop)`` that
    lie INSIDE ``region_wkt`` (EPSG:4326 degrees).

    The exact ring-union mask of spec section 3.2: the region polygon is
    rasterised onto a MEM raster of exactly this strip's cells, so a ring
    edge is the polygon's edge rather than a cell-grid staircase.  No new
    geometry code -- GDAL's own rasteriser.
    """
    from osgeo import ogr, osr
    from elevation_access.gdal_support import memory_vector_driver

    columns = len(grid_x)
    rows = int(row_stop) - int(row_start)
    raster = gdal.GetDriverByName("MEM").Create(
        "", columns, rows, 1, gdal.GDT_Byte
    )
    # Pixel-AREA geotransform around the grid's cell CENTRES.
    raster.SetGeoTransform(
        (
            float(grid_x[0]) - 0.5 * x_step,
            x_step,
            0.0,
            float(grid_y[row_start]) + 0.5 * y_step,
            0.0,
            -y_step,
        )
    )
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    raster.SetProjection(srs.ExportToWkt())
    source = memory_vector_driver().CreateDataSource("region")
    try:
        layer = source.CreateLayer("region", srs, ogr.wkbPolygon)
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromWkt(region_wkt))
        layer.CreateFeature(feature)
        feature = None
        gdal.RasterizeLayer(raster, [1], layer, burn_values=[1])
        mask = raster.GetRasterBand(1).ReadAsArray()
    finally:
        source = None
        raster = None
    if mask is None:
        return numpy.zeros((rows, columns), dtype=bool)
    return mask.astype(bool)


def _tile_sea_wkt(tile):
    """The tile's OSM sea (the tree's single SEA/LAND partition,
    ``O4_Vector_Map.sea_area_from_coastline`` over the coastline already
    on disk) as EPSG:4326 WKT, or ``None`` when there is no coastline.
    Read once per tile."""
    memo = getattr(tile, "_shore_sea_wkt", "unset")
    if memo != "unset":
        return memo
    wkt = None
    try:
        import O4_Vector_Map as VMAP
        from shapely.affinity import translate

        coastline, custom = VMAP.cached_coastline_multilinestring(tile)
        if coastline is not None and not coastline.is_empty:
            sea = VMAP.sea_area_from_coastline(
                coastline, tile.lat, tile.lon, custom)
            if not sea.is_empty:
                wkt = translate(sea, xoff=tile.lon, yoff=tile.lat).wkt
    except Exception as error:
        UI.vprint(1, "   WARNING: the coastline sea is unreadable for the"
                  " elevation layer's shore (", type(error).__name__,
                  "); its holes are filled as land.")
    try:
        tile._shore_sea_wkt = wkt
    except Exception:                                      # pragma: no cover
        pass
    return wkt


def _coastline_band_strip(tile):
    """The band's shore strip (:func:`O4_Coastline_Band_Strip.shore_strip`)
    from the coastline on disk, or ``None`` (no coastline: every cell box
    is needed whole).  Read once per tile; the cell fetch and the ring
    trim read the same strip."""
    memo = getattr(tile, "_band_shore_strip", "unset")
    if memo != "unset":
        return memo
    strip = None
    try:
        import O4_Vector_Map as VMAP

        coastline, _custom = VMAP.cached_coastline_multilinestring(tile)
        strip = STRIP.shore_strip(
            coastline, tile.lat, tile.lon,
            float(getattr(tile, "elevation_coastline_band_km", 5.0)) * 1000.0,
            3.0 * float(getattr(tile, "airport_elevation_inset_feather_m",
                                60.0)),
            _tile_sea_wkt(tile))
    except Exception as error:
        UI.vprint(1, "   WARNING: the coastline band's shore strip is"
                  " unreadable (", type(error).__name__, "); band cells are"
                  " fetched whole.")
    try:
        tile._band_shore_strip = strip
    except Exception:                                      # pragma: no cover
        pass
    return strip


def bake_overlay_layer_into_alt_dem(
    tile, overlay_path, *, feather_m, region=None, label="overlay",
    shore=False,
):
    """Blend ONE cached elevation layer into ``tile.dem.alt_dem``.

    The tile-overlay bake's body, parameterised (spec section 3.2 / section 6
    row 4) so the numeric level, the coastline band and each approach
    ring class bake through ONE implementation.  Runs after
    :func:`O4_Airport_Elevation_Insets.densify_tile_dem_for_insets` and
    BEFORE the airport smoothing pass (every layer here is base terrain
    and is smoothed like base terrain; airport insets keep baking last,
    after smoothing).  Strip-wise windowed GDAL reads keep memory bounded
    at any grid factor.

    Blend weight per cell = (distance-to-tile-edge ramp over the feather
    width) x (box-blurred valid-data mask), so the outer feather band
    always returns to the shared base raster (cross-tile continuity) and
    interior no-coverage regions (ocean, campaign edges) hand back to the
    base softly.  Cells whose bilinear support touches overlay nodata
    keep the base value outright; base-nodata cells take the overlay
    outright (mirroring the airport-inset bake's sentinel guard).

    ``feather_m`` is the hand-back width, a number of POSTINGS OF THE
    COARSER SIDE for a ring layer (:func:`approach_ring_feather_m`).
    ``region`` is an optional EPSG:4326 polygon WKT (or any shapely
    geometry) ANDed into the strip's validity: the layer is blended only
    inside it, and the blurred-mask hand-back then ramps the layer to
    whatever is already in ``alt_dem`` over ``feather_m`` INSIDE the
    region edge.  ``label`` names the layer in log lines.

    ``shore`` fits the layer to the one shoreline first
    (:mod:`O4_Layer_Shore_Fill`, spec coastline-band-mesh-detail): inside
    the layer's own footprint a hole within ``feather_m`` of data is
    filled on land and set to sea level in the OSM sea, so the hand-back
    to the base runs only at the footprint's edge and in holes wider than
    the feather -- never along the waterline or through speckle.

    Returns ``{"blended": bool, "offset_m": float | None}`` -- the median
    layer-minus-current difference over the feather band, the datum
    comparator (``None`` when no feather cell carried data).
    """
    import O4_Airport_Elevation_Insets as INSETS

    if tile.dem is None or tile.dem.alt_dem is None:
        return {"blended": False, "offset_m": None}
    if not os.path.isfile(overlay_path):
        return {"blended": False, "offset_m": None}
    region_wkt = None
    if region is not None:
        region_wkt = (
            region if isinstance(region, str) else region.wkt
        )

    base_dem = tile.dem
    dataset = gdal.Open(overlay_path)
    try:
        band = dataset.GetRasterBand(1)
        overlay_columns = dataset.RasterXSize
        overlay_rows = dataset.RasterYSize
        geotransform = dataset.GetGeoTransform()
        overlay_nodata = band.GetNoDataValue()
        if overlay_nodata is None:
            overlay_nodata = -32768.0
        overlay_nodata = numpy.float32(overlay_nodata)
        # Pixel-centre origin, matching read_elevation_from_file's
        # AREA_OR_POINT=Area convention.
        overlay_x_origin = geotransform[0] + 0.5 * geotransform[1]
        overlay_x_step = geotransform[1]
        overlay_y_origin = geotransform[3] + 0.5 * geotransform[5]
        overlay_y_step = -geotransform[5]  # positive, rows go north->south
        if overlay_x_step <= 0 or overlay_y_step <= 0:
            UI.vprint(
                1,
                "   WARNING: unexpected overlay geotransform in",
                os.path.basename(overlay_path),
                "- skipping the tile overlay bake.",
            )
            return False

        grid_columns = base_dem.nxdem
        grid_rows = base_dem.nydem
        x_step = (base_dem.x1 - base_dem.x0) / (grid_columns - 1)
        y_step = (base_dem.y1 - base_dem.y0) / (grid_rows - 1)
        # Absolute cell-centre coordinates of the working grid.
        grid_x = (
            tile.lon + base_dem.x0 + numpy.arange(grid_columns) * x_step
        )
        grid_y = (
            tile.lat + base_dem.y1 - numpy.arange(grid_rows) * y_step
        )

        centre_latitude = tile.lat + (base_dem.y0 + base_dem.y1) / 2.0
        metres_per_degree_longitude = GEO.lon_to_m(centre_latitude)
        metres_per_degree_latitude = GEO.lat_to_m
        feather_m = float(feather_m)

        # Fractional overlay pixel coordinates of every grid column (the
        # grid and the overlay are both axis-aligned in EPSG:4326, so the
        # bilinear sample separates into per-column and per-row terms).
        # The overlay pixels are areas: coordinates up to half a pixel
        # outside the outermost pixel CENTRE are still covered (this is
        # where the tile-edge grid rows land), sampled by clamping the
        # bilinear support to the edge pixel.
        # (A millionth of a pixel of slack absorbs degree-arithmetic
        # rounding at the exact half-pixel boundary.)
        half_pixel_slack = 0.5 + 1e-6
        column_pixel = (grid_x - overlay_x_origin) / overlay_x_step
        column_inside = (column_pixel >= -half_pixel_slack) & (
            column_pixel <= overlay_columns - 1 + half_pixel_slack
        )
        column_pixel = numpy.clip(column_pixel, 0.0, overlay_columns - 1)
        column_index = numpy.clip(
            numpy.floor(column_pixel).astype(numpy.int64),
            0,
            overlay_columns - 2,
        )
        column_fraction = (column_pixel - column_index).astype(numpy.float32)

        # Distance-to-tile-edge ramp along columns (metres); the overlay
        # bounding box is exactly the tile, so the ramp doubles as the
        # outside-the-tile guard for combined base rasters whose grid
        # extends past the 1 degree square.
        edge_west = (grid_x - tile.lon) * metres_per_degree_longitude
        edge_east = (tile.lon + 1.0 - grid_x) * metres_per_degree_longitude
        column_edge_m = numpy.minimum(edge_west, edge_east)

        # Feather radius in grid cells for the valid-mask blur.
        posting_m = y_step * metres_per_degree_latitude
        feather_cells = max(int(numpy.ceil(feather_m / posting_m)), 1)

        # Strip sizing: bounded payload per strip plus the blur halo.
        strip_rows = max(int(STRIP_CELL_BUDGET // max(grid_columns, 1)), 8)

        blended_any = False
        ring_samples = []
        shore_boxes = None
        shore_sea = None
        halo_cells = feather_cells
        if shore:
            import O4_Layer_Shore_Fill as SHORE_FILL

            shore_boxes = [box for (box, _posting_m)
                           in SHORE_FILL.raster_members(overlay_path)]
            shore_sea = _tile_sea_wkt(tile)
            # the land fill reaches one feather, the sea level two, and
            # the blur one more beyond them
            halo_cells = 3 * feather_cells

        def _read_overlay_rows(row_start, row_stop, c0, c1):
            """Overlay rows [row_start, row_stop), clipped to the file, over
            the overlay columns grid columns [c0, c1) sample."""
            row_start = max(row_start, 0)
            row_stop = min(row_stop, overlay_rows)
            if row_start >= row_stop:
                return row_start, None
            window = band.ReadAsArray(
                int(column_index[c0]), row_start,
                int(column_index[c1 - 1]) + 2 - int(column_index[c0]),
                row_stop - row_start,
            )
            if window is None:
                return row_start, None
            return row_start, window.astype(numpy.float32, copy=False)

        def _strip_values_and_valid(row_indices, c0, c1):
            """Bilinear overlay values + validity for the given grid rows
            over grid columns [c0, c1)."""
            y_values = grid_y[row_indices]
            row_pixel = (overlay_y_origin - y_values) / overlay_y_step
            row_inside = (row_pixel >= -half_pixel_slack) & (
                row_pixel <= overlay_rows - 1 + half_pixel_slack
            )
            row_pixel = numpy.clip(row_pixel, 0.0, overlay_rows - 1)
            row_index = numpy.clip(
                numpy.floor(row_pixel).astype(numpy.int64),
                0,
                overlay_rows - 2,
            )
            row_fraction = (row_pixel - row_index).astype(numpy.float32)
            read_start, window = _read_overlay_rows(
                int(row_index.min()), int(row_index.max()) + 2, c0, c1
            )
            if window is None:
                shape = (len(row_indices), c1 - c0)
                return (
                    numpy.zeros(shape, dtype=numpy.float32),
                    numpy.zeros(shape, dtype=bool),
                )
            local_row = row_index - read_start
            local_column = column_index[c0:c1] - column_index[c0]
            v00 = window[numpy.ix_(local_row, local_column)]
            v01 = window[numpy.ix_(local_row, local_column + 1)]
            v10 = window[numpy.ix_(local_row + 1, local_column)]
            v11 = window[numpy.ix_(local_row + 1, local_column + 1)]
            ry = row_fraction[:, None]
            rx = column_fraction[None, c0:c1]
            values = (1.0 - ry) * ((1.0 - rx) * v00 + rx * v01) + ry * (
                (1.0 - rx) * v10 + rx * v11
            )
            support_valid = (
                (v00 != overlay_nodata)
                & (v01 != overlay_nodata)
                & (v10 != overlay_nodata)
                & (v11 != overlay_nodata)
            )
            if shore:
                # the shore rule samples what valid support there is
                # (bilinear renormalised over the valid corners), so a
                # speckled source is not eroded to a sparser grid first
                (values, support_valid) = _renormalized_bilinear(
                    (v00, v01, v10, v11), rx, ry, overlay_nodata)
            valid = (
                support_valid
                & row_inside[:, None]
                & column_inside[None, c0:c1]
            )
            return values.astype(numpy.float32), valid

        def _box_blur_mask(mask_float, radius):
            """Zero-padded separable box blur (both axes, same radius)."""
            window_length = 2 * radius + 1
            for axis in (0, 1):
                padded = numpy.zeros(
                    (
                        mask_float.shape[0]
                        + (window_length - 1) * (axis == 0),
                        mask_float.shape[1]
                        + (window_length - 1) * (axis == 1),
                    ),
                    dtype=numpy.float32,
                )
                offset = radius
                if axis == 0:
                    padded[offset : offset + mask_float.shape[0], :] = (
                        mask_float
                    )
                    summed = numpy.cumsum(padded, axis=0)
                    mask_float = (
                        summed[window_length - 1 :, :]
                        - numpy.vstack(
                            (
                                numpy.zeros(
                                    (1, padded.shape[1]), dtype=numpy.float32
                                ),
                                summed[: -window_length, :],
                            )
                        )
                    ) / window_length
                else:
                    padded[:, offset : offset + mask_float.shape[1]] = (
                        mask_float
                    )
                    summed = numpy.cumsum(padded, axis=1)
                    mask_float = (
                        summed[:, window_length - 1 :]
                        - numpy.hstack(
                            (
                                numpy.zeros(
                                    (padded.shape[0], 1), dtype=numpy.float32
                                ),
                                summed[:, : -window_length],
                            )
                        )
                    ) / window_length
            return mask_float

        for strip_start in range(0, grid_rows, strip_rows):
            strip_stop = min(strip_start + strip_rows, grid_rows)
            halo_start = max(strip_start - halo_cells, 0)
            halo_stop = min(strip_stop + halo_cells, grid_rows)
            # #2321: only the columns the layer can cover in this strip are
            # read, sampled and blurred (the layer is a ring or a shore
            # strip on a whole-degree grid); every other cell keeps the
            # base, bit for bit.
            region_mask = None
            reach = column_inside
            if region_wkt is not None:
                # The exact ring-union mask: a layer is blended only
                # inside its own region, and the blurred hand-back below
                # feathers it to whatever already sits in ``alt_dem``
                # over ``feather_m`` INSIDE the region edge.
                region_mask = _region_strip_mask(
                    region_wkt, grid_x, grid_y, halo_start, halo_stop,
                    x_step, y_step)
                reach = reach & region_mask.any(axis=0)
            if shore_boxes:
                reach = reach & _boxes_column_mask(
                    shore_boxes, grid_x, float(grid_y[halo_stop - 1]),
                    float(grid_y[halo_start]), overlay_y_step,
                    overlay_x_step)
            columns = numpy.nonzero(reach)[0]
            if not len(columns):
                continue
            pad = halo_cells + 1
            c0 = max(int(columns[0]) - pad, 0)
            c1 = min(int(columns[-1]) + pad + 1, grid_columns)
            extended_rows = numpy.arange(halo_start, halo_stop)
            values_ext, valid_ext = _strip_values_and_valid(
                extended_rows, c0, c1)
            if shore_boxes:
                values_ext, valid_ext = _shore_fill_strip(
                    values_ext, valid_ext, shore_boxes, shore_sea,
                    grid_x, grid_y, halo_start, halo_stop, x_step, y_step,
                    feather_cells, c0, c1)
            if region_mask is not None:
                valid_ext = valid_ext & region_mask[:, c0:c1]
            if not valid_ext.any():
                continue
            # Soft hand-back near no-coverage regions: blur the validity
            # and rescale so cells deep inside data keep weight 1 while
            # the boundary ramps to 0 over ~the feather width.
            data_weight_ext = _box_blur_mask(
                valid_ext.astype(numpy.float32), feather_cells
            )
            data_weight_ext = numpy.clip(
                2.0 * data_weight_ext - 1.0, 0.0, 1.0
            )
            trim_lo = strip_start - halo_start
            trim_hi = trim_lo + (strip_stop - strip_start)
            values = values_ext[trim_lo:trim_hi]
            valid = valid_ext[trim_lo:trim_hi]
            data_weight = data_weight_ext[trim_lo:trim_hi]

            strip_y = grid_y[strip_start:strip_stop]
            edge_south = (strip_y - tile.lat) * metres_per_degree_latitude
            edge_north = (
                tile.lat + 1.0 - strip_y
            ) * metres_per_degree_latitude
            row_edge_m = numpy.minimum(edge_south, edge_north)
            edge_m = numpy.minimum(
                row_edge_m[:, None], column_edge_m[None, c0:c1])
            if feather_m > 0:
                edge_weight = numpy.clip(edge_m / feather_m, 0.0, 1.0)
            else:
                edge_weight = (edge_m >= 0).astype(numpy.float32)

            weight = edge_weight.astype(numpy.float32) * data_weight
            weight[~valid] = 0.0
            if not (weight > 0).any():
                continue

            window = base_dem.alt_dem[strip_start:strip_stop, c0:c1]
            base_nodata = window == base_dem.nodata
            ring = (weight > 0) & (weight < 1) & valid & ~base_nodata
            if ring.any() and len(ring_samples) < 40:
                differences = (values[ring] - window[ring]).ravel()
                ring_samples.append(differences[:10000])
            blended = weight * values + (1.0 - weight) * window
            if base_nodata.any():
                blended = numpy.where(
                    base_nodata,
                    numpy.where(valid, values, window),
                    blended,
                )
            base_dem.alt_dem[strip_start:strip_stop, c0:c1] = blended.astype(
                base_dem.alt_dem.dtype
            )
            blended_any = True
    finally:
        dataset = None

    offset = None
    if ring_samples:
        offset = float(numpy.median(numpy.concatenate(ring_samples)))
        # A few metres is the normal surface-vs-bare-earth gap along the
        # feather band; only datum-class magnitudes are actionable (see
        # INSETS.INSET_DATUM_WARNING_THRESHOLD_M).
        if abs(offset) > INSETS.INSET_DATUM_WARNING_THRESHOLD_M:
            UI.vprint(
                1,
                "   WARNING:",
                label,
                os.path.basename(overlay_path),
                "differs from the surface underneath by a median",
                round(offset, 2),
                "m over the feather band (>%d m; check vertical datum)."
                % int(INSETS.INSET_DATUM_WARNING_THRESHOLD_M),
            )
    return {"blended": blended_any, "offset_m": offset}


def _renormalized_bilinear(corners, rx, ry, nodata):
    """``(values, valid)``: the bilinear sample over the VALID corners
    only, weights renormalised; valid where any corner is."""
    (v00, v01, v10, v11) = corners
    weights = ((1.0 - ry) * (1.0 - rx), (1.0 - ry) * rx,
               ry * (1.0 - rx), ry * rx)
    total = numpy.zeros(numpy.broadcast(v00, rx, ry).shape, numpy.float32)
    mass = numpy.zeros_like(total)
    for (corner, weight) in zip(corners, weights):
        good = corner != nodata
        total += numpy.where(good, weight, 0.0)
        mass += numpy.where(good, weight * corner, 0.0)
    valid = total > 1e-6
    values = numpy.where(valid, mass / numpy.where(valid, total, 1.0), 0.0)
    return values.astype(numpy.float32), valid


def _boxes_column_mask(boxes, grid_x, south, north, y_pixel, x_pixel):
    """Boolean mask of the grid columns a ``(west, south, east, north)`` box
    meeting the rows ``[south, north]`` can give a value: the box grown by
    two source pixels (the bilinear support)."""
    mask = numpy.zeros(len(grid_x), dtype=bool)
    for (west, box_south, east, box_north) in boxes:
        if box_south - 2 * y_pixel > north or box_north + 2 * y_pixel < south:
            continue
        mask |= ((grid_x >= west - 2 * x_pixel)
                 & (grid_x <= east + 2 * x_pixel))
    return mask


def _shore_fill_strip(values, valid, boxes, sea_wkt, grid_x, grid_y,
                      row_start, row_stop, x_step, y_step, reach_cells,
                      column_start, column_stop):
    """One strip of :func:`bake_overlay_layer_into_alt_dem`'s ``shore``
    rule over grid columns ``[column_start, column_stop)``: ``(values,
    covered)``, computed only over the columns where the footprint has a
    hole (plus the reach on each side)."""
    import O4_Layer_Shore_Fill as SHORE_FILL

    inside = SHORE_FILL.footprint_mask(
        boxes, grid_x[column_start:column_stop], grid_y[row_start:row_stop])
    holes = inside & ~valid
    if not holes.any():
        return values, valid
    columns = numpy.nonzero(holes.any(axis=0))[0]
    c0 = max(int(columns[0]) - 3 * reach_cells, 0)
    c1 = min(int(columns[-1]) + 3 * reach_cells + 1, values.shape[1])
    sea = None
    if sea_wkt is not None:
        sea = _region_strip_mask(
            sea_wkt, grid_x, grid_y, row_start, row_stop, x_step, y_step
        )[:, column_start + c0:column_start + c1]
    block_values, block_covered = SHORE_FILL.reconcile(
        values[:, c0:c1], valid[:, c0:c1], inside[:, c0:c1], sea,
        reach_cells)
    values = values.copy()
    valid = valid.copy()
    values[:, c0:c1] = block_values
    valid[:, c0:c1] = block_covered
    return values, valid


# ══════════════════════════════════════════════════════════════════════
# APPROACH-GRADED ELEVATION RINGS
# docs/specs/approach-graded-elevation-rings-spec.md (#164);
# owner RULINGS 2026-10-01g (the ruling, radii CONFIRMED, measured from
# the AERODROME BOUNDARY) / 10-01h (the spec's mechanism).
#
# The coastline band mechanism GENERALISED, as the owner ruled: per-tile
# 0.1 degree cells graded by distance to the nearest aerodrome boundary
# (this tile's and a cached neighbour's), cached per cell, assembled per
# CLASS and baked coarsest-first through the strip bake as base terrain
# -- NOT a per-airport N-layer raster.  The inset box, the core buffer
# and the inset bake are UNCHANGED (spec section 4).
# ══════════════════════════════════════════════════════════════════════

#: ``approach_rings`` configuration values.  ``off`` is byte-identical to
#: the pre-rings behaviour (the gate the owner's sim read adjudicates;
#: BUILD ECONOMY says it is removed once adjudicated).
APPROACH_RINGS_AUTO = "auto"
APPROACH_RINGS_OFF = "off"

#: A NEIGHBOUR tile's aerodrome contributes rings to this tile when its
#: boundary lies within the outermost ring's reach of the tile square.
APPROACH_RING_NEIGHBOUR_REACH_M = APPROACH_RING_2_REACH_M

#: The eight neighbouring tile cells, in a deterministic order.
APPROACH_RING_NEIGHBOUR_OFFSETS = (
    (-1, -1), (-1, 0), (-1, 1),
    (0, -1), (0, 1),
    (1, -1), (1, 0), (1, 1),
)

#: Recorded per cell in the stamp when a FINER tile-wide product already
#: delivers that class (spec section 7 precedence: the finest class wins per
#: cell, and a ring never coarsens a level).
APPROACH_RING_SUPERSEDED = "superseded"


def approach_rings_enabled(tile):
    """True when ``approach_rings`` admits the ring overlay on this tile.

    ``auto`` (the default) bakes the rings; ``off`` is the gate that keeps
    the pre-rings behaviour byte-identical.  An unrecognised value
    degrades to ``auto`` with one warning, like every other level value.
    """
    value = getattr(tile, "approach_rings", APPROACH_RINGS_AUTO)
    if value is None:
        return True
    text = str(value).strip().lower()
    if text in ("", APPROACH_RINGS_AUTO):
        return True
    if text == APPROACH_RINGS_OFF:
        return False
    UI.vprint(
        1,
        "   WARNING: unrecognised approach_rings",
        repr(value),
        "- using auto.",
    )
    return True


def _approach_ring_candidates(
    lat, lon, providers_config, max_native_m, rung_label=None, ladder=None
):
    """The ladder's providers covering the tile whose NATIVE resolution is
    at most ``max_native_m``, in THE ONE LADDER's order (owner RULINGS
    2026-11-27e: the airport inset ranking): those whose reader reads
    windows (:func:`_wide_area_candidate_definitions`), FOLLOWED BY the
    ring opt-ins eligible for ``rung_label`` (RULINGS 2026-10-02c: the
    global fallbacks, which serve a cell only where no windowed source
    covers it).  A definition that does not declare its resolution is not
    a candidate: a ring's class is the whole point of the ring.  The
    caller walks the list and takes the first that covers the cell.
    """
    import O4_Airport_Elevation_Insets as INSETS

    def _fine_enough(definitions, seen):
        return [
            definition for definition in definitions
            if definition["code"] not in seen
            and INSETS._definition_resolution_m(definition) is not None
            and INSETS._definition_resolution_m(definition) <= max_native_m
        ]

    wide_area = _fine_enough(
        _wide_area_candidate_definitions(lat, lon, providers_config), set()
    )
    if rung_label is None:
        return wide_area
    return wide_area + _fine_enough(
        _approach_ring_opt_in_definitions(
            lat, lon, providers_config, rung_label, ladder
        ),
        {definition["code"] for definition in wide_area},
    )


def approach_ring_opt_in_rung(definition, ladder=None):
    """The finest ring rung label a definition opted into, or ``None``.

    ``approach_ring_class`` names a rung of :func:`approach_rung_ladder`
    by its label; an unknown label opts into nothing (fail closed -- a
    typo must never let a surface model into a finer ring).
    """
    value = str((definition or {}).get(APPROACH_RING_CLASS_KEY, "") or "")
    value = value.strip().lower()
    if not value:
        return None
    labels = [rung.label for rung in (ladder or approach_rung_ladder())]
    return value if value in labels else None


def _approach_ring_opt_in_definitions(
    lat, lon, providers_config, rung_label, ladder=None
):
    """The ladder's providers covering the tile that opted into the ring
    ``rung_label``.  A definition opted into rung ``k`` serves rung ``k``
    and every COARSER rung, never a finer one."""

    labels = [rung.label for rung in (ladder or approach_rung_ladder())]
    if rung_label not in labels:
        return []
    rung_index = labels.index(rung_label)
    eligible = []
    for definition in LADDER.providers_for_box(
        (lon, lat, lon + 1, lat + 1), providers_config
    ):
        opted = approach_ring_opt_in_rung(definition, ladder)
        if opted is not None and labels.index(opted) <= rung_index:
            eligible.append(definition)
    return eligible


def approach_ring_cell_box(lat, lon, column, row):
    """The ``(west, south, east, north)`` degree box of one 0.1 degree cell."""
    return (
        lon + column * COASTLINE_CELL_DEGREES,
        lat + row * COASTLINE_CELL_DEGREES,
        lon + (column + 1) * COASTLINE_CELL_DEGREES,
        lat + (row + 1) * COASTLINE_CELL_DEGREES,
    )


def _definition_covers_box(definition, box):
    """Per-cell coverage test, the candidate filter's own convention: the
    declared box AND, when known, the provider's real footprint (#1466)."""
    from elevation_access import definitions as ea_definitions
    from elevation_access import footprints as ea_footprints

    role = definition.get("role", ea_definitions.ROLE_AIRPORT_INSET)
    if role == ea_definitions.ROLE_BASE:
        # A base definition's coverage was already resolved for the whole
        # tile by the candidate filter; every cell of the tile is covered.
        return True
    return bool(ea_footprints.covers_box(definition, box))


#: The scope of :func:`neighbour_boundaries_read_once`, per thread.
_NEIGHBOUR_MEMO = threading.local()


@contextlib.contextmanager
def neighbour_boundaries_read_once():
    """Inside this block :func:`_neighbour_boundary_polygons` reads each
    neighbour set ONCE: the tile's DEM prep resolves its ring plan three
    times (``ensure_approach_rings`` twice, the bake once), and each
    resolution re-parsed every neighbour's cached airports layer and
    rebuilt its airport dictionary — 2 x 1.2 s of the vector step's serial
    prelude on +33-112 (measured 2026-11-24).  The answer is keyed on the
    neighbours' cached layers' identity, so a layer that changed inside
    the block is read again; outside any block nothing is kept."""
    outer = getattr(_NEIGHBOUR_MEMO, "answers", None)
    if outer is None:
        _NEIGHBOUR_MEMO.answers = {}
    try:
        yield
    finally:
        if outer is None:
            _NEIGHBOUR_MEMO.answers = None


def _neighbour_boundary_polygons(lat, lon, reach_m):
    """:func:`_read_neighbour_boundary_polygons`, read once per
    :func:`neighbour_boundaries_read_once` block; a fresh dict and list
    each call."""
    answers = getattr(_NEIGHBOUR_MEMO, "answers", None)
    if answers is None:
        return _read_neighbour_boundary_polygons(lat, lon, reach_m)
    layers = []
    for d_lat, d_lon in APPROACH_RING_NEIGHBOUR_OFFSETS:
        cached = FNAMES.osm_cached(lat + d_lat, lon + d_lon, "airports")
        try:
            st = os.stat(cached)
            layers.append((cached, st.st_mtime_ns, st.st_size))
        except OSError:
            layers.append((cached, None, None))
    key = (lat, lon, reach_m, tuple(layers))
    if key not in answers:
        answers[key] = _read_neighbour_boundary_polygons(lat, lon, reach_m)
    polygons, unknown = answers[key]
    return dict(polygons), list(unknown)


def _read_neighbour_boundary_polygons(lat, lon, reach_m):
    """Aerodrome boundaries of the eight neighbour tiles that reach into this
    tile, read ONLY from the cached airports layers.

    Returns ``(polygons, unknown)``: ``polygons`` is
    ``{"<ICAO>@<stem>": geometry}`` for each admitted aerodrome of a
    neighbour whose cached layer exists and whose boundary lies within
    ``reach_m`` of this tile square; ``unknown`` lists the stems of
    neighbours with NO cached airports layer.  A neighbour with no cached
    layer contributes nothing and is RECORDED -- never a refusal (the
    coastline spec's recorded limit, closed where the data is there).
    """
    import O4_Airport_Elevation_Insets as INSETS
    from elevation_access import las_tiles as ea_las_tiles
    import O4_Airport_Modes as MODES
    import O4_Config_Utils as CFG
    import O4_OSM_Utils as OSM
    from O4_Airport_Dico import build_airports_dico
    from shapely.geometry import box as _box

    polygons = {}
    unknown = []
    tile_square = _box(lon, lat, lon + 1.0, lat + 1.0)
    for d_lat, d_lon in APPROACH_RING_NEIGHBOUR_OFFSETS:
        n_lat, n_lon = lat + d_lat, lon + d_lon
        stem = "%+03d%+04d" % (n_lat, n_lon)
        cached = FNAMES.osm_cached(n_lat, n_lon, "airports")
        if not os.path.isfile(cached):
            unknown.append(stem)
            continue
        try:
            neighbour = CFG.Tile(n_lat, n_lon, "")
            neighbour.read_from_config()
            layer = OSM.OSM_layer()
            layer.update_dicosm(cached)
            dico = build_airports_dico(neighbour, layer, persist=False)
            selected = MODES.inset_keys(
                dico, MODES.resolved_inset_mode(neighbour)
            )
            boundaries = INSETS.airport_boundary_polygons(
                neighbour, dico, only=selected
            )
        except Exception as error:
            # A neighbour whose cached layer cannot be parsed is UNKNOWN,
            # not absent: the difference is recorded, never guessed.
            UI.vprint(
                2,
                "   Approach rings: neighbour tile",
                stem,
                "airports layer unreadable (",
                type(error).__name__,
                "); recorded as unknown.",
            )
            unknown.append(stem)
            continue
        for airport, geometry in boundaries.items():
            grown = ea_las_tiles._buffer_geometry_m(geometry, reach_m)
            if grown.is_empty or not grown.intersects(tile_square):
                continue
            polygons["%s@%s" % (airport, stem)] = geometry
    return polygons, sorted(unknown)


def resolve_approach_ring_plan(tile, dico_airports):
    """THE one derivation of the tile's ring cells, classes and regions.

    Pure and offline (spec section 3.1 / section 6 row 2): both build steps, the
    harness frame check and the app's fetch pass re-derive it from the
    same disk state, so they can never disagree.  Returns ``None`` when
    the feature is off, GDAL is missing, ``custom_dem`` pins the raster,
    or no admitted aerodrome on (or next to) the tile holds an inset.

    The plan:

    * **airports** -- every string-keyed aerodrome of ``dico_airports``
      admitted by the tile's inset MODE whose inset exists on disk, PLUS
      the admitted aerodromes of each neighbour tile whose cached
      airports layer exists and whose boundary reaches into this tile
      (:func:`_neighbour_boundary_polygons`; the rest are recorded in
      ``neighbours_unknown``);
    * **regions** -- ``R1`` / ``R2``, the unions of the boundary polygons
      buffered by each rung's reach.  Measured from the BOUNDARY, as
      ruled -- not the ARP, not the inset box;
    * **cells** -- the tile's 10 x 10 grid of 0.1 degree cells; a cell is
      fetched at the FINEST class any part of it needs (the exact ring
      edge is the bake's business, not the fetch's), from the finest
      wide-area provider covering it.  Ring 1 collapses into ring 2
      where no provider native <= 10 m covers the cell; a cell no ring-2
      provider covers either is ``no-coverage`` and the base DEM stands;
    * **layers** -- the cells grouped by class, plus ``ring_layers``
      coarsest-first with each layer's region and feather, the order the
      bake must use.
    """
    if not approach_rings_enabled(tile):
        return None
    if not has_gdal:
        return None
    if getattr(tile, "custom_dem", ""):
        # The user's raster is authoritative (as for the band, spec section 7).
        return None

    import O4_Airport_Elevation_Insets as INSETS
    from elevation_access import las_tiles as ea_las_tiles
    import O4_Airport_Modes as MODES
    from shapely.ops import unary_union

    lat, lon = int(tile.lat), int(tile.lon)
    providers_config = getattr(tile, "airport_elevation_providers", "auto")
    level_m = parse_elevation_level(getattr(tile, "elevation_level", "auto"))

    import O4_Custom_Patch_Ground as CUSTOM_GROUND

    mode = MODES.resolved_inset_mode(tile)
    selected = MODES.inset_keys(dico_airports or {}, mode)
    # An airport standing on the base raster its custom patch was made for
    # holds no ring, and no other airport's ring reaches its patch hull
    # (RULINGS 2026-11-19n (2)).
    left_out = CUSTOM_GROUND.left_out(tile)
    holders = [
        airport
        for airport in selected
        if str(airport).upper() not in left_out
        and INSETS.cached_inset_paths_for_icao(
            lat, lon, airport, providers_config
        )
    ]
    boundaries = INSETS.airport_boundary_polygons(
        tile, dico_airports or {}, only=holders
    )
    neighbours, neighbours_unknown = _neighbour_boundary_polygons(
        lat, lon, APPROACH_RING_NEIGHBOUR_REACH_M
    )
    boundaries = dict(boundaries)
    boundaries.update(neighbours)
    if not boundaries:
        return None

    ladder = approach_rung_ladder()
    feathers = approach_ring_feathers_m()
    regions = {}
    for index, rung in enumerate(ladder, start=1):
        grown = [
            ea_las_tiles._buffer_geometry_m(geometry, rung.reach_m)
            for geometry in boundaries.values()
        ]
        regions["R%d" % index] = unary_union(grown)
        if left_out:
            regions["R%d" % index] = regions["R%d" % index].difference(
                unary_union(list(left_out.values())))

    cells = []
    layers = {}
    outcomes = (read_approach_ring_stamp(lat, lon) or {}).get("cells") or {}
    cell_count = int(round(1.0 / COASTLINE_CELL_DEGREES))
    for column in range(cell_count):
        for row in range(cell_count):
            box = approach_ring_cell_box(lat, lon, column, row)
            reach_ring = None
            reach_index = None
            for index, rung in enumerate(ladder, start=1):
                if regions["R%d" % index].intersects(_box_geometry(box)):
                    reach_ring = rung
                    reach_index = index
                    break
            if reach_ring is None:
                continue
            cell = _approach_ring_cell(
                lat, lon, column, row, box, reach_ring, ladder,
                providers_config, level_m, feathers, outcomes,
            )
            cell["reach_index"] = reach_index
            cells.append(cell)
    for cell in cells:
        if cell["provider"] is None or cell.get("state") == \
                APPROACH_RING_SUPERSEDED:
            continue
        layers.setdefault(_class_key(cell["class_m"]), []).append(cell["stem"])

    ring_layers = []
    for index, rung in enumerate(ladder, start=1):
        key = "ring%d" % index
        # A layer's VRT carries every planned cell whose raster COVERS any
        # part of that ring's region -- which is every cell at or inside
        # the ring's own reach, because the regions nest (R1 subset R2).
        #
        # DEVIATION from spec §3.2's letter (reported to the spec author,
        # never decided here): §3.2 names the ring-2 layer "the VRT of the
        # plan's 30.87 m cells".  But a cell STRADDLING the R1 edge is
        # fetched at the ring-1 class (§3.1: "a cell is fetched at the
        # FINEST class any part of it needs"), so under the letter its
        # ring-2 part would be served by NEITHER layer -- an unfeathered
        # hole in the ring-2 annulus that the 90 m base fills, which is
        # the defect the rings exist to remove.  Including the finer cell
        # in the coarser layer costs no fetch and no memory (§3.1's
        # "over-delivery") and the finer layer still bakes over it.
        members = [
            cell
            for cell in cells
            if cell.get("reach_index") is not None
            and cell["reach_index"] <= index
            and cell["provider"] is not None
            and cell.get("state") != APPROACH_RING_SUPERSEDED
        ]
        if not members:
            continue
        if not any(cell["ring"] == rung.label for cell in members):
            # Nothing was fetched AT this class -- the collapse rule sent
            # every cell of this reach to a coarser rung, and that coarser
            # layer already covers this region with the same data.  A
            # layer with no data of its own class would re-bake the
            # coarser raster behind a narrower feather.
            continue
        if level_m is not None and level_m <= rung.resolution_m:
            # The tile-wide level already delivers this class: the layer
            # is SUPERSEDED even though finer cells exist for the ring
            # inside it (spec §7 -- a ring never coarsens a level).
            continue
        ring_layers.append(
            {
                "ring": key,
                "class_m": rung.resolution_m,
                "feather_m": feathers["%s_m" % key],
                "region": regions["R%d" % index].wkt,
                "cells": [cell["stem"] for cell in members],
            }
        )
    # COARSEST FIRST (spec section 3.2): a finer layer baked after a coarser
    # one is what makes "the finest class wins per cell" true of the
    # baked surface, feather bands included.
    ring_layers.sort(key=lambda layer: -layer["class_m"])

    return {
        "cells": cells,
        "layers": layers,
        "ring_layers": ring_layers,
        "regions": {name: geometry.wkt for name, geometry in regions.items()},
        "airports": sorted(boundaries),
        "neighbours_unknown": neighbours_unknown,
        "feathers": feathers,
        "elevation_level": level_m,
        "coastline_mode": is_coastline_mode(
            getattr(tile, "elevation_level", "auto")
        ),
    }


def _box_geometry(box):
    from shapely.geometry import box as _box

    return _box(*box)


def _class_key(class_m):
    """Stable string key for a ring class resolution (the stamp is JSON)."""
    return "%.2f" % float(class_m)


def _approach_ring_cell(
    lat, lon, column, row, box, reach_ring, ladder, providers_config,
    level_m, feathers, outcomes=None,
):
    """One plan cell: its class, its provider and its cache path.

    Collapse rule (spec section 2): the cell is fetched at ``reach_ring``'s
    class from the first ladder provider native-fine enough for it; when
    none covers the cell, ring 1 COLLAPSES into ring 2 (the cell is
    fetched at the coarser class instead), and when no provider covers it
    at all the cell carries ``provider: None`` -- a no-coverage cell where
    the tile's base DEM stands.

    THE LADDER'S FALL-THROUGH (RULINGS 2026-11-27e, as the band's): the
    cell keeps every source in that order under ``sources``, and is the
    first one the ring stamp ``outcomes`` has not passed over
    (:func:`_ring_cell_choice`) -- so a provider that answered no
    coverage, a fill, or a failure a later source stood in for hands the
    cell to the next one, from the same disk state every reader sees.
    """
    rungs = list(ladder)
    start = rungs.index(reach_ring)
    sources = []
    for rung in rungs[start:]:
        if level_m is not None and level_m <= rung.resolution_m:
            # A tile-wide level already delivers this class or finer:
            # SUPERSEDED (spec section 7 -- a ring never coarsens a level).
            if sources:
                break
            return {
                "column": column,
                "row": row,
                "ring": rung.label,
                "class_m": rung.resolution_m,
                "reach_ring": reach_ring.label,
                "provider": None,
                "source_rung": None,
                "state": APPROACH_RING_SUPERSEDED,
                "path": None,
                "band_path": None,
                "stem": None,
            }
        rung_sources = []
        for definition in _approach_ring_candidates(
            lat, lon, providers_config, rung.resolution_m,
            rung_label=rung.label, ladder=rungs,
        ):
            if not _definition_covers_box(definition, box):
                continue
            # THE RULING (2026-10-02f): the cell is fetched from the
            # provider's ladder rung whose native resolution is at most
            # this class -- never the provider's own 1 m discovery.  A
            # provider with no such rung is not a ring source for the
            # class: walk on (the collapse rule, unchanged).
            source_rung = surround_rung_for_class(
                definition, rung.resolution_m
            )
            if source_rung is None:
                continue
            rung_sources.append(_ring_cell_source_entry(
                lat, lon, column, row, rung, reach_ring, definition["code"],
                source_rung,
            ))
        for (rank, source) in enumerate(_ring_source_order(
                rung_sources, rung.resolution_m, lambda source: False)):
            source["fetch_rank"] = (len(sources), rank)
        sources.extend(_ring_source_order(
            rung_sources, rung.resolution_m,
            _held_sources(rung_sources, approach_ring_cell_source, None,
                          box)))
    chosen = _ring_cell_choice(sources, outcomes or {})
    if chosen is not None:
        return dict(chosen, sources=sources)
    return {
        "column": column,
        "row": row,
        "ring": reach_ring.label,
        "class_m": reach_ring.resolution_m,
        "reach_ring": reach_ring.label,
        "provider": None,
        "source_rung": None,
        "state": "no-provider",
        "path": None,
        "band_path": None,
        "stem": None,
    }


def _ring_source_order(rung_sources, class_m, held):
    """One rung's sources (#2335): the data ``held`` first, then the one
    closest to the ring's class without being coarser, before priority."""
    return LADDER.prefer_requested_level(
        rung_sources, class_m,
        lambda source: source["source_rung_native_m"],
        lambda source: _stands_in(source["provider"]), held)


def _ring_cell_source_entry(lat, lon, column, row, rung, reach_ring, code,
                            source_rung):
    """One ring cell source: the plan cell's fields for ``code`` at
    ``rung`` through ``source_rung``."""
    path = FNAMES.approach_ring_cell_dem(
        lat, lon, column, row, code, rung.resolution_m, source_rung.token,
    )
    return {
        "column": column,
        "row": row,
        "ring": rung.label,
        "class_m": rung.resolution_m,
        "reach_ring": reach_ring.label,
        "provider": code,
        "source_rung": source_rung.label,
        "source_rung_native_m": source_rung.native_resolution_m,
        "source_rung_token": source_rung.token,
        "state": None,
        "path": path,
        # ONE cell cache, two plans (spec section 5): a cell already
        # fetched for the coastline band at the same stem is reused BY
        # REFERENCE, never copied.  The rung is part of the stem, so the
        # two plans share a cell only when they fetched it from the same
        # rung.
        "band_path": FNAMES.coastline_band_cell_dem(
            lat, lon, column, row, code, rung.resolution_m,
            source_rung.token,
        ),
        "stem": os.path.splitext(os.path.basename(path))[0],
    }


#: A ring cell source that raised while a LATER source of the same cell
#: answered: the cell stands on that later source until a deliberate
#: refresh (``--refresh-data rings``) asks the first one again -- rings
#: never re-check by themselves (spec section 5), so a build never
#: re-fetches into the shared repo as a side effect.
RING_FELL_THROUGH = "fell-through"

def _ring_cell_choice(sources, outcomes):
    """The source a ring cell stands on: the first with a raster on disk
    or not passed over by its recorded outcome; when every one was passed
    over, the first (its negative answers the cell; the base stands)."""
    for source in sources:
        if approach_ring_cell_source(source) is not None or \
                not _ring_passed_over(outcomes, source["stem"]):
            return source
    return sources[0] if sources else None


def _ring_passed_over(outcomes, stem):
    """True when the ring stamp passes source ``stem`` over (a durable
    negative, or a failure a later source stood in for)."""
    return outcomes.get(stem) in (NO_RING_COVERAGE, RING_FELL_THROUGH)


def approach_ring_cell_source(cell):
    """The on-disk raster answering a plan cell, or ``None``.

    The ring cache first, then the coastline band's cell of the SAME stem
    (reused by reference, spec section 5) where it holds the whole cell:
    a band cell fetched for its shore strip alone does not answer a ring
    (RULINGS 2026-11-30e).
    """
    if cell.get("path") and os.path.isfile(cell["path"]):
        return cell["path"]
    band_path = cell.get("band_path")
    return band_path if band_path and _held_whole(band_path) else None


def read_approach_ring_stamp(lat, lon):
    """The ring ``index.json`` stamp (plan digest, per-cell outcomes)."""
    return _read_coastline_band_stamp(FNAMES.approach_ring_index(lat, lon))


#: The stamp's date-of-derivation key; a change in it alone never rewrites.
APPROACH_RING_STAMP_DATE_KEY = "checked"

#: THE STAMP'S CONTENT: the planned cells and each one's outcome (the
#: rasters themselves are the data; ``ok`` / ``no-coverage`` is all any
#: reader takes from the file -- :func:`approach_ring_frame_problem`,
#: :func:`summarize_approach_rings`, :func:`ensure_approach_rings`).  The
#: other keys (``plan_stamp``, ``feathers``, ``layers``,
#: ``neighbours_unknown``) are a record of the plan that cut them, which
#: the patch provenance re-derives from the LIVE plan, never from here.
APPROACH_RING_STAMP_CONTENT_KEYS = ("cells",)


def write_approach_ring_stamp(lat, lon, stamp):
    """Write the ring stamp -- ONLY when its CONTENT changed.

    A byte-identical stamp is never rewritten (owner ruling e9daef5: a
    build must not touch the shared repo as a side effect), and since
    #2050 (owner RULINGS 2026-11-13o) neither is one whose cells and
    outcomes (:data:`APPROACH_RING_STAMP_CONTENT_KEYS`) are as recorded:
    a neighbour tile's airports layer appearing or going, or the plan
    digest moving with the same cells answered, changes no ring raster,
    and rewriting the index for it made every OTHH build a refused
    shared-repo write after a refresh (owner 2026-11-13T14:34Z).
    """
    path = FNAMES.approach_ring_index(lat, lon)
    payload = json.dumps(stamp, indent=2, sort_keys=True)
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                previous = handle.read()
            if previous == payload:
                return False
            # A DATE-ONLY change is not a change (the ladder re-check's own
            # rule): a stamp warmed yesterday and re-derived today must not
            # be rewritten, or every build after a warm is a shared-repo
            # write the guard refuses (measured 2026-10-02, KASE tile).
            try:
                before = json.loads(previous)
            except ValueError:
                before = None
            if isinstance(before, dict):
                content = lambda d: {k: d.get(k) for k in
                                     APPROACH_RING_STAMP_CONTENT_KEYS}
                if content(before) == content(stamp):
                    return False
        except OSError:
            pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
    return True


def approach_ring_plan_stamp(plan):
    """Digest of a plan -- the stamp key a changed provider set moves."""
    import hashlib

    payload = json.dumps(
        {
            "airports": plan["airports"],
            "cells": [
                # The chosen RUNG is part of the key (owner RULINGS
                # 2026-10-02f): a cell fetched under the old no-ladder
                # rule is not the planned file and the stamp moves with it.
                [
                    c["column"],
                    c["row"],
                    c["stem"],
                    c["provider"],
                    c["ring"],
                    c.get("source_rung"),
                ]
                for c in plan["cells"]
            ],
            "feathers": plan["feathers"],
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def approach_ring_frame_problem(lat, lon, plan):
    """THE one cold-ring predicate, shared by the harness and production.

    An UNANSWERED planned cell -- no raster on disk and no recorded
    negative -- means a build would either fetch into the shared repo as a
    side effect or silently bake a hole the base DEM fills.  Returns
    ``None`` when every planned cell is answered, else
    ``("cold", text)`` naming the count and ``--refresh-data rings``.

    Rings NEVER re-check (spec section 5): a changed provider set changes the
    planned stem, so the old cell is simply not the planned file.
    """
    if not plan:
        return None
    outcomes = (read_approach_ring_stamp(lat, lon) or {}).get("cells", {})
    unanswered = [
        cell
        for cell in plan["cells"]
        if cell.get("provider")
        and approach_ring_cell_source(cell) is None
        and outcomes.get(cell["stem"]) != NO_RING_COVERAGE
    ]
    if not unanswered:
        return None
    sample = ", ".join(cell["stem"] for cell in unanswered[:3])
    return (
        "cold",
        "%d of %d planned approach-ring cell(s) for %+03d%+04d are "
        "UNANSWERED (no raster, no recorded negative; e.g. %s) -- the "
        "build would either FETCH them into the shared data repo as a "
        "side effect (owner ruling e9daef5 forbids it) or bake a ring "
        "with holes the 90 m base fills, which is the grade ring the "
        "rings exist to remove.  Deliberate fetch: --refresh-data rings"
        % (len(unanswered), len(plan["cells"]), lat, lon, sample),
    )


#: A cell no provider covers.  The band's own spelling, so one decoder
#: reads both stamps.
NO_RING_COVERAGE = "no-coverage"


def summarize_approach_rings(lat, lon, plan):
    """``frame.json``'s ``approach_rings`` row (spec section 5).

    Pure disk state plus the plan -- recorded whether or not anything is
    cold, because "which ring cells did this build bake" is a question
    later readers ask of numbers already in a report.
    """
    if not plan:
        return None
    outcomes = (read_approach_ring_stamp(lat, lon) or {}).get("cells", {})
    planned = [cell for cell in plan["cells"] if cell.get("provider")]
    on_disk = [c for c in planned if approach_ring_cell_source(c) is not None]
    negatives = [
        c["stem"]
        for c in plan["cells"]
        if outcomes.get(c["stem"]) == NO_RING_COVERAGE
    ]
    return {
        "planned": len(planned),
        "on_disk": len(on_disk),
        "missing": len(planned) - len(on_disk),
        "negatives": sorted(negatives),
        "providers": sorted(
            {c["provider"] for c in planned if c.get("provider")}
        ),
        # WHICH RUNG answered each class (owner RULINGS 2026-10-02f): the
        # provider alone does not say -- USGS3DEP's 1 m discovery and its
        # 1/3 arc-second rung are the same provider and a different
        # product, and only one of them is a lawful ring source.
        "rungs": sorted(
            {c["source_rung"] for c in planned if c.get("source_rung")}
        ),
        "layers": {
            layer["ring"]: {
                "class_m": layer["class_m"],
                "feather_m": layer["feather_m"],
                "cells": len(layer["cells"]),
            }
            for layer in plan["ring_layers"]
        },
        "superseded": sum(
            1
            for c in plan["cells"]
            if c.get("state") == APPROACH_RING_SUPERSEDED
        ),
        "neighbours_unknown": plan["neighbours_unknown"],
        "airports": plan["airports"],
        "stamp": approach_ring_plan_stamp(plan),
    }


def ensure_approach_rings(tile, dico_airports, refresh=False):
    """Fetch (or recycle) every planned approach-ring cell -- the step-1
    download hook, beside :func:`ensure_tile_overlay` (spec section 6 row 1).

    The coastline band's loop over the plan's cells: one
    :func:`O4_Airport_Elevation_Insets.fetch_inset` per MISSING cell, a
    cached cell recycled, a clean "no usable coverage" answer recorded as
    a durable negative, a raised failure skipped WITHOUT a negative (it
    may be a transient outage), and a constant-value raster discarded as
    a fill served beyond the provider's true extent.  A cell already in
    the tile's coastline-band directory under the same stem is reused by
    reference and never re-fetched.

    Sets ``tile.rings_fetched_last_build`` -- mirrored into the tile build
    record as ``features.rings_fetched``, which disqualifies the run as a
    build-time measurement exactly as ``insets_fetched`` does -- and
    ``tile.rings_coarsened_last_build``: the cells the user's "Use coarser
    data" (#1351) left on the base elevation this run (no outcome is
    recorded for them, so the next build fetches them).  Returns the
    number of cells fetched.
    """
    import O4_Airport_Elevation_Insets as INSETS

    if refresh:
        native_store.refresh_from_now()
    tile.rings_fetched_last_build = 0
    tile.rings_coarsened_last_build = 0
    if resolve_approach_ring_plan(tile, dico_airports) is None:
        return 0
    # The candidates' real footprints first (#1466): the plan then walks
    # past a provider whose box reaches a cell its data does not.
    _ensure_ring_candidate_footprints(tile, refresh)
    plan = resolve_approach_ring_plan(tile, dico_airports)
    if plan is None:
        return 0
    lat, lon = int(tile.lat), int(tile.lon)
    stamp = read_approach_ring_stamp(lat, lon) or {}
    outcomes = {
        stem: outcome
        for stem, outcome in (stamp.get("cells") or {}).items()
        if _ring_passed_over({stem: outcome}, stem)
    }
    # Pass 1 (serial, disk only): recycle cached cells, honour recorded
    # negatives, and collect the cells that need a network fetch.
    jobs = []
    for cell in plan["cells"]:
        if not cell.get("provider"):
            continue
        stem = cell["stem"]
        existing = approach_ring_cell_source(cell)
        if existing is not None and not refresh:
            # The fetch's provider-fill mask re-judges it too (#1340).
            if _ring_raster_plausible(existing, cell):
                outcomes[stem] = "ok"
                continue
            # A fill: the cell falls through to its next source.
            _discard_implausible_ring_cell(existing, stem, outcomes)
        elif _ring_passed_over(outcomes, stem) and not refresh:
            continue
        walk = _ring_cell_walk(cell, outcomes, refresh)
        if walk:
            jobs.append((cell, walk))
    # Pass 2 (bounded pool, #1327): the fetches are network-bound and
    # independent; each walks its cell's sources (the ladder's
    # fall-through).  Pass 3 below records every result in STEM order, so
    # outcomes, sidecars and the stamp never depend on completion order.
    results = _fetch_approach_ring_cells(lat, lon, jobs, refresh)
    tile.rings_coarsened_last_build = sum(
        1 for answered, _rung, _provenance, _attempts in results
        if answered is _RING_FETCH_COARSENED)
    fetched = 0
    for (cell, _walk), result in sorted(
        zip(jobs, results, strict=True),
        key=lambda pair: pair[0][0]["stem"],
    ):
        fetched += _record_ring_cell_walk(lat, lon, cell, result, outcomes)
    write_approach_ring_stamp(
        lat,
        lon,
        {
            "plan_stamp": approach_ring_plan_stamp(plan),
            "cells": outcomes,
            "feathers": plan["feathers"],
            "layers": {
                layer["ring"]: layer["class_m"]
                for layer in plan["ring_layers"]
            },
            "neighbours_unknown": plan["neighbours_unknown"],
            "checked": datetime.date.today().isoformat(),
        },
    )
    tile.rings_fetched_last_build = fetched
    if fetched:
        UI.vprint(
            1,
            "   Approach elevation rings:",
            fetched,
            "cell(s) fetched for",
            "%+03d%+04d" % (lat, lon),
        )
    return fetched


def _ring_raster_plausible(path, source):
    """A cached ring raster's plausibility: the provider-fill mask
    (#1340) applied, then neither emptied by it nor one constant value
    everywhere."""
    import O4_Airport_Elevation_Insets as INSETS

    masked = INSETS.mask_fetched_provider_fill(
        path, INSETS.elevation_providers_dict.get(source["provider"]),
        label=source["stem"])
    if masked is not None and _cell_too_sparse(path, None):
        return False            # it was fill alone (#2337)
    return not INSETS.geotiff_is_constant_value(path)


def _ring_cell_walk(cell, outcomes, refresh):
    """The sources one ring cell's fetch walks, ladder order:
    ``(source, rung, may_recycle)``.  From the cell's own source on (a
    refresh: from the first), past every source the stamp passes over."""
    import O4_Airport_Elevation_Insets as INSETS

    sources = list(cell.get("sources") or [cell])
    if refresh:         # asked again: what is held decides nothing
        sources.sort(key=lambda source: source.get("fetch_rank", (0, 0)))
    stems = [source["stem"] for source in sources]
    if not refresh and cell["stem"] in stems:
        sources = sources[stems.index(cell["stem"]):]
    walk = []
    for source in sources:
        stem = source["stem"]
        if not refresh and _ring_passed_over(outcomes, stem):
            continue
        definition = INSETS.elevation_providers_dict.get(source["provider"])
        if definition is None:
            continue
        # THE RULING (2026-10-02f): fetch THROUGH the planned rung, not
        # through the provider's own (1 m, project-discovered) definition.
        rung = surround_rung_for_class(definition, source["class_m"])
        if rung is None or rung.label != source.get("source_rung"):
            # The registry moved under the plan derived at the top of
            # ensure_approach_rings: the planned stem is not what this
            # rung would write.
            UI.vprint(
                2, "   Approach ring cell", stem, "plans rung",
                source.get("source_rung"), "but the registry now offers",
                None if rung is None else rung.label, "- skipping it.",
            )
            continue
        walk.append((source, rung, not refresh and stem != cell["stem"]))
    return walk


def _record_ring_cell_walk(lat, lon, cell, result, outcomes):
    """Pass 3 of :func:`ensure_approach_rings` for one cell: record each
    source's answer, move the plan cell onto the source that answered, and
    write its provenance sidecar.  Returns 1 for a fresh fetch, else 0."""
    answered, source_rung, provenance, attempts = result
    raised = []
    for source, outcome, detail in attempts:
        if outcome == _CELL_RAISED:
            UI.vprint(2, "   Approach ring cell fetch error at",
                      source["stem"], ":", str(detail))
            raised.append(source["stem"])
        elif outcome == _CELL_CONSTANT:
            _discard_implausible_ring_cell(detail, source["stem"], outcomes)
        else:
            outcomes[source["stem"]] = NO_RING_COVERAGE
    if answered is None or answered is _RING_FETCH_SKIPPED or \
            answered is _RING_FETCH_COARSENED:
        return 0
    for stem in raised:
        outcomes[stem] = RING_FELL_THROUGH
    outcomes[answered["stem"]] = "ok"
    if answered["stem"] != cell["stem"]:
        UI.vprint(1, "   Approach ring cell", cell["stem"],
                  "falls through to", answered["stem"], "(owner RULINGS"
                  " 2026-11-27e).")
        cell.update(answered)
    if provenance is _RING_FETCH_CACHED:
        return 0
    record = dict(provenance)
    record["fetch_date"] = datetime.date.today().isoformat()
    # The sidecar records the RUNG (owner RULINGS 2026-10-02f): a
    # cell's class alone does not say which product answered it.
    record[SURROUND_RUNG_PROVENANCE_KEY] = {
        "label": source_rung.label,
        "native_resolution_m": source_rung.native_resolution_m,
        "provider": source_rung.definition.get("code", answered["provider"]),
    }
    sidecar = FNAMES.approach_ring_cell_provenance(
        lat, lon, answered["column"], answered["row"], answered["provider"],
        answered["class_m"], answered.get("source_rung_token"),
    )
    with open(sidecar, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
    return 1


#: Ring-cell fetches in flight at once against one provider, MACHINE-WIDE
#: (#1327, RULINGS 2026-10-26t): every tile of the session shares the
#: provider's cell class (``fetch_slots.cell_fetch_class``), so three
#: tiles are four streams to one host, not twelve.
APPROACH_RING_FETCH_WORKERS = 4

#: A progress line every this many finished cells (and at the last one):
#: every cell (RULINGS 2026-10-26t), so a long ring pass is seen moving.
APPROACH_RING_PROGRESS_EVERY = 1

#: A cell a Stop drained before its fetch began: no outcome is recorded,
#: so the next run fetches it.
_RING_FETCH_SKIPPED = object()

#: A cell the user's "Use coarser data" (#1351) left on the base
#: elevation: like a skipped cell, no outcome, so the next run fetches it.
_RING_FETCH_COARSENED = object()

#: A later source's raster already on disk answered the cell (no fetch).
_RING_FETCH_CACHED = object()

#: The ring pass's ``task_meter`` phase: its words for the slow-step alert,
#: and the key the alert's "Use coarser data" is answered under.
APPROACH_RING_PHASE = "approach-rings"


def _ensure_ring_candidate_footprints(tile, refresh=False):
    """Probe the footprint of every ring candidate of the tile that can be
    probed and is not known yet (:mod:`elevation_access.footprints`)."""
    from elevation_access import footprints as ea_footprints

    lat, lon = int(tile.lat), int(tile.lon)
    if refresh:
        ea_footprints.forget_tile_footprints(lat, lon)
    ladder = approach_rung_ladder()
    candidates = _approach_ring_candidates(
        lat, lon, getattr(tile, "airport_elevation_providers", "auto"),
        float("inf"), rung_label=ladder[-1].label, ladder=ladder,
    )
    return ea_footprints.ensure_tile_footprints(
        candidates, lat, lon, refresh=refresh
    )


def _fetch_approach_ring_cells(lat, lon, jobs, refresh=False):
    """Fetch ``jobs`` (``(cell, walk)`` pairs, :func:`_ring_cell_walk`) in
    a bounded pool, each cell walking its sources in ladder order: a
    source answering no coverage, a fill or a raised failure hands the
    cell to the next (RULINGS 2026-11-27e, the band's own fall-through).

    Returns one ``(answered, rung, provenance, attempts)`` per job, in
    ``jobs`` order (:func:`_record_ring_cell_walk` reads it).  Prints
    ``approach rings: N/M cells`` every
    :data:`APPROACH_RING_PROGRESS_EVERY` finished cells and folds the same
    text into the running step's ``StepProgress`` label.
    """
    if not jobs:
        return []
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import O4_Machine_Slots as MACHINE_SLOTS
    from elevation_access import fetch_slots as ea_fetch_slots

    from o4_engine import task_meter as TASK_METER

    os.makedirs(FNAMES.approach_ring_directory(lat, lon), exist_ok=True)
    total = len(jobs)
    lock = threading.Lock()
    done = [0]

    def _stop():
        if UI.red_flag:
            return _RING_FETCH_SKIPPED
        if TASK_METER.coarser_requested(APPROACH_RING_PHASE):
            return _RING_FETCH_COARSENED
        return None

    def _ask(source, source_rung):
        if _stop() is not None:
            return None, None
        try:
            with MACHINE_SLOTS.hold_class(
                ea_fetch_slots.cell_fetch_class(source["provider"]),
                APPROACH_RING_FETCH_WORKERS,
                give_up=lambda: UI.red_flag,
            ):
                if _stop() is not None:
                    return None, None
                return _fetch_cell(
                    source_rung.definition,
                    approach_ring_cell_box(
                        lat, lon, source["column"], source["row"]
                    ),
                    source["class_m"],
                    source["path"],
                    refresh=refresh,
                    partial=source.get("band_path"),
                )
        except Exception as error:
            return _CELL_RAISED, error

    def _one(job):
        """Walk one cell's sources: ``(answered, rung, provenance,
        attempts)``, ``attempts`` the passed-over ``(source, outcome,
        detail)`` in walk order (THE LADDER'S FALL-THROUGH, RULINGS
        2026-11-27e)."""
        (_cell, walk) = job
        attempts = []
        try:
            for source, source_rung, may_recycle in walk:
                stop = _stop()
                if stop is not None:
                    return (stop, None, None, attempts)
                existing = approach_ring_cell_source(source) \
                    if may_recycle else None
                if existing is not None:
                    if _ring_raster_plausible(existing, source):
                        return (source, source_rung, _RING_FETCH_CACHED,
                                attempts)
                    attempts.append((source, _CELL_CONSTANT, existing))
                    continue
                outcome, detail = _ask(source, source_rung)
                if outcome is None:
                    return (_stop() or _RING_FETCH_SKIPPED, None, None,
                            attempts)
                if outcome == _CELL_OK:
                    # no record: another flight wrote the raster
                    return (source, source_rung,
                            detail or _RING_FETCH_CACHED, attempts)
                attempts.append((
                    source, outcome,
                    source["path"] if outcome == _CELL_CONSTANT else detail,
                ))
            return (None, None, None, attempts)
        finally:
            with lock:
                done[0] += 1
                finished = done[0]
            if finished % APPROACH_RING_PROGRESS_EVERY == 0 or finished == total:
                text = "approach rings: %d/%d cells" % (finished, total)
                UI.vprint(1, "   " + text)
                UI.step_detail(text if finished < total else "")
            TASK_METER.advance(APPROACH_RING_PHASE, finished)

    TASK_METER.begin(APPROACH_RING_PHASE, total, **_ring_phase_words(jobs))
    try:
        with ThreadPoolExecutor(
            max_workers=min(APPROACH_RING_FETCH_WORKERS, total),
            thread_name_prefix="ring-fetch",
        ) as pool:
            return list(pool.map(_one, jobs))
    finally:
        TASK_METER.end(APPROACH_RING_PHASE)
        UI.step_detail("")


def _ring_phase_words(jobs):
    """The ring pass's words for the slow-step alert (#1351): what it
    downloads, from which providers at which resolution, and that it can
    finish on the base elevation ("Use coarser data")."""
    sources = sorted({
        "%s at %g m" % (source["provider"], float(
            getattr(rung, "native_resolution_m", None) or source["class_m"]))
        for source, rung, _recycle in (walk[0] for _cell, walk in jobs)})
    return {
        "what": "Downloading detailed elevation around the airports: "
                "{done} of {total} areas done",
        "why": "It is %s elevation, read area by area from a remote "
               "server" % ", ".join(sources),
        "reason": "remote_fine_elevation",
        "coarser": True,
    }


def _discard_implausible_ring_cell(cell_path, stem, outcomes):
    """Delete a constant-value ring cell and record a durable negative."""
    try:
        os.remove(cell_path)
    except OSError:
        pass
    outcomes[stem] = NO_RING_COVERAGE
    UI.vprint(
        1,
        "   INFO: approach ring cell",
        stem,
        "is one constant value everywhere (a fill served beyond the"
        " provider's true extent); recording no coverage so the base"
        " elevation source is kept there.",
    )


def _coastline_band_finer_footprint(tile, class_m):
    """Union of the 0.1 degree cell boxes where the COASTLINE BAND already
    delivers a class FINER than ``class_m``.

    Spec section 7: in coastline mode a coastal cell takes the finer of the
    band class and the ring class.  The band bakes before the rings, so a
    coarser ring must not paint over it -- its region is trimmed here, at
    the ring's single derivation site, rather than by a per-consumer veto.
    """
    from shapely.ops import unary_union

    stamp = _read_coastline_band_stamp(
        FNAMES.coastline_band_index(tile.lat, tile.lon)
    )
    boxes = []
    answered_parts = stamp.get("parts") or {}
    for stem, outcome in (stamp.get("cells") or {}).items():
        if outcome != "ok":
            continue
        parts = stem.split("_")
        if len(parts) < 4 or parts[0] != "cell":
            continue
        try:
            column, row = int(parts[1]), int(parts[2])
            resolution_m = float(parts[-1].rstrip("m"))
        except ValueError:
            continue
        if resolution_m >= class_m:
            continue
        if stem in answered_parts:      # it answers only this much of the cell
            from shapely import wkt as shapely_wkt

            boxes.append(shapely_wkt.loads(answered_parts[stem]))
            continue
        boxes.append(
            _box_geometry(
                approach_ring_cell_box(tile.lat, tile.lon, column, row)
            )
        )
    if not boxes:
        return None
    footprint = unary_union(boxes)
    # #2335: the band carries data only over its shore strip.
    strip = _coastline_band_strip(tile)
    return footprint if strip is None else footprint.intersection(strip)


def bake_approach_rings_into_alt_dem(tile, dico_airports):
    """Bake the tile's approach rings into ``tile.dem.alt_dem``, coarsest
    first (spec section 3.2).

    Placed in :func:`O4_Vector_Map.compose_tile_dem_from_disk` immediately
    AFTER the tile-wide overlay bake and BEFORE the airport smoothing
    pass: rings are BASE TERRAIN -- smoothed like base terrain, with the
    airport insets still baking last, over them.

    Each class layer is a ``gdal.BuildVRT`` mosaic of its on-disk cells
    (written to the tile's tmp directory -- a DERIVED file, never the
    shared data repo), blended through
    :func:`bake_overlay_layer_into_alt_dem` with its ring region as the
    validity mask and its own feather.  A missing cell is simply a hole
    the layer underneath fills, exactly as the band behaves.

    Returns ``True`` when at least one ring layer blended.
    """
    plan = resolve_approach_ring_plan(tile, dico_airports)
    if plan is None:
        return False
    if tile.dem is None or tile.dem.alt_dem is None:
        return False
    sources = {}
    for cell in plan["cells"]:
        path = approach_ring_cell_source(cell)
        if path is not None:
            sources[cell["stem"]] = path
    baked = []
    for layer in plan["ring_layers"]:
        paths = [
            sources[stem] for stem in layer["cells"] if stem in sources
        ]
        if not paths:
            continue
        vrt_path = _approach_ring_layer_vrt(tile, layer, paths)
        if vrt_path is None:
            continue
        region = layer["region"]
        if plan.get("coastline_mode"):
            trim = _coastline_band_finer_footprint(tile, layer["class_m"])
            if trim is not None:
                from shapely import wkt as _wkt

                region = _wkt.loads(region).difference(trim)
                if region.is_empty:
                    continue
                region = region.wkt
        outcome = bake_overlay_layer_into_alt_dem(
            tile,
            vrt_path,
            feather_m=layer["feather_m"],
            region=region,
            label="approach ring %s" % layer["ring"],
        )
        if not outcome["blended"]:
            continue
        baked.append(
            {
                "ring": layer["ring"],
                "class_m": layer["class_m"],
                "feather_m": layer["feather_m"],
                "cells": len(paths),
                "provider": sorted(
                    {
                        cell["provider"]
                        for cell in plan["cells"]
                        if cell["ring"] == layer["ring"] and cell["provider"]
                    }
                ),
            }
        )
        UI.vprint(
            1,
            "   Approach ring baked:",
            layer["ring"],
            "at",
            layer["class_m"],
            "m from",
            len(paths),
            "cell(s), feather",
            layer["feather_m"],
            "m.",
        )
    if not baked:
        return False
    tile.dem.approach_ring_provenance = {
        "layers": baked,
        "plan_stamp": approach_ring_plan_stamp(plan),
        "neighbours_unknown": plan["neighbours_unknown"],
    }
    return True


def _approach_ring_layer_vrt(tile, layer, paths):
    """The per-class VRT mosaic of a ring layer's cells.

    Written to the tile's TMP directory, never the shared data repo (spec
    STOP 4): it is derived from the cells, and a build must not write the
    corpus as a side effect.
    """
    directory = os.path.join(
        FNAMES.Tmp_dir or ".", "%+03d%+04d" % (tile.lat, tile.lon)
    )
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError:
        directory = FNAMES.Tmp_dir or "."
    vrt_path = os.path.join(
        directory,
        "approach_ring_%s_%s.vrt" % (layer["ring"], _class_key(
            layer["class_m"]).replace(".", "_")),
    )
    mosaic = gdal.BuildVRT(
        vrt_path,
        list(paths),
        options=gdal.BuildVRTOptions(
            resolution="highest",
            resampleAlg="bilinear",
            srcNodata=-32768,
            VRTNodata=-32768,
        ),
    )
    mosaic = None
    return vrt_path if os.path.isfile(vrt_path) else None
