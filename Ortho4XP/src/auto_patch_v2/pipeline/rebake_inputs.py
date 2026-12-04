"""THE PLANAR AND SOLVED FACTS THE REBAKE PLAN READS beyond the pack
partition (owner RULINGS 2026-10-04x (1); 04f-1): the plate seats of the
tunnel walls and basins, the excluded and authored placements, the
below-grade regions and the solved deck datum — ONE assembly
(:func:`_rebake_inputs`) for the build's emit stage and any instrument
that replays its rebake section."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from ..emit.rebake import deck_datum_from_surface
from . import authored_seats as _authored_seats

__all__ = ["plate_stations"]


def _plate_seats(pm, law, seats=None) -> dict[str, tuple[float, list, float]]:
    """Placement id -> ``(plate y, stations in frame xy)`` for every
    PLATE-seated structure member: a tunnel wall object (RULINGS
    2026-09-05n-4: plate height above its seat; the stations stand at the
    walls' OUTER FACE + ``emit.identity.min_distinct_spacing_m`` outward,
    every ``bridge.abutment_sample_step_m`` along the object's own
    footprint — RULINGS 2026-09-08d (c): never on the rim ring, whose
    vertices sample the trench drop (OTHH tunnels middle-west/-east
    −2.30 / −2.09), and whichever side of the outer face the rim stands
    on) and a basin member (RULINGS 2026-09-06b (3), ``basin.seat =
    "floor_plate"``: the family's floor-plate y — NEGATIVE, under the
    rendered y = 0 plane — and points ON the trench floor face, so the
    seat's delta = floor − (mesh(anchor) + agl + plate y) lands the plate
    on the floor — and, 2026-09-09ac (2), ONLY for the basin's own
    witness resource ``Basin.witness_id``, never for every member).  ``emit/rebake._plate_reading`` reads both alike.

    AUTHORED TO THE CUT (object-placement spec §18 (3); owner RULINGS
    2026-10-07c (3)-(5)): a member whose authored seat already works over
    the cut (``seats``, ``authored_seats.seat_records``) is NOT entered —
    it is never re-seated; a wall that is re-seated carries the pack's
    median proud height as the plate's clearance over the ground its
    stations read (0.0 = flush, 05n-4)."""
    seats = _authored_seats.seat_records(pm, law) if seats is None else seats
    kept = _authored_seats.kept_ids(seats)
    from shapely.geometry import LineString as _LS
    from shapely.geometry import Point as _Pt
    from shapely.geometry import Polygon as _Poly
    grid = law.tables.emit.identity.min_distinct_spacing_m
    step = law.tables.structures.bridge.abutment_sample_step_m
    rim_off = law.tables.structures.tunnel.wall_gap_m + law.tables.structures.tunnel.wall_band_width_m
    tol = law.tables.structures.tunnel.wall_band_width_m + 2.0 * grid
    out: dict[str, tuple[float, list]] = {}
    for tn in pm.structures:
        if tn.source != "object" or not tn.objects:
            continue
        # RULINGS 2026-09-08o: the stations stand OUTSIDE the EMITTED rim
        # ring (``wall_path``) on at-grade ground, never on the mesh wall
        # face (57 of unit:8's 70 stations lay inside the rim ring, pushed
        # outside the outer face by the arrangement's snap) and never in
        # the ramp beyond the wall end
        beyond = None
        if tn.top_s > tn.wall_length_m + 1e-6 and len(tn.axis) >= 2:
            ax = _LS(tn.axis)
            s0, s1 = min(tn.wall_length_m, ax.length), min(tn.top_s, ax.length)
            if s1 - s0 > 1e-6:
                seg = [ax.interpolate(s0)] + [_Pt(q) for q in tn.axis
                                                if s0 < ax.project(_Pt(q)) < s1] + [ax.interpolate(s1)]
                beyond = _LS([(q.x, q.y) for q in seg]).buffer(tn.half_width_m + rim_off + grid)
        pts = plate_stations(tn.footprint, grid, step, tn.wall_path, beyond)
        if not pts:
            # no footprint recorded: the rim ring inside the walls (pre-08d)
            pts = list(tn.wall_path)
            if tn.wall_length_m > 0.0 and tn.top_s > tn.wall_length_m + 1e-6:
                ax = _LS(tn.axis)
                pts = [p for p in pts if ax.project(_Pt(p)) <= tn.wall_length_m + tol]
        for oid in tn.objects:
            if oid in kept:
                continue
            # the seat reads the CREST (plate_y_m): an edge wall's depth
            # is the bore law's, its crest still goes flush (2026-09-06c)
            out[oid] = (float(tn.plate_y_m or tn.depth_m), pts,
                        float((seats.get(oid) or {}).get("proud_m") or 0.0))
    out.update(_edge_seat_plates(pm, kept, law))
    if law.tables.structures.basin.seat != "floor_plate":
        return out
    for b in pm.basins:
        floor = _Poly(b.ring)
        inner = floor.buffer(-2.0 * grid)
        pts = list((inner if not inner.is_empty and inner.geom_type == "Polygon"
                    else floor).exterior.coords)[:-1]
        if not pts:
            continue
        # RULINGS 2026-09-09ac (2): the plate seat is the BASIN'S OWN
        # WITNESS RESOURCE's — the object whose floor plate the basin cut
        # (``Basin.witness_id``, the deepest genuine solid, the one
        # ``plate_y_m`` is measured from).  Another member whose plate
        # merely SHARES that plate y is not plate-seated: it seats by its
        # feet like any other resource (measured at LEMD: 12 of the 13
        # "plate" members were terminal slabs the basin half claimed at
        # the T4S basin's own −7.048 / +5.206 / … plate y, standing them
        # 12–17 m off their own feet — spec §11.4).
        # A SPLIT-LEVEL BUILDING (``planar/split_level_pit``) is one frame:
        # every member seats its lower floor on the floor, as one
        seated = (b.member_ids if b.kind == "split_level" else (b.witness_id,)) \
            if b.witness_id else ()
        for oid in seated:
            if oid in kept:
                continue
            # ... and the plate stands ``floor_clearance_m`` ABOVE the
            # trench floor its stations read (11t §24 (2)): the floor row
            # dropped the terrain by that much so the plate renders, and a
            # seat without it would chase the object straight back down.
            # ... and a split-level building's lower floor is a DATUM: it
            # meets the floor at its stations at any authored height (a
            # lower floor authored under the zero, KLAX's terminals at y -4,
            # otherwise kept its zero on the pit floor and sank a storey)
            clear = b.clearance(law.tables.structures.basin.floor_clearance_m)
            out.setdefault(oid, (float(b.plate_y_m), pts, clear, SPLIT_PLATE)
                           if b.kind == "split_level" else (float(b.plate_y_m), pts, clear))
    return out


#: the plate kind of an EDGE BRIDGE's seat (``anchor_rule.datum_of``)
EDGE_PLATE = "edge"
def _kept_published(airport, pm=None, agp_report=None) -> dict[str, dict]:
    """#2065 A3 rule 9: placement id -> ``{"mode": "kept", "route_mids",
    "graded", "zero"}`` of each KEPT bridge's deck: the midpoints ``(lat,
    lon)`` of its two route end lines and of those the pack stage GRADED
    (``rebake_plan.with_kept`` matches them to the rectangle's ends), and the
    PREDICTED seat the pack stage graded them to (``DeckStack.zero_z``).

    #2090: EVERY deck of ``Airport.kept_bridges`` is published, a deck whose
    stack was not minted (no GRADED end) or not kept by the planar stage
    with no route ends, no graded end and no zero: the bridge class is the
    one place its datum is decided (``with_kept`` clears the graded-face
    datum the pack stage's predicted seat never read).

    #1718 B3: a deck KEPT BY ITS CROSSING (``model/free_bridge.
    OVERPASS_PREFIX``) is not published: the overpass plate seats it.

    #2062 R5 E′5: a kept stack OVER A RAMP FLOOR (``DeckStack.over_floor``)
    publishes both route mids, its rowed ends as ``graded`` and every other
    land end as ``joined``, and its zero.

    #2090 B6: a deck whose end JOINS an AGP follower's floor publishes the
    joined ends' midpoints (``"joined"``) and its FINAL zero (the predicted
    zero plus its group's stage-2 delta, ``constraints/agp_level.stack_zero``
    — ``agp_report`` the rewrite's report), graded ends or not."""
    from ..model.deck_stack import KEPT, live_stacks
    from ..model.free_bridge import OVERPASS_PREFIX
    out: dict[str, dict] = {}
    for fb in getattr(airport, "kept_bridges", ()) or ():
        if str(getattr(fb, "id", "")).startswith(OVERPASS_PREFIX):
            continue
        for oid in fb.deck_ids():
            out[str(oid)] = {"mode": "kept", "route_mids": [], "graded": []}
    # #1718 B3: a deck kept by its crossing is seated by the overpass read
    # (``OVERPASS_PLATE``), never by a kept record
    stacks = [s for s in live_stacks(getattr(airport, "deck_stacks", ()) or (), pm)
              if s.kind == KEPT and not str(s.bridge).startswith(OVERPASS_PREFIX)]
    if not stacks:
        return out
    to_ll = airport.frame.transformers()[1]

    def mid(line) -> list:
        x = sum(p[0] for p in line) / len(line)
        y = sum(p[1] for p in line) / len(line)
        return [round(v, 9) for v in to_ll(x, y)]
    from ..constraints.agp_level import stack_zero
    groups = tuple(getattr(pm, "agp_groups", ()) or getattr(airport, "agp_groups", ()) or ())
    for st in stacks:
        # #2062 R5 E′5: a stack OVER A FLOOR publishes its rowed ends as
        # graded and every other land end as joined: both ends flagged, the
        # object stage takes the published zero on any mesh
        over = bool(getattr(st, "over_floor", ()))
        rowed = st.rowed_ends() if over else st.graded_ends()
        for d in st.decks:
            lines = [ln for ln in (d.end_a, d.end_b) if ln]
            graded = [mid(e.stations) for e in rowed if e.object_id == d.object_id]
            joined = [mid(e.stations) for e in (st.ends if over else st.joined_ends())
                      if e.object_id == d.object_id and (not over or e not in rowed)]
            if len(lines) == 2 and (graded or joined):
                out[d.object_id] = {"mode": "kept", "route_mids": [mid(ln) for ln in lines],
                                    "graded": graded,
                                    "zero": round(stack_zero(st, groups, agp_report), 4)}
                if joined:
                    out[d.object_id]["joined"] = joined
    return out


#: the plate kind of a SPLIT-LEVEL building's lower floor (``planar/split_level_pit``)
SPLIT_PLATE = "split_level"
def _edge_seat_plates(pm, kept, law=None) -> dict[str, tuple]:
    """Placement id -> ``(0.0, [seat], 0.0, EDGE_PLATE)`` for every edge
    bridge an edge trench meets (``Tunnel.edge_seats``,
    ``planar/bridge_span``): its ZERO — the deck its top is — sits on the
    solved surface at its seat, the airside pavement it edges (owner
    RULINGS 2026-10-27r "the top of the objects flush with the airside
    surface"; sim read 2026-10-28T14:26Z point 2: a single-placement edge
    object re-cut as a BASIN body took its zero from the trench's rim, 8-10
    m under the taxiway).  The anchor reads it FIRST (§16e's datum,
    ``anchor_rule.datum_of``), ahead of the basin rim."""
    out: dict[str, tuple] = {}
    for ov in getattr(pm, "overpasses", ()) or ():
        # a ROAD OVERPASS (``planar/overpass_deck``, RULINGS 2026-10-30f
        # (5)): its zero on the road beneath, every deck piece's stations
        if ov.object_id not in kept:
            y, st, *rest = out.get(ov.object_id, (0.0, [], 0.0, OVERPASS_PLATE))
            out[ov.object_id] = (y, st + [tuple(p) for p in ov.stations
                                          if tuple(p) not in st], *rest)
    tops: dict[str, dict] = {}
    if law is not None and getattr(pm, "decks", ()):
        from ..constraints.deck_lines import end_lines
        for oid, es in sorted(end_lines(pm, law).items()):
            _deck_plate(out, oid, es, kept, pm, tops)
    for tn in pm.structures:
        if getattr(tn, "deck_bridge", ""):
            continue
        for oid, seat, _depth in getattr(tn, "edge_seats", ()) or ():
            if oid not in kept:
                out.setdefault(oid, (0.0, [tuple(seat)], 0.0, EDGE_PLATE))
    for oid, by_pt in tops.items():
        # the deck's y is the stations' own mean top, each station once —
        # the reference ``constraints/edge_deck._station_rows`` holds every
        # station flush from (RULINGS 2026-10-30a (1))
        y, st, *rest = out[oid]
        y = sum(by_pt.values()) / len(by_pt)
        if len(rest) > 3 and rest[3]:
            # RULINGS 2026-11-18i (b): a span cut carries each station's top
            # off the mean -- a graded band reads its ground less it
            # (``airport/deck_plates._span_grade``)
            rest = [*rest[:3], (*tuple(rest[3])[:4],
                                tuple(round(by_pt.get(tuple(p), y) - y, 4) for p in st)),
                    *rest[4:]]
        if len(rest) > 4:
            # walled-multibridge spec W9: each piece's stations' tops too
            rest = [*rest[:4], tuple(
                (ring, tag, pts, tuple(round(by_pt.get(p, y) - y, 4) for p in pts), cut)
                for ring, tag, pts, cut in rest[4])]
        out[oid] = (y, st, *rest)
    _unit_members(out, pm, kept)
    return out


def _unit_members(out: dict, pm, kept) -> None:
    """ONE ZERO PER UNIT (owner 2026-11-03T23:21Z): every placement
    co-placed with a pack deck (``DeckBridge.members``, its frame — EDDF's
    ``Bridge_4_hard`` with its ``_asph`` / ``_asph_dark`` layers, one anchor)
    takes the deck's own plate, so the frame seats at one zero; read each on
    its own ring they stood at 104.92 / 103.67 / 106.22 (#1663)."""
    for db in getattr(pm, "decks", ()) or ():
        plate = out.get(db.object_id)
        if plate is None or plate[3] != DECK_PLATE:
            continue
        for m in db.members:
            if m != db.object_id and m not in kept:
                out.setdefault(m, plate)


#: the plate kind of a HARD-DECK BRIDGE's end lines (``airside_deck_seat``)
DECK_PLATE = "deck"
#: the plate kind of a ROAD OVERPASS's road beneath (``airside_deck_seat``):
#: its y is the zero's own, 0.0
OVERPASS_PLATE = "overpass"


def _deck_plate(out: dict, oid: str, es, kept, pm, tops: dict) -> None:
    """A PACK DECK's deck member (owner RULINGS 2026-10-30a (1),
    ``planar/deck_bridge``; deck redesign §1: read off ``PlanarMap.decks``
    whether or not a corridor runs under it): ``(deck top y, every end
    line's stations, 0.0, DECK_PLATE[, anchor zero])`` — its zero is the
    solved surface at its end lines less its top, ONE zero for the whole
    frame (``airside_deck_seat.airside_zero`` reads it first); ``es`` its
    end lines (``constraints/deck_lines``), every deck piece of the object.

    #1692: the stations are the SEAT VERTICES the design solve held flush
    (the pavement the end lines name) — never the raw ring points: a
    facing contact that wraps the deck's corner stands its last stations
    on the side edge beside the trench, and KBNA's walled cut read them
    166.6-171.6 m, the zero 0.53 m under the taxiway."""
    if oid in kept or not es:
        return
    deck = es[0].deck
    if getattr(deck, "witness", "") == "generated":
        return          # spec 2123: no pack placement to reseat; the object
        #                 stage writes it (``pipeline/generated_publication``)
    bottom = float(deck.bottom_y)
    y, st, *rest = out.get(oid, (0.5 * (deck.top_a + deck.top_b), [], 0.0, DECK_PLATE))
    # deck-end-anchors spec §3: the zero the anchors state — the anchor's
    # level less its end line's top, less the frame's bottom
    held = [a for a in getattr(pm, "deck_anchors", ()) or () if a.object_id == oid]
    if held and len(rest) < 3:
        rest = [*rest, held[0].z_m - held[0].top_y - bottom]
    pieces = _deck_pieces(es, pm)
    cuts = list(dict.fromkeys(cut for *_r, cut in pieces if cut))
    if len(cuts) == 1 and len(rest) == 3:
        # owner RULINGS 2026-11-18i: the deck was cut to its spans
        # (``planar/deck_span_cut``) -- the object stage keeps those bands;
        # pieces cut on two or more axes are cut into cells instead, from
        # every piece's own cut (walled-multibridge spec W6)
        rest = [*rest, cuts[0]]
    by_pt = tops.setdefault(oid, {})
    for e in es:
        pts = [tuple(pm.vertices[v].xy) for v, _w in e.terms]
        # #2241: a slab falling along its end line: each station its own top
        own = dict(getattr(e, "tops", ()) or ())
        for (v, _w), p in zip(e.terms, pts, strict=True):
            by_pt.setdefault(p, bottom + float(own.get(v, e.depth)))
        st = st + [p for p in pts if p not in st]
    # W9: EVERY piece published, its own stations and span cut
    while len(rest) < 4:            # an absent anchor zero / span cut
        rest = [*rest, None if len(rest) == 2 else ()]
    rest = [*rest[:4], pieces]
    out[oid] = (y, st, *rest)


def _deck_pieces(es, pm) -> tuple:
    """``(ring, tag, stations, span_cut)`` per deck piece of the end lines
    ``es`` (frame xy; walled-multibridge spec W9): the tag ``road`` for a
    road deck (W2 (b)), else ``airside``; the stations the seat vertices of
    its own end lines, in order."""
    out: dict[int, list] = {}
    for e in es:
        d = e.deck
        rec = out.setdefault(id(d), [tuple(tuple(q) for q in getattr(d, "ring", ())),
                                     "road" if getattr(d, "family", "") == "road" else "airside",
                                     [], tuple(getattr(d, "span_cut", ()) or ())])
        rec[2] += [p for p in (tuple(pm.vertices[v].xy) for v, _w in e.terms) if p not in rec[2]]
    return tuple((r, t, tuple(pts), c) for r, t, pts, c in out.values())


def plate_stations(footprint, standoff_m: float, step_m: float, rim_path=(),
                   exclude=None) -> list:
    """RULINGS 2026-09-08d (c) / 2026-09-08o: the plate seat's stations for
    a wall object of plan ``footprint`` (its walls' outer faces, a ring in
    frame xy): the footprint UNITED with the emitted rim ring (``rim_path``
    — the trench's at-grade rim as built, which the arrangement's outward
    snap can push OUTSIDE the outer face, 08e deviation 2) where that ring
    lies against the footprint, grown by ``standoff_m`` (mitred, so the
    corners stay corners) and sampled every ``step_m`` along the exterior
    — points OUTSIDE both the wall and the rim ring, on the at-grade
    ground, never on the mesh wall face; a station inside ``exclude`` (the
    ramp beyond the wall end) is dropped.  ``[]`` without a footprint."""
    import math as _m

    from shapely.geometry import Point as _Pt
    from shapely.geometry import Polygon as _Poly
    from shapely.ops import unary_union as _uu
    if not footprint or len(footprint) < 3:
        return []
    poly = _Poly(footprint)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.is_empty or poly.geom_type != "Polygon":
        return []
    region = poly
    rim = None
    if rim_path and len(rim_path) >= 3:
        rim = _Poly(rim_path)
        if not rim.is_valid:
            rim = rim.buffer(0)
        if not rim.is_empty:
            # only the rim's extent AGAINST the object: the rim beyond the
            # walls (an OSM stand-off along the climb) is the ramp's
            near = rim.intersection(poly.buffer(standoff_m * 2.0, join_style="mitre"))
            poke = near.difference(poly) if not near.is_empty else near
            if not poke.is_empty and poke.area > 1e-9:
                # the rim stands outside the wall somewhere: the region grows
                # by it (a rim wholly inside the wall leaves the footprint as
                # it is — the ring keeps its own vertex order)
                region = _uu([poly, near])
                if region.geom_type != "Polygon":
                    region = max((g for g in region.geoms if g.geom_type == "Polygon"),
                                 key=lambda g: g.area, default=poly)
    ring = region.buffer(standoff_m, join_style="mitre").exterior
    n = max(4, int(_m.ceil(ring.length / step_m)))
    pts = [tuple(ring.interpolate(k * ring.length / n).coords[0]) for k in range(n)]
    keep = []
    for q in pts:
        pq = _Pt(q)
        if rim is not None and not rim.is_empty and rim.contains(pq):
            continue
        if exclude is not None and not exclude.is_empty and exclude.contains(pq):
            continue
        keep.append(q)
    return keep


def _basin_polygon(b):
    """A basin's admitted region as a frame polygon (the deck signature's
    below-grade spanning evidence, 04k), ``None`` when degenerate."""
    from shapely.geometry import Polygon
    try:
        p = Polygon(b.region or b.ring)
        return p if p.is_valid and not p.is_empty else p.buffer(0)
    except (ValueError, TypeError):
        return None


def _stamp_cut_rings(seats: dict, pm, airport) -> None:
    """Owner RULINGS 2026-10-26d (#1331): each pack OBJECT cut's footprint
    ring, ``[[lat, lon], ...]``, on the seat record of every placement it
    was read from (``airport/cut_deck_seat.CUT_RING``) — the witness the
    object stage reads to seat a pack deck over the pack's own cut."""
    from ..airport.cut_deck_seat import CUT_FRAME_Z, CUT_RING
    to_ll = airport.frame.transformers()[1]
    for tn in getattr(pm, "structures", ()):
        if getattr(tn, "source", "") != "object":
            continue
        ring = tuple(getattr(tn, "footprint", ()) or ()) or tuple(tn.wall_path or ())
        if len(ring) < 3:
            continue
        ll = [[round(q[0], 9), round(q[1], 9)] for q in (to_ll(x, y) for x, y in ring)]
        for oid in tn.objects:
            if oid in seats:
                seats[oid][CUT_RING] = ll
                if getattr(tn, "cut_frame", ()):
                    # owner 2026-11-05 §0.5: the frame zero its floor was read at
                    seats[oid][CUT_FRAME_Z] = round(float(tn.cut_frame[1]), 3)


def _keep_cut_rings(model_seats: list, floor_seats: _t.Sequence) -> list:
    """#1883: a model seat that takes a floor's row (a hidden cut shell,
    2026-11-13i) keeps the cut ring that floor's record carried
    (``cut_deck_seat.CUT_RING``): the ring is the witness the object stage
    seats the frame's deck pieces over the cut by, and losing it with the
    record left LGAV's NE taxiway deck at the frame zero, 3 m under the
    taxiway the patch ran onto it."""
    from ..airport.cut_deck_seat import CUT_RING
    rings = {str(r["id"]): r[CUT_RING] for r in floor_seats or () if r.get(CUT_RING)}
    return [({**m, CUT_RING: rings[str(m["id"])]}
             if str(m["id"]) in rings and not m.get(CUT_RING) else m) for m in model_seats]


def _portal_footprints(pm) -> dict[str, _t.Any]:
    """Portal id -> its OWN FOOTPRINT (frame metres) of every roofed portal
    seated at its pinned floor (``Tunnel.portal_footprint``, #1689 R2 A2 /
    R3)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    out: dict[str, _t.Any] = {}
    for tn in getattr(pm, "structures", ()) or ():
        rings = getattr(tn, "portal_footprint", ()) or ()
        polys = [Polygon(r) for r in rings if len(r) >= 3]
        if tn.portal and polys:
            out[str(tn.portal)] = unary_union([out[str(tn.portal)], *polys]) \
                if str(tn.portal) in out else unary_union(polys)
    return out


def _mouth_wings(pm, law, airport, objects, plates, authored, excluded) -> tuple[dict, list]:
    """#2099 (spec ``docs/specs/2099-mouth-groups.md`` §2): ``(wing plates,
    wing records)`` -- each mouth group's wings (``airport/mouth_group``) seated
    by the seat the mouth itself has: its plate (a hard-deck bridge's end
    lines) or its whole-row record (a portal's floor, an entrance's face).
    A row any other rule seats is no candidate (one authority per row)."""
    from ..airport import mouth_group as _mg
    from ..airport import terrain_shaped as _ts
    taken = set(plates) | set(excluded) | {str(r.get("id")) for r in authored}
    from ..airport.ramp_wing import mapped_roads
    groups, notes = _mg.mouth_groups(getattr(airport, "partition", None), objects,
                                     _mg.mouths_of(pm), _solid_cache(law), law, taken,
                                     mapped_roads(airport))
    if groups or notes:
        for line in _mg.log_lines(str(getattr(airport, "icao", "")), groups, notes):
            print(line)
    plated = [g for g in groups if g.mouth.object_id in plates]
    rowed = [g for g in groups if g.mouth.object_id not in plates]
    return (_mg.wing_plates(plated, plates),
            _mg.wing_records(rowed, authored, _ts.PORTAL_SEAT))


def _retaining_plates(pm, law, airport, plates, authored, excluded) -> dict:
    """#1934 R3, RULINGS 2026-11-20m (``airport/retaining_seat``): placement
    id -> ``(footing y, low-side stations, 0.0, RETAINING_PLATE)`` for each
    retaining wall no other rule seats."""
    from ..airport.retaining_seat import RETAINING_PLATE, retaining_seats
    from ..classify.rules import load_rules
    taken = set(plates) | set(excluded) | {str(r.get("id")) for r in authored}
    service = load_rules().service
    got = retaining_seats(airport, service,
                          float(law.tables.emit.identity.min_distinct_spacing_m),
                          float(law.tables.structures.bridge.abutment_sample_step_m),
                          taken, level_m=float(getattr(law.tables.structures.placement,
                                                       "split_bar_m", 0.0) or 0.0),
                          level_break=_level_break(pm, law, service))
    for w in got:
        where = ("footing y {:+.2f} on the road beside it (RULINGS 2026-11-20m)" if w.footing
                 else "y {:+.2f} on its upper ground").format(w.y)
        print(f"[{getattr(airport, 'icao', '')}] retaining wall {w.oid} "
              f"({w.resource.rsplit('/', 1)[-1]}): {where}, {len(w.stations)} stations")
    return {w.oid: (w.y, list(w.stations), 0.0, RETAINING_PLATE) for w in got}


def _level_break(pm, law, service):
    """RULINGS 2026-11-20m: ``def (low stations, upper stations) -> bool`` --
    a wall stands on a LEVEL BREAK where at least half its low-side stations
    are within ``[service] retaining_wall_step_ring_m`` of a GROUNDSIDE
    pavement (the road) and half its upper-side stations of an AIRSIDE one
    (``law.tables.contact_roles``); ``None`` with no planar map."""
    if pm is None or not getattr(pm, "faces", None):
        return None
    from shapely import STRtree, points

    from ..law.tables import contact_roles, pavement_roles, role_side
    from ..planar.index import face_polygon
    reach = float(getattr(service, "retaining_wall_step_ring_m", 0.0) or 0.0)
    air = contact_roles(law)
    road = frozenset(r for r in pavement_roles(law) if role_side(law, r) == "groundside")

    def tree(roles):
        polys = [face_polygon(pm, fid) for fid, f in pm.faces.items() if f.role in roles]
        polys = [p for p in polys if p is not None and not p.is_empty]
        return STRtree(polys) if polys else None
    t_road, t_air = tree(road), tree(air)

    def near(t, pts) -> bool:
        if t is None or not pts:
            return False
        hit = t.query(points([tuple(p) for p in pts]), predicate="dwithin", distance=reach)[0]
        return 2 * len(set(hit.tolist())) >= len(pts)
    return lambda low, up: near(t_road, low) and near(t_air, up)


def _hung_wedges(pm, law, airport, plates, authored, excluded) -> dict:
    """#2099 F2 P5 (``airport/hung_wall_seat``): placement id -> ``(top y,
    airside stations, 0.0, WALL_TOP_PLATE)`` for each hung wedge wall no
    other rule seats (P5b: the kind keeps its plate datum at any sign of top
    y and out of every §16g unit)."""
    from ..airport.hung_wall_seat import WALL_TOP_PLATE, hung_wedge_plates
    from ..classify.rules import load_rules
    from ..law.tables import airside_stage_roles
    from ..planar.index import face_polygon
    roles = airside_stage_roles(law)
    airside = [face_polygon(pm, fid) for fid, f in pm.faces.items() if f.role in roles]
    taken = set(plates) | set(excluded) | {str(r.get("id")) for r in authored}
    got = hung_wedge_plates(airport, airside, law, load_rules().service, _solid_cache(law), taken)
    for w in got:
        print(f"[{getattr(airport, 'icao', '')}] hung wedge wall {w.oid}: top y {w.top_y:+.2f}, "
              f"foot range {w.foot_range:.2f} m, airside {100 * w.share:.0f} % upper / "
              f"{100 * w.other:.0f} % other, {len(w.stations)} stations")
    return {w.oid: (w.top_y, list(w.stations), 0.0, WALL_TOP_PLATE) for w in got}


def _portal_plates(pm, law, airport, plates, authored, excluded) -> dict:
    """#2120 R2 P2 (``airport/cut_portal_seat``): placement id -> ``(cover
    slab y, cover-side stations, 0.0, PORTAL_PLATE)`` for each portal in a
    cut no other rule seats; 2120-WF3 P1: the slab on the airside pavement
    of the solved surface (the roles ``_hung_wedges`` reads)."""
    from ..airport.cut_portal_seat import PORTAL_PLATE, portal_seats
    from ..law.tables import airside_stage_roles
    from ..planar.index import face_polygon
    roles = airside_stage_roles(law)
    paved = [g for fid, f in pm.faces.items() if f.role in roles
             for g in (face_polygon(pm, fid),) if g is not None] \
        if getattr(airport, "cut_portals", ()) else []
    taken = set(plates) | set(excluded) | {str(r.get("id")) for r in authored}
    got = portal_seats(airport, float(law.tables.emit.identity.min_distinct_spacing_m),
                       float(law.tables.structures.bridge.abutment_sample_step_m), taken,
                       paved=paved, cache=_solid_cache(law), law=law)
    for w in got:
        print(f"[{getattr(airport, 'icao', '')}] portal in a cut {w.oid} "
              f"({w.resource.rsplit('/', 1)[-1]}): y {w.top_y:+.2f} on the cover, "
              f"{len(w.stations)} stations")
    return {w.oid: (w.top_y, list(w.stations), 0.0, PORTAL_PLATE) for w in got}


def _cut_bridge_plates(law, airport, objects, regions, taken) -> dict:
    """#2120 S (``airport/cut_bridge``): placement id -> ``(deck top y at
    the cover-side end, its stations, 0.0, CUT_BRIDGE_PLATE)`` for every
    member of each bridge over a portal's cut no other rule seats: one
    plate, so every record of the frame is led by it
    (``open_frame_seat.LEAD_PLATES``) -- a rider holding none took its
    connected group's median on the cut floor (KATL build, 293.54)."""
    import time

    from ..airport.cut_bridge import cut_bridges
    from ..airport.cut_portal_seat import CUT_BRIDGE_PLATE
    t0 = time.perf_counter()
    got = cut_bridges(airport, objects, regions, _solid_cache(law),
                      float(law.tables.emit.identity.min_distinct_spacing_m),
                      float(law.tables.structures.bridge.abutment_sample_step_m), taken)
    for w in got:
        print(f"[{getattr(airport, 'icao', '')}] bridge over a portal's cut "
              f"({w.resource.rsplit('/', 1)[-1]}, {len(w.members)} members, cut of "
              f"{w.portal}): deck top y {w.top_y:+.2f} at its cover-side end, "
              f"{len(w.stations)} stations ({time.perf_counter() - t0:.2f} s)")
    return {oid: (w.top_y, list(w.stations), 0.0, CUT_BRIDGE_PLATE)
            for w in got for oid in w.members}


def _portal_cuts(pm, airport) -> list:
    """#2120 R2 P2: the open cut beyond each mouth a portal in a cut walls
    (``PlanarMap.mouth_walls``) as a below-grade region ``(polygon, owner
    ids)`` -- a candidate deck over it spans the cut (04k), the portal itself
    never."""
    from shapely.geometry import Polygon
    owners: dict[str, list[str]] = {}
    for p in getattr(airport, "cut_portals", ()) or ():
        owners.setdefault(p.resource, []).append(p.object_id)
    out = []
    for ring, _depth, path in getattr(pm, "mouth_walls", ()) or ():
        if path in owners and len(ring) >= 3:
            g = Polygon(ring)
            out.append((g if g.is_valid else g.buffer(0), tuple(owners[path])))
    return out


def _solid_cache(law):
    """A resource cache reading a frame's solids (the split-level reader's)."""
    from ..airport import frame_entry as _fe
    from ..airport.obj8 import ResourceCache
    return ResourceCache(law.tables.structures.basin.min_solid_thickness_m, _fe.quantum(law))


def _structure_ids(pm) -> set[str]:
    """The rows a planar structure holds (tunnel walls, mouths, portals,
    basins): never another seat's (``airport/underside_seat``'s ``taken``)."""
    return ({str(oid) for tn in getattr(pm, "structures", ()) or ()
             for oid in getattr(tn, "objects", ()) or ()}
            | {str(oid) for b in getattr(pm, "basins", ()) or ()
               for oid in getattr(b, "objects", ()) or ()})


def _underside_seats(airport, surf, objects, taken, touch_m: float,
                     storey_m: float) -> "tuple[list, _t.Sequence | None]":
    """``(seats, pads)``: ``airport/underside_seat.seat_records`` on the
    solved surface's object pads (read as the object stage reads them,
    ``placement_read``); ``None`` pads where nothing is read."""
    if not getattr(airport, "undersides", None) or surf is None:
        return [], None
    from ..airport import underside_seat as _us
    from ..airport.placement_read import pads_rims_from_graded_doc
    pads, _rims = pads_rims_from_graded_doc(surf.to_dict())
    return (_us.seat_records(airport, pads, objects, taken, touch_m, storey_m)[0]
            if objects else []), pads


def _seated(airport, surf, objects, plates, free_decks, authored):
    """What the portals, the entrances, the plates and the free decks seat
    (``unit_perimeter.Seated``, #2363 R1 (a)).  A row's zero: the record's
    elevation, the plate's anchor zero, else the solved surface at the
    plate's stations less its y (read to within ``GAP_M``).  ``None``:
    unread, or a portal seated at its floor -- it stands in the structure's
    own cut, and the ground beside it is the cut's."""
    from ..airport import terrain_shaped as _ts
    from ..airport.underside_seat import DECK_KINDS
    from ..airport.unit_perimeter import GAP_M, Seated
    from ..constraints.airside_top import _surface_z_at
    to_xy = airport.frame.transformers()[0]
    faces = [r for r in authored if r.get("seat") == _ts.ENTRANCE_SEAT]
    mouths = tuple((str(r["id"]), *to_xy(float(r["end"][1]), float(r["end"][0])),
                    float(r.get("reach_m") or 0.0)) for r in faces if r.get("end"))
    zeros = {str(r.get("id")): None if r.get("elevation") is None
             or r.get("seat") == _ts.PORTAL_SEAT else (float(r["elevation"]), 0.0)
             for r in authored if r not in faces}
    zeros.update({str(k): None if r.get("zero") is None else (float(r["zero"]), 0.0)
                  for k, r in free_decks.items()})
    rows = {str(r) for m in airport.undersides.values() for r in m.key}
    z_at = _surface_z_at(surf, to_xy, 4.0 * GAP_M)
    for oid, (y, stations, *rest) in plates.items():
        zero, tol = (rest[2] if len(rest) > 2 else None), 0.0
        if zero is None and str(oid) in rows:
            zs = sorted(z for p in stations for z in (z_at(*p[:2]),) if z is not None)
            zero, tol = (zs[len(zs) // 2] - float(y) if zs else None), GAP_M
        zeros[str(oid)] = None if zero is None else (float(zero), tol)
    return Seated(zeros, mouths, frozenset(
        str(o.id) for o in objects if str(getattr(o, "deck_kind", "") or "") in DECK_KINDS))


def _perimeters(airport, law, pads, seats, taken, seated, storey_m: float) -> list:
    """The perimeter records our ground is graded to (``airport/
    unit_perimeter``, RULINGS 2026-11-25m (2): each group at the zero it is
    WRITTEN at).  ``seats``: :func:`_underside_seats`'s records; ``taken``:
    the rows seated before them; ``seated``: :func:`_seated`, what is
    seated after them (#2363 R1 (a)).  The roads out of the bores' mouths
    are held (``airport/mouth_road_hold``, (b))."""
    from ..airport import mouth_road_hold as _mh
    from ..airport import unit_perimeter as _up
    from ..airport.terrain_fill import posting_shoulder_m
    from ..airport.underside_composite import dem_many
    icao = str(getattr(airport, "icao", ""))
    zeros = {str(r["unit"]): float(r["zero"]) for r in seats if not r.get("rider")}
    dropped: dict[str, str] = {}
    pers = _up.perimeters(airport, pads, zeros, storey_m, taken={str(t) for t in taken},
                          seated=seated, dropped=dropped)
    for unit, why in dropped.items():
        print(f"[{icao}] perimeter grade: {unit[:60]} not graded: {why} (#2363 R1)")
    post = getattr(airport.dem, "posting_m", None)
    shoulder = posting_shoulder_m(post() if callable(post) else None,
                                  float(airport.frame.origin[0]))
    pers = _mh.with_holds(pers, _mh.mouth_roads(getattr(airport, "osm_ways", ()), law),
                          dem_many(airport.dem), shoulder)
    n = sum(1 for p in pers if len(p.hold_half))
    if n:
        print(f"[{icao}] perimeter grade: {n} group(s) never raise the road out of a bore's "
              f"mouth ({sum(len(p.hold_half) for p in pers)} point(s), #2363 R1)")
    to_ll = _up.projector(airport.frame)[1]
    return [p.to_dict(to_ll) for p in pers]


def _rebake_inputs(pm, law, surf, airport, objects=(), agp_report=None,
                   group_seats=None) -> dict[str, _t.Any]:
    """THE PLANAR AND SOLVED FACTS the rebake plan reads beyond the pack
    partition — ``tunnel_objects`` (the plate seats) / ``exclude`` /
    ``below_grade`` / ``deck_datum``, the keywords ``rebake_screen.take``
    and ``rebake_plan.plan`` share.  ONE assembly: the build and any
    instrument that replays its rebake section call this.  ``objects`` (the
    loaded placements): each lifted row the terrain adapted to gets the
    zero its cut was read for (``airport/adapted_riders.seat_records``)."""
    _to_xy = airport.frame.transformers()[0]
    # a basin family is PLATE-seated onto its floor (2026-09-06b (3)),
    # never excluded; ``exclude`` stays for any other caller
    excluded = set() if law.tables.structures.basin.seat == "floor_plate" \
        else {oid for b in pm.basins for oid in b.objects}
    # seat = "none" (RULINGS 2026-09-08b/c, spec §2 / §3): a door
    # ramp's or a sunken road's family is NEVER re-seated by its
    # trench — the cluster law would sink the well's neighbours into
    # the ramp (measured OTHH: 8 Parking-Left/Right objects written)
    excluded |= {oid for tn in pm.structures
                 if tn.source in ("door", "sunken_road", "wall_corridor")
                 for oid in tn.objects}
    # AUTHORED TO THE CUT (object-placement spec §18 (3) (b)): a wall or a
    # pit whose authored seat already works over the cut is the author's —
    # no plate seat and no other seat either
    seats = _authored_seats.seat_records(pm, law)
    excluded |= _authored_seats.kept_ids(seats)
    _stamp_cut_rings(seats, pm, airport)
    # issue #1730: a terrain-shaped hard deck's row is seated at its DEM fit
    from ..airport import object_floor as _of
    from ..airport import terrain_shaped as _ts
    from ..constraints.airside_top import solved_entrance_zeros
    floors = tuple(getattr(pm, "object_floors", ()) or ())
    # #1903: a trench object's floor and its frame are written whole at
    # their read zero — no other seat moves them (a deck of the frame the
    # pavement drives across is planned: ``ObjectFloor.decks``, B2)
    floor_seats = _of.seat_records(floors, airport.frame.transformers()[1])
    excluded |= {str(r["id"]) for r in floor_seats if r.get("seat") != _of.FRAME_SEAT}
    # owner RULINGS 2026-11-13i: a terrain model's origin set is seated whole
    # at its no-float zero -- no other seat moves a row of it
    from ..airport import ground_shell as _gs
    from ..airport import terrain_model as _tm
    from ..airport.terrain_fill import posting_shoulder_m
    # issue #2056: airside is king -- a seated ground shell never stands
    # over the solved airside surface (#2077: nor a fill model's rim)
    _posting = getattr(airport.dem, "posting_m", None)
    airport = _dc.replace(airport, terrain_models=_gs.airside_capped(
        getattr(airport, "terrain_models", ()) or (), surf, _to_xy,
        posting_shoulder_m(_posting() if callable(_posting) else None,
                           float(airport.frame.origin[0]))))
    model_seats = _tm.seat_records(airport)
    # #2062 R2: a storey shell's rigid set is written whole at the
    # building's zero plus each row's lift -- no other seat moves a row of it
    from ..airport import storey_seat as _ss
    from ..airport.open_frame_seat import TOUCH_M
    from ..constraints.airside_top import _surface_z_at
    shells = tuple(getattr(pm, "storey_shells", ()) or ())
    storey_seats = _ss.seat_records(
        shells, pm, _surface_z_at(surf, _to_xy), objects, TOUCH_M, _solid_cache(law),
        float(law.tables.structures.building_pad.split_level_probe_m)) \
        if objects and shells else []
    # RULINGS 2026-11-25m (4) (spec U13): an admitted unit is written whole at
    # its underside zero ``D - t`` -- no other seat moves a row of it
    storey_m = float(law.tables.structures.building_pad.low_level_min_step_m)
    taken = (excluded | {str(r["id"]) for r in storey_seats}
             | {str(r["id"]) for r in model_seats} | {str(r["id"]) for r in floor_seats}
             | {str(r["id"]) for r in _ts.seat_records(airport)} | _structure_ids(pm))
    under_seats, pads = _underside_seats(airport, surf, objects, taken, TOUCH_M, storey_m)
    storey_seats = storey_seats + under_seats
    shelled = {str(r["id"]) for r in storey_seats}
    excluded |= shelled
    model_seats = [r for r in model_seats if str(r["id"]) not in shelled] + storey_seats
    modelled = {str(m["id"]) for m in model_seats}
    model_seats = _keep_cut_rings(model_seats, floor_seats)
    floor_seats = [r for r in floor_seats if str(r["id"]) not in modelled]
    from ..airport.adapted_riders import seat_records as _adapted_seats
    adapted = (_adapted_seats(objects, excluded - _authored_seats.kept_ids(seats)
                              - {str(r["id"]) for r in floor_seats} - modelled,
                              airport.frame.transformers()[1]) if objects else [])
    authored = (tuple(seats[k] for k in sorted(seats))
                + tuple(_ts.seat_records(airport))
                + tuple(_ts.portal_seat_records(
                    pm.structures, airport.frame.transformers()[1],
                    zeros=solved_entrance_zeros(pm, law, surf, _to_xy)))
                + tuple(floor_seats) + tuple(adapted))
    if objects:
        # #1689: a roofed portal's frame rides its floor seat
        ob = law.tables.structures.tunnel.object
        authored += tuple(_ts.portal_frame_records(
            authored, objects, float(ob.cover_placement_tol_m), _portal_footprints(pm),
            _solid_cache(law), float(ob.bore_end_tolerance_m)))
    plates = _plate_seats(pm, law, seats)
    if objects:
        # #2099: a mouth's WINGS ride the mouth's own seat at its floor
        p_wings, r_wings = _mouth_wings(pm, law, airport, objects, plates, authored,
                                        excluded | shelled | modelled)
        plates.update(p_wings)
        authored += tuple(r_wings)
        # #2099 F2 P5: a hung wedge wall's top is flush with the airside
        plates.update(_hung_wedges(pm, law, airport, plates, authored,
                                   excluded | shelled | modelled))
    # #2120 R2 P2: a portal in a cut stands its top on the cover
    plates.update(_portal_plates(pm, law, airport, plates, authored,
                                 excluded | shelled | modelled))
    from ..model.free_bridge import published as _free_published
    free_decks = {**_free_published(getattr(pm, "free_bridges", ()) or (),
                                    airport.frame.transformers()[1],
                                    float(law.tables.structures.bridge.free_end_ground_out_m)),
                  **_kept_published(airport, pm, agp_report)}
    if objects:
        # #2120 S: a bridge over a portal's cut stands its deck on the cover
        plates.update(_cut_bridge_plates(
            law, airport, objects, _portal_cuts(pm, airport),
            set(plates) | excluded | shelled | modelled | set(free_decks)
            | {str(r.get("id")) for r in authored}))
    # #1934 R3 (RULINGS 2026-11-20m): a retaining wall's footing on its low side
    plates.update(_retaining_plates(pm, law, airport, plates, authored,
                                    excluded | shelled | modelled))
    # ... written WHOLE at it, like a floor's frame: a plan split hands the
    # row to its bodies and drops the seat (``terrain_shaped.row_seats``)
    excluded |= {str(r["id"]) for r in authored if r.get("seat") == _ts.PORTAL_SEAT}
    from ..constraints.group_seat import published as _group_seats
    return {
        "free_decks": free_decks,
        # RULINGS 2026-12-04a/b: each object group's one seat, chosen
        # between the stages (``constraints/group_seat``)
        "group_seats": _group_seats(group_seats, airport, law, surf),
        # RULINGS 2026-11-25m (2): the tile raster's half of the grade
        "perimeters": [] if pads is None else _perimeters(
            airport, law, pads, under_seats, taken,
            _seated(airport, surf, objects, plates, free_decks, authored), storey_m),
        "tunnel_objects": plates,
        # one authority per row (``terrain_shaped.row_seats``): a storey
        # shell's row takes its shell's seat alone
        "authored_seats": (tuple(r for r in authored if str(r.get("id")) not in shelled)
                           + tuple(model_seats)),
        "exclude": excluded,
        "below_grade": ([(_basin_polygon(b), tuple(b.objects)) for b in pm.basins]
                        + _portal_cuts(pm, airport)),
        # the SOLVED surface's value at every hard deck — ``emit/rebake.py``
        "deck_datum": lambda ring, _s=surf: deck_datum_from_surface(_s, ring, _to_xy)}
