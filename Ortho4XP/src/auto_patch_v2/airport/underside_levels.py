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
           "flat_levels", "ground_line", "group_contacts", "group_water", "map_groups",
           "water_levels"]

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
               adapted: _t.Collection[int] = frozenset(),
               maps: "_t.Mapping | None" = None) -> dict[tuple, int]:
    """``map key -> gid`` (module doc, THE MAPS' GROUPS) over the underside
    maps, or over ``maps`` (``Airport.water``: every cluster's)."""
    pids_of = {str(c.id): frozenset(getattr(c, "pids", ()) or ())
               for c in getattr(airport, "clusters", None) or ()}
    out: dict[tuple, int] = {}
    if maps is None:
        maps = getattr(airport, "undersides", None) or {}
    for key, m in maps.items():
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


def _pieces(e: np.ndarray, n: np.ndarray, step: float, eight: bool = False) -> np.ndarray:
    """A 4-connected (``eight``: 8-connected) piece label per cell on the
    grid of side ``step``."""
    from scipy import ndimage
    j = np.floor(e / step).astype(np.int64)
    i = np.floor(n / step).astype(np.int64)
    j -= j.min()
    i -= i.min()
    grid = np.zeros((int(i.max()) + 1, int(j.max()) + 1), dtype=bool)
    grid[i, j] = True
    lab, _n = ndimage.label(grid, structure=np.ones((3, 3), bool) if eight else None)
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


def _read(c: _Contacts, slope_max: float, step: float, eight: bool = False
          ) -> list[tuple[float, float, np.ndarray, bool]]:
    """``(y, area, cells, flat)`` of every piece (module doc, THE LEVELS);
    ``eight``: pieces 8-connected."""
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
        lab = _pieces(c.e[idx], c.n[idx], step, eight)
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


# ---------------------------------------------------------------------------
# THE WATER-LINE LEVELS (owner RULINGS 2026-12-05b/d; spec one-seat-s2c W2/W3)
# ---------------------------------------------------------------------------

#: a jutting part narrower than this is no level (m; the master's default
#: answer to the owner question of 2026-12-05, spec one-seat-s2c W3 (c))
_NARROW_M = 3.0


@_dc.dataclass(frozen=True, eq=False)
class _Water:
    """One group's water cells (ONE per plan cell, the lowest touch, W2):
    centres ``e``/``n`` (frame metres), touch height ``h`` (authored
    ``y``), ``surf`` (a SURFACE touch, else an EDGE), ``wt`` (the
    ``wtread`` over it, ``nan`` none), cell side ``step`` (m) and ``stand``
    the highest top of an upright face of the group over the cell (every
    stacked cluster's; ``nan`` none)."""

    e: np.ndarray
    n: np.ndarray
    h: np.ndarray
    surf: np.ndarray
    wt: np.ndarray
    step: np.ndarray
    stand: "np.ndarray | None" = None

    def take(self, mask: np.ndarray) -> "_Water":
        """The cells under ``mask``."""
        return _Water(self.e[mask], self.n[mask], self.h[mask], self.surf[mask],
                      self.wt[mask], self.step[mask],
                      None if self.stand is None else self.stand[mask])


@_dc.dataclass(frozen=True, eq=False)
class _WaterLevel:
    """One level of a group: ``y`` its height (the median ``wtread`` of its
    touch cells where read, else their touch; the root's on the ground
    line), ``touch`` the median touch height, ``area_m2`` and ``cells`` (into
    the group's cells: its touch cells, the cells it carries, the interior
    cells in its footprint and the small pieces that joined it), ``root``
    the lowest."""

    y: float
    touch: float
    area_m2: float
    cells: np.ndarray
    root: bool = False


@_dc.dataclass(frozen=True)
class _WaterPiece:
    """One piece the sweep read (the census row, spec S0): its touch ``y``,
    ``m2``, ``kind`` (``surface`` | ``edge``), ``cls`` (``lowest`` |
    ``level`` | ``unsupported`` | ``carried`` | ``interior`` | ``joined``
    | ``ignored``, ``/``-joined when a piece splits), ``k`` the WET cells
    under it, ``g`` the carry buffer (m), ``level`` its level's index in
    :attr:`_WaterRead.levels` (-1 none) and its centre ``e``/``n``."""

    y: float
    m2: float
    kind: str
    cls: str
    k: int
    g: float
    level: int
    e: float
    n: float


@_dc.dataclass(frozen=True, eq=False)
class _WaterRead:
    """A group's water-line read: its ``levels`` (lowest first), the level
    index ``of_cell`` per cell (-1 none) and the ``pieces``."""

    levels: tuple
    of_cell: np.ndarray
    pieces: tuple

    def level_y(self) -> np.ndarray:
        """Per cell its level's ``y`` (``nan`` none)."""
        ys = np.array([lv.y for lv in self.levels] + [np.nan])
        return ys[self.of_cell]


def _plurality(lv: np.ndarray) -> int:
    """The most common level index of ``lv`` (-1 none)."""
    lv = lv[lv >= 0]
    return int(np.bincount(lv).argmax()) if len(lv) else -1


def _water_cells(airport: _t.Any, by_map: _t.Mapping[tuple, int]) -> dict[int, _Water]:
    """``gid -> its water cells`` (W2) over the water maps ``by_map`` assigns
    (:func:`map_groups` with ``maps=airport.water``): every touched cell
    of its clusters, the LOWEST touch where two stack (:func:`_lowest`)."""
    maps = getattr(airport, "water", None) or {}
    got: dict[int, list] = {}
    for key, gid in sorted(by_map.items(), key=lambda kv: str(kv[0])):
        w = maps[key]
        wl = w.wl
        ii, jj = np.nonzero(np.isfinite(wl))
        if not len(ii):
            continue
        e, n = w.centres(ii, jj)
        st = getattr(w, "stand", None)
        got.setdefault(gid, []).append((
            np.asarray(e, float), np.asarray(n, float), wl[ii, jj].astype(float),
            w.surface[ii, jj], w.wtread[ii, jj].astype(float), np.full(len(ii), float(w.step)),
            (np.full(wl.shape, np.nan) if st is None else st)[ii, jj].astype(float)))
    return {g: _stacked(_Water(*(np.concatenate(a) for a in zip(*cs, strict=True))))
            for g, cs in got.items()}


def _stacked(c: _Water) -> _Water:
    """W2 on a group's cells: the LOWEST touch per plan cell
    (:func:`_lowest`), each keeping the HIGHEST ``stand`` of every cell
    stacked there (what stands on a floor may be another cluster)."""
    s = float(np.max(c.step)) if len(c.step) else 1.0
    key = np.floor(c.e / s).astype(np.int64) * (1 << 32) + np.floor(c.n / s).astype(np.int64)
    uk, inv = np.unique(key, return_inverse=True)
    hi = np.full(len(uk), -np.inf)
    np.fmax.at(hi, inv, c.stand)
    return _lowest(_Water(c.e, c.n, c.h, c.surf, c.wt, c.step, hi[inv]))


class _Grid:
    """The group's cells on the coarsest step: ``at[i, j]`` the cell index
    (-1 none); window helpers."""

    def __init__(self, c: _Water) -> None:
        self.s = float(np.max(c.step))
        j = np.floor(c.e / self.s).astype(np.int64)
        i = np.floor(c.n / self.s).astype(np.int64)
        self.j0, self.i0 = int(j.min()), int(i.min())
        self.gi, self.gj = i - self.i0, j - self.j0
        self.shape = (int(self.gi.max()) + 1, int(self.gj.max()) + 1)
        self.at = np.full(self.shape, -1, dtype=np.int64)
        self.at[self.gi, self.gj] = np.arange(len(i))

    def window(self, ix: np.ndarray, pad: int) -> tuple[slice, slice]:
        i, j = self.gi[ix], self.gj[ix]
        return (slice(max(int(i.min()) - pad, 0), min(int(i.max()) + pad + 1, self.shape[0])),
                slice(max(int(j.min()) - pad, 0), min(int(j.max()) + pad + 1, self.shape[1])))

    def mask(self, ix: np.ndarray, win: tuple[slice, slice]) -> np.ndarray:
        m = np.zeros((win[0].stop - win[0].start, win[1].stop - win[1].start), dtype=bool)
        m[self.gi[ix] - win[0].start, self.gj[ix] - win[1].start] = True
        return m

    def centres(self, ii: np.ndarray, jj: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return (self.j0 + jj + 0.5) * self.s, (self.i0 + ii + 0.5) * self.s


def _disk(r: int) -> np.ndarray:
    """A disk of ``2 r + 1`` cells across."""
    y, x = np.mgrid[-r:r + 1, -r:r + 1]
    return (x * x + y * y) <= r * r + r


def _outline(m: np.ndarray, r: int) -> np.ndarray:
    """``m`` closed by a disk of ``r`` cells (two distance transforms),
    holes filled (12-04a (2))."""
    from scipy import ndimage
    if r > 0 and m.any():
        p = np.pad(m, r + 1)
        dil = ndimage.distance_transform_edt(~p) <= r + 0.5
        m = (ndimage.distance_transform_edt(dil) > r + 0.5)[r + 1:-r - 1, r + 1:-r - 1] | m
    return ndimage.binary_fill_holes(m)


def _not_narrow(m: np.ndarray, r: int) -> np.ndarray:
    """``m`` less its parts narrower than ``2 r`` cells (an opening)."""
    from scipy import ndimage
    if r <= 0:
        return m
    return ndimage.binary_opening(m, structure=_disk(r))


def _gap(pts: np.ndarray, lab: np.ndarray) -> float:
    """The median nearest-neighbour gap between the labelled pieces of the
    points ``pts`` (0 for fewer than two)."""
    from scipy.spatial import cKDTree
    ks = np.unique(lab)
    if len(ks) < 2:
        return 0.0
    if len(ks) > 64:            # many pieces: their centres stand for them
        cen = np.array([pts[lab == k].mean(0) for k in ks])
        d, _i = cKDTree(cen).query(cen, k=2)
        return float(np.median(d[:, 1]))
    gaps = []
    for k in ks:
        d, _i = cKDTree(pts[lab != k]).query(pts[lab == k])
        gaps.append(float(d.min()))
    return float(np.median(gaps))


class _Sweep:
    """THE SWEEP of one group's cells (module doc of :func:`water_levels`)."""

    def __init__(self, c: _Water, slope_max: float, split_m: float, frontage_m: float,
                 min_m2: float, narrow_m: float, storey: float = np.inf) -> None:
        self.c, self.g = c, _Grid(c)
        self.storey = storey
        self.slope, self.split, self.min_m2 = slope_max, split_m, min_m2
        self.frontage = frontage_m
        self.rf = max(int(round(frontage_m / self.g.s)), 0)
        self.rn = max(int(round(0.5 * (narrow_m / self.g.s - 1.0))), 0)
        self.of = np.full(len(c.h), -1, dtype=np.int64)
        self.yp = np.full(len(c.h), np.nan)           # per cell its piece's y, once swept
        self.own: list[list[np.ndarray]] = []     # per level its touch cells
        self.touch: list[float] = []
        self.foot: list = []                       # per level (window, mask) or None
        self.seed: list[list] = []                 # per level its EDGE outlines
        self.dirty: list[bool] = []                # per level: cells joined since read
        self.read_y: list[float] = []              # per level: the y its footprint was read at
        self.wet = np.zeros(self.g.shape, dtype=bool)

    def _footprint(self, k: int, y: float = np.inf) -> tuple:
        """Level ``k``'s footprint ``(window, mask)``: its cells closed by
        ``frontage_m``, holes filled, with the outlines its EDGE pieces
        founded (:meth:`_edge_outline`).  A footprint its later cells
        changed is read again once the sweep has risen :data:`LEVEL_DZ`
        past its last reading (one reading per height band)."""
        if self.foot[k] is None or (self.dirty[k] and y > self.read_y[k] + LEVEL_DZ):
            self.dirty[k], self.read_y[k] = False, y
            ix = np.nonzero(self.of == k)[0]
            win = self.g.window(ix, self.rf + 1)
            for (si, sj), _m in self.seed[k]:
                win = (slice(min(win[0].start, si.start), max(win[0].stop, si.stop)),
                       slice(min(win[1].start, sj.start), max(win[1].stop, sj.stop)))
            m = self.g.mask(ix, win)
            for (si, sj), sm in self.seed[k]:
                m[si.start - win[0].start:si.stop - win[0].start,
                  sj.start - win[1].start:sj.stop - win[1].start] |= sm
            self.foot[k] = (win, _outline(m, self.rf))
        return self.foot[k]

    def _inside(self, ix: np.ndarray, y: float) -> np.ndarray:
        """Per cell of ``ix`` the highest level lower than ``y`` whose
        footprint holds it (-1 none): (a) INTERIOR."""
        out = np.full(len(ix), -1, dtype=np.int64)
        for k in sorted(range(len(self.touch)), key=lambda k: self.touch[k]):
            if self.touch[k] >= y - LEVEL_DZ:
                continue
            (si, sj), m = self._footprint(k, y)
            i, j = self.g.gi[ix] - si.start, self.g.gj[ix] - sj.start
            ok = (i >= 0) & (i < m.shape[0]) & (j >= 0) & (j < m.shape[1])
            hit = np.zeros(len(ix), dtype=bool)
            hit[ok] = m[i[ok], j[ok]]
            out[hit] = k
        return out

    def _join(self, ix: np.ndarray, k: int) -> None:
        self.of[ix] = k
        self.dirty[k] = True

    def _carry(self, S: np.ndarray) -> tuple[np.ndarray, int, float]:
        """(b) CARRIED: ``(carried cells, |K|, g)`` of the SURFACE cells ``S``."""
        import shapely
        from scipy import ndimage
        from shapely.geometry import MultiPoint
        win = self.g.window(S, 2)
        Sm = self.g.mask(S, win)
        F = ndimage.binary_dilation(ndimage.binary_fill_holes(Sm),
                                    structure=np.ones((3, 3), dtype=bool))
        K = F & self.wet[win]
        if not K.any():
            return S[:0], 0, float("nan")
        ki, kj = np.nonzero(K)
        ke, kn = self.g.centres(ki + win[0].start, kj + win[1].start)
        lab, _n = ndimage.label(K, structure=np.ones((3, 3), dtype=bool))
        g = max(self.frontage, _gap(np.column_stack([ke, kn]), lab[ki, kj]))
        C = MultiPoint(np.column_stack([ke, kn])).convex_hull.buffer(g)
        car = S[shapely.contains_xy(C, self.c.e[S], self.c.n[S])]
        if len(car):
            under = self.of[self.g.at[ki + win[0].start, kj + win[1].start]]
            under = under[under >= 0]
            if len(under):
                self._join(car, int(np.bincount(under).argmax()))
            elif self.touch:
                self._join(car, int(np.argmin(self.touch)))
        return car, int(len(ki)), g

    def _adjacent(self, S: np.ndarray, y: float) -> int:
        """The highest level lower than ``y`` a cell of ``S`` touches (8
        neighbours), else -1."""
        from scipy import ndimage
        win = self.g.window(S, 1)
        ring = ndimage.binary_dilation(self.g.mask(S, win), structure=np.ones((3, 3), bool))
        nb = self.g.at[win][ring]
        lv = self.of[nb[nb >= 0]]
        lv = [int(k) for k in np.unique(lv[lv >= 0]) if self.touch[k] < y - LEVEL_DZ]
        return max(lv, key=lambda k: self.touch[k]) if lv else -1

    def _new(self, ix: np.ndarray, y: float) -> int:
        self.own.append([ix])
        self.touch.append(y)
        self.foot.append(None)
        self.dirty.append(False)
        self.read_y.append(-np.inf)
        self.seed.append([])
        self.of[ix] = len(self.touch) - 1
        return len(self.touch) - 1

    def run(self, pieces: list) -> list:
        """The pieces ``(y, ix, surface, flat)`` swept in ascending ``y``:
        the census rows and the pieces in that order."""
        c, g = self.c, self.g
        a = g.s * g.s
        order = sorted(range(len(pieces)), key=lambda k: (pieces[k][0], not pieces[k][2]))
        rows, ptr = [], 0
        for k in order:
            y, ix, surf, _flat_ok = pieces[k]
            while ptr < len(order) and pieces[order[ptr]][0] < y - self.split:
                w = pieces[order[ptr]][1]
                self.wet[g.gi[w], g.gj[w]] = True
                ptr += 1
            cls, kk, gg = [], 0, float("nan")
            inside = self._inside(ix, y)
            for lv in np.unique(inside[inside >= 0]):
                self.of[ix[inside == lv]] = int(lv)
            S = ix[inside < 0]
            if len(S) < len(ix):
                cls.append("interior")
            if len(S) and surf and self.touch:
                car, kk, gg = self._carry(S)
                if len(car):
                    cls.append("carried")
                    S = np.setdiff1d(S, car)
            if len(S):
                cls.append(self._level(S, y, surf, kk))
            self.yp[ix] = y
            rows.append((y, float(len(ix) * a), "surface" if surf else "edge",
                         "/".join(cls), kk, gg, -1, float(np.mean(c.e[ix])),
                         float(np.mean(c.n[ix]))))
        return rows, [pieces[k] for k in order]

    def _edge_outline(self, S: np.ndarray) -> tuple:
        """``(window, mask)``: an EDGE piece's outline closed by
        ``frontage_m``, holes filled (W3 (c): an EDGE piece is measured on
        its closed, filled outline); the footprint an EDGE level founds."""
        win = self.g.window(S, self.rf + 1)
        return win, _outline(self.g.mask(S, win), self.rf)

    def _rim_of(self, S: np.ndarray, y: float) -> int:
        """The level the cells next to ``S`` (8 neighbours) of a piece of
        its own height (within :data:`LEVEL_DZ`) went to -- an EDGE along a
        deck's side is that deck's rim -- else -1."""
        from scipy import ndimage
        win = self.g.window(S, 1)
        ring = ndimage.binary_dilation(self.g.mask(S, win), structure=np.ones((3, 3), bool))
        nb = self.g.at[win][ring]
        nb = nb[nb >= 0]
        nb = nb[(self.of[nb] >= 0) & (np.abs(self.yp[nb] - y) <= LEVEL_DZ)]
        return _plurality(self.of[nb]) if len(nb) else -1

    def roofs(self) -> np.ndarray:
        """ROOFS (RULINGS 2026-12-05e (2)), once swept: a level above the
        first touch that no part of the group stands on -- over its cells
        and its footprint no upright face rises more than ``storey`` above
        its touch (a wall, a room, a column carrying something; a fascia,
        a skirt or a parapet does not) -- is an eave, a roof overhang or a
        canopy roof: never a level, whatever its width.  Its cells leave
        it; returns them."""
        st, out = self.c.stand, []
        if st is None:
            return np.zeros(0, dtype=np.int64)
        for k in range(1, len(self.touch)):
            win, m = self._footprint(k)
            ix = np.union1d(np.nonzero(self.of == k)[0], self.g.at[win][m])
            ix = ix[ix >= 0]
            rise = st[ix] - self.touch[k]
            if not np.any(rise[np.isfinite(rise)] > self.storey):
                out.append(np.nonzero(self.of == k)[0])
                self.of[out[-1]] = -1
                self.own[k] = []
        return np.concatenate(out) if out else np.zeros(0, dtype=np.int64)

    def _same(self, y: float) -> int:
        """The level whose touch stands within :data:`LEVEL_DZ` of ``y`` (the
        nearest), else -1: one height, one level (levels closer than
        ``split_m`` merge after the sweep, :func:`_merge`)."""
        near = [k for k in range(len(self.touch)) if abs(self.touch[k] - y) <= LEVEL_DZ]
        return min(near, key=lambda k: abs(self.touch[k] - y)) if near else -1

    def _put(self, ix: np.ndarray, y: float) -> int:
        """``ix`` touch cells of the level at ``y``: the same-height one,
        else new; its index."""
        k = self._same(y)
        if k < 0:
            return self._new(ix, y)
        self.own[k].append(ix)
        self._join(ix, k)
        return k

    def _level(self, S: np.ndarray, y: float, surf: bool, kk: int) -> str:
        """(c) the cells ``S`` left: a SURFACE rest less its narrow parts
        from ``min_m2`` and flat, or an EDGE whose closed, filled outline
        less its narrow parts holds ``min_m2``, is a level; a smaller rest
        stands on the level of its own height when there is one (one
        height, one level), else joins the adjacent lower level, else is
        nothing.  The first touch is the lowest level whatever its size."""
        g = self.g
        if not self.touch:
            self._new(S, y)
            return "lowest"
        if surf:
            win = g.window(S, self.rn + 1)
            keep = _not_narrow(g.mask(S, win), self.rn)
            ix = g.at[win][keep]
            ok = (float(len(ix)) * g.s * g.s >= self.min_m2 - 1e-9
                  and _flat(self.c.e[ix], self.c.n[ix], self.c.h[ix], self.slope))
        else:
            k = self._rim_of(S, y)
            if k >= 0:              # the rim of a surface of its own height
                self._join(S, k)
                return "rim"
            ix = S
            seed = self._edge_outline(S)
            ok = (float(seed[1].sum()) * g.s * g.s >= self.min_m2 - 1e-9
                  and _level_spread(self.c.h[S]))
        if ok:
            k = self._put(ix, y)
            if not surf:
                self.seed[k].append(seed)
            return "level" if kk else ("unsupported" if surf else "edge")
        k = self._same(y)
        if k >= 0:
            self.own[k].append(S)
        else:
            k = self._adjacent(S, y)
        if k < 0:
            return "ignored"
        self._join(S, k)
        return "joined"


def _level_spread(h: np.ndarray) -> bool:
    """A provisional level's touch cells stand level: p5..p95 within
    :data:`LEVEL_DZ` (a wall's foot down a slope is none)."""
    p5, p95 = np.percentile(h, [5.0, 95.0])
    return bool(p95 - p5 <= LEVEL_DZ + 1e-9)


def _height(c: _Water, ix: np.ndarray) -> float:
    """(d) a level's height: the median ``wtread`` of its touch cells where
    read, else their touch."""
    wt = c.wt[ix]
    wt = wt[np.isfinite(wt)]
    return float(np.median(wt)) if len(wt) else float(np.median(c.h[ix]))


def _pieces_of(c: _Water, slope_max: float, step: float) -> list:
    """``(y, cells, surface, flat)`` of every piece: SURFACE cells 4-connected,
    EDGE cells 8-connected, binned as :func:`_read`."""
    out = []
    for surf in (True, False):
        sel = np.nonzero(c.surf == surf)[0]
        if not len(sel):
            continue
        sub = _Contacts(c.e[sel], c.n[sel], c.h[sel], np.ones(len(sel), bool), c.step[sel])
        for y, _a, ix, ok in _read(sub, slope_max, step, eight=not surf):
            out.append((y, sel[ix], surf, ok))
    return out


def water_levels(c: _Water, *, slope_max: float, split_m: float, frontage_m: float,
                 storey: float, min_m2: float = LEVEL_MIN_M2, narrow_m: float = _NARROW_M,
                 log: "list | None" = None) -> _WaterRead:
    """THE WATER-LINE LEVELS of one group's cells ``c`` (spec one-seat-s2c
    W3; RULINGS 2026-12-05b/d).  The pieces (:func:`_pieces_of`) are swept
    in ascending touch height; for a piece at ``y`` every cell of a piece
    more than ``split_m`` below it is WET.

    (a) INTERIOR: its cells inside the footprint (closed by ``frontage_m``,
    holes filled) of a level lower than it are that level's.
    (b) CARRIED (a SURFACE piece): ``K`` = the WET cells inside its filled
    outline grown one cell; with ``K``, its cells inside the convex hull of
    ``K`` buffered by ``g = max(frontage_m, median gap between K's
    pieces)`` are carried: they join the level most of ``K`` is.
    (c) LEVEL: the rest, less its parts narrower than ``narrow_m``, is a
    level from ``min_m2`` (a SURFACE flat; an EDGE measured on its closed,
    filled outline); a smaller rest joins the adjacent lower level, else
    nothing.  The first touch is always a level (the lowest, 12-05b).
    (d) HEIGHT: :func:`_height`; the root's on the ground line (12-04i);
    levels closer than ``split_m`` merge (:func:`_merge`); more than
    :data:`MANY_LEVELS` read again from :data:`MANY_MIN_M2`.
    (e) ROOF (12-05e (2)): a level nothing of the group stands on is none
    (:meth:`_Sweep.roofs`)."""
    if not len(c.h):
        return _WaterRead((), np.zeros(0, dtype=np.int64), ())
    step = float(np.max(c.step))
    pieces = _pieces_of(c, slope_max, step)
    for floor in (min_m2, max(min_m2, MANY_MIN_M2)):
        sw = _Sweep(c, slope_max, split_m, frontage_m, floor, narrow_m, storey)
        rows, ordered = sw.run(pieces)
        roof = np.zeros(len(c.h), dtype=bool)
        roof[sw.roofs()] = True
        lv = _merge([(_height(c, np.concatenate(sw.own[k])),
                      float((c.step[sw.of == k] ** 2).sum()), np.array([k]))
                     for k in range(len(sw.touch)) if sw.own[k]], split_m)
        if len(lv) <= MANY_LEVELS:
            break
        if log is not None:
            log.append(f"underside_levels: many ({len(lv)} water levels at {floor:g} m2)")
    new_of = np.full(len(sw.touch) + 1, -1, dtype=np.int64)
    lv = sorted(lv, key=lambda t: t[0])
    root_k = min(range(len(lv)), key=lambda k: min(sw.touch[int(i)] for i in lv[k][2]))
    for k, (_y, _a, ks) in enumerate(lv):
        new_of[ks] = k
    of = new_of[np.where(sw.of >= 0, sw.of, len(sw.touch))]
    levels = []
    for k, (y, _a, ks) in enumerate(lv):
        cells = np.nonzero(of == k)[0]
        y = ground_line(y, storey) if k == root_k else y
        levels.append(_WaterLevel(round(float(y), 3),
                                 round(float(min(sw.touch[int(i)] for i in ks)), 3),
                                 round(float((c.step[cells] ** 2).sum()), 1), cells,
                                 k == root_k))
    pieces_out = tuple(_WaterPiece(round(r[0], 3), round(r[1], 1), r[2],
                                  r[3] + ("/roof" if roof[ix].mean() > 0.5 else ""), r[4],
                                  round(r[5], 1) if np.isfinite(r[5]) else float("nan"),
                                  _plurality(of[ix]), r[7], r[8])
                       for r, (_y, ix, _s, _f) in zip(rows, ordered, strict=True))
    return _WaterRead(tuple(levels), of, pieces_out)


def _water_law(law: _t.Any) -> dict:
    """The sweep's law keys (:func:`water_levels`' keywords)."""
    from ..law.tables import design as design_law
    from .airside_group_seat import storey_m
    return {"slope_max": float(law.tables.emit.within_shape.pad_slope_max),
            "split_m": float(law.tables.structures.placement.floor_split_m),
            "frontage_m": float(design_law(law).pad_frontage_m), "storey": storey_m(law)}


def group_water(airport: _t.Any, law: _t.Any, seat: _t.Any, log: "list | None" = None
                ) -> dict[int, tuple[_Water, _WaterRead]]:
    """``gid -> (its water cells, their read)`` of every group the seat
    seats (``seat``: ``airport/group_routing.seat_plan``'s groups, skip and
    adapted parts), over ``Airport.water``."""
    if seat is None or not getattr(airport, "water", None):
        return {}
    by_map = map_groups(airport, seat.groups, seat.skip, seat.adapted,
                        maps=airport.water)
    kw = _water_law(law)
    return {g: (c, water_levels(c, log=log, **kw))
            for g, c in _water_cells(airport, by_map).items()}
