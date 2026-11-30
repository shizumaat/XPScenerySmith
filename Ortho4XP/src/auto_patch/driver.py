"""Auto-generate runway slope patches from CIFP/AIRAC aeronautical data.

This module parses ARINC 424 (CIFP) data files to extract precise runway
threshold elevations and coordinates, then generates .patch.osm files that
provide accurate runway slope profiles. These auto-patches replace the
default polynomial-fit altitude model with authoritative aeronautical data.

Auto-generated patches are named {ICAO}_auto.patch.osm and are given lower
priority than user-provided manual patches.
"""
from __future__ import annotations

import os
import re
from math import cos, sin, pi, sqrt, floor, atan2, acos

from shapely import geometry as shp_geom
from shapely import ops as shp_ops
from shapely.errors import GEOSException, TopologicalError

from . import engine_v2 as _engine_v2
from auto_patch_v2.airport import pool as _v2_pool
from . import selection as _SELECTION

# Driver harness tuple — covers expected runtime failure modes for a
# per-airport pass.  Specifically OMITS NameError / AttributeError /
# ImportError so typos and broken imports propagate immediately
# rather than being silently logged and skipped.
_DRIVER_EXC = (OSError, ValueError, TypeError, KeyError,
               IndexError, RuntimeError,
               GEOSException, TopologicalError)


class AutoPatchBuildFailure(RuntimeError):
    """One or more airports in this tile did not produce a patch.

    THE SILENT TILE-DEATH CLASS (H1, docs/POSTMORTEM-20260831.md Task C):
    on 2026-08-30 an app tile build of +30+031 lost a worker between
    ``build_airport_pavement``'s phase-time write and ``layout.to_osm``.
    The failure was LOGGED and then dropped — ``generate_auto_patches``
    returned normally, ``run_auto_patch_generation`` discarded its
    return value, the tile step meshed the STALE patch already on disk
    and exited 0.  The owner flew Aug-29 geometry believing it was the
    day's build.

    A per-airport failure is therefore never dropped: it is named, the
    airport's files on disk are set aside, and this is raised.  Since
    owner RULINGS 2026-10-12a the tile step builds the tile WITHOUT those
    airports and warns (``O4_Unpatched_Airports``); it still stops in
    strict mode, for the whole-tile ``config`` record, and when a stale
    file could not be set aside.  ``failures`` is the ordered list of
    ``{"icao", "stage", "error"}`` records that caused it; ``stage`` is
    one of ``build`` / ``write`` / ``worker`` / ``missing`` /
    ``manifest`` / ``config``.

    ``config`` is the whole-tile variant (``icao`` is ``"*"``): raised by
    ``O4_Vector_Map.run_auto_patch_generation`` when auto-patch is enabled
    and no CIFP directory resolves, which used to be a loud warning
    followed by an exit-0 tile whose every airport draped over the raw
    DEM (beta plan §1 B2).
    """

    def __init__(self, failures: list, stale_left=()):
        self.failures = list(failures)
        #: files of a failed airport that could NOT be set aside — while
        #: any is left, the tile must not be built (RULINGS 2026-10-12a (2))
        self.stale_left = list(stale_left)
        super().__init__(describe_auto_patch_failures(self.failures))


# ── STALE ROAD DATA: ONE CAUSE, ONE LINE, APP WORDING (issue #24) ─────
# ``auto_patch_v2.airport.load`` refuses a PRESENT road feed whose
# ``o4_tag_schema`` is superseded or absent, and names the harness's
# ``build_airport.py <ICAO> --refresh-data osm_layers`` — a developer
# command an app user does not have.  Worse, the refusal is raised
# INSIDE each airport's worker, so tile +46+006 printed ELEVEN aborts
# (LSGG, LSGB, LFLI, LFSP, LSGL, LSGN, LSGP, LSGY, LSMP, LSTO, LSTR)
# and eleven ``AutoPatchFailed`` events for ONE stale file — the
# neighbour tile's ``+46+007_big_roads.osm.bz2`` (app engine 1.50.1796,
# RULINGS 2026-09-18d (1), which left "app-facing refusal copy,
# one-cause-one-line abort narration" owed).
#
# ``O4_Vector_Map.ensure_auto_patch_road_feeds`` already re-derives every
# stale feed in the reader's 3x3 x 2-feed square through its one
# production writer before this function runs.  What it CANNOT do is
# succeed offline, so it now hands back the feeds still stale after the
# attempt and the tile says so ONCE, here, before a single worker is
# launched.  ``load.py`` keeps its developer copy: it is the harness /
# replay gate, and the app never reaches it once this fires first.
STALE_ROAD_FEED_AIRPORT_ERROR = (
    "not built — the OSM road data for this area is out of date "
    "(see the notice above)")


def stale_road_feed_notice(stale_feeds) -> str:
    """THE tile-level line for road caches that are out of date and
    could not be refreshed.  One line per CAUSE, not per airport.

    ``stale_feeds`` is the ``(lat, lon, feed, path)`` sequence
    :func:`O4_Vector_Map.ensure_auto_patch_road_feeds` reports as STILL
    not schema-current after it tried to re-derive them.  Empty (the
    normal case) returns ``""`` and nothing is printed.
    """
    files = []
    for entry in stale_feeds:
        path = entry[3] if len(entry) > 3 else None
        files.append(os.path.basename(path) if path
                     else "{:+03d}{:+04d}_{}".format(entry[0], entry[1],
                                                     entry[2]))
    if not files:
        return ""
    return (
        "Auto-patch: the cached OSM road data this tile reads is out of "
        "date and could not be refreshed ({}). Connect to the internet "
        "and build this tile again, or rebuild the area's OSM extract; "
        "until then no airport on this tile is patched.".format(
            ", ".join(files)))


def _fail_build_tasks(failures: list, patch_dir: str) -> None:
    """NAME every failure on the engine log and on the JSONL protocol —
    one ``AutoPatchFailed`` event per airport, never a bare print (the
    app's client matches the event name as a string literal) — SET ASIDE
    what each failed airport still has on disk, then raise.

    ONE spelling, shared by the per-airport build/manifest failures
    ``_run_build_tasks`` collects and the stale-road-feed refusal, so
    both narrate identically.  Always raises: whether the tile is built
    WITHOUT these airports or stops is the tile step's decision
    (``O4_Unpatched_Airports.may_continue``, owner RULINGS 2026-10-12a),
    and the set-aside here is what makes continuing lawful — the stale
    patch H1 saw meshed is no longer under a name any reader looks for.
    """
    import O4_Unpatched_Airports as UNPATCHED

    stale_left = []
    for failure in failures:
        UI.lvprint(0, "   Auto-patch: FAILED", failure["icao"],
                   "(" + failure["stage"] + "):", failure["error"])
        # ``code`` / ``params`` (O4_Tile_Failures, #562): the cause the
        # worker could name from the exception's class; the stage
        # decides for a record that carries none.
        UI.auto_patch_failed(failure["icao"], failure["stage"],
                             failure["error"],
                             code=failure.get("code") or "",
                             params=failure.get("params") or {})
        moved, left = UNPATCHED.set_aside_unbuilt(patch_dir, failure["icao"])
        if moved:
            UI.lvprint(0, "   Auto-patch:", failure["icao"],
                       "— its earlier patch files are set aside ("
                       + UNPATCHED.STALE_SUFFIX + "), not used by this build.")
        stale_left.extend(left)
    raise AutoPatchBuildFailure(failures, stale_left=stale_left)


def _note_phases(r: dict) -> None:
    """A finished v2 build's stage clocks to the app's per-airport record
    (#2206; ``UI.airport_phases``, read by the record the session writes
    when this airport's row turns done)."""
    if r.get("phase_seconds"):
        UI.airport_phases(r.get("icao"), r.get("phase_seconds"))


def _record_pack_ground(tile, results: list) -> None:
    """Issue #1362 (owner RULINGS 2026-11-04, option A): every airport whose
    pack supplies its own ground with no companion terrain mesh installed
    is one loud warning and one DEGRADED ``pack_ground_no_mesh`` row, which
    the tile's ``BuildDone`` names in both apps.  The rows are restated on
    every pass (an empty list clears an earlier one)."""
    import O4_Unpatched_Airports as UNPATCHED

    rows = []
    for r in results:
        note = r.get("pack_ground_no_mesh") if r.get("ok") else None
        if not note:
            continue
        UI.loud_warning("   Auto-patch: " + str(note.get("icao", "")) + ": "
                        + str(note.get("pack", "")) + " supplies its own ground ("
                        + str(note.get("resource", "")) + "); no terrain mesh of "
                        "its own is installed, so the ground under it was shaped here")
        rows.append({"code": "pack_ground_no_mesh", "airport": note.get("icao", ""),
                     "pack": note.get("pack", ""),
                     "detail": "hard ground %s covers %.0f%% of the runways"
                               % (note.get("resource", ""),
                                  100.0 * float(note.get("runway_cover") or 0.0))})
    if rows or any(r.get("ok") for r in results):
        UNPATCHED.record_degraded(tile, "pack-ground", rows)


def describe_auto_patch_failures(failures: list) -> str:
    """One line naming every failed airport, its stage and its cause.

    THE named error text: it goes to the engine log, to the tile step's
    ``BuildDone.error`` and to each ``AutoPatchFailed`` protocol event.
    """
    parts = []
    for failure in failures:
        parts.append("{} ({}): {}".format(
            failure.get("icao") or "?",
            failure.get("stage") or "?",
            failure.get("error") or "no further detail"))
    if not parts:
        return "auto-patch failed"
    return ("auto-patch FAILED for {} airport(s) — ".format(len(parts))
            + "; ".join(parts))

import O4_UI_Utils as UI
import O4_File_Names as FNAMES
import O4_Tile_Failures as _FAIL
import O4_Machine_Builds as _BUILDS
import O4_Machine_Slots as _SLOTS
# The ONE derivation site for pack enablement (RULINGS 2026-09-17b).
import O4_Scenery_Packs as _scenery_packs
from auto_patch_v2.airport.cifp import xplane_root_from_cifp_path
from .build_support import pair_runways

# ──────────────────────────────────────────────────────────────────────────────
# Constants
# ──────────────────────────────────────────────────────────────────────────────
FT_TO_M = 0.3048  # left over from the dead surface-patches code (slice 0)

# FAA AC 150/5300-13B grade limits for Approach Category C-E airports.
MAX_TAXIWAY_GRADE = 0.015     # 1.5% max longitudinal grade for taxiways

# FAA vertical-curve rules — taxiway counterpart of the runway value.
# Value lives in config.py (single source of truth); re-exported here under
# the historical local name.
from .config import TAXIWAY_MAX_GRADE_CHANGE_PER_M as \
    MAX_TAXIWAY_GRADE_CHANGE_PER_M  # noqa: E402

DEFAULT_STEEPNESS = 2
# Maximum number of runway chunks for a single patch polygon
MAX_NODE_ID = -1  # will be decremented for each new node


# The runway-segment re-export block that stood here (DEFAULT_CELL_SIZE,
# DEFAULT_PROFILE, DEG_TO_M, GRADE_RELAX_ITERATIONS, MAX_RUNWAY_GRADE,
# MAX_RUNWAY_GRADE_CHANGE_PER_M, OVERRUN_EXTENSION, RUNWAY_MARGIN,
# RUNWAY_SEGMENT_LENGTH, generate_patch_osm — plus DEFAULT_RUNWAY_WIDTH /
# extend_point / runway_corners from ``pavement.runway_geometry``) was DEAD:
# measured 2026-09-17, not one of those names was used in this module or
# imported from it anywhere in src/, tools/ or tests/.  It was also half of
# seam S2 (RULINGS 2026-09-13aw), so the retired v1 tree stayed inside the
# production import closure to serve twelve unused names.


# ──────────────────────────────────────────────────────────────────────────────
# Patch freshness — skip rebuilding when the existing auto-patch is current
# ──────────────────────────────────────────────────────────────────────────────
def _dsf_identities_now(apt_dat_path: str,
                        tile_keys: str) -> str:
    """Today's identities for the pack DSFs a build scanned for.

    ``tile_keys`` is the ``o4_dsf_tiles`` stamp — the ``lat,lon;lat,lon`` set
    of 1°×1° tiles the recorded build looked for pack DSFs in.  Resolving each
    against the CURRENT apt.dat's pack (the gate has already established it is
    the same apt.dat) and re-stat'ing what exists reproduces exactly what the
    emit side recorded, so this catches a DSF that changed, one that was
    removed, AND one that has since APPEARED for a scanned tile — the last of
    which a plain re-stat of the recorded list would miss.

    THE IDENTITY IS THE BUILD'S INPUT, NOT THE LIVE FILE
    (``provenance.pack_dsf_input_identity``, 2026-09-18): the object stage
    REWRITES the pack DSF after this stamp is cut, so keying on the live
    file self-invalidated every rebaked airport's patch on every tile build
    (TFFJ rebuilt forever; TKPK/TKPN, which are not rebaked, reused theirs).
    The size+mtime come from ``<dsf>.anchor_bak`` when one exists — the pack
    as installed, and what every object-stage read already resolves to —
    under the LIVE path as the key.

    THE RESIDUAL IS PAID (spec §12a, 2026-09-18).  The backup IS now
    re-checked against the pack on disk: ``backup_state.classify_dsf`` is
    the one rule, ``dsf_write.pristine_dsf_path`` returns its
    ``read_path``, and this gate inherits it with no edit of its own.  A
    pack the user updated IN PLACE reads as row D5: the identity becomes
    the LIVE file's size+mtime, which differs from the stamp, so the patch
    rebuilds; that build ADOPTS the live file (the old backup retired
    under a ``.superseded-<UTC>`` name, a fresh ``copy2`` backup made from
    the live file) and stamps the live identity, and because ``copy2``
    preserves size+mtime the NEXT gate reads current.  EXACTLY ONE
    rebuild.  Rows D2 / D8 stand the write half down and the gate stays
    current — consistent with what such a build does, which is nothing.
    """
    if tile_keys == "":
        return ""            # scanned no tile — a real, comparable answer
    if tile_keys == "?":
        # The build never recorded its DSF reads, so there is nothing to
        # verify against; "unknown" never equals the "?" that was stamped,
        # which is what makes an unverifiable patch rebuild.
        return "unknown"
    from .dsf_reader import tile_dsf_path
    earth_nav_data = os.path.dirname(apt_dat_path)
    paths = []
    for key in tile_keys.split(";"):
        try:
            tile_lat, tile_lon = (int(part) for part in key.split(","))
        except ValueError:
            return "unknown"          # unparseable stamp ⇒ never matches
        candidate = tile_dsf_path(earth_nav_data, tile_lat, tile_lon)
        if os.path.isfile(candidate):
            paths.append(candidate)
    from . import provenance as _prov
    return _prov.pack_dsf_identity_list(paths)


def _rebuild_reason(icao: str, key: str) -> None:
    """ONE line naming WHY this airport's patch rebuilt — always printed.

    The app's log used to say "up to date (build inputs unchanged), reusing
    existing patch" for a reuse and NOTHING for a rebuild — every "why is
    TFFJ rebuilt on every build?" question then cost a verbosity-2 rerun.
    STAMP KEYS ONLY: no paths, no old/new values (those stay at
    ``vprint(2)``), so a tile full of rebuilds is one short line each.

    AT LEVEL 0, like the reuse line (#607): the tile driver runs its airport
    loop at ``config.LOG_VERBOSITY`` — 0 unless a developer raises it — so
    the ``vprint(1)`` this used to be never reached the app's log.
    """
    UI.lvprint(0, "   Auto-patch:", icao, "rebuilding —", key, "changed.")


#: What a content-keyed stamp's change MEANS, for the rebuild line (#2050:
#: the build log names which input's content changed).
_STALE_WORDS = {
    "o4_dem": "the elevation data's content (base raster or airport "
              "insets) or a DEM setting changed",
    "o4_imagery": "the airport's photos changed",
}


def _stale_line(icao: str, stale: list) -> None:
    """The rebuild line for a list of ``(key, was, now)`` stale rows: the
    first key with what its change means, then every other key that moved
    (no paths, no values — those stay at ``vprint(2)``)."""
    key, was, now = stale[0]
    if key == "o4_osm":
        from auto_patch_v2.airport import osm_content as _osm_content
        words = _osm_content.describe(was, now)
    else:
        words = _STALE_WORDS.get(key, "")
    others = [k for k, _w, _n in stale[1:] if k != key]
    UI.lvprint(0, "   Auto-patch:", icao, "rebuilding —", key, "changed"
               + (" — " + words if words else "") + "."
               + (" Also changed: " + ", ".join(dict.fromkeys(others)) + "."
                  if others else ""))


def _name_unclassified_environment() -> None:
    """Name every set ``O4_`` variable that is in no class (#607).

    Such a variable IS in the ``o4_cfg`` stamp (fail-safe: a setting that
    cannot be verified is a rebuild), so the line says which one, once per
    tile build, before any airport reports ``o4_cfg changed``.
    """
    from . import provenance as _prov
    from . import provenance_env as _env
    for name in _env.unclassified(_prov.introspect_config_gates()):
        UI.lvprint(
            0, "   Auto-patch: environment variable", name,
            "is set and is not classified — it is read as a patch setting, "
            "so changing or clearing it rebuilds every airport.")


def _cifp_path_under_root(xp_root: str | None, icao: str) -> str | None:
    """``<xp_root>/Custom Data/CIFP/<ICAO>.dat`` when it exists."""
    if not xp_root:
        return None
    from .build_support import _find_cifp_path
    return _find_cifp_path(xp_root, icao)


def _cifp_files_for(cifp_file: str | None, xp_root: str | None,
                    icao: str) -> list[str]:
    """Every CIFP ``.dat`` this airport's build reads.

    Two readers, normally the same file: the driver's own tile scan (which
    passes its discovered path in as ``cifp_file``) and the elevation solve's
    ``elevation._find_cifp_path``, which resolves ``<root>/Custom
    Data/CIFP/<ICAO>.dat`` independently.  Both are recorded so a CIFP/AIRAC
    update through either route is seen.
    """
    files: list[str] = []
    seen: set[str] = set()
    for candidate in (cifp_file, _cifp_path_under_root(xp_root, icao)):
        if not candidate:
            continue
        real = os.path.realpath(candidate)
        if real not in seen:
            seen.add(real)
            files.append(candidate)
    return files


def _freshness_stamps_now(tile, xp_root: str | None, icao: str,
                          apt_dat_path: str | None,
                          cifp_file: str | None, *,
                          imagery_paths: tuple = ()) -> dict:
    """Today's value for every freshness stamp the DRIVER can compute.

    The DSF stamps are NOT here: on the emit side they come from what the
    build actually read (``layout.dsf_sources_read``), and on the gate side
    they are re-derived from the recorded tile set by
    :func:`_dsf_identities_now`.  Everything else is symmetric — the same
    function produces the value that gets stamped and the value it is later
    compared against, so the two can never drift apart.
    """
    from . import provenance as _prov
    from . import provenance_code as _prov_code
    from . import provenance_tools as _prov_tools
    return {
        "o4_fresh_v": _prov.FRESHNESS_SCHEMA_VERSION,
        "o4_cfg": _prov.config_digest(),
        "o4_dem": _prov.dem_fingerprint(tile, icao=icao),
        # The tile cfg knobs the v2 solve reads (``road_grade_limit``,
        # ``lane_width`` — handed on in the task dict below, #36).
        "o4_solve_cfg": _prov.solve_settings_fingerprint(tile),
        "o4_cifp": _prov.identity_list(
            _cifp_files_for(cifp_file, xp_root, icao)),
        "o4_pack": _scenery_pack_state(apt_dat_path),
        "o4_engine": _prov.engine_version(),      # written, not compared
        # ... and the app and its build commit (written, not compared): a
        # patch names the app that built it.
        "o4_app": _prov.app_version(),
        "o4_build_sha": _prov.build_sha(),
        # The toolchain the code runs on (owner Q158): the native tools,
        # the third-party library versions, Python.
        "o4_tools": _prov_tools.toolchain_fingerprint(),
        # ... and the CODE the patch is built by (#346): the version moves
        # only when the engine is frozen, an edited checkout keeps it.  The
        # patch build's import closure (#880); the whole tree with
        # ``O4_PATCH_FRESHNESS_WHOLE_TREE=1``.
        "o4_code": _prov_code.freshness_code_digest(),
        # WHICH auto-patch engine wrote the patch (RULINGS 2026-09-03d).
        # v1 is retired (2026-09-13au) so this is now the constant "v2",
        # and a patch a v1 build left behind never reads as current.
        "o4_ap_engine": _engine_v2.resolved_auto_patch_engine(tile),
        # THE AIRPORT'S OWN PHOTOS the terrain witness read (#1359, owner
        # RULINGS 2026-10-26y): a provider, zoom or texture change rebuilds
        "o4_imagery": _prov.imagery_identity(imagery_paths),
        # THE USER'S HAND-SET PAVEMENT ROLES (#1697): set or cleared, regrade
        "o4_user_roles": _prov.user_roles_identity(tile, icao),
        # #2077 4.2: the terrain objects the user hid (their frames dissolve)
        "o4_terrain_hidden": _prov.terrain_hidden_identity(apt_dat_path),
    }


def _imagery_of(airport_imagery: dict | None, icao: str) -> tuple:
    """The airport's photo paths in ``airport_imagery`` (its key is the
    airports dictionary's: the ICAO in either case)."""
    got = (airport_imagery or {}).get(icao) or (airport_imagery or {}).get(icao.lower())
    return tuple(sorted(got or ()))


def auto_patch_stale_inputs(meta: dict, patch_file: str, xp_root: str,
                            icao: str, *, tile=None,
                            cifp_file: str | None = None,
                            apt_dat_now: str | None = None,
                            imagery_paths: tuple = ()
                            ) -> list[tuple[str, object, object]]:
    """Every recorded build input (inputs 1-7 of
    :func:`_auto_patch_is_current`) whose value TODAY differs from the one
    *meta* recorded, as ``(stamp key, recorded, now)`` in the gate's order —
    empty when all are current.

    *meta* is :func:`build_support.read_patch_source`'s dict: the auto
    patch's own stamps for the reuse gate, or — for the patch editor's
    staleness note (spec patch-editor-20261015 §1.4) — the stamps an edited
    patch recorded from the patch it started from.  *patch_file* is the
    file the stamps came from (the mtime fallback of an un-timed apt.dat).
    Logs nothing: the gate names the first, the editor all of them.
    """
    if apt_dat_now is None:
        from .build_support import _pick_best_apt_dat_against_osm
        apt_dat_now = _pick_best_apt_dat_against_osm(xp_root, icao)
    apt_now = apt_dat_now
    if not apt_now:
        return [("o4_apt_dat", meta.get("apt_dat"), apt_now)]
    stale: list[tuple[str, object, object]] = []
    if os.path.realpath(apt_now) != os.path.realpath(meta["apt_dat"]):
        stale.append(("o4_apt_dat", meta["apt_dat"], apt_now))
    else:
        try:
            # #1916: the read frame's date (the flatten strip is not an update)
            from auto_patch_v2.airport.apt_flatten import read_mtime
            mtime_now: float | None = read_mtime(apt_now)
        except OSError:
            mtime_now = None
        stored = meta.get("apt_dat_mtime")
        if mtime_now is None:
            stale.append(("o4_apt_dat", meta["apt_dat"], None))
        elif stored is None:
            # Stamp carries a path but no mtime (apt.dat was unreadable
            # at emit time): fall back to file-date ordering against the
            # patch itself.
            try:
                if mtime_now > os.path.getmtime(patch_file):
                    stale.append(("o4_apt_dat_mtime", None, mtime_now))
            except OSError:
                stale.append(("o4_apt_dat_mtime", None, mtime_now))
        # Exact-match, not newer-than: replacing an airport with an OLDER
        # apt.dat (pack downgrade / restore) must also trigger a rebuild.
        elif abs(mtime_now - stored) >= 1e-6:
            stale.append(("o4_apt_dat_mtime", stored, mtime_now))

    # ── Input 1b: §44's BORROWED Global Airports apt.dat ───────────────────
    # STAT ONLY.  The borrow DECISION is not re-derived here (no Global-block
    # parse, no coverage union — the gate is stat()s by construction): the
    # patch names the file it borrowed from, and the only question asked is
    # whether THAT file still has the mtime it had at emit time.  A patch
    # that borrowed nothing (or pre-dates §44) carries "" and is untouched by
    # this block — no mass invalidation.
    borrowed = meta.get("apt_dat_borrowed") or ""
    if borrowed:
        b_stored = meta.get("apt_dat_borrowed_mtime")
        try:
            b_now: float | None = os.path.getmtime(borrowed)
        except OSError:
            b_now = None
        if b_stored is None or b_now is None or abs(b_now - b_stored) >= 1e-6:
            stale.append(("o4_apt_dat_borrowed_mtime", b_stored, b_now))

    # ── Input 1c: the OSM the load read (#880, by CONTENT since #2050) ────
    # ``o4_osm`` (the size/mtime/absence of every feed file over the 3x3
    # neighbourhood, ``osm.feed_witness``) is the stat-only fast path; when
    # it moved, ``o4_osm_content`` — the ways the load read in the
    # airport's box, id-free — is recomputed and compared, and an equal
    # answer keeps the patch (owner RULINGS 2026-11-13o:
    # ``auto_patch_v2.airport.osm_content``).  Missing or malformed — a
    # patch before #880 — is changed (fail-safe).
    from auto_patch_v2.airport import osm_content as _osm_content
    osm_row = _osm_content.osm_input_stale(
        meta.get("osm") or "", meta.get("osm_content") or "",
        FNAMES.OSM_dir, os.path.dirname(patch_file), icao)
    if osm_row is not None:
        stale.append(("o4_osm",) + osm_row)       # (key, was, now)

    # ── Inputs 2-7 ────────────────────────────────────────────────────────
    stamped = meta.get("freshness") or {}
    live = _freshness_stamps_now(tile, xp_root, icao, apt_now, cifp_file,
                                 imagery_paths=imagery_paths)
    live["o4_dsf"] = _dsf_identities_now(
        apt_now, stamped.get("o4_dsf_tiles", "?"))
    from . import provenance as _prov
    for key in _prov.freshness_mismatches(stamped, live):
        if key == "o4_dem" and stamped.get(key) == _prov.dem_fingerprint(
                tile, icao=icao, content=False):
            # A stamp cut before #2050 (path+size+mtime) whose files are
            # as they were: the change of key alone rebuilds nothing.
            continue
        stale.append((key, stamped.get(key), live.get(key)))
    return stale


def _auto_patch_is_current(auto_patch_file: str, xp_root: str,
                           icao: str, *, tile=None,
                           cifp_file: str | None = None,
                           apt_dat_now: str | None = None,
                           imagery_paths: tuple = ()) -> bool:
    """True when an existing auto-patch can be reused as-is.

    Reuse requires that EVERY input which can change the emitted patch is
    unchanged since the build, checked against the ``o4_*`` stamps
    ``PavementLayout.to_osm`` writes on the ``<osm>`` root:

    1. **apt.dat** — the file that would be selected for this airport TODAY is
       the one the patch was built from (path match: catches a newly installed
       Custom Scenery pack taking selection priority) and it is unmodified
       (exact mtime match: catches an in-place airport update, and — because
       it is exact rather than newer-than — a pack downgrade or restore too).
    1b. **the BORROWED apt.dat** (§44) — when the patch records a non-empty
       ``o4_apt_dat_borrowed``, that Global Airports file is stat'ed too and
       its mtime must match ``o4_apt_dat_borrowed_mtime`` exactly, so a
       Global Airports update in place invalidates a borrowed patch (lane
       ``borrowstamp``, the follow-up chip of RULINGS 2026-09-17a).  A patch
       that borrowed nothing, or that pre-dates §44, is unaffected — this is
       not an all-or-nothing stamp.  STILL NOT WATCHED: the borrow DECISION.
       A Global Airports update that would flip a NON-borrowing airport into
       borrowing (or out of it) is invisible here — deciding it needs the
       Global block parsed and a coverage union, which this gate does not do.
    1c. **the OSM feeds** (#880) — ``o4_osm``: the size, mtime or absence
       of every OSM feed file the build's loader could read (each feed over
       the 3x3 tiles around the airport, ``osm.feed_witness``), so a
       refreshed, new or deleted extract rebuilds the patch.
    2. **pack DSF(s)** — every DSF the build read from that pack, re-resolved
       and re-stat'ed (``o4_dsf`` / ``o4_dsf_tiles``) BY ITS INPUT IDENTITY:
       the ``<dsf>.anchor_bak`` pristine file where the object stage has
       rewritten the live one, which is the file the build actually reads
       (``provenance.pack_dsf_input_identity``, 2026-09-18 — without it a
       rebaked pack's airport rebuilt its patch on every single tile build).
    3. **configuration** — one digest over every ``auto_patch`` gate and
       standards/tuning constant that can change the emitted patch
       (``o4_cfg``).
    4. **DEM inputs** — the DEM source specification for this tile plus the
       airport-elevation insets that actually baked in (``o4_dem``).
    4b. **solve settings** — the tile cfg knobs the v2 solve reads that no
       other stamp carries, ``road_grade_limit`` and ``lane_width``
       (``o4_solve_cfg``; #36 — before it, editing either reused the patch).
    5. **CIFP** — the AIRAC ``.dat`` files this airport's build reads
       (``o4_cifp``).
    6. **scenery-pack enablement** — the pack that supplied the apt.dat being
       switched off (or back on) in ``scenery_packs.ini`` (``o4_pack``).
    7. **toolchain** — the bundled native tools by content, the version of
       every third-party library the patch build imports, and Python
       (``o4_tools``, ``provenance_tools``; owner Q158, 2026-10-26).  The
       engine VERSION (``o4_engine``) is still stamped but not compared:
       a release that leaves the patch code and the toolchain alone keeps
       every patch.
    7b. **engine code** — one digest of the code the patch build imports
       (its static import closure from ``auto_patch.driver`` and every
       ``.toml`` table, #880), taken from the files in a checkout and
       written by the freeze in a frozen engine (``o4_code``,
       ``provenance_code``; #346 — the version moves only when the engine
       is frozen, so an edited checkout reused its old patches).  An edit
       outside the closure (the Qt app, the app session, the mesh) keeps
       the patch; ``O4_PATCH_FRESHNESS_WHOLE_TREE=1`` keys on the whole
       ``src`` tree again.

    0. **a library patch** (#1699 phase 2) — a patch laid down from the
       patch library (its adoption record, ``patch_library.adoption``) is
       judged by the library entry's match key instead of inputs 1-7: the
       installed pack's signature, the auto-patch law and the solve
       settings.  A mismatch rebuilds (``o4_library``).

    FAIL-SAFE: a missing, unparseable or unrecognised stamp counts as changed.
    Every patch built before these stamps existed therefore rebuilds exactly
    once — acquiring the full stamp set in the process — and is stable after.

    CHEAP by construction: stat()s, a first-two-lines read of the patch, and
    in-memory hashing.  No DSF content read, no DEM raster read, no apt.dat
    re-parse — it runs per airport on every tile build.

    ``tile`` supplies the DEM inputs and ``cifp_file`` the airport's CIFP
    source; omitting either leaves that input unverifiable, which (fail-safe)
    reports not-current.

    Set ``O4_AUTO_PATCH_REBUILD=1`` to force rebuilds regardless.
    """
    if not os.path.isfile(auto_patch_file):
        return False                      # a first build, not a rebuild
    if os.environ.get("O4_AUTO_PATCH_REBUILD", "0") == "1":
        UI.lvprint(0, "   Auto-patch:", icao,
                   "rebuilding — O4_AUTO_PATCH_REBUILD=1 forces it.")
        return False
    from .build_support import read_patch_source
    meta = read_patch_source(auto_patch_file)
    if not meta:
        _rebuild_reason(icao, "no build-input stamps on the existing patch")
        return False
    # ── Input 0: a LIBRARY patch (#1699 phase 2) ─────────────────────────
    # Solved on another machine, so its own stamps name that machine's
    # DEM, OSM and CIFP; the library entry's match key decides instead
    # (``patch_library.adoption``): the same pack, law and solve settings
    # reuse it, anything else solves the airport here.
    from patch_library import adoption as _adoption
    adopted = _adoption.verdict(auto_patch_file, icao, xp_root, tile)
    if adopted is not None and not adopted[0]:
        _rebuild_reason(icao, "o4_library")
        UI.lvprint(0, "   Auto-patch:", icao, "library patch no longer matches —",
                   adopted[1] + "; solving it here.")
        return False
    from . import provenance as _prov
    if adopted is not None and (meta.get("freshness") or {}).get("o4_user_roles", "none") \
            != _prov.user_roles_identity(tile, icao):
        # #1697: a role the user set here since the library patch was laid
        # (the entry's own roles were laid with it, so they match)
        _rebuild_reason(icao, "o4_user_roles")
        return False
    if adopted is not None:
        UI.lvprint(0, "   Auto-patch:", icao, "library patch matches your pack "
                   "and engine — solve skipped.")
    stale = [] if adopted is not None else auto_patch_stale_inputs(
        meta, auto_patch_file, xp_root, icao, tile=tile, cifp_file=cifp_file,
        apt_dat_now=apt_dat_now, imagery_paths=imagery_paths)
    if stale:
        key, was, now = stale[0]
        _stale_line(icao, stale)
        UI.vprint(2, "   Auto-patch:", icao, "rebuild —", key,
                  "changed (was", repr(was), ", now", repr(now) + ").")
        return False
    # ── Input 8: the object plan can still be built ───────────────────────
    # The rebake plan is built AFTER the mesh from the partition this
    # patch's build cached (owner RULINGS 2026-10-04x (1)).  A patch whose
    # plan is not built yet and whose partition cache is gone — or whose
    # sidecar the object stage REFUSED last build — goes back through its
    # build; the object step never re-partitions.  (Asked whatever
    # ``modify_custom_airports`` says: the gate reads no tile setting it
    # does not stamp, #36 — a stood-down tile pays at most ONE rebuild.)
    from auto_patch_v2.airport import object_plan as _oplan
    cold = _oplan.unservable(os.path.dirname(auto_patch_file), icao)
    if cold:
        _rebuild_reason(icao, "o4_object_plan")
        UI.vprint(2, "   Auto-patch:", icao, "rebuild —", cold)
        return False
    return True


# ──────────────────────────────────────────────────────────────────────────────
# scenery_packs.ini — X-Plane's pack order + enablement
# ──────────────────────────────────────────────────────────────────────────────
# Parsed ``(ordered names, disabled names)`` per ini, memoised on the file's
# (mtime, size).  The freshness gate asks the same question once per airport
# per tile build; the worklist scan asks it once per tile.  The cache now
# lives in O4_Scenery_Packs, keyed the same way (path, mtime, size).


def _parse_scenery_packs_ini(ini_path: str) -> tuple[list[str], set[str]]:
    """``(pack names in ini order, names marked disabled)``.

    Thin delegation to :func:`O4_Scenery_Packs.parse_ini`, the ONE
    derivation site (owner RULINGS 2026-09-17b) — four copies of this
    parser existed, one of them with the ``startswith`` defect.  Kept as a
    name because the freshness gate and the worklist scan call it and its
    twins pin it.
    """
    return _scenery_packs.parse_ini(ini_path)


def _scenery_pack_state(apt_dat_path: str | None) -> str:
    """``<pack>|enabled`` / ``<pack>|disabled`` for an apt.dat's pack.

    A pack the user has switched OFF in ``scenery_packs.ini`` does not render
    in X-Plane, so a patch built from its airport definition is no longer the
    right patch — and one built while it was off must be rebuilt when it comes
    back.  Comparing the STATE (rather than only rejecting "disabled") covers
    both directions and settles after exactly one rebuild.

    The ini is located from the apt.dat's own path — the pack lives at
    ``<Custom Scenery>/<pack>/Earth nav data/apt.dat`` — so a Custom Scenery
    directory relocated away from the X-Plane root is still found.  An apt.dat
    outside Custom Scenery (Global Airports on XP12, default scenery) is
    ``external``: X-Plane's ini does not govern it.  A pack REMOVED from disk
    needs no state here — the gate's existing apt.dat path/mtime check already
    catches it.
    """
    pack, state = _scenery_packs.pack_state(apt_dat_path)
    if state in ("unknown", "external"):
        return state
    from . import provenance as _prov
    # Same percent-encoding every other stamp uses: a pack name can carry
    # spaces and quotes, and the value rides in a single-quoted XML attribute.
    return f"{_prov._quote(pack)}|{state}"


# ──────────────────────────────────────────────────────────────────────────────
# DSF object re-anchor worklist (Phase 2 identification — see
# docs/dsf_object_integration_spec.md, section 4-W7 as amended by A5/A22)
# ──────────────────────────────────────────────────────────────────────────────
def _enabled_airport_pack_tile_dsfs(
        xp_root: str, tile_lat: int, tile_lon: int) -> list[tuple[str, str]]:
    """``(dsf_path, pack_root)`` for every ENABLED Custom Scenery airport
    pack that carries this tile's DSF.

    An airport pack is a directory with an ``Earth nav data/apt.dat``
    (the owner-ruled scenery signature — the marker that keeps ortho
    tiles, mesh packs and object libraries out of the scan) plus the
    tile's DSF.  Packs marked ``SCENERY_PACK_DISABLED`` do not render
    and are skipped; ``Global Airports`` is excluded by name (the XP11
    layout puts it under Custom Scenery; Phase 2 never rebakes it —
    amendment A15 — so dumping its huge tile DSF would be pure waste).
    Order follows ``scenery_packs.ini``; packs absent from the ini are
    appended sorted, for determinism."""
    from .dsf_reader import tile_dsf_path

    custom_scenery = os.path.join(xp_root, "Custom Scenery")
    if not os.path.isdir(custom_scenery):
        return []
    enabled = _scenery_packs.enabled_pack_names(custom_scenery)
    ini_order, _disabled = _scenery_packs.parse_ini(
        os.path.join(custom_scenery, _scenery_packs.INI_FILENAME))
    ordered: list[str] = [name for name in ini_order if name in enabled]
    ordered.extend(sorted(enabled - set(ordered)))

    results: list[tuple[str, str]] = []
    for pack_name in ordered:
        if pack_name == "Global Airports":
            continue
        pack_root = os.path.join(custom_scenery, pack_name)
        earth_nav_data = os.path.join(pack_root, "Earth nav data")
        if not os.path.isfile(os.path.join(earth_nav_data, "apt.dat")):
            continue
        dsf_path = tile_dsf_path(earth_nav_data, tile_lat, tile_lon)
        if os.path.isfile(dsf_path):
            results.append((dsf_path, pack_root))
    return results


def _airport_claim_lonlat(runways: dict, boundary=None,
                          margin_metres: float | None = None) -> dict | None:
    """THIS airport's claim geometry for the Phase 2 worklist (round-4
    spec R2): the convex hull of its runway thresholds (plus its apt.dat
    boundary when there is one), dilated by ``margin_metres``, as a
    ``(longitude, latitude)`` ring plus the hull's centre.

    Same geometry ``object_pads._footprint_claim`` already claims PADS
    with (that dilation constant is the one imported here), computed at
    identification time where no ``PavementLayout`` exists yet — the
    thresholds and the boundary are what the driver has in hand, and
    they are the airport's ground.

    ``None`` when the airport has no usable coordinates: a claim nothing
    can be tested against must not silently claim everything.
    """
    from .build_support import _CLAIM_MARGIN_M

    if margin_metres is None:
        margin_metres = _CLAIM_MARGIN_M
    points: list[tuple[float, float]] = [
        (float(data["lon"]), float(data["lat"]))
        for data in (runways or {}).values()
        if data.get("lat") is not None and data.get("lon") is not None
    ]
    for point in (boundary or ()):
        try:
            longitude, latitude = float(point[1]), float(point[0])
        except (TypeError, ValueError, IndexError):
            continue
        points.append((longitude, latitude))
    if not points:
        return None
    centre_longitude = sum(p[0] for p in points) / len(points)
    centre_latitude = sum(p[1] for p in points) / len(points)
    if len(points) < 3:
        # A single-threshold airport still claims a disc of its own.
        return {
            "hull_lonlat": [],
            "centre_lonlat": [centre_longitude, centre_latitude],
            "radius_m": float(margin_metres),
        }
    import math

    metres_per_degree_latitude = 111320.0
    metres_per_degree_longitude = metres_per_degree_latitude * max(
        0.1, math.cos(math.radians(centre_latitude))
    )
    try:
        from shapely.geometry import MultiPoint

        hull = MultiPoint([
            ((longitude - centre_longitude) * metres_per_degree_longitude,
             (latitude - centre_latitude) * metres_per_degree_latitude)
            for longitude, latitude in points
        ]).convex_hull.buffer(float(margin_metres))
        ring = [
            (centre_longitude + x / metres_per_degree_longitude,
             centre_latitude + y / metres_per_degree_latitude)
            for x, y in hull.exterior.coords
        ]
    except Exception:
        return {
            "hull_lonlat": [],
            "centre_lonlat": [centre_longitude, centre_latitude],
            "radius_m": float(margin_metres),
        }
    return {
        "hull_lonlat": [[longitude, latitude] for longitude, latitude in ring],
        "centre_lonlat": [centre_longitude, centre_latitude],
        "radius_m": float(margin_metres),
    }


def _object_anchor_worklist_entries(icao: str, xp_root: str,
                                    runways: dict,
                                    tile_lat: int, tile_lon: int,
                                    seen_dsf_paths: set[str],
                                    scan_cache: dict | None = None,
                                    claim: dict | None = None,
                                    ) -> list[dict]:
    """Phase 2 identification for one airport: one worklist entry per
    (airport, pack).

    The apt.dat quality contest picks GEOMETRY; object discovery must be
    independent of it (amendment A22 — field case LSGL 2026-07-23: the
    custom pack lost the contest to Global Airports, so its DSF full of
    object placements never reached Phase 2 and its objects floated on
    the new mesh).  Two sources, deduplicated TILE-wide through
    ``seen_dsf_paths`` (realpaths — Phase 2 processes a DSF pack-wide,
    so a DSF queued by any airport must never be queued twice):

    1. the DSF associated with the SELECTED apt.dat (the pre-A22 single
       entry, ``"source": "apt_dat"``);
    2. every enabled Custom Scenery airport pack whose tile DSF places
       ``.obj`` objects within the airport's threshold bbox expanded by
       ``DSF_OBJECT_WORKLIST_BBOX_MARGIN_M`` (``"source": "pack_scan"``).

    ENTRIES ARE PER (AIRPORT, PACK), NOT PER PACK (round-4 spec R2).
    ``seen_dsf_paths`` deduplicates on ``(icao, realpath)``: a DSF cell
    carrying TWO airports' objects appears once for each of them, each
    entry carrying that airport's own ``claim`` geometry, and Phase 2
    partitions the cell's placements between them by containment.  The
    tile-wide dedup this replaces gave the whole cell to whichever
    airport sorted first — measured on +25+051 (2026-08-09): OTBD owned
    the entire OTHH Aeroscape pack, 6,740 of its 8,913 objects outside
    even OTBD's 3 km margin, and every pad request was filed under
    ``icao: OTBD``.

    Airports with no associated DSF or pack simply contribute nothing.

    ``scan_cache`` is the TILE-wide memo for the pack scan's
    airport-invariant work (optimization review 2026-07-24: a heavy
    install has thousands of Custom Scenery directories, so per-airport
    re-enumeration is a recurring ~25 ms stat-storm): the enumerated
    ``(dsf_path, pack_root)`` list and each pack's placement positions
    are computed once per tile and every airport tests its own bbox
    against the in-memory copies.  Pass the same dict for every airport
    of a tile; ``None`` falls back to a private single-use memo.
    """
    import math

    from . import obj8_reader
    from .config import DSF_OBJECT_WORKLIST_BBOX_MARGIN_M
    from .dsf_reader import (
        _pack_root_for_dsf,
        find_associated_dsf,
        read_dsf_object_placement_positions,
    )
    from .build_support import _pick_best_apt_dat_against_osm

    threshold_latitudes = [data["lat"] for data in runways.values()]
    threshold_longitudes = [data["lon"] for data in runways.values()]
    if not threshold_latitudes:
        return []

    entries: list[dict] = []

    def _append(dsf_path: str, pack_root: str, source: str) -> None:
        key = (icao, os.path.realpath(dsf_path))
        if key in seen_dsf_paths:
            return
        seen_dsf_paths.add(key)
        entry = {
            "icao": icao,
            "dsf_path": dsf_path,
            "dsf_mtime": os.path.getmtime(dsf_path),
            "pack_root": pack_root,
            "xplane_root": xp_root,
            "source": source,
        }
        if claim:
            entry["claim"] = claim
        entries.append(entry)

    # 1. The selected apt.dat's own DSF (geometry authority, unchanged).
    apt_dat_path = _pick_best_apt_dat_against_osm(xp_root, icao)
    if apt_dat_path:
        dsf_path = find_associated_dsf(
            apt_dat_path,
            sum(threshold_latitudes) / len(threshold_latitudes),
            sum(threshold_longitudes) / len(threshold_longitudes),
        )
        if dsf_path:
            pack_root = _pack_root_for_dsf(dsf_path)
            if pack_root:
                _append(dsf_path, pack_root, "apt_dat")

    # 2. Every enabled airport pack placing objects near the airport.
    margin_lat = (DSF_OBJECT_WORKLIST_BBOX_MARGIN_M
                  / obj8_reader.METRES_PER_DEGREE_LATITUDE)
    mean_latitude = sum(threshold_latitudes) / len(threshold_latitudes)
    margin_lon = margin_lat / max(0.1, math.cos(math.radians(mean_latitude)))
    south = min(threshold_latitudes) - margin_lat
    north = max(threshold_latitudes) + margin_lat
    west = min(threshold_longitudes) - margin_lon
    east = max(threshold_longitudes) + margin_lon
    if scan_cache is None:
        scan_cache = {}
    if "packs" not in scan_cache:
        scan_cache["packs"] = _enabled_airport_pack_tile_dsfs(
            xp_root, tile_lat, tile_lon)
    positions_by_dsf = scan_cache.setdefault("positions", {})
    for dsf_path, pack_root in scan_cache["packs"]:
        if (icao, os.path.realpath(dsf_path)) in seen_dsf_paths:
            continue  # already queued FOR THIS AIRPORT — skip the read
        if dsf_path not in positions_by_dsf:
            positions_by_dsf[dsf_path] = (
                read_dsf_object_placement_positions(dsf_path, pack_root))
        positions = positions_by_dsf[dsf_path]
        if positions and any(
                west <= longitude <= east and south <= latitude <= north
                for longitude, latitude in positions):
            _append(dsf_path, pack_root, "pack_scan")
    return entries


def _write_object_anchor_worklist(patch_dir: str, tile_lat: int,
                                  tile_lon: int, entries: list,
                                  xplane_root: str | None) -> None:
    """Atomically write the tile's Phase 2 worklist sidecar.

    Called from the MAIN process only — airports build in a ProcessPool
    and workers must never write it (amendment A5).  Written even when
    every airport's patch is current: ``post_mesh.rebake_dsf_objects``
    must run after a mesh rebuild regardless of patch freshness.  An
    existing worklist is refreshed to empty (rather than left stale)
    when the tile no longer yields entries.
    """
    import json
    from .post_mesh import (
        OBJECT_ANCHOR_WORKLIST_FILENAME,
        OBJECT_ANCHOR_WORKLIST_VERSION,
    )
    worklist_path = os.path.join(patch_dir, OBJECT_ANCHOR_WORKLIST_FILENAME)
    if not entries and not os.path.isfile(worklist_path):
        return
    try:
        os.makedirs(patch_dir, exist_ok=True)
        worklist = {
            "version": OBJECT_ANCHOR_WORKLIST_VERSION,
            "tile": FNAMES.short_latlon(tile_lat, tile_lon),
            "xplane_root": xplane_root,
            "airports": entries,
        }
        temporary_path = worklist_path + ".tmp"
        with open(temporary_path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(worklist, handle, indent=2)
            handle.write("\n")
        os.replace(temporary_path, worklist_path)
    except _DRIVER_EXC as exc:
        UI.vprint(1, "   Auto-patch: object-anchor worklist write "
                     "failed:", exc)


# ──────────────────────────────────────────────────────────────────────────────
# Per-airport build worker (shared by the serial and parallel paths)
# ──────────────────────────────────────────────────────────────────────────────
# The tile DEM is the ONE big shared input across a tile's airports.  In the
# parallel path it is set once per worker by the ProcessPool initializer; in the
# serial path the driver sets it once in-process.  Keeping it out of the per-task
# payload avoids re-pickling ~50 MB for every airport.
_WORKER_DEM = None


def _set_worker_dem(dem) -> None:
    global _WORKER_DEM
    _WORKER_DEM = dem


#: True in an airport worker whose machine slot its PARENT holds (#1225:
#: the slot is granted before the process is started, never after)
_SLOT_HELD_BY_PARENT = False


def _init_worker(dem, progress_queue, siblings: int = 1,
                 slot_held: bool = False, live=None) -> None:
    """ProcessPool initializer: set the shared tile DEM AND route this worker's
    per-phase build progress to the shared queue the main process drains, so the
    Ortho4XP window keeps updating live while airports build in the background.

    ``siblings`` is this pool's worker count: the v2 build's own work pool
    (``auto_patch_v2/airport/pool.py``, issue #362) takes ``cores //
    siblings`` so N airports in one tile do not each claim every core.
    ``slot_held``: the parent took this worker's machine slot before it
    started the process (:func:`_run_slot_gated`).  ``live``: the parent's
    count of airport builds still running (issue #1706), so a long pole's
    pools widen as its siblings finish (``pool.set_share``)."""
    global _SLOT_HELD_BY_PARENT
    _SLOT_HELD_BY_PARENT = bool(slot_held)
    _v2_pool.exit_with_parent()            # an engine that is killed takes its builds
    _set_worker_dem(dem)
    from . import progress as _progress
    _progress.set_worker_queue(progress_queue)
    _v2_pool.set_share(siblings, live)


def _start_manager(ctx):
    """The progress queue's Manager, started so that its server process
    dies with this one (a plain ``ctx.Manager()`` server outlives a
    hard-killed engine for ever — and keeps the resource tracker alive)."""
    from multiprocessing.managers import SyncManager
    mgr = SyncManager(ctx=ctx)
    mgr.start(_v2_pool.exit_with_parent)
    return mgr


def _seed_pack_walks(tasks: list) -> dict:
    """ONE pristine pack walk per distinct pack root among ``tasks``
    (spec §B.4: once per tile build, in the parent, handed to every child
    in ``task["pack_pristine"]`` so no child walks).  Returns ``{root:
    stamps}``; an airport whose pack cannot be selected here is simply
    not seeded (its child walks, as a standalone build does)."""
    walks: dict = {}
    try:
        from auto_patch_v2.airport.pack import select_pack
        from auto_patch_v2.airport.partition_cache import pristine_stamps
    except Exception:
        return walks
    for t in tasks:
        try:
            sel = select_pack(t["xp_root"], t["icao"])
        except Exception:
            sel = None
        root = getattr(sel, "root", None)
        if not root:
            continue
        if root not in walks:
            walks[root] = pristine_stamps(root)
        if walks[root]:
            t["pack_pristine"] = {root: walks[root]}
    return walks


def _airport_flight_path(task: dict) -> str | None:
    """The lock file of the ONE build of a straddling airport across tiles
    (#2206 item 7), ``None`` for an airport only one tile builds.

    Every tile holding a runway threshold of the airport builds it
    (``task["threshold_tiles"]``, #2129), and each build is the whole
    airport: LFPG built twice at once, 5,662 s and 5,607 s.  The tiles'
    builds of one airport take turns under this lock, so the second runs
    after the first and the stage cache serves it the first's records (the
    records' keys and witnesses decide whether its inputs are the same; a
    stage whose input differs runs again)."""
    if len(task.get("threshold_tiles") or ()) < 2:
        return None
    return os.path.join(FNAMES.airport_mod_cache_root(),
                        "o4_airport_flight_%s.lock" % task["icao"])


def _flight_is_held(task: dict) -> bool:
    """Does another tile build ``task``'s airport now?  The lock file
    exists only while its holder lives or after one died: a file nobody
    holds is no flight."""
    path = _airport_flight_path(task)
    if path is None or not os.path.exists(path):
        return False
    try:
        fd = _SLOTS.try_os_lock(path)
    except OSError:
        return False
    if fd is None:
        return True
    _SLOTS.release_os_lock(fd)
    return False


def _one_flight_build(task: dict) -> dict:
    """``build_write_verify_one_v2`` as the one flight of its airport across
    the tiles that build it (:func:`_airport_flight_path`); the wait is
    named in the result's log and ``flight_wait_s``."""
    import time as _time
    path = _airport_flight_path(task)
    if path is None:
        return _running_build(task)
    import O4_Download_Manager as _DM
    from . import progress as _progress
    beat = []

    def _joined() -> None:              # the app sees the wait, and beats
        bp = _progress.BuildProgress(task["icao"], [
            "Waiting for this airport's build on another tile"])
        bp.step()
        beat.append(_progress.Heartbeat(bp.heartbeat, bp.running_step).start())
    t0 = _time.time()
    try:
        # a build paused for memory keeps its flight (``O4_Machine_Pause``):
        # who waits for it holds nothing a paused build needs
        with _DM.hold_flight(path, on_join=_joined, pausable=True):
            for hb in beat:
                hb.stop()
            waited = _time.time() - t0
            result = _running_build(task)
    finally:
        for hb in beat:
            hb.stop()
    result["flight_wait_s"] = round(waited, 1)
    if isinstance(result.get("phase_seconds"), dict):
        result["phase_seconds"]["wait_flight"] = round(waited, 1)
    if beat:
        result.setdefault("log_lines", []).insert(0, (
            "%s: waited %.0f s for another tile's build of this airport "
            "(one build per airport across tiles; this build reads its "
            "stage records)" % (task["icao"], waited)))
    return result


def _running_build(task: dict) -> dict:
    """``build_write_verify_one_v2`` as a running build of the machine's
    memory plan (``O4_Machine_Builds``, #2307): its peaks are recorded, and
    the app may pause it at its safe points."""
    from auto_patch_v2.airport import pool_memory as _mem

    from . import progress as _progress
    with _BUILDS.Running(task.get("job"), _mem.worker_pids,
                         on_park=_progress.paused,
                         on_resume=_progress.resumed):
        return _engine_v2.build_write_verify_one_v2(task, _WORKER_DEM)


def _build_write_verify_one(task: dict) -> dict:
    """Build ONE airport, write its ``*_auto.patch.osm``, and verify it.

    A top-level (picklable) worker for the per-airport ProcessPool AND the serial
    path, so both run identical logic.  Reads the shared tile DEM from the module
    global ``_WORKER_DEM``.  Returns a status dict — the MAIN process does all
    console logging so parallel workers never interleave output.  ``task`` keys:
    icao, xp_root, taxiway_data, boundary, tile_lat, tile_lon, auto_patch_file,
    verify_log_path, freshness.
    """
    import traceback as _tb
    icao = task["icao"]
    # THE ENGINE IS V2 (RULINGS 2026-09-03d: v2 beside v1; 2026-09-13au:
    # v1 RETIRED — there is no selector and no second branch).  v2 replaces
    # this ONE step (build + write + verify) and returns the SAME record,
    # so everything below the worker — results loop, manifest check,
    # AutoPatchFailed events — is one path.  A v2 import or refusal is
    # contained the same way any build error is: a named ``build``-stage
    # failure, never a silent skip.  The retired v1 step that used to stand
    # below this return (build_airport_pavement → to_osm → verify_and_log,
    # unreachable since 3bf14c5f) is DELETED — the catch below is the whole
    # containment: one airport's failure is returned WITH its icao and
    # traceback, never propagated out of the serial loop and never lost as
    # an anonymous dead worker.  (A hard process death — segfault/OOM-kill
    # — still escapes Python and is handled as a dead future in
    # ``_run_build_tasks``.)
    try:
        # ONE machine slot for the whole build (issue #1225): taken by the
        # parent before this worker process was started, or here on the
        # serial path, where the tile's own process waits for it.
        # #2267: this process's slots (its pools' too) carry its airport
        _SLOTS.name_process("airport %s" % icao)
        if _SLOT_HELD_BY_PARENT:
            return _one_flight_build(task)
        import time as _time
        queued_at = _time.time()
        with _SLOTS.take(1):
            return _one_flight_build({**task, "queued_at": queued_at,
                                      "granted_at": _time.time()})
    except Exception as _e:
        return {"icao": icao, "ok": False, "stage": "build",
                "engine": _engine_v2.ENGINE_V2, "error": f"[v2] {_e}",
                **_FAIL.record_fields(_e),
                "traceback": _tb.format_exc()}


# Seconds a pool worker gets to exit after its last result was collected,
# and seconds the progress Manager gets to shut down, before each is
# terminated by force.  Every result is already in hand at teardown time,
# so nothing built is lost by killing a straggler — only its exit.
POOL_TEARDOWN_SECONDS = 20.0
MANAGER_SHUTDOWN_SECONDS = 10.0
# Seconds a straggler gets to honour SIGTERM before it is killed, and the
# shared budget the KILLED children are then polled for until the kernel
# has reaped them.  A kill cannot be refused, so the second budget buys
# reap latency only -- but ``join`` measures WALL CLOCK, and a 2-core CI
# runner under ``-n auto`` can deschedule the parent for a whole budget
# while the child is dying (#118, #140, #169).
POOL_SIGTERM_GRACE_SECONDS = 2.0
POOL_REAP_SECONDS = 5.0
POOL_REAP_POLL_SECONDS = 0.02


def _teardown_pool(ex, results: list, futs: dict, pending, *,
                   deadline_s: float = POOL_TEARDOWN_SECONDS) -> None:
    """Bounded teardown of the per-airport ProcessPool.

    ``shutdown(wait=True)`` — what ``with ProcessPoolExecutor`` does on
    exit — joins each worker process with no deadline.  A worker that
    has returned its result but cannot finish exiting (a non-daemon
    thread it never joined, an atexit hook blocked on a lock, a Manager
    proxy decref against a dead server) holds the whole tile there,
    with every airport's result already collected and the results loop
    never reached.  Here the pool is asked to stop WITHOUT waiting, its
    processes are joined against ``deadline_s`` shared across all of
    them, and any straggler is terminated (then killed) — each one
    named by pid and by what it was last known to be doing — so the
    caller always proceeds to process what it collected.
    """
    import time as _time
    # Read the process map BEFORE shutdown: ``shutdown`` drops the
    # executor's reference to it (``_processes = None``) whether or not
    # it waits, and a helper that reads it afterwards joins nothing —
    # the wedge then merely moves to interpreter exit, where the
    # executor's management thread is joined and joins the worker.
    procs = list((getattr(ex, "_processes", None) or {}).values())
    try:
        ex.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass
    if not procs:
        return
    # pid → last-known task: the airport whose result this worker
    # returned (the result carries the worker's pid), else one of the
    # airports still without a result.
    done_by_pid = {}
    for r in results:
        _pid = r.get("worker_pid")
        if _pid is not None:
            done_by_pid[_pid] = r.get("icao")
    unfinished = sorted(futs[f] for f in pending if f in futs) \
        if pending else []
    t_end = _time.time() + deadline_s
    stragglers = []
    # "Has it exited" is read off the SENTINEL (``pool.exited``), never off
    # ``join`` + ``is_alive``: the executor's own thread joins the same
    # processes after ``shutdown(wait=False)``, and whichever ``waitpid``
    # loses reads "no such child" as STILL RUNNING — a clean 4 s run then
    # said "did not exit within 10s" and sent SIGTERM to a reaped pid.
    for p in procs:
        if not _v2_pool.exited(p, t_end - _time.time()):
            stragglers.append(p)
    for p in stragglers:
        last = done_by_pid.get(p.pid)
        if last:
            what = "last completed " + str(last)
        elif unfinished:
            what = "no result returned; still unfinished: " + \
                ", ".join(unfinished)
        else:
            what = "no result returned"
        UI.lvprint(0, "   Auto-patch: worker pid", p.pid, "did not exit",
                   "within {:.0f}s of the last result ({});".format(
                       deadline_s, what), "terminating it.")
        try:
            p.terminate()
        except Exception:
            pass
    if stragglers:
        t_kill = _time.time() + POOL_SIGTERM_GRACE_SECONDS
        killed = []
        for p in stragglers:
            if not _v2_pool.exited(p, t_kill - _time.time()):
                UI.lvprint(0, "   Auto-patch: worker pid", p.pid,
                           "ignored SIGTERM; killing it.")
                try:
                    p.kill()
                except Exception:
                    pass
                killed.append(p)
        _reap_or_name(killed, "worker pid")


def _reap_or_name(killed: list, what: str) -> None:
    """Wait for SIGKILLed children to be REAPED, then NAME any that were
    not -- the last step of every bounded teardown here.

    A kill cannot be refused, so what remains after one is reap latency.
    But a per-child ``join(timeout=...)`` measures wall clock, not
    progress: on a loaded 2-core runner the parent can be descheduled for
    the whole budget while the child is already dying.  The old code spent
    one unchecked 2 s join per child and returned whatever came of it, so
    teardown could hand back a live, unreaped child AND say nothing about
    it -- the caller (and the twin on the next line) then reads
    ``is_alive()`` as True with no log line to attribute it to (#118,
    #140, #169).

    So the killed children are polled here against ONE shared deadline
    (``pool.exited`` reads the sentinel and reaps what it finds gone) and each one still alive when it expires is named.  The contract
    is unchanged -- a BOUNDED return, never the unbounded
    ``shutdown(wait=True)`` -- with the reap now either confirmed or
    reported."""
    if not killed:
        return
    import time as _time
    t_reap = _time.time() + POOL_REAP_SECONDS
    while True:
        if all(_v2_pool.exited(p) for p in killed):
            return
        if _time.time() >= t_reap:
            break
        _time.sleep(POOL_REAP_POLL_SECONDS)
    for p in killed:
        if not _v2_pool.exited(p):
            UI.lvprint(0, "   Auto-patch:", what, p.pid,
                       "survived SIGKILL and was not reaped within",
                       "{:.0f}s; abandoning it.".format(POOL_REAP_SECONDS))


def _shutdown_manager(mgr, *,
                      deadline_s: float = MANAGER_SHUTDOWN_SECONDS) -> None:
    """Shut the progress-queue Manager down on a deadline.

    ``SyncManager.shutdown`` sends the server a shutdown request over a
    fresh connection and joins its process; a server whose accepter is
    wedged never answers, and the request blocks the tile.  Run it on a
    daemon thread, wait ``deadline_s``, then terminate the server
    process directly (the queue it served is drained by then; nothing
    it holds is needed)."""
    import threading as _th
    t = _th.Thread(target=lambda: _swallow(mgr.shutdown), daemon=True)
    t.start()
    t.join(deadline_s)
    if not t.is_alive():
        return
    proc = getattr(mgr, "_process", None)
    UI.lvprint(0, "   Auto-patch: progress manager (pid",
               getattr(proc, "pid", "?"), ") did not shut down within",
               "{:.0f}s; terminating it.".format(deadline_s))
    if proc is not None:
        killed = []
        try:
            proc.terminate()
            proc.join(timeout=POOL_SIGTERM_GRACE_SECONDS)
            if proc.is_alive():
                proc.kill()
                killed.append(proc)
        except Exception:
            pass
        # Same reap contract as the pool's: the manager's server process
        # must be confirmed reaped before this returns, or named.
        _reap_or_name(killed, "progress manager pid")


def _swallow(fn) -> None:
    try:
        fn()
    except Exception:
        pass


def _terrain_gigabytes(dem) -> float:
    """What the tile's raster holds in memory, in every build's process."""
    raster = getattr(dem, "alt_dem", None)
    return float(getattr(raster, "nbytes", 0) or 0) / (1 << 30)


def _run_airport_builds(tasks: list, dem, _report_terminal) -> list:
    """Build every airport of the tile — in parallel, one slot-granted
    worker each, or serially — and return their status records."""
    from . import config as _cfg
    from . import slot_gated_pool as _GATED
    from o4_engine import airport_time_model as _times
    import time as _time
    results: list[dict] = []
    gate = _BUILDS.Gate({"airport %s" % t["icao"]: _times.job(
        t["icao"], terrain_gb=_terrain_gigabytes(dem)) for t in tasks},
                        [tasks[0].get("tile_lat", 0), tasks[0].get("tile_lon", 0)])
    # a lone airport runs in a worker too while the app may pause builds
    # (#2307): only a worker's build waits in the plan and can be paused
    if _cfg.PARALLEL_AIRPORTS and (len(tasks) > 1 or gate.open()):
        import concurrent.futures as _cf
        import multiprocessing as _mp
        import queue as _queue
        # The machine budget is shared with every tile of the session
        # (issue #1225): opened BEFORE any worker so they inherit it.
        _slots_cap = _SLOTS.ensure_session()[1]
        n = min(_cfg.parallel_airports_worker_count(len(tasks)), _slots_cap)
        UI.lvprint(0, "   Auto-patch: building", len(tasks), "airports (" +
                   ", ".join(t["icao"] for t in tasks) +
                   ") in parallel across", n, "workers (machine budget:",
                   _slots_cap, "slots shared by every tile of the session).")
        mgr = None
        try:
            ctx = _mp.get_context("spawn")
            mgr = _start_manager(ctx)
            pq = mgr.Queue()

            def _drain_progress() -> None:
                # Print each worker's pending phase events on the MAIN thread
                # (same thread as the serial UI, so no GUI-thread hazard).  Keeps
                # the window alive while airports build in the background.
                while True:
                    try:
                        _icao, _step, _tot, _lab, _eta = pq.get_nowait()
                    except _queue.Empty:
                        break
                    except Exception:
                        break
                    UI.lvprint(0, "   Auto-patch: {} [{}/{}] {}".format(
                        _icao, _step, _tot, _lab))
                    UI.auto_patch_progress(_icao, _step, _tot, _lab,
                                           eta_total_s=_eta)

            # ONE single-use worker per airport, started only once its
            # machine slot is granted (``slot_gated_pool``; issue #1225:
            # an executor of ``n`` workers spawned them all up front and
            # each queued for a slot already resident).  Each executor is
            # torn down by ``_teardown_pool`` on a deadline, never by the
            # unbounded ``shutdown(wait=True)`` of a ``with`` block (tile
            # +40-004, 2026-09-03: a worker that could not exit wedged the
            # tile with every result in hand).
            # issue #1706: the airport builds still running — each child's
            # pools take ``cores // live`` (``pool.set_share``), not
            # ``cores // n`` for the whole of a long pole's build
            live = ctx.Value("i", 0)

            _queued_at = _time.time()

            def _start(t):
                with live.get_lock():
                    live.value += 1
                ex = _cf.ProcessPoolExecutor(
                    max_workers=1, mp_context=ctx, initializer=_init_worker,
                    initargs=(dem, pq, n, True, live))
                # the slot wait and the worker's start, in its phase clocks
                return ex, ex.submit(_build_write_verify_one, {
                    **t, "job": gate.jobs.get("airport %s" % t["icao"]),
                    "queued_at": _queued_at, "granted_at": _time.time()})

            def _done(t, fut):
                with live.get_lock():
                    live.value -= 1
                # THE DEAD FUTURE KEEPS ITS AIRPORT'S NAME (H1): a hard
                # worker death (SIGKILL / OOM / segfault) escapes Python
                # and its result would carry no icao.
                try:
                    r = fut.result()
                except Exception as _e:         # a worker died hard
                    r = {"icao": t["icao"], "ok": False,
                         "stage": "worker", "error": str(_e)}
                if UI.red_flag and not r.get("ok"):
                    return                      # stopped: no airport failed
                results.append(r)
                _report_terminal(r)

            def _teardown(ex, fut, t):
                _teardown_pool(ex, results, {fut: t["icao"]},
                               set() if fut.done() else {fut})

            needs = {t["icao"]: _times.booking_gigabytes(t["icao"]) for t in tasks}
            _GATED.run(_times.longest_first(tasks), width=n, start=_start, on_done=_done,
                       label=lambda t: "airport %s" % t["icao"],
                       gb=lambda t: needs[t["icao"]], defer=_flight_is_held, gate=gate,
                       stop=lambda: bool(UI.red_flag),
                       teardown=_teardown, on_tick=_drain_progress,
                       on_wait=lambda: UI.lvprint(
                           0, "   Auto-patch: waiting for a machine slot "
                              "(the session's budget is in use)."))
            _drain_progress()                        # flush trailing events
        except Exception as _e:      # pool/manager setup failed → serial fallback
            if results:
                # NOT a setup failure: the pool broke (or its shutdown
                # raised) AFTER results were collected.  Re-running the
                # whole tile serially here would silently rebuild airports
                # that already wrote their patch — and, worse, would
                # DISCARD the failure records that are the whole point of
                # this pass.  Keep what we have; the verification below
                # judges it.
                UI.lvprint(0, "   Auto-patch: parallel pool ended abnormally"
                           " (", str(_e), ") — keeping the",
                           len(results), "collected result(s).")
            else:
                UI.lvprint(0, "   Auto-patch: parallel build unavailable (",
                           str(_e), ") — falling back to serial.")
                results = []
                for t in tasks:
                    r = _build_write_verify_one(t)
                    results.append(r)
                    _report_terminal(r)
        finally:
            if mgr is not None:
                _shutdown_manager(mgr)
    else:
        results = []
        for t in tasks:
            r = _build_write_verify_one(t)
            results.append(r)
            _report_terminal(r)

    return results


def _run_build_tasks(tasks: list, tile, auto_patched: list,
                     verify_debug_path: str) -> None:
    """Run the collected per-airport build tasks — in parallel across airports
    when ``O4_PARALLEL_AIRPORTS`` is set and there is more than one, otherwise
    serially (behaviourally identical to the old inline loop).  All console
    logging + the verify-log concatenation happen HERE (main process) so
    parallel workers never race or interleave.  Appends built ICAOs to
    ``auto_patched`` in task order for stable output."""
    if not tasks:
        return
    import time as _time
    # The manifest verification's freshness datum (H1).  Filesystem mtimes
    # have ~1 s granularity on some filesystems, so back it off a second:
    # the check must never call a patch this pass DID write "stale".
    _pass_started_at = _time.time() - 1.0
    dem = getattr(tile, "dem", None)
    # Truncate the shared verify debug log once per build pass.
    try:
        open(verify_debug_path, "w", encoding="utf-8", newline="\n").close()
    except OSError:
        pass
    _set_worker_dem(dem)            # the serial path reads this module global too
    _seed_pack_walks(tasks)

    # Open/refresh the auto-patch progress window with a row per airport (a
    # no-op on the command line / in tests). Phase updates below fill each row.
    UI.auto_patch_begin([t["icao"] for t in tasks])

    # Airports whose done/fail row state was already sent as their build
    # finished (the ordered results loop below must not send a second
    # terminal event — update_airport would recreate the row a finished
    # airport already vacated).
    _progress_reported: set[str] = set()

    def _report_terminal(r: dict) -> None:
        # Send an airport's done/fail row state the moment its build
        # ends — the ordered results loop only runs after EVERY airport
        # finishes, and a completed row must not sit at its last phase
        # until the slowest airport in the tile completes.
        _ricao = r.get("icao")
        if not _ricao:
            return
        _progress_reported.add(_ricao)
        if r.get("ok"):
            _note_phases(r)
            UI.auto_patch_progress(
                _ricao, 1, 1,
                "Done ({:.1f}s)".format(r.get("build_s", 0.0)),
                status="done")
        else:
            UI.auto_patch_progress(
                _ricao, 1, 1,
                "FAILED ({})".format(r.get("stage", "?")),
                status="fail")

    # The tile's step slot is LENT while this process only waits on the
    # airport workers it starts — each holds its own (issue #1225).
    with _SLOTS.lend():
        results = _run_airport_builds(tasks, dem, _report_terminal)
    if UI.red_flag and len(results) < len(tasks):
        return                    # stopped: what did not run is no failure

    # Process results in TASK order (stable logs / auto_patched ordering).
    by_icao = {r.get("icao"): r for r in results if r.get("icao")}
    failures: list[dict] = []
    for t in tasks:
        r = by_icao.get(t["icao"]) or {"icao": t["icao"], "ok": False,
                                       "stage": "missing", "error": "no result"}
        icao = t["icao"]
        if not r.get("ok"):
            stage = r.get("stage", "?")
            if icao not in _progress_reported:
                UI.auto_patch_progress(icao, 1, 1,
                                       "FAILED ({})".format(stage),
                                       status="fail")
            if stage == "write":
                UI.lvprint(0, "   Auto-patch: Failed to write",
                           t["auto_patch_file"], ":", r.get("error"))
            elif stage == "solve":
                # v2: the LP could not satisfy the law (or v2 refused).
                # The IIS rides in ``traceback`` into the verify debug
                # log below; the console gets the one-line verdict.
                UI.lvprint(0, "   Auto-patch: v2 solve FAILED for", icao,
                           ":", r.get("error"))
            else:
                UI.lvprint(0, "   Auto-patch: Pavement builder FAILED for",
                           icao, "(", stage, "):", r.get("error"))
            # Persist the full traceback to the per-tile verify debug log so the
            # cause of a dropped patch is recoverable (the console only shows the
            # one-line error).
            _trace = r.get("traceback")
            if _trace:
                try:
                    with open(verify_debug_path, "a", encoding="utf-8",
                              newline="\n") as _lf:
                        _lf.write("\n=== {} build FAILED ({}) ===\n{}\n".format(
                            icao, stage, _trace))
                except OSError:
                    pass
            failures.append({"icao": icao, "stage": stage,
                             "error": str(r.get("error")
                                          or "no further detail"),
                             # the cause the worker named, when it could
                             **{k: r[k] for k in ("code", "params")
                                if r.get(k)}})
            continue
        UI.vprint(1, "   Auto-patch: Generated", icao,
                  "(" + r["summary"] + ")")
        # Provenance summary at default verbosity — one line per airport at
        # patch completion (sha, active gate count + drift, DEM inset origin;
        # the raw-base-DEM case reads as a warning).
        _plog = r.get("provenance_log")
        if _plog:
            UI.lvprint(0, _plog)
        # v2's per-stage lines (load/planar/constraints/solve/emit/verify
        # counts and walls), printed here by the main process in task
        # order — a worker never writes the shared console.
        # The work pool's account prints at verbosity 0 (issue #395,
        # ``engine_v2.v2_line_verbosity``).
        for _ln in r.get("log_lines") or ():
            UI.vprint(_engine_v2.v2_line_verbosity(_ln), "   [v2]", _ln)
        # spec §56 (3) (owner RULINGS 2026-10-07c (6) "warn and explain"):
        # one warning-level line per building pad the apron could not be
        # welded to within the grade caps — the app renders it
        for _w in r.get("warnings") or ():
            UI.loud_warning("   Auto-patch: " + icao + ": " + _w)
        auto_patched.append(icao)
        if r.get("verify_err"):
            UI.lvprint(0, "   Auto-patch: verification error for", icao,
                       ":", r["verify_err"])
        # Concatenate this airport's verify-log part into the shared log.
        part = r.get("verify_log_path")
        if part and os.path.exists(part):
            try:
                with open(part, encoding="utf-8", errors="replace") as _pf, \
                        open(verify_debug_path, "a", encoding="utf-8",
                             newline="\n") as _lf:
                    _lf.write(_pf.read())
                os.remove(part)
            except OSError:
                pass
        if icao not in _progress_reported:
            _note_phases(r)
            UI.auto_patch_progress(icao, 1, 1,
                                   "Done ({:.1f}s)".format(r["build_s"]),
                                   status="done")
        UI.lvprint(0, "   Auto-patch:", icao,
                   f"took {r['build_s']:.1f}s (verify {r['verify_s']:.1f}s)")
        # THE `emitted` PERSISTENCE IS RETIRED (R3 step 4; RULINGS
        # "OBJECT PADS: EMISSION-TIME RELATIVE").  This is where an
        # airport's emitted pads used to be folded back into the tile's
        # pad sidecar so the NEXT build could re-emit them after their
        # requests converged away — the cross-build memory the owner
        # retired, and the mechanism that made a pad population depend on
        # how many times the tile had been built.  Pads are now derived
        # in-run from the pad frame and this build's own solved patch, so
        # there is nothing to remember: ``object_pad_records`` travel back
        # on the result for the log and the verifier and stop there.

    _record_pack_ground(tile, [by_icao.get(t["icao"]) or {} for t in tasks])

    # ── THE MANIFEST VERIFICATION (H1) ──────────────────────────────────
    # Every airport in ``tasks`` was collected BECAUSE it needs a rebuild,
    # so a completed pass owes exactly one artefact pair per task: the
    # ``*_auto.patch.osm`` and its ``.axes.json`` sidecar.  This is the
    # EXACT mismatch of the 2026-08-30 incident — ``build_airport_pavement``
    # recorded its phase times in ``~/.ortho4xp/auto_patch_build_times``
    # and the patch write never ran — and it is checked against the DISK,
    # not against the results, so it holds even when the result itself was
    # lost (dead worker, broken pool, a future that never resolved).  A
    # patch that is present but STALE (predating this pass) counts as
    # absent: that is precisely the file the owner flew.
    for t in tasks:
        icao = t["icao"]
        if any(f["icao"] == icao for f in failures):
            continue                     # already named by its own stage
        patch_path = t["auto_patch_file"]
        sidecar_path = patch_path + ".axes.json"
        missing = [p for p in (patch_path, sidecar_path)
                   if not os.path.isfile(p)]
        if missing:
            failures.append({
                "icao": icao, "stage": "manifest",
                "error": "build reported success but wrote no "
                         + ", ".join(os.path.basename(p) for p in missing)})
            continue
        try:
            stale = os.path.getmtime(patch_path) < _pass_started_at
        except OSError:
            stale = False
        if stale:
            failures.append({
                "icao": icao, "stage": "manifest",
                "error": "build reported success but {} was not rewritten "
                         "(stale patch left on disk)".format(
                             os.path.basename(patch_path))})

    if failures:
        # NAMED, on the engine log and on the JSONL protocol — one
        # ``AutoPatchFailed`` event per airport (never a bare print; the
        # app's client matches the event name as a string literal).
        _fail_build_tasks(failures, os.path.dirname(verify_debug_path))


# ──────────────────────────────────────────────────────────────────────────────
# Main Entry Point
# ──────────────────────────────────────────────────────────────────────────────
def generate_auto_patches(tile, cifp_path: str,
                          taxiway_data=None,
                          building_data=None,
                          dico_airports: dict | None = None,
                          road_data=None,
                          mode: str = "ICAO",
                          stale_road_feeds=(),
                          airport_imagery: dict | None = None) -> list[str]:
    """Generate auto-patch files for all CIFP airports within a tile.

    Scans the CIFP directory for airport data files, parses runway threshold
    data, and writes {ICAO}_auto.patch.osm files into the tile's Patches
    directory.

    Auto-patches cover the full airport surface as a single non-overlapping
    mesh when building data is available:
    1. Runway slope patches from CIFP threshold elevations
    2. Building flattening (flat altitude=N footprints)
    3. Grade-limited transition triangles (taxiways, aprons, surrounding area)

    When no building data is available, falls back to runway-only patches
    using altitude_high/altitude_low rectangles.

    Args:
        tile: Tile object with .lat, .lon, and .dem attributes.
        cifp_path: Path to the CIFP data directory.
        taxiway_data: Optional dict from extract_taxiway_info(), or a
                      zero-arg callable returning one (invoked lazily —
                      see below).
        building_data: Optional dict from extract_building_info(), or a
                       zero-arg callable returning one.
        dico_airports: Optional dict with processed airport data (provides
                       apron geometry and boundaries).
        road_data: Optional dict from extract_road_info(), or a zero-arg
                   callable returning one.

    ``taxiway_data`` / ``building_data`` / ``road_data`` passed as
    callables are resolved only when the first airport survives every
    skip check (manual patch, not-in-tile, up-to-date auto-patch) and
    actually needs a rebuild.  A tile whose patches are all current
    therefore never pays for — or logs — the OSM taxiway/building/road
    extraction.
        mode: "ICAO" (default) only patches airports with a 4-letter ICAO
              code; "All" patches every CIFP airport regardless of code
              format. ("None" is handled at the call site by skipping this
              function entirely.)
        stale_road_feeds: the ``(lat, lon, feed, path)`` road caches
              ``O4_Vector_Map.ensure_auto_patch_road_feeds`` could NOT
              make schema-current (offline, no extract).  The v2 reader
              would refuse each of them inside every airport's worker,
              so the tile says it ONCE and fails the airports that
              needed a rebuild against that one notice (issue #24).
        airport_imagery: ``{airport: (orthophoto path, ...)}`` — the
              airport's own photos the vector step fetched FIRST
              (``O4_Imagery_Prefetch.fetch_airport_imagery``; #1359, owner
              RULINGS 2026-10-26y), read by the terrain witness and stamped
              ``o4_imagery``.

    Returns:
        list: ICAO codes of airports for which auto-patches were generated.
    """
    if not cifp_path or not os.path.isdir(cifp_path):
        UI.vprint(
            1,
            "   Auto-patch: CIFP directory not found at",
            cifp_path,
            ", skipping.",
        )
        return []

    tile_lat = int(floor(tile.lat))
    tile_lon = int(floor(tile.lon))
    patch_dir = FNAMES.patch_dir(tile_lat, tile_lon)

    # Discover which manual patches already exist
    manual_patches = FNAMES.manual_patch_icaos_in(patch_dir)

    auto_patched: list[str] = []
    reused: list[str] = []
    tasks: list[dict] = []          # per-airport build tasks, executed post-loop
    # 1°×1° tiles whose ``airports`` OSM cache the collected builds will
    # read — prefetched in one place before the workers start, so
    # parallel worker processes never issue duplicate Overpass queries
    # for the same tile (each worker would otherwise download any
    # missing tile itself).
    airports_osm_tiles_needed: set[tuple[int, int]] = set()

    # Apply the auto-patch log-verbosity knob for the build (restored
    # after the loop).  Build-time verification still runs at every
    # level — only the chatter volume changes.
    from . import config as _cfg
    _saved_verbosity = UI.verbosity
    UI.verbosity = _cfg.LOG_VERBOSITY

    # THE ENGINE — v2, the only one (owner RULINGS 2026-09-13au retired
    # v1 and its cfg key).  Still carried on every task record: the
    # workers may be spawned processes, and the only channels into one are
    # the task and the pool initializer.
    engine = _engine_v2.resolved_auto_patch_engine(tile)
    UI.lvprint(0, "   Auto-patch: engine", engine,
               "(the law-compliant solver; v1 retired 2026-09-13)")

    # Per-tile verify DEBUG log: the non-user-actionable verify findings
    # (overlap / off-source / within-shape grade — our geometry/solver bugs,
    # not anything the user can fix in the source) are written here instead
    # of being surfaced as [verify] chatter, for an engineer to track down.
    # Truncated once per build pass by _run_build_tasks, which then appends each
    # airport's verify-log part into it (safe under parallel builds).
    _verify_debug_path = os.path.join(patch_dir, "auto_patch_verify_debug.log")

    # Phase 2 (DSF object re-anchor) worklist entries, collected per
    # airport BEFORE the rebuild-skip gate below — an all-current tile
    # must still produce a worklist, or post_mesh silently no-ops after
    # a mesh rebuild (spec section 2.2 / amendment A5).
    object_anchor_worklist_entries: list[dict] = []
    object_anchor_worklist_xplane_root: str | None = None
    # Tile-wide DSF dedupe (realpaths): Phase 2 processes a DSF
    # pack-wide, so a DSF queued by any airport is never queued twice.
    object_anchor_worklist_seen_dsfs: set[tuple[str, str]] = set()
    # Tile-wide memo for the pack scan's airport-invariant work (pack
    # enumeration, per-DSF placement positions).
    object_anchor_worklist_scan_cache: dict = {}

    # Lazy tile-level inputs: callables resolve on the FIRST airport
    # that needs a rebuild, at the tile's own verbosity so their log
    # output matches the eager-path chatter exactly.  All-current tiles
    # never invoke them.
    _inputs_resolved = False
    # Airports CIFP lists that no enabled apt.dat defines — skipped, not
    # failed (see the gate below); surfaced on the tile's build summary.
    skipped_no_apt_dat: list[str] = []
    # Airports whose patch reaches a 1 degree tile this build is not
    # building, under boundary policy "skip" (spec section C.3).
    skipped_boundary: list[str] = []

    def _resolve_lazy_inputs():
        nonlocal taxiway_data, building_data, road_data, _inputs_resolved
        if _inputs_resolved:
            return
        _inputs_resolved = True
        prev_verbosity = UI.verbosity
        UI.verbosity = _saved_verbosity
        try:
            if callable(taxiway_data):
                taxiway_data = taxiway_data()
            if callable(building_data):
                building_data = building_data()
            if callable(road_data):
                road_data = road_data()
        finally:
            UI.verbosity = prev_verbosity
        if taxiway_data is None:
            taxiway_data = {}
        if building_data is None:
            building_data = {}

    # THE PATCH SET (spec §A.3): one derivation site, one spelling of the
    # mode filter.  ``load_airports_and_prepare_dem`` derives it onto the
    # tile; a lab tool calling this function directly gets it recomputed
    # (the selector is pure and cheap apart from the apt.dat scan, which it
    # hands back on the candidate so nothing below re-runs it).
    selection = getattr(tile, "auto_patch_selection", None)
    if selection is None:
        selection = _SELECTION.select_patch_airports(
            tile, cifp_path, mode, manual_icaos=manual_patches)
    _name_unclassified_environment()
    for candidate in selection:
        icao = candidate.icao
        filepath = candidate.cifp_file
        runways = candidate.runways
        if candidate.disposition == "manual":
            UI.vprint(
                2,
                "   Auto-patch: Skipping",
                icao,
                "(manual patch exists).",
            )
            continue
        if candidate.disposition == "no_xplane_root":
            UI.vprint(
                1, "   Auto-patch: Skipping", icao,
                "(cannot resolve X-Plane root from CIFP path).")
            continue

        pairs = pair_runways(runways)
        xp_root = xplane_root_from_cifp_path(cifp_path)

        # Collect the airport's Phase 2 (DSF object re-anchor) worklist
        # entries now, BEFORE the rebuild-skip gate below can `continue`
        # past them — one per (airport, pack), amendment A22.  Airports
        # with no associated DSF or scenery pack simply do not appear.
        # It runs for a ``no_apt_dat`` / ``boundary_skipped`` airport too,
        # exactly as before the selector moved the apt.dat check earlier.
        try:
            worklist_entries = _object_anchor_worklist_entries(
                icao, xp_root, runways, tile_lat, tile_lon,
                object_anchor_worklist_seen_dsfs,
                object_anchor_worklist_scan_cache,
                claim=_airport_claim_lonlat(runways))
            if worklist_entries:
                object_anchor_worklist_entries.extend(worklist_entries)
                object_anchor_worklist_xplane_root = xp_root
        except _DRIVER_EXC as exc:
            UI.vprint(2, "   Auto-patch:", icao,
                      "object-anchor worklist entry failed:", exc)

        # NOT BUILDABLE IS NOT A FAILURE.  CIFP lists airports the
        # install has no apt.dat for (HECP, OTBT, LECU/LECV on 2026-09-03:
        # heliports and fields absent from every enabled pack).  Before H1
        # the pipeline raised "No apt.dat found" per airport and the tile
        # carried on; under H1 that same raise is a ``build``-stage failure
        # and ABORTED all three of the owner's beta tiles after 8–14 min of
        # patch work each.  H1 defends a patch this build OWED and did not
        # write; an airport with no apt.dat owes nothing — it is decided in
        # the SELECTOR, in the main process, before it is queued, so it is
        # never in ``tasks`` and the manifest never expects its patch.
        # Logged at level 0 so the skip is visible in every build log.
        if candidate.disposition == "no_apt_dat":
            UI.lvprint(
                0, "   Auto-patch:", icao,
                "has no apt.dat in this X-Plane install (CIFP lists it; "
                "no enabled scenery pack defines it) — skipped, not built.")
            skipped_no_apt_dat.append(icao)
            continue
        if candidate.disposition == "apt_dat_elsewhere":
            UI.lvprint(0, "   Auto-patch:", icao, candidate.reason)
            skipped_no_apt_dat.append(icao)
            continue
        if candidate.disposition == "boundary_skipped":
            # Spec §C.3 "skip": the same place the no-apt.dat skip lives,
            # so H1's fatal path is not armed for it either.
            UI.lvprint(0, "   Auto-patch:", icao, candidate.reason)
            skipped_boundary.append(icao)
            continue

        apt_dat_selected = candidate.apt_dat

        # Reuse the existing auto-patch when it was built from the
        # apt.dat that would be selected today and that apt.dat is
        # unchanged since — runs BEFORE any expensive per-airport
        # work.  include_patches() picks the file up from disk either
        # way; nothing downstream needs the rebuild.
        auto_patch_file = os.path.join(
            patch_dir, "{}_auto.patch.osm".format(icao)
        )
        imagery_paths = _imagery_of(airport_imagery, icao)
        if _auto_patch_is_current(auto_patch_file, xp_root, icao,
                                  tile=tile, cifp_file=filepath,
                                  apt_dat_now=apt_dat_selected,
                                  imagery_paths=imagery_paths):
            UI.lvprint(
                0, "   Auto-patch:", icao,
                "up to date (build inputs unchanged), reusing existing patch.")
            reused.append(icao)
            continue

        # This airport WILL be rebuilt — now (and only now) pay for the
        # tile-level OSM extraction if it was deferred.
        _resolve_lazy_inputs()

        # Fingerprint the build inputs for the patch about to be written, so
        # the NEXT run can tell whether any of them moved.  Computed here in
        # the main process — the tile DEM's inset provenance and the tile's
        # elevation settings live on ``tile``, which the parallel workers do
        # not receive.  The DSF half is filled in by the build itself (what it
        # actually read) and merged at emit time.  Only rebuilt airports pay
        # for it, including the one extra apt.dat selection.
        freshness_stamps = _freshness_stamps_now(
            tile, xp_root, icao, apt_dat_selected, filepath,
            imagery_paths=imagery_paths)

        # Build runway pair data for elevation interpolation (shared by
        # taxiway and building patch generation)
        rwy_pairs_for_elev = []
        for desig_a, data_a, desig_b, data_b in pairs:
            if data_b is not None:
                rwy_pairs_for_elev.append({
                    "data_a": data_a,
                    "data_b": data_b,
                    "desig_a": desig_a,
                    "desig_b": desig_b,
                })

        has_dem = hasattr(tile, "dem") and tile.dem is not None

        # Collect taxiway and building data for this airport
        airport_taxiways = (
            taxiway_data.get(icao)
            or taxiway_data.get(icao.upper())
            or taxiway_data.get(icao.lower())
        ) if taxiway_data else None
        airport_buildings = (
            building_data.get(icao)
            or building_data.get(icao.upper())
            or building_data.get(icao.lower())
        ) if building_data else None

        # Look up the airport's processed data (aprons, boundary, etc.)
        dico_apt_entry = {}
        if dico_airports:
            dico_apt_entry = (
                dico_airports.get(icao)
                or dico_airports.get(icao.upper())
                or dico_airports.get(icao.lower())
                or {}
            )

        # ── Collect the build task ──────────────────────────────────────
        # The build + write + verify (identical logic for the serial and the
        # parallel paths) is done by ``_build_write_verify_one`` after the loop.
        # ``dico_apt_entry['boundary']`` is currently a reserved slot (auto_patch
        # derives its outline from apt.dat row-130 until a source-of-truth is
        # chosen).  ``current_tile_*`` is the CURRENT tile (not the airport anchor)
        # so tile_cut drops the right pieces for cross-tile airports.
        # Which ``airports`` OSM tile(s) will this build read?  The build
        # anchors at the apt.dat first-runway midpoint; the CIFP
        # threshold mean estimates it to within tens of metres, so the
        # natural tile is floor(mean) — plus the adjacent tile(s) when
        # the estimate sits within EPSILON of a tile boundary, where the
        # two anchors could legitimately floor differently.
        threshold_latitudes = [d["lat"] for d in runways.values()]
        threshold_longitudes = [d["lon"] for d in runways.values()]
        estimated_anchor_latitude = (
            sum(threshold_latitudes) / len(threshold_latitudes))
        estimated_anchor_longitude = (
            sum(threshold_longitudes) / len(threshold_longitudes))
        TILE_BOUNDARY_EPSILON_DEG = 0.02

        def _tile_coordinates_near(estimate: float) -> set[int]:
            coordinates = {int(floor(estimate))}
            coordinates.add(
                int(floor(estimate - TILE_BOUNDARY_EPSILON_DEG)))
            coordinates.add(
                int(floor(estimate + TILE_BOUNDARY_EPSILON_DEG)))
            return coordinates

        for candidate_latitude in _tile_coordinates_near(
                estimated_anchor_latitude):
            for candidate_longitude in _tile_coordinates_near(
                    estimated_anchor_longitude):
                airports_osm_tiles_needed.add(
                    (candidate_latitude, candidate_longitude))

        tasks.append({
            "icao": icao,
            "xp_root": xp_root,
            "taxiway_data": airport_taxiways,
            "boundary": (dico_apt_entry.get("boundary")
                         if dico_apt_entry else None),
            "tile_lat": tile_lat,
            "tile_lon": tile_lon,
            "auto_patch_file": auto_patch_file,
            "verify_log_path": _verify_debug_path + "." + icao + ".part",
            "freshness": freshness_stamps,
            # read by ``engine_v2``, the one per-airport build step.
            "engine": engine,
            "cifp_path": cifp_path,
            "apt_dat_path": apt_dat_selected,
            # the tile's road clamp knobs (v2 road_profile, RULINGS 04t-4)
            "road_grade_limit": getattr(tile, "road_grade_limit", None),
            "lane_width": getattr(tile, "lane_width", None),
            # the airport's own photos (#1359, 26y), read by the witness
            "imagery_paths": imagery_paths,
            # #2129: the tiles that build this airport themselves (a runway
            # threshold on them, ``cifp.airport_in_tile``); ``engine_v2``
            # lays the one solve's piece in every other tile it touches
            "threshold_tiles": sorted({(int(floor(d["lat"])), int(floor(d["lon"])))
                                       for d in runways.values()}),
        })

    # ── STALE ROAD DATA IS SAID ONCE FOR THE TILE, NOT ONCE PER AIRPORT ─
    # (issue #24).  Every airport still in ``tasks`` needs a rebuild, and
    # every rebuild reads the same 3x3 x 2-feed road square that is out
    # of date — so the cause is printed ONCE and each airport gets one
    # short line pointing back at it.  Raised HERE, before the worklist
    # sidecar, before the airports-OSM prefetch (which downloads) and
    # before any worker starts: nothing is spent on a pass whose every
    # airport would die inside ``load_with_report`` on the same file.
    # Each airport still gets its ``AutoPatchFailed`` event; the tile
    # step then builds the tile without them (RULINGS 2026-10-12a).
    #
    # An ALL-CURRENT tile never reaches this: with no rebuild collected
    # there is no reader to refuse, so a stale feed nothing reads is not
    # an abort.
    if tasks and stale_road_feeds:
        notice = stale_road_feed_notice(stale_road_feeds)
        try:
            UI.lvprint(0, "   " + notice)
            _fail_build_tasks([
                {"icao": task["icao"], "stage": "build",
                 "error": STALE_ROAD_FEED_AIRPORT_ERROR,
                 "code": "road_data_stale"}
                for task in tasks], patch_dir)
        finally:
            # ``_fail_build_tasks`` always raises, and the caller's
            # verbosity is only restored by the ``finally`` around
            # ``_run_build_tasks`` further down — which this never
            # reaches.
            UI.verbosity = _saved_verbosity

    # ── Write the Phase 2 worklist sidecar (main process ONLY) ──────────
    # Workers have not started yet; they never write it (amendment A5).
    _write_object_anchor_worklist(
        patch_dir, tile_lat, tile_lon,
        object_anchor_worklist_entries,
        object_anchor_worklist_xplane_root)

    # ── Prefetch the OSM data every collected build will read ────────────
    # Done HERE, in the main process, before any worker starts: each
    # missing tile is downloaded exactly once (one batched Overpass
    # request per tile).  Workers then only ever read cache — without
    # this, workers for airports sharing a tile would race to download
    # it, issuing duplicate Overpass queries.  A failed prefetch is not
    # fatal: the per-airport loader keeps its own download fallback.
    if tasks and airports_osm_tiles_needed:
        from .build_support import ensure_airports_osm_tile_cached
        missing_tiles = sorted(
            tile_coordinates
            for tile_coordinates in airports_osm_tiles_needed
            if not os.path.isfile(FNAMES.osm_cached(
                tile_coordinates[0], tile_coordinates[1], "airports"))
        )
        if missing_tiles:
            UI.lvprint(
                0, "   Auto-patch: prefetching airports OSM data for",
                len(missing_tiles), "tile(s) before building.")
            for (number, (tile_latitude, tile_longitude)) in enumerate(
                    missing_tiles):
                ensure_airports_osm_tile_cached(tile_latitude,
                                                tile_longitude)
                # Completion rate drives the step bar: without it this
                # download-bound phase reads as a silently growing
                # overrun in the front ends' ETA.
                UI.progress_bar(
                    1,
                    int(min((number + 1) * 100 // len(missing_tiles), 99)))

    # ── Execute the collected build tasks ────────────────────────────────
    # Each airport is independent, so with O4_PARALLEL_AIRPORTS they run across a
    # ProcessPool (the tile DEM shared once per worker via the initializer); the
    # MAIN process does all logging + the verify-log concatenation so nothing
    # races or interleaves.  Serial path (default) is behaviourally identical to
    # the old inline loop.
    # THE SOLVE MODEL IS RETIRED (owner RULINGS 2026-09-13bh): the
    # ``solve_model`` cfg key, ``O4_Solve_Model`` and its per-tile
    # ``tile_scope`` publication are gone.  This is v1 code and v1 only
    # ever built with the ITERATIVE core, which is what the constant at
    # the solve dispatch (``route_profile/solve.py``) now reads.
    try:
        UI.vprint(1, "   Auto-patch: solve model", "iterative")
        _run_build_tasks(tasks, tile, auto_patched, _verify_debug_path)
    finally:
        # ``_run_build_tasks`` now RAISES on a failed airport (H1); the
        # caller's verbosity must be restored on that path too.
        UI.verbosity = _saved_verbosity

    if auto_patched:
        UI.vprint(
            0,
            "   Auto-patch: Generated patches for {} airports.".format(
                len(auto_patched)
            ),
        )
    if reused:
        UI.vprint(
            0,
            "   Auto-patch: Reused {} up-to-date existing patches.".format(
                len(reused)
            ),
        )
    if skipped_no_apt_dat:
        UI.vprint(
            0,
            "   Auto-patch: Skipped {} CIFP airport(s) with no apt.dat for "
            "them in this install: {}.".format(len(skipped_no_apt_dat),
                                       ", ".join(skipped_no_apt_dat)))
    if skipped_boundary:
        UI.vprint(
            0,
            "   Auto-patch: Skipped {} airport(s) on a tile boundary by "
            "your boundary choice: {}.".format(len(skipped_boundary),
                                               ", ".join(skipped_boundary)))
    if not auto_patched and not reused:
        UI.vprint(2, "   Auto-patch: No airports with CIFP data in this tile.")

    return auto_patched


