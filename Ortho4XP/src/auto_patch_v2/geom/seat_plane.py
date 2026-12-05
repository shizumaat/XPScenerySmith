"""THE SEAT PLANE OF A FIXED-ON-GROUND BODY (issue #2274; owner RULINGS
2026-12-01h (4); spec ``.harness/findings/tffj-slope-20261201/SPEC-apron.md``
section C): the ground plane a building was authored to stand on, read from
its own outline edges, with no grid.

X-Plane stands such a body rigid and LEVEL, ``y = 0`` on the drawn ground
under its own point.  A body authored for a hill says so along its foot:
the outline's lowest edge runs straight and climbs.

THE PIECES (``geom/foot_outline``): per outline ring, the exact lower
envelope of the mesh edges lying on it, ``(e0, n0, y0, e1, n1, y1, walled)``
in ring order.

THE WITNESS (:func:`seat_plane`):

- RUN: the longest chain of consecutive pieces of one ring whose 3-D ends lie
  on ONE line -- every end within ``tol_m`` of it in plan and in level (the
  MAXIMUM deviation, not an rms), no gap over ``gap_m`` between pieces -- at
  least ``min_run_m`` long and graded in ``(min_grade, max_grade]``.
- ON THE SEAT: the run's own line, read at the body's point, within
  ``tol_m`` of zero.  X-Plane puts ``y = 0`` on the ground there, so a run
  that passes elsewhere is a deck, a road or a terrain sheet.
- FLOAT: the plane has the run's grade along it, none across, and ``0`` at
  the body's point; no WALLED piece end stands over it by more than
  ``tol_m``.  A piece steeper than ``max_grade`` along the outline is riser
  geometry and is not judged (10-01k Q5: "steeper geometry is riser
  geometry, not a plane").

THE FEET: a rigid body stands level whatever its ground does, so what the
ground may do under it is a fact of the body.  The run's ends and the judged
wall ends float at most ``tol_m``; a judged wall end at or over the seat
(one below it is a skirt, made to be buried) is buried at most ``bury_m``.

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
    the run it was read from (length, worst level deviation); the worst
    judged float over it (metres); and its ``feet``."""

    gx: float
    gn: float
    run_m: float
    dev_m: float
    #: the run's own line at the body's point (the plane passes through 0)
    value_at_origin: float
    float_max_m: float
    #: ``(east, north, low, high)``: the ground at this point stands
    #: between ``low`` and ``high`` over the ground at the body's point
    #: (module doc, THE FEET)
    feet: tuple[tuple[float, float, float, float], ...] = ()

    @property
    def grade(self) -> float:
        return math.hypot(self.gx, self.gn)


class _Line(_t.NamedTuple):
    """A run's line: plan centre ``c`` and direction ``d``, level ``y0 + g
    * s`` at ``s`` along ``d`` from ``c``."""

    length: float
    g: float
    y0: float
    dev: float
    c: np.ndarray
    d: np.ndarray


def _fit(A: np.ndarray, tol: float) -> "_Line | None":
    """The line through the 3-D points ``A`` when every one lies within
    ``tol`` of it in plan and in level."""
    c = A[:, :2].mean(axis=0)
    _u, _s, vt = np.linalg.svd(A[:, :2] - c, full_matrices=False)
    d = vt[0]
    if np.abs((A[:, :2] - c) @ np.array([-d[1], d[0]])).max() > tol:
        return None
    s = (A[:, :2] - c) @ d
    if np.ptp(s) <= tol:
        return None
    g, y0 = np.polyfit(s, A[:, 2], 1)
    dev = float(np.abs(A[:, 2] - y0 - g * s).max())
    return None if dev > tol else _Line(float(np.ptp(s)), float(g), float(y0), dev, c, d)


def _runs(P: np.ndarray, gap: float, tol: float) -> _t.Iterator[tuple[int, int, _Line]]:
    """``(first, last, line)`` of each maximal straight chain of the ring's
    pieces ``P`` (indices modulo ``len(P)``: a chain may cross the ring's
    start)."""
    n = len(P)
    i = 0
    while i < n:
        j, best = i, None
        pts = [P[i, 0:3], P[i, 3:6]]
        while True:
            got = _fit(np.array(pts), tol)
            if got is None:
                break
            best = (i, j, got)
            a, b = P[j % n], P[(j + 1) % n]
            if j + 1 - i >= n or math.hypot(b[0] - a[3], b[1] - a[4]) > gap:
                break
            j += 1
            pts += [b[0:3], b[3:6]]
        if best is not None:
            yield best
        i = best[1] + 1 if best is not None else i + 1


def _ends(P: np.ndarray) -> np.ndarray:
    """Both ends of every piece: ``(e, n, y)``."""
    return np.r_[P[:, 0:3], P[:, 3:6]]


def seat_plane(rings: _t.Sequence[np.ndarray], *, gap_m: float, min_run_m: float,
               min_grade: float, max_grade: float, tol_m: float, bury_m: float
               ) -> "SeatPlane | None":
    """The seat plane (module doc) of the outline ``rings``' foot pieces,
    metres about the body's point; ``None`` where no run witnesses one, it
    is off the seat, or a wall would float over it."""
    best = None
    for k, P in enumerate(rings):
        for i, j, ln in _runs(P, gap_m, tol_m) if len(P) else ():
            if ln.length >= min_run_m and min_grade < abs(ln.g) <= max_grade and (
                    best is None or (ln.length, -ln.dev) > (best[3].length, -best[3].dev)):
                best = (k, i, j, ln)
    if best is None:
        return None
    k, i, j, ln = best
    v0 = ln.y0 + ln.g * float((-ln.c) @ ln.d)
    if abs(v0) > tol_m:
        return None
    gx, gn = ln.g * ln.d[0], ln.g * ln.d[1]
    judged = []
    for P in rings:
        own = np.abs(P[:, 5] - P[:, 2]) / np.maximum(np.hypot(P[:, 3] - P[:, 0], P[:, 4] - P[:, 1]),
                                                     1e-9)
        judged.append(_ends(P[(P[:, 6] > 0) & (own <= max_grade)]))
    walls = np.concatenate(judged) if judged else np.zeros((0, 3))
    over = walls[:, 2] - gx * walls[:, 0] - gn * walls[:, 1]
    fl = float(over.max()) if len(over) else 0.0
    if fl > tol_m:
        return None
    run = _ends(rings[k][np.arange(i, j + 1) % len(rings[k])])
    feet = {(float(e), float(n), float(y - tol_m), math.inf) for e, n, y in run}
    feet |= {(float(e), float(n), float(y - tol_m), float(y + bury_m) if y >= 0.0 else math.inf)
             for e, n, y in walls}
    return SeatPlane(gx, gn, ln.length, ln.dev, v0, fl, tuple(sorted(feet)))
