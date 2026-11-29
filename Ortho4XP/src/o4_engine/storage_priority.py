"""TILE PRIORITY: what the disk budget clears first (#2087, owner
2026-11-14T16:57Z, refining RULINGS 2026-11-10d (3)):

    "Automatic cleanup, should be filling the storage budget before
    needing to remove anything, and then it should be removing things in
    priority order, so older things, tiles that are not favorites, etc.
    are removed first"

Over a budget the user set (``storage_budget.hold``), :func:`clear`
frees ``over_by`` bytes BULK FIRST, a built tile's rebuild inputs last
(#2207, owner 2026-11-21: an over-budget pass cleared the ~1 MB map data
of ~100 built tiles while their imagery stayed):

1. SHARED bulk -- cache files that belong to no one tile, the first
   :data:`SHARED_BULK` tiers of :data:`SHARED_TIERS` (temp, logs,
   previews, the texture cache, scenery dumps, airport pack caches),
   then the World pack's drapes;
2. TILE BULK -- :data:`BULK_STEPS` (orthophotos, masks, sharp imagery
   made low-res) of every clearable tile in :func:`_ranked` order:
   non-favorites before favorites, then the tile used longest ago first
   (built, flown near or read: the newest of its files' times --
   ``storage._last_used`` -- its DSFs and its sharp imagery's
   ``last_near_at`` / ``fetched_at`` in the on-demand index);
3. SHARED inputs -- the rest of :data:`SHARED_TIERS` (elevation and map
   data outside any tile folder, regional extracts, rebuild data);
4. TILE INPUTS -- :data:`INPUT_STEPS`, each step over every clearable
   tile before the next step: their rebuild data, then their elevation
   and map data (an airport tile shrinks to its package there,
   ``storage_packages._package_tile``); tiles never built first, built
   tiles last (:func:`_inputs_ranked`).

Within a tier or a tile's step, least recently used first.
:data:`TILE_STEPS` is one tile's whole order, which :func:`offload`
(moving, nothing lost) still walks tile by tile.

PROTECTED, never cleared (:func:`_protected`): a shared file written or
read in the last :data:`RECENT_DAYS` days (#2093), a tile built or queued in
this engine session (:func:`note_session`, from ``session.build`` /
``enqueue_build``), a tile used in the last :data:`RECENT_DAYS` days
(that also covers a build another process is running: it writes its
tile's files now), and every input those tiles' builds read
(``tile_bundle.inputs.files``: their map data, elevation and the
neighbours' base rasters), whichever tile a file belongs to.  When what
is left to clear is protected, the budget stays over and
``storage.log`` says so.

Every deletion goes through the sweep (``storage._Sweep.delete``): a
built tile is packaged before its first file goes (``package_first``),
and a file moves to a mounted storage tier with room instead of being
deleted (``storage_tier_data``).  The floor (DSFs, placeholders,
patches, own elevation files) is in no cache store and is never read
here.

No tile or airport is named here.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field

import O4_File_Names as FNAMES

from . import package_first as FIRST
from . import storage as STORAGE

__all__ = ["RECENT_DAYS", "SHARED_TIERS", "SHARED_BULK", "TILE_STEPS",
           "BULK_STEPS", "INPUT_STEPS", "note_session",
           "session_tiles", "clear", "offload"]

#: A tile used this recently is never cleared: a week covers the tiles
#: being built, flown and fixed now (the owner's 2026-11-14 evidence:
#: tiles built hours earlier were packaged, a running build's inputs
#: deleted), while a tile untouched for longer is the "older thing" the
#: owner asked to go first.
RECENT_DAYS = 7
#: Phase 1, data tied to no one tile: cheapest to rebuild first.
SHARED_TIERS: tuple = (("tmp", "logs", "previews"), ("imagery", "dds"),
                       ("dsf_dumps", "masks", "airport_mod"),
                       ("elevation", "osm_extracts", "osm"),
                       (STORAGE.REBUILD,))
#: How many :data:`SHARED_TIERS` go before any tile's own data (#2207).
SHARED_BULK = 3
#: One tile's data, as :func:`offload` moves it: cheapest first.
TILE_STEPS: tuple = (("imagery",), ("masks",), ("elevation", "osm"),
                     (STORAGE.ONDEMAND,), (STORAGE.REBUILD,))
#: :func:`clear`'s tile bulk: re-downloadable imagery, of every tile
#: before any tile's rebuild inputs (#2207).
BULK_STEPS: tuple = (("imagery",), ("masks",), (STORAGE.ONDEMAND,))
#: :func:`clear`'s last steps, each over every tile: rebuild data, then
#: the small map and elevation inputs (#2207).
INPUT_STEPS: tuple = ((STORAGE.REBUILD,), ("elevation", "osm"))
_DAY = 86400.0
_SESSION: set = set()
_LOCK = threading.Lock()


def note_session(tiles) -> None:
    """Record ``tiles`` (``(lat, lon)`` pairs) as built or queued in this
    engine session: never cleared while it lives."""
    with _LOCK:
        _SESSION.update((int(t[0]), int(t[1])) for t in tiles)


def session_tiles() -> set:
    """The ``(lat, lon)`` tiles built or queued in this session."""
    with _LOCK:
        return set(_SESSION)


@dataclass
class _Tile:
    pair: tuple
    last_used: float = 0.0
    favorite: bool = False
    #: a DSF of it is built (``package_first.built_tiles``)
    built: bool = False
    rows: dict = field(default_factory=dict)

    def saw(self, when: float) -> None:
        self.last_used = max(self.last_used, float(when or 0.0))


def _tile_of(store, path: str):
    """The ``(lat, lon)`` a cache file belongs to, or ``None`` (shared)."""
    if store.kind in FIRST.STORE_KINDS:
        tiles = FIRST._tiles_of(store.kind, path)
        return tiles[0] if tiles else None
    if store.kind in ("imagery", "masks"):          # <10 deg>/<tile>/...
        parts = FIRST._parts(path, store.path())
        return FNAMES.parse_tile_key(parts[1]) if len(parts) >= 3 else None
    return None


def _index_tiles(tiles: dict) -> None:
    """Each tile's sharp imagery times and favorite flag from the
    on-demand index."""
    conn = STORAGE._ondemand_index()
    if conn is None:
        return
    try:
        rows = conn.execute(
            "SELECT tile, MAX(COALESCE(last_near_at, 0)), "
            "MAX(COALESCE(fetched_at, 0)), MAX(pinned), "
            "SUM(state = 'upgraded') FROM textures GROUP BY tile").fetchall()
    except Exception:                       # an old index: none read
        rows = []
    finally:
        conn.close()
    for key, near, fetched, pinned, upgraded in rows:
        pair = FNAMES.parse_tile_key(key)
        if pair is None:
            continue
        if pair not in tiles and not upgraded:
            continue
        tile = tiles.setdefault(pair, _Tile(pair))
        tile.saw(max(near or 0, fetched or 0))
        tile.favorite = tile.favorite or bool(pinned)
        if upgraded:
            tile.rows[STORAGE.ONDEMAND] = True


def _dsf_times(tiles: dict) -> None:
    for pair, folder in FIRST.built_tiles().items():
        tile = tiles.setdefault(pair, _Tile(pair))
        tile.built = True
        for root, _dirs, names in os.walk(os.path.join(folder, "Earth nav data")):
            for name in names:
                try:
                    tile.saw(STORAGE._last_used(os.lstat(os.path.join(root, name))))
                except OSError:
                    continue


def _survey(now: float) -> tuple:
    """``(shared, tiles)``: ``{kind: [(store, path, stat)]}`` of the
    deletable shared files, and ``{(lat, lon): _Tile}``."""
    from .storage_packages import _favorites
    shared: dict = {}
    tiles: dict = {}
    for store in STORAGE.STORES:
        if store.policy != STORAGE.CACHE or store.kind == STORAGE.ONDEMAND:
            continue
        for path, st, deletable in STORAGE._files(store, now):
            pair = _tile_of(store, path)
            if pair is not None:
                tile = tiles.setdefault(pair, _Tile(pair))
                tile.saw(STORAGE._last_used(st))
                bucket = tile.rows.setdefault(store.kind, [])
            else:
                bucket = shared.setdefault(store.kind, [])
            if deletable:
                bucket.append((store, path, st))
    _dsf_times(tiles)
    _index_tiles(tiles)
    favorites = {FNAMES.parse_tile_key(k) for k in _favorites()}
    for pair, tile in tiles.items():
        tile.favorite = tile.favorite or pair in favorites
    return shared, tiles


def _protected(tiles: dict, now: float) -> set:
    """The tiles never cleared: this session's and the recently used."""
    recent = now - RECENT_DAYS * _DAY
    return session_tiles() | {p for p, t in tiles.items() if t.last_used >= recent}


def _held() -> set:
    """The tiles a live build holds, on the whole machine: every input
    they read stays (``storage_hold``, never mid-build)."""
    from .storage_hold import held_tiles
    return set(held_tiles())


def _protected_inputs(pairs) -> set:
    """Every input the builds of ``pairs`` read, normalised."""
    from tile_bundle import inputs as INPUTS
    keep = set()
    for lat, lon in pairs:
        try:
            keep |= {os.path.normcase(os.path.abspath(local))
                     for _name, local in INPUTS.files(lat, lon)}
        except OSError:
            continue
    return keep


def _ranked(tiles: dict, protected: set) -> list:
    """The clearable tiles, first to clear first."""
    return sorted((t for p, t in tiles.items() if p not in protected),
                  key=lambda t: (t.favorite, t.last_used, t.pair))


def _inputs_ranked(ranked: list) -> list:
    """``ranked`` with the tiles never built first: a built tile's map
    and elevation inputs are what a pass keeps longest (#2207)."""
    return sorted(ranked, key=lambda t: t.built)       # stable


def _rows(rows, keep: set) -> list:
    return [r for r in rows
            if os.path.normcase(os.path.abspath(r[1])) not in keep
            and os.path.lexists(r[1])]


def _downgrade(tile: _Tile, sweep) -> int:
    """The tile's sharp imagery made low-res (favorites too: a favorite
    tile is cleared only after every other)."""
    from . import imagery_downgrade as DOWNGRADE
    conn = STORAGE._ondemand_index()
    if conn is None or sweep.dry_run:
        return 0
    try:
        name = FNAMES.short_latlon(*tile.pair)
        with sweep.changing(tiles=[name]):
            result = DOWNGRADE.downgrade_all(
                conn, tile=name, favorites=True,
                abort=sweep.abort, reason="disk budget, tile priority")
    finally:
        conn.close()
    sweep.downgraded(STORAGE._BY_KIND[STORAGE.ONDEMAND], result)
    return int(result.get("freed_bytes") or 0)


def _clear_tile(tile: _Tile, need: int, sweep, now: float, keep: set,
                candidate, steps: tuple = TILE_STEPS) -> int:
    """One tile's ``steps`` until ``need`` bytes are freed."""
    from . import storage_packages as PACKAGES
    freed = 0
    for step in steps:
        if freed >= need or sweep.stopped:
            break
        if step == (STORAGE.ONDEMAND,):
            # #2103: an offload-only pass makes nothing low-res.
            if tile.rows.get(STORAGE.ONDEMAND) and not sweep.tier_only:
                freed += _downgrade(tile, sweep)
            continue
        # #2103: no package where nothing may go (offload only, or the
        # dev corpus spared: the package would free nothing).
        if (step == ("elevation", "osm") and candidate is not None
                and not sweep.tier_only and not sweep.spare):
            done = PACKAGES._package_tile(candidate, sweep, now, keep=keep)
            freed += int((done or {}).get("freed_bytes") or 0)
        rows = [r for kind in step for r in tile.rows.get(kind, ())]
        freed += STORAGE._evict_rows(_rows(rows, keep), need - freed, sweep)
    return freed


def clear(over_by: int, sweep, now: float, skip_tiles=()) -> int:
    """Free ``over_by`` bytes, bulk first and a built tile's rebuild
    inputs last (module doc); the bytes freed.  ``skip_tiles`` (a run
    about to build them, ``storage_room``) are protected too."""
    shared, tiles = _survey(now)
    protected = _protected(tiles, now) | _pairs(skip_tiles)
    keep = _protected_inputs(protected | _held())
    ranked = _ranked(tiles, protected)
    walk = _Walk(over_by, sweep, now, keep)
    walk.shared(shared, SHARED_TIERS[:SHARED_BULK])
    if not walk.done():
        walk.freed += _drapes(walk.left(), sweep, now)
    walk.tiles(ranked, BULK_STEPS)
    walk.shared(shared, SHARED_TIERS[SHARED_BULK:])
    for step in INPUT_STEPS:
        walk.tiles(_inputs_ranked(ranked), (step,))
    _prune(sweep)
    if walk.left() > 0 and not sweep.stopped and not sweep.dry_run:
        STORAGE.write_log(
            "disk budget still over by %d bytes: the rest belongs to the %d "
            "tile(s) used in the last %d days or this session"
            % (walk.left(), len(protected), RECENT_DAYS))
    return walk.freed


class _Walk:
    """:func:`clear`'s running total over its phases."""

    def __init__(self, over_by: int, sweep, now: float, keep: set) -> None:
        self.over_by, self.sweep, self.now, self.keep = over_by, sweep, now, keep
        self.freed = 0
        self._candidates = None

    def left(self) -> int:
        return self.over_by - self.freed

    def done(self) -> bool:
        return self.freed >= self.over_by or self.sweep.stopped

    def shared(self, shared: dict, tiers) -> None:
        """The shared ``tiers``; a file written or read in the last week
        stays, as a recent tile does (#2093: a running build's map
        extracts were cleared)."""
        recent = self.now - RECENT_DAYS * _DAY
        for tier in tiers:
            if self.done():
                return
            rows = [r for kind in tier for r in shared.get(kind, ())
                    if STORAGE._last_used(r[2]) < recent]
            self.freed += STORAGE._evict_rows(_rows(rows, self.keep),
                                              self.left(), self.sweep)

    def tiles(self, ranked: list, steps: tuple) -> None:
        """``steps`` of each tile of ``ranked``, in order."""
        from . import storage_packages as PACKAGES
        for tile in ranked:
            if self.done():
                return
            if self.sweep.abort():
                self.sweep.stopped = True
                return
            if self._candidates is None:
                self._candidates = {(c["lat"], c["lon"]): c
                                    for c in PACKAGES._candidates()}
            self.freed += _clear_tile(tile, self.left(), self.sweep, self.now,
                                      self.keep, self._candidates.get(tile.pair),
                                      steps)


def _pairs(tiles) -> set:
    return {(int(t[0]), int(t[1])) for t in tiles}


def offload(over_by: int, sweep, now: float, keep_tiles=(),
            skip_tiles=()) -> int:
    """MOVE up to ``over_by`` bytes to a storage tier (#2103, RULINGS
    2026-11-16c: data X-Plane does not read lives on the tier); the bytes
    moved.  ``sweep`` must be ``tier_only``: nothing is deleted, made
    low-res or packaged, so a protected tile's data may move too (moving
    keeps it; the tile's next build lays it back,
    ``storage_tier_data.recall_tile``).  Order: shared data, then the
    tiles as :func:`clear` ranks them, then the protected tiles (used in
    the last week, then this session's), favorites and the most recently
    used last.  The inputs of ``keep_tiles`` (the builds running or
    queued) stay, and so does any file written in the last hour or under
    a held lock (``storage._files``).  A tile of ``skip_tiles`` (a run
    about to build them, ``storage_room``) is never moved, nor its
    inputs."""
    if not sweep.tier_only:
        raise ValueError("offload moves only: a tier_only sweep")
    shared, tiles = _survey(now)
    session = session_tiles()
    skip = _pairs(skip_tiles)
    keep = _protected_inputs(set(keep_tiles) | skip | _held())
    protected = _protected(tiles, now)
    tiles = {p: t for p, t in tiles.items() if p not in skip}
    freed = 0
    for tier in SHARED_TIERS:
        if freed >= over_by or sweep.stopped:
            break
        rows = [r for kind in tier for r in shared.get(kind, ())]
        freed += STORAGE._evict_rows(_rows(rows, keep), over_by - freed, sweep)
    freed += _drapes(over_by - freed, sweep, now)
    order = _ranked(tiles, protected) + sorted(
        (t for p, t in tiles.items() if p in protected),
        key=lambda t: (t.pair in session, t.favorite, t.last_used, t.pair))
    for tile in order:
        if freed >= over_by or sweep.stopped:
            break
        if sweep.abort():
            sweep.stopped = True
            break
        freed += _clear_tile(tile, over_by - freed, sweep, now, keep, None)
    _prune(sweep)
    return freed


def _drapes(need: int, sweep, now: float) -> int:
    """The World pack's drapes, least recently flown first, after the
    shared data and before any tile's own (#2142 Q3,
    ``world_drape_evict``: offloaded to a tier first, else reverted to
    placeholders; an offload-only sweep only moves)."""
    if need <= 0 or sweep.stopped:
        return 0
    from . import world_drape_evict as DRAPES
    try:
        return DRAPES.budget_step(need, sweep, now)
    except Exception as error:              # logged; the tiles' turn
        STORAGE.write_log("World drapes not given back: %r" % (error,))
        return 0


def _prune(sweep) -> None:
    """The cache folders a pass emptied, removed."""
    if not sweep.dry_run:
        for store in STORAGE.STORES:
            if store.policy == STORAGE.CACHE and store.kind != STORAGE.ONDEMAND:
                STORAGE._prune_empty_dirs(store.path())
