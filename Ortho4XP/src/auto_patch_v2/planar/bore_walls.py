"""A MAPPED BORE BETWEEN THE FACES A PACK DRAWS (#2238, #2356 L4; spec
``wall-cut-20261201.md`` section 3, "mapped tunnel running between pack
walls": "the faces are the lines: the cut is straight, face to face, the full
width").  The pack's object there is no wall skirt -- it is roofed along its
axis, a deck (``airport/tunnel_objects`` refuses it, rightly: its plates state
no crest and no mouth) -- but the faces it draws along the road are the
tunnel's walls all the same, and a bank built to the mapped road's width
stands in front of them.

:func:`read` walks the bore's axis (``[tunnel.object] wall_sample_m``) and
reads the nearest face outward of the road's edge on each side
(``airport/cut_faces``).  The first face of a run stands within the bore's
own band plus a wall's greatest thickness of that edge -- under a pack deck,
within the deck's sides -- and each next one continues it along the road.  A run with faces
on both sides for ``hull_min_length_m`` is the cut there: its FLOOR is the
plan between the faces and its RIM the faces' outside lines, never closer
than the safe band to the floor (topology: ``emit/wall_weld`` puts both on
the true lines).

Under a lone deck (``planar/deck_lone``) the same two faces run on past the
deck's far edge, where the cut is another's -- the pack's own corridor, whose
floor starts on a line square to the road: :attr:`BoreWalls.beyond` is the cut
between the faces there LESS the deck's ring, and :func:`to_deck` gives it to
that corridor, so the two halves end on ONE line, the ring's edge.

Nothing here names a pack, a resource or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from ..airport.cut_faces import TOUCH_M, _read_face, cut_triangles
from ..airport.object_cut import largest_polygon

__all__ = ["BoreWalls", "read", "to_deck", "under_deck", "widened"]

#: a face runs along the road within this of it (``deck_walls._ALONG_DEG``)
_ALONG = math.tan(math.radians(20.0))

XY = tuple[float, float]


@_dc.dataclass(frozen=True)
class BoreWalls:
    """The stretch between the faces: ``floor`` and ``rim`` (polygons), the
    length of road it covers, and the road's point it starts at."""

    floor: Polygon
    rim: Polygon
    length_m: float
    start: XY = (0.0, 0.0)
    #: the floor past the deck's far edge
    beyond: Polygon | None = None


def _stations(line: LineString, step: float) -> list[tuple[float, np.ndarray, np.ndarray]]:
    """``(s, point, left normal)`` every ``step`` of ``line``, its ends in."""
    n = max(1, int(math.ceil(line.length / step)))
    out = []
    for k in range(n + 1):
        s = line.length * k / n
        a, b = (np.array(line.interpolate(q).coords[0])
                for q in (max(0.0, s - 0.5 * step), min(line.length, s + 0.5 * step)))
        d = (b - a) / max(math.dist(a, b), 1e-12)
        # (a wall that ends on the line's end is cut just inside it)
        at = min(max(s, TOUCH_M), line.length - TOUCH_M)
        out.append((s, np.array(line.interpolate(at).coords[0]), np.array([-d[1], d[0]])))
    return out


def _side(tris, stations, sign: float, half: float, first: _t.Callable, floor, ground, law
          ) -> list["tuple[float, float, bool, np.ndarray] | None"]:
    """``(foot, outside, does the ground stand over the floor there, the plan
    points of the face's triangles)`` across the axis on one side per station,
    or ``None`` (module doc).  A wall runs on where its ground falls to the
    floor."""
    ob = law.tables.structures.tunnel.object
    depth = float(ob.wall_face_max_thickness_m)
    least = float(law.tables.structures.cutout.ring_floor_m)
    out: list[tuple[float, float, bool, np.ndarray] | None] = []
    last = None
    for k, (_s, p, left) in enumerate(stations):
        n = left * sign
        step = 0.0 if not k else math.dist(p, stations[k - 1][1])
        reach = first(p, n) if last is None else last - half + _ALONG * step + TOUCH_M
        got, drop = None, False
        edge = p + n * half
        if reach > 0.0:
            f, g = floor(*edge), ground(*(p + n * (half + reach)))
            if not math.isnan(g):
                drop = g > f
                got = _read_face(tris, edge, n, f, max(g, f + least), depth, reach, False, False)
        if got is not None and last is not None \
                and abs(got[0] + half - last) > _ALONG * step + TOUCH_M:
            got = None
        last = None if got is None else got[0] + half
        out.append(None if got is None else (got[0] + half, got[1] + half, drop,
                                             tris.tris[got[5]][:, :, :2].reshape(-1, 2)))
    return out


def _runs(left: list, right: list, under: _t.Sequence[bool]) -> list[list[int]]:
    """The stretches of stations with a face on both sides; under a deck,
    where one wall ends before the other (a mouth at a skew), its line runs
    on beside it."""
    both = [a is not None and b is not None and (a[2] or b[2])
            for a, b in zip(left, right, strict=True)]
    for side, other in ((left, right), (right, left)):
        for ks in (range(len(both)), range(len(both) - 1, -1, -1)):
            at = None
            for k in ks:
                if both[k]:
                    at = side[k]
                elif at is not None and under[k] and side[k] is None \
                        and other[k] is not None:
                    side[k] = at
                else:
                    at = None
    out: list[list[int]] = [[]]
    for k, (a, b) in enumerate(zip(left, right, strict=True)):
        if a is not None and b is not None and (a[2] or b[2]):
            out[-1].append(k)
        elif out[-1]:
            out.append([])
    return [r for r in out if len(r) > 1]


def _drawn_ends(stations, run, sides) -> tuple[float, float]:
    """How far past the run's first and last station both its faces are
    drawn, short of the next station; none past the line's own ends."""
    out = []
    for k, j in ((run[0], run[0] - 1), (run[-1], run[-1] + 1)):
        _s, p, left = stations[k]
        if not 0 <= j < len(stations) or any(side[k] is None for side in sides):
            out.append(0.0)
            continue
        d = np.array([left[1], -left[0]]) * (1.0 if j > k else -1.0)
        reach = min(float(((side[k][3] - p) @ d).max()) for side in sides)
        out.append(min(max(0.0, reach), abs(stations[j][0] - stations[k][0])))
    return out[0], out[1]


def _between(stations, run, lo, hi, ends=(0.0, 0.0)) -> Polygon:
    at = [stations[k] for k in run]
    first, last = (np.array([left[1], -left[0]]) * e for (_s, _p, left), e in (
        (at[0], -ends[0]), (at[-1], ends[1])))
    mid = [np.zeros(2)] * (len(run) - 2)
    off = [first, *mid, last]
    pts = [tuple(p + q + left * lo[k])
           for k, (_s, p, left), q in zip(run, at, off, strict=True)] \
        + [tuple(p + q - left * hi[k])
           for k, (_s, p, left), q in reversed(list(zip(run, at, off, strict=True)))]
    return Polygon(pts).buffer(0.0)


def read(objects: _t.Iterable, cache, law, axis: LineString, inward: XY, back_m: float,
         half_m: float, floor: _t.Callable, ground: _t.Callable, band: float,
         zeros: _t.Mapping[str, float] | None = None, deck=None) -> "BoreWalls | None":
    """The walls along ``axis`` (from the mouth outward), read from
    ``back_m`` behind its start (under a deck the cut runs on there), or
    ``None`` (module doc).  ``deck`` (a polygon): the deck over the bore."""
    tn = law.tables.structures.tunnel
    ob = tn.object
    reach = float(tn.wall_gap_m + tn.wall_band_width_m + ob.wall_face_max_thickness_m)
    x0, y0 = axis.coords[0]
    line = axis if back_m <= 0.0 else LineString(
        [(x0 + inward[0] * back_m, y0 + inward[1] * back_m), *axis.coords])

    def first(p, n) -> float:
        if deck is None or deck.is_empty:
            return reach
        ray = deck.intersection(LineString([p, p + n * 1000.0]))
        side = 0.0 if ray.is_empty else max(math.dist(p, q) for g in getattr(ray, "geoms", [ray])
                                            for q in g.coords)
        return max(reach, side + TOUCH_M - half_m)
    far = half_m + (reach if deck is None else max(reach, math.sqrt(deck.area) if deck.area else 0))
    near = line.buffer(far + 2.0 * float(ob.wall_face_max_thickness_m))
    tris = cut_triangles(objects, cache, law, near, zeros)
    if tris is None:
        return None
    stations = _stations(line, float(ob.wall_sample_m))
    sides = [_side(tris, stations, s, half_m, first, floor, ground, law) for s in (1.0, -1.0)]
    floors, rims, length, start = [], [], 0.0, None
    under = [deck is not None and deck.distance(Point(p)) <= TOUCH_M for _s, p, _n in stations]
    for run in _runs(*sides, under):
        size = stations[run[-1]][0] - stations[run[0]][0]
        if size < float(ob.hull_min_length_m):
            continue
        length += size
        start = start or tuple(stations[run[0]][1])
        foot = [[q[0] if q else 0.0 for q in side] for side in sides]
        out = [[max(q[1], q[0] + band) if q else 0.0 for q in side] for side in sides]
        ends = _drawn_ends(stations, run, sides)
        floors.append(_between(stations, run, *foot, ends))
        rims.append(_between(stations, run, *out, ends))
    if not floors:
        return None
    one = [unary_union(g) for g in (floors, rims)]
    if any(g.geom_type != "Polygon" for g in one):
        one = [max(getattr(g, "geoms", [g]), key=lambda q: q.area) for g in one]
    return BoreWalls(one[0], one[1], length, start)


def widened(walls: BoreWalls, db, paved, lines: _t.Iterable, band: float, ramp, outer,
            lone: bool):
    """``(ramp, outer, (ring, floor past its far edge, pavement))`` of the cut
    under pack deck ``db``: the map's own (the mapped road's width) run out
    toward the faces, the floor ``2 band`` and the rim ``band`` clear of the
    pavement ``paved`` beside the deck and off the centrelines ``lines`` that
    end on it, so the airside is the same cells; the emitted rings go on to
    the faces (``emit/wall_weld``).  At the far edge of a ``lone`` deck the
    cut beyond goes on between them (:func:`to_deck`)."""
    ring = Polygon(db.ring).buffer(0.0)
    beside = ring.boundary if paved is None else paved.difference(ring)
    near, far = walls.floor.difference(ring), walls.beyond if lone else None
    still = unary_union([beside, *(g for g in lines if g.intersects(ring))])
    floor = unary_union([near, walls.floor.intersection(ring)]).difference(
        still.buffer(2.0 * band))
    rim = floor.buffer(band, join_style="mitre").difference(still.buffer(band))
    rim = unary_union([rim.intersection(ring), rim.intersection(walls.rim.difference(ring))])
    # (a lone deck's far half may stand apart from its near one)
    return (unary_union([ramp, floor]), unary_union([outer, rim, floor]), (ring, far, beside))


def _clear(g, of, by: float):
    return largest_polygon(g.difference(of.buffer(by)))


def under_deck(walls: BoreWalls, db, across: XY, band: float, outward: XY) -> BoreWalls:
    """``walls`` as the cut under pack deck ``db`` takes them: nothing stands
    beside the deck past its end edges (``geom/deck_end_edge``), the floor
    ``band`` clear of there; beyond its mouth ``outward`` the faces are the
    lines, beyond the far one the cut is another's."""
    from ..geom.deck_end_edge import end_edge
    ring = Polygon(db.ring).buffer(0.0)
    c = ring.centroid
    big = 10.0 * math.sqrt(max(ring.area, 1.0))
    beside = []
    for line in (end_edge(db.ring, db.seats_a), end_edge(db.ring, db.seats_b)):
        if len(line) >= 2:
            mx, my = LineString(line).centroid.coords[0]
            k = math.copysign(big, (mx - c.x) * across[0] + (my - c.y) * across[1])
            beside.append(Polygon([*line, *((x + k * across[0], y + k * across[1])
                                            for x, y in reversed(line))]).buffer(0.0))
    off = unary_union(beside)

    def past_ring(g, sign: float):
        g = g.difference(ring)
        return [q for q in getattr(g, "geoms", [g]) if not q.is_empty and sign * (
            (q.centroid.x - c.x) * outward[0] + (q.centroid.y - c.y) * outward[1]) > 0.0]

    def own(g, past):
        """``g`` off ``past`` and without what stands beyond the far mouth."""
        g = g.difference(past)
        return unary_union([g.intersection(ring), *past_ring(g, 1.0)])
    # the ring's corner behind the last station of a skewed far mouth
    left = ring.difference(walls.rim)
    corner = unary_union([q for q in getattr(left, "geoms", [left]) if not q.is_empty and max(
        (x - walls.start[0]) * outward[0] + (y - walls.start[1]) * outward[1]
        for x, y in q.exterior.coords) <= TOUCH_M + float(band)])
    floor, rim = (unary_union([g, corner]) if not corner.is_empty else g
                  for g in (walls.floor, walls.rim))
    return BoreWalls(own(floor, off.buffer(band, join_style="mitre")), own(rim, off),
                     walls.length_m, walls.start,
                     largest_polygon(unary_union(past_ring(walls.floor.difference(off), -1.0))))


def to_deck(ramp, outer, mouth: tuple[XY, XY], inward: XY, far: _t.Iterable[tuple], band: float):
    """``(ramp, outer, the outline its faces are read along)`` of an object
    corridor whose mouth line ``mouth``
    stands before the far edge of a deck a faced bore runs under, its floor
    run on ``inward`` between the bore's faces to the ring and its rim ``band``
    outside it (``far``: :func:`widened`'s of each); ``None`` where it does
    not."""
    far = list(far)
    if not far or math.dist(*mouth) <= TOUCH_M:
        return None
    (x0, y0), (x1, y1) = mouth
    big = 100.0 * max(math.dist(*mouth), 1.0)
    size = math.hypot(*inward) or 1.0
    ux, uy = inward[0] / size, inward[1] / size
    lx, ly = (x1 - x0) / math.dist(*mouth), (y1 - y0) / math.dist(*mouth)
    a, b = (x0 - lx * big, y0 - ly * big), (x1 + lx * big, y1 + ly * big)
    behind = Polygon([a, b, (b[0] + ux * big, b[1] + uy * big),
                      (a[0] + ux * big, a[1] + uy * big)]).buffer(TOUCH_M, join_style="mitre")
    line = LineString(mouth)
    for ring, floor, beside in far:
        between = floor.intersection(behind)
        # (the stations may stop short of where the corridor's floor starts)
        if between.area <= 0.0 or between.distance(line) > 2.0 * band or line.intersects(ring):
            continue
        full = unary_union([between, line]).convex_hull.difference(ring)
        between = _clear(full, beside, 2.0 * band)
        if between is None:
            continue
        # (the outline the faces are read along stands within a wall of them)
        rims = [g.buffer(by, join_style="mitre").difference(ring).intersection(behind)
                for g, by in ((between, band), (full, 0.5 * band))]
        got = [largest_polygon(unary_union([g, q]).buffer(0.0)) for g, q in (
            (ramp, between), (outer, rims[0].difference(beside.buffer(band))), (outer, rims[1]))]
        if all(g is not None for g in got):
            return got[0], got[1], got[2]
    return None
