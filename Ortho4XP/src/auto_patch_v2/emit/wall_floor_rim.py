"""A WELDED FLOOR NEVER STANDS ON ITS OWN RIM (#2356; OTHH basin:7, 2026-12-02).

Where a cut's wall is thinner than the DSF can tell LOW from HIGH (a 0.1 m
dock wall), the weld puts a floor vertex onto LOW and the rim onto HIGH, and the
floor vertex ends on a SEGMENT of the rim (within a DSF cell, not one of its
vertices).  The mesher then splits the rim's constrained segment at that vertex
and gives it the rim's value (``O4_Mesh_Utils.patch_segment_split_values``): the
floor is drawn at the rim's height there, 4.7 m over the patch at OTHH.  Such a
vertex goes back into its own floor, square to that segment, to a DSF cell
diagonal off it: the whole drop stays inside the wall (RULINGS 2026-12-01b;
where the wall is thinner than the DSF holds, the inside wins)."""
from __future__ import annotations

import typing as _t

from shapely.geometry import LineString, Point, Polygon

__all__ = ["FloorOffRim"]

_Key = tuple[str, int]


class FloorOffRim:
    """The method of ``emit/wall_weld._Weld`` that keeps a welded floor's
    vertices off its own rim's segments."""

    def _off_own_rim(self) -> None:
        for _floor_ref, _wall_ref, fids, bids, _lines in self.welded:
            floors = [k for k in self.seqs if k[0] != "break" and k[1] in set(fids)]
            rims = [("break", b) for b in bids if ("break", b) in self.seqs]
            on_rim = {i for k in rims for i in self.seqs[k]}
            segs = [(a, b) for k in rims for a, b in self.closed_edges(k) if a != b]
            if not floors or not segs:
                continue
            for i in sorted({i for k in floors for i in self.seqs[k]} - on_rim):
                self._off_segments(i, segs, floors)

    def _off_segments(self, i: int, segs: _t.Sequence[tuple[int, int]],
                      floors: _t.Sequence[_Key]) -> None:
        """Vertex ``i`` a cell diagonal off every rim segment it stands on,
        into the floor that carries it (none where no side is its floor's)."""
        for a, b in segs:
            p, line = Point(self.xy(i)), LineString([self.xy(a), self.xy(b)])
            if line.length <= 0.0 or line.distance(p) >= self.s:
                continue
            q = line.interpolate(line.project(p))
            (ax, ay), (bx, by) = line.coords
            n = (-(by - ay) / line.length, (bx - ax) / line.length)
            own = [Polygon([self.xy(j) for j in self.seqs[k]]).buffer(0.0) for k in floors
                   if i in self.seqs[k] and len(self.seqs[k]) > 2]
            for sign in (1.0, -1.0):
                to = (q.x + sign * n[0] * self.s, q.y + sign * n[1] * self.s)
                if any(g.contains(Point(to)) for g in own):
                    self.moved[i] = to
                    self.rep.off_rim += 1
                    break
