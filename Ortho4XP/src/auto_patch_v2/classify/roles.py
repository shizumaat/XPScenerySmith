"""ONE scorer, ONE output: a ``Role`` per pavement cell (plan §1 row 2).

The pavement union (less runways and pads) is cut by the taxi
centrelines, the ground-vehicle routes and the apron route-proximity
contour into CELLS; each cell is scored from what touches it:

* touches taxi centrelines, narrow (area / shared edge <= corridor width)
  -> a CORRIDOR, named by its axis' geometry against the runways
  (``primary_parallel`` / ``secondary_parallel`` / ``stub`` /
  ``cross_connector``);
* touches taxi centrelines, small or route territory -> ``junction``;
* touches ground routes only -> ``service_junction`` (user 2026-07-02);
* touches nothing, or open pavement beyond route reach -> ``apron``,
  unless it lies within the route-proximity contour of a taxi centreline
  or runway, where it is ``junction`` (user 2026-07-06: "less than 50 m
  from a centreline or runway is NOT apron");
* an apron/taxi cell with no touch-chain to a runway is
  ``groundside_pavement`` when the airport has a terminal (user
  2026-06-09 / 2026-06-11).

Owner 2026-09-04j (``sources.py``): a source polygon read as a road
STRIP is its own face and a road (``service_road``); one read as a
parking LOT is its own face and ``parking_lot``; both are cut from
their neighbours at their own boundary (the mouth), so an apron never
absorbs groundside pavement.  Pavement a network taxiway runs onto is
airside even without a pavement touch-chain (item 4).

§110 UNCLASSIFIED GROUNDSIDE PAVEMENT IS A PARKING LOT (owner remark
RULINGS 2026-09-30b, issue #110): a demoted (landside) cell, and a face
the 04u open default sends groundside, is a road RIBBON when its
proportions say so (``open_default.road_ribbon``) and a ``parking_lot``
otherwise — one derivation, ``open_default.
unclassified_groundside_role``, never re-spelled here.  Until #110 this
pass read road evidence for the verdict ("a lot when a road reaches it,
else ``groundside_pavement``"), which left every untouched landside face
in a role with no plate law of its own.

§27 AN AIRSIDE EDGE MAKES A LOT AIRSIDE (owner RULINGS 2026-09-12c and
2026-09-12f; ``rules.lot.airside_edge_min_m`` / ``mouth_width_factor``,
``_airside_edge_flip``): a ``parking_lot`` / ``service_road`` /
``service_junction`` face running at least 10 m LATERALLY along AIRSIDE
PAVEMENT — weld-tolerant at ``emit.identity.weld_spacing_m`` — is an
``apron``.  What keeps a shape groundside is the SHAPE OF THE CONTACT,
not the neighbour's role: a free road meeting it END-ON at the road's
MOUTH (the strip's end cap).  Slivers never flip; flips propagate and
the pass iterates to a fixpoint.  One derivation site, after every
groundside verdict (source lot / strip, 11ac demotion, 04u open
default), so ``side`` stays a pure function of ``role``.

THE TAXI-NAME RULE (RULINGS 2026-09-04z(1); ``rules.taxi_name``,
``evidence.taxi_name_match``): a face on a source whose apt.dat
description names a taxiway is taxi family — ``junction`` — when no
centreline touches it and it holds no startup (a touching 1202 chain
keeps its corridor / junction verdict and letter; a startup on the face
keeps apron); it sits ABOVE the open default (never a lot) and the
route-proximity band (already junction).  Demoted by the touch-chain
law it is ``groundside_pavement``, never a lot.  The editor's default
name ("New Taxiway N") names nothing.

§40 A PAVEMENT ALONG A RUNWAY IS THE RUNWAY'S; APRON EVIDENCE REFUSES
THE CORRIDOR KIND (owner RULINGS 2026-09-13co items 1/6, 2026-09-13cs
items 1/6; Fable 2026-09-13; ``rules.corridor.runway_shoulder_shared_m``
/ ``rules.lot.apron_cover_fraction``):

1. THE RUNWAY SHOULDER (``_runway_shoulder``).  A pavement cell whose
   boundary runs at least ``runway_shoulder_shared_m`` along a RUNWAY
   RING is not a taxiway of any kind: it is that runway's SHOULDER and
   it JOINS THE RUNWAY BODY — role ``runway`` at the runway's own ref,
   code number and code letter, so the §29 chord surface, the crown and
   the runway's lateral law reach it and it is emitted as part of the
   runway's datum.  It never enters the corridor / junction / apron
   ladder, the touch-chain demotion or the §27 pass: it IS the runway.
2. APRON EVIDENCE REFUSES THE CORRIDOR.  OSM ``aeroway=apron`` cover at
   or above ``lot.apron_cover_fraction`` over the cell's source makes
   the cell APRON, and the route-proximity cut does not re-mint it as a
   junction — corridor evidence does not override apron cover.
3. Neither cell manufactures an adjacent-ground zone strip: zones exist
   around taxi-family faces only, and neither verdict is taxi family.

Runway slabs are ``runway``; their pairwise overlaps ``runway_crossing``;
ground-route corridors outside pavement ``service_road``; building
footprints ``building`` (pads yield to their apron — RULINGS
2026-09-03h — a constraint the M2 pad generator writes, not a role).
Every role is the ``precedence.toml`` register; thresholds are
``rules.toml``.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import shapely
import shapely.ops
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..law import Law
from ..airport.runway_strip import strip_band
from ..law.tables import is_value_role, role_side, snap_margin_m
from ..model.airport import Airport
from ..model.end_area import end_area_lengths
from ..model.frame import XY
from ..model import clocks as _clocks
from ..model.planar import is_late_ref, is_osm_ribbon_ref   # 30e (6): the ribbon ref; §52, §53
from .airside_edge import airside_edge_flip
from .apt_shoulder import mint_apt_shoulders, taxiway_entrances
from .blast_pad import blast_pad_end
from .end_pad import end_pad_split, taxi_reaches_end, widened
from .wrap_page import wide_on_wrapping_page
from .gap_stands import holds_stand as _holds_startup   # the one 1300-containment read
from .gap_stands import startup_tree
from ..model.helipad import helipad_rings
from .island_spurs import island_spurs
from .storey_edge import ARM_PAD_KEY, STOREY_Y_KEY
from .evidence import Chain, Evidence, build_evidence, polygon_parts
from .neck import cover_arms, necks_of, road_arms, split_at_necks
from .neck_road import road_beyond_routes
from .lot_evidence import LotCars, cars_evidence
from .open_default import (DEFAULT_ROAD_KEY, apron_witness, narrow_road, open_pavement_role,
                           unclassified_groundside_role)
from .pad_touch import (EVIDENCE_KEY, HELD_KEY, STRIP_KEY, WELD_KEY, dem_step_m, gridded,
                        is_held_step, is_touching, part_evidence,
                        touch_distances)
from .rules import Rules, load_rules
from .throat import split_throats
from .sources import (SourceRecord, apron_union, classify_sources, network_ways,
                      object_body_cuts)
from ..geom.parts import line_parts

__all__ = ["Cell", "CutLine", "Classification", "classify", "SHOULDER_KIND",
           "is_runway_shoulder"]

#: §40 (1): the ``Cell.kind`` of pavement that joined the runway BODY.
SHOULDER_KIND = "runway_shoulder"


def is_runway_shoulder(cell) -> bool:
    """§40 (4) (owner RULINGS 2026-09-14s): this cell is a runway SHOULDER
    — runway-role pavement that joined the runway body under §40 (1).

    THE ONE PREDICATE the REGION derivations ask.  A shoulder carries the
    runway's datum, crown, lateral law and census partition (§40 (2)) — so
    every SURFACE reader of the runway family keeps it — but it
    MANUFACTURES NO REGION: the runway's strip keep-out and its
    adjacent-ground bands are drawn around the RUNWAY, which the shoulder
    lies inside, and buffering the shoulder too draws a second, far larger
    region that nothing ruled.  MEASURED at VHHH (1.0.332): three shoulder
    cells beside 07R/25L (84,000 / 8,040 / 6,228 m2) buffered by the 75 m
    strip half width refused the `tunnel1_done.obj` road tunnel at
    22.30368, 113.92917 ("the wall would stand inside the runway strip
    keep-out"), the basin pass cut a 4,057 m2 pit in its place, and the
    zone pass minted 587,849 m2 of zone-2 band.  The census of every
    reader, and which are surface and which region, is the spec's §40 (4)
    MEASURED table.""" 
    return getattr(cell, "kind", "") == SHOULDER_KIND

_LETTERS = "ABCDEF"
TAXI_FAMILY = ("primary_parallel", "secondary_parallel", "stub",
               "cross_connector", "junction")


@_dc.dataclass(frozen=True)
class Cell:
    """One scored region: ``ring``/``holes`` in the frame (unclosed),
    ``kind`` the slice kind the role came from, ``evidence`` the numbers
    the verdict used (for the report, never re-read downstream)."""

    id: int
    role: str
    ref: str
    ring: tuple[XY, ...]
    holes: tuple[tuple[XY, ...], ...]
    code_number: int | None
    code_letter: str | None
    side: str
    kind: str
    evidence: _t.Mapping[str, float | str]


@_dc.dataclass(frozen=True)
class CutLine:
    """A centreline the slice cut with — the planar map's breakline
    source (``taxi_centerline`` / ``road_centerline``)."""

    kind: str
    ref: str
    points: tuple[XY, ...]
    #: The chain's code letter (RULINGS 2026-09-04t-3: the cap applies
    #: per STRETCH of the centreline; ``None`` for a road / unlettered chain).
    code_letter: str | None = None


@_dc.dataclass(frozen=True)
class Classification:
    """The scorer's output."""

    cells: tuple[Cell, ...]
    cut_lines: tuple[CutLine, ...]
    stats: _t.Mapping[str, int | float]
    notes: tuple[str, ...]
    #: Rings NO region may claim (M4): the unowned gap round a tunnel ramp
    #: and the structure footprints — the zone regions stop at the wall
    #: (RULINGS 2026-09-01c: the triangulated gap IS the face).
    keepouts: tuple[tuple[XY, ...], ...] = ()
    #: Every source pavement polygon's evidence record (``sources.py``).
    sources: tuple[SourceRecord, ...] = ()
    #: MAIN'S PAD CELLS (``Evidence.base_pads``): the pads with the 19w
    #: slope witness disarmed, which stage 1's map carries in place of
    #: ``cells``' pads (``pipeline/stage_one_map.base_pad_map``).  ``None``
    #: where the witness changed no pad.
    base_pads: tuple[Cell, ...] | None = None
    #: THE JETWAY GROUND (#802, ``Evidence.jetway_ground``): exterior rings
    #: of the pavement a terminal pad took in over its jetways.
    jetway_ground: tuple[tuple[XY, ...], ...] = ()


def classify(airport: Airport, law: Law, rules: Rules | None = None,
             cache=None) -> Classification:
    """Score every pavement cell of ``airport`` under ``law``'s register.
    ``cache`` is the pack's ``obj8.ResourceCache``: the FOUNDATION-SKIRT
    reader (spec §22) runs here, and the pipeline hands the SAME cache to
    the planar pass and the re-seat plan so the pack is parsed once.
    Each section's seconds are kept on a ``model.clocks`` lap clock
    (#2206), read by the orchestration as ``clocks.take("classify")``."""
    laps = _clocks.Laps(announce="classifying")
    try:
        return _classify(airport, law, rules or load_rules(), cache, laps)
    finally:
        laps.close()
        _clocks.keep("classify", laps)


def _classify(airport: Airport, law: Law, rules: Rules, cache,
              laps: _clocks.Laps) -> Classification:
    """:func:`classify`'s body, ``laps.section`` at each section."""
    pad_min = law.tables.structures.building_pad.min_area_m2
    laps.section("evidence")
    ev = build_evidence(airport, rules, pad_min, law, cache)
    laps.section("sources")
    sources, cut_polys = classify_sources(airport, ev, rules, law)
    cars = LotCars.of(airport, rules)  # E3, the lot witness of a face
    apron_u = apron_union(airport)     # §40 (2): mapped apron, read PER CELL
    # §40 (1): each runway's ring as a contact BAND, built ONCE (a buffer
    # per face per runway is ~2,200 constructions at HECA)
    rw_edges = [(rw, poly, poly.exterior.buffer(rules.cells.on_tol_m,
                                                cap_style="flat"))
                for rw, poly in ev.runway_polys]
    src_of = {r.id: r for r in sources}
    cut_ids = list(cut_polys)
    cut_tree = STRtree([cut_polys[i] for i in cut_ids]) if cut_ids else None
    cells: list[Cell] = []
    notes: list[str] = []
    stats: dict[str, int | float] = {}

    def add(role: str, ref: str, poly: Polygon, kind: str,
            code_number: int | None = None, code_letter: str | None = None,
            evidence: _t.Mapping[str, float | str] | None = None) -> None:
        if not isinstance(poly, Polygon):
            # a face a cut left in pieces (KAPA, 2026-11-14: a MultiPolygon
            # reached here and failed the tile) is one cell per piece
            for part in polygon_parts(poly):
                add(role, ref, part, kind, code_number, code_letter, evidence)
            return
        ring = tuple(poly.exterior.coords)[:-1]
        holes = tuple(tuple(h.coords)[:-1] for h in poly.interiors)
        cells.append(Cell(len(cells), role, ref, ring, holes, code_number,
                          code_letter, role_side(law, role), kind,
                          dict(evidence or {})))

    laps.section("runways")
    # ── runways and crossings ───────────────────────────────────────
    crossings: list[tuple[str, Polygon, int, str]] = []
    rp = ev.runway_polys
    for i in range(len(rp)):
        for j in range(i + 1, len(rp)):
            x = rp[i][1].intersection(rp[j][1])
            for part in polygon_parts(x):
                code = max(rp[i][0].code_number or 0, rp[j][0].code_number or 0)
                letter = max((rp[i][0].code_letter or "A", rp[j][0].code_letter or "A"),
                             key=_LETTERS.find)
                crossings.append(("+".join(sorted((rp[i][0].id, rp[j][0].id))),
                                  part, code, letter))
    xing_union = unary_union([c[1] for c in crossings]) if crossings else Polygon()
    for rw, poly in rp:
        body = poly.difference(xing_union) if not xing_union.is_empty else poly
        for part in polygon_parts(body):
            add("runway", rw.id, part, "runway", rw.code_number, rw.code_letter)
    for ref, part, code, letter in crossings:
        add("runway_crossing", ref, part, "runway_crossing", code, letter)

    laps.section("slice")
    # ── the slice ───────────────────────────────────────────────────
    region = ev.pavement_union
    if not ev.runway_union.is_empty:
        region = region.difference(ev.runway_union)
    # RULINGS 2026-09-14ax: THE PAD YIELDS TO AIRSIDE, AIRSIDE NEVER YIELDS
    # TO THE PAD.  Differencing the airside region by the pad union made
    # the airside POLYGON a function of which pads exist — MEASURED at
    # HECA (lane v2padvert's ``tools/pad_airside_arm.py``), arming
    # ``pad_from_cluster`` took 280 airside vertices away and minted 88,
    # 258 of them apron/pad contacts of a footprint pad the cluster
    # derivation displaced.  With ``[placement] pad_airside_clip`` the PAD
    # is clipped out of the airside FACES instead, at the one site where
    # the faces have roles (``planar/overlay.airside_clip``), so this
    # subtraction would be area-null and is not made at all.  The
    # GROUNDSIDE subtractions below (the service-road corridors, §22.2's
    # set-back) are untouched: a pad does cut the landside it stands on.
    #
    # §16g (10) (12) (1) (c) (Fable 2026-09-16; RULINGS 2026-09-16r): THE
    # SUBTRACTION IS GONE, AND NOT ONLY GATED.  It was still made whenever
    # ``pad_airside_clip`` was false, so on the SHIPPED arm the airside
    # REGION was a function of which pads exist — the last thing (12) (1)
    # ("the airside cells' geometry and vertex set are computed BEFORE any
    # pad exists") still allowed.  MEASURED (lane v2padclip r2, the OFF-arm
    # identity pair): with the arrangement clip un-gated and this `if`
    # still standing the pad was cut TWICE — once out of the region here,
    # then again at the arrangement, where the rim snap moved 1,700 pad
    # vertices — and the shipped arm's census rose 4.2 % at HECA and 23 %
    # at LEMD.  One cutter, and it is the arrangement's.
    taxi_parts, truck_parts, prox, spurs, src_cuts, isl = _cut_lines(
        ev, region, rules, cut_polys)
    # the region parts an island spur cut off a RUNWAY: a ring round it (#2281)
    rw_ring = ev.runway_union.boundary
    isl_rw = [q for q in isl if rw_ring.distance(Point(q.coords[0])) <= rules.cells.on_tol_m]
    rings = [g for g in polygon_parts(region) if any(g.buffer(0.01).intersects(q) for q in isl_rw)]
    # §42 (2) as amended (RULINGS 2026-09-13dc): a §42 object-pavement body
    # that is not §41 (1)-inside a mapped page CUTS AT ITS OWN BOUNDARY, so
    # it is its own face and is kinded by evidence — never dissolved into
    # the page it merely touches (``sources.object_body_cuts``).
    obj_cuts = object_body_cuts(ev, region)
    src_cuts = src_cuts + obj_cuts
    stats["object_body_cuts"] = len(obj_cuts)
    faces = _slice(region, taxi_parts, truck_parts, spurs + src_cuts, rules)
    stats["slice_faces"] = len(faces)
    stats.update(ev.wall_clip)              # #1158: pavement cut at the walls
    stats["keyhole_spurs"] = len(spurs)
    stats["source_strips"] = sum(1 for r in sources if r.cls == "strip")
    stats["source_lots"] = sum(1 for r in sources if r.cls == "lot")

    taxi_tree = STRtree([ln for ln, _c in taxi_parts]) if taxi_parts else None
    truck_tree = STRtree([ln for ln, _c in truck_parts]) if truck_parts else None
    pav_tree = STRtree([g for _i, g in ev.pavement_polys])
    pav_of = dict(ev.pavement_polys)
    start_tree = startup_tree(airport)     # 1300 startups + helipads (#2324)
    scored: list[tuple[Polygon, str, str, str | None, dict, bool]] = []
    through = _through_routes(ev, rules) if prox is not None else []
    corridors = _route_corridors(through, ev, rules) if prox is not None else None
    # #1728: the road centrelines a corridor's ROAD ARM is read against
    road_lines = [c.line for c in ev.truck_chains + ev.road_chains
                  if not c.aisle]
    # #1900 (RULINGS 2026-11-10l): and the mapped at-grade roads OFF the
    # pavement, which a neck's road runs BESIDE (HECA highway=service -3921)
    from .ribbon_mint import _ribbon_ways  # lazy: it imports this module
    road_lines += [ln for _w, ln in _ribbon_ways(airport, rules)]
    road_tree = STRtree(road_lines) if road_lines else None
    shoulders: list[tuple[Polygon, _t.Any, float, str]] = []
    # §43 AN APRON ENDS AT ITS MOUTH: a WORKLIST, not a plain loop — an
    # apron-candidate face that turns out to hold a neck is cut at the
    # neck's mouths and its pieces go back through the SAME ladder, each
    # scored on its own evidence (``_neck_pieces``).
    to_ll = airport.frame.transformers()[1]

    def _ladder_taxi(poly: Polygon) -> list[Chain]:
        """The taxi evidence the ladder reads on ``poly`` (below)."""
        chains = _touching(poly, taxi_tree, taxi_parts, rules)
        page = _ref_for(poly, pav_tree, ev)
        if _apron_named(src_of.get(page), rules):
            return _authored(chains, pav_of.get(page))
        return chains

    laps.section("ladder")
    queue: list[tuple[Polygon, dict]] = [(f, {}) for f in faces]
    _ends: dict = {}

    def _end_len(bp) -> float:
        """The end area's length past blast pad ``bp``'s end (#2286)."""
        if not _ends:
            _ends.update(end_area_lengths(airport, law))
        rw = next(r for r in airport.runways if r.id == bp[0])
        return _ends.get(rw.id, (0.0, 0.0))[0 if rw.ends[0].name == bp[1] else 1]
    stats["apron_necks"] = 0
    qi = 0
    while qi < len(queue):
        face, neck_ev = queue[qi]
        qi += 1
        # #1332 (owner 2026-11-04): pavement past a runway end with no
        # declared overrun is a blast pad that follows the DEM — no cell
        if not neck_ev and not _touching(face, taxi_tree, taxi_parts, rules) \
                and not _touching(face, truck_tree, truck_parts, rules):
            bp = blast_pad_end(face, airport.runways, law, rules.cells.on_tol_m)
            if bp is not None:
                # #2286: at an end no taxiway reaches, within its end area
                # it is a turn pad, the runway's
                rw = next(r for r in airport.runways if r.id == bp[0])
                turn = not taxi_reaches_end(rw, bp[1], [c.line for c in ev.taxi_chains])
                pads, rest = end_pad_split(face, rw, bp[1], _end_len(bp) if turn else 0.0,
                                           rules.cells.min_area_m2,
                                           turn and widened(face, rw, rules.cells.on_tol_m))
                shoulders += [(p, rw, 0.0, _ref_for(p, pav_tree, ev)) for p in pads]
                stats["end_pads"] = stats.get("end_pads", 0) + len(pads)
                if rest:
                    stats["blast_pads"] = stats.get("blast_pads", 0) + 1
                    notes.append(f"blast pad past {bp[0]} end {bp[1]}: "
                                 f"{sum(q.area for q in rest):.0f} m2 follows the DEM (#1332)")
                continue
        # §40 (1): pavement running along a runway ring IS the runway's
        # shoulder — decided before every other rung, and out of the
        # corridor ladder, the demotion and the §27 pass entirely
        # §40 (5): a piece already cut OUT of a shoulder band is not a
        # shoulder candidate again — it is the remainder, here to earn
        # the role its geometry earns (and its `neck_ev` says so).
        sh = (None if neck_ev.get("shoulder_beyond_band")
              else _runway_shoulder(face, rw_edges, rules))
        if sh is not None and rings and wide_on_wrapping_page(
                face, next((g for g in rings if g.intersects(face.representative_point())),
                           None), sh[0], sh[1],
                rw_edges, rules.corridor.runway_shoulder_max_wrap, rules.cells.on_tol_m):
            sh = None   # 14ba on the RING, #2281 (``classify/wrap_page``)
        if sh is None and not neck_ev.get("shoulder_beyond_band") \
                and not neck_ev.get("shoulder_page_split"):
            # §40 (1) PAGE BY PAGE (RULINGS 2026-11-02a (2), #1686): a narrow
            # page along the runway edge welded to a deep page is still the
            # runway's shoulder (``_page_shoulders``)
            on_pages, rest = _page_shoulders(face, ev.pavement_polys, pav_tree,
                                             rw_edges, rules)
            if on_pages:
                stats["shoulder_page_splits"] = \
                    stats.get("shoulder_page_splits", 0) + 1
                queue.extend((p, dict(neck_ev, shoulder_page_split=1.0))
                             for p in on_pages + rest)
                continue
        if sh is not None:
            # §40 (5) (1)/(2) THE SHOULDER IS A BAND, NOT A CELL: the cell
            # is the runway's only within the runway's graded strip half
            # width of its centreline; the remainder goes BACK ON THIS
            # WORKLIST (the §43 mechanism, one re-scoring path) with the
            # runway's ref dropped.  MEASURED (the registered LEMD capture
            # da8e5d7f): 17 shoulder cells, 541,035 m2, 49.9 % inside the
            # band — cell 15 reaches 914.6 m off 14R/32L's centreline
            # while `runway_crown` / `runway_transverse` price a crown
            # across 30.5 m, so 490 m off-axis they bound nothing and a
            # 0.95 m step between two faces of one "runway" role escaped
            # every DEFECT family (RULINGS 2026-09-15az; lane
            # v2lemdstruct2 r5 §2).
            band = (shoulder_band(
                        sh[0], law,
                        end_cap=rules.corridor.runway_shoulder_band_end_cap)
                    if rules.corridor.runway_shoulder_band else None)
            if band is None:
                shoulders.append((face, sh[0], sh[1],
                                  _ref_for(face, pav_tree, ev)))
                continue
            inside = face.intersection(band)
            outside = face.difference(band)
            # §40 (6) (2) THE SHOULDER STOPS AT A TAXIWAY ENTRANCE (owner
            # RULINGS 2026-10-20o, 20p): a taxiway leaving the runway
            # through this cell is a taxiway, welded to the runway edge —
            # it goes back on the worklist on its own, never as shoulder
            ents = taxiway_entrances(inside, sh[0], taxi_parts, taxi_tree,
                                     rules, inside.area / sh[1])
            if ents:
                inside = inside.difference(unary_union(ents))
                stats["shoulder_taxiway_entrances"] = \
                    stats.get("shoulder_taxiway_entrances", 0) + len(ents)
                stats["shoulder_taxiway_entrance_m2"] = \
                    stats.get("shoulder_taxiway_entrance_m2", 0.0) \
                    + sum(p.area for p in ents)
                for p in ents:
                    queue.append((p, dict(neck_ev, shoulder_beyond_band=1.0,
                                          shoulder_band_of=sh[0].id,
                                          shoulder_entrance_of=sh[0].id)))
            kept = [p for p in polygon_parts(inside)
                    if p.area >= rules.cells.min_area_m2]
            beyond = [p for p in polygon_parts(outside)
                      if p.area >= rules.cells.min_area_m2]
            # a cell that is all taxiway entrance keeps no shoulder, but
            # its entrances are already queued: only its beyond-band rest
            # follows them (never the whole face a second time)
            if kept or ents:
                page = _ref_for(face, pav_tree, ev)
                for p in kept:
                    shoulders.append((p, sh[0], sh[1], page))
                stats["shoulder_band_cuts"] = \
                    stats.get("shoulder_band_cuts", 0) + int(bool(beyond))
                stats["shoulder_band_beyond_m2"] = \
                    stats.get("shoulder_band_beyond_m2", 0.0) \
                    + sum(p.area for p in beyond)
                for p in beyond:
                    queue.append((p, dict(neck_ev, shoulder_beyond_band=1.0,
                                          shoulder_band_of=sh[0].id)))
                continue
            # NOTHING of the cell is inside the band: it was never the
            # runway's at all.  The whole face goes back on the worklist
            # rather than being admitted as a shoulder with no band.
            queue.append((face, dict(neck_ev, shoulder_beyond_band=1.0,
                                     shoulder_band_of=sh[0].id)))
            stats["shoulder_band_refused"] = \
                stats.get("shoulder_band_refused", 0) + 1
            continue
        is_neck = bool(neck_ev and neck_ev.get("neck_cut"))
        src = _source_for(face, cut_tree, cut_ids, cut_polys, src_of)
        if src is not None:
            # A STRIP is the road, a LOT the lot (owner 2026-09-04j): its
            # own face, cut at its boundary, no chain question to ask.
            evid = {"area_m2": face.area, "n_taxi": 0, "kind": src.cls}
            evid.update(src.as_evidence())
            evid.update(neck_ev)       # a §43 piece keeps its mark here too
            role = "service_road"
            if src.cls != "strip":
                # a LOT only on evidence, else the default road (owner
                # 2026-11-26T23:48Z; ``classify/lot_evidence``)
                role, why = unclassified_groundside_role(
                    face, rules, road_reached=True, shape=False,
                    lot_evidence=src.lot_evidence or cars_evidence(
                        cut_polys.get(src.id, face), cars))
                evid.update(why)
                if role != "parking_lot":     # a lot page with no witness
                    evid[DEFAULT_ROAD_KEY] = 1.0
            scored.append((face, role, src.id, None, evid, False))
            continue
        taxi = _touching(face, taxi_tree, taxi_parts, rules)
        truck = _touching(face, truck_tree, truck_parts, rules)
        net = any(c.runway_network for c in taxi)
        ref = _ref_for(face, pav_tree, ev)
        if _apron_named(src_of.get(ref), rules):
            named = _authored(taxi, pav_of.get(ref))
            kind, axis, evid = _kind(face, named, rules)
            evid["apron_named"] = 1.0
            evid["n_taxi_unnamed"] = len(taxi) - len(named)
        else:
            kind, axis, evid = _kind(face, taxi, rules)
        # §40 (2) WITHDRAWN AS A CORRIDOR REFUSAL (#2134, owner Q1
        # 2026-11-17T14:33Z): OSM `aeroway=apron` over only part of a cell
        # is AIRSIDE evidence, never apron — a corridor is refused the taxi
        # family only by a stand on it (#262 below).  The cell's cover is
        # still read: it is an A2 witness for a LOBED cell at a majority
        # (``open_default.apron_witness``).  MEASURED (spec §3): 820 of
        # 3,916 apron cells were §40 (2)'s, 637 of them holding no stand
        # (KBNA ``dsf:pol267``, Taxiway-H, 1.1-1.4 km ribbons at 20-24 %).
        cover = _apron_cover(face, apron_u) if kind == "corridor" else 0.0
        apron_refused = False
        # #262 (owner sim read 2026-10-02, CYXY 60.7085411, -135.0764314): A
        # 1300 STARTUP INSIDE THE CELL REFUSES THE CORRIDOR KIND, the same
        # rung as §40 (2) read on the apt.dat author's own evidence — a
        # startup location is where an aircraft PARKS, and a taxiway has no
        # parking position on it.  The startup is already the first rung of
        # 04u's apron-evidence ladder (``open_default.apron_evidence``) and
        # RULINGS 2026-09-11ac item 7 ("a face whose pavement source carries
        # 1300 STARTUPS ... is airside on evidence"); it was read for the
        # demotion and for apron-vs-service, never against the corridor
        # mean-width rung.  MEASURED (CYXY pav5 cell 66): 'Apron 2' — pav5
        # + pav18 + pav27, 17,096 m2 holding two 1300 'Apron 2' stands —
        # read mean width 33.2 m because taxi A2 / osm:-17 run ALONG its
        # edge for 515 m (§43 (3): "a taxiway can run along an apron
        # edge"), and shipped `cross_connector` under the taxi law.  The
        # whole cell is apron, no route-proximity cut (as §40 (2)).  DRY
        # COLLATERAL on the registered captures: SPJC 0 / HECA 0 corridor
        # cells hold a startup; KCLT 1 (pav165, 3,008 m2, 'FireStation19');
        # CYXY 2 (this one and pav3's 'South ramp' stand).  A boolean rung:
        # no threshold, no literal.
        # #314: THE RUNG HOLDS FOR THE APRON BEYOND A §43 CUT.  The pavement
        # left when an arm is cut out of a startup-refused cell reads `apron`
        # by its own width, so the `corridor` test above never fires on it
        # and the route-proximity cut below was free to re-mint it as a
        # junction (CYXY pav5: 1,555 m2 of the 14,978 m2 remainder; pav3:
        # the whole 5,542 m2 'South ramp').  The parent's refusal travels
        # with the piece (`startup_refused_parent`) and stands wherever the
        # piece still holds a stand of its own.  Only beyond a cut the
        # OWN-WIDTH re-read made (`neck_reread`): the 50 m reading's
        # products are scored exactly as before.
        if not is_neck and _holds_startup(face, start_tree) and (
                kind == "corridor" or neck_ev.get("startup_refused_parent")):
            apron_refused = True
            kind, axis = "apron", None
            evid = dict(evid, kind="apron", startup_refused_corridor=1.0,
                        cell_startups=float(len(start_tree.query(
                            face, predicate="contains"))))
        # §43 (1) THE NECK CUT, at the one place the ladder knows this face
        # is an APRON CANDIDATE.  "An apron cell is CUT at both ends of
        # every neck": a face the ladder already reads as a CORRIDOR is a
        # taxiway end to end and has no apron to end — offering it here cut
        # HECA's parallels into their own bulges for nothing (measured
        # 2026-09-14, arm 1: 37 neck cells, of which the 1,970 m and
        # 1,434 m "necks" were taxiways).  A face already cut at a neck is
        # never re-offered (the pieces carry their mark).
        # ...and "a face already cut at a neck is never re-offered" means
        # exactly that: a §43 PRODUCT (a neck piece or the apron beyond
        # it) carries its own mark and is not re-cut.  Reading it as "any
        # mark at all" cost the owner's own site: LEMD `pav188`'s cell
        # (46,764 m2, the 44.5 m x 570 m band of 17x item 3) reaches this
        # line carrying `shoulder_beyond_band` — it is §40 (5)'s remainder
        # outside 14R/32L's strip — and was therefore never offered the
        # neck pass at all, with or without the amendment (measured, the
        # 17x dry LEMD arm: cell 471 `role=apron kind=apron ref=pav188`
        # BYTE-IDENTICAL on both arms until this line was fixed).
        # #1728 A CORRIDOR'S ROAD ARM IS THE ROAD (owner 2026-10-31, KBWI
        # dsf:pol177): road-wide pavement that leaves the taxi centreline's
        # route territory along a road centreline is cut at its mouth
        # (``neck.road_arms``); the arm piece then takes the #1877 verdict
        # below, the rest is re-scored as the corridor it is
        # A §43 ARM piece the ladder reads as a corridor is offered once
        # too (#1900, RULINGS 2026-11-11d/e: the road leg of a taxiway arm
        # is the road only beside its road); a road-arm product never is
        offered = not neck_ev or (neck_ev.get("neck_cut")
                                  and neck_ev.get("neck_kind") == "arm"
                                  and not neck_ev.get("corridor_road_arm")
                                  and not neck_ev.get("corridor_road_arm_parent"))
        if kind == "corridor" and not apron_refused and offered \
                and road_tree is not None:
            near = [road_lines[int(j)] for j in road_tree.query(face)]
            arms = road_arms(face, [c.line for c in taxi], near, rules) \
                if near else []
            pieces = split_at_necks(face, arms, rules) if arms else []
            if len(pieces) > 1:
                stats["corridor_road_arms"] = \
                    stats.get("corridor_road_arms", 0) + len(arms)
                stats["corridor_road_necks"] = stats.get(
                    "corridor_road_necks", 0) + sum(a.kind == "neck" for a in arms)
                for p, arm in pieces:
                    n = max(arms, key=lambda q: q.polygon.intersection(p).area)
                    queue.append((p, {
                        "neck_cut": 1.0, "neck_kind": n.kind,
                        "neck_width_m": n.width_m, "neck_length_m": n.length_m,
                        "corridor_road_arm": 1.0,
                        **({"neck_road_beside": 1.0} if n.road_beside else {})}
                        if arm else dict(neck_ev, corridor_road_arm_parent=1.0)))
                continue
        already_cut = bool(neck_ev.get("neck_cut")
                           or neck_ev.get("neck_new_apron"))
        if not already_cut and (kind == "apron" or apron_refused):
            pieces = _neck_pieces(face, rules, to_ll, notes, stats,
                                  start_tree, _ladder_taxi,
                                  apron_u if cover >= rules.lot.apron_cover_fraction
                                  else None)
            if pieces:
                if evid.get("startup_refused_corridor"):
                    pieces = [(p, dict(m, startup_refused_parent=1.0)
                               if m.get("neck_reread") else m)
                              for p, m in pieces]
                queue.extend(pieces)
                continue
        if is_neck:
            if kind == "apron":
                # §43 (1): "kinded by the corridor ladder" — the taxi
                # family's evidence-free rung, as the route-proximity and
                # taxi-name rungs use it
                kind, axis = "junction", None
            evid = dict(evid, **neck_ev, kind=kind, neck_apron_cover=cover)
        elif neck_ev:
            evid = dict(evid, **neck_ev)
        if kind == "apron" and not taxi and truck and not _holds_startup(face, start_tree):
            kind = "service"           # a stand (1300) makes it apron, not service territory
        if kind == "service":
            role = "service_junction"
        elif kind == "corridor" and axis is not None:
            role = _subrole(axis, ev, rules)
        elif kind == "junction":
            role = "junction"
        else:
            role = "apron"
        # owner ruling 2026-11-04 (#1877): a §43 ARM no taxi centreline
        # touches, holding no stand, at most `apron.arm_road_max_width_m`
        # wide is the service road it carries.  A NECK (between two aprons)
        # is not an arm: §27 flips a road there straight back to apron
        # (measured HECA pav131, 9.3 m x 896 m2)
        # #1900 (owner RULINGS 2026-11-10l): a corridor's road-wide NECK
        # outside its route territory with a mapped road beside it is the
        # road too, and §27 must not flip it (``airside_edge``)
        # RULINGS 2026-11-11e (1a): a piece a mapped road runs BESIDE is
        # read against the free-road width, not the 12 m cap (`_road_wide`)
        if is_neck and (neck_ev.get("neck_kind") == "arm"
                        or neck_ev.get("corridor_road_arm")) and not taxi \
                and not _holds_startup(face, start_tree) and \
                _road_wide(neck_ev, rules):
            role = "service_road"
            evid = dict(evid, arm_road=1.0)
            stats["arm_roads"] = stats.get("arm_roads", 0) + 1
        letter = None
        if role in TAXI_FAMILY:
            ls = [c.letter for c in taxi if c.letter]
            letter = max(ls, key=_LETTERS.find) if ls else None
        named_src = src_of.get(ref)
        if role in ("apron", "service_junction") and not taxi and named_src is not None \
                and named_src.taxi_name and not _holds_startup(face, start_tree):
            # THE TAXI-NAME RULE (04z-1): the author's word stands in for
            # the centreline the page lacks — junction, at the letter of the
            # nearest through-route within the proximity band (else the
            # default cap), whole face, no proximity split
            role = "junction"
            letter, n_serving = _junction_letter(face, taxi, through, rules)
            evid = dict(evid, kind="junction", taxi_name=named_src.taxi_name,
                        taxi_name_designator=named_src.taxi_designator or "-",
                        letter_chains=float(n_serving))
            stats["taxi_named"] = stats.get("taxi_named", 0) + 1
        # A FACE ROAD-WIDE THROUGHOUT IS A SERVICE ROAD (owner sim read
        # 2026-11-04, HECA dsf:objpav1, 30.1072,31.4204: "a service road
        # (which should be obvious from width alone)"): the ladder read it
        # apron only because a taxi centreline crosses it, and no width
        # rung looked at it — it has no wide lobe for §43 to cut and no
        # stand.  Where taxi routes cross it the proximity cut below
        # still mints their junctions; the rest is the road.  Only where
        # it would STAY apron on evidence: pavement with none goes on to
        # §110's lot-or-ribbon verdict as before (a one-aisle car park is
        # 16 m wide and is a lot, not a road).
        rest = "apron"
        # #2324: a HELICOPTER APRON (its page fronts a helipad) is a row of
        # stands one pad wide — road-wide by shape, never the road
        road_w = (narrow_road(face, rules) if role == "apron" and not apron_refused
                  and not is_neck and not _holds_startup(face, start_tree)
                  and not getattr(src_of.get(ref), "helipads", 0)
                  and apron_witness(face, src_of.get(ref), evid, start_tree,
                                    _apron_cover(face, apron_u), rules)[0] is not None
                  else None)
        if road_w is not None:
            rest = "service_road"
            evid = dict(evid, narrow_road=1.0, narrow_road_width_m=road_w)
            stats["narrow_roads"] = stats.get("narrow_roads", 0) + 1
        if role == "apron" and prox is not None and not apron_refused:
            # THE ROUTE-PROXIMITY CUT (user 2026-07-06), after scoring as
            # v1 applies it, BOUNDED BY THE ROUTE TERRITORY (owner ruling
            # RULINGS 2026-09-05x, spec relaxation-without-certificate
            # §6): of the part of an apron within the contour only the
            # crossing routes' corridors (half-width ``junction.route_
            # territory_half_width_m``) and the tight pockets at their
            # intersections (``junction.max_area_m2``) are maneuvering
            # surface (junction); every remaining part keeps the apron
            # law.  Measured HECA pav132: the whole 50 m contour made a
            # 214,262 m² junction cell whose plane-gradient rows were the
            # certificate.  The junction INHERITS THE CODE LETTER of the
            # taxi chain(s) it serves (RULINGS 2026-09-04q-2; measured
            # CYXY junction 103: letter-less at 1.5 % over 222 m while
            # taxiway G is 1202 code A at 3 %).
            territory, near_area, remainder_area = _route_territory(
                face, prox, corridors, rules)
            tfrac = territory.area / near_area if near_area > 0 else 0.0
            tev = dict(evid, territory_frac=tfrac, apron_remainder_m2=remainder_area)
            # Snap-round the cut on the slice's own grid: a corridor piece
            # and a runway-band piece meeting along one edge leave a ring
            # pinched at a zero-width spike (CYXY pav9: two lobes joined by
            # a spike, one lobe lost to the weld) — set_precision splits
            # such a ring into its parts.
            grid = rules.cells.snap_grid_m
            for part in polygon_parts(shapely.set_precision(face.intersection(territory), grid)):
                if part.area >= rules.cells.min_area_m2:
                    jl, n_serving = _junction_letter(part, taxi, through, rules)
                    scored.append((part, "junction", ref, jl,
                                   dict(tev, near_route=1.0,
                                        letter_chains=float(n_serving)), net))
            for part in polygon_parts(shapely.set_precision(face.difference(territory), grid)):
                if part.area >= rules.cells.min_area_m2:
                    scored.append((part, rest, ref, None,
                                   dict(tev, near_route=0.0), net))
            continue
        if role == "junction" and is_neck and prox is not None:
            # owner sim read 2026-11-19 (ELLX pav47): a neck's road leg
            # beyond its taxi routes' territory is the road (``neck_road``)
            territory = _route_territory(face, prox, corridors, rules)[0]
            keep, roads = road_beyond_routes(
                face, territory, rules, lambda p: _holds_startup(p, start_tree))
            if roads:
                stats["neck_roads"] = stats.get("neck_roads", 0) + len(roads)
                for part, w in roads:
                    scored.append((part, "service_road", ref, None,
                                   dict(evid, neck_road=1.0, narrow_road_width_m=w), net))
                for part in polygon_parts(keep):
                    if part.area >= rules.cells.min_area_m2:
                        scored.append((part, role, ref, letter, evid, net))
                continue
        scored.append((face, rest if role == "apron" else role, ref, letter, evid, net))

    laps.section("throats")
    # ── RULINGS 2026-11-30i: the route through a startup-refused apron is
    # taxiway up to the stands (``classify/throat``)
    ids = {c.id for c in _through_routes(ev, rules)}
    stats.update(split_throats(
        scored, TAXI_FAMILY,
        lambda f: [c for c in _ladder_taxi(f) if c.id in ids],   # 03j: never a stand lane
        [p for _rw, p in ev.runway_polys], ev.pavement_union, start_tree, law, rules))

    laps.section("groundside")
    # ── groundside: the runway touch-chain ─────────────────────────
    demoted = _groundside(scored, ev, rules)
    stats["groundside_demoted"] = len(demoted)
    if demoted and not ev.terminal_present:
        notes.append("no terminal: landside demotion skipped (user 2026-06-11)")
    road_ev = _road_evidence(scored, ev, rules)
    stats["demoted_lots"] = 0
    # #2134 WHAT MAY BE AN APRON: the witness of every face scored apron,
    # read once, and the gate's verdict over the whole slice
    wit = {i: apron_witness(f, src_of.get(r), e, start_tree, _apron_cover(f, apron_u), rules)
           for i, (f, role, r, _l, e, _n) in enumerate(scored) if role == "apron"}
    gate = _apron_gate(scored, wit, ev, cells, src_of, taxi_tree, taxi_parts, through,
                       law, rules)
    stats.update(_gate_stats(gate))
    final: list[list] = []
    for i, (face, role, ref, letter, evid, _net) in enumerate(scored):
        # THE DEMOTION YIELDS TO APRON EVIDENCE (owner RULINGS 2026-09-11ac
        # item 7).  The touch-chain is a CONNECTIVITY test and nothing
        # more: a face whose pavement source carries 1300 STARTUPS, a taxi
        # centreline, an apron name or OSM `aeroway=apron` is airside on
        # evidence, and a 0.05 m gap in the slice cannot outrank that.
        # MEASURED at LEMD: `pav171` (the owner's shapeID 75, apron by the
        # slice's own reading) holds FIVE startups — 1300 aircraft parking
        # positions 70-74 — and shipped `parking_lot`, groundside, because
        # its face chains to no runway.  The ladder is `open_default`'s
        # OWN (04u), imported, never re-spelled here.
        if i in demoted and ev.terminal_present and role in ("apron", *TAXI_FAMILY) \
                and (wit[i] if i in wit else apron_witness(
                    face, src_of.get(ref), evid, start_tree, _apron_cover(face, apron_u),
                    rules))[0] is None:
            # landside: §110's unclassified verdict (owner remark RULINGS
            # 2026-09-30b, issue #110) — a road RIBBON by its proportions,
            # else a parking LOT.  ONE derivation with the 04u open default
            # below (``open_default.unclassified_groundside_role``), which
            # this branch used to re-spell: the two-way "a lot when a road
            # reaches it, else the paved island it always was" shipped
            # ``groundside_pavement`` — a role with no plate law of its own
            # — for every landside face no road happened to touch.  The
            # 04z-1 taxi-name veto rides into it as ``taxi_named``.
            role, _why = unclassified_groundside_role(
                face, rules, road_reached=i in road_ev,
                taxi_named=bool(evid.get("taxi_name")),
                lot_evidence=cars_evidence(face, cars))
            evid = dict(evid, demoted=1.0, **_why)
            stats["demoted_lots"] += int(role == "parking_lot")
            letter = None
        elif role == "apron":
            # RULINGS 2026-09-04u: open pavement is never apron by default;
            # #2134: apron only on a STRONG witness (``apron_gate``), with or
            # without a terminal (the landside DEMOTION above stays skipped
            # without one, user 2026-06-11; the witness is no demotion)
            g = gate[i]
            evid = dict(evid, **g.evidence)
            if g.role is None:
                role, evid = open_pavement_role(face, i in road_ev, rules, evid,
                                                str(g.evidence.get("apron_witness")),
                                                cars_evidence(face, cars))
                stats["open_defaulted"] = stats.get("open_defaulted", 0) + 1
            else:
                role = g.role
                letter = g.letter if role == "junction" else None
                if role == "junction":
                    evid = dict(evid, kind="junction")
        final.append([role, ref, face, letter, evid, str(evid.get("kind", ""))])

    laps.section("service roads")
    # ── service roads outside pavement ─────────────────────────────
    corridors = []
    for c in ev.truck_chains:
        corridors.append(c.line.buffer(rules.service.road_width_m / 2,
                                       cap_style="flat", join_style="mitre"))
    if corridors:
        road = unary_union(corridors)
        # §47 addendum (owner RULINGS 2026-09-27a (8), issue #8): a wall
        # along the road edge RETAINS it — the road's graded strip
        # extends to the wall's face and on to its end
        from . import retaining_wall as _rw
        lane_m = float(rules.service.retaining_wall_reach_m)
        _rpieces = _rw.retaining_pieces(airport, road, lane_m, rules.service)
        road = unary_union([road, _rw.road_extension(
            _rpieces, road, lane_m, tuple(getattr(airport, "retaining_walls", ()) or ()))])
        stats.update({f"retaining_{k}": v for k, v in _rw.STATS.items()})
        road = road.difference(ev.pavement_union)
        if not ev.pad_union.is_empty:
            road = road.difference(ev.pad_union)
        if not ev.runway_union.is_empty:
            road = road.difference(ev.runway_union)
        for i, part in enumerate(polygon_parts(road)):
            if part.area >= rules.cells.min_area_m2:
                # a corridor face joins the §27 pass with the rest: the
                # free-road ruling does not care which side of the
                # pavement union the road was cut from
                final.append(["service_road", f"route{i}", part, None, {},
                              "service_road"])

    laps.section("runway shoulders")
    # ── §40 (1): the shoulders JOIN THE RUNWAY BODY ────────────────
    # Added as runway cells (the runway's ref, code number and code
    # letter) BEFORE the §27 pass, so a lot beside a shoulder reads it as
    # the airside pavement it is.  They never passed through `scored`:
    # no corridor ladder, no touch-chain demotion, no open default.
    # the runway ring lengths, for the census's own `shoulder_wrap`
    wrap_of = {rw.id: poly.exterior.length for rw, poly in ev.runway_polys}
    stats["runway_shoulders"] = len(shoulders)
    stats["runway_shoulder_m2"] = sum(f.area for f, _rw, _s, _p in shoulders)
    for face, rw, shared, page in shoulders:
        add("runway", rw.id, face, "runway_shoulder", rw.code_number,
            rw.code_letter,
            {"area_m2": face.area, "kind": "runway_shoulder",
             "shoulder_of": rw.id, "shoulder_shared_m": shared,
             "shoulder_depth_m": face.area / shared if shared > 0 else 0.0,
             "shoulder_wrap": wrap_of.get(rw.id, 0.0) and shared / wrap_of[rw.id],
             # §40 (5): this face is the BAND part of the admitted cell —
             # `shoulder_shared_m` / `_depth_m` / `_wrap` are the CELL's
             # §40 (1) evidence (what admitted it), `shoulder_band_m2` the
             # piece's own area inside the runway's graded strip
             "shoulder_band_m2": face.area,
             "shoulder_source": page or "-"})
        notes.append(f"runway shoulder: {face.area:,.0f} m2 sharing "
                     f"{shared:,.1f} m with runway {rw.id} (§40 (1))")

    laps.section("taxi shoulders")
    # ── RULINGS 2026-11-10m: a strip along a taxiway is its SHOULDER ──
    # one shape with the taxiway, stopping at every junction — before §27,
    # so the strip is never flipped on its own (``taxi_shoulder``)
    from .taxi_shoulder import join_taxi_shoulders
    stats.update(join_taxi_shoulders(
        final, TAXI_FAMILY, [ln for ln, _c in taxi_parts], rules,
        lambda f: _holds_startup(f, start_tree), road_lines))
    # #2134: what the shoulder join did not take of the gate's taxi-touched
    # faces is taxi family (``apron_gate.settle``)
    from .apron_gate import settle as _settle_gate
    stats["apron_gate_taxi_settled"] = _settle_gate(final)

    laps.section("airside edge")
    # ── §27: an airside edge makes a lot (and a road) airside ──────
    # (a contact across a unit's own storey is none, owner answer 47 #1099:
    # the lot is cut back along it, ``storey_edge``)
    # (and airside never crosses a fence, RULINGS 2026-11-13s (2))
    from .airside_edge import EDGE_CANDIDATES
    from .fence_division import (
        airside_both_sides,
        born_airside_pages,
        fence_band,
        fence_lines,
        rejoin_unsplit,
        split_at_fences,
    )
    from .storey_edge import arm_storeys, knife_storeys, storey_band
    fences = fence_lines(airport, rules)
    fence_cut = split_at_fences(final, fences, EDGE_CANDIDATES, rules,
                                born_airside_pages(final, law))
    band, storey_cuts = storey_band(airport, law, cells, final, rules.service), {}
    # #2113: the gates' stands on the gap sheets are airside contact
    from .gap_stands import stand_ground
    stands = stand_ground(airport, [f[2] for f in final] + [p for _r, p in ev.pads],
                          start_tree, rules.cells.min_area_m2)
    stats["gap_stand_parts"] = len(stands)
    access_cuts: dict = {}    # 12-02b: the lots §27 sliced at the aircraft's reach
    stats["airside_edge_lots"], stats["airside_edge_rounds"] = \
        airside_edge_flip(final, cells, law, rules, [c.line for c in ev.truck_chains],
                          storey=band, storey_cuts=storey_cuts,
                          to_xy=None if airport.frame is None else airport.frame.entry(),
                          fences=fence_band(fences, rules), stands=stands,
                          access_cuts=access_cuts)
    stats["storey_lots"] = knife_storeys(final, storey_cuts, law,
                                         rules.cells.min_area_m2, band)
    # RULINGS 2026-11-13aa (1): a pad under an upper storey keeps its road
    upper = arm_storeys(final, cells, ev.pads, airport, law, rules.cells.min_area_m2)
    stats["fence_split_faces"] = rejoin_unsplit(final, fence_cut, {**storey_cuts, **access_cuts})
    laps.section("reachability")
    # ── 19ag: pavement aircraft cannot reach is groundside (#808) ───
    from .reachability import unreachable_aprons
    stats.update(unreachable_aprons(final, [p for _rw, p in ev.runway_polys], law,
                                    rules, [s.xy for s in airport.startups],
                                    helipads=helipad_rings(airport), slice_beyond=True,
                                    fixed=[(Polygon(c.ring, c.holes), c.role) for c in cells
                                           if c.side == "airside" and c.role != "building"],
                                    letters=[c.code_letter for c in cells
                                             if c.role in TAXI_FAMILY]))
    # ── the taxiway letter where the 1202 route states none: the chains
    # were lettered by their pavement width (``build_evidence``); a face no
    # lettered chain reaches takes its lettered neighbours' (master
    # 2026-10-16, regL3 round 2)
    from .taxi_letter import letter_faces_by_neighbour
    stats.update({f"taxi_chains_{k}": v for k, v in ev.taxi_letter_sources.items()})
    stats.update({f"taxi_faces_{k}": v for k, v in
                  letter_faces_by_neighbour(final, TAXI_FAMILY).items()})
    for role, ref, face, letter, evid, kind in final:
        add(role, ref, face, kind, None, letter, evid)

    laps.section("pads")
    # ── pads ───────────────────────────────────────────────────────
    for ref, poly in ev.pads:
        add("building", ref, poly, "building", evidence=upper.get(ref))
    stats["pads_dropped"] = ev.dropped_pads
    # owner RULINGS 2026-09-10ag: the pads a SKIRT made unnecessary
    stats["pads_skirted"] = len(ev.skirted_pads)
    notes.extend(ev.skirted_pads)
    laps.section("road faces")
    # ── THE ROAD-FACE MINT, WIDENED: every mapped road in the patch ──
    # (owner RULINGS 2026-09-30b Q-100b, spec-author 30e (1)-(3), (6);
    # issue #100).  Minted AFTER §27 and the pads, so no ribbon is read by
    # the airside-edge flip (a ribbon is never airside) and every face
    # already standing — pavement, runway, shoulder, pad — keeps its
    # ground: the ribbon is what is left of the road's corridor.
    # AFTER the pad set-back (lane roadweld100, measured HECA): a ribbon
    # beside a pad armed that pad's knife, whose mitred corner then cut two
    # EXISTING groundside cells (pav57, dsf:objpav405) — a ribbon changing
    # the cells pass A nodes.  The ribbon takes the same set-back itself.
    # RULINGS 2026-11-25g: a held two-floor unit's landside face is a wall
    from .frontage_wall import frontage_walls
    walls = frontage_walls(airport, law, cells)
    stats["frontage_walls"] = len(walls)
    cells, n_cut = _cut_back_groundside(cells, law, rules, airport, walls=walls)
    stats["mixed_pad_cutbacks"] = n_cut
    stats["pad_rim_welds"] = sum(1 for c in cells if c.evidence.get(WELD_KEY))
    # §52 (RULINGS 2026-10-04d (3)): the facade strips and lots — after §27
    # (never airside) and the set-back, BEFORE the ribbons (a mapped road
    # inside a facade lot is the lot)
    laps.section("facade mint")
    from .facade_mint import mint_facade_cells
    stats.update(mint_facade_cells(airport, cells, law, rules, add))
    laps.section("ribbons")
    from .ribbon_mint import (mint_osm_ribbons, mint_pad_roads,   # lazy: it imports this module
                              mint_reach_ribbons)
    first: dict = {}
    n_rib, m_rib = mint_osm_ribbons(airport, ev, cells, law, rules, add, first)
    # §53 (RULINGS 2026-10-04o (a)): the gap pieces — after the patch's
    # ribbons, so every pavement the engine already knows keeps its ground
    laps.section("gap pieces")
    from .gap_mint import mint_gap_pieces
    stats.update(mint_gap_pieces(airport, ev, cells, law, rules, add, notes))
    # THE ROAD REACH (RULINGS 2026-10-22g): after the gap pieces, so it re-cuts
    # no gap-apron part (stage-1 airside) and no piece the envelope minted
    n_reach, m_reach = mint_reach_ribbons(airport, ev, cells, law, rules, add, first)
    n_rib, m_rib = n_rib + n_reach, m_rib + m_reach
    # THE PAD ROADS, LAST (issue #609; owner RULINGS 2026-10-13a (1), 13d):
    # nothing standing is overlapped or re-cut by them.  Each is read by
    # THE ONE TOUCH WITNESS (09j (2)): a mapped road reaching a pad in
    # source is welded to its rim like a lot or a 1206 corridor, a gap
    # leaves it as drawn; never held off as a hillside terrace (13a (3)
    # "Ramp it").  Read on the pad roads ONLY — no standing cell is cut
    # twice (roadweld100's measured hazard: a pad's knife re-armed cut two
    # existing groundside cells).
    n_before = len(cells)
    n_pad, m_pad = mint_pad_roads(airport, ev, cells, law, rules, add, first)
    # THE FRONTAGE ROADS (issue #2057): a road serving a pad's frontage
    # across its unmapped kerbside is a pad road too, kerbside and all —
    # after the pad roads, read by the same touch witness below
    laps.section("frontage roads")
    from .frontage_road import mint_frontage_roads
    stats.update(mint_frontage_roads(airport, cells, law, rules, add))
    stats["osm_ribbons"] = n_rib + n_pad
    stats["osm_ribbon_m2"] = m_rib + m_pad
    stats["pad_roads"] = n_pad
    # (the reach's pad roads, RULINGS 2026-10-22g, were minted with the
    # ribbons, before ``n_before``: they are read by the witness as well)
    cells, n_cut_rib = _cut_back_groundside(
        cells, law, rules, airport, hold=False, walls=walls,
        only=[i for i, c in enumerate(cells) if i >= n_before or c.evidence.get("pad_road")])
    stats["mixed_pad_cutbacks"] += n_cut_rib
    stats["ribbon_pad_welds"] = sum(1 for c in cells[n_before:]
                                    if c.evidence.get(WELD_KEY))
    # §40 (6) (1) THE APT.DAT SHOULDER, LAST (owner RULINGS 2026-10-20n):
    # the runway's graded band reads the row-100 shoulder width as its
    # shoulder where no pavement already covers it — minted after every
    # cell is standing, so it fills only unpaved ground (20o, 20p)
    stats.update(mint_apt_shoulders(airport, cells, law, rules, add,
                                    SHOULDER_KIND))
    stats["taxi_chains"] = len(ev.taxi_chains)
    stats["truck_chains"] = len(ev.truck_chains)
    stats["terminal_present"] = float(ev.terminal_present)

    laps.section("wall cutback")
    # Q269 (a) (issue #1633, RULINGS 2026-10-28t): EVERY road-family cell
    # is CUT BACK at a retaining wall's faces, here, once — the footprint
    # and the far side are never its (``classify/wall_cutback``)
    from ..law.tables import road_family_roles
    from ..airport.walled_plate import body_plan
    from .wall_cutback import cut_lines_at_walls, cut_roads_at_walls
    _walls = tuple(getattr(airport, "retaining_walls", ()) or ())
    cells, _wstats = cut_roads_at_walls(cells, frozenset(road_family_roles(law)),
                                        _walls, rules.cells.min_area_m2,
                                        snap_margin_m(law), body_plan(airport))
    stats.update(_wstats)
    # #2054 round 2 (R2): a road or lot at a retaining wall's foot takes the
    # ground to the wall's lower face (``classify/edge_line_mint``)
    from .edge_line_mint import grow_feet_to_walls
    stats.update(grow_feet_to_walls(airport, cells, law, rules))
    # #2054: a pack line facade standing on a paved edge where the ground
    # falls away marks that pavement's TRUE edge — the ground out to it is
    # a late strip at the host's level (``classify/edge_line_mint``)
    laps.section("edge strips")
    from .edge_line_mint import mint_edge_strips
    stats.update(mint_edge_strips(airport, cells, law, rules, add))
    # spec 2068 A2 F2: a unit's fence round its upper pad encloses the
    # fence-foot plane's ground — late cells beside the edge strips
    laps.section("fence yards")
    from .fence_yard import mint_fence_yards
    stats.update(mint_fence_yards(airport, cells, law, rules, add))
    # owner RULINGS 2026-11-16p (#2114): parked cars on ground no cell holds
    # mark a lot, LAST — it takes only free ground, off every pad's set-back
    laps.section("car lots")
    from .car_lot import mint_car_lots
    stats.update(mint_car_lots(airport, cells, law, rules, add))
    # #1697 THE HAND-SET ROLES, LAST: a pavement the user classified in the
    # patch editor is that role in every pavement cell of it — a user edit
    # no verdict above overrides (RULINGS 2026-10-15d; ``airport/user_roles``)
    _hand = getattr(airport, "role_overrides", ()) or ()
    if _hand:
        from ..airport.user_roles import apply as _user_roles
        cells, stats["user_roles"] = _user_roles(cells, _hand, lambda r: role_side(law, r))
    # RULINGS 2026-11-13s (2): airside on BOTH sides of a fence is a defect
    _fd = airside_both_sides(cells, fences, law, rules)
    notes.extend(f"fence {f} airside on both sides at ({x}, {y})"
                 for f, x, y in _fd.pop("fence_airside_both_sites"))
    stats.update(_fd)
    # #2188: a pad below the airside it touches is a HELD terrace, cut back
    # LAST, so every cell above was read against the pad as drawn and the
    # strip it yields is bare ground (``classify/pad_sunk``)
    laps.section("sunk pads")
    from .pad_sunk import hold_sunk_cells
    cells, stats["pads_sunk_held"] = hold_sunk_cells(cells, airport, law, rules.cells.min_area_m2)
    laps.section("cut lines")
    cut: list[CutLine] = []
    for ln, c in taxi_parts:
        cut.append(CutLine("taxi_centerline", f"taxi{c.id}", tuple(ln.coords),
                           c.letter))
    for ln, c in truck_parts:
        cut.append(CutLine("road_centerline", f"route{c.id}", tuple(ln.coords)))
    strips = [cut_polys[i] for i in cut_ids
              if src_of[i].cls == "strip" and not src_of[i].network_strip]
    if strips:                                     # the road axis inside each strip
        strip_u = unary_union(strips)
        for c in ev.truck_chains + ev.road_chains:
            for ln in line_parts(c.line.intersection(strip_u)):
                cut.append(CutLine("road_centerline", f"route{c.id}", tuple(ln.coords)))
    # A NETWORK STRIP'S STATIONS ARE ITS NETWORK WAY (spec fill-step-at-road-
    # kerb §3): the page re-kinded by the way running through it reads that
    # way as its axis, the same authority as the way's ribbon beyond the
    # page's end — never the service-road evidence beside it, which stepped
    # against the ribbon (CYXY ``pav4`` / ``small_roads:-1071#1``)
    net = [cut_polys[i] for i in cut_ids if src_of[i].network_strip]
    if net:
        net_u = unary_union(net)
        for w, line in network_ways(airport, rules):
            for ln in line_parts(line.intersection(net_u)):
                cut.append(CutLine("road_centerline", f"net{w.id}", tuple(ln.coords)))
    for c in ev.truck_chains:                      # the corridor spine outside pavement
        outside = c.line.difference(ev.pavement_union)
        for ln in line_parts(outside):
            cut.append(CutLine("road_centerline", f"route{c.id}", tuple(ln.coords)))
    # ...and so is every road centreline: each part is its own breakline
    cut, _lstats = cut_lines_at_walls(cut, _walls)
    stats.update(_lstats)
    base = None
    if ev.base_pads is not None:
        n0 = len(cells)
        base = tuple(Cell(n0 + k, "building", ref, tuple(g.exterior.coords)[:-1],
                          tuple(tuple(h.coords)[:-1] for h in g.interiors),
                          None, None, role_side(law, "building"), "building", {})
                     for k, (ref, g) in enumerate(ev.base_pads))
    return Classification(tuple(cells), tuple(cut), stats, tuple(notes),
                          sources=tuple(sources), base_pads=base,
                          jetway_ground=tuple(tuple(g.exterior.coords)[:-1]
                                              for g in ev.jetway_ground))


def is_osm_ribbon(cell_or_region) -> bool:
    """A face the widened road-face mint made from a MAPPED road (30e) —
    read off its ref, the one mark every stage carries (``Cell`` and
    ``planar.overlay.Region`` alike)."""
    return getattr(cell_or_region, "role", "") == "service_road" and \
        is_osm_ribbon_ref(getattr(cell_or_region, "ref", ""))


def is_late_cell(cell_or_region) -> bool:
    """A cell that JOINS THE FINISHED MAP (``planar/ribbons`` pass C) and is
    absent from the stage-1 map: a mapped-road ribbon, a §52 facade cell or
    a §53 gap piece (``model.planar.is_late_ref``)."""
    return is_late_ref(getattr(cell_or_region, "ref", ""))


def is_pad_road_cell(cell) -> bool:
    """A PAD ROAD's cell (issue #609): a mapped-road ribbon admitted for a
    pad, evidence ``pad_road`` — a last-stage cell, solved after the gap
    pieces against their levels."""
    return bool((getattr(cell, "evidence", None) or {}).get("pad_road"))


def _mouth_ll(mouth, to_ll) -> str:
    """One §43 mouth CUT LINE as ``lat,lon -> lat,lon`` (the owner's own
    notation for the two cut lines he drew at HECA shape 344)."""
    (ax, ay), (bx, by) = mouth
    return "%.7f,%.7f -> %.7f,%.7f" % (*to_ll(ax, ay), *to_ll(bx, by))


def _neck_pieces(face: Polygon, rules: Rules, to_ll, notes: list[str],
                 stats: dict, start_tree: STRtree | None = None,
                 taxi_of=None, cover=None) -> list[tuple[Polygon, dict]]:
    """§43 AN APRON ENDS AT ITS MOUTH (owner RULINGS 2026-09-14c item 2):
    ``face`` cut at the mouths of its NECKS (``classify/neck.py``), as
    ``(polygon, mark)`` pairs for the scorer's worklist — empty where the
    face holds no neck (the overwhelming majority; nothing is re-scored).

    ``mark`` carries ``neck_cut`` for the neck itself and
    ``neck_new_apron`` for the pavement beyond it — §43 (1)'s two halves,
    both ``explain.REKIND_MARKS`` rows, so the dry role census names every
    cut with its width, its length and its mouths.

    §43 (3), WHAT DOES NOT CUT, is enforced by the CALLER, at the one site
    that knows: a road STRIP / parking LOT face and a §40 (1) runway
    shoulder never reach this line (they left the ladder earlier), and a
    face the ladder reads as a CORRIDOR is not offered — "roads joining
    two lots do not cut", and a taxiway is not an apron that ends.  "A
    taxiway running ALONG an apron edge does not cut" needs no rule at
    all: such pavement never narrows, so ``necks_of`` finds nothing.

    ``cover`` (#1696) is the mapped apron where §40 (2) refused this face
    the corridor kind on it: a face with no width cut is read once more
    for arms leaving the covered pavement (``neck.cover_arms``), gated as
    the #314 re-read (taxi evidence, no startup)."""
    necks = necks_of(face, rules)
    if not necks and cover is not None:
        necks = cover_arms(face, cover, rules)
        stats["apron_cover_arms"] = stats.get("apron_cover_arms", 0) + len(necks)
    # #262 / #314: A NARROW STRETCH THAT HOLDS A 1300 STARTUP IS NOT CUT.
    # "A startup location is where an aircraft PARKS, and a taxiway has no
    # parking position on it" — the same rung that refuses the corridor
    # kind refuses the cut that would mint one.  MEASURED (CYXY pav3,
    # 'South ramp'): the stand sits on a 7.4 m x 189 m arm of the cell.
    # RE-READ ARMS ONLY (master ruling on the lane, 2026-10-03): a cut the
    # 50 m reading makes behaves exactly as before — HECA's Remote Stand
    # bays and KCLT's 'FireStation19' arm stay cut.
    held = [n for n in necks
            if n.reread and _holds_startup(n.polygon, start_tree)]
    if held:
        stats["neck_startup_refused"] = \
            stats.get("neck_startup_refused", 0) + len(held)
        necks = [n for n in necks if n not in held]
    # A RE-READ ARM BECOMES TAXIWAY ONLY ON TAXI EVIDENCE (master ruling on
    # the lane, 2026-10-03): a taxi centreline runs along it — `taxi_of`,
    # THE LADDER'S OWN READING of the arm (`_touching`: `cells.min_shared_m`
    # within `cells.on_tol_m`; on an apron-named source only an AUTHORED
    # taxiway, 03j — a stand lane is not taxi evidence).  No new number.
    # MEASURED without it: 8 own-width cuts at SPJC / KCLT / HECA no
    # centreline touches (service lanes and pockets of an apron), and HECA's
    # runway moved 0.49 m beside three of them (dsf:objpav115).
    bare = [n for n in necks if n.reread
            and not (taxi_of is not None and taxi_of(n.polygon))]
    if bare:
        stats["neck_reread_no_centreline"] = \
            stats.get("neck_reread_no_centreline", 0) + len(bare)
        necks = [n for n in necks if n not in bare]
    if not necks:
        return []
    pieces = split_at_necks(face, necks, rules)
    if len(pieces) < 2:
        return []
    mouths = " | ".join(_mouth_ll(m, to_ll) for n in necks
                        for m in n.mouth_lines)
    for n in necks:
        stats["apron_necks"] = stats.get("apron_necks", 0) + 1
        rp = n.polygon.representative_point()
        lat, lon = to_ll(rp.x, rp.y)
        notes.append(
            f"§43 {n.kind} cut: {n.area_m2:,.0f} m2, local width <= "
            f"{rules.corridor.max_width_m:g} m over {n.length_m:,.1f} m "
            f"(mean {n.width_m:,.1f} m, aspect {n.aspect:,.1f}, mouth "
            f"factor {n.mouth_factor:,.2f}), {n.n_lobes} mouths at "
            + " | ".join(_mouth_ll(m, to_ll) for m in n.mouth_lines)
            + f"; neck at {lat:.7f},{lon:.7f}"
            + (f" ({n.curved_mouths} curved)" if n.curved_mouths else ""))
    out: list[tuple[Polygon, dict]] = []
    for poly, is_neck in pieces:
        if not is_neck:
            mark = {"neck_new_apron": 1.0, "neck_mouths": mouths}
            if any(n.reread for n in necks):
                mark["neck_reread"] = 1.0
            out.append((poly, mark))
            continue
        # THIS piece's OWN neck (a face may hold several): the census has
        # to name each cut with the width and length ITS rule read, never
        # an aggregate over the parent face
        n = max(necks, key=lambda q: q.polygon.intersection(poly).area)
        out.append((poly, {
            "neck_cut": 1.0, "neck_length_m": n.length_m,
            "neck_width_m": n.width_m, "neck_area_m2": n.area_m2,
            "neck_lobes": float(n.n_lobes), "neck_kind": n.kind,
            "neck_aspect": n.aspect, "neck_mouth_factor": n.mouth_factor,
            "neck_mouths": " | ".join(_mouth_ll(m, to_ll)
                                      for m in n.mouth_lines)}))
    return out


def _source_for(face: Polygon, tree: STRtree | None, ids: list[str],
                polys: _t.Mapping[str, Polygon], src_of) -> SourceRecord | None:
    """The strip/lot source polygon this face lies in (>= half its area)."""
    if tree is None:
        return None
    best, best_a = None, 0.0
    for j in tree.query(face, predicate="intersects"):
        sid = ids[int(j)]
        a = polys[sid].intersection(face).area
        if a > best_a:
            best, best_a = src_of[sid], a
    return best if best is not None and best_a >= 0.5 * face.area else None


def _road_evidence(scored, ev: Evidence, rules: Rules, *,
                   touch_tol_m: float | None = None,
                   touch_roles: _t.Collection[str] = ("service_road", "parking_lot")
                   ) -> set[int]:
    """Indices of scored faces a road reaches: a road/route centreline
    within ``on_tol_m``, or a ``touch_roles`` face touching within
    ``touch_tol_m`` (``groundside.touch_tol_m`` unless given).  The two
    keywords are §59 (1)'s: a gap piece stands ``gap_mint.standoff_m`` off
    every road face, and is read against the whole road family."""
    tol = rules.cells.on_tol_m
    touch = rules.groundside.touch_tol_m if touch_tol_m is None else float(touch_tol_m)
    roads = [c.line for c in ev.truck_chains + ev.road_chains]
    road_tree = STRtree(roads) if roads else None
    rl = [(i, s[0]) for i, s in enumerate(scored) if s[1] in touch_roles]
    rl_tree = STRtree([p for _i, p in rl]) if rl else None
    out: set[int] = set()
    for i, s in enumerate(scored):
        face = s[0]
        if road_tree is not None and any(
                roads[int(j)].distance(face) <= tol
                for j in road_tree.query(face.buffer(tol), predicate="intersects")):
            out.add(i)
            continue
        if rl_tree is not None and any(
                rl[int(j)][1].distance(face) <= touch
                for j in rl_tree.query(face.buffer(touch), predicate="intersects")):
            out.add(i)
    return out


# ── mixed pads ───────────────────────────────────────────────────────────

def _cut_back_groundside(cells: list[Cell], law: Law, rules: Rules,
                         airport: Airport | None = None,
                         only: _t.Iterable[int] | None = None,
                         hold: bool = True,
                         walls: _t.Mapping[str, _t.Any] | None = None
                         ) -> tuple[list[Cell], int]:
    """THE PAD'S GROUNDSIDE EDGE (owner RULINGS 2026-10-09j, spec §63;
    before it the pad set-back of 2026-09-01g/i and 2026-09-04u).  Each
    groundside pavement cell is read against every pad beside it AS DRAWN
    (``classify/pad_touch``, Rule T) and the pair is one of three things:

    * TOUCHING (an overlap, a shared boundary, a gap the identity grid
      cannot hold) — WELDED (Rule W): the cell is clipped at the pad's
      footprint, so the two share the rim and every vertex of it is the
      pad's.  The pad is senior; the road or lot comes to it.
    * TOUCHING ACROSS A HILLSIDE (§28 (6), RULINGS 2026-09-13o/13p,
      2026-10-09f — ``pad_touch.dem_step_m`` over ``[design]
      frontage_step_max_m``) — HELD: the set-back knife
      (``structures.building_pad.groundside_cutback_m`` + the snap margin)
      stands, the two never share a vertex and the step in the stand-off
      is the declared terrace.  CYXY (04u): lot 87 welded to building9's
      pad (694.77) was pulled down with it while it spans 694.77-702.17.
    * GAPPED — left as drawn: no knife, no weld.  The height at the pad's
      edge is 09j's wall or embankment.

    ``only`` restricts the READ to those cell ids (the ribbons minted after
    the first pass, #609); the pads are every pad standing.  ``hold=False``
    never applies the §28 (6) hillside hold: a MAPPED ROAD that reaches a
    pad RAMPS to it (owner RULINGS 2026-10-13a (3) "Ramp it" — the
    terrace is not the answer where a road reaches a pad; the road's run
    is the §37 (6) ramp's, ``constraints/pad_ramp.pad_ramp_rewrite``).

    ``walls`` (``classify/frontage_wall.frontage_walls``, RULINGS
    2026-11-25g): ``{pad ref: landside face}`` of the pads under a held
    two-floor unit -- a cell touching such a pad within ``pad_frontage_m``
    of its face is HELD (knifed) whatever ``hold`` says: its frontage
    stands at the groundside floor, the step to the pad is a wall.

    Returns the cells and the number the KNIFE cut (the held terraces)."""
    back = law.tables.structures.building_pad.groundside_cutback_m
    if back <= 0.0:
        return cells, 0
    pick = None if only is None else set(only)
    # The set-back holds AFTER the identity snap: the pad is read on the
    # identity grid and the knife carries the snap margin on top of the
    # set-back (``tables.snap_margin_m``), so a lot vertex the snap moves
    # still sits ``back`` off the pad and no hot pixel can capture it
    # (measured CYXY building9 / lot pav4: a 0.6 m pre-snap gap noded to
    # ONE vertex)
    grid = law.tables.emit.identity.min_distinct_spacing_m
    knife_m = back + snap_margin_m(law)
    pads = {c.ref: gridded(Polygon(c.ring, c.holes), grid)
            for c in cells if c.role == "building"}
    ground_idx = [i for i, c in enumerate(cells)
                  if c.side == "groundside" and is_value_role(law, c.role)
                  and (pick is None or i in pick)]
    if not pads or not ground_idx:
        return cells, 0
    gpolys = [gridded(Polygon(cells[i].ring, cells[i].holes), grid)
              for i in ground_idx]
    witness = touch_distances(gpolys, list(pads.items()), law)
    if not any(witness):
        return cells, 0
    dem = getattr(airport, "dem", None)
    air = [Polygon(c.ring, c.holes) for c in cells
           if c.side == "airside" and is_value_role(law, c.role)
           and c.role != "building"] if dem is not None else []
    airside = unary_union(air).buffer(
        float(law.tables.emit.design.pad_frontage_m)) if air else None
    knives: dict[str, Polygon] = {}
    out: list[Cell] = []
    n_cut = 0
    touch = dict(zip(ground_idx, zip(gpolys, witness)))
    # §63 M1: a welded cell that also bounds AIRSIDE keeps the knife's cut
    # as an inner seam — the knifed body as before, plus the STRIP between
    # the knife and the rim as its own part — so every node the knife
    # minted on the shared airside edge (its crossing, the densifier's
    # midpoints of the knifed edge) stands as it did and stage 1's vertex
    # set is the knife's.  Measured HECA (lane weld63): clipped whole, 9
    # apron nodes left and 132 airside nodes re-settled (≤ 0.14 m).
    air_cells = [Polygon(c.ring, c.holes) for c in cells
                 if c.side == "airside" and is_value_role(law, c.role)
                 and c.role != "building"]
    air_edge = unary_union(air_cells).boundary if air_cells else None
    for i, c in enumerate(cells):
        g, w = touch.get(i, (None, None))
        if not w:
            out.append(c)
            continue
        held, cutters = [], []
        for ref, d in w.items():
            if not is_touching(law, d):
                continue                       # GAPPED: as drawn
            if ref not in knives:
                knives[ref] = pads[ref].buffer(knife_m, join_style="mitre",
                                               mitre_limit=2.0)
            # a lot a storey up (``storey_edge``) meets the pad's UPPER
            # LEVEL, a road's arm its upper pad (#2068): welded, never held
            # off as a hillside (#1101)
            wall = (walls or {}).get(ref)
            if STOREY_Y_KEY not in c.evidence and c.evidence.get(ARM_PAD_KEY) != ref and (
                    (wall is not None and g.distance(wall) <= float(
                        law.tables.emit.design.pad_frontage_m))
                    or (hold and is_held_step(
                        law, dem_step_m(g, pads[ref], knives[ref], airside, dem, law)))):
                held.append(ref)
                cutters.append(knives[ref])    # HELD: the terrace's knife
            else:
                cutters.append(pads[ref])      # WELDED: clipped at the rim
        ev = dict(c.evidence, **{EVIDENCE_KEY: w})
        if held:
            ev[HELD_KEY] = tuple(sorted(held))
        if not cutters:
            out.append(_dc.replace(c, evidence=ev))
            continue
        n_cut += bool(held)
        if held:
            ev["mixed_pad_cutback"] = 1.0
        if len(held) < len(cutters):
            ev[WELD_KEY] = 1.0
        poly = Polygon(c.ring, c.holes)
        welded = [r for r, d in w.items() if is_touching(law, d) and r not in held]
        if welded and air_edge is not None and poly.distance(air_edge) <= 1e-6:
            # the body is the knife's cell and is no weld partner (the strip
            # is), so the planar build treats it as it treated the knifed
            # cell; its held and gapped witness stand
            cut = unary_union([knives[r] for r in held + welded])
            body_pads = {r: g for r, g in pads.items() if r not in welded}
            strip_ev = dict(ev, **{STRIP_KEY: 1.0})
            parts = ([(p, body_pads, ev) for p in polygon_parts(poly.difference(cut))]
                     + [(p, pads, strip_ev)
                        for p in polygon_parts(poly.intersection(cut)
                                               .difference(unary_union(cutters)))])
        else:
            parts = [(p, pads, ev)
                     for p in polygon_parts(poly.difference(unary_union(cutters)))]
        k = 0
        for part, witness_pads, part_ev in parts:
            if part.area < rules.cells.min_area_m2:
                continue
            ring = tuple(part.exterior.coords)[:-1]
            holes = tuple(tuple(h.coords)[:-1] for h in part.interiors)
            out.append(Cell(len(out), c.role, c.ref if k == 0 else f"{c.ref}#{k}",
                            ring, holes, c.code_number, c.code_letter, c.side,
                            c.kind, part_evidence(part_ev, part, witness_pads, law)))
            k += 1
    # ids are positional
    return [_dc.replace(c, id=i) for i, c in enumerate(out)], n_cut


# ── slice helpers ────────────────────────────────────────────────────────

def _cut_lines(ev: Evidence, region, rules: Rules,
               cut_polys: _t.Mapping[str, Polygon]):
    """Centreline parts inside the region, the proximity contour, the
    keyhole spurs for interior dead-ends and for a hole's only tie
    (``classify/island_spurs``), and the strip/lot source
    boundaries (owner 2026-09-04j: the mouth cut).  A free route part
    inside a strip does not cut again (the strip is one face)."""
    taxi_parts = [(ln, c) for c in ev.taxi_chains
                  for ln in line_parts(c.line.intersection(region))]
    src_u = unary_union(list(cut_polys.values())) if cut_polys else Polygon()
    src_cuts: list[LineString] = []
    for poly in cut_polys.values():
        for ring in [poly.exterior, *poly.interiors]:
            src_cuts += line_parts(LineString(ring.coords).intersection(region.buffer(0.01)))
    truck_parts = []
    for c in ev.truck_chains:
        for ln in _free_road_parts(c.line, ev.pavement_union, rules):
            g = ln.intersection(region)
            if not src_u.is_empty:
                g = g.difference(src_u)
            truck_parts += [(q, c) for q in line_parts(g)]
    src = [c.line.buffer(rules.apron.route_proximity_m, join_style="mitre",
                         mitre_limit=2.0) for c in _through_routes(ev, rules)]
    if not ev.runway_union.is_empty:
        src.append(ev.runway_union.buffer(rules.apron.route_proximity_m,
                                          join_style="mitre", mitre_limit=2.0))
    prox = unary_union(src) if src else None
    cuts = [ln for ln, _c in taxi_parts + truck_parts]
    # a cut that is a hole's only tie is a bridge polygonize drops too
    isl = island_spurs(cuts, region, rules)
    spurs = _keyholes(cuts, region, rules) + isl
    return taxi_parts, truck_parts, prox, spurs, src_cuts, isl


def _road_wide(neck_ev, rules: Rules) -> bool:
    """The arm-road width test of #1877 / RULINGS 2026-11-10l: a §43 piece
    at most ``apron.arm_road_max_width_m`` wide — or, owner RULINGS
    2026-11-11e (1a), one a mapped road runs beside (``neck.road_arms``
    read it with ``neck.road_beside``) at most the free-road width
    ``service.free_max_width_m``."""
    w = neck_ev.get("neck_width_m", float("inf"))
    if neck_ev.get("neck_road_beside"):
        return w <= rules.service.free_max_width_m
    return w <= rules.apron.arm_road_max_width_m


def _free_road_parts(line: LineString, pavement_union, rules: Rules
                     ) -> list[LineString]:
    """The sub-segments of a ground route that are COMPLETELY FREE
    (owner ruling 2026-07-27): stations where the pavement cross-section
    is at most ``free_max_width_m`` wide (the pavement IS the road) or
    absent.  A station inside wider pavement is the apron's road and
    never cuts (v1 ``free_road_subsegments``, width-only fallback)."""
    sv = rules.service
    if line.length < sv.sample_step_m:
        return [line]
    half = sv.free_max_width_m
    n = max(2, int(line.length // sv.sample_step_m) + 1)
    ds = [line.length * k / (n - 1) for k in range(n)]
    free: list[bool] = []
    for d in ds:
        p = line.interpolate(d)
        q = line.interpolate(min(line.length, d + 0.5))
        r = line.interpolate(max(0.0, d - 0.5))
        dx, dy = q.x - r.x, q.y - r.y
        L = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / L * half, dx / L * half
        xs = LineString([(p.x - nx, p.y - ny), (p.x + nx, p.y + ny)]
                        ).intersection(pavement_union)
        if xs.is_empty:
            free.append(True)
            continue
        piece = 0.0
        for g in (xs.geoms if hasattr(xs, "geoms") else [xs]):
            if g.geom_type == "LineString" and g.distance(p) < 0.6:
                piece = max(piece, g.length)
        free.append(piece < 2 * half - 1e-6 and piece <= sv.free_max_width_m)
    out: list[LineString] = []
    k = 0
    while k < n:
        if not free[k]:
            k += 1
            continue
        j = k
        while j + 1 < n and free[j + 1]:
            j += 1
        a, b = ds[k], ds[j]
        if b - a >= sv.min_run_m:
            out.append(shapely.ops.substring(line, a, b))
        k = j + 1
    return out


def _through_routes(ev: Evidence, rules: Rules) -> list[Chain]:
    """Routes that count for the proximity cut: each end joins another
    route or the runway within ``through_join_tol_m``, or the route is
    at least ``through_min_len_m`` long (gate lead-ins never qualify)."""
    ap = rules.apron
    lines = [c.line for c in ev.taxi_chains]
    tree = STRtree(lines) if lines else None
    out: list[Chain] = []
    for i, c in enumerate(ev.taxi_chains):
        if c.line.length >= ap.through_min_len_m:
            out.append(c)
            continue
        through = True
        for pt in (Point(c.line.coords[0]), Point(c.line.coords[-1])):
            joined = (not ev.runway_union.is_empty
                      and ev.runway_union.distance(pt) <= ap.through_join_tol_m)
            if not joined and tree is not None:
                joined = any(lines[int(j)].distance(pt) <= ap.through_join_tol_m
                             for j in tree.query(pt.buffer(ap.through_join_tol_m))
                             if int(j) != i)
            if not joined:
                through = False
                break
        if through:
            out.append(c)
    return out


def _keyholes(lines: list[LineString], region, rules: Rules) -> list[LineString]:
    """A centreline that ends INSIDE the pavement is a dangling cut that
    polygonize drops; spur it to the nearest boundary (v1 keyhole)."""
    if not lines:
        return []
    tree = STRtree(lines)
    boundary = region.boundary
    kh = rules.keyhole
    out: list[LineString] = []
    for i, ln in enumerate(lines):
        for pt in (Point(ln.coords[0]), Point(ln.coords[-1])):
            near = [int(j) for j in tree.query(pt.buffer(kh.join_tol_m))
                    if int(j) != i]
            if any(lines[j].distance(pt) <= kh.join_tol_m for j in near):
                continue
            d = boundary.distance(pt)
            if d <= kh.deadend_boundary_tol_m or d > kh.max_spur_m:
                continue
            q = shapely.ops.nearest_points(pt, boundary)[1]
            out.append(LineString([pt, q]))
    return out


def _slice(region, taxi_parts, truck_parts, spurs, rules: Rules
           ) -> list[Polygon]:
    """Polygonize the region boundary + cuts; keep the pieces on pavement."""
    lines = line_parts(region.boundary) if region.geom_type != "MultiPolygon" \
        else [ln for g in region.geoms for ln in line_parts(g.boundary)]
    lines += [ln for ln, _c in taxi_parts] + [ln for ln, _c in truck_parts] + spurs
    # Node in FULL precision first (a contour endpoint lies on a boundary
    # segment's interior; snapping the lines separately opens a gap the
    # hot-pixel snap-round cannot close), then snap the ONE noded
    # geometry to the grid.
    grid = rules.cells.snap_grid_m
    noded = shapely.unary_union(unary_union(lines), grid_size=grid)
    prep = shapely.prepared.prep(shapely.set_precision(region, grid))
    out = []
    for poly in polygon_parts(shapely.polygonize([noded])):
        if poly.area < rules.cells.min_area_m2:
            continue
        if prep.contains(poly.representative_point()):
            out.append(poly)
    return out


def _route_corridors(through: list[Chain], ev: Evidence, rules: Rules):
    """The crossing routes' corridors: each through-route's line buffered
    by ``junction.route_territory_half_width_m`` (flat-capped: a route
    ending inside the apron claims no pavement past its end), plus the
    RUNWAY's own proximity band (``apron.route_proximity_m``, the 2026-07-06
    rule's runway clause, which 05x — "a large apron crossed by
    taxilanes" — does not bound; measured 2026-09-05: without it HECA
    pav81/pav82 (52 k m² beside 05R/23L), CYXY pav24 (11 k) and OTHH pav32
    (64 k) turn apron).  Computed once per airport; the same set that
    minted the proximity contour."""
    src = [c.line.buffer(rules.junction.route_territory_half_width_m, cap_style="flat",
                         join_style="mitre", mitre_limit=2.0) for c in through]
    if not ev.runway_union.is_empty:
        src.append(ev.runway_union.buffer(rules.apron.route_proximity_m,
                                          join_style="mitre", mitre_limit=2.0))
    return unary_union(src) if src else Polygon()


def _route_territory(face: Polygon, prox, corridors, rules: Rules
                     ) -> tuple[_t.Any, float, float]:
    """THE BOUNDED ROUTE TERRITORY of an apron-derived face (RULINGS
    2026-09-05x): the part of the proximity contour that lies (i) in a
    crossing route's corridor or (ii) in a tight pocket between corridors
    at their intersections — a remainder part of at most
    ``junction.max_area_m2`` (the existing tight-junction test, applied to
    the pocket) — the rest of the contour being apron remainder.  Returns
    ``(territory, contour area on the face, apron remainder area)``."""
    near = face.intersection(prox)
    if near.is_empty:
        return Polygon(), 0.0, 0.0
    if corridors is None or corridors.is_empty:
        return Polygon(), near.area, near.area
    parts = [p for p in polygon_parts(near.intersection(corridors))
             if p.area >= rules.cells.min_area_m2]
    remainder = 0.0
    for p in polygon_parts(near.difference(corridors)):
        if p.area < rules.cells.min_area_m2:
            continue
        if p.area <= rules.junction.max_area_m2:
            parts.append(p)                    # a tight pocket at an intersection
        else:
            remainder += p.area
    territory = unary_union(parts) if parts else Polygon()
    return territory, near.area, remainder


def _apron_gate(scored, wit, ev: Evidence, cells, src_of, taxi_tree, taxi_parts,
                through, law: Law, rules: Rules) -> dict:
    """``apron_gate.resolve_aprons`` over the scorer's ``scored`` rows: the
    faces scored apron, the taxi-family faces, the runway cells standing."""
    from .apron_gate import resolve_aprons
    faces = {i: scored[i][0] for i in wit}
    taxi_faces = [f for f, role, *_r in scored if role in TAXI_FAMILY]
    runway = [Polygon(c.ring, c.holes) for c in cells if c.role == "runway"]
    path_taxi = {i: src_of[scored[i][2]].path_taxi_name for i in wit
                 if scored[i][2] in src_of and src_of[scored[i][2]].path_taxi_name}

    def taxi_on(f: Polygon) -> bool:
        return bool(_touching(f, taxi_tree, taxi_parts, rules))

    def letter_of(f: Polygon):
        return _junction_letter(f, _touching(f, taxi_tree, taxi_parts, rules),
                                through, rules)[0]
    no_landside = rules.groundside.requires_terminal and not ev.terminal_present
    return resolve_aprons(faces, wit, taxi_faces, runway, [p for _r, p in ev.pads],
                          taxi_on=taxi_on, letter_of=letter_of, path_taxi=path_taxi,
                          no_landside=no_landside, law=law, rules=rules)


def _gate_stats(gate: dict) -> dict[str, int]:
    """The gate's verdict counts, for the classification stats."""
    out: dict[str, int] = {}
    for g in gate.values():
        key = "apron_gate_" + (g.role or "groundside")
        if g.evidence.get("q3_taxiway"):
            key = "apron_gate_q3_taxiway"
        out[key] = out.get(key, 0) + 1
    return out


def _junction_letter(part: Polygon, touching: list[Chain], through: list[Chain],
                     rules: Rules) -> tuple[str | None, int]:
    """THE JUNCTION'S CODE LETTER (RULINGS 2026-09-04t-3, superseding
    04q-2's strictest-of-chains): a junction face carries the cap of the
    STRETCH it belongs to.  A part the taxi chains run through or along
    (shared length >= ``cells.min_shared_m``) belongs to those stretches:
    its face letter is the strictest of THEM (the letter the oracle reads
    the body at; the per-stretch regions are priced by the generators,
    ``constraints.stretches``) — a route that merely passes within
    ``apron.route_proximity_m`` no longer tightens it.  A part no chain
    touches belongs to the NEAREST through-route that minted it and takes
    that one chain's letter.  Returns ``(letter, chains counted)``;
    ``None`` when the stretch carries no letter (the default cap)."""
    tol = rules.cells.on_tol_m
    near = part.buffer(tol)
    if not near.is_valid:
        # GEOS'S BUFFER OF A VALID POLYGON CAN SELF-INTERSECT, and then
        # every set operation against it raises rather than answering.
        # MEASURED (HECA, 2026-09-17, lane ``xplatquantum``): with §46's
        # 1 mm entry quantum one junction part's offset curve crossed
        # itself at (-528.1997, 2223.0072) — ``part.is_valid`` True,
        # ``near.is_valid`` False, "Self-intersection" at exactly the
        # coordinate ``intersection`` then died on, and the whole HECA
        # build ended in the classify stage with a ``TopologyException``.
        # The quantum only moved the vertex that made the offset curve
        # cross; the fragility is the buffer's, at any input.  Repaired
        # with the canonical zero-width buffer — the same "silence
        # shapely's numerics at the one site, change no geometry" guard
        # ``model/frame.rotated_rectangle`` carries.
        near = near.buffer(0)
    crossing: dict[int, Chain] = {}
    for c in touching:
        if c.line.intersection(near).length >= rules.cells.min_shared_m:
            crossing[c.id] = c
    if crossing:
        ls = [c.letter for c in crossing.values() if c.letter]
        return (max(ls, key=_LETTERS.find) if ls else None), len(crossing)
    best: tuple[float, Chain] | None = None
    for c in through:
        d = c.line.distance(part)
        if d <= rules.apron.route_proximity_m and (best is None or d < best[0]):
            best = (d, c)
    if best is None:
        return None, 0
    return best[1].letter, 1


def _authored(taxi: list[Chain], src_poly) -> list[Chain]:
    """RULINGS 2026-09-03j: stand lanes (unnamed 1202 edges) inside an
    apron pavement are apron; taxi law applies where an AUTHORED taxiway
    (a named designator) runs — and runs ON it: at least half the chain
    lies inside this pavement (a neighbour's taxiway along the boundary,
    or a stub poking in, is that neighbour's evidence — CYXY pav17)."""
    return [c for c in taxi
            if any(not n.startswith("osm:") for n in c.names)
            and src_poly is not None
            and c.line.intersection(src_poly).length >= 0.5 * c.line.length]


def _touching(face: Polygon, tree: STRtree | None, parts, rules: Rules
              ) -> list[Chain]:
    """Chains whose line runs along the face boundary (>= min_shared_m
    within on_tol_m); one entry per chain."""
    if tree is None:
        return []
    ext = face.exterior
    seen: dict[int, Chain] = {}
    for j in tree.query(face.buffer(rules.cells.on_tol_m)):
        ln, chain = parts[j]
        if chain.id in seen:
            continue
        if ext.intersection(ln.buffer(rules.cells.on_tol_m, cap_style="flat")
                            ).length >= rules.cells.min_shared_m:
            seen[chain.id] = chain
    return list(seen.values())


def _apron_named(src: SourceRecord | None, rules: Rules) -> bool:
    """The face's source is an APRON by the author's own word (apt.dat
    110 description, ``lot.apron_name_tokens``) or by OSM
    ``aeroway=apron`` cover: its UNNAMED lanes (stand lanes) are apron
    evidence for nothing; only an authored, named taxiway on it makes a
    corridor (RULINGS 2026-09-03j; owner 2026-09-04j item 3, CYXY pav17)."""
    if src is None:
        return False
    d = src.description.lower()
    return any(t in d for t in rules.lot.apron_name_tokens) or \
        src.apron_cover >= rules.lot.parking_cover_fraction


def _apron_cover(face: Polygon, apron_u) -> float:
    """§40 (2): the fraction of THIS CELL under mapped OSM
    ``aeroway=apron`` (``sources.apron_union``, the one reading).

    THE CELL, NOT ITS SOURCE PAGE (the spec's own word, and the
    difference is the whole rule).  The LOT rung reads the cover of a
    SOURCE polygon because the lot question is about the page; the
    corridor question is about the ground the cell covers, and a page is
    routinely the whole airside.  MEASURED at OTHH on the source
    reading: 164 of 410 cells refused — nearly every parallel, connector
    and stub on the field — because one enormous page carries 10 % of
    mapped apron somewhere on it.  OSM draws an apron over the apron, not
    over the taxiway that crosses it."""
    if apron_u is None or apron_u.is_empty or face.area <= 0.0:
        return 0.0
    if not face.intersects(apron_u):
        return 0.0
    return face.intersection(apron_u).area / face.area


def _runway_shoulder(face: Polygon, rw_edges, rules: Rules):
    """§40 (1) THE RUNWAY SHOULDER (owner RULINGS 2026-09-13co item 1):
    the runway whose ring this cell's boundary runs at least
    ``corridor.runway_shoulder_shared_m`` along, with that shared length;
    ``None`` where no runway does.  ``rw_edges`` is
    ``(runway, slab, slab ring buffered by cells.on_tol_m)`` — the same
    contact tolerance the centreline touch test uses, the band built once
    per airport.  Both the outer ring and
    the holes count — a cell that wraps a runway touches it on an interior
    ring.  The longest contact wins where two runways qualify.

    A cell qualifies only when it RUNS ALONG the runway: its mean depth
    off the shared edge (area / shared length) is at most
    ``corridor.runway_shoulder_max_depth_m`` — the corridor width test
    with the runway ring as the spine.  This second condition is a lane
    DEVIATION from §40 (1)'s literal words, taken on §40's own BAR ("a
    shoulder is only a cell that really runs along a runway") and
    reported with its measurement: on the shared length alone OTHH's
    runway role grew from 619,131 to 3,832,917 m2.

    The cell is then the runway's SHOULDER: not a taxiway of any kind, but
    part of the runway BODY (owner: "taxiway cannot run adjacent to a
    runway, that portion should have been absorbed into the runway
    itself")."""
    need = rules.corridor.runway_shoulder_shared_m
    if need <= 0.0 or not rw_edges:
        return None
    tol = rules.cells.on_tol_m
    depth_max = rules.corridor.runway_shoulder_max_depth_m
    wrap_max = rules.corridor.runway_shoulder_max_wrap
    best: tuple[_t.Any, float] | None = None
    bound = face.boundary
    for rw, poly, band in rw_edges:
        if poly.distance(face) > tol:
            continue
        shared = bound.intersection(band).length
        if shared < need:
            continue
        # A SHOULDER RUNS ALONG A RUNWAY, IT DOES NOT ENCLOSE ONE
        # (`runway_shoulder_max_wrap`, owner RULINGS 2026-09-14ba): at a
        # small aerodrome the whole paved area surrounds the strip, and
        # joined to the runway body it keeps the runway's datum while its
        # own ground falls — LERM aborted the +40-004 tile with 43
        # `runway_transverse` rows at the shoulder cap.  MEASURED: HECA
        # and VHHH shoulders wrap 0.01-0.55 of their runway's ring,
        # LERM's false one 1.00.
        ring = poly.exterior.length
        if wrap_max > 0.0 and ring > 0.0 and shared > wrap_max * ring:
            continue
        # THE SHOULDER IS A RIBBON (`runway_shoulder_max_depth_m`): mean
        # depth off the runway edge = area / shared length, the corridor
        # width test re-anchored on the runway ring.  A big page welded
        # to a runway for 100 m is not a shoulder.
        if depth_max > 0.0 and face.area > depth_max * shared:
            continue
        if best is None or shared > best[1]:
            best = (rw, shared)
    return best


def _page_shoulders(face: Polygon, pages, page_tree, rw_edges, rules: Rules
                    ) -> tuple[list[Polygon], list[Polygon]]:
    """§40 (1) READ PAGE BY PAGE (owner RULINGS 2026-11-02a (2): "A narrow
    strip along a runway edge should be identified as a shoulder and
    graded with the runway"; #1686).  The slice face is cut from the
    pavement UNION, so a narrow page running along the runway that a deep
    taxiway page touches is welded into one deep face, and
    :func:`_runway_shoulder`'s ribbon test refuses the whole of it.  The
    face's part on each source page it overlaps is read by the SAME test;
    ``(shoulders, rest)`` are the admitted page parts and what remains of
    the face, ``([], [])`` when the face lies on fewer than two pages or
    no page part is admitted.  MEASURED (KIND, DominicDesignTeam): with
    the pack's ``ConcreteLight`` taxiway pages admitted (#1686), 9,909 m2
    of narrow shoulder pages read welded and left the runway."""
    hits = sorted(int(i) for i in page_tree.query(face, predicate="intersects"))
    if len(hits) < 2:
        return [], []
    floor = rules.cells.min_area_m2
    taken = Polygon()
    shoulders: list[Polygon] = []
    for i in hits:
        part = face.intersection(pages[i][1])
        if not taken.is_empty:
            part = part.difference(taken)
        for p in polygon_parts(part):
            if p.area >= floor and _runway_shoulder(p, rw_edges, rules) is not None:
                shoulders.append(p)
                taken = unary_union([taken, p])
    if not shoulders:
        return [], []
    return shoulders, [p for p in polygon_parts(face.difference(taken))
                       if p.area >= floor]


def shoulder_band(rw, law: Law, *, end_cap: bool = True):
    """§40 (5) (1) THE RUNWAY'S GRADED STRIP AS A BAND — the region a
    pavement cell must lie inside to be the runway's, or ``None`` where
    the law states no strip for the class.  ONE derivation,
    :func:`airport.runway_strip.strip_band` (DEM prep's flat-site decision
    reads the same band, #1208).

    §40 (5) bounds §40 (1), it does not reverse it: a cell that shares
    ``runway_shoulder_shared_m`` with the runway ring is STILL the
    runway's — but only the part of it in here."""
    return strip_band(rw, law, end_cap=end_cap)


def _kind(face: Polygon, taxi: list[Chain], rules: Rules
          ) -> tuple[str, Chain | None, dict]:
    """v1 ``classify_faces``: corridor / junction / apron from spine
    topology, with the numbers recorded."""
    evid: dict[str, float | str] = {"area_m2": face.area, "n_taxi": len(taxi)}
    if not taxi:
        evid["kind"] = "apron"
        return "apron", None, evid
    buf = unary_union([c.line.buffer(rules.cells.on_tol_m, cap_style="flat")
                       for c in taxi])
    shared = face.exterior.intersection(buf).length
    width = face.area / shared if shared > 1.0 else float("inf")
    evid["shared_m"] = shared
    evid["width_m"] = width
    if width <= rules.corridor.max_width_m:
        evid["kind"] = "corridor"
        return "corridor", max(taxi, key=lambda c: c.line.length), evid
    if face.area <= rules.junction.max_area_m2:
        evid["kind"] = "junction"
        return "junction", None, evid
    reach = unary_union([c.line.buffer(rules.junction.route_territory_half_width_m)
                         for c in taxi])
    frac = face.intersection(reach).area / face.area
    evid["route_territory_frac"] = frac
    if frac >= rules.junction.route_territory_min_fraction:
        evid["kind"] = "junction"
        return "junction", None, evid
    evid["kind"] = "apron"
    return "apron", None, evid


def _subrole(axis: Chain, ev: Evidence, rules: Rules) -> str:
    """Corridor sub-role from the axis' geometry against the runways."""
    ts = rules.taxi_subrole
    (ax, ay), (bx, by) = axis.line.coords[0], axis.line.coords[-1]
    L = math.hypot(bx - ax, by - ay)
    if L < 1e-6:
        return "cross_connector"
    bearing = math.degrees(math.atan2(by - ay, bx - ax)) % 180.0
    best_offset = None
    for rw, _poly in ev.runway_polys:
        (rx, ry), (sx, sy) = rw.ends[0].xy, rw.ends[1].xy
        rl = math.hypot(sx - rx, sy - ry)
        if rl < 1e-6:
            continue
        rb = math.degrees(math.atan2(sy - ry, sx - rx)) % 180.0
        diff = min(abs(bearing - rb), 180.0 - abs(bearing - rb))
        if diff > ts.parallel_max_angle_deg:
            continue
        ux, uy = (sx - rx) / rl, (sy - ry) / rl
        ta = (ax - rx) * ux + (ay - ry) * uy
        tb = (bx - rx) * ux + (by - ry) * uy
        lo, hi = max(min(ta, tb), 0.0), min(max(ta, tb), rl)
        if hi - lo < ts.parallel_min_overlap_frac * L:
            continue
        mid = Point((ax + bx) / 2, (ay + by) / 2)
        off = LineString([(rx, ry), (sx, sy)]).distance(mid)
        best_offset = off if best_offset is None else min(best_offset, off)
    if best_offset is not None:
        return "primary_parallel" if best_offset <= ts.primary_max_offset_m \
            else "secondary_parallel"
    touch = any(axis.runway_contact) or (
        not ev.runway_union.is_empty and (
            ev.runway_union.distance(Point(ax, ay)) <= ts.runway_touch_m
            or ev.runway_union.distance(Point(bx, by)) <= ts.runway_touch_m))
    return "stub" if touch else "cross_connector"


def _ref_for(face: Polygon, pav_tree: STRtree, ev: Evidence) -> str:
    """The source pavement with the largest overlap."""
    best, best_a = "", 0.0
    for j in pav_tree.query(face, predicate="intersects"):
        a = ev.pavement_polys[j][1].intersection(face).area
        if a > best_a:
            best, best_a = ev.pavement_polys[j][0], a
    return best


def _groundside(scored, ev: Evidence, rules: Rules) -> set[int]:
    """Indices of apron/taxi cells with NO touch-chain to a runway."""
    idx = [i for i, s in enumerate(scored) if s[1] in ("apron", *TAXI_FAMILY)]
    if not idx:
        return set()
    polys = [scored[i][0] for i in idx]
    tree = STRtree(polys)
    tol = rules.groundside.touch_tol_m
    reached: set[int] = set()
    queue: list[int] = []
    for k, p in enumerate(polys):
        # seeds: touches a runway, or a NETWORK taxiway runs onto it
        # (owner 2026-09-04j item 4: CYXY pol19)
        if scored[idx[k]][5] or (not ev.runway_union.is_empty
                                 and p.distance(ev.runway_union) <= tol):
            reached.add(k)
            queue.append(k)
    while queue:
        k = queue.pop()
        for j in tree.query(polys[k].buffer(tol), predicate="intersects"):
            j = int(j)
            if j in reached:
                continue
            if polys[k].distance(polys[j]) <= tol:
                reached.add(j)
                queue.append(j)
    return {idx[k] for k in range(len(polys)) if k not in reached}
