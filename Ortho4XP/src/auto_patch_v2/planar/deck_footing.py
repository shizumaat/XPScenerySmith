"""A FRAME'S FOOTING IS NOT ITS ROAD, AND ITS OWN BODY IS NO PAD (#2363 R3;
owner RULINGS 2026-10-30a (2), 2026-11-17a (1); ``planar/deck_bridge``'s
sibling).

Two readings of a pack HARD DECK the airport's pavement drives across
(``deck_bridge.DeckBridge``), each once, before the structure pass:

* THE FOOTING (:func:`footed`).  A frame reaching the road states it by its
  lowest solid (30a (2), 20am) -- but a pack may stand its bridge on outer
  walls running on UNDER the road, and its other walls ON it.  Those walls
  are the road's witness: where the frame's bottom is reached only by a wall
  on each side (and it models no floor between them there: K2, a modelled
  floor IS the road), every wall line between that pair stands at one level
  (``placement.split_tol_m``), that level is ``[channel]
  object_min_depth_m`` or more over the bottom and clears ``[tunnel]
  clearance_m`` under the deck's top, the bottom is no road and the trench's
  walls are the pair -- never two carriageway dividers.  A FOOTED FRAME IS
  RIGID (spec ramp2 R1): THE FLOOR is always the level its inner walls stand
  on.  ITS ZERO IS STATED where the road under it is surveyed (R2,
  :func:`_surveyed_road`: the median of every mapped road's reading at the
  deck's two side edges, ``survey_deck_cut``, never under the deck, Q344 a;
  on a lidar or fine terrain model, where every road clears the clearance
  there and, read from the pre-solve estimate, lies between the footing's
  bottom and the level the walls stand on): the frame's y 0 stands at
  ``road - stand``
  (``DeckBridge.zero_z``), its deck at that plus its top -- the author's
  walls on the real road, the deck where they put it.  Elsewhere the zero
  is the solve's.  MEASURED RJTT ``taxibge.obj``: lowest solid y -5.95, ten
  lines of walls between its outer pair all standing at y 0, deck +6.05;
  lidar road 0.54 at the edges, taxiway 8.6-9.1 beside the deck: deck 6.59.
* ITS OWN BODY (:func:`own_pads_off`).  The pad a bridge's own body makes
  (its footprint read as a building's) stands under its deck: it never
  blocks the road passing under that bridge.  A pad is the bridge's own
  where pad and ring each cover at least half of the other; it is dropped
  where a mapped road passes under the deck, and its ground is the deck's
  (``deck_bridge.deck_ground``).  A building standing beside or under a
  deck covers no half of its ring and stays a rim.  MEASURED RJTT
  ``building56``: 37,792 m2 over the ring's 37,875.

Nothing here names an airport, a pack or a resource.
"""
from __future__ import annotations

import dataclasses as _dc
import statistics
import typing as _t

from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from ..airport.deck_signature import is_bridge_way
from ..airport.obj8 import _to_frame
from ..classify.pad_touch import without_pads
from ..geom.wall_lines import project_span
from ..law import Law
from ..law.tables import FLAT_CLASS_FINE, FLAT_CLASS_LIDAR
from ..model.structures import DeckBridge, is_generated
from .deck_walls import _frame_tris, inner_faces, wall_faces
from .structure_approach import carriageway_width_m

__all__ = ["footed", "own_pads_off"]

#: pad and ring each cover this share of the other: the bridge's own body
_OWN_SHARE = 0.5
#: a wall line's plan thickness (m)
_THIN_M = 0.5


def _standing_lines(cache, frame, db: DeckBridge, rw, nw, pair) -> list[float]:
    """The foot (authored y) of every wall line of ``frame`` standing strictly
    between the footing ``pair`` along the road (module doc)."""
    s0, s1 = project_span(db.ring, rw)
    ua, ub = pair
    lines: dict[int, list[tuple[float, float, float]]] = {}
    for q in frame:
        got = _frame_tris(cache, q)
        if got is None:
            continue
        v, tris, _owner = got
        for t in tris:
            p = [_to_frame(q.xy, q.heading_deg, float(v[i][0]), float(v[i][2])) for i in t]
            us = [x * nw[0] + y * nw[1] for x, y in p]
            ss = [x * rw[0] + y * rw[1] for x, y in p]
            if max(us) - min(us) > _THIN_M or max(ss) - min(ss) <= _THIN_M or \
                    not ua + _THIN_M < us[0] < ub - _THIN_M:
                continue
            ys = [float(v[i][1]) for i in t]
            if max(ys) - min(ys) > _THIN_M:
                lines.setdefault(round(us[0] / _THIN_M), []).append(
                    (min(ys), max(min(ss), s0), min(max(ss), s1)))
    feet = []
    for rows in lines.values():
        if LineString([(s0, 0.0), (s1, 0.0)]).intersection(unary_union(
                [LineString([(a, 0.0), (b, 0.0)]) for _y, a, b in rows if b > a])
                ).length >= 0.5 * (s1 - s0):
            feet.append(min(y for y, _a, _b in rows))
    return feet


def _surveyed_road(db: DeckBridge, airport, law: Law) -> "float | None":
    """The surveyed road under ``db`` (module doc, THE FLOOR), or ``None``."""
    from ..law import inset_class
    from .survey_deck_cut import _edge_roads, _roads
    if db.deck_z is None or getattr(airport, "dem", None) is None or \
            inset_class.ground_class(airport, law) not in (FLAT_CLASS_LIDAR, FLAT_CLASS_FINE):
        return None
    clear = float(law.tables.structures.tunnel.clearance_m)
    zs: list[float] = []
    for b in _roads(airport, law):
        width = max(carriageway_width_m(w.tags, law) for w in b.ways)
        got = _edge_roads(db, b.line, width, airport)
        if got is None:
            continue
        if float(db.deck_z) - max(got[3:]) < clear:
            return None
        zs.extend(got[3:])
    return statistics.median(zs) if zs else None


def footed(db: DeckBridge, cache, frame, airport, law: Law, r, n,
           notes: list[str]) -> DeckBridge:
    """``db`` with the level its inner walls stand on as its floor, the
    footing's walls as its walls and its zero stated on a surveyed road
    where its frame's bottom is a FOOTING (module doc), else ``db``.  A
    floor the frame does not state (``floor_min_m``) is the ladder's and not
    asked."""
    omd = float(law.tables.structures.channel.object_min_depth_m)
    top = 0.5 * (db.top_a + db.top_b)
    reach = top - float(law.tables.structures.tunnel.clearance_m) - db.bottom_y
    if db.floor_min_m or reach < omd:
        return db
    walls = wall_faces(cache, frame, db.bottom_y, db.bottom_y + omd, r, n)
    if not walls or walls[3]:
        return db                              # no footing, or it models the floor there
    rw, nw, faces, _floor = walls
    u, s = project_span(db.ring, nw), project_span(db.ring, rw)
    pair = inner_faces(faces, *s, 0.5 * (u[0] + u[1]), u)
    if None in pair:
        return db
    feet = _standing_lines(cache, frame, db, rw, nw, pair)
    tol = float(law.tables.structures.placement.split_tol_m)
    if not feet or max(feet) - min(feet) > tol or not omd <= min(feet) - db.bottom_y <= reach:
        return db
    stand = min(feet)
    road = _surveyed_road(db, airport, law)
    # read in the estimate's frame, the road lies between the footing's
    # bottom and the level the walls stand on: the footing reaches it
    zero = road - stand if road is not None and \
        db.bottom_y < top - (float(db.deck_z) - road) <= stand else None
    said = "" if zero is None else \
        f"; it stands on the surveyed road {road:.2f}: deck {zero + top:.2f}, " \
        f"{abs(float(db.deck_z) - zero - top):.2f} m " \
        f"{'under' if zero + top < float(db.deck_z) else 'over'} the taxiway's survey " \
        f"{float(db.deck_z):.2f}"
    notes.append(f"{db.object_id} {db.resource.rsplit('/', 1)[-1]}: its outer walls reach "
                 f"{stand - db.bottom_y:.2f} m under the level its {len(feet)} inner wall lines "
                 f"stand on -- a footing; the floor is that level, {top - stand:.2f} m under "
                 f"the deck{said} (#2363)")
    keep = tuple(f for f in faces if min(abs(f[0] - pair[0]), abs(f[0] - pair[1])) <= _THIN_M)
    if zero is not None:
        db = _dc.replace(db, zero_z=zero, deck_z=zero + top)
    return _dc.replace(db, bottom_y=stand, walls=(rw, nw, keep, ()))


def _road_under(ring: Polygon, roads: _t.Sequence[LineString]) -> bool:
    return any(ln.intersection(ring).length > 1.0 for ln in roads)


def own_pads_off(classification, decks: _t.Sequence[DeckBridge], airport
                 ) -> tuple[_t.Any, list[str]]:
    """``(classification without the pads the bridges' own bodies make,
    notes)`` (module doc)."""
    if classification is None or airport is None or not decks:
        return classification, []
    pads: dict[str, list[Polygon]] = {}
    for c in classification.cells:
        if c.role == "building" and len(c.ring) >= 3:
            p = Polygon(c.ring, c.holes)
            pads.setdefault(c.ref, []).append(p if p.is_valid else p.buffer(0.0))
    plans = {ref: unary_union(ps) for ref, ps in pads.items()}
    roads = None
    own: set[str] = set()
    notes: list[str] = []
    for db in decks:
        if is_generated(db):
            continue
        ring = Polygon(db.ring)
        ring = ring if ring.is_valid else ring.buffer(0.0)
        for ref, p in plans.items():
            if ref in own or not p.intersects(ring) or \
                    p.intersection(ring).area < _OWN_SHARE * max(p.area, ring.area):
                continue
            if roads is None:
                roads = [LineString(w.points) for w in getattr(airport, "osm_ways", None) or ()
                         if (w.tags or {}).get("highway") and len(w.points) >= 2
                         and not is_bridge_way(w.tags or {})]
            if _road_under(ring, roads):
                own.add(ref)
                notes.append(f"{db.object_id}: {ref} ({p.area:,.0f} m2 over the deck's "
                             f"{ring.area:,.0f}) is the bridge's own body, no pad: the road "
                             f"passes under it (#2363)")
    if not own:
        return classification, []
    cells = without_pads([c for c in classification.cells
                          if not (c.role == "building" and c.ref in own)], own)
    return _dc.replace(classification, cells=tuple(
        _dc.replace(c, id=i) for i, c in enumerate(cells))), notes
