"""THE HARD-DECK BRIDGE: ONE READING OF A PACK DECK THE AIRPORT'S PAVEMENT
DRIVES ACROSS (owner RULINGS 2026-10-30a (1)/(2), 2026-10-29a Q296–Q298,
2026-10-27c; #1640 / #1671; the edge bridge's sibling, ``planar/bridge_span``).

A pack may carry a taxiway over a road on a HARD DECK — an ``ATTR_hard_deck``
plate (``PlacedObject.deck_kind == "flag"``) or a deck plate the signature
read (``"signature"``) — and model nothing hanging under it (KBNA's taxiway-L
bridge: one object, two deck pieces over a dual carriageway) or a trench
beside it on the same placement (EDDF ``Bridge_3`` + ``Tunnel_3``).  This
module is the ONE derivation of such a deck, computed once in
``planar/build`` before ``build_structures``, which reads it at every
consumer (the terrain-tunnel witness, the corridor, the constraint rows and
the object stage's plate):

* the WITNESS is the airport's own pavement running ACROSS a deck piece
  (27c, ``airport/airside_deck_seat.facing_contacts``), read on the
  classification (:class:`CellRoles`, the roles the object stage reads off
  the solve) — never a name.  A frame holding a building beside the deck (a
  co-placed body standing on a ``building`` cell outside the ring, 22n) is
  no bridge;
* the END LINES are the two facing contacts — where the taxiway drives onto
  the deck — and their stations (every ``[bridge] abutment_sample_step_m``
  along the ring) are the SEATS the deck's zero is graded to (30a (1): one
  zero, flush at both end lines; ``constraints/edge_deck``);
* the DEPTH at each end is the deck top there less the frame's BOTTOM, its
  members' lowest genuine solid (30a (2), 20am "the bottom of the object is
  at the road", Q167);
* THE CUT (owner 2026-10-30, Q-A as ruled: "the cut should be the road
  width, then a bank sloping from the road edge up to just short of the
  bridge width"): the floor is the carriageway at the bottom, and the
  ground on each side banks up from the road edge to the deck, ending
  ``[tunnel] wall_gap_m`` inside the deck's edge (:func:`deck_cut`): the
  corridor's VOID face spans that ground, its rim at deck level, and the
  mesh makes the bank.  A frame whose co-placed trench object states its
  walls is still a hard-deck bridge (RULINGS 2026-11-19a, amending the
  reading of 10-30b): the walls set the cut's WIDTH only (WALLS below), the
  trench object's depth its floor.
* WALLS (owner RULINGS 2026-10-30f (3), #1692): where the frame itself
  models abutment walls under the deck (``planar/deck_walls``: vertical
  faces rising from its bottom along the road), the floor runs to the
  walls' inner faces — under the deck and along the open stretch to the
  next deck — and the rim stands ``wall_gap_m`` behind them
  (:func:`_walled_trench`); the bank stands only where there is no wall.
  KBNA's taxiway-L frame: walls 31.7 m apart, the carriageway's banks
  had climbed 6 m up them.
* THE GROUND THE DECK RESTS ON (RULINGS 2026-10-30b "the deck still rests
  on ground at its edges", 30f (4) no bump at a deck's edge; #1692 round 5):
  every part of the deck's ring — and of the open stretch to the next deck
  over the same road — that no cell owns once the corridors are cut (behind
  a walled trench's rim, between it and the pavement) is a face of the
  design surface (:func:`deck_ground`), so the deck span rows
  (``constraints/edge_deck``) hold it flush and the mesh carries that
  value.  Left unowned it was bare ground, and the mesh gave its vertices
  and the rim's the DEM: KBNA's taxiway-L east end line stood a ridge
  1.14 m over the deck top 2 m behind the pavement.

THE RECORD (deck redesign §1): ``model/structures.DeckBridge`` (re-exported
here), published as ``PlanarMap.decks`` with its witness, family and carried
route (``planar/deck_route``) and, once the corridors are cut, how the cut
meets it (:func:`with_cuts`).  Stage 1's map reads the full map's decks
(``model/stage_one.from_full``), never derives its own.

Nothing here names a pack, a resource or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import functools
import math
import types
import typing as _t

from shapely.geometry import LineString, MultiPoint, Point, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..airport.airside_deck_seat import facing_contacts
from ..classify.roles import Cell
from ..geom.deck_plan import wall_inset
from ..geom.fixed_overlay import canonical_union, fixed_difference, is_hairline
from ..geom.parts import polygon_parts_with_area
from ..geom.wall_lines import project_span, stretch_pair
from ..geom.walled_trench import _walled_trench, deck_polygon, open_stretch, rim_end_stations
from ..law.tables import role_side
from ..model.stage_one import from_full, full_map  # one derivation for both maps
from ..model.structures import DECK_GROUND_REF, DeckBridge, deck_reach
from .deck_end_top import EDGE_M, line_tops, slab_faces
from .deck_footing import footed
from .deck_route import carried_route
from .deck_walls import inner_faces, wall_faces, wall_strip
from .upper_level import on_upper_level, upper_levels

__all__ = ["DeckBridge", "deck_polygon", "from_full", "full_map", "with_cuts",
           "deck_bridges", "deck_under", "deck_mouth", "deck_seats", "deck_side",
           "deck_cut", "deck_banks", "deck_edge_pavement", "deck_pin", "group_reach",
           "is_walled", "rim_end_stations", "walled_span_cuts", "open_stretch",
           "deck_ground", "DECK_GROUND_REF", "across_dir",
           "mid_line", "project_span"]

XY = tuple[float, float]


def with_cuts(decks: _t.Sequence[DeckBridge], tunnels) -> tuple[DeckBridge, ...]:
    """``decks`` with ``cut`` read off the corridors once they are cut: a
    deck whose end line a trench seats on (``Tunnel.edge_seats``, its own
    deck's or the one it runs on under) is cut — ``walls`` (its frame
    models walls under it) or ``bank``; every other is ``none``.  And ``faced``
    where the corridor under it runs between faces the pack draws (``planar/
    bore_walls``): it stands on no bank (``model/deck_bank``)."""
    cut = {tuple(tuple(p) for p in st) for t in tunnels if getattr(t, "deck_bridge", "")
           for _o, st, _d in getattr(t, "edge_seats", ()) or ()}
    faced = {t.deck_bridge for t in tunnels if getattr(t, "faced", False)}
    return tuple(_dc.replace(db, faced=db.object_id in faced, cut=("walls" if db.walls else "bank")
                             if tuple(tuple(p) for p in db.seats_a) in cut else "none")
                 for db in decks)


class CellRoles:
    """``roles_many(lats, lons)``: the classification cell role at each
    point (``None`` off every cell) — the ``Surface.roles`` reader
    ``airside_deck_seat`` reads, over the classify cells (planar time)."""

    def __init__(self, classification, airport) -> None:
        self._cells = [c for c in classification.cells if len(c.ring) >= 3]
        polys = []
        for c in self._cells:
            p = Polygon(c.ring, c.holes)
            polys.append(p if p.is_valid else p.buffer(0.0))
        self._tree = STRtree(polys) if polys else None
        self._to_xy = airport.frame.transformers()[0]

    def at_xy(self, xy: XY) -> "str | None":
        if self._tree is None:
            return None
        hit = self._tree.query(Point(xy), predicate="intersects")
        return self._cells[int(min(hit))].role if len(hit) else None

    def roles_many(self, lats, lons) -> list:
        return [self.at_xy(self._to_xy(lo, la)) for la, lo in zip(lats, lons, strict=True)]


def co_placed(a, b, tol: float) -> bool:
    """Two placements of ONE frame: different resources on one anchor
    (within ``tol``) at one heading (within a degree)."""
    return (a.path != b.path and math.hypot(a.xy[0] - b.xy[0], a.xy[1] - b.xy[1]) <= tol
            and abs(((a.heading_deg - b.heading_deg + 180.0) % 360.0) - 180.0) <= 1.0)


def _frames(objects, tol: float) -> list[tuple[list, list]]:
    """``(deck placements, frame placements)`` per frame holding a flag /
    signature hard deck, in object-id order."""
    decks = sorted((o for o in objects or ()
                    if str(getattr(o, "deck_kind", "") or "") in ("flag", "signature")
                    and getattr(o, "hard_deck", None) is not None
                    and not o.hard_deck.is_empty), key=lambda o: str(o.id))
    ids = {str(o.id) for o in decks}
    out: list[tuple[list, list]] = []
    seen: set[str] = set()
    for d in decks:
        if str(d.id) in seen:
            continue
        fr = [q for q in objects if q is d or co_placed(d, q, tol)]
        seen.update(str(q.id) for q in fr)
        out.append(([q for q in fr if str(q.id) in ids], fr))
    return out


def _plate(cache, decks) -> list[tuple[float, float, float]]:
    """Every deck placement's deck-plate vertex (``ObjGeometry.hard_deck``)
    as ``(x, y, top y)`` in the frame."""
    from ..airport.obj8 import _to_frame
    out = []
    for d in decks:
        g = cache.geometry(d.resolved) if d.resolved else None
        tri = g.hard_deck if g is not None else ()
        for i in sorted({int(i) for t in tri for i in t}):
            x, y, z = (float(v) for v in g.vertices[i][:3])
            px, py = _to_frame(d.xy, d.heading_deg, x, z)
            out.append((px, py, y))
    return out


def _hard_plate(cache, decks) -> bool:
    """A deck placement's plate is the ``ATTR_hard`` plate
    (``ObjGeometry.hard_plate``; ``ATTR_hard_deck`` only on its edge-on
    faces, KIAH_Bridge1/2): its end lines' tops are the plate AT them
    (:func:`_end_top`).  It is a HARD DECK like an ``ATTR_hard_deck`` plate:
    the ground is cut fully under it (owner 2026-11-05T21:31Z, amending
    RULINGS 2026-11-03e (2) "the KIAH slab rule")."""
    for d in decks:
        g = cache.geometry(d.resolved) if d.resolved else None
        if g is not None and g.hard_plate:
            return True
    return False


def _end_top(plate, seats, reach: float, top: float) -> float:
    """A SLAB's top AT its end line: the mean over the seat stations of the
    plate vertex nearest each, within ``reach`` — the end taper the plate
    authors (KIAH_Bridge1: 0.13 m) stated, never the plate's crown."""
    tops = []
    for s in seats:
        near = min(plate, key=lambda q: math.hypot(q[0] - s[0], q[1] - s[1]), default=None)
        if near is not None and math.hypot(near[0] - s[0], near[1] - s[1]) <= reach:
            tops.append(near[2])
    return sum(tops) / len(tops) if tops else top


def _top_at(plate, seats, reach: float, top: float) -> float:
    near = [y for x, yy, y in plate if any(math.hypot(x - s[0], yy - s[1]) <= reach
                                          for s in seats)]
    return max(near) if near else top


def _bottom_y(cache, frame, trenches, top: float, under=None) -> tuple[float, bool]:
    """``(the frame's bottom y, walled)``: a co-placed trench object's walls'
    bottom (``walled``: the frame is then the trench object's), else the
    lowest genuine solid of the frame's member placements that STAND UNDER
    THE DECK, else ``top``: a frame modelling nothing but its plate states
    no level under it (round 3 §1 twin B, LFPG's plate-only decks: the
    authored y = 0 plane is no floor).  ``under`` (the deck ring shrunk by
    ``[tunnel] wall_gap_m``, #2099 R3b A2'): a member stands under the deck
    when one of its genuine solids has its plan centroid inside ``under``,
    and then counts WHOLE; a member with no solid under the deck (a wing or
    approach wall) is no part of the deck's depth (measured: CYYZ FA's wing
    walls 32-82 m outside it, down to y -9.39; KBNA Taxiway L's lowest
    solid, -0.17, 4.5 m outside the plate in a member whose piers stand
    under it -- depth 6.16 kept)."""
    ids = {str(q.id) for q in frame}
    tr = [t for t in trenches or () if str(t.object_id) in ids]
    if tr:
        return -max(float(t.depth_m) for t in tr), True
    ys = [y for q in frame if q.resolved for y in _solid_lows(cache, q, under)]
    return (min(ys) if ys else top), False


def _piece_bottom(cache, frame, piece, law, top: float) -> float:
    """RULINGS 2026-11-19a: the lowest solid triangle of the frame's members
    standing in deck piece ``piece`` (its ring shrunk by ``[tunnel]
    wall_gap_m``), else ``top`` -- a piece whose frame models nothing under
    it states no level, and :func:`_road_floor`'s ladder sets its floor.
    A frame carrying several bridges over one trench object reads each
    bridge's own depth, never the trench's deepest part elsewhere
    (MEASURED KRDU CTR_TML: -13.57 m at its far ramp, -1.25 / -6.07 under
    its two taxiway bridges)."""
    import numpy as np
    import shapely

    from ..airport.obj8 import placement_affine
    gap = float(law.tables.structures.tunnel.wall_gap_m)
    inner = piece.buffer(-gap)
    inner = piece if inner.is_empty else inner
    low = math.inf
    for q in frame:
        g = cache.geometry(q.resolved) if q.resolved else None
        if g is None or g.solid is None or not len(g.solid):
            continue
        t = np.asarray(g.vertices, dtype=float)[:, :3][np.asarray(g.solid)]   # (m, 3, 3)
        # a triangle stands in the piece when a corner, an edge midpoint or
        # its centroid does (a wall's corners all lie past the piece's ends)
        pts = np.concatenate([t, 0.5 * (t + np.roll(t, 1, axis=1)),
                              t.mean(axis=1, keepdims=True)], axis=1)
        a, b, c, e, xo, yo = placement_affine(q.xy, q.heading_deg)
        inside = shapely.contains_xy(inner, a * pts[..., 0] + b * pts[..., 2] + xo,
                                     c * pts[..., 0] + e * pts[..., 2] + yo).any(axis=1)
        if inside.any():
            low = min(low, float(t[inside, :, 1].min()))
    return low if math.isfinite(low) else top


def _solid_lows(cache, q, under) -> list[float]:
    """Every genuine component's ``min_y`` of placement ``q`` when ``q``
    stands UNDER the deck -- one component's plan centroid inside ``under``
    (always where ``under`` is ``None``) -- else none (#2099 R3b A2')."""
    comps = cache.genuine(q.resolved)
    if under is None:
        return [c.min_y for c in comps]
    from shapely.geometry import Point as _Pt

    from ..airport.obj8 import _to_frame
    if any(under.contains(_Pt(_to_frame(q.xy, q.heading_deg, c.cx, c.cz))) for c in comps):
        return [c.min_y for c in comps]
    return []


def _beside_a_building(frame, ring: Polygon, roles: CellRoles) -> bool:
    """22n: a co-placed body outside the ring standing on a building pad."""
    for q in frame:
        box = getattr(q, "plan_bbox", None)
        if box is None or box.is_empty:
            continue
        c = box.centroid
        if not ring.buffer(1.0).contains(c) and roles.at_xy((c.x, c.y)) == "building":
            return True
    return False


def _elevated(d, frame, piece, top_y: float, bottom_y: float, ground, law) -> str:
    """Why deck placement ``d``'s piece ``piece`` is an ELEVATED deck — its
    frame STATES the road under it (reaching ``[tunnel] clearance_m`` or more
    under its deck top, :func:`_road_floor`'s test) and that road, its
    lowest solid ``bottom_y`` under its zero, stands less than
    ``floor_sunken_min_m`` under the author's ground around the deck
    (``airport/below_grade_witness``, owner RULINGS 2026-11-07b (1)) — or
    ``""``.  A hard-deck bridge's cut rests on the road under it running
    BELOW the author's ground; a frame standing on that ground (a garage, a
    raised road on its own walls) carries its deck over a road at grade,
    and nothing is cut (#1966: KEYW's two-level garage, roof 12.3 m over its
    zero on flat ground, read as a bridge and cut 11.5 m).  Asked of a deck
    carrying a ROAD only: a runway or taxiway across a deck is itself the
    witness (an aircraft never climbs onto an elevated deck — the deck IS
    the airside ground; LFPG's ``H*`` and EDDF's ``Bridge_2`` frames stand
    their road 1.7-2.5 m under a DEM that blurs the cut).  A frame stopping
    short of the road states no road level and is not asked (the ladder,
    :func:`_road_floor`)."""
    if ground is None or top_y - bottom_y < law.tables.structures.tunnel.clearance_m:
        return ""
    from ..airport.below_grade_witness import row_depth_under
    b = row_depth_under(d, bottom_y, piece, {str(q.id) for q in frame}, ground, law,
                        what="the road its frame stands on")
    floor = law.tables.structures.tunnel.object.floor_sunken_min_m
    if not b.depth < floor:
        return ""
    return (f"an ELEVATED deck — {b.why} < floor_sunken_min_m {floor:g}: its frame stands "
            f"on the ground and clears the road at grade, nothing below grade (RULINGS "
            f"2026-11-07b (1), #1966)")


def deck_bridges(objects, cache, classification, airport, law, trenches=(),
                 level_b: "float | None" = None, ground=None
                 ) -> tuple[tuple[DeckBridge, ...], list[str]]:
    """``(every hard-deck bridge, one note per deck piece refused)``
    (module doc).  ``level_b``: the airport's level-B depth
    (``planar/level_depth.airport_level_b``), the floor under a deck whose
    frame states none (RULINGS 2026-11-03b).  ``ground``: the author's
    ground (``airport/below_grade_witness.ground_of``) the road a deck's
    frame states must stand under (:func:`_elevated`); ``None`` reads it
    off ``objects``."""
    if not objects or cache is None or classification is None or not classification.cells:
        return (), []
    if ground is None and getattr(airport, "dem", None) is not None:
        from ..airport.below_grade_witness import ground_of
        ground = ground_of(airport, objects, cache, law)
    step = float(law.tables.structures.bridge.abutment_sample_step_m)
    tol = float(law.tables.structures.tunnel.object.cover_placement_tol_m)
    upper = upper_levels(classification.cells, airport, law)
    roles = CellRoles(classification, airport)
    surface = types.SimpleNamespace(roles=roles)
    to_xy, to_ll = airport.frame.transformers()
    out: list[DeckBridge] = []
    notes: list[str] = []
    for decks, frame in _frames(objects, tol):
        d = decks[0]
        u = unary_union([q.hard_deck for q in decks])
        plate = _plate(cache, decks)
        solid = _hard_plate(cache, decks)
        slab = slab_faces(cache, decks, float(law.tables.structures.bridge.deck_plate_normal_y_min))
        top = max((y for _x, _y, y in plate), default=None)
        if top is None or d.deck_top_z is None:
            continue
        under = u.buffer(-float(law.tables.structures.tunnel.wall_gap_m))
        bottom, walled = _bottom_y(cache, frame, trenches, top, u if under.is_empty else under)
        if walled:
            # RULINGS 2026-11-19a: a co-placed trench object's walls set the
            # cut's WIDTH only (10-30b, 30f (3): ``wall_faces`` below reads
            # them with the frame); the deck is still a bridge, seated, welded
            # and cut span by span like any other
            notes.append(f"{d.id} {str(d.path).rsplit('/', 1)[-1]}: a co-placed trench "
                         f"object states its walls -- they set the cut's width, the deck "
                         f"is a bridge (RULINGS 2026-11-19a)")
        mine: list[DeckBridge] = []
        walls = functools.partial(_frame_walls, cache, frame, bottom, top)
        for piece, span in _span_pieces(u, airport, law, notes, d, walls):
            ring_ll = [to_ll(x, y) for x, y in piece.exterior.coords[:-1]]
            pairs = facing_contacts(ring_ll, surface, step, every=True)
            where = f"{d.id} {str(d.path).rsplit('/', 1)[-1]} piece {piece.area:,.0f} m2"
            pair = _end_pair(pairs, _roads_under(airport, law, piece)
                             if len(pairs) > 1 else None, to_xy,
                             _routes_across(airport, piece) if len(pairs) > 1 else ())
            if pair is None:
                notes.append(f"{where}: no pavement runs across it (RULINGS 2026-10-27c)")
                continue
            if not walled and (why := on_upper_level(upper, d.id, piece, bottom)):
                notes.append(f"{where}: {why}")
                continue
            if _beside_a_building(frame, piece, roles):
                notes.append(f"{where}: a building stands beside it in its frame (22n)")
                continue
            sa, sb = (tuple(to_xy(lo, la) for la, lo in e) for e in pair)
            reach = max(2.0 * step, 3.0)
            ta, tb = _top_at(plate, sa, reach, top), _top_at(plate, sb, reach, top)
            # #2238 / #2241: the top AT an end line is the slab a wheel rolls
            # on there (``planar/deck_end_top``), never a parapet's top
            (ta, sta), (tb, stb) = line_tops(slab, sa, EDGE_M, ta), line_tops(slab, sb, EDGE_M, tb)
            # the FAMILY and the ROUTE, one per deck (``planar/deck_route``)
            fam, route, ref = carried_route(airport, piece)
            if fam == "road" and _taxi_at_both_ends(sa, sb, roles):
                # the airside pavement the deck carries is the second witness
                # (KIAH's taxiway bridges, #1719: no row-1202 edge reaches
                # them, the classified taxiway crosses both end lines)
                fam = "taxi"
            high = "" if fam != "road" else \
                _elevated(d, frame, piece, 0.5 * (ta + tb), bottom, ground, law)
            if high:
                notes.append(f"{where}: {high}")
                continue
            # 19a: a walled frame's depth is its own solids' UNDER THIS PIECE
            # (a multi-bridge frame's trench reaches far deeper elsewhere)
            pb = _piece_bottom(cache, frame, piece, law, top) if walled else bottom
            mine.append(DeckBridge(str(d.id), str(d.path), tuple(str(q.id) for q in frame),
                                   tuple(piece.exterior.coords[:-1]), sa, sb, ta, tb,
                                   float(pb), float(d.deck_top_z) - top + 0.5 * (ta + tb),
                                   family=fam, route=route, route_ref=ref, span_cut=span,
                                   station_tops=(sta, stb) if sta and stb else ()))
        # ONE zero per object (30a (1)): every piece plans from one estimate
        z = _deck_z(airport, [p for db in mine for p in db.seats_a + db.seats_b], None)
        objs: list[DeckBridge] = []
        for db in (db if z is None else _dc.replace(db, deck_z=z) for db in mine):
            db = _road_floor(db, law, notes, level_b, _carries_movement(db, roles))
            if solid:
                notes.append(f"{db.object_id} {db.resource.rsplit('/', 1)[-1]}: an ATTR_hard "
                             f"plate (ATTR_hard_deck only on its edge-on faces) — a hard "
                             f"deck: the ground is cut fully under it (owner "
                             f"2026-11-05T21:31Z)")
                reach = max(2.0 * step, 3.0)
                db = _dc.replace(db, top_a=_end_top(plate, db.seats_a, reach, db.top_a),
                                 top_b=_end_top(plate, db.seats_b, reach, db.top_b),
                                 station_tops=())
            r, n = _road_dir(db), across_dir(db)
            db = _dc.replace(db, walls=wall_faces(cache, frame, db.bottom_y,
                                                  0.5 * (db.top_a + db.top_b), r, n))
            # #2363: a bottom under the level its walls stand on is a footing
            db = footed(db, cache, frame, airport, law, r, n, notes)
            notes.extend(_floor_pair_note(db))
            objs.append(db)
        gap = wall_inset(law)          # #2239 R2: never under the safe band
        objs = _beyond_stretches(objs, gap, notes)
        out.extend(_walled_zero(objs, airport, step, gap, notes))
    return tuple(out), notes


def _walled_zero(objs: list[DeckBridge], airport, step: float, gap: float,
                 notes: list[str]) -> list[DeckBridge]:
    """``objs`` (one object's pieces) with the pre-solve zero read one sample
    ``step`` OUTSIDE the larger of each walled piece's ring and its trench
    rim (walled-multibridge-frames spec W3): a ring ending on the rim reads
    the rim and the pit floor together (KORD's I-190 frame: 196.28 against
    the taxiway's 199.0-199.2), and the survey's at-grade test
    (``deck_bores``, #2128 R5) then reads a 5 m trench as 2.1-2.6 m.  A
    wall-less piece keeps its stations.  A STATED zero (#2363 R2,
    ``DeckBridge.zero_z``) is no estimate: one stated piece states the
    object, each piece's deck at that zero plus its own top."""
    stated = next((db.zero_z for db in objs if db.zero_z is not None), None)
    if stated is not None:
        return [_dc.replace(db, zero_z=stated, deck_z=stated + 0.5 * (db.top_a + db.top_b))
                for db in objs]
    moved = [p for db in objs for st in (rim_end_stations(db, step, gap) or ())
             for p in st]
    z = _deck_z(airport, moved, None) if moved else None
    if z is None or not objs:
        return objs
    notes.append(f"{objs[0].object_id} {objs[0].resource.rsplit('/', 1)[-1]}: the zero is read "
                 f"{step:g} m outside its walled rim, {objs[0].deck_z:.2f} -> {z:.2f} "
                 f"(walled frames W3)")
    return [_dc.replace(db, deck_z=z) for db in objs]


def _beyond_stretches(objs: list[DeckBridge], gap: float,
                     notes: "list[str] | None" = None) -> list[DeckBridge]:
    """W7b (walled-multibridge-frames spec; RULINGS 2026-11-19m "trust the
    object"): ``objs`` (one object's pieces) with ``beyond`` set on every
    WALLED piece -- the trench the frame models on past each END of the
    piece along its road that faces no other piece of the object (the
    stretch between two pieces is :func:`open_stretch`'s): from the ring's
    end for as long as the frame's FLOOR (K2's near-horizontal bottom
    solids, ``DeckBridge.walls[3]``) runs on unbroken between the piece's
    walls.  Where it ends is the MOUTH: the road is free to climb there,
    never inside the walls (MEASURED KORD I-190: road -5312 0.4 m past the
    E span's end, inside the walls, held the span's floor at deck level by
    its ramp ceiling).  The pair along it is the piece's own where its walls
    or the frame's floor run on out to them (``geom/wall_lines.
    stretch_pair``), else the stretch's own (:func:`inner_faces`)."""
    out = []
    for db in objs:
        got = _walled_trench(db, gap)
        if got is None or len(db.walls) < 4 or not db.walls[3]:
            out.append(db)
            continue
        r, n, faces, floor = db.walls
        u_lo, u_hi = project_span(db.ring, n)
        s_lo, s_hi = project_span(db.ring, r)
        mid = 0.5 * (u_lo + u_hi)
        pair = inner_faces(faces, s_lo, s_hi, mid, (u_lo, u_hi), floor)
        runs = []
        for side in (1.0, -1.0):
            end = s_hi if side > 0 else s_lo
            if any((project_span(o.ring, r)[0] >= s_hi) if side > 0
                   else (project_span(o.ring, r)[1] <= s_lo) for o in objs if o is not db):
                continue        # the open stretch to the next piece
            far = _floor_run(floor, pair, end, side)
            if abs(far - end) <= 1.0:
                continue
            s0, s1 = sorted((end, far))
            # the piece's own pair where its walls or the frame's floor run on
            # out to them; a pier is never the trench's wall (K2)
            va, vb = stretch_pair(faces, s0, s1, pair, pair, floor)
            if va is None or vb is None:
                ia, ib = inner_faces(faces, s0, s1, mid, (u_lo, u_hi), floor)
                va, vb = (ia if va is None else va), (ib if vb is None else vb)
            if va is None or vb is None or va >= vb:
                continue
            runs.append(((va, vb), (s0, s1)))
            if notes is not None:
                notes.append(f"{db.object_id} {db.resource.rsplit('/', 1)[-1]} piece "
                             f"{deck_polygon(db).area:,.0f} m2: its trench runs on "
                             f"{s1 - s0:.1f} m past its end between its walls "
                             f"({va:.1f}..{vb:.1f}), floor at its own, mouth at the "
                             f"frame's floor end (walled frames W7b)")
        out.append(_dc.replace(db, beyond=tuple(runs)) if runs else db)
    return out


def _floor_run(floor, pair: tuple[float, float], end: float, side: float) -> float:
    """How far from ``end`` (toward ``side`` along the road) the frame's floor
    solids standing between ``pair`` run on unbroken -- each one starting
    within one wall-line bin of where the run has reached."""
    ua, ub = pair
    iv = sorted(((s0, s1) if side > 0 else (-s1, -s0)) for a, b, s0, s1 in floor
                if b > ua and a < ub)
    reach = end * side
    for a, b in iv:
        if b <= reach:
            continue
        if a > reach + 0.5:
            break
        reach = b
    return reach * side


def _floor_pair_note(db: DeckBridge) -> list[str]:
    """K2 (kord-trench-frame-spec): one note where the frame's floor moves
    the deck's wall pair off the nearest-the-middle one -- the pair before
    and after, so a replay lists every deck the rule reaches."""
    if len(db.walls) < 4 or not db.walls[3]:
        return []
    r, n, faces, floor = db.walls
    u_lo, u_hi = project_span(db.ring, n)
    s_lo, s_hi = project_span(db.ring, r)
    mid, reach = 0.5 * (u_lo + u_hi), (u_lo, u_hi)
    old = inner_faces(faces, s_lo, s_hi, mid, reach)
    new = inner_faces(faces, s_lo, s_hi, mid, reach, floor)
    if old == new:
        return []
    fmt = lambda p: "none" if None in p else f"{p[0]:.2f}..{p[1]:.2f}"  # noqa: E731
    name = db.resource.rsplit('/', 1)[-1]
    return [f"{db.object_id} {name} piece {deck_polygon(db).area:,.0f} m2: "
            f"K2 the wall pair stands at the frame's floor edge, {fmt(old)} -> {fmt(new)} "
            f"across the road (kord-trench-frame-spec)"]


def _frame_walls(cache, frame, bottom: float, top: float, r, n) -> tuple:
    """The frame's wall faces across the road ``r`` (``deck_walls.wall_faces``)."""
    return wall_faces(cache, frame, bottom, top, r, n)


def _span_pieces(u, airport, law, notes: list[str], d, walls=None):
    """``(piece, span_cut)`` per deck piece of the union ``u``, largest
    first; a piece lying at grade on the airport's pavement is cut to its
    spans (owner RULINGS 2026-11-18i, ``planar/deck_span_cut``), each span
    carrying ``(a, b, spans, grade cap)``; every other piece is itself
    with ``()``.  ``walls(r, n)``: the frame's wall faces
    (``deck_span_cut._wall_spans``)."""
    from .deck_span_cut import span_split
    for piece in sorted(getattr(u, "geoms", [u]), key=lambda p: -p.area):
        if piece.geom_type != "Polygon" or piece.area < 1.0:
            continue
        got = span_split(piece, airport, law, walls)
        if got is None:
            yield piece, ()
            continue
        cut, parts = got
        # RULINGS 2026-11-18i (b): each span takes its own grade, up to the
        # taxiway cap (``edge_deck._graded_rows``, ``deck_plates._span_grade``)
        cap = law.ruleset.taxi.longitudinal.value(None, None)
        notes.append(f"{d.id} {str(d.path).rsplit('/', 1)[-1]}: lies at grade on the "
                     f"airport's pavement -- cut to its {len(parts)} span(s) "
                     + ", ".join(f"{a:.0f}-{b:.0f} m" for a, b in cut.spans)
                     + f" of {cut.length:.0f} m (RULINGS 2026-11-18i)")
        for p in parts:
            yield p, (tuple(cut.a), tuple(cut.b), tuple(cut.spans),
                      None if cap is None else float(cap))


def _roads_under(airport, law, ring: Polygon) -> "XY | None":
    """The direction the mapped roads under ``ring`` run: the length-weighted
    mean of their stretches inside it (``structure_underpass.bore_roads``),
    ``None`` where none passes under — the witness :func:`_end_pair` picks
    the end lines by.  MEASURED kiahdeck2 (KIAH): a deck the airport's
    pavement meets along its long sides as well as at its ends read the
    FIRST facing pair as its end lines — ``KIAH_Bridge1`` obj24549 its
    south side and east end (the road under it 10° askew, the deck's
    midline at its north edge over one carriageway, the cut's rim on the
    road beyond), obj24551 its two long sides (the road read along the deck
    instead of across it)."""
    from .structure_underpass import bore_roads
    sx = sy = 0.0
    for w in bore_roads(airport, law, rail=True):
        x = LineString(w.points).intersection(ring)
        for g in getattr(x, "geoms", [x]):
            if g.geom_type != "LineString" or g.length <= 1.0:
                continue
            (x0, y0), (x1, y1) = g.coords[0], g.coords[-1]
            if (x1 - x0) * sx + (y1 - y0) * sy < 0.0:
                x0, y0, x1, y1 = x1, y1, x0, y0
            sx, sy = sx + x1 - x0, sy + y1 - y0
    n = math.hypot(sx, sy)
    return None if n <= 1.0 else (sx / n, sy / n)


def _routes_across(airport, ring: Polygon) -> list:
    """The CARRIED ROUTES over ``ring``: every runway axis (apt.dat ends) and
    every aircraft taxi route edge (row 1202) whose line crosses it — the
    witness the end lines are read by first (deck-end-anchors spec §2 (a))."""
    lines = [LineString([rw.ends[0].xy, rw.ends[1].xy]) for rw in airport.runways
             if len(rw.ends) == 2]
    nodes = getattr(airport, "taxi_nodes", {}) or {}
    lines += [LineString([nodes[e.a].xy, nodes[e.b].xy])
              for e in getattr(airport, "taxi_edges", ()) or ()
              if e.a in nodes and e.b in nodes and nodes[e.a].xy != nodes[e.b].xy]
    return [ln for ln in lines if ln.intersection(ring).length > 1.0]


def _end_pair(pairs, road: "XY | None", to_xy, routes=()):
    """The facing contacts that are the deck's END LINES.  First the pair a
    CARRIED ROUTE (``_routes_across``) runs across — it crosses both
    contacts' lines, the most nearly square; then, where a mapped road runs
    under the deck, the pair whose contacts run most nearly along it — an
    end line is parallel to the road the bridge crosses, a long side across
    it; else the first pair (``facing_contacts``).  MEASURED (deckanchor
    round 1): LFPG ``H18r`` read end B on a taxiway beside 09R/27L, which
    crosses the deck through the other pair."""
    if not pairs:
        return None
    if len(pairs) == 1:
        return pairs[0]
    crossed = _crossed_pair(pairs, routes, to_xy)
    if crossed is not None:
        return crossed
    if road is None:
        return pairs[0]

    def skew(stations) -> float:
        (x0, y0), (x1, y1) = to_xy(stations[0][1], stations[0][0]), \
            to_xy(stations[-1][1], stations[-1][0])
        L = math.hypot(x1 - x0, y1 - y0)
        return 1.0 if L <= 0.0 else abs((x1 - x0) * road[1] - (y1 - y0) * road[0]) / L
    return min(pairs, key=lambda p: skew(p[0]) + skew(p[1]))


def _crossed_pair(pairs, routes, to_xy):
    """The pair both of whose contacts a carried route crosses, the route
    most nearly square to them; ``None`` for none."""
    best = None
    for p in pairs:
        lines = [LineString([to_xy(lo, la) for la, lo in e]) if len(e) > 1 else None
                 for e in p]
        if None in lines:
            continue
        for r in routes:
            if not all(r.distance(ln) <= 1.0 for ln in lines):
                continue
            (x0, y0), (x1, y1) = r.coords[0], r.coords[-1]
            n = math.hypot(x1 - x0, y1 - y0) or 1.0
            skew = sum(abs(((ln.coords[-1][0] - ln.coords[0][0]) * (x1 - x0)
                            + (ln.coords[-1][1] - ln.coords[0][1]) * (y1 - y0)))
                       / (n * (ln.length or 1.0)) for ln in lines)
            if best is None or skew < best[0]:
                best = (skew, p)
    return None if best is None else best[1]


def _road_floor(db: DeckBridge, law, notes: list[str], level_b: "float | None",
                movement: bool) -> DeckBridge:
    """``db`` with the floor the road passes at under it (RULINGS 2026-10-30a
    (2): the road "passes completely under it").  It sets ONLY the floor;
    A frame reaching ``[tunnel] clearance_m`` or more under its deck top
    reaches the road: its bottom is the floor (30g (2), KBNA's walled frame)
    -- the object states it.  A frame stopping short of it states no road
    level (LFPG's plate-only decks; KIAH's ATTR_hard plates: 0.12 m from top to
    bottom).  Its floor is the lower level's ladder (RULINGS 2026-11-03b
    Q344 a, spec two-level-regions §13): the airport's level B
    (``level_b``), else ``[tunnel] mouth_depth_m`` under a deck carrying a
    runway or taxiway (``movement``), else the clearance (30g) -- never
    shallower than the clearance, and never the survey, which reads the deck
    (Q344 a: lidar is never read under a deck)."""
    tn = law.tables.structures.tunnel
    clear = float(tn.clearance_m)
    top = 0.5 * (db.top_a + db.top_b)
    if top - db.bottom_y >= clear:
        return db
    if level_b is not None:
        depth, why = max(clear, float(level_b)), "the airport's level B"
    elif movement:
        depth, why = max(clear, float(tn.mouth_depth_m)), "under a runway or taxiway"
    else:
        depth, why = clear, "[tunnel] clearance_m"
    notes.append(f"{db.object_id} {db.resource.rsplit('/', 1)[-1]}: the frame stops "
                 f"{top - db.bottom_y:.2f} m under its deck, short of the road; the floor "
                 f"stands {depth:.2f} m under the deck ({why}, RULINGS 2026-11-03b / "
                 f"2026-10-30g)")
    least = max(clear, float(level_b)) if level_b is not None else clear
    return _dc.replace(db, bottom_y=top - depth, floor_min_m=least)


def _carries_movement(db: DeckBridge, roles: "CellRoles") -> bool:
    """The deck carries a runway or a taxiway: the cells at its seats are
    runway- or taxi-family pavement (the classification's own roles)."""
    from ..classify.roles import TAXI_FAMILY
    fam = {"runway", "runway_crossing", *TAXI_FAMILY}
    return any(roles.at_xy(p) in fam for p in tuple(db.seats_a) + tuple(db.seats_b))


def _taxi_at_both_ends(sa, sb, roles: "CellRoles") -> bool:
    """Taxi-family pavement at a seat of EACH end line — the deck carries a
    taxiway across (the classification's own roles).  An apron is no
    witness: KLAX's ``Road_Bridge`` (a service road over Sepulveda, owner
    2026-11-03T23:07Z) lands on apron at one end."""
    from ..classify.roles import TAXI_FAMILY
    return all(any(roles.at_xy(p) in TAXI_FAMILY for p in st) for st in (sa, sb))


def _deck_z(airport, seats, rendered: "float | None") -> "float | None":
    """The pre-solve estimate of the deck top: the ground at its end lines,
    where the design solve will grade the taxiway it is flush with (the
    rendered top stands on the DEM at the anchor, under the road), else the
    rendered top."""
    dem = getattr(airport, "dem", None)
    zs = [float(dem.z(x, y)) for x, y in seats] if dem is not None else []
    zs = [z for z in zs if math.isfinite(z)]
    return sum(zs) / len(zs) if zs else rendered


def deck_under(mouth, decks: _t.Sequence[DeckBridge], reach: float,
               paved=None, far_reach: float = 0.0,
               carries_runway: "_t.Callable[[DeckBridge], bool] | None" = None
               ) -> "DeckBridge | None":
    """The hard-deck bridge a mouth's BORE runs under: its line crosses the
    deck's ring and the mapped end stands within ``reach`` of it — the
    nearest such.  A bore §34 (5) SYNTHESISED under an aeroway bridge
    (``structure_underpass.UNDERPASS_TAG``) is the crossing the deck makes,
    wherever its clip ribbon put its ends: the deck object states the
    crossing (kiahdeck2: a service road's ribbon off taxiway way −67 ended
    beyond ``reach`` of ``KIAH_Bridge1`` obj24549, and its own ramp ran
    into the next deck's cut).

    A mapped end farther from the deck than ``reach`` still takes it where
    no airside pavement (``paved``) lies over the bore between them (owner
    RULINGS 2026-11-03b Q340 a, accepted 2026-11-03T13:58Z: the trench runs
    through under the pack's deck, and the mapped tunnel past the deck is
    the same open cut — LFPG's A1 under ``H18r``, mapped as one 325 m tunnel
    under runway 09R/27L and its strips): the deck states the crossing.  No
    farther than ``far_reach`` (a deep tunnel is never opened, Q345 a), and
    only under a deck that CARRIES THE RUNWAY FAMILY (``carries_runway``)
    or a GENERATED deck the bore runs under (``deck_generated.covers_bore``,
    #2131: the generator spans a road only where its whole cover is the
    deck's); every other deck keeps the bore-end reach."""
    from .deck_generated import covers_bore
    from .structure_overlap import paved_over
    from .structure_underpass import UNDERPASS_TAG
    stated = all(UNDERPASS_TAG in (w.tags or {}) for w in getattr(mouth.bore, "ways", ()) or ())
    best = None
    pt = Point(mouth.xy)
    line = mouth.bore.line
    for db in decks:
        poly = deck_polygon(db)
        x = line.intersection(poly)
        if x.length <= 1.0:
            continue
        d = 0.0 if poly.contains(pt) else poly.exterior.distance(pt)
        far = paved is not None and d <= far_reach and (
            covers_bore(db, line) or (carries_runway is not None and carries_runway(db)))
        if not (d <= reach or stated) and far:
            s_end = line.project(pt)
            s_x = [line.project(Point(q)) for g in getattr(x, "geoms", [x]) for q in g.coords]
            s_in = min(s_x, key=lambda v: abs(v - s_end))
            if paved_over(line, min(s_end, s_in), max(s_end, s_in), paved):
                continue
        elif not (d <= reach or stated):
            continue
        if best is None or d < best[0]:
            best = (d, db)
    return None if best is None else best[1]


def _road_dir(db: DeckBridge) -> XY:
    """The unit direction ACROSS the line between the deck's end lines —
    the way a road under it runs."""
    ax = sum(p[0] for p in db.seats_a) / len(db.seats_a)
    ay = sum(p[1] for p in db.seats_a) / len(db.seats_a)
    bx = sum(p[0] for p in db.seats_b) / len(db.seats_b)
    by = sum(p[1] for p in db.seats_b) / len(db.seats_b)
    n = math.hypot(bx - ax, by - ay) or 1.0
    return (-(by - ay) / n, (bx - ax) / n)


def across_dir(db: DeckBridge) -> XY:
    """The unit direction from end A to end B — across the road."""
    rx, ry = _road_dir(db)
    return (ry, -rx)


def mid_line(db: DeckBridge) -> tuple[XY, float]:
    """``(normal, offset)`` of the deck's MIDLINE: the line between its end
    lines' directions halfway across the deck along the road — one line,
    whichever mouth reads it."""
    r = _road_dir(db)
    lo, hi = project_span(db.ring, r)
    return r, 0.5 * (lo + hi)


def _gap_line(db: DeckBridge, other: DeckBridge) -> tuple[XY, float]:
    """``(normal, offset)`` of the line halfway across the open stretch
    between two decks over one road — the same line from either side."""
    a, b = sorted((db, other), key=lambda d: d.ring)
    ca, cb = deck_polygon(a).centroid, deck_polygon(b).centroid
    n = math.hypot(cb.x - ca.x, cb.y - ca.y) or 1.0
    r = ((cb.x - ca.x) / n, (cb.y - ca.y) / n)
    return r, 0.5 * (project_span(a.ring, r)[1] + project_span(b.ring, r)[0])


def deck_mouth(axis: LineString, inward: XY, db: DeckBridge) -> tuple[LineString, float]:
    """``(axis, metres moved)``: the mouth of a bore under ``db`` stands at
    the deck's MIDLINE (:func:`mid_line`) — the two mouths of one bore
    each cut half the deck, flat at its floor, and climb beyond its edge."""
    from .structure_mouth import _moved_in
    m = axis.coords[0]
    r, off = mid_line(db)
    dot = inward[0] * r[0] + inward[1] * r[1]
    if abs(dot) <= 1e-6:
        return axis, 0.0
    return _moved_in(axis, inward, (off - (m[0] * r[0] + m[1] * r[1])) / dot)


def _half_plane(line: tuple[XY, float], toward: XY, big: float) -> Polygon:
    """The side of ``line`` (``(normal, offset)``) holding the point
    ``toward``, as a ``big`` box."""
    (nx, ny), off = line
    sg = 1.0 if toward[0] * nx + toward[1] * ny >= off else -1.0
    px, py = nx * off, ny * off
    tx, ty = -ny, nx
    c0 = (px + tx * big, py + ty * big)
    c1 = (px - tx * big, py - ty * big)
    return Polygon([c0, c1, (c1[0] + sg * nx * big, c1[1] + sg * ny * big),
                    (c0[0] + sg * nx * big, c0[1] + sg * ny * big)])


def deck_cut(db: DeckBridge, axis: LineString, ramp, outer, inset: float,
             other: "DeckBridge | None" = None,
             band: "tuple[float, float] | None" = None, bank_run: float = 0.0,
             roads=None, uncut=None, rim_off: float = 0.0, rim_inset: "float | None" = None,
             lone: bool = False):
    """``(ramp, outer)`` of a corridor under ``db`` (module doc): clipped to
    its own side of the deck's midline (the mouth line — the bore's other
    mouth cuts the rest, so no end cap stands across the trench) and,
    toward ``other`` deck over the same road, to its own side of the line
    halfway across the open stretch; the footprint takes in the deck ring
    ``inset`` inside its edge — the bank from the road edge up to the deck
    (Q-A as ruled) — or, under a WALLED deck, the floor runs to the walls'
    inner faces and the rim stands ``inset`` behind them
    (:func:`_walled_trench`, RULINGS 2026-10-30f (3)).  ``band`` is this
    corridor's LANE of the deck — ``(lo, hi)`` across the road
    (``planar/deck_bores.lane_band``): the bank stops halfway to the next
    carriageway's own cut.  No bank stands across the road at the deck's
    edge (owner 2026-11-05T21:31Z: "the embankment is only parallel to the
    cut under the bridge"; amends 2026-11-03e (3)).  ``roads``: the mapped
    road ribbons beside the cut — THE
    ROAD-EDGE WITNESS (16:56Z): the bank never cuts into one; the cut's
    rim stands at its edge (vertical where it meets the carriageway).

    Deck redesign §3 (owner 2026-11-03T21:16Z Q1 "yes"; RULINGS 2026-11-03b
    Q343 a): under a wall-less hard deck the floor runs at level B over the
    ring ``inset`` inside its edge to the toe of a ``bank_run`` bank from
    each end line (:func:`_floor_under`; the road's own width where that is
    wider).  The cut takes that FLOOR, never the banks (#2072 C): no void
    wider than a wall band stands inside the deck's reach -- the banks are
    the deck's own ground (:func:`deck_ground`, RULINGS 2026-10-30b), drawn
    from the deck down to the floor; and ``uncut`` — the runway-family
    pavement no deck ring carries, which the cut never takes — stands as a
    RIM: the cut stops at its edge and the floor ``rim_off`` short of it,
    so the void between them is the vertical step (never a floor vertex on
    the runway)."""
    road = ramp          # the corridor's own carriageway, before the deck trims it
    keep = _keep(db, axis, other, band, lone)
    # #2239 R2: a walled rim stands ``rim_inset`` behind the walls
    # (``geom/deck_plan.wall_inset``), the bank ring ``inset`` inside the edge
    walled = _walled_trench(db, inset if rim_inset is None else rim_inset, other)
    rim = None
    if walled is not None:
        # 30f (3): the floor runs to the walls' inner faces, the rim stands
        # ``inset`` behind them — no bank climbs the walls
        floor, rim = walled
        ramp = unary_union([ramp, floor])
        outer = unary_union([outer, rim, floor])
    else:
        floor = _bank_floor(db, inset, bank_run)
        if floor is not None:
            # #2072 C: the cut takes the FLOOR only; the banks between it and
            # the end lines are left unowned, so ``deck_ground`` mints them
            # as the deck's own ground -- head held at the deck, toe on the
            # floor -- never a void the mesh fills with the base DEM
            outer = unary_union([outer, floor])
            ramp = unary_union([ramp, floor])

    if uncut is not None and not uncut.is_empty and \
            unary_union([outer, ramp]).buffer(rim_off, join_style="mitre").intersects(uncut):
        # a rim the floor merely comes NEAR is a rim too: the floor stops
        # ``rim_off`` short of it (LFPG Building53: 0.6 m off, welded on)
        outer = outer.difference(uncut)
        ramp = ramp.difference(uncut.buffer(rim_off, join_style="mitre"))
    if roads is not None and not roads.is_empty:
        # a road BESIDE the cut, never the cut's own carriageway (round 2,
        # KIAH obj24551: the road ran on through the bank to the deck's
        # edge, 0.53 m off the deck's span)
        beside = roads.difference(unary_union([ramp, road]).buffer(0.5, join_style="mitre"))
        if rim is not None and not beside.is_empty:
            # RULINGS 2026-11-19m: a road INSIDE a walled frame's rim is under
            # the frame -- its walls bound the cut, which takes the road to
            # the object's floor (MEASURED KORD I-190: road ribbons left over
            # the walls held the floor 4-5 m up, their cross-section rows
            # against the floor's)
            beside = beside.difference(rim)
        if not beside.is_empty:
            outer = outer.difference(beside)

    def one(g, fallback):
        g = g.intersection(keep)
        parts = [q for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon" and q.area > 0]
        return max(parts, key=lambda q: q.area) if parts else fallback
    return one(ramp, ramp), one(outer, outer)


def _keep(db: DeckBridge, axis: LineString, other: "DeckBridge | None",
          band: "tuple[float, float] | None", lone: bool = False):
    """The share of the plane a corridor under ``db`` cuts (:func:`deck_cut`):
    its own side of the midline, of the gap line toward ``other`` and of its
    lane ``band``.  A LONE mouth (#2239 / #2241: the deck's bore mouths all
    stand on one of its sides, ``deck_side``) cuts the WHOLE deck -- no
    midline: its floor runs on under the far half at the floor's level
    (MEASURED CYYZ FA: tunnel way -902 cut only from its SE mouth to the
    midline, the NW half of the ring left to the taxiway's pavement at the
    deck's level; a mouth moved to the far ring line instead was refused,
    the bore's road ending 0 m past it)."""
    big = 10.0 * (axis.length + 1000.0)
    ahead = axis.interpolate(min(axis.length, 1.0))
    keep = Polygon.from_bounds(-big, -big, big, big) if lone else \
        _half_plane(mid_line(db), (ahead.x, ahead.y), big)
    if other is not None:
        c = deck_polygon(db).centroid
        keep = keep.intersection(_half_plane(_gap_line(db, other), (c.x, c.y), big))
    if band is not None:
        keep = keep.intersection(_lane_strip(db, band, big))
    return keep


def deck_banks(db: DeckBridge, axis: LineString, inset: float,
               other: "DeckBridge | None" = None,
               band: "tuple[float, float] | None" = None, bank_run: float = 0.0,
               uncut=None, roads=None, own=None, rim_inset: "float | None" = None,
               lone: bool = False):
    """THE BANKS UNDER A WALL-LESS DECK (#2072 C): the ring ``inset`` inside
    its edge less the floor (:func:`_bank_floor`), less ``uncut`` and less
    the mapped ``roads`` beside the cut (never ``own``, the corridor's own
    carriageway -- :func:`deck_cut`'s road-edge witness), on the corridor's
    own share (:func:`_keep`): the ground the cut CLEARS and leaves
    unowned, so ``deck_ground`` mints it as the deck's own ground (the knife
    takes it, the void does not).  ``None`` under a walled deck or where
    nothing is left."""
    if _walled_trench(db, inset if rim_inset is None else rim_inset, other) is not None:
        return None
    ring = deck_polygon(db).buffer(-inset, join_style="mitre")
    if ring.is_empty:
        return None
    floor = _bank_floor(db, inset, bank_run)
    banks = ring if floor is None else ring.difference(floor)
    if uncut is not None and not uncut.is_empty:
        banks = banks.difference(uncut)
    if roads is not None and not roads.is_empty:
        beside = roads if own is None else \
            roads.difference(own.buffer(0.5, join_style="mitre"))
        banks = banks.difference(beside)
    banks = banks.intersection(_keep(db, axis, other, band, lone))
    return None if banks.is_empty or banks.area <= 0.0 else banks


def walled_span_cuts(decks: _t.Sequence[DeckBridge], inset: float
                     ) -> list[tuple[str, Polygon]]:
    """``(object id, span cut)`` of every WALLED PACK deck piece
    (walled-multibridge-frames spec W8): its rim strip
    (:func:`_walled_trench`, ``inset`` behind the walls) inside its ring --
    the region nothing of the pavement survives in: no airside cell
    (``deck_generated.carried_off``'s knife) and no taxi or road centreline
    (``structure_service.decked_exclusion``).  A generated deck's own cut is
    its ring (spec 2123 A3)."""
    from ..model.structures import is_generated
    out = []
    for db in decks:
        got = None if is_generated(db) else _walled_trench(db, inset)
        if got is not None:
            # the span's rim inside its ring, and the trench past its ends (W7b)
            r, n = db.walls[0], db.walls[1]
            cut = unary_union([got[1].intersection(deck_polygon(db))]
                              + [wall_strip(r, n, va - inset, vb + inset, g0, g1)
                                 for (va, vb), (g0, g1) in db.beyond])
            if not cut.is_empty and cut.area > 0.0:
                out.append((db.object_id, cut))
    return out


def is_walled(db: DeckBridge, inset: float) -> bool:
    """Whether ``db`` is a WALLED deck: walls on both sides of its road
    (:func:`_walled_trench`; RULINGS 2026-10-30f (3))."""
    return _walled_trench(db, inset) is not None


def _bank_floor(db: DeckBridge, inset: float, bank_run: float) -> "Polygon | None":
    """THE FLOOR A WALL-LESS DECK'S CUT TAKES (#2072 C): :func:`_floor_under`
    over the ring ``inset`` inside its edge.  The banks round it are the
    deck's own ground (:func:`deck_banks`)."""
    bank = deck_polygon(db).buffer(-inset, join_style="mitre")
    return None if bank.is_empty else _floor_under(db, bank, bank_run)


def deck_edge_pavement(db: DeckBridge, inset: float, paved, outer):
    """THE AIRSIDE PAVEMENT THE DECK CARRIES AT ITS EDGE (#2072): the rolled-on
    pavement ``paved`` in the band ``inset`` wide inside the ring's edge (the
    cut stops short of it), less the corridor's own footprint ``outer`` (the
    road's mouth runs through it).  It joins ``deck_cut``'s ``uncut``, so the
    floor stands ``rim_off`` short of it as of any airside pavement the cut
    does not take (rule A2): a hard-deck trench never touches airside
    pavement.  MEASURED (#2072 replay, KIAH): the floor's edge along the
    road's crossing shared its vertices with the taxiway's 0.6 m edge strip,
    a pinned floor 7.4 m under the strip's other edge.  ``None`` for none."""
    if paved is None or paved.is_empty:
        return None
    ring = deck_polygon(db)
    band = ring.difference(ring.buffer(-inset, join_style="mitre"))
    edge = band.intersection(paved)
    if outer is not None:
        edge = edge.difference(outer)
    return None if edge.is_empty or edge.area <= 0.0 else edge


def _floor_under(db: DeckBridge, bank: Polygon, bank_run: float) -> "Polygon | None":
    """THE FLOOR UNDER A WALL-LESS DECK (deck redesign §3 (a)): the ring
    ``bank`` (already ``inset`` inside its edge) less a ``bank_run`` band
    along each end line — the banks rise from the floor to the end lines
    at ``[design] bank_slope``.  ``None`` where nothing is left."""
    if bank_run <= 0.0:
        return None
    big = 10.0 * (math.sqrt(max(bank.area, 1.0)) + bank_run)
    ends = [_end_band(st, bank_run, big) for st in (db.seats_a, db.seats_b) if st]
    floor = bank.difference(unary_union(ends)) if ends else bank
    parts = [q for q in getattr(floor, "geoms", [floor])
             if q.geom_type == "Polygon" and q.area > 1.0]
    return unary_union(parts) if parts else None


def _end_band(stations, run: float, big: float) -> Polygon:
    """The band ``run`` deep on the deck's side of an end line, run on
    ``big`` past its ends (the bank's plan, :func:`_floor_under`)."""
    (x0, y0), (x1, y1) = stations[0], stations[-1]
    n = math.hypot(x1 - x0, y1 - y0)
    if n <= 1e-9:
        return Point(x0, y0).buffer(run)
    ux, uy = (x1 - x0) / n, (y1 - y0) / n
    return LineString([(x0 - ux * big, y0 - uy * big), (x1 + ux * big, y1 + uy * big)]).buffer(
        run, cap_style="flat")


def _lane_strip(db: DeckBridge, band: tuple[float, float], big: float) -> Polygon:
    """The strip ``band[0] <= u <= band[1]`` across the road (``across_dir``),
    ``big`` long along it."""
    r, n = _road_dir(db), across_dir(db)
    lo, hi = max(band[0], -big), min(band[1], big)
    return Polygon([(r[0] * s + n[0] * u, r[1] * s + n[1] * u)
                    for s, u in ((-big, lo), (big, lo), (big, hi), (-big, hi))])


def deck_ground(classification, tunnels, law, keep_out=None, decks=(), dem_z=None) -> tuple:
    """``(classification with the deck-ground cells, notes)`` (module doc,
    THE GROUND THE DECK RESTS ON): for each hard deck a corridor was cut
    under, the part of its reach (``model/structures.deck_reach``: the ring,
    and the open stretch to the next deck over the same road) no cell owns
    becomes a ``graded_strip``
    cell ``deck_ground:<object>`` — ground, never pavement; its level is the
    deck span's (``constraints/edge_deck``), so it carries no zone class.
    A piece narrower than the identity spacing is a seam of the overlay,
    not ground, and is dropped: a deck no corridor runs under mints no
    ground.  A BANKED deck's reach (``model/deck_bank``: no wall under it,
    pack or generated, RULINGS 2026-11-17p) runs ``bank_past_m`` past its
    ring (``decks``; owner sim read 2026-11-17T19:42Z: the bank under it
    "needs to extend about 1m past the bridge edges"): its bank stands on
    that ground (``constraints/edge_deck``).  Then every cut pack deck's
    APRON (``planar/deck_apron``, #2239): the unowned ground outside its end
    edges, ``dem_z(xy)`` estimating how far its bank runs."""
    from ..model.deck_bank import bank_past_m, banked
    from .deck_apron import apron_cells
    past = bank_past_m(law)
    gen = {d.object_id for d in decks if banked(d)}
    rings: dict[tuple, Polygon] = {}
    for t in tunnels:
        pts = deck_reach(t)
        reach = MultiPoint(pts).convex_hull if pts is not None else None
        if reach is not None and reach.geom_type == "Polygon":
            if t.deck_bridge in gen and past > 0.0:
                reach = reach.union(Polygon(t.deck_ring).buffer(past, join_style="mitre"))
                reach = reach if reach.geom_type == "Polygon" else reach.convex_hull
            rings.setdefault((t.deck_bridge, tuple(reach.exterior.coords)), reach)
    # #2239 R1: the ring of every pack deck with a cut under it is the
    # deck's (``planar/deck_ring_cut``) -- what its cut leaves is its ground
    from .deck_ring_cut import cut_decks
    owned = {oid for oid, _r in rings}
    for d in cut_decks(decks, tunnels):
        if d.object_id not in owned:
            rings.setdefault((d.object_id, tuple(d.ring)), deck_polygon(d))
    if not rings and not decks:
        return classification, []
    cells, notes = list(classification.cells), []
    polys = [Polygon(c.ring, c.holes) for c in cells if len(c.ring) >= 3]
    taken = canonical_union([p if p.is_valid else p.buffer(0.0) for p in polys]
                            + ([q for q in getattr(keep_out, "geoms", [keep_out])
                                if q.geom_type == "Polygon"] if keep_out is not None else []))
    spacing = float(law.tables.emit.identity.min_distinct_spacing_m)
    out: list = []
    for (oid, _ring), deck in sorted(rings.items(), key=lambda kv: kv[0]):
        free = [q for q in polygon_parts_with_area(fixed_difference(deck, taken))
                if not is_hairline(q, spacing)]
        out.extend(_ground_cell(law, oid, k, part) for k, part in enumerate(free))
        if free:
            taken = canonical_union([taken, *free])
            notes.append(f"{oid}: the ground the deck rests on, {len(free)} face(s) "
                         f"{sum(q.area for q in free):.0f} m2 no cell owned under its ring, "
                         f"held flush (RULINGS 2026-10-30b / 30f (4))")
    aprons = apron_cells(decks, tunnels, law, taken, lambda ref, q: _ground_cell(
        law, ref, -1, q, "deck_apron"), dem_z)
    if aprons:
        out.extend(aprons)
        notes.append(f"pack deck aprons: {len(aprons)} face(s) "
                     f"{sum(Polygon(c.ring).area for c in aprons):.0f} m2 of unowned ground "
                     f"outside their end edges (#2239, planar/deck_apron)")
    if not out and not notes:
        return classification, notes
    merged = [_dc.replace(c, id=i) for i, c in enumerate(cells + out)]
    return _dc.replace(classification, cells=tuple(merged)), notes


def _ground_cell(law, oid: str, k: int, part: Polygon, kind: str = "deck_ground") -> Cell:
    """One ``deck_ground:<object>[#k]`` face: ground, never pavement (``k``
    -1: ``oid`` is the whole ref, a ``kind`` face of its own)."""
    ref = oid if k < 0 else f"{DECK_GROUND_REF}:{oid}" + (f"#{k}" if k else "")
    return Cell(0, "graded_strip", ref, tuple(part.exterior.coords)[:-1],
                tuple(tuple(h.coords)[:-1] for h in part.interiors),
                None, None, role_side(law, "graded_strip"), "structure",
                {kind: 1.0, "area_m2": part.area})


def deck_pin(db: DeckBridge, mouth, law=None):
    """The deck bridge as the ``airport/portal_objects.Portal`` the
    structure pass pins ``mouth`` with: never slid, its depth the deck's.
    #2099 R3 D6: where the deck's MOUTH GROUP has walls on this mouth's
    approach (``DeckBridge.group_feet``), the pin carries their run along it
    (``wall_reach_m``) and their feet's least-squares slope (``foot_grade``)
    -- the walls the ramp is planned on (``planar/structures``' walled path)."""
    from ..airport.portal_objects import Portal
    reach, grade = (0.0, 0.0) if law is None else group_reach(db, tuple(mouth.xy), law)
    return Portal(db.object_id, db.resource, tuple(mouth.xy),
                  int(mouth.ways[0]) if mouth.ways else 0, db.depth_m, 0.0,
                  tuple(mouth.xy), False, db.ring, (), wall_reach_m=reach, foot_grade=grade)


def group_reach(db: DeckBridge, xy, law) -> tuple[float, float]:
    """``(reach, foot slope)`` of the deck's group walls along the approach
    out of the mouth at ``xy`` (away from the deck): the stations chained
    from the mouth, no gap over two ``wall_sample_m``, and the least-squares
    slope of their feet over that run (never under 0); ``(0, 0)`` with none."""
    feet = getattr(db, "group_feet", ()) or ()
    if not feet:
        return 0.0, 0.0
    c = deck_polygon(db).centroid
    L = math.hypot(c.x - xy[0], c.y - xy[1])
    if L <= 1e-9:
        return 0.0, 0.0
    ix, iy = (c.x - xy[0]) / L, (c.y - xy[1]) / L
    step = 2.0 * float(law.tables.structures.tunnel.object.wall_sample_m)
    pts = sorted((-((x - xy[0]) * ix + (y - xy[1]) * iy), f) for x, y, f in feet)
    pts = [p for p in pts if p[0] >= -step]
    if not pts or pts[0][0] > step:
        return 0.0, 0.0
    reach, run = pts[0][0], []
    for a, f in pts:
        if a > reach + step:
            break
        reach = max(reach, a)
        run.append((a, f))
    if reach <= step or len({round(a, 1) for a, _f in run}) < 2:
        return 0.0, 0.0
    import numpy as np
    slope = float(np.polyfit([a for a, _f in run], [f for _a, f in run], 1)[0])
    return float(reach), max(0.0, slope)


def deck_seats(db: DeckBridge, axis: LineString, other: "DeckBridge | None",
               gap: float
               ) -> tuple[float, "float | None", tuple, tuple, "DeckBridge | None"]:
    """``(climb_from, level_to, floor stretch, seats, other deck)`` of a corridor under
    ``db`` (``Tunnel.edge_floor_s`` / ``edge_seats``): the floor is level
    under the whole deck and climbs ``gap`` beyond its far edge — or, running
    into another deck, stays at the floors to the midpoint between them
    (``level_to``), linear from this deck's floor at its edge to the other's
    at its own (Q271 b).  ``other`` is the deck this one RUNS THROUGH to (the pairing
    is ``structure_overlap.run_pair``'s, the one place two cuts on one road
    are paired, RULINGS 2026-11-03b Q340 a).  Each deck states two seats,
    end A then end B, as ``(object id, the end's stations, the depth
    there)``."""
    def two(d: DeckBridge) -> tuple:
        return ((d.object_id, d.seats_a, d.depth_a), (d.object_id, d.seats_b, d.depth_b))
    # W7b: the floor stays level through the trench past the deck's end to
    # the frame's floor end (``DeckBridge.beyond``), then climbs
    r_n = db.walls[:2] if db.walls else None
    past = [wall_strip(r_n[0], r_n[1], va, vb, g0, g1).exterior.coords
            for (va, vb), (g0, g1) in db.beyond] if r_n else []
    s_own = max((axis.project(Point(q)) for q in (*db.ring, *(p for c in past for p in c))),
                default=0.0)
    x = axis.intersection(deck_polygon(other)) if other is not None and other is not db else None
    if x is None or x.is_empty:
        return s_own + gap, None, (), two(db), None
    s_other = max(s_own, min(axis.project(Point(q)) for g in getattr(x, "geoms", [x])
                             for q in g.coords))
    # the stop: where the axis meets the line halfway across the stretch
    (nx, ny), off = _gap_line(db, other)
    a, b = axis.interpolate(s_own), axis.interpolate(s_other)
    fa, fb = a.x * nx + a.y * ny - off, b.x * nx + b.y * ny - off
    stop = s_own if abs(fb - fa) <= 1e-9 else s_own + (s_other - s_own) * fa / (fa - fb)
    return stop, stop, (s_own, s_other), two(db) + two(other), other


def deck_side(db: DeckBridge, inward: XY) -> int:
    """Which way a mouth under ``db`` looks into its bore — ``+1`` / ``-1``
    across the line between the deck's two end lines: the carriageways
    whose mouths stand on one side of the deck are one cut, the two sides
    two."""
    ax = sum(p[0] for p in db.seats_a) / len(db.seats_a)
    ay = sum(p[1] for p in db.seats_a) / len(db.seats_a)
    bx = sum(p[0] for p in db.seats_b) / len(db.seats_b)
    by = sum(p[1] for p in db.seats_b) / len(db.seats_b)
    return 1 if inward[0] * -(by - ay) + inward[1] * (bx - ax) >= 0.0 else -1
