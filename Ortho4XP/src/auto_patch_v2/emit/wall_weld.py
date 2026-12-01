"""THE WALL WELD (#2356; spec ``wall-cut-20261201.md`` section 4, owner
RULINGS 2026-12-01b): the emitted rings of a cut go onto the lines the pack's
own walls give them (``planar/cut_lines``).

The arrangement keeps its rings: lattice, at least ``ring_floor_m`` apart,
topology only.  After the solve and after ``merge_sub_spacing`` (which would
fold the short edges made here) every floor vertex along a walled edge moves
onto LOW and every rim vertex onto HIGH, in every ring that carries it; the
lines' own corners are inserted; a floor vertex the line makes redundant goes
(a rim vertex is its neighbours' too, and stays).  HEIGHTS ARE UNTOUCHED: a
moved vertex keeps its own, an inserted one takes its edge's.

Two floors of one cut the arrangement holds a lattice apart are joined at the
wall, so LOW has no gap.  A line that ends inside a side of
the cut returns there onto the class's own edge.  A move that would fold a
ring is refused (``emit/ring_fold``), and so is one that would bring a floor
onto its rim; each is named.  A cut with no face read is not touched.

A WALLED CUT that is no basin (``model/structures.WalledCut``: a pit, a dock, a
tunnel) moves STRUCTURE ONLY: a vertex a pavement's or a pad's ring carries
stays where the map put it, and no corner goes into such an edge; HIGH is
taken only along the stretches whose wall's top reaches the ground
(``CutFace.flush``), else the rise above the top is the class's own bank,
behind the wall.  The floor goes to LOW all the same.

The lines are those X-PLANE DRAWS (``Basin.drawn_faces``, its own metre) where
they stand within the class's band (``ring_floor_m``) of the engine's and the
weld refuses no more there; else the WHOLE cut keeps the engine's, named.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t
from itertools import pairwise

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import linemerge, unary_union
from shapely.strtree import STRtree

from ..geom.dsf_cell import cell_diagonal_m
from ..law import Law
from ..law.tables import pavement_roles
from ..model.frame import XY, Frame
from ..model.structures import WalledCut
from .graded import RIM_KIND
from .ring_fold import refuse_moves_that_fold, ring_is_simple
from .surface import GradedSurface, SurfaceVertex

__all__ = ["WALLED_KEY", "wall_welded"]

#: the graded provenance key naming the welded cuts, ``[[floor ref, wall ref,
#: floor face ids, rim breakline ids, rises], ...]``: the ``rises`` (rings
#: ``[[lat, lon], ...]``) of a cut whose rim is several runs
#: (``airport/cut_rise`` reads it; that layer may not be imported here)
WALLED_KEY = "walled_cuts"

#: an edge runs along the outline rather than at it within this cosine
_FACING_COS = math.cos(math.radians(45.0))

_Key = tuple[str, int]


@_dc.dataclass
class _WeldReport:
    """What :func:`_weld_to_walls` did; ``refused`` names each vertex it left
    where the planar map put it (``"<cut> floor|rim lat,lon"``)."""

    cuts: int = 0
    moved: int = 0
    inserted: int = 0
    dropped: int = 0
    joined: int = 0
    refused: list[str] = _dc.field(default_factory=list)
    #: ``(cut id, stretch)``: the stretches a vertex was moved onto
    lined: set[tuple[str, int]] = _dc.field(default_factory=set)
    #: ``(cut id, stretch)`` of a walled cut: the parts of HIGH its rim is on
    flush: dict = _dc.field(default_factory=dict)
    #: per cut on X-Plane's lines, how far those stand from the engine's
    drawn: list[float] = _dc.field(default_factory=list)
    #: the cuts that keep the engine's lines, and why
    kept: list[str] = _dc.field(default_factory=list)

    def line(self, icao: str) -> str:
        return (f"[{icao}] wall weld (#2356): {self.cuts} walled cut(s), {self.moved} "
                f"vertices moved onto their wall's lines, {self.inserted} corner(s) inserted, "
                f"{self.dropped} dropped, {self.joined} floor seam(s) joined, "
                f"{len(self.refused)} refused" + "".join(f"; {r}" for r in self.refused)
                + (f"; {len(self.drawn)} cut(s) on X-Plane's metres, up to "
                   f"{max(self.drawn):.2f} m off the engine's" if self.drawn else "")
                + "".join(f"; engine frame kept: {k}" for k in self.kept))


class _Line:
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


class _Weld:
    """One surface's weld, cut by cut."""

    def __init__(self, surface: GradedSurface, law: Law, rep: _WeldReport):
        self.surface, self.rep = surface, rep
        self.to_xy, self.to_ll = Frame(surface.icao, surface.origin, surface.identity_dp,
                                       surface.crs).transformers()
        self.ll = {v.id: v.ll for v in surface.vertices}
        self.z = {v.id: v.z for v in surface.vertices}
        self.seqs: dict[_Key, list[int]] = {}
        for f in surface.faces:
            self.seqs["ring", f.id] = list(f.ring)
            for k, h in enumerate(f.holes):
                self.seqs[f"hole{k}", f.id] = list(h)
        for b in surface.breaklines:
            self.seqs["break", b.id] = list(b.vertices)
        self.carriers: dict[int, set[_Key]] = {}
        for k, ids in self.seqs.items():
            for i in ids:
                self.carriers.setdefault(i, set()).add(k)
        self.s = cell_diagonal_m(float(surface.origin[0]))
        self.grid = float(law.tables.emit.identity.min_distinct_spacing_m)
        self.ring_floor = float(law.tables.structures.cutout.ring_floor_m)
        self.next_id = max(self.ll, default=-1) + 1
        self._xy: dict[int, XY] = {}
        #: the edges' inserted vertices, and what each moved vertex is
        self.extra: dict[tuple[int, int], list[int]] = {}
        self.moved: dict[int, XY] = {}
        #: what a walled cut never moves: the rings of pavement, roads and pads
        paved = set(pavement_roles(law))
        paved = {f.id for f in surface.faces if f.role in paved}
        self.fixed = {k for k in self.seqs if k[0] != "break" and k[1] in paved}
        #: ...and the vertices it left there, with the line each is abreast of
        self.held: dict[int, tuple[str, _Line, float]] = {}
        self.walled = False
        #: how far the cut's floor runs on LOW; the least length of a wall
        self.low_m = 0.0
        self.wall_m = float(law.tables.structures.tunnel.object.hull_min_length_m)
        #: the vertices where the cut's rim runs end on its floor (an open end)
        self.ends: set[int] = set()
        #: per welded cut its refs, floor faces and rim breaklines
        self.welded: list[list] = []
        #: the edges whose middle runs along no walled stretch
        self.open_mid: set[tuple[int, int]] = set()

    def xy(self, i: int) -> XY:
        return self.moved[i] if i in self.moved else self._map_xy(i)

    def _map_xy(self, i: int) -> XY:
        if i not in self._xy:
            lat, lon = self.ll[i]
            self._xy[i] = self.to_xy(lon, lat)
        return self._xy[i]

    def closed_edges(self, key: _Key) -> list[tuple[int, int]]:
        ids = self.seqs[key]
        if key[0] == "break":
            return list(pairwise(ids))
        return list(pairwise([*ids, ids[0]]))

    # -- one cut -------------------------------------------------------------

    def framed(self, cut) -> _t.Sequence:
        """``cut`` welded onto X-Plane's lines, or the whole of it onto the
        engine's (module doc); the faces it was welded to."""
        drawn = getattr(cut, "drawn_faces", ())
        before = self._state()

        def weld(faces) -> int:
            had = len(self.rep.refused)
            self.cut(cut.id, cut.floor_ref, cut.wall_ref, cut.outline, faces,
                     isinstance(cut, WalledCut))
            return len(self.rep.refused) - had
        own = weld(cut.faces)
        length = self.low_m
        if not drawn:
            return self._keep(cut, "not the same stretches there")
        shift = max(f.shift_m for f in drawn)
        if shift > self.ring_floor:
            return self._keep(cut, f"X-Plane's lines {shift:.2f} m away")
        engine = self._state()
        self._restore(before)
        worse = weld(drawn)
        # (of a walled cut, the lines more of its floor was put on: to a
        # wall's length)
        if self.low_m < length - self.wall_m if isinstance(cut, WalledCut) else worse > own:
            self._restore(engine)
            return self._keep(cut, f"X-Plane's lines {shift:.2f} m away, {worse} refusal(s) "
                                   f"there against {own}")
        self.rep.drawn.append(shift)
        return drawn

    def _keep(self, cut, why: str) -> _t.Sequence:
        lat, lon = self.to_ll(*cut.faces[0].face[0])
        self.rep.kept.append(f"{cut.id} at {lat:.7f},{lon:.7f} ({why})")
        return cut.faces

    def _state(self) -> tuple:
        """What a cut's weld may change (the sequences are replaced, never
        written in place)."""
        rep = {k: type(v)(v) if isinstance(v, (list, set, dict)) else v
               for k, v in vars(self.rep).items()}
        return (dict(self.seqs), {i: set(k) for i, k in self.carriers.items()}, dict(self.z),
                dict(self.extra), dict(self.moved), set(self.open_mid), set(self.ends),
                list(self.welded), self.next_id, rep)

    def _restore(self, state: tuple) -> None:
        (self.seqs, self.carriers, self.z, self.extra, self.moved, self.open_mid, self.ends,
         self.welded, self.next_id, rep) = state
        vars(self.rep).update(rep)

    def rings_of(self, floor_ref: str, wall_ref: str, outline: _t.Sequence[XY]
                 ) -> tuple[list[_Key], list[_Key]]:
        """The floor and rim rings of the cut: its refs', within its outline
        (a tunnel's refs are every tunnel's)."""
        area = Polygon(outline).buffer(2.0 * self.ring_floor)
        edge = area.exterior if area.geom_type == "Polygon" else area.boundary

        def own(ids: _t.Sequence[int]) -> bool:
            pts = [Point(self._map_xy(i)) for i in ids]
            return sum(area.contains(p) for p in pts) * 2 >= len(pts)
        floors = [("ring", f.id) for f in self.surface.faces
                  if f.ref.split("#")[0] == floor_ref and own(f.ring)]
        rims = [("break", b.id) for b in self.surface.breaklines
                if b.kind == RIM_KIND and b.ref.split("#")[0].split("@")[0] == wall_ref
                and own(b.vertices)
                and min(edge.distance(Point(self._map_xy(i))) for i in b.vertices)
                <= 4.0 * self.ring_floor]
        return floors, rims

    def cut(self, name: str, floor_ref: str, wall_ref: str, outline: _t.Sequence[XY],
            faces: _t.Sequence, walled: bool = True) -> None:
        """``walled``: a walled cut (module doc), whose floor's plan is the
        cut's own (a basin's comes of the wall's lines)."""
        floors, rims = self.rings_of(floor_ref, wall_ref, outline)
        if not floors or not rims:
            return
        self.rep.cuts += 1
        self.low_m = 0.0
        low, high = ({i for k in keys for i in self.seqs[k]} for keys in (floors, rims))
        self.ends = low & high
        runs = any(self.seqs[k][0] != self.seqs[k][-1] for k in rims)
        area = self._floor_area(floors)
        before_cut = self._state()
        self.walled, self.held = walled, {}
        rises = [r for k, f in enumerate(faces) for r in _rises(f, k)] if walled else faces
        outs = {"floor": _Outline(outline, faces), "rim": _Outline(outline, rises)}
        along = {"floor": self._assign(floors, outs["floor"], True),
                 "rim": self._assign(rims, outs["rim"], False)}
        place: dict[int, tuple[str, _Line, float]] = {}
        front = self._in_front(rims) if walled else None
        lines = {("floor", k): _Line(*_short_of(f, front, 2.0 * self.s))
                 for k, f in enumerate(faces)}
        lines.update({("rim", k): _Line(r.high, r.closed) for k, r in enumerate(rises)})
        for (kind, k), line in lines.items():
            for i in sorted({i for e, ks in along[kind].items() if k in ks for i in e}):
                u = line.place(self.xy(i), self.grid / math.sqrt(2.0))
                if u is None:
                    continue
                way = math.dist(line.point(u), self.xy(i))
                # (the edge across an open end has two walls: the nearer is a
                # vertex's own)
                if i in place and (not walled or place[i][0] != kind or way >= math.dist(
                        place[i][1].point(place[i][2]), self.xy(i))):
                    continue
                # a rim vertex past the wall's end is its neighbour's
                # edge's; a floor's corner stands inside both
                if (kind == "floor" or outs["rim"].face_at(self.xy(i))[0] == k
                        or way < 2.0 * self.s):
                    place[i] = (kind, line, u)
        if walled:
            for i in [i for i in place if self.carriers[i] & self.fixed]:
                self.held[i] = place.pop(i)
            self._yield(place, {id(lines["rim", j]): lines["floor", r.k]
                                for j, r in enumerate(rises)})
        self._to_corners(place)
        self._one_each(place)
        before = dict(self.moved)
        for i, (_k, line, u) in place.items():
            self.moved[i] = line.point(u)
        self._drop(floors, place, along["floor"])
        self._refuse_folds(name, place, before)
        for kind, keys in (("floor", floors), ("rim", rims)):
            self._insert(name, kind, keys, along[kind], place, lines, outs[kind])
        self._join_floors(floors, place)
        self._inside(name, floors, rims, place, before)
        self._simple_all(name, place, before)
        lost = [(a - b, size) for (a, size), (b, _s) in zip(
            area, self._floor_area(floors), strict=True)]
        if walled and any(d > 0.5 * self.grid * size for d, size in lost):
            # the wall's line runs inside the cut's own floor: more than the
            # lattice rounded would be filled -- no wall of this cut
            self._restore(before_cut)
            self.rep.refused.append(f"{name} whole: its floor would lose "
                                    f"{max(lost)[0]:.1f} m2")
            return
        on = {id(m) for _k, m, _u in place.values()}
        self.rep.lined |= {(name, rises[k].k if walled and kind == "rim" else k)
                           for (kind, k), line in lines.items() if id(line) in on}
        if walled:
            low_ = unary_union([line.ls for (kind, _k), line in lines.items() if kind == "floor"]
                               ).buffer(self.s)
            self.low_m = sum(low_.intersection(LineString([self.xy(a), self.xy(b)])).length
                             for k in floors for a, b in self.closed_edges(k))
            self.rep.flush.update(self._on_high(name, rims, faces, rises, lines, place))
        self.welded.append([floor_ref, wall_ref, [i for _k, i in floors], [i for _k, i in rims],
                            [[list(self.to_ll(*q)) for q in (
                                *f.low, *reversed(self._rise_end(f, k, rims, along, rises)))]
                             for k, f in enumerate(faces)] if runs else []])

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

    def _yield(self, place: dict, low_of: _t.Mapping[int, _Line]) -> None:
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
                    place[i] = ("rim", _Line([p, got], False), math.dist(p, got))
                    break

    def _in_front(self, rims: _t.Sequence[_Key]):
        """The edges of the cut's rim a pavement or a pad carries: they stay,
        and where one stands in front of a face the floor ends at it."""
        fixed = {e for k in self.fixed for a, b in self.closed_edges(k) for e in ((a, b), (b, a))}
        kept = [LineString([self.xy(i) for i in e]) for k in rims for e in self.closed_edges(k)
                if e in fixed]
        return unary_union(kept) if kept else None

    def _floor_area(self, floors: _t.Sequence[_Key]) -> list[tuple[float, float]]:
        """``(area, perimeter)`` of each floor ring as it stands."""
        got = [Polygon([self.xy(i) for i in self.seqs[k]]) for k in floors]
        return [(float(p.area), float(p.length)) for p in got]

    def _assign(self, keys: _t.Sequence[_Key], out: "_Outline", floor: bool
                ) -> dict[tuple[int, int], list[int]]:
        """The edges that run along walled stretches of the outline, with the
        stretches in order: an edge of the rim stands on it; one of a floor faces it
        with nothing of the floor between."""
        edges = [(k, e) for k in keys for e in self.closed_edges(k)]
        lines = [LineString([self.xy(a), self.xy(b)]) for _k, (a, b) in edges]
        tree = STRtree(lines)
        got: dict[tuple[int, int], list[int]] = {}
        for j, (_key, (a, b)) in enumerate(edges):
            pa, pb = self.xy(a), self.xy(b)
            size = math.dist(pa, pb)
            if size <= 0.0:
                continue
            n = max(1, int(math.ceil(size / self.grid)))
            on = []
            for m in range(n):
                f = (m + 0.5) / n
                p = (pa[0] + f * (pb[0] - pa[0]), pa[1] + f * (pb[1] - pa[1]))
                k, q = out.face_at(p)
                if k is not None and not (
                        floor and not self._faces_out(p, q, pa, pb, size, j, lines, tree)):
                    on.append((m, k))
            if on:
                got[a, b] = list(dict.fromkeys(k for _m, k in on))
            if n // 2 not in (m for m, _k in on):
                self.open_mid.add((a, b))
        return got

    @staticmethod
    def _faces_out(p: XY, q: XY, pa: XY, pb: XY, size: float, j: int, lines, tree) -> bool:
        d = math.dist(p, q)
        if d <= 0.0:
            return True
        across = abs((q[0] - p[0]) * (pb[1] - pa[1]) - (q[1] - p[1]) * (pb[0] - pa[0]))
        if across < _FACING_COS * d * size:
            return False
        ray = LineString([p, q])
        return not any(int(i) != j and lines[int(i)].crosses(ray) for i in tree.query(ray))

    def _to_corners(self, place: dict) -> None:
        """The vertex nearest each corner of a line, within ``2 s`` of it,
        stands ON it (no constrained edge shorter than the two lines' gap)."""
        near: dict[tuple[int, float], list] = {}
        for i, (_kind, line, u) in place.items():
            for at, _q in line.corners:
                d = abs(line.ahead(at, u))
                if d < 2.0 * self.s:
                    near.setdefault((id(line), at), []).append((d, i, line))
        for (_l, at), got in near.items():
            _d, i, line = min(got, key=lambda g: (g[0], g[1]))
            place[i] = (place[i][0], line, at)

    def _one_each(self, place: dict) -> None:
        """Two rim vertices never take one place: the farther stays."""
        at: dict[tuple[int, float], list] = {}
        for i, (kind, line, u) in place.items():
            if kind == "rim":
                at.setdefault((id(line), u), []).append(
                    (math.dist(line.point(u), self.xy(i)), i))
        for got in at.values():
            for _d, i in sorted(got)[1:]:
                place.pop(i)

    def _refuse_folds(self, name: str, place: dict, before: dict) -> None:
        keys = sorted({k for i in place for k in self.carriers[i]})
        rings = {k: self.seqs[k] for k in keys
                 if k[0] != "break" or self.seqs[k][0] == self.seqs[k][-1]}
        rings = {k: (ids[:-1] if ids[0] == ids[-1] else ids) for k, ids in rings.items()}
        moved = {i: self._as_ll(self.xy(i)) for i in place}
        was = {i: self._as_ll(before[i] if i in before else self._map_xy(i))
               for k in rings for i in rings[k]}
        back = refuse_moves_that_fold(rings, {}, moved, was, lambda i: self.ll[i])
        self._undo(name, back, place, before)

    @staticmethod
    def _as_ll(q: XY) -> tuple[float, float]:
        return (q[1], q[0])             # the fold check reads (lat, lon) as (y, x)

    def _undo(self, name: str, ids: _t.Iterable[int], place: dict, before: dict) -> None:
        for i in ids:
            if i not in place:
                continue
            kind = place.pop(i)[0]
            if i in before:
                self.moved[i] = before[i]
            else:
                self.moved.pop(i, None)
            lat, lon = self.ll[i]
            self.rep.refused.append(f"{name} {kind} {lat:.7f},{lon:.7f}")

    def _drop(self, floors: _t.Sequence[_Key], place: dict, along: dict) -> None:
        """A floor vertex that stands on its line where the one before it
        does, or behind it, is redundant (a lattice staircase, or a jog of
        the planar ring across its wall); in a walled cut, one nearer it than
        the lattice's own spacing."""
        least = self.grid * (1.0 - 1e-3) if self.walled else 2.0 * self.s
        for key in floors:
            while True:
                ids = self.seqs[key]
                n = len(ids)
                steps = [(ids[k], ids[(k + 1) % n]) for k in range(n)]
                ways = [self._way(place, *e) for e in steps]
                ways = [w if w is None or e in along or abs(w) <= 2.0 * self.ring_floor else None
                        for w, e in zip(ways, steps, strict=True)]
                sign = math.copysign(1.0, sum(w for w in ways if w is not None) or 1.0)
                bad = [k for k in range(n) if ways[k] is not None
                       and ways[k] * sign < least]
                pick = next((j for k in bad for j in ((k + 1) % n, k)
                             if len(self.carriers[ids[j]]) == 1
                             and not self._on_corner(place, ids[j])), None)
                if pick is None or n <= 4:
                    break
                i, a, b = ids[pick], ids[pick - 1], ids[(pick + 1) % n]
                both = [*along.pop((a, i), ()), *along.pop((i, b), ())]
                if both:
                    along[a, b] = list(dict.fromkeys(both))
                self.seqs[key] = ids[:pick] + ids[pick + 1:]
                self.carriers.pop(i)
                place.pop(i)
                self.moved.pop(i, None)
                self.rep.dropped += 1

    @staticmethod
    def _on_corner(place: dict, i: int) -> bool:
        _k, line, u = place[i]
        return any(u == at for at, _q in line.corners)

    @staticmethod
    def _way(place: dict, a: int, b: int) -> float | None:
        if a not in place or b not in place or place[a][1] is not place[b][1]:
            return None
        return place[a][1].ahead(place[a][2], place[b][2])

    def _insert(self, name: str, kind: str, keys: _t.Sequence[_Key], along: dict, place: dict,
                lines: dict, out: "_Outline") -> None:
        """The corners the lines have between the edges' ends (:meth:`_path`)."""
        for key in keys:
            for a, b in self.closed_edges(key):
                ks = along.get((a, b))
                if (a, b) in self.extra or (b, a) in self.extra:
                    continue
                if {a, b} <= self.ends or (kind == "rim" and self.ends & {a, b}):
                    continue            # across an open end, no wall
                if any(i in self.held and (kind == "rim" or not self._at_end(i)) for i in (a, b)):
                    continue            # (from there on the ring is as the map put it)
                pa, pb = place.get(a), place.get(b)
                if not ks:
                    if kind == "floor" and (pts := self._open_side(a, b, pa, pb, place)):
                        self._put(name, kind, a, b, pts)
                    continue
                if pa and pb and pa[1] is pb[1]:
                    if (a, b) in self.open_mid:
                        continue        # (the open side between a line's two ends)
                    pts = pa[1].between(pa[2], pb[2], 2.0 * self.s)
                else:
                    pts = self._path(a, b, pa, pb, [lines[kind, k] for k in ks],
                                     kind == "floor", out)
                if pts:
                    self._put(name, kind, a, b, pts)

    def _at_end(self, i: int) -> bool:
        """Does the held vertex stand abreast of its line's end?"""
        _kind, line, u = self.held[i]
        return not line.closed and min(u, line.length - u) <= self.ring_floor

    def _open_side(self, a: int, b: int, pa, pb, place: dict) -> list[XY]:
        """The vertices of a floor's edge along a side with no face: a floor
        corner the lattice took back from a wall's end runs out along the
        wall to the class's band (``ring_floor``) from that end."""
        def out(i: int, at, q: XY) -> list[XY]:
            if at is None or at[1].closed or i in self.ends:
                return []
            line, u = at[1], at[2]
            end = line.nearest_end(q)
            to = end + math.copysign(self.ring_floor, u - end)
            way = to - u
            if not 2.0 * self.s < abs(way) <= self.ring_floor + self.grid or way * (end - u) < 0.0:
                return []
            if any(j != i and m is line and 0.0 < (w - u) * math.copysign(1.0, way) <= abs(way)
                   for j, (_k, m, w) in place.items()):
                return []               # another floor of the cut stands there
            return [line.point(to)]
        return [*out(a, pa, self.xy(b)), *out(b, pb, self.xy(a))]

    def _path(self, a: int, b: int, pa, pb, runs: _t.Sequence[_Line], floor: bool,
              out: "_Outline") -> list[XY]:
        """The vertices of an edge that runs off a line, onto one, or over
        whole ones: along each of ``runs`` to its end, and from there back
        onto the class's own edge (where the planar map put it)."""
        gap = 2.0 * self.s
        own = LineString([self._map_xy(a), self._map_xy(b)])

        def back(q: XY, way: float) -> XY:
            # a floor whose line stands further in than its own edge goes
            # round the wall's end a band's width clear of the rim's return
            t = float(own.project(Point(q)))
            p = own.interpolate(t)
            if floor and out.ring.distance(Point(q)) > out.ring.distance(p):
                p = own.interpolate(min(max(t + way * self.ring_floor, 0.0), own.length))
            return (p.x, p.y)
        pts: list[XY] = []
        for line in runs:
            if line.closed:
                continue
            if pa and pa[1] is line:
                got = line.to_end(pa[2], self.xy(b), gap)
                pts += [*got, back((got or [self.xy(a)])[-1], 1.0)]
            elif pb and pb[1] is line:
                got = line.to_end(pb[2], self.xy(a), gap)[::-1]
                pts += [back((got or [self.xy(b)])[0], -1.0), *got]
            else:
                u, v = line.nearest_end(self.xy(a)), line.nearest_end(self.xy(b))
                if u != v:
                    pts += [back(line.point(u), -1.0), line.point(u),
                            *line.to_end(u, self.xy(b), gap), back(line.point(v), 1.0)]
        kept: list[XY] = []
        for q in pts:
            if math.dist(q, (kept or [self.xy(a)])[-1]) >= gap:
                kept.append(q)
        while kept and math.dist(kept[-1], self.xy(b)) < gap:
            kept.pop()
        return kept

    def _put(self, name: str, kind: str, a: int, b: int, pts: list[XY]) -> None:
        """Insert ``pts`` into the edge ``a``-``b`` of every sequence that
        has it, at the edge's own height; taken back when a ring folds."""
        path = [self.xy(a), *pts, self.xy(b)]
        run = [0.0]
        for p, q in pairwise(path):
            run.append(run[-1] + math.dist(p, q))
        new = []
        for p, r in zip(pts, run[1:-1], strict=True):
            i, self.next_id = self.next_id, self.next_id + 1
            self._xy[i] = p
            f = r / run[-1] if run[-1] > 0.0 else 0.0
            self.z[i] = self.z[a] + f * (self.z[b] - self.z[a])
            new.append(i)
        carriers = [k for k in self.carriers[a] & self.carriers[b]
                    if any({x, y} == {a, b} for x, y in self.closed_edges(k))]
        if self.walled and self.fixed & set(carriers):
            return                      # (a pavement's or a pad's own edge)
        was = {k: self.seqs[k] for k in carriers}
        for k in carriers:
            self.seqs[k] = _threaded(was[k], a, b, new, k[0] != "break")
        for k in carriers:
            if self._simple(was[k], k) and not self._simple(self.seqs[k], k):
                self.seqs.update(was)
                lat, lon = self.to_ll(*pts[0])
                self.rep.refused.append(f"{name} {kind} corner {lat:.7f},{lon:.7f}")
                return
        self.extra[a, b] = new
        for i in new:
            self.carriers[i] = set(carriers)
        self.rep.inserted += len(new)

    def _simple(self, ids: _t.Sequence[int], key: _Key, written: bool = False) -> bool:
        """Is the ring simple (``written``: at the coordinates the patch has)?"""
        if key[0] == "break":
            if ids[0] != ids[-1]:
                return True
            ids = ids[:-1]
        pts = [self.xy(i) for i in ids]
        return ring_is_simple([self.to_ll(*q) for q in pts] if written else pts)

    def _join_floors(self, floors: _t.Sequence[_Key], place: dict) -> None:
        """Two floors of the cut that end on one line a lattice apart share
        the vertex of one of them (the arrangement's gap is no wall's)."""
        ends = []                       # (line, place, key, vertex, way out)
        for key in floors:
            ids = self.seqs[key]
            for k, i in enumerate(ids):
                if i not in place:
                    continue
                for j in (ids[k - 1], ids[(k + 1) % len(ids)]):
                    if j not in place:
                        ends.append((place[i][1], place[i][2], key, i))
        for line, u, key, i in ends:
            for other, v, key2, i2 in ends:
                if other is not line or key2 == key or i == i2 or (i not in place):
                    continue
                if abs(line.ahead(u, v)) > 2.0 * self.ring_floor or len(self.carriers[i]) != 1:
                    continue
                if any(p is line and 0.0 < line.ahead(u, w) * line.ahead(u, v)
                       and abs(line.ahead(u, w)) < abs(line.ahead(u, v)) - 1e-9
                       for _k, p, w in place.values()):
                    continue
                trial = [i2 if x == i else x for x in self.seqs[key]]
                if i2 in self.seqs[key] or not self._simple(trial, key):
                    continue
                a, b = (Polygon([self.xy(x) for x in r]) for r in (trial, self.seqs[key2]))
                if a.intersection(b).area > 1e-6:
                    continue
                self.seqs[key] = trial
                self.carriers[i2].add(key)
                self.carriers.pop(i)
                place.pop(i)
                self.moved.pop(i, None)
                self.rep.joined += 1

    def _inside(self, name: str, floors: _t.Sequence[_Key], rims: _t.Sequence[_Key],
                place: dict, before: dict) -> None:
        """No floor edge meets the cut's rim.  Where one does, what was
        inserted into it is taken out, then the moves of its vertices are
        taken back -- the floor's first, then the rim's -- and each is
        named."""
        while True:
            edges = [e for k in rims for e in self.closed_edges(k)]
            tree = STRtree([LineString([self.xy(a), self.xy(b)]) for a, b in edges])
            floor: set[int] = set()
            rim: set[int] = set()
            for e in (e for k in floors for e in self.closed_edges(k)):
                line = LineString([self.xy(x) for x in e])
                hit = [h for h in tree.query(line, predicate="dwithin", distance=self.s)
                       if not set(e) & set(edges[int(h)])       # (an open end is both's)
                       and (tree.geometries[int(h)].intersects(line)
                            or (self.walled and not set(edges[int(h)]) <= set(place)))]
                if hit:
                    floor.update(e)
                    rim.update(i for h in hit for i in edges[int(h)])
            for bad in (floor, rim):
                groups = [e for e, new in self.extra.items() if bad & set(new)]
                moved = sorted(bad & set(place))
                for e in groups:
                    self._take_out(name, e)
                if not groups and moved:
                    self._undo(name, moved, place, before)
                if groups or moved:
                    break
            else:
                return

    def _simple_all(self, name: str, place: dict, before: dict) -> None:
        """No ring the cut touched is left folded: what was inserted into one
        that is goes, then its moves, each named."""
        keys = {k for i in place for k in self.carriers[i]} | {
            k for new in self.extra.values() for i in new for k in self.carriers[i]}
        for key in sorted(keys):
            while not self._simple(self.seqs[key], key, True):
                ids = set(self.seqs[key])
                groups = [e for e, new in self.extra.items() if ids & set(new)]
                moved = sorted(ids & set(place))
                for e in groups:
                    self._take_out(name, e)
                if not groups:
                    self._undo(name, moved, place, before)
                if not groups and not moved:
                    break

    def _take_out(self, name: str, edge: tuple[int, int]) -> None:
        new = self.extra.pop(edge)
        for k in {k for i in new for k in self.carriers.pop(i)}:
            self.seqs[k] = [i for i in self.seqs[k] if i not in new]
        self.rep.inserted -= len(new)
        lat, lon = self.to_ll(*self._xy[new[0]])
        self.rep.refused.append(f"{name} corner {lat:.7f},{lon:.7f}")

    # -- the surface -----------------------------------------------------------

    def result(self) -> GradedSurface:
        self.rep.moved = len(self.moved)
        live = {i for ids in self.seqs.values() for i in ids}
        verts = []
        for v in self.surface.vertices:
            if v.id in live:
                verts.append(_dc.replace(v, ll=self.to_ll(*self.moved[v.id]))
                             if v.id in self.moved else v)
        for new in self.extra.values():
            verts += [SurfaceVertex(i, self.to_ll(*self._xy[i]), self.z[i])
                      for i in new if i in live]
        faces = tuple(_dc.replace(f, ring=tuple(self.seqs["ring", f.id]),
                                  holes=tuple(tuple(self.seqs[f"hole{k}", f.id])
                                              for k in range(len(f.holes))))
                      for f in self.surface.faces)
        breaks = tuple(_dc.replace(b, vertices=tuple(self.seqs["break", b.id]))
                       for b in self.surface.breaklines)
        return _dc.replace(self.surface, vertices=tuple(verts), faces=faces, breaklines=breaks)


class _Outline:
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


def _short_of(face, front, gap: float) -> tuple[tuple, bool]:
    """``(line, closed)``: LOW of the stretch, and where a rim that stays
    (``front``) stands within ``gap`` of it or in front of it, ``gap`` short of
    that (:meth:`_Weld._in_front`)."""
    own = LineString(face.low)
    if front is None or front.is_empty or face.closed:
        return face.low, face.closed
    depth = 2.0 * gap + max((own.distance(Point(q)) for g in getattr(front, "geoms", [front])
                             for q in g.coords if own.distance(Point(q)) <= _FRONT_M), default=0.0)
    cut = own.buffer(depth, single_sided=True, join_style="mitre")      # (the cut's side)
    behind = own.buffer(-_FRONT_M, single_sided=True, join_style="mitre")
    near = front.intersection(unary_union([cut, behind.buffer(gap)]))
    if near.intersection(own.buffer(gap)).is_empty and near.intersection(cut).is_empty:
        return face.low, False
    # what the rim that stays and all behind it take off the cut's side
    taken = unary_union([near.buffer(gap, join_style="mitre")] + [
        Polygon([*g.coords, *(tuple(own.interpolate(own.project(Point(q))).coords[0])
                              for q in reversed(g.coords))]).buffer(0.0)
        for g in getattr(near.intersection(cut), "geoms", [near.intersection(cut)])
        if g.geom_type == "LineString" and len(g.coords) >= 2])
    left = cut.difference(taken)
    left = max(getattr(left, "geoms", [left]), key=lambda g: g.area)
    edge = left.exterior.difference(cut.exterior.difference(own.buffer(1e-6)).buffer(1e-6))
    edge = linemerge(edge) if edge.geom_type != "LineString" else edge
    edge = max(getattr(edge, "geoms", [edge]), key=lambda g: g.length)
    if edge.length < gap:
        return face.low, False
    pts = list(edge.coords)
    if own.project(Point(pts[0])) > own.project(Point(pts[-1])):
        pts.reverse()
    return tuple(LineString(pts).simplify(gap / 8.0).coords), False


#: how far behind LOW a rim that stays is read (a pavement's edge)
_FRONT_M = 2.0


class _Rise(_t.NamedTuple):
    """A part of stretch ``k`` along which its rim goes onto ``high``."""

    t0: float
    t1: float
    closed: bool
    high: _t.Sequence[XY]
    k: int


def _rises(face, k: int) -> list[_Rise]:
    whole = [_Rise(face.t0, face.t1, face.closed, face.high, k)]
    if face.flush is None or (len(face.flush) == 1
                              and tuple(face.flush[0][2]) == tuple(face.high)):
        return whole
    return [_Rise(t0, t1, False, line, k) for t0, t1, line in face.flush]


def _threaded(ids: _t.Sequence[int], a: int, b: int, new: _t.Sequence[int], closed: bool
              ) -> list[int]:
    """``ids`` with ``new`` between ``a`` and ``b`` (reversed where the
    sequence runs ``b``-``a``)."""
    out: list[int] = []
    n = len(ids)
    for k, i in enumerate(ids):
        out.append(i)
        if k + 1 < n or closed:
            j = ids[(k + 1) % n]
            if (i, j) == (a, b):
                out += new
            elif (i, j) == (b, a):
                out += reversed(new)
    return out


def _weld_to_walls(surface: GradedSurface, cuts: _t.Iterable, law: Law,
                   report: _WeldReport | None = None, taken: list | None = None
                   ) -> GradedSurface:
    """``surface`` with the rings of every cut of ``cuts`` (a ``Basin`` or a
    ``WalledCut``: its ``id``, ``floor_ref``, ``wall_ref``, ``outline`` and
    ``faces``) that has faces on their lines (module doc); the same object
    where none has.  ``taken`` is given ``(cut, the faces it was welded to)``."""
    cuts = [c for c in cuts if getattr(c, "faces", ())]
    if not cuts:
        return surface
    weld = _Weld(surface, law, report if report is not None else _WeldReport())
    for c in cuts:
        faces = weld.framed(c)
        if taken is not None:
            taken.append((c, faces))
    done = weld.result()
    return _dc.replace(done, provenance={**done.provenance, WALLED_KEY: weld.welded})


def _wall_lines(taken: _t.Iterable, to_ll: _t.Callable[[float, float], tuple],
                lined: _t.Collection | None = None, flush: _t.Mapping | None = None
                ) -> list[dict]:
    """Sidecar ``wall_lines``: every walled stretch of every cut, on the
    lines it was welded to (``lined``: only those something of the cut was
    moved onto; ``flush``: the parts of HIGH a rim went onto), as the census reads it
    (``wall_face_step``,
    ``hairline_pair``, the step families): the foot of the face, the wall's
    side of it and where its rise ends, as ``[lat, lon]``."""
    def ll(line):
        return [[round(float(c), 9) for c in to_ll(*q)] for q in line]
    return [{"ref": c.wall_ref, "floor": c.floor_ref, "behind": "right",
             "face": ll(f.face), "high": ll(f.high),
             **({"flush": [ll(q) for q in flush[c.id, k]]} if (c.id, k) in (flush or {}) else {})}
            for c, faces in taken for k, f in enumerate(faces)
            if lined is None or (c.id, k) in lined]


@_dc.dataclass(frozen=True)
class _Walled:
    """The surface welded to its walls, the sidecar's ``wall_lines`` and
    where each moved vertex stood (its ``(lat, lon)`` at the identity) and
    stands."""

    surface: GradedSurface
    lines: list[dict]
    moves: dict[tuple[float, float], tuple[float, float]]

    def published(self, pub: _t.Mapping) -> dict:
        """``pub`` as the welded patch publishes it: a point that is a moved
        vertex is where the vertex stands now (the census finds its node by
        it); ``pub`` itself, unchanged, where no cut is walled."""
        if not self.lines:
            return dict(pub)
        return {**{k: _relocated(v, self.moves) for k, v in pub.items()},
                "wall_lines": self.lines}


#: a published coordinate is at least this precise (decimals of a degree)
_PUB_DP = 8


def _relocated(v, moves: _t.Mapping):
    if isinstance(v, dict):
        return {k: _relocated(x, moves) for k, x in v.items()}
    if not isinstance(v, (list, tuple)):
        return v
    if len(v) >= 2 and isinstance(v[0], float) and isinstance(v[1], float):
        to = moves.get((round(v[0], _PUB_DP), round(v[1], _PUB_DP)))
        return v if to is None else type(v)((*to, *v[2:]))
    return type(v)(_relocated(x, moves) for x in v)


def wall_welded(surface: GradedSurface, planar, airport, law: Law,
                out: _t.Callable[[str], None]) -> _Walled:
    """``surface`` welded to the walls of the map's cuts (the same object,
    and nothing said, where none has a face)."""
    cuts = [c for c in (*planar.basins, *(getattr(planar, "walled_cuts", ()) or ()))
            if getattr(c, "faces", ())]
    if not cuts:
        return _Walled(surface, [], {})
    rep = _WeldReport()
    taken: list = []
    done = _weld_to_walls(surface, cuts, law, rep, taken)
    out(rep.line(airport.icao))
    now = {v.id: v.ll for v in done.vertices}
    moves = {(round(v.ll[0], _PUB_DP), round(v.ll[1], _PUB_DP)): now[v.id]
             for v in surface.vertices if now.get(v.id, v.ll) != v.ll}
    return _Walled(done, _wall_lines(taken, airport.frame.transformers()[1], rep.lined, rep.flush),
                   moves)
