"""THE RINGS OF A WALLED CUT THAT IS NO BASIN (#2356 L4; spec
``wall-cut-20261201.md`` section 9), the part of the wall weld
(``emit/wall_weld``) that a pit's, a dock's or a tunnel's rings need: what of
the planar map's own jogs goes when a ring is put on its line, how far a rim
goes where a pavement's edge stands in its way, and the published parts of
HIGH.  A vertex a pavement's, a road's or a pad's ring carries is never moved
and never taken out; one is taken out only where every ring that carries it
runs on without it."""
from __future__ import annotations

import math
import typing as _t
from itertools import pairwise

from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

from ..model.frame import XY
from .wall_line import Line, Outline

__all__ = ["RingJogs"]

_Key = tuple[str, int]


class RingJogs:
    """The methods of ``emit/wall_weld._Weld`` for a walled cut's rings."""

    def _remove(self, i: int, beside: int) -> None:
        """``i`` goes; what was published at it is ``beside``'s from now on."""
        self.gone[i] = beside
        for k in self.carriers.pop(i):
            self.seqs[k] = [j for j in self.seqs[k] if j != i]
        self.moved.pop(i, None)
        self.held.pop(i, None)
        self.at.pop(i, None)
        self.rep.dropped += 1

    def _cut_short(self, key: _Key, j: int, along: dict) -> None:
        """``seqs[key][j]`` goes; its two edges are one."""
        ids = self.seqs[key]
        a, i, b = ids[j - 1], ids[j], ids[(j + 1) % len(ids)]
        ks = [*along.pop((a, i), ()), *along.pop((i, b), ())]
        if ks:
            along[a, b] = list(dict.fromkeys(ks))
        self._remove(i, a)

    def _off_others(self, name: str, keys: _t.Sequence[_Key], place: dict, before: dict) -> None:
        """No vertex the weld moved or put in stands beside an edge of another
        ring, nearer than ``s`` and not on it (the mesh fills such a gap with
        slivers): what was put in goes, a move is taken back, each named."""
        mine = {i for k in keys for i in self.seqs[k]
                if i in place or any(i in new for new in self.extra.values())}
        if not mine:
            return
        box = LineString([*(self.xy(i) for i in mine), self.xy(next(iter(mine)))]).buffer(1.0)
        x0, y0, x1, y1 = box.bounds
        edges, lines = [], []
        for k in self.seqs:
            for e in self.closed_edges(k):
                (ax, ay), (bx, by) = map(self.xy, e)
                if max(ax, bx) >= x0 and min(ax, bx) <= x1 and max(ay, by) >= y0 \
                        and min(ay, by) <= y1:
                    edges.append(e)
                    lines.append(LineString([(ax, ay), (bx, by)]))
        tree = STRtree(lines)
        bad = set()
        for i in mine:
            p = Point(self.xy(i))
            if any(i not in edges[int(h)] and 1e-6 < lines[int(h)].distance(p)
                   for h in tree.query(p, predicate="dwithin", distance=0.5 * self.s)):
                bad.add(i)
        # ...nor an edge of it beside another ring's vertex
        ours = {e for k in keys for e in self.closed_edges(k) if mine & set(e)}
        others = sorted({i for e in edges for i in e} - {i for e in ours for i in e})
        points = STRtree([Point(self.xy(i)) for i in others])
        for a, b in sorted(ours):
            edge = LineString([self.xy(a), self.xy(b)])
            if any(edge.distance(points.geometries[int(h)]) > 1e-6
                   for h in points.query(edge, predicate="dwithin", distance=0.5 * self.s)):
                bad |= {a, b} & mine
        for e in [e for e, new in self.extra.items() if bad & set(new)]:
            self._take_out(name, e)
        self._undo(name, sorted(bad & set(place)), place, before)

    def _own(self, ids: _t.Sequence[int], j: int, run: _t.Collection[int] = ()) -> bool:
        """Is the vertex ``ids[j]`` the ring's alone -- or, in a walled cut, do
        all the rings that carry it run by it between the same two others?"""
        if len(self.carriers[ids[j]]) == 1:
            return not run or len(ids) - len(run) >= 4
        if not self.walled or not 0 < j < len(ids) - 1 or self.carriers[ids[j]] & self.fixed:
            return False
        ends = {ids[j - 1], ids[j + 1]}
        if run and any(self.seqs[k].count(ids[j]) != 1 or len(self.seqs[k]) - len(run) < 4
                       for k in self.carriers[ids[j]]):
            return False
        return all({x for e in self.closed_edges(k) if ids[j] in e for x in e} - {ids[j]} == ends
                   and self.seqs[k].count(ids[j]) == 1 and len(self.seqs[k]) > 4
                   for k in self.carriers[ids[j]])

    def _bridge(self, key: _Key, place: dict, along: dict, lows: _t.Sequence[Line]) -> None:
        """What a ring of a walled cut has between two vertices on one line,
        abreast of it (a rim: in front of one of ``lows``, or nearer it than
        HIGH), is a lattice's jog: the line runs on there."""
        k = 0
        while k < len(self.seqs[key]):
            ids = self.seqs[key]
            n, j = len(ids), k + 1
            while j < n and ids[j] not in place and ids[j] not in self.held:
                j += 1
            run, a, b = ids[k + 1:j], ids[k], ids[j] if j < n else None
            way = self._way(place, a, b) if run and b is not None and a in place else None
            if way and all(self._abreast(place, a, way, i) for i in run) \
                    and (all(self._nearer_low(place, a, i, lows) for i in run)
                         if lows else self._fills(ids, run)) \
                    and all(self._own(ids, k + 1 + q, tuple(run)) for q in range(len(run))):
                ks = [x for e in pairwise(ids[k:j + 1]) for x in along.pop(e, ())]
                along[a, b] = list(dict.fromkeys(ks or self.line_of(place, a)))
                for i in run:
                    self._remove(i, a)
            k += 1

    def _nearer_low(self, place: dict, a: int, i: int, lows: _t.Sequence[Line]) -> bool:
        p = self.xy(i)
        high = (self.at.get(a) or place[a][1:])[0].ls.distance(Point(p))
        return any(self._before(m, p) or m.ls.distance(Point(p)) < high for m in lows)

    def _fills(self, ids: _t.Sequence[int], run: _t.Sequence[int]) -> bool:
        """Is the floor ring ``ids`` the larger without ``run``?"""
        left = [i for i in ids if i not in run]
        return len(left) >= 4 and Polygon([self.xy(i) for i in left]).area > Polygon(
            [self.xy(i) for i in ids]).area

    def line_of(self, place: dict, i: int) -> list[int]:
        line = (self.at.get(i) or place[i][1:])[0]
        return [k for (_kind, k), m in self.lines.items() if m is line]

    def _abreast(self, place: dict, a: int, way: float, i: int) -> bool:
        line, u = self.at.get(a) or place[a][1:]
        at = line.place(self.xy(i), 2.0 * self.ring_floor)
        return at is not None and math.dist(line.point(at), self.xy(i)) <= self.reach \
            and -self.grid <= line.ahead(u, at) * math.copysign(1.0, way) <= abs(way) + self.grid

    def _without_jogs(self, name: str, rims: _t.Sequence[_Key], back: _t.Mapping, along: dict,
                      lows: _t.Sequence[Line]) -> None:
        """A rim vertex whose move would fold a ring, left in front of LOW, goes
        where the ring runs on without it; every other stays, and no line runs
        on to or from it."""
        for i, at in back.items():
            key = next((k for k in rims if i in self.seqs[k]), None)
            if key is not None and self._own(self.seqs[key], j := self.seqs[key].index(i)) \
                    and any(self._before(low, self.xy(i)) for low in lows):
                self._cut_short(key, j, along)
                lat, lon = self.ll[i]
                self.rep.refused.remove(f"{name} rim {lat:.7f},{lon:.7f}")
            else:
                self.held[i] = at
                if at[0] == "rim" and any(
                        self._before(low, self.xy(i))
                        or low.ls.distance(Point(self.xy(i))) < 2.0 * self.s for low in lows):
                    self.stay.add(i)

    def _one_by_one(self, name: str, refused: dict, place: dict) -> dict:
        """What of ``refused`` (all the moves of a ring that folds under them
        together) folds none by itself after all is put back."""
        left, more = dict(refused), True
        while more:
            more = False
            for i, at in list(left.items()):
                was = self.moved.get(i)
                self.moved[i] = at[1].point(at[2])
                if all(self._simple(self.seqs[k], k) for k in self.carriers[i]):
                    place[i] = left.pop(i)
                    lat, lon = self.ll[i]
                    self.rep.refused.remove(f"{name} {at[0]} {lat:.7f},{lon:.7f}")
                    more = True
                elif was is None:
                    self.moved.pop(i)
                else:
                    self.moved[i] = was
        return left

    def _drop_past(self, key: _Key, place: dict, along: dict, lows: _t.Sequence[Line]) -> None:
        """A rim's jog round the end of its line, in front of LOW, goes."""
        for step in (1, -1):
            k = 0 if step > 0 else len(self.seqs[key]) - 1
            while 0 <= k < len(self.seqs[key]):
                ids, j = self.seqs[key], k + step
                if ids[k] in place and 0 < j < len(ids) - 1 and ids[j] not in place \
                        and ids[j] not in self.held and self._own(ids, j) \
                        and any(self._before(low, self.xy(ids[j])) for low in lows):
                    self._cut_short(key, j, along)
                    k -= step < 0
                else:
                    k += step

    def _before(self, low: Line, p: XY) -> bool:
        """Does ``p`` stand on the cut's side of LOW (the wall is on its right),
        no further past its end than the lattice's step?"""
        u = low.place(p, self.grid)
        if low.closed or u is None or low.length <= 0.0:
            return False
        (x0, y0), (x1, y1) = (low.point(q) for q in (
            max(0.0, u - self.grid), min(low.length, u + self.grid)))
        size = math.hypot(x1 - x0, y1 - y0) or 1.0
        off = ((x1 - x0) * (p[1] - y0) - (y1 - y0) * (p[0] - x0)) / size
        return self.s <= off <= self.reach

    def _joints(self, floors: _t.Sequence[_Key], rims: _t.Sequence[_Key], lines: _t.Mapping,
                place: dict) -> None:
        """Where two cuts meet (a bore under a deck and the one beyond it) the
        vertex their floors share just past the end of a line, and the rim's
        next to it, go to that end: the other cut's line starts there."""
        role = {f.id: f.role for f in self.surface.faces}
        done: set[int] = set()

        def to_end(kind: str, i: int) -> None:
            p, best = self.xy(i), None
            for (of, _k), line in lines.items():
                u = line.place(p, 2.0 * self.ring_floor) if of == kind else None
                if u is None or line.closed or self.ring_floor < u < line.length - self.ring_floor:
                    continue
                way = math.dist(line.point(line.nearest_end(p)), p)
                if way <= self.reach and (best is None or way < best[0]):
                    best = (way, line, line.nearest_end(p))
            if best is None or any(place[j][1] is best[1] and place[j][2] == best[2]
                                   for j in done):
                return
            _way, line, end = best
            for j, (of, m, u) in list(place.items()):
                if m is line and abs(u - end) < self.grid:
                    place[j] = (of, m, abs(end - self.grid))
            place[i] = (kind, line, end)
            done.add(i)

        def free(i: int) -> bool:
            return i not in place and i not in self.held and not self.carriers[i] & self.fixed
        for i in sorted({i for k in floors for i in self.seqs[k] if free(i)}):
            if any(k not in floors and k[0] == "ring" and role[k[1]] in (
                    "tunnel_ramp", "tunnel_trench") for k in self.carriers[i]):
                to_end("floor", i)
        for key in rims:
            ids = self.seqs[key]
            for end, i in ((ids[0], ids[1]), (ids[-1], ids[-2])):
                if end in done and free(i):
                    to_end("rim", i)

    def _side_by_side(self, rims: _t.Sequence[_Key], place: dict) -> None:
        """Rim vertices of a walled cut abreast of one place of their line stand
        ``2 s`` apart on it, in their rim's own order."""
        at: dict[tuple[int, float], list[int]] = {}
        for i, (kind, line, u) in place.items():
            if kind == "rim" and i not in self.at:
                at.setdefault((id(line), round(u / self.s)), []).append(i)
        for got in at.values():
            if len(got) < 2:
                continue
            line, u = place[got[0]][1:]

            def toward(i: int, line=line, u=u, got=tuple(got)) -> float:
                near = {x for k in rims for e in self.closed_edges(k) if i in e for x in e}
                ways = [line.ahead(u, place[x][2]) for x in near - set(got)
                        if x in place and place[x][1] is line]
                return sum(ways)
            for k, i in enumerate(sorted(got, key=lambda i: (toward(i), i))):
                to = u + 2.0 * self.s * (k - (len(got) - 1) / 2.0)
                if not line.closed:
                    to = min(max(to, 0.0), line.length)
                place[i] = ("rim", line, to)

    def _yield(self, place: dict, low_of: _t.Mapping[int, Line]) -> None:
        """HIGH yields to a pavement's or a pad's edge: a rim vertex whose way
        to its line meets one goes as far as ``2 s`` short of it, behind LOW
        (``s`` of both where there is no more room), or stays."""
        edges = [LineString([self.xy(i) for i in e]) for k in sorted(self.fixed)
                 for e in self.closed_edges(k)]
        tree = STRtree(edges)
        for i, (kind, line, u) in list(place.items()):
            p, q = self.xy(i), line.point(u)
            way = LineString([p, q])
            if kind != "rim" or way.length <= 0.0 or not len(
                    tree.query(way, predicate="dwithin", distance=2.0 * self.s)):
                continue
            self.held[i] = place.pop(i)
            low = low_of[id(line)].ls
            foot = low.interpolate(low.project(Point(q)))
            out = (q[0] - foot.x, q[1] - foot.y)
            for clear in (2.0 * self.s, self.s):
                got = None
                for k in range(1, 41):
                    r = way.interpolate(k / 40.0, normalized=True)
                    if len(tree.query(LineString([p, r]), predicate="dwithin", distance=clear)):
                        break
                    if (r.x - foot.x) * out[0] + (r.y - foot.y) * out[1] > 0.0 \
                            and low.distance(r) >= clear:
                        got = (r.x, r.y)
                if got is not None:
                    place[i] = ("rim", Line([p, got], False), math.dist(p, got))
                    self.at[i] = (line, u)
                    break

    def _in_front(self, rims: _t.Sequence[_Key], place: dict, out: Outline
                  ) -> dict[int, list[LineString]]:
        """Per stretch the edges of the cut's rim along it that run to a vertex
        a pavement or a pad carries: where one stands in front of a face the
        floor ends at it."""
        def at(i: int) -> XY:
            return place[i][1].point(place[i][2]) if i in place else self.xy(i)
        got: dict[int, list[LineString]] = {}
        for key in rims:
            for a, b in self.closed_edges(key):
                if (self.carriers[a] | self.carriers[b]) & self.fixed or {a, b} & self.stay:
                    edge = LineString([at(a), at(b)])
                    if edge.length > 0.0:
                        mid = edge.interpolate(0.5, normalized=True)
                        got.setdefault(out.face_at((mid.x, mid.y))[0], []).append(edge)
        return got

    def _on_high(self, name: str, rims: _t.Sequence[_Key], faces: _t.Sequence,
                 rises: _t.Sequence, lines: dict, place: dict) -> dict:
        """Per stretch of the cut the parts of HIGH its rim was put on."""
        got: dict = {(name, k): [] for k in range(len(faces))}
        for key in rims:
            for a, b in self.closed_edges(key):
                pa, pb = place.get(a), place.get(b)
                if pa and pb and pa[1] is pb[1]:
                    k = next(r.k for j, r in enumerate(rises) if lines["rim", j] is pa[1])
                    way = pa[1].ahead(pa[2], pb[2])
                    path = [pa[1].point(pa[2]), *pa[1].between(pa[2], pb[2], 0.0),
                            pa[1].point(pb[2])]
                    if way:
                        got[name, k].append(path if way > 0.0 else path[::-1])
        return got

    def _rise_end(self, face, k: int, rims: _t.Sequence[_Key], along: dict, rises: _t.Sequence
                  ) -> _t.Sequence[XY]:
        """Where the rise of the stretch ``face`` ends: its HIGH, and where
        the rim did not go there the rim as it stands."""
        if not self.walled:
            return face.high
        low, out = LineString(face.low), list(face.high)
        for key in rims:
            for e in self.closed_edges(key):
                if any(rises[j].k == k for j in along["rim"].get(e, ())):
                    continue
                for q in map(self.xy, e):
                    u = float(low.project(Point(q)))
                    if 0.0 < u < low.length and low.distance(Point(q)) <= 4.0 * self.ring_floor:
                        out.append(q)
        return sorted(out, key=lambda q: low.project(Point(q)))
