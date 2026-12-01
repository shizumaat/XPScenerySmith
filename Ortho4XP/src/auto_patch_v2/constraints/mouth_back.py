"""THE GROUND BEHIND A HUNG TUNNEL MOUTH (owner RULINGS 2026-11-30h (1)-(3),
GEML #2348): "I would expect the adjacent ground shape in the patch to run
uninterrupted through there and weld to the back of the tunnel mouth
objects".

A mouth hung from its scene's datum (``Tunnel.mouth_back``: its back plates'
triangles, ``airport/hung_face``) states the ground behind it:

* :func:`back_pins` -- every vertex of its level piece (``planar/
  entrance_skirt.mouth_back``) stands on the plates: the runway's strip, a
  perimeter road and the free ground that share the plates' edge weld to it.
  A vertex an airside PAVEMENT carries is never pinned (airside is king);
* :func:`road_climb` -- a perimeter road crossing the mouth's top climbs to
  the plates and back down at ``[tunnel] ramp_max_grade``: the ground its
  ramp law grades it to (``constraints/road_ramp``) is that climb where it
  stands over the DEM;
* :func:`strip_rows` -- the strip and the roads between the airside pavement
  and the back run UNINTERRUPTED: no vertex of them in the plates' reach
  along the bore stands more than ``[placement] split_tol_m`` under the
  straight line from the pavement's edge to the plates' edge.  The ground
  follows; the pavement and the back never move for it.

Nothing here names a pack, a resource or an airport; every number is a law
value.
"""
from __future__ import annotations

import typing as _t

from ..geom import exact
from ..geom.plates import plates_plan, plates_z
from ..law.tables import is_structure_role, role_side
from ..model.constraints import Linear, Source
from ..model.mouth_back import level_pieces
from ..model.planar import ROAD_ROLES
from ..model.structures import SKIRT_ROLE

__all__ = ["back_pins", "road_climb", "strip_rows"]

#: the adjacent ground's role: graded, never pavement
_GROUND = "graded_strip"


def _paved(planar, law, fid) -> bool:
    f = planar.faces[fid]
    return f.role not in (_GROUND, SKIRT_ROLE) and not is_structure_role(law, f.role) \
        and role_side(law, f.role) == "airside"


def back_pins(planar, law, tn, core: _t.Iterable[int], vertex_faces,
              pin: _t.Callable[..., None], inputs: tuple) -> int:
    """Pin ``tn``'s level piece (its ``core`` vertices) on its back plates
    (module doc) through ``pin(v, z, src, senior)``; the number pinned."""
    src = Source("structures", "tunnel mouth back (RULINGS 2026-11-30h (2)): the ground "
                 "behind a mouth welds to its top rear edge", inputs)
    n = 0
    for v in sorted(core):
        z = plates_z(tn.mouth_back, planar.vertices[v].xy)
        if z is not None and not any(_paved(planar, law, f) for f in vertex_faces[v]):
            pin(v, z, src, senior=True)
            n += 1
    return n


def _paved_edges(planar, law, box) -> list[tuple[int, int]]:
    """Every ring edge of the airside pavement whose box meets ``box``."""
    out = []
    for fid, f in planar.faces.items():
        if not _paved(planar, law, fid) or f.role == "building":
            continue
        ring = list(planar.ring_vertices(f.ring))
        for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
            (x0, y0), (x1, y1) = planar.vertices[a].xy, planar.vertices[b].xy
            if max(x0, x1) >= box[0] and min(x0, x1) <= box[2] \
                    and max(y0, y1) >= box[1] and min(y0, y1) <= box[3]:
                out.append((a, b))
    return out


def _ray_hit(p, d, a, b) -> "tuple[float, float] | None":
    """``(distance along the ray, share toward b)`` where the ray from ``p``
    along the unit ``d`` crosses the segment ``a``-``b``, or ``None``."""
    ex, ey = b[0] - a[0], b[1] - a[1]
    det = d[0] * ey - d[1] * ex
    if abs(det) < 1e-12:
        return None
    wx, wy = a[0] - p[0], a[1] - p[1]
    s = (wx * ey - wy * ex) / det
    t = (wx * d[1] - wy * d[0]) / det
    return (s, t) if s > 1e-9 and -1e-9 <= t <= 1.0 + 1e-9 else None


def strip_rows(planar, law, tn, inputs: tuple) -> list[Linear]:
    """The rows holding the ground between the airside pavement and ``tn``'s
    back uninterrupted (module doc); ``[]`` where no pavement stands behind
    the mouth within ``[tunnel] mouth_standoff_m``."""
    from shapely.geometry import LineString
    if not getattr(tn, "mouth_back", ()) or len(tn.axis) < 2:
        return []
    (x0, y0), (x1, y1) = tn.axis[0], tn.axis[1]
    L = exact.hypot(x1 - x0, y1 - y0) or 1.0
    into = ((x0 - x1) / L, (y0 - y1) / L)
    reach = float(law.tables.structures.tunnel.mouth_standoff_m)
    tol = float(law.tables.structures.placement.split_tol_m)
    plan = plates_plan(tn.mouth_back)
    bx = plan.buffer(reach).bounds
    edges = _paved_edges(planar, law, bx)
    src = Source("structures", "tunnel mouth back (RULINGS 2026-11-30h (1)): the adjacent "
                 "ground runs uninterrupted to the mouth's back", inputs)
    out: list[Linear] = []
    for v, vx in planar.vertices.items():
        p, fids = vx.xy, vx.incident_faces
        if not (bx[0] <= p[0] <= bx[2] and bx[1] <= p[1] <= bx[3]):
            continue
        roles = {planar.faces[f].role for f in fids}
        if not roles or not roles <= {_GROUND, *ROAD_ROLES}:
            continue
        ahead = LineString([p, (p[0] - into[0] * reach, p[1] - into[1] * reach)]).intersection(plan)
        if ahead.is_empty:
            continue
        s_b, near = min((((x - p[0]) * -into[0] + (y - p[1]) * -into[1], (x, y))
                         for g in getattr(ahead, "geoms", [ahead]) for x, y in g.coords))
        hit = min(((h, a, b) for a, b in edges
                   if (h := _ray_hit(p, into, planar.vertices[a].xy, planar.vertices[b].xy))
                   is not None), default=None)
        z = plates_z(tn.mouth_back, near)
        if hit is None or z is None or hit[0][0] + s_b > reach:
            continue
        (s_f, w), a, b = hit
        t = s_f / (s_f + max(0.0, s_b))
        out.append(Linear(((v, 1.0), (a, -(1.0 - t) * (1.0 - w)), (b, -(1.0 - t) * w)),
                          t * z - tol, None, src, follows=v))
    return out


def road_climb(planar, law) -> tuple[dict[int, float], frozenset[int]]:
    """``(level per road vertex, the vertices the strip governs)``: for every
    road sharing a vertex with a hung mouth's level piece, the plates' level
    at their nearest point less ``[tunnel] ramp_max_grade`` times the
    distance to them; and every vertex a :func:`strip_rows` row governs
    (its road law names no level there)."""
    from shapely.geometry import Point
    pieces = level_pieces(planar)
    if not pieces:
        return {}, frozenset()
    grade = float(law.tables.structures.tunnel.ramp_max_grade)
    by_ref: dict[str, list] = {}
    for f in planar.faces.values():
        by_ref.setdefault(f.ref.split("#")[0], []).append(f)
    level: dict[int, float] = {}
    governed: set[int] = set()
    for tn, core in pieces:
        refs = {planar.faces[fid].ref.split("#")[0] for v in core
                for fid in planar.vertices[v].incident_faces
                if planar.faces[fid].role in ROAD_ROLES}
        plan = plates_plan(tn.mouth_back)
        governed |= core
        governed.update(r.follows for r in strip_rows(planar, law, tn, ()))
        for ref in refs:
            for v in {v for f in by_ref[ref] for v in planar.ring_vertices(f.ring)}:
                xy = planar.vertices[v].xy
                z = plates_z(tn.mouth_back, xy) - grade * plan.distance(Point(xy))
                level[v] = max(z, level.get(v, z))
    return level, frozenset(governed)
