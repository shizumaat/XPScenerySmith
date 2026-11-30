"""Typed events — the engine protocol's vocabulary (spec:
docs/specs/engine-protocol-multi-gui.md §5).

Every event is a frozen dataclass; views receive event OBJECTS in-process
and their ``dataclasses.asdict`` form over the JSON-lines transport, so
this module IS the protocol schema.  Compatibility rule: additive only —
new fields and new event types are minor protocol bumps; removing or
renaming anything is a new major version (negotiated via
:class:`EngineHello`).  Views must ignore unknown event types and fields.

``seq`` (monotonic per session) and ``ts`` (epoch seconds) are stamped by
the session at emission time, never by producers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# 1.1 (2026-07-16, additive): AutoPatchBegin/AutoPatchProgress carry
# lat/lon so parallel builds (docs/specs/parallel-tile-builds.md) stay
# attributable when several tiles stream at once.
# 1.2 (2026-07-23, additive): SecretRequest — the engine asks its front
# end to service one platform-secret-store operation (credential broker;
# answered with the ``secret_response`` command, o4_engine.secret_broker).
# 1.3 (2026-07-27, additive): TileClocks — per-tile elapsed/remaining
# rows beside RunEta, so activity views can show each tile's own clock.
# 1.4 (2026-07-30, additive): ImageryDownloadsDone — the imagery step's
# download queue drained and only its local DDS tail remains, so the
# parallel orchestrator can release that tile's imagery fetch token
# (docs/specs/apron-string-and-scheduling-spec.md §A.2).
# 1.5 (2026-08-11, additive): SignInResult, beside the auth_providers /
# provider_sign_in / provider_sign_out commands — a front end with no
# Python of its own (the macOS application) drives provider account
# sign-in engine-side (docs/specs/swift-provider-signin-spec.md).
# 1.6 (2026-08-15, additive): AirportIndexReady, beside the
# airport_index command — the engine's O4_Airport_Index is the SINGLE
# apt.dat parser for every front end, so a front end asks for the
# Global Airports index instead of parsing its own
# (docs/specs/airport-index-engine-command-spec.md).
# 1.7 (2026-09-01, additive): AutoPatchFailed — the per-airport
# auto-patch failure DIAGNOSIS (airport, stage, cause).  A tile build
# that loses an airport's patch is fatal and says which airport and why;
# before it the death was console-only and the tile exited 0 with the
# previous build's scenery still installed (H1,
# docs/POSTMORTEM-20260831.md Task C).
# 1.8 (2026-09-18, additive): BoundaryAirportsReady + the
# ``boundary_airports`` command + the ``boundary_policy`` keyword on
# build/enqueue_build — an airport whose AIRSIDE claim crosses a 1 degree
# tile line needs the user's answer before the build starts (owner
# RULINGS 2026-09-18b (2), 18i; spec insets-follow-patch-set-spec.md §C).
# 1.9 (2026-10-06, additive): PackMissingArt + the ``omit_missing_art``
# command + the ``missing_art`` keyword on build/enqueue_build — a scenery
# pack whose DSF declares a definition that is not installed is one
# X-Plane will not load; the engine names it and offers a DSF without the
# missing definitions (owner RULINGS 2026-10-06c, issue #433).
# 1.10 (2026-10-12, additive): BuildDone.failures, BuildDone.warnings and
# AutoPatchFailed.code — a tile that was not built says, in the user's
# words, what failed, why and what to do (``O4_Tile_Failures``, issue
# #562); a tile BUILT without one of its airport patches names that
# airport the same way in ``warnings`` (owner RULINGS 2026-10-12a, #564).
# ``BuildDone.error`` stays, and is now that same plain sentence, so a
# front end that reads only it shows no exception text either.  The SAME
# bump covers the ``failure_report`` command (``o4_engine.failure_report``,
# issue #565): a front end offers "Report this problem" / "Save report
# file" only to an engine at 1.10 or later.  Also within 1.10 (additive,
# #598): ``TileState.detail`` — the second line of a stopped tile's row.
# 1.11 (2026-10-14, additive): the ``remove_scenery_link`` command and
# the ``link`` key of a ``BuildDone.failures`` entry — a tile whose
# Custom Scenery folder is a link to a drive that is not mounted
# (``output_link_unmounted``) names the link, and a front end may offer
# to remove it and build on the computer's own drive (issue #668).
# 1.12 (2026-10-15, additive): the patch editor's commands ``patch_list``,
# ``patch_load``, ``patch_save``, ``patch_revert`` (``o4_engine.
# patch_commands``; spec patch-editor-20261015 §2, #46) — commands and
# replies only.  Within 1.12 (2026-10-15, additive): ``terrain_sample``,
# ``pack_objects`` and its completion event PackObjectsReady (spec §5,
# ruled after the massing measurement).
# 1.13 (2026-10-18, additive, #853): the ``severity`` key of every
# ``BuildDone.failures`` / ``warnings`` / ``notes`` entry — ``blocking``
# (not built), ``degraded`` (built, not as asked) or ``info`` — and
# ``warnings`` now also carries a built tile's DEGRADED outputs
# (white-squared textures, an airport inset not fetched, a mask built
# without its extent).  A peer that ignores the key loses nothing.
# Within 1.13 (2026-10-19, additive, #797): ``pack_objects`` takes
# ``footprints_only``; its models then carry ``plan_hull_f32_b64`` (the
# plan outline, ``(x, z)`` pairs) instead of vertices and triangles.
# 1.14 (2026-10-24, additive, #1308): ``cursor_elevation`` answers the
# built mesh's elevation at a point (``source`` "mesh"), else the DEM's
# ("dem"); ``pending`` while a source loads off the read loop.
# Within 1.14 (2026-10-26, additive, #1229): ``custom_patches`` and
# ``use_auto_patch`` — commands and replies only; an older engine refuses
# them and the app draws no band.  (``use_auto_patch`` was withdrawn
# 2026-11-23 for ``custom_patch_use``, capability flag of the same name,
# #2179: the app is built with its engine.)
# Within 1.14 (2026-10-26, additive, #1326): ``TileState`` and
# ``StepProgress`` carry ``attempt``, the tile's admission number in this
# session, so a front end tells a stopped attempt's late news from the
# attempt that re-queued the tile.  0 from an older engine.
# 1.15 (2026-10-26, additive, #820): the ``plan_estimate`` command and its
# completion event PlanEstimateReady — download, disk and time ranges per
# tile before a build, set against the tile folder's free space.
# 1.16 (2026-10-26, additive, #1320): ``terrain_relief`` answers a
# hillshade-and-contours PNG over a box from the same sources, with its
# legend; ``pending`` while it is drawn off the read loop.
# 1.17 (2026-10-27, additive, #1226): ``Log.tile`` — the ``[lat, lon]``
# of the tile whose build wrote the line; empty for a run-level line.
# 1.18 (2026-10-27, additive, #818): the ``build_airports`` command and
# its completion BuildAirportsReady (the Build pane's Airports card), and
# the ``overrides`` keyword on build/enqueue_build — the card's per-build
# "Grade airports" / "Fit custom airport buildings" switches.
# 1.19 (2026-10-27, additive, #1345): ``imagery_sources`` (one source
# list for every imagery menu), ``preview_tile_url``, and
# ``imagery_source_status``, which completes through one
# ImagerySourceStatus event per source.
# 1.20 (2026-10-27, additive, #1314): ``patch_insert_shape`` (the map's
# "Insert shape": a 20 m square's corners at the elevation under them, and
# the airport whose extent holds the point; ``pending`` while a source
# loads) and ``patch_add_shape`` (append it to an airport's patch that is
# not open in the editor, or start that airport's edited patch).
# 1.21 (2026-10-27, additive, #1360): PackOldForests + the
# ``pack_forests`` command — an airport pack the build modifies whose DSF
# draws old flat (X-Plane 11) forests is named, the user is asked whether
# to point them at the X-Plane 12 3D trees (Update / Not now / Never for
# this pack), and the pack row's Undo puts the originals back; the
# ``reanchor_status`` pack entries carry ``forests`` (definitions
# upgraded).
# 1.22 (2026-10-27, additive): ``tile_texture_check`` — the textures an
# installed tile's ``terrain/*.ter`` files name that its ``textures/``
# folder lacks (``O4_Tile_Texture_Check``); the tile pane warns and offers
# "Rebuild Tile".  An older engine refuses it and the app shows nothing.
# 1.23 (2026-11-02, additive, #1699 phase 1): ``library_export_bundle``
# and ``library_import_bundle`` — a built tile carried to another
# installation as a tile bundle (``tile_bundle``), completed through
# LibraryReady like the other Library commands.
# 1.24 (2026-11-03, additive, #1745): ``patch_insert_shape`` takes
# ``kind`` ("square", the default, or "tunnel_ramp": the map's "Insert
# tunnel ramp", a straight ramp sized from the tunnel law) and answers the
# shape's ``kind`` and ``tags``; ``patch_add_shape`` takes ``tags``.
# 1.25 (2026-11-02, additive, #1702): ``object_seat`` — the patch editor's
# object inspector: one placed pack object's seat from the last build's
# placement plan (its height, top and bottom in m MSL, and why); the
# ``pack_objects`` placements carry ``index`` (the DSF row) and its models
# ``y_min`` / ``y_max``.  An older engine refuses it and the app shows the
# object's name only.
# 1.26 (2026-11-02, additive, #1351): SlowStep — one step of one tile ran
# past its alert threshold: what it is doing, why it is slow and an ETA,
# with the options the step supports; the ``slow_step_choice`` command
# answers it ("continue" / "coarser" / "cancel").  An older front end
# drops the event; an older engine refuses the command.
# 1.27 (2026-11-02, additive, #1666): ``imagery_freshness`` — does the
# provider still serve the imagery a built tile was made from (the tile
# info's "Imagery check" row), completed through ImageryFreshnessReady;
# and ``imagery_freshness_discard``, the "Update Imagery" action's removal
# of the tile's cached orthophotos before the rebuild.
# 1.28 (2026-11-02, additive, #1729): ``tile_mesh_order`` — the packs
# above a tile in X-Plane's scenery order that ship a base mesh for it
# (``hidden_by``) and the local meshes below it the tile hides
# (``hides``); ``apply_mesh_order`` moves the tile above / below a pack or
# disables it in scenery_packs.ini.  A built tile's ``BuildDone.warnings``
# name the same (codes ``scenery_hidden_by_mesh`` / ``scenery_hides_mesh``).
# 1.29 (2026-11-02, additive, #1699 phase 2): the PATCH LIBRARY's airport
# entries — ``library_check`` (the check when the app opens),
# ``library_matches`` (the build box's match list), ``library_apply``,
# ``library_ignore``, ``library_publish_preview``, ``library_publish`` and
# the GitHub device sign-in (``library_signin_start`` / ``_poll``,
# ``library_signout``), each completed through LibraryReady.
# 1.30 (2026-11-03, additive, #1703): ``object_seat_set`` — an object's
# elevation set by hand in the patch editor (its bottom in m MSL, or its
# zero for an undo), stored beside the patch as a user edit the object
# stage honours; ``object_seat`` replies ``user_zero_m``.  An older engine
# refuses it and the apps offer no "Set elevation…" on an object.
# 1.31 (2026-11-03, additive, #1707 phase 1): PackOptimise + the
# ``pack_optimise`` command — an airport pack the build modifies whose own
# objects draw too many triangles and carry duplicate placements is named,
# the user is asked whether to optimise it (Optimise / Not now / Never for
# this pack), the recipe is re-applied on every later write of the DSF,
# and the pack row's Optimise / Undo optimise act on it; the
# ``reanchor_status`` pack entries carry ``optimised`` (duplicate
# placements dropped).
# 1.32 (2026-11-03, additive, #1729): ``tidy_scenery_packs`` — the packs
# scenery_packs.ini does not list yet, filed into their kind's group
# (meshes below every ortho); answers ``added`` and ``backup``.
#
# THE NUMBER IS FROZEN AT 1.32 (owner RULINGS 2026-11-03d (1), item 3):
# a new engine feature is a CAPABILITY FLAG in :data:`CAPABILITIES`, never
# a bump — six PRs of one batch each claimed "1.24", and two features of
# one day carry 1.24 and 1.25 out of date order.  A flag is a name, so
# parallel PRs add theirs without colliding; a front end offers a feature
# when the hello's ``capabilities`` names it (an engine before the freeze
# names none of the new ones and is still read by the number).
# ``tests/test_engine_capabilities.py`` holds both halves: the number, and
# every flag the Mac app asks for being one the engine announces.
PROTOCOL_VERSION = "1.32"

#: THE ENGINE'S CAPABILITY FLAGS — announced in every :class:`EngineHello`
#: (the JSONL transport's and the in-process session's alike).  APPEND a
#: flag with its feature, one dated line each; never rename or drop one (a
#: released front end asks for it by name).
CAPABILITIES: tuple = (
    # the session core
    "scan", "build", "enqueue_build", "cancel", "cancel_tile", "tile_info",
    "config", "links", "siblings", "secrets", "tile_settings_write",
    # pack and library commands (before the freeze, also read by number)
    "missing_art", "library", "pack_forests", "pack_optimise",
    "pack_optimise_steps", "pack_optimise_ask",
    # the flags that name what protocol 1.20-1.32 added
    "patch_insert_shape",           # 1.20, #1314
    "patch_insert_tunnel_ramp",     # 1.24, #1745
    "object_seat",                  # 1.25, #1702
    "slow_step",                    # 1.26, #1351
    "imagery_freshness",            # 1.27, #1666
    "tile_mesh_order",              # 1.28, #1729
    "library_entries",              # 1.29, #1699 phase 2
    "object_seat_set",              # 1.30, #1703
    "tidy_scenery_packs",           # 1.32, #1729
    # -- after the freeze: one flag per feature, appended below --
    "patch_roles",                  # 2026-11-03, #1697 patch_roles / patch_role_set
    "pack_ground_notice",           # 2026-11-04, #1362 BuildDone warning pack_ground_no_mesh
    "pack_adjust",                  # 2026-11-06, #1916 PackAdjust + pack_adjust
    "gateway_airports",             # 2026-11-09, #1989 GatewayAirports + gateway_airports
    "object_seat_groups",           # 2026-11-09, #1970 object_seat group + offset_m
    "patch_drop",                   # 2026-11-09, #1979 patch_drop_plan / patch_drop_install
    "tile_staleness",               # 2026-11-09, #1958 tile_staleness (LibraryReady)
    "imagery_follow",               # 2026-11-10, #1992 P3b follow job + ImageryFollowStatus
    "imagery_ondemand",             # 2026-11-10, #1992 P2 scan / pin / downgrade_all
    "imagery_spawn_reload",         # 2026-11-10, #1992 P5 scenery reload after a spawn or jump
    "imagery_ondemand_convert",     # 2026-11-10, #1992 P1c built tiles -> on-demand copies
    "world_pack",                   # 2026-11-10, World spec W1 world_* + WorldStatus/Ready
    "aircraft_position",            # 2026-11-10, #2001 aircraft_watch + AircraftPosition
    "world_job",                    # 2026-11-10, World spec W2 world_job_start/stop (track mode)
    "flight_manager",               # 2026-11-10, World spec F1b flight_* + FlightStatus/Ready
    "flight_notices",               # 2026-11-10, World spec F2 flight_divert/reload + FlightNotice
    "world_migrate",                # 2026-11-10, World spec M world_migrate (+ WorldReady)
    "live_preview",                 # 2026-11-10, #2001 live_preview_squares / live_preview_mip
    "world_onboard",                # 2026-11-11, #2007 world_onboard (World pack at the start)
    "tile_package",                 # 2026-11-11, #2014 package_save/plan/install/merge (.xptb)
    "pack_packages",                # 2026-11-11, RULINGS 11m PackPackage + package_developer
    "world_rechoose",               # 2026-11-11, kept tiles made dynamic (+ WorldReady)
    "scenery_reload_offer",         # 2026-11-12, #2019 reload on user click (scenery_reload)
    "scan_world",                   # 2026-11-12, #2024 ScanBatch.world + ScanDone.world_count
    "world_measure",                # 2026-11-12, world_measure_state + world_migrate background
    "storage_scan_cached",          # 2026-11-12, #2029 storage_scan_cached (background scan)
    "world_tile_remove",            # 2026-11-12, tile pane Remove from World Pack (LibraryReady)
    "world_home",                   # 2026-11-12, RULINGS 12g/h world_onboard home
    "storage_tiers",                # 2026-11-12, RULINGS 12g storage_tiers / storage_tier_set
    "imagery_core_rows",            # 2026-11-13, #2039 ImageryCoresProgress + imagery_cores_stop
    "patch_view_lane",              # 2026-11-13, #2061 view lane, patch_staleness
    "pack_adjust_edit",             # 2026-11-15, pack row Adjust… (pack_adjust adjust/change)
    "world_tile_use",               # 2026-11-15, #2100 tile menu "Use XPTerrainBuilder here"
    "memory_wait",                  # 2026-11-15, #2101 MemoryWait on the tile's row
    "pack_overlaps",                # 2026-11-17, #2145 PackOverlaps + pack_overlaps
    "pack_readonly",                # 2026-11-19, #2174 PackReadOnly + pack_readonly
    "world_tiles_waiting",          # 2026-11-19, #2175 WorldTilesWaiting (staged tiles)
    "custom_patch_notice",          # 2026-11-19, #2179 notices + custom_patch_notice_seen
    "airport_fit",                  # 2026-11-19, #2182 fit_airports + set_airport_fit
    "pack_overlaps_default",        # 2026-11-20, #2190 PackOverlaps prefer/keep/default
    "custom_patch_use",             # 2026-11-23, #2179 custom_patch_use + pickers (airports rows)
    "pack_terrain_objects",         # 2026-11-24, #2272 Adjust… terrain row objects
    "pack_terrain_all",             # 2026-11-26, RULINGS 25l Adjust… row "terrain_all"
)


@dataclass(frozen=True)
class EngineEvent:
    """Base fields shared by every event (stamped by the session)."""

    seq: int = field(default=0, kw_only=True)
    ts: float = field(default=0.0, kw_only=True)

    @property
    def event(self) -> str:
        """Wire name of the event type (the class name)."""
        return type(self).__name__


@dataclass(frozen=True)
class EngineHello(EngineEvent):
    """First event of every session: version + capability handshake."""

    ortho4xp_version: str = ""
    protocol: str = PROTOCOL_VERSION
    capabilities: tuple = CAPABILITIES


@dataclass(frozen=True)
class Log(EngineEvent):
    """A build log line.  ``level``: "info" | "warning" | "error".

    ``tile`` (#1226): ``(lat, lon)`` of the tile whose build wrote it —
    a front end filters its console by it — or ``()`` for a run-level
    line."""

    level: str = "info"
    text: str = ""
    tile: tuple = ()


@dataclass(frozen=True)
class ScanProgress(EngineEvent):
    """Progress through a working-directory / Custom Scenery scan."""

    phase: str = ""          # human label, e.g. "Reading installed scenery…"
    done: int = 0
    total: int = 0


@dataclass(frozen=True)
class ScanBatch(EngineEvent):
    """Tiles discovered since the previous batch (streamed ~10 Hz).

    ``built``: {(lat, lon): TileInfo-shaped dict}; ``installed``: list of
    (lat, lon).  Keys are tuples in-process and become 2-item lists over
    JSON — consumers index positionally.
    ``world`` (capability ``scan_world``, #2024): what the World pack draws on
    each tile it knows, ``[lat, lon, state, origin, sharp, source,
    volume]`` rows (``o4_engine.world_state.WorldTile.wire``); a tile in
    no row has nothing.  An older front end ignores it.
    """

    built: dict = field(default_factory=dict)
    installed: tuple = ()
    world: tuple = ()


@dataclass(frozen=True)
class ScanDone(EngineEvent):
    """A scan finished (superseded scans never emit this)."""

    built_count: int = 0
    installed_count: int = 0
    world_count: int = 0


@dataclass(frozen=True)
class TileState(EngineEvent):
    """A tile's lifecycle state changed.

    ``state``: "queued" | "active" | "indeterminate" | "done" | "error".
    ``label`` is the short human status ("failed", "stopped", "").
    ``detail`` (additive within 1.10, #598) is one or more whole sentences
    for a second line under the tile's row — for a stopped tile, what it
    is left with (``O4_Stopped_Build``); empty otherwise.  A front end
    shows it verbatim; an older one ignores it.
    ``attempt`` (additive within 1.14, #1326): which admission of the tile
    this event belongs to — 1 the first time a tile joins a run in this
    session, one more on every re-queue (``EngineSession.tile_attempt``).
    A front end drops a stopped attempt's late events by it; 0 = unknown.
    """

    lat: int = 0
    lon: int = 0
    state: str = "queued"
    label: str = ""
    percent: float = 0.0
    detail: str = ""
    attempt: int = 0


@dataclass(frozen=True)
class StepProgress(EngineEvent):
    """Whole-tile progress while a build step runs.

    The session owns ALL percent/label math (step weighting by predicted
    seconds, legacy-bar mapping, auto-patch folding) — views only render.
    Every step moves (#2045): one with no percentage of its own (vector,
    mesh, overlays) advances along its predicted seconds
    (``o4_engine.step_clock``), so this engine sends ``indeterminate``
    False; a view still shows a busy indicator while HOLDING ``percent``
    when it is True (older engines).  ``attempt``: as on ``TileState``
    (#1326).
    """

    lat: int = 0
    lon: int = 0
    step_key: str = ""
    label: str = ""
    percent: float = 0.0
    indeterminate: bool = False
    attempt: int = 0


@dataclass(frozen=True)
class SlowStep(EngineEvent):
    """One step of one tile is STUCK (#1351; never merely long).

    The ENGINE writes every word (``o4_engine.slow_step``): ``title`` and
    ``message`` (what is stuck, why, the ETA at the current rate) are
    shown verbatim, ``options`` are the answers the
    step supports — ``"continue"``, ``"coarser"`` (only where the running
    phase can finish on coarser data), ``"cancel"`` — with their button
    words in ``option_labels``, in order.  A front end shows it
    NON-MODALLY, replaces an open alert of the same tile and step with a
    later event (the ETA refreshes), closes it on ``resolved`` (the step
    ended or was answered), and answers with ``slow_step_choice``.
    ``reason`` is the engine's short reason code; ``eta_seconds`` is
    ``None`` while there is no estimate.  ``attempt``: as on ``TileState``.
    """

    lat: int = 0
    lon: int = 0
    step_key: str = ""
    title: str = ""
    message: str = ""
    reason: str = ""
    options: tuple = ()
    option_labels: tuple = ()
    elapsed_seconds: float = 0.0
    expected_seconds: Optional[float] = None
    eta_seconds: Optional[float] = None
    resolved: bool = False
    attempt: int = 0


@dataclass(frozen=True)
class MemoryWait(EngineEvent):
    """One step of one tile is HELD for memory (#2101).

    The scheduler admits a heavy step only while its projected peak
    (``needed_gb``) fits; ``free_gb`` is what the machine has free now and
    ``reason`` whose memory it waits for — ``"machine"`` (another
    application holds it) or ``"run"`` (this build's running steps); or
    ``"disk"`` (#2103): the step waits for the data folder's disk to have
    its free-space floor (``free_gb`` the disk's free space, ``needed_gb``
    the floor; ``o4_engine.storage_floor``).  The
    ENGINE writes ``message`` (``o4_engine.memory_waits.wait_message``).
    ``"paused"`` (#2307): the step RUNS and every airport build of it is
    paused for memory until room is back ("Paused: memory").  A
    front end shows it verbatim on the tile's row and removes it on
    ``resolved`` (the step started, or the tile left the run) or when the
    tile's next step starts.  ``attempt``: as on ``TileState``.
    """

    lat: int = 0
    lon: int = 0
    step_key: str = ""
    needed_gb: float = 0.0
    free_gb: float = 0.0
    reason: str = ""
    message: str = ""
    resolved: bool = False
    attempt: int = 0


@dataclass(frozen=True)
class AutoPatchBegin(EngineEvent):
    """Airport pavement construction started for this tile's airports."""

    airports: tuple = ()
    lat: int = 0
    lon: int = 0


@dataclass(frozen=True)
class AutoPatchProgress(EngineEvent):
    """One airport's auto-patch progress (status: "run"|"done"|"fail").

    ``eta_total_seconds`` is the auto-patch time model's current
    total-duration estimate for this airport — the session folds it into
    the whole-run ETA (see session._EtaTracker).
    """

    airport: str = ""
    done: float = 0.0
    total: float = 0.0
    label: str = ""
    status: str = "run"
    eta_total_seconds: Optional[float] = None
    lat: int = 0
    lon: int = 0


@dataclass(frozen=True)
class AutoPatchFailed(EngineEvent):
    """One airport's auto-patch build FAILED — the tile build is aborting.

    The DIAGNOSIS event, distinct from ``AutoPatchProgress(status="fail")``
    (which is only that airport's row state): it names the airport, the
    ``stage`` it died at (``build`` / ``write`` / ``worker`` / ``missing``
    / ``manifest``) and the cause, so the app can tell the user WHICH
    airport broke WHY instead of showing a red row and a generic
    "the vector data step failed".

    H1 (docs/POSTMORTEM-20260831.md Task C): before this event, a
    per-airport death reached the engine console log and nothing else —
    the tile step finished with exit 0 and the previous build's scenery
    flew.  The tile's own ``BuildDone(ok=False)`` still follows; this is
    the detail that makes it actionable.

    Additive to the protocol — unknown event names are dropped by the
    Python re-assembler (``parallel._rebuild_event``) and reported as
    ``.unknown`` by the Swift client
    (``Sources/SceneryKit/OrthoEngineClient.swift``, which matches this
    class name as a STRING LITERAL: renaming the class breaks the app
    silently).
    """

    airport: str = ""
    stage: str = ""
    error: str = ""
    lat: int = 0
    lon: int = 0
    # 1.10: the ``O4_Tile_Failures`` catalogue code.  Non-empty means the
    # tile's ``BuildDone.failures`` will carry this airport in a message
    # written for the user, and ``error`` is the technical detail only.
    code: str = ""


@dataclass(frozen=True)
class ImageryDownloadsDone(EngineEvent):
    """This tile's imagery DOWNLOAD queue drained; only the local DDS
    conversion tail remains (docs/specs/apron-string-and-scheduling-spec
    §A.2 — the imagery step is hybrid exactly as the vector step is).

    A scheduling signal for the parallel orchestrator: it releases the
    tile's ``imagery`` fetch token here, so a queued tile may start
    downloading while this one converts.  Additive to the protocol —
    unknown event names are dropped by the Python re-assembler
    (``parallel._rebuild_event``) and reported as ``.unknown`` by the
    Swift client (``Sources/SceneryKit/OrthoEngineClient.swift``).
    """

    lat: int = 0
    lon: int = 0
    downloaded: int = 0
    failed: int = 0


@dataclass(frozen=True)
class ImageryJobDone(EngineEvent):
    """A worker's imagery job (``O4_Imagery_Prefetch``, #2254) has no use
    for its imagery token any more.  A scheduling signal between a worker
    and its orchestrator, which takes the token back; it is not in
    ``parallel._FORWARDED_EVENT_TYPES``, so no front end receives it.
    """

    lat: int = 0
    lon: int = 0
    downloaded: int = 0
    failed: int = 0


@dataclass(frozen=True)
class StepWaiting(EngineEvent):
    """A worker's step only waits (``waiting``), or works again: another
    tile's download, a retry backoff, a cache lock (#2254).  A scheduling
    signal between a worker and its orchestrator, which frees or retakes
    the step's class token (``o4_engine.step_parking``); it is not in
    ``parallel._FORWARDED_EVENT_TYPES``, so no front end receives it.
    """

    lat: int = 0
    lon: int = 0
    waiting: bool = False


@dataclass(frozen=True)
class BuildDone(EngineEvent):
    """One tile finished (ok or not).

    ``failures`` (1.10, issue #562) is why a tile was NOT built, one entry
    per cause: ``{"code", "what", "why", "remedy", "airports", "detail",
    "log_path", "link"}`` (``link``, 1.11: the unreachable link a front
    end may offer to remove, else "") — three short sentences written for the user
    (``O4_Tile_Failures``), the airports the cause covers, and the
    technical ``detail`` (the original exception or console text) for the
    log and a disclosure.  ``error`` is the same message as one plain line.

    ``warnings`` (1.10, owner RULINGS 2026-10-12a, #564) has the same
    entries for AIRPORTS WITHOUT A PATCH: with ``ok`` true and
    ``warnings`` non-empty the tile was BUILT WITH WARNINGS — each named
    airport stands on ungraded terrain — which a front end shows distinct
    from a clean success.  ``unpatched_airports`` is the same set one
    airport per entry — the same dict plus ``stage`` — for a consumer
    that counts rather than displays (the release check, a sweep).

    Since 1.13 (#853) ``warnings`` also names the tile's DEGRADED outputs
    (codes whose ``O4_Tile_Failures`` severity is ``degraded``), and
    every entry of the three lists carries ``severity``
    (``blocking`` / ``degraded`` / ``info``) — optional to a reader.
    """

    lat: int = 0
    lon: int = 0
    ok: bool = True
    error: str = ""
    failures: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    unpatched_airports: list = field(default_factory=list)
    # Info-level entries of the same shape (plus ``cells``) for a tile
    # that WAS built: code ``elevation_substituted`` — a base cell read
    # from a fallback source (owner RULINGS 2026-10-12e).
    notes: list = field(default_factory=list)


@dataclass(frozen=True)
class RunEta(EngineEvent):
    """Whole-run clock estimate, emitted at most ~1 Hz during a build.

    ``remaining_seconds`` is None while no defensible estimate exists
    (views show a dash, never a wild number — the 2026-07-15 owner
    complaint was precisely a wild number).
    """

    elapsed_seconds: float = 0.0
    remaining_seconds: Optional[float] = None
    done_tiles: int = 0
    total_tiles: int = 0


@dataclass(frozen=True)
class TileClocks(EngineEvent):
    """Per-tile clocks for the current run, emitted beside RunEta (~1 Hz).

    ``rows``: one ``[lat, lon, elapsed_seconds, remaining_seconds,
    finished]`` entry per tile in the run (tuples in-process, 5-item
    lists over JSON).  ``elapsed_seconds`` is wall-clock since the
    tile's first step started — 0.0 while it is still queued — and
    freezes at its terminal BuildDone.  ``remaining_seconds`` is the
    tile's OWN remaining work (compute seconds; the run-level RunEta
    stays the slot-aware wall clock, so in a parallel run the per-tile
    figures deliberately sum to more than the wall estimate) or None
    while no defensible basis exists — views show a dash, never a wild
    number, exactly as with RunEta.
    """

    rows: tuple = ()


@dataclass(frozen=True)
class RunDone(EngineEvent):
    """The whole build run ended."""

    done_count: int = 0
    error_count: int = 0
    cancelled: bool = False


@dataclass(frozen=True)
class SecretRequest(EngineEvent):
    """The engine asks the front end to service one secret-store operation.

    Emitted only while a front end brokers the platform secret store for
    the engine (o4_engine.secret_broker; under the packaged app the reply
    comes from the app's own Keychain, so the user-visible prompt and the
    access-control list belong to the signed application, not to an
    ad-hoc-signed engine binary).  The front end answers with a
    ``{"cmd": "secret_response", "request_id": ..., "ok": ...,
    "secret": ...}`` command; the engine blocks (bounded) until it
    arrives.

    ``operation``: "get" | "set" | "delete".  ``secret`` is only
    populated for "set" — the one direction a secret travels engine to
    front end, over the private stdio pipe the transport already owns.
    """

    request_id: int = 0
    operation: str = ""
    session_name: str = ""
    account: str = ""
    secret: str = ""


@dataclass(frozen=True)
class SignInResult(EngineEvent):
    """One provider-account sign-in (or sign-out) attempt finished.

    The completion half of the ``provider_sign_in`` / ``provider_sign_out``
    commands (docs/specs/swift-provider-signin-spec.md): both reply
    ``{"started": true}`` at once and do their work on a worker thread,
    because the work touches the secret store and a store operation made
    on the transport's own read loop can never be answered (see
    o4_engine.secret_broker's threading contract).

    ``ok`` False carries the user-safe failure text in ``error_text``
    (``O4_Authenticated_Sessions.LoginError``'s message verbatim, exactly
    what the Qt sign-in dialog displays).
    """

    session_name: str = ""
    ok: bool = False
    error_text: str = ""


@dataclass(frozen=True)
class AirportIndexReady(EngineEvent):
    """The Global Airports search index finished (re)building.

    The completion half of the ``airport_index`` command
    (docs/specs/airport-index-engine-command-spec.md): a stale index
    replies ``{"status": "building"}`` at once and the parse — hundreds
    of megabytes of ``apt.dat`` — runs on a worker thread, because a
    command handler runs on the transport's read loop and must never
    block it.

    ``path`` is the TSV cache the front end may now read
    (``O4_File_Names.airport_index_cache()``) and ``count`` the number of
    airports written.  On failure ``error`` carries the exception text,
    ``path`` is empty and ``count`` is 0.
    """

    path: str = ""
    count: int = 0
    error: str = ""


@dataclass(frozen=True)
class BoundaryAirportsReady(EngineEvent):
    """The boundary-airport PREFLIGHT finished (spec §C.2).

    The completion half of the ``boundary_airports`` command, which
    replies ``{"status": "started", "request_id": N}`` at once and works
    on a worker thread — a command handler runs on the transport's read
    loop and must never block it (the ``airport_index`` precedent).

    ``airports`` lists ONLY class-S airports — those whose AIRSIDE claim
    (apt.dat row 100 runways + row 110 pavement, buffered by
    ``law.emit.seam.ask_reach_m``) reaches a 1 degree cell this build is
    not building.  An airport whose groundside, inset box or DEM window
    crosses is class M: it is NOT listed, it never prompts, and its far
    side is read context-only (owner RULINGS 2026-09-18h).  Each entry::

        {"icao": str, "name": str, "home": [lat, lon],
         "neighbours": [[lat, lon], ...],   # COLD ones only
         "crossing_m": float}               # how far the claim reaches
                                            # past the line

    ``add_tiles`` is the COMPLETE, DEDUPLICATED set of cold neighbour
    cells needed by EVERY listed airport and not already in ``tiles``,
    sorted — so the dialog's default action ("build all the tiles the
    straddling airports need", owner RULINGS 2026-09-18i (2)) is ONE
    send of ``tiles + add_tiles``.

    ``airports == []`` means proceed straight to ``enqueue_build`` with
    no dialog.  ``remembered`` is the user's saved answer mapped to a
    policy (``""`` | ``"neighbour"`` | ``"skip"``, from the
    ``auto_patch_boundary`` app setting); non-empty means apply it
    without asking.  ``error`` carries the preflight's failure text, in
    which case the front end proceeds with ``boundary_policy=None``.

    ``default_choice`` is the policy the dialog PRESELECTS (its Return-key
    action): ``"neighbour"`` — build all the needed tiles (owner RULINGS
    2026-09-18i (2)).  Engine-owned so the two front ends cannot spell
    the default differently; it is NOT the unattended default, which
    stays skip.
    """

    request_id: int = 0
    airports: list = field(default_factory=list)
    add_tiles: list = field(default_factory=list)
    remembered: str = ""
    error: str = ""
    default_choice: str = "neighbour"


@dataclass(frozen=True)
class PackMissingArt(EngineEvent):
    """A scenery pack X-Plane will NOT load: its DSF declares definitions
    whose files are not installed (owner RULINGS 2026-10-06c, #433).

    Emitted by the object stage (``auto_patch.engine_v2``) before it reads
    or rewrites the pack's DSF, and again as the completion of an
    ``omit_missing_art`` command (which replies ``{"status": "started"}``
    at once and works on a worker thread).  ``state``:

    * ``"found"`` — the pack is named; nothing was changed.  The front end
      shows the owner-fixed warning and, ONLY when ``can_omit`` is true,
      the primary button that sends ``omit_missing_art`` with ``pack_root``,
      ``lat`` and ``lon``.  A missing TERRAIN definition is reported but
      cannot be omitted (its patches are the mesh): no primary button.
    * ``"omitted"`` — the DSF was written without the missing definitions
      and without the placements, polygons and segments that use them;
      the pristine DSF stays as ``<name>.dsf.anchor_bak``.
    * ``"failed"`` — the write was asked for and failed; ``error`` says why.
    * ``"none"`` — (command completion only) nothing is missing any more.

    ``kinds`` is ``{"object"|"polygon"|"network"|"terrain": n}``;
    ``total`` the missing definitions, ``uses`` the DSF rows that use
    them, ``first_paths`` up to five of them in declaration order.

    Additive to the protocol; ``Sources/SceneryKit/OrthoEngineClient.swift``
    matches this class name as a STRING LITERAL (renaming it breaks the
    app silently).
    """

    pack: str = ""
    pack_root: str = ""
    lat: int = 0
    lon: int = 0
    total: int = 0
    kinds: dict = field(default_factory=dict)
    uses: int = 0
    first_paths: list = field(default_factory=list)
    can_omit: bool = False
    state: str = "found"
    error: str = ""


@dataclass(frozen=True)
class PackOldForests(EngineEvent):
    """An airport pack whose DSF draws OLD FLAT (X-Plane 11) forests that
    have an X-Plane 12 3D equivalent (issue #1360).

    Emitted by the object stage (``auto_patch.forest_stage``) for a pack
    the build modifies, and again as the completion of a ``pack_forests``
    command (which replies ``{"status": "started"}`` at once and works on
    a worker thread).  ``state``:

    * ``"found"`` — nothing was changed.  The front end asks, once per
      pack, tile and set: **Update** sends ``pack_forests`` with
      ``action="update"``, **Never for this pack** with ``action="never"``,
      **Not now** sends nothing (the next build asks again).  Only when
      ``can_update``.
    * ``"upgraded"`` — the DSF now points at the 3D trees (``files`` lists
      what was rewritten; the pristine DSF stays as ``.anchor_bak``).  Also
      sent by a build for a pack the user already said Update for.
    * ``"undone"`` — (command) the original definitions are back.
    * ``"never"`` — (command) the answer is remembered; nothing written.
    * ``"failed"`` — ``error`` says why; the pack is as it was.
    * ``"none"`` — (command) nothing to do.

    ``total`` is the flat forest definitions, ``mapped`` those with a 3D
    equivalent (``uses`` their polygons, ``first_paths`` up to five),
    ``unmapped`` those without one (``first_unmapped``), which stay.

    Additive to the protocol; ``Sources/SceneryKit/OrthoEngineClient.swift``
    matches this class name as a STRING LITERAL (renaming it breaks the
    app silently).
    """

    pack: str = ""
    pack_root: str = ""
    lat: int = 0
    lon: int = 0
    total: int = 0
    mapped: int = 0
    uses: int = 0
    first_paths: list = field(default_factory=list)
    unmapped: int = 0
    first_unmapped: list = field(default_factory=list)
    can_update: bool = False
    files: list = field(default_factory=list)
    state: str = "found"
    error: str = ""


@dataclass(frozen=True)
class PackOptimise(EngineEvent):
    """An airport pack "Optimise pack" can lighten (issue #1707).

    Emitted by the object stage (``auto_patch.optimise_stage``) for a pack
    the build modifies, and again as the completion of a ``pack_optimise``
    command (which replies ``{"status": "started"}`` at once and works on
    a worker thread).  ``state``:

    * ``"found"`` — nothing was changed.  The front end asks, once per
      pack, tile and count: **Optimise** sends ``pack_optimise`` with
      ``action="update"``, **Never for this pack** with
      ``action="never"``, **Not now** sends nothing (the next build asks
      again).  Only when ``can_optimise``.
    * ``"optimised"`` — the DSF now carries the recipe (``files`` lists
      what was rewritten; the pristine DSF stays as ``.anchor_bak``, and
      every later write re-applies it).  Also sent by a build for a pack
      the user already said Optimise for.
    * ``"undone"`` — (command) the original placements are back.
    * ``"never"`` — (command) the answer is remembered; nothing written.
    * ``"ask"`` — (command ``action="ask"``, capability
      ``pack_optimise_ask``: the pack row's Optimise) the question again,
      asked every time, ``chosen`` ticked as the pack's current choice.
    * ``"failed"`` — ``error`` says why; the pack is as it was.
    * ``"none"`` — (command) nothing to do.

    ``dedupe`` is the duplicate placements the recipe drops, ``swapped``
    (protocol 1.33) the placements it swaps for X-Plane's lighter library
    vehicles and ground equipment; ``est_tris_before`` /
    ``est_tris_after`` the triangles the pack's own objects draw on the
    tile without and with it.  ``steps`` (capability
    ``pack_optimise_steps``) is one ``{"key", "count", "tris", "mb"}``
    per step the recipe has work for (``pack_optimise.impact``) — the
    question's checkboxes — and ``chosen`` the steps remembered for the
    pack (the boxes checked; every step when the user never chose).

    Additive to the protocol; ``Sources/SceneryKit/OrthoEngineClient.swift``
    matches this class name as a STRING LITERAL (renaming it breaks the
    app silently).
    """

    pack: str = ""
    pack_root: str = ""
    lat: int = 0
    lon: int = 0
    dedupe: int = 0
    est_tris_before: int = 0
    est_tris_after: int = 0
    can_optimise: bool = False
    swapped: int = 0
    steps: list = field(default_factory=list)
    chosen: list = field(default_factory=list)
    files: list = field(default_factory=list)
    state: str = "found"
    error: str = ""


@dataclass(frozen=True)
class PackAdjust(EngineEvent):
    """An airport pack's ADJUSTMENTS (issue #1916): every change the app
    makes or offers to make to a pack it modifies, as ONE question.

    Emitted by the object stage (``auto_patch.adjust_stage``) for a pack
    the build modifies when a row still needs the user's answer, and as
    the completion of a ``pack_adjust`` command (capability
    ``pack_adjust``; it replies ``{"status": "started"}`` at once).
    ``items`` is one ``{"key", "count", "uses", "automatic", "checked",
    "first_paths"}`` per adjustment that applies: ``"trees"`` (``count``
    old flat forest definitions with an X-Plane 12 3D equivalent),
    ``"drapes"`` (``count`` draped photo definitions over the airport,
    ``uses`` their polygons), ``"ground"`` (#1962: large draped ground
    textures over the airport), ``"generic"`` (#2085: stock X-Plane
    land-class ground ANY overlay pack drapes over the tile; the row adds
    ``hectares``) — each a checkbox, ticked when the
    question opens as ``checked`` says (``ground`` is not) — and
    ``"flatten"`` (``automatic``: the apt.dat's ``1302 flatten 1`` is
    removed on every write; listed, never a choice).  ``"terrain"``
    (RULINGS 2026-11-13i) opens ticked since owner 2026-11-15T13:12Z.
    ``state``:

    * ``"found"`` — (build) ask, once per pack and tile: **Apply** sends
      ``pack_adjust`` with ``action="update"``, ``items`` the rows left
      checked and ``shown`` every row shown; **Never for this pack**
      ``action="never"`` with ``shown``; **Not now** sends nothing.
    * ``"ask"`` — (command ``action="ask"``) the report: the same rows.
    * ``"adjust"`` — (command ``action="adjust"``, capability
      ``pack_adjust_edit``: the pack row's Adjust…) every row that applies,
      answered or not, ``checked`` as the pack is now, each with
      ``applied`` (the live file carries it) and ``rebuild`` (the tile's
      mesh reads it: ``terrain``); ``steps`` the "Optimise pack" steps
      with work (``PackOptimise.steps`` rows plus ``checked``: the live
      recipe carries it).  **Apply** sends ``pack_adjust`` with
      ``action="change"``, ``items`` the rows left checked, ``shown``
      every row shown and ``steps`` the steps left checked; only what
      differs is written (``auto_patch.adjust_edit``).  The ``terrain``
      row carries ``objects`` (capability ``pack_terrain_objects``, #2272):
      every terrain object the last build recognised, ``{"path",
      "hideable", "hidden"}``; Apply also sends ``objects`` (path ->
      hidden), the user's per-object override.  Beside it (capability
      ``pack_terrain_all``, RULINGS 2026-11-25l) the row ``"terrain_all"``
      (``count`` the objects listed, ``rebuild``): hide EVERY terrain
      object the build recognised, matched by our elevation or not; its
      tick also answers ``terrain`` (the app ticks that row with it, and
      while it is ticked the per-object ticks are not the user's to move).
    * ``"applied"`` / ``"never"`` / ``"undone"`` / ``"none"`` /
      ``"failed"`` (``error`` says why) — a command's outcome; ``files``
      lists what was rewritten; ``rebuild`` says the answer changed what
      the tile's mesh reads (the terrain objects) — the app rebuilds the
      tile, or, during a run, the engine keeps the debt
      (``o4_engine.tile_rebuild_pending``).
    * ``"pending"`` — after a run that was not cancelled: ``items`` the
      tiles a pack answer still owes a rebuild, one ``{"tile", "lat",
      "lon", "pack", "change", "id"}`` each; both apps rebuild them once
      per ``id``.  The rebuild's ``BuildDone.notes`` carries
      ``rebuilt_to_match`` ("Tile X was built to match: terrain objects
      hidden in …").

    Additive to the protocol; ``Sources/SceneryKit/OrthoEngineClient.swift``
    matches this class name as a STRING LITERAL (renaming it breaks the
    app silently).
    """

    pack: str = ""
    pack_root: str = ""
    lat: int = 0
    lon: int = 0
    items: list = field(default_factory=list)
    files: list = field(default_factory=list)
    state: str = "found"
    error: str = ""
    steps: list = field(default_factory=list)
    rebuild: bool = False


@dataclass(frozen=True)
class PackReadOnly(EngineEvent):
    """An airport pack whose folders are READ-ONLY (as it was downloaded),
    so the build cannot adjust it (issue #2174, RULINGS 2026-11-19d).

    Emitted by the object stage (``auto_patch_v2.airport.pack_readonly.
    gate``) before it writes the pack — the pack's writes then PAUSE in
    that tile's build until the answer — and as the completion of a
    ``pack_readonly`` command (capability ``pack_readonly``; it replies
    ``{"status": "started"}`` at once).  ``state``:

    * ``"found"`` — (build) ask once per pack: **Make writable** sends
      ``pack_readonly`` with ``action="writable"``, **Not now** with
      ``action="not_now"`` (the paused writes leave the pack as it is;
      the tile's row under Modified airports reads "read-only — not
      adjusted" with Ask again).
    * ``"ask"`` — (command ``action="ask"``, the row's Ask again) the
      same question, asked every time.
    * ``"writable"`` — the engine added the owner's write permission to
      the pack's folders and files (``changed`` paths); a paused build's
      writes go on.  ``rebuild``: no build was waiting on the pack — the
      app rebuilds tile ``lat``/``lon`` so it is adjusted.
    * ``"not_now"`` / ``"none"`` (writable already) / ``"failed"``
      (``error`` says why) — a command's outcome.

    ``folders`` are the read-only folders, inside the pack (named first),
    at most eight.

    Additive to the protocol; ``Sources/SceneryKit/OrthoEngineClient.swift``
    matches this class name as a STRING LITERAL (renaming it breaks the
    app silently).
    """

    pack: str = ""
    pack_root: str = ""
    lat: int = 0
    lon: int = 0
    folders: list = field(default_factory=list)
    changed: int = 0
    rebuild: bool = False
    state: str = "found"
    error: str = ""


@dataclass(frozen=True)
class GatewayAirports(EngineEvent):
    """Global Airports entries X-Plane flattens, and Gateway packs with a
    newer version (issue #1989; capability ``gateway_airports``).

    Emitted by the build (``auto_patch.gateway_stage``) for the tile's
    graded airports, and as the completion of a ``gateway_airports``
    command (it replies ``{"status": "started"}`` at once).  ``items`` is
    one ``{"icao", "name", "reason", "installed_id", "latest_id",
    "pack"}`` per airport: ``reason`` ``"flatten"`` (its Global Airports
    entry carries ``1302 flatten 1``), ``"update"`` (the Gateway pack the
    app installed has a newer Gateway version) or, in an outcome,
    ``"installed"``.  ``state``:

    * ``"found"`` — (build) ask once per tile and row set, every row
      checked: **Install** sends ``gateway_airports`` with
      ``action="install"``, ``items`` the ICAOs left checked and
      ``shown`` every ICAO shown; **Never for these airports**
      ``action="never"`` with ``shown``; **Not now** ``action="later"``
      with ``shown`` (a patch waiting on the answer goes on, #2212).
    * ``"ask"`` — (command ``action="ask"``) the report: the same rows.
    * ``"installed"`` / ``"never"`` / ``"undone"`` / ``"none"`` /
      ``"failed"`` (``error`` says why) — a command's outcome; ``files``
      lists the packs installed or the files restored.

    Additive to the protocol; ``Sources/SceneryKit/OrthoEngineClient.swift``
    matches this class name as a STRING LITERAL (renaming it breaks the
    app silently).
    """

    lat: int = 0
    lon: int = 0
    items: list = field(default_factory=list)
    files: list = field(default_factory=list)
    state: str = "found"
    error: str = ""


@dataclass(frozen=True)
class PackOverlaps(EngineEvent):
    """Large structures two installed packs both draw near an airport,
    and which pack keeps them (issue #2145; capability ``pack_overlaps``;
    ``auto_patch.overlap_stage``).

    Emitted by the build once a tile is built, and as the completion of a
    ``pack_overlaps`` command (it replies ``{"status": "started"}`` at
    once).  ``items`` is one ``{"key", "packs": [a, b], "airport",
    "default", "winner", "count", "rows": [n_a, n_b], "summary"}`` per
    pack pair: ``default`` the airport pack (the picker's pre-selection),
    ``winner`` the remembered answer (``""`` none, ``"both"`` keep both).
    A row with ``"kind": "duplicate"`` (RULINGS 17s, ``auto_patch.
    duplicate_stage``) is two packs defining the same airport, ``packs``
    upper first by ``scenery_packs.ini``, ``lower`` the pack offered to
    be disabled: its ``winner`` is ``"disable"`` (that pack's ini row is
    marked ``SCENERY_PACK_DISABLED``; X-Plane must restart), ``"keep"``
    (never asked again) or ``""``; ``lower == ""`` is a report (a pack
    the ini does not list), never answered.  A row with ``"kind":
    "drapes"`` (RULINGS 2026-11-19h, ``auto_patch.drape_overlap_stage``)
    is ``lower``'s draped polygons inside the custom airport of
    ``default`` (the airport pack): ``winner`` the airport pack hides
    them, ``"both"`` keeps them.

    The condensed question (capability ``pack_overlaps_default``, #2190):
    every row's ``prefer`` / ``keep`` is the ``winner`` "Prefer the
    airports" / "Keep everything" gives it (``""``: that answer cannot
    decide the pair -- two airport packs -- so it is still asked);
    ``default`` is the answer stored for all tiles (``"prefer_airports"``,
    ``"keep_all"``, ``""`` none), which ``pack_overlaps`` ``default`` sets.
    With one stored, a build answers the rows it decides itself and asks
    only about the rest.  ``state``:

    * ``"found"`` — (build) ask, one picker per pair: **Apply** sends
      ``pack_overlaps`` with ``action="choose"`` and ``items``
      ``[{"key", "winner"}]``; **Not now** sends nothing.
    * ``"ask"`` — (command ``action="ask"``) the report: the same rows.
    * ``"chosen"`` / ``"undone"`` / ``"failed"`` (``error`` says why) — a
      command's outcome; ``files`` lists the pack DSFs rewritten.

    Additive to the protocol; ``Sources/SceneryKit/OrthoEngineClient.swift``
    matches this class name as a STRING LITERAL (renaming it breaks the
    app silently).
    """

    lat: int = 0
    lon: int = 0
    items: list = field(default_factory=list)
    files: list = field(default_factory=list)
    state: str = "found"
    error: str = ""
    default: str = ""


@dataclass(frozen=True)
class PackPackage(EngineEvent):
    """A package an installed airport pack ships in its ``XPTerrainBuilder``
    folder, applied when a tile holding the airport built (RULINGS
    2026-11-11m (4); capability ``pack_packages``; ``tile_bundle.
    pack_shipped``).  Emitted at the start of the tile's vector step.
    ``state``:

    * ``"applied"`` — the build uses it: a notice, ``text`` "Using
      <pack>'s XPTerrainBuilder data for <ICAO>";
    * ``"fallback"`` — the installed pack is not the version the package
      was made for: the airport is processed as usual (noticed once per
      package);
    * ``"conflict"`` — the package's patch is newer than the user's own,
      which is kept: the app opens the install sheet on ``path`` once
      (the "Keep my patch" / "Back up mine and use the package's"
      question, RULINGS 2026-11-11l (3)).

    Additive to the protocol; ``Sources/SceneryKit/OrthoEngineClient.swift``
    matches this class name as a STRING LITERAL (renaming it breaks the
    app silently).
    """

    pack: str = ""
    pack_root: str = ""
    path: str = ""
    icao: str = ""
    state: str = "applied"
    text: str = ""
    lat: int = 0
    lon: int = 0


@dataclass(frozen=True)
class PackObjectsReady(EngineEvent):
    """The completion half of the ``pack_objects`` command (protocol 1.12,
    patch-editor spec §2 and §5): the command replies
    ``{"status": "started"}`` and the pack is read on a worker thread,
    because a command handler runs on the transport's read loop.

    ``request`` is the ``id`` of the command it answers; ``result`` is the
    §2 reply (``models``, ``placements``, ``facades``, ``missing``) or
    ``None``, with ``error`` the failure sentence.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    request: Any = None
    result: Any = None
    error: str = ""


@dataclass(frozen=True)
class LibraryReady(EngineEvent):
    """The completion half of the Library commands (#824:
    ``library_scan``, ``cache_sizes``, ``free_cache``, ``library_delete``,
    #1699's ``library_export_bundle`` / ``library_import_bundle``, and the
    patch library's ``library_check`` … ``library_signout``,
    ``o4_engine.library.PATCH_LIBRARY_COMMANDS``, and the map's
    ``tile_staleness``, #1958): each replies
    ``{"status": "started"}`` and does its work on a worker thread.

    ``request`` is the ``id`` of the command it answers, ``command`` its
    name; ``result`` is the command's return value or ``None``, with
    ``error`` the failure sentence.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    request: Any = None
    command: str = ""
    result: Any = None
    error: str = ""


@dataclass(frozen=True)
class PlanEstimateReady(EngineEvent):
    """The completion half of the ``plan_estimate`` command (protocol
    1.15, #820): the command replies ``{"status": "started"}`` and the
    estimate runs on a worker thread (``o4_engine.plan_estimate``).

    ``request`` is the ``id`` of the command it answers; ``result`` is
    the estimate (``tiles``, ``total``, ``free_gb``, ``cache_free_gb``,
    ``verdict``, ``reason``; every figure a ``[lo, hi]`` range) or
    ``None``, with ``error`` the failure sentence.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    request: Any = None
    result: Any = None
    error: str = ""


@dataclass(frozen=True)
class ImageryFreshnessReady(EngineEvent):
    """The completion half of the ``imagery_freshness`` command (protocol
    1.27, #1666): whether a built tile's provider still serves the imagery
    the tile was made from (``O4_Imagery_Freshness.tile_freshness``).

    ``request`` is the ``id`` of the command it answers; ``result`` is
    ``{"status", "label", "detail"}`` (``status`` one of ``up_to_date``,
    ``newer``, ``unknown``, ``not_checked``; plus ``sampled``, ``changed``
    and ``checked_at`` when samples were judged) or ``None``, with
    ``error`` the failure sentence.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    request: Any = None
    result: Any = None
    error: str = ""


@dataclass(frozen=True)
class BuildAirportsReady(EngineEvent):
    """The completion half of the ``build_airports`` command (protocol
    1.18, #818): what airport grading and object fitting will do for the
    tiles about to be built (``o4_engine.build_airports``).

    ``airports``: one entry per airport the build grades::

        {"icao": str, "name": str,          # name "" when not indexed
         "ruleset": "FAA" | "ICAO", "tile": [lat, lon],
         "estimate_s": [low, high]}         # a range, never one number

    ``packs``: the enabled custom airport packs with an airport in the
    tiles and 3-D objects of their own —
    ``{"name", "path", "airports": [icao, ...], "objects": int}``.
    ``total_s`` is ``[low, high]`` summed over ``airports``.
    ``custom_patches``: the ICAOs a custom patch covers in the tiles;
    ``fit_buildings``: whether the next build fits ("Fit custom airport
    buildings" — off on a tile a custom patch is new to); ``fit_confirm``:
    the question both apps ask before that switch is turned on, "" when
    there is no custom patch (owner RULINGS 2026-11-18l, #2172).
    ``fit_airports`` (#2182, capability ``airport_fit``): the switch PER
    AIRPORT, one row per airport whose pack may be fitted —
    ``{"icao", "tile": [lat, lon], "fit": bool, "custom_patch": bool,
    "confirm": str}``; the ``set_airport_fit`` command changes one.
    ``custom_patch_use`` (#2179, capability ``custom_patch_use``): one
    picker row per airport of the tiles with a hand-made custom patch —
    ``{"icao", "tile": [lat, lon], "files": [str], "use": "as_made" |
    "auto_patch", "chosen": bool, "warning": str}``; the
    ``custom_patch_use`` command changes one.  ``request``
    is the ``id`` of the command it answers; ``error`` the failure text.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    request: Any = None
    airports: list = field(default_factory=list)
    packs: list = field(default_factory=list)
    total_s: list = field(default_factory=list)
    custom_patches: list = field(default_factory=list)
    fit_buildings: Any = None
    fit_confirm: str = ""
    fit_airports: list = field(default_factory=list)
    custom_patch_use: list = field(default_factory=list)
    error: str = ""


@dataclass(frozen=True)
class ImagerySourceStatus(EngineEvent):
    """One imagery source's launch-time liveness (protocol 1.19, #1345):
    the completion of ``imagery_source_status``, one event per source
    (``O4_Imagery_Sources.check_status``).

    ``status`` is ``online``, ``offline`` or ``unknown``; a front end
    disables an ``offline`` source, shows it as "<name> (offline)" and
    ``reason`` as its tooltip, and keeps an ``unknown`` one enabled.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    code: str = ""
    status: str = "unknown"
    reason: str = ""


@dataclass(frozen=True)
class ImageryFollowStatus(EngineEvent):
    """The follow job's state (#1992 P3b, ``o4_engine.imagery_follow``):
    emitted every ~2 s while it runs, at once on a change, and once with
    ``state="stopped"`` when it ends.

    ``state``: ``starting``, ``waiting`` (X-Plane or its Web API not
    answering), ``following``, ``paused`` (a build runs, or offline;
    ``reason`` says which, ready to show), ``stopped``, ``error``.
    ``lat``/``lon``/``speed_ms``/``track_deg``: the camera and its motion
    measured from position deltas.  ``queued`` fetches due or upcoming,
    ``in_flight`` running, ``slots`` allowed now (1 unless the buffer is
    depleting), ``buffer_s`` the queue's tightest slack (-1: nothing
    queued).  ``sharp`` textures at full resolution of ``textures``;
    ``landed``, ``late``, ``failed``, ``bytes_landed`` this session;
    ``flight_loads`` Web API id resets (a flight load), ``jumps`` camera
    jumps, ``reloads`` scenery reloads the job OFFERED the user after a
    spawn or jump whose imagery missed the flight-start window (#1992 P5);
    ``reload_offer`` the offer pending (``o4_engine.reload_offer.CODES``,
    "" none): the apps show "Reload scenery", and X-Plane reloads only
    when the user clicks it (owner 2026-11-12T14:34Z).

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    state: str = "starting"
    reason: str = ""
    xplane: bool = False
    lat: float = 0.0
    lon: float = 0.0
    speed_ms: float = 0.0
    track_deg: float = 0.0
    queued: int = 0
    in_flight: int = 0
    slots: int = 1
    buffer_s: float = -1.0
    sharp: int = 0
    textures: int = 0
    landed: int = 0
    late: int = 0
    failed: int = 0
    bytes_landed: int = 0
    flight_loads: int = 0
    jumps: int = 0
    reloads: int = 0
    reload_offer: str = ""


@dataclass(frozen=True)
class WorldStatus(EngineEvent):
    """The World pack's state (flight manager / World spec §5.3,
    capability ``world_pack``, ``o4_engine.world_commands``): emitted when
    the pack changes (a publish, a region switch, a tile given back) and,
    once build-ahead runs (W2), every ~2 s.

    ``state``: ``off`` (no World pack), ``idle``, ``following``,
    ``building``, ``paused``, ``error``; ``reason`` one sentence, ready to
    show.  ``installed``: the pack and its ``scenery_packs.ini`` row exist;
    ``seen_by_xplane``: this X-Plane session listed it (``None``: unknown);
    ``restart_needed``: installed while X-Plane runs without it.
    ``tiles``: ``{placeholder, drape, full, staged}`` counts;
    ``queue`` jobs waiting; ``building`` rows ``[tile, kind, step,
    remaining_s]``; ``jobs`` build-ahead's tiles in track mode,
    ``[[lat, lon], "ahead", kind, state]`` (``FlightStatus.jobs``' shape:
    the Fly map draws them in free flight); ``loaded`` tiles X-Plane loaded this session (the
    ``Log.txt`` witness); ``last_swap`` ``[tile, kind, utc]``; ``slots``,
    ``frame_ms``, ``governor`` (``ok``, ``reduced``) the CPU share (W2);
    ``bytes`` the pack's size.  ``here``: the aircraft's own tile while
    build-ahead runs (``world_job.WorldJob.here`` with
    ``fly_here.describe``'s ``airport``, ``squares``, ``sharp`` and
    ``reload_offer``; None before a position): the Fly pane's "Preparing
    imagery at ..." with no plan (#2020).

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    state: str = "off"
    reason: str = ""
    installed: bool = False
    seen_by_xplane: Optional[bool] = None
    restart_needed: bool = False
    tiles: Any = None
    queue: int = 0
    building: tuple = ()
    jobs: tuple = ()
    loaded: tuple = ()
    last_swap: tuple = ()
    slots: int = 0
    frame_ms: float = 0.0
    governor: str = "ok"
    bytes: int = 0
    here: Any = None


@dataclass(frozen=True)
class WorldTilesWaiting(EngineEvent):
    """The built tiles not yet in the World pack, and the ones that went in
    over a tile X-Plane loaded (#2175, RULINGS 2026-11-19e; capability
    ``world_tiles_waiting``): emitted by ``world_staged_sweep`` whenever
    either list changes, an empty pair clearing the notes.

    ``waiting``: tile names (``+41-088``) staged while X-Plane loads them
    (they go in within seconds of X-Plane closing their files); the tile
    pane says "+41-088 is waiting for X-Plane to finish loading it".
    ``reload``: tile names swapped in over a version X-Plane loaded this
    session while the "tiles" reload offer stands
    (``o4_engine.reload_offer``); the tile pane offers "Reload scenery".
    ``failed`` (#2226, additive): the built tiles that did NOT go into
    the World pack (``o4_engine.world_publish_failed``), one
    ``BuildDone.warnings``-shaped entry each plus ``tile`` and ``utc``,
    until the tile's next publish succeeds; the tile pane shows it and
    each app raises it once in a run report.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    waiting: tuple = ()
    reload: tuple = ()
    failed: tuple = ()


@dataclass(frozen=True)
class WorldReady(EngineEvent):
    """The completion half of ``world_regions_set`` (and, phase M,
    ``world_migrate``): the command replies ``{"status": "started"}`` and
    the work runs on a worker thread.  ``request`` is the command's ``id``;
    ``result`` its counts or ``None``, with ``error`` the failure sentence.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    request: Any = None
    result: Any = None
    error: str = ""


@dataclass(frozen=True)
class ImageryCoresProgress(EngineEvent):
    """One tile's airport cores sharpening in the background (#2039,
    capability ``imagery_core_rows``, ``o4_engine.imagery_core_rows``):
    after a build in on-demand mode, a World publish, a flight's kept
    endpoints or an adopt.  Both apps show it as the tile's row in the
    Build view's Activity list (``O4_Imagery_OnDemand_Text.cores_row_status``).

    ``state``: ``active`` while it runs (once at the start, then once per
    finished square), then ``done``, ``error`` (``failed`` squares) or
    ``stopped`` (the user's ``imagery_cores_stop``, or left for a build);
    ``done`` of ``total`` squares landed.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    lat: int = 0
    lon: int = 0
    state: str = "active"
    done: int = 0
    failed: int = 0
    total: int = 0


@dataclass(frozen=True)
class WorldMigrateProgress(EngineEvent):
    """How far a running ``world_migrate`` is (owner 2026-11-11T15:32Z:
    "show a progress bar and count as we run through their existing
    tiles"): ``phase`` ``measure`` (the dry run: each pack read),
    ``sample`` (its timed sample), ``adopt`` (the journalled tiles read
    for adopting again; owner 2026-11-12T19:08Z: a count for every
    phase) or ``move`` (the migration); ``done`` of ``total`` tiles of
    that phase; ``tile`` the pack in hand.  At most ~5 a second; the last
    of each phase has ``done == total``.
    ``o4_engine.world_migrate._count_events``.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    phase: str = ""
    done: int = 0
    total: int = 0
    tile: str = ""


@dataclass(frozen=True)
class FlightStatus(EngineEvent):
    """The active flight's state (flight manager / World spec §5.3,
    capability ``flight_manager``, ``o4_engine.flight_job_run``): every
    ~2 s while a flight runs and at once on a change.

    ``flight`` the record's id; ``state`` ``preparing`` ``ready``
    ``flying`` ``arrived`` ``closed`` ``error``; ``phase`` ``parked``
    ``taxi`` ``airborne`` ``approach`` ``landed`` (empty while X-Plane is
    not read); ``ready`` every readiness row done (10g: the flight always
    waits for it); ``countdown_s`` seconds until ready (None: no
    defensible figure, the views show a dash); ``reason`` one sentence
    ready to show; ``items`` the readiness rows ``[key, state, eta_s,
    detail]`` (§6.2); ``jobs`` rows ``[tile, role, kind, state,
    remaining_s, margin_s]`` (``tile`` ``[lat, lon]``); ``route_km``,
    ``done_km``, ``eta_s`` (to landing); ``late`` and ``shed`` tile names;
    ``reload`` ``""``, ``ground_pending``, ``offered``, ``scheduled``,
    ``sent``; ``diverted_to`` the diversion airport (``flight_divert``,
    lane F2); ``waivable`` the en-route tiles that need the internet and
    may be left to X-Plane's own scenery (``flight_update
    {waive_offline: true}``, RULINGS 2026-11-10k Q3); ``choices`` one row
    per departure or destination on a mesh this app did not build (#2025,
    ``flight_adopted.choice_row``: ``tile``, ``role``, ``icao``,
    ``origin``, ``built_by``, ``patched`` yes/no/unknown,
    ``upgrade_estimate_s``, ``choice`` ``""`` until ``flight_choose``).

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    flight: str = ""
    state: str = "preparing"
    phase: str = ""
    ready: bool = False
    countdown_s: Optional[float] = None
    reason: str = ""
    items: tuple = ()
    jobs: tuple = ()
    route_km: float = 0.0
    done_km: float = 0.0
    eta_s: Optional[float] = None
    late: tuple = ()
    shed: tuple = ()
    reload: str = ""
    diverted_to: str = ""
    waivable: tuple = ()
    choices: tuple = ()


@dataclass(frozen=True)
class FlightNotice(EngineEvent):
    """One notice of the active flight (flight manager / World spec §5.3;
    lane F2, capability ``flight_notices``): posted once, and each app
    shows it as a system notification (Mac ``UNUserNotificationCenter``,
    Qt ``QSystemTrayIcon``) unless the user turned flight notifications
    off.  ``code`` (``ready``, ``destination_ready``, ``diversion_ready``,
    ``reload_announced``, ``offline``, ... -- ``o4_engine.flight_notices.
    CODES``), ``title`` and ``text`` ready to show, ``severity`` ``info``
    or ``warning``.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    flight: str = ""
    code: str = ""
    title: str = ""
    text: str = ""
    severity: str = "info"


@dataclass(frozen=True)
class FlightReady(EngineEvent):
    """The completion half of an async flight command
    (``flight_plan_simbrief``; capability ``flight_manager``): the command
    replies ``{"status": "started"}`` and the work runs on a worker
    thread.  ``request`` is the command's ``id``; ``result`` its answer
    (``flight_plan_simbrief``: the plan, ``flight_plan_read``'s shape) or
    ``None``, with ``error`` the failure sentence.

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    request: Any = None
    result: Any = None
    error: str = ""


@dataclass(frozen=True)
class AircraftPosition(EngineEvent):
    """X-Plane's aircraft, once a second while ``aircraft_watch`` is on
    (spec flight-manager-and-world-20261110 §5.3; #2001; capability
    ``aircraft_position``): the Fly map's aircraft and track.

    ``lat``/``lon`` degrees, ``alt_m`` above sea level, ``track_deg``
    true track over the ground (from position deltas; the heading while
    the aircraft stands still), ``speed_ms`` groundspeed, ``on_ground``
    (under 3 m above the ground), ``paused`` (the sim is paused).

    ``Sources/SceneryKit/OrthoEngineClient.swift`` matches this class name
    as a STRING LITERAL (renaming it breaks the app silently).
    """

    lat: float = 0.0
    lon: float = 0.0
    alt_m: float = 0.0
    track_deg: float = 0.0
    speed_ms: float = 0.0
    on_ground: bool = False
    paused: bool = False


@dataclass(frozen=True)
class Error(EngineEvent):
    """A non-tile-scoped engine error.  ``fatal`` ends the session."""

    fatal: bool = False
    text: str = ""
