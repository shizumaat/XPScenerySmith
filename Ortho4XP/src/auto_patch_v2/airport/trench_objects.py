"""A PACK TRENCH OBJECT AT A MOUTH (owner 2026-10-28, RULINGS 2026-10-28s
(5)/(6), Q255 a / Q256 b; issue #1028, spec ``eddf-tunnel-mouths-spec.md``
E2/E3).

A pack may model a road trench by its WALLS and FLOOR alone: a walled
object whose solids hang at least ``[tunnel.object] shell_floor_min_m``
under its zero and stand no more than ``[bridge] clearance_minimum_m``
above it (no roof, no building over the road), placed with a mapped road's
end — a tunnel way's, or a ``covered=yes`` way's — within
``[tunnel.object] bore_end_tolerance_m`` of its plan.  MEASURED EDDF:
``Tunnel_1.obj`` (walls 85 x 488 m, floor plate 6.0 m under its zero) at
the taxiway bridge west of runway 18's threshold, ``Tunnel_3.obj`` /
``Tunnel_4.obj`` (walls to -6.0 m) at the taxiway bridges east of the
runway 25R threshold; every other tunnel reader refused them ("no floor
plate", "an open ramp", "datum relief") or never screened them.

The object's OUTLINE is the union of its solids' plan (the notch the
author drew, never a box).  Its reader is ``planar/covered_bores``: a
``covered=yes`` way with a trench object at an end is a bore (Q255 a,
amends 2026-09-11aq A).  Q256 b's "graded terrain should come right up to
it on 3 sides with only the road grading down to it's low edge on the
front side" — the zones keeping off the outline — is HELD: measured on
EDDF it regressed the taxiway the object passes under (spec E3).

The depth stays the survey's or the bore law's (20e: the pack portal sets
the mouth only where the ground does not already carry the cutting): an
entrance whose walls hang under a cutting the survey already carries
(:func:`mouth_portals`) takes the surveyed road as its floor (#2194).
Nothing here names a pack, a resource or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import os
import typing as _t

import numpy as np
import shapely
from shapely.geometry import Point
from shapely.strtree import STRtree

from ..model.frame import XY
from . import frame_entry as _fe
from . import obj8 as _obj8
from .hung_face import hung_face
from .obj8_clip import _bulk_polys
from .object_cut import _face_normals_y, _plan_area, _plan_segments

__all__ = ["TrenchObject", "read_trench_objects", "covered_candidates", "mouth_portals",
           "solids_over"]


@_dc.dataclass(frozen=True)
class TrenchObject:
    """One pack trench object at a mapped road end, in the airport frame."""

    object_id: str
    resource: str
    #: the solids' plan union (frame metres)
    outline: object
    #: how far its solids hang under its zero (metres)
    depth_m: float
    #: the mapped road ends within tolerance of it: ``(xy, way id)``
    ends: tuple[tuple[XY, int], ...]


def covered_candidates(osm_ways) -> list:
    """The ways 2026-10-28s (5) may admit as bores: a road or railway mapped
    ``covered=yes`` carrying no ``tunnel`` value (a ``tunnel`` value is read
    by 11aq A alone: ``building_passage`` and its class stay no bore)."""
    return [w for w in osm_ways
            if (w.tags or {}).get("covered") == "yes" and "tunnel" not in (w.tags or {})
            and ("highway" in (w.tags or {}) or "railway" in (w.tags or {}))
            and len(w.points) >= 2]


def _outline(g: _obj8.ObjGeometry, q: float, idx: "np.ndarray | None" = None):
    """The authored plan union of every solid triangle (or of the solid
    triangles ``idx``): the plates' plan polygons and the walls' plan
    segments (a vertical face has no area)."""
    v, t = g.vertices, (g.solid if idx is None else g.solid[idx])
    if t is None or not len(t):
        return None
    parts = list(_bulk_polys(v, t))
    parts += [s.buffer(max(q, 0.05)) for s in _plan_segments(v, t)]
    if not parts:
        return None
    u = shapely.union_all(np.array(parts, dtype=object))
    return u if not u.is_empty else None


def _solid_plan(o: _obj8.PlacedObject, cache: _obj8.ResourceCache, law,
                outlines: "dict[str, object]"):
    """The placed plan of ``o``'s solids (:func:`_outline`; ``outlines``
    memoises the authored one per resource), or ``None``."""
    if o.path not in outlines:
        g = cache.geometry(o.resolved)
        outlines[o.path] = None if g is None else _outline(g, _fe.quantum(law))
    a = outlines[o.path]
    return None if a is None else _fe.enter(
        [a], _obj8.placement_affine(o.xy, o.heading_deg), _fe.quantum(law))[0]


def solids_over(objects: _t.Iterable[_obj8.PlacedObject], cache: _obj8.ResourceCache, law
                ) -> _t.Callable[[_t.Any], _t.Any]:
    """``over(region)``: the part of ``region`` (a plan polygon) the solids
    of the pack's placements stand over (their placed plans)."""
    placed = [o for o in objects if o.resolved is not None and hasattr(o.plan_bbox, "intersects")]
    outlines: dict[str, object] = {}

    def over(region):
        plans = [_solid_plan(o, cache, law, outlines) for o in placed
                 if o.plan_bbox.intersects(region)]
        return shapely.union_all(np.array([p.intersection(region) for p in plans
                                           if p is not None], dtype=object))
    return over


def read_trench_objects(objects: _t.Sequence[_obj8.PlacedObject],
                        cache: _obj8.ResourceCache, law, road_ways,
                        taken: _t.AbstractSet[str] = frozenset()
                        ) -> tuple[list[TrenchObject], list[str]]:
    """Every pack trench object at a mapped road end (module doc), and one
    note per object read."""
    ob = law.tables.structures.tunnel.object
    tol = float(ob.bore_end_tolerance_m)
    top_max = float(law.tables.structures.bridge.clearance_minimum_m)
    ends = [(p, w.id) for w in road_ways for p in (w.points[0], w.points[-1])]
    if not ends:
        return [], []
    tree = STRtree([Point(p) for p, _w in ends])
    outlines: dict[str, object] = {}
    out: list[TrenchObject] = []
    notes: list[str] = []
    for o in objects:
        if (o.resolved is None or o.id in taken or not hasattr(o.plan_bbox, "buffer")
                or _obj8.is_stock_library_resource(o.path)):
            continue
        near = [int(j) for j in tree.query(o.plan_bbox.buffer(tol), predicate="intersects")]
        if not near:
            continue
        vmin, vmax = cache.y_range(o.resolved)[:2]
        if vmin > -float(ob.shell_floor_min_m) or vmax > top_max:
            continue
        if vmax - vmin <= _fe.quantum(law):
            # A PLANE IS NO TRENCH (#2302): a trench is its walls and floor,
            # and a resource with no vertical extent has neither -- a region
            # sheet (RULINGS 2026-08-26 §2.1's "LEMD VOR quads at -50 m").
            # MEASURED LEMD: five one-quad sheets 50 m under their zero,
            # 2.0-2.6 km2 each, read as trench objects at 76 of the
            # airport's 78 tunnel ends; ``entrance_shade`` took their plans
            # out of every cluster pad they covered (pads 50 -> 86 here).
            continue
        placed = _solid_plan(o, cache, law, outlines)
        if placed is None:
            continue
        at = tuple((ends[j][0], ends[j][1]) for j in near
                   if placed.distance(Point(ends[j][0])) <= tol)
        if not at:
            continue
        out.append(TrenchObject(o.id, o.path, placed, -vmin, at))
        notes.append(f"{o.id} {os.path.basename(o.path)}: a trench object (walls "
                     f"{-vmin:.2f} m under its zero, top {vmax:.2f} m) at road end(s) "
                     f"{sorted({w for _p, w in at})}, outline {placed.area:.0f} m2")
    out.sort(key=lambda t: t.object_id)
    return out, sorted(notes)


def _near_solids(o: _obj8.PlacedObject, g: _obj8.ObjGeometry, xy: XY, r: float
                 ) -> "tuple[np.ndarray, np.ndarray, np.ndarray] | None":
    """``(placed x, placed y, solid triangle indices)`` of ``o``'s solids
    whose plan triangle comes within ``r`` of ``xy``, or ``None``."""
    from shapely.geometry import Polygon
    v, t = g.vertices, g.solid
    if t is None or not len(t):
        return None
    a, b, d, e, xo, yo = _obj8.placement_affine(o.xy, o.heading_deg)
    px, py = a * v[:, 0] + b * v[:, 2] + xo, d * v[:, 0] + e * v[:, 2] + yo
    near = np.hypot(px[t] - xy[0], py[t] - xy[1]).min(axis=1) <= r + np.ptp(
        np.stack([px[t], py[t]], axis=-1), axis=1).max(axis=1)
    disc = Point(xy).buffer(r)
    ks = [k for k in np.flatnonzero(near)
          if Polygon(np.c_[px[t[k]], py[t[k]]]).buffer(1e-3).intersects(disc)]
    return (px, py, np.asarray(ks)) if ks else None


def _face_at(o: _obj8.PlacedObject, g: _obj8.ObjGeometry, xy: XY, r: float, law
             ) -> "tuple[float, float, object] | None":
    """The ENTRANCE FACE of ``o`` at the bore end ``xy``: ``(bottom y, top y,
    top plan)`` of its solids whose plan triangle comes within ``r`` of
    ``xy`` — the bottom the lowest of them under the object's zero, the top
    the level of the largest near-horizontal plate bin among them (the
    face's own top, never a parapet rail), its plan placed in the airport
    frame — or ``None`` where no solid stands there."""
    from shapely.geometry import Polygon
    ob = law.tables.structures.tunnel.object
    v, t = g.vertices, g.solid
    got = _near_solids(o, g, xy, r)
    if got is None:
        return None
    px, py, ks_a = got
    bottom = float(v[t[ks_a], 1].min())
    plate = _face_normals_y(v, t[ks_a]) >= ob.plate_normal_y_min
    if not plate.any():
        return bottom, float(v[t[ks_a], 1].max()), None
    tops = v[t[ks_a[plate]], 1].max(axis=1)
    bins: dict[int, float] = {}
    for k, ar in zip(np.floor(tops / ob.plate_bin_m).astype(int).tolist(),
                     _plan_area(v, t[ks_a[plate]]).tolist(), strict=True):
        bins[k] = bins.get(k, 0.0) + ar
    best = max(bins, key=lambda k: bins[k])
    sel = np.floor(tops / ob.plate_bin_m).astype(int) == best
    plan = shapely.union_all(np.array([Polygon(np.c_[px[q], py[q]]).buffer(1e-3)
                                       for q in t[ks_a[plate][sel]]], dtype=object))
    return bottom, float(tops[sel].max()), plan


def _wall_opening(o: _obj8.PlacedObject, g: _obj8.ObjGeometry, xy: XY, into: "XY | None",
                  r: float, law) -> tuple[float, tuple]:
    """An ENTRANCE face's OPENING at the bore end ``xy``: the span across the
    bore (``into``) between the nearest breaks of the face's foot either side
    of the mapped road's line — the across-bore offsets of its solids'
    vertices standing on its bottom (within ``cover_flush_m`` of the lowest
    solid within ``r`` of the end, along the bore no further than those
    solids reach), where its walls and the trench walls meet it, as
    ``(width, (edge, edge))`` (``portal_objects.opening_span``; #1917: the
    ramp stands on the edges, not on the mapped road's line).  ``(0.0, ())``
    where no break bounds it on both sides (owner 2026-11-05 LOWS: "the
    tunnel ramp is not wide enough. Shouldn't its size be set by the tunnel
    mouth object?").  MEASURED LOWS ``domiki_lows_48``: the face's opening
    panel spans 21.2 m between its walls at both ends (each end's two
    carriageways inside it); the mapped road's ramp was 14-15 m."""
    from .portal_objects import across_bore, opening_span
    got = None if into is None else _near_solids(o, g, xy, r)
    if got is None:
        return 0.0, ()
    px, py, near = got
    v, t = g.vertices, g.solid
    along = (px - xy[0]) * into[0] + (py - xy[1]) * into[1]
    across = np.asarray(across_bore(np.c_[px, py], xy, into))
    flush = float(law.tables.structures.tunnel.object.cover_flush_m)
    ks = np.unique(t[near])
    lo, hi = float(along[ks].min()), float(along[ks].max())
    foot = np.unique(t[(v[t, 1].min(axis=1) <= float(v[ks, 1].min()) + flush)
                       & (along[t].max(axis=1) >= lo) & (along[t].min(axis=1) <= hi)])
    foot = foot[(v[foot, 1] <= float(v[ks, 1].min()) + flush)
                & (along[foot] >= lo) & (along[foot] <= hi)]
    left, right = across[foot][across[foot] < 0.0], across[foot][across[foot] > 0.0]
    if not (len(left) and len(right)):
        return 0.0, ()
    return opening_span(float(left.max()), float(right.min()), xy, into)


#: the station spacing of the wall-foot line (#1938 S3: "the lowest solid per 2 m station")
_FOOT_STATION_M = 2.0


def _foot_at(along: "np.ndarray", ys: "np.ndarray", s: float) -> float:
    """The lowest point of the triangles (``along`` / ``ys``: their vertices'
    station and height, shape ``(n, 3)``) on the cross-section at station
    ``s``: the least height of their edges crossing it, or ``inf``."""
    a0, a1 = along, np.roll(along, -1, axis=1)
    y0, y1 = ys, np.roll(ys, -1, axis=1)
    on = (np.minimum(a0, a1) <= s) & (np.maximum(a0, a1) >= s)
    span = np.where(a1 == a0, 1.0, a1 - a0)
    y = np.where(a1 == a0, np.minimum(y0, y1), y0 + (y1 - y0) * (s - a0) / span)
    return float(y[on].min()) if on.any() else math.inf


def _wall_feet(o: _obj8.PlacedObject, g: _obj8.ObjGeometry, xy: XY, into: "XY | None",
               law) -> tuple[float, float]:
    """An ENTRANCE object's WALL REACH and WALL-FOOT GRADE at the bore end
    ``xy`` (#1938, RULINGS 2026-11-13h round 2 S2 / S3): the solids hanging
    ``[tunnel.object] shell_floor_min_m`` or more under its zero, chained
    along the APPROACH (away from ``into``) from the end, run ``reach``
    metres out -- the trench between the pack's own walls -- and the least
    squares slope of their lowest point per 2 m station over that reach
    (both walls) is the grade their feet rise at, as ``(reach, grade)``;
    ``(0.0, 0.0)`` where no such solid stands on the approach.  MEASURED
    EGLL ``Tunnel/10.obj``: wing walls 64 m, feet -6.07 at the portal to
    -1.27 at their end, 7.5 %."""
    v, t = g.vertices, g.solid
    if into is None or t is None or not len(t):
        return 0.0, 0.0
    a, b, d, e, xo, yo = _obj8.placement_affine(o.xy, o.heading_deg)
    px, py = a * v[:, 0] + b * v[:, 2] + xo, d * v[:, 0] + e * v[:, 2] + yo
    along = -((px - xy[0]) * into[0] + (py - xy[1]) * into[1])
    deep = t[v[t, 1].min(axis=1) <= -float(law.tables.structures.tunnel.object.shell_floor_min_m)]
    if not len(deep):
        return 0.0, 0.0
    lo, hi = along[deep].min(axis=1), along[deep].max(axis=1)
    reach = 0.0
    for k in np.argsort(lo):           # chained from the end: a wall the reach meets
        if lo[k] > reach + _FOOT_STATION_M:
            break
        reach = max(reach, float(hi[k]))
    if reach <= _FOOT_STATION_M:
        return 0.0, 0.0
    ss = np.arange(0.0, reach + 1e-9, _FOOT_STATION_M)
    feet = [(s, _foot_at(along[deep], v[deep, 1], float(s))) for s in ss]
    feet = [(s, f) for s, f in feet if math.isfinite(f)]
    if len(feet) < 2:
        return float(reach), 0.0
    slope = float(np.polyfit([s for s, _f in feet], [f for _s, f in feet], 1)[0])
    return float(reach), max(0.0, slope)


#: a face top with more of its plate than this beyond the face reach is a lid
_LID_SHARE = 0.05


def _face_top(plan, xy: XY, into: "XY | None", r: float):
    """An entrance face's OWN top (RULINGS 2026-11-06c (3)): its top plate
    ``plan`` when it lies within ``r`` of the bore end ``xy`` ALONG the
    bore (``into``) -- a headwall's top, the ground behind it the cover --
    else ``None``: a plate running on along the bore is a lid or a deck the
    road passes under (measured ENGM ``Ham2``: a 1,665 m2 top 70 m out of
    its end), which keeps its mapped mouth and no skirt."""
    if plan is None or into is None:
        return None
    from shapely.geometry import Polygon
    ax, ay = into
    nx, ny = -ay, ax
    w = 1000.0
    band = Polygon([(xy[0] - ax * r - nx * w, xy[1] - ay * r - ny * w),
                    (xy[0] + ax * r - nx * w, xy[1] + ay * r - ny * w),
                    (xy[0] + ax * r + nx * w, xy[1] + ay * r + ny * w),
                    (xy[0] - ax * r + nx * w, xy[1] - ay * r + ny * w)])
    if plan.difference(band).area > _LID_SHARE * plan.area:
        return None
    return plan


def _cover_over(plan, dem_z) -> "float | None":
    """The surveyed ground over a face's top: the highest DEM sample over its
    plan (its vertices and an inner point; ``portal_objects`` reads a roof's
    cover the same way)."""
    if plan is None or plan.is_empty:
        return None
    pts = [plan.representative_point().coords[0]]
    for q in getattr(plan, "geoms", [plan]):
        pts.extend(q.exterior.coords)
    zs = [float(dem_z(x, y)) for x, y in pts]
    zs = [z for z in zs if not math.isnan(z)]
    return max(zs) if zs else None


def _ground_max(dem_z, xy: XY, r: float) -> float:
    """The highest ground within ``r`` of ``xy`` (a 1 m-spaced sample)."""
    n = int(math.ceil(r))
    zs = [float(dem_z(xy[0] + i, xy[1] + j)) for i in range(-n, n + 1)
          for j in range(-n, n + 1) if i * i + j * j <= r * r]
    zs = [z for z in zs if not math.isnan(z)]
    return max(zs) if zs else math.inf


def _misread_face(o, g, xy: XY, into, r: float, law, bottom: float, outline, dem_z,
                  walled: bool, floor: float) -> tuple[float, tuple, bool, float, object]:
    """``(opening width, edges, walled, floor)`` of an entrance face whose
    opening read under one road lane (owner RULINGS 2026-11-16a: a misread;
    "the reader falls back to the object's walls"): the opening JAMB TO JAMB
    from the bore line (``entrance_front.jamb_to_jamb``; none where that too
    is under a lane), and where the face stands a wall's height at the bore
    line, a WALLED face whose zero stands on the ground its walls retain --
    the highest ground within ``r`` of the end (:func:`_ground_max`, the
    reach a face is read in) -- its floor that zero plus its bottom, and its
    PLAN its solids within ``r`` of the end (:func:`_wall_plan`, #2099 F2
    P1a: the plan is the wall, so the mouth stands at its front; the last
    element, ``None`` for no walled face): the
    ground behind it is graded to its zero (``planar/entrance_skirt``,
    ``constraints/airside_top``; owner item 6 "terrain on the back side does
    not grade to the back of the mouth").  MEASURED CYYZ ``Tx_E``: the
    anchor stands on the wall, the DEM there is the slope's middle (167.89)
    4 m under the taxiway it retains; its floor read 160.93 against the
    junction in front of it at 164.8."""
    from .entrance_front import jamb_to_jamb
    ob = law.tables.structures.tunnel.object
    lane = float(law.tables.structures.tunnel.lane_width_m)
    width, edges, top = jamb_to_jamb(o, g, xy, into, r, law, bottom, outline)
    if width < lane:
        width, edges = 0.0, ()
    ground = _ground_max(dem_z, xy, r)
    if top - bottom < float(ob.shell_floor_min_m) or not math.isfinite(ground):
        return width, edges, walled, floor, None
    return width, edges, True, ground + bottom, _wall_plan(o, g, xy, r)


def _wall_plan(o, g, xy: XY, r: float):
    """#2099 F2 P1a: THE PLAN OF A FACE THE RE-READ WALLS IS ITS WALL -- the
    union of ``o``'s solids within ``r`` of ``xy`` (``_near_solids``),
    clipped to that reach, or ``None``.  Its top plates alone left the
    mouth 0.79 m behind the wall's front (MEASURED CYYZ ``Tx_E``: the
    parapet plates span -2.28..+1.99 m across a 1.01 m wall)."""
    from shapely.geometry import Polygon
    got = _near_solids(o, g, xy, r)
    if got is None:
        return None
    px, py, ks = got
    u = shapely.union_all(np.array([Polygon(np.c_[px[q], py[q]]).buffer(1e-3)
                                    for q in g.solid[ks]], dtype=object))
    u = u.intersection(Point(xy).buffer(r))
    return None if u.is_empty or u.area <= 0.0 else u


#: the least share of a decked bore the pack's solids stand over
DECKED_SHARE = 0.5


def _decked_bores(tunnel_ways, objects, cache: _obj8.ResourceCache, law
                  ) -> _t.Callable[[int], bool]:
    """``decked(way id)``: the pack's solids stand over half the mapped bore
    or more, one lane either side of its line (the deck is read, never
    assumed: ``planar/pinned_span``, #2348); read once per bore asked for."""
    from shapely.geometry import LineString
    half = float(law.tables.structures.tunnel.lane_width_m)
    lines = {int(w.id): LineString(w.points) for w in tunnel_ways if len(w.points) >= 2}
    over = solids_over(objects, cache, law)
    held: dict[int, bool] = {}

    def decked(wid: int) -> bool:
        if wid not in held:
            band = lines[wid].buffer(half, cap_style="flat")
            held[wid] = not band.is_empty and over(band).area >= DECKED_SHARE * band.area
        return held[wid]
    return decked


def _ground_ahead(hung, into: XY, r: float, dem_z) -> "float | None":
    """The surveyed road IN FRONT of a hung face: the median DEM out along
    the bore from its front, over ``r``, down the opening's middle."""
    (x0, y0), (x1, y1) = hung.edges
    mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    s = min((qx - mx) * into[0] + (qy - my) * into[1]
            for g in getattr(hung.front, "geoms", [hung.front]) for qx, qy in g.exterior.coords)
    zs = [float(dem_z(mx + into[0] * (s - k), my + into[1] * (s - k)))
          for k in range(1, int(math.ceil(r)) + 1)]
    zs = [z for z in zs if not math.isnan(z)]
    return float(np.median(zs)) if zs else None


def mouth_portals(trenches: _t.Sequence[TrenchObject], objects: _t.Sequence[_obj8.PlacedObject],
                  cache: _obj8.ResourceCache, law, tunnel_ways, dem_z) -> list:
    """#1747 (owner ruling 2026-11-03 "yes"; RULINGS 2026-11-03e (15), Q-A
    2026-11-05 "the floor at the PORTAL"; Q256 b, 2026-10-28s (6)): a trench
    object standing at a MAPPED TUNNEL's end is that bore's ENTRANCE: the
    road at the mouth grades to the object's bottom AT THE PORTAL.  One pin
    (``portal_objects.Portal``) per such end, read off the object's FACE
    there (:func:`_face_at`, within TWICE ``[tunnel.object]
    bore_end_tolerance_m`` of the end — ``read_portals``' reach for a face,
    which may stand the tolerance off the end either side: LOWS's west face
    stands 8 m out of its mapped end).

    A FACE IS SEATED WITH ITS TOP ON THE GROUND OVER IT, ITS BOTTOM ON THE
    FLOOR: where the solids there top out flush with the object's zero
    (``cover_flush_m``) and hang a wall's height (``shell_floor_min_m``)
    under it, ``floor_z`` = the surveyed ground over the face's top
    (:func:`_cover_over`) less the face's height (top − bottom), and
    ``bottom_y`` the face's bottom under the object's zero, so the object
    stage seats that face at the floor (``Tunnel.portal_seat``).  A WALLED
    entrance whose top is NOT flush (a coping standing over its zero) keeps
    its floor at the pack's zero plus its bottom and publishes ``bottom_y``
    too (#1938 S4, RULINGS 2026-11-13h round 2), so its body is seated by
    the ENTRANCE record at the pack's own zero -- never by the roofed
    portal's (zero on the floor), which buried EGLL ``Tunnel/10.obj``; it
    has no face top (no skirt, no airside top).  Any other entrance (a floor
    plate, a sheet) keeps its bottom at the pack's zero and publishes none.
    Each pin carries the object's wall reach and wall-foot grade along the
    approach (:func:`_wall_feet`).  MEASURED
    LOWS (1.0.465): the floor was read at the pack's own zero — 4.0 m over
    the ground at the face (its zero is the DEM at the anchor 650 m away) —
    giving a 0.5 m "ramp" 12-24 m long (a pit), while the object stage set
    the face's bottom on the apron, 5 m proud: neither seated the mouth.

    An opening read under one road lane (``[tunnel] lane_width_m``), and
    not none at all, is a MISREAD (owner RULINGS 2026-11-16a: "The narrowest
    tunnel should be one lane road width, anything under that is probably an
    incorrect read"): the face is re-read off its walls
    (:func:`_misread_face`): its opening jamb to jamb from the bore line, none
    where that too is under a lane, and a face standing a wall's height there
    walled, its zero on the ground its walls retain; the pin says so
    (``Portal.opening_misread``).  MEASURED CYYZ ``Tx_A`` / ``Tx_E``: a
    full-height headwall across the bore, no break in its foot, read 0.39 m;
    jamb to jamb 24.0 / 49.5 m.

    An end with no solid within that reach is no entrance, nor is one
    whose solids there stand more than ``[placement] split_tol_m`` over the
    highest ground in that reach at the pack's zero (a building on the
    bore), and an edge-wall bridge is never one."""
    from .hanging_objects import edge_wall_reading
    from .portal_objects import Portal, _bore_dirs
    into = _bore_dirs(tunnel_ways)
    ob = law.tables.structures.tunnel.object
    tol = float(ob.bore_end_tolerance_m)
    flush, floor_min = float(ob.cover_flush_m), float(ob.shell_floor_min_m)
    split_tol = float(law.tables.structures.placement.split_tol_m)
    lane = float(law.tables.structures.tunnel.lane_width_m)
    clear = float(law.tables.structures.tunnel.clearance_m)
    bores = {int(w.id) for w in tunnel_ways}
    by_id = {o.id: o for o in objects}
    decked = _decked_bores(tunnel_ways, objects, cache, law)
    out = []
    for t in trenches:
        n0 = len(out)
        o = by_id.get(t.object_id)
        g = None if o is None else cache.geometry(o.resolved)
        if g is None or edge_wall_reading(o, g, law) is not None:
            # an EDGE-WALL BRIDGE pins by its back's crossing, never by an
            # end's distance (``read_portals``; owner RULINGS 2026-10-28d)
            continue
        zero = float(o.anchor_z + o.agl_m)
        faces: list = []
        for xy, wid in t.ends:
            if int(wid) not in bores:
                continue
            face = _face_at(o, g, xy, 2.0 * tol, law)
            end_into = into.get(((float(xy[0]), float(xy[1])), int(wid)))
            ground = float(dem_z(xy[0], xy[1]))
            if face is None or np.isnan(ground):
                continue
            bottom, top, plan = face
            if zero + bottom > _ground_max(dem_z, xy, 2.0 * tol) + split_tol:
                # its solids there stand OVER the ground: a building on the
                # bore, never the mouth's road (LOWS's north house plates
                # stood 8.5 m over bore -328's end)
                continue
            # A FACE: its top flush with the object's own zero (``cover_flush_m``)
            # over a wall's height (``shell_floor_min_m``) of solids.  A
            # floor plate deep under the zero (LFLL ``TGV_LY_13``: top -10.01,
            # bottom -10.06) or a shallow sheet is no face: its bottom stays
            # where the pack's zero puts it
            width, edges = _wall_opening(o, g, xy, end_into, 2.0 * tol, law)
            walled = top - bottom >= floor_min
            cover = _cover_over(plan, dem_z) if walled and abs(top) <= flush else None
            floor = (zero + bottom) if cover is None else cover - (top - bottom)
            # 20e (#2194): where the survey ALREADY CARRIES THE CUTTING -- the
            # ground at the end a wall's height under the face's top -- walls
            # hanging below it are the author's skirt, never the road: the
            # floor is the surveyed road there and the face keeps its seat
            # (its bottom read from that floor, so ``portal_seat`` is unmoved)
            # ... a road's clearance under the face's top at least
            # (``[tunnel] clearance_m``): a survey a wall's height under it
            # carries no road under the portal, the walls are its cutting
            # (MEASURED KLAX 1.0.569 ``Underpass_1.obj``: the coarse survey
            # 2.4 m under the face, the 6.4 m walls read as a skirt, the
            # mouth 4 m too high and the storey pad beside it with it)
            seat = floor - bottom
            if walled and seat + top - ground >= max(floor_min, clear) \
                    and floor < ground - floor_min:
                floor, bottom = ground, ground - seat
            # RULINGS 2026-11-16a: an opening under one road lane is a misread;
            # the face is re-read off its walls (:func:`_misread_face`)
            misread = 0.0 < width < lane
            reseat = False
            if misread:
                width, edges, re_walled, re_floor, re_plan = _misread_face(
                    o, g, xy, end_into, 2.0 * tol, law, bottom, t.outline, dem_z, walled, floor)
                # #2099 F2 P0: the re-read SEATS only a face its own read did
                # not wall; a face its own read walls keeps its floor, cover,
                # top and plan (only its opening is re-read jamb to jamb).
                # Its top at grade is then its zero (the walls' top; a
                # parapet over the opening stands proud of the ground)
                if not walled:
                    reseat = re_walled
                    walled, floor, plan = re_walled, re_floor, re_plan
                    if plan is not None:
                        cover, top = floor - bottom, 0.0
            # 30h (2)/(4), #2348: a face HUNG under its object's datum states its
            # own foot and the ground behind it (``airport/hung_face``), unless
            # the pack decks the bore (a bridge, 2026-11-20o / #2348)
            hung = None if not walled or cover is not None or misread \
                else hung_face(o, g, xy, end_into, 2.0 * tol, law)
            if hung is not None and decked(int(wid)):
                hung = None
            if hung is not None:
                front = _ground_ahead(hung, end_into, 2.0 * tol, dem_z)
                floor, bottom = zero + hung.foot_y, hung.foot_y
                if front is not None and seat + hung.top_y - front >= max(floor_min, clear) \
                        and floor < front - floor_min:
                    floor, bottom = front, front - seat     # 20e, on the road in front
                width, edges = hung.width_m, hung.edges
            reach, foot = _wall_feet(o, g, xy, end_into, law)
            out.append(Portal(o.id, o.path, (float(xy[0]), float(xy[1])), int(wid),
                              ground - floor, 0.0, (float(xy[0]), float(xy[1])),
                              floor_z=float(floor), opening_m=width, opening_xy=edges,
                              # #1938 S4: a WALLED entrance publishes its bottom
                              # flush or not -- its body takes the ENTRANCE seat
                              # (zero = floor - bottom), never a roofed portal's
                              bottom_y=float(bottom) if walled else None,
                              wall_reach_m=reach, foot_grade=foot,
                              opening_misread=misread, wall_reseat=reseat,
                              face_plan=hung.front if hung is not None else
                              None if cover is None else _face_top(
                                  plan, xy, end_into, 2.0 * tol),
                              face_top_z=zero + hung.top_y if hung is not None else
                              None if cover is None else float(cover),
                              back=() if hung is None else tuple(
                                  tuple((x, y, zero + h) for x, y, h in tri)
                                  for tri in hung.plates),
                              top_plan=None if cover is None else plan))
            faces.append((len(out) - 1, xy, end_into, bottom, top))
        out[n0:] = _with_fronts(out[n0:], faces, o, g, t, 2.0 * tol, law, n0)
    return out


def _with_fronts(pins: list, faces: list, o, g, t, r: float, law, n0: int) -> list:
    """``pins`` (one trench object's) with each walled face's FRONT
    (``airport/entrance_front``, #2062 R3b C) wider than its opening: the
    object's other ends' openings are no front."""
    from .entrance_front import front_of
    out = list(pins)
    for k, xy, into, bottom, top in faces:
        p = out[k - n0]
        others = [q.opening_xy for j, q in enumerate(out) if j != k - n0 and q.opening_xy]
        w, ends = front_of(o, g, xy, into, r, law, p.opening_xy, bottom, top, others, t.outline)
        grid = float(law.tables.emit.identity.min_distinct_spacing_m)
        if ends and w > p.opening_m + grid:
            out[k - n0] = _dc.replace(p, front_xy=ends, front_m=float(w))
    return out
