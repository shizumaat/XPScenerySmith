"""THE TWO LINES OF A WALLED CUT EDGE (#2356; spec ``wall-cut-20261201.md``
section 3, owner RULINGS 2026-12-01b), from the wall reader's stations
(``airport/cut_faces``):

* ``face``  the foot of the face the pack draws;
* ``low``   ``s`` behind it: where the cut's floor ends;
* ``high``  where the rise ends: the object's outside line, never closer than
  2 ``s`` to LOW, and behind a leaning face at the ground's level.

``s`` is the tile DSF's vertex cell diagonal (``geom/dsf_cell``), the only
number.  Consecutive stations on one straight face are one RUN; two runs meet
at the corner of their lines, or step where they have none.  A stretch of the
outline with no face between two chains keeps the class's own bank.  The
arrangement keeps its rings: ``emit/wall_weld`` moves the emitted vertices
onto these lines after the solve.

X-Plane lays an object's metres on its own sphere: a face ``d`` m from its
object's anchor is drawn up to 0.3 % of ``d`` from where the engine's frame
has it.  Every other reader keeps the engine's frame; the lines are given a
second time, from the same stations where X-Plane draws them, for the weld.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t
from functools import lru_cache

import numpy as np
from shapely.geometry import LineString, Point
from shapely.geometry.polygon import orient
from shapely.ops import substring

from ..airport.cut_faces import TOUCH_M, FaceHit, cut_triangles, read_outline
from ..geom.dsf_cell import cell_diagonal_m
from ..model.frame import XPLANE_EARTH_R, XY, Frame
from ..model.structures import CutFace

__all__ = ["cut_faces", "note"]


@_dc.dataclass
class _Run:
    """Stations on one straight face: origin, direction along the outline
    (counter-clockwise), outward normal, and per station the place along it,
    the outside offset and the outline place."""

    o: np.ndarray
    d: np.ndarray
    hits: list[FaceHit]
    s: float
    ends: list[float] = _dc.field(default_factory=list)     # along, first / last

    @property
    def n(self) -> np.ndarray:
        return np.array([self.d[1], -self.d[0]])

    def along(self, p) -> float:
        return float((np.asarray(p) - self.o) @ self.d)

    def point(self, a: float, off: float = 0.0) -> np.ndarray:
        return self.o + self.d * a + self.n * off

    def high(self) -> list[tuple[float, float]]:
        """``(along, offset)`` of HIGH, the run's ends first and last."""
        a = [self.along(h.foot) for h in self.hits]
        off = [max(float((np.asarray(h.outside) - self.o) @ self.n), h.lean_m + 3.0 * self.s)
               for h in self.hits]
        # one station across a neighbour's edge is no outside of this wall
        mid = [sorted(off[max(0, min(i - 1, len(off) - 3)):][:3])[len(off[:3]) // 2]
               for i in range(len(off))]
        pts = [(self.ends[0], mid[0]), *zip(a, mid, strict=True), (self.ends[1], mid[-1])]
        pts = [q for i, q in enumerate(pts) if i == 0 or q[0] > pts[i - 1][0] + 1e-9]
        if len(pts) < 2:
            return [(self.ends[0], mid[0]), (self.ends[1], mid[-1])]
        return list(LineString(pts).simplify(self.s / 4.0).coords)


def _fits(hits: list[FaceHit], tol: float) -> bool:
    a, b = np.asarray(hits[0].foot), np.asarray(hits[-1].foot)
    d = b - a
    size = math.hypot(*d)
    if size <= tol:
        return False
    u = d / size
    return all(abs((h.foot[0] - a[0]) * u[1] - (h.foot[1] - a[1]) * u[0]) <= tol
               and abs(h.tangent[0] * hits[0].tangent[1] - h.tangent[1] * hits[0].tangent[0])
               <= tol and (h.tangent[0] * hits[0].tangent[0]
                           + h.tangent[1] * hits[0].tangent[1]) > 0.0 for h in hits)


def _runs(hits: list[FaceHit], s: float) -> list[_Run]:
    """The straight runs of a chain's stations."""
    out, i = [], 0
    while i < len(hits):
        j = i + 1
        while j < len(hits) and _fits(hits[i:j + 1], s / 4.0):
            j += 1
        part = hits[i:j]
        d = np.asarray(part[0].tangent if len(part) == 1
                       else np.subtract(part[-1].foot, part[0].foot), float)
        run = _Run(np.asarray(part[0].foot, float), d / math.hypot(*d), part, s)
        run.ends = [run.along(part[0].foot), run.along(part[-1].foot)]
        out.append(run)
        i = j
    return out


def _corner(a: _Run, oa: float, b: _Run, ob: float, reach: float) -> np.ndarray | None:
    """Where line ``a`` (offset ``oa``) meets line ``b`` (``ob``), or ``None``
    when that is no corner of the two runs."""
    cross = float(a.d[0] * b.d[1] - a.d[1] * b.d[0])
    if abs(cross) < 1e-3:
        return None
    pa, pb = a.point(0.0, oa), b.point(0.0, ob)
    x = pa + a.d * float(((pb - pa)[0] * b.d[1] - (pb - pa)[1] * b.d[0]) / cross)
    if a.along(x) < a.ends[0] or b.along(x) > b.ends[1]:
        return None
    if math.dist(x, a.point(a.ends[1])) > reach or math.dist(x, b.point(b.ends[0])) > reach:
        return None
    return x


def _step(a: _Run, ia: float, b: _Run, ib: float, oa: float, ob: float, s: float
          ) -> list[np.ndarray]:
    """The two points of a joint where the lines step.  Where the step is
    under 2 ``s`` (the DSF holds no such edge) the line further behind runs
    on that far along the other; one point, the further behind, where the
    other is too short for it."""
    pa, pb = a.point(ia, oa), b.point(ib, ob)
    if math.dist(pa, pb) >= 2.0 * s:
        return [pa, pb]
    behind = float((pa - pb) @ (a.n + b.n)) >= 0.0
    run, at = (b, ib + 2.0 * s) if behind else (a, ia - 2.0 * s)
    if float(a.d @ b.d) > 1.0 - 1e-3 and run.ends[0] + 2.0 * s < at < run.ends[1] - 2.0 * s:
        return [pa, b.point(at, ob)] if behind else [a.point(at, oa), pb]
    return [pa if float((pa - pb) @ (a.n + b.n)) >= 0.0 else pb]


def _join(runs: list[_Run], closed: bool, reach: float, rim: LineString):
    """``(face, low, high)`` of a chain of runs."""
    face: list[tuple[np.ndarray, np.ndarray]] = []      # (point, its run's direction)
    low: list[tuple[np.ndarray, np.ndarray]] = []
    high: list[tuple[np.ndarray, np.ndarray]] = []
    s = runs[0].s
    highs = [r.high() for r in runs]
    n = len(runs)

    def joint(i: int, j: int):
        """The joint's points on the three lines, run ``i`` to run ``j``."""
        a, b = runs[i], runs[j]
        oa, ob = highs[i][-1][1], highs[j][0][1]
        # (a wall's end face and the next wall's run into each other)
        wide = reach + oa + ob
        x, xl, xh = (_corner(a, p, b, q, wide) for p, q in ((0.0, 0.0), (s, s), (oa, ob)))
        if x is not None and xl is not None and xh is not None:
            return [x], [xl], [xh]
        if min(len(a.hits), len(b.hits)) == 1:
            ia, ib = a.ends[1], b.ends[0]       # no line of its own: station to station
        else:
            m = (a.point(a.ends[1]) + b.point(b.ends[0])) / 2.0
            ia, ib = a.along(m), b.along(m)
            if float((b.point(ib) - a.point(ia)) @ (a.d + b.d)) <= 0.0:
                ia, ib = a.along(a.hits[-1].foot), b.along(b.hits[0].foot)
        low_, high_ = (_step(a, ia, b, ib, s, s, s), _step(a, ia, b, ib, oa, ob, s))
        return [a.point(ia), b.point(ib)], low_, high_

    joints = [joint(i, (i + 1) % n) for i in range(n if closed else n - 1)]
    for i, r in enumerate(runs):
        lead = joints[i - 1] if i or closed else ([r.point(r.ends[0])], [r.point(r.ends[0], s)],
                                                  [r.point(*highs[i][0])])
        tail = joints[i] if i < n - 1 or closed else (
            [r.point(r.ends[1])], [r.point(r.ends[1], s)], [r.point(*highs[i][-1])])
        a0, a1 = r.along(lead[2][-1]), r.along(tail[2][0])
        mid = [r.point(*q) for q in highs[i][1:-1] if a0 < q[0] < a1]
        for line, got in ((face, [lead[0][-1], tail[0][0]]), (low, [lead[1][-1], tail[1][0]]),
                          (high, [lead[2][-1], *mid, tail[2][0]])):
            line += [(q, r.d) for q in got]
    return tuple(_clean(line, closed, rim) for line in (face, low, high))


def _clean(line: list[tuple[np.ndarray, np.ndarray]], closed: bool, rim: LineString
           ) -> tuple[tuple[float, float], ...]:
    """The line without repeated points, and without one that stands back
    behind the one before it, along the outline ``rim`` and along its own
    run (the line runs one way)."""
    out: list[tuple[float, float]] = []
    at = 0.0
    for q, d in line:
        t = float(rim.project(Point(q)))
        ahead = (t - at + rim.length / 2.0) % rim.length - rim.length / 2.0
        on = not out or ahead >= -TOUCH_M or float((q - np.asarray(out[-1])) @ d) > -TOUCH_M
        if on and (not out or math.dist(q, out[-1]) > 1e-6):
            out.append((float(q[0]), float(q[1])))
            at = t
    # ...nor one it runs out to and straight back from
    k = 1
    while 0 < k < len(out) - 1:
        a, b = np.subtract(out[k], out[k - 1]), np.subtract(out[k + 1], out[k])
        if float(a @ b) < -(1.0 - 1e-3) * math.hypot(*a) * math.hypot(*b):
            del out[k]
            k = max(1, k - 1)
        else:
            k += 1
    if closed and out[0] != out[-1]:
        out.append(out[0])
    return tuple(out)


def _reach_end(run: _Run, hit: FaceHit, corners, last: bool) -> float:
    """How far the run goes past its end station: to the end of the outline
    edge it stands on, or to where the face's own triangles stop."""
    sign = 1.0 if last else -1.0
    edge = max(sign * run.along(corners[hit.edge]),
               sign * run.along(corners[(hit.edge + 1) % len(corners)]))
    drawn = max(sign * run.along(q) for q in hit.span)
    return sign * max(min(edge, drawn), sign * run.along(hit.foot))


def _meet(a: _Run, b: _Run) -> bool:
    """Do the faces of two runs, as drawn, both reach the runs' corner, or
    one straight face run on from the first to the second?"""
    x = _corner(a, 0.0, b, 0.0, math.inf)
    if x is None and max(abs(float((h.foot - a.o) @ a.n)) for h in (b.hits[0], b.hits[-1])
                         ) <= a.s / 4.0:
        x = a.point(a.along(b.hits[0].foot))
        return (a.along(x) >= a.ends[1]
                and max(a.along(q) for q in a.hits[-1].span) + TOUCH_M
                >= min(a.along(q) for q in b.hits[0].span))
    return (x is not None
            and a.along(x) <= max(a.along(q) for q in a.hits[-1].span) + TOUCH_M
            and b.along(x) >= min(b.along(q) for q in b.hits[0].span) - TOUCH_M)


def _run_out(runs: list[_Run], closed: bool) -> None:
    """The ends of two runs whose faces meet go to their corner."""
    for k in range(len(runs) if closed else len(runs) - 1):
        a, b = runs[k], runs[(k + 1) % len(runs)]
        x = _corner(a, 0.0, b, 0.0, math.inf)
        if x is not None and _meet(a, b):
            a.ends[1], b.ends[0] = max(a.ends[1], a.along(x)), min(b.ends[0], b.along(x))


def _without_posts(runs: list[_Run], rim: LineString) -> list[_Run]:
    """``runs`` less what stands IN FRONT of the cut's wall (a panel, a post,
    a pilaster: the floor runs on behind it): a single station in the corner
    its two neighbours draw, and a run further inside one straight stretch of
    the outline than the parallel runs either side of it."""
    out = list(runs)
    k = 1
    while k < len(out) - 1:
        a, r, b = out[k - 1:k + 2]
        if (len(r.hits) == 1 and _meet(a, b)) or _proud(a, r, b, rim):
            del out[k]
            k = max(1, k - 1)
        else:
            k += 1
    return out


def _proud(a: _Run, r: _Run, b: _Run, rim: LineString) -> bool:
    if min(float(a.d @ r.d), float(r.d @ b.d)) < 1.0 - 1e-3:
        return False
    at = [np.array(rim.interpolate(h.t).coords[0])
          for h in (a.hits[-1], r.hits[0], r.hits[-1], b.hits[0])]
    d = at[3] - at[0]
    n = np.array([d[1], -d[0]]) / max(math.hypot(*d), 1e-12)
    if max(abs(float((q - at[0]) @ n)) for q in at) > TOUCH_M:
        return False
    own = max(float((np.asarray(h.foot) - at[0]) @ n) for h in r.hits)
    return own < min(float((np.asarray(h.foot) - at[0]) @ n)
                     for h in (a.hits[-1], b.hits[0])) - TOUCH_M


def _face_chains(ring: _t.Sequence, hits: list[FaceHit | None], s: float, reach: float,
                least_m: float = 0.0, bare_m: float | None = None) -> list[CutFace]:
    """The walled stretches of the outline ``ring`` (counter-clockwise; open),
    one :class:`~model.structures.CutFace` per chain of stations; a run under
    ``least_m`` long is no wall of it; ``bare_m``: :func:`_flush`."""
    n = len(hits)
    closed = all(hits)
    start = 0 if closed else next((i for i in range(n) if hits[i] and not hits[i - 1]), None)
    if start is None or not n:
        return []
    parts: list[list[FaceHit]] = [[]]
    for k in range(n):
        h = hits[(start + k) % n]
        if h:
            parts[-1].append(h)
        elif parts[-1]:
            parts.append([])
    # two stretches whose faces both reach their corner, or run on into each
    # other, are one chain
    parts = [p for p in parts if p]
    k = 0
    while k < len(parts):
        nxt = (k + 1) % len(parts)
        if nxt != k and _meet(_runs(parts[k], s)[-1], _runs(parts[nxt], s)[0]):
            parts[k] = parts[k] + parts[nxt]
            del parts[nxt]
            k -= nxt < k
        else:
            k += 1
    if len(parts) == 1:
        runs = _runs(parts[0], s)
        closed = closed or (len(runs) > 1 and _meet(runs[-1], runs[0]))
        if closed:
            # start the walk at a corner, never in the middle of a straight face
            first = len(runs[0].hits)
            parts = [parts[0][first:] + parts[0][:first]]
    out, rim = [], LineString([*ring, ring[0]])
    for part in parts:
        runs = _without_posts(_runs(part, s), rim)
        long = [r for r in runs if r.ends[1] - r.ends[0] >= least_m]
        # (a wall the stations read in short pieces all along is a wall still)
        if 2.0 * sum(r.ends[1] - r.ends[0] for r in long) >= sum(
                r.ends[1] - r.ends[0] for r in runs):
            runs = long
        # at a wall's end a station or two reads what stands there; where the
        # lines cross each other the chain is its runs alone
        for least in (1, 2, 3):
            got = _chain([r for r in runs if len(r.hits) >= least], closed, ring, rim, reach,
                         bare_m)
            if got is not None:
                # (a stretch read twice over: the pieces of one wall either
                # side of a gap that its own line runs across)
                if not any(_on(f, got, rim.length) for f in out):
                    out.append(got)
                break
    return out


def _on(f: CutFace, g: CutFace, around: float) -> bool:
    """Is the stretch ``g`` of an outline ``around`` long within ``f``?"""
    if (f.t1 - f.t0) % around > 2.0 * LineString(f.face).length:
        return f.closed                 # (a post's face may read backwards)
    return f.closed or ((g.t0 - f.t0) % around + (g.t1 - g.t0) % around
                        <= (f.t1 - f.t0) % around + TOUCH_M)


def _chain(runs: list[_Run], closed: bool, ring: _t.Sequence, rim: LineString, reach: float,
           bare_m: float | None = None) -> CutFace | None:
    """The chain of ``runs``, or ``None`` where it is no line or its lines
    cross themselves or each other."""
    part = [h for r in runs for h in r.hits]
    if len(part) < 2:
        return None                     # one station is no line
    for r in runs:
        r.ends = [r.along(r.hits[0].foot), r.along(r.hits[-1].foot)]
    shut = closed and len(runs) > 2
    _run_out(runs, shut)
    if not shut:
        runs[0].ends[0] = _reach_end(runs[0], part[0], ring, False)
        runs[-1].ends[1] = _reach_end(runs[-1], part[-1], ring, True)
    face, low, high = _join(runs, shut, reach, rim)
    if len(face) < 2 or len(low) < 2 or len(high) < 2:
        return None
    if not _apart(low, high):
        # runs too short for corners of their own: the two lines alongside
        # the face, HIGH at the least outside any of them has
        least = min(q for r in runs for _a, q in r.high())
        low, high = _beside(face, runs[0].s), _beside(face, least)
        if not _apart(low, high):
            return None
    t0, t1 = (float(rim.project(Point(q))) for q in (face[0], face[-1]))
    off = [max(0.0, math.dist(h.foot, h.outside)) for h in part]
    return CutFace(t0, t1, shut, face, low, high, min(off), float(np.median(off)),
                   max(h.uncovered_m for h in part),
                   None if bare_m is None else _flush(part, high, t0, t1, rim.length, bare_m),
                   crest=() if bare_m in (None, -math.inf) or shut or not all(h.cap for h in part)
                   else tuple(h.cap for h in part))


def _flush(part: _t.Sequence[FaceHit], high: _t.Sequence, t0: float, t1: float, around: float,
           bare_m: float) -> tuple:
    """:attr:`CutFace.flush`: the stations in a row whose wall's top stops no
    more than ``bare_m`` under its outside ground, each stretch to halfway to
    the next station."""
    line = LineString(high)
    at = [float(line.project(Point(h.outside))) for h in part]
    out, k = [], 0
    while k < len(part):
        j = k
        while j < len(part) and part[j].uncovered_m <= bare_m:
            j += 1
        if j > k:
            def edge(i, first, last, put):
                return first if i < 0 else last if i + 1 >= len(part) else put(i)

            def mid_t(i):
                return (part[i].t + ((part[i + 1].t - part[i].t) % around) / 2.0) % around
            a, b = (edge(i, 0.0, line.length, lambda q: (at[q] + at[q + 1]) / 2.0)
                    for i in (k - 1, j - 1))
            if b > a:
                out.append((edge(k - 1, t0, t1, mid_t), edge(j - 1, t0, t1, mid_t),
                            tuple(substring(line, a, b).coords)))
        k = j + 1
    return tuple(out)


def _apart(low: _t.Sequence, high: _t.Sequence) -> bool:
    """Two lines, neither crossing itself or the other."""
    if len(low) < 2 or len(high) < 2:
        return False
    a, b = LineString(low), LineString(high)
    return a.is_simple and b.is_simple and not a.intersects(b)


def _beside(face: _t.Sequence, off: float) -> tuple:
    """``face`` moved ``off`` to its right, its own crossings taken out."""
    got = LineString(face).offset_curve(-off, join_style="mitre")
    return tuple(got.coords) if got.geom_type == "LineString" else ()


def cut_faces(airport, region, objects: _t.Iterable, cache, law,
              floor: float | _t.Callable[[float, float], float], *,
              ground: _t.Callable[[float, float], float] | None = None,
              zeros: _t.Mapping[str, float] | None = None, depth_m: float | None = None,
              least_m: float = 0.0, within: bool = False, drawn_floor: bool = True,
              inside_m: float | None = None, bare_m: float | None = None,
              roof=None, own: tuple[float, float] | None = None, wrong: list | None = None
              ) -> tuple[tuple, list[CutFace], list[CutFace]]:
    """``(outline, faces, drawn)``: the walled edges of the cut admitted over
    ``region`` (polygon) with its floor at ``floor`` (one level, or the
    cut's own floor per place), read off every placement's solids (module
    doc); the outline counter-clockwise and open, the faces' ``t0`` / ``t1``
    along it.  ``ground``: the outside ground (the DEM); ``zeros``:
    ``airport/cut_faces.cut_triangles``; ``depth_m``: how far inside the
    outline a wall's face is read (a wall's greatest thickness); ``least_m``:
    ``bare_m``: :func:`_face_chains`; ``roof`` (geometry): what stands over
    the ground there, so every wall's top reaches it; ``within`` / ``drawn_floor`` /
    ``inside_m`` / ``own`` / ``wrong``: ``airport/cut_faces``; ``drawn``: :func:`_drawn_chains`."""
    ob, cutout = law.tables.structures.tunnel.object, law.tables.structures.cutout
    depth = float(ob.wall_face_max_thickness_m if depth_m is None else depth_m)
    reach = float(cutout.ring_floor_m)
    outline = tuple(orient(region).exterior.coords)[:-1]
    tris = cut_triangles(objects, cache, law, region.exterior.buffer(2.0 * depth + reach), zeros)
    if tris is None:
        return outline, [], []
    hits = read_outline(outline, tris, floor if callable(floor) else lambda x, y: floor,
                        ground or airport.dem.z,
                        float(law.tables.emit.identity.min_distinct_spacing_m), depth, reach,
                        drawn_floor, within, inside_m, own, wrong)
    if roof is not None:
        hits = [h and (_dc.replace(h, uncovered_m=0.0) if roof.contains(Point(h.outside)) else h)
                for h in hits]
    s = cell_diagonal_m(float(airport.frame.origin[0]))
    faces = _face_chains(outline, hits, s, depth, least_m, bare_m)
    return outline, faces, _drawn_chains(outline, hits, faces, s, depth, airport.frame,
                                         least_m, bare_m)


def _drawn_at(frame: Frame) -> _t.Callable[[XY, XY], np.ndarray]:
    """``(anchor, q)`` -> where X-Plane draws the point the engine's frame
    has at ``q`` of the object placed at ``anchor``: its offset from the
    anchor in degrees of X-Plane's sphere."""
    to_xy, to_ll = frame.transformers()
    deg = XPLANE_EARTH_R * math.pi / 180.0
    at = lru_cache(None)(to_ll)

    def drawn(anchor: XY, q: XY) -> np.ndarray:
        lat, lon = at(*anchor)
        return np.array(to_xy(lon + (q[0] - anchor[0]) / (deg * math.cos(math.radians(lat))),
                              lat + (q[1] - anchor[1]) / deg))
    return drawn


def _drawn_chains(outline: _t.Sequence, hits: _t.Sequence[FaceHit | None],
                  faces: _t.Sequence[CutFace], s: float, reach: float, frame: Frame,
                  least_m: float = 0.0, bare_m: float | None = None) -> list[CutFace]:
    """``faces`` again with their lines where X-Plane draws them; none where a
    station's object is unknown or the stretches do not read the same there."""
    got = [h for h in hits if h]
    if not faces or any(h.anchor is None for h in got):
        return []
    drawn = _drawn_at(frame)

    def moved(h: FaceHit) -> FaceHit:
        foot = drawn(h.anchor, h.foot)
        t = drawn(h.anchor, tuple(np.add(h.foot, h.tangent))) - foot
        return _dc.replace(h, foot=tuple(foot), outside=tuple(drawn(h.anchor, h.outside)),
                           tangent=tuple(t / math.hypot(*t)),
                           span=tuple(tuple(drawn(h.anchor, q)) for q in h.span),
                           cap=h.cap and (*drawn(h.anchor, h.cap[:2]), h.cap[2]))
    # a corner of the outline goes with the station nearest it
    ring, t, size = [], 0.0, LineString([*outline, outline[0]]).length
    for k, q in enumerate(outline):
        near = min(got, key=lambda h: min(abs(h.t - t), size - abs(h.t - t)))
        ring.append(tuple(drawn(near.anchor, q)))
        t += math.dist(q, outline[(k + 1) % len(outline)])
    out = _face_chains(ring, [h and moved(h) for h in hits], s, reach, least_m, bare_m)
    if [f.closed for f in out] != [f.closed for f in faces]:
        return []
    shift = max(math.dist(h.foot, drawn(h.anchor, h.foot)) for h in got)
    return [_dc.replace(f, t0=g.t0, t1=g.t1, shift_m=shift, flush=f.flush and tuple(
        (a, b, line) for (a, b, _l), (_a, _b, line) in zip(g.flush or (), f.flush, strict=False)))
            for f, g in zip(out, faces, strict=True)]


def note(faces: _t.Sequence[CutFace]) -> str:
    """The basin record's line on its faces."""
    run = sum(LineString(f.face).length for f in faces)
    bare = max(f.uncovered_m for f in faces)
    return (f"pack faces along {run:.0f} m of the outline ({len(faces)} chain(s), thickness "
            + "/".join(f"{f.thickness_m:.2f}" for f in faces)
            + " m median): the drop is inside the wall (RULINGS 2026-12-01b)"
            + (f"; a wall's top stops up to {bare:.2f} m under its outside ground: "
               + ("a cliff stands on its outside line there" if faces[0].flush is None else
                  "the class's own bank rises behind it there") if bare > 0.01 else ""))
