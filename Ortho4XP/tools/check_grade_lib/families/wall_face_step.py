"""THE DROP OF A CUT IS INSIDE THE OBJECT'S WALL family ``wall_face_step``
(#2356; spec ``wall-cut-20261201.md`` section 3, RULINGS 2026-12-01b),
SIDECAR-DECLARED.

The sidecar ``wall_lines`` names every walled cut edge, one record per wall:

* ``face``   the foot of the face seen from the cut, ``[[lat, lon], ...]``;
* ``behind`` ``"left"`` or ``"right"``: the wall's side of ``face``;
* ``high``   where the rise must end (the wall's outside line, never closer
  than 2 s to LOW), ``[[lat, lon], ...]``;
* ``flush``  the parts of ``high`` the rim was put on (no key: all of it): HIGH
  is read there alone, the rest stands where the class's own bank ends;
* ``ref``    the structure; ``floor`` its floor faces' ref;
* ``welded`` (SPEC-L0c W4) false: the weld refused or undid the stretch; it is
  a row at every station, and no wall of it exempts a step or a pair (no
  key: welded).

The patch's own rings answer to them, every ``STATION_M``: the floor ring
(``tunnel_trench`` / ``tunnel_ramp``) stands 0 to 2 s behind ``face``, the
``structure_rim`` within ``HIGH_TOL_M`` of ``high`` (``s`` the vertex cell
diagonal of a level 6 DSF pool).  A patch with no key is NOT MEASURED
(:func:`not_measured`), never a pass: no row, and the report says so."""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from check_grade_lib.rows import Violation, Way

LAW_FAMILY_ROWS: Tuple[Tuple[str, str, str], ...] = (
    ("wall_face_step",
     "CUT'S DROP outside the pack's WALL (floor edge or rim off its true line)",
     "within"),
)

#: a reading every this far along a published line, off its ends
STATION_M = 3.0
#: spec section 7 L3: HIGH on the wall's outside edge
HIGH_TOL_M = 0.02
#: emitted coordinates are 1e-7 degrees
QUANT_M = 0.01

FLOOR_ROLES = ("tunnel_trench", "tunnel_ramp")


def not_measured(wall_lines, rims) -> Optional[str]:
    """Why the family read nothing, or None when it read the patch (or the
    patch has no cut to read)."""
    if wall_lines is not None or not rims:
        return None
    return (f"NOT MEASURED: {len(rims)} structure rim(s), no 'wall_lines' published "
            f"by this build")


def check_wall_face_step(wall_lines, nodes, ways, rims, ll_to_m) -> List[Violation]:
    """The family's rows (module doc)."""
    if not wall_lines:
        return []
    from shapely.geometry import LineString
    from shapely.strtree import STRtree

    def rings(those):
        got = [(LineString([ll_to_m(*nodes[n]) for n in w.nids if n in nodes]), w)
               for w in those if sum(n in nodes for n in w.nids) > 1]
        return got, STRtree([g for g, _w in got])
    floors, high_rings = rings([w for w in ways if w.role in FLOOR_ROLES]), rings(rims)
    out: List[Violation] = []
    for rec in wall_lines:
        if not welded(rec):
            out.extend(_unwelded(p, floors, high_rings, rec)
                       for p, _t in _stations([ll_to_m(*q) for q in rec["face"]]))
            continue
        lat = float(rec["face"][0][0])
        cell = 111320.0 / (2 ** 6 * 65535) * math.hypot(1.0, math.cos(math.radians(lat)))
        side = 1.0 if rec.get("behind") == "left" else -1.0
        for p, t in _stations([ll_to_m(*q) for q in rec["face"]]):
            hit = _nearest(p, *floors)
            if hit is not None:
                (dx, dy), w = hit
                off = math.hypot(dx, dy)
                behind = math.copysign(off, side * (t[0] * dy - t[1] * dx)) if off else 0.0
                miss = max(-behind, behind - 2 * cell)
                if miss > QUANT_M:
                    out.append(_row(p, (p[0] + dx, p[1] + dy), miss, w, rec, "low"))
        for p in (p for part in rec.get("flush", [rec.get("high") or ()])
                  for p, _t in _stations([ll_to_m(*q) for q in part])):
            hit = _nearest(p, *high_rings)
            if hit is not None:
                (dx, dy), w = hit
                if math.hypot(dx, dy) > HIGH_TOL_M + QUANT_M:
                    out.append(_row(p, (p[0] + dx, p[1] + dy), math.hypot(dx, dy), w, rec,
                                    "high"))
    return out


def welded(rec) -> bool:
    """Was the published stretch ``rec`` welded (a sidecar before W4 published
    welded stretches only)?"""
    return bool(rec.get("welded", True))


#: a cut's rings stand this near the lines published for it (a tunnel's refs are
#: every tunnel's)
DROP_NEAR_M = 4.0


def drop_rings(wall_lines, nodes, ways, rims):
    """``(floor points, rim points)`` of every walled cut of ``wall_lines``,
    beside its published welded lines: the two ends of one drop stand a wall apart BY
    LAW and follow the wall's own corners, so ``hairline_pair`` reads no pair
    between them and no short segment of theirs (spec section 4 row 14)."""
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    out = []
    lines = [r for r in wall_lines or () if welded(r)]
    for floor, wall in sorted({(r.get("floor"), r.get("ref")) for r in lines}):
        recs = [r for r in lines if (r.get("floor"), r.get("ref")) == (floor, wall)]
        k = math.cos(math.radians(float(recs[0]["face"][0][0])))

        def xy(q, k=k):
            return float(q[1]) * 111320.0 * k, float(q[0]) * 111320.0
        near = unary_union([LineString([xy(q) for q in r[key]]).buffer(DROP_NEAR_M)
                            for r in recs for key in ("face", "high")
                            if len(r.get(key) or ()) > 1])
        low = {nodes[n] for w in ways if floor and w.ref.split("#")[0] == floor
               for n in w.nids if n in nodes}
        high = {nodes[n] for w in rims if w.ref == wall for n in w.nids if n in nodes}
        out.append(tuple({p for p in g if near.contains(Point(xy(p)))} for g in (low, high)))
    return out


def walled_rims(wall_lines, nodes, rims) -> List[Way]:
    """The rim ways of the walled cuts of ``wall_lines``."""
    if not wall_lines:
        return []
    high = set().union(*(h for _low, h in drop_rings(wall_lines, nodes, [], rims)))
    return [w for w in rims if any(nodes.get(n) in high for n in w.nids)]


def one_drop(drops, *points) -> bool:
    """Are the points (a vertex and an edge's ends, or a segment's) all of one
    cut's drop?"""
    return any(all(p in low or p in high for p in points) for low, high in drops)


def across_wall(wall_lines, ll_to_m):
    """``(p, q) -> bool``: does the pair of points stand on the two sides of
    one walled drop (nearer its face's foot and nearer the line its rise ends
    on)?  A step between them is the wall's own, by law: the step and no-step
    families read none there."""
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree
    recs = [(LineString([ll_to_m(*q) for q in r["face"]]),
             LineString([ll_to_m(*q) for q in r["high"]]))
            for r in wall_lines or () if welded(r) and len(r.get("face") or ()) > 1
            and len(r.get("high") or ()) > 1]
    if not recs:
        return lambda p, q: False
    tree = STRtree([f for f, _h in recs])

    def across(p, q):
        seg = LineString([p, q])
        for k in tree.query(seg.buffer(seg.length + 1.0)):
            face, high = recs[int(k)]
            ends = [Point(x) for x in (p, q)]
            low = [face.distance(x) < high.distance(x) for x in ends]
            beside = all(0.0 < face.project(x) < face.length for x in ends)
            if beside and low[0] != low[1]:
                return True
        return False
    return across


def _stations(pts):
    """``(point, unit tangent)`` every ``STATION_M`` of a line, centred."""
    total = sum(math.dist(a, b) for a, b in zip(pts, pts[1:], strict=False))
    if total <= 0.0:
        return
    n = max(1, int(total // STATION_M))
    at, i, run = [(k + 0.5) * total / n for k in range(n)], 0, 0.0
    for a, b in zip(pts, pts[1:], strict=False):
        d = math.dist(a, b)
        while i < n and at[i] <= run + d + 1e-9 and d > 0.0:
            f = (at[i] - run) / d
            yield ((a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])),
                   ((b[0] - a[0]) / d, (b[1] - a[1]) / d))
            i += 1
        run += d


def _nearest(p, rings, tree):
    """``((dx, dy), way)`` to the nearest point of the rings, or None."""
    from shapely.geometry import Point
    if not rings:
        return None
    line, way = rings[int(tree.nearest(Point(p)))]
    q = line.interpolate(line.project(Point(p)))
    return (q.x - p[0], q.y - p[1]), way


def _unwelded(p, floors, high_rings, rec) -> Violation:
    """A station of a stretch the weld refused or undid: its row, on the ring
    nearest it (how far that stands from the face's foot)."""
    hit = _nearest(p, *floors) or _nearest(p, *high_rings)
    if hit is None:
        return _row(p, p, 0.0, Way("", FLOOR_ROLES[0], rec.get("floor") or "", "", [], [], {}),
                    rec, "unwelded")
    (dx, dy), w = hit
    return _row(p, (p[0] + dx, p[1] + dy), math.hypot(dx, dy), w, rec, "unwelded")


def _row(p, q, miss, way: Way, rec, which) -> Violation:
    # ``reading``: which line, of which structure (``run_checks`` fills lat/lon)
    return Violation(grade_pct=0.0, excess_pct=0.0, distance_m=math.dist(p, q), de_m=miss,
                     way_a=way, way_b=way, pt_a=p, pt_b=q, elev_a=0.0, elev_b=0.0,
                     reading=f"{which} {rec.get('ref', '')}".strip())
