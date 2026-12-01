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

Nothing here names a pack, a resource or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from ..airport.cut_faces import TOUCH_M, _read_face, cut_triangles

__all__ = ["BoreWalls", "read", "under_deck"]

#: a face runs along the road within this of it (``deck_walls._ALONG_DEG``)
_ALONG = math.tan(math.radians(20.0))

XY = tuple[float, float]


@_dc.dataclass(frozen=True)
class BoreWalls:
    """The stretch between the faces: ``floor`` and ``rim`` (polygons) and
    the length of road it covers."""

    floor: Polygon
    rim: Polygon
    length_m: float


def _stations(line: LineString, step: float) -> list[tuple[float, np.ndarray, np.ndarray]]:
    """``(s, point, left normal)`` every ``step`` of ``line``, its ends in."""
    n = max(1, int(math.ceil(line.length / step)))
    out = []
    for k in range(n + 1):
        s = line.length * k / n
        a, b = (np.array(line.interpolate(q).coords[0])
                for q in (max(0.0, s - 0.5 * step), min(line.length, s + 0.5 * step)))
        d = (b - a) / max(math.dist(a, b), 1e-12)
        out.append((s, np.array(line.interpolate(s).coords[0]), np.array([-d[1], d[0]])))
    return out


def _side(tris, stations, sign: float, half: float, first: _t.Callable, floor, ground, law
          ) -> list["tuple[float, float] | None"]:
    """``(foot, outside)`` across the axis on one side per station, or
    ``None`` (module doc)."""
    ob = law.tables.structures.tunnel.object
    depth = float(ob.wall_face_max_thickness_m)
    out: list[tuple[float, float] | None] = []
    last = None
    for k, (_s, p, left) in enumerate(stations):
        n = left * sign
        step = 0.0 if not k else math.dist(p, stations[k - 1][1])
        reach = first(p, n) if last is None else last - half + _ALONG * step + TOUCH_M
        got = None
        edge = p + n * half
        if reach > 0.0:
            f, g = floor(*edge), ground(*(p + n * (half + reach)))
            if not math.isnan(g) and g > f:
                got = _read_face(tris, edge, n, f, g, depth, reach, False, False)
        if got is not None and last is not None \
                and abs(got[0] + half - last) > _ALONG * step + TOUCH_M:
            got = None
        last = None if got is None else got[0] + half
        out.append(None if got is None else (got[0] + half, got[1] + half))
    return out


def _runs(left, right) -> list[list[int]]:
    """The stretches of stations with a face on both sides."""
    out: list[list[int]] = [[]]
    for k, (a, b) in enumerate(zip(left, right, strict=True)):
        if a is not None and b is not None:
            out[-1].append(k)
        elif out[-1]:
            out.append([])
    return [r for r in out if len(r) > 1]


def _between(stations, run, lo, hi) -> Polygon:
    pts = [tuple(stations[k][1] + stations[k][2] * lo[k]) for k in run] \
        + [tuple(stations[k][1] - stations[k][2] * hi[k]) for k in reversed(run)]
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
    floors, rims, length = [], [], 0.0
    for run in _runs(*sides):
        size = stations[run[-1]][0] - stations[run[0]][0]
        if size < float(ob.hull_min_length_m):
            continue
        length += size
        foot = [[q[0] if q else 0.0 for q in side] for side in sides]
        out = [[max(q[1], q[0] + band) if q else 0.0 for q in side] for side in sides]
        floors.append(_between(stations, run, *foot))
        rims.append(_between(stations, run, *out))
    if not floors:
        return None
    one = [unary_union(g) for g in (floors, rims)]
    if any(g.geom_type != "Polygon" or g.is_empty for g in one):
        one = [max(getattr(g, "geoms", [g]), key=lambda q: q.area) for g in one]
    return BoreWalls(one[0], one[1], length)


def under_deck(walls: BoreWalls, db, across: XY, band: float) -> BoreWalls:
    """``walls`` as the cut under pack deck ``db`` takes them: under the ring
    the rim is the deck's side and the floor stands ``band`` clear of it
    (``geom/deck_plan``), beyond its mouths the faces are the lines."""
    from shapely.affinity import translate

    from ..geom.deck_end_edge import end_edge
    from ..geom.deck_plan import plan
    ring = Polygon(db.ring).buffer(0.0)
    big = 10.0 * math.sqrt(max(ring.area, 1.0))
    zone = unary_union([translate(ring, s * big * across[0], s * big * across[1])
                        for s in (-1.0, 1.0)] + [ring]).convex_hull
    dp = plan(list(ring.exterior.coords)[:-1], end_edge(db.ring, db.seats_a),
              end_edge(db.ring, db.seats_b), band)
    inner = ring.buffer(-band, join_style="mitre") if dp is None else dp.floor()
    floor = unary_union([walls.floor.difference(zone),
                         walls.floor.intersection(zone).intersection(inner)])
    rim = unary_union([walls.rim.difference(zone), walls.rim.intersection(ring)])
    return BoreWalls(floor, rim, walls.length_m)
