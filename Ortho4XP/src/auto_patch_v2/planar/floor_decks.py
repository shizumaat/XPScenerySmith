"""A DECK OVER THE PACK'S CUT ENDS ON ITS TAXIWAY (#1883 round 3 B2; owner
RULINGS 2026-11-04a (16), 2026-11-03e (4)/(6), 2026-10-26d).

A pack that states its own cut as a concave cut shell (``airport/object_
floor``; a floor object's covers are its own tunnel, walls and roof as one,
and stay whole with it) may carry the airport's pavement across it on a HARD
DECK of the same frame (LGAV ``Trench_00``: two pieces 1.6 km apart over
the motorway shell, their zeros 3.1 m apart).  The cut is the floor's — its
footprint owns the ground under the deck (``planar/object_floor_cells``) —
and the deck is seated by its END LINES:

* THE WITNESS is the airport's pavement running ACROSS a deck piece of the
  frame (``airport/airside_deck_seat.facing_contacts``, read as
  ``planar/deck_bridge`` reads it) — never a name; each piece is its own
  deck with its own zero (:class:`airport.object_floor.FloorDeck`);
* THE STATIONS: each end line's stations seat on the map's nearest
  vertices off the cut (``constraints/deck_lines.floor_end_lines``);
* THE ROWS (``constraints/edge_deck``): every station flush with one zero
  of the piece, both end lines held to it by the deck-top difference, the
  pavement under the piece never through it — the taxiway flattens to the
  deck end, the deck never tilts;
* THE SEAT: the object stage seats each piece flush with what it carries
  at its end lines (``airport/cut_deck_seat``, the floor's footprint ring
  its cut).

Nothing here names a pack, a resource or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

import shapely
import shapely.affinity
from shapely.ops import unary_union

from ..airport.object_floor import SHELL, FloorDeck, ObjectFloor, has_footprint
from ..geom.parts import polygon_parts_with_area
from ..model.planar import ROAD_ROLES

__all__ = ["floor_decks"]


def floor_decks(floors: _t.Sequence[ObjectFloor], objects, cache, classification, airport,
                law) -> tuple[list[ObjectFloor], list[str]]:
    """``(floors, notes)``: each shell stating a cut (hidden or not) with the hard-deck
    pieces of its frame the pavement drives across (``ObjectFloor.decks``),
    those placements out of its whole-row seats (they are seated by their
    end lines, module doc)."""
    if not floors or classification is None or not classification.cells:
        return list(floors), []
    import types

    from ..airport.airside_deck_seat import facing_contacts
    from .deck_bridge import CellRoles, _end_pair, _plate, _routes_across, _top_at
    step = float(law.tables.structures.bridge.abutment_sample_step_m)
    on = float(law.tables.structures.deck.on_fraction)
    roles = CellRoles(classification, airport)
    surface = types.SimpleNamespace(roles=roles)
    to_xy, to_ll = airport.frame.transformers()
    by_id = {str(o.id): o for o in objects or ()}
    floor_ids = {f.object_id for f in floors}
    out: list[ObjectFloor] = []
    notes: list[str] = []
    for f in floors:
        if f.kind != SHELL or not has_footprint(f):
            # a floor OBJECT's covers are its tunnel (walls and roof as one,
            # EGLL ``2.obj``): written whole with it at its zero
            out.append(f)
            continue
        got: list[FloorDeck] = []
        for pid, _res, zero in f.seats:
            d = by_id.get(pid)
            if (d is None or pid in floor_ids
                    or str(getattr(d, "deck_kind", "") or "") not in ("flag", "signature")
                    or getattr(d, "hard_deck", None) is None or d.hard_deck.is_empty):
                continue
            plate, deck = _plate(cache, [d]), d.hard_deck
            over = [(k, p) for k, p in enumerate(_pieces(deck))
                    if p.intersection(f.footprint).area >= on * p.area]
            if not over or not all(_spans(f, p, plate, zero, law) for _k, p in over):
                # a frame object that also lays the cut's own surfaces
                # (LGAV ``Trench_07`` / ``Trench_08``: the carriageways in the
                # trench and the bridges over them, one file) stays whole at
                # the frame's zero, as its author placed it (B1)
                continue
            for k, piece in over:
                ring_ll = [to_ll(x, y) for x, y in piece.exterior.coords[:-1]]
                # the airport's pavement across it, else a road (the deck
                # carries what drives onto it: ``cut_deck_seat.end_ground``)
                pairs = (facing_contacts(ring_ll, surface, step, every=True)
                         or facing_contacts(ring_ll, surface, step, every=True,
                                            carried=lambda r: r in ROAD_ROLES))
                pair = _end_pair(pairs, None, to_xy,
                                 _routes_across(airport, piece) if pairs and len(pairs) > 1
                                 else ())
                if pair is None:
                    continue
                sa, sb = (tuple(to_xy(lo, la) for la, lo in e) for e in pair)
                reach, top = max(2.0 * step, 3.0), _top(plate, piece)
                got.append(FloorDeck(f"{pid}#{k}", pid, d.path,
                                     tuple(piece.exterior.coords[:-1]), sa, sb,
                                     _top_at(plate, sa, reach, top),
                                     _top_at(plate, sb, reach, top)))
                notes.append(f"{f.id}: deck piece {pid}#{k} {d.path.rsplit('/', 1)[-1]} "
                             f"{piece.area:.0f} m2 over its cut, the pavement across it: seated "
                             f"by its end lines (#1883 r3 B2)")
        if got:
            decked = {g.object_id for g in got}
            riders = _deck_riders(f, got, decked | _stating_cut(floors), by_id, cache,
                                  airport, on)
            notes.extend(f"{f.id}: {pid} stands on a deck piece of its frame: it rides "
                         f"that piece (#1883)" for pid in riders)
            f = _dc.replace(f, decks=tuple(got), riders=riders,
                            seats=tuple(s for s in f.seats if s[0] not in decked))
        out.append(f)
    return out, notes


def _stating_cut(floors: _t.Sequence[ObjectFloor]) -> set[str]:
    """The floors that state a cut -- a footprint, or hidden -- and so never
    ride a deck piece.  A frame shell stating none (A4's shallower shell:
    LGAV ``Trench_01``'s bridges under the deck pieces) rides like any part
    of the frame: its parts on a piece take the piece's zero (#2127)."""
    return {f.object_id for f in floors if f.hidden or has_footprint(f)}


#: how near a deck piece's plan a rider's part stands (m): a rail on its edge
RIDER_REACH_M = 1.0


def _deck_riders(f: ObjectFloor, decks, skip, by_id, cache, airport, on: float
                 ) -> tuple[str, ...]:
    """#1883: the placements of ``f``'s frame (``f.seats``, never a deck or a
    floor stating a cut) with a solid part STANDING ON one of its deck pieces -- at least
    ``on`` of the part's vertices within :data:`RIDER_REACH_M` of the
    piece's plan and its top reaching the piece's deck top (a rail on the
    deck, the bridge's walls under its edge; a carriageway on the trench
    floor 12 m down is no rider).  The object stage seats those parts on
    the piece's own zero (``cut_deck_seat.seat_under``) -- a frame object
    written whole at the frame's zero stood 2.5-9 m off the deck it rides."""
    from ..airport.obj8 import _to_frame, solid_components
    pieces = [(shapely.Polygon(d.ring).buffer(RIDER_REACH_M), min(d.top_a, d.top_b))
              for d in decks]
    out = []
    for pid, _res, _z in f.seats:
        d = by_id.get(pid)
        g = cache.geometry(d.resolved) if d is not None and d.resolved else None
        if pid in skip or g is None:
            continue
        for comp in solid_components(g):
            vs = g.vertices[sorted({int(i) for t in comp.tris for i in t})]
            pts = [_to_frame(d.xy, d.heading_deg, float(v[0]), float(v[2])) for v in vs]
            top = float(vs[:, 1].max())
            if any(top >= t - 0.5 and sum(1 for q in pts if poly.contains(shapely.Point(q)))
                   >= on * len(pts) for poly, t in pieces):
                out.append(pid)
                break
    return tuple(out)


def _spans(f: ObjectFloor, piece, plate, zero: float, law) -> bool:
    """Is the deck piece a flat plate (its vertices within ``shell_flat_m``)
    SPANNING the cut — its plate (the median of its
    vertices) ``shell_floor_min_m`` or more over the floor under its plan
    (the median over the piece's plan)?  A hard surface lying ON the floor
    (the carriageways in the trench, LGAV ``Trench_07`` / ``Trench_08``) is
    the floor's."""
    import numpy as np

    from ..geom.lowest_face import floor_z_at
    near = piece.buffer(0.5)
    tops = [t for x, y, t in plate if near.contains(shapely.Point(x, y))]
    q = piece.intersection(f.footprint)
    flat = float(law.tables.structures.tunnel.object.shell_flat_m)
    if not tops or q.is_empty or max(tops) - min(tops) >= flat:
        # a DECK is a flat plate (``geom/shape_class.FLAT``); a trough or a
        # ramp of the frame is its furniture
        return False
    x0, y0, x1, y1 = q.bounds
    step = max(1.0, ((x1 - x0) * (y1 - y0) / 400.0) ** 0.5)
    xs, ys = np.meshgrid(np.arange(x0, x1, step), np.arange(y0, y1, step))
    xs, ys = xs.ravel(), ys.ravel()
    inside = shapely.contains_xy(q, xs, ys)
    if not inside.any():
        return False
    z = floor_z_at(f.faces, xs[inside], ys[inside], edge_m=0.5)
    span = float(law.tables.structures.tunnel.object.shell_floor_min_m)
    return bool(np.isfinite(z).any()) and \
        zero + float(np.median(tops)) - float(np.nanmedian(z)) >= span


def _top(plate, piece) -> float:
    """The highest plate vertex of the deck within half a metre of ``piece``."""
    near = piece.buffer(0.5)
    return max((t for x, y, t in plate if near.contains(shapely.Point(x, y))), default=0.0)


def _pieces(deck) -> list:
    """The deck's pieces, those touching within half a metre ONE piece (B2:
    LGAV ``Trench_00``'s ramp plate beside its road deck rides that deck)."""
    grown = unary_union([p.buffer(0.5, join_style="mitre")
                         for p in polygon_parts_with_area(deck, 1.0)])
    return [q for g in polygon_parts_with_area(grown, 1.0)
            for q in polygon_parts_with_area(g.buffer(-0.5, join_style="mitre"), 1.0)]
