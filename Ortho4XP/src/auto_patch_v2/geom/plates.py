"""A pack object's level plates as triangles ``((x, y, z) x 3, ...)`` in the
airport frame (RULINGS 2026-11-30h: the back of a tunnel mouth,
``airport/hung_face``): their plan and their top at a plan point."""
from __future__ import annotations

import numpy as np
import shapely
from shapely.geometry import Point, Polygon
from shapely.ops import nearest_points

__all__ = ["plates_plan", "plates_z"]


def plates_plan(plates):
    """The plates' plan union."""
    return shapely.union_all(np.array([Polygon([p[:2] for p in t]).buffer(1e-3)
                                       for t in plates], dtype=object))


def plates_z(plates, xy) -> "float | None":
    """The plates' top at plan point ``xy``: the highest plate standing over
    it, else the nearest plate's at its nearest point; ``None`` with none."""
    p = Point(xy)
    best = None
    for t in plates:
        g = Polygon([q[:2] for q in t])
        q = nearest_points(g, p)[0]
        d = round(p.distance(q), 2)
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = t
        det = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(det) < 1e-9:
            continue
        b = ((q.x - x0) * (y2 - y0) - (x2 - x0) * (q.y - y0)) / det
        c = ((x1 - x0) * (q.y - y0) - (q.x - x0) * (y1 - y0)) / det
        z = z0 + b * (z1 - z0) + c * (z2 - z0)
        if best is None or (d, -z) < best:
            best = (d, -z)
    return None if best is None else -best[1]
