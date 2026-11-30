"""THE BUILD'S DEM, READ BY A WORK-POOL WORKER (issue #362; owner RULINGS
2026-10-04x (4)).

A pack reader samples the terrain (``airport.dem.z``) and nothing else of
the DEM.  The production DEM is one composed raster per 1° tile — ~1 GB at
OTHH — so it is never pickled to a worker: :func:`share` puts the tiles the
build has ALREADY composed in shared memory (``pool.SharedArrays``, one
copy) and returns a small token; :func:`revive` builds, in the worker, a
:class:`WarmDem` over the same pages.

The worker's sampler IS the build's: :class:`WarmDem` is a
``ProductionDem`` whose only difference is that it never composes.  A tile
the build had not composed when the token was cut is a tile whose
composition (its provenance note, its log line) belongs to the build's own
process, so a sample there raises :class:`ColdTile` and the caller runs
that reader on one core instead — never a second composition, never a
different answer.

A DEM that is not a ``ProductionDem`` (a twin's analytic surface) crosses
as itself.
"""
from __future__ import annotations

import os
import pickle
import typing as _t

import numpy as np
from pyproj import Transformer

from .dem_production import ProductionDem, _BakedTile
from .old_dem_fill import FillDem
from .pool import SharedArrays, attach

__all__ = ["ColdTile", "WarmDem", "share", "revive", "composed_keys",
           "hand_over", "take_over"]


class ColdTile(LookupError):
    """A worker sampled a tile the build had not composed (module doc)."""


class WarmDem(ProductionDem):
    """``ProductionDem.z`` / ``z_many`` over tiles composed elsewhere."""

    def __init__(self, frame, icao: str, tiles: dict) -> None:   # no corpus, no compose
        self.frame, self.icao = frame, icao
        self.provenance = {"frame": "production (shared with a pool worker)"}
        self._tiles = tiles
        self._inv = Transformer.from_crs(frame.crs, "EPSG:4326", always_xy=True)

    def tile(self, lat: int, lon: int):
        try:
            return self._tiles[(lat, lon)]
        except KeyError:
            raise ColdTile(f"DEM tile {lat:+03d}{lon:+04d} was not composed "
                           f"when the readers were handed out") from None


def _name(key: tuple[int, int]) -> str:
    return f"{key[0]},{key[1]}"


def share(dem) -> tuple[SharedArrays | None, tuple]:
    """``(the shared block to close when the workers are done, token)``.
    Raises ``OSError`` when the machine will not give the memory."""
    if isinstance(dem, FillDem):        # the old-DEM fill rides on the shared pages
        shared, inner = share(dem.inner)
        return shared, ("fill", inner, dem.model)
    if not isinstance(dem, ProductionDem):
        return None, ("as_is", dem)
    tiles = dict(dem._tiles)
    shared = SharedArrays({_name(k): t.alt for k, t in tiles.items() if t is not None})
    rows = {k: None if t is None else (t.x0, t.x1, t.y0, t.y1) for k, t in tiles.items()}
    return shared, ("production", dem.frame, dem.icao, rows, shared.spec)


def revive(token: tuple) -> _t.Any:
    """The worker's sampler for a :func:`share` token."""
    if token[0] == "as_is":
        return token[1]
    if token[0] == "fill":
        return FillDem(revive(token[1]), token[2])
    _kind, frame, icao, rows, spec = token
    arrays = attach(spec) if spec else {}
    tiles = {k: None if r is None else _BakedTile(k[0], k[1], arrays[_name(k)], *r)
             for k, r in rows.items()}
    return WarmDem(frame, icao, tiles)


def _production(dem) -> "ProductionDem | None":
    """The ``ProductionDem`` under ``dem`` (a recorder, the old-DEM fill)."""
    dem = getattr(dem, "_o4r_dem", dem)
    dem = dem.inner if isinstance(dem, FillDem) else dem
    return dem if isinstance(dem, ProductionDem) else None


def composed_keys(dem) -> frozenset[tuple[int, int]]:
    """The tiles ``dem`` has answered for so far (composed or absent)."""
    real = _production(dem)
    return frozenset(real._tiles) if real is not None else frozenset()


def hand_over(dem, folder: str, prefix: str, known: "_t.Collection[tuple[int, int]]"
              ) -> list:
    """Write the tiles ``dem`` composed beyond ``known`` into ``folder`` as
    mappable arrays; the rows :func:`take_over` reads (#2321: a neighbour
    tile was composed twice, in the build and in its run-ahead worker)."""
    real = _production(dem)
    rows = []
    for key, t in sorted((real._tiles if real is not None else {}).items()):
        if key in known or t is None:
            continue
        path = os.path.join(folder, f"{prefix}{_name(key)}.npy")
        np.save(path, t.alt)
        rest = {k: v for k, v in t.__dict__.items() if k != "alt"}
        rows.append((key, path, pickle.dumps(rest), dict(real.provenance)))
    return rows


def take_over(dem, rows: _t.Iterable[tuple]) -> None:
    """Give ``dem`` the tiles :func:`hand_over` wrote (mapped, one copy)."""
    real = _production(dem)
    tiles = {}
    for key, path, rest, notes in rows:
        t = _BakedTile.__new__(_BakedTile)
        t.__dict__.update(pickle.loads(rest))
        # a plain view: a ``memmap`` scalar read costs twice an array's
        t.alt = np.asarray(np.load(path, mmap_mode="r"))
        tiles[key] = (t, notes)
    if real is not None and tiles:
        real.adopt_composed(tiles)
