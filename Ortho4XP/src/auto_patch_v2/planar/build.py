"""``build(airport, classification, law) -> PlanarMap`` — faces, edges
once with both faces, vertices with 11-dp identity and every incident
face, breaklines as edge chains, a DEM sample per vertex, then
``validate()`` (invariants I1-I7, ``model/planar.py``).

The topology is read off the polygonised arrangement: each face ring is
oriented (exterior counter-clockwise, holes clockwise) so the face lies
to the LEFT of every directed ring edge; an undirected edge is created
once and gets ``left_face`` from the face walking it forward and
``right_face`` from the face walking it backward.  A vertex on a face
boundary is an endpoint of that face's ring edges by construction, so a
T-vertex cannot be represented — ``stats.t_vertices`` measures it
anyway (an STRtree query of every vertex against non-incident edges).
"""
from __future__ import annotations

import dataclasses as _dc
import math
import types
import typing as _t

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.strtree import STRtree

from ..classify.open_default import DEFAULT_ROAD_PLATE
from ..classify.pad_sunk import sunk_levels
from ..classify.roles import Classification
from ..law import Law
from ..law.reference_code import status_by_ref
from ..law.tables import snap_margin_m
from ..model.airport import Airport
from ..model.frame import XY, Key
from ..model import clocks as _clocks
from ..model import pulse as _pulse
from ..model.road_yield import is_band_zone_ref
from ..model.platform import stage_air_of
from ..model.planar import (Breakline, Edge, EdgeKind, Face, PlanarMap,
                            Vertex, validate)
from .edges import EdgeTable
from .terrain_edge import EdgeReport
from .overlay import Arrangement, build_arrangement
from .shapes import ShapeStats, build_shapes
from .weld import WeldStats
from .basins import RUNWAY_FAMILY, BasinStats, build_basins, read_objects
from .object_floor_cells import floor_mouths, not_floors, object_floor_stage, pit_group
from .channel import ChannelStats, identify_channels
from .channel_claims import crossing_claims
from .cut_feet import footed
from .water_deck import cut_water_decks, keep_off
from .walled_cuts import walled_cuts
from .structures import StructureStats, build_structures, ramp_targets
from .covered_ground import CoveredGround, covered_cuts, covered_ground
from .bridge_span import edge_bridges
from .cut_frame import frame_cuts
from .deck_bridge import deck_bridges, deck_ground, full_map, with_cuts
from .survey_deck_cut import cut_pavement, region_union, survey_deck_cuts
from .grade_separation import road_crossings
from ..geom.parts import polygon_parts_with_area
from .deck_carve import deck_carve
from .deck_generated import carried_off
from .deck_ring_cut import ring_cut
from .deck_pack_cover import hidden_cells_off
from .deck_takeover import (decide_crossings, full_hidden, roads_under, take_frames,
                             without_hidden)
from .wing_cut import WING_PAD, group_walled, wing_cuts
from .level_depth import airport_level_b
from .level_regions import level_seeds, seeds_key
from .storey_pad import pit_skip, read_storey_shells, shells_key, storey_pads
from .free_bridge import admitted as free_admitted, plated as free_plated
from .free_bridge import planar_stacks as free_planar_stacks
from ..model.deck_stack import live_stacks
from .overpass_deck import road_overpasses
from .road_shadow import road_shadow
from .road_wall_witness import road_witness
from ..airport.bridge_ground import BridgeGround, bridge_ground, bridge_runs
from ..airport.dem import dem_z_at
from ..airport.road_bridge_ground import clearance_ground, clearance_ribbons
from .road_yield import road_cut_ground, road_cut_outlines, road_yield_records
from .structure_approach import wall_field
from .structure_road import mouth_pair_roads
from ..airport.tunnel_objects import TunnelObjectStats
from ..airport.door_wells import DoorStats
from ..airport.sunken_roads import SunkenRoadStats
from .pack_reads import held_read, pack_reads, ring_reads, wall_corridor_reads
from ..airport.below_grade_witness import ground_of
from ..airport.wall_corridors import WallCorridorStats
from .door_ramps import door_groups, sunken_groups
from .wall_corridor_ramps import wall_corridor_groups
from .wall_slope import slope_sides
from .plate_bays import plate_bays

__all__ = ["BuildStats", "build", "level_counts"]

_LINE_KIND = {"runway_profile": EdgeKind.BREAKLINE,
              "taxi_centerline": EdgeKind.CENTERLINE,
              "road_centerline": EdgeKind.CENTERLINE}


@_dc.dataclass
class BuildStats:
    """What the build produced and what it dropped."""

    faces: int = 0
    edges: int = 0
    vertices: int = 0
    breaklines: int = 0
    t_vertices: int = 0
    dropped_faces: int = 0
    dropped_source_edges: int = 0
    breakline_chains_split: int = 0
    min_vertex_spacing_m: float = 0.0
    max_chord_m: float = 0.0
    faces_by_role: dict[str, int] = _dc.field(default_factory=dict)
    area_by_role_m2: dict[str, float] = _dc.field(default_factory=dict)
    grid_m: float = 0.0
    #: §51 (3): ``site -> (grid-rung unions, buffer-rung unions)`` — every
    #: union of placed pack geometry that the EXACT overlay refused and
    #: Law B's ladder carried.  Empty is the expected reading; a non-empty
    #: one NAMES the site that would have aborted the tile before §51.
    union_fallback_rungs: dict[str, tuple[int, int]] = _dc.field(default_factory=dict)
    seam_bands: int = 0
    seam_vertices: int = 0
    dropped_seam_faces: int = 0
    structures: StructureStats = _dc.field(default_factory=StructureStats)
    covered_ground: CoveredGround = _dc.field(default_factory=CoveredGround)
    bridge_ground: BridgeGround = _dc.field(default_factory=BridgeGround)
    basins: BasinStats = _dc.field(default_factory=BasinStats)
    weld: WeldStats = _dc.field(default_factory=WeldStats)
    tunnel_objects: TunnelObjectStats = _dc.field(default_factory=TunnelObjectStats)
    #: RULINGS 2026-09-08b/c: the door wells and sunken roads read
    door_wells: DoorStats = _dc.field(default_factory=DoorStats)
    sunken_roads: SunkenRoadStats = _dc.field(default_factory=SunkenRoadStats)
    shapes: ShapeStats = _dc.field(default_factory=ShapeStats)   # owner RULINGS 2026-09-08k (``planar/shapes.py``)
    slivers_merged: int = 0      # RULINGS 2026-09-08d (4a): same-region sliver faces merged (``overlay.merge_slivers``)
    holes_dissolved: int = 0     # RULINGS 2026-09-10h (1): degenerate hole rings dissolved (``overlay.dissolve_degenerate_holes``)
    #: §41 (1): pavement faces enclosed by another pavement face's ring and
    #: absorbed into it, and the enclosed-but-detached ones left alone
    #: (``overlay.absorb_enclosed_pavement``)
    enclosed_absorbed: int = 0
    enclosed_detached: int = 0
    #: §41 (4) (owner RULINGS 2026-09-14c item 4): sliver ZONE faces
    #: dissolved into the face they border, the host-less ones dropped,
    #: their total area and one row each (``overlay.dissolve_sliver_zones``)
    zone_slivers_dissolved: int = 0
    zone_slivers_dropped: int = 0
    zone_sliver_area_m2: float = 0.0
    zone_sliver_rows: tuple = ()
    #: RULINGS 2026-09-08m/08n Law C: the kerb-wall corridors read
    wall_corridors: WallCorridorStats = _dc.field(default_factory=WallCorridorStats)
    #: owner RULINGS 2026-09-10b/10c (spec §19): the terrain edge's trim
    terrain_edge: EdgeReport = _dc.field(default_factory=EdgeReport)
    #: spec §45 (owner RULINGS 2026-09-15i): the OPEN CHANNELS identified
    channels: ChannelStats = _dc.field(default_factory=ChannelStats)
    #: #1214 round 7: the pads' lower and upper levels and every refusal
    #: (``planar/low_level``: ``low_level*`` / ``upper_levels``), read off
    #: the arrangement's own counts
    levels: dict = _dc.field(default_factory=dict)
    #: #2206 6a: the build's sub-step seconds (``model/clocks.Laps``) — a
    #: clock, never read by geometry
    step_s: dict = _dc.field(default_factory=dict)


def level_counts(pad_airside: _t.Mapping[str, _t.Any]) -> dict:
    """The ``levels`` block of the report: every ``low_level*`` /
    ``upper_levels`` count ``planar/low_level`` left in the arrangement's
    counts (``Registries.pad_airside``) -- the levels minted and the pads
    refused one, with their reasons."""
    return {k: v for k, v in sorted(pad_airside.items())
            if k.startswith("low_level") or k == "upper_levels"}


def channels_after_basins(airport, classification, law, objects, corridors, extra,
                         plates, cache, orep, claimed_ways, shell_claimed,
                         synth_ways=frozenset(), reads=None, cuts=(),
                         skip_split=frozenset(), floor_group=frozenset()):
    """§45 (13) (d) AMENDED — A MEMBER OF A *BUILT* BASIN, BASINS BEFORE
    CHANNELS (owner RULINGS 2026-09-15aw).  THE ONE ORDERING SITE; the
    ``--stage structures`` replay calls this same function.

    Round 5 keyed (13) (d) on ``basin_witness.basin_member_ids``, which
    is basin rule 1's CANDIDATE set: it met the ruling's LEMD site
    exactly and it also took LGAV's ``Trench_07``/``Trench_08`` — pit
    CANDIDATES that never build a basin (LGAV's built basins are two
    20 m2 Fence1 pits) — so the trench channel fell to (13) (a).  The
    amendment keys on membership of a BUILT basin, which means the basin
    pass must have run.

    THE CYCLE, AND HOW IT IS BROKEN.  ``build_basins`` needs the
    structure pass's own output (the cells it cut, and the tunnel
    structures rule 5 refuses a basin against), and ``build_structures``
    needs the channels — so "basins first" cannot be a simple swap.  The
    basin pass therefore runs ONCE AS A DECISION, over a structure pass
    carried out with NO channels, and nothing from that pair is
    published: it exists to answer "which placements are members of a
    basin the engine actually builds".  The published passes follow in
    their usual order with the channels in hand.

    AND IT IS SKIPPED WHEN IT CANNOT MATTER.  The channels are first
    identified with NO exclusion; if no channel took a pack wall/floor
    witness at all, no pit test can change the outcome and the decision
    pair is not run (OTHH, KCLT, CYXY and SPJC identify no channel with
    a pack witness, and pay nothing for this ordering).

    ``floor_group`` (``planar/object_floor_cells.pit_group``, RULINGS
    2026-11-27f) are the placements of the pits the object floors own: the
    same exclusion, known before either call.
    """
    ch0, st0 = identify_channels(airport, classification, law, objects, claimed_ways,
                                 frozenset(floor_group), synth_ways=synth_ways, cuts=cuts)
    if not any(c.witness_ids for c in ch0):
        st0.notes.append("§45 (13) (d): no channel took a pack wall/floor witness — "
                         "the BUILT-basin exclusion cannot change this airport's reading "
                         "and the basin decision pass was not run")
        return ch0, st0
    cl_s, tun0, _s0 = build_structures(airport, classification, law, objects,
                                       corridors, extra, plates, ())
    _cl_b, basins0, _b0 = build_basins(airport, cl_s, law, tun0, objects, cache,
                                       report=orep, claimed=shell_claimed, reads=reads,
                                       skip_split=skip_split)
    pit = frozenset(str(i) for b in basins0 for i in (b.member_ids or ())) | floor_group
    channels, stats = identify_channels(airport, classification, law, objects,
                                        claimed_ways, pit, synth_ways, cuts=cuts)
    stats.notes.append(
        f"§45 (13) (d): the basin pass ran FIRST and built {len(basins0)} basin(s); their "
        f"{len(pit)} member placement(s) are the exclusion (a pit CANDIDATE that never "
        f"builds a basin is not a pit shell — RULINGS 2026-09-15aw)")
    return channels, stats


def _storey_pads(airport, classification, law, shells, basins, bstats, notes):
    """``(classification, records)``: the storey shells' pads cut in
    (``planar/storey_pad``) after the pits, their notes in ``bstats``."""
    if not shells:
        return classification, []
    from .split_level_pit import SPLIT_KIND
    cells = list(classification.cells)
    out, recs, more, refused = storey_pads(
        airport, cells, [Polygon(c.ring, c.holes) for c in cells], law, shells,
        [Polygon(b.wall_path) for b in basins if len(b.wall_path) >= 3], RUNWAY_FAMILY,
        frozenset(str(m) for b in basins if b.kind == SPLIT_KIND for m in b.member_ids or ()))
    bstats.split_levels.extend(f"storey shell: {n}" for n in [*notes, *more])
    bstats.refused.extend(f"storey shell: {r}" for r in refused)
    if not recs:
        return classification, []
    return _dc.replace(classification, cells=tuple(out)), recs


def _pad_terraces(terraces) -> dict[str, frozenset]:
    """``PlanarMap.pad_terraces`` from the arrangement's own split
    (``Arrangement.registries.terraces``, written by this build's
    ``build_arrangement``)."""
    out: dict[str, set] = {}
    for t in terraces:
        out.setdefault(t.pad_ref, set()).add(t.other_ref)
    return {k: frozenset(v) for k, v in out.items()}


def _runouts(classification) -> dict[str, tuple]:
    """``PlanarMap.ramp_runouts`` from the cells ``classify/ramp_runout``
    minted (issue #669): ref -> ``(x0, y0, dx, dy, z0)``."""
    from ..classify.ramp_runout import runout_of
    out = {}
    for c in classification.cells:
        r = runout_of(c)
        if r is not None:
            out[str(c.ref)] = r
    return out


def build(airport: Airport, classification: Classification, law: Law,
          grid_m: float | None = None, objects_out: list | None = None,
          cache=None, objects=None, object_report=None,
          rim_diagnostics: bool = False) -> tuple[PlanarMap, BuildStats]:
    """The planar map for ``airport`` under ``law``, validated.
    ``objects_out``, when given, receives ``[objects, cache]`` — the
    placed objects read here and their parsed geometry — so the emit
    stage's re-bake plan (``emit/rebake.py``) reads the pack ONCE.

    ``objects`` / ``object_report``, when given, are the pack ALREADY READ
    at load (owner RULINGS 2026-09-11j; spec §11a (3): the pack partition
    is a load-stage input, so the objects are read before ``classify``) —
    passing them keeps "the pack is read ONCE" true now that the first
    reader is upstream of this stage.

    ``rim_diagnostics`` is handed to ``build_basins`` (owner RULINGS
    2026-10-04x (2)): the basins' rim readings are notes a BUILD does not
    make; ``tools/v2_solve_replay.py --rim-diagnostics`` asks for them."""
    import time as _time
    t0 = _time.perf_counter()
    laps = _clocks.Laps()
    from ..airport import frame_entry as _fe
    from ..airport.obj8 import ResourceCache
    cache = cache or ResourceCache(law.tables.structures.basin.min_solid_thickness_m,
                                   _fe.quantum(law))
    if objects is None:
        objects, orep = read_objects(airport, law, cache)
    else:
        orep = object_report
    if objects_out is not None:
        objects_out[:] = [objects, cache]
    read_s = _time.perf_counter() - t0
    laps.lap("objects")
    # owner 2026-11-19T13:51Z (RULINGS 2026-11-19m (2)): a pack's walled
    # multi-bridge frame our generated decks take is HIDDEN -- this build
    # reads the pack as if the user had hidden it (``planar/deck_takeover``):
    # stage 1's map hides what the full map hid; the full map reads the pack
    # once, finds the frames (never an object floor's, W1), and reads it
    # again without them
    objects, classification, _tk_notes = full_hidden(objects, classification, cache, law,
                                                     airport)
    takes: tuple = ()
    from .deck_span_cut import at_grade_cells
    for _tk_pass in (0, 1):
        # owner RULINGS 2026-11-18i: a pack deck lying at grade on the
        # airport's taxiway is cut to its spans; its at-grade plan is the
        # airport's own pavement (``planar/deck_span_cut``)
        cl_ag, _ag_notes = at_grade_cells(classification, airport, law, objects)
        # THE CLASSIFICATION-FREE PACK READS, ONCE PER BUILD (issue #362;
        # ``planar/pack_reads``): the tunnel wall objects (RULINGS
        # 2026-09-05k-1 — they replace the OSM bores they cover), the
        # thin-plate wall objects (spec §33 (2); they govern the MOUTH of the
        # bore they span, owner RULINGS 2026-09-13d item 5), the door wells
        # and the sunken roads (RULINGS 2026-09-08b/c).  A second pass over
        # the same pack (the ribbon-free map, #100 (c)) is handed the
        # first's reading.
        # THE WALL CORRIDORS' FIELD (spec §12h (4)): ONE record of this
        # classification's cover, handed to the pool and to the one-core
        # read alike — FIELD is always READ on the build path
        field = wall_field(cl_ag, law)
        pr = pack_reads(airport, objects, cache, law, walls=True, field=field)
        corridors, tstats, plates, pstats = (pr.corridors, pr.tunnel_stats,
                                             pr.plates, pr.plate_stats)
        wells, dstats, roads, rstats = pr.wells, pr.door_stats, pr.roads, pr.road_stats
        tstats.plates = pstats.plates
        # A TRENCH OBJECT'S OWN FLOOR IS THE CUT (#1903, owner 2026-11-06):
        # read ONCE, here and in the structures replay alike
        floors, corridors, cuts = object_floor_stage(airport, objects, cache, law, corridors,
                                                     tstats, cl_ag)
        roads, wells = not_floors(roads, floors), not_floors(wells, floors)
        floor_frame = {pid for f in floors for pid in (f.object_id, *f.covers)}
        if _tk_pass or full_map() is not None:
            break
        objects_tk, cl_tk, takes, _more = take_frames(
            objects, cache, classification, airport, law, floor_frame, tstats.trench_objects)
        _tk_notes = [*_tk_notes, *_more]
        if not takes:
            break
        objects, classification = objects_tk, cl_tk
    # #2156 / #2363: no ground under a pack's deck over water
    classification, _wd_notes = cut_water_decks(cl_ag, airport, law)
    for _n in _wd_notes:
        print(f"[{airport.icao}] deck over water: {_n}")
    for _n in [*_tk_notes, *_ag_notes]:
        print(f"[{airport.icao}] hard deck: {_n}")
    tstats.refused.extend(pstats.refused)
    # the wall corridors are a pack read too (#362): of the classification
    # they read the FIELD's cover alone (and, in the structures replay, the
    # ``measure`` probe's ribbons)
    walls_c, wstats = wall_corridor_reads(airport, objects, cache, law, field)
    # the basin pass's per-ring pack readings, on the same memo
    rings = ring_reads(airport, objects, cache, law)
    # 2026-10-28h (1): a plate its walls frame the other way is THEIR bay
    roads, framed_bays = plate_bays(roads, walls_c, law, airport.dem.z)
    walls_c = list(walls_c) + framed_bays
    extra = door_groups(wells, law) + sunken_groups(roads, law, rstats.refused) \
        + wall_corridor_groups(walls_c, law)
    # the reads are done: what follows is the channel / structure / basin
    # decision, and the heartbeat says so (not the last read's label)
    _pulse.tick("channels, structures and basins")
    laps.lap("pack_reads")
    # ── THE OPEN CHANNELS (spec §45; owner RULINGS 2026-09-15i) ──────
    # The structure pass reads them to keep a crossing inside a channel
    # from ever becoming a bore with mouths (§45 (1)/(6)), and the basin
    # pass to refuse a built basin that IS the channel's own wall (§45
    # (7)/(11)).  §45 (13) (d) AMENDED (RULINGS 2026-09-15aw) puts the
    # BASIN PASS FIRST — see :func:`channels_after_basins`.
    hard_claims, synth_claims = crossing_claims(airport, law, corridors, classification)
    # THE STOREY SHELLS, read ONCE (#2062, spec A1 (4), A2 (4)): the
    # split-level buildings laid on storey pads (``planar/storey_pad``) -- no
    # basin pass cuts a pit under a scope-(i) one, and their pads are
    # minted after the pits (scope (ii) once the structures are cut)
    # ... read once a build for equal inputs (#2206, ``pack_reads.held_read``)
    _cells = classification.cells
    shells, shell_notes = held_read(airport, objects, cache, law, shells_key(_cells, law),
                                    lambda: read_storey_shells(airport, _cells, None, law,
                                                               objects, cache))
    shells, shell_notes = list(shells), list(shell_notes)
    shell_ids = pit_skip(shells)
    channels, chstats = channels_after_basins(
        airport, classification, law, objects, corridors, extra, plates, cache, orep,
        hard_claims, frozenset(tstats.shell_claimed), synth_claims, reads=rings, cuts=cuts,
        skip_split=shell_ids, floor_group=pit_group(floors, objects))
    laps.lap("channels")
    # THE EDGE BRIDGES, read ONCE (owner RULINGS 2026-10-27l / 27r / 28d,
    # ``planar/bridge_span``): their backs pin the trench and their cover is
    # covered ground — the structure pass and the covered ground read one
    # record
    bridges = edge_bridges(objects, cache, *covered_cuts(airport, classification, law), law)
    # THE HARD-DECK BRIDGES, read ONCE (owner RULINGS 2026-10-30a,
    # ``planar/deck_bridge``): the witness, the corridor and the rows read one
    # record
    # THE AIRPORT'S LEVEL B, read ONCE before the decks (RULINGS 2026-11-03b,
    # ``planar/level_depth``): a deck whose frame states no floor takes it
    level_b, level_b_note = airport_level_b(airport, classification, law)
    # THE LEVEL SEEDS, read ONCE beside it (round 4, ``planar/level_regions``):
    # the units whose walls stand a storey under their zero
    _cl_seeds = classification
    seeds, seed_notes = held_read(airport, objects, cache, law,
                                  seeds_key(airport, _cl_seeds, law),
                                  lambda: level_seeds(airport, _cl_seeds, law, cache))
    seed_notes = list(seed_notes)
    # ONE DERIVATION FOR BOTH MAPS (deck redesign §1): stage 1's map reads
    # the full map's decks (``deck_bridge.from_full``)
    full = full_map()
    if full is not None:
        decks = tuple(getattr(full, "decks", ()) or ())
        deck_notes = [f"{len(decks)} deck(s) read from the full map (deck redesign §1)"]
    else:
        # a pack cut's own frame is read by its floor (``planar/floor_decks``):
        # its decks are no hard-deck bridges here (#1883 r3 B2)
        decks, deck_notes = deck_bridges([o for o in objects if o.id not in floor_frame],
                                         cache, classification, airport, law,
                                         tstats.trench_objects, level_b=level_b,
                                         ground=ground_of(airport, objects, cache, law))
        # spec 2123 A3 (RULINGS 2026-11-16y): a taxiway over a road the
        # pack draws only as pavement gets a GENERATED deck, read by every
        # hard-deck consumer below (``planar/deck_generated``)
        # owner RULINGS 2026-11-20a (1) / 20v: ONE decision per crossing --
        # the pack bridge bodies over every crossing we generated are hidden,
        # a combined frame a generated deck takes is dropped whole and never
        # refuses our decks (``deck_takeover.decide_crossings``)
        decks, gen_notes = decide_crossings(
            decks, takes, objects, cache, classification, airport, law,
            [c.footprint for c in corridors] + [f.footprint for f in floors], deck_notes,
            covered=roads_under([b for t in takes for b in t.bridges], airport, law))
        deck_notes = [*deck_notes, *gen_notes]
        # owner 2026-11-21T07:36Z: what the decision hid leaves every pass
        # after it, as stage 1's map never reads it (``full_hidden``)
        objects = without_hidden(objects, decks, cache)
    # owner RULINGS 2026-11-19s (1): stage 1 solves the airside with NO
    # generated bridge -- its decks withheld, their rings filled with the
    # pavement they carry (``planar/deck_airside``); the full map builds them
    from .deck_airside import fill_rings, withheld
    held_back = withheld(decks)
    if held_back:
        _held = {d.object_id for d in held_back}
        decks = tuple(d for d in decks if d.object_id not in _held)
        classification, fill_notes = fill_rings(classification, held_back, law, airport)
        deck_notes = [*deck_notes, *fill_notes]
    # a generated deck carries its airside pavement on the full map (A3)
    classification, cut_notes = carried_off(classification, decks, law)
    # the pads and walls read off the pack placements it hides are no ground
    classification, hid_notes = hidden_cells_off(classification, (*decks, *held_back))
    deck_notes = list(deck_notes) + cut_notes + hid_notes
    # #2099 R3 D6: a deck mouth's group walls plan its ramps -- the groups
    # of the deck mouths are formed here, before the structure pass
    decks, group_notes = group_walled(decks, airport, objects, cache, law)
    # #2128 R1 / R2: THE SURVEYED CUT AT A HARD DECK, read ONCE
    # (``planar/survey_deck_cut``); its pavement is cut before the structure
    # pass reads its stops.  Stage 1's map reads the floors, never C
    from ..model.stage_one import deriving as _stage_one_now
    survey_deck, sdc_notes = survey_deck_cuts(decks, airport, law, classification.cells,
                                              level_b)
    if _stage_one_now():
        survey_deck = tuple(_dc.replace(r, region=None) for r in survey_deck)
    classification, sdc_cut = cut_pavement(classification, survey_deck, airport, law)
    group_notes = [*group_notes, *sdc_notes, *sdc_cut]
    deck_notes = [f"level B: {level_b_note}",
                  *(f"level seed: {n}" for n in seed_notes), *deck_notes, *group_notes]
    cl_read = classification   # the roles before the cuts (``planar/cut_frame``)
    laps.lap("decks")
    classification, tunnels, sstats = build_structures(airport, classification, law, objects,
                                                       corridors, extra, plates, channels,
                                                       portals=tstats.portals,
                                                       edge_bridges=bridges,
                                                       trenches=tstats.trench_objects,
                                                       deck_bridges=decks,
                                                       level_b=level_b,
                                                       object_floors=floors,
                                                       grade_ends=tstats.grade_ends,
                                                       level_seeds=seeds, shells=shells,
                                                       survey_deck=survey_deck, cache=cache)
    # #2156: the structures' keep-outs replaced the decks over water's
    classification = keep_off(classification, getattr(airport, "water_decks", ()) or ())
    sstats.hard_decks.extend(deck_notes)
    # a pack deck over a pack object cut frames that cut (owner 2026-11-05
    # §0.5, ``planar/cut_frame``): its floor at the deck's seated zero
    tunnels, frame_notes = frame_cuts(tunnels, objects, cache, cl_read, airport, law,
                                      tstats.shell_covers)
    sstats.hard_decks.extend(frame_notes)
    tunnels, mouth_notes = floor_mouths(tunnels, floors, law)
    sstats.object_floors.extend(mouth_notes)
    sstats.object_floors.extend(n for c in cuts for n in c.notes)
    decks = with_cuts(decks, tunnels)
    # #2239: the floor runs under what stands in a deck's cut (``cut_feet``)
    tunnels, feet_notes = footed(tunnels, objects, cache, law, decks)
    sstats.hard_decks.extend(feet_notes)
    # #2356 L4: the faces the pack draws along the cuts (``planar/walled_cuts``)
    walled, walled_notes = walled_cuts(airport, objects, cache, law, tunnels, floors, decks)
    sstats.hard_decks.extend(walled_notes)
    # #2239 (spec cyyz-decks-r3 R1): the ring of a pack deck with a cut under
    # it is the deck's -- the airside pavement inside it is cut, ending on
    # its end edges (``planar/deck_ring_cut``); deck_ground owns the rest
    classification, ring_notes = ring_cut(classification, decks, tunnels, law)
    sstats.hard_decks.extend(ring_notes)
    # the ground each hard deck rests on, once its corridors are cut
    # (RULINGS 2026-10-30b / 30f (4), ``deck_bridge.deck_ground``)
    classification, ground_notes = deck_ground(classification, tunnels, law,
                                               region_union(survey_deck), decks,
                                               lambda xy: dem_z_at(airport, xy))
    sstats.hard_decks.extend(ground_notes)
    # owner 2026-11-19T23:07Z: the cut is the GENERATED deck's own -- its
    # floor, banks and ramps back to the terrain along the road's path
    # (``planar/deck_carve``), ribbon or not, mapped road or not
    classification, decks, carve_notes = deck_carve(classification, decks, airport, law,
                                                     tunnels)
    sstats.hard_decks.extend(carve_notes)
    # #2099 R2: the ground beside a grouped mouth's wings stands on their
    # feet (``planar/wing_cut``), once the corridors and the deck's ground own theirs
    classification, wcuts, wing_notes = wing_cuts(airport, objects, cache, decks, tunnels,
                                                  classification, law)
    sstats.hard_decks.extend(wing_notes)
    for _n in wing_notes:
        if _n.startswith(WING_PAD):
            print(f"[{airport.icao}] {_n}")
    # THE ROAD OVERPASSES, read ONCE before the solve too (owner RULINGS
    # 2026-10-30f (1) / (5), ``planar/overpass_deck``): the object stage
    # seats each deck's zero on the road beneath
    _cut_objs = ([o for tn in tunnels if tn.source == "object" for o in tn.objects]
                 + sorted(floor_frame))
    # #2065 S1 / S4: the free bridges the pack stage read, less a cut's frame,
    # a hard-deck bridge's and a frame beside a building (22n); the overpass
    # read takes the kept decks as ``taken``
    free, free_notes = free_admitted(getattr(airport, "free_bridges", ()) or (), objects,
                                     classification, airport, decks, _cut_objs)
    sstats.hard_decks.extend(free_notes)
    overpasses, over_notes = road_overpasses(objects, cache, classification, airport,
                                             law, decks, _cut_objs,
                                             free=[d for fb in free for d in fb.deck_ids()])
    sstats.hard_decks.extend(over_notes)
    # §34 (13) (4) / §34 (11) (a) THE ROAD BETWEEN TWO MOUTHS (Fable
    # 2026-09-15; RULINGS 2026-09-15y): the ONE road-family face the
    # structures stage mints — a mapped way whose two ENDS are mouths.
    # Here rather than inside ``build_structures`` because that file is at
    # its 1,000-line budget and because the cells must exist before the
    # arrangement is built, which is exactly this seam.
    classification, mroad_notes = mouth_pair_roads(airport, classification,
                                                   law, tunnels)
    sstats.mouth_roads.extend(mroad_notes)
    classification, basins, bstats = build_basins(airport, classification, law, tunnels,
                                                  objects, cache, report=orep,
                                                  channels=channels,
                                                  claimed=frozenset(tstats.shell_claimed),
                                                  reads=rings,
                                                  rim_diagnostics=rim_diagnostics,
                                                  skip_split=shell_ids)
    classification, storeys = _storey_pads(airport, classification, law, shells, basins,
                                           bstats, shell_notes)
    bstats.objects = orep
    bstats.object_read_s = read_s
    # the structure reads are DONE (issue #136: the progress window's
    # structures step ends here and the arrangement's begins)
    laps.lap("structures")
    # #2206 item 5: the full map's decks are final -- stage 1's derive, run
    # ahead, reads them from here (``model/stage_one.full_decks``)
    from ..model.stage_one import full_decks
    full_decks(tuple(decks))
    _pulse.mark("structures")
    # #2065 A3 C2 N2: a free bridge the planar stage refused, or one whose
    # deck carries a split-level / walled plate (A1 ``plated_deck``, listed:
    # owner Q3), mints no ground; the stacks the arrangement reads are the
    # admitted ones (``planar/free_bridge.planar_stacks``;
    # ``PlanarMap.bridge_stacks``)
    free, plated_notes = free_plated(free, basins, objects)
    sstats.hard_decks.extend(plated_notes)
    # #2062 R5 E′2: a kept deck a ramp carries a stop under stands over its floor
    carried_decks: dict[str, tuple[str, ...]] = {}
    for t in tunnels:
        for _ref, oid in getattr(t, "carried", ()) or ():
            carried_decks[str(oid)] = (*carried_decks.get(str(oid), ()), t.id)
    bridge_stacks, bs_notes = free_planar_stacks(
        getattr(airport, "deck_stacks", ()) or (), free, [ov.object_id for ov in overpasses],
        getattr(airport, "kept_candidates", ()) or (), carried_decks)
    sstats.hard_decks.extend(bs_notes)
    # #2062 R5 (master ruling 2026-11-15): a kept deck's road runs on over
    # the airside past an end line; the airside under it is cut there -- on
    # the FULL map only: stage 1's map (``model/stage_one.deriving``) keeps
    # the airside whole, so the run-out moves no airside level
    from ..model.stage_one import deriving as _stage_one
    from .deck_runout import run_knife, with_airside_runs
    if not _stage_one():
        bridge_stacks = with_airside_runs(bridge_stacks, classification, airport, law,
                                          sstats.hard_decks)
    _rk = run_knife(bridge_stacks, law)
    if _rk is not None and not _rk.is_empty:
        from shapely.geometry import Polygon as _Poly

        from .basins import RUNWAY_FAMILY as _RWF
        from .cell_knife import knife_cells
        _rc, _n = knife_cells(classification.cells,
                              [_Poly(c.ring, c.holes) for c in classification.cells], _rk, law,
                              _RWF, cut_pads=False, mark="deck_runout")
        # ... and the zones keep off it: the stack's ground fills it
        # (``planar/stack_ground``)
        classification = _dc.replace(classification, cells=tuple(_rc), keepouts=(
            *classification.keepouts, *(tuple(q.exterior.coords)[:-1]
                                        for q in getattr(_rk, "geoms", (_rk,))
                                        if q.geom_type == "Polygon")))
        sstats.hard_decks.append(f"airside run-out: {_n} cell(s) cut ({_rk.area:.0f} m2)")
    # RULINGS 2026-11-20o (#2194): under a pack bridge over a mapped road
    # the zones keep off: the ground there is the road's open cut
    from ..airport.trench_objects import solids_over
    from .pinned_span import pinned_spans
    _ps = pinned_spans(tunnels, solids_over(objects, cache, law))
    if _ps:
        from shapely.geometry import Polygon as _Poly
        from shapely.ops import unary_union as _uu

        from .basins import RUNWAY_FAMILY as _RWF
        from .cell_knife import knife_cells
        # ... and the groundside sheets over it yield too (never an
        # airside cell): the road under the deck follows the lidar
        _pc, _pn = knife_cells(classification.cells,
                               [_Poly(c.ring, c.holes) for c in classification.cells],
                               _uu(_ps), law, _RWF, cut_pads=False, mark="pack_bridge_span",
                               cuts=lambda c: c.side == "groundside")
        classification = _dc.replace(classification, cells=tuple(_pc), keepouts=(
            *classification.keepouts, *(tuple(q.exterior.coords)[:-1] for q in _ps)))
        sstats.hard_decks.append(f"pack bridge spans kept off the zones: {len(_ps)} "
                                 f"({sum(q.area for q in _ps):.0f} m2), {_pn} groundside "
                                 f"cell(s) cut")
    airport = _dc.replace(airport, deck_stacks=live_stacks(
        getattr(airport, "deck_stacks", ()) or (),
        types.SimpleNamespace(bridge_stacks=bridge_stacks)))
    laps.lap("stacks")
    _pulse.tick("building the planar arrangement")
    # spec one-seat-b2b C4 (RULINGS 2026-12-04a (0)): the seat's groups and
    # routing, read before the arrangement, so a routed group is never sliced
    from ..airport.group_routing import seat_plan
    seat = seat_plan(types.SimpleNamespace(structures=tuple(tunnels), basins=tuple(basins),
                                           object_floors=tuple(floors)), airport, law)
    arr = build_arrangement(airport, classification, law, grid_m, level_b=level_b,
                            level_seeds=seeds, shells=storeys, floors=floors,
                            decks=tuple(decks), seat=seat)
    laps.lap("arrangement")
    stats = BuildStats(grid_m=arr.grid_m, dropped_faces=arr.dropped_faces,
                       structures=sstats, basins=bstats, weld=arr.weld, tunnel_objects=tstats,
                       slivers_merged=arr.slivers_merged,
                       holes_dissolved=arr.holes_dissolved,
                       enclosed_absorbed=arr.enclosed_absorbed,
                       enclosed_detached=arr.enclosed_detached,
                       zone_slivers_dissolved=arr.zone_slivers_dissolved,
                       zone_slivers_dropped=arr.zone_slivers_dropped,
                       zone_sliver_area_m2=arr.zone_sliver_area_m2,
                       zone_sliver_rows=arr.zone_sliver_rows,
                       door_wells=dstats, sunken_roads=rstats, wall_corridors=wstats,
                       channels=chstats,
                       terrain_edge=arr.edge_report,
                       levels=level_counts(arr.registries.pad_airside))
    frame = airport.frame
    to_ll = _vector_to_ll(frame)

    vid_of: dict[XY, int] = {}
    vertices_xy: list[XY] = []
    table = EdgeTable()
    faces: dict[int, Face] = {}

    def vertex(p: XY) -> int:
        v = vid_of.get(p)
        if v is None:
            v = len(vertices_xy)
            vid_of[p] = v
            vertices_xy.append(p)
            table.incident.setdefault(v, set())
        return v

    def walk(coords: _t.Sequence[XY], fid: int) -> tuple[int, ...]:
        """Ring edges in walking order; the face is on the LEFT."""
        pts = [(float(x), float(y)) for x, y in coords]
        if pts[0] == pts[-1]:
            pts.pop()
        return table.walk([vertex(p) for p in pts], fid)

    from ..classify.rules import load_rules
    road_role = load_rules().groundside.unclassified_role   # the default road
    for fid, (poly, region) in enumerate(arr.faces):
        poly = orient(poly, sign=1.0)
        ring = walk(poly.exterior.coords, fid)
        holes = tuple(walk(h.coords, fid) for h in poly.interiors)
        # A ROAD BY DEFAULT (``classify/lot_evidence``): the arrangement
        # read it as the lot it was (``overlay.cell_region``); its map face
        # takes the road's role.  Only a GROUNDSIDE lot region is one: a
        # region a later pass re-roled (§27's edge flip, a pad) is not
        # (MEASURED EKVG apron ``dsf:pol20``)
        by_default = (bool(getattr(region, "default_road", False))
                      and region.side == "groundside" and region.role == DEFAULT_ROAD_PLATE)
        faces[fid] = Face(fid, road_role if by_default else region.role,
                          region.ref, ring, holes,
                          region.code_number, region.code_letter, region.side,
                          bool(getattr(region, "road_by_proportions", False)),
                          by_default, bool(getattr(region, "service_lane", False)))
        stats.faces_by_role[region.role] = stats.faces_by_role.get(region.role, 0) + 1
        stats.area_by_role_m2[region.role] = \
            stats.area_by_role_m2.get(region.role, 0.0) + poly.area

    edge_list = table.edges
    incident = table.incident
    # #1777: a wall-slope piece takes the side of the ground it grades
    faces = slope_sides(faces, incident)
    # ── breaklines: chains of existing edges along each source ─────
    breaklines, kinds, dropped, split = _breaklines(arr, edge_list, vertices_xy)
    stats.dropped_source_edges = dropped
    stats.breakline_chains_split = split
    for eid, kind in kinds.items():
        edge_list[eid] = _dc.replace(edge_list[eid], kind=kind)
    for e in edge_list:
        if e.kind == EdgeKind.BOUNDARY:
            roles = {faces[f].role for f in (e.left_face, e.right_face)
                     if f is not None}
            if roles and roles <= {"graded_strip"}:
                edge_list[e.id] = _dc.replace(e, kind=EdgeKind.ZONE)

    # ── vertices: identity + DEM ───────────────────────────────────
    xs = np.array([p[0] for p in vertices_xy])
    ys = np.array([p[1] for p in vertices_xy])
    lat, lon = to_ll(xs, ys)
    zs = _sample(airport, xs, ys)
    # a tunnel ramp's target is its designed profile (``ramp_targets``) --
    # never on a vertex a stage-1 airside face carries (#2099 R3 A1)
    face_vs = _face_vertices(edge_list)
    targets = ramp_targets(tunnels, law, faces, edge_list, vertices_xy, zs,
                           stage_air_of(faces.values(), lambda f: face_vs.get(f.id, ()), law))
    # #714: over a mapped bore under airside pavement the ground is the
    # ground BESIDE the cover, not the road floor a bare-earth DEM carries
    # #2120 R2 P2: a portal in a cut walls the mouth it stands at
    from ..airport.cut_portal import log_lines as _cp_lines
    in_cut = tuple(getattr(airport, "cut_portals", ()) or ())
    for _line in _cp_lines(airport.icao, in_cut):
        print(f"  [planar] {_line}")
    zs, stats.covered_ground = covered_ground(airport, classification, law, xs, ys, zs,
                                              objects, bridges, (*decks, *held_back), in_cut)
    if stats.covered_ground.rings:
        print(f"  [planar] {stats.covered_ground.line()}")
    # 19ad / 39 (#951): a band vertex beside a road cut out of zone 2 reads
    # the DEM past the road's cut, not the cut's slope -- only where a wall
    # witness lines the road (#2122 item 3)
    through = [y for y in arr.road_yield if y.through]
    if through:
        zs, shadow = road_shadow(getattr(airport, "dem", None), law, through,
                                 _band_only_vertices(faces, face_vs), xs, ys, zs,
                                 road_witness(airport, law))
        print(f"  [planar] {shadow.line()}")
    # #1935: under a mapped bridge the DEM's deck is not the ground — the
    # vertices no airside face carries read the ground beside the deck
    # (``airport/bridge_ground``; ramp targets still win below)
    bruns = bridge_runs(airport, law)
    if bruns:
        zs, stats.bridge_ground = bridge_ground(bruns, xs, ys, zs,
                                                _airside_vertices(faces, face_vs),
                                                _seam_vertices(arr, vertices_xy))
        print(f"  [planar] {stats.bridge_ground.line()}")
    # #2141 item 5: a generated road bridge's ends stand on their
    # embankments and the lower roads are cut to its clearance
    # (``airport/road_bridge_ground``; ramp targets still win below)
    cribs = clearance_ribbons(airport)
    if cribs:
        zs, _cg = clearance_ground(cribs, xs, ys, zs, _airside_vertices(faces, face_vs),
                                   _seam_vertices(arr, vertices_xy))
        print(f"  [planar] {_cg.line()}")
    # #2053 round 3: under a held object (a ground object on its bridges'
    # ends) the vertices no airside face carries read the cut ground
    if any(getattr(r[2], "seat_by", "") for r in getattr(airport, "terrain_models", ()) or ()):
        from ..airport.object_ground import object_ground
        zs, held = object_ground(airport, xs, ys, zs,
                                 _airside_vertices(faces, face_vs))
        print(f"  [planar] {held.line()}")
    dp = frame.identity_dp
    vertices: dict[int, Vertex] = {}
    for v, p in enumerate(vertices_xy):
        key: Key = (round(float(lat[v]), dp), round(float(lon[v]), dp))
        z = targets.get(v, float(zs[v]))
        vertices[v] = Vertex(v, p, key, None if math.isnan(z) else z,
                             tuple(sorted(incident[v])))

    seam = _seam_vertices(arr, vertices_xy)
    pm = PlanarMap(airport.icao, vertices, {e.id: e for e in edge_list},
                   faces, {b.id: b for b in breaklines}, seam, tunnels, basins,
                   channels=tuple(channels), object_floors=tuple(floors),
                   overpasses=tuple(overpasses),
                   free_bridges=tuple(free), bridge_stacks=tuple(bridge_stacks),
                   agp_groups=tuple(getattr(airport, "agp_groups", ()) or ()),
                   decks=tuple(decks),
                   withheld_rings=tuple(tuple(tuple(q) for q in d.ring) for d in held_back),
                   water_decks=tuple(getattr(airport, "water_decks", ()) or ()),
                   wing_cuts=tuple(wcuts), walled_cuts=walled,
                   terrain_edges=tuple(tuple(ln.coords) for ln in arr.terrain_edges),
                   seam_band_rings=tuple(tuple(b.exterior.coords)
                                         for b in arr.seam_bands),
                   mouth_walls=tuple((tuple(r), d, p_) for r, d, p_
                                     in stats.covered_ground.mouth_walls),
                   portal_mouths=tuple(stats.covered_ground.portal_mouths),
                   edge_kind_of_ref={r.ref: r.edge_kind for r in arr.regions
                                     if r.edge_kind != "none"},
                   zone_runway_of_ref={r.ref: r.runway_ref for r in arr.regions
                                       if getattr(r, "runway_ref", None)},
                   road_yield=road_yield_records(arr.road_yield, faces, face_vs,
                                                 vertices_xy, snap_margin_m(law),
                                                 edge_list),
                   road_cut_outlines=road_cut_outlines(arr.road_yield),
                   road_cut_ground=road_cut_ground(
                       arr.road_yield, [p for p, _r in arr.faces],
                       getattr(airport, "dem", None),
                       float(law.tables.emit.identity.weld_spacing_m), snap_margin_m(law)),
                   runway_status_of_ref=status_by_ref(getattr(airport, "runways", ())),
                   quay_refs=frozenset(r.ref for r in arr.regions
                                       if getattr(r, "quay", False)),
                   natural_shore_refs=frozenset(
                       r.ref for r in arr.regions
                       if getattr(r, "natural_shore", False)),
                   natural_shore_wedges=_wedge_rings(arr.regions),
                   shore_verdicts=_shore_verdicts(arr.regions),
                   pad_terraces=_pad_terraces(arr.registries.terraces),
                   pad_roads=frozenset(
                       c.ref for c in classification.cells
                       if (getattr(c, "evidence", None) or {}).get("pad_road")),
                   frontage_roads=frozenset(
                       c.ref for c in classification.cells
                       if (getattr(c, "evidence", None) or {}).get("frontage_road")),
                   sunk_pads=sunk_levels(classification.cells),
                   ramp_runouts=_runouts(classification),
                   jetway_ground=tuple(getattr(classification, "jetway_ground", ())),
                   storey_shells=tuple(storeys),
                   registries=arr.registries)
    laps.lap("vertices")
    validate(pm)
    # #2128 round 4: the grade-separated road crossings and the surveyed cut
    # C, published for the road ramp (``planar/grade_separation``)
    crossings, cross_notes = road_crossings(pm, airport, law)
    sstats.hard_decks.extend(cross_notes)
    for n in cross_notes:
        print(f"  [planar] grade separation: {n}")
    c_all = region_union(survey_deck)
    pm = _dc.replace(pm, road_crossings=crossings, survey_cuts=tuple(
        (tuple(q.exterior.coords)[:-1], tuple(tuple(h.coords)[:-1] for h in q.interiors))
        for q in polygon_parts_with_area(c_all)) if c_all is not None else ())
    # THE SHAPES (owner RULINGS 2026-09-08k): the connected components of
    # touching pavement, their joints declared — the only lawful steps
    laps.lap("map")
    pm, stats.shapes = build_shapes(pm, law, airport, classification)
    laps.lap("shapes")
    stats.seam_bands = len(arr.seam_bands)
    stats.seam_vertices = len(seam)
    stats.dropped_seam_faces = arr.dropped_seam_faces
    stats.faces, stats.edges = len(pm.faces), len(pm.edges)
    stats.vertices, stats.breaklines = len(pm.vertices), len(pm.breaklines)
    stats.t_vertices = _t_vertices(pm)
    stats.min_vertex_spacing_m, stats.max_chord_m = _spacing(pm)
    stats.union_fallback_rungs = {s: r for s, r in _fe.rung_counts().items() if any(r)}
    note = _fe.rung_note()
    if note:
        print(f"  [frame-entry] {note}")
    laps.lap("stats")
    stats.step_s = laps.as_dict()
    return pm, stats


# ── helpers ──────────────────────────────────────────────────────────────

def _vector_to_ll(frame):
    from pyproj import Transformer  # local: geodesy stays in the producers
    inv = Transformer.from_crs(frame.crs, "EPSG:4326", always_xy=True)

    def to_ll(xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        lon, lat = inv.transform(xs, ys)
        return np.asarray(lat), np.asarray(lon)
    return to_ll


def _face_vertices(edge_list) -> dict[int, set[int]]:
    """Face id -> its ring and hole vertices, read off the edges."""
    out: dict[int, set[int]] = {}
    for e in edge_list:
        for f in (e.left_face, e.right_face):
            if f is not None:
                out.setdefault(f, set()).update((e.a, e.b))
    return out


def _airside_vertices(faces, face_vs) -> set[int]:
    """The vertices an airside face carries."""
    out: set[int] = set()
    for fid, f in faces.items():
        if getattr(f, "side", "airside") == "airside":
            out.update(face_vs.get(fid, ()))
    return out


def _band_only_vertices(faces, face_vs) -> set[int]:
    """The vertices of runway / taxi band faces that touch no other face."""
    band: set[int] = set()
    other: set[int] = set()
    for fid, f in faces.items():
        (band if f.role == "graded_strip" and is_band_zone_ref(f.ref)
         else other).update(face_vs.get(fid, ()))
    return band - other


def _sample(airport: Airport, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    dem = airport.dem
    many = getattr(dem, "z_many", None)
    if callable(many):
        return np.asarray(many(xs, ys), dtype=float)
    return np.array([dem.z(float(x), float(y)) for x, y in zip(xs, ys)])


def _snapped(geom, grid_m: float):
    """``geom`` with its coordinates on the grid and NO precision model
    left on the result.  ``set_precision`` stamps the grid onto the
    geometry, and every later operation on it is rounded to that grid
    too: a ``0.3 m`` buffer of a 0.5 m-precision line is snapped to the
    0.5 m lattice and, for any line off the axes, collapses to an EMPTY
    polygon (measured at LEMD 2026-09-04: the 142° runways 14R/32L and
    14L/32R lost their whole ``runway_profile`` breakline — no CIFP pins,
    no profile law, no crown, 2,185 oracle ``runway_crown`` rows priced
    against the 18/36 ridges 0.3–4.8 km away — while the 180° pair
    survived because an axis-aligned ribbon rounds to one cell wide)."""
    return shapely.set_precision(shapely.set_precision(geom, grid_m), 0.0)


def _breaklines(arr: Arrangement, edge_list: list[Edge], vxy: list[XY]
                ) -> tuple[list[Breakline], dict[int, EdgeKind], int, int]:
    """Match each source line to the noded edges lying on it (both
    endpoints within ``0.6 * grid`` of the snapped source — or within
    the sliver weld's spacing where the weld moved vertices, RULINGS
    2026-09-04u), order them along the source and split where the chain
    breaks.  Measured HECA 2026-09-05 (lane v2relaxfull5): four 1202
    chains meet at node (6.3, 579.3); the welded planar vertex sits at
    (6, 580), 0.323 m off the snapped source, so at 0.3 m the last edge
    of ``taxi136`` went unmatched, the chain ended one edge short and
    the route network split into two components (the 05L/23R complex
    cut off from every other threshold)."""
    tol = max(0.6 * arr.grid_m, arr.weld.tolerance_m)
    segs = [LineString([vxy[e.a], vxy[e.b]]) for e in edge_list]
    tree = STRtree(segs) if segs else None
    out: list[Breakline] = []
    kinds: dict[int, EdgeKind] = {}
    dropped = split = 0
    for src in arr.sources:
        line = _snapped(src.line, arr.grid_m)
        if line.is_empty or line.length <= 0 or tree is None:
            continue
        cand = []
        for j in tree.query(line, predicate="dwithin", distance=tol):
            e = edge_list[int(j)]
            if line.distance(Point(vxy[e.a])) <= tol and \
                    line.distance(Point(vxy[e.b])) <= tol and \
                    line.distance(segs[int(j)].centroid) <= tol:
                cand.append((line.project(segs[int(j)].centroid), e.id))
        if not cand:
            dropped += max(0, len(src.line.coords) - 1)
            continue
        cand.sort()
        chains: list[list[int]] = [[cand[0][1]]]
        for _s, eid in cand[1:]:
            prev = edge_list[chains[-1][-1]]
            cur = edge_list[eid]
            if {prev.a, prev.b} & {cur.a, cur.b}:
                chains[-1].append(eid)
            else:
                chains.append([eid])
        if len(chains) > 1:
            split += len(chains) - 1
        for ch in chains:
            for eid in ch:
                kinds[eid] = _LINE_KIND.get(src.kind, EdgeKind.BREAKLINE)
            out.append(Breakline(len(out), src.kind, src.ref, tuple(ch),
                                 src.code_letter))
    return out, kinds, dropped, split


def _seam_vertices(arr: Arrangement, vxy: list[XY]) -> frozenset[int]:
    """Vertices on a seam band's edge (the band boundary was noded and
    snapped with everything else, so the test is exact up to the grid)."""
    if not arr.seam_bands:
        return frozenset()
    tol = 0.6 * arr.grid_m
    edges = [_snapped(b.boundary, arr.grid_m) for b in arr.seam_bands]
    out = set()
    for v, p in enumerate(vxy):
        pt = Point(p)
        if any(e.distance(pt) <= tol for e in edges):
            out.add(v)
    return frozenset(out)


def _t_vertices(pm: PlanarMap) -> int:
    """Vertices lying on the interior of a non-incident edge."""
    segs = [LineString([pm.vertices[e.a].xy, pm.vertices[e.b].xy])
            for e in pm.edges.values()]
    if not segs:
        return 0
    tree = STRtree(segs)
    eov = pm.edges_of_vertex()
    n = 0
    for v in pm.vertices.values():
        p = Point(v.xy)
        for j in tree.query(p.buffer(1e-6), predicate="intersects"):
            if int(j) not in eov[v.id] and segs[int(j)].distance(p) < 1e-6:
                n += 1
                break
    return n


def _spacing(pm: PlanarMap) -> tuple[float, float]:
    """``(nearest distinct-vertex distance, longest edge)``."""
    pts = [Point(v.xy) for v in pm.vertices.values()]
    if len(pts) < 2:
        return 0.0, 0.0
    tree = STRtree(pts)
    best = float("inf")
    for i, p in enumerate(pts):
        for j in tree.query(p.buffer(2.0)):
            if int(j) != i:
                best = min(best, p.distance(pts[int(j)]))
    longest = max(LineString([pm.vertices[e.a].xy, pm.vertices[e.b].xy]).length
                  for e in pm.edges.values())
    return (best if best < float("inf") else 0.0), longest


def _shore_verdicts(regions) -> tuple:
    """§37 (11) (29a): the shore decisions the zones were cut with, one
    record per reaching region (``PlanarMap.shore_verdicts``)."""
    out = []
    for r in regions:
        v = getattr(r, "shore", None)
        if v is None:
            continue
        x, y = v.at if v.at is not None else (float("nan"), float("nan"))
        out.append((r.ref, v.kind, v.witness, v.height_m, x, y,
                    float(v.contact_m), int(v.stations), int(v.built),
                    int(v.gentle)))
    return tuple(out)


def _wedge_rings(regions) -> tuple:
    """§37 (11) (7): the natural-shore wedges as frame exterior rings (the
    constraint membership test and the sidecar publication read these)."""
    import shapely
    out = []
    for r in regions:
        if not getattr(r, "natural_shore", False):
            continue
        w = getattr(r, "shore_wedge", None)
        geom = r.polygon if w is None else w
        for g in shapely.get_parts(geom):
            if g.geom_type == "Polygon" and not g.is_empty and g.area > 0.0:
                out.append(tuple((float(x), float(y)) for x, y in g.exterior.coords))
    return tuple(out)
