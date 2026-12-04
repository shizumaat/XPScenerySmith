"""THE FLAT LEVELS OF A GROUP'S UNDERSIDE (owner RULINGS 2026-12-03e,
2026-12-04a (2)/(3), 2026-12-04f; spec ``one-seat-mechanism-20261204`` §6 B2).

Owner 2026-12-04T15:29Z: "if we have the outline of the pad, we're simply
slicing it into several pads based on the underside we already read, and each
one is set at the flat elevation read from the underside map".  This module is
the READING; ``planar/underside_slices`` cuts the pad and ``constraints/
group_seat`` pins each slice at ``z0 + y``.

THE CONTACTS (:func:`group_contacts`): every underside map
(``Airport.undersides``, ``airport/unit_underside``) belongs to the footprint
view group most of its cluster's parts are in; its ground-contact cells (the
plan ``P`` with a ``tread``, else a ``foot``) are the group's, each with its
contact height ``h`` (authored ``y``, the group's one frame: a group is rigid,
12-04b (1)) and whether it is FLOORED (a ``tread``: a near-horizontal surface
the ground meets; a wall's foot has none).

THE LEVELS (:func:`read_levels`), over one pad's cells of one group: the
fullest 0.5 m bin of the floored cells' heights, its level ``y`` the median of
those within :data:`BAND_M` of it (``underside_map._floor_plane``); every
floored cell within :data:`BAND_M` of ``y`` is that level's, and the next
level is read off the rest -- while a level holds :data:`LEVEL_MIN_M2` of
floor.  Levels so read stand more than ``[placement] floor_split_m`` (0.5 m)
apart: a footed-floor step past it is a new pad (12-03e).  Walls alone never
make a level (12-04a (3)): a group whose cells hold no floored level is one
level -- a U-shaped basement gets ONE pad under its outline (12-04a (2)).

The seat reads each slice's level through ``model/slice_levels`` (the
constraint stages key on no airport module).  Nothing here names a pack, an
object or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t
from collections import Counter

import numpy as np

from ..geom.underside_map import SHEET_STEP_M

__all__ = ["LEVEL_MIN_M2", "BAND_M", "Contacts", "group_contacts", "read_levels",
           "level_labels"]

#: a floored level under this joins its neighbour's pad (12-04a (3), ~50 m2)
LEVEL_MIN_M2 = 50.0
#: a contact height this close to a level stands on it (the map's own sheet
#: step, ``underside_map.SHEET_STEP_M``)
BAND_M = SHEET_STEP_M


@_dc.dataclass(frozen=True, eq=False)
class Contacts:
    """One group's ground-contact cells: centres ``e``/``n`` (frame metres),
    contact height ``h`` (authored ``y``), ``floored`` and cell ``area``
    (m2); and its FOOTPRINT, every cell its objects cover (``top``):
    ``fe``/``fn``/``farea``."""

    e: np.ndarray
    n: np.ndarray
    h: np.ndarray
    floored: np.ndarray
    area: np.ndarray
    fe: np.ndarray
    fn: np.ndarray
    farea: np.ndarray


@_dc.dataclass(frozen=True)
class _Level:
    """One flat level: its authored ``y``, floored cells and their area."""

    y: float
    cells: int
    area_m2: float


def _map_cells(m: _t.Any) -> "tuple[np.ndarray, ...] | None":
    g = m.layers
    tread = np.isfinite(g.tread)
    h = np.where(tread, g.tread, g.foot)
    ii, jj = np.nonzero(np.asarray(m.plan, dtype=bool) & np.isfinite(h))
    if not len(ii):
        return None
    e, n = g.centres(ii, jj)
    fi, fj = np.nonzero(np.isfinite(g.top))
    fe, fn = g.centres(fi, fj)
    a = float(g.step) ** 2
    return (np.asarray(e, float), np.asarray(n, float), np.asarray(h[ii, jj], float),
            tread[ii, jj], np.full(len(ii), a), np.asarray(fe, float), np.asarray(fn, float),
            np.full(len(fi), a))


def group_contacts(airport: _t.Any) -> dict[int, Contacts]:
    """``gid -> its contact cells`` over every underside map (module doc)."""
    from .footprint_view import FREE
    view = getattr(getattr(airport, "partition", None), "footprint", None)
    maps = getattr(airport, "undersides", None) or {}
    if view is None or not maps:
        return {}
    gid_of = view.group_of()
    pids_of = {str(c.id): tuple(getattr(c, "pids", ()) or ())
               for c in getattr(airport, "clusters", None) or ()}
    got: dict[int, list] = {}
    for _key, m in sorted(maps.items(), key=lambda kv: str(kv[0])):
        votes = Counter(gid_of[p] for u in str(m.unit).split("+") for p in pids_of.get(u, ())
                        if gid_of.get(p, FREE) != FREE)
        cells = _map_cells(m) if votes else None
        if cells is not None:
            got.setdefault(min(votes.items(), key=lambda kv: (-kv[1], kv[0]))[0], []).append(cells)
    return {g: Contacts(*(np.concatenate(a) for a in zip(*cs, strict=True)))
            for g, cs in got.items()}


def read_levels(h: np.ndarray, floored: np.ndarray, area: np.ndarray,
                min_m2: float = LEVEL_MIN_M2) -> list[_Level]:
    """The flat levels of contact heights ``h`` (module doc, THE LEVELS),
    fullest first; none when no floored level holds ``min_m2``."""
    h, a = np.asarray(h, float), np.asarray(area, float)
    rest = np.asarray(floored, dtype=bool).copy()
    out: list[_Level] = []
    while rest.any():
        bins = np.round(h[rest] * 2.0) / 2.0
        vals, inv = np.unique(bins, return_inverse=True)
        mode = float(vals[int(np.argmax(np.bincount(inv, weights=a[rest])))])
        y = float(np.median(h[rest & (np.abs(h - mode) <= BAND_M)]))
        take = rest & (np.abs(h - y) <= BAND_M)
        if float(a[take].sum()) < min_m2:
            break
        out.append(_Level(round(y, 3), int(take.sum()), round(float(a[take].sum()), 1)))
        rest &= ~take
    return out


def level_labels(h: np.ndarray, levels: _t.Sequence[_Level]) -> np.ndarray:
    """Per contact height the index of the level it stands on (within
    :data:`BAND_M`, the nearest), else ``-1``: floored or not, a cell at a
    level's height is that level's witness in plan."""
    if not levels:
        return np.full(len(h), -1, dtype=int)
    d = np.abs(np.asarray(h, float)[:, None] - np.array([lv.y for lv in levels])[None, :])
    k = np.argmin(d, axis=1)
    return np.where(d[np.arange(len(h)), k] <= BAND_M, k, -1)
