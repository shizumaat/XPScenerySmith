"""Older airport tiles shrunk to their PACKAGE when the disk budget is
full (owner 2026-11-11T15:32Z, RULINGS 2026-11-11l item 5):

    "we could use our package files to bundle/compress older airports
    when the disk budget is full and drop their imagery so they can be
    quickly rebuilt on demand"

When the disk budget reaches a tile in its priority order (RULINGS
2026-11-10d, refined by #2087: ``storage_priority``, oldest tile first,
favorites last) and that tile is a BUILT tile that grades an airport
(:func:`_candidates`), it is shrunk to its ``.xptb`` package
(``tile_bundle.package.save_package``: its downloaded inputs, no
imagery) in the local package store (:func:`store_dir`) by
:func:`_package_tile` instead of simply losing its rebuild data: the
package is written, then the tile's rebuild data, its own downloaded
inputs (now in the package) and its sharp imagery go.  The tile's DSF
and its patches stay (the floor, 10d (2)).  A tile that cannot be
packaged (its inputs are gone) loses its rebuild data as before.

:func:`packaged` is the record of which tiles are packaged
(``<store>/packaged.json``); :func:`restore` installs a tile's package
before a build of it (the World job and the flight manager build through
``world_job_run._SessionBuilder``), so the rebuild downloads nothing but
imagery (``tile_bundle.install``'s ``downloads_left``).

No tile or airport is named here.
"""
from __future__ import annotations

import contextlib
import json
import os
import time
import typing as _t

import O4_File_Names as FNAMES

__all__ = ["KIND", "STORE_DIR", "store_dir", "packaged", "remember",
           "restore"]

#: The store row of the packages (``storage.STORES``).
KIND = "tile_packages"
#: The package store's folder in the data folder (before RULINGS 12h).
STORE_DIR = "Tile_packages"
_RECORD = "packaged.json"


def store_dir() -> str:
    """The local package store (read at call time: the data root moves):
    the World home's packages folder once the World folder is the tiles'
    home (RULINGS 2026-11-12h, ``world_home``), else the data folder's."""
    world = FNAMES.world_home()
    if world:
        return os.path.join(world, FNAMES.WORLD_PACKAGES_DIR)
    return FNAMES.data_path(STORE_DIR)


def _record_path() -> str:
    return os.path.join(store_dir(), _RECORD)


def packaged() -> dict:
    """``{tile key: {"path", "package_bytes", "freed_bytes", "airports",
    "utc", "restored"}}`` of the tiles shrunk to their package."""
    try:
        with open(_record_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_record(data: dict) -> None:
    os.makedirs(store_dir(), exist_ok=True)
    temp = _record_path() + ".part"
    with open(temp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=1, sort_keys=True)
    os.replace(temp, _record_path())


def remember(key: str, **fields) -> None:
    """Record (or update) tile ``key``'s row of :func:`packaged`."""
    record = packaged()
    record[key] = dict(record.get(key) or {}, **fields)
    _write_record(record)


def _favorites() -> set:
    """The favorite (pinned) tiles' keys of the on-demand index."""
    from . import storage as STORAGE
    conn = STORAGE._ondemand_index()
    if conn is None:
        return set()
    try:
        return {row[0] for row in conn.execute(
            "SELECT DISTINCT tile FROM textures WHERE pinned = 1")}
    except Exception:                       # an old index: no favorites
        return set()
    finally:
        conn.close()


def _last_used(folder: str) -> float:
    newest = 0.0
    for root, _dirs, names in os.walk(folder):
        for name in names:
            with contextlib.suppress(OSError):
                st = os.lstat(os.path.join(root, name))
                newest = max(newest, st.st_mtime, st.st_atime)
    return newest


def _candidates() -> list:
    """``[{"lat", "lon", "build_dir", "cache", "airports", "favorite",
    "last_used"}]``: the tiles of the data folder this app built that
    grade an airport and still hold rebuild data, not packaged yet;
    non-favorites oldest first, then the favorites oldest first."""
    import O4_Tile_Info as TINFO

    from .library import _graded_airports
    done, favorites = packaged(), _favorites()
    out = []
    for (lat, lon), info in TINFO.scan_tiles(FNAMES.Tile_dir).items():
        key = FNAMES.short_latlon(lat, lon)
        cache = FNAMES.rebuild_dir(info.build_dir, lat, lon)
        airports = _graded_airports(lat, lon)
        if (key in done and not done[key].get("restored")) or not airports \
                or not cache or not TINFO.built_here(info.build_dir, lat, lon):
            continue
        out.append({"lat": lat, "lon": lon, "build_dir": info.build_dir,
                    "cache": cache, "airports": airports,
                    "favorite": key in favorites,
                    "last_used": _last_used(cache)})
    out.sort(key=lambda c: (c["favorite"], c["last_used"], c["lat"], c["lon"]))
    return out


def _store_of(path: str):
    """The ``storage`` store a cache file lies in (``None`` outside)."""
    from . import storage as STORAGE
    path = os.path.normcase(os.path.abspath(path))
    best = None
    for store in STORAGE.STORES:
        root = store.path()
        if not root:
            continue
        root = os.path.join(os.path.normcase(os.path.abspath(root)), "")
        if path.startswith(root) and (best is None
                                      or len(root) > len(best[0])):
            best = (root, store)
    return best[1] if best else None


def _drop(paths, sweep, now: float, keep: "set | None" = None) -> int:
    """Delete ``paths`` through ``sweep``, each booked on its store and
    under its store's rules (``storage._deletable``: no config, lock or
    patch, nothing written in the last hour), except those of ``keep``
    (normalised: another tile's build reads them)."""
    from . import storage as STORAGE
    freed = 0
    keep = keep or set()
    for path in paths:
        if os.path.normcase(os.path.abspath(path)) in keep:
            continue
        store = _store_of(path)
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if (store is not None and os.path.isfile(path)
                and STORAGE._deletable(store, os.path.basename(path), st, now)):
            freed += sweep.delete(store, path, st)
    return freed


def _rebuild_files(cache: str) -> list:
    return [os.path.join(root, name) for root, _d, names in os.walk(cache)
            for name in names]


def _drop_sharp(lat: int, lon: int, sweep, now: float) -> int:
    """The tile's sharp imagery made low-res (``imagery_downgrade``)."""
    from . import imagery_downgrade as DOWNGRADE
    from . import storage as STORAGE
    conn = STORAGE._ondemand_index()
    if conn is None or sweep.dry_run:
        return 0
    try:
        tile = FNAMES.short_latlon(lat, lon)
        with sweep.changing(tiles=[tile]):
            result = DOWNGRADE.downgrade_all(
                conn, tile=tile, abort=sweep.abort,
                reason="tile packaged (disk budget)")
    finally:
        conn.close()
    sweep.downgraded(STORAGE._BY_KIND[STORAGE.ONDEMAND], result)
    return int(result.get("freed_bytes") or 0)


def _package_tile(candidate: dict, sweep, now: float,
                  keep: "set | None" = None) -> "dict | None":
    """Shrink one :func:`_candidates` tile to its package (module doc);
    ``{"freed_bytes", "package_bytes", "path"}``, or ``None`` when it
    cannot be packaged (nothing is dropped then); ``keep``: inputs a
    protected tile's build reads (``storage_priority``) stay.  The package is written
    through the sweep's package-first pass (``o4_engine.package_first``),
    so the drops below do not package the tile again."""
    from tile_bundle import inputs as INPUTS

    from . import storage as STORAGE
    lat, lon = candidate["lat"], candidate["lon"]
    key = FNAMES.short_latlon(lat, lon)
    done = sweep.first.tile(lat, lon, built=True)
    if done is None or done["action"] == "refused":
        return None
    path, size = done["path"], int(done["bytes"])
    if done["action"] == "packaged":
        sweep.freed[KIND] = sweep.freed.get(KIND, 0) - size
    elif done["action"] == "kept":
        size = int((packaged().get(key) or {}).get("package_bytes") or 0)
    freed = _drop(_rebuild_files(candidate["cache"]), sweep, now)
    freed += _drop(INPUTS.own_files(lat, lon), sweep, now, keep)
    freed += _drop_sharp(lat, lon, sweep, now)
    if not sweep.dry_run:
        remember(key, path=path, package_bytes=size, freed_bytes=freed,
                 airports=candidate["airports"], restored=False,
                 utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        STORAGE.write_log("packaged %s: %d bytes freed, package %d bytes"
                          % (key, freed, size))
    return {"freed_bytes": freed - (size if done["action"] == "packaged" else 0),
            "package_bytes": size, "path": path}


def restore(lat: int, lon: int,
            install: "_t.Callable[[str], dict] | None" = None) -> "dict | None":
    """Install a packaged tile's package before a build of it (its inputs
    laid back; only imagery left to download); its record is marked
    restored.  ``None`` when the tile is not packaged (or its package is
    gone)."""
    key = FNAMES.short_latlon(int(lat), int(lon))
    record = packaged()
    row = record.get(key)
    if not row or row.get("restored") or not os.path.isfile(row.get("path", "")):
        return None
    if install is None:
        from tile_bundle.install import install
    details = install(row["path"])
    row["restored"] = True
    _write_record(record)
    return details
