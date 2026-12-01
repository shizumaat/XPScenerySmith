"""A PACK'S HARD PLATE OVER THE WATER IS A DECK, NEVER GROUND (#2156, #2363).

Owner (2026-11-18T03:30Z): "it has a substantial portion of one runway, and
two taxiways that are on bridge decks in the water ... we would need to have
no terrain there, only water under those bridges, which are then seated flush
with the main island and the small island the runway is on."

THE READ, at the load stage, once the terrain models are known (their seat is
MSL and stated before the solve: ``bridged_ground``, ``terrain_model``):

* THE PLATE -- the up-facing ``ATTR_hard`` / ``ATTR_hard_deck`` triangles of
  one placement of a terrain model's frame, near level, at least
  :data:`MIN_AREA_M2` in one plan piece;
* OVER THE WATER -- at least :data:`MIN_WATER_SHARE` of it has no land under
  it: the DEM at or under the sea, the water witness, or a mapped pier
  (``man_made=pier`` area).  The COASTLINE is no witness: it draws a pier
  as land;
* LANDFALLS -- at least two stretches of its edge where the airport's
  pavement runs on onto land.  A plate no pavement drives off is no deck of
  the airport's, and is refused by name.

THE RUNWAY END ON THE DECK: its threshold elevation is a WITNESS, never a pin
(the pier's plate and the published threshold cannot both hold; the owner
asked for the weld).  The runway's pin moves to where it leaves the deck, at
the plate's top there (``RunwayEnd.pin_source`` :data:`PIN_SOURCE`, the value
read kept as ``cifp_elev_m``), so every reader of the pin -- the rows, the
chord, the route reach, the report -- reads the one value.

Nothing here names a pack or an airport.  Build-time impact: none without a
terrain model; one plan union and a few thousand DEM samples with one.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import linemerge, unary_union

from ..geom.parts import line_parts, polygon_parts_with_area
from ..model.water_deck import DeckLandfall, WaterDeck
from . import frame_entry as _fe
from .bridged_ground import _to_authored, _tops

__all__ = ["PIN_SOURCE", "MIN_AREA_M2", "MIN_WATER_SHARE", "attach_water_decks", "log_lines",
           "land_reader", "water_share"]

#: ``RunwayEnd.pin_source`` of an end whose pin stands at its deck's edge
PIN_SOURCE = "water_deck"
#: the least plan of one plate piece (m2)
MIN_AREA_M2 = 500.0
#: the least share of it with no land under it
MIN_WATER_SHARE = 2.0 / 3.0
#: an up-facing plate triangle's normal is at least this upright
_LEVEL_NY = 0.99
#: the seams the authored triangles leave between them (m)
_SEAM_M = 0.05
#: the DEM at or under this is the sea's own level, not land (m)
_SEA_M = 0.1
#: the plan's sample lattice (m)
_STEP_M = 10.0
#: land is read this far outside the plate's edge (m)
_LAND_M = (3.0, 8.0, 15.0)
#: the shortest landfall (m)
_MIN_LANDFALL_M = 6.0


def _plates(g: _t.Any, mat, q: float) -> list[Polygon]:
    """The plan pieces of a geometry's level hard plate, in the frame."""
    from .obj8_clip import _union_rings
    tri = np.asarray(g.solid)[np.asarray(g.hardness) > 0]
    if not tri.shape[0]:
        return []
    p = np.asarray(g.vertices, dtype=float)[tri][:, :, :3]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    ln = np.linalg.norm(n, axis=1)
    p = p[(ln > 0.0) & (np.abs(n[:, 1]) >= _LEVEL_NY * ln)]
    u = _union_rings(p[:, :, [0, 2]]) if p.shape[0] else None
    if u is None:
        return []
    u = u.buffer(_SEAM_M, join_style="mitre").buffer(-_SEAM_M, join_style="mitre")
    placed = _fe.enter([u.simplify(_SEAM_M)], mat, q)[0]
    return [] if placed is None else [
        r for r in polygon_parts_with_area(placed) if r.area >= MIN_AREA_M2]


def _piers(airport: _t.Any):
    """The mapped piers' areas, one geometry (or ``None``)."""
    out = []
    for w in getattr(airport, "osm_ways", ()) or ():
        if (w.tags or {}).get("man_made") != "pier":
            continue
        pts = [tuple(p[:2]) for p in w.points]
        if len(pts) >= 4 and Point(pts[0]).distance(Point(pts[-1])) < 0.5:
            out.append(Polygon(pts).buffer(0.0))
    return shapely.prepared.prep(unary_union(out)) if out else None


def land_reader(airport: _t.Any):
    """``land(xs, ys)``: per point, whether credible LAND stands there
    (module doc, OVER THE WATER)."""
    from .terrain_shaped import dem_many_of
    dem = dem_many_of(airport.dem)
    water = getattr(airport.dem, "is_water_many", None)
    piers = _piers(airport)

    def land(xs, ys) -> np.ndarray:
        xs, ys = np.asarray(xs, float), np.asarray(ys, float)
        out = np.asarray(dem(xs, ys), dtype=float) > _SEA_M      # nan is no land
        if water is not None:
            out &= ~np.asarray(water(xs, ys), dtype=bool)
        if piers is not None:
            for i in np.flatnonzero(out):
                out[i] = not piers.contains(Point(xs[i], ys[i]))
        return out
    return land


def water_share(piece: Polygon, land) -> float:
    """The share of ``piece`` with no land under it (its lattice samples;
    its representative point where none falls in it)."""
    x0, y0, x1, y1 = piece.bounds
    gx, gy = np.meshgrid(np.arange(x0 + 0.5 * _STEP_M, x1, _STEP_M),
                         np.arange(y0 + 0.5 * _STEP_M, y1, _STEP_M))
    gx, gy = gx.ravel(), gy.ravel()
    k = shapely.contains_xy(piece, gx, gy)
    if not k.any():
        p = piece.representative_point()
        gx, gy, k = np.array([p.x]), np.array([p.y]), np.array([True])
    return float(np.mean(~land(gx[k], gy[k])))


def _paved(airport: _t.Any):
    """The airport's pavement and runways, one geometry."""
    polys = [Polygon(p.outer, p.holes).buffer(0.0) for p in airport.pavements
             if len(p.outer) >= 3]
    return unary_union(polys + [Polygon(rw.slab_corners) for rw in airport.runways])


def _outward(piece: Polygon, a, b) -> tuple[float, float]:
    """The unit normal of edge ``a -> b`` pointing off ``piece``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = float(np.hypot(dx, dy)) or 1.0
    ux, uy = dy / n, -dx / n
    mx, my = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
    return (-ux, -uy) if piece.contains(Point(mx + ux * 0.2, my + uy * 0.2)) else (ux, uy)


def _straight(p, q) -> bool:
    """Whether two edge pieces run one way."""
    ax, ay = p[1][0] - p[0][0], p[1][1] - p[0][1]
    bx, by = q[1][0] - q[0][0], q[1][1] - q[0][1]
    return abs(ax * by - ay * bx) <= 0.02 * float(np.hypot(ax, ay) * np.hypot(bx, by))


def _landfalls(piece: Polygon, paved, land, top, step: float, runways) -> list[DeckLandfall]:
    """Every stretch of the plate's outer edge where pavement runs on onto
    land (module doc): the edge cut into ``step`` pieces, each kept where
    pavement stands just outside it and land within :data:`_LAND_M` of it."""
    ring = piece.exterior
    edge = list(shapely.segmentize(ring, step).coords)
    segs = list(zip(edge, edge[1:], strict=False))
    on = [False] * len(segs)
    for k, (a, b) in enumerate(segs):
        ux, uy = _outward(piece, a, b)
        mx, my = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
        if not paved.contains(Point(mx + ux * 1.0, my + uy * 1.0)):
            continue
        if land([mx + ux * d for d in _LAND_M], [my + uy * d for d in _LAND_M]).any():
            on[k] = True
    # a landfall runs to the corner of its edge: the next piece along the
    # same straight edge is the pavement's corner, never a gap of its own
    n = len(segs)
    kept = [LineString(segs[k]) for k in range(n) if on[k] or any(
        on[j] and _straight(segs[j], segs[k]) for j in ((k - 1) % n, (k + 1) % n))]
    out = []
    for ln in line_parts(linemerge(kept)) if kept else ():
        if ln.length < _MIN_LANDFALL_M:
            continue
        pts = np.asarray(ln.coords, dtype=float)[:, :2]
        z = top(pts[:, 0], pts[:, 1])
        live = np.isfinite(z)
        if not live.any():
            continue
        z = np.interp(np.arange(len(z)), np.flatnonzero(live), z[live])
        rw = next((r for r, axis in runways if axis.distance(ln) < 1.0), "")
        out.append(DeckLandfall(tuple((round(float(x), 3), round(float(y), 3), round(float(t), 3))
                                      for (x, y), t in zip(pts, z, strict=True)), rw))
    return out


def _top_reader(g: _t.Any, xy, heading: float, zero: float):
    """``top(xs, ys)``: the hard plate's height (MSL) at frame points, read
    a hand's width inside its own edge where the point itself is off it."""
    tri = np.asarray(g.vertices, dtype=float)[
        np.asarray(g.solid)[np.asarray(g.hardness) > 0]][:, :, :3]

    def top(xs, ys) -> np.ndarray:
        out = np.full(len(xs), np.nan)
        for dx, dy in ((0, 0), (.2, 0), (-.2, 0), (0, .2), (0, -.2),
                       (.5, .5), (.5, -.5), (-.5, .5), (-.5, -.5)):
            miss = ~np.isfinite(out)
            if not miss.any():
                break
            got = _tops(tri, *_to_authored(np.asarray(xs)[miss] + dx,
                                           np.asarray(ys)[miss] + dy, xy, heading))
            out[miss] = got
        return out + zero
    return top


def _decks(airport: _t.Any, cache: _t.Any, law: _t.Any) -> tuple[list[WaterDeck], list[str]]:
    from . import obj8 as _obj8
    rows = getattr(airport, "terrain_models", ()) or ()
    if not rows:
        return [], []
    step = float(law.tables.structures.bridge.abutment_sample_step_m)
    path = {o.id: o.resolved_path for o in airport.dsf_objects}
    place = {o.id: o for o in airport.dsf_objects}
    axes = [(rw.id, LineString([e.xy for e in rw.ends])) for rw in airport.runways]
    decks: list[WaterDeck] = []
    notes: list[str] = []
    land = paved = None
    for oid, dpath, m, lift in rows:
        o = place.get(oid)
        g = cache.geometry(path[oid]) if o is not None and path.get(oid) else None
        if g is None or getattr(m, "ground", "") == "hidden":
            continue
        mat = _obj8.placement_affine(o.xy, o.heading_deg)
        pieces = _plates(g, mat, _fe.quantum(law))
        if not pieces:
            continue
        if land is None:
            land, paved = land_reader(airport), _paved(airport)
            shapely.prepare(paved)
        top = _top_reader(g, o.xy, float(o.heading_deg), float(m.z0) + float(lift or 0.0))
        for p in sorted(pieces, key=lambda q: -q.area):
            if not p.intersects(paved):
                continue
            share = water_share(p, land)
            if share < MIN_WATER_SHARE:
                continue
            falls = _landfalls(p, paved, land, top, step, axes)
            if len(falls) < 2:
                notes.append(f"{oid} {dpath}: {p.area:,.0f} m2 of hard plate over water, "
                             f"{len(falls)} landfall(s) of pavement -- no deck of the airport's")
                continue
            decks.append(WaterDeck(str(oid), str(dpath),
                                   tuple((x, y) for x, y in list(p.exterior.coords)[:-1]),
                                   tuple(tuple((x, y) for x, y in list(h.coords)[:-1])
                                         for h in p.interiors),
                                   tuple(falls), round(share, 3)))
    return decks, notes


def _joint(rw: _t.Any, k: int, plan, falls) -> "tuple[float, float] | None":
    """``(metres from end k, plate top)`` where runway ``rw`` leaves the
    deck its end ``k`` pin stands on, or ``None``."""
    a, b = rw.ends[k].xy, rw.ends[1 - k].xy
    L = rw.length_m
    if L <= 0.0:
        return None
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    s0 = rw.ends[k].pin_along()
    if not plan.contains(Point(a[0] + ux * s0, a[1] + uy * s0)):
        return None
    axis = LineString([a, b])
    best = None
    for f in falls:
        if f.runway != rw.id:
            continue
        ln = LineString([p[:2] for p in f.line])
        hit = axis.intersection(ln.buffer(0.5))
        if hit.is_empty:
            continue
        s = axis.project(hit.centroid)
        if s > s0 and (best is None or s < best[0]):
            z = np.interp(ln.project(hit.centroid),
                          [ln.project(Point(p[:2])) for p in f.line], [p[2] for p in f.line])
            best = (float(s), float(z))
    return best


def _moved_pins(airport: _t.Any, decks: _t.Sequence[WaterDeck]) -> tuple[_t.Any, list[str]]:
    """``airport`` with the pin of every runway end standing on a deck
    moved to where the runway leaves it (module doc)."""
    runways, notes = [], []
    for rw in airport.runways:
        ends = list(rw.ends)
        for d in decks:
            plan = Polygon(d.ring, d.holes)
            for k, e in enumerate(rw.ends):
                hit = _joint(rw, k, plan, d.landfalls)
                if hit is None:
                    continue
                s, z = hit
                ends[k] = _dc.replace(
                    e, threshold_elev_m=round(z, 3), pin_along_m=round(s, 2),
                    pin_source=PIN_SOURCE,
                    cifp_elev_m=e.cifp_elev_m if e.cifp_elev_m is not None
                    else e.threshold_elev_m)
                was = "none" if e.threshold_elev_m is None else f"{e.threshold_elev_m:.3f} m"
                notes.append(f"runway {rw.id} end {e.name} stands on the deck {d.object_id}: its "
                             f"threshold ({was}) is a witness, the runway is pinned at {z:.3f} m "
                             f"where it leaves the deck, {s:.0f} m from the end")
        runways.append(_dc.replace(rw, ends=tuple(ends)) if tuple(ends) != rw.ends else rw)
    return (_dc.replace(airport, runways=tuple(runways)) if notes else airport), notes


def attach_water_decks(airport: _t.Any, cache: _t.Any, law: _t.Any
                       ) -> tuple[_t.Any, list[str]]:
    """``(airport with its decks over water read and the pins of the runway
    ends on them moved, the notes)`` (module doc)."""
    decks, notes = _decks(airport, cache, law)
    if not decks:
        return airport, notes
    airport = _dc.replace(airport, water_decks=tuple(decks))
    airport, moved = _moved_pins(airport, decks)
    return airport, notes + moved


def log_lines(icao: str, decks: _t.Sequence[WaterDeck], notes: _t.Sequence[str]) -> list[str]:
    """The build log's lines: one per deck, one per note."""
    out = [f"[{icao}] deck over water: {d.resource} ({d.object_id}) "
           f"{Polygon(d.ring, d.holes).area:,.0f} m2, {100.0 * d.water_share:.0f} % over water, "
           f"{len(d.landfalls)} landfall(s) at "
           + ", ".join(f"{min(p[2] for p in f.line):.2f}..{max(p[2] for p in f.line):.2f} m"
                       + (f" (runway {f.runway})" if f.runway else "") for f in d.landfalls)
           for d in decks]
    out += [f"[{icao}] deck over water: {n}" for n in notes]
    return out or [f"[{icao}] decks over water: none"]
