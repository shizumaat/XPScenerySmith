"""The ONE planar subdivision (plan §1 row 4; M0 §4 step 3).

Every region (a classified pavement cell, a pad, a road corridor, a zone
region) contributes its rings; every breakline source (runway profile
stations, taxi / road centrelines) its line.  All of it is noded in ONE
``unary_union`` at full precision, snapped ONCE to the identity grid
(``law.emit.identity.min_distinct_spacing_m`` — two distinct vertices
never closer than that, so the near-parallel / sub-micron class the mesh
pays for cannot exist), and polygonised.  Each face takes the region with
the largest overlap; a face no region claims (a hole beyond zone 2) is
dropped — the DEM owns it.

Shared boundaries exist once BY CONSTRUCTION: two regions that share a
boundary contribute the same coordinates, the union merges them, and the
face on each side references the same noded segment.  No annuli, no
T-vertices.  Boundaries that MERELY NEARLY coincide (two sources a
sub-metre apart) are welded first (``weld.py``, RULINGS 2026-09-04u) so
the sliver between them never becomes a face.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t
import math
import time

import shapely
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..classify.open_default import DEFAULT_ROAD_KEY, DEFAULT_ROAD_PLATE
from ..classify.reachability import SERVICE_LANE_KEY
from ..classify.roles import Classification, is_late_cell, is_pad_road_cell
from ..geom.containment import sets_inside_one_ring
from ..geom.proportions import inscribed_width_m
from ..law import Law
from ..law.reference_code import runway_status
from ..law.tables import (authority_rank, chord_cap_m, input_quantum_m, is_rigid_role,
                          role_side, snap_margin_m)
from ..airport.wall_sides import band_setbacks
from ..model.airport import Airport
from ..model.registries import Registries
from ..model.wall_reach import is_wall_fill_ref
from .chords import abeam_stations, densify, densify_within, ring_lines, stations
from .lidar_road import survey_road_trenches
from .mouth_strip import mouth_strips
from .end_barriers import end_barriers
from .road_yield import road_carriageways, rsa_carriageways
from .terrain_edge import EdgeReport, road_edges
from .upper_level import off_floor, past_wall
from .pad_cut import (_drop_rim_midpoints, _renode_counts, _SHARED_TIE_DP,
                      airside_clip, airside_union, apron_cut_to_pads,
                      build_rim)
from .wall_slope import wall_slopes
from .weld import WeldStats, weld_cells
from .ridge_reach import reach_pavement_edge
from .shore import pack_shore_walls
from .zones import shore_declarations, shore_region, shore_wedge_m, zone_regions
from .entrance_skirt import BACK_REF, back_road_zone
from .fill_bank import fill_bank_pieces
from .stack_ground import bridge_corridor_lines, deck_end_road_zone, stack_ground_pieces
from .agp_ground import agp_ground_pieces
from .pit_bank import banked_floors, pit_bank_pieces
from .deck_skirt import deck_skirt_pieces, is_deck_skirt_ref
from .ground_chords import near_any, road_ground_densifier
from ..model.planar import (ROAD_ROLES, is_agp_ground_ref, is_pit_bank_ref,
                            is_stack_apron_ref, is_stack_ground_ref)
from ..airport.old_dem_fill import fill_model_of

__all__ = ["Region", "SourceLine", "Arrangement", "build_arrangement", "seam_bands",
           "airside_union",
           "merge_slivers", "dissolve_degenerate_holes",
           "absorb_enclosed_pavement", "dissolve_sliver_zones",
           "inscribed_width_m", "ENCLOSED_MIN_FRAC"]

#: §41 (1): the fraction of its OWN area a pavement face must have inside
#: another pavement face's exterior ring to be that face's hole.  DEFINED
#: IN ``classify/sources.py`` and re-exported here: §42 (2) as amended
#: (RULINGS 2026-09-13dc) applies the same test to a §42 object body
#: before the slice, and ``classify`` may not import ``planar``.
from ..classify.sources import ENCLOSED_MIN_FRAC  # noqa: E402,F401
from ..geom.union_find import find_root
from ..model.end_area import end_area_lengths


@_dc.dataclass(frozen=True)
class Region:
    """A face source: what a face inside it becomes."""

    role: str
    ref: str
    polygon: Polygon
    code_number: int | None
    code_letter: str | None
    side: str
    source: str            # "cell" | "zone"
    zone: int | None = None
    #: THE TERRAIN EDGE (owner RULINGS 2026-09-10b/10c; spec §19.3 C12):
    #: which rule ended this region — ``"crest"``, ``"road"``, ``"none"``.
    edge_kind: str = "none"
    #: §37 (11) (2): this region reaches the coastline — a QUAY.
    quay: bool = False
    #: §37 (11) (7): this region reaches a NATURAL shore — it slopes.
    natural_shore: bool = False
    #: §37 (11) (7): where it slopes (``ZoneRegion.shore_wedge``).
    shore_wedge: _t.Any = None
    #: §37 (11) THE SHORE DECISION (29a): ``ZoneRegion.shore``.
    shore: _t.Any = None
    #: a runway band's own runway: ``ZoneRegion.runway_ref``
    runway_ref: str | None = None
    #: #1071: a road by its SHAPE alone (§110 ``road_by_proportions``), carried
    #: to the map face (``Face.road_by_proportions``)
    road_by_proportions: bool = False
    #: a ROAD BY DEFAULT (``classify/lot_evidence``), carried to the map
    #: face (``Face.default_road``)
    default_road: bool = False
    #: an airside SERVICE LANE at apron level (RULINGS 2026-12-02b (3),
    #: ``classify/storey_edge``), carried to the map face (``Face.service_lane``)
    service_lane: bool = False


def cell_region(c) -> Region:
    """THE REGION OF A CLASSIFIED CELL — its role, ref, polygon, code and
    side, and whether it is a road by its SHAPE alone (§110 ribbon,
    ``classify.open_default.unclassified_groundside_role``'s
    ``road_by_proportions``; #1071: the wall pass reads it on the face)."""
    evid = getattr(c, "evidence", None) or {}
    # A ROAD BY DEFAULT stands in the arrangement as the LOT it was (owner
    # 2026-11-26T23:48Z: only its GRADE is the road's): every planar pass
    # -- a landing's cut, a fill, a pad's rim, a foot kerb -- reads it as
    # before, and the map face takes the road role (``build``).  MEASURED
    # EKVG: read as a road, its landings went uncut and pad ``building5``
    # moved 2.46 m; BIKF: pads re-cut, apron ``dsf:pol74`` 0.18 m.
    by_default = bool(evid.get(DEFAULT_ROAD_KEY)) and c.side == "groundside"
    return Region(DEFAULT_ROAD_PLATE if by_default else c.role, c.ref,
                  Polygon(c.ring, c.holes), c.code_number,
                  c.code_letter, c.side, "cell",
                  road_by_proportions=bool(evid.get("road_by_proportions")),
                  default_road=by_default,
                  service_lane=bool(evid.get(SERVICE_LANE_KEY)) and c.role == "apron")


@_dc.dataclass(frozen=True)
class SourceLine:
    """A breakline source, before noding."""

    kind: str              # runway_profile | taxi_centerline | road_centerline
    ref: str
    line: LineString
    code_letter: str | None = None   # the taxi chain's letter (04t-3)


@_dc.dataclass
class Arrangement:
    """The noded, polygonised subdivision."""

    faces: list[tuple[Polygon, Region]]
    noded: MultiLineString
    sources: list[SourceLine]
    regions: list[Region]
    dropped_faces: int
    grid_m: float
    #: The tile-seam bands (``law.emit.seam``, user 2026-05-10) cut out of
    #: the arrangement, one per integer lat/lon line the regions cross;
    #: faces inside them are dropped (``dropped_seam_faces``) — the DEM
    #: owns the band, each tile's patch stops ``half_width_m`` short.
    seam_bands: list[Polygon] = _dc.field(default_factory=list)
    dropped_seam_faces: int = 0
    #: The sliver weld (``weld.py``, RULINGS 2026-09-04u) applied to the
    #: cells BEFORE the zones are derived and the rings noded.
    weld: WeldStats = _dc.field(default_factory=WeldStats)
    #: RULINGS 2026-09-08d (4a): same-region faces under the sliver area
    #: merged into their neighbour (``merge_slivers``).
    slivers_merged: int = 0
    #: THE TERRAIN EDGE (owner RULINGS 2026-09-10b/10c; spec §19): the edge
    #: SEGMENTS the zone clip made, in the frame — the boundary beyond
    #: which there is no patch and no bank — and what the clip did.
    terrain_edges: tuple = ()
    edge_report: EdgeReport = _dc.field(default_factory=EdgeReport)
    #: RULINGS 2026-09-10h (1): degenerate hole rings dissolved into their
    #: own face (``dissolve_degenerate_holes``) — never a vertex set.
    holes_dissolved: int = 0
    #: §41 (1) (owner RULINGS 2026-09-13co item 2; RULINGS 2026-09-13cs
    #: item 2): pavement faces enclosed by another pavement face's ring
    #: and absorbed into it (``absorb_enclosed_pavement``).
    enclosed_absorbed: int = 0
    #: The same rule's REFUSALS: an enclosed face that shares NO boundary
    #: with its enclosing body, so the union would not be one face — an
    #: island in the middle of a loop, not a notch cut into a body.
    enclosed_detached: int = 0
    #: §41 (4) (owner RULINGS 2026-09-14c item 4): sliver ZONE faces
    #: dissolved into the face they border (``dissolve_sliver_zones``) —
    #: never emitted, never a hole.  ``slivers_zone_area_m2`` is their
    #: area; ``slivers_zone_dropped`` the ones that border nothing at all
    #: (no host to dissolve into: the DEM owns them, as it owns every face
    #: no region claims).
    zone_slivers_dissolved: int = 0
    zone_slivers_dropped: int = 0
    zone_sliver_area_m2: float = 0.0
    #: One record per dissolved/dropped sliver: ``(ref, area_m2, width_m,
    #: host role:ref or None)`` — what the report names.
    zone_sliver_rows: tuple = ()
    #: THE REGISTRIES this arrangement minted (``model.registries``, #841):
    #: the held platforms, plateaus, landings, run-outs, platform verdicts,
    #: declared terraces and ``pad_airside`` — RULINGS 2026-09-14ax: what the
    #: pad clip did this build (the pads trimmed, the crossing points
    #: quantised to the airside rim's own nodes, the ones too far to move,
    #: every refusal by reason, the pads the clip would have erased); the
    #: report and the census read it, never re-derive it.  ``planar/build``
    #: puts the record on the map.
    registries: Registries = _dc.field(default_factory=Registries)
    #: OWNER RULINGS 2026-10-20c (39): every carriageway's cut out of the
    #: bands (``planar/road_yield.BandYield``)
    road_yield: tuple = ()


def _faces_of_lazy():
    """``planar/ribbons._faces_of`` (the polygonise-and-claim pass), imported
    at call time: ``ribbons`` reads this module's merge passes, so the
    import runs the other way (the §20 line budget split, lane roadmint100b)."""
    from .ribbons import _faces_of
    return _faces_of


def _node_coords(noded) -> list[tuple[float, float]]:
    """Every distinct coordinate of a noded line work — the arrangement's
    own node set, which is exactly the vertex set its polygonized faces
    can carry."""
    out: set[tuple[float, float]] = set()
    if noded is None or noded.is_empty:
        return []
    for g in getattr(noded, "geoms", (noded,)):
        cs = getattr(g, "coords", None)
        if cs is None:
            continue
        for x, y in cs:
            out.add((float(x), float(y)))
    return sorted(out)


def _runway_ridges(airport: Airport, spacing: float
                   ) -> list[tuple[str, LineString]]:
    """Each runway's RIDGE — the ``runway_profile`` breakline source, end
    to end across its overruns, stationed at ``spacing``."""
    out: list[tuple[str, LineString]] = []
    for rw in airport.runways:
        a, b = rw.ends
        (ax, ay), (bx, by) = a.xy, b.xy
        L = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
        if L < 1.0:
            continue
        ux, uy = (bx - ax) / L, (by - ay) / L
        p0 = (ax - ux * a.overrun_m, ay - uy * a.overrun_m)
        p1 = (bx + ux * b.overrun_m, by + uy * b.overrun_m)
        out.append((rw.id, LineString(stations([p0, p1], spacing))))
    return out


def _ridges_off_cuts(ridges, classification, spacing: float
                     ) -> list[tuple[str, LineString]]:
    """The ridges with the stretch a STRUCTURE CUT took out of the runway
    removed (owner RULINGS 2026-11-03b, accepted 2026-11-03T13:58Z: under a
    pack deck the trench is cut through the runway, whose surface the deck
    shows): a ridge vertex in the trench would carry the runway profile down
    into it.  Only a runway whose own pavement was cut changes."""
    cut_refs = {c.ref for c in classification.cells
                if c.role in ("runway", "runway_crossing")
                and (c.evidence or {}).get("structure_cut")}
    if not cut_refs or not classification.keepouts:
        return ridges
    holes = unary_union([Polygon(k) for k in classification.keepouts if len(k) >= 3])
    out: list[tuple[str, LineString]] = []
    for ref, line in ridges:
        if ref not in cut_refs or not line.intersects(holes):
            out.append((ref, line))
            continue
        rest = line.difference(holes)
        for part in getattr(rest, "geoms", [rest]):
            if part.geom_type == "LineString" and part.length >= spacing:
                out.append((ref, LineString(stations(list(part.coords), spacing))))
    return out


def _storey_lots(cells) -> dict[str, float]:
    """``{lot ref: storey rise}`` of the lots met across a unit's storey
    (``classify.storey_edge``; their pad's upper level, #1101)."""
    from ..classify.storey_edge import STOREY_Y_KEY
    return {c.ref: float(c.evidence[STOREY_Y_KEY]) for c in cells
            if STOREY_Y_KEY in (c.evidence or {})}


def _store_floor_yards(cells, reg: Registries) -> None:
    """#2068: a floor yard stands on its floor pad's held block -- the
    record goes on a held, non-conforming pad's ``held`` record only."""
    from ..classify.floor_yard import floor_yard_reads
    from ..model.registries import FLOOR_YARD
    for ref, rec in floor_yard_reads(cells).items():
        if ref in reg.held and not reg.held[ref].get("conforming"):
            reg.held[ref][FLOOR_YARD] = rec


def _yards_with_a_level(cells: tuple, reg: Registries, counts: dict) -> tuple:
    """Spec 2068 A4 F1': a yard stands only where its level exists -- the
    late ``cells`` less every fence-yard cell whose pad has no yard record
    in ``reg`` (:meth:`Registries.yard_pads`), counted (and named) into
    ``counts`` where any fence-yard cell stands."""
    from ..model.planar import fence_yard_pad
    yards = [c for c in cells if fence_yard_pad(c.ref) is not None]
    if not yards:
        return cells
    lv = reg.yard_pads()
    gone = {str(c.ref) for c in yards if fence_yard_pad(c.ref) not in lv}
    counts["fence_yard_no_level"] = len(gone)
    if gone:
        counts["fence_yard_no_level_refs"] = "; ".join(sorted(gone))
    return tuple(c for c in cells if str(c.ref) not in gone)


def build_arrangement(airport: Airport, classification: Classification,
                      law: Law, grid_m: float | None = None, *,
                      level_b: float | None = None,
                      level_seeds: _t.Sequence = (),
                      shells: _t.Sequence = (),
                      floors: _t.Sequence = (),
                      decks: _t.Sequence = ()) -> Arrangement:
    """Regions + breakline sources -> ONE noded arrangement, with the
    registries its passes mint (:attr:`Arrangement.registries`).
    ``level_b``: the airport's object-stated level-B depth
    (``planar/level_depth.airport_level_b``), which arms the covered reach
    read (``planar/reach_under_covers``); ``level_seeds`` the units whose
    walls stand a storey under their zero (``planar/level_regions``), whose
    lower levels take the unreachable pieces they touch; ``shells`` the
    storey shells (``planar/storey_pad``), whose pads the block planner
    holds and splits at their storeys; ``floors`` the object floors
    (``airport/object_floor``), whose walled pits' open edges take a bank
    (``planar/pit_bank``); ``decks`` the hard decks, whose banks blend out
    over the ground round them (``planar/deck_skirt``)."""
    reg = Registries()
    grid = grid_m if grid_m is not None else \
        law.tables.emit.identity.min_distinct_spacing_m
    # RULINGS 2026-09-30aa rules 2/9 (#100): the MAPPED-ROAD RIBBONS take
    # no part in the weld, the zone derivation or pass A — the airside, and
    # every ring pass A nodes, is the arrangement WITHOUT them — and join at
    # pass B through the pads' own clip (below).  Inside a band the ribbon
    # CLAIMS its footprint from the zone at the face claim (a senior role):
    # the flush cut, no stand-off, no knife, no sliver of its own making.
    ribbon_cells = tuple(c for c in classification.cells if is_late_cell(c))
    # the runway ridges, stationed — built BEFORE the weld because a ridge's
    # END is a vertex the noding will put on the runway's end edge, and the
    # weld must see it as one (``weld_cells`` ``nodes``, #556)
    ridges = _ridges_off_cuts(_runway_ridges(airport, law.tables.emit.chords.station_spacing_m),
                              classification, law.tables.emit.chords.station_spacing_m)
    ridge_ends = tuple(xy for _ref, line in ridges
                       for xy in (line.coords[0], line.coords[-1]))
    cells, weld = weld_cells(tuple(c for c in classification.cells
                                   if not is_late_cell(c)), law, ridge_ends) \
        if ribbon_cells else weld_cells(classification.cells, law, ridge_ends)
    # #878: a same-runway rim the weld could not fold (narrower than its
    # tolerance) takes the ridge to its far edge, so that edge has a
    # vertex at the crown
    ridges, _reached = reach_pavement_edge(
        ridges, cells, law.tables.emit.identity.weld_spacing_m,
        0.5 * law.tables.emit.identity.min_distinct_spacing_m)
    regions: list[Region] = []
    for c in cells:
        regions.append(cell_region(c))
    # THE TERRAIN EDGE (owner RULINGS 2026-09-10b/10c; spec §19): the zones
    # are clipped at their own derivation site, against the airport's DEM
    # and the tile's OSM road centrelines
    erep = EdgeReport()
    edge_lines: list[LineString] = []
    yields: list = []
    carriageways = road_carriageways(getattr(airport, "osm_ways", ()), law)
    for z in zone_regions(cells, law, classification.keepouts,
                          getattr(airport, "dem", None),
                          road_edges(getattr(airport, "osm_ways", ()), law), erep,
                          shore_declarations(getattr(airport, "osm_ways", ())),
                          shore_wedge_m(law, getattr(airport, "elevation_m", 0.0) or 0.0),
                          pack_shore_walls(airport),
                          _runway_records(airport, law),
                          carriageways, yields,
                          rsa_carriageways(getattr(airport, "osm_ways", ()), law),
                          tuple(getattr(airport, "walled_plates", ()) or ()),
                          lambda region: survey_road_trenches(
                              airport, law, carriageways, region),
                          band_setbacks(tuple(getattr(airport, "retaining_walls", ())
                                              or ())),
                          _end_barriers(airport)):
        regions.append(Region("graded_strip", z.ref, z.polygon, z.code_number,
                              z.code_letter, role_side(law, "graded_strip"),
                              "zone", z.zone, z.edge_kind, z.quay,
                              z.natural_shore, z.shore_wedge, z.shore,
                              runway_ref=z.runway_ref))
        edge_lines.extend(z.edge_lines)
    # #1661 (Q299 (a)): the hill over a retaining wall's upper face is
    # graded ground of its own, held at the wall's top (``wall_slope``)
    air_cells = [r.polygon for r in regions
                 if r.source != "zone" and r.side == "airside"]
    for ref, g in wall_slopes(tuple(getattr(airport, "retaining_walls", ()) or ()),
                              [r.polygon for r in regions if r.source == "zone"],
                              [r.polygon for r in regions if r.source != "zone"]
                              + [Polygon(c.ring, c.holes) for c in ribbon_cells]
                              + [Polygon(k) for k in classification.keepouts
                                 if len(k) >= 3],
                              law.tables.zones.adjacent_ground.groundside_cutback_m
                              + snap_margin_m(law), 2.0 * input_quantum_m(law),
                              weld=air_cells):
        regions.append(Region("graded_strip", ref, g, None, None,
                              role_side(law, "graded_strip"), "zone"))
    # #1915 (RULINGS 2026-11-06a (2)): the old-DEM fill's bank, crest to
    # toe, is graded ground of its own (``planar/fill_bank``)
    _bank = fill_bank_pieces(
        airport, [r.polygon for r in regions if r.source == "zone"],
        [r.polygon for r in regions if r.source != "zone"]
        + [Polygon(c.ring, c.holes) for c in ribbon_cells]
        + [Polygon(k) for k in classification.keepouts if len(k) >= 3],
        law.tables.zones.adjacent_ground.groundside_cutback_m + snap_margin_m(law),
        2.0 * input_quantum_m(law), float(law.tables.emit.design.edge_grid_m),
        water=shore_region(cells, getattr(airport, "dem", None), sea_only=False)
        if fill_model_of(airport) is not None else None)
    for ref, g in _bank:
        regions.append(Region("graded_strip", ref, g, None, None,
                              role_side(law, "graded_strip"), "zone"))
    # RULINGS 2026-11-30h (1): the strip between the zones and the road behind a
    # hung tunnel mouth is one ground with both (``planar/mouth_strip``)
    back_zone, back_step = back_road_zone(cells, [Polygon(c.ring, c.holes) for c in cells], law)
    held = [Polygon(c.ring, c.holes) for c in ribbon_cells]
    for ref, g in mouth_strips(
            back_zone, float(law.tables.structures.tunnel.object.entrance_skirt_m),
            [r.polygon for r in regions if r.source == "zone"],
            [r.polygon for r in regions if r.role in ROAD_ROLES or r.ref.startswith(BACK_REF)]
            + [p for p, c in zip(held, ribbon_cells, strict=True) if c.role in ROAD_ROLES],
            [r.polygon for r in regions] + held
            + [Polygon(k) for k in classification.keepouts if len(k) >= 3],
            2.0 * input_quantum_m(law)):
        regions.append(Region("graded_strip", ref, g, None, None,
                              role_side(law, "graded_strip"), "zone"))
    # #1971 v2 §3.2: a deck stack's ground (its caps, the ground under its
    # decks and round their ends) is graded ground of its own
    if getattr(airport, "deck_stacks", ()):
        _t_sg = time.perf_counter()
        _sg_notes: list[str] = []
        for ref, g in stack_ground_pieces(
                airport, [r.polygon for r in regions if r.source == "zone"],
                [r.polygon for r in regions if r.source != "zone"]
                + [Polygon(c.ring, c.holes) for c in ribbon_cells]
                + [Polygon(k) for k in classification.keepouts if len(k) >= 3],
                law.tables.zones.adjacent_ground.groundside_cutback_m + snap_margin_m(law),
                2.0 * input_quantum_m(law), float(law.tables.emit.design.edge_grid_m),
                law=law, airside=air_cells, notes=_sg_notes):
            regions.append(Region("graded_strip", ref, g, None, None,
                                  role_side(law, "graded_strip"), "zone"))
        print(f"    [stack-ground] {sum(1 for r in regions if is_stack_ground_ref(r.ref))} "
              f"piece(s) ({time.perf_counter() - _t_sg:.2f} s)"
              + "".join(f"; {n}" for n in _sg_notes))
    # #2090 C2: an AGP follower's ground floor (its plates and their
    # banks) is graded ground of its own, after the stack's (it yields)
    if getattr(airport, "agp_groups", ()):
        _t_ag = time.perf_counter()
        _ag_notes: list[str] = []
        for ref, g in agp_ground_pieces(
                airport, [r.polygon for r in regions if r.source == "zone"],
                [r.polygon for r in regions if r.source != "zone"]
                + [Polygon(c.ring, c.holes) for c in ribbon_cells]
                + [Polygon(k) for k in classification.keepouts if len(k) >= 3],
                law.tables.zones.adjacent_ground.groundside_cutback_m + snap_margin_m(law),
                2.0 * input_quantum_m(law), float(law.tables.emit.design.edge_grid_m),
                law=law, airside=air_cells,
                pads=[(r.ref, r.polygon) for r in regions if is_rigid_role(law, r.role)],
                ribbons=[Polygon(c.ring, c.holes) for c in ribbon_cells],
                notes=_ag_notes):
            regions.append(Region("graded_strip", ref, g, None, None,
                                  role_side(law, "graded_strip"), "zone"))
        _n_ag = sum(1 for r in regions if is_agp_ground_ref(r.ref))
        if _n_ag or _ag_notes:
            print(f"    [agp-ground] {_n_ag} piece(s) ({time.perf_counter() - _t_ag:.2f} s)"
                  + "".join(f"; {n}" for n in _ag_notes))
    # #1949 R3: a walled pit's open edge (a wall lower than the ground
    # behind it) takes a bank from its crest down to the lidar
    if banked_floors(floors):
        _t_pb = time.perf_counter()
        _pb_notes: list[str] = []
        for ref, g in pit_bank_pieces(
                floors, airport, [r.polygon for r in regions if r.source == "zone"],
                [r.polygon for r in regions if r.source != "zone"]
                + [Polygon(c.ring, c.holes) for c in ribbon_cells]
                + [Polygon(k) for k in classification.keepouts if len(k) >= 3],
                law.tables.zones.adjacent_ground.groundside_cutback_m + snap_margin_m(law),
                2.0 * input_quantum_m(law), float(law.tables.emit.design.edge_grid_m),
                law, airside=air_cells,
                ribbons=[Polygon(c.ring, c.holes) for c in ribbon_cells],
                notes=_pb_notes):
            regions.append(Region("graded_strip", ref, g, None, None,
                                  role_side(law, "graded_strip"), "zone"))
        print(f"    [pit-bank] {sum(1 for r in regions if is_pit_bank_ref(r.ref))} "
              f"piece(s) ({time.perf_counter() - _t_pb:.2f} s)"
              + "".join(f"; {n}" for n in _pb_notes))
    # #2141: the ground round a banked deck's corners, its bank blending
    # out over it (``planar/deck_skirt``)
    if decks:
        _sk_notes: list[str] = []
        for ref, g in deck_skirt_pieces(
                decks, regions,
                [Polygon(k) for k in classification.keepouts if len(k) >= 3],
                law.tables.zones.adjacent_ground.groundside_cutback_m + snap_margin_m(law),
                2.0 * input_quantum_m(law), float(law.tables.emit.design.edge_grid_m),
                law, notes=_sk_notes):
            regions.append(Region("graded_strip", ref, g, None, None,
                                  role_side(law, "graded_strip"), "zone"))
        _n_sk = sum(1 for r in regions if is_deck_skirt_ref(r.ref))
        if _n_sk:
            print(f"    [deck-skirt] {_n_sk} piece(s)" + "".join(f"; {n}" for n in _sk_notes))

    # §16g (10) (12) (1) THE AIRSIDE CELLS ARE NODED BEFORE ANY PAD EXISTS
    # (Fable 2026-09-16; RULINGS 2026-09-16b), and this SPLIT of the line
    # set is the whole rule.  Until now every region ring — the pads' among
    # them — went into ONE ``unary_union(..., grid_size=grid)``, and
    # snap-rounding is a GLOBAL operation: adding or removing any line can
    # move an unrelated vertex by up to half a cell, and a pad ring
    # crossing an airside ring splits that ring's edges outright.  MEASURED
    # at HECA (``tools/pad_airside_arm.py``, the clip arm against the
    # shipped one, ONE variable): 1,008 airside vertices gone and 283
    # minted, 228 of the minted ones over 1 m from ANY airside vertex of
    # the other arm and the leading class a node the two arms hold 0.500 m
    # apart — the grid's own half cell.  So: pass A nodes everything the
    # airside is made of, pass B adds the pads to THAT result.  The
    # airside's vertex set is then a function of the airside alone, which
    # is what §16g (10) (5) "airside is king" means at the vertex.
    pad_ix = {i for i, r in enumerate(regions) if is_rigid_role(law, r.role)}
    past = past_wall(cells)
    base_regions = off_floor([r for i, r in enumerate(regions) if i not in pad_ix], past, law,
                             float(grid))
    pad_regions = [r for i, r in enumerate(regions) if i in pad_ix]
    # RULINGS 2026-09-23a: the pad keeps its footprint and the APRON is cut
    # back to the pad edge (``apron_cut_to_pads``) — BEFORE pass A, so the
    # airside pass A nodes is already the cut one and the pad's edge is
    # the rim's own coordinates.
    keeps = bool(getattr(law.tables.structures.placement,
                         "pad_keeps_footprint", False))
    from .pad_terrace import pad_terrace_split
    if keeps:
        base_regions, pad_regions, _pad_clip = apron_cut_to_pads(
            base_regions, pad_regions, law, float(grid))
        # 19ag read again once the pads stand (#1302): an apron piece the
        # buildings leave beyond any aircraft is groundside
        from .reach_after_pads import unreachable_after_pads
        base_regions, _reach = unreachable_after_pads(base_regions, pad_regions,
                                                      law, airport, level_b=level_b)
        _pad_clip.update(_reach)
        # RULINGS 2026-09-28a (6) / 28b (#11): a pad welds to the apron it
        # FRONTS; a touching apron at another level is split off as a
        # declared terrace — at the one site the weld is made
        base_regions, pad_regions, _terr = pad_terrace_split(
            base_regions, pad_regions, law, getattr(airport, "dem", None), reg=reg)
        _pad_clip.update(_terr)
        # unit-platform spec §1 (2)-(4) (RULINGS 2026-09-28a (1)): a unit
        # pad fronting airside becomes a PLATFORM inside a COLLAR — minted
        # from the FINAL pad polygon (after the 23a cut and the 28b
        # terrace), so no airside vertex is created or moved
        from .group_up import upper_pad_reads
        from .platform import platform_split
        pad_regions, _plat = platform_split(base_regions, pad_regions, law,
                                            float(grid),
                                            getattr(airport, "dem", None),
                                            airport=airport, reg=reg,
                                            storey=_storey_lots(cells),
                                            seeds=level_seeds, shells=shells,
                                            upper=upper_pad_reads(cells),
                                            past=past)
        _pad_clip.update(_plat)
        _store_floor_yards(cells, reg)
        # #2279 step 2: a unit's landside kerb line on its block
        from .kerb_frontage import publish_kerbs
        publish_kerbs(cells, pad_regions, reg, airport, _pad_clip, law)
    # #1333: a covered cutting no lower level took leaves every pad
    # (``planar/covered_cut``; #1179: a pad never fills a cut)
    from .covered_cut import trim_uncut
    _cut_counts: dict = {}
    pad_regions = trim_uncut(pad_regions, airport, law, reg, _cut_counts)
    if keeps:
        _pad_clip.update(_cut_counts)
    if keeps:
        # owner RULINGS 2026-10-14n D2 (#709): a building on an apron that
        # reaches past its edge — the ground under that part is a shelf at
        # the apron's level inside a 1:3 collar (never airside)
        from .apron_shelf import shelf_regions
        pad_regions = list(pad_regions) + shelf_regions(
            base_regions, pad_regions, airport, law, float(grid), _pad_clip,
            late=[Polygon(c.ring, c.holes) for c in ribbon_cells])
        # owner RULINGS 2026-10-03e (#290): a viaduct's ramp LANDING takes
        # its own footprint out of the groundside lot / road it lands on
        from .landing import landing_cut
        base_regions = landing_cut(base_regions, pad_regions, law, _plat, reg=reg)
        # flat-pad spec v2 §3: THE STAND LINE — the held blocks' plateaus
        # cut out of the apron they front, off the blocks just minted
        from .pad_cut import plateau_cut
        base_regions, _plateau = plateau_cut(base_regions, pad_regions, law,
                                             airport, float(grid), reg=reg)
        _pad_clip.update(_plateau)
        # owner RULINGS 2026-11-10a (2) (#1950): a lot at a retaining wall's
        # foot steps down from the held pad it meets at a declared KERB
        # (``planar/foot_kerb``), cut out of the lot here
        from .foot_kerb import foot_kerbs
        base_regions, pad_regions = foot_kerbs(base_regions, pad_regions, airport, law,
                                               float(grid), reg, _pad_clip)
        # RULINGS 2026-12-04f (B2): the final pad outlines sliced at their
        # group's flat underside levels, a riser inside the object between
        # (``planar/underside_slices``)
        from .underside_slices import slice_pads
        pad_regions = slice_pads(pad_regions, base_regions, airport, law, float(grid), reg,
                                 _pad_clip)

    # #1971 v2 §3.4: a road's ribbon carries a vertex every sample step
    # where it comes off a deck stack's end (``planar/stack_ground``)
    end_zone, end_step = deck_end_road_zone(airport, law)
    # RULINGS 2026-11-30h: and beside a hung tunnel mouth's back (``back_zone``)
    # #2070: a road's ring chord follows its ground (``planar/ground_chords``),
    # never on the designed ramp it leaves an airside contact on; a
    # structure's deck or ramp states its own level, never the ground's
    from ..law.tables import contact_roles
    _contact = contact_roles(law)
    ground = road_ground_densifier(airport, law, [
        r.polygon for r in (*base_regions, *pad_regions) if r.role in _contact])
    stated = {c.ref for c in classification.cells if c.kind == "structure"
              or (c.evidence or {}).get("pavement_deck")}
    # #1918 R3/R4-1: a PAD ROAD's kerb vertex gains its OPPOSITE — a station
    # at its foot on the facing chord (``chords.abeam_stations``), never on
    # or by a contact or rigid rim; the stage-1, base and gap maps hold none
    pad_refs = {c.ref for c in classification.cells if is_pad_road_cell(c)}
    _keep_off = near_any([r.polygon for r in (*base_regions, *pad_regions)
                          if r.role in _contact or is_rigid_role(law, r.role)],
                         float(snap_margin_m(law))) if pad_refs else None
    _abeam = (float(law.tables.emit.road_contact.pair_lateral_m),
              float(law.tables.emit.identity.min_distinct_spacing_m))

    def _ring_lines_of(rs) -> list[LineString]:
        out: list[LineString] = []
        for r in rs:
            cap = chord_cap_m(law, r.role)
            for ring in ring_lines(tuple(r.polygon.exterior.coords)[:-1],
                                   [tuple(h.coords)[:-1] for h in r.polygon.interiors],
                                   cap):
                if ground is not None and r.role in ROAD_ROLES and r.ref not in stated:
                    ring = ground(ring)
                if end_zone is not None and r.role in ROAD_ROLES:
                    ring = densify_within(ring, end_zone, end_step)
                if back_zone is not None and (r.role in ROAD_ROLES or r.source == "zone"):
                    ring = densify_within(ring, back_zone, back_step)
                if r.ref in pad_refs and r.role in ROAD_ROLES and r.ref not in stated:
                    ring = abeam_stations(ring, *_abeam, face=r.polygon,
                                          keep_off=_keep_off)
                if len(ring) >= 2:
                    out.append(LineString(ring))
        return out

    # #770: the ZONES are not in pass A — pass A0 is the airside alone
    # (``planar/zone_pass``); the zones join its result below
    zone_regs = [r for r in base_regions if r.source == "zone"]
    base_regions = [r for r in base_regions if r.source != "zone"]
    lines: list[LineString] = _ring_lines_of(base_regions)

    sources: list[SourceLine] = [SourceLine("runway_profile", ref, line)
                                 for ref, line in ridges]
    cap_pav = law.tables.emit.chords.pavement_max_chord_m
    for cl in classification.cut_lines:
        if len(cl.points) >= 2:
            sources.append(SourceLine(cl.kind, cl.ref,
                                      LineString(densify(cl.points, cap_pav)),
                                      cl.code_letter))
    lines.extend(s.line for s in sources)
    bands = seam_bands(airport, regions, law.tables.emit.seam.half_width_m)
    lines.extend(LineString(b.exterior.coords) for b in bands)
    # #2065 A3 rule 6: a graded bridge end's corridor CUTS the faces it
    # crosses (its sides and a cross line every sample step), so a cell it
    # runs over (a groundside lot with no vertex in the corridor) carries
    # the vertices R6 holds on the ramp; never through airside or a structure
    from ..law.tables import is_structure_role
    lines.extend(bridge_corridor_lines(airport, law, [
        r.polygon for r in (*base_regions, *pad_regions)
        if r.side == "airside" or is_structure_role(law, r.role) or is_rigid_role(law, r.role)]))

    # PASS A — Node at full precision, snap the ONE result to the grid, then
    # node AGAIN under the grid's precision model: snap-rounding can create
    # new crossings between previously noded segments, and polygonize needs
    # a fully noded set.  NO PAD IS IN THIS SET.
    noded_a = shapely.unary_union(unary_union(lines), grid_size=grid)
    if noded_a.geom_type == "LineString":
        noded_a = MultiLineString([noded_a])
    air = shapely.set_precision(airside_union(base_regions, law), grid)

    # PASS B — the pads, clipped BY the airside cells pass A just fixed and
    # taking THEIR nodes (§16g (10) (12) (1)).  ``air`` is pass A's own
    # airside union put on the grid, so the pad's clipped boundary is the
    # airside's boundary coordinate for coordinate — the WELD of §16g (10)
    # (6), one coordinate one unknown — and the rim the crossing points
    # quantise to is the ARRANGEMENT's node set, not the region ring's
    # (which stands a full 60 m chord apart and is why 75 of HECA's
    # crossings had no node to reach).
    nodes_a = _node_coords(noded_a)
    rim = build_rim(air, law, nodes_a)
    if not keeps:
        pad_regions, _pad_clip = airside_clip(pad_regions, law, air=air,
                                              nodes=nodes_a, rim=rim)
    regions = base_regions + pad_regions
    # THE DENSIFIER MAY NOT NODE THE RIM EITHER.  A clipped pad's boundary
    # RUNS ALONG the airside boundary between its two crossing points, and
    # ``ring_lines`` densifies every ring at its role's chord cap — so the
    # `building` cap's own midpoints land ON airside edges the airside cap
    # spaced differently and SPLIT them.  A coordinate of a pad ring that
    # lies on the rim without being one of pass A's nodes is therefore
    # dropped: the straight run between two rim nodes IS the airside edge,
    # which is the weld (12) (1) asks for and nothing else.
    own_pad_coords = {(float(x), float(y)) for r in pad_regions
                      for ring in (r.polygon.exterior, *r.polygon.interiors)
                      for x, y in ring.coords}
    pad_lines, _dropped_mid = _drop_rim_midpoints(_ring_lines_of(pad_regions),
                                                  rim, set(nodes_a),
                                                  own_pad_coords,
                                                  float(grid) if keeps else 0.0)
    _pad_clip["rim_midpoints_dropped"] = _dropped_mid
    if pad_lines:
        noded = shapely.unary_union(
            unary_union([noded_a, *pad_lines]), grid_size=grid)
        if noded.geom_type == "LineString":
            noded = MultiLineString([noded])
    else:
        noded = noded_a
    # §16g (10) (12) (2) THE RE-NODE CENSUS, at the derivation site: the
    # nodes standing inside or on the airside union BEFORE the pads against
    # the ones standing there AFTER.  ``deleted`` and ``minted`` are both
    # the defect; the bar is 0.
    _pad_clip.update(_renode_counts(nodes_a, _node_coords(noded), air))
    # PASS A1 (#770) — THE ZONES join the finished airside and its pads,
    # taking THEIR rim nodes and running nothing along or inside them
    # (``planar/zone_pass``): a zone-width change moves no airside vertex
    from .zone_pass import join_zones
    air_nodes = set(_node_coords(noded))
    hold = shapely.set_precision(unary_union(
        [air, *(r.polygon for r in pad_regions)]), grid)
    noded, _zone_counts = join_zones(noded, zone_regs, hold, law, float(grid),
                                     _ring_lines_of)
    _pad_clip.update(_zone_counts)
    regions = base_regions + zone_regs + pad_regions
    ribbon_cells = _yards_with_a_level(ribbon_cells, reg, _pad_clip)
    frozen = None
    if ribbon_cells:
        from .ribbons import _ribbons_pass_c   # lazy: ribbons imports this module
        nodes_b = _node_coords(noded)
        from .covered_cut import covered_cut_taken
        noded, regions, frozen, air_f, base_order = _ribbons_pass_c(
            ribbon_cells, noded, noded, [], regions, bands, law, keeps,
            float(grid), _ring_lines_of, _pad_clip, reg, air_nodes=air_nodes,
            cut=covered_cut_taken(airport, law, pad_regions, reg),
            walls=getattr(airport, "wall_shade", None))
        if frozen is not None:
            _pad_clip.update({f"ribbon_{k}": v for k, v in _renode_counts(
                nodes_b, _node_coords(noded),
                shapely.set_precision(air_f, float(grid))).items()})
    pad_airside = reg.pad_airside
    pad_airside.clear()
    pad_airside.update(_pad_clip)
    (faces, dropped, dropped_seam, merged, absorbed, detached, zs_dissolved,
     zs_dropped, zs_area, zs_rows, holes_gone, _polys) = _faces_of_lazy()(
        noded, regions, bands, law, keeps, frozen,
        air_f if frozen is not None else None,
        base_order[0] if frozen is not None else None,
        base_order[1] if frozen is not None else None, reg=reg,
        air_nodes=air_nodes, walls=getattr(airport, "wall_shade", None))
    if frozen is not None:
        # 30aa rule 10 / 30z (1) AT THE DERIVATION SITE: the airside's own
        # vertex set (aircraft pavement + pads) with the ribbons against the
        # one the arrangement WITHOUT them finished with — both 0 is the bar
        from .ribbons import airside_vertex_set
        _after = airside_vertex_set(faces, law)
        pad_airside["ribbon_airside_added"] = len(_after - base_order[2])
        pad_airside["ribbon_airside_removed"] = len(base_order[2] - _after)
    return Arrangement(faces, noded, sources, regions, dropped, grid,
                       bands, dropped_seam, weld, merged,
                       tuple(edge_lines), erep, holes_gone,
                       absorbed, detached,
                       zs_dissolved, zs_dropped, zs_area, zs_rows,
                       registries=reg, road_yield=tuple(yields))



#: A region whose outline stands within this many m of another's is drawn
#: inside it (the ring buffer of ``geom.containment.sets_inside_one_ring``).
#: Two overlaps within this many m² of each other are ONE overlap (a tie).
CLAIM_TIE_M2 = 1e-6
CLAIM_CONTAIN_M = 1e-3


def _claiming_region(poly: Polygon, regions: "list[Region]", hits,
                     law: Law) -> "tuple[Region | None, float]":
    """The region a polygonised face belongs to: the LARGEST overlap, and on
    a TIE the region drawn INSIDE the other (containment), then the senior
    role (``precedence.toml`` authority order), then the smaller region,
    then the ref.

    Issue #81: two overlapping cells (KCLT ``dsf:pol52`` parking lot over
    ``dsf:pol10`` apron) overlap a 59 m² face by EXACTLY the same area, and
    the old strict ``>`` kept whichever the STRtree query returned first.
    The query order is the tree's packing, a function of EVERY region at
    the airport, so a pad outline 2.4 km away flipped the face between
    parking lot and apron and re-drew the stage-1 airside problem around
    it.  The tie-break reads only the two regions, never an index.

    Issue #85, RULINGS 2026-09-29f: CONTAINMENT precedes SENIORITY.  A
    region drawn wholly inside another (a ``tunnel_trench`` inside an apron,
    an island inside a pad hole) claims its own footprint; seniority breaks
    ties only between regions neither of which contains the other.  A tied
    candidate that wholly contains another tied candidate (and is not
    itself contained by it: identical outlines stay tied) steps aside."""
    cands: list[tuple[float, Region]] = []
    for j in hits:
        r = regions[int(j)]
        a = poly.intersection(r.polygon).area
        if a > 0.0:
            cands.append((a, r))
    if not cands:
        return None, 0.0
    # 30aa (#100): a mapped-road RIBBON claims its footprint FROM THE ZONE it
    # lies in (the flush cut, no stand-off): the zone region never saw the
    # ribbon, and the face's densified, snap-rounded edges overlap the raw
    # ribbon by a few m² less than the zone around it (measured HECA
    # ``small_roads:-3890#3``: 560.8 vs 568.0 of 571.9 m²)
    rib = [(a, r) for a, r in cands if a >= 0.5 * poly.area and is_late_cell(r)]
    if rib and all(r.source == "zone" or is_late_cell(r) for _a, r in cands):
        return max(rib, key=lambda t: (t[0], str(t[1].ref)))[::-1]
    top = max(a for a, _ in cands)
    tied = [(a, r) for a, r in cands if top - a <= CLAIM_TIE_M2]
    if len(tied) > 1:
        tied = _innermost(tied)
    a, r = min(tied, key=lambda t: (authority_rank(law, t[1].role),
                                    t[1].polygon.area, str(t[1].ref),
                                    t[1].polygon.wkb))
    return r, a


def _innermost(tied: "list[tuple[float, Region]]"
               ) -> "list[tuple[float, Region]]":
    """The tied candidates no other tied candidate is drawn inside
    (RULINGS 2026-09-29f).  ``inside[i][j]``: region i's outline stands
    whole inside region j's exterior ring."""
    rings = [list(r.polygon.exterior.coords) for _a, r in tied]
    n = len(tied)
    inside = [[False] * n for _ in range(n)]
    for j in range(n):
        others = [i for i in range(n) if i != j]
        hit = sets_inside_one_ring([rings[j]], [rings[i] for i in others],
                                   CLAIM_CONTAIN_M)
        for i, h in zip(others, hit):
            inside[i][j] = h
    keep = [tied[j] for j in range(n)
            if not any(inside[i][j] and not inside[j][i]
                       for i in range(n) if i != j)]
    return keep or tied


def dissolve_degenerate_holes(faces: list[tuple[Polygon, Region]], sep_m: float,
                              area_min_m2: float
                              ) -> tuple[list[tuple[Polygon, Region]], int]:
    """THE DEGENERATE HOLE (RULINGS 2026-09-10h (1)): a face's interior ring
    that is NOWHERE as wide as ``terrace.separation_m`` — the width at which
    a gap is still one shape, so a hole under it is not a gap at all — or
    under ``area_min_m2`` (``identity.min_distinct_spacing_m²``, the smallest
    area two distinct vertices can bound) is DEGENERATE GEOMETRY, dissolved
    into its own face here.  It never becomes a vertex set.

    WHY, measured at LEMD (RULINGS 2026-09-10h): way −10892, a 35 m × 0.5 m,
    3-vertex hole in apron ``pav16``, emitted 16.3 m BELOW the apron it sits
    inside (582.7 against a DEM of 599.0) and coned to over 265 × 240 m of
    mesh — the owner's "large apron dip".  Such a ring's vertices bound no
    face law and no design target, and every triangle the face's
    triangulation gives them is obtuse enough that the cotangent Laplacian
    CLAMPS its weight (``solve/rows._cotangent_laplacian``): the columns
    reach the least-squares solve carrying no row at all, so their value is
    whatever the min-norm solution leaves there — which is why the same
    three vertices, at byte-identical coordinates, moved 7.6 m between two
    arms that changed nothing near them.

    A hole is dissolved only when NO kept face lies inside it: a real inner
    face (a pad, a trench floor) keeps its hole however thin the ring, and
    the two faces never overlap.  ``buffer(-sep/2)`` empty is the width
    test — the ring cannot hold a disc of diameter ``sep_m`` anywhere, i.e.
    it is nowhere as wide as the separation.  Returns the faces and the
    number of holes dissolved."""
    if not faces or (sep_m <= 0.0 and area_min_m2 <= 0.0):
        return faces, 0
    inner = STRtree([p for p, _r in faces])
    out: list[tuple[Polygon, Region]] = []
    gone = 0
    for i, (poly, region) in enumerate(faces):
        if not poly.interiors:
            out.append((poly, region))
            continue
        keep: list = []
        for h in poly.interiors:
            hp = Polygon(h)
            if not hp.is_valid:
                hp = hp.buffer(0)
            degenerate = (hp.is_empty or hp.area < area_min_m2
                          or (sep_m > 0.0 and hp.buffer(-0.5 * sep_m).is_empty))
            if degenerate and not _holds_a_face(hp, faces, inner, i):
                gone += 1
                continue
            keep.append(h)
        out.append((poly if len(keep) == len(poly.interiors)
                    else Polygon(poly.exterior, keep), region))
    return out, gone


def _holds_a_face(hole: Polygon, faces: list[tuple[Polygon, Region]],
                  tree: STRtree, self_i: int) -> bool:
    """A kept face other than ``faces[self_i]`` lies inside ``hole``."""
    if hole.is_empty:
        return False
    for j in tree.query(hole, predicate="intersects"):
        j = int(j)
        if j == self_i:
            continue
        if hole.contains(faces[j][0].representative_point()):
            return True
    return False


def merge_slivers(faces: list[tuple[Polygon, Region]], area_max: float,
                  width_max: float = 0.0
                  ) -> tuple[list[tuple[Polygon, Region]], int]:
    """THE SLIVER MERGE (RULINGS 2026-09-08d (4a); spec heca-v1-parity §4 /
    §6.3): a face under ``area_max`` (``(identity.min_distinct_spacing_m ×
    terrace.sliver_area_factor)²``) whose ring shares a boundary run with a
    face of the SAME region (same role, same ref — one cell the noding cut
    twice) is a classification artefact, never a cell of its own: it is
    unioned into that neighbour (the largest sharing one).  HECA pav131
    face 269 (3 nodes, 9.8 m², 47 m along face 215's edge) became a
    terrace joint of 6.2 m at the owner's site.  Returns the faces and
    the number merged.

    AREA ALONE DOES NOT READ A HAIRLINE (lane ``v2hecastep``, 2026-09-16;
    the §41 (4) lesson of RULINGS 2026-09-14g item 4 — "use the INSCRIBED
    circle" — applied to the same-region merge).  HECA's app-1.0.344
    ``runway_step`` DEFECT stood on face 37, a **0.50 m wide** strip of
    05C/23C **80.1 m** along face 14's own boundary, left where object
    pavement ``dsf:objpav100``'s ring runs a half metre inside the
    runway's: 20.7 m², which clears the 16 m² area gate, so the merge
    never looked at it and the solve gave its two long sides different
    levels (0.684 / 0.571 / 0.342 m apart — three of the four DEFECT
    rows).  ``width_max`` (the weld's own ``identity.weld_spacing_m``:
    the width below which two pavement boundaries ARE one boundary,
    RULINGS 2026-09-04u) merges such a face WHATEVER its area — it is
    the sliver the weld exists to prevent, read after the noding.  The
    inscribed circle is computed only for a face whose mean width
    (``2A/P``) is already under twice the bound, so the pass costs
    nothing on the faces that are not candidates."""
    if (area_max <= 0.0 and width_max <= 0.0) or len(faces) < 2:
        return faces, 0

    def _hairline(poly: Polygon) -> bool:
        if width_max <= 0.0:
            return False
        per = poly.length
        if per <= 0.0 or 2.0 * poly.area / per >= 2.0 * width_max:
            return False
        return inscribed_width_m(poly) < width_max

    polys = [p for p, _r in faces]
    tree = STRtree(polys)
    keep = list(faces)
    merged = 0
    for i, (poly, region) in enumerate(faces):
        if keep[i] is None or (poly.area >= area_max and not _hairline(poly)):
            continue
        best = None
        best_len = 0.0
        for j in tree.query(poly, predicate="intersects"):
            j = int(j)
            if j == i or keep[j] is None:
                continue
            pj, rj = keep[j]
            if rj.role != region.role or rj.ref != region.ref:
                continue
            shared = poly.boundary.intersection(pj.boundary).length
            if shared > best_len:
                best, best_len = j, shared
        if best is None or best_len <= 0.0:
            continue
        pj, rj = keep[best]
        u = pj.union(poly)
        if u.geom_type != "Polygon":
            u = max(shapely.get_parts(u), key=lambda g: g.area)
        keep[best] = (u, rj)
        keep[i] = None
        merged += 1
    return [f for f in keep if f is not None], merged


def dissolve_sliver_zones(faces: list[tuple[Polygon, Region]],
                          area_min_m2: float, width_min_m: float,
                          host_roles: tuple[str, ...] = (),
                          refuse_roles: tuple[str, ...] = (),
                          frozen: "set | None" = None,
                          hosts_seen: "dict | None" = None,
                          air_nodes: "set | None" = None,
                          slot=None
                          ) -> tuple[list[tuple[Polygon, Region]], int, int,
                                     float, tuple]:
    """§41 (4) — A SLIVER ZONE STRIP IS DISSOLVED (owner RULINGS
    2026-09-14c item 4; attributed RULINGS 2026-09-14g item 4).

    An adjacent-ground ZONE face under ``area_min_m2`` or narrower than
    ``width_min_m`` at its widest place (:func:`inscribed_width_m`) has
    nowhere to put the transition it exists to carry: it takes whatever
    its own zone bound gives it and stands proud of the pavement all
    round it.  HECA shape 1035 — ``adjacent_ground:taxi:E:zone1#38``,
    15.7 m², 2.16 m wide, hole 0 of ``cross_connector:pav115`` at
    30.1110278, 31.4062316 — sat at 105.86-106.01 inside a taxiway at
    104.4: +1.3-1.6 m over 7 m, ≈ 23 %, the owner's hump.

    It is UNIONED INTO THE FACE IT BORDERS LONGEST — an aircraft-pavement
    face (``host_roles``) first, then any other cell, then a neighbouring
    zone face, never a RIGID one (``refuse_roles``: a building pad is one
    level for the body that stands on it, and 4.4 m² of adjacent ground
    welded onto its footprint is a pad the owner never authored) — HERE,
    at the single derivation site, so the host's hole is
    never cut, no consumer downstream ever sees the strip, and nothing has
    to veto it per-consumer (owner RULINGS 2026-08-30l).  A sliver that
    borders NOTHING (9 of HECA's 57 touch no face at all) has no host to
    dissolve into and is DROPPED, exactly as a face no region claims is
    dropped: the DEM owns it.

    Smallest-first, so a chain of slivers resolves into the body and never
    into each other.  Returns ``(faces, dissolved, dropped, area_m2,
    rows)``.

    ``frozen`` (RULINGS 2026-09-30aa rules 9-10, #100): the node set pass A
    fixed.  A sliver carrying a coordinate pass B added (a mapped-road
    ribbon cut it) never grows an aircraft-pavement host — that would give
    the airside a vertex it does not have without the ribbon; it takes
    the next host, else the DEM owns it.  A sliver pass A made alone
    dissolves exactly as it always did — into the host it took there
    (``hosts_seen``: sliver geometry -> host ref, recorded by that run and
    read back by this one, so an order-broken tie resolves the same).

    ``air_nodes`` (#770, *airside is king*): the node set the AIRSIDE
    fixed alone (``build_arrangement``'s pass A0, before any zone).  A
    sliver carrying a coordinate outside it never grows an aircraft-
    pavement host either — the zone's own nodes would become airside
    vertices, so a zone-width change would re-node the pavement (measured
    CYXY: the last 9 gone / 17 new airside vertices of a 5 m change).

    ``slot`` (#1934 R3, RULINGS 2026-11-16d / 13x (1)): the retaining walls'
    footprints grown one identity-grid step (``model/wall_reach.wall_slot``).  A
    sliver lying mostly in it is the step between a wall's two levels: no
    GROUNDSIDE host takes it (a road dissolved across the wall reaches the
    upper side's rim and climbs to it -- KLAX ``big_roads:-1143`` took
    taxi F's 1 m zone sliver between the apron rim and the road at the
    ``Fence_Terminal_1.obj`` wall, 34.8 m beside 33.6 m); an airside host
    may, else the DEM owns it and the step stands inside the slot."""
    if (area_min_m2 <= 0.0 and width_min_m <= 0.0) or not faces:
        return faces, 0, 0, 0.0, ()
    tree = STRtree([p for p, _r in faces])
    keep: list[tuple[Polygon, Region] | None] = list(faces)
    hosts = set(host_roles)
    refused = set(refuse_roles)
    # a wall's fill is held at the wall's top, narrow by construction (#1600);
    # so is a deck end's apron beside the road it carries off the deck (#1971
    # v2 §3.2: dissolved into the bank, the bank's triangles reached a D3
    # station from a toe vertex 13 m out, 0.63 m under the plate)
    order = sorted((i for i, (_p, r) in enumerate(faces)
                    if r.source == "zone" and not is_wall_fill_ref(r.ref)
                    and not is_stack_apron_ref(r.ref)),
                   key=lambda i: faces[i][0].area)

    def _thawed(poly) -> bool:
        fixed = air_nodes if air_nodes is not None else frozen
        return fixed is not None and any(
            (float(x), float(y)) not in fixed
            for ring in (poly.exterior, *poly.interiors) for x, y in ring.coords)
    dissolved = dropped = 0
    area = 0.0
    rows: list[tuple] = []
    for i in order:
        if keep[i] is None:
            continue
        poly, region = keep[i]
        width = inscribed_width_m(poly)
        if poly.area >= area_min_m2 and width >= width_min_m:
            continue
        best = None
        best_rank = None
        thawed = _thawed(poly)
        stepped = slot is not None and not slot.is_empty and \
            poly.intersection(slot).area >= 0.5 * poly.area
        key = shapely.normalize(poly).wkb if hosts_seen is not None else None
        want = hosts_seen.get(key) if (hosts_seen is not None and frozen is not None) else None
        for j in tree.query(poly, predicate="intersects"):
            j = int(j)
            if j == i or keep[j] is None:
                continue
            pj, rj = keep[j]
            if rj.role in refused or (thawed and rj.role in hosts) or \
                    (stepped and rj.side == "groundside"):
                continue
            try:
                shared = poly.boundary.intersection(pj.boundary).length
            except Exception:                              # pragma: no cover
                continue
            if shared <= 0.0:
                continue
            tier = (0 if rj.role in hosts else
                    (1 if rj.source != "zone" else 2))
            # A TIE READS ONLY THE TWO CANDIDATES (the issue #81 rule of
            # ``_claiming_region``): two hosts bordering the sliver by the
            # SAME length were decided by the STRtree's query order — a
            # function of every face at the airport — so a plateau cut
            # 300 m away flipped HECA's ``zone1#44`` between
            # ``dsf:objpav85`` and ``route21`` and re-noded both (#150)
            rank = (tier, -round(shared, _SHARED_TIE_DP), str(rj.role),
                    str(rj.ref), round(pj.area, _SHARED_TIE_DP))
            if want is not None and rj.ref == want:
                rank = (-1, -round(shared, _SHARED_TIE_DP), str(rj.role),
                        str(rj.ref), round(pj.area, _SHARED_TIE_DP))
            if best_rank is None or rank < best_rank:
                best, best_rank = j, rank
        area += poly.area
        if best is None:
            keep[i] = None
            dropped += 1
            rows.append((region.ref, round(poly.area, 1), round(width, 2), None))
            continue
        pj, rj = keep[best]
        if hosts_seen is not None and frozen is None:
            hosts_seen[key] = rj.ref
        u = pj.union(poly)
        if u.geom_type != "Polygon":
            u = max(shapely.get_parts(u), key=lambda g: g.area)
        keep[best] = (u, rj)
        keep[i] = None
        dissolved += 1
        rows.append((region.ref, round(poly.area, 1), round(width, 2),
                     f"{rj.role}:{rj.ref}"))
    return ([f for f in keep if f is not None], dissolved, dropped,
            round(area, 1), tuple(rows))


def absorb_enclosed_pavement(faces: list[tuple[Polygon, Region]],
                             roles: tuple[str, ...],
                             min_frac: float = ENCLOSED_MIN_FRAC,
                             mouth_m: float = 0.0,
                             own_family: _t.Collection[str] = ()
                             ) -> tuple[list[tuple[Polygon, Region]], int, int]:
    """§41 (1) — A PAVEMENT FACE INSIDE A PAVEMENT FACE IS A HOLE OF IT
    (owner RULINGS 2026-09-13co item 2; attributed RULINGS 2026-09-13cs
    item 2; spec §41).  A pavement face at least ``min_frac`` of whose own
    area lies inside another, LARGER pavement face's EXTERIOR RING is that
    face's hole: it contributes no rows of its own and the outer face's law
    governs every vertex in it.  A cross-connector inside a parallel is the
    parallel.  Implemented as an absorption into the host face, so there is
    one face, one role, one ref and one law — no boundary between them for
    a step to stand on.

    THE FRAME IS THE HOST'S EXTERIOR RING, NOT ITS SOLID, and that is the
    whole reading.  The enclosed face sits in a HOLE of the host (the
    arrangement is a partition: a face never overlaps another), so the
    hole-aware intersection of the two is 0 m² BY CONSTRUCTION and a
    solid-frame test finds nothing.  Measured on the owner's 1.0.329 HECA
    patch: 22 faces stand at ≥ 95 % inside another pavement face's ring,
    every one of them at 0.000 solid fraction; 21 of the 22 share that
    face's boundary.

    WHY IT IS A DEFECT (the owner's site 30.1312203, 31.3983896).
    ``cross_connector:pav77`` (895 m²) is a notch in ``primary_parallel:
    pav73``'s ring, pinned at 65.5 m while the parallel around it holds
    68–69.5 m: the parallel's OWN surface has to ramp 65.7 → 68.05 m over
    21 m — 11 % across a code-F taxiway against a 1.5 % cap — and the
    census sees no row, because each face is lawful on its own.

    TWO NARROWINGS, BOTH MEASURED, BOTH REPORTED.

    (a) A face that shares NO boundary run with its host is NOT absorbed —
    the union would be two disjoint pieces, which no face can be.  That is
    an island in the middle of a taxiway loop (HECA ``apron:pav5``,
    2,362 m², 12.97 m off ``cross_connector:pav67``'s solid), not a notch
    cut into a body; it is counted as ``enclosed_detached``.

    (b) A face whose contact with its host is no wider than ``mouth_m``
    (``emit.terrace.narrow_mouth_max_m``) is NOT absorbed: by the owner's
    OWN body law (RULINGS 2026-09-08k, ``planar/shapes.py``) "a neck
    narrower than the mouth … separates two bodies", and a step between
    two bodies is LAWFUL.  Absorbing across a narrow mouth outlaws a
    lawful terrace and the solve cannot deliver it.  MEASURED, and this is
    why the gate is here: at CYXY the ONE contained face is
    ``apron:pav21#204`` (528 m²) reached through a 9.31 m mouth, and
    absorbing it moved the control airport's ``airside_no_step`` from 39
    rows to 54 — 10 rows over 0.5 m to 26, worst 1.96 m — with the v1
    oracle unmoved at 39 (the flatness the merge demanded, which no solve
    could meet).  With the gate CYXY absorbs nothing.  HECA's
    ``cross_connector:pav77`` shares 103.54 m with ``primary_parallel:
    pav73`` and passes it by an order of magnitude.

    (c) A face of the ``own_family`` roles (the RUNWAY family, #2244) is
    absorbed only into a host of that family.  The runway is the apt.dat's
    own definition, senior to every pavement round it: a pack that paints
    ONE pavement polygon over the whole field (EKVG, Faroes4XPlane: the
    runway slab inside a DSF pavement read as ``junction``) left the runway
    smaller than its host, and smallest-first folded the whole slab into
    the junction — no runway role, no runway law.  The runway stays its
    own face; the host keeps the hole.

    Smallest first, so a chain of nested notches folds into the outermost
    body.  Returns the faces, how many were absorbed and how many enclosed
    faces were refused for being detached."""
    if len(faces) < 2 or not roles:
        return faces, 0, 0
    role_set = set(roles)
    own = frozenset(own_family)
    polys = [p for p, _r in faces]
    tree = STRtree(polys)
    keep: list[tuple[Polygon, Region] | None] = list(faces)
    #: union-find: which face each original index now lives in
    home = list(range(len(faces)))


    absorbed = detached = 0
    from ..model.helipad import is_helipad_ref
    from ..model.planar import PLATEAU_MARK
    for i in sorted(range(len(faces)), key=lambda k: polys[k].area):
        if keep[i] is None or faces[i][1].role not in role_set:
            continue
        # flat-pad spec v2 §3 (consumer row P22, lane flatpad128v3 — NOT in
        # the spec's table, reported for the author's ruling): a PLATEAU
        # piece is enclosed in its apron's ring BY CONSTRUCTION and is its
        # own face — absorbing it would erase the stand line it states
        if PLATEAU_MARK in str(faces[i][1].ref):
            continue
        # #2324: a helipad pad is its own face, ONE level of its own
        if is_helipad_ref(faces[i][1].ref):
            continue
        poly = keep[i][0]
        if poly.area <= 0.0:
            continue
        best = None
        best_shared = 0.0
        saw_host = False
        # a BOUNDING-BOX query, not ``intersects``: the enclosed face lies
        # in the host's HOLE, so the two are disjoint as solids
        for j in tree.query(poly):
            j = find_root(home, int(j))
            if j == i or keep[j] is None:
                continue
            pj, rj = keep[j]
            if rj.role not in role_set or pj.area <= poly.area:
                continue
            if faces[i][1].role in own and rj.role not in own:
                continue        # (c) the runway is no other role's hole
            try:
                inside = poly.intersection(Polygon(pj.exterior)).area
            except Exception:                             # pragma: no cover
                continue
            if inside < min_frac * poly.area:
                continue
            saw_host = True
            shared = poly.boundary.intersection(pj.boundary).length
            if shared <= float(mouth_m):
                continue        # a neck, not a notch: two bodies (08k)
            if shared > best_shared:
                best, best_shared = j, shared
        if best is None:
            detached += 1 if saw_host else 0
            continue
        pj, rj = keep[best]
        u = pj.union(poly)
        if u.geom_type != "Polygon":
            u = max(shapely.get_parts(u), key=lambda g: g.area)
        keep[best] = (u, rj)
        keep[i] = None
        home[i] = best
        absorbed += 1
    return [f for f in keep if f is not None], absorbed, detached


def _degree_offset(to_xy, lon: float, lat: float, along_lon: bool,
                   metres: float) -> float:
    """Degrees of ``lon`` (or ``lat``) that measure ``metres`` in the frame
    at ``(lat, lon)`` — the local scale, read from the frame's OWN forward
    transformer so the band is offset in the same map the patch is emitted
    in.  ``1.0`` degrees where the scale cannot be read (a degenerate
    frame): the caller then buffers as before."""
    eps = 1.0e-4
    x0, y0 = to_xy(lon, lat)
    x1, y1 = (to_xy(lon + eps, lat) if along_lon else to_xy(lon, lat + eps))
    d = math.hypot(x1 - x0, y1 - y0)
    return metres * eps / d if d > 1.0e-12 else 1.0


def seam_bands(airport: Airport, regions: list[Region], half_width_m: float
               ) -> list[Polygon]:
    """One band per integer latitude / longitude line crossing the
    regions' extent: the graticule line sampled every 25 m in the frame
    (a tmerc image of a parallel is not straight).

    THE BAND IS SYMMETRIC ABOUT THE GRATICULE LINE IN THE EMITTED FRAME
    (§38 (3)/13an (b); owner RULINGS 2026-09-13an).  Until 13an the band
    was ``LineString(pts).buffer(half_width_m)`` — a buffer of the tmerc
    IMAGE of the line, offset by ``half_width_m`` of frame metre.  Measured
    at SPLP that band's edges came back at **+5.0228 / −4.9754 m** of
    emitted longitude (centre 0.0237 m east, growing to 0.0287 m over
    1.1 km of latitude): the ``pyproj`` round trip is not the identity on
    the line itself.  The two 5.0 m bank collars then met at +0.0229 and
    +0.0245 m and left a ~1.6 mm HAIRLINE CRACK, the bank foot followed
    it, and Triangle4XP split that segment 16,298 times against the
    unsplittable tile border — the SPLP texture tear.

    So each edge is built as its OWN polyline, at the graticule value
    ± the DEGREES that measure ``half_width_m`` there
    (:func:`_degree_offset`), and the band is the polygon between them:
    the round trip carries both edges equally, so the emitted band is
    symmetric to the frame's own scale error rather than to none of it.
    """
    if not regions or half_width_m <= 0.0:
        return []
    to_xy, to_ll = airport.frame.transformers()
    xmin, ymin, xmax, ymax = unary_union([r.polygon for r in regions]).bounds
    margin = 2.0 * half_width_m
    xmin, ymin, xmax, ymax = xmin - margin, ymin - margin, xmax + margin, ymax + margin
    corners = [to_ll(x, y) for x in (xmin, xmax) for y in (ymin, ymax)]
    lat_lo, lat_hi = min(c[0] for c in corners), max(c[0] for c in corners)
    lon_lo, lon_hi = min(c[1] for c in corners), max(c[1] for c in corners)
    out: list[Polygon] = []
    n = max(2, int((max(xmax - xmin, ymax - ymin)) / 25.0) + 1)

    def _xy_at(lon: float, lat: float) -> tuple[float, float]:
        """The frame point that COMES BACK as ``(lat, lon)``.

        ``to_ll(to_xy(...))`` is not the identity — measured at SPLP the
        meridian round-trips 0.0237 m east, growing to 0.0287 m over 1.1 km
        of latitude (13an).  The band's edges are a statement about the
        EMITTED frame (the mesh's tile border sits at the exact graticule
        value), so they are specified there: one Newton step against the
        round trip, which the smoothness of the bias closes to well under a
        millimetre.
        """
        x, y = to_xy(lon, lat)
        la2, lo2 = to_ll(x, y)
        return to_xy(lon - (lo2 - lon), lat - (la2 - lat))

    def _band(pairs: list[tuple[float, float]], along_lon: bool) -> Polygon:
        """``pairs`` are the (lon, lat) samples ON the graticule line."""
        lo_side, hi_side = [], []
        for lon, lat in pairs:
            d = _degree_offset(to_xy, lon, lat, along_lon, half_width_m)
            if along_lon:
                lo_side.append(_xy_at(lon, lat - d))
                hi_side.append(_xy_at(lon, lat + d))
            else:
                lo_side.append(_xy_at(lon - d, lat))
                hi_side.append(_xy_at(lon + d, lat))
        return Polygon(lo_side + hi_side[::-1]).buffer(0)

    for L in range(math.ceil(lat_lo), math.floor(lat_hi) + 1):
        # a PARALLEL: the offset is in latitude
        out.append(_band([(lon_lo + (lon_hi - lon_lo) * k / (n - 1), float(L))
                          for k in range(n)], True))
    for L in range(math.ceil(lon_lo), math.floor(lon_hi) + 1):
        # a MERIDIAN: the offset is in longitude
        out.append(_band([(float(L), lat_lo + (lat_hi - lat_lo) * k / (n - 1))
                          for k in range(n)], False))
    return [b for b in out if not b.is_empty and b.geom_type == "Polygon"]


def _end_barriers(airport):
    """#2111 R2: the airport's barriers (``planar/end_barriers``), read with
    the classifier's line thresholds."""
    from ..classify.rules import load_rules
    rules = load_rules()
    return end_barriers(getattr(airport, "edge_lines", ()) or (), rules.service,
                        float(rules.edge_lines.min_run_m))


def _runway_records(airport, law) -> tuple:
    """``(ref, end_a, end_b, width_m, end_len_a, end_len_b, instrument)``
    per runway — the zone band's own reading (``planar/zones._runway_band``):
    the end areas' lengths from the DEM (``model/end_area``, RULINGS 15g
    (C)) and the runway's instrument status (15k; ``reference_code.
    runway_status`` 0 / 1 / 2, #811)."""
    runways = tuple(getattr(airport, "runways", ()) or ())
    if not runways:
        return ()
    lens = end_area_lengths(airport, law)
    return tuple((r.id, r.ends[0].xy, r.ends[1].xy, r.width_m) + tuple(lens.get(r.id, (None, None)))
                 + (runway_status(r),)
                 for r in runways)
