"""A TUNNEL MOUTH HUNG FROM ONE DATUM (owner RULINGS 2026-11-30h (2)/(4),
GEML #2348; spec ``docs/specs/geml-mouth-back-20261130.md`` B / C).

An entrance face (``trench_objects.mouth_portals``) whose top is flush with
its object's zero states its ground by that zero (RULINGS 2026-11-06c (3)).
A scene exported from ONE datum hangs its mouths metres under its zero: the
face's own geometry states the mouth there, at the author's levels --

* THE HEADWALL: the object's near-vertical faces crossing the bore within
  the face reach (``entrance_front``), the chain of full-height stations of
  one plane at the bore line -- never the wings, which turn off it or fall;
* THE FOOT: the headwall's lowest point -- the opening's jambs, never a
  wing's lowest vertex; the OPENING the widest gap in the headwall's foot
  line (an arch drawn closed has no gap in the wall itself);
* THE BACK: the near-level solid plates the reach touches, and those that
  share a corner with them, whose top stands within ``[tunnel.object]
  retaining_parapet_m`` of the headwall's top, no steeper than a road on it
  may be (``[tunnel] ramp_max_grade``: a perimeter road climbs over them,
  30h (3)) -- the cover the author drew behind the face, never the wings'
  banks.  The ground behind the mouth
  welds to their rear edge (``planar/mouth_back``).

Nothing here names a pack, a resource or an airport; every number is a law
value.
"""
from __future__ import annotations

import dataclasses as _dc
import math

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon

from . import obj8 as _obj8
from .entrance_front import STEP_M, TURN_DEG, _cross_faces, _zspan
from .object_cut import _face_normals_y
from .portal_objects import opening_span

__all__ = ["HungFace", "hung_face"]


@_dc.dataclass(frozen=True)
class HungFace:
    """One hung mouth read off its headwall (module doc); heights over the
    object's zero, plan in the airport frame."""

    foot_y: float
    top_y: float
    #: the opening: its width and its two edges across the bore
    width_m: float
    edges: tuple
    #: the headwall's plan between the jambs (the mouth stands at its front)
    front: object
    #: the back plates' triangles ``((x, y, y over the zero) x 3, ...)``
    plates: tuple


def _headwall(o, g, xy, into, r: float, law):
    """``(stations, faces' across offsets, z, along, ref angle, foot, top)``
    of the headwall at the bore line (module doc), or ``None``."""
    ob = law.tables.structures.tunnel.object
    flush, wall = float(ob.cover_flush_m), float(ob.shell_floor_min_m)
    got = _cross_faces(o, g, xy, into, r)
    if got is None:
        return None
    acr, z, ang, along = got
    n = int(math.ceil(r / STEP_M))

    def span(s: float, sel):
        lo, hi = _zspan(acr[sel], z[sel], s)
        ok = np.isfinite(lo)
        return (float(lo[ok].min()), float(hi[ok].max())) if ok.any() else None
    every = np.ones(len(acr), bool)
    near = []
    for k in range(-n, n + 1):
        s = k * STEP_M
        q = span(s, every)
        if q is not None and q[1] - q[0] >= wall:
            near.append((abs(s), s, q))
    if not near:
        return None
    s0, (_lo, top) = min(near)[1:]
    lo_s, _hi = _zspan(acr, z, s0)
    at = np.isfinite(lo_s)
    ref = float(ang[at][np.argmax(np.ptp(z[at], axis=1))])
    sel = np.abs((ang - ref + 180.0) % 360.0 - 180.0) <= TURN_DEG
    q0 = span(s0, sel)
    if q0 is None:
        return None
    foot, top = q0

    def full(s: float) -> bool:
        q = span(s, sel)
        return q is not None and q[1] >= top - flush and q[0] <= foot + flush
    a = b = s0
    while full(a - STEP_M):
        a -= STEP_M
    while full(b + STEP_M):
        b += STEP_M
    return (a, b), acr[sel], z[sel], along[sel], foot, top


def _opening(span, acr, z, foot: float, flush: float, grid: float) -> "tuple[float, float] | None":
    """The widest gap between the headwall's vertices standing on its foot
    within its stations ``span``: the opening's two jambs across the bore."""
    on = (z <= foot + 0.25 * flush) & (acr >= span[0] - grid) & (acr <= span[1] + grid)
    s = np.unique(np.round(acr[on], 2))
    if len(s) < 2:
        return None
    k = int(np.argmax(np.diff(s)))
    return float(s[k]), float(s[k + 1])


def _plates(o, g, xy, r: float, law, top: float) -> tuple:
    """The back plates' triangles (module doc) the reach ``r`` of ``xy``
    touches, in the airport frame."""
    from .trench_objects import _near_solids
    tn = law.tables.structures.tunnel
    got = _near_solids(o, g, xy, r)
    if got is None:
        return ()
    px, py, ks = got
    v, t = g.vertices, g.solid
    ny = _face_normals_y(v, t)
    level = ny >= 1.0 / math.hypot(1.0, float(tn.ramp_max_grade))
    high = np.abs(v[t, 1].max(axis=1) - top) <= float(tn.object.retaining_parapet_m)
    grid = float(law.tables.emit.identity.min_distinct_spacing_m)
    tris, corners = [], []
    near = np.zeros(len(t), bool)
    near[ks] = True
    seeds = []
    for k in np.flatnonzero(level & high):
        q = t[k]
        g_ = Polygon(np.c_[px[q], py[q]])
        # a parapet's or a coping's own top is no cover: thinner than the grid
        if g_.area <= 0.0 or 4.0 * g_.area / g_.length < grid:
            continue
        seeds.append(bool(near[k]))
        tris.append(tuple((float(px[i]), float(py[i]), float(v[i, 1])) for i in q))
        corners.append({(round(x, 1), round(y, 1)) for x, y, _z in tris[-1]})
    keep = {k for k, on in enumerate(seeds) if on}
    grow = list(keep)
    while grow:
        c = corners[grow.pop()]
        for j, d in enumerate(corners):
            if j not in keep and c & d:
                keep.add(j)
                grow.append(j)
    return tuple(tris[k] for k in sorted(keep))


def hung_face(o: _obj8.PlacedObject, g: _obj8.ObjGeometry, xy, into, r: float, law
              ) -> "HungFace | None":
    """The hung mouth of ``o`` at the bore end ``xy`` (module doc), or
    ``None``: no headwall a wall's height tall, its top not hanging more
    than ``cover_flush_m`` under the object's zero, no opening one road lane
    wide in its foot, or no back plate behind it."""
    if into is None or g.solid is None or not len(g.solid):
        return None
    tn = law.tables.structures.tunnel
    flush = float(tn.object.cover_flush_m)
    grid = float(law.tables.emit.identity.min_distinct_spacing_m)
    got = _headwall(o, g, xy, into, r, law)
    if got is None:
        return None
    span, acr, z, along, foot, top = got
    if top >= -flush or top - foot < float(tn.object.shell_floor_min_m):
        return None
    gap = _opening(span, acr, z, foot, flush, grid)
    if gap is None or gap[1] - gap[0] < float(tn.lane_width_m):
        return None
    width, edges = opening_span(gap[0], gap[1], xy, into)
    plates = _plates(o, g, xy, r, law, top)
    if not plates:
        return None
    nx, ny = -into[1], into[0]
    segs = []
    for a, zz, s in zip(acr, z, along, strict=True):
        lo, hi = max(float(a.min()), gap[0]), min(float(a.max()), gap[1])
        if hi > lo and zz.max() >= top - flush:
            segs.append(LineString([(xy[0] + s * into[0] + q * nx, xy[1] + s * into[1] + q * ny)
                                    for q in (lo, hi)]).buffer(0.05))
    if not segs:
        return None
    front = shapely.union_all(np.array(segs, dtype=object))
    return HungFace(foot, top, width, edges, front, plates)
