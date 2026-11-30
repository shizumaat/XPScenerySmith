"""SOURCE-POLYGON classes (owner 2026-09-04j): every pavement source —
an apt.dat 110 polygon or a draped DSF page — is read ONCE for what it
carries, and the answer names it a road STRIP, a parking LOT or OPEN
pavement.  Strips and lots are cut from their neighbours at their own
boundary (the road-to-lot mouth IS the lot's boundary where the road's
corridor crosses it; the apron never absorbs either); open pavement
keeps the slice model (taxi centrelines, free routes, the proximity
contour).

The verdict per source, with the numbers recorded (``SourceRecord``):

* ``strip`` — carries a road centreline (a 1206 route or an OSM road
  that is not a parking aisle) and touches NO taxi centreline, and
  either is at most ``lot.narrow_road_width_m`` wide (the pavement IS
  the road) or is at most ``service.free_max_width_m`` wide with at
  least ``lot.through_min_fraction`` of its half-perimeter covered by
  road running THROUGH it (each end on its boundary or at a junction
  inside) and at most ``lot.max_road_pieces_per_100m`` merged road
  pieces per 100 m of half-perimeter (one road, not an aisle grid —
  measured CYXY: strips 0.2-1.5, lots 2.9-4.6);
* ``lot`` — not a strip, touches no taxi centreline, holds no startup,
  is not an apron by name (apt.dat description) or by OSM
  ``aeroway=apron`` cover, and carries an OSM road or parking aisle,
  or is covered by OSM ``amenity=parking``, or is REACHED by a road —
  a 1206 route or an OSM road entering it or ending at its boundary
  (RULINGS 2026-09-04u: a route reaching a page is road evidence for
  it; CYXY dsf:pol17 read "road 0 m" while route 50 ended at its
  boundary — supersedes 04j's "a 1206 route alone never makes a lot");
* ``open`` — everything else, including a source whose description
  NAMES A TAXIWAY (RULINGS 2026-09-04z(1), ``evidence.taxi_name_match``):
  taxi evidence stands in for the centreline it lacks, so the page is
  never a strip or a lot (the scorer reads it taxi family).

#1548 THE RAIL RUNG: a page an AT-GRADE mapped railway runs ALONG — rail
centreline inside at least ``lot.through_min_fraction`` of its
half-perimeter, the wide-strip rung's own share — that touches no taxi
centreline, holds no startup and is no apron by name or mapped cover is a
``strip``: ground transport, never airside pavement.  Measured at LGAV
(Global Airports pack, ``dsf:pol171``, 15 m x 400 m, 975 m of four mapped
tracks): it read ``open``, the §110 default made it a road ribbon, and
§27 flipped it to ``apron`` on 16 m of end-on contact with a taxiway page.
A strip flips under §27 by SHARE of its perimeter, which a track bed
meeting a taxiway end-on never reaches.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import linemerge, unary_union
from shapely.strtree import STRtree

from ..airport.deck_signature import is_bridge_way
from ..model.airport import Airport
from ..model.helipad import helipad_rings, is_helipad_ref
from .evidence import Evidence, apron_named, is_library_path, polygon_parts, taxi_name_match
from .rules import Rules

__all__ = ["SourceRecord", "classify_sources", "apron_union", "network_ways",
           "object_body_cuts", "OBJECT_PAVEMENT_PREFIX", "ENCLOSED_MIN_FRAC"]

#: the source-id prefix ``airport/load.py`` gives a §42 object-pavement body
OBJECT_PAVEMENT_PREFIX = "dsf:objpav"

#: §41 (1) (owner RULINGS 2026-09-13co item 2): the fraction of its OWN
#: area a pavement region must have inside another's EXTERIOR RING to be
#: that one's rather than its own.  ONE definition, read by both halves of
#: the rule — ``planar/overlay.absorb_enclosed_pavement`` applies it to
#: FACES, ``object_body_cuts`` below to a §42 object body before the slice
#: (RULINGS 2026-09-13dc).  It lives at the earlier stage because ``planar``
#: may import ``classify`` and never the other way (the layering twin,
#: ``tests/auto_patch_v2/test_model.py::test_dependency_direction``).
ENCLOSED_MIN_FRAC = 0.95

_BOUNDARY_TOL_M = 0.5


@_dc.dataclass(frozen=True)
class SourceRecord:
    """One source pavement polygon and the evidence read off it."""

    id: str
    description: str
    area_m2: float
    width_m: float          # area / half-perimeter (robust to L-shapes)
    road_m: float           # 1206 + OSM road centreline length inside
    osm_road_m: float       # ...the OSM part of it
    through_m: float        # road length in pieces entering AND leaving
    dead_ends: int          # road ends inside, on no boundary and no junction
    road_pieces: int        # merged road pieces inside (an aisle grid has many)
    road_reach: int         # road centrelines REACHING it: entering, or an end within on_tol_m of the boundary (04u)
    aisle_m: float          # OSM service=parking_aisle length inside
    taxi_m: float           # taxi centreline length on/inside it
    startups: int           # 1300 startups inside, plus row-102 helipads on or touching it (#2324)
    parking_cover: float    # fraction under OSM amenity=parking
    apron_cover: float      # fraction under OSM aeroway=apron
    cls: str                # strip | lot | open
    reason: str
    taxi_name: str = ""     # the description's taxiway token (04z-1), "" when it names none
    taxi_designator: str = ""  # ...and the designator after it ("Taxiway B" -> "B")
    network_through_m: float = 0.0  # NETWORK road running through it (R1 evidence, every page)
    network_strip: bool = False     # ...re-kinded a road strip by it: touches a pad (R1, §3)
    rail_m: float = 0.0     # #1548: at-grade mapped railway length inside
    path_taxi_name: str = ""  # #2134 Q5: a library PATH's taxiway word (the lowest rung)
    #: a LOT witness on the page (``classify/lot_evidence``: E1 OSM car park,
    #: E2 OSM parking aisle), ``""`` when none -- a ``lot`` page without one
    #: is the DEFAULT ROAD (owner 2026-11-26T23:48Z)
    lot_evidence: str = ""
    #: #2324: row-102 helipads on or touching it — a HELICOPTER APRON
    helipads: int = 0

    def as_evidence(self) -> dict[str, float | str]:
        out: dict[str, float | str] = {
            "source": self.id, "source_class": self.cls,
            "source_reason": self.reason, "source_width_m": self.width_m,
            "source_road_m": self.road_m, "source_taxi_m": self.taxi_m,
            "source_road_reach": float(self.road_reach),
            # RULINGS 2026-11-13s (1): §27 reads a mapped car park by it
            "source_parking_cover": float(self.parking_cover)}
        if self.taxi_name:
            out["source_taxi_name"] = self.taxi_name
        if self.path_taxi_name:
            out["source_path_taxi_name"] = self.path_taxi_name
        if self.lot_evidence:
            out["source_lot_evidence"] = self.lot_evidence
        return out


def apron_union(airport: Airport):
    """The OSM ``aeroway=apron`` polygons of the airport, as one geometry.

    THE ONE READING of mapped apron (RULINGS 2026-09-04u / 09-11ac item 6,
    §40 (2)): the LOT rung reads its cover over a SOURCE POLYGON, §40 (2)
    over a CELL, and both must mean the same thing by "apron is drawn
    here" — a second spelling of the selection is a second answer.
    Unclosed ways are not areas and never count."""
    aprons = [_polygon(w.points) for w in airport.osm_ways
              if w.closed and w.tags.get("aeroway") == "apron"]
    aprons = [a for a in aprons if a is not None]
    return unary_union(aprons) if aprons else Polygon()


def classify_sources(airport: Airport, ev: Evidence, rules: Rules, law=None
                     ) -> tuple[list[SourceRecord], dict[str, Polygon]]:
    """Every source polygon's record, and the polygons of the strips and
    lots (the ones whose boundary cuts).  ``law`` reads R1's pad witness
    (:func:`_network_strips`); without it no page is re-kinded by it."""
    roads = [c.line for c in ev.truck_chains] + \
        [c.line for c in ev.road_chains if not c.aisle]
    osm_roads = [c.line for c in ev.road_chains if not c.aisle]
    aisles = [c.line for c in ev.road_chains if c.aisle]
    taxis = [c.line for c in ev.taxi_chains]
    road_tree = STRtree(roads) if roads else None
    osm_tree = STRtree(osm_roads) if osm_roads else None
    network = [ln for _w, ln in network_ways(airport, rules)]
    net_tree = STRtree(network) if network else None
    aisle_tree = STRtree(aisles) if aisles else None
    taxi_tree = STRtree(taxis) if taxis else None
    starts = [Point(s.xy) for s in airport.startups]
    start_tree = STRtree(starts) if starts else None
    pads = _helipad_polys(airport)
    pad_tree = STRtree(pads) if pads else None
    parking = unary_union([p for _i, p in ev.parking_polys]) if ev.parking_polys \
        else Polygon()
    apron_u = apron_union(airport)
    rails = _rail_lines(airport, rules)
    rail_tree = STRtree(rails) if rails else None
    desc = {p.id: p.description for p in airport.pavements}
    out: list[SourceRecord] = []
    cut: dict[str, Polygon] = {}
    cands: list[int] = []
    polys = dict(ev.pavement_polys)
    for sid, poly in ev.pavement_polys:
        # A REMAINDER KEEPS ITS PAGE'S DESCRIPTION.  A source overlapping
        # apt.dat pavement is admitted as its remainder pieces (``<id>#k``,
        # ``evidence._dsf_pavements``); the description is the PAGE's, so
        # the lookup strips the ``#k`` here — the ONE site.  Ruled for
        # ``dsf:objpav`` remainders by §42 (3) (RULINGS 2026-09-13cv: the
        # draped OBJ8 a cell was born of); the same gap on ``.pol``
        # remainders (RULINGS 2026-09-13dc chip) classified every piece
        # with an EMPTY description — no ``[lot] apron_name_tokens`` match,
        # no taxi name — and is repaired by lane polremainder, its
        # KCLT/LEMD evidence shift measured dry in that lane's report.
        base = sid.split("#", 1)[0]
        rec = _record(sid, desc.get(sid) or desc.get(base, ""),
                      poly, road_tree, roads, osm_tree,
                      osm_roads, aisle_tree, aisles, taxi_tree, taxis, start_tree,
                      parking, apron_u, rules)
        rec = _helipad_rung(rec, poly, pad_tree, rules)
        rec = _rail_rung(rec, poly, rail_tree, rails, rules)
        rec, candidate = _network_evidence(rec, poly, net_tree, network, rules)
        out.append(rec)
        if candidate:
            cands.append(len(out) - 1)
    if cands and law is not None:
        out = _network_strips(out, cands, polys, ev, airport, law)
    for rec in out:
        if rec.cls in ("strip", "lot"):
            cut[rec.id] = polys[rec.id]
    return out, cut


def _rail_lines(airport: Airport, rules: Rules) -> list[LineString]:
    """The AT-GRADE mapped railways (``osm_roads.railways``): a bridge
    passes OVER the page and a tunnel UNDER it, so neither is evidence of
    what the page itself carries."""
    admitted = rules.osm_roads.railways
    return [LineString(w.points) for w in airport.osm_ways
            if w.tags.get("railway") in admitted and len(w.points) >= 2
            and not is_bridge_way(w.tags)
            and w.tags.get("tunnel", "no") == "no"]


def _helipad_polys(airport: Airport) -> list[Polygon]:
    """#2324: the footprints of the row-102 helipads (``model/helipad``)."""
    return [Polygon(r) for r in helipad_rings(airport)]


def _helipad_rung(rec: SourceRecord, poly: Polygon, pad_tree,
                  rules: Rules) -> SourceRecord:
    """#2324 A HELIPAD IS A STAND: a pad on or touching the page counts as
    a startup on it (a helicopter parks there as an aeroplane does at a
    1300 startup) — so the pad's own page and the helicopter apron it
    fronts are never a car park (``lot`` -> ``open``), and every face of
    the page is apron (``open_default.apron_witness`` A1)."""
    if pad_tree is None:
        return rec
    n = len(pad_tree.query(poly.buffer(rules.cells.on_tol_m), predicate="intersects"))
    if n == 0:
        return rec
    rec = _dc.replace(rec, startups=rec.startups + n, helipads=n)
    if rec.cls == "lot":
        rec = _dc.replace(rec, cls="open", lot_evidence="",
                          reason=f"{n} helipad(s) on or touching it (#2324)")
    return rec


def _rail_rung(rec: SourceRecord, poly: Polygon, rail_tree, rails,
               rules: Rules) -> SourceRecord:
    """#1548: an ``open`` page a railway runs ALONG is a ``strip`` (module
    docstring); every other verdict is returned unchanged."""
    rail_m = sum(p.length for p in _inside_length(poly, rail_tree, rails))
    if rail_m <= 0.0:
        return rec
    lot = rules.lot
    half_perim = max(poly.length / 2.0, 1e-6)
    if rec.cls == "open" and rec.taxi_m < rules.cells.min_shared_m \
            and not rec.taxi_name and rec.startups == 0 \
            and rec.apron_cover < lot.apron_cover_fraction \
            and not apron_named(rec.description, rules) \
            and rail_m >= lot.through_min_fraction * half_perim:
        return _dc.replace(rec, rail_m=rail_m, cls="strip", reason=(
            f"railway {rail_m:.0f} m >= {lot.through_min_fraction:g} x "
            f"{half_perim:.0f} m, no taxi centreline, no startup (#1548)"))
    return _dc.replace(rec, rail_m=rail_m)
def network_ways(airport: Airport, rules: Rules) -> list[tuple[_t.Any, LineString]]:
    """The mapped NETWORK roads (spec ``road-edge-drop-spec.md`` R1), each
    with its way: the at-grade classes the ribbon mint admits (``[osm_roads]
    ribbon_highways``) less the ones the road evidence already reads
    (``[osm_roads] highways``).  Read here for the verdict and by
    ``roles.classify`` for a network strip's station source."""
    orr = rules.osm_roads
    classes = set(getattr(orr, "ribbon_highways", ()) or ()) - set(orr.highways)
    return [(w, LineString(w.points)) for w in airport.osm_ways
            if w.tags.get("highway") in classes and len(w.points) >= 2]


def _network_evidence(rec: SourceRecord, poly: Polygon, tree: STRtree | None,
                      lines: list[LineString], rules: Rules
                      ) -> tuple[SourceRecord, bool]:
    """R1's EVIDENCE (RULINGS 2026-10-20d; spec ``fill-step-at-road-kerb-
    spec.md`` §3): ``network_through_m`` on every page a network road runs
    through, and whether the page is a CANDIDATE — the 04j strip rung read
    with the network roads: a page at most ``[service] free_max_width_m``
    wide, touching no taxi centreline, holding no startup and no apron
    evidence, with network road running THROUGH it for ``[lot]
    through_min_fraction`` of its half-perimeter in at most ``[lot]
    max_road_pieces_per_100m`` pieces."""
    if tree is None:
        return rec, False
    through, _dead, pieces = _through_length(poly, _inside_length(poly, tree, lines))
    if through <= 0.0:
        return rec, False
    rec = _dc.replace(rec, network_through_m=round(through, 1))
    if rec.cls == "strip":
        return rec, False
    lot = rules.lot
    half = max(poly.length / 2.0, 1e-6)
    if rec.width_m > rules.service.free_max_width_m or rec.startups or \
            rec.taxi_m >= rules.cells.min_shared_m or rec.taxi_name or \
            rec.apron_cover >= lot.apron_cover_fraction or apron_named(rec.description, rules):
        return rec, False
    return rec, (through >= lot.through_min_fraction * half
                 and pieces * 100.0 / half <= lot.max_road_pieces_per_100m)


def _network_strips(out: list[SourceRecord], cands: list[int],
                    polys: dict[str, Polygon], ev: Evidence, airport: Airport,
                    law) -> list[SourceRecord]:
    """R1 NARROWED (spec ``fill-step-at-road-kerb-spec.md`` §3; owner RULINGS
    2026-10-27i): A CANDIDATE PAGE THAT REACHES A HIGH TERMINAL IS ITS
    NETWORK ROAD — re-kinded a road strip only where it is WELDED to a
    building pad (it shares the pad's rim: ``pad_touch.
    source_weld_partners``, the classifier's own touch witness — a page held
    off a pad as a §28 (6) hillside terrace, or gapped, shares no edge with
    it).  A page that touches no pad keeps its verdict: a lot between a
    pad's fill and its road stays a lot (27i).  The strip's stations are
    then its network way (``roles.classify``).  MEASURED HECA ``dsf:pol10``:
    its outline overlaps ``building5``'s footprint by 495 m2, and the pair is
    HELD (the knife stands it 0.95 m off) — no weld, no re-kind."""
    from .pad_touch import source_weld_partners
    if not ev.pads:
        return out
    r = float(law.tables.emit.design.pad_frontage_m)
    air = [p for _rw, p in ev.runway_polys] + [polys[x.id] for x in out if x.cls == "open"]
    airside = unary_union(air).buffer(r) if air else None
    dem = getattr(airport, "dem", None)
    tree = STRtree([q for _ref, q in ev.pads])
    out = list(out)
    for k in cands:
        rec = out[k]
        poly = polys[rec.id]
        near = [ev.pads[int(j)] for j in tree.query(poly, predicate="dwithin", distance=r)]
        welded = source_weld_partners(poly, near, airside, dem, law) if near else []
        if not welded:
            continue
        out[k] = _dc.replace(rec, cls="strip", network_strip=True, reason=(
            f"network road {rec.network_through_m:.0f} m through, width "
            f"{rec.width_m:.1f} m, welded to {', '.join(sorted(welded))} "
            f"(2026-10-20d R1, spec fill-step §3)"))
    return out


def _polygon(points: _t.Sequence[tuple[float, float]]) -> Polygon | None:
    if len(points) < 4:
        return None
    p = Polygon(points)
    if not p.is_valid:
        p = p.buffer(0)
    parts = polygon_parts(p)
    return max(parts, key=lambda g: g.area) if parts else None


def _inside_length(poly: Polygon, tree: STRtree | None, lines) -> list[LineString]:
    if tree is None:
        return []
    hits = [lines[int(j)].intersection(poly) for j in tree.query(poly, predicate="intersects")]
    out: list[LineString] = []
    for g in hits:
        if g.is_empty:
            continue
        for part in (g.geoms if hasattr(g, "geoms") else [g]):
            if part.geom_type == "LineString" and part.length > 0:
                out.append(part)
    return out


def _through_length(poly: Polygon, road_parts: list[LineString]
                    ) -> tuple[float, int, int]:
    """``(through_m, dead_ends, pieces)``: road length in pieces whose
    BOTH ends are connected — on the polygon boundary or at a junction
    with another road piece inside (a route branching inside a ring road
    is still through) — the count of ends connected to nothing, and the
    number of merged pieces (an aisle grid is many pieces)."""
    if not road_parts:
        return 0.0, 0, 0
    u = unary_union(road_parts)
    merged = u if u.geom_type == "LineString" else linemerge(u)
    parts = [g for g in (merged.geoms if hasattr(merged, "geoms") else [merged])
             if g.geom_type == "LineString"]
    ends = [(Point(g.coords[0]), Point(g.coords[-1])) for g in parts]
    boundary = poly.boundary
    total = 0.0
    dead = 0
    for k, g in enumerate(parts):
        ok = True
        for pt in ends[k]:
            if boundary.distance(pt) <= _BOUNDARY_TOL_M:
                continue
            if any(j != k and (ends[j][0].distance(pt) <= _BOUNDARY_TOL_M
                               or ends[j][1].distance(pt) <= _BOUNDARY_TOL_M
                               or parts[j].distance(pt) <= _BOUNDARY_TOL_M)
                   for j in range(len(parts))):
                continue
            ok = False
            dead += 1
        if ok:
            total += g.length
    return total, dead, len(parts)


def _record(sid: str, description: str, poly: Polygon, road_tree, roads,
            osm_tree, osm_roads, aisle_tree, aisles, taxi_tree, taxis,
            start_tree, parking, apron_u, rules: Rules) -> SourceRecord:
    half_perim = max(poly.length / 2.0, 1e-6)
    width = poly.area / half_perim
    road_parts = _inside_length(poly, road_tree, roads)
    road_m = sum(p.length for p in road_parts)
    osm_m = sum(p.length for p in _inside_length(poly, osm_tree, osm_roads))
    aisle_m = sum(p.length for p in _inside_length(poly, aisle_tree, aisles))
    taxi_m = sum(p.length for p in _inside_length(
        poly.buffer(rules.cells.on_tol_m), taxi_tree, taxis))
    starts = len(start_tree.query(poly, predicate="contains")) if start_tree else 0
    pcov = poly.intersection(parking).area / poly.area if not parking.is_empty else 0.0
    acov = poly.intersection(apron_u).area / poly.area if not apron_u.is_empty else 0.0
    through, dead_ends, pieces = _through_length(poly, road_parts)
    reach = _road_reach(poly, road_tree, roads, rules.cells.on_tol_m)
    lot = rules.lot
    named = taxi_name_match(description, rules)
    # owner Q5 (2026-11-17T14:38Z): a LIBRARY PATH naming a taxiway is the
    # lowest rung — recorded, read only where nothing else decides
    # (``apron_gate``), never the 04z-1 author's word
    path_name = named[0] if named and is_library_path(description) else ""
    if path_name:
        named = None
    tok, desig = named if named else ("", "")
    no_taxi = taxi_m < rules.cells.min_shared_m and named is None
    carries = road_m >= lot.min_road_fraction * half_perim
    carries_osm = (osm_m + aisle_m) >= lot.min_road_fraction * half_perim
    # §37 (5) A PAGE TOO NARROW TO PARK ON IS NOT A CAR PARK (owner
    # RULINGS 2026-09-13j item 7 / 13ab; ``lot.min_lot_width_m``).  A
    # 90-degree car park's minimum module is one 5.0 m stall row plus one
    # 6.0 m one-way aisle; a page narrower than that holds no parking at
    # all, so the two WEAKEST rungs of the lot ladder below — which read
    # only that roads reach or touch the page — must not mint one.
    # ...and the floor: BELOW one service-road corridor the page is an
    # EMIT SLIVER, not a narrow surface (LEMD's ``dsf:pol255#2`` family,
    # 0.1-0.3 m across on a 200-800 m perimeter).  Measured before it
    # shipped: without the floor 26 LEMD slivers stopped being minted
    # ``parking_lot`` and LEMD's cell count moved 597 -> 578 for no
    # reason connected to §37 (5).  §27 already owns the sliver class
    # (``_LOT_SLIVER_RADIUS_M``); this rule leaves it alone.  KCLT's
    # twelve are 6.7-10.3 m and unaffected by the floor.
    too_narrow_for_lot = (rules.service.road_width_m <= width
                          <= lot.min_lot_width_m)
    cls, reason = "open", "no road; or taxi/startup/apron evidence"
    witness = ""
    if named is not None and taxi_m < rules.cells.min_shared_m:
        reason = (f"taxi by name {tok!r}" + (f" ({desig})" if desig else "")
                  + " (04z-1), no taxi centreline")
    if carries and no_taxi:
        if width <= lot.narrow_road_width_m:
            cls, reason = "strip", f"width {width:.1f} m <= narrow {lot.narrow_road_width_m:g}, road {road_m:.0f} m"
        elif width <= rules.service.free_max_width_m and \
                through >= lot.through_min_fraction * half_perim and \
                pieces * 100.0 / half_perim <= lot.max_road_pieces_per_100m:
            cls, reason = "strip", (f"width {width:.1f} m, through {through:.0f} m >= "
                                    f"{lot.through_min_fraction:g} x {half_perim:.0f} m, "
                                    f"{pieces} road piece(s)")
    elif no_taxi and too_narrow_for_lot and starts == 0 and \
            road_m >= rules.osm_roads.min_len_m and \
            acov < lot.apron_cover_fraction and not apron_named(description, rules):
        # §37 (5), the other half: the narrow-road rule's own words are
        # "a page at most ``narrow_road_width_m`` wide that carries ANY
        # road centreline IS the road", but the branch above is gated on
        # ``carries`` — ``min_road_fraction`` × HALF-PERIMETER, which on a
        # long ribbon is a length, not a fraction of its width: KCLT's
        # ``dsf:pol82`` needed 120 m of mapped centreline inside its 601 m
        # to qualify and OSM maps 71 m of it (the centreline wanders in
        # and out of an 8.4 m page).  Below the parking floor the gate is
        # the rule's own: a road centreline inside that is not NOISE
        # (``osm_roads.min_len_m``, the feed's own floor), on a page at
        # least one service-road corridor wide (``service.road_width_m``)
        # — LEMD's emit slivers are 0.1-0.3 m across and clip a metre of
        # road each; 34 of them would otherwise have become roads.
        # It carries the LOT
        # ladder's own evidence vetoes — a mapped ``aeroway=apron`` over
        # the page, an apron NAME, a 1300 startup on it — because a
        # surveyed fact outranks a width heuristic in both directions
        # (KCLT ``pav127`` 8.2 m, 100 % apron cover, stays ``open``).
        cls, reason = "strip", (f"width {width:.1f} m <= lot minimum "
                                f"{lot.min_lot_width_m:g} (too narrow to park on, "
                                f"§37 (5)), road {road_m:.0f} m, {reach} road(s) reach it")
    # THE APRON VETO (owner RULINGS 2026-09-11ac item 6): a page with a
    # MAPPED APRON on it is not a car park.  It reads
    # ``lot.apron_cover_fraction`` — the same key ``open_default``'s
    # evidence ladder reads, one physical fact and one threshold — and
    # that threshold is a NOISE FLOOR, not a majority: OSM never draws
    # ``aeroway=apron`` over a car park, and a pack's own pavement page is
    # routinely far larger than any one mapped apron polygon.  Until
    # 2026-09-11 this read ``parking_cover_fraction`` at 0.5 and LEMD's
    # ``pav126`` (the owner's shapeID 83, 25 % apron) shipped a lot.
    if cls == "open" and no_taxi and starts == 0 and \
            acov < lot.apron_cover_fraction and not apron_named(description, rules):
        if pcov >= lot.parking_cover_fraction:
            cls, reason = "lot", f"amenity=parking covers {pcov:.0%}"
            witness = f"E1: {reason}"
        elif aisle_m > 0.0 and carries_osm:
            cls, reason = "lot", f"OSM parking aisle {aisle_m:.0f} m inside"
            witness = f"E2: {reason}"
        elif too_narrow_for_lot:
            # §37 (5): MAPPED parking evidence (the two rungs above — an
            # ``amenity=parking`` polygon, an OSM parking aisle) is a
            # surveyed fact and still wins; the two rungs BELOW read only
            # that roads reach the page, which on a sub-module width is
            # evidence of a ROAD.  A narrow page with no road inside
            # stays ``open``.
            pass
        elif carries_osm:
            cls, reason = "lot", (f"OSM road {osm_m:.0f} m inside ({pieces} pieces), no "
                                  f"taxi centreline, no startup, width {width:.1f} m")
        elif reach > 0:
            cls, reason = "lot", (f"{reach} road(s) reach it (04u), no taxi centreline, "
                                  f"no startup, width {width:.1f} m")
    return SourceRecord(sid, description, poly.area, width, road_m, osm_m, through,
                        dead_ends, pieces, reach, aisle_m, taxi_m, starts, pcov, acov,
                        cls, reason, tok, desig, path_taxi_name=path_name,
                        lot_evidence=witness)


def _road_reach(poly: Polygon, tree: STRtree | None, lines, tol: float) -> int:
    """How many road centrelines REACH ``poly`` (RULINGS 2026-09-04u): the
    line enters it (a positive length inside) or one of its ends lies
    within ``tol`` of its boundary."""
    if tree is None:
        return 0
    n = 0
    for j in tree.query(poly.buffer(tol), predicate="intersects"):
        ln = lines[int(j)]
        if ln.intersection(poly).length > 0.0:
            n += 1
        elif any(poly.boundary.distance(Point(c)) <= tol
                 for c in (ln.coords[0], ln.coords[-1])):
            n += 1
    return n


def _is_body(sid: str) -> bool:
    """A §42 object-pavement body or a row-102 helipad pad (#2324)."""
    return sid.startswith(OBJECT_PAVEMENT_PREFIX) or is_helipad_ref(sid)


def object_body_cuts(ev: Evidence, region) -> list[LineString]:
    """§42 (2) AS AMENDED (owner RULINGS 2026-09-13dc; Fable's §42
    amendment) — AN ADJACENT OBJECT BODY IS ITS OWN FACE.

    THE DEFECT this repairs is round 1's own measurement.  The slice runs
    over ``ev.pavement_union`` and cuts it only along centrelines and the
    strip/lot boundaries, so a §42 body merely TOUCHING a mapped page
    dissolved into it: at HECA ``apron:pav132`` came out as ONE face of
    2,687 nodes spanning 63.85-154.79 m of DEM (HECA has ~85 m of real
    relief), off-DEM to 11.73 m and joint steps to 5.38 m — a surface no
    apron cap can hold, and classification lost rather than gained.

    So an object-pavement body CUTS AT ITS OWN BOUNDARY, exactly as a
    strip or a lot does (owner 2026-09-04j, the mouth cut) — but it is NOT
    a strip or a lot: it enters ``_source_for``'s dictionary nowhere, so
    the face it bounds is kinded by the ordinary evidence ladder
    (apron / lot / corridor) and welded to its neighbour at the seam under
    the ordinary shape-joint and no-step laws, each face inside its own
    cap.

    THE ONE EXCEPTION IS §41 (1), and it is the SAME TEST the planar pass
    applies to faces (``planar/overlay.absorb_enclosed_pavement``, which
    re-exports ``ENCLOSED_MIN_FRAC`` from here): a body at least that
    fraction of whose area lies inside a mapped page's EXTERIOR RING is
    that page's — it is not cut here, it unions into the page, and there
    is no boundary between them for a step to stand on.  One constant, so
    the two halves of §41 (1) cannot drift apart.
    """
    # #2324: a row-102 HELIPAD is a body too — a pad cuts at its own
    # boundary so it is its own face, graded flat (``constraints/helipad``)
    bodies = [(sid, g) for sid, g in ev.pavement_polys if _is_body(sid)]
    if not bodies:
        return []
    # the MAPPED pages' exterior rings (apt.dat 110 polygons and `.pol`
    # pages), holes filled: §41 (1) reads the ring, never the solid
    frames = [Polygon(g.exterior) for sid, g in ev.pavement_polys
              if not _is_body(sid) and g.area > 0.0]
    tree = STRtree(frames) if frames else None
    gate = region.buffer(0.01)
    out: list[LineString] = []
    for _sid, body in bodies:
        if tree is not None and body.area > 0.0 and any(
                frames[int(j)].intersection(body).area
                >= ENCLOSED_MIN_FRAC * body.area
                for j in tree.query(body, predicate="intersects")):
            continue                       # §41 (1): the page's, not its own
        for ring in [body.exterior, *body.interiors]:
            g = LineString(ring.coords).intersection(gate)
            out += [q for q in ([g] if g.geom_type == "LineString"
                                else list(getattr(g, "geoms", ())))
                    if q.geom_type == "LineString" and q.length > 0.0]
    return out
