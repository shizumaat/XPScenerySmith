"""THE RETAINING WALL BETWEEN A UNIT'S TWO FLOORS (#2279; owner
2026-11-29T15:48Z on PHLI: "The whole airside level runs straight up to the
retaining wall, which runs in a straight line … Everything north-west of
that wall is one level up, the objects there all sit flat on the ground
terrain at that upper level. No tunnels and no trenches").

A unit standing on two floors (``airport/unit_storey.upper_storeys``) whose
pack DRAWS the wall that holds the upper floor's ground up states where one
level ends and the other begins; without one the level change is the
storeys' own edge (``classify/storey_edge._floor``, RULINGS 2026-11-25i).

THE WALL (:func:`level_wall`): the unit's WALL-CLASS components
(``airport/wall_class``: thin, tall, long) standing on its airside floor
and rising a storey (``[building_pad] low_level_min_step_m``) or more over
it.  Pieces at least ``retaining_wall_min_length_m`` long on ONE STRAIGHT
LINE (within ``retaining_wall_max_width_m``) are one wall, running straight
between its farthest ends; the longest such line is read.  It divides the
unit only where it spans at least :data:`SPAN_SHARE` of the unit's plan
along itself, the upper storey stands on one side of it with a pad's worth
of plan, and what the unit stands on its airside floor beyond the line (the
niche of a wall) is less than that -- a wall inside a building, or with the
airside floor on both sides, divides nothing.

MEASURED PHLI (``dsf:obj7665`` ``terminal-stones.obj``): two pieces 28 m
long, 4.85 m over the floor, 300 m apart and collinear within 0.2 m, on the
owner's line within 1.2 m; every column of the airside floor stands 6 m or
more on its airside, everything past it at +4.0 m or higher but two wall
niches (9 m2).  Nothing here names a pack or an airport."""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from ..model.frame import rotated_rectangle

__all__ = ["SPAN_SHARE", "level_wall"]

#: the share of a unit's plan (along the wall) its wall spans to divide it
SPAN_SHARE = 0.5


@_dc.dataclass(frozen=True)
class _LevelWall:
    """A unit's retaining wall: a point ``o`` on its AIRSIDE FACE, its unit
    direction ``d``, the unit normal ``n`` toward the upper level, its
    ``thick``ness, and the plans on either side: ``floor``, the airside
    floor (the hull of every solid part of the unit, up to the wall), and
    ``level``, the hull of those past it."""

    o: tuple
    d: tuple
    n: tuple
    thick: float
    floor: _t.Any = None
    level: _t.Any = None

    def floor_side(self, g) -> _t.Any:
        """The part of ``g`` on the wall's airside (its face included)."""
        x0, y0, x1, y1 = g.bounds
        r = 2.0 * (math.hypot(x1 - x0, y1 - y0)
                   + math.hypot(self.o[0] - x0, self.o[1] - y0)) + 1.0
        (ox, oy), (dx, dy), (nx, ny) = self.o, self.d, self.n
        a, b = (ox - r * dx, oy - r * dy), (ox + r * dx, oy + r * dy)
        return g.intersection(Polygon([a, b, (b[0] - r * nx, b[1] - r * ny),
                                       (a[0] - r * nx, a[1] - r * ny)]))


def _axis(g) -> "tuple[tuple, tuple, float, float] | None":
    """``(end, end, length, width)`` of a piece's long axis."""
    box = rotated_rectangle(g)
    c = list(box.exterior.coords) if box.geom_type == "Polygon" else []
    if len(c) < 4:
        return None
    e = sorted((LineString([c[k], c[k + 1]]).length, k) for k in range(2))
    (w, i), (ln, _j) = e
    m = [((c[k][0] + c[k + 1][0]) / 2.0, (c[k][1] + c[k + 1][1]) / 2.0) for k in (i, i + 2)]
    return m[0], m[1], ln, w


def _pieces(storey, unit, airport, law, cfg) -> list:
    """The axes of the unit's wall-class pieces standing on its airside
    floor and a storey tall (module docstring)."""
    from .split_level import BAND_M
    from .wall_class import wall_class_components
    step = float(law.tables.structures.building_pad.low_level_min_step_m)
    mine = {id(m) for m in unit.members}
    t = float(storey.floor_y)
    out = []
    for w in wall_class_components(airport, cfg):
        if w.member is None or id(w.member) not in mine or w.top_y is None:
            continue
        if abs(w.top_y - w.height_m - t) > BAND_M or w.top_y < t + step:
            continue
        out += [a for g in w.pieces if (a := _axis(g)) is not None
                and a[2] >= float(cfg.retaining_wall_min_length_m)]
    return out


def _straight(axes: list, tol: float) -> list:
    """The pieces of the longest straight line (module docstring)."""
    best: list = []
    for a in axes:
        ln = math.dist(a[0], a[1])
        dx, dy = (a[1][0] - a[0][0]) / ln, (a[1][1] - a[0][1]) / ln

        def off(p, o=a[0], dx=dx, dy=dy):
            return abs((p[0] - o[0]) * dy - (p[1] - o[1]) * dx)
        on = [b for b in axes if off(b[0]) <= tol and off(b[1]) <= tol]
        # the line through its own farthest ends (a short piece's axis
        # leans): the pieces on THAT line
        ends = [p for b in on for p in b[:2]]
        p, q = max(((p, q) for p in ends for q in ends), key=lambda t: math.dist(*t))
        on = [b for b in on if all(LineString([p, q]).distance(shapely.Point(e)) <= tol
                                   for e in b[:2])]
        if sum(b[2] for b in on) > sum(b[2] for b in best) + 1e-9:
            best = on
    return best


def level_wall(storey, airport, law, cfg) -> "_LevelWall | None":
    """The retaining wall between the two floors of ``storey``'s unit
    (module docstring), or ``None``.  ``cfg``: the ``[service]`` rules the
    wall-class reader takes."""
    from .unit_storey import _solid, part_footprint
    unit = airport.partition.units[storey.unit]
    axes = _straight(_pieces(storey, unit, airport, law, cfg),
                     float(cfg.retaining_wall_max_width_m))
    if not axes:
        return None
    ends = [p for a in axes for p in a[:2]]
    p, q = max(((p, q) for p in ends for q in ends), key=lambda t: math.dist(*t))
    ln = math.dist(p, q)
    d = ((q[0] - p[0]) / ln, (q[1] - p[1]) / ln)
    along = [x * d[0] + y * d[1] for x, y in shapely.get_coordinates(storey.footprint)]
    if ln < SPAN_SHARE * (max(along) - min(along)):
        return None
    to_xy = airport.frame.entry()
    step = float(law.tables.structures.building_pad.low_level_min_step_m)
    pmin = float(law.tables.structures.building_pad.min_area_m2)
    low = unary_union([g for m in unit.members for pt in m.parts
                       if getattr(pt, "feet", ()) and not getattr(pt, "scatter", False)
                       and pt.base_y < storey.floor_y + step
                       and (g := part_footprint(pt, to_xy)) is not None])
    half = 0.5 * max(a[3] for a in axes)
    for s in (1.0, -1.0):
        n = (-s * d[1], s * d[0])
        w = _LevelWall((p[0] - half * n[0], p[1] - half * n[1]), d, n, 2.0 * half)
        beyond = _beyond(w, low)
        up = storey.footprint.difference(w.floor_side(storey.footprint))
        if beyond < min(pmin, low.area) and up.area >= pmin:
            solid = unary_union([g for pt in _solid(unit)
                                 if (g := part_footprint(pt, to_xy)) is not None])
            return _dc.replace(w, floor=w.floor_side(solid.convex_hull),
                               level=solid.difference(w.floor_side(solid)).convex_hull)
    return None


def _beyond(w: _LevelWall, low) -> float:
    """The area of ``low`` past the wall (its own thickness is its own)."""
    if low.is_empty:
        return 0.0
    back = _dc.replace(w, o=(w.o[0] + w.thick * w.n[0], w.o[1] + w.thick * w.n[1]))
    return low.area - back.floor_side(low).area
