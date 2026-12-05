"""WHAT THE WATER TOUCHES, PER PLAN CELL OF ONE CLUSTER (owner RULINGS
2026-12-05b/d/f; spec ``one-seat-s2c-20261205`` W1, ``one-seat-s2d`` §3).

Owner 2026-12-05T02:08Z: "imaging taking the entire object group, floating
entirely in the air, then slowly lowering it into a perfectly flat tank of
water; the first moment any part touches the water, that's the lowest
level, then as you continue lowering each time a new horizontal surface or
the bottom edge of a wall touches the water that marks a new level."

This module reads, per cell of the cluster's plan grid (the grid of its
underside map, ``geom/underside_map``, when it has one), where the water
first touches it.  Every static solid triangle of the cluster is read:
no ground-feet gate (the partition's ``elevated`` parts and footless
clusters included).  Per cell:

* ``under`` -- the lowest near-horizontal surface (the underside map's
  ``floor``: ``|n_y|`` at least the caller's ``normal_y_min``);
* ``edge`` -- the lowest BOTTOM EDGE of an upright triangle (not
  near-horizontal) at least :data:`underside_map.SKIRT_M` tall, sampled
  along that edge every half cell (an upright face has no plan area, so
  the cell-centre sampler never sees it: a post, a column, a wall);
* ``wtread`` -- the HIGHEST near-horizontal surface within the contact band
  above the cell's first touch (a slab's top behind its skirt: a level's
  height, spec ``one-seat-s2c`` D1);
* ``ubase`` -- the base (lowest ``y``) of the PART whose surface gave
  ``under`` (spec ``one-seat-s2d`` §3): a floor ``under - ubase`` above its
  own part's base is lifted off it (a deck on posts), one at its base RESTS;
* ``stand`` -- the HIGHEST top edge of an upright face over the cell (a
  wall, a room, a column STANDING there), so a ROOF -- the group's top
  skin, no part of the group standing on it (RULINGS 2026-12-05e (2)) --
  reads no ``stand`` above its touch beyond its own fascia or skirt.

The touch height is ``wl = min(under, edge)``.  The levels themselves are
read per seat group by ``airport/underside_levels`` (``pad_levels``), which
calls a cell a SURFACE where its surface is the first touch within the
level tolerance (RULINGS 2026-12-05f (3)).

Pure numpy and scipy: no shapely, no engine type, no law.  Nothing here
names a pack, an object or an airport."""
from __future__ import annotations

import dataclasses as _dc

import numpy as np

from .underside_map import MAX_SAMPLES, SKIRT_M, Layers, cell_samples, plan_grid

__all__ = ["WaterLayers", "rasterise_water"]

#: the block side (cells) of the ``wtread`` pass's per-triangle pre-test
_BLOCK_CELLS = 8


@_dc.dataclass(frozen=True, eq=False)
class WaterLayers:
    """One cluster's water-line layers (module doc) on the plan grid
    ``e0``/``n0``/``step`` (cell ``(i, j)``'s centre ``(e0 + (j + .5)
    step, n0 + (i + .5) step)``), ``nan`` where nothing is read; ``unit``
    the cluster id."""

    unit: str
    e0: float
    n0: float
    step: float
    under: np.ndarray
    edge: np.ndarray
    wtread: np.ndarray
    ubase: np.ndarray
    stand: np.ndarray

    @property
    def wl(self) -> np.ndarray:
        """The touch height per cell: ``min(under, edge)``."""
        return np.fmin(self.under, self.edge)

    def centres(self, ii: np.ndarray, jj: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Frame metres of the cells ``(ii, jj)``."""
        return self.e0 + (jj + 0.5) * self.step, self.n0 + (ii + 0.5) * self.step


def _edge_samples(p: np.ndarray, floor_ok: np.ndarray, step: float, top: bool = False
                  ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(east, north, y)`` samples every ``step / 2`` or finer along the
    BOTTOM EDGE (the edge whose midpoint stands lowest; ``top``: the TOP
    EDGE, highest) of every upright triangle of ``p`` at least
    :data:`SKIRT_M` tall (module doc)."""
    z = p[:, :, 2]
    up = ~np.asarray(floor_ok, dtype=bool) & ((z.max(1) - z.min(1)) >= SKIRT_M)
    t = p[up]
    if not len(t):
        z0 = np.zeros(0)
        return z0, z0, z0
    mid = np.stack([t[:, 0, 2] + t[:, 1, 2], t[:, 1, 2] + t[:, 2, 2],
                    t[:, 2, 2] + t[:, 0, 2]], axis=1)
    k = np.argmax(mid, axis=1) if top else np.argmin(mid, axis=1)
    r = np.arange(len(t))
    a, b = t[r, k], t[r, (k + 1) % 3]
    ln = np.hypot(b[:, 0] - a[:, 0], b[:, 1] - a[:, 1])
    seg = np.maximum(np.ceil(ln / (0.5 * step)).astype(np.int64), 1)
    idx = np.repeat(r, seg + 1)
    off = np.arange(len(idx)) - np.repeat(np.r_[0, np.cumsum(seg + 1)[:-1]], seg + 1)
    f = (off / seg[idx])[:, None]
    pts = a[idx] + f * (b[idx] - a[idx])
    return pts[:, 0], pts[:, 1], pts[:, 2]


def _block_limit(wl: np.ndarray, p: np.ndarray, e0: float, n0: float, step: float
                 ) -> np.ndarray:
    """Per triangle the highest touch height any cell it can sample reads
    (``+inf`` when its box is wider than a block: no pre-test), over
    :data:`_BLOCK_CELLS` blocks and their eight neighbours."""
    from scipy import ndimage
    nrow, ncol = wl.shape
    b = _BLOCK_CELLS
    pr, pc = -nrow % b, -ncol % b
    g = np.pad(np.where(np.isfinite(wl), wl, -np.inf), ((0, pr), (0, pc)),
               constant_values=-np.inf)
    bm = g.reshape(g.shape[0] // b, b, g.shape[1] // b, b).max(axis=(1, 3))
    bm = ndimage.maximum_filter(bm, size=3, mode="constant", cval=-np.inf)
    cx, cy = p[:, :, 0].mean(1), p[:, :, 1].mean(1)
    bj = np.clip(((cx - e0) / step).astype(np.int64) // b, 0, bm.shape[1] - 1)
    bi = np.clip(((cy - n0) / step).astype(np.int64) // b, 0, bm.shape[0] - 1)
    half = np.maximum(np.abs(p[:, :, 0] - cx[:, None]).max(1),
                      np.abs(p[:, :, 1] - cy[:, None]).max(1))
    return np.where(half <= b * step, bm[bi, bj], np.inf)


def rasterise_water(p: np.ndarray, floor_ok: np.ndarray, base_y: np.ndarray, band_m: float,
                    unit: str = "",
                    base: "Layers | None" = None,
                    max_samples: "float | None" = MAX_SAMPLES) -> "WaterLayers | None":
    """THE WATER-LINE LAYERS (module doc) of the triangles ``p`` ``(n, 3,
    3)`` (``east, north, y``) with their ``floor_ok`` flags and ``base_y``,
    per triangle its part's base; ``band_m`` the contact band of
    ``wtread``.  ``base``: the cluster's underside layers
    over the same triangles -- their grid and ``floor`` (= ``under``) are
    reused; else the grid is :func:`underside_map.plan_grid`'s."""
    if not len(p):
        return None
    floor_ok = np.asarray(floor_ok, dtype=bool)
    base_y = np.asarray(base_y, dtype=float)
    sel = np.flatnonzero(floor_ok)
    if base is not None:
        e0, n0, step = base.e0, base.n0, base.step
        nrow, ncol = base.top.shape
        under = np.where(np.isfinite(base.floor), base.floor, np.inf).astype(float).ravel()
    else:
        e0, n0, step, ncol, nrow = plan_grid(p, None, max_samples=max_samples)
        under = np.full(nrow * ncol, np.inf)
        for _t, cell, zz in cell_samples(p, e0, n0, step, ncol, nrow, sel=sel):
            np.minimum.at(under, cell, zz)
    ubase = np.full(nrow * ncol, np.inf)
    for t, cell, zz in cell_samples(p, e0, n0, step, ncol, nrow, sel=sel):
        k = zz <= under[cell] + 1e-3
        np.minimum.at(ubase, cell[k], base_y[t[k]])
    edge = np.full(nrow * ncol, np.inf)
    stand = np.full(nrow * ncol, -np.inf)
    for up, into, pick in ((False, edge, np.minimum), (True, stand, np.maximum)):
        ex, ey, ez = _edge_samples(p, floor_ok, step, top=up)
        if len(ex):
            jj = np.floor((ex - e0) / step).astype(np.int64)
            ii = np.floor((ey - n0) / step).astype(np.int64)
            ok = (jj >= 0) & (jj < ncol) & (ii >= 0) & (ii < nrow)
            pick.at(into, ii[ok] * ncol + jj[ok], ez[ok])
    wl = np.fmin(under, edge)
    tread = np.full(nrow * ncol, -np.inf)
    fin = np.isfinite(wl)
    if fin.any():
        lim = _block_limit(np.where(fin, wl, np.nan).reshape(nrow, ncol), p[sel], e0, n0, step)
        near = sel[p[sel, :, 2].min(1) <= np.minimum(lim, float(np.max(wl[fin]))) + band_m]
        top = np.where(fin, wl + band_m, -np.inf)
        for _t, cell, zz in cell_samples(p, e0, n0, step, ncol, nrow, sel=near):
            k = zz <= top[cell] + 1e-6
            np.maximum.at(tread, cell[k], zz[k])
    shape = (nrow, ncol)
    out = []
    for a in (under, edge, tread, ubase, stand):
        a[~np.isfinite(a)] = np.nan
        out.append(a.reshape(shape).astype(np.float32))
    return WaterLayers(str(unit), float(e0), float(n0), float(step), *out)
