"""EngineSession — the Controller of the one-engine / many-views design
(docs/specs/engine-protocol-multi-gui.md).

Views (the Qt application, the JSON-lines transport, the command line)
invoke COMMANDS on a session and receive typed EVENTS (o4_engine.events)
through :meth:`EngineSession.subscribe`.  The session owns worker threads,
cancellation, whole-tile percent/label math, event batching cadence, and
the run clock estimate — so every view behaves identically and none can
flood a pipe.  Subscriber callbacks run on UNSPECIFIED worker threads;
marshaling onto a user-interface thread is the view's job (the Qt view
uses one QObject bridge with a single cross-thread Signal).

Core pipeline modules never import this package: they keep calling the
``O4_UI_Utils`` module functions, whose bodies route here through the
``O4_UI_Utils.engine_session`` attribute (set on session construction) —
no import cycle, and the legacy Tkinter application keeps working through
the old ``gui`` attribute when no session exists.
"""

from __future__ import annotations

import dataclasses
import os
import threading
import time
from collections import deque
from typing import Callable, Optional

import O4_File_Names as FNAMES
import O4_Machine_Slots as SLOTS
import O4_Patch_Fast_Path as FASTPATH
import O4_Object_Stage_Beside as OBJECT_STAGE_BESIDE
import O4_Step_Reuse as REUSE
import O4_Step_Wait as STEP_WAIT
import O4_Tile_Build_Log as TILELOG
import O4_Stopped_Build as STOPPED
import O4_Tile_Failures as FAIL
import O4_Unmounted_Links as UNMOUNTED
import O4_Unpatched_Airports as UNPATCHED
import O4_UI_Utils as UI

from . import build_order as _ORDER
from .events import (
    AirportIndexReady,
    BoundaryAirportsReady,
    AutoPatchBegin, AutoPatchFailed, AutoPatchProgress, BuildDone,
    EngineEvent, EngineHello,
    ImageryDownloadsDone,
    ImageryJobDone,
    Log,
    MemoryWait,
    PackMissingArt,
    PackOldForests,
    PackOptimise,
    PackAdjust,
    GatewayAirports,
    PackOverlaps,
    PackReadOnly,
    PackPackage,
    RunDone, RunEta, ScanBatch, ScanDone, ScanProgress, SignInResult,
    SlowStep,
    StepProgress,
    TileClocks,
    TileState,
)
from . import step_clock as STEP_CLOCK
from . import step_inputs as STEP_INPUTS
from . import step_parking
from .slow_step import SlowStepWatch

#: The queue rank of a tile whose batch named no class or deadline.
_DEFAULT_RANK = _ORDER.rank()

# ---------------------------------------------------------------------------
# Whole-tile step plan (moved from O4_Qt_GUI 2026-07-15: percent math is
# Controller work — the Doctor must see the same numbers as Qt).  The static
# weights are only the FALLBACK display scale; the run clock uses learned
# per-step second estimates (tile_time_model) and live in-step rates.
# ---------------------------------------------------------------------------
STEP_WEIGHTS = {
    "vector": 0.10,
    "mesh": 0.15,
    "masks": 0.10,
    "imagery": 0.60,
    "overlays": 0.05,
}
STEP_LABELS = {
    "vector": "vector data",
    "mesh": "triangulating",
    "masks": "water masks",
    "imagery": "imagery & DSF",
    "overlays": "overlays",
}
# Noun forms for end-of-run failure reporting ("the mesh step failed") —
# the progress labels above are gerunds and read badly in a sentence.
STEP_FAILURE_NOUNS = {
    "vector": "vector data",
    "mesh": "mesh",
    "masks": "water masks",
    "imagery": "imagery/DSF",
    "overlays": "overlay",
}


# The row label of a tile built without one of its airport patches (#564).
BUILT_WITH_WARNINGS = "built with warnings"


def last_outcome_counts(last_ok):
    """``(built, failed)`` for ``RunDone`` from each tile's LAST outcome
    (#1624): a tile re-queued after a fixable failure (a Custom Scenery
    link to an unmounted drive, #695) that then builds is built, not
    also failed."""
    built = sum(1 for ok in last_ok.values() if ok)
    return built, len(last_ok) - built


def _mesh_order_rows(lat, lon, tile) -> list:
    """The built tile's scenery-order warnings (#1729): another pack's
    ground drawn instead of it, or it drawn over a local mesh."""
    import O4_Config_Utils as CFG
    import O4_Mesh_Order as MESHORDER
    return MESHORDER.degraded_rows(
        getattr(CFG, "custom_scenery_dir", "") or "", lat, lon,
        getattr(tile, "build_dir", "") or "")


def build_done(lat, lon, ok, records, app_driven=False, notes=(),
               degraded=()):
    """A tile's ``BuildDone`` from its raw failure ``records``
    (``O4_Tile_Failures.record``), folded to one user message per cause
    (issue #562).  Shared with the parallel orchestrator's dead-worker
    path.

    A BUILT tile (``ok``) turns its airport records into WARNINGS — an
    airport without a patch (owner RULINGS 2026-10-12a, #564).  A tile
    that was NOT built reports its tile-scoped records as ``failures``
    (an unpatched airport on a tile that does not exist is no news: its
    ``AutoPatchFailed`` line is already in the log); when airport records
    are all there is, they are what ended the tile.

    ``app_driven`` (``EngineSession.app_driven``): an app is on the other
    end, so "report it" reads "Press Report this problem"; a shell or
    harness build is given the log's path instead.

    ``notes`` are raw NOTE records of a built tile — it was built on
    stand-in elevation for some cell (owner RULINGS 2026-10-12e).

    ``degraded`` are raw WARNING records of outputs a built tile has NOT
    as asked (``O4_Tile_Failures.from_degraded``, #853): they join
    ``warnings`` after the unpatched airports and never count as one.
    """
    tile = FNAMES.short_latlon(lat, lon)
    try:
        # THE log a failure report reads (o4_engine.failure_report).
        from O4_Engine_Stderr_Log import engine_stderr_log_path
        log_path = engine_stderr_log_path()
    except Exception:                                    # pragma: no cover
        log_path = ""
    ending = [r for r in records if r.get("scope") != "airport"]
    unpatched = [r for r in records if r.get("scope") == "airport"]
    airports = [r for r in unpatched if not r.get("secondary")]
    if ok:
        # A tile-scoped cause on a tile that WAS built is an error a step
        # printed and then recovered from: not a warning.
        return BuildDone(
            lat=lat, lon=lon, ok=True,
            warnings=FAIL.fold(list(unpatched) + list(degraded), tile,
                               built=True, log_path=log_path,
                               report_button=app_driven),
            notes=FAIL.fold(notes, tile, built=True, log_path=log_path,
                            report_button=app_driven, note=True),
            # The same airports one by one (#564): each entry is a
            # message of its own plus its ``stage``, so it feeds
            # ``failure_report`` unchanged.
            unpatched_airports=[
                dict(FAIL.fold([r], tile, built=True, log_path=log_path,
                               report_button=app_driven)[0],
                     stage=r.get("stage", "")) for r in airports])
    failures = FAIL.fold(
        ending or unpatched or [FAIL.record(FAIL.UNMAPPED_STEP)],
        tile, log_path=log_path, report_button=app_driven)
    return BuildDone(lat=lat, lon=lon, ok=False,
                     error=FAIL.headline(failures), failures=failures)
def _offer_gateway_airports(lat: int, lon: int) -> None:
    """#1989: once a tile is built, its graded airports X-Plane flattens
    and its Gateway packs with a newer version, offered through a
    ``GatewayAirports`` event — on a thread of its own, so the Gateway's
    answer never holds up the next tile."""
    def work():
        from auto_patch import gateway_stage as _GW

        from .xplane_root import xplane_root_for
        try:
            root = xplane_root_for(lat, lon)
        except Exception:
            return
        _GW.gateway_stage(lat, lon, root)

    threading.Thread(target=work, daemon=True,
                     name="o4-gateway-check").start()


def _offer_gateway_early(tiles) -> None:
    """#2169 follow-up: before any patch is built, the run's tiles' Global
    Airports airports that need the Gateway pack (``gateway_stage.
    gateway_early``), each asked once per run — on a thread of its own,
    so reading the feeds never holds up the run's first step."""
    cells = [(int(t[0]), int(t[1])) for t in tiles]

    def root_of(lat, lon):
        from .xplane_root import xplane_root_for
        try:
            return xplane_root_for(lat, lon)
        except Exception:
            return None

    def work():
        from auto_patch import gateway_stage as _GW
        _GW.gateway_early(cells, root_of)

    threading.Thread(target=work, daemon=True,
                     name="o4-gateway-early").start()


def _gateway_line(tile, icaos) -> str:
    """The log line of a tile built again for a Gateway install."""
    return ("Tile %s: %s was installed from the Gateway during this run "
            "after its patch was built against Global Airports; building "
            "its vector step again to patch it against the Gateway pack."
            % (FNAMES.short_latlon(*tile), ", ".join(icaos)))


def _offer_pack_overlaps(lat: int, lon: int) -> None:
    """#2145: once a tile is built, the large structures two packs both
    draw near its airports, offered through a ``PackOverlaps`` event — on
    a thread of its own (it reads the packs' DSFs)."""
    def work():
        from auto_patch import overlap_stage as _OV

        from .xplane_root import xplane_root_for
        try:
            root = xplane_root_for(lat, lon)
        except Exception:
            return
        _OV.overlap_stage(lat, lon, root)

    threading.Thread(target=work, daemon=True,
                     name="o4-overlap-check").start()


SCAN_FLUSH_SECONDS = 0.1     # scan streaming cadence (~10 Hz)
# RunEta / TileClocks / clock-step progress cadence: twice a second, so
# the apps' clocks and bars move between step events (owner 2026-11-16);
# the Qt window's clock timer and the parallel ticker read it too.
ETA_EMIT_SECONDS = 0.5
RATE_MIN_SPAN_SECONDS = 3.0  # need this much window before trusting a rate
RATE_MIN_GAIN_PERCENT = 0.5  # ...and this much percent gained inside it


def with_auto_overlays(do_vector, do_imagery, do_overlays):
    """The overlay step's switch for a batch: on for every FULL tile (map
    data and imagery both built), whose mesh hides X-Plane's own roads,
    forests and buildings (#2021, RULINGS 2026-11-12e); the step itself
    skips a tile other scenery covers (``O4_Overlay_Utils.auto_overlay``)."""
    return bool(do_overlays or (do_vector and do_imagery))


def plan_steps(do_vector, do_imagery, do_overlays, steps=None):
    """Ordered ``(key, base_fraction, slice_fraction)`` plan for the selected
    steps, slices normalized so a full tile is exactly 1.0.

    ``steps`` (additive, spec §3.8) selects exact step keys and overrides
    the three booleans — the phase-aware orchestrator uses it to hand a
    worker child one step at a time.
    """
    if steps:
        keys = list(steps)
    else:
        keys = []
        if do_vector:
            keys += ["vector", "mesh", "masks"]
        if do_imagery:
            keys.append("imagery")
        if do_overlays:
            keys.append("overlays")
    total = sum(STEP_WEIGHTS[k] for k in keys)
    plan, base = [], 0.0
    for k in keys:
        weight = STEP_WEIGHTS[k] / total
        plan.append((k, base, weight))
        base += weight
    return plan


# The imagery step's bars: 1 = scenery-file render, 2 = texture downloads,
# 3 = DDS conversion, weighted by their planned seconds when the tile has
# a download plan (#622) and by these shares otherwise.
IMAGERY_BAR_WEIGHTS = {1: 0.20, 2: 0.55, 3: 0.25}


def imagery_bar_weights(components):
    """Bar weights from :func:`tile_time_model.imagery_components`, or
    the static :data:`IMAGERY_BAR_WEIGHTS` without them."""
    if not components:
        return dict(IMAGERY_BAR_WEIGHTS)
    weights = {1: components.get("render", 0.0),
               2: components.get("download", 0.0),
               3: components.get("convert", 0.0)}
    total = sum(weights.values())
    if total <= 0:
        return dict(IMAGERY_BAR_WEIGHTS)
    return {bar: seconds / total for bar, seconds in weights.items()}


def step_progress(step_key, bars, imagery_weights=None):
    """Percent (0-100) inside one step from the three legacy progress bars,
    or None when the step reports no usable percentage (mesh triangulation,
    overlay extraction)."""
    if step_key in ("vector", "masks"):
        return bars.get(1, 0)
    if step_key == "imagery":
        weights = imagery_weights or IMAGERY_BAR_WEIGHTS
        return sum(weights.get(bar, 0.0) * bars.get(bar, 0)
                   for bar in (1, 2, 3))
    return None


# The legacy bars that carry a live rate for each step.  The imagery
# step runs its three activities CONCURRENTLY (1 = DSF render,
# 2 = texture downloads, 3 = DDS conversion), so its remaining time is
# the slowest bar's remaining, measured per bar — extrapolating the
# blended step_progress percent instead let the fast early DSF-render
# motion dominate the window, and the estimate then climbed for
# minutes as that transient aged out and the rate collapsed to
# download pace.
STEP_RATE_BARS = {"vector": (1,), "masks": (1,), "imagery": (1, 2, 3)}


# What a reused step (#615) is priced at: a record read, not a build.
REUSED_STEP_SECONDS = 1.0


def _clear_boundary_skips():
    """A new run starts with no tile's airport selection recorded (#1643,
    ``O4_Vector_Map.BOUNDARY_SKIPPED_INTO``)."""
    try:
        import O4_Vector_Map as _VMAP

        _VMAP.BOUNDARY_SKIPPED_INTO.clear()
    except Exception:                                    # pragma: no cover
        pass


#: The tile row's label while its imagery step lands the airport cores
#: (RULINGS 13p); the core row's own words (``O4_Imagery_OnDemand_Text``).
CORES_STEP_LABEL = "Sharpening airport imagery · %d of %d squares"


def _note_run_meshes(tile, cells) -> None:
    """Land the run's tiles that build a mesh for the object stage of
    ``tile`` (#2290).  Never fatal."""
    try:
        from auto_patch import guest_stage as _GUESTS

        _GUESTS.note_run_meshes(tile, cells)
    except Exception:                                    # pragma: no cover
        pass


def _core_seconds_for(airports):
    """Predicted seconds to land ``airports`` airports' cores (the middle
    of ``imagery_after_build.core_seconds``); 0 for none."""
    if not airports:
        return 0.0
    from .imagery_after_build import core_seconds
    low, high = core_seconds(int(airports))
    return (low + high) / 2.0


def _core_airports(tile, planned):
    """Airports whose cores an on-demand build of ``tile`` lands in its
    imagery step (at least one); 0 for a build not on demand."""
    try:
        import O4_Imagery_Placeholder as PLACEHOLDER
        if not PLACEHOLDER.drop(tile):
            return 0
        if planned is None:
            from . import tile_time_model
            planned = tile_time_model.planned_airports(tile.lat, tile.lon)
    except Exception:
        return 0
    # ``planned_airports`` answers ``{icao: None}`` (a mapping), a caller
    # may pass a count: count the airports either way (EGNS 1.0.513).
    count = len(planned) if hasattr(planned, "__len__") else int(planned or 0)
    return max(1, count)


def _core_share(cores, estimates):
    """The imagery step's share that is its airport cores: their
    predicted ``cores`` seconds over the step's (which
    :func:`_predict_step_seconds` made include them); 0 for none."""
    total = float(estimates.get("imagery", 0.0) or 0.0)
    return min(1.0, cores / total) if cores > 0 and total > 0 else 0.0


def _predict_step_seconds(lat, lon, features, steps):
    """Learned per-step estimates, or static-weight-scaled defaults when the
    time model is unavailable (module optional during bring-up).  A step
    the build will reuse (``features["reused_steps"]``) costs
    :data:`REUSED_STEP_SECONDS`, so its window of the bar is a sliver."""
    features = dict(features or {})
    reused_steps = set(features.pop("reused_steps", ()) or ())
    core_airports = int(features.pop("core_airports", 0) or 0)
    try:
        from . import tile_time_model
        estimates = tile_time_model.predict_step_seconds(
            lat, lon, features, steps)
    except Exception:
        estimates = {k: 600.0 * STEP_WEIGHTS[k] for k in steps}
    for key in reused_steps & set(estimates):
        estimates[key] = REUSED_STEP_SECONDS
    if core_airports and "imagery" in estimates:
        # RULINGS 13p: an on-demand build lands its airport cores inside
        # the imagery step; their seconds weigh that step (#2045).
        estimates["imagery"] = (float(estimates["imagery"])
                                + _core_seconds_for(core_airports))
    return estimates


def prediction_features(lat, lon, provider, zoomlevel, custom_build_dir):
    """The feature dictionary a build-time prediction runs on.

    Provider and zoom identify the imagery bucket; the texture counts
    (estimated from this tile's history plus the ``.dds`` files already
    on disk) carry the cold/warm cache state, so a fully cached rebuild
    predicts materially cheaper than a cold one; ``reused_steps`` names
    the steps whose output is current (``O4_Step_Reuse``, #615).  Never
    raises.
    """
    features = {"zoomlevel": zoomlevel, "provider": provider}
    try:
        from . import tile_time_model
        planned = tile_time_model.planned_airports(lat, lon)
        if planned is not None:
            features["airports_planned"] = planned
    except Exception:
        pass
    tile = None
    try:
        import O4_Config_Utils as CFG
        tile = CFG.Tile(lat, lon, custom_build_dir)
        tile.read_from_config()
        features["reused_steps"] = list(REUSE.predicted_reuse(tile))
        features["core_airports"] = _core_airports(
            tile, features.get("airports_planned"))
    except Exception:
        pass
    try:
        from . import tile_time_model
        if getattr(tile, "texture_mode", "") == "default_xplane":
            # X-Plane's own textures: nothing to download or convert.
            features.update(textures_total=0, textures_missing=0,
                            textures_to_download=0)
            return features
        textures_directory = os.path.join(
            FNAMES.build_dir(lat, lon, custom_build_dir), "textures")
        features.update(tile_time_model.estimate_texture_features(
            lat, lon, zoomlevel, provider, textures_directory,
            jpeg_directory=_imagery_cache_directory(lat, lon, zoomlevel,
                                                    provider)))
    except Exception:
        pass
    return features


def _imagery_weights_for(lat, lon, provider, zoomlevel, custom_build_dir):
    """The imagery step's bar weights for this tile's planned download."""
    try:
        from . import tile_time_model
        features = prediction_features(lat, lon, provider, zoomlevel,
                                       custom_build_dir)
        return imagery_bar_weights(
            tile_time_model.imagery_components(lat, lon, features))
    except Exception:
        return dict(IMAGERY_BAR_WEIGHTS)


def _imagery_cache_directory(lat, lon, zoomlevel, provider):
    """Where the imagery cache keeps this source's orthophotos for the
    tile, or None (a combined source has no single folder)."""
    try:
        import O4_Imagery_Utils as IMG
        definition = IMG.providers_dict.get(provider)
        if not definition or not zoomlevel:
            return None
        return FNAMES.jpeg_file_dir_from_attributes(
            lat, lon, int(zoomlevel), definition)
    except Exception:
        return None


# Every planned step keeps at least this share of the bar, so its
# window never vanishes (a reused step is priced at a second).
DISPLAY_MIN_SHARE = 0.01


def reweight_plan_by_seconds(plan, estimated_seconds):
    """The plan's step windows re-scaled by predicted per-step seconds.

    The static :data:`STEP_WEIGHTS` say imagery is 60 % of every build —
    wildly wrong for a cached rebuild or an airport-heavy tile.  With a
    per-step second estimate in hand, the whole-tile percent scale is
    proportional to predicted time, so the bar moves at the pace of the
    work (#2045).  A step missing an estimate is priced at a second, and
    every step keeps :data:`DISPLAY_MIN_SHARE` of the bar.

    There is no CEILING any more.  The 2026-07-23 cap (3x a step's
    canonical share) answered one hours-long vector record poisoning the
    history; it also capped every honest airport solve near a third of
    the bar, so +39-105 (2026-11-13: KDEN, 89 % of the build in the
    vector step) sat still for ~90 % of the build and raced through the
    rest.  Outliers are the model's to absorb (medians over three
    records, per-airport solve times), not the bar's.
    """
    keys = [key for (key, _base, _width) in plan]
    seconds = {}
    for key in keys:
        estimate = (estimated_seconds or {}).get(key)
        if not isinstance(estimate, (int, float)) or estimate <= 0:
            estimate = 1.0
        seconds[key] = float(estimate)
    total = sum(seconds.values())
    if not keys or total <= 0:
        return list(plan)
    floor = min(DISPLAY_MIN_SHARE, 1.0 / len(keys))
    raw = {key: seconds[key] / total for key in keys}
    lifted = {key: max(share, floor) for key, share in raw.items()}
    scale = sum(lifted.values())
    reweighted, base = [], 0.0
    for key in keys:
        width = lifted[key] / scale
        reweighted.append((key, base, width))
        base += width
    return reweighted


def _record_tile_build(lat, lon, features, step_seconds):
    try:
        from . import tile_time_model
        tile_time_model.record_build(lat, lon, features, step_seconds)
    except Exception:
        pass


def _configured_build_slots():
    """The resolved ``max_build_slots`` value (1 when unavailable).

    0 means Auto: :func:`O4_Parallel_Utils.effective_build_slots` scales
    to this machine's cores AND memory.  A missing configuration module
    (headless harnesses) stays at the conservative 1.
    """
    try:
        import O4_Config_Utils as CFG
        import O4_Parallel_Utils as PARALLEL_UTILS
        return PARALLEL_UTILS.effective_build_slots(
            getattr(CFG, "max_build_slots", 1))
    except Exception:
        return 1


class _EtaTracker:
    """The run clock: elapsed + a defensible remaining-time estimate.

    Design (2026-07-15, replacing the naive whole-run extrapolation whose
    static step weights made the estimate wildly wrong on auto-patch-heavy
    or imagery-cached tiles):

    * FUTURE work (queued tiles, this tile's not-yet-started steps) is
      priced by the learned per-step model (same-tile history first — the
      dominant rebuild case — then cross-tile rates).
    * The CURRENT step is priced by its own live progress rate over a
      sliding window, so a fully-cached imagery step collapses the
      estimate within seconds instead of at 60 % weight; while the rate
      is unwarmed, the model estimate minus elapsed (floored at zero) is
      used instead.
    * A step with no live percentage of its own (vector, mesh,
      overlays) is priced by its :class:`~o4_engine.step_clock.StepClock`
      (``step_clock``, set by the session at the step's start): the
      vector step's airports one by one from their predicted solve
      seconds (#2045), an overrun receding rather than reading "done".
    * No estimate is reported at all until SOME basis exists (views show
      a dash, never a wild number).
    """

    def __init__(self, tiles, plan, per_tile_estimates):
        self.t0 = time.time()
        self.tiles = list(tiles)
        self.plan = plan
        self.estimates = per_tile_estimates    # {(lat,lon): {step: seconds}}
        # Per-tile planned step keys: batches enqueued into a live run
        # may select different steps than the batch that started it.
        self.planned_keys = {
            tile: [key for (key, _base, _width) in plan]
            for tile in self.tiles
        }
        self.tile_index = 0
        self.step_key = None
        self.step_started_at = None
        # bar number -> deque of (t, percent) in the current step;
        # maxlen bounds a percent that stalls forever (the gain-based
        # trim below only fires on gain).
        self.bar_windows = {}
        self.step_clock = None                 # the running step's clock
        # A foreground download blocking the running step (#2218):
        # (since, the step's own remaining when it began) while one
        # runs, and the seconds the step has spent waiting on them.
        self.download_wait = None
        self.download_waited = 0.0
        self.clock = time.time                 # tests inject a clock
        self.finished_steps = {}               # (lat,lon) -> set(step)
        # Per-tile wall clocks (TileClocks event, protocol 1.3): first
        # step start stamp, and the frozen final elapsed at the tile's
        # terminal (BuildDone / all planned steps finished).
        self.tile_t0 = {}                      # (lat,lon) -> wall time
        self.tile_final = {}                   # (lat,lon) -> seconds

    def add_tiles(self, tiles, per_tile_estimates, planned_keys):
        """Extend the run with tiles enqueued while it is running."""
        for tile in tiles:
            if tile not in self.tiles:
                self.tiles.append(tile)
            self.planned_keys[tile] = list(planned_keys)
            self.estimates[tile] = per_tile_estimates.get(tile, {})
            self.finished_steps.pop(tile, None)
            # A re-enqueued tile restarts its clock with its steps.
            self.tile_t0.pop(tile, None)
            self.tile_final.pop(tile, None)

    def is_tile_finished(self, tile):
        planned = self.planned_keys.get(tile, ())
        return bool(planned) and (
            len(self.finished_steps.get(tile, set())) >= len(planned))

    # -- feed ------------------------------------------------------------
    def step_started(self, tile, key):
        self.tile_index = max(self.tile_index, self.tiles.index(tile))
        self.step_key = key
        self.step_started_at = self.clock()
        self.tile_t0.setdefault(tile, self.step_started_at)
        self.bar_windows = {}
        self.download_wait = None
        self.download_waited = 0.0

    def step_finished(self, tile, key):
        self.finished_steps.setdefault(tile, set()).add(key)
        self.step_key = None
        self.step_clock = None
        if self.is_tile_finished(tile):
            self.tile_terminal(tile)

    def tile_terminal(self, tile):
        """Freeze the tile's clock at its terminal (done, failed or
        stopped) — idempotent, and a no-op for a tile that never
        started (its elapsed stays 0.0)."""
        if tile in self.tile_final:
            return
        t0 = self.tile_t0.get(tile)
        if t0 is not None:
            self.tile_final[tile] = max(0.0, time.time() - t0)

    def percent_sample(self, bar, percent):
        window = self.bar_windows.setdefault(bar, deque(maxlen=10000))
        window.append((time.time(), float(percent)))
        # Keep the TIGHTEST window that still carries a measurable
        # rate: drop the oldest sample only while the ones behind it
        # still span the minimum time and percent gain.  A fixed time
        # window (the old 20 s one) meant an hours-long download step
        # never gained 0.5 % inside it, so the live rate NEVER engaged
        # and the estimate fell back to the crude model heuristics.
        while len(window) > 2:
            (t_next, p_next) = window[1]
            (t_last, p_last) = window[-1]
            if (t_last - t_next >= RATE_MIN_SPAN_SECONDS
                    and p_last - p_next >= RATE_MIN_GAIN_PERCENT):
                window.popleft()
            else:
                break

    def _bar_remaining(self, bar):
        """This bar's remaining seconds by its own live rate, 0.0 for
        a finished bar, or None with no usable rate yet."""
        window = self.bar_windows.get(bar)
        if not window:
            return None
        (t_first, p_first), (t_last, p_last) = window[0], window[-1]
        if p_last >= 100.0:
            return 0.0
        span, gained = t_last - t_first, p_last - p_first
        if (span >= RATE_MIN_SPAN_SECONDS
                and gained >= RATE_MIN_GAIN_PERCENT):
            return (100.0 - p_last) * span / gained
        return None

    # -- read ------------------------------------------------------------
    def _current_step_remaining(self):
        """The running step's remaining seconds (#2218).

        While a foreground download blocks the step (an extract the
        step's query needs, ``download_meter.downloading``), the step
        waits on bytes, not on compute: its remaining is the download's
        unmoved bytes at the measured throughput PLUS what the step had
        left when the download began, held still.  The step's own
        clocks (model overrun, bar rates) do not run meanwhile — the
        old floor took the larger of the two, and the model's overrun
        stretched with every waited minute (TLPL +13-061: ~7 h quoted
        for a 14 min download).  The waited seconds come off the step's
        elapsed afterwards, and its bar windows restart (the download
        drove bar 1 with its own percentage).  A counted phase floors
        the result at its own measured pace (``task_meter``)."""
        now = self.clock()
        try:
            from . import download_meter, task_meter
        except Exception:                            # pragma: no cover
            return self._current_step_remaining_base(now)
        if download_meter.downloading():
            if self.download_wait is None:
                self.download_wait = (
                    now, self._current_step_remaining_base(now))
            active = download_meter.active_remaining_seconds()
            base = self.download_wait[1] + (active or 0.0)
        else:
            if self.download_wait is not None:
                self.download_waited += max(
                    0.0, now - self.download_wait[0])
                self.download_wait = None
                self.bar_windows = {}
            base = self._current_step_remaining_base(now)
        active = task_meter.active_remaining_seconds()
        return base if active is None else max(base, active)

    def _current_step_remaining_base(self, now=None):
        from .tile_time_model import remaining_step_seconds

        if self.step_key is None or self.step_started_at is None:
            return 0.0
        now = self.clock() if now is None else now
        # The step's own time: its elapsed less its download waits.
        own_now = now - self.download_waited
        tile = self.tiles[self.tile_index]
        estimate = self.estimates.get(tile, {}).get(self.step_key)
        elapsed = own_now - self.step_started_at
        # The step's own clock, for a step with no live percentage.
        clock = self.step_clock
        if clock is not None and clock.key == self.step_key \
                and self.step_key in STEP_CLOCK.CLOCK_STEPS:
            return clock.remaining(own_now)
        # Live per-bar rates once any window has substance: the step's
        # activities run concurrently, so the SLOWEST bar is the step's
        # remaining time (bars without a rate yet simply don't vote —
        # by the time they matter they have one).
        bar_estimates = [
            self._bar_remaining(bar)
            for bar in STEP_RATE_BARS.get(self.step_key, ())
        ]
        bar_estimates = [
            value for value in bar_estimates if value is not None
        ]
        if bar_estimates:
            return max(bar_estimates)
        # No live signal: the model estimate, degrading into
        # overrun-proportional remaining once outlived (a None estimate
        # prices the running step by pure elapsed extrapolation rather
        # than as free — "free" made the whole-run figure absurdly low
        # exactly when the current step was the expensive one).
        return remaining_step_seconds(estimate, elapsed)

    def remaining(self):
        """Whole-run remaining seconds, or None with no basis at all."""
        if not self.tiles:
            return None
        total = self._current_step_remaining()
        current_tile = self.tiles[min(self.tile_index, len(self.tiles) - 1)]
        planned_default = [k for (k, _b, _w) in self.plan]
        for i, tile in enumerate(self.tiles):
            if i < self.tile_index:
                continue
            done = self.finished_steps.get(tile, set())
            for key in self.planned_keys.get(tile, planned_default):
                if key in done:
                    continue
                if tile == current_tile and key == self.step_key:
                    continue      # current step already priced above
                estimate = self.estimates.get(tile, {}).get(key)
                if estimate is not None:
                    total += estimate
        return total if total > 0 else None

    def tile_remaining(self, tile):
        """One tile's own remaining seconds, or None with no basis.

        The current tile's running step is priced by the SAME live
        machinery the run clock uses (bar rates, the auto-patch model,
        meter floors); every other unfinished planned step is priced by
        the learned model.  A queued tile with no estimates at all
        reports None — a dash, never a guess.
        """
        if tile in self.tile_final:
            return 0.0
        done = self.finished_steps.get(tile, set())
        planned = self.planned_keys.get(
            tile, [k for (k, _b, _w) in self.plan])
        current_tile = (self.tiles[min(self.tile_index,
                                       len(self.tiles) - 1)]
                        if self.tiles else None)
        total = 0.0
        have_basis = False
        if tile == current_tile and self.step_key is not None:
            total += self._current_step_remaining()
            have_basis = True
        for key in planned:
            if key in done:
                have_basis = True
                continue
            if tile == current_tile and key == self.step_key:
                continue          # priced live above
            estimate = self.estimates.get(tile, {}).get(key)
            if estimate is not None:
                total += estimate
                have_basis = True
        return total if have_basis else None

    def tile_rows(self):
        """The TileClocks payload: one row per tile in the run."""
        now = time.time()
        rows = []
        for tile in self.tiles:
            final = self.tile_final.get(tile)
            if final is not None:
                elapsed, finished = final, True
            else:
                t0 = self.tile_t0.get(tile)
                elapsed = (now - t0) if t0 is not None else 0.0
                finished = False
            rows.append((int(tile[0]), int(tile[1]),
                         round(max(0.0, elapsed), 1),
                         self.tile_remaining(tile), finished))
        return tuple(rows)


def stopped_tile_state(lat, lon, custom_build_dir="", attempt=0):
    """The ``TileState`` of a tile whose build was STOPPED (#598): the
    scenery packs the build rewrote are put back, and ``detail`` says what
    the tile is left with (``O4_Stopped_Build.settle``).  ONE place for
    the session and the parallel orchestrator; never raises.  ``attempt``
    is the stopped attempt's number, taken when the stop was decided
    (#1326); 0 lets ``EngineSession._emit`` stamp the current one."""
    try:
        detail = STOPPED.settle(
            FNAMES.build_dir(lat, lon, custom_build_dir), lat, lon)
    except Exception:
        detail = ""
    return TileState(lat=lat, lon=lon, state="queued", label="stopped",
                     detail=detail, attempt=attempt)


def _note_storage_session(tiles) -> None:
    """The disk budget never clears a tile built or queued in this
    session (#2087, ``storage_priority.note_session``)."""
    try:
        from . import storage_priority
        storage_priority.note_session(tiles)
    except Exception as error:                       # pragma: no cover
        print("storage session note failed: %r" % (error,))


def _recall_from_tier(tile) -> None:
    """Lay back what a mounted storage tier holds of the tile's inputs
    and rebuild data before its step (#2087, ``storage_tier_data``); a
    failure only means the step downloads as before."""
    lat, lon = getattr(tile, "lat", None), getattr(tile, "lon", None)
    if lat is None or lon is None:
        return
    try:
        from . import storage_tier_data
        storage_tier_data.recall_tile(lat, lon)
    except Exception as error:                       # pragma: no cover
        print("storage tier recall failed: %r" % (error,))


def _step_reservation_gigabytes(key, tile):
    """What this process's step reserves on the machine memory ledger:
    nothing in a parallel run's worker (its parent reserved the step when
    it admitted it), else the step's default projection
    (``parallel.step_reservation_gigabytes``)."""
    import O4_Machine_Memory as MEMORY
    if os.environ.get(MEMORY.ENV_STEP_RESERVED):
        return 0.0
    from . import parallel
    return parallel.step_reservation_gigabytes(
        key, getattr(tile, "elevation_level", None))


class EngineSession:
    """One engine, many views: commands in, typed events out."""

    def __init__(self, version: str = ""):
        from .lane_home import require_private_home
        require_private_home()
        self._subscribers: list = []
        self._lock = threading.Lock()
        self._seq = 0
        self._scan_generation = 0
        # (working_dir, generation, {key: TileInfo}, {key: WorldTile}) of
        # the last completed scan: the Library reuses it (scanned_tiles,
        # #2006; scanned_world, #2024).
        self._scanned = None
        self._building = False
        #: the machine-ledger hold on the tile this process builds
        #: (``O4_Machine_Memory.hold_tile``): no cleanup touches it
        self._tile_hold = None
        # Build display state (moved from the Qt view): current step plus
        # the three legacy bar values plus the auto-patch fold.
        self._current_step = None          # (tile, key, base, width)
        # The running step's stuck-step alert (#1351, ``slow_step``).
        self._slow_step = SlowStepWatch(self._emit)
        self._bar_values = {1: 0, 2: 0, 3: 0}
        self._autopatch_state = None
        # The running step's clock (#2045, ``step_clock``).
        self._step_clock: Optional[STEP_CLOCK.StepClock] = None
        # The causes declared for the tile currently building (H1's
        # per-airport records, the steps' named error exits): raw
        # ``O4_Tile_Failures.record`` dicts, folded into its BuildDone.
        self._tile_failures: list = []
        # An APP is on the other end (the JSONL transport, the Qt window):
        # it has the "Report this problem" button (#565).  False for a
        # shell or harness build, whose remedy names the log instead.
        self.app_driven = False
        self._eta: Optional[_EtaTracker] = None
        self._eta_last_emit = 0.0
        # Per-tile cancellation (docs/specs/parallel-tile-builds.md §3.4):
        # tiles the user cancelled individually, the tile currently being
        # built by the in-process worker, and whether the WHOLE run was
        # cancelled (the historic red_flag semantics).
        self._cancelled_tiles: set = set()
        self._active_tile = None
        self._cancel_all = False
        # Per-tile admission count for this session (#1326): every time a
        # tile joins a run it starts a new ATTEMPT, stamped on its
        # TileState / StepProgress events, so a front end can tell the
        # late news of a stopped attempt from the attempt re-queued after
        # it.  Never reset: the numbers only rise.
        self._tile_attempts: dict = {}
        # True while the current run was a per-step worker-child command
        # (``build(steps=...)``): such a run covers ONE step, so the
        # per-tile total line is the parent orchestrator's to print.
        self._stepwise_run = False
        self._prefetch_imagery = False     # see build(prefetch=...)
        self._objects_beside = False       # see build(objects_beside=...)
        self._imagery_token_lent = True    # ... and its token came with it
        self._next_token_lent = True
        # Each tile build's own log and record row in its build folder
        # (#1226).  Opened by whichever process orchestrates the tile —
        # this worker in-process, the parallel run in the parent — and
        # never by a per-step worker child, whose lines the parent logs.
        self.tile_logs = TILELOG.TileBuildLogs()
        # The live parallel run (subprocess scheduler), when one exists.
        self._parallel = None
        # In-process work queue: per-tile items the worker consumes and
        # enqueue_build appends to while a run is live.  One lock guards
        # the queue AND the building flag transition, so a batch can
        # never be appended into a run that just decided to finish.
        self._work_queue: deque = deque()
        # #1643: each tile this in-process run took off the queue, as the
        # queue item, so a tile can be queued again with its own batch.
        self._run_items: dict = {}
        self._work_queue_lock = threading.Lock()
        # tile -> its batch's per-build switches (#818, build(overrides=)).
        self._tile_overrides: dict = {}
        # tile -> its batch's queue rank (World spec §8.4, build_order).
        self._tile_priority: dict = {}
        # tile -> its build folder (:meth:`tile_build_dir`).
        self._tile_build_dirs: dict = {}
        # Serializes enqueue_build decisions (one view command at a time).
        self._command_lock = threading.Lock()
        # Provider-account status the secret store owns and the command
        # thread may not read (see _api_key_stored): session_name -> bool,
        # plus the set of sessions a probe worker is currently reading.
        self._provider_status_lock = threading.Lock()
        self._api_key_stored_cache: dict = {}
        self._api_key_probes: set = set()
        # True while an airport-index build worker is running, so a second
        # airport_index command joins it instead of starting a second
        # 380 MB parse (see the command's own note).
        self._airport_index_lock = threading.Lock()
        self._boundary_request_lock = threading.Lock()
        self._boundary_request_id = 0
        self._airport_index_building = False
        UI.engine_session = self
        self._emit(EngineHello(ortho4xp_version=version))

    # ------------------------------------------------------------------
    # Event plumbing
    # ------------------------------------------------------------------
    def subscribe(self, callback: Callable[[EngineEvent], None]):
        """Register a view callback.  Called on unspecified worker threads;
        exceptions in callbacks are swallowed (a broken view must never
        break the build)."""
        self._subscribers.append(callback)

    def _emit(self, event: EngineEvent):
        with self._lock:
            self._seq += 1
            object.__setattr__(event, "seq", self._seq)
            object.__setattr__(event, "ts", time.time())
            if (isinstance(event, (TileState, StepProgress, SlowStep,
                                   MemoryWait))
                    and not event.attempt):
                object.__setattr__(event, "attempt", self._tile_attempts.get(
                    (int(event.lat), int(event.lon)), 0))
        self._note_tile_terminal(event)
        for callback in list(self._subscribers):
            try:
                callback(event)
            except Exception:
                pass

    def _note_tile_terminal(self, event):
        """Close a tile's build log at its terminal event (#1226): its
        ``BuildDone``, or the stopped ``TileState``."""
        try:
            if isinstance(event, BuildDone):
                if event.ok:
                    outcome = ("warnings" if event.warnings or any(
                        n.get("problem", True) for n in event.notes) else "ok")
                    closing = ()
                else:
                    outcome = "failed"
                    closing = ["*** Tile %s failed: %s" % (
                        FNAMES.short_latlon(event.lat, event.lon),
                        event.error or "see above")]
                self.tile_logs.finish((event.lat, event.lon), outcome,
                                      len(event.warnings), closing)
            elif (isinstance(event, TileState) and event.state == "queued"
                    and event.label == "stopped"):
                self.tile_logs.finish((event.lat, event.lon), "stopped",
                                      closing=["=== Build stopped. ==="])
        except Exception:
            pass

    def new_tile_attempt(self, tile):
        """Start the next attempt of ``tile`` (#1326): called wherever a
        tile is admitted to a run.  Returns the new attempt number."""
        key = (int(tile[0]), int(tile[1]))
        with self._lock:
            attempt = self._tile_attempts.get(key, 0) + 1
            self._tile_attempts[key] = attempt
        return attempt

    def tile_attempt(self, tile):
        """The current attempt number of ``tile``; 0 before its first."""
        with self._lock:
            return self._tile_attempts.get((int(tile[0]), int(tile[1])), 0)

    # ------------------------------------------------------------------
    # Command: scan (streamed; moved from the Qt view 2026-07-15)
    # ------------------------------------------------------------------
    def scan(self, working_dir: str, custom_scenery_dir: Optional[str]):
        """Scan built tiles + installed scenery + the World pack's tiles
        (``world_state``, #2024), streaming ScanBatch / ScanProgress at
        ~10 Hz.  A newer scan supersedes an in-flight one: the superseded
        worker stops emitting (its generation is stale)."""
        self._scan_generation += 1
        generation = self._scan_generation

        def work():
            import O4_Scenery_Links as LINKS
            import O4_Tile_Info as TINFO

            built_total = 0
            installed_total = 0
            pending_built = {}
            pending_installed = []
            pending_world = []
            scanned = {}
            world = {}
            last_flush = 0.0

            def live():
                return generation == self._scan_generation

            def flush(phase, done, total, force=False):
                nonlocal pending_built, pending_installed, pending_world
                nonlocal last_flush
                now = time.monotonic()
                if not force and now - last_flush < SCAN_FLUSH_SECONDS:
                    return
                last_flush = now
                if pending_built or pending_installed or pending_world:
                    self._emit(ScanBatch(built=pending_built,
                                         installed=tuple(pending_installed),
                                         world=tuple(pending_world)))
                    pending_built, pending_installed, pending_world = {}, [], []
                self._emit(ScanProgress(phase=phase, done=done, total=total))

            try:
                if os.path.isdir(working_dir):
                    phase = "Reading built tiles…"
                    flush(phase, 0, 0, force=True)
                    for done, total, key, info in TINFO.iter_scan_tiles(
                            working_dir):
                        if not live():
                            return
                        if key is not None:
                            built_total += 1
                            pending_built[key] = scanned[key] = info
                        flush(phase, done, total)
            except Exception as exc:
                print("Tile scan failed:", exc)
            try:
                if custom_scenery_dir:
                    phase = "Reading installed scenery…"
                    flush(phase, 0, 0, force=True)
                    for done, total, key, _target in (
                            LINKS.iter_installed_tiles(custom_scenery_dir)):
                        if not live():
                            return
                        if key is not None:
                            installed_total += 1
                            pending_installed.append(key)
                        flush(phase, done, total)
            except Exception as exc:
                print("Custom Scenery scan failed:", exc)
            try:
                if custom_scenery_dir:
                    from . import world_state as WSTATE
                    phase = "Reading the World pack…"
                    flush(phase, 0, 0, force=True)
                    for done, total, key, tile in WSTATE.iter_world(
                            custom_scenery_dir):
                        if not live():
                            return
                        world[key] = tile
                        pending_world.append(tile.wire(key))
                        flush(phase, done, total)
            except Exception as exc:
                print("World pack scan failed:", exc)
            try:
                # The World pack's tiles built into the data folder's
                # Tiles/ (World and flight jobs, Convert's records) when
                # the working folder is another one (owner 2026-11-12T22:19Z).
                from .world_built import iter_world_built
                phase = "Reading World tiles' records…"
                for done, total, key, info in iter_world_built(
                        working_dir, world, scanned):
                    if not live():
                        return
                    if key is not None:
                        built_total += 1
                        pending_built[key] = scanned[key] = info
                    flush(phase, done, total)
            except Exception as exc:
                print("World tiles' records scan failed:", exc)
            if live():
                self._scanned = (working_dir, generation, scanned, world)
                flush("", 0, 0, force=True)
                self._emit(ScanDone(built_count=built_total,
                                    installed_count=installed_total,
                                    world_count=len(world)))

        threading.Thread(target=work, daemon=True).start()

    def scanned_tiles(self, working_dir: str):
        """The built tiles (``{(lat, lon): TileInfo}``) of the last
        completed :meth:`scan` of ``working_dir``, or None when none
        completed or a newer scan is running -- the Library's rows start
        from what the map already read instead of reading every tile
        folder again (#2006)."""
        last = self._scanned
        if (last is None or last[0] != working_dir
                or last[1] != self._scan_generation):
            return None
        return last[2]

    def scanned_world(self, working_dir: str):
        """The World states (``{(lat, lon): world_state.WorldTile}``) of
        the last completed :meth:`scan` of ``working_dir``, or None (the
        rule of :meth:`scanned_tiles`): the Library's World column (#2024)."""
        last = self._scanned
        if (last is None or last[0] != working_dir
                or last[1] != self._scan_generation):
            return None
        return last[3]

    # ------------------------------------------------------------------
    # Command: build (worker moved from the Qt view 2026-07-15)
    # ------------------------------------------------------------------
    def build(self, tiles, provider, zoomlevel, custom_build_dir,
              do_vector=True, do_imagery=True, do_overlays=False,
              slots=None, steps=None, boundary_policy=None,
              boundary_batch=None, missing_art=None, prefetch=None,
              overrides=None, deadline=None, klass=None, token_lent=None,
              run_meshes=None, objects_beside=None):
        """Build the given (lat, lon) tiles.  Returns immediately; progress
        arrives as events.  Only one run at a time.

        ``slots`` (default: the ``max_build_slots`` configuration value)
        chooses the run mode (docs/specs/parallel-tile-builds.md §3.1):
        1 keeps the historic in-process worker; more than 1 builds tiles
        concurrently in worker subprocesses, falling back loudly to the
        in-process worker if a worker child cannot be spawned.

        ``steps`` (additive, spec §3.8) selects exact step keys,
        overriding the three booleans — the parent orchestrator sends a
        worker child one step at a time through this parameter.

        ``missing_art`` (protocol 1.9, #433): ``"omit"`` builds a pack
        whose DSF declares art that is not installed WITHOUT it, ``"leave"``
        leaves such a pack as it is; ``None`` (the default) names the pack
        with a ``PackMissingArt`` event and leaves it, so the user is asked.

        ``prefetch`` (#1002, #2254): whether the vector step opens the
        tile's imagery job (``O4_Imagery_Prefetch``).  ``None`` lets an
        in-process run do so; a step-wise worker child does when its
        parent says so (``True``).  ``token_lent``: that parent's imagery
        token came with the command; ``False``, one may come later (the
        ``imagery_token`` command).

        ``overrides`` (protocol 1.17, #818): this batch's per-build
        switches, ``{"auto_patch": bool, "modify_custom_airports": bool}``
        (either key optional), landed on each tile after its cfg is read
        and never written back to it (``Tile.apply_build_overrides``).

        ``deadline`` (wall-clock seconds) and ``klass`` (``P0``..``P4``)
        rank this batch's tiles in the run's queue (World spec §8.4,
        ``build_order``); a batch with neither keeps first-in-first-out.

        ``run_meshes`` (#2290): a worker child's run's neighbour tiles
        that build a mesh (``parallel._run_meshes_locked``), landed for
        the object stage's guest re-seat.

        ``objects_beside`` (#1264): a worker child's mesh or masks step
        whose tile goes on to the imagery step in this child — the mesh
        step's object stage may run beside them
        (``O4_Object_Stage_Beside``).  An in-process run decides from its
        own plan.
        """
        if self._building:
            return False
        self._objects_beside = bool(objects_beside)
        if steps is None:
            do_overlays = with_auto_overlays(do_vector, do_imagery, do_overlays)
        priority = (_ORDER.rank(klass, deadline)
                    if klass is not None or deadline is not None else None)
        try:
            from auto_patch import object_stage as _EV2

            _EV2.set_missing_art_policy(missing_art)
        except Exception:                                # pragma: no cover
            pass
        # THE BOUNDARY ANSWER (spec §C.3), landed for this process before
        # any tile prelude runs.  A worker CHILD receives it in its own
        # build command (parallel.py carries it beside provider/zoomlevel),
        # so this is correct in the parent and in every child.  ``None``
        # means "resolve from cfg", which for an unattended run is SKIP
        # loudly (owner RULINGS 18c Q5, reaffirmed 18i (3)).
        try:
            import O4_Vector_Map as _VMAP

            _VMAP.set_boundary_policy(boundary_policy)
            # THE PRESS'S OWN TILE SET (issue #51): a worker child builds
            # one tile per command, so the parent sends the whole batch as
            # ``boundary_batch``; a direct press IS its ``tiles``.
            _VMAP.note_boundary_batch(
                boundary_batch if boundary_batch is not None else tiles)
        except Exception:                                # pragma: no cover
            pass
        if run_meshes is not None and len(tiles or ()) == 1:
            _note_run_meshes(tiles[0], run_meshes)
        self._next_token_lent = token_lent is not False
        self._building = True
        try:
            return self._start_run(
                tiles, provider, zoomlevel, custom_build_dir, do_vector,
                do_imagery, do_overlays, slots, steps, boundary_policy,
                missing_art, prefetch, overrides, priority)
        except BaseException:
            # A run that never started must not stay "building": every
            # later press would join a queue no worker reads and sit
            # "queued" forever (1.0.553, an import failing mid-start).
            self._building = False
            self._parallel = None
            raise

    def _start_run(self, tiles, provider, zoomlevel, custom_build_dir,
                   do_vector, do_imagery, do_overlays, slots, steps,
                   boundary_policy, missing_art, prefetch, overrides,
                   priority):
        """Start the run :meth:`build` admitted (``_building`` is set)."""
        _note_storage_session(tiles)
        self._tile_overrides = {}
        self._tile_priority = {}
        self._note_overrides(tiles, overrides)
        self._note_priority(tiles, priority)
        self._note_build_dirs(tiles, custom_build_dir)
        if steps is None:               # a run, not a step of one
            self._settle_rebuilds(tiles)
        self._stepwise_run = steps is not None
        self._prefetch_imagery = (bool(prefetch) if prefetch is not None
                                  else not self._stepwise_run)
        self._imagery_token_lent = self._next_token_lent
        if not self._stepwise_run:
            from auto_patch import gateway_stage as _GW
            _GW.begin_run()
            _offer_gateway_early(tiles)
        self._cancel_all = False
        self._cancelled_tiles = set()
        self._active_tile = None
        UI.red_flag = False
        plan = plan_steps(do_vector, do_imagery, do_overlays, steps=steps)
        if slots is None:
            slots = _configured_build_slots()
        slots = max(1, int(slots))
        # The orchestrator runs whenever more than one slot is configured
        # — even for a single-tile batch, so tiles enqueued later run
        # CONCURRENTLY instead of joining a sequential in-process walk.
        # It gets the FULL slot count, not min(slots, batch): a run
        # started with two tiles on a four-slot machine must grow its
        # worker pool when more tiles are enqueued, not pin them behind
        # the original pair.  Step-wise commands (``steps`` set — the
        # per-step protocol a worker CHILD receives) always stay
        # in-process: a child must never orchestrate grandchildren.
        if slots > 1 and steps is None:
            from . import parallel
            run = parallel.ParallelBuildRun(
                self, list(tiles), provider, zoomlevel, custom_build_dir,
                (do_vector, do_imagery, do_overlays),
                slots, boundary_policy=boundary_policy,
                missing_art=missing_art, overrides=overrides,
                priority=priority)
            # Registered BEFORE start so a cancel arriving during the
            # worker handshake window already routes to the run; start
            # runs off-thread because the handshake blocks for seconds.
            self._parallel = run
            self._eta = None

            def _start_parallel_or_fall_back():
                if run.start():
                    return
                self._parallel = None
                print("Parallel build workers could not be started; "
                      "building tiles one at a time in this process "
                      "instead.")
                self._prepare_in_process_eta(tiles, plan, provider,
                                             zoomlevel, custom_build_dir)
                self._seed_work_queue(tiles, provider, zoomlevel,
                                      custom_build_dir, plan)
                self._build_worker()

            threading.Thread(target=_start_parallel_or_fall_back,
                             daemon=True).start()
            return True
        self._prepare_in_process_eta(tiles, plan, provider, zoomlevel,
                                     custom_build_dir)
        self._seed_work_queue(tiles, provider, zoomlevel, custom_build_dir,
                              plan)

        def _make_room_then_build():
            # Room before the first tile (owner 2026-11-18T13:32Z,
            # ``storage_room``); a worker child's step makes none.
            if steps is None:
                from . import storage_room
                storage_room.before_run(tiles, provider, zoomlevel,
                                        custom_build_dir,
                                        (do_vector, do_imagery, do_overlays))
            self._build_worker()

        threading.Thread(target=_make_room_then_build, daemon=True).start()
        return True

    def _run_step(self, function, key, tile, plan):
        """Run one step and, however it ends, mark this process idle.

        Every step function opens with ``if UI.is_working: return 0`` and
        sets the flag; only its own normal exits clear it.  A step that
        RAISES (an elevation refusal out of the vector step, #1175) left
        the flag set, and every later step in this process — a parallel
        worker child is reused for the next tile — returned 0 at once,
        printing nothing: the tile "failed" with no cause.  The session
        runs one step at a time, so when this returns no step is
        working."""
        try:
            # ONE machine slot for this process's step (#1225): a tile
            # waits here, light, while the session's budget is in use;
            # the vector step lends it back while its airports build.
            with SLOTS.step(give_up=lambda: UI.red_flag,
                            gb=_step_reservation_gigabytes(key, tile),
                            what="tile %s %s step" % (
                                FNAMES.short_latlon(tile.lat, tile.lon), key)):
                # ... and gives it back while the step only waits (#2254).
                parking = step_parking.ChildParking(self._emit, tile.lat,
                                                    tile.lon)
                with STEP_WAIT.step_scope(parking.park, parking.resume):
                    return self._run_step_body(function, key, tile, plan)
        finally:
            UI.is_working = False

    def _run_step_body(self, function, key, tile, plan):
        """One step, with the tile's imagery job (#1002, #2254): the vector
        step opens it when this run builds imagery, it downloads through
        the following steps, and the imagery step adopts it.  A failed or
        stopped step ends it."""
        _recall_from_tier(tile)
        if key == "vector":
            import functools

            from auto_patch import gateway_wait as GATEWAY_WAIT
            tile.gateway_before_patches = functools.partial(
                GATEWAY_WAIT.before_patches, tile.lat, tile.lon)
        import O4_Imagery_Prefetch as PREFETCH
        # an object stage this step may not run beside ends first (#1264)
        OBJECT_STAGE_BESIDE.before_step(tile, key)
        if key == "imagery":
            PREFETCH.adopt_job(tile)
        elif key == "vector":
            self._apply_pack_packages(tile)
            self._open_imagery_job(tile, plan)
        try:
            result = function(tile)
        except BaseException:
            PREFETCH.end_job(tile)
            OBJECT_STAGE_BESIDE.join()
            raise
        if not result or UI.red_flag:      # the tile goes no further here
            OBJECT_STAGE_BESIDE.join()
        if key == "imagery":
            PREFETCH.end_job(tile, used=(
                getattr(tile, "imagery_textures_asked", None)
                if result else None))
        elif not result or UI.red_flag:
            PREFETCH.end_job(tile)
        elif key == "vector":
            PREFETCH.vector_ended(tile)
        return result

    def _open_imagery_job(self, tile, plan):
        """Hand the vector step ``tile.airport_imagery_fetch`` (#1359, owner
        RULINGS 2026-10-26y).  Where this run fetches imagery ahead it is
        the job's :meth:`~O4_Imagery_Prefetch.Prefetch.fetch_airports`,
        which rides the job's imagery token; where it does not (a worker
        child in a build without imagery, or a run that builds none) the
        fetch downloads nothing and reads the airport photos already
        cached."""
        import functools

        import O4_Imagery_Prefetch as PREFETCH
        if not self._prefetch_imagery or (not self._stepwise_run and not any(
                step == "imagery" for step, _, _ in plan)):
            tile.airport_imagery_fetch = functools.partial(
                PREFETCH.fetch_airport_imagery, tile, download=False)
            return

        def job_done(downloaded, failed):
            self._imagery_job_done(tile.lat, tile.lon, downloaded, failed)

        job = PREFETCH.open_job(tile, on_done=job_done,
                                token=self._imagery_token_lent)
        tile.airport_imagery_fetch = job.fetch_airports

    def imagery_token(self, lat, lon):
        """A parent run lends this worker's imagery job a token that freed
        up after its vector step began (#2254).  A job that can no longer
        use it hands it straight back."""
        import O4_Imagery_Prefetch as PREFETCH
        if not PREFETCH.grant_token(lat, lon):
            self._imagery_job_done(lat, lon, 0, 0)
        return True

    def _imagery_job_done(self, lat, lon, downloaded, failed):
        """Hand a job's imagery token back to the parent run that lent it
        (a run in this process has none to return)."""
        if os.environ.get(SLOTS.ENV_BUILD_WORKER):
            self._emit(ImageryJobDone(lat=int(lat), lon=int(lon),
                                      downloaded=int(downloaded or 0),
                                      failed=int(failed or 0)))

    def _apply_pack_packages(self, tile):
        """RULINGS 2026-11-11m (4): before the vector step reads the
        tile's patches, the packages its installed airport packs ship are
        applied, each with its notice (``tile_bundle.pack_shipped``).
        Never raises: the tile builds as usual."""
        try:
            from tile_bundle import pack_shipped
            for row in pack_shipped.apply_for_tile(tile):
                self._emit(PackPackage(**row))
        except Exception as error:
            UI.vprint(1, "  [pack package] not read (%s)" % error)

    def _seed_work_queue(self, tiles, provider, zoomlevel,
                         custom_build_dir, plan):
        with self._work_queue_lock:
            self._work_queue.clear()
            self._run_items = {}
            _clear_boundary_skips()
            for tile in tiles:
                self.new_tile_attempt(tile)
                self._queue_item_locked(
                    (tuple(tile), provider, zoomlevel, custom_build_dir,
                     plan))

    def _note_overrides(self, tiles, overrides):
        """Remember a batch's per-build switches for each of its tiles."""
        if overrides:
            for tile in tiles:
                self._tile_overrides[tuple(tile)] = dict(overrides)

    def _note_priority(self, tiles, priority):
        """Remember a batch's queue rank for each of its tiles (World spec
        §8.4); ``None`` forgets it."""
        ranks = self.__dict__.setdefault("_tile_priority", {})
        for tile in tiles:
            if priority is None:
                ranks.pop(tuple(tile), None)
            else:
                ranks[tuple(tile)] = tuple(priority)

    def _queue_item_locked(self, item):
        """Queue one in-process work item by its tile's rank (caller holds
        ``_work_queue_lock``)."""
        ranks = self.__dict__.setdefault("_tile_priority", {})

        def rank(other):
            return ranks.get(other[0], _DEFAULT_RANK)
        _ORDER.place(self._work_queue, item, rank(item), rank)

    def _note_build_dirs(self, tiles, custom_build_dir):
        """Remember each tile's build folder (:meth:`tile_build_dir`)."""
        for tile in tiles:
            lat, lon = int(tile[0]), int(tile[1])
            self._tile_build_dirs[(lat, lon)] = FNAMES.build_dir(
                lat, lon, custom_build_dir or "")

    def tile_build_dir(self, lat, lon):
        """The folder this session builds tile ``(lat, lon)`` into (the
        default one for a tile it never built)."""
        key = (int(lat), int(lon))
        return self._tile_build_dirs.get(key) or FNAMES.build_dir(*key, "")

    def enqueue_build(self, tiles, provider, zoomlevel, custom_build_dir,
                      do_vector=True, do_imagery=True, do_overlays=False,
                      slots=None, boundary_policy=None, missing_art=None,
                      overrides=None, deadline=None, klass=None):
        """Build the given tiles, joining a run already in progress.

        The single build entry point for interactive views: with no run
        active this is exactly :meth:`build`; with one active the batch
        is appended to it (both run modes) and starts as soon as
        capacity frees.  Each batch keeps its own imagery source, zoom
        level, output folder, step selection and per-build switches
        (``overrides``) and queue rank (``deadline``, ``klass``; see
        :meth:`build`).  Returns True when the
        batch was started or queued, False when nothing was accepted
        (empty batch, no steps selected, or every tile already part of
        the active run).
        """
        tiles = [tuple(tile) for tile in tiles]
        _note_storage_session(tiles)
        do_overlays = with_auto_overlays(do_vector, do_imagery, do_overlays)
        priority = (_ORDER.rank(klass, deadline)
                    if klass is not None or deadline is not None else None)
        with self._command_lock:
            if self._building:
                parallel_run = self._parallel
                if parallel_run is not None:
                    if parallel_run.enqueue(
                            tiles, provider, zoomlevel, custom_build_dir,
                            (do_vector, do_imagery, do_overlays),
                            boundary_policy=boundary_policy,
                            missing_art=missing_art, overrides=overrides,
                            priority=priority):
                        self._note_overrides(tiles, overrides)
                        _offer_gateway_early(tiles)
                        return True
                    if not (parallel_run._finished
                            or parallel_run._cancel_all):
                        # A live run refused the whole batch: every tile
                        # is already part of it.
                        return False
                else:
                    appended = self._enqueue_in_process(
                        tiles, provider, zoomlevel, custom_build_dir,
                        do_vector, do_imagery, do_overlays, overrides,
                        priority)
                    if appended:
                        _offer_gateway_early(tiles)
                        return True
                    if appended == 0:
                        # A live run refused the whole batch: every tile
                        # is already queued or actively building.
                        return False
                # The run is finishing this very moment: wait briefly
                # for it to settle, then start a fresh run.  RunDone is
                # emitted before worker reaping, so this is milliseconds.
                deadline = time.time() + 2.0
                while self._building and time.time() < deadline:
                    time.sleep(0.02)
                if self._building:
                    return False
            return self.build(
                tiles, provider, zoomlevel, custom_build_dir,
                do_vector=do_vector, do_imagery=do_imagery,
                do_overlays=do_overlays, slots=slots,
                boundary_policy=boundary_policy, missing_art=missing_art,
                overrides=overrides, deadline=deadline, klass=klass)

    def _enqueue_in_process(self, tiles, provider, zoomlevel,
                            custom_build_dir, do_vector, do_imagery,
                            do_overlays, overrides=None, priority=None):
        """Append a batch to the live in-process run.

        Returns the number of tiles appended; 0 when every tile is
        already queued or actively building; None when the run is no
        longer accepting work at all (finishing, cancelled, or no steps
        selected).
        """
        plan = plan_steps(do_vector, do_imagery, do_overlays)
        if not plan:
            return None
        with self._work_queue_lock:
            if not self._building or UI.red_flag:
                return None
            already_queued = {item[0] for item in self._work_queue}
            fresh = [tile for tile in tiles
                     if tile not in already_queued
                     and tile != self._active_tile]
            self._note_overrides(fresh, overrides)
            self._note_priority(fresh, priority)
            self._note_build_dirs(fresh, custom_build_dir)
            for tile in fresh:
                # A tile stopped earlier in this run is wanted again: its
                # old cancel must not stop the new attempt (#1326).
                self._cancelled_tiles.discard(tile)
                self.new_tile_attempt(tile)
                self._queue_item_locked(
                    (tile, provider, zoomlevel, custom_build_dir, plan))
            if fresh:
                # THE RUN'S tile set (issue #51, #1641): this press joins
                # the tiles still queued or building, so a neighbour
                # queued by an earlier press is not "not built".
                try:
                    import O4_Vector_Map as _VMAP

                    _VMAP.note_boundary_batch(
                        self._live_run_cells_locked() | set(
                            (int(t[0]), int(t[1])) for t in tiles))
                except Exception:                        # pragma: no cover
                    pass
            self._eta_add_tiles(fresh, provider, zoomlevel,
                                custom_build_dir, plan)
            if fresh:
                # #1643: a tile this run built that skipped an airport
                # into one of these is built again (the active tile is
                # judged when it ends, ``_requeue_boundary_skips``).
                self._requeue_boundary_skips(
                    fresh, [t for t in self._run_items
                            if t != self._active_tile])
        return len(fresh)

    def _eta_add_tiles(self, tiles, provider, zoomlevel, custom_build_dir,
                       plan):
        """Price newly queued tiles into the in-process run's clock."""
        if not tiles or self._eta is None:
            return
        planned_keys = [key for (key, _b, _w) in plan]
        estimates = {
            tile: _predict_step_seconds(
                tile[0], tile[1],
                prediction_features(tile[0], tile[1], provider,
                                    zoomlevel, custom_build_dir),
                planned_keys)
            for tile in tiles
        }
        self._eta.add_tiles(tiles, estimates, planned_keys)

    def _requeue_boundary_skips(self, cells, candidates):
        """#1643, the in-process run: queue again each of *candidates*
        (tiles this run built) whose airport selection skipped an airport
        crossing into one of *cells*, now part of the run, so its next
        selection counts the cell as built.  Caller holds
        ``_work_queue_lock``."""
        import O4_Vector_Map as _VMAP

        # A stand-in pipeline (tests) records nothing: nothing to judge.
        skips = getattr(_VMAP, "BOUNDARY_SKIPPED_INTO", None)
        if not skips:
            return
        cells = {(int(c[0]), int(c[1])) for c in cells}
        queued = {item[0] for item in self._work_queue}
        for tile in candidates:
            into = skips.get(tile, frozenset()) & cells
            if not into or tile in queued or tile not in self._run_items:
                continue
            skips.pop(tile, None)
            self._requeue_built_locked(
                tile, "Tile %s: an airport crosses into %s, queued after "
                      "its airports were chosen; building it again to "
                      "patch it." % (FNAMES.short_latlon(*tile),
                                     ", ".join(FNAMES.short_latlon(*c)
                                               for c in sorted(into))))

    def _requeue_built_locked(self, tile, line):
        """Queue again *tile*, built or building in this in-process run,
        saying *line*; False when it is queued already or not part of the
        run.  Caller holds ``_work_queue_lock``."""
        if (tile in {item[0] for item in self._work_queue}
                or tile not in self._run_items):
            return False
        UI.vprint(0, line)
        item = self._run_items[tile]
        self._cancelled_tiles.discard(tile)
        self.new_tile_attempt(tile)
        self._work_queue.append(item)
        self._eta_add_tiles([tile], *item[1:])
        return True

    def _gateway_repatch(self, tiles):
        """#2169 (3): after a Gateway install, each of the live run's
        *tiles* whose patch of the installed airport was built against
        Global Airports (``gateway_stage.stale_patches``) runs its vector
        step again in this run."""
        from auto_patch import gateway_stage as _GW
        for tile in tiles:
            icaos = _GW.stale_patches(*tile)
            if not icaos:
                continue
            run = self._parallel
            if run is not None:
                run.repatch(tile, icaos, _gateway_line(tile, icaos))
                continue
            with self._work_queue_lock:
                if self._building:
                    self._requeue_built_locked(tile, _gateway_line(tile, icaos))

    def _queued_meshes_locked(self):
        """The in-process run's queued tiles still owed a mesh step
        (#2290, ``guest_stage.note_run_meshes``)."""
        return [item[0] for item in list(self._work_queue)
                if any(step[0] == "mesh" for step in item[4] or ())]

    def _live_run_cells_locked(self):
        """The in-process run's queued and building tiles (caller holds
        ``_work_queue_lock``)."""
        cells = {(int(item[0][0]), int(item[0][1]))
                 for item in self._work_queue}
        if self._active_tile is not None:
            cells.add((int(self._active_tile[0]), int(self._active_tile[1])))
        return cells

    def _live_run_cells(self):
        """Every tile the live run holds, whichever press queued it
        (#1641): the boundary preflight counts them as built, exactly as
        the build-time check does.  Empty when no run is live."""
        parallel_run = getattr(self, "_parallel", None)
        if parallel_run is not None:
            return set(parallel_run.run_cells())
        lock = getattr(self, "_work_queue_lock", None)
        if lock is None:                 # a session that never built
            return set()
        with lock:
            if not self._building:
                return set()
            return self._live_run_cells_locked()

    def building_tiles(self):
        """The names (``+53-064``) of the tiles the live run has queued or
        is building, not those it finished: the follow job holds only
        these (World spec §8.7; their textures may be written by the
        build).  Empty when no run is live."""
        if not self._building:
            return set()
        parallel_run = getattr(self, "_parallel", None)
        if parallel_run is not None:
            cells = parallel_run.live_tiles()
        else:
            cells = self._live_run_cells()
        return {FNAMES.short_latlon(*cell) for cell in cells}

    def _prepare_in_process_eta(self, tiles, plan, provider, zoomlevel,
                                custom_build_dir):
        planned_keys = [k for (k, _b, _w) in plan]
        estimates = {
            t: _predict_step_seconds(
                t[0], t[1],
                prediction_features(
                    t[0], t[1], provider, zoomlevel, custom_build_dir),
                planned_keys)
            for t in tiles
        }
        self._eta = _EtaTracker(tiles, plan, estimates)
        self._eta_last_emit = 0.0
        self._start_eta_heartbeat()

    def _start_eta_heartbeat(self):
        """Emit RunEta at ``ETA_EMIT_SECONDS`` for as long as a run is live.

        The other _emit_eta call sites are all event-driven (bar
        percent, auto-patch rows) — which goes silent exactly when a
        step is network-bound with nothing to report, the case where
        the download/task meter floors are doing the estimating.  The
        heartbeat keeps the clock honest through those silences (and
        keeps a parallel parent's harvested child estimate fresh).
        """
        if getattr(self, "_eta_heartbeat_alive", False):
            return
        self._eta_heartbeat_alive = True

        def beat():
            while True:
                time.sleep(ETA_EMIT_SECONDS)
                if self._eta is None:
                    break
                try:
                    self._tick_step_clock()
                    self._emit_eta()
                    self._poll_slow_step()
                except Exception:
                    pass
            self._eta_heartbeat_alive = False

        threading.Thread(
            target=beat, name="o4-eta-heartbeat", daemon=True).start()

    def cancel(self):
        self._cancel_all = True
        # Raised in THIS process even for parallel runs (whose steps
        # abort via the per-child cancel command below): background
        # helpers here — the OSM-extract downloader — watch this flag
        # to go network-quiet with the build.
        UI.red_flag = True
        parallel_run = self._parallel
        if parallel_run is not None:
            parallel_run.cancel_all()

    def shutdown(self):
        """Front-end exit: stop everything promptly, without blocking.

        :meth:`cancel` is the in-run graceful stop (a parallel run's
        children finish their current step before retiring); ``shutdown``
        is the application going away — worker subprocesses are also
        retired and terminated NOW, so none outlives the front end (each
        child turns the end-of-file/terminate into its own red-flagged,
        bounded wind-down).
        """
        self.cancel()
        parallel_run = self._parallel
        if parallel_run is not None:
            parallel_run.shutdown_workers()

    def set_parallel_siblings(self, count):
        """Parallel-run parent notice: how many worker siblings still
        hold work.  Auto slot resolutions (download workers above all)
        read this from the environment, so a child outliving its
        siblings stops sharing the machine with ghosts — the download
        engine re-reads it mid-step and raises its worker count.
        """
        from O4_Parallel_Utils import PARALLEL_SIBLINGS_ENVIRONMENT_KEY

        os.environ[PARALLEL_SIBLINGS_ENVIRONMENT_KEY] = str(
            max(1, int(count)))
        return True

    def cancel_tile(self, lat, lon):
        """Cancel one tile of the current run (spec §3.4).

        A queued tile never starts; an active tile stops after its current
        step while every other tile continues.  Returns True when the tile
        was part of the run and the cancellation was accepted.
        """
        tile = (int(lat), int(lon))
        parallel_run = self._parallel
        if parallel_run is not None:
            return parallel_run.cancel_tile(tile)
        if not self._building:
            return False
        with self._work_queue_lock:
            queued = [item for item in self._work_queue if item[0] == tile]
            for item in queued:
                self._work_queue.remove(item)
            attempt = self.tile_attempt(tile)
            if not queued:
                self._cancelled_tiles.add(tile)
                if self._active_tile == tile:
                    UI.red_flag = True
        if queued:
            # A queued tile never starts: it leaves the queue now and is
            # reported stopped now, so a re-queue need not wait for the
            # worker to reach it (#1326).
            self._emit(stopped_tile_state(tile[0], tile[1], queued[0][3],
                                          attempt))
        return True

    def _run_step_fed(self, step_fn, key, tile, plan):
        """:meth:`_run_step`, a step failing for want of a cache file an
        earlier step wrote rebuilding it instead (``step_inputs``, owner
        2026-11-18T13:05Z); the failure it recorded is dropped then."""
        mark = len(self._tile_failures)

        def discard():
            del self._tile_failures[mark:]
        return STEP_INPUTS.run_fed(
            lambda k: self._run_step(step_fn[k], k, tile, plan), tile, key,
            lambda: _recall_from_tier(tile), discard)

    def _hold_tile(self, tile):
        """Hold ``tile`` on the machine ledger while this process builds it
        (``None``: hold nothing); the previous tile's hold is released.
        Every storage cleanup leaves a held tile alone (owner
        2026-11-18T13:06Z: "not mid-build")."""
        old, self._tile_hold = self._tile_hold, None
        if old is not None:
            old.release()
        if tile is not None:
            import O4_Machine_Memory as MEMORY
            self._tile_hold = MEMORY.hold_tile(*tile)

    def _run_finished(self):
        """Bookkeeping shared by both run modes when a run ends."""
        self._building = False
        self._hold_tile(None)
        self._current_step = None
        self._active_tile = None
        self._eta = None
        self._parallel = None

    def _logged_tile(self):
        """The in-process tile whose build log is open, else ``None``."""
        tile = self._active_tile
        return tile if self.tile_logs.is_open(tile) else None

    def _build_worker(self):
        """The in-process run loop, its tile's lines tagged (#1226): the
        console prefix and the tile's own build log
        (``O4_Tile_Build_Log.TileStreamTag``).  A per-step worker child
        tags nothing — the parent orchestrator tags its lines."""
        undo = None
        if not self._stepwise_run:
            undo = TILELOG.TileStreamTag.install(self.tile_logs,
                                                 self._logged_tile)
        try:
            self._build_worker_loop()
        finally:
            if undo is not None:
                undo()

    def _build_worker_loop(self):
        """The in-process run loop: consume the work queue tile by tile.

        Each work item carries its own build arguments and step plan
        (batches may be enqueued into the live run with different
        settings).  The queue-empty check and the end-of-run bookkeeping
        share one lock with :meth:`_enqueue_in_process`, so a batch can
        never be appended into a run that just decided to finish.
        """
        # Heavy pipeline imports stay off the caller's startup path.
        import O4_Config_Utils as CFG
        import O4_Vector_Map as VMAP
        import O4_Mesh_Utils as MESH
        import O4_Mask_Utils as MASK
        import O4_Tile_Utils as TILE
        import O4_Overlay_Utils as OVL

        step_fn = {
            "vector": VMAP.build_poly_file,
            "mesh": MESH.build_mesh,
            "masks": MASK.build_masks,
            "imagery": lambda t: self._imagery_and_cores(t, TILE.build_tile),
            "overlays": lambda t: OVL.auto_overlay(
                t.lat, t.lon, getattr(CFG, "custom_scenery_dir", "") or ""),
        }
        last_ok = {}  # #1624: each tile's last outcome
        run_completed = False
        while not UI.red_flag:
            with self._work_queue_lock:
                if not self._work_queue:
                    self._run_finished()
                    run_completed = True
                    break
                item = self._work_queue.popleft()
                self._run_items[item[0]] = item
            (tile_key, provider, zoomlevel, custom_build_dir, plan) = item
            (lat, lon) = tile_key
            if (lat, lon) in self._cancelled_tiles:
                # Cancelled while queued: never started, reported stopped.
                self._emit(stopped_tile_state(lat, lon, custom_build_dir))
                continue
            self._active_tile = (lat, lon)
            if not self._stepwise_run:      # a child's parent sends it
                _note_run_meshes((lat, lon), self._queued_meshes_locked())
            self._hold_tile((lat, lon))
            if not self._stepwise_run:
                self.tile_logs.begin((lat, lon), FNAMES.build_dir(
                    lat, lon, custom_build_dir))
            step_seconds = {}
            autopatch_airports = 0
            airport_seconds = {}
            self._tile_failures = []           # per-tile (H1, #562)
            try:
                tile = CFG.Tile(lat, lon, custom_build_dir)
                tile.read_from_config()
                # RULINGS 2026-11-18l (#2172): a custom patch new to the
                # tile turns "Fit custom airport buildings" off; the
                # per-build switch below (the user's confirmed "on") wins
                import O4_Custom_Patches as CUSTOM_PATCHES

                try:
                    CUSTOM_PATCHES.stand_down_new(tile)
                except OSError as error:      # the record: never the build
                    UI.vprint(1, "Custom patch record not written:", error)
                overrides = self._tile_overrides.get((lat, lon))
                if overrides:
                    tile.apply_build_overrides(overrides)
                # The build command's imagery selection is explicit user
                # intent and must win over whatever default_website the
                # tile config recorded last time: stale configs (empty or
                # different provider) otherwise build silently with the
                # wrong — or no — imagery source.
                if provider:
                    if (tile.default_website
                            and tile.default_website != provider):
                        UI.vprint(
                            1,
                            "Tile config for",
                            FNAMES.short_latlon(lat, lon),
                            "recorded imagery source",
                            tile.default_website,
                            "— building with the selected",
                            provider,
                            "instead.")
                    tile.default_website = provider
                if zoomlevel:
                    tile.default_zl = zoomlevel
                UI.reset_total_elapsed()
                if any(k != "overlays" for k, _, _ in plan):
                    tile.make_dirs()
                failed_step_keys = []
                # #1264: the mesh step's object stage runs beside the
                # masks and imagery steps where this build goes on to the
                # imagery step (a worker child: when its parent says so).
                OBJECT_STAGE_BESIDE.want(tile, self._objects_beside
                                         if self._stepwise_run else any(
                                             k == "imagery"
                                             for k, _, _ in plan))
                # Percent windows proportional to this tile's predicted
                # step seconds (static weights are only the fallback).
                tile_plan = plan
                if self._eta is not None:
                    estimates = self._eta.estimates.get((lat, lon))
                    if estimates:
                        tile_plan = reweight_plan_by_seconds(plan, estimates)
                for key, base, width in tile_plan:
                    if UI.red_flag:
                        break
                    self._start_step((lat, lon), key, base, width)
                    if key == "vector":
                        # A build of this tile that was KILLED after it
                        # rewrote scenery packs never put them back: do
                        # it before this one reads a pack (#598).
                        STOPPED.settle(tile.build_dir, lat, lon)
                        # #668: airports whose pack is a link to a drive
                        # that is not mounted, read from the patches
                        # BEFORE this step rewrites them.
                        UNPATCHED.record_unmounted_packs(
                            tile, UNMOUNTED.unmounted_packs(
                                FNAMES.patch_dir(lat, lon),
                                UNPATCHED.read_unmounted_packs(tile)))
                    if self._reuse_step(tile, (lat, lon), key, base, width):
                        continue
                    if key == "imagery":
                        self._imagery_weights = _imagery_weights_for(
                            lat, lon, provider, zoomlevel, custom_build_dir)
                    step_t0 = time.time()
                    result = self._run_step_fed(step_fn, key, tile, plan)
                    step_seconds[key] = time.time() - step_t0
                    if result == 1 and not UI.red_flag:
                        # The step ENDED with its outputs on disk: its
                        # record counts now, so a Stop later resumes
                        # after it (#838).  One that saw the Stop may
                        # have cut its work short: no record.
                        REUSE.record(tile, key)
                        FASTPATH.after_step_recorded(tile, key)
                    if self._autopatch_state is not None:
                        autopatch_airports = self._autopatch_state["total"]
                        airport_seconds = dict(
                            self._autopatch_state.get("seconds") or {})
                    self._finish_step((lat, lon), key)
                    if (result == 0 and UI.red_flag
                            and self._failed_not_cancelled((lat, lon))):
                        # The step raised the flag ITSELF to stop its own
                        # threads after a failure it named (the DSF
                        # thread's guard): a failed tile, not a stopped
                        # one — reading it as a cancel ended the whole
                        # run as "stopped" with no reason shown.
                        UI.red_flag = False
                    if result == 0 and UI.red_flag:
                        break
                    if result == 0:
                        failed_step_keys.append(key)
                        # STOP THE TILE AT THE FIRST FAILED STEP (H1).
                        # Running mesh/masks/imagery on top of a failed
                        # step 1 is how the 2026-08-30 incident SHIPPED:
                        # the vector step lost an airport's patch and the
                        # remaining steps happily meshed and packed the
                        # STALE patch already on disk.  A tile whose
                        # inputs this build did not produce is not built.
                        break
                # The tile's build ends in this process (or stops): its
                # object stage first (#1264).  A worker child's mesh or
                # masks step leaves it to the imagery step its parent
                # sends next.
                if UI.red_flag or not (self._stepwise_run
                                       and self._objects_beside):
                    OBJECT_STAGE_BESIDE.join()
                if UI.red_flag:
                    if self._eta:
                        self._eta.tile_terminal((lat, lon))
                    self._emit(stopped_tile_state(lat, lon,
                                                  custom_build_dir))
                    if (not self._cancel_all
                            and (lat, lon) in self._cancelled_tiles):
                        # Only THIS tile was cancelled (spec §3.4): clear
                        # the flag and continue with the remaining queue.
                        self._active_tile = None
                        UI.red_flag = False
                        continue
                    break
                # The per-tile total ("Tile +XX+YYY completed in …",
                # accumulated by each step's timings_and_bottom_line).
                # A per-step worker-child run leaves it to the parent
                # orchestrator, which sees the whole tile.
                if not self._stepwise_run:
                    UI.total_bottom_line(lat, lon)
                if failed_step_keys:
                    last_ok[(lat, lon)] = False
                    if self._eta:
                        self._eta.tile_terminal((lat, lon))
                    self._emit(TileState(lat=lat, lon=lon, state="error",
                                         label="failed"))
                    # H1 + #562: the causes the step named (which
                    # airport, which refusal) in the user's words; a step
                    # that named none gets the generic "report it" entry
                    # with its own name.
                    # An airport record explains a failed VECTOR step
                    # only: it is not why a later step gave up.
                    named = [r for r in self._tile_failures
                             if r["scope"] != "airport" or key == "vector"]
                    if not named:
                        self._tile_failures.extend(FAIL.record(
                            FAIL.UNMAPPED_STEP,
                            step=STEP_FAILURE_NOUNS.get(key, key))
                            for key in failed_step_keys)
                    self._emit(build_done(lat, lon, False,
                                          self._take_tile_failures(),
                                          self.app_driven))
                else:
                    last_ok[(lat, lon)] = True
                    with self._work_queue_lock:
                        self._requeue_boundary_skips(
                            self._live_run_cells_locked() - {(lat, lon)},
                            [(lat, lon)])
                        # #2169 (3): a Gateway install this run that came
                        # after this tile's patch was built
                        from auto_patch import gateway_stage as _GW
                        stale = _GW.stale_patches(lat, lon)
                        if stale:
                            self._requeue_built_locked(
                                (lat, lon), _gateway_line((lat, lon), stale))
                    # #564: the airports this tile's MESH was built
                    # without, from the record the vector step published —
                    # a sidecar, because under the parallel orchestrator
                    # this step's process is not the one that ran it.
                    self._take_tile_failures()
                    built = build_done(
                        lat, lon, True,
                        FAIL.from_unpatched(UNPATCHED.read(tile))
                        + FAIL.from_unmounted(
                            UNPATCHED.read_unmounted_packs(tile)),
                        self.app_driven,
                        notes=FAIL.from_substitutions(
                            UNPATCHED.read_substitutions(tile),
                            UNPATCHED.read_inset_sources(tile)),
                        degraded=FAIL.from_degraded(
                            UNPATCHED.read_degraded(tile)
                            + _mesh_order_rows(lat, lon, tile)))
                    if not self._stepwise_run:      # a child: its parent
                        built = self.with_paid_rebuilds(built)
                    self._emit(TileState(
                        lat=lat, lon=lon, state="done", percent=100.0,
                        label=(BUILT_WITH_WARNINGS
                               if built.warnings or any(
                                   n.get("problem", True)
                                   for n in built.notes) else "")))
                    if not self._stepwise_run:
                        # The LAST thing in the tile's log (a per-step
                        # child leaves it to the parent orchestrator).
                        for line in FAIL.closing_lines(built.warnings,
                                                       built.notes):
                            UI.lvprint(0, line)
                    self._emit(built)
                    if not self._stepwise_run:
                        _offer_gateway_airports(lat, lon)
                        _offer_pack_overlaps(lat, lon)
                    _record_tile_build(
                        lat, lon,
                        {"zoomlevel": zoomlevel, "provider": provider,
                         "airports": autopatch_airports,
                         "autopatch_seconds":
                             self._autopatch_elapsed_seconds(),
                         # Each airport's finish, seconds after the
                         # airports began (they build in parallel): what
                         # a package estimate prices one airport at
                         # (``tile_time_model.airport_seconds_of``).
                         "airport_seconds": airport_seconds,
                         # Cold/warm cache state, measured by build_dsf
                         # (zero when the imagery step did not run).
                         "textures_total": int(getattr(
                             tile, "textures_total_last_build", 0) or 0),
                         "textures_missing": int(getattr(
                             tile, "textures_missing_last_build", 0) or 0),
                         # The MEASURED download (#622): orthophotos
                         # fetched and the seconds from the first one to
                         # the queue draining — what a cold build's
                         # download share of the bar is priced from.
                         "textures_downloaded": int(getattr(
                             tile, "imagery_downloads", 0) or 0),
                         "download_seconds": round(float(getattr(
                             tile, "imagery_download_seconds", 0.0)
                             or 0.0), 2),
                         # Airport elevation inset fetches performed by
                         # step 1 (zero on a warm inset cache): their
                         # download wall time lands inside the vector
                         # step, so a non-zero count disqualifies the
                         # record as a build-time measurement.
                         "insets_fetched": int(getattr(
                             tile, "insets_fetched_last_build", 0) or 0),
                         # Approach-ring cell fetches performed by step 1
                         # (zero on a warm ring cache): the same
                         # download-pollution qualifier as insets_fetched
                         # (spec §5; tools/check_build_time.py).
                         "rings_fetched": int(getattr(
                             tile, "rings_fetched_last_build", 0) or 0)},
                        step_seconds)
            except Exception as step_error:
                import traceback
                # The traceback goes to the LOG FILE as well as the
                # console: a worker child's stderr reaches only the front
                # end's console pane, and a step that dies there leaves no
                # trace in Ortho4XP.log (2026-09-03, tile +40-004).
                _trace = traceback.format_exc()
                traceback.print_exc()
                UI.logprint("Step failed for tile lat=", lat, ", lon=",
                            lon, "with an exception:\n" + _trace)
                last_ok[(lat, lon)] = False
                if self._eta:
                    self._eta.tile_terminal((lat, lon))
                self._emit(TileState(lat=lat, lon=lon, state="error",
                                     label="failed"))
                # The exception's CLASS picks the user message (#562);
                # its own sentence — a refusal names the source, the URL
                # and the error (issue #121) — rides as the technical
                # detail, never as the headline.  Causes a step named
                # before it raised stay ahead of it.
                self._tile_failures.append(FAIL.record(
                    FAIL.code_for_exception(step_error),
                    "%s: %s" % (type(step_error).__name__, step_error),
                    **FAIL.params_for_exception(step_error)))
                self._emit(build_done(lat, lon, False,
                                      self._take_tile_failures(),
                                      self.app_driven))
        cancelled = bool(UI.red_flag)
        if not run_completed:
            with self._work_queue_lock:
                self._work_queue.clear()
                self._run_finished()
        done, errors = last_outcome_counts(last_ok)
        self._emit(RunDone(done_count=done, error_count=errors,
                           cancelled=cancelled))
        self._announce_rebuild_pending(cancelled)

    # ------------------------------------------------------------------
    # Whole-tile percent/label state machine (moved from the Qt view)
    # ------------------------------------------------------------------
    def _start_step(self, tile, key, base, width):
        self._current_step = (tile, key, base, width)
        self._autopatch_state = None
        self._autopatch_t0 = None
        self._bar_values = {1: 0, 2: 0, 3: 0}
        self._step_detail = ""
        self._step_percent = base * 100.0
        estimate = (self._eta.estimates.get(tile, {}).get(key)
                    if self._eta else None)
        self._step_clock = STEP_CLOCK.for_step(tile, key, estimate,
                                               time.time())
        if self._eta:
            self._eta.step_started(tile, key)
            self._eta.step_clock = self._step_clock
        self._emit(StepProgress(
            lat=tile[0], lon=tile[1], step_key=key,
            label=self._step_label(key), percent=base * 100.0))
        self._emit_eta(force=True)
        self._slow_step.begin(tile, key, STEP_FAILURE_NOUNS.get(key, key))

    def _imagery_and_cores(self, tile, build_tile):
        """The imagery step: the textures, then -- on an on-demand build --
        the airport cores at the tier the settings ask for (owner
        2026-11-13, RULINGS 13p: the tile is done only once its airports
        fly sharp with no X-Plane reload; ``imagery_after_build.
        land_in_build``).  The cores take the step window's last share,
        their predicted seconds (:func:`_core_share`); a Stop leaves the
        squares not yet started and the tile stopped."""
        result = build_tile(tile)
        if result != 1 or UI.red_flag:
            return result
        from . import imagery_after_build as AFTER
        current = self._current_step
        if current is None:
            return result
        (tile_key, _key, base, width) = current
        share = _core_share(
            _core_seconds_for(_core_airports(tile, None)),
            self._eta.estimates.get(tile_key, {}) if self._eta else {})

        def progress(done, total):
            fraction = done / total if total else 1.0
            percent = 100.0 * (base + width * (1 - share * (1 - fraction)))
            self._step_percent = max(self._step_percent, percent)
            self._emit(StepProgress(
                lat=tile_key[0], lon=tile_key[1], step_key="imagery",
                label=CORES_STEP_LABEL % (done, total),
                percent=self._step_percent))
        try:
            AFTER.land_in_build(tile.build_dir, tile.lat, tile.lon,
                                stopped=lambda: UI.red_flag,
                                progress=progress)
        except Exception as error:      # the follow job lands them later
            UI.vprint(1, "   Airport cores not landed:", repr(error)[:200])
        return result

    def _reuse_step(self, tile, tile_key, key, base, width):
        """Skip ``key`` when its output is current (#615), or when the
        height-edit fast path brought the vector step up to date (#1323,
        ``O4_Patch_Fast_Path``, which says so in the log): True then —
        said on the tile's row, and left out of the step-time history (a
        reused step's seconds are not what the step costs).  Otherwise the
        step's old record is dropped before it runs, and False."""
        if key not in REUSE.REUSABLE_STEPS:
            return False
        # the record and the outputs the decision reads may be on the tier
        _recall_from_tier(tile)
        (decision, detail) = FASTPATH.step_decision(tile, key)
        if decision == "run":
            UI.vprint(1, "   %s step: building (%s)."
                      % (STEP_FAILURE_NOUNS.get(key, key).capitalize(),
                         detail))
            return False
        if decision == "updated":
            label = FASTPATH.UPDATED_LABEL % (STEP_LABELS.get(key, key),)
        else:
            UI.vprint(0, "\n%s for tile %s: REUSED — its inputs are "
                         "unchanged since it last ran to its end."
                      % (STEP_FAILURE_NOUNS.get(key, key).capitalize(),
                         FNAMES.short_latlon(*tile_key)))
            label = REUSE.reused_label(STEP_LABELS.get(key, key))
            if key == "mesh":
                self._object_stage_over_reused_mesh(tile)
        self._step_percent = (base + width) * 100.0
        self._emit(StepProgress(
            lat=tile_key[0], lon=tile_key[1], step_key=key, label=label,
            percent=self._step_percent))
        self._finish_step(tile_key, key)
        return True

    @staticmethod
    def _object_stage_over_reused_mesh(tile):
        """The mesh step HANDS OFF its object stage (#1901,
        ``O4_Step_Code.HANDED_OFF``): its key leaves the stage out, so a
        reused mesh under a changed object stage code has the stage run
        over it here — its own per-airport reuse decides — and the mesh
        step's record re-cut with the pack DSFs it wrote (not after a
        Stop: the record keeps the old code, so the next build runs it
        again).  Never raises (``O4_Object_Stage.run`` and
        ``O4_Step_Reuse.record`` do not)."""
        OBJECT_STAGE_BESIDE.join()     # one stage at a time (#1264)
        why = REUSE.object_stage_stale(tile)
        if why is None:
            return
        import O4_Object_Stage as OBJECT_STAGE
        UI.vprint(1, "   Object stage over the reused mesh: running (%s)."
                  % why)
        OBJECT_STAGE.run(tile)
        if not UI.red_flag:          # a Stop puts the packs back (#598)
            REUSE.record(tile, "mesh")

    def _finish_step(self, tile, key):
        self._step_clock = None
        self._slow_step.end()
        if self._eta:
            self._eta.step_finished(tile, key)

    def _poll_slow_step(self):
        """The heartbeat's stuck-step check (#1351): the alert's ETA is
        the run clock's own estimate for the running step."""
        eta = self._eta
        self._slow_step.poll(
            eta._current_step_remaining if eta else (lambda: None))

    def slow_step_choice(self, lat, lon, choice):
        """The user's answer to a tile's slow-step alert (#1351, protocol
        1.26): ``"cancel"`` is the per-tile stop; ``"continue"`` and
        ``"coarser"`` go to the step's watch — in the worker child that
        runs the step, for a parallel run.  True when it was accepted."""
        tile = (int(lat), int(lon))
        if choice == "cancel":
            return self.cancel_tile(*tile)
        parallel_run = self._parallel
        if parallel_run is not None:
            return parallel_run.slow_step_choice(tile, str(choice))
        return self._slow_step.choose(tile, str(choice))

    def _autopatch_elapsed_seconds(self):
        t0 = getattr(self, "_autopatch_t0", None)
        return (time.time() - t0) if t0 else 0.0

    def _emit_eta(self, force=False):
        if self._eta is None:
            return
        now = time.monotonic()
        if not force and now - self._eta_last_emit < ETA_EMIT_SECONDS:
            return
        self._eta_last_emit = now
        finished = sum(
            1 for t in self._eta.tiles if self._eta.is_tile_finished(t))
        self._emit(RunEta(
            elapsed_seconds=time.time() - self._eta.t0,
            remaining_seconds=self._eta.remaining(),
            done_tiles=finished,
            total_tiles=len(self._eta.tiles)))
        # Per-tile clocks ride the same cadence gate (protocol 1.3).
        self._emit(TileClocks(rows=self._eta.tile_rows()))

    # -- legacy channel entry points (called via O4_UI_Utils from the
    #    build worker thread; see that module) -------------------------
    def legacy_progress(self, nbr, percentage):
        self._bar_values[nbr] = percentage
        if self._current_step is None:
            return
        if self._autopatch_running():
            # Auto-patch owns the display until its last airport finishes;
            # stray legacy-bar updates must not flicker the label back.
            self._emit_eta()
            return
        tile, key, base, width = self._current_step
        inside = (None if key in STEP_CLOCK.CLOCK_STEPS
                  else step_progress(key, self._bar_values,
                                     getattr(self, "_imagery_weights", None)))
        if inside is None:
            self._emit_eta()
            return
        percent = min(100.0, (base + width * min(inside, 100) / 100.0) * 100)
        if self._eta:
            self._eta.percent_sample(nbr, min(float(percentage), 100.0))
        self._step_percent = percent
        self._emit(StepProgress(
            lat=tile[0], lon=tile[1], step_key=key,
            label=self._step_label(key), percent=percent))
        self._emit_eta()

    def _tick_step_clock(self):
        """The heartbeat's move of a step with no percentage of its own
        (``step_clock.CLOCK_STEPS``): its window advances with the
        clock's fraction, so the bar never sits still while work runs
        (#2045).  Auto-patch keeps its own label."""
        current = self._current_step
        clock = getattr(self, "_step_clock", None)
        if current is None or clock is None:
            return
        tile, key, base, width = current
        if key != clock.key or key not in STEP_CLOCK.CLOCK_STEPS:
            return
        if self._autopatch_running():
            self._render_autopatch()
            return
        percent = min(100.0, (base + width * clock.fraction(time.time()))
                      * 100.0)
        if percent < getattr(self, "_step_percent", 0.0) + 0.05:
            return
        self._step_percent = percent
        self._emit(StepProgress(
            lat=tile[0], lon=tile[1], step_key=key,
            label=self._step_label(key), percent=percent))

    def _step_label(self, key):
        """The step's label, plus what it is doing right now when a phase
        named it (``UI.step_detail``) — e.g. ``vector data · airport insets
        +38-009 (neighbour of +38-010)``."""
        label = STEP_LABELS.get(key, key)
        detail = getattr(self, "_step_detail", "")
        return "%s · %s" % (label, detail) if detail else label

    def step_detail(self, text):
        """UI hook target (``O4_UI_Utils.step_detail``, spec §D.3): re-emit
        the running step's progress under a label naming ``text``; ``""``
        restores the plain step label.  Auto-patch owns the label while it
        runs, exactly as for the legacy bars."""
        self._step_detail = str(text or "")
        if self._current_step is None or self._autopatch_running():
            return
        tile, key, base, _width = self._current_step
        self._emit(StepProgress(
            lat=tile[0], lon=tile[1], step_key=key,
            label=self._step_label(key),
            percent=getattr(self, "_step_percent", base * 100.0)))

    def imagery_downloads_done(self, lat, lon, downloaded=0, failed=0):
        """The imagery step's download queue drained (UI hook target).

        Emitted so a parent orchestrator can release this tile's imagery
        fetch token while its local DDS conversion tail runs
        (docs/specs/apron-string-and-scheduling-spec.md §A.2).
        """
        self._emit(ImageryDownloadsDone(
            lat=int(lat), lon=int(lon),
            downloaded=int(downloaded or 0), failed=int(failed or 0)))

    def _autopatch_running(self):
        state = self._autopatch_state
        return (state is not None
                and len(state["finished"]) < state["total"])

    def autopatch_begin(self, airports):
        airports = list(airports)
        self._autopatch_state = {
            "total": max(len(airports), 1),
            "finished": set(),
            "frac": {},
            "current": "",
            "seconds": {},
        }
        self._autopatch_t0 = time.time()
        clock = getattr(self, "_step_clock", None)
        if clock is not None and clock.key == "vector":
            clock.airports_begin(STEP_CLOCK.predict_airports(airports),
                                 self._autopatch_t0)
        tile = self._current_step[0] if self._current_step else (0, 0)
        self._emit(AutoPatchBegin(airports=tuple(airports),
                                  lat=tile[0], lon=tile[1]))
        self._render_autopatch()

    def autopatch_event(self, airport, done, total, label, status="run",
                        eta_total_seconds=None):
        state = self._autopatch_state
        if state is None:
            return
        fraction = min(float(done) / float(total), 1.0) if total else 0.0
        if status in ("done", "fail"):
            if status == "done" and self._autopatch_t0:
                state.setdefault("seconds", {})[str(airport)] = round(
                    time.time() - self._autopatch_t0, 1)
            state["finished"].add(airport)
            state["frac"][airport] = 1.0
            if state["current"] == airport:
                state["current"] = ""
        else:
            state["frac"][airport] = fraction
            state["current"] = airport
        self._clock_airport(str(airport), fraction, status)
        tile = self._current_step[0] if self._current_step else (0, 0)
        self._emit(AutoPatchProgress(
            airport=str(airport), done=float(done), total=float(total),
            label=str(label), status=str(status),
            eta_total_seconds=eta_total_seconds,
            lat=tile[0], lon=tile[1]))
        self._render_autopatch()

    def airport_phases(self, airport, phases):
        """A finished airport build's stage clocks (``UI.airport_phases``,
        #2206) for the record :meth:`_clock_airport` writes for it."""
        from . import airport_time_model as ATM
        ATM.note_phases(airport, phases)

    def _clock_airport(self, airport, fraction, status):
        """Feed the vector step's clock one airport report; a solved
        airport's measured seconds go to the airport time model, so the
        next build of any tile with it predicts from them (#2045)."""
        clock = getattr(self, "_step_clock", None)
        if clock is None or clock.key != "vector":
            return
        ended = status in ("done", "fail")
        clock.airport(airport, 1.0 if ended else fraction, ended, time.time())
        seconds = clock.airport_seconds(airport) if status == "done" else None
        if seconds:
            from . import airport_time_model as ATM
            ATM.record(airport, seconds, ATM.size_km(airport))

    def autopatch_failed(self, airport, stage, error, code="", params=None):
        """One airport's build failed — emit the DIAGNOSIS and remember it.

        H1 (docs/POSTMORTEM-20260831.md Task C).  The tile step returns
        failure right after this, so the record is folded into the tile's
        ``BuildDone.failures`` — the airport named, in the user's words
        (#562) — instead of the generic "the vector data step failed".
        ``code`` is the record's own catalogue code when the worker could
        name the cause; the ``stage`` decides otherwise.
        """
        airport, stage = str(airport or "?"), str(stage or "?")
        code = FAIL.code_for_stage(stage, code)
        self._tile_failures.append(FAIL.record(
            code, "(%s) %s" % (stage, error or ""), airport=airport,
            **(params or {})))
        tile = self._current_step[0] if self._current_step else (0, 0)
        self._emit(AutoPatchFailed(
            airport=airport, stage=stage, error=str(error or ""),
            lat=tile[0], lon=tile[1], code=code))

    def tile_failure(self, code, detail="", exc=None, **params):
        """A step names why it is about to fail the tile (``UI.tile_failure``
        hook, #562).  With ``exc`` the exception's class picks the code and
        ``code`` is the fallback."""
        if exc is not None:
            code = FAIL.code_for_exception(exc, default=code)
            params = {**FAIL.params_for_exception(exc), **params}
            detail = ("%s %s: %s" % (detail, type(exc).__name__, exc)).strip()
        self._tile_failures.append(FAIL.record(code, detail, **params))

    def _failed_not_cancelled(self, tile):
        """True when the red flag is the step's own (a failure it named),
        not the user's Stop."""
        return (bool(self._tile_failures) and not self._cancel_all
                and tile not in self._cancelled_tiles)

    def pack_missing_art(self, **fields):
        """A pack X-Plane will not load (#433): the ``PackMissingArt``
        event (``UI.pack_missing_art`` hook).  Unknown fields are dropped
        so an engine-side addition never breaks the emit."""
        names = {f for f in PackMissingArt.__dataclass_fields__
                 if f not in ("seq", "ts")}
        self._emit(PackMissingArt(**{k: v for k, v in fields.items()
                                     if k in names}))

    def omit_missing_art(self, pack_root="", lat=0, lon=0):
        """THE OFFER, ACCEPTED (protocol 1.9, owner RULINGS 2026-10-06c):
        write the pack's tile DSF without the definitions that are not
        installed.  Replies ``{"status": "started"}`` at once — DSFTool
        runs on a worker thread, never on the transport's read loop — and
        completes with a ``PackMissingArt`` event whose ``state`` is
        ``"omitted"`` / ``"failed"`` / ``"none"``."""
        root, la, lo = str(pack_root or ""), int(lat), int(lon)

        def work():
            from auto_patch import object_stage as _EV2
            out = _EV2.omit_missing_art(root, la, lo)
            if out.get("state") == "none":
                # nothing missing any more: _EV2 announced nothing
                self.pack_missing_art(**out)

        threading.Thread(target=work, daemon=True,
                         name="o4-omit-missing-art").start()
        return {"status": "started"}

    def pack_old_forests(self, **fields):
        """A pack with old flat forests (#1360): the ``PackOldForests``
        event (``UI.pack_old_forests`` hook).  Unknown fields are dropped
        so an engine-side addition never breaks the emit."""
        self._emit_known(PackOldForests, fields)

    def pack_optimise_event(self, **fields):
        """A pack "Optimise pack" can lighten (#1707): the
        ``PackOptimise`` event (``UI.pack_optimise`` hook)."""
        self._emit_known(PackOptimise, fields)

    def pack_adjust_event(self, **fields):
        """A pack's adjustments (#1916): the ``PackAdjust`` event
        (``UI.pack_adjust`` hook)."""
        self._emit_known(PackAdjust, fields)

    def pack_adjust(self, pack_root="", action="", lat=None, lon=None,
                    items=None, shown=None, steps=None, objects=None):
        """THE USER'S ANSWER (capability ``pack_adjust``, #1916):
        ``action`` is ``"update"`` (the rows of ``items`` applied, the rows
        of ``shown`` left unticked remembered as never), ``"never"``,
        ``"undo"``, ``"ask"`` (the report: the rows that apply now), or
        (capability ``pack_adjust_edit``, the pack row's Adjust…)
        ``"adjust"`` (every row and Optimise step as the pack is now) and
        ``"change"`` (only the rows of ``shown`` and the ``steps`` whose
        tick differs are written; ``objects``: the terrain row's
        per-object ticks, path -> hidden, #2272).  Replies ``{"status": "started"}`` at
        once and completes with a ``PackAdjust`` event
        (``adjust_stage.adjust_choice``)."""
        from auto_patch import adjust_stage as _AS
        picked = None if items is None else [str(x) for x in items]
        seen = None if shown is None else [str(x) for x in shown]
        chosen = None if steps is None else [str(x) for x in steps]
        ticks = (None if not isinstance(objects, dict)
                 else {str(k): bool(v) for k, v in objects.items()})

        def answer(r, a, la, lo):
            # an answer the tile's mesh reads is a rebuild the tile owes
            # until a build runs its vector step on it (tile_rebuild_pending)
            from auto_patch import adjust_edit as _AE

            from . import tile_rebuild_pending as _TRP
            was = _AE.tile_state(r)
            out = _AS.adjust_choice(r, a, la, lo, items=picked, shown=seen,
                                    steps=chosen, objects=ticks) or {}
            if out.get("rebuild") and la is not None and lo is not None:
                _TRP.mark(la, lo, r, out.get("pack", ""), was,
                          _AE.tile_state(r))
            return out

        return self._pack_choice_worker("o4-pack-adjust", answer,
                                        pack_root, action, lat, lon)

    def with_paid_rebuilds(self, built):
        """A built tile's ``BuildDone`` with a note per pack answer the
        build caught the tile up with (``tile_rebuild_pending.resolve``:
        ``note``)."""
        import types

        from . import tile_rebuild_pending as _TRP
        lat, lon = int(built.lat), int(built.lon)
        paid = _TRP.resolve(types.SimpleNamespace(
            lat=lat, lon=lon, build_dir=self.tile_build_dir(lat, lon)))
        if not paid:
            return built
        return dataclasses.replace(
            built, notes=list(built.notes) + [_TRP.note(r) for r in paid])

    def _settle_rebuilds(self, tiles):
        """Before a run: what its tiles no longer owe is dropped
        (``tile_rebuild_pending.settle``)."""
        import types

        from . import tile_rebuild_pending as _TRP
        try:
            _TRP.settle([types.SimpleNamespace(
                lat=int(la), lon=int(lo), build_dir=self.tile_build_dir(la, lo))
                for la, lo in tiles])
        except Exception:
            pass

    def _announce_rebuild_pending(self, cancelled):
        """After a run that was not cancelled: the tiles a pack answer
        still owes a rebuild (``PackAdjust(state="pending")``, one item
        per tile and pack); both apps rebuild them."""
        if cancelled:
            return
        from . import tile_rebuild_pending as _TRP
        fields = _TRP.announcement()
        if fields:
            self._emit_known(PackAdjust, fields)

    def gateway_airports_event(self, **fields):
        """Gateway airports to offer, or an answer's outcome (#1989): the
        ``GatewayAirports`` event (``UI.gateway_airports`` hook)."""
        self._emit_known(GatewayAirports, fields)

    def gateway_airports(self, action="", lat=None, lon=None, items=None,
                         shown=None):
        """THE USER'S ANSWER (capability ``gateway_airports``, #1989):
        ``action`` is ``"install"`` (the ICAOs of ``items`` installed from
        the Gateway without their flatten flag, the ones of ``shown`` left
        out remembered as never), ``"never"``, ``"later"`` (Not now, #2212),
        ``"undo"`` or ``"ask"`` (the tile's report).  Replies
        ``{"status": "started"}`` at once — the download runs on a worker
        thread — and completes with a
        ``GatewayAirports`` event (``gateway_stage.gateway_choice``)."""
        from auto_patch import gateway_stage as _GW

        from .xplane_root import xplane_root_for
        picked = [str(x) for x in (items or ())]
        seen = None if shown is None else [str(x) for x in shown]
        act = str(action or "")
        la = None if lat is None else int(lat)
        lo = None if lon is None else int(lon)

        def work():
            try:
                root = xplane_root_for(la, lo) if la is not None else None
            except Exception:
                root = None
            done = _GW.gateway_choice(root, act, la, lo, items=picked,
                                      shown=seen)
            if (done or {}).get("state") == "installed":
                self._gateway_repatch(sorted(self._live_run_cells()))

        threading.Thread(target=work, daemon=True,
                         name="o4-gateway-airports").start()
        return {"status": "started"}

    def pack_overlaps_event(self, **fields):
        """Overlapping pack structures to offer, or an answer's outcome
        (#2145): the ``PackOverlaps`` event (``UI.pack_overlaps`` hook)."""
        self._emit_known(PackOverlaps, fields)

    def pack_overlaps(self, action="", lat=None, lon=None, items=None,
                      default=None):
        """THE USER'S ANSWER (capability ``pack_overlaps``, #2145):
        ``action`` is ``"choose"`` (``items``: ``{"key", "winner"}`` per
        pack pair; the losing pack's overlapping placements are hidden in
        its tile DSF), ``"undo"`` (forget the answers of ``items``' keys)
        or ``"ask"`` (the tile's report); ``default`` (capability
        ``pack_overlaps_default``, #2190) sets the condensed answer for
        all tiles (``"prefer_airports"`` / ``"keep_all"``; ``""`` clears
        it; omitted leaves it).  Replies ``{"status":
        "started"}`` at once and completes with a ``PackOverlaps`` event
        (``overlap_stage.overlap_choice``)."""
        from auto_patch import overlap_stage as _OV

        from .xplane_root import xplane_root_for
        picked = [dict(x) for x in (items or ()) if isinstance(x, dict)]
        act = str(action or "")
        la = None if lat is None else int(lat)
        lo = None if lon is None else int(lon)

        def work():
            try:
                root = xplane_root_for(la, lo) if la is not None else None
            except Exception:
                root = None
            _OV.overlap_choice(root, act, picked, la, lo,
                               None if default is None else str(default))

        threading.Thread(target=work, daemon=True,
                         name="o4-pack-overlaps").start()
        return {"status": "started"}

    def pack_readonly_event(self, **fields):
        """A read-only pack, or an answer's outcome (#2174): the
        ``PackReadOnly`` event (``UI.pack_readonly`` hook)."""
        self._emit_known(PackReadOnly, fields)

    def pack_readonly(self, pack_root="", action="", lat=None, lon=None):
        """THE USER'S ANSWER (capability ``pack_readonly``, #2174):
        ``action`` is ``"writable"`` (add the owner's write permission to
        the pack inside Custom Scenery; a build waiting on it goes on),
        ``"not_now"`` or ``"ask"``.  Never refused while a run writes the
        pack — that run is the one waiting for this answer.  Replies
        ``{"status": "started"}`` at once and completes with a
        ``PackReadOnly`` event (``pack_readonly.choice``)."""
        from auto_patch_v2.airport import pack_readonly as _RO
        args = (str(pack_root or ""), str(action or ""),
                None if lat is None else int(lat),
                None if lon is None else int(lon))
        threading.Thread(target=_RO.choice, args=args, daemon=True,
                         name="o4-pack-readonly").start()
        return {"status": "started"}

    def _emit_known(self, cls, fields):
        """``cls(**fields)`` emitted, its unknown fields dropped so an
        engine-side addition never breaks the emit."""
        names = {f for f in cls.__dataclass_fields__
                 if f not in ("seq", "ts")}
        self._emit(cls(**{k: v for k, v in fields.items() if k in names}))

    def pack_forests(self, pack_root="", action="", lat=None, lon=None):
        """THE USER'S ANSWER (protocol 1.17, #1360): ``action`` is
        ``"update"`` (remember it, point the tile DSF's old flat forests
        at the X-Plane 12 3D trees), ``"never"`` (remember it, write
        nothing) or ``"undo"`` (forget it, put the originals back in every
        DSF of the pack, or the tile's with ``lat``/``lon``).  Replies
        ``{"status": "started"}`` at once — DSFTool runs on a worker
        thread, never on the transport's read loop — and completes with a
        ``PackOldForests`` event."""
        from auto_patch import forest_stage as _FS
        return self._pack_choice_worker("o4-pack-forests", _FS.forest_choice,
                                        pack_root, action, lat, lon)

    def pack_optimise(self, pack_root="", action="", lat=None, lon=None,
                      steps=None):
        """THE USER'S ANSWER (protocol 1.31, #1707): ``action`` is
        ``"update"`` (remember it, optimise the tile DSF), ``"never"``
        (remember it, write nothing) or ``"undo"`` (forget it, put the
        original placements back in every optimised DSF of the pack, or
        the tile's with ``lat``/``lon``).  ``steps`` (capability
        ``pack_optimise_steps``) are the steps the user kept checked
        (``pack_optimise.STEPS``); without, the ones remembered for the
        pack.  Replies ``{"status": "started"}`` at once and completes with
        a ``PackOptimise`` event."""
        from auto_patch import optimise_stage as _OS
        chosen = None if steps is None else [str(x) for x in steps]
        return self._pack_choice_worker(
            "o4-pack-optimise",
            lambda r, a, la, lo: _OS.optimise_choice(r, a, la, lo, steps=chosen),
            pack_root, action, lat, lon)

    def _pack_choice_worker(self, name, choice, pack_root, action, lat, lon):
        """``choice(root, action, lat, lon)`` on a worker thread
        — DSFTool never runs on the transport's read loop; the function
        announces its own completion event.  A writing action on a pack a
        live run is rewriting is refused with the reason on the console
        (#2168): ``{"status": "refused", "reason": ...}``."""
        from . import pack_busy
        root, act = str(pack_root or ""), str(action or "")
        busy = (self.pack_busy_reason(root)
                if act in pack_busy.WRITING_ACTIONS else "")
        if busy:
            self.log_warning("%s: not changed — %s."
                             % (os.path.basename(root.rstrip("/")), busy))
            return {"status": "refused", "reason": busy}
        la = None if lat is None else int(lat)
        lo = None if lon is None else int(lon)

        def work():
            choice(root, act, la, lo)

        threading.Thread(target=work, daemon=True, name=name).start()
        return {"status": "started"}

    def log_warning(self, text: str):
        """Emit a warning-level build Log line (UI.loud_warning hook)."""
        tile = self._active_tile
        self._emit(Log(level="warning", text=text,
                       tile=tuple(tile) if tile else ()))

    def _take_tile_failures(self):
        """The tile's raw failure records, cleared as read."""
        records, self._tile_failures = self._tile_failures, []
        return records

    def _render_autopatch(self):
        if self._current_step is None:
            return
        state = self._autopatch_state
        if state is None:
            return
        tile, key, base, width = self._current_step
        clock = getattr(self, "_step_clock", None)
        if clock is not None and clock.key == key:
            overall = clock.fraction(time.time())
        else:
            overall = sum(state["frac"].values()) / state["total"]
        percent = min(100.0, (base + width * min(overall, 1.0)) * 100)
        self._step_percent = max(getattr(self, "_step_percent", 0.0),
                                 percent)
        percent = self._step_percent
        label = "auto-patch %d/%d" % (len(state["finished"]), state["total"])
        if state["current"]:
            label += " · " + state["current"]
        if not self._autopatch_running():      # the step's own work again
            label = self._step_label(key)
        self._emit(StepProgress(
            lat=tile[0], lon=tile[1], step_key=key,
            label=label, percent=percent))
        self._emit_eta()

    # ------------------------------------------------------------------
    # Thin command wrappers (single source: the underlying modules)
    # ------------------------------------------------------------------
    def tile_info(self, lat, lon, working_dir):
        """The tile in *working_dir*; else in the folder this session
        built it into (a World or flight job builds into the data folder's
        Tiles/ whatever the working folder is: its BuildDone refreshes the
        map and the patch editor from there, owner 2026-11-12T22:19Z)."""
        import O4_Tile_Info as TINFO

        from .world_built import tile_info
        # a World pack tile with its records in the data folder's Tiles/
        # (#2027: the same answer the scan and imagery_pin give)
        info = tile_info(lat, lon, working_dir)
        built_into = self._tile_build_dirs.get((int(lat), int(lon)))
        if info is None and built_into and os.path.isdir(built_into):
            info = TINFO.tile_info(lat, lon, built_into, grouped=True)
        return TINFO.with_built_by(info)

    def config_describe(self):
        import O4_Cfg_Vars as CFG_VARS
        return CFG_VARS.cfg_vars

    def tile_settings_write(self, tiles, values, working_dir=""):
        """WRITE-THROUGH of a settings change to the SELECTED tiles
        (owner ruling RULINGS 2026-09-18a (2), verbatim: "if the settings
        are reset, or the user changes one it needs to update the
        selected tile(s) configs by changing or removing the setting (if
        it was reset to global)").

        *values* is the new EFFECTIVE value per setting — exactly what the
        row now shows.  Per tile and per key the rule is one rule, and it
        is not implemented here: ``O4_Settings_Model.write_tile`` SETS the
        key when the value differs from the global layer and REMOVES it
        when it equals it, so a reset-to-global is simply the global value
        arriving here.  A front end with no Python of its own (the macOS
        app) drives it through this command; the Qt settings window calls
        the same function in process.

        :param tiles: ``[[lat, lon], ...]`` — the current selection.
        :param values: ``{setting: value}``, tile-scope vars only.
        :param working_dir: the tiles' custom build dir ("" = default).
        :returns: ``{"written": [[lat, lon], ...]}``
        """
        import O4_Settings_Model as SM
        written = []
        for pair in tiles or []:
            lat, lon = int(pair[0]), int(pair[1])
            SM.write_tile(lat, lon, working_dir or "", dict(values or {}))
            written.append([lat, lon])
        return {"written": written}

    def links_status(self, lat, lon, build_dir, scenery_dir):
        import O4_Scenery_Links as LINKS
        return LINKS.link_status(lat, lon, build_dir, scenery_dir)

    def links_install(self, lat, lon, build_dir, scenery_dir):
        import O4_Scenery_Links as LINKS
        return LINKS.install(lat, lon, build_dir, scenery_dir)

    def links_uninstall(self, lat, lon, build_dir, scenery_dir):
        import O4_Scenery_Links as LINKS
        return LINKS.uninstall(lat, lon, build_dir, scenery_dir)

    def reanchor_status(self, scenery_dir, lat=None, lon=None):
        """Packs whose objects the auto-patch reseater modified, from
        their provenance sidecars — one stat per pack, no deep walks.
        With lat/lon, only packs modified for that tile."""
        from auto_patch import object_rebake
        tile = None
        if lat is not None and lon is not None:
            tile = "%+03d%+04d" % (int(lat), int(lon))
        return {"packs": object_rebake.modified_packs(scenery_dir, tile=tile)}

    def reanchor_restore(self, pack_path):
        """Put a pack's .anchor_bak originals back and drop its sidecar
        (object_rebake.restore semantics: backups stay in place).

        ``restored`` is unchanged (Swift reads ``result["restored"]``);
        ``kept_changed`` is ADDITIVE (spec §12a (3) row 13) and counts the
        files NOT overwritten because they are the user's own — a pack
        updated in place is no longer reverted by "restore originals"."""
        from auto_patch import object_rebake
        if not os.path.isdir(pack_path):
            raise ValueError("not a scenery pack folder: " + str(pack_path))
        busy = self.pack_busy_reason(pack_path)
        if busy:
            raise ValueError(busy)
        return dict(object_rebake.restore_detail(pack_path))

    def pack_busy_reason(self, pack_root):
        """Why a pack-row action on ``pack_root`` must wait, or ``""``
        (#2168): only a live run building a tile that writes the pack
        (``pack_busy.busy_reason``); background jobs never block it."""
        from . import pack_busy
        return pack_busy.busy_reason(str(pack_root or ""),
                                     self.building_tiles())

    # ------------------------------------------------------------------
    # Commands: provider account sign-in
    # (docs/specs/swift-provider-signin-spec.md)
    #
    # A front end with no Python of its own (the macOS application) drives
    # the login flows THROUGH the engine, so these commands mirror what
    # the Qt settings window's _ProviderSignInSection / _SignInDialog do
    # in-process — same enumeration, same status vocabulary, same errors.
    #
    # THE READ-LOOP HAZARD, which shapes all three: command handlers run
    # on the JSON-lines transport's read loop, and under that transport
    # the secret store is BROKERED — every store operation becomes a
    # SecretRequest event whose answer the read loop itself delivers.  A
    # store operation issued from that thread can therefore never be
    # answered; the broker detects it and fails fast (secret_broker's
    # threading contract).  So: sign-in and sign-out run on worker
    # threads and complete through SignInResult, and the descriptor's
    # store-derived status is read by a probe worker, never inline.
    # ------------------------------------------------------------------
    @staticmethod
    def _account_definitions():
        """Every enabled provider definition that declares an account
        (``O4_Provider_Accounts.account_definitions``: elevation and
        imagery providers — the same enumeration the Qt section makes)."""
        import O4_Provider_Accounts as ACCOUNTS
        return ACCOUNTS.account_definitions()

    @classmethod
    def _definition_for_session(cls, session_name):
        """One representative definition for an account session."""
        for definition in cls._account_definitions():
            if definition.get("session_name") == session_name:
                return definition
        raise ValueError("unknown provider session: %r" % (session_name,))

    @staticmethod
    def _service_host(definition):
        """The service's host name, as the Qt sign-in dialog derives it."""
        reference_url = str(definition.get("login_url")
                            or definition.get("registration_url") or "")
        return reference_url.split("/")[2] if "://" in reference_url else ""

    def auth_providers(self):
        """Descriptors for every provider account a front end can sign in.

        One entry per account SESSION (several provider codes may share
        one account), carrying everything the sign-in sheet needs plus the
        locally-knowable status — no network probe, exactly like the Qt
        section, which derives its status from local state only.
        """
        import O4_Authenticated_Sessions as SESSIONS
        representative = {}
        codes = {}
        for definition in self._account_definitions():
            session_name = definition["session_name"]
            representative.setdefault(session_name, definition)
            codes.setdefault(session_name, []).append(
                str(definition.get("code", "")))
        return [
            self._provider_descriptor(SESSIONS, session_name, definition,
                                      sorted(codes[session_name]))
            for session_name, definition in representative.items()
        ]

    def _provider_descriptor(self, SESSIONS, session_name, definition, codes):
        kind = SESSIONS.credential_kind(definition)
        status_pending = False
        if kind == SESSIONS.CREDENTIAL_KIND_API_KEY:
            (signed_in, status_pending) = self._api_key_stored(
                SESSIONS, session_name)
            username = ""
            status_text = "API key stored" if signed_in else "No API key"
        else:
            username = SESSIONS.stored_username(session_name) or ""
            saved_session = os.path.isfile(
                SESSIONS.cookie_file_path(session_name))
            signed_in = bool(username) or saved_session
            if username:
                status_text = "Signed in as %s" % username
            elif saved_session:
                status_text = "Session saved"
            else:
                status_text = "Not signed in"
        return {
            "session_name": session_name,
            "codes": codes,
            "attribution": str(definition.get("attribution") or ""),
            "credential_kind": kind,
            "login_url": str(definition.get("login_url") or ""),
            "registration_url": str(definition.get("registration_url") or ""),
            "service_host": self._service_host(definition),
            "setup_steps": SESSIONS.setup_steps(definition),
            "credential_store_available": SESSIONS.credential_store_available(),
            "signed_in": bool(signed_in),
            "username": username,
            "status_text": status_text,
            # True while the store-derived status is still being read off
            # this thread: the answer in hand may be stale, ask again.
            "status_pending": bool(status_pending),
        }

    def _api_key_stored(self, SESSIONS, session_name):
        """``(stored, pending)`` for an api_key session's secret.

        A sign-in or sign-out THIS session made is authoritative — it is
        the write itself — so the remembered answer wins.  Otherwise, with
        no broker (command line, Tkinter, in-process Qt session) the store
        is read directly, exactly as the Qt section does.  Under the
        transport the read must happen OFF this thread (see the hazard
        note above), so it is done once by a probe worker and remembered;
        until that first probe lands the descriptor reports ``pending`` and
        the front end asks again.
        """
        with self._provider_status_lock:
            known = self._api_key_stored_cache.get(session_name)
        if known is not None:
            return (known, False)
        if getattr(UI, "secret_broker", None) is None:
            return (bool(SESSIONS.load_api_key(session_name)), False)
        with self._provider_status_lock:
            start_probe = (
                self._api_key_stored_cache.get(session_name) is None
                and session_name not in self._api_key_probes)
            if start_probe:
                self._api_key_probes.add(session_name)
        if start_probe:
            threading.Thread(target=self._probe_api_key,
                             args=(session_name,), daemon=True,
                             name="o4-api-key-probe").start()
        return (False, True)   # not known yet: ask again after the probe

    def _probe_api_key(self, session_name):
        import O4_Authenticated_Sessions as SESSIONS
        try:
            stored = bool(SESSIONS.load_api_key(session_name))
        except Exception:
            stored = False
        self._remember_api_key_stored(session_name, stored)

    def _remember_api_key_stored(self, session_name, stored):
        with self._provider_status_lock:
            self._api_key_stored_cache[session_name] = bool(stored)
            self._api_key_probes.discard(session_name)

    def provider_sign_in(self, session_name, username="", secret="",
                         remember=True):
        """Start one provider sign-in; completion arrives as SignInResult.

        Returns immediately (``{"started": true}``) because the work runs
        on a worker thread — it is a network login AND, with ``remember``,
        a secret-store write, which the calling thread may not make (the
        hazard note above).  api_key-kind definitions take the key as
        ``secret`` and ignore ``username``.  Failure text is the
        LoginError message verbatim, and any other exception carries its
        own ``str`` — precisely what the Qt dialog's worker shows.
        """
        import O4_Authenticated_Sessions as SESSIONS
        definition = self._definition_for_session(session_name)
        kind = SESSIONS.credential_kind(definition)
        remember = bool(remember)

        def work():
            try:
                if kind == SESSIONS.CREDENTIAL_KIND_API_KEY:
                    SESSIONS.sign_in_api_key(definition, secret,
                                             remember=remember)
                    self._remember_api_key_stored(session_name, remember)
                else:
                    SESSIONS.sign_in(definition, username, secret,
                                     remember=remember)
            except Exception as error:
                # LoginError's message is written to be shown; anything
                # else (a network hiccup, something odd) is displayed the
                # same way, as the Qt worker does.
                self._emit(SignInResult(session_name=session_name, ok=False,
                                        error_text=str(error)))
                return
            self._emit(SignInResult(session_name=session_name, ok=True,
                                    error_text=""))

        threading.Thread(target=work, daemon=True,
                         name="o4-provider-sign-in").start()
        return {"started": True}

    def provider_sign_out(self, session_name):
        """Forget one provider account; completion arrives as SignInResult.

        Also a worker thread, and NOT because it is slow: sign_out deletes
        the stored credentials and API key, which are secret-store
        operations — made from this thread they would fail fast and leave
        the secret behind while the row claimed to be signed out.
        """
        self._definition_for_session(session_name)  # unknown name => error

        def work():
            import O4_Authenticated_Sessions as SESSIONS
            try:
                SESSIONS.sign_out(session_name)
            except Exception as error:
                self._emit(SignInResult(session_name=session_name, ok=False,
                                        error_text=str(error)))
                return
            self._remember_api_key_stored(session_name, False)
            self._emit(SignInResult(session_name=session_name, ok=True,
                                    error_text=""))

        threading.Thread(target=work, daemon=True,
                         name="o4-provider-sign-out").start()
        return {"started": True}

    # ------------------------------------------------------------------
    # Command: default-airport index
    # (docs/specs/airport-index-engine-command-spec.md)
    # ------------------------------------------------------------------
    def airport_index(self, xplane_dir: str = ""):
        """Make X-Plane's Global Airports index available to a front end.

        ``O4_Airport_Index`` is the ONE apt.dat parser this project has
        (the Qt map uses it in-process; a front end with no Python of its
        own asks for it here rather than growing a second parser that
        would drift).  The reply says where the front end stands:

        * ``{"status": "none"}`` -- no X-Plane folder, or it holds no
          Global Airports ``apt.dat``.
        * ``{"status": "ready", "path": ..., "count": ...}`` -- the cache
          is fresh; read it now.  ``count`` comes from the cache HEADER
          (:func:`O4_Airport_Index.index_count`), never a full load.
        * ``{"status": "building"}`` -- a rebuild started (or one was
          already running); the cache path and count arrive as
          :class:`AirportIndexReady`.

        THE READ-LOOP HAZARD (as with the provider commands above):
        command handlers run on the transport's read loop, and the parse
        is hundreds of megabytes.  It therefore runs on a worker thread —
        the loop must stay free to deliver the next command.

        Args:
            xplane_dir: Path to the X-Plane installation root.  Empty
                means the front end has no X-Plane folder configured.

        Returns:
            One of the three reply dictionaries above.
        """
        import O4_Airport_Index as AIRPORT_INDEX

        paths = AIRPORT_INDEX.find_apt_dats(xplane_dir) if xplane_dir else []
        if not paths:
            return {"status": "none"}
        cache = FNAMES.airport_index_cache()
        if not AIRPORT_INDEX.index_is_stale(paths, cache):
            return {"status": "ready", "path": cache,
                    "count": AIRPORT_INDEX.index_count(cache)}

        with self._airport_index_lock:
            if self._airport_index_building:
                # A worker is already parsing these sources; its
                # AirportIndexReady answers both callers.
                return {"status": "building"}
            self._airport_index_building = True

        def work():
            try:
                count = AIRPORT_INDEX.build_index(paths, cache)
                event = AirportIndexReady(path=cache, count=count)
            except Exception as error:
                event = AirportIndexReady(path="", count=0, error=str(error))
            finally:
                with self._airport_index_lock:
                    self._airport_index_building = False
            self._emit(event)

        threading.Thread(target=work, daemon=True,
                         name="o4-airport-index").start()
        return {"status": "building"}

    def boundary_airports(self, tiles=None):
        """Which airports in *tiles* cross a 1 degree line onto a COLD tile.

        THE PREFLIGHT (spec ``insets-follow-patch-set-spec.md`` §C.2, owner
        RULINGS 2026-09-18b (2) and 18i): the front end sends this before
        it enqueues a build and, on a non-empty answer with no remembered
        choice, shows ONE dialog for the whole batch.

        Cheap and OFFLINE: it reads each tile's own config, the CIFP
        directory and the apt.dat the 17a selector already chooses — never
        a query, never a download.  The ask geometry is the AIRSIDE CLAIM
        (``auto_patch.selection.airport_boundary_class``), the SAME
        function the build itself calls, so the two cannot disagree.

        THE READ-LOOP HAZARD (the ``airport_index`` precedent): a command
        handler runs on the transport's read loop, and parsing CIFP plus
        an apt.dat block per airport is not free.  This replies at once
        and works on a worker thread; the answer arrives as
        :class:`BoundaryAirportsReady`.

        Args:
            tiles: ``[[lat, lon], ...]`` the user selected.

        Returns:
            ``{"status": "started", "request_id": N}``.
        """
        cells = [(int(t[0]), int(t[1])) for t in (tiles or [])]
        with self._boundary_request_lock:
            self._boundary_request_id += 1
            request_id = self._boundary_request_id

        def work():
            import O4_UI_Utils as UI
            try:
                # An ask, not a build: the selector's narration stays in
                # the build's own log (the selector "never doubles the log").
                with UI.quiet_thread():
                    event = self._boundary_preflight(request_id, cells)
            except Exception as error:                   # never fatal
                event = BoundaryAirportsReady(request_id=request_id,
                                              error=str(error))
            self._emit(event)

        threading.Thread(target=work, daemon=True,
                         name="o4-boundary-airports").start()
        return {"status": "started", "request_id": request_id}

    def _boundary_preflight(self, request_id, cells):
        """The worker half of :meth:`boundary_airports`."""
        import O4_Config_Utils as CFG
        import O4_Vector_Map as VMAP

        from .boundary_reselect import boundary_record

        selected = set(cells)
        # A tile the live run already holds is being built too (#1641).
        in_run = selected | self._live_run_cells()
        airports = []
        add_tiles = set()
        for (lat, lon) in cells:
            judged = boundary_record(lat, lon, in_run)
            if judged is None:
                continue
            (record, siblings) = judged
            # DECLARED for the scheduler's fetch admission (spec §D.2):
            # the frames this tile's step 1 may warm.
            VMAP.declare_boundary_cells(
                (lat, lon), siblings,
                {c for r in record if r[1] == "S" for c in r[2]})
            for (icao, cls, cold, crossing_m) in record:
                if cls != "S" or not cold:
                    continue
                airports.append({
                    "icao": icao, "name": icao,
                    "home": [lat, lon],
                    "neighbours": [[c[0], c[1]] for c in cold],
                    "crossing_m": float(crossing_m),
                })
                add_tiles.update(c for c in cold if c not in selected)
        remembered = ""
        choice = str(getattr(CFG, "auto_patch_boundary", "Ask") or "Ask")
        if choice == "Build adjacent":
            remembered = "neighbour"
        elif choice == "Skip patch":
            remembered = "skip"
        return BoundaryAirportsReady(
            request_id=request_id,
            airports=airports,
            add_tiles=[[c[0], c[1]] for c in sorted(add_tiles)],
            remembered=remembered)
