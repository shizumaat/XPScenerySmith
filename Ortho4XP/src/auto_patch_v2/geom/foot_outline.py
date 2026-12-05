"""THE FOOT OUTLINE OF A BODY, READ FROM ITS OWN EDGES (issue #2274; owner
RULINGS 2026-12-01h (4); spec
``.harness/findings/tffj-slope-20261201/SPEC-apron.md`` section C): where a
pack body's low solid meets its outside, and how high its lowest edge stands
there, with no grid.

1. THE OUTLINE: the static solid triangles reaching within ``storey_m`` of
   ``y = 0`` (the low solid), projected to plan and unioned exactly; a
   wall's zero-area projection enters as its longest edge, :data:`WALL_PLAN_M`
   wide.  Its exterior rings at least ``min_area_m2`` inside are the
   outline; a court's or a hall's inner edge is in none.
2. THE FOOT PROFILE: the mesh edges of the low solid whose two ends and
   midpoint lie on a ring (within ``tol_m``), located along it; per ring,
   between consecutive breakpoints, the LOWEST of them (exact, piecewise
   linear).  A piece is WALLED when a non-flat triangle on its edge rises
   ``wall_m`` or more over it; a floor's or a slab's edge is not.

Each piece is ``(e0, n0, y0, e1, n1, y1, walled)`` in the body's authored
frame (east, north, up), in ring order: ``geom/seat_plane`` reads them.
Pure numpy and shapely; every number is the caller's law key.  Nothing here
names a pack, an object or an airport."""
from __future__ import annotations

import numpy as np

__all__ = ["foot_rings"]

#: a wall's width in plan, metres: it has none, and the union needs one; a
#: centimetre, under any law tolerance the outline is read at
_WALL_PLAN_M = 0.01

#: the union's snapping grid, metres (an OBJ8 vertex's own precision)
_GRID_M = 0.001


def _plan_union(T: np.ndarray):
    """The exact plan union of the triangles ``T`` (``(k, 3, 3)``)."""
    import shapely
    from shapely.geometry import LineString, Polygon
    a, b, c = T[:, 0, :2], T[:, 1, :2], T[:, 2, :2]
    area = 0.5 * np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1])
                        - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))
    wide = area > _WALL_PLAN_M * _GRID_M
    parts = [Polygon(t[:, :2]) for t in T[wide]]
    for t in T[~wide]:
        p = t[:, :2]
        d = np.hypot(*(p - np.roll(p, -1, axis=0)).T)
        i = int(np.argmax(d))
        if d[i] > _GRID_M:
            parts.append(LineString([p[i], p[(i + 1) % 3]]).buffer(
                0.5 * _WALL_PLAN_M, cap_style="flat"))
    if not parts:
        return None
    return shapely.union_all(shapely.make_valid(np.array(parts, dtype=object)),
                             grid_size=_GRID_M)


def _edges(T: np.ndarray, flat: np.ndarray, tol: float):
    """Every edge of the triangles ``T`` longer than ``tol`` in plan, with
    its own triangle's top and flatness."""
    E = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    top = np.tile(T[:, :, 2].max(axis=1), 3)
    fl = np.tile(flat, 3)
    keep = np.hypot(*(E[:, 1, :2] - E[:, 0, :2]).T) > tol
    return E[keep], top[keep], fl[keep]


def _on_ring(ring, E, top, fl, tol: float):
    """The edges lying on ``ring`` as intervals ``(a, b, ya, yb, top, flat)``
    of its arc length, ``a <= b``; an edge across the ring's start is cut
    there in two."""
    import shapely
    L = ring.length
    p0, p1 = shapely.points(E[:, 0, :2]), shapely.points(E[:, 1, :2])
    pm = shapely.points(0.5 * (E[:, 0, :2] + E[:, 1, :2]))
    on = np.ones(len(E), dtype=bool)
    for p in (p0, p1, pm):
        on &= shapely.distance(ring, p) <= tol
    s0, s1 = shapely.line_locate_point(ring, p0[on]), shapely.line_locate_point(ring, p1[on])
    y0, y1, top, fl = E[on, 0, 2], E[on, 1, 2], top[on], fl[on]
    sw = s1 < s0
    a, b = np.where(sw, s1, s0), np.where(sw, s0, s1)
    ya, yb = np.where(sw, y1, y0), np.where(sw, y0, y1)
    w = (b - a) > 0.5 * L
    ym = yb[w] + (L - b[w]) / np.maximum(L - b[w] + a[w], 1e-12) * (ya[w] - yb[w])
    return (np.r_[a[~w], b[w], np.zeros(w.sum())], np.r_[b[~w], np.full(w.sum(), L), a[w]],
            np.r_[ya[~w], yb[w], ym], np.r_[yb[~w], ym, ya[w]],
            np.r_[top[~w], top[w], top[w]], np.r_[fl[~w], fl[w], fl[w]])


def _lowest(ring, a, b, ya, yb, top, fl, wall_m: float) -> np.ndarray:
    """The lower envelope of the intervals, breakpoint to breakpoint, as
    pieces (module doc)."""
    import shapely
    u = np.unique(np.round(np.r_[a, b], 6))
    out = []
    for u0, u1 in zip(u[:-1], u[1:], strict=True):
        m = 0.5 * (u0 + u1)
        hit = np.flatnonzero((a <= m) & (b >= m))
        if not len(hit) or u1 - u0 <= _GRID_M:
            continue
        span = np.maximum(b[hit] - a[hit], 1e-12)

        def at(s, hit=hit, span=span):
            return ya[hit] + (s - a[hit]) / span * (yb[hit] - ya[hit])
        ym = at(m)
        k = int(np.argmin(ym))
        low = np.abs(ym - ym[k]) <= _GRID_M
        walled = bool(np.any(low & ~fl[hit] & (top[hit] - ym >= wall_m)))
        out.append((u0, u1, float(at(u0)[k]), float(at(u1)[k]), walled))
    if not out:
        return np.zeros((0, 7))
    P = np.array(out, dtype=float)
    xy0 = shapely.get_coordinates(shapely.line_interpolate_point(ring, P[:, 0]))
    xy1 = shapely.get_coordinates(shapely.line_interpolate_point(ring, P[:, 1]))
    return np.c_[xy0, P[:, 2], xy1, P[:, 3], P[:, 4]]


def foot_rings(tri: np.ndarray, flat: np.ndarray, *, storey_m: float, min_area_m2: float,
               tol_m: float, wall_m: float) -> list[tuple[tuple, np.ndarray]]:
    """``[(ring as (east, north) points, its foot pieces)]`` of the
    triangles ``tri`` (``(k, 3, 3)``, east / north / up about the body's
    point), ``flat`` marking the floors (module doc)."""
    from shapely.geometry import Polygon
    low = tri[:, :, 2].min(axis=1) <= storey_m
    T, F = tri[low], flat[low]
    U = _plan_union(T) if len(T) else None
    if U is None:
        return []
    E, top, fl = _edges(T, F, tol_m)
    out = []
    for g in getattr(U, "geoms", (U,)):
        if g.geom_type != "Polygon" or Polygon(g.exterior).area < min_area_m2:
            continue
        ring = g.exterior
        pieces = _lowest(ring, *_on_ring(ring, E, top, fl, tol_m), wall_m)
        out.append((tuple((float(x), float(y)) for x, y in ring.coords[:-1]), pieces))
    return out
