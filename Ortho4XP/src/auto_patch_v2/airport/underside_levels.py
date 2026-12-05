"""THE FLAT LEVELS OF A GROUP'S UNDERSIDE (owner RULINGS 2026-12-03e,
2026-12-04a (2)/(3), 12-04f, 12-04i, 12-04k; spec ``one-seat-b2b-20261204``
C1/C2).

Owner 2026-12-04T15:29Z: "if we have the outline of the pad, we're simply
slicing it into several pads based on the underside we already read, and each
one is set at the flat elevation read from the underside map".  This module is
the READING; ``planar/low_slices`` cuts the pad and ``constraints/group_pads``
pins each slice at its block's level + ``y``.

THE MAPS' GROUPS (:func:`map_groups`): every underside map
(``Airport.undersides``, ``airport/unit_underside``) belongs to the seat's
group (``airport/group_routing.seat_groups``) most of its cluster's parts are
in.  A map whose parts are mostly ADAPTED (``group_routing._adapted_pids``,
12-04k (1): they adapt per part) is no group's, and a group that takes no
seat (``skip``) owns no map.

THE CONTACTS (:func:`group_contacts`): a group's ground-contact cells (the
plan ``P`` with a ``tread``, else a ``foot``; one per plan cell, the lowest
where two of its maps stack, :func:`_lowest`), each with its contact height
``h`` (authored ``y``, the group's one frame: a group is rigid, 12-04b (1)),
whether it is FLOORED (a ``tread``: a near-horizontal surface the ground
meets; a wall's foot has none) and its cell side.

THE LEVELS (:func:`flat_levels`, C2), over the floored cells of one pad, on
the map grid with no dilation: the fullest 0.5 m bin seeds a height ``y0``
(the median within :data:`LEVEL_DZ` of it); the cells within
:data:`LEVEL_DZ` of ``y0`` split into 4-connected PIECES.  A piece is a
level when it holds ``min_m2`` (~50 m2, 12-04a (3)), its fitted plane
slopes at most ``pad_slope_max`` and its p5..p95 spread is at most
:data:`LEVEL_DZ`; its ``y`` is the median.  Levels closer than
``floor_split_m`` (0.5 m, 12-03e) merge into the larger.  A small or sloped
piece joins the adjacent LOWER level it touches, else the ground pad.  More
than :data:`MANY_LEVELS` levels on one pad read again at
:data:`MANY_MIN_M2` (logged ``underside_levels: many``).  Walls alone never
make a level (12-04a (3)).

THE GROUND LINE (:func:`ground_line`, C1, 12-04i): an at-grade floor
raised ``0 < y < one storey`` keeps the object's ``y = 0`` on the ground, so
its pad level is ``0``; ``y <= 0`` keeps ``y``.

Nothing here names a pack, an object or an airport."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t
from collections import Counter

import numpy as np

__all__ = ["SOURCE", "LEVEL_DZ", "LEVEL_MIN_M2", "MANY_LEVELS", "MANY_MIN_M2",
           "flat_levels", "ground_line", "group_contacts", "map_groups"]

#: the ``source`` of a low level the slicer registers (``planar/low_slices``)
SOURCE = "underside"
#: a contact height this close to a level's seed stands on it (m), and the
#: most a level's p5..p95 spread may be
LEVEL_DZ = 0.25
#: a floored level under this joins its neighbour's pad (12-04a (3), ~50 m2)
LEVEL_MIN_M2 = 50.0
#: more levels than this on one pad read again at :data:`MANY_MIN_M2`
MANY_LEVELS = 4
#: the backstop's least level area (``[building_pad] min_area_m2``'s 250 m2)
MANY_MIN_M2 = 250.0


@_dc.dataclass(frozen=True, eq=False)
class _Contacts:
    """One group's ground-contact cells: centres ``e``/``n`` (frame metres),
    contact height ``h`` (authored ``y``), ``floored`` and cell side
    ``step`` (m)."""

    e: np.ndarray
    n: np.ndarray
    h: np.ndarray
    floored: np.ndarray
    step: np.ndarray

    def take(self, mask: np.ndarray) -> "_Contacts":
        """The cells under ``mask``."""
        return _Contacts(self.e[mask], self.n[mask], self.h[mask], self.floored[mask],
                        self.step[mask])


@_dc.dataclass(frozen=True, eq=False)
class _Level:
    """One flat level: its ``y`` (median), area (m2) and the indices of its
    cells into the cells it was read from (its pieces and the small or
    sloped pieces that joined it)."""

    y: float
    area_m2: float
    cells: np.ndarray


def ground_line(y: float, storey: float) -> float:
    """C1 (12-04i): a raised at-grade floor ``0 < y < storey`` stands over
    the ground line ``0``; any other ``y`` is kept."""
    return 0.0 if 0.0 < float(y) < float(storey) else float(y)


def map_groups(airport: _t.Any, groups: _t.Mapping[int, int], skip: _t.Container[int],
               adapted: _t.Collection[int] = frozenset()) -> dict[tuple, int]:
    """``map key -> gid`` (module doc, THE MAPS' GROUPS)."""
    pids_of = {str(c.id): frozenset(getattr(c, "pids", ()) or ())
               for c in getattr(airport, "clusters", None) or ()}
    out: dict[tuple, int] = {}
    for key, m in (getattr(airport, "undersides", None) or {}).items():
        pids = frozenset().union(*(pids_of.get(u, frozenset())
                                   for u in str(m.unit).split("+")))
        if adapted and 2 * len(pids & frozenset(adapted)) >= len(pids) > 0:
            continue
        votes = Counter(groups[p] for p in pids if p in groups and groups[p] not in skip
                        and p not in adapted)
        if votes:
            out[key] = votes.most_common(1)[0][0]
    return out


def _map_cells(m: _t.Any) -> "tuple[np.ndarray, ...] | None":
    g = m.layers
    tread = np.isfinite(g.tread)
    h = np.where(tread, g.tread, g.foot)
    ii, jj = np.nonzero(np.asarray(m.plan, dtype=bool) & np.isfinite(h))
    if not len(ii):
        return None
    e, n = g.centres(ii, jj)
    return (np.asarray(e, float), np.asarray(n, float), np.asarray(h[ii, jj], float),
            tread[ii, jj], np.full(len(ii), float(g.step)))


def group_contacts(airport: _t.Any, by_map: _t.Mapping[tuple, int]) -> dict[int, _Contacts]:
    """``gid -> its contact cells`` over the maps ``by_map`` assigns
    (:func:`map_groups`)."""
    maps = getattr(airport, "undersides", None) or {}
    got: dict[int, list] = {}
    for key, gid in sorted(by_map.items(), key=lambda kv: str(kv[0])):
        cells = _map_cells(maps[key])
        if cells is not None:
            got.setdefault(gid, []).append(cells)
    return {g: _lowest(_Contacts(*(np.concatenate(a) for a in zip(*cs, strict=True))))
            for g, cs in got.items()}


def _lowest(c: _Contacts) -> _Contacts:
    """ONE GROUND PER PLAN CELL: where two of a group's maps read a contact
    in one cell (a deck its own cluster stands on, stacked over another --
    MEASURED KATL Terminal F: the road loop's upper deck at -8 over its
    lower road at -11 on one plan), the ground meets the LOWEST; the
    group is rigid, so the upper one stands on the lower."""
    s = float(np.max(c.step)) if len(c.step) else 1.0
    key = np.floor(c.e / s).astype(np.int64) * (1 << 32) + np.floor(c.n / s).astype(np.int64)
    order = np.lexsort((c.h, key))
    first = np.ones(len(order), dtype=bool)
    first[1:] = key[order][1:] != key[order][:-1]
    keep = np.zeros(len(key), dtype=bool)
    keep[order[first]] = True
    return c if keep.all() else c.take(keep)


def _pieces(e: np.ndarray, n: np.ndarray, step: float) -> np.ndarray:
    """A 4-connected piece label per cell on the grid of side ``step``."""
    from scipy import ndimage
    j = np.floor(e / step).astype(np.int64)
    i = np.floor(n / step).astype(np.int64)
    j -= j.min()
    i -= i.min()
    grid = np.zeros((int(i.max()) + 1, int(j.max()) + 1), dtype=bool)
    grid[i, j] = True
    lab, _n = ndimage.label(grid)
    return lab[i, j]


def _flat(e: np.ndarray, n: np.ndarray, h: np.ndarray, slope_max: float) -> bool:
    """A piece is FLAT: p5..p95 within :data:`LEVEL_DZ` and its fitted plane
    sloping at most ``slope_max`` (a single row of cells is not: its slope
    across is unread)."""
    p5, p95 = np.percentile(h, [5.0, 95.0])
    if p95 - p5 > LEVEL_DZ + 1e-9:
        return False
    A = np.column_stack([e - e.mean(), n - n.mean(), np.ones(len(h))])
    if len(h) < 3 or np.linalg.matrix_rank(A) < 3:
        return False            # one row of cells: its slope across is unread
    (a, b, _c), *_ = np.linalg.lstsq(A, h, rcond=None)
    return float(np.hypot(a, b)) <= slope_max + 1e-9


def _keys(ix: np.ndarray, e: np.ndarray, n: np.ndarray, step: float) -> set[tuple[int, int]]:
    """The grid keys of the cells ``ix``."""
    return set(zip(np.floor(e[ix] / step).astype(int).tolist(),
                   np.floor(n[ix] / step).astype(int).tolist(), strict=True))


def _touch(ka: set, b: np.ndarray, e: np.ndarray, n: np.ndarray, step: float) -> bool:
    """A cell of ``b`` (indices) is a 4-neighbour of a key in ``ka``."""
    for x, y in _keys(b, e, n, step):
        if {(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)} & ka:
            return True
    return False


def _read(c: _Contacts, slope_max: float, step: float
          ) -> list[tuple[float, float, np.ndarray, bool]]:
    """``(y, area, cells, flat)`` of every piece (module doc, THE LEVELS)."""
    h, a = c.h, c.step ** 2
    rest = np.ones(len(h), dtype=bool)
    out = []
    while rest.any():
        bins = np.round(h[rest] * 2.0) / 2.0
        vals, inv = np.unique(bins, return_inverse=True)
        mode = float(vals[int(np.argmax(np.bincount(inv, weights=a[rest])))])
        near = rest & (np.abs(h - mode) <= LEVEL_DZ)
        y0 = float(np.median(h[near])) if near.any() else mode
        cand = rest & (np.abs(h - y0) <= LEVEL_DZ)
        if not cand.any():
            cand = rest & (np.round(h * 2.0) / 2.0 == mode)
        idx = np.nonzero(cand)[0]
        lab = _pieces(c.e[idx], c.n[idx], step)
        for k in np.unique(lab):
            ix = idx[lab == k]
            out.append((float(np.median(h[ix])), float(a[ix].sum()), ix,
                        _flat(c.e[ix], c.n[ix], h[ix], slope_max)))
        rest &= ~cand
    return out


def _merge(levels: list[tuple[float, float, np.ndarray]], split_m: float
           ) -> list[tuple[float, float, np.ndarray]]:
    """Levels closer than ``split_m`` are one, at the larger's ``y``."""
    out: list[list] = []
    for y, ar, ix in sorted(levels, key=lambda t: (-t[1], t[0])):
        for o in out:
            if abs(o[0] - y) < split_m:
                o[1] += ar
                o[2] = np.concatenate([o[2], ix])
                break
        else:
            out.append([y, ar, ix])
    return [(y, ar, ix) for y, ar, ix in out]


def flat_levels(c: _Contacts, *, slope_max: float, split_m: float,
                min_m2: float = LEVEL_MIN_M2, log: "list | None" = None) -> list[_Level]:
    """The flat levels of the FLOORED cells ``c`` (module doc, THE LEVELS),
    lowest first; every cell index is into ``c``."""
    fl = np.asarray(c.floored, dtype=bool)
    keep = np.nonzero(fl)[0]
    c = c.take(fl)
    if not len(c.h):
        return []
    step = float(np.max(c.step))
    pieces = _read(c, slope_max, step)
    for floor in (min_m2, max(min_m2, MANY_MIN_M2)):
        lv = _merge([(y, ar, ix) for y, ar, ix, ok in pieces if ok and ar >= floor], split_m)
        if len(lv) <= MANY_LEVELS:
            break
        if log is not None:
            log.append(f"underside_levels: many ({len(lv)} levels at {floor:g} m2)")
    taken = {i for _y, _a, ix in lv for i in ix.tolist()}
    joined: dict[int, list[np.ndarray]] = {}
    keys: dict[int, set] = {}

    def key_of(k: int) -> set:
        if k not in keys:
            keys[k] = _keys(lv[k][2], c.e, c.n, step)
        return keys[k]
    for y, _ar, ix, _ok in pieces:
        if ix[0] in taken:
            continue
        below = [k for k, (ly, _la, _lix) in enumerate(lv)
                 if ly < y and _touch(key_of(k), ix, c.e, c.n, step)]
        if below:
            joined.setdefault(max(below, key=lambda k: lv[k][0]), []).append(ix)
    out = []
    for k, (y, _ar, ix) in enumerate(lv):
        extra = joined.get(k, [])
        cells = np.concatenate([ix, *extra]) if extra else ix
        out.append(_Level(round(float(y), 3), round(float((c.step[cells] ** 2).sum()), 1),
                         keep[np.sort(cells)]))
    return sorted(out, key=lambda lv_: lv_.y)
