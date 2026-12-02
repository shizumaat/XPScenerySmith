"""A WELDED RIM YIELDS OUTWARD OFF ITS OWN FLOOR (#2356; OTHH dock basins,
RULINGS 2026-12-01b: "where the wall is thinner than the DSF can hold, the
inside wins").

Where a cut's wall is thinner than the DSF tells LOW from HIGH (a 0.1 m dock
wall), the weld puts a floor vertex onto LOW and the rim onto HIGH, and the
floor vertex ends ON a segment of the rim, not one of its vertices.  The mesher
then splits the rim's constrained segment there and the floor vertex is drawn
at the rim's height (OTHH basin 7: patch -0.74 m, drawn 3.96 m).  The floor
stays on its line -- moved, it stood in front of the face (a ``wall_face_step``
row each, lwall6) -- and the RIM yields: a vertex is inserted on the segment
abreast of the floor vertex, a DSF cell diagonal outward (away from the floor),
at the segment's own height.  Nothing moves but the rim, and it moves out."""
from __future__ import annotations

import typing as _t

from shapely.geometry import LineString, Point, Polygon

__all__ = ["RimOffFloor"]

_Key = tuple[str, int]


class RimOffFloor:
    """The method of ``emit/wall_weld._Weld`` that takes a welded rim's
    segments off the floor vertices standing on them."""

    def _rim_off_floor(self) -> None:
        for floor_ref, _wall_ref, fids, bids, _lines in self.welded:
            floors = [k for k in self.seqs if k[0] != "break" and k[1] in set(fids)]
            rims = [("break", b) for b in bids if ("break", b) in self.seqs]
            on_rim = {i for k in rims for i in self.seqs[k]}
            low = sorted({i for k in floors for i in self.seqs[k]} - on_rim)
            if not floors or not rims or not low:
                continue
            plans = {k: Polygon([self.xy(i) for i in self.seqs[k]]).buffer(0.0)
                     for k in floors if len(self.seqs[k]) > 2}
            for key in rims:
                for a, b in self.closed_edges(key):
                    self._off_segment(floor_ref, a, b, low, plans)

    def _off_segment(self, name: str, a: int, b: int, low: _t.Sequence[int],
                     plans: _t.Mapping[_Key, Polygon]) -> None:
        """The rim segment ``a``-``b`` bent a cell outward abreast of every
        floor vertex of ``low`` standing on it (within a cell, off its ends)."""
        line = LineString([self.xy(a), self.xy(b)])
        size = line.length
        if size <= 2.0 * self.s:
            return
        (ax, ay), (bx, by) = line.coords
        n = (-(by - ay) / size, (bx - ax) / size)
        at = []
        for i in low:
            p = Point(self.xy(i))
            if line.distance(p) >= self.s:
                continue
            u = float(line.project(p))
            if not self.s < u < size - self.s:
                continue                # (beside a rim vertex: no segment of it)
            q = line.interpolate(u)
            own = [g for k, g in plans.items() if i in self.seqs[k]]
            out = next((sg for sg in (1.0, -1.0) if not any(
                g.contains(Point(q.x + sg * n[0] * self.s, q.y + sg * n[1] * self.s))
                for g in own)), None)
            if out is not None:
                at.append((u, (q.x + out * n[0] * self.s, q.y + out * n[1] * self.s)))
        if at:
            before = self.rep.inserted
            self._put(name, "rim", a, b, [p for _u, p in sorted(at)])
            self.rep.off_floor += self.rep.inserted - before
