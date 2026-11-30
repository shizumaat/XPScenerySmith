"""How long ONE airport's patch solve takes, before it runs (#2045).

The tile progress bar and the time estimates price the vector step as its
OSM overhead plus the airports it solves.  An airport solve is the
dominant cost of a cached tile (``+39-105`` on 2026-11-13: KDEN 1,340 s of
a 1,837 s build), so pricing the step as "the vector step's median" left
the bar still for most of the build.  One airport is priced from, in
order:

1. its OWN recorded solves, the median of the newest
   :data:`OWN_WINDOW` — the per-airport store
   ``~/.ortho4xp/auto_patch_build_times/<ICAO>.json`` (the store the
   harness's ``check_build_time.py`` writes v2 stage clocks into; the
   session appends one ``"source": "app"`` record per solved airport,
   :func:`record`) and the per-airport seconds the tile store carries
   (``features.airport_seconds``).  v1 records (no ``engine`` key) are a
   retired engine and never count;
2. its SIZE — the square root of its extent's area in km² from the
   engine's airport index (``O4_Airport_Index``), times a rate learned
   over every recorded solve with a size;
3. :data:`DEFAULT_SECONDS`.

Measured over the owner's 1,296 logged solves (World pack
``build_logs``, 2026-11-13; ``Auto-patch: X took Ns``), replayed in order:
an airport's own last three solves predict the next within 1.36x (median;
p90 2.2x); the size rule within 1.72x (p90 4.0x) — runway count 1.85x
(6.0x), a constant 2.68x (6.5x).  Size is a weak witness (the scenery
pack's object count dominates: KDEN's custom pack solves 1,340 s on a
10 km field); history wins whenever it exists.

Airports solve in parallel workers, so a tile's airport WALL time is the
longest of its airports, not their sum (:func:`wall_seconds`).  Advisory
only: every function swallows its errors.
"""

from __future__ import annotations

import json
import math
import os
import statistics
import time

__all__ = ["STORE_DIRECTORY", "record", "note_phases", "predict_each", "longest_first",
           "booking_gigabytes", "job",
           "wall_seconds", "size_km"]

STORE_DIRECTORY = os.path.join(
    os.path.expanduser("~"), ".ortho4xp", "auto_patch_build_times")

#: Records kept per airport (newest last); the same window as a tile's.
RECORDS_KEPT = 8
#: Solves of the airport's own history the estimate is the median of.
OWN_WINDOW = 3
#: Seconds per km of airport size before any sized solve is recorded:
#: the median over the owner's logged solves.
DEFAULT_SIZE_RATE = 44.5
#: An airport with no history and no known size.
DEFAULT_SECONDS = 120.0

#: The airport index file; None = the data folder's
#: (``O4_File_Names.airport_index_cache``).  Tests and the replay set it.
INDEX_PATH = None

_INDEX: dict = {}


def _finite(value):
    return isinstance(value, (int, float)) and math.isfinite(value) \
        and value > 0


def size_km(icao, index_path=None):
    """The airport's size: sqrt of its extent's area (km²) in the airport
    index, or None (no index, no extent).  The index is read once per
    file stamp."""
    try:
        index_path = index_path or INDEX_PATH
        if index_path is None:
            import O4_File_Names as FNAMES
            index_path = FNAMES.airport_index_cache()
        stamp = (index_path, os.path.getmtime(index_path))
        if _INDEX.get("stamp") != stamp:
            import O4_Airport_Index as AIRPORT_INDEX
            sizes = {}
            for entry in AIRPORT_INDEX.load_index(index_path):
                if entry.extent:
                    (s, w, n, e) = entry.extent
                    area = ((n - s) * 111.0) * ((e - w) * 111.0
                                                * math.cos(math.radians(entry.lat)))
                    sizes[entry.code] = math.sqrt(max(area, 0.01))
            _INDEX.clear()
            _INDEX.update(stamp=stamp, sizes=sizes)
        return _INDEX["sizes"].get(str(icao).upper())
    except Exception:
        return None


def _path(icao, store):
    return os.path.join(store or STORE_DIRECTORY, f"{str(icao).upper()}.json")


def _load(icao, store=None):
    try:
        with open(_path(icao, store), encoding="utf-8") as f:
            records = json.load(f)
        return [r for r in records if isinstance(r, dict)] \
            if isinstance(records, list) else []
    except Exception:
        return []


#: the stage clocks a finished build handed over for its airport's next
#: :func:`record` (``{ICAO: {stage: seconds}}``, :func:`note_phases`)
_PENDING_PHASES: dict = {}
#: and its stage cache's answers (``{ICAO: {"hit": [...], ...}}``)
_PENDING_CACHE: dict = {}
#: what a recorded peak is booked with on top: the next build of the same
#: airport may grow past the last one (``step_memory``'s own margin)
PEAK_MARGIN = 1.15
#: a build with no recorded peak: gigabytes = COLD_GB x seconds^COLD_POWER.
#: From the 21 airports whose solve seconds and peak were both recorded by
#: 2026-11-30 (43 s - 5507 s, 0.6 - 16.8 GB); an airport's extent predicts
#: its peak far worse (0.25 - 8.5 times)
COLD_GB, COLD_POWER = 0.5, 0.4
#: a build with no record may JUMP to this many times what its load phase
#: held: the median of the six measured on 2026-11-30 (LFFE 7.7, LFAY 5.2,
#: LFPT 5.1, LFOB 4.6, HECA 4.5, LFAR 5.2), until three airports' own records
#: say (:func:`_load_ratio`)
COLD_LOAD_RATIO = 5.1
#: and its process's peak footprint (``{ICAO: GB}``), what its tree held
#: in each phase (``O4_Build_Peaks``) and the seconds it was paused
_PENDING_PEAK: dict = {}
_PENDING_PROFILE: dict = {}
_PENDING_PAUSED: dict = {}


def note_phases(icao, wall_s):
    """Hand ``icao``'s v2 stage clocks (the build report's ``wall_s``,
    ``auto_patch.engine_v2``, with the worker's waits and clocks around
    it) to its next :func:`record` as ``phase_seconds`` (#2206: every app
    record since the v2 switch carried ``{}``).  The report's ``total`` is
    the total, never a phase (the ``check_build_time`` store rule); the
    ``stage_cache`` answers go beside the phases (``stage_cache``), so
    ``phase_seconds`` stays seconds only.  Never raises."""
    try:
        given = dict(wall_s or {})
        cache = given.pop("stage_cache", None)
        peak = given.pop("peak_gb", None)
        if icao and _finite(peak):
            _PENDING_PEAK[str(icao).upper()] = float(peak)
        phases = given.pop("phase_peak_gb", None)
        if icao and phases:
            _PENDING_PROFILE[str(icao).upper()] = phases
        if icao and _finite(given.get("paused")):
            _PENDING_PAUSED[str(icao).upper()] = float(given["paused"])
        clocks = {str(k): round(float(v), 2) for k, v in given.items()
                  if k != "total" and _finite(v)}
        if icao and clocks:
            _PENDING_PHASES[str(icao).upper()] = clocks
        if icao and isinstance(cache, dict) and cache:
            _PENDING_CACHE[str(icao).upper()] = cache
    except Exception:
        pass


def record(icao, seconds, size=None, store=None, now=None):
    """Append one solved airport's wall seconds (atomic write, newest
    :data:`RECORDS_KEPT` kept) with the stage clocks :func:`note_phases`
    handed over for it.  Never raises."""
    try:
        if not icao or not _finite(seconds):
            return
        # paused time is not the airport's (RULINGS 2026-11-30g)
        paused = _PENDING_PAUSED.pop(str(icao).upper(), 0.0)
        if seconds > paused:
            seconds = float(seconds) - paused
        entry = {"finished_at": float(now if now is not None else time.time()),
                 "engine": "v2", "source": "app",
                 "phase_seconds": _PENDING_PHASES.pop(str(icao).upper(), {}),
                 "total_seconds": round(float(seconds), 2)}
        cache = _PENDING_CACHE.pop(str(icao).upper(), None)
        if cache:
            entry["stage_cache"] = cache
        peak = _PENDING_PEAK.pop(str(icao).upper(), None)
        if _finite(peak):
            entry["peak_gb"] = peak
        profile = _PENDING_PROFILE.pop(str(icao).upper(), None)
        if profile:
            entry["phase_peak_gb"] = profile
        if _finite(size):
            entry["features"] = {"size_km": round(float(size), 3)}
        records = (_load(icao, store) + [entry])[-RECORDS_KEPT:]
        os.makedirs(store or STORE_DIRECTORY, exist_ok=True)
        path = _path(icao, store)
        with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
            json.dump(records, f, indent=1)
        os.replace(path + ".tmp", path)
    except Exception:
        pass


def _own_samples(icao, tile_records, store, before):
    """``[(finished_at, seconds)]`` of this airport's v2 solves, oldest
    first."""
    out = []
    for r in _load(icao, store):
        at = float(r.get("finished_at") or 0)
        if r.get("engine") == "v2" and _finite(r.get("total_seconds")) \
                and (before is None or at < before):
            out.append((at, float(r["total_seconds"])))
    for r in tile_records or ():
        seconds = ((r.get("features") or {}).get("airport_seconds")
                   or {}).get(str(icao).upper())
        at = float(r.get("finished_at") or 0)
        if _finite(seconds) and (before is None or at < before):
            out.append((at, float(seconds)))
    return sorted(out)


def _size_rate(store=None, before=None):
    """Median seconds per km of size over every recorded solve with a
    size, else :data:`DEFAULT_SIZE_RATE`."""
    rates = []
    try:
        names = os.listdir(store or STORE_DIRECTORY)
    except Exception:
        names = []
    for name in names:
        if not name.endswith(".json"):
            continue
        for r in _load(name[:-5], store):
            size = (r.get("features") or {}).get("size_km")
            if (r.get("engine") == "v2" and _finite(size)
                    and _finite(r.get("total_seconds"))
                    and (before is None
                         or float(r.get("finished_at") or 0) < before)):
                rates.append(float(r["total_seconds"]) / float(size))
    return statistics.median(rates) if rates else DEFAULT_SIZE_RATE


def _predict(icao, size=None, tile_records=(), store=None, before=None,
            rate=None):
    """One airport's predicted solve seconds (the module docstring's
    order).  ``before`` limits the history to records finished before it
    (the estimate-error replay); ``rate`` is a precomputed size rate."""
    try:
        own = _own_samples(icao, tile_records, store, before)
        if own:
            return float(statistics.median(
                [s for _at, s in own[-OWN_WINDOW:]]))
        if _finite(size):
            if rate is None:
                rate = _size_rate(store, before)
            return float(rate) * float(size)
    except Exception:
        pass
    return DEFAULT_SECONDS


def wall_seconds(airports, tile_records=(), store=None, before=None):
    """The tile's airport WALL seconds: the longest of its airports
    (they solve in parallel workers).  ``airports`` maps ICAO -> size
    (km, or None: looked up in the airport index).  0.0 for none."""
    airports = {icao: (size if _finite(size) else size_km(icao))
                for icao, size in dict(airports or {}).items()}
    if not airports:
        return 0.0
    rate = _size_rate(store, before) \
        if any(_finite(s) for s in airports.values()) else None
    return max(_predict(icao, size, tile_records, store, before, rate)
               for icao, size in airports.items())


def predict_each(airports, tile_records=(), store=None):
    """``{icao: seconds}`` for each airport (the session's per-airport
    shares of the vector step)."""
    sizes = {icao: size_km(icao) for icao in airports or ()}
    rate = _size_rate(store) if any(_finite(s) for s in sizes.values()) \
        else None
    return {icao: _predict(icao, size, tile_records, store, None, rate)
            for icao, size in sizes.items()}


def longest_first(tasks: list) -> list:
    """``tasks`` (each a dict with ``"icao"``) in the order their builds
    should START: longest predicted first, task order among equals, and
    ``tasks``' own order when no prediction can be read.  A tile's vector
    step ends when its last airport ends, so the long pole starts first;
    only the start order moves, never an output."""
    try:
        seconds = predict_each([t["icao"] for t in tasks])
    except Exception:
        return list(tasks)
    order = sorted(range(len(tasks)),
                   key=lambda i: (-float(seconds.get(tasks[i]["icao"]) or 0.0), i))
    return [tasks[i] for i in order]


def booking_gigabytes(icao, store=None):
    """What ``icao``'s build books on the machine ledger: the largest peak
    footprint its records hold times :data:`PEAK_MARGIN` (a cached solve's
    record is small, so the largest, never the last); with none, what a
    build of its recorded (else predicted) seconds holds
    (:data:`COLD_GB`).  At most half of what the machine may give builds
    (a need no moment of a busy run could meet would wait for the whole
    run to end); ``None`` — the flat worker's — when nothing can be read.
    Never raises."""
    try:
        import O4_Machine_Slots as SLOTS
        import O4_Parallel_Utils as PU
        own = _load(icao, store)
        peak = max([r["peak_gb"] for r in own
                    if _finite(r.get("peak_gb"))] or [0.0])
        if peak:
            need = peak * PEAK_MARGIN
        else:
            seconds = max([r["total_seconds"] for r in own
                           if _finite(r.get("total_seconds"))]
                          or [_predict(icao, size_km(icao), store=store)])
            need = max(SLOTS.BUDGET["worker_gb"],
                       COLD_GB * float(seconds) ** COLD_POWER)
        room = PU.machine_memory_gigabytes() - SLOTS.headroom_gigabytes()
        return min(need, max(1.0, room / 2.0))
    except Exception:
        return None


def _profile(icao, store=None):
    """``(points, starts, seconds)`` of the recorded build of ``icao`` that
    held the most: ``points`` ``[[work seconds, GB], …]`` of its process
    tree, ``starts`` the work second each phase began (a running build's
    place is read from its phase, so a fast or slow phase never shifts the
    ones after it); ``None`` with no such record."""
    best = None
    for r in _load(icao, store):
        try:
            rows = [(str(stage), float(s), [float(g) for g in gbs])
                    for stage, s, gbs in r.get("phase_peak_gb") or ()]
            peak = max(max(gbs) for _stage, _s, gbs in rows)
        except (TypeError, ValueError):
            continue
        if best is None or peak >= best[0]:
            best = (peak, rows)
    if best is None:
        return None
    points, starts, at = [], {}, 0.0
    for stage, seconds, gbs in best[1]:
        starts.setdefault(stage, round(at, 2))
        for k, gb in enumerate(gbs):
            points.append([round(at + seconds * k / len(gbs), 2), gb])
            points.append([round(at + seconds * (k + 1) / len(gbs), 2), gb])
        at += seconds
    return points, starts, at


_RATIO: dict = {}


def _load_ratio(store=None):
    """How many times what its load phase held a build holds at most: the
    median over every recorded airport's phases (read once per process),
    :data:`COLD_LOAD_RATIO` until three have any."""
    folder = store or STORE_DIRECTORY
    if folder not in _RATIO:
        ratios = []
        try:
            names = [n[:-5] for n in os.listdir(folder) if n.endswith(".json")]
        except OSError:
            names = []
        for name in names:
            for r in _load(name, store):
                try:
                    rows = [(str(s), max(gbs)) for s, _sec, gbs
                            in r.get("phase_peak_gb") or ()]
                    load = max(gb for stage, gb in rows if stage == "load")
                    ratios.append(max(gb for _stage, gb in rows) / load)
                except (TypeError, ValueError, ZeroDivisionError):
                    continue
        _RATIO[folder] = (statistics.median(ratios) if len(ratios) >= 3
                          else COLD_LOAD_RATIO)
    return _RATIO[folder]


def job(icao, store=None, terrain_gb=0.0):
    """What the machine's memory plan (``O4_Machine_Plan``) knows of one
    build before it starts: ``est`` its work seconds, ``gb`` the flat
    booking (:func:`booking_gigabytes`), and the recorded ``points`` and
    ``starts`` (:func:`_profile`), empty with none — and then ``reserve``,
    what it may jump to: ``terrain_gb`` (the tile's raster, what its load
    phase holds) times :func:`_load_ratio`.  Never raises."""
    try:
        gb = booking_gigabytes(icao, store)
        if gb is None:
            return None
        profile = _profile(icao, store)
        points, starts, est = profile or ([], {}, 0.0)
        reserve = 0.0 if points else _load_ratio(store) * float(terrain_gb)
        return {"icao": str(icao), "gb": round(float(gb), 2), "points": points,
                "starts": starts, "reserve": round(reserve, 2), "est": round(est or _predict(
                    icao, size_km(icao), store=store), 1)}
    except Exception:
        return None
