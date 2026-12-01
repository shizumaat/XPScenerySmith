"""Coastal bathymetry band: measured seabed depth along a tile's shoreline.

Spec: ``docs/specs/coastal-bathymetry-spec.md`` (sections 3-5).  The band
mirrors the coastline elevation band (``O4_Elevation_Level``): the tile's
10 x 10 grid of 0.1 degree cells is filtered to the cells near the
OpenStreetMap coastline (and, best-effort, near large cached inland
water), each missing cell is fetched through the provider machinery from
a ``role=bathymetry`` elevation provider, and the fetched cells mosaic
into one band VRT consumed by the masks step (depth-graded water alpha)
and the DSF step (the X-Plane 12 ``sea_level`` raster).

Not to be confused with the legacy ``O4_Bathymetry`` module, which recuts
water triangles and grades their depth ratio from the distance masks.

Auto mode (``masks_use_DEM_too="auto"``) additionally gates the cells to
within ``bathymetry_airport_radius_km`` (default 20, 0 = whole
shoreline) of an apt.dat airport: measured depth matters when flying
low, and beyond the radius the masks keep the distance fade plus the
mapped shallow-water fallback.  Explicit ``True`` fetches the whole
shoreline band.

Failures never raise out of :func:`ensure_bathymetry_band`; they degrade
loudly through ``UI.vprint`` and return ``None`` (legacy behaviour).

Concurrency and progress (added 2026-07-16 after +37-009/PORTUGALTIDAL
exposed both gaps): the band directory is guarded by a stale-aware
``fetch.lock`` so two engine processes never race on cell files or
``index.json`` — the second fetcher waits and resumes from the first
one's cells; every cell/stamp/VRT write is temp-file + ``os.replace``
atomic; cached cells are integrity-checked before being trusted; and
cell completions report cells-done/total through ``UI.vprint`` and
``UI.progress_bar`` (foreground waits only) so the GUI's step progress
moves during multi-hour first fetches.
"""

import datetime
import json
import os
import socket
import threading
import time
from typing import Optional

try:
    from osgeo import gdal

    gdal.UseExceptions()
    has_gdal = True
except ImportError:
    has_gdal = False

import O4_Bathymetry_Source_Revision as SOURCE_REVISION
import O4_Download_Manager as DOWNLOADS
import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_Held_File as HELD
import O4_Process_Liveness as PROC
import O4_UI_Utils as UI
from elevation_access.failures import warp_failure_is_transient

# One flat resolution tier: mask pixels at zoomlevel 16 are ~2.4 m but a
# 10 m depth grid is beyond visually sufficient for water transparency
# and keeps a 0.1 degree cell around 4 MB (spec section 3).
BATHYMETRY_CELL_DEGREES = 0.1
BATHYMETRY_CELL_RESOLUTION_M = 10.0
# The band extends one cell ring BEYOND the 1 degree tile: mask squares
# and the DSF raster's post grid straddle tile edges, and a band clamped
# to the tile leaves each neighbour's copy of a shared mask square blind
# on the other side of the line (the 37N seam at the Ria Formosa,
# 2026-07-16).  Overhang cells resolve to the OWNING tile's canonical
# cell files, so two adjacent builds fetch each shared cell once.
BAND_OVERHANG_CELLS = 1

# Inland water bodies smaller than this (square kilometres) do not pull
# band cells; matches the masking intuition that only sea-sized water
# gets measured-depth treatment.
MINIMUM_INLAND_WATER_KM2 = 4.0

# Inland water pulls cells at this fixed tight reach, NOT the coastline's
# configurable bathymetry_band_km: terrain lidar carries no depths for
# rivers and reservoirs, so wide inland bands only multiply first-fetch
# time (Faro: 34 of 59 cells followed the Guadiana for no mask benefit,
# measured 2026-07-16).
INLAND_WATER_BAND_KM = 1.0

# Auto-mode airport gate (spec section 3, ruling 2026-07-16): measured
# depth matters when flying low, and flying low happens around airports,
# so "auto" only fetches shoreline cells within
# ``bathymetry_airport_radius_km`` (default below, 0 = the whole
# shoreline) of an enabled anchor.  Beyond the radius the masks keep the
# distance fade plus the mapped shallow-water fallback — fine from
# altitude.  Explicit ``True`` always fetches the whole shoreline band.
DEFAULT_AIRPORT_RADIUS_KM = 20.0

# Which apt.dat anchor types gate the band, each behind its own tile
# cfg checkbox (ruling 2026-07-16: users pick the anchors matching how
# they fly): (tile attribute, O4_Airport_Index category, default).
# Heliports default OFF — apt.dat carries ~7k of them (hospital pads,
# private platforms), each projecting a full radius disk, and they
# dilute the gate badly in dense regions (probe 2026-07-16: +37-009's
# kept cells 70 -> 90 of 100 from heliports alone).
ANCHOR_CATEGORY_SETTINGS = (
    ("bathymetry_near_icao_airports", "icao_airport", True),
    ("bathymetry_near_other_airports", "airport", True),
    ("bathymetry_near_seaplane_bases", "seaplane_base", True),
    ("bathymetry_near_heliports", "heliport", False),
)

# Concurrent cell fetches. The first missing cell fetches alone to warm
# the provider's authenticated session (avoiding a sign-in stampede);
# the rest fan out. The parallel build orchestrator classes steps as
# network/compute with caps so providers see bounded, polite load
# (docs/specs/parallel-tile-builds.md) — the band fan-out honours the
# same convention by dividing its workers among concurrent tile builds,
# exactly like the DDS conversion slots do.
CELL_FETCH_WORKERS = 8


def _cell_fetch_worker_count(cell_count: int) -> int:
    from O4_Parallel_Utils import parallel_sibling_count

    shared = max(2, CELL_FETCH_WORKERS // parallel_sibling_count())
    return min(shared, cell_count)

# masks_use_DEM_too="auto" only fetches a provider into this BAND when its
# native resolution is at least this fine: the global fallbacks (GEBCO,
# 450 m) barely resolve the shoreline, so in auto mode they reach the masks
# only as O4_Bathymetry_Coarse's soft sea alpha.  Explicit True and the DSF
# sea_level raster synthesis use any provider here.
AUTO_MODE_MAXIMUM_RESOLUTION_M = 50.0

NO_COVERAGE = "no_coverage"


def _read_band_stamp(stamp_path: str) -> dict:
    """The previous ``index.json`` content, or an empty dict."""
    try:
        with open(stamp_path, "r") as stamp_file:
            return json.load(stamp_file)
    except (OSError, ValueError):
        return {}


def _read_current_stamp(stamp_path: str, definitions) -> dict:
    """The stamp with negatives from a superseded provider source dropped
    (:mod:`O4_Bathymetry_Source_Revision`).  In memory only: the file
    changes when a pass has something new to record."""
    return SOURCE_REVISION.healed_stamp(
        _read_band_stamp(stamp_path), definitions, _stem_provider)


def _write_band_stamp(stamp_path: str, stamp: dict) -> None:
    """Persist the band stamp; the disk state both steps re-read.

    Written to a pid-suffixed sibling then :func:`os.replace`d so a
    concurrent reader (another engine process resuming the same band)
    never sees a half-written ``index.json``.
    """
    os.makedirs(os.path.dirname(stamp_path), exist_ok=True)
    temporary_path = "%s.part%d" % (stamp_path, os.getpid())
    with open(temporary_path, "w", newline="\n") as stamp_file:
        json.dump(stamp, stamp_file, indent=1)
    os.replace(temporary_path, stamp_path)


# =====================================================================
# The stamp as fetch-admission STATE (2026-09-04)
# =====================================================================
# ``index.json`` is corpus-adjacent knowledge in the shared data repo
# (refresh scope ``dem``): which cells were fetched, which are durable
# provider negatives, and which gatings have run to a settle.  It gets no
# churn allowance in the harness write guard, so a settled warm pass must
# produce NO write at all — the stamp changes only when information
# arrives.  Measured 2026-09-04 (+25+051, OTHH): the masks step (auto →
# fine providers only → CORALATLAS) and the DSF step (all providers →
# GEBCO2024) each rewrote the stamp with THEIR provider and gating and
# the masks writer dropped the other provider's ``ok`` cells — two
# shared-repo writes per tile build carrying zero new information, and
# the write guard refused the first of them (rc 1 in step 3).
#
# Stamp shape (a superset of the legacy one, read back compatibly):
#   provider  — the provider the last writing pass settled on (legacy)
#   gating    — that pass's gating key (legacy)
#   cells     — EVERY cell outcome of EVERY provider, merged across passes
#   checked   — last write date (never a reason to write)
#   gatings   — {gating key text: {"provider": code, "reached": [codes]}}
#               one record per gating that ran to a settle: ``reached``
#               is the provider list that pass walked (best-first, up to
#               and including the one it settled on), the evidence a later
#               pass with a narrower gating needs to know it would fetch
#               nothing without re-deriving the geometry.


def _stamp_cells(stamp: dict) -> dict:
    return SOURCE_REVISION.stamp_map(stamp, "cells")


def _gating_key_text(gating_key) -> str:
    """The JSON text of a gating key: the ``gatings`` map key."""
    return json.dumps(
        [bool(gating_key[0]), bool(gating_key[1]), float(gating_key[2])]
    )


def _recorded_gatings(stamp: dict) -> dict:
    """``{gating key text: record}`` from a stamp, legacy shape included.

    A legacy stamp (``provider`` + ``gating``, no ``gatings``) is one
    record: the pass wrote its stamp after every provider it walked, so
    the ``provider`` on disk is the one it settled on, and ``reached``
    is derived from the current registry order by the reader.
    """
    out = {}
    gatings = stamp.get("gatings")
    if isinstance(gatings, dict):
        for text, record in gatings.items():
            if isinstance(record, dict):
                out[text] = dict(record)
    legacy = stamp.get("gating")
    if (
        "gatings" not in stamp        # a stamp from before the map existed
        and isinstance(legacy, (list, tuple))
        and len(legacy) == 3
        and stamp.get("provider")
    ):
        try:
            text = _gating_key_text(legacy)
        except (TypeError, ValueError):
            text = None
        if text is not None and text not in out:
            out[text] = {"provider": stamp["provider"], "reached": None}
    return out


def _admitted_definitions(definitions, fine_nearshore_only: bool,
                          intertidal_ok: bool):
    """The providers a pass with this gating walks, best-first.

    Returns ``(admitted, intertidal_only, coarse_only)``: the two rejected
    lists exist so the fetch pass can explain an empty admission.  ONE
    derivation, shared by the fetch pass and the admission predicate —
    a predicate filtering providers differently from the pass it
    predicts is exactly the two-instruments defect.
    """
    admitted = list(definitions)
    intertidal = []
    if not intertidal_ok:
        intertidal = [d for d in admitted if d.get("intertidal")]
        admitted = [d for d in admitted if d not in intertidal]
    coarse = []
    if fine_nearshore_only:
        coarse = [
            d for d in admitted
            if float(d.get("native_resolution_m", 1e9))
            > AUTO_MODE_MAXIMUM_RESOLUTION_M
        ]
        admitted = [d for d in admitted if d not in coarse]
    return (admitted, intertidal, coarse)


def _cell_stem_suffix(code: str) -> str:
    """``"_<code>_10m"`` — how a cell stem names its provider."""
    probe = FNAMES.bathymetry_band_cell(
        0, 0, 0, 0, code, BATHYMETRY_CELL_RESOLUTION_M)
    return os.path.splitext(os.path.basename(probe))[0][len("cell_00_00"):]


def _stem_provider(stem: str, codes) -> Optional[str]:
    """The provider code a stamped cell stem belongs to, or ``None``."""
    basename = stem.partition("@")[0]
    for code in codes:
        if basename.endswith(_cell_stem_suffix(code)):
            return code
    return None


def _settling_record(stamp: dict, definitions, wanted_key):
    """``(record, identical)`` for the recorded gating that settles
    ``wanted_key``, or ``(None, False)`` — would a pass with that gating
    fetch nothing, by the stamp alone?

    A recorded gating DOMINATES the wanted one when: same intertidal
    admission, a band at least as wide (the wanted cell set is then a
    subset — the airport-radius gate of the fine-only mode only ever
    removes cells), and every provider the wanted pass would walk was
    walked by the recorded pass (its ``reached`` list) — a walked
    provider has every cell of the wider set settled, fetched or a
    durable negative.  The wanted pass stops where the recorded pass
    settled when the two gatings are identical (same cells, same
    provider yields again); otherwise every wanted provider must have
    been reached.  An identical record wins over a merely dominating
    one (its mosaic is the wanted pass's mosaic).  Conservative in every
    unknown: an unreadable record, a provider no longer in the registry,
    a fine-only record judging an all-provider pass — none settles.
    """
    wanted = [
        d["code"] for d in _admitted_definitions(
            definitions, bool(wanted_key[0]), bool(wanted_key[1]))[0]
    ]
    if not wanted:
        return ({"provider": None, "reached": [], "mosaic": []}, True)
    dominating = None
    for text, record in _recorded_gatings(stamp).items():
        try:
            key = json.loads(text)
            (recorded_fine, recorded_intertidal, recorded_km) = (
                bool(key[0]), bool(key[1]), float(key[2]))
        except (TypeError, ValueError, IndexError):
            continue
        if recorded_intertidal != bool(wanted_key[1]):
            continue
        if recorded_km + 1e-9 < float(wanted_key[2]):
            continue
        if recorded_fine and not bool(wanted_key[0]):
            continue
        settled_on = record.get("provider")
        reached = record.get("reached")
        if not isinstance(reached, list):
            walked = [
                d["code"] for d in _admitted_definitions(
                    definitions, recorded_fine, recorded_intertidal)[0]
            ]
            if settled_on not in walked:
                continue
            reached = walked[: walked.index(settled_on) + 1]
        identical = (
            recorded_fine == bool(wanted_key[0])
            and abs(recorded_km - float(wanted_key[2])) <= 1e-9
        )
        dominated = True
        for code in wanted:
            if code not in reached:
                dominated = False
                break
            if identical and code == settled_on:
                break
        if not dominated:
            continue
        if identical:
            return (record, True)
        if dominating is None:
            dominating = record
    return (dominating, False) if dominating is not None else (None, False)


def _gating_is_settled(stamp: dict, definitions, wanted_key) -> bool:
    """See :func:`_settling_record`."""
    return _settling_record(stamp, definitions, wanted_key)[0] is not None


def _record_mosaic(record: dict, cells: dict, definitions) -> list:
    """The cell stems a settled gating mosaics.

    A record written since 2026-09-04 carries them; a legacy stamp's
    pass only ever kept its own provider's ``ok`` cells, so those ARE
    its mosaic.
    """
    mosaic = record.get("mosaic")
    if isinstance(mosaic, list):
        return sorted(mosaic)
    provider = record.get("provider")
    if not provider:
        return []
    return sorted(
        stem for (stem, outcome) in cells.items()
        if outcome == "ok" and _stem_provider(stem, [provider]) == provider
    )


def _records_equivalent(existing, record, cells, definitions) -> bool:
    """Whether writing ``record`` over ``existing`` would add information."""
    if existing == record:
        return True
    if not isinstance(existing, dict) or not isinstance(record, dict):
        return False
    if existing.get("reached") is not None:
        return False
    # A legacy record: same provider, and the pass's mosaic is what the
    # legacy stamp already implies.
    return (
        existing.get("provider") == record.get("provider")
        and _record_mosaic(existing, cells, definitions)
        == sorted(record.get("mosaic") or [])
    )


def _merged_stamp(previous: dict, cells: dict, code: str, gating_key,
                  record, definitions, provider_passes=None):
    """The stamp to write, or ``None`` when nothing in it is new.

    New information is: a cell outcome that changed (a fetch, a durable
    negative learned), or a settle record this stamp does not already
    carry — a gating whose settle is already implied (dominated by a
    recorded one, and yielding no mosaic) adds nothing and is NOT
    recorded, so the masks pass over a band the DSF pass settled writes
    nothing.  ``checked`` alone never triggers a write.
    """
    gatings = {}
    for text, existing in _recorded_gatings(previous).items():
        gatings[text] = existing
    cells_changed = cells != _stamp_cells(previous)
    gating_changed = False
    if record is not None:
        key_text = _gating_key_text(gating_key)
        existing = gatings.get(key_text)
        if existing is None:
            implied = (
                not record.get("mosaic")
                and _gating_is_settled(previous, definitions, gating_key)
            )
            if not implied:
                gatings[key_text] = record
                gating_changed = True
        elif not _records_equivalent(existing, record, cells, definitions):
            gatings[key_text] = record
            gating_changed = True
    (revisions, refetch) = SOURCE_REVISION.provider_state(
        previous, definitions, provider_passes or {})
    state_changed = (
        revisions != (previous.get("source_revisions") or {})
        or refetch != (previous.get("refetch") or [])
    )
    if not cells_changed and not gating_changed and not state_changed:
        return None
    stamp = {
        "provider": code,
        "cells": dict(cells),
        "checked": datetime.date.today().isoformat(),
        "gating": [bool(gating_key[0]), bool(gating_key[1]),
                   float(gating_key[2])],
        "gatings": gatings,
    }
    if revisions:
        stamp["source_revisions"] = revisions
    if refetch:
        stamp["refetch"] = refetch
    return stamp


def _mosaic_digest(stems) -> str:
    import hashlib

    return hashlib.sha1(
        "\n".join(sorted(stems)).encode("utf-8")).hexdigest()[:10]


def _find_band_vrt(lat, lon, code, cell_paths) -> Optional[str]:
    """An existing mosaic of EXACTLY these cells for the provider, or
    ``None``.  The legacy name (``band_<code>.vrt``) is a candidate like
    any other: a mosaic is found by its content, never by its name."""
    directory = FNAMES.bathymetry_band_directory(lat, lon)
    prefix = os.path.basename(FNAMES.bathymetry_band_vrt(lat, lon, code))
    prefix = prefix[: -len(".vrt")]
    candidates = [FNAMES.bathymetry_band_vrt(lat, lon, code)]
    try:
        for name in sorted(os.listdir(directory)):
            if (name.startswith(prefix + "_") and name.endswith(".vrt")
                    and ".part" not in name):
                candidates.append(os.path.join(directory, name))
    except OSError:
        pass
    for candidate in candidates:
        if os.path.isfile(candidate) and _vrt_matches_cells(
                candidate, cell_paths):
            return candidate
    return None


def _new_band_vrt_path(lat, lon, code, stems) -> str:
    """Where a NEW mosaic goes: the legacy name while it is free (the
    first mosaic of a provider), else a name keyed by its cell set — two
    gatings mosaicking different subsets of one provider's cells each
    keep their own, instead of rebuilding one shared file at every
    step (the VRT half of the stamp ping-pong)."""
    legacy = FNAMES.bathymetry_band_vrt(lat, lon, code)
    if not os.path.exists(legacy):
        return legacy
    return legacy[: -len(".vrt")] + "_" + _mosaic_digest(stems) + ".vrt"


def _vrt_source_paths(vrt_path: str) -> Optional[set]:
    """The cell files a band VRT mosaics, resolved; ``None`` if unreadable.

    ``gdal.BuildVRT`` writes one ``<SourceFilename>`` per cell, relative
    to the VRT directory when it can (``relativeToVRT="1"``) and absolute
    otherwise (the overhang cells of a neighbour tile's directory).
    """
    try:
        # GDAL writes a VRT, and the paths in it, as UTF-8 (issue #539).
        with open(vrt_path, "r", encoding="utf-8",
                  errors="surrogateescape") as vrt_file:
            text = vrt_file.read()
    except OSError:
        return None
    import re

    directory = os.path.dirname(vrt_path)
    out = set()
    for match in re.finditer(
            r"<SourceFilename([^>]*)>([^<]*)</SourceFilename>", text):
        (attributes, source) = (match.group(1), match.group(2).strip())
        if 'relativeToVRT="1"' in attributes and not os.path.isabs(source):
            source = os.path.join(directory, source)
        out.add(os.path.realpath(source))
    return out


def _vrt_matches_cells(vrt_path: str, cell_paths) -> bool:
    """True when the VRT on disk mosaics EXACTLY these cells."""
    sources = _vrt_source_paths(vrt_path)
    if sources is None:
        return False
    return sources == {os.path.realpath(path) for path in cell_paths}


def _cell_file_state(cell_path: str) -> str:
    """Integrity of a band cell file: ``valid``, ``empty`` or ``unreadable``.

    ``valid`` means GDAL opens the raster and at least one pixel carries
    data; ``empty`` means a readable raster whose every pixel is nodata
    (the provider window holds no data there — a durable negative);
    ``unreadable`` means missing, truncated or not a raster at all
    (transient: refetch).  Before the band directory grew a lock,
    concurrent fetches raced on cell files and left fully-nodata ones
    behind (observed on +37-009, 2026-07-16) — cached cells are therefore
    never trusted on ``index.json`` alone.
    """
    try:
        if os.path.getsize(cell_path) == 0:
            return "unreadable"
    except OSError:
        return "unreadable"
    if not has_gdal:
        return "valid"
    try:
        dataset = gdal.Open(cell_path)
        if dataset is None:
            return "unreadable"
    except Exception:
        return "unreadable"
    try:
        # Raises exactly when every pixel is nodata.
        dataset.GetRasterBand(1).ComputeRasterMinMax(1)
    except Exception:
        return "empty"
    finally:
        dataset = None
    return "valid"


# =====================================================================
# Cross-process band-directory lock
# =====================================================================
# Two engine processes (parallel tile builds of neighbouring tiles, or a
# stray orphan engine) can want the same band at once; without exclusion
# they raced on cell files and index.json.  The lock lives inside the
# band directory, names its owner, and is refreshed after every fetched
# cell — so a waiter can tell a slow fetch (cells take minutes on tidal
# lidar servers) from a crashed one.
BAND_LOCK_FILE_NAME = "fetch.lock"
BAND_LOCK_STALE_SECONDS = 1800.0
BAND_LOCK_POLL_SECONDS = 2.0


def _band_lock_path(band_directory: str) -> str:
    return os.path.join(band_directory, BAND_LOCK_FILE_NAME)


def _band_lock_owner_is_alive(lock_path: str):
    """``True``/``False`` when determinable (owner on this machine),
    ``None`` when not (another machine via a shared drive, or an
    unreadable lock file)."""
    try:
        with open(lock_path, "r") as lock_file:
            owner = json.load(lock_file)
        owner_pid = int(owner["pid"])
        owner_host = owner.get("host")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if owner_host != socket.gethostname():
        return None
    # Never os.kill(pid, 0): on Windows it is a Ctrl-C, not a probe (#83).
    return PROC.pid_is_alive(owner_pid)


def _band_lock_is_stale(lock_path: str) -> bool:
    """A dead same-host owner is stale immediately; an undeterminable
    owner only after :data:`BAND_LOCK_STALE_SECONDS` without a refresh
    (the fetch loop touches the lock after every cell)."""
    owner_is_alive = _band_lock_owner_is_alive(lock_path)
    if owner_is_alive is not None:
        return not owner_is_alive
    try:
        lock_age_seconds = time.time() - os.path.getmtime(lock_path)
    except OSError:
        # The lock vanished under us: the owner just released it.
        return False
    return lock_age_seconds > BAND_LOCK_STALE_SECONDS


def _acquire_band_lock(
    band_directory: str, waiting_progress=None, wait: bool = True
) -> bool:
    """Take the band-directory fetch lock; ``True`` once held.

    Stale locks are stolen.  While another live fetch holds the lock the
    caller polls (``waiting_progress`` is invoked once per poll so the
    other fetch's cells can be surfaced as progress) and honours
    ``UI.red_flag`` — a cancelled build returns ``False`` promptly.
    ``wait=False`` returns ``False`` on first contention instead of
    polling (used for opportunistic stamp refreshes).
    """
    lock_path = _band_lock_path(band_directory)
    waiting_announced = False
    while True:
        if UI.red_flag:
            return False
        try:
            # On Windows the name of a lock its owner JUST released can
            # still be "delete pending" (another handle -- a scanner --
            # had it open), and the exclusive create is refused with a
            # bare EACCES until that handle closes (#884): bounded retry.
            lock_descriptor = HELD.retrying_a_held_file(
                lambda: os.open(
                    lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                ),
                is_held=HELD.is_held_name_on_create,
            )
        except FileExistsError:
            try:
                lock_stat_before = os.stat(lock_path)
            except OSError:
                # Vanished under us: the owner just released it; retry.
                continue
            if _band_lock_is_stale(lock_path):
                UI.vprint(
                    1,
                    "   Bathymetry band: removing a stale fetch lock"
                    " (left by a crashed or killed build).",
                )
                try:
                    # Two waiters can both judge the same lock stale;
                    # only remove it if it is still the very file we
                    # judged — never the fresh lock the faster waiter
                    # may have re-created meanwhile.
                    lock_stat_now = os.stat(lock_path)
                    if (
                        lock_stat_now.st_ino,
                        lock_stat_now.st_mtime,
                    ) == (
                        lock_stat_before.st_ino,
                        lock_stat_before.st_mtime,
                    ):
                        os.remove(lock_path)
                except OSError:
                    pass
                continue
            if not wait:
                return False
            if not waiting_announced:
                UI.vprint(
                    1,
                    "   Bathymetry band: another Ortho4XP process is"
                    " already fetching this band; waiting for its cells"
                    " instead of downloading them twice.",
                )
                waiting_announced = True
            if waiting_progress is not None:
                try:
                    waiting_progress()
                except Exception:
                    pass
            time.sleep(BAND_LOCK_POLL_SECONDS)
            continue
        with os.fdopen(lock_descriptor, "w") as lock_file:
            json.dump(
                {"pid": os.getpid(), "host": socket.gethostname()},
                lock_file,
            )
        return True


def _refresh_band_lock(band_directory: str) -> None:
    try:
        os.utime(_band_lock_path(band_directory))
    except OSError:
        pass


def _release_band_lock(band_directory: str) -> None:
    """Drop the lock this process holds, tolerating Windows' refusal.

    POSIX unlinks a file another process has open; Win32 refuses with
    ERROR_SHARING_VIOLATION (32) while any handle is open -- and a waiter
    inside :func:`_acquire_band_lock`'s poll loop OPENS this very file for
    its staleness read (:func:`_band_lock_owner_is_alive`).  A bare
    ``os.remove`` therefore fails intermittently on Windows, and because
    the release swallowed the error the lock SURVIVED: its owner pid is
    still alive, so no waiter judges it stale, and every other process
    polls on until :data:`BAND_LOCK_STALE_SECONDS` or this process exits
    (#230, #249 -- measured as an intermittent windows-latest red).

    The holder is the waiter's own momentary read, so the clip-replace
    remedy of #205 applies unchanged: retry the held-file refusal within
    :mod:`O4_Held_File`'s bound.  A release that still cannot land is
    REPORTED, never raised -- this runs in a ``finally`` and must not
    replace the build's own failure with a cleanup's.
    """
    lock_path = _band_lock_path(band_directory)
    try:
        HELD.retrying_a_held_file(lambda: os.remove(lock_path))
    except FileNotFoundError:
        # Already gone: a waiter stole it as stale, or a double release.
        pass
    except OSError as error:
        UI.vprint(
            1,
            "   WARNING: could not release the bathymetry band fetch lock",
            lock_path,
            "-", str(error),
            "- another build may wait on it until it goes stale.",
        )


# =====================================================================
# Progress reporting
# =====================================================================
# Cell completions drive the step progress bar only while a consumer is
# actually waiting on the fetch in the foreground (the masks or DSF
# step): the same fetch running as a background prefetch during the
# vector/mesh steps must not touch those steps' progress bars.
# ``UI.vprint`` cell counts are emitted unconditionally — they reach the
# log and console either way.
_foreground_wait = threading.Event()


def _report_band_progress(cells_done: int, cells_total: int) -> None:
    if cells_total <= 0:
        return
    if _foreground_wait.is_set():
        UI.progress_bar(1, int(100 * cells_done / cells_total))


def _band_geometry(tile):
    """Shoreline geometries driving cell selection, in tile-relative degrees.

    The OSM coastline arrives through the pipeline's shared cache (the
    vector step prefetches the same query).  Large cached inland water
    polygons are collected separately (they get the tight
    :data:`INLAND_WATER_BAND_KM` reach) and best-effort only: when the
    ``water`` query cache already exists on disk — the masks step must
    never trigger a fresh Overpass download for inland lakes.  Inland
    water is only collected AT ALL when the tile has a coastline: the
    reach serves coastal lagoons the water-class rulings keep
    inland-classed, and on a landlocked tile (no coastline ways at all)
    the band is skipped outright — no provider has lake bathymetry.
    Returns ``(coastline_geometry, inland_geometry_or_None)`` or
    ``None`` on a failed coastline download.
    """
    import O4_OSM_Utils as OSM
    from shapely.geometry import GeometryCollection

    coastline_layer = OSM.OSM_layer()
    if not OSM.OSM_queries_to_OSM_layer(
        ['way["natural"="coastline"]'],
        coastline_layer,
        tile.lat,
        tile.lon,
        [],
        cached_suffix="coastline",
    ):
        return None
    coastline = _vetted(OSM.OSM_to_MultiLineString(
        coastline_layer, tile.lat, tile.lon
    ), tile)

    # Landlocked tiles stop here (owner direction 2026-07-18): the
    # inland reach below exists to serve inland-CLASSED water adjoining
    # a coast — tidal lagoons like the Ria Formosa, which the water-class
    # rulings deliberately keep inland — never freestanding lakes.  No
    # shipped provider measures lake or reservoir bathymetry, so on a
    # tile with no coastline every selected cell would be a wasted fetch
    # (CYXY: 46 cells probed around the Whitehorse lakes).  The large
    # sea-equivalent lakes that DO have measured depth (the Great Lakes,
    # the Caspian) are tagged natural=coastline in OSM and keep their
    # band through the coastline branch.
    if coastline.is_empty:
        return (coastline, None)

    inland = None
    water_cache = FNAMES.osm_cached(tile.lat, tile.lon, "water")
    if os.path.isfile(water_cache):
        try:
            water_layer = OSM.OSM_layer()
            if OSM.OSM_queries_to_OSM_layer(
                [
                    'way["natural"="water"]',
                    'relation["natural"="water"]',
                ],
                water_layer,
                tile.lat,
                tile.lon,
                [],
                cached_suffix="water",
            ):
                water_area = OSM.OSM_to_MultiPolygon(
                    water_layer, tile.lat, tile.lon
                )
                # Degrees-squared threshold at this latitude.
                square_km_per_square_degree = (
                    GEO.lon_to_m(tile.lat + 0.5) * GEO.lat_to_m / 1e6
                )
                minimum_area_degrees = (
                    MINIMUM_INLAND_WATER_KM2 / square_km_per_square_degree
                )
                large_water = [
                    polygon
                    for polygon in getattr(water_area, "geoms", [])
                    if polygon.area >= minimum_area_degrees
                ]
                if large_water:
                    inland = GeometryCollection(
                        [polygon.boundary for polygon in large_water]
                    )
        except Exception as error:
            UI.vprint(
                2,
                "   Bathymetry band: inland water geometry skipped:",
                str(error),
            )
    return (coastline, inland)


# ---------------------------------------------------------------------
# Auto-mode airport gate
# ---------------------------------------------------------------------
# The offline airport index (O4_Airport_Index, ~40k entries) is loaded
# once and shared between the prefetch and the consumer step; the key
# invalidates on a rebuilt cache.
_airport_index_guard = threading.Lock()
_airport_index_state = {"cache_key": None, "positions": None}


def _enabled_anchor_categories(tile) -> frozenset:
    """The anchor categories the tile's checkboxes enable
    (:data:`ANCHOR_CATEGORY_SETTINGS`)."""
    enabled = set()
    for (attribute, category, default) in ANCHOR_CATEGORY_SETTINGS:
        if str(getattr(tile, attribute, default)) == "True":
            enabled.add(category)
    return frozenset(enabled)


def _airports_near_tile(lat, lon, radius_km, anchor_categories):
    """(lat, lon) of enabled apt.dat anchors within ``radius_km`` of the tile.

    Reads the offline airport search index (built by the map window from
    X-Plane's Global Airports apt.dat) and keeps the entries whose
    category is in ``anchor_categories``.  Returns the matches inside
    the tile's 1 degree box expanded by the radius, ``[]`` when none are
    that close, or ``None`` when the index is unavailable (missing,
    unreadable or empty) — callers treat ``None`` as "the gate cannot be
    evaluated", never as "no airports".  Airports across the
    antimeridian are not matched (no such tile has a fine bathymetry
    provider today).
    """
    cache_file = FNAMES.airport_index_cache()
    try:
        cache_stat = os.stat(cache_file)
    except OSError:
        return None
    cache_key = (cache_file, cache_stat.st_mtime_ns, cache_stat.st_size)
    with _airport_index_guard:
        if _airport_index_state["cache_key"] != cache_key:
            import O4_Airport_Index as AIRPORT_INDEX

            try:
                entries = AIRPORT_INDEX.load_index(cache_file)
            except Exception:
                return None
            if not entries:
                return None
            _airport_index_state["cache_key"] = cache_key
            _airport_index_state["positions"] = [
                (entry.lat, entry.lon, entry.category)
                for entry in entries
            ]
        positions = _airport_index_state["positions"]
    radius_m = radius_km * 1000.0
    margin_lat = radius_m / GEO.lat_to_m
    # Never let the longitude margin blow up at polar latitudes.
    margin_lon = radius_m / max(GEO.lon_to_m(lat + 0.5), 1000.0)
    return [
        (airport_lat, airport_lon)
        for (airport_lat, airport_lon, category) in positions
        if category in anchor_categories
        and (lat - margin_lat) <= airport_lat <= (lat + 1 + margin_lat)
        and (lon - margin_lon) <= airport_lon <= (lon + 1 + margin_lon)
    ]


def _filter_cells_to_airport_reach(
    tile,
    anchor_categories,
    cell_indices,
    metres_per_degree_longitude,
    metres_per_degree_latitude,
    cell_half_diagonal_m,
):
    """Apply the auto-mode airport gate to the selected band cells.

    Keeps the cells whose centre lies within
    ``tile.bathymetry_airport_radius_km`` (plus the cell half-diagonal,
    the same any-part-inside slack the coastline reach uses) of an
    apt.dat anchor whose category is in ``anchor_categories``.  Returns
    ``(kept_cells, dropped_count, gate_engaged)``; the gate disengages —
    everything kept — when the radius is 0 or the airport index is
    unavailable (conservative: the full band is today's behaviour, and
    the INFO line says why).
    """
    radius_km = float(
        getattr(
            tile, "bathymetry_airport_radius_km", DEFAULT_AIRPORT_RADIUS_KM
        )
    )
    if radius_km <= 0:
        return (cell_indices, 0, False)
    airports = _airports_near_tile(
        tile.lat, tile.lon, radius_km, anchor_categories
    )
    if airports is None:
        UI.vprint(
            1,
            "   INFO: the offline airport index is unavailable, so the"
            " bathymetry band's airport-radius gate cannot engage;"
            " fetching the full shoreline band. (The map window builds"
            " the index when the X-Plane folder is set.)",
        )
        return (cell_indices, 0, False)
    reach_m = radius_km * 1000.0 + cell_half_diagonal_m
    reach_m_squared = reach_m * reach_m
    airport_positions_m = [
        (
            (airport_lon - tile.lon) * metres_per_degree_longitude,
            (airport_lat - tile.lat) * metres_per_degree_latitude,
        )
        for (airport_lat, airport_lon) in airports
    ]
    kept = []
    for (cell_column, cell_row) in cell_indices:
        centre_x = (
            (cell_column + 0.5)
            * BATHYMETRY_CELL_DEGREES
            * metres_per_degree_longitude
        )
        centre_y = (
            (cell_row + 0.5)
            * BATHYMETRY_CELL_DEGREES
            * metres_per_degree_latitude
        )
        for (airport_x, airport_y) in airport_positions_m:
            delta_x = airport_x - centre_x
            delta_y = airport_y - centre_y
            if delta_x * delta_x + delta_y * delta_y <= reach_m_squared:
                kept.append((cell_column, cell_row))
                break
    return (kept, len(cell_indices) - len(kept), True)


def warp_band_to_post_grid(band_vrt_path: str, lat: int, lon: int,
                           posts: int = 1201):
    """Resample the band VRT onto the DSF raster post grid.

    The X-Plane DSF rasters are post-centric ``posts x posts`` grids over
    the 1 degree tile, row 0 = SOUTH, west to east (verified against the
    X-Plane 12 Global Scenery donor, spec section 5).  Returns a float32
    numpy array in exactly that orientation with nodata at -32768, or
    ``None`` when GDAL is unavailable or the warp fails.
    """
    if not has_gdal:
        return None
    import numpy

    half_post_degrees = 1.0 / (2 * (posts - 1))
    try:
        warped = gdal.Warp(
            "",
            band_vrt_path,
            options=gdal.WarpOptions(
                format="MEM",
                outputType=gdal.GDT_Float32,
                dstSRS="EPSG:4326",
                outputBounds=(
                    lon - half_post_degrees,
                    lat - half_post_degrees,
                    lon + 1 + half_post_degrees,
                    lat + 1 + half_post_degrees,
                ),
                width=posts,
                height=posts,
                resampleAlg="bilinear",
                dstNodata=-32768.0,
            ),
        )
        if warped is None:
            return None
        values = warped.GetRasterBand(1).ReadAsArray()
        warped = None
    except Exception as error:
        UI.vprint(
            2, "   Bathymetry post-grid warp failed:", str(error)
        )
        return None
    if values is None:
        return None
    # GDAL returns row 0 = north; the DSF raster wants row 0 = south.
    return numpy.flipud(values)


def read_band_window(til_x, til_y, zoomlevel, band_path, size=6144,
                     resample="bilinear"):
    """A depth raster over one mask square's padded web-mercator window
    (the 6144 px pre-mask geometry) as a ``size``-square float32 array,
    nodata -32768; ``None`` when the warp fails.  Never raises."""
    (latm0, lonm0) = GEO.gtile_to_wgs84(til_x, til_y, zoomlevel)
    (px0, py0) = GEO.wgs84_to_pix(latm0, lonm0, zoomlevel)
    px0 -= 1024
    py0 -= 1024
    (latmax, lonmin) = GEO.pix_to_wgs84(px0, py0, zoomlevel)
    (latmin, lonmax) = GEO.pix_to_wgs84(px0 + 6144, py0 + 6144, zoomlevel)
    (web_x_min, web_y_max) = GEO.geo_to_webm(lonmin, latmax)
    (web_x_max, web_y_min) = GEO.geo_to_webm(lonmax, latmin)
    try:
        gdal.UseExceptions()
        warped = gdal.Warp(
            "",
            band_path,
            options=gdal.WarpOptions(
                format="MEM",
                outputType=gdal.GDT_Float32,
                dstSRS="EPSG:3857",
                outputBounds=(web_x_min, web_y_min, web_x_max, web_y_max),
                width=size,
                height=size,
                resampleAlg=resample,
                dstNodata=-32768.0,
            ),
        )
        if warped is None:
            return None
        values = warped.GetRasterBand(1).ReadAsArray()
        warped = None
        return values
    except Exception as error:
        UI.vprint(
            2, "   Bathymetry window read failed for one mask square:",
            str(error),
        )
        return None


def depth_spline(values, reef_depth_m: float):
    """``spline(1 - depth / D)``: 1 at the waterline (and above it), 0 at
    depth ``D`` and beyond (spec section 4.2)."""
    import numpy

    shallowness = numpy.clip(
        1.0 + values / max(float(reef_depth_m), 0.01), 0.0, 1.0)
    return shallowness * shallowness * (3.0 - 2.0 * shallowness)


#: The photo's opacity at zero depth when the tile names none (owner
#: 2026-11-24T14:08Z: "make 0.85 the default even when have depth data").
SHALLOW_WATER_OPACITY = 0.85


def shallow_water_opacity(tile) -> float:
    """The photo's opacity at zero depth, the top of every depth ramp
    (fine band, coarse source, mapped fallback; sea and inland): tile
    setting ``shallow_water_opacity``, 1 = full photo, 0 = none."""
    try:
        value = float(getattr(tile, "shallow_water_opacity",
                              SHALLOW_WATER_OPACITY))
    except (TypeError, ValueError):
        value = SHALLOW_WATER_OPACITY
    return min(max(value, 0.0), 1.0)


# Prefetch bookkeeping: build steps that run BEFORE the band consumers
# (the vector step, spec section 3) can start the fetch on a background
# thread so it overlaps the mesh build; the consumers then join the
# in-flight fetch instead of paying for it serially.
_prefetch_futures_guard = threading.Lock()
_prefetch_futures = {}


def _band_gating_key(tile, fine_nearshore_only: bool,
                     intertidal_ok: bool) -> list:
    """The settings that decide WHICH cells a tile's band covers.

    Stamped into ``index.json`` beside the per-cell outcomes so
    :func:`is_cached` can tell a settled band from one whose gating
    moved under it (a wider ``bathymetry_band_km`` wants cells that were
    never fetched).  A list, not a tuple: it round-trips through JSON.
    """
    return [
        bool(fine_nearshore_only),
        bool(intertidal_ok),
        float(getattr(tile, "bathymetry_band_km", 5.0)),
    ]


def _cell_path_from_stem(tile, stem: str):
    """Undo the stem naming of :func:`_band_cell` for a stamped cell.

    A cell of the overhang ring belongs to a NEIGHBOUR tile's band
    directory and is stamped ``"<basename>@<short_latlon>"``; a cell of
    this tile is stamped by its basename alone.  ``None`` when the stem
    cannot be resolved (which :func:`is_cached` reads as not cached).
    """
    try:
        if "@" in stem:
            (basename, _, owner) = stem.partition("@")
            directory = FNAMES.bathymetry_band_directory(
                int(owner[:3]), int(owner[3:]))
        else:
            basename = stem
            directory = FNAMES.bathymetry_band_directory(tile.lat, tile.lon)
        return os.path.join(directory, basename + ".tif")
    except (ValueError, TypeError):
        return None


def _cached_coastline_is_empty(tile) -> bool:
    """True when this tile's CACHED coastline layer holds no coastline, so
    the band pass returns at "no shoreline" and fetches nothing (#389).

    Disk only, and lock-free: the cache is read by the engine's own OSM
    reader (``OSM_layer.update_dicosm`` + ``OSM_to_MultiLineString``, the
    pair :func:`_band_geometry` uses).  No cache file, or one that does
    not parse, answers False: the pass would download it, which is not
    settled."""
    import O4_OSM_Utils as OSM

    cached = FNAMES.osm_cached(tile.lat, tile.lon, "coastline")
    if not os.path.isfile(cached):
        return False
    tags = {"n": [], "w": [("natural", "coastline")], "r": []}
    layer = OSM.OSM_layer()
    if not layer.update_dicosm(cached, tags, {k: list(v) for (k, v) in tags.items()}):
        return False
    return _vetted(OSM.OSM_to_MultiLineString(layer, tile.lat, tile.lon),
                   tile).is_empty


def _vetted(coastline, tile):
    """#1354: the coastline the mesh will read — a stray in-tile fragment
    with no sea beside it is not a shore, so it neither selects band
    cells nor makes a landlocked tile "coastal" (``O4_Coastline_Vetting``,
    the one vetting rule ``include_sea`` applies)."""
    import O4_Coastline_Vetting as COAST_VET

    if coastline.is_empty:
        return coastline
    return COAST_VET.vet_coastline(
        coastline, tile.lat, tile.lon,
        lambda: COAST_VET.tile_sea_witness(tile))[0]


def is_cached(tile, fine_nearshore_only=None, intertidal_ok=None) -> bool:
    """True when this tile's bathymetry band would fetch nothing — and
    write nothing: no cell, no stamp, no mosaic.

    One of the per-subsystem fetch-admission predicates of
    docs/specs/apron-string-and-scheduling-spec.md §A.2, and the
    harness's pre-flight for a tile build (``build_airport.py --tile``).
    Cheap (one JSON read, a ``getsize`` per recorded cell, one read of
    the mosaic), never a network probe, conservative in every unknown.

    With no gating given, the MASKS step's gating is judged, derived
    from ``masks_use_DEM_too`` exactly as the step derives it — and a
    tile whose mask settings do not call for the band is trivially
    cached.  An explicit gating (``fine_nearshore_only``,
    ``intertidal_ok``) judges that pass regardless of the mask setting:
    the DSF ``sea_level`` callers use the defaults ``(False, False)``
    whatever the masks do.  A tile no bathymetry provider covers is
    trivially cached: the prefetch returns before touching the network.

    What "settled" means for a gating is :func:`_gating_is_settled`;
    beyond it, every ``ok`` cell of a provider the pass would walk must
    be on disk, and a provider the pass would find cells for must have
    its mosaic, referencing exactly those cells (otherwise the pass
    rebuilds it — a GDAL write the guard cannot refuse, only detect).

    Known gap, deliberate: the fetch pass validates each cached cell
    through GDAL (:func:`_cell_file_state` — a truncated or fully-nodata
    leftover is deleted and refetched), which is far too dear for an
    admission predicate.  This one only requires a non-empty file, so a
    tile whose band holds a *broken* cell can be admitted as cached and
    still refetch that one cell.  Recorded as residual slack, not as a
    breach of the admission invariant.
    """
    try:
        if not has_gdal:
            return True
        if fine_nearshore_only is None or intertidal_ok is None:
            masks_dem_setting = str(
                getattr(tile, "masks_use_DEM_too", "False"))
            if masks_dem_setting not in ("auto", "True"):
                return True
            fine_nearshore_only = masks_dem_setting == "auto"
            intertidal_ok = masks_dem_setting == "True"
            if fine_nearshore_only:
                import O4_Bathymetry_Coarse as COARSE

                if not COARSE.fill_is_settled(tile):
                    return False
        import O4_Airport_Elevation_Insets as INSETS

        definitions = INSETS.select_bathymetry_definitions(
            tile.lat, tile.lon)
        if not definitions:
            return True
        wanted_key = _band_gating_key(
            tile, fine_nearshore_only, intertidal_ok)
        walked = [
            d["code"] for d in _admitted_definitions(
                definitions, bool(fine_nearshore_only),
                bool(intertidal_ok))[0]
        ]
        if not walked:
            return True
        stamp = _read_current_stamp(
            FNAMES.bathymetry_band_index(tile.lat, tile.lon), definitions)
        if set(walked) & set(stamp.get("refetch") or ()):
            return False
        cells = _stamp_cells(stamp)
        if not cells:
            # A landlocked tile never writes a stamp: the pass stops at
            # "no shoreline" (``_band_geometry``) before any fetch (#389).
            return _cached_coastline_is_empty(tile)
        (record, identical) = _settling_record(
            stamp, definitions, wanted_key)
        if record is None:
            return False
        walked_ok_cells = 0
        for (stem, outcome) in cells.items():
            if _stem_provider(stem, walked) is None:
                continue                  # another gating's provider
            if outcome == NO_COVERAGE:
                continue
            if outcome != "ok":
                return False
            cell_path = _cell_path_from_stem(tile, stem)
            if cell_path is None:
                return False
            try:
                if os.path.getsize(cell_path) <= 0:
                    return False
            except OSError:
                return False
            walked_ok_cells += 1
        if identical:
            # The pass yields this record's mosaic: it must be on disk,
            # referencing exactly those cells, or the pass rebuilds it.
            mosaic = _record_mosaic(record, cells, definitions)
            if mosaic:
                paths = [_cell_path_from_stem(tile, stem) for stem in mosaic]
                if any(path is None for path in paths):
                    return False
                if _find_band_vrt(tile.lat, tile.lon, record["provider"],
                                  paths) is None:
                    return False
        elif walked_ok_cells:
            # Settled by a WIDER gating: nothing to fetch, but the mosaic
            # this narrower pass would build (its own subset) is not
            # recorded — only a pass that yields nothing is predictable.
            return False
        return True
    except Exception:
        return False


def masks_source_state(tile) -> Optional[str]:
    """The MASKS step's key on its depth sources: the fine band's state
    (:func:`_fine_source_state`) joined with the coarse raster's
    (:func:`O4_Bathymetry_Coarse.fill_state`).  ``None`` when neither has
    an answer, so such a tile's key is unchanged; PENDING when either is
    still to be asked.  Disk only."""
    import O4_Bathymetry_Coarse as COARSE

    fine = _fine_source_state(tile)
    coarse = COARSE.fill_state(tile)
    if coarse is None:
        return fine
    if SOURCE_REVISION.PENDING in (fine, coarse):
        return SOURCE_REVISION.PENDING
    return "%s+%s" % (fine or "", coarse)


def _fine_source_state(tile) -> Optional[str]:
    """What the key needs from a revised provider's band: ``None`` when
    no provider the masks walk declares a source revision or it yields no
    cells, PENDING while cells are still to be asked, else a digest of
    its mosaic.  Disk only."""
    setting = str(getattr(tile, "masks_use_DEM_too", "False"))
    if not has_gdal or setting not in ("auto", "True"):
        return None
    import O4_Airport_Elevation_Insets as INSETS

    definitions = INSETS.select_bathymetry_definitions(tile.lat, tile.lon)
    revised = [
        d["code"] for d in _admitted_definitions(
            definitions, setting == "auto", setting == "True")[0]
        if SOURCE_REVISION.declared_revision(d)
    ]
    if not revised:
        return None
    stamp = _read_current_stamp(
        FNAMES.bathymetry_band_index(tile.lat, tile.lon), definitions)
    if set(revised) & set(stamp.get("refetch") or ()):
        return SOURCE_REVISION.PENDING
    stems = [
        stem for (stem, outcome) in _stamp_cells(stamp).items()
        if outcome == "ok" and _stem_provider(stem, revised)
    ]
    return _mosaic_digest(stems) if stems else None


def prefetch_bathymetry_band(tile) -> None:
    """Start the band fetch in the background when it will be wanted.

    Called at the start of the vector step (Step 1) so the network fetch
    overlaps the mesh build.  A no-op when the tile's mask settings do
    not call for the band, when no bathymetry provider covers the tile,
    or when a prefetch is already in flight.  Never raises; consumers
    surface any failure through :func:`ensure_bathymetry_band`.
    """
    if not has_gdal:
        return
    masks_dem_setting = str(getattr(tile, "masks_use_DEM_too", "False"))
    if masks_dem_setting not in ("auto", "True"):
        return
    fine_nearshore_only = masks_dem_setting == "auto"
    intertidal_ok = masks_dem_setting == "True"
    try:
        import O4_Airport_Elevation_Insets as INSETS

        if not INSETS.select_bathymetry_definitions(tile.lat, tile.lon):
            return
    except Exception:
        return
    key = (tile.lat, tile.lon, fine_nearshore_only, intertidal_ok)
    with _prefetch_futures_guard:
        if key in _prefetch_futures:
            return
        from concurrent.futures import ThreadPoolExecutor

        executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="bathymetry_prefetch"
        )
        _prefetch_futures[key] = executor.submit(
            _ensure_bathymetry_band_now,
            tile,
            fine_nearshore_only,
            intertidal_ok,
        )
        executor.shutdown(wait=False)
    UI.vprint(
        1,
        "   Bathymetry band prefetch started (overlaps the mesh build).",
    )


def coast_survey_cells(tile) -> list:
    """The band cells of this tile's masks pass that hold a COAST SURVEY's
    heights: a provider at :data:`BATHYMETRY_CELL_RESOLUTION_M` or finer,
    neither a tidal-flats layer nor a surface model.

    Read from DISK, after this process's own prefetch of the tile settled
    (nothing is asked of the network here), and only when the pass has
    settled: whether the prefetch is early, late or already done, the
    same stamp gives the same cells.  Empty when the masks settings call
    for no band, no such provider covers the tile, or a cell is still to
    be asked."""
    setting = str(getattr(tile, "masks_use_DEM_too", "False"))
    if not has_gdal or setting not in ("auto", "True"):
        return []
    import O4_Airport_Elevation_Insets as INSETS

    gating = (setting == "auto", setting == "True")
    definitions = INSETS.select_bathymetry_definitions(tile.lat, tile.lon)
    surveys = [
        d["code"] for d in _admitted_definitions(definitions, *gating)[0]
        if float(d.get("native_resolution_m", 1e9))
        <= BATHYMETRY_CELL_RESOLUTION_M
        and not d.get("intertidal")
        and not d.get(INSETS.SURFACE_MODEL_BUILDING_MASKING)
        and not d.get(INSETS.STEREO_SURFACE_MODEL)
    ]
    if not surveys:
        return []
    with _prefetch_futures_guard:
        future = _prefetch_futures.get((tile.lat, tile.lon) + gating)
    if future is not None:
        if not future.done():
            UI.vprint(1, "   Waiting for the coast survey (the bathymetry"
                      " band's prefetch): the shore's rocks read it.")
        try:
            future.result()
        except Exception:
            pass                  # the masks step reports it and asks again
    stamp = _read_current_stamp(
        FNAMES.bathymetry_band_index(tile.lat, tile.lon), definitions)
    (record, identical) = _settling_record(
        stamp, definitions, _band_gating_key(tile, *gating))
    if (not identical or record.get("provider") not in surveys
            or record["provider"] in (stamp.get("refetch") or ())):
        return []
    paths = [_cell_path_from_stem(tile, stem) for stem in
             _record_mosaic(record, _stamp_cells(stamp), definitions)]
    return [path for path in paths if path and os.path.isfile(path)]


def join_prefetches() -> None:
    """Block until every in-flight band prefetch settles.

    The consumer path joins per-tile (:func:`ensure_bathymetry_band`); a
    caller that stops after step 2 uses this so no fetch outlives its
    shared-repo write-guard window (a non-daemon fetch thread otherwise
    keeps writing after the caller's audit — measured 2026-08-08,
    S13W078).  Failures stay swallowed exactly as the consumer path
    swallows them.
    """
    with _prefetch_futures_guard:
        futures = list(_prefetch_futures.values())
    for future in futures:
        try:
            future.result()
        except Exception:
            pass


def ensure_bathymetry_band(
    tile, fine_nearshore_only: bool = False, intertidal_ok: bool = False
) -> Optional[str]:
    """Fetch (or recycle) the coastal bathymetry band for the tile.

    When a prefetch is in flight for the same tile and gating (started
    by :func:`prefetch_bathymetry_band` at Step 1), the caller joins it
    instead of fetching again; the future is consumed so a later build
    of the same tile re-evaluates fresh state.

    ``intertidal_ok`` (see :func:`_ensure_bathymetry_band_now`) is
    passed by the masks step for ``masks_use_DEM_too=True`` only; the
    DSF raster callers keep the default and never fetch intertidal-only
    sources.
    """
    key = (tile.lat, tile.lon, bool(fine_nearshore_only),
           bool(intertidal_ok))
    with _prefetch_futures_guard:
        future = _prefetch_futures.pop(key, None)
    # The caller now waits in the foreground: from here on, cell
    # completions (including those of a joined in-flight prefetch) may
    # drive the current step's progress bar.
    _foreground_wait.set()
    try:
        if future is not None:
            try:
                return future.result()
            except Exception as error:
                UI.vprint(
                    1,
                    "   WARNING: the bathymetry band prefetch failed (",
                    str(error),
                    "); fetching directly.",
                )
        return _ensure_bathymetry_band_now(
            tile, fine_nearshore_only, intertidal_ok
        )
    finally:
        _foreground_wait.clear()


def _resolve_band_cell(tile, cell_column, cell_row, code):
    """Path, stamp key and owner stamp for one (possibly overhang) cell.

    In-tile cells keep their historical stem (the file basename) so
    existing durable negatives stay valid.  Overhang cells (indices
    outside 0..9) resolve to the OWNING tile's canonical cell path —
    adjacent builds share one physical file, in whichever order they
    run — under a stamp key qualified by the owner tile (the basename
    alone would collide with this tile's own cell of the same local
    indices).
    """
    owner_lat = tile.lat + cell_row // 10
    owner_lon = tile.lon + cell_column // 10
    local_column = cell_column % 10
    local_row = cell_row % 10
    cell_path = FNAMES.bathymetry_band_cell(
        owner_lat,
        owner_lon,
        local_column,
        local_row,
        code,
        BATHYMETRY_CELL_RESOLUTION_M,
    )
    basename_stem = os.path.splitext(os.path.basename(cell_path))[0]
    if (owner_lat, owner_lon) == (tile.lat, tile.lon):
        return {
            "column": cell_column,
            "row": cell_row,
            "path": cell_path,
            "stem": basename_stem,
            "owner_stamp_path": None,
            "owner_stem": basename_stem,
        }
    return {
        "column": cell_column,
        "row": cell_row,
        "path": cell_path,
        "stem": "%s@%s" % (
            basename_stem,
            FNAMES.short_latlon(owner_lat, owner_lon),
        ),
        "owner_stamp_path": FNAMES.bathymetry_band_index(
            owner_lat, owner_lon
        ),
        "owner_stem": basename_stem,
    }


def _record_cell_download(temporary_path: str, fetch_seconds: float) -> None:
    """Feed one successful bathymetry cell transfer into the process-wide
    download meter (bytes on disk over the measured provider fetch time),
    so the build-time estimator prices these WCS/COG fetches.

    Telemetry only: fully guarded, so a meter problem — or a missing
    ``o4_engine`` — can never fail a cell.  Called once per completed
    cell response (both the foreground fan-out and the background
    prefetch reach it through the shared ``_fetch_cell``).
    """
    try:
        from o4_engine import download_meter as METER
    except Exception:
        METER = None
    if METER is None:
        return
    try:
        METER.record(os.path.getsize(temporary_path), fetch_seconds)
    except Exception:
        pass


def _ensure_bathymetry_band_now(
    tile, fine_nearshore_only: bool = False, intertidal_ok: bool = False
) -> Optional[str]:
    """The actual band fetch (docstring contract on the public wrapper).

    Returns the band VRT path, or ``None`` when GDAL is missing, no
    ``role=bathymetry`` provider covers the tile, the tile has no
    shoreline, or nothing could be fetched.  Cached cells and durable
    per-cell no-coverage negatives are honoured exactly like the
    coastline elevation band.

    ``fine_nearshore_only`` is the ``masks_use_DEM_too="auto"`` contract:
    the band is only fetched when the covering provider's native
    resolution is at most :data:`AUTO_MODE_MAXIMUM_RESOLUTION_M` — the
    coarse global fallbacks stay available to explicit ``True`` and to
    the DSF raster synthesis, but never auto-engage the mask ramp.  Auto
    mode additionally applies the airport-radius gate
    (:func:`_filter_cells_to_airport_reach`): only shoreline cells
    within ``tile.bathymetry_airport_radius_km`` of an apt.dat airport
    are fetched.

    ``intertidal_ok`` admits ``intertidal=True`` sources (exposed-flats
    lidar that stops at the waterline).  Only ``masks_use_DEM_too=True``
    passes it: everywhere else their data is a binary "flats" layer the
    free OpenStreetMap fallback matches (and the DSF ``sea_level``
    raster's ``min(measured, elevation - 2)`` convention makes their
    centimetre depths a strict no-op), so the slow national-server
    fetch is not worth starting.
    """
    if not has_gdal:
        UI.vprint(
            1,
            "   INFO: the bathymetry band requires the GDAL python"
            " bindings; masks keep their distance-only water fade.",
        )
        return None

    import O4_Airport_Elevation_Insets as INSETS

    all_definitions = INSETS.select_bathymetry_definitions(
        tile.lat, tile.lon)
    (definitions, intertidal, coarse) = _admitted_definitions(
        all_definitions, fine_nearshore_only, intertidal_ok)
    if intertidal and not definitions and not coarse:
        UI.vprint(
            1,
            "   INFO: the covering bathymetry source(s)",
            ", ".join(d["code"] for d in intertidal),
            "only measure exposed tidal flats; the OpenStreetMap"
            " shallow-water fallback serves those for free — set"
            " masks_use_DEM_too=True to fetch the measured flats"
            " anyway.",
        )
    if coarse and not definitions:
        UI.vprint(
            1,
            "   INFO: the covering bathymetry source(s)",
            ", ".join(d["code"] for d in coarse),
            "are coarse: they fill the depth-graded masks from one"
            " tile raster (O4_Bathymetry_Coarse), not this fine band.",
        )
    if not definitions:
        UI.vprint(
            2,
            "   INFO: no bathymetry provider covers this tile; masks keep"
            " their distance-only water fade.",
        )
        return None

    geometries = _band_geometry(tile)
    if geometries is None and UI.red_flag:
        # Stopped, not failed: no warning (#704).
        return None
    if geometries is None:
        UI.lvprint(
            0,
            "   WARNING: the coastline download for the bathymetry band"
            " failed; the band is skipped and the build continues.",
        )
        return None
    (coastline, inland) = geometries
    if coastline.is_empty and inland is None:
        UI.vprint(
            1,
            "   INFO: this tile has no shoreline; the bathymetry band is"
            " skipped.",
        )
        return None

    from shapely.affinity import scale as _scale_geometry
    from shapely.geometry import Point

    metres_per_degree_longitude = GEO.lon_to_m(tile.lat + 0.5)
    metres_per_degree_latitude = GEO.lat_to_m

    def _metre_scaled(geometry):
        return _scale_geometry(
            geometry,
            xfact=metres_per_degree_longitude,
            yfact=metres_per_degree_latitude,
            origin=(0.0, 0.0),
        )

    scaled_coastline = None if coastline.is_empty else _metre_scaled(
        coastline
    )
    scaled_inland = None if inland is None else _metre_scaled(inland)
    cell_half_diagonal_m = 0.5 * (
        (BATHYMETRY_CELL_DEGREES * metres_per_degree_longitude) ** 2
        + (BATHYMETRY_CELL_DEGREES * metres_per_degree_latitude) ** 2
    ) ** 0.5
    coastline_reach_m = (
        float(getattr(tile, "bathymetry_band_km", 5.0)) * 1000.0
        + cell_half_diagonal_m
    )
    inland_reach_m = INLAND_WATER_BAND_KM * 1000.0 + cell_half_diagonal_m

    cell_indices = []
    cell_count = 10  # a 1 degree tile is a 10 x 10 grid of 0.1 degree cells
    # ... plus one overhang ring into the neighbouring tiles (indices -1
    # and 10): the coastline geometry holds the complete OSM ways that
    # touch this tile, so distance selection keeps working across the
    # edge.
    for cell_column in range(-BAND_OVERHANG_CELLS,
                             cell_count + BAND_OVERHANG_CELLS):
        for cell_row in range(-BAND_OVERHANG_CELLS,
                              cell_count + BAND_OVERHANG_CELLS):
            centre = Point(
                (cell_column + 0.5)
                * BATHYMETRY_CELL_DEGREES
                * metres_per_degree_longitude,
                (cell_row + 0.5)
                * BATHYMETRY_CELL_DEGREES
                * metres_per_degree_latitude,
            )
            selected = (
                scaled_coastline is not None
                and scaled_coastline.distance(centre) <= coastline_reach_m
            ) or (
                scaled_inland is not None
                and scaled_inland.distance(centre) <= inland_reach_m
            )
            if selected:
                cell_indices.append((cell_column, cell_row))

    if not cell_indices:
        UI.vprint(
            1,
            "   INFO: no tile cell lies within the bathymetry band; the"
            " band is skipped.",
        )
        return None

    if fine_nearshore_only:
        # Auto mode concentrates measured depth where flying happens low
        # (ruling 2026-07-16); explicit True keeps the whole shoreline.
        anchor_categories = _enabled_anchor_categories(tile)
        if not anchor_categories:
            UI.vprint(
                1,
                "   INFO: every bathymetry anchor type (airports,"
                " seaplane bases, heliports) is unchecked; the band is"
                " skipped and the masks keep the distance fade (plus the"
                " mapped shallow-water fallback).",
            )
            return None
        (cell_indices, dropped_count, gate_engaged) = (
            _filter_cells_to_airport_reach(
                tile,
                anchor_categories,
                cell_indices,
                metres_per_degree_longitude,
                metres_per_degree_latitude,
                cell_half_diagonal_m,
            )
        )
        if gate_engaged and not cell_indices:
            UI.vprint(
                1,
                "   INFO: no shoreline cell lies within",
                float(getattr(tile, "bathymetry_airport_radius_km",
                              DEFAULT_AIRPORT_RADIUS_KM)),
                "km of an enabled anchor (airport/seaplane"
                " base/heliport); the bathymetry band is skipped and the"
                " masks keep the distance fade (plus the mapped"
                " shallow-water fallback).",
            )
            return None
        if gate_engaged and dropped_count:
            UI.vprint(
                1,
                "   Airport-radius gate: keeping",
                len(cell_indices),
                "of",
                len(cell_indices) + dropped_count,
                "shoreline cells (within",
                float(getattr(tile, "bathymetry_airport_radius_km",
                              DEFAULT_AIRPORT_RADIUS_KM)),
                "km of an enabled anchor; masks_use_DEM_too=True fetches"
                " all).",
            )

    band_directory = FNAMES.bathymetry_band_directory(tile.lat, tile.lon)
    os.makedirs(band_directory, exist_ok=True)
    stamp_path = FNAMES.bathymetry_band_index(tile.lat, tile.lon)
    previous_stamp = _read_current_stamp(stamp_path, all_definitions)
    provider_passes = {}
    # MERGE semantics (2026-09-04): every recorded outcome of every
    # provider carries over — durable negatives AND the other gating's
    # ``ok`` cells — and this pass updates the entries of its own
    # provider's cells.  Dropping another provider's entries was one half
    # of the stamp ping-pong between the masks and DSF callers.
    cell_outcomes = _stamp_cells(previous_stamp)
    gating_key = _band_gating_key(tile, fine_nearshore_only, intertidal_ok)

    def _persist_stamp(code, record, holding_lock):
        """Write the merged stamp — ONLY when it carries new information.

        ``record`` is this gating's settle record (``None`` while the
        pass is still walking providers).  The lock is taken for the
        write alone: a settled pass never creates ``fetch.lock`` churn.
        """
        nonlocal previous_stamp
        stamp = _merged_stamp(
            previous_stamp, cell_outcomes, code, gating_key, record,
            all_definitions, provider_passes)
        if stamp is None:
            return
        if holding_lock:
            _write_band_stamp(stamp_path, stamp)
            previous_stamp = stamp
            return
        if _acquire_band_lock(band_directory, wait=False):
            try:
                _write_band_stamp(stamp_path, stamp)
                previous_stamp = stamp
            finally:
                _release_band_lock(band_directory)

    # Walk the covering providers best-first: a provider whose coverage
    # claim exceeds its data (the Allen Coral Atlas library before any
    # package is downloaded) must not starve the ones behind it.
    # WHY THIS TILE HAS NO BAND (owner RULINGS 2026-09-12as (4)): Qatar
    # and Peru are simply outside CORALATLAS's reef atlas — a WARNING
    # there reports weather as breakage.  A provider that answered "no
    # data here" for every one of its cells is NO COVERAGE (INFO, named);
    # a provider whose cells errored or timed out is a FETCH FAILURE
    # (WARNING).  ``_fetch_cell``'s outcome is the evidence: NO_COVERAGE
    # for a durable negative, ``None`` for a transient one.
    no_coverage_codes = []
    fetch_failure_codes = []
    for definition in definitions:
        if UI.red_flag:
            return None
        code = definition["code"]
        reached = [
            d["code"] for d in definitions[: definitions.index(definition) + 1]
        ]
        cells = [
            _resolve_band_cell(tile, cell_column, cell_row, code)
            for (cell_column, cell_row) in cell_indices
        ]
        cells_total = len(cells)

        # Overhang cells honour the OWNER tile's durable no-coverage
        # negatives (one stamp read per neighbour, on demand).
        owner_stamp_negatives = {}

        def _owner_recorded_no_coverage(cell):
            owner_stamp_path = cell["owner_stamp_path"]
            if not owner_stamp_path:
                return False
            if owner_stamp_path not in owner_stamp_negatives:
                owner_stamp_negatives[owner_stamp_path] = {
                    stem
                    for (stem, outcome) in _read_current_stamp(
                        owner_stamp_path, all_definitions
                    ).get("cells", {}).items()
                    if outcome == NO_COVERAGE
                }
            return (
                cell["owner_stem"] in owner_stamp_negatives[owner_stamp_path]
            )

        UI.vprint(
            1,
            "   Bathymetry band from",
            code,
            "-",
            cells_total,
            "cell(s) at",
            BATHYMETRY_CELL_RESOLUTION_M,
            "m.",
        )

        def _fetch_cell(cell):
            """Fetch one missing cell; returns (stem, outcome or None).

            The strategy writes into a pid-suffixed temporary path that
            is :func:`os.replace`d onto the final cell path only once it
            verifies — a concurrent reader (or a crash mid-download)
            never sees a partial cell file.
            """
            if UI.red_flag:
                # A cancelled build drains the fan-out quickly instead of
                # keeping the worker child alive on background fetches.
                return (cell["stem"], None)
            # Overhang cells live in the (possibly not yet created)
            # neighbour tile's band directory.
            os.makedirs(os.path.dirname(cell["path"]), exist_ok=True)
            # An overhang cell is the neighbour tile's own cell too, and
            # the band locks are per tile: one flight per cell (#2258).
            with DOWNLOADS.hold_flight(cell["path"] + ".lock",
                                       lambda: UI.red_flag) as held:
                if not held:
                    return (cell["stem"], None)
                if (os.path.isfile(cell["path"])
                        and _cell_file_state(cell["path"]) == "valid"):
                    return (cell["stem"], "ok")
                return _fetch_held_cell(cell)

        def _fetch_held_cell(cell):
            temporary_path = "%s.part%d.tif" % (
                cell["path"],
                os.getpid(),
            )
            try:
                fetch_t0 = time.monotonic()
                # A warp that FAILED (404, GDAL open error) says nothing
                # about coverage: it raises here instead of answering
                # "no data" (#2265).
                with warp_failure_is_transient():
                    provenance = INSETS.fetch_inset(
                        definition,
                        (
                            tile.lon
                            + cell["column"] * BATHYMETRY_CELL_DEGREES,
                            tile.lat + cell["row"] * BATHYMETRY_CELL_DEGREES,
                            tile.lon
                            + (cell["column"] + 1) * BATHYMETRY_CELL_DEGREES,
                            tile.lat
                            + (cell["row"] + 1) * BATHYMETRY_CELL_DEGREES,
                        ),
                        BATHYMETRY_CELL_RESOLUTION_M,
                        temporary_path,
                    )
                fetch_seconds = time.monotonic() - fetch_t0
            except Exception as error:
                # Transient (network/GDAL) failure: skipped, not recorded
                # as a durable negative.
                UI.vprint(
                    2,
                    "   Bathymetry band cell fetch error at",
                    cell["stem"],
                    ":",
                    str(error),
                )
                provenance = None
                outcome = None
            else:
                if provenance is None:
                    outcome = NO_COVERAGE
                else:
                    file_state = _cell_file_state(temporary_path)
                    if file_state == "valid":
                        # One meter sample per successful cell response,
                        # measured before the file moves off temporary_path.
                        _record_cell_download(temporary_path, fetch_seconds)
                        os.replace(temporary_path, cell["path"])
                        return (cell["stem"], "ok")
                    if file_state == "empty":
                        # A readable raster with zero valid pixels: the
                        # provider has no data in this window — durable.
                        outcome = NO_COVERAGE
                    else:
                        # Truncated/unreadable download: transient.
                        UI.vprint(
                            2,
                            "   Bathymetry band cell",
                            cell["stem"],
                            "downloaded unreadable; will refetch on the"
                            " next build.",
                        )
                        outcome = None
            # A no-coverage answer never created the temporary file;
            # removing a path that is not there is a write to the guard.
            if os.path.exists(temporary_path):
                try:
                    os.remove(temporary_path)
                except OSError:
                    pass
            return (cell["stem"], outcome)

        def _scan_cells(candidate_cells):
            """Split cells into (already-settled count, still missing).

            A cached cell only settles when its file verifies — a
            truncated or fully-nodata leftover (interrupted or formerly
            racing fetch) is deleted and refetched; ``index.json`` alone
            is never trusted.
            """
            settled = 0
            still_missing = []
            for cell in candidate_cells:
                if os.path.isfile(cell["path"]):
                    if _cell_file_state(cell["path"]) == "valid":
                        cell_outcomes[cell["stem"]] = "ok"
                        settled += 1
                        continue
                    UI.vprint(
                        1,
                        "   Bathymetry band: cached cell",
                        cell["stem"],
                        "is broken (interrupted earlier fetch);"
                        " refetching it.",
                    )
                    try:
                        os.remove(cell["path"])
                    except OSError:
                        pass
                if cell_outcomes.get(cell["stem"]) == NO_COVERAGE:
                    settled += 1
                    continue
                if _owner_recorded_no_coverage(cell):
                    cell_outcomes[cell["stem"]] = NO_COVERAGE
                    settled += 1
                    continue
                still_missing.append(cell)
            return (settled, still_missing)

        (cells_done, missing_cells) = _scan_cells(cells)

        if missing_cells:

            def _waiting_progress():
                """Progress while another process fetches: its cells
                appear on disk one by one."""
                cells_present = sum(
                    1
                    for cell in missing_cells
                    if os.path.isfile(cell["path"])
                )
                _report_band_progress(
                    cells_done + cells_present, cells_total
                )

            if not _acquire_band_lock(band_directory, _waiting_progress):
                UI.vprint(
                    1, "   Bathymetry band fetch cancelled."
                )
                return None
            try:
                # Another process may have fetched cells (and recorded
                # durable negatives) while we waited on its lock:
                # honour its stamp and rescan before downloading.
                previous_stamp = _read_current_stamp(
                    stamp_path, all_definitions)
                for stem, outcome in _stamp_cells(previous_stamp).items():
                    cell_outcomes.setdefault(stem, outcome)
                (resumed, missing_cells) = _scan_cells(missing_cells)
                cells_done += resumed
                _report_band_progress(cells_done, cells_total)

                def _consume_fetch_result(stem, outcome):
                    # Main thread only (results are consumed serially).
                    nonlocal cells_done
                    if outcome is not None:
                        cell_outcomes[stem] = outcome
                    cells_done += 1
                    UI.vprint(
                        1,
                        "   Bathymetry band:",
                        cells_done,
                        "/",
                        cells_total,
                        "cell(s) done.",
                    )
                    _report_band_progress(cells_done, cells_total)
                    _refresh_band_lock(band_directory)

                if missing_cells and not UI.red_flag:
                    # The first cell fetches alone: it warms the
                    # provider's authenticated session (one sign-in, not
                    # a stampede) and settles discovery caches; the rest
                    # fan out in parallel.
                    (stem, outcome) = _fetch_cell(missing_cells[0])
                    _consume_fetch_result(stem, outcome)
                    remaining_cells = missing_cells[1:]
                    if remaining_cells and not UI.red_flag:
                        from concurrent.futures import (
                            ThreadPoolExecutor,
                            as_completed,
                        )

                        with ThreadPoolExecutor(
                            max_workers=_cell_fetch_worker_count(
                                len(remaining_cells)
                            )
                        ) as fetch_pool:
                            fetch_futures = [
                                fetch_pool.submit(_fetch_cell, cell)
                                for cell in remaining_cells
                            ]
                            for fetch_future in as_completed(
                                fetch_futures
                            ):
                                (stem, outcome) = fetch_future.result()
                                _consume_fetch_result(stem, outcome)

                # What was learned is persisted under the lock we hold
                # (crash-resume: the next pass starts from here).  This
                # gating's settle record joins it below, once the pass
                # knows whether the provider yields.
                _persist_stamp(code, None, holding_lock=True)
            finally:
                _release_band_lock(band_directory)
        else:
            _report_band_progress(cells_done, cells_total)

        existing_cells = [
            cell for cell in cells if os.path.isfile(cell["path"])
        ]
        # A cell left without an answer (transient failure) is asked again
        # next build, so this pass settles nothing for the stamp.
        answered = all(
            cell_outcomes.get(cell["stem"]) in ("ok", NO_COVERAGE)
            for cell in cells
        )
        provider_passes[code] = answered
        settled_here = bool(existing_cells) or definition is definitions[-1]
        if not (settled_here and answered):
            _persist_stamp(code, None, holding_lock=False)
        elif settled_here:
            # The pass settles on this provider: record the gating with
            # the providers it walked and the mosaic it yields — the
            # evidence :func:`is_cached` needs to admit a later pass
            # without re-deriving the geometry.  Written only when the
            # record is new information (see :func:`_merged_stamp`).
            _persist_stamp(
                code,
                {
                    "provider": code,
                    "reached": reached,
                    "mosaic": sorted(cell["stem"] for cell in existing_cells),
                },
                holding_lock=False,
            )
        if not existing_cells:
            if cells and all(cell_outcomes.get(cell["stem"]) == NO_COVERAGE
                             for cell in cells):
                no_coverage_codes.append(code)
            else:
                fetch_failure_codes.append(code)
            UI.vprint(
                1,
                "   INFO:",
                code,
                "yielded no bathymetry for this tile; trying the next"
                " covering provider."
                if definition is not definitions[-1]
                else "yielded no bathymetry for this tile.",
            )
            continue

        cell_paths = [cell["path"] for cell in existing_cells]
        vrt_path = _find_band_vrt(tile.lat, tile.lon, code, cell_paths)
        if vrt_path is not None:
            # The mosaic on disk references exactly these cells: nothing
            # to rebuild.  (GDAL's write bypasses the Python-level write
            # guard, so an unconditional rebuild was a shared-repo
            # mutation the harness could only detect after the fact.)
            return vrt_path
        vrt_path = _new_band_vrt_path(
            tile.lat, tile.lon, code,
            [cell["stem"] for cell in existing_cells])
        # Built beside its final name then renamed into place: another
        # process may be reading the previous mosaic right now, and a
        # rename within the directory keeps the cell references valid.
        temporary_vrt_path = "%s.part%d" % (vrt_path, os.getpid())
        mosaic = gdal.BuildVRT(
            temporary_vrt_path,
            cell_paths,
            options=gdal.BuildVRTOptions(
                resolution="highest",
                resampleAlg="bilinear",
                srcNodata=-32768,
                VRTNodata=-32768,
            ),
        )
        mosaic = None  # release the handle: flush the mosaic to disk
        os.replace(temporary_vrt_path, vrt_path)
        return vrt_path

    if no_coverage_codes and not fetch_failure_codes:
        # Every provider that covers this tile reported no data here:
        # the tile has no reef/bathymetry survey, which is not a fault.
        UI.vprint(
            1,
            "   INFO: no bathymetry here —",
            ", ".join(no_coverage_codes),
            "report no coverage for this tile; masks keep their"
            " distance-only water fade.",
        )
    else:
        UI.lvprint(
            0,
            "   WARNING: no bathymetry band cell could be fetched for this"
            " tile"
            + (" (" + ", ".join(fetch_failure_codes) + " failed)"
               if fetch_failure_codes else "")
            + "; masks keep their distance-only water fade.",
        )
    return None
