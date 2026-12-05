"""THE LINES OF A WALLED CUT, as the wall weld reads them (#2356;
``emit/wall_weld``): one true line and the places along it, the parts of HIGH a
rim goes onto, and LOW where a rim that stays stands in front of it."""
from __future__ import annotations

import math
import typing as _t
from itertools import pairwise

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import linemerge, unary_union

from ..model.frame import XY

__all__ = ["Line", "Outline", "rises_of", "short_of"]

#: how far behind LOW a rim that stays is read (a pavement's edge)
_FRONT_M = 2.0


class Line:
    """One true line and the edges' place on it."""

    def __init__(self, pts: _t.Sequence[XY], closed: bool):
        self.ls = LineString(pts)
        self.closed = closed
        self.length = float(self.ls.length)
        self.at = [0.0]
        for a, b in pairwise(pts):
            self.at.append(self.at[-1] + math.dist(a, b))
        self.corners = list(zip(self.at, pts, strict=True))[:-1 if closed else None]

    def place(self, p: XY, slack: float) -> float | None:
        """The place on the line of a point standing beside it, or ``None``
        when it stands more than ``slack`` past one of its ends."""
        u = float(self.ls.project(Point(p)))
        if self.closed or 0.0 < u < self.length:
            return u
        ends = self.ls.coords[:2] if u <= 0.0 else self.ls.coords[-1:-3:-1]
        (x0, y0), (x1, y1) = ends
        past = ((x0 - p[0]) * (x1 - x0) + (y0 - p[1]) * (y1 - y0)) / math.hypot(x1 - x0, y1 - y0)
        return u if past <= slack else None

    def nearest_end(self, p: XY) -> float:
        return 0.0 if float(self.ls.project(Point(p))) < self.length / 2.0 else self.length

    def ahead(self, u: float, v: float) -> float:
        """The signed way from ``u`` to ``v`` (the short way round a closed
        line)."""
        d = v - u
        if self.closed and abs(d) > self.length / 2.0:
            d -= math.copysign(self.length, d)
        return d

    def between(self, u: float, v: float, gap: float) -> list[XY]:
        """The line's own corners strictly between two places (``gap`` clear
        of either), in order from ``u``."""
        way = self.ahead(u, v)
        got = []
        for at, q in self.corners:
            d = self.ahead(u, at)
            if self.closed and d * way < 0.0:
                d += math.copysign(self.length, way)
            if gap < d * math.copysign(1.0, way) < abs(way) - gap:
                got.append((abs(d), q))
        return [q for _d, q in sorted(got)]

    def to_end(self, u: float, q: XY, gap: float) -> list[XY]:
        """The line's corners from ``u`` to its end nearest ``q``, the end
        with them; none on a closed line."""
        end = self.nearest_end(q)
        return [] if self.closed or abs(end - u) <= gap else [
            *self.between(u, end, gap), self.point(end)]

    def point(self, u: float) -> XY:
        p = self.ls.interpolate(u)
        return (p.x, p.y)


class _Rise(_t.NamedTuple):
    """A part of stretch ``k`` along which its rim goes onto ``high``."""

    t0: float
    t1: float
    closed: bool
    high: _t.Sequence[XY]
    k: int


def rises_of(face, k: int) -> list[_Rise]:
    whole = [_Rise(face.t0, face.t1, face.closed, face.high, k)]
    if face.flush is None or (len(face.flush) == 1
                              and tuple(face.flush[0][2]) == tuple(face.high)):
        return whole
    return [_Rise(t0, t1, False, line, k) for t0, t1, line in face.flush]


def short_of(face, front: _t.Sequence[LineString], gap: float) -> "Line | None":
    """LOW of the stretch, ``gap`` short of the rim edges ``front`` where those
    stand in front of it, or ``None`` where none does (:meth:`_Weld._in_front`)."""
    own = LineString(face.low)
    if not front or face.closed:
        return None
    cut = own.buffer(_FRONT_M, single_sided=True, join_style="mitre")      # (the cut's side)
    seen = unary_union(front).intersection(cut.union(own.buffer(gap)))
    seen = [g for g in getattr(seen, "geoms", [seen]) if g.geom_type == "LineString"]
    if not seen:
        return None
    # what the rim and all behind it, to LOW, take off the cut's side
    def foot(q) -> XY:
        return tuple(own.interpolate(own.project(Point(q))).coords[0])
    taken = unary_union([q.buffer(gap, cap_style="square", join_style="mitre") for q in seen] + [
        Polygon([*q.coords, *(foot(c) for c in reversed(q.coords))]).buffer(0.0) for q in seen])
    left = cut.difference(taken)
    left = max(getattr(left, "geoms", [left]), key=lambda g: g.area)
    edge = left.exterior.difference(cut.exterior.difference(own.buffer(1e-6)).buffer(1e-6))
    edge = linemerge(edge) if edge.geom_type != "LineString" else edge
    edge = max(getattr(edge, "geoms", [edge]), key=lambda g: g.length)
    if edge.length < 2.0 * gap or edge.hausdorff_distance(own) <= 1e-6:
        return None
    pts = list(edge.coords)
    if own.project(Point(pts[0])) > own.project(Point(pts[-1])):
        pts.reverse()
    return Line(tuple(LineString(pts).simplify(gap / 4.0).coords), False)


class Outline:
    """A cut's outline with its walled stretches."""

    def __init__(self, outline: _t.Sequence[XY], faces: _t.Sequence):
        self.ring = LineString([*outline, outline[0]])
        self.length = float(self.ring.length)
        self.faces = faces

    def face_at(self, p: XY) -> tuple[int | None, XY]:
        """The stretch the outline's nearest point to ``p`` stands on (``None``:
        no face), and that point."""
        t = float(self.ring.project(Point(p)))
        q = self.ring.interpolate(t)
        for k, f in enumerate(self.faces):
            if f.closed or (f.t0 <= t <= f.t1 if f.t0 <= f.t1 else t >= f.t0 or t <= f.t1):
                return k, (q.x, q.y)
        return None, (q.x, q.y)
