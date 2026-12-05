"""The Ortho4XP ``.osm`` patch adapter (plan §1 row 7; Appendix A §5).

WHAT THE MESH READS (``src/O4_Vector_Map.py:2639-2826``, Appendix A §5):
way ``altitude`` / ``node_altitudes`` / ``cst_alt_abs``, node ``alt_abs``
(overrides the way), ``role`` only for the seawall/flood admission, and
the sidecar key ``road_bridge_decks``.  ``ref``, ``shapeID`` and
``aeroway`` are NOT read by the mesh — they are census inputs.

THE PATCH v2 WRITES:
  * one closed way per face ring, tags ``aeroway`` (the role register),
    ``role``, ``ref``, ``shapeID`` (= face id), ``code_letter`` /
    ``code_number`` where the face carries a class, ``o4_single_poly=1``
    on runway rings (the census's station-scoped lateral law, user
    2026-07-08), node ``alt_abs`` per vertex;
  * one closed way per UNCOVERED HOLE, tagged ``o4_feature=gap_interior_ring``
    exactly as v1 so the census keeps it out of the ring laws and the
    mesh still constrains it (``include_patches`` inserts every closed
    way as a ring; ``_parse_osm`` routes the feature class to
    ``feature_out``).  A hole the faces INSIDE it already cover (by AREA,
    at ``emit.terrace.hole_cover_eps`` — the planar map's normal case:
    the hole IS the faces inside it) is NOT written: the ring would be a
    coincident duplicate carrying the parent's shapeID, which read in the
    sim as "shapeID 718 gap_interior_ring" over what is apron 730 (owner,
    OTHH 2026-09-04).  Neither is a hole narrower than
    ``emit.terrace.strip_min_width_m`` (RULINGS 2026-09-14g item 5: the
    92 %-covered, 1.6 m-wide HECA hole that shipped as a constrained ring
    across ``service_road:route4``).  A hole that is neither KEEPS its
    ring — a real void is never lost;
  * one closed way per STRUCTURE RIM (``emit.graded.RIM_KIND``; RULINGS
    2026-09-06b (1)): the void face's exterior at the ground, tagged
    ``o4_feature=structure_rim`` with the structure's ``ref`` — a
    constrained ring the mesh makes the wall up to (no wall face);
  * one open way per ``runway_profile`` breakline tagged
    ``o4_feature=crown_spine`` — the ridge the census's ``runway_crown``
    reader measures the declared drops against (a ``DUMMY`` constrained
    line in the mesh; its chords are already ring edges of the runway
    halves, so the mesh's colinear re-dicing folds it);
  * node ids: ONE node per surface vertex — a coordinate is ONE node
    (the stacked-nodes family is impossible by construction);
  * lat/lon at ``identity_dp``; ``alt_abs`` is the surface's ONE
    quantisation (``GradedSurface`` z at the materiality precision).

THE SIDECAR (``<patch>.axes.json``) carries ONLY the census inputs v2
has, keys ⊆ :data:`SIDECAR_KEYS` (Appendix A §5): ``ruleset``; ``axes``
(every published centreline: ``[[lat, lon]…], cL, cT, ordinal,
is_service`` — the transverse walk and the spine membership);
``stretches`` (every taxi centreline STRETCH with its cap and letter,
RULINGS 2026-09-04t-3 — the per-stretch pair law v2 verify re-composes);
``crown_drops`` (``[lat, lon, drop]`` per runway-family vertex);
``airside_no_step_edges`` (``{a, b, budget_m}`` — the pairs the solver
priced, the census prices the same list); the always-empty
``terrace_joints`` / ``basin_facilities`` / ``road_bridge_decks``
(v2 has none: the mesh reads the last).  Nothing else: v1's 24 MB SPJC
sidecar was instrument-only (Appendix B §1).

The v1 census (``tools/harness/census.py``) is the ORACLE over this
output until ``verify/`` is proven equal on three airports (plan §1
``verify`` row).
"""
from __future__ import annotations

import dataclasses as _dc
import json
import math
import os
import typing as _t
from pathlib import Path
from xml.sax.saxutils import escape

import shapely

from ..law.model import Law
from ..law.tables import role_cap, role_side
from .graded import z_decimals
from .ring_fold import folded, refuse_moves_that_fold
from .surface import GradedSurface

__all__ = ["SIDECAR_KEYS", "PatchPaths", "PatchFiles", "write_patch", "render_patch",
           "render_patch_body", "root_attrs", "patch_text", "render_patch_files",
           "write_rendered", "render_tile_pieces", "piece_dir", "piece_header",
           "render_sidecar", "tile_of_face", "write_tile_pieces",
           "WeldReport", "shore_edges_of", "weld_to_shore", "merge_sub_spacing",
           "survivor_key", "SURVIVOR_IS_MINIMUM"]

#: A lat/lon pair, as everything emit-side spells it.
LL_T = _t.Tuple[float, float]

#: THE SEAM-BAND TEST (§38 (3)/13an (c)) and the shore weld's own metric
#: (§39 (1)): metres per degree of latitude in the emitted frame.
_M_PER_DEG_LAT = 111_320.0

#: The sidecar keys v2 publishes, and nothing else (Appendix A §5).
SIDECAR_KEYS: tuple[str, ...] = (
    "ruleset", "axes", "routes", "runway_end_skirt", "crown_drops",
    # §40 (2) as amended (owner RULINGS 2026-09-13dd): each runway's own
    # axis and HALF WIDTH, and the shoulder cap — the line beyond which a
    # runway-family vertex is a SHOULDER vertex and is priced at
    # ``shoulder_transverse_max`` instead of the runway's 1.5 %.  The v1
    # census reads the line the generator drew and never re-derives it
    # from the runway RINGS, which a shoulder fattens.
    "runway_axes", "shoulder_transverse_max",
    # RULINGS 2026-10-16a (i): shoulder vertices a taxi route crosses —
    # LAW INPUT for v2 verify and the census
    "shoulder_taxi_crossings",
    # §50.1 (4) (owner RULINGS 2026-09-18d (3) / 18f): the EFFECTIVE
    # longitudinal cap per runway — the cap the build PRICED, yielded to
    # its own pins or the table's.  LAW INPUT (``check_grade.
    # SIDECAR_LAW_KEYS``), never evidence: without it a census judges a
    # runway under a law the build did not run.
    "runway_caps",
    # 30ah (1) (issue #135): per tied taxi-family face its yielded cap and
    # the runway that yielded it — LAW INPUT for v2 verify
    "taxi_yield_caps",
    # 11-05a (issue #1893): per yielded taxi ROUTE its ends, needed grade and
    # raised cap — EVIDENCE (the cap rides on ``stretches`` / ``axes``)
    "taxi_route_caps",
    # flat-pad spec v2 §6 A11 (RULINGS 2026-09-30as): per PULLED runway its
    # flex budget, lift, used share and pulling pad — EVIDENCE, not law
    "runway_flex",
    # flat-pad spec v2 §3: the plateau ring vertices per held block
    "plateau_rings",
    # deck-end-anchors spec §6: every pack hard deck's end-line anchors —
    # LAW INPUT for the ``deck_end_flush`` census family
    "deck_anchors",
    # RULINGS 2026-11-27a (6): trench floor vertices pinched to a deck's
    # pavement -- EVIDENCE for the ``deck_floor_pinch`` census family
    "deck_floor_pinch",
    # RULINGS 2026-11-20a (1): the pack placements left under a generated
    # deck after the one decision -- LAW INPUT for ``pack_bridge_under_deck``
    "pack_bridge_under_deck",
    "road_bridge_decks", "terrace_joints", "basin_facilities",
    # #2062 (RULINGS 2026-11-13w): the storey shells -- a REPORT key the
    # drawn check reads (``pipeline/storey_publication``)
    "storey_shells",
    # #2068: the upper pads' levels and rim steps -- a REPORT key
    # (``pipeline/upper_pad_publication``)
    "upper_pads",
    # RULINGS 2026-11-25g/h: each terminal-sized unit's airside and
    # groundside floors -- a REPORT key (``pipeline/frontage_publication``)
    "terminal_frontages",
    # RULINGS 2026-11-25m: each footprint unit's underside map and the
    # perimeter stations our ground does not reach -- REPORT keys
    # (``pipeline/underside_publication``)
    "unit_undersides", "perimeter_unserved",
    # spec §45 (owner RULINGS 2026-09-15i): the OPEN CHANNEL records —
    # the floor datum each channel declares per station and the crest
    # law, which the two §45 C14 families judge the emitted surface
    # against.  Empty at every airport with no channel.
    "channel_facilities",
    "ground_envelope",  # issue #623: [lowest, highest] lawful elevation of the map (``solve/ground_band``) — LAW INPUT for ``sentinel_elevation``
    "road_coverage_join",  # §37 (9) (RULINGS 2026-09-13be): the core ribbon's altitude at each coverage exit
    # RULINGS 2026-10-26b: the CIFP thresholds the solve released to the
    # tile seam — [lat, lon, CIFP, built, seam distance m, end]
    "threshold_seam_yield",
    # owner RULINGS 2026-10-25a / 26e: one record per runway end (a REPORT key)
    "runway_end_pins",
    "road_join_yield",  # RULINGS 2026-09-27a (10): the joins the solve released — the level the core ribbon must take there (``O4_Vector_Map.road_join_yield_pins``)
    "road_route_frame",  # §37 (7) (RULINGS 2026-09-13av): the road pair law's route frame (``pipeline/publication``)
    # RULINGS 2026-11-25e (2) (#2283): the lot pairs the road law prices
    # and their bound (``pipeline/lot_neck``) -- LAW INPUT
    "lot_neck_pairs",
    "airside_no_step_edges", "pad_pavement_no_step_edges", "mesh_edges",
    "pair_caps", "seam_pins", "station_caps",
    "pair_caps", "seam_pins", "station_caps", "stretches",
    # §34 (9) THE PINCHED RAMP (owner RULINGS 2026-09-14ak/14am): the
    # report record per ramp face whose within-shape LONGITUDINAL cap is
    # LIFTED (``pipeline/publication._lifted_records``).  EVIDENCE — the
    # census reads the LIFT itself off the way tag
    # ``o4_grade_law_cap_lifted``, which ``publication.face_tags`` stamps
    # through this module's ``face_tags`` channel.
    "lifted_caps",
    # §38 (3)/(5) (owner RULINGS 2026-09-13ah/13an): the tile-seam band's
    # own half width, so the census's ``bank_across_seam`` reads "inside
    # the band" from the law the BUILD ran under and never from a
    # constant of its own
    "seam_half_width_m",
    "tunnel_objects",   # RULINGS 2026-09-05k-1: the object corridors (``pipeline/publication.tunnel_objects``)
    # #1028: a slid mouth's own depth (``pipeline/publication.tunnel_mouth_depths``)
    "tunnel_mouth_depths",
    # RULINGS 2026-10-26k: the cuts a pack portal pins (``publication.portal_cuts``)
    "portal_cuts",
    # #2120 R2: the mouths a portal in a cut walls (``publication.cut_portal_mouths``)
    "cut_portal_mouths",
    "taxi_route_pairs",  # RULINGS 2026-09-05ab: taxi within-shape pairs priced over the centreline route (``taxi.taxi_pair_routes``)
    # #1777: {shapeID: side} where a face's census side is not its role's
    "face_sides",
    "face_holes",  # RULINGS 2026-09-05ae(1): each face's holes by shapeID — the oracle's visibility polygon.  Derived by ``write_patch`` from the surface IT WRITES (``face_holes_ll``), never from the planar map (RULINGS 2026-09-13da residual: 782 sub-spacing merges after publication left stale hole rings that minted ``zone_on_pavement`` slivers)
    "design",         # RULINGS 2026-09-08t/v: the design surface's residual per family (replaces ``law_tiers``)
    "design_target",  # RULINGS 2026-09-08t/v: one record per law row the surface missed — the census's ``design_target`` heading
    "pad_relief",  # owner RULINGS 2026-09-11j (spec §11a (2)/(4)): per pad vertex, the metres the terrain stands above the pad's LEVEL — the relief a body's authored feet ask for.  The pad's flatness READER measures on the level plane with these subtracted (``verify/pads.relief_offsets``); without them every relief pad reads as a plane-residual row.
    "eat_rects",  # spec §36 (owner RULINGS 2026-09-13j item 2): one record per ACCEPTED end-around-taxiway rect — end, runway, the regulation value and the vertices it pinned (``pipeline/publication`` off the final constraint set).  The census's ``eat_ceiling`` family prices exactly this list, so a vertex the rect law withdrew is never reported (lockstep)
    # §39 (1)/(2) THE HAIRLINE LAW (owner RULINGS 2026-09-13bk): the
    # FOREIGN constrained water edges the shore weld ran against, as
    # ``[lat1, lon1, lat2, lon2]`` — the population the ``hairline_pair``
    # census prices every emitted ring edge against, so the instrument and
    # the law read one water witness and never two.
    "shore_edges",
    # §37 (11) (7) THE NATURAL SHORE (owner RULINGS 2026-09-27a (7)): the
    # wedges where a natural shore's strip falls at the bank slope, as
    # ``[[[lat, lon], ...], ...]`` rings — the runway-edge tie (verify and
    # census, one core) reads the bank-slope fall inside them.
    "natural_shore",
    # OWNER RULINGS 2026-10-02ag (2) (#100) ROAD CAP GOVERNS: the vertices
    # under a mapped-road ribbon where the runway strip's transverse tie is
    # WITHDRAWN, ``[[lat, lon], ...]`` — the runway-edge tie (verify and
    # census, one core) reads no hit on them
    "road_cap_governs",
    # OWNER RULINGS 2026-10-15j: the end-area lip of non-runway pavement,
    # ``[[lat, lon], ...]`` — the end laws yield there (``constraints.
    # end_lip``); the end-profile and RESA readers (verify and census, one
    # exemption: ``verify.strips.end_exempt_geometry``) read no row on them
    "end_profile_yields",
    # OWNER RULINGS 2026-10-03b (#100) THE ROAD TERRACE'S SECOND WITNESS,
    # REPORT ONLY (no census family reads it): per pack fence / wall line
    # along a bordered ribbon run, the object, the DEM along it, the level
    # the terrace gave the road beside it and their agreement
    # (``pipeline/terrace_witness``)
    "road_terrace_witness",
    # §33 (6) THE OBJECT CUTS (owner RULINGS 2026-09-15e/15g; lane
    # `v2objcut`): per signature-B corridor, the PACK OBJECT'S own wall
    # line as a lat/lon ring and the AUTHORED floor its floor plate
    # states — the witness the ``object_cut_offset`` and
    # ``object_cut_depth`` families price the emitted patch against, so
    # the law and its instrument read ONE reading of the object.
    "object_cuts",
    # #1903: the trench objects' own floors (REPORT ONLY; tools/drawn_check)
    "object_floors",
    # 2120-W3 G1: each retaining wall's footprint (``publication.
    # retaining_walls``; tools/harness/drawn_roads reads no road inside it)
    "retaining_walls",
    # #2065 A3: the free / kept bridge stacks' land ends (``publication.bridge_rows``)
    "free_bridges",
    # #2090 A5: the AGP groups' published datum (``constraints/agp_level.
    # published_groups``; the graded surface's provenance carries the same)
    "agp_groups",
    # §16g (10) (12) (2) (Fable 2026-09-16; RULINGS 2026-09-16b):
    # ``[lat, lon, "minted"|"deleted"]`` per airside node the PAD STAGE
    # added to or removed from the arrangement's airside cells.  The
    # census's ``pad_airside_renode`` family emits one row per entry; the
    # bar is an empty list.
    "pad_airside_renode",
    # flat-pad spec v2 §5a (owner RULINGS 2026-09-30be/30bf): one record per
    # HARD row the pre-solve feasibility LP relaxed — its law, the laws it
    # conflicts with, site, s_i (``DesignReport.hard_conflict``); the
    # census's ``hard_conflict`` family emits one row per entry; the bar is
    # an empty list
    "hard_conflict",
    # jetway-strip spec §2 (6): per strip its level, vertices, clamps
    "jetway_strips",
    # unit-platform spec §3 P21 / §4 (5); spec §56 (3): per unit pad / block
    # its solved plane, datum and frontage record (``released``, ``warned``,
    # ``warning`` — no collar key); per landing its bank; per refused pad the
    # reason (census ``pad_frontage_infeasible`` / ``platform_rim_relief`` /
    # ``platform_refused``)
    "platforms",
    "apron_tier",  # RULINGS 2026-09-06w: the tiered apron law priced (preferred / max / fan) — the oracle's cap for apron rows (``publication.apron_tier``)
    "pad_cluster_mismatch",  # §16g (10) (3) (owner RULINGS 2026-09-14x): the CRITICAL defect set — a pad more than half claimed by two clusters, or a cluster that is more than half of two pads.  "Pads must match building clusters ... exactly"; empty is the bar (``pipeline/publication`` off ``constraints.cluster_pad.pad_cluster_mismatch``)
    "deck_shades",  # issue #14 (``welded-deck-spec.md`` §3, additive, informational): the welded decks the load read (``airport/deck_signature.welded_deck``), each member's pier ratio and DECK verdict, and the shade area that left every cluster outline (``planar/cluster.deck_shades``)
    "pad_refusals",  # §16g (10) (12) (issue #101; owner RULINGS 2026-10-02v (3)): one row per footprint v1's two PORTED pad-admission gates refused — its ref, the gate (`min_tall_base_fill` / `building_evidence`), the measured value, the hull area and the footprint's length/width (which issue #229 reads) — plus the per-gate counts and the fallback half's (``pipeline/publication._pad_refusals``)
    "cluster_pads",  # §30 (4) (owner RULINGS 2026-09-13bj item 1): one record per TERMINAL CLUSTER — its members, the emitted `building` faces its footprint union stands on, the ONE level the solve gave that plane, and the apron vertices the reach targeted (with how many reached it).  The object stage's §16g seats the cluster on this level (``pipeline/publication.cluster_pads``)
    # spec §55 (4) (owner RULINGS 2026-10-04u / 06d): one record per PART of
    # a cut gap piece — ref, kind, area, the piece's level groups, its
    # stations by class and the stations the floors merged
    # (``pipeline/publication.gap_pieces``).  EVIDENCE, not law input;
    # written only by a build that ran the last stage.
    "gap_pieces",
    # spec §63 (3) Rule T (owner RULINGS 2026-10-09j): per pad the
    # groundside cells TOUCHING it in the source geometry and the GAPPED
    # ones with their gap (``pipeline/publication.pad_touch``).  EVIDENCE
    "pad_touch",
    # #2114 round 2 P3: each car lot the car lots' stage held apart from a
    # standing ring as a declared terrace, with both levels
    # (``pipeline/publication.car_lot_terraces``).  EVIDENCE
    "car_lot_terraces",
    # spec §55 (15) rule B: what the last stage USED — ``{"floor_m",
    # "followers"}`` (``pipeline/publication.late_stage``).  LAW INPUT
    # (``check_grade.SIDECAR_LAW_KEYS``): the census prices a pair of two
    # last-stage unknowns at ``cap·d + floor_m``.  Written only by a build
    # that ran the last stage.
    "late_stage",
    # spec §56 (10) R-L (#290, owner RULINGS 2026-10-03e): one record per
    # minted ramp LANDING — ref, its unit's block, the deck, the deck's
    # authored ``y`` there and the solved level
    # (``pipeline/publication._landings``).  EVIDENCE, not law input.
    "landings",
    # #2356 (RULINGS 2026-12-01b): per walled cut edge the foot of the pack's
    # face and the line its rise ends on (``emit/wall_weld.wall_lines``) --
    # LAW INPUT for ``wall_face_step``
    "wall_lines",
)

#: Feature class of a hole ring (v1 vocabulary the census and mesh read).
HOLE_FEATURE = "gap_interior_ring"
#: The structure rim's feature tag (a role-less closed way; the census
#: skips it as it skips the hole rings — ``check_grade.ROLE_LESS_FEATURE_CLASSES``).
RIM_FEATURE = "structure_rim"
#: Feature class of the runway ridge open way.
RIDGE_FEATURE = "crown_spine"
#: THE TERRAIN EDGE (owner RULINGS 2026-09-10b/10c; spec §19.3 C12): the
#: boundary an adjacent-ground ring was ENDED at — a rim road or a crest —
#: as a value-less open way over boundary vertices that already exist (the
#: ``crown_spine`` precedent: its chords are ring edges already, and the
#: mesh's colinear re-dicing folds them).  Role-less, census-skipped: it
#: records where the patch stops and the DEM's own slope takes over.
EDGE_FEATURE = "terrain_edge"
#: Breakline kinds emitted as open ways (the others are ring edges already).
_OPEN_WAY_KINDS = {"runway_profile": RIDGE_FEATURE,
                   "terrain_edge": EDGE_FEATURE}


@_dc.dataclass(frozen=True)
class PatchPaths:
    """Where a patch landed."""

    patch: Path
    sidecar: Path
    graded: Path
    ways: int
    nodes: int
    bytes_patch: int
    bytes_sidecar: int


def _fmt(v: float, dp: int) -> str:
    return f"{v:.{dp}f}"


def _q(v: object) -> str:
    """A single-quoted XML attribute — the v1 census's tag regex reads
    ``k='…' v='…'`` (single quotes) and nothing else."""
    return "'" + escape(str(v), {"'": "&apos;", '"': "&quot;"}) + "'"


def _hole_cover(surface: GradedSurface, law: Law):
    """``(hole ring ids) -> bool`` — is this hole ALREADY CONSTRAINED, so
    that emitting its ring would only duplicate what is there?

    RULINGS 2026-09-14g item 5.  Until 2026-09-14 the test was a ring-EDGE
    superset: the hole was suppressed only when every one of its edges was
    already an edge of some face ring (or of a structure rim).  That FAILS
    OPEN on a hole the inner faces cover by AREA but not edge-for-edge —
    HECA way -10231, hole 1 of ``cross_connector:pav115``, 29.5 m², 1.60 m
    wide, 92.3 % covered by three inner faces, shipped as a constrained
    ring straight across ``service_road:route4`` and two zone strips (the
    owner's item 5, RULINGS 2026-09-14c).

    So the test is by AREA — the faces INSIDE the hole (plus the structure
    RIMS, which are the void faces' own rings and are emitted as their own
    constrained ways) cover at least ``1 - emit.terrace.hole_cover_eps`` of
    it — and a hole NARROWER than ``emit.terrace.strip_min_width_m`` at its
    widest place is refused outright: a hairline ring carries no transition
    and every value it holds is the min-norm solution's (the §41 (4) and
    RULINGS 2026-09-10h arguments, in the emitted frame).

    THE RING-EDGE SUPERSET TEST IS KEPT BESIDE IT, as a second sufficient
    condition, deliberately: measured at HECA, dropping it EMITTED 9 new
    rings of 245,000 m2 (``primary_parallel:dsf:objpav93`` #4/#5/#6 and
    five more, holes 10k-66k m2 whose inner faces cover 72-100 % of them
    and whose edges are ring edges throughout).  Those are a DIFFERENT
    class from the owner's item 5 — the edge test suppressing a partly
    uncovered hole — and this rule was ruled to suppress MORE, never to
    ship more.  So the two tests are OR-ed: whatever was suppressed before
    still is, plus the area-covered and the hairline classes.

    A hole none of the three catches KEEPS its ring: a real void is never
    lost.  Faces with no holes never pay for any of this."""
    if not any(f.holes for f in surface.faces):
        return lambda h, host_id=None: False
    ring_edges: set[tuple[int, int]] = set()

    def _edges(cycle) -> set[tuple[int, int]]:
        n = len(cycle)
        return {(min(cycle[i], cycle[(i + 1) % n]),
                 max(cycle[i], cycle[(i + 1) % n])) for i in range(n)}
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from shapely.strtree import STRtree
    from .graded import RIM_KIND

    eps = float(law.tables.emit.terrace.hole_cover_eps)
    width_min = float(law.tables.emit.terrace.strip_min_width_m)
    my, mx = _local_metres(surface.origin)
    xy = {v.id: (v.ll[1] * mx, v.ll[0] * my) for v in surface.vertices}

    def poly(ids) -> "Polygon | None":
        pts = [xy[i] for i in ids if i in xy]
        if len(pts) < 3:
            return None
        try:
            p = Polygon(pts)
            if not p.is_valid:
                p = p.buffer(0)
        except Exception:                                  # pragma: no cover
            return None
        return None if (p.is_empty or p.geom_type != "Polygon"
                        or p.area <= 0.0) else p

    inners: list = []
    for f in surface.faces:
        ring_edges.update(_edges(f.ring))
        p = poly(f.ring)
        if p is not None:
            inners.append((f.id, p))
    for b in surface.breaklines:
        if b.kind != RIM_KIND or len(b.vertices) < 3:
            continue
        # the rim IS a void face's exterior, emitted as its own constrained
        # ring: a pavement hole it fills is covered (the pre-2026-09-14 edge
        # test carried this case and the area test must carry it too)
        run = (b.vertices[:-1] if b.vertices[0] == b.vertices[-1]
               else b.vertices)
        ring_edges.update(_edges(run))
        p = poly(run)
        if p is not None:
            inners.append((None, p))
    tree = STRtree([p for _i, p in inners]) if inners else None

    def covered(h, host_id=None) -> bool:
        if _edges(h) <= ring_edges:
            return True                  # every edge already constrained
        hp = poly(h)
        if hp is None:
            return True                  # degenerate: no ring to emit
        if 2.0 * float(shapely.maximum_inscribed_circle(hp, 0.01).length) \
                < width_min:
            return True                  # the hairline class
        if tree is None:
            return False
        inside = []
        for j in tree.query(hp):
            fid, p = inners[int(j)]
            # a face is INSIDE the hole, never the host whose hole it is:
            # the host's own ring polygon (its holes filled) contains the
            # hole entirely, so an overlap test alone would call every
            # hole of a thin host covered by its host
            if fid is not None and fid == host_id:
                continue
            if p.area > hp.area * 1.001:
                continue
            try:
                if hp.contains(p.representative_point()):
                    inside.append(p)
            except Exception:                              # pragma: no cover
                continue
        if not inside:
            return False
        try:
            return unary_union(inside).intersection(hp).area >= (1.0 - eps) * hp.area
        except Exception:                                  # pragma: no cover
            return False

    return covered


#: The ``.osm`` document's first line.
XML_DECL = "<?xml version='1.0' encoding='UTF-8'?>"


def root_attrs(surface: GradedSurface) -> dict[str, str]:
    """The ``<osm>`` root's own attributes (a header is applied over them)."""
    return {"version": "0.6", "upload": "false",
            "generator": "auto_patch_v2", "o4_engine": "auto_patch_v2/M2",
            "o4_ruleset": surface.ruleset, "o4_icao": surface.icao}


def patch_text(attrs: _t.Mapping[str, str], header: _t.Mapping[str, str] | None,
               body: str) -> str:
    """THE HEADER SPLIT (v2-stage-cache spec §4b.6): the document is the XML
    declaration, the ``<osm>`` root carrying ``attrs`` with ``header``
    applied over them, and the BODY — every line after the root tag, the
    part ``rebake_screen.patch_body_sha256`` hashes."""
    full = dict(attrs)
    full.update(header or {})
    root = "<osm " + " ".join(f"{k}={_q(v)}" for k, v in full.items()) + ">"
    return f"{XML_DECL}\n{root}\n{body}"


def render_patch(surface: GradedSurface, law: Law,
                 header: _t.Mapping[str, str] | None = None,
                 face_tags: _t.Mapping[int, _t.Mapping[str, str]] | None = None
                 ) -> tuple[str, int, int]:
    """``(text, ways, nodes)`` — the ``.osm`` document.  ``face_tags``:
    extra way tags per face id (``o4_grade_law_cap`` on a road bound to a
    stricter contiguous class)."""
    body, n_ways, n_nodes = render_patch_body(surface, law, face_tags)
    return patch_text(root_attrs(surface), header, body), n_ways, n_nodes


def render_patch_body(surface: GradedSurface, law: Law,
                      face_tags: _t.Mapping[int, _t.Mapping[str, str]] | None = None
                      ) -> tuple[str, int, int]:
    """``(body, ways, nodes)`` — :func:`render_patch` without its first two
    lines (no header reaches the body)."""
    dp = surface.identity_dp
    zdp = z_decimals(law)
    reg = law.tables.precedence.roles
    # NODES ARE WRITTEN FOR THE WAYS THAT NAME THEM (lane ``othhjunction``,
    # issue #15).  A vertex no emitted way references — the ring of a hole
    # ``hole_cover`` suppressed (covered, or a hairline), an unemitted
    # breakline kind — used to ship as a free-standing node: the mesh
    # never reads it (``include_patches`` walks ways only), and in JOSM it
    # is the owner's "clouds of detached nodes at slightly different
    # elevations" (OTHH 2026-09-18 08:10 patch: 209 such nodes in 16
    # clusters, every one on a suppressed hole of a graded_strip or
    # building face, 4 cm median / 0.37 m max off the nearest way vertex).
    # The ways are rendered first, then only their nodes, in vertex order.
    nid_of: dict[int, int] = {v.id: -(v.id + 1) for v in surface.vertices}
    named: set[int] = set()
    lines: list[str] = []
    wid = -10000
    n_ways = 0

    def way(ids: _t.Sequence[int], tags: list[tuple[str, str]], closed: bool) -> None:
        nonlocal wid, n_ways
        wid -= 1
        n_ways += 1
        lines.append(f"  <way id='{wid}' action='modify' visible='true'>")
        seq = list(ids) + ([ids[0]] if closed else [])
        named.update(seq)
        for v in seq:
            lines.append(f"    <nd ref='{nid_of[v]}' />")
        for k, val in tags:
            lines.append(f"    <tag k={_q(k)} v={_q(val)} />")
        lines.append("  </way>")

    from .graded import RIM_KIND
    hole_cover = _hole_cover(surface, law)

    for f in surface.faces:
        spec = reg.get(f.role)
        extra = dict((face_tags or {}).get(f.id) or {})
        role = f.role
        if spec is not None and spec.oracle_role is not None:
            # THE ORACLE ALIAS (precedence.toml ``oracle_role``): the v1
            # census reads ``role`` from its own register, so an aliased
            # role is written under the name it judges, ``class`` names
            # the v2 role, and ``o4_grade_law_cap`` carries the v2 cap —
            # which the census composes as a MINIMUM with the alias's
            # cap, so it prices exactly the v2 table.
            role = spec.oracle_role
            extra["class"] = f.role
            rc = role_cap(law, f.role, f.code_number, f.code_letter)
            # THE ORACLE'S OWN CAP (``oracle_cap``, RULINGS 2026-09-08u (2)):
            # a structure ramp is priced in the PAIR frame at the ramp law's
            # ceiling, not at its face's longitudinal cap — the oracle reads
            # a 2.5 m-wide ramp's ring diagonals, which the face law does
            # not bound (measured: 181 lawful OTHH wall-corridor rows at
            # 8.2 % against the service_road alias's 8 %).  v2 verify keeps
            # the face cap and stays the stricter instrument.
            longitudinal = spec.oracle_cap if spec.oracle_cap is not None else \
                (None if rc is None else rc.longitudinal)
            if longitudinal is not None:
                prior = extra.get("o4_grade_law_cap")
                cap = longitudinal if prior is None else min(longitudinal, float(prior))
                extra["o4_grade_law_cap"] = f"{cap:g}"
            if spec.oracle_law is not None:
                # THE ORACLE'S LAW OVERRIDE (``oracle_law``): the v1 census
                # prices ``o4_grade_law=<law>`` at ROLE_GRADE_LIMITS[<law>]
                # composed with the cap tag — a door ramp under tunnel_ramp
                # reads service_road's 8 % (spec othh-terminal-ramps §4)
                extra["o4_grade_law"] = spec.oracle_law
        tags = [("aeroway", spec.aeroway if spec else "apron"),
                ("ref", f.ref), ("role", role), ("shapeID", str(f.id))]
        if f.code_letter:
            tags.append(("code_letter", f.code_letter))
        if f.code_number is not None:
            tags.append(("code_number", str(f.code_number)))
        if f.role == "runway":
            tags.append(("o4_single_poly", "1"))
        for k, val in sorted(extra.items()):
            tags.append((k, val))
        way(f.ring, tags, True)
        for h in f.holes:
            if hole_cover(h, f.id):
                continue     # covered, or a hairline that can carry nothing
            way(h, [("o4_feature", HOLE_FEATURE), ("shapeID", str(f.id))], True)
    for b in surface.breaklines:
        if b.kind == RIM_KIND and len(b.vertices) >= 3:
            # the rim: closed where the run is the whole ring (the first
            # vertex repeated), an open constrained chain where a tile
            # piece holds only part of it
            closed = b.vertices[0] == b.vertices[-1]
            way(b.vertices[:-1] if closed else b.vertices,
                [("o4_feature", RIM_FEATURE), ("ref", b.ref.split("@")[0])], closed)
            continue
        feat = _OPEN_WAY_KINDS.get(b.kind)
        if feat is None or len(b.vertices) < 2:
            continue
        way(b.vertices, [("o4_feature", feat), ("ref", b.ref)], False)
    lines.append("</osm>")
    nodes: list[str] = []
    for v in surface.vertices:
        if v.id not in named:
            continue
        nodes.append(f"  <node id='{nid_of[v.id]}' action='modify' visible='true' "
                     f"lat='{_fmt(v.ll[0], dp)}' lon='{_fmt(v.ll[1], dp)}'>")
        nodes.append(f"    <tag k='alt_abs' v='{_fmt(v.z, zdp)}' />")
        nodes.append("  </node>")
    n_nodes = len(nodes) // 3
    return "".join(f"{ln}\n" for ln in nodes + lines), n_ways, n_nodes


#: §39 (1) THE HAIRLINE LAW — the shore weld's report.
@_dc.dataclass
class WeldReport:
    """What :func:`weld_to_shore` did (one line in the build log)."""

    shore_edges: int = 0
    candidates: int = 0
    snapped: int = 0
    dropped: int = 0
    projected: int = 0
    stranded: int = 0
    merged: int = 0
    #: sub-spacing merges REFUSED because they would fold a ring (#1275)
    fold_refused: int = 0
    #: weld snaps / projections / drops REFUSED: they would fold a ring (#1606)
    weld_refused: int = 0
    worst_mm_before: float = 0.0
    worst_at: tuple[float, float] | None = None

    def line(self, icao: str) -> str:
        at = "" if self.worst_at is None else \
            f" (worst {self.worst_mm_before:.4f} mm at " \
            f"{self.worst_at[0]:.7f},{self.worst_at[1]:.7f})"
        return (f"[{icao}] shore weld (§39 (1)): {self.shore_edges} foreign water "
                f"edges, {self.candidates} vertices inside the spacing — "
                f"{self.snapped} snapped onto a water vertex, {self.dropped} "
                f"dropped off the shore line, {self.projected} projected onto "
                f"it, {self.stranded} left beside it ({self.weld_refused} of them "
                f"refused: the move would fold a ring, #1606); {self.merged} "
                f"sub-spacing segment(s) merged, {self.fold_refused} refused "
                f"(the merge would fold a ring, #1275)"
                + at)


def _local_metres(origin: LL_T) -> tuple[float, float]:
    """``(m per deg lat, m per deg lon)`` at ``origin`` — the LINEAR frame
    the mesh itself reasons in (``O4_Vector_Utils.scalx``: tile-relative
    degrees with the longitude axis scaled by ``cos(lat)``).  §39's whole
    point is that a straight line HERE is a straight line in the ``.poly``
    the mesh writes; a straight line in the tmerc metres frame is NOT."""
    lat0 = float(origin[0])
    return (_M_PER_DEG_LAT,
            _M_PER_DEG_LAT * max(math.cos(math.radians(lat0)), 1.0e-6))


def _planar_xy(surface: GradedSurface) -> dict[int, tuple[float, float]]:
    """Every vertex of ``surface`` in THE PLANAR MAP'S METRES (issue
    #1278): the transverse-Mercator :class:`model.frame.Frame` centred on
    the surface's origin, the frame the 0.5 m identity lattice is noded
    in.  One vectorised projection call."""
    import numpy as _np
    from pyproj import Transformer  # local: geodesy stays in the producers

    from ..model.frame import Frame
    crs = Frame("", (float(surface.origin[0]), float(surface.origin[1])),
                int(surface.identity_dp)).crs
    t = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    ids = [v.id for v in surface.vertices]
    a = _np.asarray([v.ll for v in surface.vertices], dtype=float)
    xs, ys = t.transform(a[:, 1], a[:, 0])
    return {i: (float(x), float(y)) for i, x, y in zip(ids, xs, ys,
                                                        strict=True)}


def shore_edges_of(dem, surface: GradedSurface, pad_m: float = 5.0,
                   seawall: bool = True) -> list[tuple[LL_T, LL_T]]:
    """§39 (i) THE ONE WITNESS (owner RULINGS 2026-09-13cg): the FOREIGN
    constrained edges THE MESH WILL CONSTRAIN near this patch, in lat/lon.

    Round 1 read ``dem.water(...)`` — ``TileWater``, whose sea limb is
    :func:`sea_area_from_coastline`'s POLYGONISATION.  That is the right
    witness for "is this vertex wet" and the wrong one for a hairline: the
    mesh constrains ``include_sea``'s raw coastline LINES instead, and the
    two differ by micrometres.  VMMC measured the cost — a ``bank_foot``
    vertex left 0.0025 mm from the SEA line, slenderness 4,004,066, box A's
    slivers 137,718 -> 296,037 (13cg).  So the sea and inland limbs now come
    from ``O4_Vector_Map.cached_constrained_shore`` through
    ``dem.shore(...)``: ONE derivation, shared with the mesh, cache-only.

    THE SEAWALL LIMB joins them (``seawall=True``): ``insert_seawalls``
    writes a ``SEAWALL_MARKER`` breakline 0.5 m outside the patch coverage
    wherever it meets water (``O4_Vector_Map.seawall_breaklines``), and six
    VMMC bank stations sat 481-501 mm from it — astride the identity bar,
    invisible to a weld that could not see the wall.  It is derived here
    from the SAME function, over this surface's own face union.

    Only edges within ``pad_m`` of the surface's bounding box are
    returned: nothing further out can be inside the identity spacing.
    ``dem`` without the accessor falls back to ``dem.water(...)``'s
    polygons, which is what a pre-13cg caller had.
    """
    lats = [v.ll[0] for v in surface.vertices]
    lons = [v.ll[1] for v in surface.vertices]
    if not lats:
        return []
    mlat, mlon = _local_metres(surface.origin)
    dla, dlo = pad_m / mlat, pad_m / mlon
    la0, la1 = min(lats) - dla, max(lats) + dla
    lo0, lo1 = min(lons) - dlo, max(lons) + dlo
    tiles = sorted({(int(math.floor(la)), int(math.floor(lo)))
                    for la, lo in zip(lats, lons)})
    chains: list[list[LL_T]] = []
    shore_fn = getattr(dem, "shore", None)
    water_fn = getattr(dem, "water", None)
    for (tla, tlo) in tiles:
        if callable(shore_fn):
            try:
                lines = shore_fn(tla, tlo)
            except Exception:                            # pragma: no cover
                lines = []
            for coords in lines or ():
                chains.append([(float(c[1]) + tla, float(c[0]) + tlo)
                               for c in coords])
            if lines:
                continue
        if not callable(water_fn):
            continue
        try:
            w = water_fn(tla, tlo)
        except Exception:                                # pragma: no cover
            w = None
        for poly in (getattr(w, "polys", None) or ()):
            for ring in [poly.exterior, *poly.interiors]:
                chains.append([(c[1] + w.lat, c[0] + w.lon)
                               for c in ring.coords])
    if seawall:
        chains.extend(_seawall_chains(surface, chains, tiles))
    out: list[tuple[LL_T, LL_T]] = []
    seen: set[tuple[LL_T, LL_T]] = set()
    for chain in chains:
        for i in range(len(chain) - 1):
            a, b = chain[i], chain[i + 1]
            if a == b:
                continue
            if max(a[0], b[0]) < la0 or min(a[0], b[0]) > la1:
                continue
            if max(a[1], b[1]) < lo0 or min(a[1], b[1]) > lo1:
                continue
            key = (a, b) if a <= b else (b, a)
            if key in seen:
                continue
            seen.add(key)
            out.append((a, b))
    return out


def _seawall_chains(surface: GradedSurface, water_chains: list[list[LL_T]],
                    tiles: list[tuple[int, int]]) -> list[list[LL_T]]:
    """THE SEAWALL LIMB (§39 (i)): ``O4_Vector_Map.seawall_breaklines``
    over this surface's own face union, so the wall the mesh will insert
    is a foreign edge the weld can see.  ``insert_seawalls`` runs the same
    function on ``include_patches``' role-scoped union; the full face union
    used here is its documented superset (``seawall_admission_area``'s own
    fallback), which can only place the wall FURTHER out — never nearer,
    so no station is left astride the bar by this approximation.  Any
    failure returns nothing: the wall is a refinement of a refinement."""
    try:
        from shapely.geometry import MultiLineString, Polygon
        from shapely.ops import unary_union
        import O4_Vector_Map as VMAP
    except Exception:                                    # pragma: no cover
        return []
    if not tiles or not water_chains:
        return []
    tla, tlo = tiles[0]
    vs = {v.id: v for v in surface.vertices}
    faces = []
    for f in surface.faces:
        pts = [(vs[i].ll[1] - tlo, vs[i].ll[0] - tla) for i in f.ring
               if i in vs]
        if len(pts) >= 3:
            try:
                poly = Polygon(pts)
                if poly.is_valid and not poly.is_empty:
                    faces.append(poly)
            except Exception:                            # pragma: no cover
                continue
    if not faces:
        return []
    water_lines = []
    for chain in water_chains:
        if len(chain) >= 2:
            water_lines.append([(lo - tlo, la - tla) for la, lo in chain])
    try:
        coverage = unary_union(faces)
        water_area = MultiLineString(water_lines).buffer(0.0)
        if water_area.is_empty:
            water_area = MultiLineString(water_lines)
        walls = VMAP.seawall_breaklines(coverage, water_area, tla)
    except Exception:                                    # pragma: no cover
        return []
    return [[(float(c[1]) + tla, float(c[0]) + tlo) for c in coords]
            for coords in (walls or ()) if len(coords) >= 2]


def _seg_reading(p: tuple[float, float], a: tuple[float, float],
                 b: tuple[float, float]) -> tuple[float, float]:
    """``(distance, parameter)`` of ``p`` against segment ``a→b``, planar."""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L <= 0.0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy)), t


def weld_to_shore(surface: GradedSurface, law: Law,
                  edges: _t.Sequence[tuple[LL_T, LL_T]],
                  report: "WeldReport | None" = None) -> GradedSurface:
    """§39 (1) NO EDGE BESIDE ANOTHER — the SHORE WELD, at the one site
    every emitted ring passes through.

    THE DEFECT IT REMOVES (owner RULINGS 2026-09-13bk; measured here at
    LEMD 40.4762773, −3.5456742, on the bank pass since deleted by RULINGS
    2026-10-04c (3)): the bank foot ring followed the water line because
    the bank pass cut the banked region BY the water, so its vertices WERE
    the water polygon's — but the ring was then chord-split at the pass's
    chord cap in the FRAME (tmerc metres), while the mesh constrains the
    water edge as a straight segment in tile-relative DEGREES.  Any ring
    that runs along a shore and is chord-split in the frame is the same
    class.  A straight line in one frame is not a straight line in the
    other: over a 74.5 m water edge the two separate by 0.0676 mm in the
    middle while sharing both endpoints exactly.  Triangle4XP must recover
    both segments and fills that hairline wedge with a Steiner cascade —
    2,301,676 triangles under 0.1 m² and a tile X-Plane would not load.

    THE LAW, in order, for every emitted vertex within
    ``emit.identity.min_distinct_spacing_m`` of a foreign edge:

    * within the spacing of one of that edge's OWN VERTICES → SNAPPED onto
      it exactly (the 11-dp identity join then makes them ONE node: water
      is a datum and already carries the vertex);
    * otherwise standing in the INTERIOR of the edge, with both of its
      neighbours on the shore too → DROPPED: it is a chord split of a line
      the water already constrains, and the segment it split survives as
      the water's own.  Only a vertex belonging to exactly ONE emitted
      sequence is dropped — a shared vertex would leave a T-junction.
    * otherwise → left where it is and COUNTED as ``stranded``, so a
      genuine near-parallel run is reported rather than silently moved
      half a metre.  The ``hairline_pair`` census and the mesh pre-flight
      price exactly what is left.
    """
    rep = report if report is not None else WeldReport()
    rep.shore_edges = len(edges)
    if not edges or not surface.vertices:
        return surface
    spacing = float(law.tables.emit.identity.min_distinct_spacing_m)
    dp = int(surface.identity_dp)
    mlat, mlon = _local_metres(surface.origin)
    la0, lo0 = float(surface.origin[0]), float(surface.origin[1])

    def xy(ll: _t.Sequence[float]) -> tuple[float, float]:
        return ((float(ll[1]) - lo0) * mlon, (float(ll[0]) - la0) * mlat)

    segs = [(xy(a), xy(b), a, b) for a, b in edges]
    # the foreign VERTICES, keyed at the identity precision
    fverts: dict[tuple[float, float], LL_T] = {}
    for _, _, a, b in segs:
        for q in (a, b):
            fverts.setdefault((round(q[0], dp), round(q[1], dp)), q)
    fxy = [xy(q) for q in fverts.values()]
    fll = list(fverts.values())

    from scipy.spatial import cKDTree
    vtree = cKDTree(fxy) if fxy else None
    # a coarse cell index over the segments: spacing is 0.5 m, cells 8 m
    CELL = 8.0
    grid: dict[tuple[int, int], list[int]] = {}
    for i, (p, q, _, _) in enumerate(segs):
        for cx in range(int(min(p[0], q[0]) // CELL), int(max(p[0], q[0]) // CELL) + 1):
            for cy in range(int(min(p[1], q[1]) // CELL), int(max(p[1], q[1]) // CELL) + 1):
                grid.setdefault((cx, cy), []).append(i)

    new_ll: dict[int, LL_T] = {}
    snapped: set[int] = set()
    on_shore: set[int] = set()          # within the spacing of a foreign edge
    interior: set[int] = set()          # ... of its INTERIOR, not its vertices
    nearest_seg: dict[int, int] = {}    # ... and WHICH edge, for the projection
    for v in surface.vertices:
        p = xy(v.ll)
        cx, cy = int(p[0] // CELL), int(p[1] // CELL)
        cand: set[int] = set()
        for ax in (cx - 1, cx, cx + 1):
            for ay in (cy - 1, cy, cy + 1):
                cand.update(grid.get((ax, ay), ()))
        if not cand:
            continue
        best = min((_seg_reading(p, segs[i][0], segs[i][1])[0], i) for i in cand)
        if best[0] > spacing:
            continue
        rep.candidates += 1
        on_shore.add(v.id)
        if best[0] * 1000.0 > rep.worst_mm_before:
            rep.worst_mm_before = best[0] * 1000.0
            rep.worst_at = (float(v.ll[0]), float(v.ll[1]))
        d_vert, j = (vtree.query(p) if vtree is not None else (1.0e9, -1))
        if d_vert <= spacing:
            q = fll[int(j)]
            if (round(v.ll[0], dp), round(v.ll[1], dp)) != (round(q[0], dp), round(q[1], dp)):
                new_ll[v.id] = (float(q[0]), float(q[1]))
                snapped.add(v.id)
                rep.snapped += 1
            continue
        interior.add(v.id)
        nearest_seg[v.id] = best[1]

    if not on_shore:
        return surface

    # how many emitted sequences each vertex belongs to: a vertex two rings
    # share cannot be dropped from one of them (a T-junction is the same
    # class of defect one dimension down)
    seqs: list[tuple[str, int, list[int]]] = []
    for f in surface.faces:
        seqs.append(("ring", f.id, list(f.ring)))
        for hi, h in enumerate(f.holes):
            seqs.append((f"hole{hi}", f.id, list(h)))
    for b in surface.breaklines:
        seqs.append(("break", b.id, list(b.vertices)))
    degree: dict[int, int] = {}
    for _, _, ids in seqs:
        for i in set(ids):
            degree[i] = degree.get(i, 0) + 1

    def prune(ids: list[int], closed: bool) -> list[int]:
        n = len(ids)
        if n < (4 if closed else 3):
            return ids
        out: list[int] = []
        for k, i in enumerate(ids):
            if i in interior and degree.get(i, 0) == 1:
                prv = ids[k - 1] if (closed or k > 0) else None
                nxt = ids[(k + 1) % n] if (closed or k + 1 < n) else None
                if prv in on_shore and nxt in on_shore:
                    rep.dropped += 1
                    continue
            out.append(i)
        if len(out) < (3 if closed else 2):
            return ids
        return out

    dropped_from: dict[tuple[str, int], list[int]] = {}
    for what, oid, ids in seqs:
        closed = what != "break"
        kept = prune(ids, closed)
        if len(kept) != len(ids):
            dropped_from[(what, oid)] = kept
    rep.stranded = sum(1 for i in interior
                       if any(i in ids for _, _, ids in seqs))
    # a dropped vertex is still counted stranded above only if it survived;
    # recompute against what the prune kept
    kept_any: set[int] = set()
    for what, oid, ids in seqs:
        kept_any.update(dropped_from.get((what, oid), ids))
    stranded = interior & kept_any
    # THE THIRD BRANCH (owner RULINGS 2026-09-13bt (5') / 13cg (i)): a
    # vertex that could be neither snapped onto a foreign vertex nor
    # dropped is PROJECTED ONTO the foreign edge and adopted as a point of
    # it.  It lands ON the line the mesh constrains, so the mesher splits
    # that segment there and no wedge exists — where standing 0.48 m
    # BESIDE it (VMMC's six seawall-adjacent stations, 481-501 mm) leaves
    # exactly the pair §39 forbids.  The projection is taken in the
    # emitted DEGREE frame, which is the frame the ``.poly`` is straight
    # in: taking it in the tmerc metres frame is the LEMD defect itself.
    vll = {v.id: v.ll for v in surface.vertices}
    for i in sorted(stranded):
        k = nearest_seg.get(i)
        if k is None:
            continue
        (ax, ay), (bx, by), a_ll, b_ll = segs[k]
        px, py = xy(vll[i])
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        if L <= 0.0:
            continue
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
        new_ll[i] = (a_ll[0] + (b_ll[0] - a_ll[0]) * t,
                     a_ll[1] + (b_ll[1] - a_ll[1]) * t)
        rep.projected += 1
    rep.stranded = len(stranded) - rep.projected
    _refuse_weld_folds(seqs, dropped_from, new_ll, vll, snapped, rep,
                       lambda i: survivor_key(vll[i], dp))

    if not new_ll and not dropped_from:
        return surface

    faces = []
    for f in surface.faces:
        ring = tuple(dropped_from.get(("ring", f.id), list(f.ring)))
        holes = tuple(tuple(dropped_from.get((f"hole{hi}", f.id), list(h)))
                      for hi, h in enumerate(f.holes))
        faces.append(_dc.replace(f, ring=ring, holes=holes)
                     if ring != f.ring or holes != f.holes else f)
    breaks = []
    for b in surface.breaklines:
        run = dropped_from.get(("break", b.id))
        breaks.append(_dc.replace(b, vertices=tuple(run)) if run is not None else b)
    live = {i for f in faces for i in f.ring} | \
        {i for f in faces for h in f.holes for i in h} | \
        {i for b in breaks for i in b.vertices}
    verts = tuple(_dc.replace(v, ll=new_ll[v.id]) if v.id in new_ll else v
                  for v in surface.vertices if v.id in live)
    return _dc.replace(surface, vertices=verts, faces=tuple(faces),
                       breaklines=tuple(breaks))


def _refuse_weld_folds(seqs, dropped_from: dict, new_ll: dict, vll, snapped: set,
                       rep: WeldReport, key) -> None:
    """A WELD MOVE NEVER FOLDS A RING (issue #1606): every snap, projection
    or drop that turns a simple emitted ring into one the mesh drops is
    reverted (:func:`ring_fold.refuse_moves_that_fold`) — the vertex stays
    where the planar map put it and is counted ``stranded``, as a vertex
    the weld could not place is.  ``dropped_from`` and ``new_ll`` are
    edited in place."""
    rings = {(w, o): ids for w, o, ids in seqs if w != "break"}
    drops = {k: set(rings[k]) - set(kept) for k, kept in dropped_from.items()
             if k in rings}
    was_moved = set(new_ll)
    reverted = refuse_moves_that_fold(rings, drops, new_ll, vll, key)
    if not reverted:
        return
    for k, gone in drops.items():
        kept = [i for i in rings[k] if i not in gone]
        if len(kept) == len(rings[k]):
            dropped_from.pop(k, None)
        else:
            dropped_from[k] = kept
    for i in reverted:
        if i in snapped:
            rep.snapped -= 1
        elif i in was_moved:
            rep.projected -= 1
        else:
            rep.dropped -= 1
    rep.weld_refused += len(reverted)
    rep.stranded += len(reverted)


#: §39 (iii) / issue #199: the ORDER the sub-spacing merge picks a
#: survivor in — ascending :func:`survivor_key`, so the survivor of a
#: merged component is its MINIMUM.  Named because the twins assert the
#: direction, not a spelling of it.
SURVIVOR_IS_MINIMUM = True


def survivor_key(ll: _t.Sequence[float], identity_dp: int) -> tuple[float, float]:
    """THE SUB-SPACING SURVIVOR KEY (issue #199): a total order on vertices
    that reads NOTHING but the vertex's own canonical identity coordinate.

    ``merge_sub_spacing`` keeps the member of a merged component whose key
    is LOWEST (:data:`SURVIVOR_IS_MINIMUM`).  Three properties, each one a
    thing the old ``(degree, -id)`` rule did not have:

    * PAIR-LOCAL — the key of a vertex is its own ``ll`` rounded to the
      identity the patch is written at (``GradedSurface.identity_dp``, the
      11-dp ``emit.identity.coordinate_dp`` join).  Adding, removing or
      renumbering a vertex ANYWHERE else cannot move it, which is exactly
      the #199 defect: both of the old terms could.
    * ORDER-INDEPENDENT — a total order makes the union-find's survivor the
      component's minimum whatever order the sequence walk visits its
      edges in, because ``min`` is associative.  ``(degree, -id)`` is a
      total order too, so this is not new; it is what keeps the merge
      replay-stable once the key is local.
    * AT THE IDENTITY — the key rounds to ``identity_dp`` because that is
      where two coordinates ARE one coordinate.  Comparing unrounded
      floats would let a sub-micrometre difference below the written
      identity decide the survivor.

    THE COST, REPORTED (issue #199, not decided here): the old rule's
    FIRST term preferred the vertex more emitted sequences share, so a
    junction kept its coordinate and only a leaf moved.  A pair-local key
    cannot see a degree, so where a junction is the higher-keyed member of
    a sub-spacing pair its coordinate now moves — by less than
    ``emit.identity.min_distinct_spacing_m`` (0.5 m), the band inside
    which the law says the two were never distinct vertices.  No ring
    tears either way: the merge remaps the dropped vertex in EVERY
    sequence that carries it, so the rings that meet at a junction still
    meet, at the survivor.
    """
    return (round(float(ll[0]), identity_dp), round(float(ll[1]), identity_dp))


def _fold_culprits(ids: _t.Sequence[int], remap: _t.Mapping[int, int],
                   pxy: _t.Mapping[int, tuple[float, float]],
                   key: _t.Callable[[int], tuple[float, float]]) -> set[int]:
    """The merges (by survivor) to refuse for one ring the remap folds: the
    FIRST merge, in :func:`survivor_key` order (pair-local, #199), whose
    refusal alone leaves the ring simple — or, when no single one does,
    every merge the ring carries (#1275)."""
    sub = {i: remap[i] for i in ids}
    cand = sorted({u for i, u in sub.items() if u != i}, key=key)
    for t in cand:
        trial = {i: (i if u == t else u) for i, u in sub.items()}
        if not folded([ids], trial, pxy):
            return {t}
    return set(cand)


def merge_sub_spacing(surface: GradedSurface, law: Law,
                      report: "WeldReport | None" = None) -> GradedSurface:
    """§39 (iii) THE IDENTITY JOIN MERGES, IT NEVER WRITES, A SUB-SPACING
    SEGMENT (owner RULINGS 2026-09-13cg (iii)).

    ``emit.identity.min_distinct_spacing_m`` says two DISTINCT vertices are
    never closer than 0.5 m, and the emitter was writing them anyway:
    measured on the round-1 arms, LEMD 932 constrained segments under the
    spacing, KCLT 1,635, VMMC 1,631, the shortest **5.6 micrometres** at
    35.2153165, -80.9285365.  Every one is a segment Triangle4XP must
    recover and cascades off — KCLT's 2.7913 mm water sliver carried
    481,602 triangles under 0.1 m^2 (13bu) — and every one is the law's own
    identity join not having been applied.

    THE MERGE, at the one site the ring writer is: two vertices adjacent in
    an emitted sequence and closer than the spacing are ONE vertex.  The
    SURVIVOR keeps its coordinate and nothing moves, and WHICH of the two
    survives is a property OF THE PAIR AND NOTHING ELSE
    (:func:`survivor_key`, issue #199).

    THE OLD RULE READ THE WHOLE ARRANGEMENT (issue #199; RULINGS
    2026-10-02k mechanism 3): seniority was ``(sequences sharing the
    vertex, then the lower id)``, and BOTH terms move when an unrelated
    part of the layout changes — a plateau cut adds faces, so degrees
    shift, and vertex ids renumber.  So the emitted node set FLIPPED
    between the two members of a pair that both exist in the planar map of
    every arm: 4 such pairs measured at HECA against sw1003, among them
    the "building9 vertex moved 0.5 m, unattributed" of #150, which is why
    the A9 bar (0 added / 0 removed airside nodes outside the plateau
    rings) could not read 0 on an emitted patch.

    A ring that would fall below three vertices keeps them all: a triangle
    is the smallest thing the mesh can constrain, and collapsing it would
    delete a face.

    Runs AFTER :func:`weld_to_shore`, whose projection can itself bring two
    vertices together on the shore line.

    THE SPACING IS PLANAR METRES (issue #1278, owner RULINGS 2026-10-23a):
    a pair's distance is read in the airport's own transverse-Mercator
    frame (:func:`_planar_xy`), the frame whose 0.5 m lattice the planar
    map is noded on, never the cos(lat)-scaled lat/lon frame of
    :func:`_local_metres`.  The two differ by ~0.3 %, and in the old frame
    two EXACT one-cell lattice neighbours read 0.4985 m and merged: 1,067
    of KMCI's 1,104 merges.  A pair at the spacing to within the
    identity's own rounding (:func:`model.frame.identity_slack_m`) IS at
    the spacing, and stays.
    The fold check below keeps the mesh's linear frame: it asks whether a
    ring crosses itself in the ``.poly``, not how far apart two vertices
    are.
    """
    rep = report if report is not None else WeldReport()
    spacing = float(law.tables.emit.identity.min_distinct_spacing_m)
    if spacing <= 0.0 or not surface.vertices:
        return surface
    from ..model.frame import identity_slack_m
    spacing -= identity_slack_m(int(surface.identity_dp))
    mlat, mlon = _local_metres(surface.origin)
    la0, lo0 = float(surface.origin[0]), float(surface.origin[1])
    vll = {v.id: v.ll for v in surface.vertices}

    def xy(ll: _t.Sequence[float]) -> tuple[float, float]:
        return ((float(ll[1]) - lo0) * mlon, (float(ll[0]) - la0) * mlat)

    seqs: list[tuple[str, int, list[int], bool]] = []
    for f in surface.faces:
        seqs.append(("ring", f.id, list(f.ring), True))
        for hi, h in enumerate(f.holes):
            seqs.append((f"hole{hi}", f.id, list(h), True))
    for b in surface.breaklines:
        seqs.append(("break", b.id, list(b.vertices), False))
    # §39 (iii) THE SURVIVOR IS THE PAIR'S OWN (issue #199): the key is
    # the vertex's CANONICAL IDENTITY COORDINATE and nothing else — no
    # degree table (it reads the face set) and no vertex id (it renumbers).
    dp = int(surface.identity_dp)

    def key(i: int) -> tuple[float, float]:
        return survivor_key(vll[i], dp)

    parent: dict[int, int] = {}

    def find(x: int) -> int:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    pxy = {i: xy(ll) for i, ll in vll.items()}
    mxy = _planar_xy(surface)
    members: dict[int, list[int]] = {}
    for _w, _o, ids, closed in seqs:
        n = len(ids)
        if n < 2:
            continue
        span = n if closed else n - 1
        for k in range(span):
            a, b = find(ids[k]), find(ids[(k + 1) % n])
            if a == b:
                continue
            pa, pb = mxy[a], mxy[b]
            if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) >= spacing:
                continue
            keep, drop = (a, b) if key(a) <= key(b) else (b, a)
            # NO CHAIN MERGE (#951 round 7): the merge joins two vertices
            # closer than the spacing, never a chain of them.  MEASURED KLAX
            # taxiway F (33.93418, -118.39608): road corner -> a node 0.5 m
            # on -> a band-line corner 0.5 m further, each pair just under
            # the spacing, were folded into ONE vertex, and the road's ring
            # took the band's level 3.3 m over the road.  A union that would
            # leave any member of either group one spacing or more from the
            # survivor is refused; the segment stays as written.
            group = members.get(a, [a]) + members.get(b, [b])
            kx, ky = mxy[keep]
            if any(math.hypot(mxy[m][0] - kx, mxy[m][1] - ky) >= spacing
                   for m in group):
                continue
            parent[drop] = keep
            members[keep] = group
            members.pop(drop, None)
    remap = {i: find(i) for i in vll}
    # A MERGE NEVER FOLDS A RING (issue #1275): collapsing a pair moves the
    # ring's edges onto the survivor, and where the dropped vertex stood on
    # the far side of a short hook the new edge CROSSES the ring two
    # segments on (KMCI building26/b1 and its plateau at 39.2996647,
    # -94.7192985: a 0.07 m2 bow-tie the mesh dropped whole, leaving the
    # 85,882 m2 pad on the raw DEM).  Every merge a folded ring carries is
    # refused, as the chain merge above is; the segment stays as written.
    # Each pass reverts at least one merge, so the loop ends.
    closed_seqs = [ids for _w, _o, ids, closed in seqs if closed]
    while True:
        bad = folded(closed_seqs, remap, pxy)
        if not bad:
            break
        roots: set[int] = set()
        for k in bad:
            roots |= _fold_culprits(closed_seqs[k], remap, pxy, key)
        for i, t in remap.items():
            if t in roots:
                remap[i] = i
        rep.fold_refused += len(roots)
    if all(t == i for i, t in remap.items()):
        return surface

    def collapse(ids: list[int], closed: bool) -> list[int]:
        out: list[int] = []
        for i in ids:
            t = remap[i]
            if out and out[-1] == t:
                continue
            out.append(t)
        if closed and len(out) > 1 and out[0] == out[-1]:
            out.pop()
        if len(out) < (3 if closed else 2):
            return ids                     # never collapse a face away
        return out

    faces = []
    for f in surface.faces:
        ring = tuple(collapse(list(f.ring), True))
        holes = tuple(tuple(collapse(list(h), True)) for h in f.holes)
        faces.append(_dc.replace(f, ring=ring, holes=holes)
                     if ring != f.ring or holes != f.holes else f)
    breaks = []
    for b in surface.breaklines:
        run = collapse(list(b.vertices), False)
        breaks.append(_dc.replace(b, vertices=tuple(run))
                      if tuple(run) != b.vertices else b)
    live = {i for f in faces for i in f.ring} | \
        {i for f in faces for h in f.holes for i in h} | \
        {i for b in breaks for i in b.vertices}
    verts = tuple(v for v in surface.vertices if v.id in live)
    rep.merged = len(surface.vertices) - len(verts)
    return _dc.replace(surface, vertices=verts, faces=tuple(faces),
                       breaklines=tuple(breaks))


def face_holes_ll(surface: GradedSurface) -> dict[str, list[list[list[float]]]]:
    """Sidecar ``face_holes``: ``{face id: [hole ring [[lat, lon], ...], ...]}``
    for every face of ``surface`` that has a hole — the way's ``shapeID``
    is the face id, and the coordinates are the vertices' own ``ll``, the
    identity the nodes are written at (RULINGS 2026-09-05ae(1)).

    READ OFF THE EMITTED SURFACE, NOT THE PLANAR MAP, and that is the
    whole point.  Until RULINGS 2026-09-13da the key was published by
    ``pipeline/publication`` from the planar map, BEFORE ``weld_to_shore``
    and ``merge_sub_spacing`` reshaped the rings: a hole-ring vertex the
    merge folded into its 0.4996 m neighbour stayed in the sidecar while
    every emitted ring (the host's, the zone strip's that shares the hole
    boundary) had lost it, and the census's solid frame — exterior minus
    the STALE hole — gained a 0.5 m-wide sliver the strip "stood on":
    HECA ``primary_parallel:pav73#45`` over ``adjacent_ground:taxi:F:
    zone1#5``, 35.5 m² of the 52.3 m² / 3 rows the family reported, with
    the arrangement a clean partition and the patch's own rings
    consistent.  A covered hole ships no way of its own, so this is the
    oracle's only sight of it: it has to be the hole the rings bound."""
    ll = {v.id: v.ll for v in surface.vertices}
    out: dict[str, list[list[list[float]]]] = {}
    for f in sorted(surface.faces, key=lambda f: f.id):
        rings = [[[float(ll[i][0]), float(ll[i][1])] for i in h if i in ll]
                 for h in f.holes]
        rings = [r for r in rings if len(r) >= 3]
        if rings:
            out[str(f.id)] = rings
    return out


def face_sides(surface: GradedSurface, law: Law) -> dict[str, str]:
    """Sidecar ``face_sides``: ``{face id: side}`` for every face of
    ``surface`` whose own side is not its role's (#1777: a wall-slope piece
    on groundside ground keeps the role ``graded_strip``, whose side is
    airside).  The census sides a row by this before the role
    (``check_grade.row_side``); the patch body is unchanged."""
    return {str(f.id): f.side for f in sorted(surface.faces, key=lambda f: f.id)
            if f.role in law.tables.precedence.roles and f.side != role_side(law, f.role)}


def render_sidecar(law: Law, sidecar: _t.Mapping[str, _t.Any] | None) -> dict:
    """The sidecar document: the given keys (⊆ ``SIDECAR_KEYS``) plus
    ``ruleset`` and the always-empty declarations."""
    doc: dict[str, _t.Any] = {"ruleset": law.ruleset_key,
                              "terrace_joints": [], "basin_facilities": [],
                              "channel_facilities": [],
                              "road_bridge_decks": []}
    for k, v in (sidecar or {}).items():
        if k not in SIDECAR_KEYS:
            raise ValueError(f"sidecar key {k!r} is not in SIDECAR_KEYS")
        doc[k] = v
    return doc


@_dc.dataclass(frozen=True)
class PatchFiles:
    """One patch RENDERED and not yet written: the ``<osm>`` root's own
    ``attrs``, the patch ``body`` (no header reaches it), the sidecar and
    graded documents, and the counts — what the emit record stores
    (v2-stage-cache spec §4b.6); :func:`write_rendered` applies a header."""

    icao: str
    attrs: _t.Mapping[str, str]
    body: str
    sidecar: str
    graded: str
    ways: int
    nodes: int

    def texts(self, header: _t.Mapping[str, str] | None = None) -> dict[str, str]:
        """``{file name: text}`` of the three files under ``header``."""
        return {f"{self.icao}_auto.patch.osm": patch_text(self.attrs, header, self.body),
                f"{self.icao}_auto.patch.osm.axes.json": self.sidecar,
                f"{self.icao}.graded.json": self.graded}


def render_patch_files(surface: GradedSurface, law: Law,
                       sidecar: _t.Mapping[str, _t.Any] | None = None,
                       face_tags: _t.Mapping[int, _t.Mapping[str, str]] | None = None
                       ) -> PatchFiles:
    """:func:`write_patch`'s three documents, rendered (sidecar keys ⊆
    :data:`SIDECAR_KEYS`; a key outside the register is an error)."""
    body, n_ways, n_nodes = render_patch_body(surface, law, face_tags)
    # THE HOLES ARE THE HOLES OF THE RINGS THIS WRITER WRITES (RULINGS
    # 2026-09-13da residual; spec §41 (2)): derived here from ``surface``,
    # after every pass that reshapes a ring (``weld_to_shore``,
    # ``merge_sub_spacing``), so the census's solid frame is the emitted
    # frame.  A ``face_holes`` the caller published earlier is superseded.
    doc = dict(sidecar or {})
    doc["face_holes"] = face_holes_ll(surface)
    doc["face_sides"] = face_sides(surface, law)
    return PatchFiles(surface.icao, root_attrs(surface), body,
                      json.dumps(render_sidecar(law, doc), separators=(",", ":")),
                      surface.to_json(z_dp=z_decimals(law)), n_ways, n_nodes)


def write_rendered(files: PatchFiles, out_dir: str | Path,
                   header: _t.Mapping[str, str] | None = None) -> PatchPaths:
    """Write a rendered patch into ``out_dir`` under ``header`` (each file
    to a temporary name, then ``os.replace``)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in files.texts(header).items():
        path = out / name
        tmp = out / f".{name}.tmp{os.getpid()}"
        tmp.write_bytes(text.encode("utf-8"))
        os.replace(tmp, path)
        written.append(path)
    patch, side, graded = written
    return PatchPaths(patch, side, graded, files.ways, files.nodes,
                      patch.stat().st_size, side.stat().st_size)


def write_patch(surface: GradedSurface, law: Law, out_dir: str | Path,
                sidecar: _t.Mapping[str, _t.Any] | None = None,
                header: _t.Mapping[str, str] | None = None,
                face_tags: _t.Mapping[int, _t.Mapping[str, str]] | None = None
                ) -> PatchPaths:
    """Write ``<out_dir>/<ICAO>_auto.patch.osm``, its ``.axes.json``
    sidecar (keys ⊆ :data:`SIDECAR_KEYS`; a key outside the register is
    an error) and ``<ICAO>.graded.json``."""
    return write_rendered(render_patch_files(surface, law, sidecar, face_tags),
                          out_dir, header)


def _in_seam_band(ll: _t.Sequence[float], half_m: float) -> bool:
    """THE SEAM-BAND TEST (§38 (3)/13an (c)) — the band's own definition,
    in the emitted frame: a point within ``half_width_m`` of an integer
    graticule line.  Metres are converted at the point's own latitude, so
    the reading is the band's, not a degree approximation."""
    lat, lon = float(ll[0]), float(ll[1])
    if abs(lat - round(lat)) * _M_PER_DEG_LAT <= half_m:
        return True
    scale = _M_PER_DEG_LAT * max(math.cos(math.radians(lat)), 1.0e-6)
    return abs(lon - round(lon)) * scale <= half_m


def tile_of_face(surface: GradedSurface, face) -> tuple[int, int]:
    """The 1° tile holding a face: the mean of its ring vertices (a face
    never straddles a tile line — the seam band is cut out of the map —
    so the mean of points inside one square is inside it)."""
    import math
    vs = {v.id: v for v in surface.vertices}
    lat = sum(vs[i].ll[0] for i in face.ring) / len(face.ring)
    lon = sum(vs[i].ll[1] for i in face.ring) / len(face.ring)
    return int(math.floor(lat)), int(math.floor(lon))


def render_tile_pieces(surface: GradedSurface, law: Law,
                       sidecar: _t.Mapping[str, _t.Any] | None = None,
                       face_tags: _t.Mapping[int, _t.Mapping[str, str]] | None = None
                       ) -> dict[tuple[int, int], PatchFiles]:
    """One patch per tile the surface touches, at the mesh's own path
    ``<out_dir>/<block>/<tile>/<ICAO>_auto.patch.osm`` (``O4_File_Names.
    patch_dir``: ``Patches/-20-080/-13-077/``), each carrying only the
    faces on that tile's side of the seam band, their vertices and the
    breakline runs inside them; the sidecar is the whole airport's (the
    census's axes and pairs are geometric, the tile filter is on faces).
    A single-tile surface writes one piece, identical to ``write_patch``.

    NO PIECE CARRIES A VERTEX INSIDE THE SEAM BAND (§38 (3)/13an (c); owner
    RULINGS 2026-09-13an).  The band is DRAPED DEM — no face lives in it —
    but a BREAKLINE could still run through it, and one did: bank foot chain
    ``bank:2`` (way −10046) followed a ~1.6 mm crack between the two collars
    0.0237 m east of the meridian, this function split it by
    ``floor(lon)`` with no seam test and wrote it verbatim into tile
    −13−077, and Triangle4XP — forbidden by ``-Y`` from splitting the OUTER
    border 2.37 cm away — split THAT segment 16,298 times instead (23,994
    triangles under 1e-5 m²; the SPLP texture tear).  A breakline run is
    therefore cut at the band as well as at the tile line, and the refusal
    is COUNTED so a chain that should never have been derived there
    (``emit/bank.py`` cuts the bank by the band at its own site) is visible
    rather than silently trimmed."""
    import math
    half = float(law.tables.emit.seam.half_width_m)
    by_tile: dict[tuple[int, int], list] = {}
    for f in surface.faces:
        by_tile.setdefault(tile_of_face(surface, f), []).append(f)
    vs = {v.id: v for v in surface.vertices}
    out: dict[tuple[int, int], PatchFiles] = {}
    for (lat, lon), faces in sorted(by_tile.items()):
        keep = {i for f in faces for i in f.ring} | \
            {i for f in faces for h in f.holes for i in h}
        # breakline stations INSIDE a face (the runway ridge's profile
        # stations are not ring vertices) travel with their tile, so the
        # piece's crown spine keeps the stations the census reads against
        for b in surface.breaklines:
            keep |= {i for i in b.vertices
                     if (int(math.floor(vs[i].ll[0])), int(math.floor(vs[i].ll[1]))) == (lat, lon)
                     and not _in_seam_band(vs[i].ll, half)}
        verts = tuple(v for v in surface.vertices if v.id in keep)
        bls = []
        for b in surface.breaklines:
            run = [i for i in b.vertices
                   if i in keep and not _in_seam_band(vs[i].ll, half)]
            if len(run) >= 2:
                bls.append(_dc.replace(b, vertices=tuple(run)))
        piece = _dc.replace(surface, vertices=verts, faces=tuple(faces),
                            breaklines=tuple(bls))
        out[(lat, lon)] = render_patch_files(piece, law, sidecar, face_tags)
    return out


def piece_dir(tile: tuple[int, int]) -> str:
    """A tile piece's folder under the patch folder, ``<block>/<tile>``."""
    lat, lon = tile
    return f"{(lat // 10) * 10:+03d}{(lon // 10) * 10:+04d}/{lat:+03d}{lon:+04d}"


def piece_header(header: _t.Mapping[str, str] | None,
                 tile: tuple[int, int]) -> dict[str, str]:
    """A tile piece's header: the patch's, plus ``o4_tile``."""
    return {**(header or {}), "o4_tile": f"{tile[0]:+03d}{tile[1]:+04d}"}


def write_tile_pieces(surface: GradedSurface, law: Law, out_dir: str | Path,
                      sidecar: _t.Mapping[str, _t.Any] | None = None,
                      header: _t.Mapping[str, str] | None = None,
                      face_tags: _t.Mapping[int, _t.Mapping[str, str]] | None = None
                      ) -> dict[tuple[int, int], PatchPaths]:
    """:func:`render_tile_pieces`, written under ``out_dir``."""
    return {k: write_rendered(f, Path(out_dir) / piece_dir(k), piece_header(header, k))
            for k, f in render_tile_pieces(surface, law, sidecar, face_tags).items()}
