"""STRUCTURE GEOMETRY (M4): tunnel corridors from the OSM bore + approach
ways, road bridge decks, and how they enter the planar map — as CELLS
that CUT the pavement they run through, plus the records
(``model.structures``) the generator and the verifier read.

THE MODEL (RULINGS 2026-08-07 portal fidelity; 2026-08-30 canonical
mouth; 2026-08-31h dual carriageways; 2026-09-01c/e gap; 2026-09-03b
crest = DEM; law ``structures.toml [tunnel]``):

* a BORE is a chain of mapped ``tunnel=yes`` ways; it is generated only
  where a MAPPED END of it stands ON THE FIELD — that end, or the ramp
  reach beyond it, inside the classified cover (with the roofed
  corridors) ⊕ ``mouth_standoff_m`` (spec §29 (1)/(2); owner RULINGS
  2026-09-12r "we should never emit anything for actual tunnels, only
  the tunnel mouths and entrance/exit ramps"; Fable 2026-09-12t; owner
  2026-09-12ab).  A bore with no on-field mouth emits NOTHING however
  much of its length runs under a cell (LEMD's rail bores, 4.0 km out).
  a bore with an on-field mouth is built whether or not it passes under
  an airport surface (owner 2026-09-12ab; §34 (12) (1) WITHDRAWN, 15w);
* the MOUTH is the mapped end of the bore (08-07 ruling 1: "mapped ends
  are preserved unconditionally" — WHERE IT STANDS ON THE FIELD, §29 (1);
  an end outside the governed region is dropped at ``mouths()`` and
  counted, never built); the bore itself is never emitted —
  the covering surface keeps its own law (08-07 ruling 2: mapped-bore
  interiors are roofed by definition);
* the RAMP descends the approach corridor to the mouth line: its axis
  follows the approach ways outward from the mouth, its width is the
  carriageway's (``width`` tag, else ``lanes × lane_width_m``); two
  bores whose mouths stand within ``dual_carriageway_max_separation_m``
  with parallel approaches are ONE ramp spanning both (31h); the ramp
  ends where a ``ramp_max_grade`` climb from the mouth datum meets the
  DEM (the top edge is DEM);
* the at-grade RIM: for an OSM bore ``wall_gap_m + wall_band_width_m``
  off the ramp edge and across the mouth (an END CAP); for an OBJECT
  WALL the wall's OUTER FACE exactly, the floor ring its INNER face and
  the band between them the wall's own thickness (§47 (1), superseding
  09-08a's ``rim_inset_fraction``).  The region between ramp and rim is
  a VOID face (role ``retaining_wall``, never emitted as a surface —
  its exterior IS the rim, emitted as a constrained ring) and the mesh
  makes the wall.  No crest band exists (``emit_wall_band = false``);
* the structure CUTS every pavement it runs through (08-07 ruling 4)
  except THE WHOLE AIRSIDE ROLE SET (§34 (12) (3), owner 2026-09-15f;
  ``structure_service``) and building pads (``ramp_crosses_pad``): a ramp
  that would cross either before reaching the DEM is REFUSED loudly; a
  wall inside the runway strip keep-out likewise;
* a mapped ``bridge=*`` way crossing the corridor is a TERRAIN DECK
  (08-30d: no object ⇒ terrain deck at road level): a road face across
  the corridor that severs the ramp and the walls; the cut stays at bore
  datum from the mouth to the deck and the climb begins beyond it
  (08-30f); the deck's ground is road (08-30m);
* a HARD-DECK OBJECT (``ATTR_hard_deck``, read by ``airport/obj8.py``)
  whose footprint crosses the corridor is an OBJECT BRIDGE (M4b; 08-30d
  "where a classified hard-deck OBJECT bridge exists the object law
  governs and the terrain stays open"): the ramp is NOT severed — the
  cut continues under the deck at bore datum and the climb begins
  beyond it (08-30f's depth clause) — and the deck's TOP (memory
  othh-bridge-deck-datum-r12) must clear the ramp by
  ``bridge.clearance_m`` (a bound the generator states, the IIS reports);
  a mapped bridge way over an object deck mints no terrain deck.

* a TUNNEL WALL OBJECT (RULINGS 2026-09-05k-1, round 2 05n; ``airport/
  tunnel_objects``, ``planar/object_corridor``; law ``[tunnel.object]``)
  is the tunnel AUTHORITY where it stands: the trench is the region
  between its walls' INNER FACES following their curves and the rim its
  OUTER faces (§47 (1)), the floor at the mouth = ground − plate height,
  the ramp climbs inside the walls to the ground at the wall end (beyond
  only at ``ramp_max_grade``), the crest = the ground and the object is
  re-seated to it; every OSM bore MOUTH inside its footprint is the
  object's, and the corridor enters the SAME ``Tunnel`` product.

Every length here is a law-table value or an input's own tag; the DEM
samples recorded on the records are the builder's, taken once.
"""
from __future__ import annotations

import dataclasses as _dc
import functools
import math
import typing as _t

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..classify.pad_touch import without_pads
from ..classify.roles import Cell, Classification, is_runway_shoulder
from ..geom.deck_plan import wall_inset
from ..geom.plates import plates_z
from ..law import Law
from .deck_lone import lone_decks, lone_floor
from ..law.reference_code import ref_status, status_by_ref
from ..law.tables import role_family, role_side, rolled_on_roles, zone2_half_width_m
from ..model.airport import Airport, OsmWay
from ..model.frame import XY
from ..model.structures import SKIRT_ROLE, Channel, Deck, Tunnel
from .basins import object_decks
from .channel_claims import add_channel_cells, channel_yields
from .bore_continuation import deck_gap_ways, walked_m
from .object_corridor import Group, mouth_covered_by, object_groups, trench_outside_m
from .object_floor_cells import add_object_floor_cells
from .door_ramps import door_note as _door_note, door_profile as _door_profile
from .viaduct_road import viaduct_road_groups
from .wall_corridor_ramps import (KIND as WALL_KIND, ROAD_ROLES, OBJECT_FRAMED,
                                  full_wall_ramp, road_true_edge,
                                  wall_corridor_note, wall_corridor_profile)
from ..airport.dem import dem_z_at
from ..airport.object_cut import largest_polygon
from ..airport.object_floor import owns_ground
from .structure_approach import (FieldRegion, apply_plates, cover_polygons, standing_cover,
                                 approach_ground as _approach_ground,
                                 carriageway_width_m, cut_gap_cells,
                                 chains, field_region_for, mouth_reports, under_cover,
                                 is_bridge, is_tunnel, merge_duals, mouths,
                                 pavement_half_widths, ramp_top as _ramp_top,
                                 road_index, crossing_roads, unit)
from .unframed_ramp import (BEND_CAP, MAX_OVERLAP_PASSES, bend_note as _bend_note,
                            cap_note as _cap_note,
                            unframed_climb as _unframed_climb)
from .structure_overlap import (deck_partner, resolve_overlaps, run_group, run_side, run_stop_s,
                                walled_ramp)
from ..airport.portal_objects import portal_of
from .structure_mouth import (covered_stretch, face_top_z, own_road_blade, road_end_after_slide,
                              road_over_mouth)
from .mouth_behind import clear_of
from .structure_mouth import mouth_at_pavement as _mouth_at_pavement
from .structure_mouth import pinned_trench_notes
from .lidar_road import (KEPT, NO_SIGN, is_rail_group, kept_face_shift, mouth_verdict,
                         survey_design_grade, survey_mouth,
                         survey_mouth_note, survey_mouth_refusal, survey_trench,
                         under_airside_pavement)
from .dual_width import compose_half_fn, dual_half_fn, widened_half_fn
from .covered_bores import covered_bore_ways
from .structure_mouth import (PORTAL_YIELDS, STRIP_PORTAL, STRIP_REFUSED, edge_wall_mouth,
                              portal_mouth, portal_note, roof_back_mouth, strip_keepout)
from .bridge_span import bridge_crossed, bridge_pin, edge_cut, edge_flat_s, far_back_s
from .deck_bridge import (deck_banks, deck_cut, deck_edge_pavement, deck_mouth, deck_pin,
                          deck_polygon, deck_seats, deck_side, deck_under, is_walled,
                          walled_span_cuts)
from .deck_bores import airside_stop, deck_bores, deck_lanes, lane_band, pad_rims, road_level
from ..model.deck_bank import deck_bank_slope
from .deck_generated import is_generated
from .zones import shore_region
from .structure_service import (airside_cover, airside_cut_roles, deck_witness_for,
                                decked_exclusion as _decked_exclusion, knee_nodes,
                                owner_kept as _owner_kept, parts as _parts,
                                pad_relief_m as _pad_relief_m)
from .structure_deck import (PavementDeck, deck_intervals, deck_witness_notes,
                             deck_items, decks_over_climb, emit_decks,
                             object_deck_intervals, pavement_deck_intervals)
from .front_band import front_halves, halves_fn, lateral_fit
from .bore_walls import to_deck, widened
from .walled_cuts import Near, bore_faces
from .ramp_carry import DeckReads, carry_of
from .storey_floor import shell_level_s
from .structure_stats import StructureStats
from .short_bore import bore_end, short_bore_refusal
from .entrance_skirt import (entrance_skirt, entrance_top, face_front_mouth, is_entrance_face,
                             host_blade,
                             skirt_refs)
from .mouth_opening import group_opening, halves_with_road, opening_halves
from .portal_level import level_to_s, off_road
from .survey_cut import cutting_of
from .survey_deck_cut import deck_survey_mouth
from .underpass_mouth import (k_deck_ref, member_roads, place_mouth, ring_stations,
                              sheared_ring, survey_floor, under_deck_band, under_deck_blade)
from .structure_underpass import (aeroway_decks, underpass_bores as _underpass_bores,
                                  approach_along, bore_roads, mouth_parent, UNDERPASS_TAG,
                                  UNDERPASS_NOTE)
from .structure_geometry import (beyond_strip, mouth_zone_of, collapse_for_ramp, corner_distance,
                                 pad_hit as _pad_hit, pad_knife,
                                 ramp_targets, reseat_expect as _reseat_expect,
                                 authored_crest as _authored_crest, seed_wall_stations)

__all__ = ["StructureStats", "build_structures", "carriageway_width_m"]

_MITRE = dict(join_style="mitre", mitre_limit=2.0)
RUNWAY_FAMILY = ("runway", "runway_crossing")
NODE_TOL = 0.05                    #: two node coords closer than this are one
PARALLEL_COS = math.cos(math.radians(30))   #: 31h's dual test / the kink test

# ── build ────────────────────────────────────────────────────────────────

def _foreign_shells(shells: _t.Sequence, pin) -> list:
    """The storey ``shells`` a tunnel's floor may stand under (#1689 R5b
    R6): a pin with a COVER (``Portal.cover_plan``) never reads its own
    frame as a shell on its floor -- every shell whose ``member_ids`` hold
    the pin's object is left out; any other pin reads them all.

    MEASURED KBNA Murfreesboro west: the 33 m opening read the mouth's own
    frame (its five pieces, the portal among them) as a storey shell on the
    ramp floor; its plan became a trench wall and the ramp under the cover
    0.0 of 515.5 m2."""
    if getattr(pin, "cover_plan", None) is None:
        return list(shells)
    return [sl for sl in shells if pin.object_id not in sl.member_ids]


def _generated_reach(db):
    """A generated deck's ring with the pavement its cut opens (its
    ``approach``) -- the outline the gap between two of its tunnels joins."""
    from shapely.ops import unary_union
    polys = [deck_polygon(db)] + [Polygon(q).buffer(0.0) for q in getattr(db, "approach", ())
                                  or () if len(q) >= 3]
    return unary_union(polys)




def build_structures(airport: Airport, classification: Classification, law: Law,
                     objects: _t.Sequence = (), corridors: _t.Sequence = (),
                     extra_groups: _t.Sequence[Group] = (),
                     plates: _t.Sequence = (), channels: _t.Sequence[Channel] = (),
                     run_limits: _t.Mapping[str, tuple[float, str]] | None = None,
                     _pass: int = 0, at_cap: _t.Mapping[str, str] | None = None,
                     overlap_refused: _t.Mapping[str, str] | None = None,
                     portals: _t.Sequence = (), edge_bridges: _t.Sequence = (),
                     trenches: _t.Sequence = (), deck_bridges: _t.Sequence = (),
                     runs: _t.Mapping | None = None, level_b: float | None = None,
                     object_floors: _t.Sequence = (), grade_ends: _t.Sequence = (),
                     level_seeds: _t.Sequence = (), shells: _t.Sequence = (),
                     survey_deck: _t.Sequence = (), cache=None
                     ) -> tuple[Classification, tuple[Tunnel, ...], StructureStats]:
    """The classification with the structures applied (cells cut, ramp /
    wall / deck cells added, the gaps as keep-outs), the tunnel records,
    and the stats.  ``objects`` are the pack's placed OBJ8 readings
    (``planar.basins.read_objects``): their hard decks are object
    bridges.  ``corridors`` are the pack's tunnel wall objects read as
    corridors (``airport.tunnel_objects.read_corridors``; RULINGS
    2026-09-05k-1 / 05n): each takes every OSM bore MOUTH standing inside
    its footprint (05n-3, per mouth) and enters the SAME ``Tunnel``
    product — the trench between the inner faces at the ground-
    referenced ramp, the band each wall's footprint at the ground.
    ``extra_groups`` are the door ramps and sunken roads
    (``planar/door_ramps.py``; RULINGS 2026-09-08b/c) as build groups
    through the same machinery.  A classification with no bores, no
    corridors and no groups comes back unchanged.  ``channels`` are the
    §45 OPEN CHANNELS identified upstream (``planar/channel_claims``).
    ``run_limits`` is this function's own: the run ends two overlapping
    unframed ramps gave one another on the pass before (2026-10-08d (1),
    ``unframed_ramp.overlap_run_end``), ``at_cap`` / ``overlap_refused``
    the cap tie-break's (2026-10-14j, ``unframed_ramp.overlap_yield``).
    ``runs`` are the run-throughs the pass before paired (2026-11-03b,
    ``structure_overlap.run_pair``); ``level_b`` the airport's lower-level
    depth (``planar/level_depth``) a run-through's floor takes;
    ``object_floors`` the trench objects' own floors
    (``airport/object_floor``, #1903): each owns the ground inside its
    footprint (``planar/object_floor_cells``); ``grade_ends`` the bore ends
    a roofed pack object stands over at grade (``portal_objects.GradeEnd``,
    RULINGS 2026-11-07b (1)): the bore enters that building; ``cache`` the
    pack's resources (``None``: no face is read along a bore, #2238)."""
    args = (airport, classification, law, objects, corridors, extra_groups, plates, channels)
    run_limits = dict(run_limits or {})
    at_cap = dict(at_cap or {})
    bend_cap: dict[str, str] = {}
    overlap_refused = dict(overlap_refused or {})
    runs = dict(runs or {})
    deck_paved = None     # the rolled-on pavement over a deck's open stretch, read once
    deck_air = None       # the airside cut roles a deck's run-through clears (#2099 R3 B1)
    tid_deck: dict[str, _t.Any] = {}
    stats = StructureStats()
    odecks = object_decks(objects)
    # #2062 R5 E′1: the decks with a bridge read (a stop is carried only by one)
    deck_reads = DeckReads(airport, objects)
    clearance_m = float(law.tables.structures.bridge.clearance_m)
    tn = law.tables.structures.tunnel
    co = law.tables.structures.cutout
    tol_m = law.tables.structures.placement.split_tol_m   # §33 (3)/(4) materiality
    if co.emit_wall_band:
        raise ValueError("cutout.emit_wall_band = true: only false is generated (RULINGS "
                         "2026-09-06b (1): no wall band, the mesh makes the wall)")
    corridors = list(corridors)
    extra_groups = list(extra_groups)
    tunnel_ways = [w for w in airport.osm_ways
                   if is_tunnel(w, tn.admitted_values) and len(w.points) >= 2]
    cells, gap_cells, polys = standing_cover(classification)   # §53 (18): a gap piece never leads
    # A BRIDGE STATES THE CROSSING (spec §34 (5); ARMED at round 2,
    # RULINGS 2026-09-13ai): an ``aeroway`` ``bridge=yes layer >= 1`` way
    # over a road seeds a bore the OSM data never tagged — neither measured
    # case tags one (LEMD F-6 way -1230, KCLT taxiway U -1560).  The clip
    # puts the mouth INSIDE the taxi cell so the corridor's rim lands on
    # the deck and takes its solved surface (``structure_underpass``'s
    # module doc; the round-1 measurement that forced it is there too).
    up_ways, up_parents, stats.underpasses = _underpass_bores(airport, law, cells, polys)
    tunnel_ways += up_ways
    # 2026-10-28s (5) Q255 a: a covered road a cut or a pack trench object
    # shows is a bore; its own §34 (5) underpass pieces give way to it
    from ..law import inset_class
    cov, stats.covered_bores = covered_bore_ways(
        airport, law, inset_class.lidar_credible(airport, law), trenches,
        tn.wall_gap_m + tn.wall_band_width_m)
    if cov:
        cov_ids = {w.id for w in cov}
        tunnel_ways = [w for w in tunnel_ways if w.id not in cov_ids] + cov
    if deck_bridges:
        # 2026-10-30a (2) / 30f (1): a hard deck bores the road under it
        # that nothing else bores (``planar/deck_bores``)
        d_ways, d_parents, d_notes = deck_bores(deck_bridges, bore_roads(airport, law, rail=True),
                                                tunnel_ways, law, UNDERPASS_TAG, airport)
        tunnel_ways += d_ways
        up_parents.update(d_parents)
        stats.hard_decks.extend(d_notes)
        # RULINGS 2026-11-19a: an open way between two bores under the decks
        # of a frame holding a trench object joins them
        # (``bore_continuation.deck_gap_ways``; KBNA's open stretch between
        # its two walled decks stays open sky, #1718)
        t_ids = {str(t.object_id) for t in trenches or ()}
        # RULINGS 2026-11-19s (3) (b): under OUR decks the cut runs straight
        # through the gap between them -- a deck's own outline there is its
        # ring and the pavement its cut opens (``DeckBridge.approach``: the
        # tunnel's stretch past the ring); KBNA taxiway L 1.0.565: two mapped
        # tunnels 19 m apart under two decks were each refused "no portal"
        # and no cut stood under either
        g_ways, g_notes = deck_gap_ways(airport.osm_ways, tunnel_ways,
                                        [deck_polygon(db) for db in deck_bridges
                                         if t_ids & set(db.members)]
                                        + [_generated_reach(db) for db in deck_bridges
                                           if is_generated(db)], law)
        tunnel_ways += g_ways
        stats.hard_decks.extend(g_notes)
    # RULINGS 2026-11-19s (1): no road is bored under a generated deck stage
    # 1 withholds (``planar/deck_airside``): the carve is stage 2's
    from .deck_airside import drop_bores, withheld
    tunnel_ways, _n_held = drop_bores(tunnel_ways, withheld())
    if _n_held:
        stats.hard_decks.append(f"{_n_held} bore(s) under withheld generated deck(s) "
                                f"dropped from stage 1's map (RULINGS 2026-11-19s (1))")
    # R6 (RULINGS 2026-10-28k Q228 a): a road under stacked viaducts inside
    # the airport is an open level a mouth depth below the apron
    # it yields to a level seed's passage (§19 S1, ``level_seeds``)
    via_groups, via_notes, via_refused = viaduct_road_groups(airport, law, cells, polys,
                                                             level_seeds)
    extra_groups += via_groups
    stats.viaduct_roads = via_notes
    stats.refused.extend(via_refused)
    tunnel_ways, corridors, extra_groups = channel_yields(  # §45 (1)/(6)/(7)
        channels, tunnel_ways, corridors, extra_groups, stats.refused)  # noqa: E501
    if (not tunnel_ways and not corridors and not extra_groups and not channels) or not classification.cells:
        return classification, (), stats
    cell_tree = STRtree(polys) if polys else None
    bores = chains(tunnel_ways) if tunnel_ways else []
    stats.bores = len(bores)
    reach = tn.max_ramp_length_m + 2 * (tn.wall_gap_m + tn.wall_band_width_m)
    # ADMISSION IS BY THE MOUTH (spec §29 (1)/(2); RULINGS 2026-09-12r/12t,
    # owner 2026-09-12ab answering 12aa-1 "Build them"): a bore is built iff
    # a MAPPED END stands ON THE FIELD — that end, or its ramp reach, inside
    # the cover (with the roofed corridors) ⊕ ``mouth_standoff_m`` — whether
    # or not it passes under an airport surface (a portal on the field is
    # visible on approach, §31 (2)).  The retired cover test is DELETED: it
    # admitted LEMD's 4.9 km rail bores by 125–162 m under ONE pad and built
    # their mouths 4.0 km west, and refused 8 real portals ON the field.
    # Those 8 are counted (``bores_mouth_only``) and named.
    # ...AND WHERE A PILOT WOULD SEE IT (RULINGS 2026-09-12al): the region
    # is the cover ⊕ standoff UNION THE APPROACH CORRIDOR of §31 (2)
    # UNION §29 (7)'s RUNWAY LATERAL BAND (RULINGS 2026-09-13bm (ii): the
    # corridor runs BEYOND each threshold and never BESIDE the runway),
    # one derivation the harness's cockpit block reads through the same
    # classes.
    # the FIELD is the airport's cover (``cover_polygons``): a pad road, a
    # last-stage cell, follows the structures and admits none (22g, #1849)
    on_field = field_region_for(airport, law, cover_polygons(classification)
                                + [c.footprint for c in corridors],
                                corridors, deck_bridges,  # 27a (3): never a pack building
                                portals=portals, grade_ends=grade_ends,
                                airside=airside_cover(classification, law))
    stats.approach_corridors = len(on_field.corridor or ())
    stats.runway_bands = len(on_field.band or ())
    mouth_list, dropped = (mouths(bores, list(airport.osm_ways), law, reach, on_field)
                           if bores else ([], []))
    stats.refused.extend(getattr(on_field, "no_portal", ()))      # #1028
    for m in mouth_list if up_parents else ():
        par = mouth_parent(m, up_parents)
        if par is not None:                  # §34 (5): the ramp follows the road
            m.approach = approach_along(par, m.xy, m.inward, reach, airport.osm_ways,
                                        tn.admitted_values, tn.approach_turn_max_deg)
    # THE PACK'S WALL OBJECTS GOVERN THE MOUTH (spec §33 (2)): a mouth
    # inside a thin plate spanning its bore moves to the object's end and
    # takes the object's width, before anything is reported or built.
    mouth_list, stats.plate_mouths = apply_plates(mouth_list, plates,
                                                  list(airport.osm_ways), law, reach)
    stats.mouths_off_field = len(dropped)
    admitted_ends = {bore_end(m) for m in mouth_list}     # 2026-11-16h
    (stats.mouths_off_field_nearest, stats.mouths_on_approach,
     stats.mouths_on_approach_named) = mouth_reports(on_field, mouth_list,
                                                     dropped)
    with_mouth = {id(b) for b in bores if any(m.bore is b for m in mouth_list)}
    covered = [b for b in bores if id(b) in with_mouth]
    # §29 (2)'s own reading, over what THAT gate admitted (both reported)
    mouth_only = [b for b in covered if not under_cover(b.line, polys, cell_tree)]
    stats.bores_no_mouth = len(bores) - len(covered)
    stats.bores_mouth_only = len(mouth_only)
    stats.mouth_only_bores = ["+".join(str(w.id) for w in b.ways) for b in mouth_only][:12]
    if not covered and not corridors and not extra_groups and not channels \
            and not object_floors:
        return classification, (), stats
    # THE PRECEDENCE PER MOUTH (05n-3, ``tunnel.object.source_precedence``):
    # an OSM bore mouth inside an object corridor's footprint is the
    # object's — its OSM ramp is not built; a mouth outside every object
    # keeps its ramp exactly as before.  A bore covered at both mouths is
    # replaced; one covered at one end ships an object ramp there and an
    # OSM ramp at the other.
    replaced_ways: dict[str, list[int]] = {}
    # #1903: a mouth inside a trench object's own floor is that object's too
    # — the floor is the cut there, its ramps are the object's own (a HIDDEN
    # shell owns no ground and takes no mapped mouth, 2026-11-06d (1))
    owners = [*corridors, *(f for f in object_floors if owns_ground(f))]
    if owners and tn.object.source_precedence[0] == "object":
        tol = tn.object.bore_end_tolerance_m    # 2026-09-08o: a bore end within it PAIRS
        kept = []
        by_bore: dict[int, list[str | None]] = {}
        for m in mouth_list:
            cid = mouth_covered_by(m.xy, owners, tol)
            by_bore.setdefault(id(m.bore), []).append(cid)
            if cid is None:
                kept.append(m)
            else:
                stats.mouths_replaced_by_object += 1
                replaced_ways.setdefault(cid, []).extend(i for i in m.ways
                                                          if i not in replaced_ways.get(cid, []))
        for b in covered:
            cs = by_bore.get(id(b), [])
            ids = "+".join(str(w.id) for w in b.ways)
            if cs and all(c is not None for c in cs):
                stats.bores_replaced_by_object += 1
                stats.bore_precedence.append(f"bore {ids}: both mouths inside {sorted(set(cs))} "
                                             f"— replaced")
            elif any(c is not None for c in cs):
                stats.bore_precedence.append(f"bore {ids}: one mouth inside "
                                             f"{[c for c in cs if c][0]}, the other keeps its OSM "
                                             f"ramp (05n-3)")
            else:
                stats.bore_precedence.append(f"bore {ids}: no object at either mouth — OSM ramps "
                                             f"stand")
        mouth_list = kept
    stats.mouths = len(mouth_list)
    # 2026-11-16h: the bore ends a pack object took open the bore there
    taken_ends = admitted_ends - {bore_end(m) for m in mouth_list}
    # an EDGE BRIDGE pins the mouths whose line crosses its back, and the
    # carriageways one back stops are ONE cut (owner RULINGS 2026-10-28d
    # Q214; ``planar/bridge_span``)
    edge_of = {id(m): bridge_crossed(m, edge_bridges, tn.object.bore_end_tolerance_m)
               for m in mouth_list} if edge_bridges else {}

    # a HARD-DECK BRIDGE (``planar/deck_bridge``) takes the mouths of the
    # bores its deck stands over: the carriageways under one deck are ONE cut
    deck_paved = unary_union([p for p, c in zip(polys, cells, strict=False)
                              if c.role in rolled_on_roles(law)]) if deck_bridges else None
    runway_cells = [p for p, c in zip(polys, cells, strict=False) if c.role in RUNWAY_FAMILY]
    # the ROAD-EDGE WITNESS of a deck's cut (``deck_bridge.deck_cut``)
    deck_roads = unary_union([p for p, c in zip(polys, cells, strict=False)
                              if c.role in ("service_road", "service_junction")]) \
        if deck_bridges else None
    rw_tree = STRtree(runway_cells) if runway_cells else None

    def _carries_runway(db) -> bool:
        return rw_tree is not None and any(
            runway_cells[int(j)].intersection(deck_polygon(db)).area > 1.0
            for j in rw_tree.query(deck_polygon(db), predicate="intersects"))
    deck_of = {id(m): deck_under(m, deck_bridges, tn.object.bore_end_tolerance_m + tn.wall_gap_m
                                 + tn.wall_band_width_m, deck_paved, tn.max_ramp_length_m,
                                 _carries_runway)
               for m in mouth_list if edge_of.get(id(m)) is None} if deck_bridges else {}
    # ...but only the carriageways that are one road (``deck_bores.deck_lanes``)
    # ...and stand at one level beyond the deck (#2072 B2: each lane tops out
    # on its own road)
    lane_of, lane_cs = deck_lanes(
        mouth_list, deck_of, tn.dual_carriageway_max_separation_m, {
            id(m): road_level(getattr(m, "approach", ()) or (), deck_of[id(m)],
                              lambda x, y: dem_z_at(airport, (x, y)), tn.wall_gap_m,
                              deck_of[id(m)].depth_m / tn.ramp_grade,
                              law.tables.emit.chords.station_spacing_m, deck_bridges,
                              deck_paved, law)
            for m in mouth_list if deck_of.get(id(m)) is not None},
        float(law.tables.emit.cockpit.visual_m))

    def _edge_key(m):
        br = edge_of.get(id(m))
        db = deck_of.get(id(m))
        return br.object_id if br is not None else None if db is None else \
            f"deck:{deck_bridges.index(db)}:{deck_side(db, m.inward)}:{lane_of.get(id(m), 0)}"
    def _lanes_apart(a, b) -> bool:
        # two lanes of one deck side are two ramps (``merge_duals``, #1718)
        da, db_ = deck_of.get(id(a)), deck_of.get(id(b))
        return da is not None and da is db_ and deck_side(da, a.inward) == \
            deck_side(db_, b.inward) and lane_of.get(id(a), 0) != lane_of.get(id(b), 0)
    groups = [Group(list(m), xy, inw, w, list(ax))
              for m, xy, inw, w, ax in (merge_duals(mouth_list, law, stats, _edge_key,
                                                    _lanes_apart)
                                        if mouth_list else [])]
    groups += object_groups(corridors, list(airport.osm_ways), law, reach)
    groups += extra_groups
    stats.object_corridors = len(corridors)
    stats.door_ramps = sum(1 for g in extra_groups if g.kind == "door")
    stats.sunken_roads = sum(1 for g in extra_groups if g.kind == "sunken_road")
    stats.wall_corridors = sum(1 for g in extra_groups if g.kind == WALL_KIND)

    # what a ramp may not cross — §34 (12) (3) A CORRIDOR NEVER CUTS
    # AIRSIDE PAVEMENT (owner RULINGS 2026-09-15f item 1): the exemption
    # list is the whole AIRSIDE ROLE SET (``airside_cut_roles``), not the
    # runway family alone.  The name ``runway_u`` and the law key
    # ``ramp_cuts_runway_family`` are kept; the union is wider.
    runway_u = unary_union([p for p, c in zip(polys, cells) if c.role in RUNWAY_FAMILY]) \
        if any(c.role in RUNWAY_FAMILY for c in cells) else None
    # deck redesign §3 (b)/(c): the runway family a deck cut never takes —
    # every runway outside the deck rings — is its RIM
    deck_uncut = runway_u.difference(unary_union(
        [deck_polygon(db) for db in deck_bridges])) \
        if runway_u is not None and deck_bridges else None
    # §34 (12) (3)'s protected set (``structure_service``); an OSM bore's
    # ramp STOPS SHORT of these, a pack-stated corridor is never bound
    _cut_roles = set(airside_cut_roles(law))
    # #2072 A: the airside pavement a deck trench's run-out may end on
    # (and, below, a building pad: ltrenchpad)
    air_refs = {c.ref for c in cells if c.role in _cut_roles}
    # §34 (12) (2): the water a structure may not stand on (one witness)
    sea_cut = shore_region(tuple(cells), getattr(airport, "dem", None))
    pads = [(p, c.ref) for p, c in zip(polys, cells) if c.role == "building"]
    pad_refs = {ref for _p, ref in pads}
    face_front = float(getattr(tn.object, "face_front_m", 0.0) or 0.0)
    pad_poly = {ref: p for p, ref in pads}
    band_m = law.tables.structures.basin.contact_band_m
    pad_tree = STRtree([p for p, _r in pads]) if pads else None
    # what a DOOR ramp stops at (spec othh-terminal-ramps §2/§4): every
    # governed cell beyond the well but the ones the well itself stands in
    # §34 (10) (owner RULINGS 2026-09-14bd): a ramp arriving at a ROAD
    # ends at the road's TRUE edge — ``road_true_edge``, whose docstring
    # carries this law's consumer census.
    _roads = [(p, c) for p, c in zip(polys, cells)
              if c.kind != "structure" and c.role in ROAD_ROLES]
    stops = [(road_true_edge(p, c, _roads) if c.role in ROAD_ROLES else p, c.ref)
             for p, c in zip(polys, cells)
             if c.kind != "structure" and c.role not in RUNWAY_FAMILY]
    stop_tree = STRtree([p for p, _r in stops]) if stops else None
    strip: list[Polygon] = []
    status_of = status_by_ref(getattr(airport, "runways", ()))    # #811
    for p, c in zip(polys, cells):
        # §40 (4) (owner RULINGS 2026-09-14s): a SHOULDER manufactures no
        # region.  It is runway pavement (so every surface reader above
        # keeps it) but the strip keep-out is drawn around the RUNWAY,
        # which the shoulder lies inside; buffering the shoulder too drew
        # a second keep-out nothing ruled and refused VHHH's road tunnel
        # at 22.30368, 113.92917 (84,000 + 8,040 + 6,228 m2 of shoulder
        # by 75 m).  The census of every RUNWAY_FAMILY reader is the
        # spec's §40 (4) MEASURED table.
        if c.role in RUNWAY_FAMILY and not is_runway_shoulder(c):
            hw = zone2_half_width_m(law, "runway", c.code_number, c.code_letter,
                                    ref_status(status_of, c.ref))
            if hw:
                strip.append(p.buffer(hw, **_MITRE))
    strip_u = unary_union(strip) if strip else None
    roads_ix = road_index(airport.osm_ways, tn.admitted_values)     # #1028
    bridges = [w for w in airport.osm_ways if is_bridge(w) and len(w.points) >= 2]
    bridge_lines = [LineString(w.points) for w in bridges]
    bridge_tree = STRtree(bridge_lines) if bridge_lines else None

    spacing = law.tables.emit.chords.station_spacing_m
    credible = inset_class.lidar_credible(airport, law)    # #1280: lidar_road
    gap = tn.wall_gap_m
    w_inset = wall_inset(law)       # #2239 R2: a walled deck's rim (``geom/deck_plan``)
    rim_off = tn.wall_gap_m + tn.wall_band_width_m      # an OSM bore's rim stand-off
    grid = law.tables.emit.identity.min_distinct_spacing_m
    tunnels: list[Tunnel] = []
    new_cells: list[tuple[str, str, Polygon, str]] = []
    footprints: list[Polygon] = []
    hull_knives: list[Polygon] = []
    bank_of: dict[str, list] = {}         # #2072 C: the banks under wall-less decks
    pin_knives: dict[str, Polygon] = {}      # #1938 S1 / S2: a pinned ramp's pad blade
    knee_chords: list[LineString] = []     # §34 (7): every emitted cross-chord
    keepouts: list[Polygon] = []
    covered: dict[str, tuple] = {}          # #1629: a slid mouth's covered stretch
    survey_cuts: list[Polygon] = []      # R2: the open trenches the survey carries
    skirt_of: dict[str, list] = {}       # 2026-11-06c (3): an entrance face's skirt pieces

    seen_ids: dict[str, int] = {}
    group_of: dict[str, Group] = {}      # 2026-11-16h: each built tunnel's group
    pad_ends: dict[tuple[int, int], str] = {}   # 2026-11-16h: bore ends refused at a pad
    stop_ends: dict[tuple[int, int], tuple[str, str]] = {}   # 16h: refused by a stop
    osm_pts: dict[str, list] | None = None       # #1939 R1: the deck ways, by id
    under_decks: dict[str, tuple[Polygon, Polygon]] = {}   # #1939 R4: (band B, the K ramp)
    lone = lone_decks(groups, deck_of, edge_of)     # #2239 (``planar/deck_lone``)
    near_objects = Near(objects) if cache is not None else None
    far_faced: list[tuple] = []     # #2238: the cut beyond a faced lone deck's far edge
    for g in groups:
        members, mouth, inward, width, axis_path = g.members, g.mouth, g.inward, g.width, g.axis
        c = g.corridor
        if c is None:
            base = "+".join(str(i) for m in members for i in m.ways)
            seen_ids[base] = seen_ids.get(base, -1) + 1
            tid = f"tunnel:{base}@{seen_ids[base]}"
        else:
            tid = g.tid
        rt = runs.get(tid)
        if rt is not None and c is not None:
            # 2026-11-03b Q340 a: a profile corridor runs through to its
            # partner at its floor (``structure_overlap.run_group``)
            g = run_group(g, rt, 0.5 * gap)
            c, axis_path = g.corridor, g.axis
        half = width / 2.0
        axis_ln = LineString(axis_path)
        # the group's own law (a door ramp, 09-08b/c) or the tunnel's
        spacing_g = g.spacing_m if g.spacing_m else spacing
        grade_g = g.max_grade if g.max_grade else tn.ramp_max_grade
        steepen_note = ""
        # #971 "or object if one is provided" / #1343: a pack PORTAL pins the
        # mouth; an EDGE BRIDGE pins it by its back's CROSSING (27l / 28d)
        edge = None if c is not None else next(
            (edge_of[id(m)] for m in members if edge_of.get(id(m)) is not None), None)
        # 2026-10-30a: a HARD-DECK BRIDGE pins it at the deck's midline
        deck = None if c is not None or edge is not None else next(
            (deck_of[id(m)] for m in members if deck_of.get(id(m)) is not None), None)
        tid_deck[tid] = deck
        pin = bridge_pin(edge, members[0]) if edge is not None else \
            deck_pin(deck, members[0], law) if deck is not None \
            else None if c is not None else next(
            (q for q in (portal_of(m.xy, portals, tn.object.bore_end_tolerance_m)
                         for m in members) if q is not None), None)
        front_pins: list = []
        if pin is not None and c is None and edge is None and deck is None:
            # #1737: a group of bores one mouth object faces opens across
            # every member's opening (``mouth_opening.group_opening``)
            mates = [q for q in (portal_of(m.xy, portals, tn.object.bore_end_tolerance_m)
                                 for m in members)
                     if q is not None and q.object_id == pin.object_id]
            front_pins = (mates or [pin]) if is_entrance_face(pin) else []
            g_w, g_xy = group_opening(mates, axis_ln) if len(mates) > 1 else (0.0, ())
            if g_w > float(getattr(pin, "opening_m", 0.0) or 0.0):
                pin = _dc.replace(pin, opening_m=g_w, opening_xy=g_xy)
        # owner 2026-11-04 (ENTC): a ROOFED portal's ramp is as wide as its
        # opening, edge to edge along the axis (no pavement trace)
        opening = 0.0 if pin is None else float(getattr(pin, "opening_m", 0.0) or 0.0)
        # #1917: and it stands on the opening's EDGES, wherever the road runs in it
        span = opening_halves(axis_ln, getattr(pin, "opening_xy", ()) or ()) \
            if opening > 0.0 and deck is None else None
        beside = None
        if opening > 0.0 and span is None and getattr(pin, "back", ()) and edge is None:
            # 30h (4): a road mapped beside a hung mouth's opening -- its ramp
            # spans both at the face, then runs on the opening's width about it
            span = (0.5 * opening, 0.5 * opening)
            beside = halves_with_road(axis_ln, pin.opening_xy, 0.5 * width)
        if opening > 0.0:
            half = max(span) if span else 0.5 * opening
        if deck is not None:
            axis_ln, moved = deck_mouth(axis_ln, inward, deck)
            mouth = tuple(axis_ln.coords[0])
            stats.portal_mouths.append(f"{tid}: hard-deck bridge {deck.object_id} depth "
                                       f"{deck.depth_m:.2f}, mouth {moved:.1f} m along the bore "
                                       f"to the deck's midline (RULINGS 2026-10-30a)")
        elif pin is not None:
            # the portal is drawn at its anchor: the mouth stands under it; a
            # HANGING portal's cut takes in its whole plan (20an / 20as); an
            # edge bridge's trench stops at its back (27l)
            # RULINGS 2026-11-06c (3): an ENTRANCE face's ramp ends at its front
            axis_ln, moved = (edge_wall_mouth(axis_ln, inward, pin.edge_walls, half)
                              if edge is not None else
                              face_front_mouth(axis_ln, inward, pin.face_plan,
                                               beside or span or half)
                              if is_entrance_face(pin) else
                              roof_back_mouth(axis_ln, inward, pin.face_plan)
                              if getattr(pin, "footed", False) else
                              portal_mouth(axis_ln, inward, pin.anchor_xy,
                                           pin.plan_xy if pin.hanging else ()))
            if getattr(pin, "cover_plan", None) is not None and edge is None and moved == 0.0 \
                    and not is_entrance_face(pin) and not pin.footed and not pin.hanging:
                # #1689 R5b M1: the cap never stands beyond the cover's back
                # (only where portal_mouth left the mouth on the mapped end)
                m1: list[str] = []
                axis_ln, back = roof_back_mouth(axis_ln, inward, pin.cover_plan, rim_off + grid,
                                                span or half, grid, m1)
                moved += back
                stats.portal_mouths.append(
                    f"{tid}: {pin.object_id} cover top {float(pin.cover_top_z):.2f}: mouth "
                    f"{back:.2f} m to stand its cap under the cover's back, "
                    f"{'; '.join(m1)} (#1689 R5 M1)")
            mouth = tuple(axis_ln.coords[0])
            stats.portal_mouths.append(f"{tid}: {pin.object_id} depth {pin.depth_m:.2f}"
                                       + ((f", mouth {moved:.1f} m along the bore to the "
                                           "bridge's back" if edge is not None else
                                           f", mouth {-moved:.1f} m out along the road to "
                                           "the back of its roof" if moved < 0.0 else
                                           f", mouth {moved:.1f} m into the bore to the "
                                           "portal's anchor") if moved else ""))
        # RULINGS 2026-10-28k R1 (``lidar_road``): on a credible survey the
        # mouth is measured from the COVER, never from ground already inside
        # the cut — no sign / a road the survey carries cuts nothing
        rail = c is None and is_rail_group(members)
        design_g = tn.rail_ramp_grade if rail else tn.ramp_grade
        cap_g = tn.rail_ramp_max_grade if rail else tn.ramp_max_grade
        if rail:
            grade_g = min(grade_g, cap_g)
        walls_s = 0.0 if pin is None else float(getattr(pin, "wall_reach_m", 0.0))
        if walls_s > 0.0 and not rail and deck is not None:
            # #2099 R3 D6: a deck mouth's GROUP walls -- inside their reach the
            # grade IS their foot slope, capped, never raised to the design
            # grade; a slope under group_foot_min_grade witnesses nothing
            if float(pin.foot_grade) >= float(tn.object.group_foot_min_grade):
                design_g = min(cap_g, float(pin.foot_grade))
        elif walls_s > 0.0 and not rail:
            # #1938 S3: under an entrance object's walls the ramp climbs at
            # the walls' foot slope -- the object dictates the grade, within
            # the ramp grades (2026-10-08d (1))
            design_g = min(cap_g, max(design_g, float(getattr(pin, "foot_grade", 0.0))))

        def portal_fn(s: float, _ln=axis_ln) -> XY:
            p = _ln.interpolate(min(s, _ln.length))
            return (p.x, p.y)
        road_rd = None if c is not None or pin is not None else survey_mouth(
            airport, law, members, portal_fn, width, credible, rim_off,
            under_airside_pavement(members, cells, cell_tree, law, odecks))
        if deck is not None and survey_deck:
            # #2128 R1 (RULINGS 2026-11-17a (1)): a deck whose survey cut is
            # kept builds its mouth as a KEPT mouth at the lane's floor F
            # (``planar/survey_deck_cut``), never the ladder's
            road_rd = deck_survey_mouth(survey_deck, deck, members, law) or road_rd
        # #1939 R1 / R2: a CLASS-K mouth (a surveyed underpass of one deck,
        # KEPT) stands on the covered extent's edge along the deck, its ring
        # sheared onto it, its floor the survey (``underpass_mouth``)
        k_sk, k_floor, k_notes = None, None, []
        k_ref = k_deck_ref(members, rail, road_rd, c, pin, edge, deck)
        if k_ref is not None:
            if osm_pts is None:          # the deck read (§34 (5)): ids repeat across layers
                osm_pts = {str(w.id): w.points for w in aeroway_decks(airport, law)}
            k_sk, k_axis, k_note = place_mouth(osm_pts.get(k_ref, ()), k_ref, members, axis_ln,
                                               inward, half, rim_off, law)
            k_notes.append(k_note)
            k_reads = member_roads(airport, k_sk, members) if k_sk is not None else []
            if k_sk is not None and k_sk.sigma != 0.0:
                # the verdict once more at the moved mouth, the instrument
                # ALIGNED: the cover as read there, the road the least of the
                # members' own reads outward from L (``member_roads``)
                def k_fn(s: float, _ln=k_axis) -> XY:
                    p = _ln.interpolate(min(s, _ln.length))
                    return (p.x, p.y)
                rd2 = survey_mouth(airport, law, members, k_fn, width, credible, rim_off,
                                   under_airside_pavement(members, cells, cell_tree, law, odecks))
                rd2 = None if rd2 is None or not k_reads else mouth_verdict(
                    law, rd2.cover, min(z for _t, z in k_reads), rd2.paved, rd2.rail)
                if rd2 is None or rd2.verdict != KEPT:
                    k_notes.append(f"#1939 R1: the survey does not read the moved mouth KEPT "
                                   f"({'nothing' if rd2 is None else rd2.verdict or 'digs'}"
                                   + ("" if rd2 is None else f": cover {rd2.cover:.2f}, members' "
                                      f"least road {rd2.road:.2f}") + "): not class K, the "
                                   "square mouth stands")
                    k_sk = None
                else:
                    road_rd, axis_ln, portal_fn = rd2, k_axis, k_fn
                    mouth = tuple(axis_ln.coords[0])
                    g = _dc.replace(g, mouth=mouth, axis=tuple(axis_ln.coords))
            if k_sk is not None:
                got = survey_floor(k_reads)
                if got is None:
                    k_notes.append("#1939 R2: the survey reads no member road at the mouth "
                                   "edge: not class K")
                    k_sk = None
                else:
                    k_floor = got[:2]
                    k_notes.append(got[2])
        if road_rd is not None:      # R2: the zones never grade across the survey's trench
            trench = survey_trench(airport, law, road_rd, axis_ln, width, rim_off)
            if trench is not None:
                survey_cuts.append(trench)
        if road_rd is not None and road_rd.verdict == NO_SIGN:
            stats.refused.append(f"{tid}: {survey_mouth_refusal(road_rd)}")
            continue
        # #1938 N1 (RULINGS 2026-11-13h): a KEPT mouth is still a mouth --
        # built at the surveyed road (``extra`` 0), nothing cut under it
        road_f = None if road_rd is None else road_rd.floor if k_floor is None else k_floor[0]
        face_in = 0.0 if road_rd is None or k_sk is not None or deck is not None \
            else kept_face_shift(
            airport, law, road_rd, tuple(axis_ln.coords[0]), inward, rim_off)
        if face_in > 0.0:
            # #1938 round 3: its cap at the top of the face it stands on, so
            # the portal face is drawn full height (``kept_face_shift``)
            axis_ln, _moved = portal_mouth(axis_ln, inward, (
                axis_ln.coords[0][0] + inward[0] * face_in,
                axis_ln.coords[0][1] + inward[1] * face_in))
            mouth = tuple(axis_ln.coords[0])
            g = _dc.replace(g, mouth=mouth, axis=tuple(axis_ln.coords))   # the readers' mouth
        if road_rd is not None and k_sk is None:   # R4: the ramp closes the depth on the road
            design_g = survey_design_grade(airport, law, portal_fn, road_rd, design_g, cap_g)
        # Q286 (#1629): a road crossing over the bore at its mouth is its deck
        decked_by = road_over_mouth([m.bore.line for m in members], g.mouth, cells, polys,
                                    half + 2.0 * rim_off + gap) \
            if c is None and pin is None and edge is None else ""
        crossing = () if c is not None else crossing_roads(   # #1028 Q32: never through a road
            axis_ln, roads_ix, law, [m.approach for m in members if hasattr(m, "approach")])
        clear = None if c is not None else _mouth_at_pavement(   # #971: stop AT the pavement
            g, axis_ln, cells, polys, pads, law, _cut_roles, half, rim_off, gap, spacing_g,
            grid, [d[3] for d in deck_intervals(
                axis_ln, half + rim_off, bridges, bridge_lines, bridge_tree, law,
                [m.bore.line for m in members] if edge is None else [],
                deck_witness_for(airport, law, [
                    w for m in members for w in m.bore.ways]), plates)]
            + [d[3] for d in object_deck_intervals(axis_ln, half + rim_off, odecks)],
            airport=airport, crossing=crossing, pinned=pin is not None, road_floor=road_f,
            road_extra=0.0 if road_rd is None else road_rd.extra,
            cutting=cutting_of(airport, law, road_rd, width),      # #1939
            skew=k_sk, entrance=pin is not None and is_entrance_face(pin),
            slide=edge is None and deck is None,
            own_lines=() if edge is None and deck is None else [
                LineString(m.approach) for m in members
                if len(getattr(m, "approach", ()) or ()) >= 2],
            own_area=None if edge is None else Polygon(edge.plan).buffer(rim_off),
            own_cut=None if deck is None else deck_polygon(deck).buffer(rim_off),
            keep_out=[(strip_u, "runway_strip")] if strip_u is not None and pin is None
            and edge is None and not decked_by else ())
        if pin is not None and clear is not None and clear[4].startswith(PORTAL_YIELDS):
            # the MOUTH yields to the taxiway at the opening (clause 1); the
            # DEPTH does not when the object states it (20am / 20ar): a
            # hanging face, or an object that states its floor (an entrance
            # object, a tall roofed portal) keeps it at the slid mouth
            # (#1903 KLAX: Underpass_2 fell to the bore law, 3.5 m under it)
            keeps = pin.hanging or pin.floor_z is not None
            stats.portals_unpinned.append(f"{tid}: {pin.object_id} — {clear[4]}"
                                          + (" (a hanging face keeps its depth: 20am / 20ar)"
                                             if pin.hanging else
                                             f" (the object states its floor {pin.floor_z:.2f}: "
                                             f"kept, 20am / 20ar)" if keeps else ""))
            if not keeps:
                pin = None
        face = pin is not None and pin.hanging and edge is None   # a bare face (Q168)
        if clear is not None and clear[0] is None:
            stats.refused.append(f"{tid}: {clear[4]}")
            continue
        behind = clear[7] if clear is not None and len(clear) > 7 else None
        if behind is not None:
            # #2099 F2 P1b: a taxiway behind an entrance mouth's line bounds
            # its cap (``mouth_behind``); the mouth stays at the face
            g = _dc.replace(g, cap_off=behind[0] if g.cap_off is None
                            else min(g.cap_off, behind[0]))
            stats.portal_mouths.append(f"{tid}: {pin.object_id} cap {behind[0]:.2f} m behind "
                                       f"the mouth line, short of the taxiway behind it "
                                       f"(#2099 F2 P1b)")
        portal_axis = axis_ln
        axis_ln, mouth = (clear[0], clear[1]) if clear is not None else (axis_ln, mouth)
        stretch = None if clear is None else covered_stretch(
            portal_axis, axis_ln, [portal_axis] + [LineString(m.approach) for m in members
                                                   if len(getattr(m, "approach", ()) or ()) >= 2],
            half + rim_off, grid)
        if stretch is not None:
            covered[tid] = stretch
        # where a ramp NOTHING frames must have topped out: its road's own end
        # (#1028: where the axis leaves the mapped road, not its straight extension)
        # (a bore whose approach walked no mapped way at all follows its own line),
        # read from the MAPPED portal (#1337: a slid mouth stays on its road)
        on_road = c is None and any(walked_m(m.approach, m.inward, reach) > 0.0
                                    for m in members if hasattr(m, "approach"))
        road_end, past_end = road_end_after_slide(
            portal_axis, axis_ln, roads_ix, half, spacing_g) if on_road else (None, "")
        if past_end:
            stats.refused.append(f"{tid}: {past_end}")
            continue
        # (the top's one station of slack, ``ramp_top``, may stand past it)
        run_ends: list[tuple[float, str]] = [(axis_ln.length if road_end is None
                                              else road_end + spacing_g,
                                              "the mapped road's end")]
        if tid in run_limits:
            run_ends.append(run_limits[tid])
        # 2026-10-08c (1): grade_g is a CAP; a ramp no object frames is
        # built at its DESIGN grade (``unframed_ramp``)
        fits = False

        def axis_fn(s: float, _ln=axis_ln) -> XY:
            p = _ln.interpolate(min(s, _ln.length))
            return (p.x, p.y)

        # THE MOUTH DATUM is the MOUTH WALL NODE's DEM − mouth_depth_m
        # (09-03b): the rim's cap centre, the rim stand-off in front of
        # the mouth line — not the axis point's sample (measured LEMD
        # -15327+-5980: a cutting whose cap stands 2 m above the axis
        # sample; the ramp planned from the axis sample was 0.2 % over cap).
        # An OBJECT corridor's datum is ground(mouth) − depth (the floor
        # slab or the bore law, ``mouth_depth = "floor_slab"``, 2026-09-08l),
        # read by the corridor reader.
        cap_c = (mouth[0] + inward[0] * rim_off, mouth[1] + inward[1] * rim_off)
        # an edge bridge's cap stands at its deck level (``bridge_span``)
        mouth_dem = c.mouth_dem_z if c is not None else (
            edge.deck_z if edge is not None else deck.deck_z if deck is not None
            else dem_z_at(airport, cap_c))
        if k_sk is not None:
            mouth_dem = road_rd.cover        # #1939 R2: the cap stands at the survey's cover
        if pin is not None and getattr(pin, "back", ()) and edge is None and deck is None:
            # 30h (2): a hung mouth's cap stands on its back's own plates
            mouth_dem = plates_z(pin.back, cap_c)
        if math.isnan(mouth_dem):
            stats.refused.append(f"{tid}: no DEM at the mouth")
            continue
        if c is None and edge is None and deck is None and not face and road_rd is None \
                and not getattr(pin, "back", ()):
            # (a mouth the credible survey decides keeps the survey's cover:
            # R1 measured it, #1938 N1 -- ``survey_mouth_note`` says so)
            # THE MOUTH CREST IS THE ROAD'S GROUND, NOT THE OVERBRIDGE'S
            # (spec §33 (3); owner RULINGS 2026-09-13d item 6).  `crest =
            # "dem"` samples the DEM at the mouth node; a portal's cover may
            # stand up to mouth_depth_m above the road it lets out onto, and
            # no more — a sample that stands HIGHER is not the portal's
            # cover but an OVERBRIDGE EMBANKMENT crossing the road (measured
            # LEMD bore -5931's south mouth: DEM 610.23 at the cap against
            # 603.9-604.3 along the approach 12-24 m out, a 5.0-5.8 m rim
            # wall and a ramp that DESCENDED).  The crest is capped at the
            # approach's ground + mouth_depth_m; the cap only bites beyond
            # split_tol_m, the materiality the sim read is judged at.
            ground = _approach_ground(airport, axis_fn, tn.mouth_depth_m, spacing_g)
            cap_z = ground + tn.mouth_depth_m if not math.isnan(ground) else None
            if cap_z is not None and mouth_dem - cap_z > tol_m:
                stats.crest_from_approach.append(
                    f"{tid}: mouth crest {mouth_dem:.2f} -> {cap_z:.2f} — the DEM at the mouth "
                    f"stands {mouth_dem - ground:.2f} m over the approach's ground {ground:.2f} "
                    f"(> mouth_depth_m {tn.mouth_depth_m} + split_tol_m {tol_m}): an "
                    f"overbridge embankment, not the portal's cover (§33 (3))")
                mouth_dem = cap_z
        mouth_z = c.floor_z if c is not None else road_f if road_f is not None else \
            pin.floor_z if pin is not None and pin.floor_z is not None else \
            mouth_dem - (tn.mouth_depth_m if pin is None else pin.depth_m)
        # #1028: a slid mouth's road profile
        slid_depth = None if pin is None else mouth_dem - mouth_z
        if face:
            # a bare face's top is flush with the ground beside the cover
            # (RULINGS 2026-10-26p Q168, 20am / 20ar), never over the cap's
            # own ground; the object wins over the slid road profile
            mouth_z = min(face_top_z(airport, law, members, mouth, mouth_dem) - pin.depth_m,
                          mouth_dem - grid)
            slid_depth = mouth_dem - mouth_z
        elif clear is not None and clear[5] is not None and clear[5] > mouth_z:
            mouth_z, slid_depth = clear[5], mouth_dem - clear[5]
        elif road_rd is not None:
            # R1's ONE value: the constraint ties the floor to its cap by it,
            # the census reads it (``publication.tunnel_mouth_depths``)
            slid_depth = mouth_dem - mouth_z
            if slid_depth <= tol_m:
                stats.refused.append(
                    f"{tid}: {survey_mouth_refusal(_dc.replace(road_rd, verdict='kept'))}")
                continue
        if rt is not None and c is None and level_b is not None:
            # Q344 a / owner 2026-11-03 "7 m everywhere under the A1 decks": a
            # run-through's floor is the airport's level B under the airside
            # beside its mouth, over every object's own rung — the depth the
            # solve ties the floor to its cap by (``Tunnel.depth_m``)
            mouth_z, slid_depth = mouth_dem - level_b, level_b
        # decks across the corridor.  TWO orthogonal readings at one
        # call: §34 (12) (4) decides WHETHER a deck severs (15ap, the
        # cutting witness), §33 (6) C3' its LATERAL EXTENT (the pack's
        # parapet pairs, the SAME plates)
        _bores = [m.bore.line for m in (g.members or ())
                  if getattr(m, "bore", None) is not None]
        _under = [w for m in (g.members or ()) for w in
                  (getattr(m.bore, "ways", ()) if getattr(m, "bore", None) else ())]
        # (an edge bridge's cut is the cut's whole width: a way crossing it
        # at a skew runs inside for longer than a lane's corridor, and is
        # still a deck over it — the ALONGSIDE limb is a lane corridor's)
        deck_ivals = deck_intervals(axis_ln, half + rim_off, bridges, bridge_lines,
                                     bridge_tree, law, _bores if edge is None else [],
                                     deck_witness_for(airport, law, _under), plates)
        below_grade_note = deck_witness_notes()
        obj_ivals = object_deck_intervals(axis_ln, half + rim_off, odecks)
        if obj_ivals:
            # the object law governs where an object bridge stands: a
            # mapped bridge way over it mints no terrain deck (08-30d)
            ou = unary_union([dp for _o, _s0, _s1, dp, _z in obj_ivals])
            deck_ivals = [d for d in deck_ivals if not d[3].intersects(ou)]
        design_grade = g.design_grade if c is not None else design_g
        pav_ivals: list = []
        if c is not None and g.kind == WALL_KIND:
            # A WALL CORRIDOR (Law C, spec §6a rows 12/13): the floor is the
            # wall bottom, never a climb inside the walls; NO deck is read
            # anywhere along it — inside the walls the deck is the family's
            # own roof (the headroom test read it), and beyond them a mapped
            # bridge way is the pack's own VIADUCT over the sunken road
            # (measured OTHH TerminalRoads_03_004@1/b: the terrain deck the
            # bore model mints for way −8543 severed the ramp and held its
            # top 3.15 m under the ground — a demotion; spec §6b)
            fits = False
            deck_ivals = []
            obj_ivals = []
            design_grade = 0.0          # a climbing corridor: ``full_wall_ramp`` below
        elif c is not None and g.kind == "door":
            # §47 (6): the ramp descends INSIDE the well to the sill at the
            # building wall, at the grade the well gives (RULINGS
            # 2026-10-07e, ``door_ramps.door_profile``) — always fits
            deck_ivals, obj_ivals, pav_ivals = [], [], []
            far_ground = dem_z_at(airport, axis_fn(g.hull_s))
            if math.isnan(far_ground):
                far_ground = c.mouth_dem_z
            mouth_z, design_grade = _door_profile(c.floor_z, far_ground, g.hull_s)
            fits = True
        elif c is not None and g.climbs:
            # THE RAMP INSIDE THE WALLS (05n-1): the climb starts AT the
            # mouth — or beyond the last PAVEMENT DECK inside the walls
            # (2026-09-06f: a taxi-family cell spanning the corridor is a
            # deck over the ramp, never cut; the ramp is flat at the mouth
            # datum under it) — and tops at the wall end when the RISE to
            # the ground there (the DEM at the wall end, less the mouth
            # datum: the depth on flat ground, more on relief) fits at the
            # law — along the axis AND over the ring pairs' direct distance
            # (the census prices chords) — else it continues beyond at
            # ramp_max_grade along the approach (mapped bridges inside the
            # walls are not read: the walls are the object's)
            deck_ivals = [d for d in deck_ivals if d[1] >= g.hull_s]
            obj_ivals = [d for d in obj_ivals if d[1] >= g.hull_s]
            pav_ivals = pavement_deck_intervals(axis_ln, half + rim_off, g.hull_s, cells, polys,
                                                 cell_tree, law, grid)
            resume = max([0.0] + [s1 + gap for _d, _s0, s1, _p in pav_ivals])
            e = axis_fn(g.hull_s)
            far_ground = dem_z_at(airport, e)
            rise = (far_ground - mouth_z) if not math.isnan(far_ground) else c.depth_m
            rise = max(rise, 0.0)
            # the ring pairs the census prices: the resume line's corners
            # against the wall end's — their least DIRECT distance (a
            # curved corridor's inner corners stand nearer each other than
            # the axis chord; LEMD Bridge4: 116 m against a 121 m chord,
            # where the crude chord − width read 102 m and sent the climb
            # 430 m beyond the walls up a 7 % bank)
            chord = corner_distance(axis_fn, resume, g.hull_s, g.half_fn, half)
            run = g.hull_s - resume
            fits = (run * grade_g >= rise - 1e-9 and chord * grade_g >= rise - 1e-9)
            design_grade = min(grade_g, rise / max(run, 1e-9))
            if fits:
                deck_ivals, obj_ivals = [], []
            else:
                # the climb beyond the walls is planned first WITHOUT
                # decks: a deck beyond where the ramp already meets the DEM
                # is not over the ramp (OTHH tunnel_sw: a bridge 400 m out)
                design_grade = grade_g
                s_free, _ss = _ramp_top(airport, law, axis_fn, mouth_z, resume, spacing_g,
                                        s_min=g.hull_s, grade=grade_g)
                if s_free is not None:
                    deck_ivals = [d for d in deck_ivals if d[1] <= s_free]
                    obj_ivals = [d for d in obj_ivals if d[1] <= s_free]
        k_ss = ring_stations(law, airport.dem, spacing_g) if k_sk is not None else None
        if k_ss is not None:
            # #1939 R1: a K ring is the mouth's two stations; a deck beyond them
            # is not over it
            deck_ivals = [d for d in deck_ivals if d[1] < k_ss[-1]]
            obj_ivals = [d for d in obj_ivals if d[1] < k_ss[-1]]
        if c is None and g.climbs and (deck_ivals or obj_ivals) and k_ss is None:
            # #450: a MAPPED bore's decks are the ones over its ramp too
            # — the ones it is under even AT THE CAP.  A deck the cap's
            # climb tops out before is an OBSTRUCTION of the design-grade
            # ramp, never its roof (2026-10-08d (1)): the ramp steepens to
            # top out short of it (``run_ends``)
            before = [d[1] for d in deck_ivals] + [d[1] for d in obj_ivals]
            deck_ivals, obj_ivals = decks_over_climb(
                deck_ivals, obj_ivals, gap, lambda s0: _ramp_top(
                    airport, law, axis_fn, mouth_z, s0, spacing_g, grade=grade_g)[0])
            kept = {d[1] for d in deck_ivals} | {d[1] for d in obj_ivals}
            run_ends += [(s0 - gap, "a deck across the approach") for s0 in before
                         if s0 not in kept]
        climb_from = 0.0
        climb_from = max([climb_from] + [s1 + gap for _w, s0, s1, _p in deck_ivals]
                         + [s1 + gap for _d, s0, s1, _p in pav_ivals]
                         + [s1 + gap for _o, s0, s1, _p, _z in obj_ivals])
        edge_far = None
        edge_seats: tuple = ()
        edge_covers: tuple = ()
        edge_floor: tuple = ()
        level_to = None       # the open stretch between two bridges: level to here
        ramp_walled = deck is not None and walled_ramp(deck, members[0].xy, law)
        if deck is not None:
            # 2026-10-30a (2): the floor is level under the whole deck at its
            # bottom and climbs beyond its edge — or stays at the floors to
            # the next deck over the same road (``deck_bridge.deck_seats``)
            if deck_paved is None:
                deck_paved = unary_union([p for p, c in zip(polys, cells, strict=False)
                                          if c.role in rolled_on_roles(law)])
            # the deck this one runs through to (``structure_overlap``: the
            # one place two cuts on one road are paired)
            # #2099 R3 B1: two decks are one trench only where the corridor
            # AS BUILT between them is clear of the airside cut roles -- the
            # set the clip loop below stops on (``air_refs``), one definition
            if deck_air is None:
                deck_air = unary_union([p for p, c in zip(polys, cells, strict=False)
                                        if c.ref in air_refs])
            # #2099 G3 A: a corridor its group's walls line and climb along
            # is a ramp to their end, never run through to a further deck
            partner = None if ramp_walled else \
                rt.partner_deck if rt is not None and rt.partner_deck is not None \
                else deck_partner(deck, axis_ln, deck_bridges, deck_air, half + rim_off + gap)
            flat_to, level_to, edge_floor, edge_seats, deck_next = deck_seats(
                deck, axis_ln, partner, gap)
            climb_from = max(climb_from, flat_to)
        if off_road(pin, mouth_z, law):
            # #2221: the floor stays level under a seated floorless portal,
            # then climbs (``planar/portal_level``)
            climb_from = max(climb_from, level_to_s(pin, axis_ln))
        if edge is not None:
            # 27r / 28d Q213: the floor stays at the objects' bottom under the
            # whole edge object, then climbs (``bridge_span.edge_flat_s``) —
            # or, running into another edge bridge's back, stays level to it
            climb_from = max(climb_from, edge_flat_s(edge, axis_ln))
            edge_far = far_back_s(edge, axis_ln, edge_bridges)
            # the floor hangs from each bridge's seat (``EdgeBridge.seat``),
            # its own first; back to back it runs linearly from this
            # object's bottom at its end to the other's at its back (owner
            # RULINGS 2026-10-28u Q271 (b)): never deeper than either
            # object's bottom, never level at the shallower one
            met = (edge, *(edge_far[1] if edge_far is not None else ()))
            if edge_far is not None:
                edge_floor = (min(climb_from, edge_far[0]), edge_far[0])
                level_to = edge_far[0]
            edge_seats = tuple((b.object_id, b.seat, b.depth_m) for b in met)
            edge_covers = tuple(tuple(p.exterior.coords) for b in met
                                for p in getattr(b.cover, "geoms", [b.cover])
                                if p.geom_type == "Polygon")
        if rt is not None and c is None and level_to is None \
                and not (ramp_walled and rt.partner_deck is not None):
            # 2026-11-03b Q340 a: the road stays down to its run line
            level_to = run_stop_s(axis_ln, rt, 0.5 * gap)
            if level_to is not None:
                climb_from = min(climb_from, level_to)
        shell_wall = None
        if shells and c is None:
            # #2062 R3b B (13x (2)): the floor stays level along a storey
            # shell standing on it, then climbs (``planar/storey_floor``);
            # the shell's plan is a WALL of the trench
            s_lvl, s_why, s_plans = shell_level_s(_foreign_shells(shells, pin), tid, axis_ln,
                                                  half, climb_from, walls_s + spacing_g)
            shell_wall = unary_union(s_plans) if s_plans else None
            stats.refused.extend(s_why)
            if s_lvl is not None and s_lvl > climb_from:
                climb_from = s_lvl
                stats.shell_levels.append(f"{tid}: level to s {s_lvl:.1f} m along a storey "
                                          "shell standing on its floor (R3b B)")
        if g.climb_from_s is not None and not fits:
            # a door ramp (09-08b/c): the well floor stays at the sill, the
            # climb starts at the well's outer edge
            climb_from = max(climb_from, g.climb_from_s)
        # A RAMP THE PACK'S OWN OBJECTS FRAME (owner RULINGS 2026-10-07e)
        # takes its length and depth from them and no grade cap: the §34
        # (9) lifted-cap record carries it (``publication.lifted_caps``),
        # so the solve and both census readers price it at its own grade
        pinched = None
        if g.kind == WALL_KIND and c is not None and g.climbs:
            plan = full_wall_ramp(dem_z_at(airport, axis_fn(g.hull_s)), g.profile, mouth_z,
                                  g.hull_s)
            if isinstance(plan, str):
                stats.refused.append(f"{tid}: {plan}")
                continue
            climb_from, design_grade, fits = 0.0, plan, True
        if c is not None and g.climbs and g.kind in (WALL_KIND, "door"):
            pinched = (OBJECT_FRAMED, g.hull_s, design_grade)
        # a group's length law is measured from where its climb starts
        max_len_g = None if g.max_length_m is None else climb_from + g.max_length_m + spacing_g
        if k_ss is not None:
            # #1939 R1: the ring [0, R] on the survey -- no climb is planned
            # (``_unframed_climb`` skipped): the floor and the ground beyond pin it
            ss, s_top, climb_from, design_grade = list(k_ss), k_ss[-1], 0.0, 0.0
        elif g.climbs and c is not None and fits:
            ss = [spacing_g * k for k in range(int(g.hull_s // spacing_g) + 1)]
            if g.hull_s - ss[-1] > 1e-6:
                ss.append(g.hull_s)
            if climb_from > 0.0 and all(abs(s - climb_from) > 1e-6 for s in ss):
                ss = sorted(ss + [climb_from])      # the resume station beyond the deck
            s_top = g.hull_s
        elif g.climbs and level_to is not None:
            # the open stretch between two edge bridges, back to back: one
            # datum, its slope from bottom to bottom ``constraints/edge_floor``'s
            s_top = max(spacing_g, level_to)
            ss = [spacing_g * k for k in range(int(s_top // spacing_g) + 1)]
            if s_top - ss[-1] > 1e-6:
                ss.append(s_top)
            climb_from = s_top
        elif g.climbs:
            if c is not None and c.far_closed:
                stats.refused.append(f"{tid}: the {grade_g:.0%} climb cannot reach the "
                                     f"ground inside the walls ({c.depth_m:.2f} m over "
                                     f"{g.hull_s:.0f} m) and the far end is a wall")
                continue
            if c is None:
                # NO OBJECT FRAMES IT: the design grade, steeper only where
                # that cannot top out in its run (2026-10-08c (1) / 08d (1))
                if tid in at_cap:           # 2026-10-14j: the overlap tie-break, at the cap
                    s_top, ss = _ramp_top(airport, law, axis_fn, mouth_z, climb_from,
                                          spacing_g, grade=cap_g, max_len=max_len_g)
                    design_grade, steepen_note = cap_g, (
                        _bend_note(law) if at_cap[tid] == BEND_CAP
                        else _cap_note(law, at_cap[tid]))
                else:
                    got, s_top, ss, steepen_note = _unframed_climb(
                        airport, law, axis_fn, mouth_z, climb_from, spacing_g, run_ends, max_len_g,
                        design=design_g, cap=cap_g)
                    design_grade = got if got is not None else design_grade
            else:
                s_top, ss = _ramp_top(airport, law, axis_fn, mouth_z, climb_from, spacing_g,
                                      s_min=g.hull_s, grade=grade_g, max_len=max_len_g)
            if s_top is None:
                if any(math.isnan(dem_z_at(airport, axis_fn(s))) for s in ss):
                    stats.refused.append(f"{tid}: no DEM along the climb (the corridor leaves "
                                         f"the DEM / reaches water) within {ss[-1]:.0f} m")
                else:
                    ds = [dem_z_at(airport, axis_fn(s)) for s in ss]
                    m = axis_fn(climb_from)
                    e = axis_fn(ss[-1])
                    lim = tn.max_ramp_length_m if g.max_length_m is None else g.max_length_m
                    stats.refused.append(f"{tid}: the {grade_g:.0%} climb from "
                                         f"{mouth_z:.2f} at s {climb_from:.0f} does not reach the "
                                         f"DEM ({min(ds):.2f}..{max(ds):.2f}) within "
                                         f"{lim:.0f} m (axis {axis_ln.length:.0f} m, "
                                         f"chord at the end {math.hypot(e[0] - m[0], e[1] - m[1]):.0f} m, "
                                         f"half {half:.1f} m)")
                continue
            if c is not None and all(abs(s - g.hull_s) > 1e-6 for s in ss):
                # the station ON the wall end: the trench spans the walls
                ss = sorted(ss + [g.hull_s])
        else:
            # a trench flat at the mouth depth (two mouths, 05n-1 at each):
            # stations along the walls, the last one ON the far end line
            ss = [spacing_g * k for k in range(int(g.hull_s // spacing_g) + 1)]
            if g.hull_s - ss[-1] > 1e-6:
                ss.append(g.hull_s)
            s_top = g.hull_s
            climb_from = g.hull_s
        # a building pad across the approach CLIPS the ramp at the pad's
        # edge (08-07 ruling 3); an object corridor's WALLS are never
        # clipped (05k-1 / 08-26): only its ramp BEYOND the walls is
        top_pinned = g.climbs and level_to is None and k_sk is None
        clipped_by = ""
        # §33 (6) C2': the station set keeps the WALL'S OWN vertices
        ss = [s for s in seed_wall_stations(ss, c, grid) if s <= s_top + 1e-9]
        front, taper = None, 0.0
        if front_pins and span and face_front > 0.0 and face_front < s_top:
            # #2062 R3b C / R4: the FRONT FLOOR's target -- as wide as the
            # face's front wall for ``face_front_m``, one square step back
            # to the opening; the lateral fit below stands it clear
            fh = beside or front_halves(axis_ln, front_pins)
            if fh is not None and (fh[0] > span[0] + grid or fh[1] > span[1] + grid):
                front = (max(fh[0], span[0]), max(fh[1], span[1]))
                # the step back to the opening: a 1:1 taper (a square step
                # folds the rim's stand-off, ``structure_geometry._clear``)
                taper = max(grid, grid * math.ceil(max(front[0] - span[0], front[1] - span[1])
                                                   / grid))
                for q in (face_front, face_front + taper):
                    if q < s_top and all(abs(s_ - q) > 1e-6 for s_ in ss):
                        ss = sorted(ss + [q])
        beyond = beyond_strip(axis_fn, g.hull_s, reach + width) if c is not None and g.climbs else None
        walled = c is None and pin is not None and walls_s > 0.0 and g.climbs
        if walled:
            # #1938 S2: inside an ENTRANCE object's wall reach the ramp is the
            # trench between the pack's own walls -- never clipped there, as
            # an object corridor's walls are not (05k-1 / 08-26)
            beyond = beyond_strip(axis_fn, walls_s, reach + width)
        pin_hosts = set(clear[6]) if clear is not None and len(clear) > 6 else set()
        if shell_wall is not None:
            # R3b B: a cell under a shell standing on the floor hosts no pin
            pin_hosts -= {r for p_, r in pads if p_.intersection(shell_wall).area
                          >= 0.5 * max(p_.area, 1e-9)}
        # a door ramp's HOST cells: the ones its well stands in
        host: set[str] = set()
        if (g.stop_at_pavement or g.kind == WALL_KIND) and stop_tree is not None \
                and c is not None:
            near = c.footprint.buffer(grid)
            host = {stops[int(j)][1] for j in stop_tree.query(near, predicate="intersects")}
            if g.kind == WALL_KIND:
                # a building PAD hosts a Law C ramp only when it is FLAT
                # ground (DEM relief within basin.contact_band_m); a pad on
                # RELIEF is a levelled plane the ramp's top cannot meet at
                # the DEM (LEMD Cargo-NEWCO@5/a: 3.2 m over the plane) — it
                # stops the ramp, the walls still cut it (08-26)
                host = {ref for ref in host
                        if ref not in pad_refs or _pad_relief_m(airport, pad_poly[ref]) <= band_m}
        half_fn = (lambda _s, _span=span: _span) if span else \
            None if opening > 0.0 else g.half_fn
        traced: list[str] = []
        # §34 (12) (3) / #971: a MAPPED bore's ramp stops short of airside and
        # of the pavement over it (``structure_mouth``); a pack-stated corridor
        # is authored geometry — its crossing of airside IS an underpass
        # (RULINGS 2026-09-15w) — and keeps the building pads alone
        osm_stops, osm_tree = clear[2:4] if clear is not None else (pads, pad_tree)
        if c is None and opening <= 0.0:
            # THE RAMP WIDTH FROM THE PAVEMENT (2026-09-06b (2)): a pavement
            # tracing the road sets the ramp's edges per station
            pav_hw, traced = pavement_half_widths(axis_fn, ss, cells, polys, law, half)
            # #807: a dual's edges are its carriageways' — one span where they fold
            wide = len(members) >= 2         # #1939: a dual's trace never narrows it
            dual_fn = compose_half_fn(pav_hw, dual_half_fn(axis_fn, members, half), half, half_fn,
                                      wide)
            half_fn = compose_half_fn(pav_hw, None, half, half_fn, wide)
            if dual_fn is not half_fn and sheared_ring(k_sk, c, axis_fn, ss, half, rim_off,
                                                       inward, grid, g, dual_fn) is not None:
                half_fn = dual_fn
        if deck is not None and is_generated(deck):
            # #2131 THE CUT CARRIES THE DRAWN ROAD'S SHOULDERS: a generated
            # deck's ramps run ``[deck_gen] shoulder_m`` wider each side, as
            # its floor does (``deck_generated.cut_reach``)
            shoulder = float(law.tables.structures.deck_gen.shoulder_m)
            half_fn = widened_half_fn(half_fn, half, shoulder)
            half += shoulder
        # §33 (6) B: an OBJECT CUT's ring is its OWN trench polygon
        def _ring(ss_try):
            return sheared_ring(k_sk, c, axis_fn, ss_try, half, rim_off, inward, grid, g,
                                half_fn)
        dead_end = None      # #2072 A: (pavement ref, station) stopping a deck trench
        carried: set[str] = set()
        if shell_wall is not None:
            # R3b B: the shell's own cells are its wall, never a stop
            carried |= {r for p_, r in pads if p_.intersection(shell_wall).area
                        >= 0.5 * max(p_.area, 1e-9)}
        carried_by: list[tuple[str, str]] = []
        # #2062 R5 E′1: the carry test (the floor's highest level under a deck)
        _carry = functools.partial(
            _carry_test, obj_ivals=obj_ivals, gap=gap, clearance=clearance_m, reads=deck_reads,
            floor_at=functools.partial(_floor_under, mouth_z, design_grade, climb_from))
        if span and c is None:
            # #2062 R4 C′ + F: THE ONE LATERAL FIT (``front_band.lateral_fit``)
            f_stops, f_tree = (stops, stop_tree) if g.stop_at_pavement else (osm_stops, osm_tree)
            table, fit_notes = lateral_fit(
                ss, span, front, face_front, taper, 0.5 * width,
                walls_s if walled else 0.0,
                functools.partial(_probe_ring, k_sk, c, axis_fn, ss, half, rim_off, inward,
                                  grid, g, beyond),
                functools.partial(_pad_hit, pads=f_stops, tree=f_tree, gap=gap),
                f_stops, set(host if g.stop_at_pavement else carried) | pin_hosts,
                None if g.stop_at_pavement else _carry, axis_fn, axis_ln, rim_off, gap, grid,
                spacing_g)
            half_fn = halves_fn(table)
            if front is not None or fit_notes:
                w0 = table[min(table)]
                stats.portal_mouths.append(
                    f"{tid}: lateral fit (R3b C, R4 C′ + F): mouth {w0[0] + w0[1]:.1f} m (opening "
                    f"{span[0] + span[1]:.1f} m"
                    + (f", front {front[0] + front[1]:.1f} m for {face_front:.1f} m"
                       if front is not None else "") + ")"
                    + ("; " + "; ".join(fit_notes) if fit_notes else ""))
        while True:
            geom = _ring(ss)
            if geom is None:
                if c is None and g.climbs and tid not in at_cap:
                    # 2026-10-14j: a ramp steepens to the cap before its bore
                    # is refused -- a design-grade ramp reaching past a bend
                    # tighter than its corridor is re-planned shorter (a
                    # level-B floor deepened it, 11-03b; H7 east at LFPG)
                    bend_cap[tid] = BEND_CAP
                stats.refused.append(f"{tid}: the approach bends tighter than the corridor "
                                     f"(ramp or wall ring self-intersects)")
                break
            probe = geom.outer if beyond is None else geom.outer.intersection(beyond)
            if probe.is_empty or (c is not None and (g.kind == WALL_KIND or not g.climbs)):
                # 07b (2): a Law C ramp stands inside its own walls; a FLAT
                # object trench (no climb) is walls end to end, never
                # clipped and senior to a pad (05k-1 / 08-26; #946)
                hit = None
            elif g.stop_at_pavement:
                hit = _pad_hit(probe, stops, stop_tree, gap, host)
            else:
                hit = _pad_hit(probe, osm_stops, osm_tree, gap, carried)
                by, why = _carry(hit, probe, osm_stops) if hit is not None else ((), "")
                if why:
                    stats.portal_mouths.append(f"{tid}: {why} (R3b E, R5 E′1: the stop stands)")
                if by:
                    # #2062 R3b E / R5 E′1: a stop inside the corridor only
                    # under OBJECT DECKS with a bridge read and the clearance
                    # is carried over the ramp by them: the ramp runs on
                    carried.add(hit)
                    carried_by.extend((hit, oid) for oid in by)
                    stats.portal_mouths.append(f"{tid}: {hit} is carried over the ramp by "
                                               f"object deck(s) {list(by)} (R3b E, R5 E′1)")
                    continue
            if hit is None:
                break
            clipped_by = hit
            top_pinned = False
            if deck is not None:
                # #2072 A: airside pavement or a BUILDING PAD -- the deck
                # trench's floor is a pinned level (B1), so a pad clipping
                # it is a rim like the pavement, never a ramp ending free
                dead_end = (hit, ss[-1]) if hit in air_refs or hit in pad_refs else None
            if walled and len(ss) >= 2 and ss[-2] < walls_s - 1e-6 < ss[-1] - 2e-6:
                # #1938 round 3: a stop beyond the walls clips the ramp ON the
                # wall end (as at an object corridor's ``g.hull_s``), never a
                # station short of the walls
                ss, s_top = ss[:-1] + [walls_s], walls_s
                continue
            if len(ss) <= 2 and dead_end is not None:
                break               # #2072 A3: level to the stop (below), never refused
            if len(ss) <= 2:
                stats.refused.append(
                    f"{tid}: the mouth stands against "
                    f"{'building pad' if hit in pad_refs else 'pavement'} {hit}")
                if hit in pad_refs:
                    pad_ends.update({bore_end(m): str(hit) for m in members})
                geom = None
                break
            ss = ss[:-1]
            s_top = ss[-1]
        if geom is None:
            continue
        if clipped_by and walled:
            # #1938 round 3: UNDER THE WALLS THE GRADE IS THE WALLS' (S3): a
            # stop beyond them clips the ramp, which ends free at its last
            # station (08-07 ruling 3), and never steepens the walled stretch
            # off the pack's wall feet (2026-10-08c (1)'s refit is for a ramp
            # nothing frames; measured EGLL: 9.65 % buried the feet 1.3 m)
            steepen_note = (f"#1938 round 3: {clipped_by} beyond the walls clips the ramp at "
                            f"{s_top:.1f} m; the grade under the walls stays their foot slope "
                            f"{100.0 * design_grade:.2f} % (08-07 ruling 3: the ramp ends free)")
        elif clipped_by and c is None and g.climbs and k_sk is None:
            # STOPPED SHORT OF ITS TOP is a run end too: the least grade up
            # to the cap that tops out BEFORE the stop builds the ramp whole
            got, s_fit, _ss, note = _unframed_climb(
                airport, law, axis_fn, mouth_z, climb_from, spacing_g,
                [(s_top, f"{clipped_by} stops the ramp")], strict=True,
                design=design_g, cap=cap_g)
            ss_fit = [s for s in ss if got is not None and s <= s_fit + 1e-9]
            geom_fit = _ring(ss_fit) if len(ss_fit) >= 2 else None
            if geom_fit is not None and _pad_hit(
                    geom_fit.outer if beyond is None else geom_fit.outer.intersection(beyond),
                    osm_stops, osm_tree, gap) is None:
                ss, s_top, geom, design_grade, steepen_note = ss_fit, s_fit, geom_fit, got, note
                clipped_by, top_pinned = "", True
        dead_cut = None
        if dead_end is not None and clipped_by == dead_end[0]:
            # #2072 A1: no ramp tops out before the airside pavement (or the
            # building pad) stopping the trench -- the stretch is level at the
            # floor up to the stop, no top pin, and the stop is a rim (A2, ``deck_cut``)
            ss = [q for q in ss if q < dead_end[1] - 1e-9] + [dead_end[1]]
            geom = _ring(ss)
            if geom is None:
                stats.refused.append(f"{tid}: the approach bends tighter than the corridor "
                                     f"(ramp or wall ring self-intersects)")
                continue
            s_top = climb_from = dead_end[1]
            top_pinned, clipped_by = False, ""     # a rim, never a clipped top
            dead_cut = airside_stop(osm_stops, dead_end[0], deck_bridges)
            stop_kind = "building pad" if dead_end[0] in pad_refs else "airside pavement"
            steepen_note = (f"#2072 A: {stop_kind} {dead_end[0]} stops the run-out and no "
                            f"ramp up to the cap tops out before it -- level at the floor to "
                            f"{s_top:.1f} m, a wall on its edge")
        crossed = clipped_by in {ref for _p, ref in crossing}
        if clipped_by and c is None and g.climbs and k_sk is None and not walled \
                and deck is None and level_to is None and on_road \
                and (crossed or clipped_by in air_refs) \
                and (road_end is None or road_end > s_top + gap):
            # l588 (LEMD tunnel -4927, #1028 Q32's other half): a ramp
            # nothing frames that a ROAD CROSSING its approach or AIRSIDE
            # PAVEMENT (#971: never cut) clips short of its top -- no grade
            # up to the cap tops out before it (the fit above) -- while its
            # mapped road runs on past the clip at grade would end free under
            # that road: a wall across it.  The mouth is not opened.
            # MEASURED: road -1510 clipped -4927 at 72 m, top 595.6 under the
            # roads' 601-602, the drawn service road stepped 5.30 m; apron
            # pav92 clipped -1501@0 at 72 m, top 596.4 under its own road
            # -1503 at 602.0 running on 372 m, the drawn tertiary stepped
            # 4.34 m (llemd2).  A groundside lot or a building pad beside the
            # ramp keeps stopping it (RULINGS 2026-10-19o, ltrenchpad).
            stats.refused.append(
                f"{tid}: the ramp cannot top out before the "
                f"{'crossing road' if crossed else 'airside pavement'} {clipped_by} stops it "
                f"{s_top:.0f} m out, and its mapped road runs on past it -- no grade up to the "
                f"cap {100.0 * cap_g:.0f} % reaches the ground short of the stop (#1028: a "
                f"ramp never crosses a pavement edge or another road)")
            stop_ends.update({bore_end(m): ("crossing road" if crossed else "airside pavement",
                                            str(clipped_by)) for m in members})
            continue
        if c is None and g.climbs and road_end is not None and level_to is None \
                and dead_cut is None \
                and s_top - spacing_g > road_end + gap:   # ramp_top's one station of slack
            # #1028 Q32: a ramp NEVER leaves its mapped road — no straight
            # extension across whatever lies past the road's end
            stats.refused.append(
                f"{tid}: the ramp cannot top out on its mapped road — the road leaves the "
                f"corridor {road_end:.0f} m out and no grade up to the cap "
                f"{100.0 * tn.ramp_max_grade:.0f} % reaches the ground before it (#1028: a "
                f"ramp never crosses a pavement edge or another road)")
            continue
        # §34 (7) THE STATIONS ARE THE SAMPLING, NOT THE EMITTED SHAPE
        # (owner RULINGS 2026-09-14n item 2 / 2026-09-14p): a straight
        # constant-grade run collapses to its two end chords.  The knees —
        # the mouth, the climb's start, the wall end and the pinned top —
        # are never collapsed through.
        collapse_note = ""
        if len(ss) > 2:
            # §34 (7): a straight constant-grade run emits its end chords
            ss_c = collapse_for_ramp(
                axis_fn, ss, half, rim_off, half_fn, g, climb_from=climb_from, s_top=s_top,
                mouth_z=mouth_z, design_grade=design_grade, top_pinned=top_pinned,
                wall_kind=g.kind == WALL_KIND, dem_z=airport.dem.z, grid=grid,
                z_tol=law.tables.emit.materiality.elevation_m)
            geom_c = _ring(ss_c) if len(ss_c) < len(ss) else None
            if geom_c is not None:
                collapse_note = (f"stations collapsed {len(ss)} -> {len(ss_c)} (§34 (7): a "
                                 f"cross-chord only where the route bends or the profile breaks)")
                ss, geom = ss_c, geom_c
        axis, left, right = geom.axis, geom.left, geom.right
        knee_chords.extend(LineString([l, r]) for l, r in zip(left, right))
        ramp, outer, cap_out = geom.ramp, geom.outer, geom.cap_out
        if edge is not None:
            # THE CUT FOLLOWS THE BACK AND TAKES IN THE OBJECT (``bridge_span``)
            ramp, outer = edge_cut(edge, ramp, outer, rim_off, axis_ln.length + reach,
                                   edge_far[1] if edge_far is not None else ())
        banks = None
        road_own = ramp
        # #2238: the faces the pack draws along a mapped bore (``bore_walls``)
        faces = None
        if c is None and edge is None and cache is not None and \
                (deck is None or not (is_generated(deck) or is_walled(deck, w_inset))):
            faces = bore_faces(airport, near_objects, cache, law, axis_ln, inward, s_top, half,
                               mouth_z, climb_from, design_grade, deck, w_inset,
                               id(deck) in lone)
            out_f = None if faces is None else faces.rim if deck is None else \
                faces.rim.difference(deck_polygon(deck))
            hit_f = None if out_f is None or out_f.is_empty else max(
                (_pad_hit(q, osm_stops, osm_tree, gap, carried) or "" for q in _parts(out_f)),
                default="")
            if hit_f:
                stats.portal_mouths.append(f"{tid}: pack faces along {faces.length_m:.0f} m of "
                                           f"the bore stand against {hit_f}: not cut to them")
                faces = None
        if faces is not None:
            stats.portal_mouths.append(f"{tid}: cut to the pack's faces along "
                                       f"{faces.length_m:.0f} m (#2238)")
            if deck is None:
                ramp = largest_polygon(unary_union([ramp, faces.floor])) or ramp
                outer = largest_polygon(unary_union([outer, faces.rim])) or outer
        if deck is not None:
            # Q-A AS RULED: the road width, banked up to just short of the deck
            d_band = lane_band(deck, lane_cs.get((id(deck), deck_side(deck, members[0].inward)),
                                                 ()), lane_of.get(id(members[0]), 0))
            # the FLOOR FACE stops at the toe of a generated deck's 1:1.5
            # bank (``model/deck_bank``); a pack deck's floor face keeps
            # the 1:3 run -- its 1:1.5 bank (RULINGS 2026-11-17p) is the
            # span rows' (``constraints/edge_deck``), at the floor's level
            # beyond its toe.  MEASURED KIAH (lkiah capture): the pack
            # floor face widened to the 1:1.5 toe solved obj24614's deck
            # 1.86 m and its taxiway 1.95 m lower than the control; at the
            # 1:3 run they stand within 0.03 m of it
            d_run = deck.depth_m / (deck_bank_slope(law) if is_generated(deck)
                                    else float(law.tables.emit.design.bank_slope))
            # the airside the cut does not take: the runway no deck carries,
            # the pavement a dead end stops at (#2072 A2), the deck's own
            # airside edge band (#2072: the trench never touches airside) and
            # every building pad in the cut's reach (A2 for a pad: a rim)
            d_edge = deck_edge_pavement(deck, gap, deck_paved, outer)
            d_pads = pad_rims(pads, pad_tree, deck, outer, rim_off)
            parts_u = [q for q in (deck_uncut, dead_cut, d_edge, d_pads) if q is not None]
            d_uncut = unary_union(parts_u) if parts_u else None
            ramp, outer = deck_cut(deck, axis_ln, ramp, outer, gap, deck_next, d_band, d_run,
                                   deck_roads, d_uncut, rim_off, rim_inset=w_inset,
                                   lone=id(deck) in lone)
            if id(deck) in lone:
                ramp, outer = lone_floor(deck, axis_ln, inward, half, ramp, outer)
            # #2072 C: the banks are cleared (the knife) and left to the deck's ground
            banks = deck_banks(deck, axis_ln, gap, deck_next, d_band, d_run, d_uncut,
                               deck_roads, unary_union([ramp, road_own]), rim_inset=w_inset,
                               lone=id(deck) in lone)
            if faces is not None:
                # #2238: beyond the deck the cut runs face to face; under it the
                # emitted rings go on to the faces (``emit/wall_weld``)
                ramp, outer, beyond = widened(
                    faces, deck, deck_paved, [
                        LineString(q.points) for q in classification.cut_lines
                        if q.kind == "taxi_centerline" and len(q.points) >= 2],
                    w_inset, ramp, outer, id(deck) in lone)
                if beyond[1] is not None:
                    far_faced.append(beyond)
        if rt is not None and c is None and level_to is not None and \
                (deck is None or deck_next is None):
            # the half ends at its own side of the run line, open to its partner
            side = run_side(rt, 0.5 * gap, 10.0 * (axis_ln.length + 1000.0))
            ramp = largest_polygon(ramp.intersection(side)) or ramp
            outer = largest_polygon(outer.intersection(side)) or outer
        joined = None if c is None or g.capped else to_deck(
            ramp, outer, (left[0], right[0]), inward, far_faced, w_inset)
        if joined is not None:
            ramp, outer = joined[:2]
        elif c is not None and not g.capped and g.mouth_strip:
            # an OPEN mouth: a one-spacing strip beyond the mouth line
            # cuts the covering ground back (09-01c/e; 09-08a)
            a, b = left[0], right[0]
            strip_m = LineString([a, b]).buffer(grid, cap_style="flat", **_MITRE)
            outer = unary_union([outer, strip_m])
            if outer.geom_type != "Polygon":
                outer = outer.convex_hull
        # THE VOID between ramp and rim (2026-09-06b): one face whose
        # exterior is the rim and whose hole is the ramp
        wall = outer.difference(ramp)
        # refusals: an AIRSIDE crossing, the runway strip keep-out.
        # §34 (12) (3) (owner RULINGS 2026-09-15f item 1): the exemption is
        # the whole airside role set (``airside_cut_roles``), NOT the
        # runway family alone — VMMC's seafront bore knifed code-E
        # junction ``pav5`` into six faces because a junction was not on
        # the list.  WHERE THE PAVEMENT IS THE CORRIDOR'S OWN DECK it is
        # not a cut but the ruling's first limb ("the pavement is the DECK
        # of an underpass, §34 (5)"): the decks read above are subtracted
        # before the test, so every §34 (5) underpass — LEMD F-6, KCLT
        # taxiway U — passes exactly as it did.
        verdict = strip_keepout(wall, strip_u, pin)
        if verdict == STRIP_REFUSED and decked_by:
            verdict = ""
            stats.portals_in_strip.append(f"{tid}: road {decked_by} decks the mouth inside the "
                                          f"runway strip keep-out (owner Q286, #1629)")
        if verdict == STRIP_REFUSED:
            stats.refused.append(f"{tid}: the wall would stand inside the runway strip "
                                 f"keep-out (retaining_wall.in_runway_strip = false)")
            continue
        if verdict == STRIP_PORTAL:
            stats.portals_in_strip.append(f"{tid}: {pin.object_id} cuts inside the runway "
                                          f"strip keep-out (RULINGS 2026-10-26k)")
        # decks sever the ramp (by the gap) and the walls (exactly)
        # §33 (4) / §34.5 (6) AMENDED (RULINGS 2026-09-14bp item 10): one
        # entry per deck FACE — parallel bridge ways sharing this crossing
        # are ONE deck (``structure_deck.deck_items`` carries the law).
        items = deck_items(deck_ivals, pav_ivals, grid, law)
        deck_notes: list[str] = list(below_grade_note)
        if carried_by:
            # #2062 R5 E′1: a carrying deck stands at its stack's top
            by_ids = {oid for _r, oid in carried_by}
            obj_ivals = [(o, s0, s1, dp, deck_reads.top(o) if o in by_ids else z)
                         for o, s0, s1, dp, z in obj_ivals]
        decks, deck_polys, deck_roles, bridge_faces, dn, npav, nbr, nobj = emit_decks(
            airport, law, items, obj_ivals, outer, s_top, cells, polys, cell_tree)
        deck_notes.extend(dn)
        stats.pavement_decks += npav
        stats.decks += nbr
        stats.object_decks += nobj
        # the ramp's ref is EXACTLY the oracle's population key too
        # §33 (4): a deck face spanning THE WAY reaches past the corridor,
        # so the structure's FOOTPRINT reaches with it — the knife must cut
        # the pavement under the deck too, or the deck cell would stand on
        # top of an uncut cell (two faces, one ground).  The void and the
        # wall are unchanged: the decks are subtracted from both.
        if bridge_faces:
            ext = unary_union([outer, *bridge_faces])
            outer = ext if ext.geom_type == "Polygon" else \
                max(_parts(ext), key=lambda g: g.area, default=outer)
        ramp_refs: list[str] = []
        ramp_geom = ramp
        wall_geom = wall
        if deck_polys:
            du = unary_union(deck_polys)
            ramp_geom = ramp.difference(du.buffer(gap + grid, **_MITRE))
            # the void is severed at the deck like the ramp; the gap strip
            # between a ramp piece and the deck stays unowned (the portal
            # under the bridge the mesh triangulates), never void
            wall_geom = outer.difference(unary_union([ramp, du]))
        if shell_wall is not None:
            # R3b B: the cut stands off a storey shell on the floor (its plan
            # is the trench's wall), the floor a rim's width off it -- the
            # void strip between is the pad's at pad level (09-10an)
            d_ = outer.difference(shell_wall)
            # #1689 R5b B1: one keepout per tunnel (a zero-area second part
            # crashed the keepout list on ``.exterior``)
            outer = d_ if d_.geom_type == "Polygon" else (largest_polygon(d_) or outer)
            ramp_geom = ramp_geom.difference(shell_wall.buffer(rim_off, **_MITRE))
            wall_geom = wall_geom.difference(shell_wall)
        # §34 (12) (2): a corridor reaching the water ENDS AT THE SHORE
        # (``zones.shore_region``, the zone trim's own witness)
        dry_ramp = ramp_geom
        if sea_cut is not None:
            ramp_geom = ramp_geom.difference(sea_cut)
            wall_geom = wall_geom.difference(sea_cut)
            deck_polys = [dp.difference(sea_cut) for dp in deck_polys]
        if behind is not None:
            # #2099 F2 P1c: the void and the knife never take the taxiway
            wall_geom = clear_of(wall_geom, behind[1])
            o_ = clear_of(outer, behind[1])
            outer = o_ if o_.geom_type == "Polygon" else (largest_polygon(o_) or outer)
        ramp_parts = _parts(ramp_geom)
        if sea_cut is not None and not ramp_parts:
            stats.refused.append(f"{tid}: " + _emptied(ramp, dry_ramp, decks, obj_ivals))
            continue
        # a door ramp is its own role (09-08b/c; since 09-12m both face caps
        # are the road 8 %, but the generation and oracle law differ); a
        # wall corridor names its own (Law C: wall_corridor_ramp / garage_ramp)
        ramp_role = g.ramp_role or ("door_ramp" if g.kind == "door" else "tunnel_ramp")
        for part in ramp_parts:
            ramp_refs.append(ramp_role)
            new_cells.append((ramp_role, ramp_role, part, tid))
        wall_ref = "tunnel_wall"
        # RULINGS 2026-11-06c (3): the ground round an ENTRANCE face's top
        # and its bank are faces of their own, cut out of the void
        # (``entrance_skirt``; merged into the void the mesh ran one slope
        # from the ramp's edge to the bank, and its ring read as a rim)
        skirt = None if edge is not None or deck is not None else entrance_skirt(
            pin, ramp_geom, cells, polys, law, airport.dem.z, rim_off, pin_hosts,
            outward=(-inward[0], -inward[1]))
        if skirt is not None:
            # (#1689 R5 S2: and the wings' piece, at their own level)
            hung = bool(getattr(pin, "back", ()))
            s_parts = list(zip(skirt_refs(tid, hung), (skirt[0], skirt[1], *skirt[3:4]),
                               strict=False))
            s_all = unary_union([geom_s for _r, geom_s in s_parts])
            wall_geom = wall_geom.difference(s_all)
            skirt_of[tid] = [q for q in _parts(s_all)]
            for ref, geom_s in s_parts:
                for part in _parts(geom_s):
                    new_cells.append((SKIRT_ROLE, ref, part, tid))
        for part in _parts(wall_geom):
            new_cells.append(("retaining_wall", wall_ref, part, tid))
        for d, dp, drole in zip(decks, deck_polys, deck_roles):
            for k, part in enumerate(_parts(dp)):
                new_cells.append((drole, d.ref + (f"#{k}" if k else ""), part, tid))
        # THE RIM PATH: the rim ring itself (left rim top→mouth, the cap,
        # right rim mouth→top, the far cap) — the generator groups the
        # rim's vertices by projection onto it and pins the bare ones at
        # the DEM there (2026-09-06b: no band, no analytic centreline)
        cap_mid = list(cap_out)
        far_mid = list(geom.far_out)
        wall_path = list(reversed(geom.left_rim)) + cap_mid + list(geom.right_rim) + far_mid
        if far_mid and cap_mid:
            wall_path.append(wall_path[0])          # the O: a closed rim
        if rt is not None:
            deck_notes.append(f"run-through with {rt.partner}: the road stays at the lower "
                              f"level between the two cuts (RULINGS 2026-11-03b Q340 a, #1717)")
        notes = list(k_notes) + list(deck_notes) + (
            [clear[4]] if clear is not None and clear[4] else []) + (
            [] if pin is None else [portal_note(pin, mouth_dem, mouth_z)]) + (
            [] if road_rd is None else [survey_mouth_note(road_rd, design_grade)]) + (
            [f"#1938 round 3: mouth {face_in:.1f} m into the bore, its cap at the top of the "
             f"face ({mouth_dem:.2f} against the cover {road_rd.cover:.2f})"] if face_in else [])
        if pin is not None and c is None:
            notes.extend(pinned_trench_notes(pin, pin_hosts, walls_s, design_grade, mouth_z))
        if collapse_note:
            notes.append(collapse_note)
        if steepen_note:
            notes.append(steepen_note)
        if len(members) > 1:
            notes.append(f"dual carriageway of {len(members)} bores (2026-08-31h)")
        # spec §34 (5): a bore the aeroway bridge STATED — the rim under its
        # deck takes the taxi cell's solved surface, never DEM(mouth)
        up_deck = next((w.tags[UNDERPASS_TAG] for m in (g.members or ())
                        for w in getattr(getattr(m, "bore", None), "ways", ())
                        if UNDERPASS_TAG in (w.tags or {})), None)
        if up_deck:
            notes.append(f"{UNDERPASS_NOTE}{up_deck}")
        for d, drole in zip(decks, deck_roles):
            if d.datum == "deck_top":
                notes.append(f"object bridge {d.ref} deck top {d.z:.2f} over s {d.s0:.0f}-{d.s1:.0f}")
            elif drole != "service_road":
                notes.append(f"pavement deck {d.ref} ({drole}) over s {d.s0:.0f}-{d.s1:.0f} "
                             f"(2026-09-06f: a deck over the ramp, never a cut; the climb "
                             f"resumes at {climb_from:.0f} m)")
        if clipped_by:
            notes.append(f"clipped at building pad {clipped_by} at {s_top:.1f} m "
                         f"(08-07 ruling 3)")
        if traced:
            hws = [half_fn(s) for s in ss if half_fn is not None]
            notes.append(f"ramp width from the pavement tracing the road (2026-09-06b (2)): "
                         f"{', '.join(traced)} — {min(a + b for a, b in hws):.1f}-"
                         f"{max(a + b for a, b in hws):.1f} m over {len(hws)} stations "
                         f"(lanes default {width:.1f} m)")
        extra: dict = {} if slid_depth is None else dict(depth_m=slid_depth)
        if carried_by:
            extra["carried"] = tuple(dict.fromkeys(carried_by))
        if k_floor is not None:
            # #1939 R2: the floor along the sheared mouth edge, right corner to left
            extra["survey_floor"] = (float(k_floor[0]), float(k_floor[1]),
                                     tuple(right[0]), tuple(left[0]))
            band = under_deck_band(cap_out, inward, members)
            if band is not None:
                under_decks[tid] = (band, ramp_geom)
        if pin is not None:
            extra["portal"] = pin.object_id
            if pin.floor_z is not None:
                extra["portal_floor"] = True
                if getattr(pin, "bottom_y", None) is not None:
                    # #1747 (Q-A): an ENTRANCE face stands with its bottom on
                    # the floor at its portal — its zero, and the end that
                    # names which of its faces (``airport/entrance_seat``).
                    # Read BEFORE the opening: an entrance states one too
                    # (its wall gap, the ramp's width), and taken for a
                    # roofed portal its whole row was seated with its ZERO
                    # on the floor (LOWS 1.0.472: both faces 4-6 m buried)
                    # (#2069: a footed portal's body stands at its roof, up
                    # the road from the end -- an entrance's anchor IS its end)
                    extra["portal_seat"] = (pin.resource, float(mouth_z) - float(pin.bottom_y),
                                            tuple(pin.anchor_xy),
                                            2.0 * float(tn.object.bore_end_tolerance_m))
                    if skirt is not None:
                        extra["entrance_skirt"] = (skirt[2], *skirt_refs(tid, hung)[:2])
                        extra["mouth_back"] = pin.back
                    top = entrance_top(pin)
                    if top:
                        extra["entrance_top"] = top
                elif opening > 0.0:
                    # a roofed portal's zero is the road at its mouth: the
                    # object stage seats it at the pinned floor (ENTC)
                    extra["portal_seat"] = (pin.resource, float(mouth_z))
                    foot = getattr(pin, "footprint", None)
                    foot = getattr(pin, "top_plan", None) if foot is None else foot
                    if foot is not None and not foot.is_empty:
                        # #1689 R2 A2 / R3: the reach its seat leads its frame
                        # within -- the portal object's own footprint
                        extra["portal_footprint"] = tuple(
                            tuple((float(x), float(y)) for x, y in g.exterior.coords)
                            for g in getattr(foot, "geoms", [foot]))
                    if skirt is not None:
                        # #1689 R2 A4: a TALL portal's top is graded round
                        extra["entrance_skirt"] = (skirt[2], *skirt_refs(tid)[:2])
                        if len(skirt) > 3:
                            # #1689 R5 S2: its wings' piece at the portal's top
                            extra["entrance_wing"] = (skirt[4], skirt_refs(tid)[2])
            elif off_road(pin, mouth_z, law):
                # #2221: a floorless roofed portal off its road stands on its
                # mouth's floor (``planar/portal_level``)
                extra["portal_seat"] = (pin.resource, float(mouth_z))
            if edge is not None:
                extra["edge_back"] = tuple(edge.back)
                extra["edge_seats"] = edge_seats
                extra["edge_covers"] = edge_covers
                if edge_floor:
                    extra["edge_floor_s"] = edge_floor
            if deck is not None:
                extra.update(edge_seats=edge_seats, deck_bridge=deck.object_id,
                             deck_ring=tuple(deck.ring), depth_m=deck.depth_m,
                             deck_top_y=0.5 * (deck.top_a + deck.top_b),
                             deck_walled=bool(getattr(deck, "walls", ())),
                             deck_floor_min_m=float(getattr(deck, "floor_min_m", 0.0)))
                if edge_floor:
                    extra["edge_floor_s"] = edge_floor
        profile_out: tuple = ()
        if c is not None:
            outside = trench_outside_m(ramp_parts, c, grid)
            expect = _reseat_expect(c, mouth_z, design_grade, s_top, airport) \
                if g.kind == "object" else ()
            top_ground = None
            if g.kind == "object":
                notes.append(f"tunnel wall object {c.resource} (2026-09-05n; depth 2026-09-08l): "
                             f"floor at the mouth {mouth_z:.2f} = ground {mouth_dem:.2f} − depth "
                             f"{c.depth_m:.2f} ({'floor slab' if c.floor_y is not None else 'mouth_depth_m'}; "
                             f"crest {c.plate_y:.2f}), ends {c.ends}, mouth by {c.mouth_kind}")
            elif g.kind == "door":
                top_ground = dem_z_at(airport, axis_fn(s_top))
                notes.append(_door_note(c.resource, mouth_z, top_ground, design_grade, g.hull_s)
                             + (f" — STOPS at {clipped_by}" if clipped_by else ""))
            elif g.kind == WALL_KIND:
                # LAW C (2026-09-08m/08n): the published profile includes the
                # climb (spec §6a row 19); the site line the report quotes
                profile_out, top_ground = wall_corridor_profile(
                    airport, g, ss, s_top, mouth_z, design_grade, axis_fn)
                notes.append(wall_corridor_note(c, g, mouth_dem, s_top, design_grade, top_ground))
            else:
                notes.append(f"sunken road (2026-09-08b/c Law B) of {c.resource}: cut {mouth_z:.2f} "
                             f"= ground {mouth_dem:.2f} − {c.depth_m:.2f}, {g.hull_s:.1f} m along "
                             f"the plate to its top, floor = the plate per station "
                             f"({len(g.profile)} stations)")
            notes.extend(c.notes)
            extra = dict(source=g.kind, crest=tn.crest, crest_z=mouth_dem,
                         profile=profile_out if g.kind == WALL_KIND else tuple(g.profile),
                         top_ground_z=top_ground,
                         resource=c.resource, objects=tuple(c.objects), depth_m=c.depth_m,
                         plate_y_m=c.plate_y, edge_wall=c.edge_wall,
                         hull_length_m=c.length_m, hull_width_m=c.width_m, ends=c.ends,
                         replaced_ways=tuple(replaced_ways.get(c.id, ())),
                         capped=g.capped, far_capped=g.far_capped,
                         wall_length_m=c.length_m, mouth_kind=c.mouth_kind,
                         ground_kind=c.ground_kind, reseat_expect_m=expect,
                         authored_crest_m=_authored_crest(c, mouth_z, design_grade, s_top)
                         if g.kind == "object" else (),
                         trench_outside_max_m=outside, level_floor=g.level_floor,
                         footprint=tuple((float(x), float(y)) for x, y in
                                         c.footprint.exterior.coords[:-1])
                         if c.footprint.geom_type == "Polygon" else (),
                         mouth_zone=mouth_zone_of(c))
        # #2356: the outline the pack's faces are read along (``walled_cuts``)
        if faces is not None or (c is not None and c.objects):
            # (under a deck the airside's edge keeps the map's rim off them)
            read_on = outer if joined is None else joined[2]
            if faces is not None and deck is not None:
                read_on = largest_polygon(unary_union([outer, faces.rim])) or outer
            extra.update(outline=tuple((float(x), float(y))
                                       for x, y in read_on.exterior.coords[:-1]),
                         faced=faces is not None)
        tunnels.append(Tunnel(tid, tuple(i for m in members for i in m.ways),
                              tuple(axis), half, mouth_dem, mouth_z, s_top, climb_from,
                              tuple(ramp_refs), wall_ref, tuple(wall_path), tuple(decks),
                              tuple(notes), top_pinned, clipped_by,
                              (cap_mid[0], cap_mid[2]) if cap_mid else None,
                              cap_mid[1] if cap_mid else None, design_grade=design_grade,
                              pinched=pinched, **extra))
        group_of[tid] = g
        if clipped_by:
            # THE PORTAL FACE AT THE PAD EDGE (08-07 ruling 3): the clipped
            # ramp's top edge stands off the ground beyond it by the gap
            # too — an unowned strip the mesh triangulates as the face
            dx, dy = right[-1][0] - left[-1][0], right[-1][1] - left[-1][1]
            L = math.hypot(dx, dy) or 1.0
            ext = rim_off + 4 * grid
            a = (left[-1][0] - dx / L * ext, left[-1][1] - dy / L * ext)
            b = (right[-1][0] + dx / L * ext, right[-1][1] + dy / L * ext)
            top = LineString([a, b]).buffer(gap + grid, cap_style="flat", **_MITRE)
            outer = unary_union([outer, top])
            if outer.geom_type != "Polygon":
                outer = outer.convex_hull
        footprints.append(outer)
        keepouts.append(outer)
        if banks is not None:
            # #2072 C: the knife clears the banks, no cell is minted there
            bank_of[tid] = _parts(banks.difference(outer))
        if c is not None:
            # the walls cut EVERYTHING but the runway family — the pad too
            # (08-26: the trench is senior to the pad authority).  Beyond the
            # walls the ramp cuts the pads it HOSTS and only those (spec §6a
            # row 16; the flat-pad host rule 2026-09-08n): a pad the ramp
            # merely reaches is guarded (tunnel.ramp_crosses_pad — it stopped
            # the ramp, LEMD Cargo-NEWCO@5/a), but a HOST pad that keeps its
            # Flat over the ramp's own vertices is a contradiction the ladder
            # demotes — measured at OTHH Terminal_Base_2_1: 5 `building5` pad
            # flats gripped 7 wall-corridor FLOOR vertices, 10 rows demoted at
            # 1.392 m (the bays' full depth).
            hull_knives.append(outer if beyond is None
                               else pad_knife(outer, beyond, host, pads, pad_tree))
        elif pin is not None and (pin_hosts or walls_s > 0.0):
            # #1938 S1 / S2 (RULINGS 2026-11-13h round 2): a PINNED ramp cuts
            # the pads its opening stands in (its HOSTS, dropped as stops by
            # ``structure_mouth._pinned``) and, inside an entrance object's
            # wall reach, every pad it crosses; a pad beyond still stopped it.
            # #1689 R2 A5: a TALL portal's HOST pads (its own frame's
            # footprint read as a building) are cut by its top too -- the
            # roof grown by ``entrance_skirt_m``, its skirt and bank -- a pad
            # wholly inside to nothing; held, its remnants stood 1.9-2.6 m
            # over the roof (KBNA P1 ``building5``)
            pin_knives[tid] = pad_knife(host_blade(pin, outer, skirt_of.get(tid, ()), law),
                                        beyond, pin_hosts, pads, pad_tree)
    # TWO STRUCTURES MAY NOT OVERLAP: parallel mouths beyond 31h's test
    # (a diverging separation profile, a crossing approach) would be
    # polygonised into crumbs; the narrower one is refused loudly
    keep = [True] * len(tunnels)
    siblings = {g.tid: g.sibling for g in groups if g.sibling}
    # A LEVEL CORRIDOR IS BUILT WHOLE OR NOT AT ALL (Law C, spec §6a row
    # 15): its two capless halves share their mouth line; a half whose
    # sibling was refused would stand open against the ground there (the
    # measured OTHH tile: a 12.2 m demotion at Qatar_DutyFree_003@1/b)
    built_ids = {t.id for t in tunnels}
    opened_ends = taken_ends | {bore_end(m) for tid in built_ids
                                if tid not in overlap_refused
                                for m in getattr(group_of.get(tid), "members", ())}
    for i, t in enumerate(tunnels):
        if t.id in overlap_refused:
            keep[i] = False
            stats.refused.append(overlap_refused[t.id])
            continue
        sib = siblings.get(t.id)
        if sib and sib not in built_ids:
            keep[i] = False
            stats.refused.append(f"{t.id}: its sibling half {sib} was refused — a level corridor "
                                 f"is built whole or not at all (Law C)")
            continue
        # A ONE-MOUTHED SHORT BORE IS NOT BUILT (owner RULINGS 2026-11-16h,
        # #2079): it cannot climb from its mouth floor to its unopened end
        # at the cap, and the road leaves that end at grade
        short = short_bore_refusal(t, group_of.get(t.id), law, airport.osm_ways, opened_ends,
                                   dropped, getattr(on_field, "no_portal", ()), stats.refused,
                                   getattr(on_field, "under_ends", ()), pad_ends,
                                   stop_ends=stop_ends)
        if short:
            keep[i] = False
            stats.refused.append(short)
    runs_before = dict(runs)
    new_limits, new_cap, released = resolve_overlaps(
        tunnels, footprints, keep, siblings, run_limits, at_cap, overlap_refused, law, gap,
        grid, _pass < MAX_OVERLAP_PASSES, stats.refused, runs,
        lambda: unary_union([p for p, c in zip(polys, cells, strict=False)
                             if c.role in rolled_on_roles(law)]))
    runs = {k: _dc.replace(r, partner_deck=tid_deck.get(r.partner)) for k, r in runs.items()}
    new_runs = runs.keys() != runs_before.keys() or any(
        runs[k].partner != runs_before[k].partner for k in runs)
    if _pass < MAX_OVERLAP_PASSES:
        new_cap.update(bend_cap)
    if new_limits or new_cap or new_runs or (released and _pass < MAX_OVERLAP_PASSES):
        # an unframed ramp yields its design-grade length, then steepens to
        # the cap (2026-10-14j), before a structure is refused for it
        caps = {k: v for k, v in {**at_cap, **new_cap}.items() if k not in released}
        return build_structures(*args, run_limits={**run_limits, **new_limits},
                                _pass=_pass + 1, at_cap=caps,
                                overlap_refused=overlap_refused, portals=portals,
                                edge_bridges=edge_bridges, trenches=trenches,
                                deck_bridges=deck_bridges, runs=runs, level_b=level_b,
                                object_floors=object_floors, grade_ends=grade_ends,
                                level_seeds=level_seeds, shells=shells,
                                survey_deck=survey_deck, cache=cache)
    if not all(keep):
        new_cells = [c for c in new_cells if _owner_kept(c, tunnels, keep)]
        tunnels = [t for t, k in zip(tunnels, keep) if k]
        footprints = [f for f, k in zip(footprints, keep) if k]
        keepouts = [f for f, k in zip(keepouts, keep) if k]
    stats.tunnels = len(tunnels)
    # #2128 R1: the survey's cut beside a kept hard deck (C) keeps out too
    survey_cuts.extend(q for r in survey_deck or () if r.region is not None
                       for q in _parts(r.region) if q.area > 0.25)
    stats.survey_cuts = len(survey_cuts)
    keepouts.extend(survey_cuts)
    # 2026-11-06c (3): a kept entrance's skirt cuts what it covers and keeps the zones off
    skirts = [q for t in tunnels for q in skirt_of.get(t.id, ()) if q.geom_type == "Polygon"]
    keepouts.extend(skirts)
    bank_cuts = [q for t in tunnels for q in bank_of.get(t.id, ())]
    # #2062 R5 E′1: the knife takes a carried stop's cells inside the whole
    # plate of the deck carrying it (no cell is minted there): the route's
    # ribbon ends on the plate's ring
    for t in tunnels:
        for ref, oid in getattr(t, "carried", ()) or ():
            plate = unary_union([dp for o_, dp, _z in odecks if str(o_) == str(oid)])
            bank_cuts += [q for p_, c_ in zip(polys, cells, strict=False) if c_.ref == ref
                          for q in _parts(p_.intersection(plate)) if q.area > 0.25]
    keepouts.extend(bank_cuts)
    # the channel's cells first: an object floor over a channel owns its
    # footprint and trims the channel back to its rim (#1903, LGAV)
    channels_in = add_channel_cells(channels, law, new_cells, footprints, keepouts, stats,
                                    [p for c, p in zip(cells, polys, strict=False)
                                     if c.role == "building"])
    floors_in = add_object_floor_cells(object_floors, law, new_cells, footprints, hull_knives,
                                       keepouts, cells, polys, stats.object_floors)
    if not channels_in and not tunnels and not floors_in:
        if survey_cuts:          # R2: nothing built, the survey's trenches still keep out
            return _dc.replace(classification, keepouts=tuple(classification.keepouts) + tuple(
                tuple(k.exterior.coords)[:-1] for k in survey_cuts)), (), stats
        return classification, (), stats

    # cut the pavement the structures run through (never the runway
    # family, never a pad — those refused above; an object's walls cut pads)
    knife = unary_union([*footprints, *skirts, *bank_cuts])
    hull_knives += [pin_knives[t.id] for t in tunnels if t.id in pin_knives]
    hull_knife = unary_union(hull_knives) if hull_knives else None
    out_cells: list[Cell] = []
    # THE RUNWAY FAMILY IS CUT ONLY UNDER A PACK DECK (owner RULINGS
    # 2026-11-03b Q340 a / Q343 a, recommendation accepted 2026-11-03T13:58Z;
    # narrows 08-07 ruling 4 / 15f): where the pack's bridge object carries
    # the runway over the trench, the object shows the runway surface and the
    # ground under it is the cut; everywhere else the runway is never cut —
    # inside the deck's RING only (deck redesign §3 (b), owner Q1 21:16Z)
    deck_cover = deck_cover_of(tunnels, tid_deck)
    vanished: set[str] = set()

    def _cut(c: Cell, p, blade) -> None:
        if c.role in RUNWAY_FAMILY and blade is not None:
            blade = blade.intersection(deck_cover) if not deck_cover.is_empty else None
            if blade is not None and blade.area <= 0.25:
                blade = None
        if blade is None or not p.intersects(blade):
            out_cells.append(c)
            return
        rest = p.difference(blade)
        stats.cells_cut += 1
        if c.role in RUNWAY_FAMILY:
            stats.runway_cut_under_deck += 1
        kept = _cut_part_refs(c.ref, c.role in RUNWAY_FAMILY, list(_parts(rest)))
        if not kept:
            vanished.add(c.ref)
        for ref, part in kept:
            out_cells.append(Cell(len(out_cells), c.role, ref,
                                  tuple(part.exterior.coords)[:-1],
                                  tuple(tuple(h.coords)[:-1] for h in part.interiors),
                                  c.code_number, c.code_letter, c.side, c.kind,
                                  dict(c.evidence, structure_cut=1.0)))

    stretches = [covered[t.id] for t in tunnels if t.id in covered]
    bands = [under_decks[t.id] for t in tunnels if t.id in under_decks]
    for c, p in zip(cells, polys):
        own = own_road_blade(c, p, law, stretches, grid) if stretches else None
        # #1939 R4: nothing groundside at grade under a K mouth's deck
        under = under_deck_blade(c, p, law, bands) if bands else None
        if under is not None:
            own = under if own is None else own.union(under)
        blade = hull_knife if c.role == "building" else knife
        _cut(c, p, blade if own is None else (own if blade is None else blade.union(own)))
    # §33 (6) B AMENDED (3) (c) (owner RULINGS 2026-09-15br): the surface
    # elements over an OBJECT-DECKED trench RIDE THE OBJECT — the cut lines
    # are trimmed at each such outline's rim, one derivation site
    # (``structure_service.decked_exclusion``, which holds the reading).
    cut_lines = _decked_exclusion(classification.cut_lines, tunnels, footprints,
                                  cells, polys, _cut_roles, grid, stats,
                                  spans=walled_span_cuts(deck_bridges, wall_inset(law)))
    cut_lines = knee_nodes(cut_lines, knee_chords, grid)   # §34 (7), #449
    by_ref = {c.ref: c for c in cells}
    for role, ref, part, _tid in new_cells:
        src = by_ref.get(ref.split(":", 1)[1].split("#")[0]) if ref.startswith("bridge_deck:") \
            else None
        if src is not None and src.role == role:
            # a PAVEMENT DECK piece (2026-09-06f): the pavement's own
            # class, side and kind — its law is the pavement's
            out_cells.append(Cell(len(out_cells), role, ref, tuple(part.exterior.coords)[:-1],
                                  tuple(tuple(h.coords)[:-1] for h in part.interiors),
                                  src.code_number, src.code_letter, src.side, src.kind,
                                  dict(src.evidence, pavement_deck=1.0)))
            continue
        out_cells.append(Cell(len(out_cells), role, ref, tuple(part.exterior.coords)[:-1],
                              tuple(tuple(h.coords)[:-1] for h in part.interiors),
                              None, None, role_side(law, role), "structure", {}))
    cut_gap_cells(gap_cells, knife, law, _cut)   # §53 (13), LAST: stood off the footprints
    # #1689 R3 (A6): a pad cut to nothing (a tall portal's host) leaves no
    # touch witness behind on its neighbours
    out_cells = without_pads(out_cells, vanished - {c.ref for c in out_cells})
    out_cells = [_dc.replace(c, id=i) for i, c in enumerate(out_cells)]
    cl = _dc.replace(classification, cells=tuple(out_cells),
                     cut_lines=tuple(cut_lines),
                     keepouts=tuple(tuple(k.exterior.coords)[:-1] for k in keepouts),
                     stats={**dict(classification.stats), "tunnels": stats.tunnels,
                            "tunnel_decks": stats.decks, "tunnel_object_decks": stats.object_decks,
                            "tunnel_pavement_decks": stats.pavement_decks,
                            "tunnel_cells_cut": stats.cells_cut,
                            "tunnels_refused": len(stats.refused),
                            "tunnel_object_corridors": stats.object_corridors,
                            "bores_replaced_by_object": stats.bores_replaced_by_object,
                            "mouths_replaced_by_object": stats.mouths_replaced_by_object})
    return cl, tuple(tunnels), stats


def _cut_part_refs(ref: str, keep_all: bool, parts: _t.Sequence) -> list[tuple[str, _t.Any]]:
    """The parts of a cell a structure cut that survive, with their refs:
    a part under 0.25 m2 is dropped; the LARGEST keeps the plain ``ref``
    and every other part is ``ref#k`` (``k`` its index in ``parts``) --
    with ``keep_all`` (the runway family) every part keeps its own ref.
    #1689 R3 (A6): a pad's readers find it by its plain ref; the first
    part was kept, and a sliver of a host pad could carry it."""
    big = max(range(len(parts)), key=lambda i: parts[i].area, default=-1)
    return [(ref if keep_all or k == big else f"{ref}#{k}", part)
            for k, part in enumerate(parts) if part.area >= 0.25]


def _floor_under(mouth_z: float, grade: float, climb_from: float, _s0: float,
                 s1: float) -> float:
    """#2062 R5 E′1: the ramp floor's highest level under a deck's stretch."""
    return mouth_z + grade * max(0.0, s1 - climb_from)


def _emptied(ramp, dry_ramp, decks: _t.Sequence, obj_ivals: _t.Sequence) -> str:
    """What left a corridor no ramp (#2363: each was once named the WATER,
    a kilometre from any)."""
    if not dry_ramp.is_empty:
        return ("the whole ramp stands on the WATER — "
                "the corridor ends at the shore (§34 (12) (2))")
    over = sorted({str(d.ref) for d in decks} | {str(o) for o, *_r in obj_ivals})
    if ramp.is_empty or not over:
        return "no ramp is left of the corridor"
    return f"the whole ramp ({ramp.area:,.0f} m2) lies under the deck(s) {', '.join(over)}"


def _carry_test(ref, probe, stops, *, obj_ivals, gap, floor_at, clearance, reads):
    """#2062 R5 E′1: ``ramp_carry.carry_of`` with this ramp's decks and floor."""
    return carry_of(ref, probe, stops, obj_ivals, gap, floor_at, clearance, reads)


def _probe_ring(k_sk, c, axis_fn, ss, half, rim_off, inward, grid, g, beyond, hfn):
    """The clip loop's probe of the ring built with ``hfn`` (``None``: no
    ring stands) -- the lateral fit's (R4 C′ + F)."""
    g_ = sheared_ring(k_sk, c, axis_fn, ss, half, rim_off, inward, grid, g, hfn)
    if g_ is None:
        return None
    pr = g_.outer if beyond is None else g_.outer.intersection(beyond)
    return None if pr.is_empty else pr


def deck_cover_of(tunnels, tid_deck) -> object:
    """THE RUNWAY FAMILY'S BLADE MASK (owner RULINGS 2026-11-03b Q340 a /
    Q343 a; deck redesign §3 (b)): the rings of the pack decks a corridor
    was cut under and every ``deck_top`` deck ring — never a corridor's
    footprint past the ring (round 2's mask, retracted: the runway LFPG
    left uncut at S4 stood INSIDE H18r's ring, the halves' banks split as
    two lanes, ``deck_bores.deck_lanes``)."""
    return unary_union(
        [deck_polygon(db) for t, db in ((t, tid_deck.get(t.id)) for t in tunnels)
         if db is not None]
        + [Polygon(d.ring) for t in tunnels for d in t.decks
           if d.datum == "deck_top" and len(d.ring) >= 3])
