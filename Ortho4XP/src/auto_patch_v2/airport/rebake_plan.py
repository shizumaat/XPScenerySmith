"""THE RE-SEAT PLAN (RULINGS 2026-09-04i 04f-1; 06g): the anchor families,
their members' welded PARTS and the pack-wide ε-CONTACT GRAPH
(``airport/contact.py``), from the loader's AUTHORED reading of the
objects (``airport/pack.py`` restore-before-read).  It is OBJECT-STAGE work
(owner RULINGS 2026-10-04x (1), issue #362): the patch build writes only
the SCREEN SIDECAR (``airport/rebake_screen.py``) and the tile build's
object step calls :func:`plan` from the cached partition and that
sidecar, writing ``o4_v2_rebake_<ICAO>.json`` beside the patch.  A patch
build that kept no partition cache still plans inline.  Law:
``structures.toml [rebake]``.  No environment is read here.

**THE READING MOVED OUT** (owner RULINGS 2026-09-11j; spec §11a (3)).
Objects to members, parts, feet, contacts, abutments and the deck /
skirt / line verdicts are ``airport/pack_partition.partition_pack`` and
run ONCE at LOAD, because the pad law needs the pack's bodies before
``classify``.  What is left here is the SCREEN — the planar and solved
facts about which members and components leave the seat — and the
attachment of the deck ring, the deck datum and the plate stations.
``plan()`` therefore FILTERS a partition; passing none re-reads the pack
in the OLD order (filter, then partition), which is the control arm of
the round's order twin and nothing the shipped pipeline uses.
"""
from __future__ import annotations


import dataclasses as _dc
import math as _math
import typing as _t

from ..law import Law
from ..model.airport import Airport
from ..model.frame import XY
from ..model.rebake import FlatDatum, Member, RebakePlan, Unit
from . import deck_signature as _deck
from . import obj8 as _obj8
from .pack_partition import (PackPartition, Screen, extend_partition,
                             partition_pack)
from ..model.frame import m_per_deg_exact

__all__ = ["plan", "screen_of", "DeckDatum", "ring_ends", "end_line_stations",
           "with_free",
           "datum_rings"]

#: ``deck_datum(ring_xy) -> z | None``: the SOLVED surface's value at a
#: deck ring (``emit.rebake.deck_datum_from_surface`` bound to the emitted
#: surface by the pipeline); ``None`` = read the mesh at the ring instead.
DeckDatum = _t.Callable[[_t.Sequence[XY]], "float | None"]


# ── §16e (2): THE DECK'S END LINES (owner RULINGS 2026-09-13k) ───────────

def ring_ends(ring: _t.Sequence[tuple[float, float]], *, cross: bool = False
              ) -> "tuple[tuple[tuple[float, float], tuple[float, float]], tuple[tuple[float, float], tuple[float, float]]] | None":
    """A deck ring's two END LINES — ``((a, b), (c, d))`` in ``(lat, lon)``,
    the shape ``Member.deck_ends`` already carries for a SIGNATURE deck.

    R12 read the deck top at the abutments and a SIGNATURE deck's plate
    hands its ends over (``deck_plate.ends``).  A FLAG deck — an
    ``ATTR_hard_deck`` ring, which is every bridge OTHH's pack authors —
    has no plate and stamped ``deck_ends = None``, so §16e (2)'s datum
    had nothing to read: the ends are derived HERE, from the ring.

    The ring's PRINCIPAL AXIS is the span (a bridge is long); the ends
    are its two extreme cross-sections.  Every point within a BAND of
    each extreme (5 % of the span, at least a metre — an end is a
    chamfered edge, not one vertex) is taken, and the end line joins the
    two of them furthest apart ACROSS the axis: the deck's own width
    there.  Plan geometry only — no surface is read, and "on land" is
    the DATUM's reading, not this one (:func:`anchor_rule._datum_anchor`
    discards a station on water).

    ``cross`` (#1214 round 3, R3): the ends across the OTHER axis — an
    airside hard deck wider than its span (a taxiway carried over a road)
    has its principal axis along the road, and its end lines across the
    taxiway are the cross ones (``airside_deck_seat`` reads both).

    ``None`` for a ring of fewer than three points or one with no
    extent."""
    if len(ring) < 3:
        return None
    lat0 = sum(p[0] for p in ring) / len(ring)
    lon0 = sum(p[1] for p in ring) / len(ring)
    m_lat, m_lon = _mpd(lat0)
    pts = [((p[0] - lat0) * m_lat, (p[1] - lon0) * m_lon) for p in ring]
    n = float(len(pts))
    mx = sum(q[0] for q in pts) / n
    my = sum(q[1] for q in pts) / n
    a = sum((q[0] - mx) ** 2 for q in pts) / n
    b = sum((q[0] - mx) * (q[1] - my) for q in pts) / n
    c = sum((q[1] - my) ** 2 for q in pts) / n
    th = 0.5 * _math.atan2(2.0 * b, a - c) + (0.5 * _math.pi if cross else 0.0)
    ux, uy = _math.cos(th), _math.sin(th)
    proj = [((q[0] - mx) * ux + (q[1] - my) * uy,
             -(q[0] - mx) * uy + (q[1] - my) * ux) for q in pts]
    lo_s = min(q[0] for q in proj)
    hi_s = max(q[0] for q in proj)
    span = hi_s - lo_s
    if span <= 0.0:
        return None
    band = max(1.0, 0.05 * span)
    out = []
    for keep in (lambda s: s <= lo_s + band, lambda s: s >= hi_s - band):
        ix = [i for i, q in enumerate(proj) if keep(q[0])]
        i1 = min(ix, key=lambda i: (proj[i][1], i))
        i2 = max(ix, key=lambda i: (proj[i][1], -i))
        out.append((tuple(ring[i1]), tuple(ring[i2])))
    return (out[0], out[1])


def end_line_stations(ends, step_m: float) -> tuple[tuple[float, float], ...]:
    """Both end lines sampled every ``step_m`` (``[bridge]
    abutment_sample_step_m``, the step R12's own abutment reading used),
    endpoints included — the STATIONS §16e (2)'s datum reads the ground
    at."""
    out: list[tuple[float, float]] = []
    for a, b in (ends or ()):
        m_lat, m_lon = _mpd(0.5 * (a[0] + b[0]))
        length = _math.hypot((b[0] - a[0]) * m_lat, (b[1] - a[1]) * m_lon)
        k = max(2, int(_math.ceil(length / step_m))) if step_m > 0.0 else 2
        out.extend((a[0] + (b[0] - a[0]) * i / k,
                    a[1] + (b[1] - a[1]) * i / k) for i in range(k + 1))
    return tuple(out)


#: ``(metres per degree of latitude, of longitude)`` at a latitude — the
#: un-memoised reading, ONE implementation (``model/frame``).
_mpd = m_per_deg_exact


def _promoted(objects: _t.Sequence[_obj8.PlacedObject],
              below_grade: _t.Sequence[tuple[object, _t.Collection[str]]]
              ) -> tuple[list, set[str]]:
    """``(objects, basin member ids)`` with the below-grade deck PROMOTION
    applied (04k): a candidate plate of a FOREIGN family over an emitted
    below-grade region is a deck; the regions' own members are named."""
    basin_members: set[str] = set()
    objs = list(objects)
    if below_grade:
        owners = {oid for _r, ids in below_grade for oid in ids}
        basin_members = {o.id for o in objs if o.id in owners or o.path in owners}
        foreign = [o for o in objs if o.id not in owners and o.path not in owners]
        keep = {o.id for o in foreign}
        promoted, _n = _deck.promote(foreign, [r for r, _ids in below_grade])
        by_id = {o.id: o for o in promoted}
        objs = [by_id.get(o.id, o) if o.id in keep else o for o in objs]
    return objs, basin_members


def _deck_ring_xy(o: _obj8.PlacedObject) -> list[XY]:
    """A hard deck's ring in the frame — its largest polygon's exterior."""
    poly = o.hard_deck
    if poly.geom_type != "Polygon":
        poly = max(poly.geoms, key=lambda g: g.area)
    return [(float(x), float(y)) for x, y in poly.exterior.coords[:-1]]


def _deck_rings(o: _obj8.PlacedObject, pieces: _t.Sequence[tuple], to_ll) -> tuple:
    """EVERY hard-deck piece of ``o`` (walled-multibridge spec W9,
    ``model/deck_piece``): each published piece ``(ring, tag, stations,
    tops, span_cut)`` (frame xy, ``pipeline/rebake_inputs``) as a span,
    then each polygon of ``o``'s deck that no published piece covers by
    half its area as a RIDER."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    from ..model.deck_piece import DeckPiece
    out = []
    for ring, tag, pts, tops, cut in pieces:
        out.append(DeckPiece(tuple(to_ll(x, y) for x, y in ring), str(tag),
                             tuple(to_ll(x, y) for x, y in pts), tuple(tops),
                             (to_ll(*cut[0]), to_ll(*cut[1]), tuple(tuple(q) for q in cut[2]),
                              *cut[3:4]) if cut else ()))
    spans = unary_union([Polygon(r).buffer(0) for r, *_q in pieces]) if pieces else None
    polys = getattr(o.hard_deck, "geoms", [o.hard_deck])
    for g in sorted(polys, key=lambda q: -q.area):
        if g.geom_type != "Polygon" or g.is_empty:
            continue
        if spans is not None and g.intersection(spans).area >= 0.5 * g.area:
            continue
        out.append(DeckPiece(tuple(to_ll(float(x), float(y))
                                   for x, y in g.exterior.coords[:-1])))
    return tuple(out)


def _reads_datum(o: _obj8.PlacedObject) -> bool:
    """Does :func:`_with_deck` ask ``deck_datum`` about ``o``?  A hard deck
    that is not a SIGNATURE deck with its plate (R12 reads that one at its
    abutments, after the mesh)."""
    return (o.hard_deck is not None and o.deck_top_z is not None
            and not (o.deck_kind == "signature" and o.deck_plate is not None))


def _datum_ring_xy(o: _obj8.PlacedObject, cache: _obj8.ResourceCache | None,
                   law: Law | None) -> list[XY]:
    """The ring a hard deck's datum is read over: its DECK PLANE when the
    deck is two-level (``deck_plane_ring``, RULINGS 2026-11-18f: never the
    median over a ring that holds its own floor), else its whole ring."""
    from .deck_plane_ring import deck_plane_ring
    return deck_plane_ring(o, cache, law) or _deck_ring_xy(o)


def datum_rings(objects: _t.Sequence[_obj8.PlacedObject],
                below_grade: _t.Sequence[tuple[object, _t.Collection[str]]] = (),
                cache: _obj8.ResourceCache | None = None, law: Law | None = None
                ) -> list[list[XY]]:
    """EVERY ring :func:`plan` can ask its ``deck_datum`` about, for these
    objects and below-grade regions — the rings of every placement, seated
    or screened out, so a caller that must answer LATER (the screen sidecar,
    ``rebake_screen``: the solved surface is gone by the object step) reads
    them all while the surface is in hand.  In object order."""
    objs, _basin = _promoted(objects, below_grade)
    out = []
    for o in (o for o in objs if _reads_datum(o)):
        whole, plane = _deck_ring_xy(o), _datum_ring_xy(o, cache, law)
        out += [whole] if plane == whole else [plane, whole]
    return out


def screen_of(objects: _t.Sequence[_obj8.PlacedObject], cache: _obj8.ResourceCache,
              law: Law, exclude: _t.Collection[str] = (),
              below_grade: _t.Sequence[tuple[object, _t.Collection[str]]] = (),
              plates: _t.Mapping[str, object] | None = None) -> tuple[Screen, list]:
    """The PLANAR half of the old ``plan()``: which members and which
    components leave the seat.  Returns ``(screen, objects)`` — the
    objects with the below-grade deck PROMOTION applied (04k), which is
    a planar fact and so belongs here and not at load."""
    rb = law.tables.structures.rebake
    plate_ids = frozenset(plates or ())
    # the basin records name their members by resource PATH
    # (``planar.basins``); the ids here match either spelling
    ex = set(exclude)
    excluded = {o.id for o in objects if o.id in ex or o.path in ex}
    objs, basin_members = _promoted(objects, below_grade)
    fam_of = {o.id: _deck.family_key(o) for o in objs if o.resolved is not None}
    deck_keys = {fam_of[o.id] for o in objs
                 if o.resolved is not None and o.deck_kind in ("flag", "signature")}
    deck_family = {o.id for o in objs if fam_of.get(o.id) in deck_keys}
    #: RULINGS 2026-09-09w (1): THE BELOW-GRADE TEST IS PER COMPONENT.
    #: 10ax (2): a basin facility is never demoted by it — the pit IS its
    #: members' below-grade geometry.
    below_comps: dict[str, frozenset[int]] = {}
    facility: set[str] = set()
    for o in objs:
        if o.resolved is None or o.id in excluded:
            continue
        # 27u (#1201): a walled plate's wall stands below the ground by design
        exempt = ((o.id in deck_family and rb.deck_family_seats_rigid)
                  or o.id in plate_ids or o.id in basin_members
                  or getattr(o, "walled_plate", None) is not None)
        deep = frozenset() if exempt else frozenset(o.below_grade_comps)
        if not deep:
            continue
        below_comps[o.id] = deep
        genuine_ix = [i for i, c in enumerate(cache.components(o.resolved))
                      if c.max_y - c.min_y >= cache.thickness_m]
        if genuine_ix and deep.issuperset(genuine_ix):
            facility.add(o.id)
    #: 14.1 rule 4: a member whose elevation a STRUCTURE seat governs is
    #: never a line object (10bb rule 2)
    #: #1969: a deck family is a ROW; only the members standing on a
    #: deck of it are governed by it (``deck_family_contact``)
    from .deck_family_contact import ungoverned_members
    from .line_object import line_law
    free = (ungoverned_members(objs, fam_of, deck_family, cache,
                               law.tables.structures.placement.footprint_touch_m,
                               law.tables.structures.deck.on_fraction,
                               line_law(law))
            if deck_family else frozenset())
    structure_seated = {o.id for o in objs
                        if (o.id in deck_family and o.id not in free)
                        or o.id in plate_ids
                        or o.id in basin_members or o.hard_deck is not None
                        or getattr(o, "walled_plate", None) is not None}
    plate_paths = plate_ids | {o.path for o in objs if o.id in plate_ids}
    return Screen(frozenset(excluded), frozenset(basin_members), frozenset(plate_paths),
                  frozenset(deck_family), below_comps, frozenset(facility),
                  frozenset(structure_seated)), objs


def plan(airport: Airport, objects: _t.Sequence[_obj8.PlacedObject],
         cache: _obj8.ResourceCache, law: Law, deck_datum: DeckDatum | None = None,
         exclude: _t.Collection[str] = (),
         below_grade: _t.Sequence[tuple[object, _t.Collection[str]]] = (),
         tunnel_objects: _t.Mapping[str, tuple] | None = None,
         partition: PackPartition | None = None,
         keep_extension: bool = False,
         authored_seats: _t.Sequence[_t.Mapping[str, _t.Any]] = (),
         free_decks: _t.Mapping[str, _t.Mapping[str, _t.Any]] | None = None,
         perimeters: _t.Sequence[_t.Mapping[str, _t.Any]] = (),
         group_seats: _t.Sequence[_t.Mapping[str, _t.Any]] = ()) -> RebakePlan:
    """The units and witnesses for ``airport``'s pack (see module doc).

    ``objects`` are the planar pass's placed objects (read from the
    AUTHORED files, the deck signature applied); ``deck_datum`` the
    solved surface's reading at a flagged deck ring; ``exclude`` the
    placement ids the TERRAIN adapted to (the basin facilities, RULINGS
    2026-08-26 / v1 ruling R4) — THAT MEMBER only is never re-seated
    (RULINGS 2026-09-09q (1): the anchor-family expansion is deleted —
    Aerosoft anchors LEMD's whole terminal pack at two points, so one
    wall-corridor member excluded 300 placements over 32 m of relief);
    every other member of the family seats per body (09d);
    ``below_grade`` the emitted below-grade regions ``(frame polygon,
    owner ids)`` — a CANDIDATE plate of a foreign family over one is a
    deck (``deck_signature.promote``).  THE BELOW-GRADE SKIP IS PER
    COMPONENT (RULINGS 2026-09-09w (1)).  ``tunnel_objects`` the tunnel
    wall objects by placement id → ``(plate height, wall-band stations
    in frame xy, the plate's clearance above the ground they read — 0 for a
    tunnel wall, ``[basin] floor_clearance_m`` for a basin, 11t §24 (2))``: RE-SEATED so the plate sits on the ground at the
    band (RULINGS 2026-09-05n-4, ``tunnel.object.reseat``) — THAT OBJECT
    only (RULINGS 2026-09-09s (1)).  ``authored_seats`` the seat records
    of object-placement spec §18 (``pipeline/authored_seats``): PUBLISHED
    on the plan as they are — the decision is already in ``tunnel_objects``
    (a kept member has no entry) and ``exclude`` (it is never re-seated).
    ``free_decks`` each free bridge deck's published route ends
    (``planar/free_bridge.published``; #2065 S2, :func:`_free_fields`).

    ``partition`` is the LOAD-time reading of the pack
    (``pack_partition.partition_pack``, spec §11a (3)); when it is given
    this call FILTERS it.  ``None`` re-reads the pack in the OLD order —
    the twin's control arm.

    ``keep_extension`` (issue #362): may this call WRITE the extension it
    computed beside the partition cache (``extension_cache``)?  OFF by
    default — a replay, a tool or a twin revives a kept one and writes
    nothing; the OBJECT STEP, whose work the plan is (owner RULINGS
    2026-10-04x (1)), passes ``True`` through ``rebake_screen.build_plan``.

    WITH ``partition`` GIVEN, ``airport`` is read for ``icao``, ``frame``,
    ``pack.name`` and ``flat_site`` and nothing else — which is what lets
    the object step call this with ``rebake_screen``'s stand-in, long after
    the loaded ``Airport`` is gone.
    """
    # TUNNEL WALL OBJECTS (RULINGS 2026-09-05n-4): plate-seated, by id
    plates: dict[str, tuple] = dict(tunnel_objects or {})
    if not law.tables.structures.tunnel.object.reseat:
        plates = {}
    screen, objs = screen_of(objects, cache, law, exclude, below_grade, plates)
    if partition is None:
        part = partition_pack(airport, objs, cache, law, screen)
    else:
        # THE SECOND PHASE (owner RULINGS 2026-09-11l (1)): the load
        # partition ran on the SCREENED set, so the PLATE-exempt
        # multi-anchor placements — a planar fact — are partitioned back
        # in INCREMENTALLY here, against the existing part set only.
        part = extend_partition(partition, airport, cache, law,
                                screen.plate_paths, keep=keep_extension
                                ).filtered(screen, law)
    _to_xy, to_ll = airport.frame.transformers()
    witness = _witness(part.pack_root, airport)
    by_id = {o.id: o for o in objs}
    counts = dict(part.counts)
    counts["plate_objects"] = len(plates)
    counts["plate_members"] = 0
    counts["deck_members"] = 0
    units: list[Unit] = []
    for ui, u in enumerate(part.units):
        members: list[Member] = []
        for mi, m in enumerate(u.members):
            oid, _opath = part.member_object.get((ui, mi), (m.id, m.resource))
            o = by_id.get(oid)
            members.append(m if o is None
                           else _with_deck(m, o, to_ll, deck_datum, plates, counts,
                                           law, free_decks, cache, witness))
        units.append(_dc.replace(u, id=f"unit:{ui}", members=tuple(members)))
    flat = _flat_datum(airport, to_ll)
    if flat is not None:
        counts["flat_site"] = int(flat.substitutes)
    # RULINGS 2026-12-02a stage 1: the load's footprint groups, carried for
    # the object stage (read by nothing yet)
    fv = getattr(part, "footprint", None)
    groups = () if fv is None else tuple(sorted(fv.group_of(
        {p.pid for u in units for m in u.members for p in m.parts}).items()))
    return RebakePlan(airport.icao, airport.pack.name, part.pack_root, tuple(units),
                      part.skipped, counts, part.contacts, flat, part.abutments,
                      authored_seats=tuple(dict(r) for r in authored_seats),
                      connectors=(None if getattr(part, "connectors", None) is None
                                  else tuple(v.to_dict() for v in part.connectors)),
                      adapted_frame_pids=tuple(sorted(
                          getattr(part, "adapted_frame_pids", ()) or ())),
                      origin_tile=_origin_tile(airport),
                      perimeters=tuple(dict(r) for r in perimeters),
                      footprint_groups=groups,
                      group_seats=tuple(dict(r) for r in group_seats))


def _witness(pack_root: "str | None", airport) -> _t.Callable[..., "str | None"]:
    """The pack-patch witness line of a two-level deck (RULINGS
    2026-11-18f (1), ``pack_patch_witness.deck_note``), its pads read on
    first use; ``None`` for a pack that ships no patch for the tile."""
    from . import pack_patch_witness as _ppw
    tile = _origin_tile(airport)
    memo: list = []

    def note(plane, ring) -> "str | None":
        if not memo:
            memo.append(_ppw.pack_pads(pack_root, *tile) if tile else [])
        return _ppw.deck_note(memo[0], plane, ring)
    return note


def _z(z: "float | None") -> str:
    return "none" if z is None else f"{float(z):.2f}"


def _origin_tile(airport) -> tuple[int, int] | None:
    """The tile of the airport's reference point (#1645, ``RebakePlan.
    origin_tile``); ``None`` for a site with no frame."""
    o = getattr(getattr(airport, "frame", None), "origin", None)
    if o is None:
        return None
    import math
    return (int(math.floor(o[0])), int(math.floor(o[1])))


def _with_deck(m: Member, o: _obj8.PlacedObject, to_ll, deck_datum, plates,
               counts: dict[str, int], law: Law | None = None,
               free_decks: _t.Mapping[str, _t.Mapping[str, _t.Any]] | None = None,
               cache: _obj8.ResourceCache | None = None,
               witness: _t.Callable[..., "str | None"] | None = None) -> Member:
    """``m`` with the PLANAR and SOLVED fields attached: the hard-deck
    ring and its datum (or the signature plate's ends / profile /
    stations) and the tunnel-wall plate's height and band stations.
    These are the only member fields the load-time partition cannot
    carry — every one of them reads a planar product or the solve."""
    deck_ring = deck_top_y = deck_datum_z = deck_ends = None
    plane_note: tuple[str, ...] = ()
    deck_end_stations: tuple[tuple[float, float], ...] = ()
    deck_profile: tuple[tuple[float, float], ...] = ()
    deck_stations: tuple[tuple[float, float, float], ...] = ()
    if o.hard_deck is not None and o.deck_top_z is not None:
        ring_xy = _deck_ring_xy(o)
        deck_ring = tuple(to_ll(x, y) for x, y in ring_xy)
        deck_top_y = float(o.deck_top_z - o.anchor_z - o.agl_m)
        if not _reads_datum(o):
            # THE ABUTMENTS (R12): the deck top lands at the ground at the
            # deck's END LINES, on land — read after the mesh by
            # ``emit/rebake.py``; the solved surface is not consulted (a
            # bridge over a canal stands outside every graded face)
            pl = o.deck_plate
            if pl.ends is not None:
                deck_ends = tuple(tuple(to_ll(x, y) for x, y in e) for e in pl.ends)
            deck_profile = tuple(pl.profile)
            deck_stations = tuple((*to_ll(sx, sy), float(y)) for (sx, sy), y in pl.stations)
        else:
            datum_xy = _datum_ring_xy(o, cache, law)
            deck_datum_z = deck_datum(datum_xy) if deck_datum is not None else None
            if datum_xy != ring_xy:
                counts["deck_plane_datums"] = counts.get("deck_plane_datums", 0) + 1
                whole = deck_datum(ring_xy) if deck_datum is not None else None
                plane_note = ("two-level deck: the datum read over its deck plane "
                              f"{_z(deck_datum_z)}, the whole ring (its floor in it) "
                              f"{_z(whole)} (RULINGS 2026-11-18f)",)
                seen = witness([to_ll(x, y) for x, y in datum_xy], deck_ring) \
                    if witness is not None else None
                plane_note += (seen,) if seen else ()
            if deck_datum_z is None and law is not None:
                # §16e (2): A FLAG DECK OVER NO GRADED FACE GETS ITS END
                # LINES FROM ITS RING.  R12's abutment reading needs the
                # deck's ends and only a SIGNATURE deck's plate hands
                # them over; OTHH's bridges are all flag decks, and three
                # of them (Bridge_01/04/05) stand over the canal, where
                # the solved surface has no face at all and the datum the
                # seat era read is exactly this one.
                deck_ends = ring_ends(deck_ring)
                deck_end_stations = end_line_stations(
                    deck_ends,
                    law.tables.structures.bridge.abutment_sample_step_m)
                if deck_end_stations:
                    counts["deck_end_lines"] = counts.get("deck_end_lines", 0) + 1
        counts["deck_members"] += 1
    plate_y = None
    plate_clearance = 0.0
    plate_stations: tuple[tuple[float, float], ...] = ()
    if o.id in plates:
        # a 2-entry value is a pre-11t caller: clearance 0.0, the old law
        plate_y, st_xy, *rest = plates[o.id]
        plate_clearance = float(rest[0]) if rest else 0.0
        plate_stations = tuple(to_ll(x, y) for x, y in st_xy)
        counts["plate_members"] += 1
    # an EDGE BRIDGE's seat (``pipeline/rebake_inputs._edge_seat_plates``)
    plate_kind = str(rest[1]) if o.id in plates and len(rest) > 1 else ""
    # deck-end-anchors spec §3: the zero the deck's anchors state
    anchor_zero = float(rest[2]) if o.id in plates and len(rest) > 2 \
        and rest[2] is not None else None
    # owner RULINGS 2026-11-18i: a deck cut to its spans (``deck_span_cut``)
    cut = rest[3] if o.id in plates and len(rest) > 3 else ()
    deck_spans = (to_ll(*cut[0]), to_ll(*cut[1]), tuple(cut[2]), *cut[3:5]) if cut else ()
    deck_rings = _deck_rings(o, rest[4] if o.id in plates and len(rest) > 4 else (), to_ll) \
        if o.hard_deck is not None and o.deck_top_z is not None else ()
    wp = getattr(o, "walled_plate", None)
    if wp is not None:
        # owner RULINGS 2026-10-27u (#1201): A WALLED PLATE AT A RUNWAY END
        # SITS FLUSH WITH THE SAFETY AREA — its plate is the datum at the
        # stations inside its inner edge, every body of its origin set rides
        # it, and its feet go where that puts them (§16e's datum anchor)
        plate_kind = "walled"
        plate_y = float(wp.plate_y)
        plate_clearance = 0.0
        plate_stations = tuple(to_ll(x, y) for x, y in wp.stations)
        counts["walled_plate_members"] = counts.get("walled_plate_members", 0) + 1
    out = _dc.replace(m, deck_ring=deck_ring, deck_top_y=deck_top_y,
                       deck_datum_z=deck_datum_z, deck_kind=o.deck_kind,
                       deck_ends=deck_ends, deck_profile=deck_profile,
                       deck_evidence=(*o.deck_evidence, *plane_note),
                       deck_stations=deck_stations,
                       deck_end_stations=deck_end_stations, plate_y=plate_y,
                       plate_stations=plate_stations,
                       plate_clearance_m=plate_clearance, plate_kind=plate_kind,
                       anchor_zero=anchor_zero, deck_spans=deck_spans,
                       deck_rings=deck_rings)
    rec = (free_decks or {}).get(o.id)
    if rec is None or law is None:
        return out
    if rec.get("mode") == "kept":
        return with_kept(out, rec, counts, law.tables.structures.bridge.abutment_sample_step_m)
    return with_free(out, rec, law.tables.structures.bridge.abutment_sample_step_m, counts)


def with_kept(m: Member, rec: _t.Mapping[str, _t.Any], counts: dict[str, int],
              step_m: float = 0.0) -> Member:
    """``m`` published as a KEPT bridge's deck (#2065 A3 rule 9; #2090): a
    deck of an all-deck frame the positive witness holds
    (``airport/bridge_stack``).

    THE BRIDGE CLASS DECIDES ITS DATUM, here and nowhere else (RULINGS
    2026-08-30l, as :func:`with_free` does for a free deck): the pack stage
    PREDICTED its seat on its rectangle end lines (``bridge_stack._kept_one``
    reads it with no graded-face datum) and graded the terrain up to it, so
    a ``deck_datum_z`` — the median of the graded face under the ring, the
    road the bridge spans — is cleared, counted ``kept_deck_over_graded_face``
    and kept in ``deck_evidence``, and the deck gets the end lines the
    predicted seat read (:func:`ring_ends`, stations at ``step_m``).  KDEN
    1.0.528: the Mid bridges' graded-face datum sent them to their own
    ground, the road 8 m under their ends.

    Then per RECTANGLE end (``deck_ends``), whether the pack stage graded
    the terrain up to the route end nearest it (``rec["graded"]``: the
    graded route ends' midpoints, ``(lat, lon)``) and the predicted seat
    (``rec["zero"]`` -> ``anchor_zero``): the seat is today's reader with
    the graded ends left out (``bridge_approach.approach_seat(graded=)``),
    and the predicted seat itself where every end was graded.  #2090 B6: an
    end JOINED to an AGP follower's floor (``rec["joined"]``) is flagged as
    a graded one is — its level is the published zero, never 22p's road
    under the span."""
    if m.deck_ring is None:
        return m
    if m.deck_datum_z is not None and not m.plate_kind:
        ends = ring_ends(m.deck_ring)
        st = end_line_stations(ends, step_m) if step_m > 0.0 else ()
        counts["kept_deck_over_graded_face"] = counts.get("kept_deck_over_graded_face", 0) + 1
        m = _dc.replace(m, deck_datum_z=None, deck_ends=ends, deck_end_stations=tuple(st),
                        deck_evidence=(*m.deck_evidence,
                                       f"kept bridge deck over a graded face "
                                       f"{float(m.deck_datum_z):.2f} (datum cleared, #2090)"))
    ends = tuple(m.deck_ends or ())
    graded = [tuple(map(float, q)) for q in (*(rec.get("graded") or ()),
                                             *(rec.get("joined") or ()))]
    route = [tuple(map(float, q)) for q in rec.get("route_mids") or ()]
    if len(ends) < 2 or not graded or len(route) < 2:
        return m
    mids = [((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0) for a, b in ends[:2]]
    ml, mo = _mpd(mids[0][0])

    def d2(p, q) -> float:
        return ((p[0] - q[0]) * ml) ** 2 + ((p[1] - q[1]) * mo) ** 2
    near = [min(range(len(route)), key=lambda j, p=p: d2(p, route[j])) for p in mids]
    flags = tuple(any(d2(route[j], g) < 1e-6 for g in graded) for j in near)
    if any(flags):
        counts["kept_deck_graded_ends"] = counts.get("kept_deck_graded_ends", 0) + sum(flags)
    zero = rec.get("zero")
    return _dc.replace(m, deck_end_graded=flags,
                       anchor_zero=float(zero) if zero is not None else m.anchor_zero)


def with_free(m: Member, rec: _t.Mapping[str, _t.Any], step_m: float,
              counts: dict[str, int]) -> Member:
    """``m`` published as its FREE BRIDGE's deck (:func:`_free_fields`) — or
    unchanged, counted, when it carries an edge / walled / split-level plate
    (its plate reader's: A1 class order, ``plated_deck``).

    ``plate_kind == "free"`` IS the class decision (#2065 A2): a free deck
    is published whatever its datum, and THIS is the one site that clears
    its ``deck_datum_z`` (RULINGS 2026-08-30l) — a graded face's median
    under the ring is one approach-road vertex, not a free deck's seat.  A
    cleared value is counted ``free_deck_over_graded_face`` and kept in the
    member's ``deck_evidence``.  Its readers, ruled: ``anchor_rule.datum_of``
    reads None; ``airside_deck_seat`` takes no class-A frame and keeps the
    deck its own datum; ``placement_family.member_is_bridge_deck`` holds it
    out of the wall chain."""
    if m.deck_ring is None:
        return m
    if m.plate_kind:
        counts["free_deck_plated"] = counts.get("free_deck_plated", 0) + 1
        return m
    counts["free_deck_members"] = counts.get("free_deck_members", 0) + 1
    extra: dict[str, _t.Any] = {}
    if m.deck_datum_z is not None:
        counts["free_deck_over_graded_face"] = counts.get("free_deck_over_graded_face", 0) + 1
        extra = {"deck_datum_z": None,
                 "deck_evidence": (*m.deck_evidence,
                                   f"free deck over a graded face {float(m.deck_datum_z):.2f} "
                                   "(datum cleared, #2065 A2)")}
    return _dc.replace(m, **_free_fields(rec, step_m), **extra)


def _free_fields(rec: _t.Mapping[str, _t.Any], step_m: float) -> dict[str, _t.Any]:
    """The member fields of a FREE BRIDGE's deck (#2065 S2) from its
    published record (``planar/free_bridge.published``): ``plate_kind
    "free"``, its bridge, ``deck_ends`` = its two ROUTE end lines (never the
    rectangle's), their stations at ``step_m``, the top at each and whether
    each meets land.  The offline replay stamps an older plan through this
    too (``tools/v2_rebake_replay.py plan --bridge-witness``)."""
    from ..model.free_bridge import FREE_PLATE
    ends = tuple(tuple((float(q[0]), float(q[1])) for q in e) for e in rec["ends"])
    return {"plate_kind": FREE_PLATE, "free_bridge": str(rec["bridge"]),
            "deck_ends": ends, "deck_end_stations": end_line_stations(ends, float(step_m)),
            "deck_end_tops": tuple(float(t) for t in rec["tops"]),
            "deck_end_land": tuple(bool(x) for x in rec["land"])}


def _flat_datum(airport: Airport, to_ll) -> FlatDatum | None:
    """THE FLAT-SITE DATUM (RULINGS 2026-09-08d; spec
    othh-seat-artefacts-spec.md §2): the verdict, Z0 and the datum region
    in lat/lon travel with the plan — the post-mesh seat founds anchors
    and ground on Z0 inside it."""
    fv = airport.flat_site
    if fv is None:
        return None
    return FlatDatum(fv.verdict, fv.z0_m, fv.source,
                     tuple((tuple(to_ll(x, y) for x, y in outer),
                            tuple(tuple(to_ll(x, y) for x, y in h) for h in holes))
                           for outer, holes in fv.region))
