"""THE SEAT PLANE OF A FIXED-ON-GROUND BODY (issue #2274; spec
``.harness/findings/tffj-slope-20261201/SPEC.md`` R2): the ground plane a
building was authored to stand on, read from its own perimeter stations.

X-Plane stands such a body rigid and LEVEL, ``y = 0`` on the drawn ground
under its own point.  A body authored for a hill says so along its foot:
the outer perimeter's lowest edge runs straight and climbs.

THE WITNESS (:func:`seat_plane`): the longest straight run of OUTER stations
(collinear within a cell, no gap over two) at least ``min_run_m`` long whose
``lo`` (the edge there meets the ground: a wall's foot or the edge of the
floor carried out to it) fits a line graded in ``(min_grade, max_grade]`` with rms at most
``rms_m``.  A run that is level with one step in it fits a slope too, so
both HALVES of the run must be graded in the same range.  The plane has that
grade along the run and none across, through ``y = 0`` at the body's point
(where X-Plane seats it), and is accepted only if no WALL or SKIRT station
floats over it by more than ``float_m``.  A station beside a RISER -- its
``lo`` steeper than ``max_grade`` to a station touching it, over ``rms_m`` --
is a stair or the end of a skirt and is not judged (10-01k Q5: "steeper
geometry is riser geometry, not a plane").

THE FEET: a rigid body stands level whatever its ground does, so what the
ground may do under it is a fact of the body.  The run and the judged walls
float at most ``float_m``; a wall whose foot stands at or over the seat (one
below it is a skirt, made to be buried) is buried at most ``bury_m``.

Pure numpy; every number is the caller's law key.  Nothing here names a
pack, an object or an airport."""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import numpy as np

__all__ = ["SeatPlane", "seat_plane"]


@_dc.dataclass(frozen=True)
class SeatPlane:
    """``gx`` / ``gn`` metres per metre along the authored east / north;
    the run it was read from; the worst judged float over it (metres); and
    its ``feet``."""

    gx: float
    gn: float
    run_m: float
    rms_m: float
    #: the run's own line at the body's point (the plane passes through 0)
    value_at_origin: float
    float_max_m: float
    #: ``(east, north, low, high)``: the ground at this station stands
    #: between ``low`` and ``high`` over the ground at the body's point
    #: (module doc, THE FEET)
    feet: tuple[tuple[float, float, float, float], ...] = ()

    @property
    def grade(self) -> float:
        return math.hypot(self.gx, self.gn)


def _windows(s: np.ndarray, y: np.ndarray) -> _t.Callable:
    """``fit(i, j) -> (slope, value at s = 0, rms)`` of the least-squares
    line of the stations ``i:j`` (index arrays), off running sums."""
    s0, y0 = s.mean(), y.mean()
    u, v = s - s0, y - y0
    c = [np.r_[0.0, np.cumsum(q)] for q in (u, v, u * u, u * v, v * v)]

    def fit(i, j):
        n = np.maximum(j - i, 1)
        su, sv, uu, uv, vv = (q[j] - q[i] for q in c)
        d = np.maximum(uu - su * su / n, 1e-12)
        cov = uv - su * sv / n
        g = cov / d
        rms = np.sqrt(np.maximum(vv - sv * sv / n - g * cov, 0.0) / n)
        return g, y0 + sv / n - g * (s0 + su / n), rms
    return fit


def _longest(s: np.ndarray, y: np.ndarray, min_run: float, lo_g: float, hi_g: float,
             rms: float) -> "tuple[float, float, float, float] | None":
    """The longest window of the sorted stations ``(s, y)`` that fits:
    ``(length, slope, value at 0, rms)``."""
    i, j = np.nonzero(s[None, :] - s[:, None] >= min_run)
    if not len(i):
        return None
    fit = _windows(s, y)

    def graded(a, b, sign):
        g = fit(a, b)[0] * sign
        return (g > lo_g) & (g <= hi_g)
    g, v0, r = fit(i, j + 1)
    sg, m = np.sign(g), (i + j + 1) // 2
    ok = (r <= rms) & graded(i, j + 1, sg) & graded(i, m, sg) & graded(m, j + 1, sg)
    if not ok.any():
        return None
    k = int(np.argmax(np.where(ok, s[j] - s[i], -1.0)))
    return float(s[j[k]] - s[i[k]]), float(g[k]), float(v0[k]), float(r[k])


def _runs(e: np.ndarray, n: np.ndarray, cell: float, min_run: float):
    """Every straight run of stations: ``(direction, station indices along
    it)`` over the directions a run of ``min_run`` can tell apart."""
    k = max(4, int(math.ceil(math.pi * min_run / cell)))
    for a in range(k):
        t = math.pi * a / k
        c, d = math.cos(t), math.sin(t)
        s, off = e * c + n * d, n * c - e * d
        for shift in (0.0, 0.5):
            q = np.floor(off / cell + shift).astype(np.int64)
            o = np.lexsort((s, q))
            cut = np.flatnonzero((np.diff(q[o]) != 0) | (np.diff(s[o]) > 2.5 * cell)) + 1
            for g in np.split(o, cut):
                if len(g) > 2 and s[g[-1]] - s[g[0]] >= min_run:
                    yield (c, d), g, s[g]


def _beside_riser(e: np.ndarray, n: np.ndarray, lo: np.ndarray, cell: float,
                  max_grade: float, tol: float) -> np.ndarray:
    """Which stations touch one whose ``lo`` is a riser away (module doc)."""
    from scipy.spatial import cKDTree
    out = np.zeros(len(e), dtype=bool)
    for i, j in cKDTree(np.c_[e, n]).query_pairs(1.5 * cell):
        d = math.hypot(e[i] - e[j], n[i] - n[j])
        if abs(lo[i] - lo[j]) > max(max_grade * d, tol):
            out[i] = out[j] = True
    return out


def seat_plane(e: np.ndarray, n: np.ndarray, lo: np.ndarray, walled: np.ndarray, *,
               cell: float, min_run_m: float, min_grade: float, max_grade: float,
               rms_m: float, float_m: float, bury_m: float
               ) -> "SeatPlane | None":
    """The seat plane (module doc) of the outer stations ``(e, n, lo)``,
    metres about the body's point, ``walled`` marking the WALL / SKIRT ones;
    ``None`` where no run witnesses one or a wall would float over it."""
    best = None
    for (c, d), g, s in _runs(e, n, cell, min_run_m):
        got = _longest(s, lo[g], min_run_m, min_grade, max_grade, rms_m)
        if got is not None and (best is None or (got[0], -got[3]) > (best[0][0], -best[0][3])):
            best = (got, (c, d), g, s)
    if best is None:
        return None
    (ln, g, v0, rms), (c, d), idx, s = best
    over = lo - g * (e * c + n * d)
    judged = walled & ~_beside_riser(e, n, lo, cell, max_grade, rms_m)
    fl = float(over[judged].max()) if judged.any() else 0.0
    if fl > float_m:
        return None
    line = idx[np.abs(lo[idx] - v0 - g * s) <= rms_m]
    foot = judged.copy()
    foot[line] = True
    seen = judged & (lo >= 0.0)
    feet = tuple((float(e[k]), float(n[k]), float(lo[k] - float_m),
                  float(lo[k] + bury_m) if seen[k] else math.inf)
                 for k in np.flatnonzero(foot))
    return SeatPlane(g * c, g * d, ln, rms, v0, fl, feet)
