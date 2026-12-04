"""The sidecar PUBLICATION — what the solver priced, in the shape the v1
census reads (``check_grade.law_context_from_sidecar``), keyed by the
vertices' canonical lat/lon identity so the census joins exactly.

* ``axes``: every constant-cap centreline axis
  (``constraints.transverse.axes``) as ``[[[lat, lon]…], cL, cT,
  ordinal, is_service]`` — the transverse walk's axes and the
  within-shape spine membership;
* ``stretches``: every taxi centreline STRETCH (RULINGS 2026-09-04t-3,
  ``constraints.stretches``) as ``[[[lat, lon]…], cL, letter, ref]`` —
  the per-stretch pair law v2 verify re-composes (v1's oracle reads the
  stretch caps through ``axes``);
* ``face_holes`` is NOT published here (RULINGS 2026-09-13da residual):
  the emit's shore weld and sub-spacing merge reshape rings AFTER this
  publication, so the patch writer derives the key from the surface it
  writes (``emit/osm_adapter.face_holes_ll``) — the oracle's visibility
  polygon is the face with the holes its EMITTED rings bound;
* ``mesh_edges``: every junction-mesh face's triangle-mesh edges
  (RULINGS 2026-09-04y, ``constraints.junction_mesh``) as
  ``[[lat, lon], [lat, lon]]`` — the v1 oracle's JUNCTION MESH RULE
  consumes them 1:1 (``MeshEdgesExact``) and v2 verify prices exactly
  these edges at the nearest-stretch cap;
* ``crown_drops``: ``[lat, lon, drop]`` per runway-family vertex
  (``constraints.runway_profile.crown_drops``);
* ``airside_no_step_edges``: ``{a, b, budget_m, dist_m}`` per priced
  route pair (``constraints.no_step.no_step_edges``, ``dist_m`` = the
  ROUTE distance, 04o);
* ``pad_pavement_no_step_edges``: the same record per PAD CONTACT↔
  PAVEMENT route pair (RULINGS 2026-09-04r,
  ``constraints.no_step.pad_pavement_edges``: from an attached pad's
  contact vertices along pavement, the pavement list's own pairs not
  repeated) — its own key because the v1 oracle's proximity join
  resolves a pad endpoint to a mixed pad's 0.5 m groundside cut-back
  node (measured SPJC: 70 false 7.2 m rows); v2 verify prices it by
  identity;
* ``taxi_route_pairs``: ``[[lat, lon], [lat, lon], budget_m, dist_m]`` per
  taxi-family within-shape pair priced over the CENTRELINE ROUTE
  (RULINGS 2026-09-05ab, ``constraints.taxi.taxi_pair_routes``; 05ac:
  the solve states the law by the chain, the reader prices every pair
  over its route): the pair's least ``Σ cap·len`` over the routes, and
  ``[a, b, null, null]`` for a pair no route joins (no law edge).
  EVERY routed pair whose route budget differs from ``cap × chord`` by
  more than the elevation materiality is published, in BOTH directions
  — a looser route too, or the reader mints a chord row the chain
  permits.  A z-aware pruning (looser pairs only where the SOLVED
  surface exceeded the chord) was measured at HECA 2026-09-05 and
  withdrawn: one stub pair on the 05C/23C edge sat 0.1 mm inside its
  chord bound at the solve and read 0.035 m over it in the emitted
  patch (the emit quantum and the crown-lifted reading) — the prune
  cannot mirror the reader, so it does not try (HECA: 237k pairs,
  ~10 MB of sidecar beside the 87k the prune kept);
* ``seam_pins``: ``[lat, lon, dem_z]`` per tile-seam DEM pin — EVERY
  one (§38 (1), owner RULINGS 2026-09-13ah: a pin holds exactly, so there
  is no "honoured" subset).  The census skips pin↔pin pairs, prices
  pin↔free pairs at the body cap (user 2026-07-04) and prices the
  EMITTED value against ``dem_z`` as the ``seam_residual`` family;
* ``seam_half_width_m``: the band's own half width, so ``bank_across_seam``
  reads "inside the band" from the law the build ran under;
* ``station_caps``: ``[lat, lon, cap]`` per road station
  (``constraints.contiguity``) — the lateral-contiguity fourth reader
  (2026-08-28 Amendment 2);
* ``lifted_caps`` (§34 (9), owner RULINGS 2026-09-14ak/14am): ``[shapeID,
  corridor, road ref, span m, designed grade]`` per PINCHED RAMP face —
  the report record, never law input.  The LIFT itself rides on the way as
  ``o4_grade_law_cap_lifted`` (:data:`LIFTED_CAP_TAG`) for the v1 census
  and through ``Patch.of(lifted_caps=…)`` for v2 verify;
* ``terrace_joints`` (owner RULINGS 2026-09-08k): one record per shape
  joint (``planar/shapes.py``), v1's record shape — the joint line, the
  emitted step — ``terrace_joints_ll``;
* ``design`` / ``design_target`` (RULINGS 2026-09-08t/v, added by
  ``pipeline/build.py`` where the solve's report lives): the design
  surface's residual per family, and one record per law row the surface
  MISSED (``family``, ``miss_m``, the vertices' ``ll``) — the census
  counts those rows law-true in their families and reports them under the
  ``design_target`` heading;
* ``basin_facilities`` (M4b): one record per basin the map carries, in
  the v1 emitter's key shape (``check_grade._basin_facilities_declared``
  reads ``floor_m`` / ``rim_law_m`` / ``body_depth_m`` /
  ``solid_minimum_y_m`` / ``anchor_longitude_latitude`` /
  ``emitted_rim_parts_m``): the floor and the rim estimate the planar
  builder keyed, the wall crest values the SOLVE gave (with ``z``), the
  deepest solid relative to ``R_est`` and its negation as the body depth
  (one instrument read once — the disagreement gate is vacuous by
  construction, RULINGS 2026-08-26 §2.2).
"""
from __future__ import annotations

import math

import typing as _t

from ..airport import dsf as _dsf
from ..constraints import runway_end_report as _end_report
from .frontage_publication import terminal_frontage_records
from .underside_publication import underside_records
from .storey_publication import storey_shell_records
from .upper_pad_publication import upper_pad_records
from ..constraints.contiguity import road_station_caps
from ..constraints.eat import eat_rects as _eat_rects
from ..constraints.eat import eat_report_rects as _eat_report_rects


def _renode_rows(planar: PlanarMap, airport) -> "list | None":
    """§16g (10) (12) (2): the airside nodes the PAD STAGE minted or
    deleted, as ``[lat, lon, kind]``, read verbatim out of the
    arrangement's own publication (``planar.registries.pad_airside``) and
    converted in the airport's own frame.  Never re-derived: the only
    place the two node sets both exist is inside the arrangement."""
    pad_airside = planar.registries.pad_airside
    out: list = []
    if "renode_minted" not in pad_airside:
        # THE ARRANGEMENT DID NOT RUN IN THIS PROCESS — a ``v2_solve_replay``
        # arm resumes from a captured planar map, so the pad stage's own
        # reading does not exist here.  Return ``None``, and the caller
        # OMITS the key: an ABSENT key means NOT MEASURED and an empty list
        # means MEASURED ZERO.  Publishing ``[]`` either way would make
        # every replay arm read a perfect ``pad_airside_renode`` — the
        # silent-degradation class this project refuses.
        return None
    if not pad_airside:
        return out
    _to_xy, to_ll = airport.frame.transformers()
    for key, kind in (("renode_deleted_xy", "deleted"),
                      ("renode_minted_xy", "minted")):
        for x, y in (pad_airside.get(key) or ()):
            lat, lon = to_ll(float(x), float(y))
            out.append([round(float(lat), 11), round(float(lon), 11), kind])
    return out

from ..constraints.junction_mesh import mesh_edges_ll
from ..constraints.no_step import no_step_edges, pad_pavement_edges
from ..constraints.roads import road_law_caps
from ..constraints.runway_mean_slope import mean_slope_caps
from ..constraints.shoulder_crossing import crossed_shoulder_caps
from ..constraints.runway_profile import crown_drops, runway_half_widths
from ..constraints.runway_yield import RunwayCap as _RunwayCap
from ..constraints.runway_yield import TaxiYield as _TaxiYield
from ..constraints.seams import seam_pin_z
from ..constraints.stretches import stretches
from ..constraints.taxi import taxi_pair_routes
from ..constraints.transverse import axes
from ..law import Law
from ..constraints.cluster_pad import pad_cluster_mismatch as _pad_cluster_mismatch
from ..constraints.pad_relief import pad_relief_offsets
from ..model.airport import Airport
from ..model.planar import PlanarMap
from ..planar.cluster import deck_shades as _deck_shades
from ..solve.ground_band import ground_envelope
from ..model.end_area import end_area_lengths
from ..model.threshold_datum import threshold_datums

__all__ = ["end_profile_yields", "gap_pieces", "pad_touch", "late_stage", "car_lot_terraces",
           "publication", "face_tags", "lifted_caps", "LIFTED_CAP_TAG",
           "RAMP_ROLES", "TAXI_YIELD_CAP_TAG", "TAXI_YIELD_REF_TAG"]

#: 30ah (1) TAXIWAYS YIELD WITH THEIR RUNWAY (owner RULINGS 2026-09-30ah
#: (1), issue #135): the way tag carrying a taxi-family face's YIELDED
#: longitudinal cap (``PlanarMap.taxi_caps``) — the v1 census prices the
#: way's within-shape pairs at ``precedence.taxi_cap_for(its cap, this)``
#: — and the runway that yielded it.  Stamped only on a tied face.
TAXI_YIELD_CAP_TAG = "o4_grade_law_cap_taxi_yield"
TAXI_YIELD_REF_TAG = "o4_grade_law_cap_taxi_yield_ref"

#: §34 (9) THE PINCHED RAMP (owner RULINGS 2026-09-14ak; the census read
#: RULED in 2026-09-14am): the way tag whose PRESENCE lifts the shape's
#: WITHIN-SHAPE LONGITUDINAL cap, and whose value names the grade the
#: pinched run was DESIGNED at (§34 (9) (3) reports it by name).
#:
#: THE LIFT IS THE PRESENCE, NOT THE VALUE.  The ruling is verbatim
#: "whatever grade the span requires is lawful", and the requirement is
#: not the axis average: OTHH's ``route7`` pinch is 5.1 m of axis at
#: 36.98 %, but its ramp's two long edges are 4.93 m and 3.81 m and its
#: emitted ring carries a 1.12 m chord at 85.8 % — a cap set to the axis
#: grade would leave rows the ruling calls lawful.  The value rides so a
#: report (and an attribution) can name the design; no reader prices it.
LIFTED_CAP_TAG = "o4_grade_law_cap_lifted"
#: RULINGS 2026-12-02b (3): the mark of an airside service lane's way
SERVICE_LANE_TAG = "o4_service_lane"

#: The ramp roles a corridor emits (``planar/structure_geometry.
#: ramp_targets``'s own set — one list, two readers).
RAMP_ROLES = ("tunnel_ramp", "door_ramp", "wall_corridor_ramp", "garage_ramp")


def _neck_pairs(planar: PlanarMap, law: Law) -> list:
    """``pipeline/lot_neck.neck_pair_bounds`` (bound late: one reader)."""
    from .lot_neck import neck_pair_bounds
    return neck_pair_bounds(planar, law)


def lifted_caps(planar: PlanarMap, law: "Law | None" = None) -> dict[int, float]:
    """§34 (9): face id -> the DESIGNED grade of the pinched run, for every
    RAMP face of a corridor whose ``Tunnel.pinched`` record the structures
    pass wrote.  An empty map where nothing pinched.

    The face -> corridor join is the SAME one ``planar/structure_geometry.
    ramp_targets`` aims each ramp vertex with — the nearest tunnel AXIS to
    the face's centroid — so the face judged at the lifted cap is exactly
    the face built at the lifted grade.  A ramp face of an unpinched
    corridor, and every neighbour of a pinched one, is absent: the lift
    never leaves the faces the ruling named.

    With ``law``, a fence yard's road run (spec 2068 A3 R5,
    ``model/yard_run.yard_runs``): every face holding a free run
    vertex is judged at the grade ``solve/project_yard`` built it at
    (:func:`yard_run_lifts`)."""
    # 13e (issue #609): a pad road released above the road cap is the same
    # thing to a reader — "whatever grade the span requires is lawful" on
    # the faces the last stage named, and on no neighbour
    out: dict[int, float] = {
        int(fid): float(rec[2])
        for fid, rec in (getattr(planar, "pad_road_released", None) or {}).items()
        if fid in planar.faces}
    # 22h (#1254): a public road on terrain steeper than the road cap is the
    # same thing again — its rows yielded to its target
    # (``constraints/public_road_release``), on its own faces only
    for fid, g in (getattr(planar, "public_road_lifted", None) or {}).items():
        if fid in planar.faces:
            out[int(fid)] = max(out.get(int(fid), 0.0), float(g))
    # 2026-11-17 (#2122): a road on steep ground, its rows risen to its cap
    # (``constraints/public_road_release.steep_release``), its own faces only
    for fid, g in (getattr(planar, "steep_road_lifted", None) or {}).items():
        if fid in planar.faces:
            out[int(fid)] = max(out.get(int(fid), 0.0), float(g))
    if law is not None:
        for fid, g in yard_run_lifts(planar, law).items():
            out[fid] = max(out.get(fid, 0.0), g)
        # #2073: the page a deckless bridge carries, over its span
        # (``constraints/bridge_span_release``) -- its own faces only
        from ..constraints.bridge_span_release import span_lifts
        for fid, g in span_lifts(planar, law).items():
            out[fid] = max(out.get(fid, 0.0), g)
    pin = {tn.id: tn.pinched for tn in planar.structures if tn.pinched}
    if not pin:
        return out
    from shapely.geometry import LineString, Point
    axes = {tn.id: LineString(tn.axis) for tn in planar.structures
            if len(tn.axis) >= 2}
    if not axes:
        return out
    for fid, f in planar.faces.items():
        if f.role not in RAMP_ROLES:
            continue
        vs = planar.ring_vertices(f.ring)
        if not vs:
            continue
        cx = sum(planar.vertices[v].xy[0] for v in vs) / len(vs)
        cy = sum(planar.vertices[v].xy[1] for v in vs) / len(vs)
        pt = Point(cx, cy)
        tid = min(axes, key=lambda k: axes[k].distance(pt))
        rec = pin.get(tid)
        if rec is not None:
            out[fid] = float(rec[2])
    return out


def yard_run_lifts(planar: PlanarMap, law: Law) -> dict[int, float]:
    """Spec 2068 A3 R5: face id -> the grade ``solve/project_yard`` built
    it at, for every face holding a free vertex of a fence yard's road run:
    ``upper_pad_road_grade`` where it holds a road vertex, else its lot's
    own grade (``model/yard_run.run_grade``; empty without one)."""
    from ..model.planar import face_vertex_set
    from ..model.yard_run import lot_vertices, run_grade, yard_runs
    runs = yard_runs(planar, law)      # reads no law where no yard stands
    if not runs:
        return {}
    g = float(law.tables.emit.road_contact.upper_pad_road_grade)
    out: dict[int, float] = {}
    for run in runs:
        road = run.free - lot_vertices(planar, law, run)
        for fid in run.faces:
            vs = face_vertex_set(planar, planar.faces[fid])
            if vs & run.free:
                out[int(fid)] = g if vs & road else run_grade(law, planar.faces[fid].role)
    return out


def _lifted_records(planar: PlanarMap, law: "Law | None" = None) -> list[list[_t.Any]]:
    """§34 (9) (3)'s report record per LIFTED ramp face: ``[shapeID,
    corridor id, road ref, span m, designed grade]``, off the SAME
    ``Tunnel.pinched`` record and the SAME face join :func:`lifted_caps`
    uses."""
    # 13e: a released pad road's record names its PAD where a pinched
    # ramp's names its corridor — ``[shapeID, "pad:<ref>", road ref, run m,
    # grade]``
    released = getattr(planar, "pad_road_released", None) or {}
    out: list[list[_t.Any]] = [
        [int(fid), f"pad:{rec[0]}", str(planar.faces[fid].ref),
         round(float(rec[1]), 3), round(float(rec[2]), 6)]
        for fid, rec in sorted(released.items()) if fid in planar.faces]
    # 22h: a public road's record names the TERRAIN it follows
    public = dict(getattr(planar, "public_road_lifted", None) or {})
    # 2026-11-17: a road on steep ground names its terrain too
    for fid, g in (getattr(planar, "steep_road_lifted", None) or {}).items():
        public[fid] = max(float(g), float(public.get(fid, 0.0)))
    out += [[int(fid), "terrain", str(planar.faces[fid].ref), 0.0,
             round(float(g), 6)]
            for fid, g in sorted(public.items())
            if fid in planar.faces and fid not in released]
    # spec 2068 A3 R5: a fence yard's road names its YARD
    yard = yard_run_lifts(planar, law) if law is not None else {}
    out += [[int(fid), "fence_yard", str(planar.faces[fid].ref), 0.0, round(g, 6)]
            for fid, g in sorted(yard.items())
            if fid not in released and fid not in public]
    pin = {tn.id: tn.pinched for tn in planar.structures if tn.pinched}
    if not pin:
        return out
    caps = lifted_caps(planar)
    from shapely.geometry import LineString, Point
    axes = {tn.id: LineString(tn.axis) for tn in planar.structures
            if len(tn.axis) >= 2}
    for fid in sorted(set(caps) - set(released) - set(public) - set(yard)):
        vs = planar.ring_vertices(planar.faces[fid].ring)
        cx = sum(planar.vertices[v].xy[0] for v in vs) / len(vs)
        cy = sum(planar.vertices[v].xy[1] for v in vs) / len(vs)
        tid = min(axes, key=lambda k: axes[k].distance(Point(cx, cy)))
        road, span, grade = pin[tid]
        out.append([int(fid), str(tid), str(road), round(float(span), 3),
                    round(float(grade), 6)])
    return out


def face_tags(planar: PlanarMap, law: Law, airport: Airport | None = None
              ) -> dict[int, dict[str, str]]:
    """Extra way tags: ``o4_grade_law_cap_t`` on roads bound to a stricter
    contiguous class (the census's way-level lateral-contiguity read), and
    ``o4_edge`` on an adjacent-ground face whose region was ENDED at a
    terrain edge (owner RULINGS 2026-09-10b/10c; spec §19.3 C12).

    §37 (1) (RULINGS 2026-09-13q item 5): the contiguity cap is stamped
    under ``o4_grade_law_cap_t``, NOT ``o4_grade_law_cap``.  The bare tag
    binds a way's whole within-shape reading in both census readers, and
    lateral contiguity binds the TRANSVERSE cap only — a road keeps its
    own longitudinal law.  ``o4_grade_law_cap`` is left to the oracle
    alias (``emit/osm_adapter``) and to v1, whose meaning is unchanged."""
    out: dict[int, dict[str, str]] = {
        fid: {"o4_grade_law_cap_t": f"{cap:g}"}
        for fid, cap in road_law_caps(planar, law, airport).items()}
    # §34 (9) THE PINCHED RAMP (RULINGS 2026-09-14ak/14am): the shape whose
    # within-shape LONGITUDINAL cap is LIFTED, and the designed grade it is
    # lifted for.  The v1 census reads THIS tag (``check_grade.
    # _lifted_cap_tag``); v2 verify reads the same map through
    # ``Patch.of(lifted_caps=…)`` — one derivation, two readers.
    for fid, g in lifted_caps(planar, law).items():
        out.setdefault(fid, {})[LIFTED_CAP_TAG] = f"{g:g}"
    # 30ah (1): the taxi face's yielded cap and its runway — the SAME
    # record the solve priced (``PlanarMap.taxi_caps``); v2 verify reads
    # it through the sidecar ``taxi_yield_caps``
    for fid, ty in sorted((getattr(planar, "taxi_caps", None) or {}).items()):
        if isinstance(ty, _TaxiYield):
            tags = out.setdefault(fid, {})
            tags[TAXI_YIELD_CAP_TAG] = repr(round(float(ty.cap), 8))
            tags[TAXI_YIELD_REF_TAG] = str(ty.ref)
    kinds = getattr(planar, "edge_kind_of_ref", None) or {}
    for fid, f in planar.faces.items():
        kind = kinds.get(f.ref)
        if kind:
            out.setdefault(fid, {})["o4_edge"] = kind
        # RULINGS 2026-12-02b (3): an airside service lane is priced as the
        # apron it is graded with, and NAMED for what it is
        if getattr(f, "service_lane", False):
            from ..classify.storey_edge import SERVICE_LANE_KIND
            out.setdefault(fid, {}).update({"class": SERVICE_LANE_KIND, SERVICE_LANE_TAG: "1"})
    return out



def _pad_refusals() -> dict[str, _t.Any]:
    """§16g (10) (12), issue #101: what the two ported v1 pad-admission
    gates refused on THIS build — the cluster half's rows
    (``classify.evidence.CLUSTER_PADS["refused"]``, each with its ref, the
    gate that closed, the measured value and the footprint's
    length/width) and the fallback half's counter
    (``classify.evidence.PAD_REFUSED``).

    Read off the SAME derivations the mint ran, never a second reading."""
    from ..classify.evidence import CLUSTER_PADS, PAD_REFUSED
    rows = list(CLUSTER_PADS.get("refused") or ())
    return {
        "clusters": rows,
        "no_tall_base": int(CLUSTER_PADS.get("no_tall_base", 0) or 0),
        "no_building_evidence": int(
            CLUSTER_PADS.get("no_building_evidence", 0) or 0),
        "osm_vouched": int(CLUSTER_PADS.get("osm_vouched", 0) or 0),
        "cache_vouched": int(CLUSTER_PADS.get("cache_vouched", 0) or 0),
        "fallback_osm_vouched": int(
            PAD_REFUSED.get("fallback_osm_vouched", 0) or 0),
        "unmeasured": int(CLUSTER_PADS.get("unmeasured", 0) or 0),
        "fallback_no_building_evidence": int(
            PAD_REFUSED.get("fallback_no_building_evidence", 0) or 0),
    }


def cluster_pads(planar: PlanarMap, law: Law, airport: Airport,
                 z: _t.Sequence[float] | None = None) -> list[dict[str, _t.Any]]:
    """§30 (4): one record per TERMINAL CLUSTER — its id, its members, the
    emitted ``building`` faces its footprint union stands on, the LEVEL
    the solve gave that one plane and its footprint-union area.  (The
    apron-reach counts went with the deleted collar, jetway-strip spec §6
    Q3; the strip publishes its own ``jetway_strips``.)

    Read off the SAME derivations the rows were priced from
    (``constraints.cluster_pad``), never a second reading of the law."""
    from ..constraints.cluster_pad import (DERIVED, OFFSET_SPREAD, REFERENCE,
                                           TOUCHING_STEPS, YIELDED,
                                           cluster_offsets, cluster_pad_faces,
                                           plane_groups)
    faces = cluster_pad_faces(planar, law, airport)
    if not faces:
        return []
    # §16g (8) as narrowed by (10) (owner RULINGS 2026-09-14x): fill
    # TOUCHING_STEPS (the declared terrace steps between touching
    # clusters' pads) and OFFSET_SPREAD (a cluster whose own bodies
    # disagree about the ground floor — a defect in the split) — the SAME
    # derivation the law states, never a second reading
    cluster_offsets(planar, law, airport)
    vs_of = {ref.split("cluster:", 1)[1]: group
             for _f, ref, group, _q in plane_groups(planar, law, airport)
             if ref.startswith("cluster:")}
    by_id = {c.id: c for c in (getattr(airport, "clusters", None) or ())}
    out: list[dict[str, _t.Any]] = []
    for cid, fids in sorted(faces.items()):
        vs = vs_of.get(cid) or []
        zs = ([float(z[v]) for v in vs if v < len(z)] if z is not None else [])
        lvl = (sorted(zs)[len(zs) // 2] if zs else None)
        c = by_id.get(cid)
        pads = sorted({planar.faces[f].ref for f in fids})
        out.append({"id": cid,
                    "members": list(getattr(c, "members", ()) or ()),
                    "area_m2": round(float(getattr(c, "area_m2", 0.0)), 1),
                    "pads": pads,
                    "level": (None if lvl is None else round(lvl, 3)),
                    "rim_vertices": len(vs),
                    # §30 (4) (5) (owner RULINGS 2026-09-13ch): the member
                    # pads the gate turned away — they keep their own
                    # plane and the report names them
                    "yielded_pads": sorted(
                        {planar.faces[q].ref for q in YIELDED.get(cid, ())
                         if q in planar.faces}),
                    # §16g (8) (owner RULINGS 2026-09-14u): the pads this
                    # cluster DERIVED from its reference, by the bodies'
                    # authored floor offsets, and the reference itself
                    "reference_pad": (
                        planar.faces[REFERENCE[cid]].ref
                        if cid in REFERENCE and REFERENCE[cid] in planar.faces
                        else None),
                    "derived_pads": {
                        planar.faces[f].ref: d
                        for f, d in sorted(DERIVED.get(cid, {}).items())
                        if f in planar.faces and d},
                    # §16g (10) (1): the cluster's own authored GROUND
                    # FLOOR (the lowest of its member bodies') and the
                    # DECLARED TERRACE STEPS to the clusters it touches
                    "floor": (round(min(getattr(c, "floors", ()) or [0.0]), 3)
                              if getattr(c, "floors", ()) else None),
                    "bodies": int(getattr(c, "bodies", 0) or 0),
                    "footed_bodies": int(getattr(c, "footed", 0) or 0),
                    "touching_steps": {
                        (b if a == cid else a): d
                        for (a, b), d in sorted(TOUCHING_STEPS.items())
                        if cid in (a, b)},
                    # (10) (1): a cluster whose own bodies disagree about
                    # the ground floor cannot exist under the split — a
                    # non-empty reading here is a defect, and is named
                    "pad_offset_spread": (
                        {cid: OFFSET_SPREAD[cid]} if cid in OFFSET_SPREAD
                        else {})})
    return out


def _declare_plate_joints(rows: list, plates: tuple, to_xy, paths) -> list:
    """``airport/walled_plate.declare_joints`` (RULINGS 2026-10-27t, #1201)."""
    from ..airport import walled_plate as _walled_plate
    return _walled_plate.declare_joints(rows, plates, to_xy, paths)


def _walled_plate_paths(airport: Airport) -> frozenset[str]:
    """The pack resources of the airport's walled plates (RULINGS
    2026-10-27t, #1201): the declared walls the census reads as lawful."""
    ids = {i for p in (getattr(airport, "walled_plates", ()) or ()) for i in p.ids}
    return frozenset(o.path for o in (getattr(airport, "dsf_objects", ()) or ())
                     if o.id in ids)


def publication(planar: PlanarMap, law: Law, airport: Airport,
                z: _t.Sequence[float] | None = None,
                cs: _t.Any = None, strips: _t.Any = None,
                strip_rep: _t.Any = None, *,
                hard_conflict: _t.Iterable[dict] = (),
                runway_flex: _t.Iterable[dict] = (),
                agp_report: _t.Any = None) -> dict[str, _t.Any]:
    """The sidecar keys the solve's own pricing publishes; with ``z`` the
    crown drops are the BUILT ones.  ``hard_conflict`` / ``runway_flex``
    are the solve's records (``DesignReport`` fields, the late stage's
    merged ``hard_conflict``; v2-stage-cache spec §3b).  The shape joints (owner RULINGS
    2026-09-08k, ``planar.shape_joints``) are declared, and every published
    pair across a joint (``planar.shape_of_vertex``: two shapes) is
    withheld — the solve priced none, so the readers price none (a
    ``taxi_route_pairs`` entry becomes the null record: no law edge)."""
    ll = {vid: [v.key[0], v.key[1]] for vid, v in planar.vertices.items()}
    _envelope = ground_envelope(planar, law)
    ax_out = []
    for k, a in enumerate(axes(planar, law)):
        ax_out.append([[ll[v] for v in a.vertices], a.cap_l, a.cap_t, k,
                       bool(a.is_service)])
    st_out = [[[ll[v] for v in s.vertices], s.cap_l, s.code_letter, s.ref]
              for s in stretches(planar, law).items]
    drops = [[ll[v][0], ll[v][1], d] for v, d in
             sorted(crown_drops(planar, law, airport, z).items())]
    tol = law.tables.emit.materiality.elevation_m
    # §38 (1) (owner RULINGS 2026-09-13ah/13am): EVERY seam pin is
    # published — 150 at SPLP, not the 27 the M3a preference happened to
    # honour.  A pin holds exactly, so there is no "honoured" subset to
    # filter by, and the census's ``seam_residual`` family reads exactly
    # this list against the DEM value published beside it.
    seam_z = seam_pin_z(planar, law, airport)       # what the solve holds
    seam_all = set(seam_z)
    pins = sorted(seam_all)
    # the pairs the solver priced: a pin↔pin pair was exempt in the solve
    # (constraints.seam_exempt) and is not published — the census prices
    # exactly the published list
    pav = no_step_edges(planar, law, airport)
    edges = [{"a": ll[a], "b": ll[b], "budget_m": round(cap * d, 6),
              "dist_m": round(d, 4)} for a, b, cap, d in pav
             if not (a in seam_all and b in seam_all)]
    # THE FOURTH READER'S VECTOR (2026-08-28 Amendment 2): every road
    # station with a verdict, ``[lat, lon, cap]`` in the frame's own
    # inverse — the census joins by nearest station
    _to_xy, to_ll = airport.frame.transformers()
    stations = []
    for fid, sts in sorted(road_station_caps(planar, law, airport).items()):
        for st in sts:
            if st.cap is None:
                continue
            la, lo = to_ll(*st.xy)
            stations.append([round(la, 8), round(lo, 8), st.cap])
    pad_edges = [{"a": ll[a], "b": ll[b], "budget_m": round(cap * d, 6),
                  "dist_m": round(d, 4)} for a, b, cap, d in pad_pavement_edges(planar, law, pav, airport)]
    taxi_pairs = taxi_route_pairs(planar, law, airport, ll, tol)
    mesh = mesh_edges_ll(planar, law)
    if planar.shape_joints:
        from ..planar.shapes import straddles
        id_of = {(round(la, 7), round(lo, 7)): vid for vid, (la, lo) in ll.items()}

        def _ids(*pts):
            return [id_of.get((round(float(q[0]), 7), round(float(q[1]), 7))) for q in pts]

        def _cross(*pts) -> bool:
            ids = _ids(*pts)
            return all(i is not None for i in ids) and straddles(planar, ids)
        edges = [e for e in edges if not _cross(e["a"], e["b"])]
        pad_edges = [e for e in pad_edges if not _cross(e["a"], e["b"])]
        mesh = [e for e in mesh if not _cross(e[0], e[1])]
        taxi_pairs = [[e[0], e[1], None, None] if _cross(e[0], e[1]) else e for e in taxi_pairs]
        # a routed pair the prune left unpublished (its route reading equals
        # the chord's) is priced by the reader at the chord: publish it null
        seen = {(tuple(e[0]), tuple(e[1])) for e in taxi_pairs}
        for pp in taxi_pair_routes(planar, law, airport):
            if pp.routed and straddles(planar, (pp.a, pp.b)):
                key = (tuple(ll[pp.a]), tuple(ll[pp.b]))
                if key not in seen and (key[1], key[0]) not in seen:
                    seen.add(key)
                    taxi_pairs.append([ll[pp.a], ll[pp.b], None, None])
    _end_lens = end_area_lengths(airport, law)
    _mean_caps = {k: round(v, 6) for k, v in mean_slope_caps(planar, law, airport).items()}
    _doc = {"axes": ax_out, "stretches": st_out, "crown_drops": drops,
            # §40 (2) as amended (owner RULINGS 2026-09-13dd): per runway
            # ``[ref, lat_a, lon_a, lat_b, lon_b, half_width_m]`` — the
            # RUNWAY's own geometry (apt.dat ends and width, never a fit
            # to the rings a §40 shoulder fattens), so the v1 census reads
            # the same shoulder line the generator priced at, plus the
            # shoulder cap itself
            # RULINGS 2026-10-16a (i): the shoulder vertices a taxi route
            # crosses and the taxiway cap that governs them
            # (``constraints/shoulder_crossing``), ``[lat, lon, cap]``
            "shoulder_taxi_crossings": [
                [planar.vertices[v].key[0], planar.vertices[v].key[1], round(c, 6)]
                for v, c in sorted(crossed_shoulder_caps(planar, law, airport).items())],
            "runway_axes": [
                [rw.id, round(rw.ends[0].ll[0], 11), round(rw.ends[0].ll[1], 11),
                 round(rw.ends[1].ll[0], 11), round(rw.ends[1].ll[1], 11),
                 round(runway_half_widths(airport).get(rw.id, 0.0), 4),
                 # #620: each end's overrun / blast pad — with the ends they
                 # are the SLAB (``Runway.slab_corners``), the frame the
                 # runway-end profile is priced in (``verify.strips.
                 # published_slabs``); a reader that fitted the runway
                 # RINGS measured from a shoulder's far edge instead
                 round(float(rw.ends[0].overrun_m), 4),
                 round(float(rw.ends[1].overrun_m), 4),
                 # RULINGS 2026-10-15g (C): each END AREA's length from the
                 # runway end (the RSA, or the top of a drop, read from the
                 # DEM by ``model/end_area``) — the census reads it
                 *(round(float(x), 3) for x in _end_lens.get(rw.id, (0.0, 0.0))),
                 # RULINGS 2026-10-15k (3): the INSTRUMENT STATUS (1 / 0) the
                 # law tables read the strip's end and the RESA by — verify
                 # and the census read the same status here
                 1 if getattr(rw, "instrument", False) else 0,
                 # THE RUNWAY WITNESSES (regulation-conformance spec §3;
                 # RULINGS 2026-10-15m (2) / 15n): slot 11 the code number,
                 # 12 the code letter — the loader's stamp, which the census
                 # reads instead of classifying again — 13 / 14 each end's
                 # approach class, 15 / 16 its Cat II/III status (end a, b)
                 rw.code_number, rw.code_letter,
                 *(str(getattr(e, "approach", "visual")) for e in rw.ends),
                 *(1 if getattr(e, "cat_ii_iii", False) else 0 for e in rw.ends),
                 # slots 17 / 18: each end's DISPLACED THRESHOLD length — the
                 # FAA approach surface is measured from the threshold
                 # (RULINGS 2026-10-15m (1); ``tables.runway_end_profile``)
                 *(round(float(e.displaced_m or 0.0), 3) for e in rw.ends),
                 # slot 19: the EFFECTIVE mean-slope cap (Annex 14 §3.1.13,
                 # yielded to the pins; ``constraints/runway_mean_slope``),
                 # ``None`` where the authority states none
                 _mean_caps.get(rw.id),
                 # slots 20 / 21: each end's THRESHOLD height over the end,
                 # the approach surface's datum (``model.threshold_datum``)
                 *(round(v, 3) for v in threshold_datums(rw))]
                for rw in airport.runways],
            "shoulder_transverse_max":
                float(law.ruleset.runway.shoulder_transverse_max),
            # §50.1 (4) THE PUBLISHED SIDE of the runway longitudinal cap
            # (owner RULINGS 2026-09-18d (3) / 18f): one record per runway
            # — the code, the ruleset, the TABLE's cap, the EFFECTIVE cap
            # the build priced and the two pins of the governing span —
            # for EVERY runway, yielded or not.  LAW INPUT: without it the
            # census judges a code 1/2 runway at 1.5 % and a yielded one
            # under the un-yielded law (04y's own cause, closed here).  A
            # patch with no key reads exactly as before.
            "runway_caps": [
                rc.as_dict(law.ruleset_key, ll)
                for _r, rc in sorted(
                    (planar.runway_caps or {}).items())
                if isinstance(rc, _RunwayCap)],
            # flat-pad spec v2 §6 A11 (owner RULINGS 2026-09-30as): per
            # PULLED runway its flex budget, the lift that set it, what
            # pass 1b used and the pad that pulled it — an empty list where
            # no runway was pulled (``constraints/no_step.HoldPass.finish``)
            "runway_flex": [dict(r) for r in runway_flex],
            # flat-pad spec v2 §5a (owner RULINGS 2026-09-30be/30bf): the
            # HARD rows the pre-solve feasibility LP relaxed (a conflict
            # between laws, named per row) — an empty list where the hard
            # set was feasible (``solve/feasibility.shipped_conflicts``)
            "hard_conflict": [dict(r) for r in hard_conflict],
            # flat-pad spec v2 §3 P2 / P19: the PLATEAU RING vertices per
            # held block — minted by law (``planar/pad_cut.plateau_cut``),
            # EXPECTED added airside nodes, excluded from the renode bar
            "plateau_rings": _plateau_rings(planar, law),
            # deck-end-anchors spec §1 / §6 (RULINGS 2026-11-03c): every
            # pack hard deck's end-line anchors — LAW INPUT for the
            # ``deck_end_flush`` census family; ``[]`` with no hard deck
            "deck_anchors": _deck_anchor_records(planar),
            # 30ah (1) TAXIWAYS YIELD WITH THEIR RUNWAY (owner RULINGS
            # 2026-09-30ah (1), issue #135): per TIED taxi-family face the
            # cap it was priced at, its table cap and the runway that
            # yielded it.  LAW INPUT for v2 verify (``verify/frame.
            # Patch.cap``); the v1 census reads the same value off the way
            # tag (``TAXI_YIELD_CAP_TAG``).  Empty where no runway yielded.
            "taxi_yield_caps": [
                ty.as_dict() for _f, ty in sorted(
                    (getattr(planar, "taxi_caps", None) or {}).items())
                if isinstance(ty, _TaxiYield)],
            # 11-05a THE TAXI ROUTE EXCEPTION (issue #1893): per yielded route
            # its two fixed ends, length, needed grade and the cap its
            # stretches were raised to (``over_ceiling`` where even the
            # ceiling cannot join them).  EVIDENCE: the cap itself rides on
            # the published ``stretches`` / ``axes``.  Empty where none.
            "taxi_route_caps": [r.as_dict() for r in
                                (getattr(planar, "taxi_routes", None) or ())],
            # §30 (4) THE CLUSTER PADS (owner RULINGS 2026-09-13bj item 1):
            # what the object stage's §16g seats a big terminal on, and
            # what the report reads to name the apron faces that stayed
            # graded.  Empty at an airport with no cluster (CYXY's class).
            "cluster_pads": cluster_pads(planar, law, airport, z),
            # §16g (10) (12) THE PAD-ADMISSION REFUSALS (issue #101; owner
            # RULINGS 2026-10-02v (3): "record each refusal with ref +
            # gate + measured value ... so the session can list them").
            # One row per footprint v1's two ported gates refused, with
            # its length/width — which issue #229 (a refused pack object
            # that REPRESENTS A ROAD) reads.
            "pad_refusals": _pad_refusals(),
            # unit-platform spec §3 P21 / §4 (5): per platform its collar,
            # its solved plane and the rim relief the collar carries; the
            # refused ones by reason — LAW INPUT for the census's
            # ``platform_rim_relief`` / ``platform_refused``
            "platforms": _platforms(planar, law, z),
            "landings": _landings(planar, z),
            # issue #14 (``welded-deck-spec.md`` §3, additive): the welded
            # decks the load read, their pier ratios, and the shade area
            # that left every cluster outline.  Informational.
            "deck_shades": _deck_shades(airport),
            # §16g (10) (3) `pad_cluster_mismatch` (owner RULINGS
            # 2026-09-14x): CRITICAL — a pad spanning two clusters or a
            # cluster spanning two pads is a misidentified shape.  LAW
            # INPUT: the census cannot recompute a cluster from the patch
            # (the outlines live in the rebake plan), so the DEFECT SET
            # is declared here, over the WHOLE cluster population, and
            # the family prices exactly it.  Empty is the bar.
            "pad_cluster_mismatch": _pad_cluster_mismatch(planar, law,
                                                          airport),
            "apron_tier": apron_tier(law),
            # owner RULINGS 2026-10-27t (#1201): a walled plate's step is lawful
            "terrace_joints": _declare_plate_joints(
                terrace_joints_ll(planar, law, z),
                tuple(getattr(airport, "walled_plates", ()) or ()),
                airport.frame.entry(), _walled_plate_paths(airport)),
            "taxi_route_pairs": taxi_pairs,
            "mesh_edges": mesh,
            "airside_no_step_edges": edges,
            "pad_pavement_no_step_edges": pad_edges,
            # §38 (1)/(5): ``[lat, lon, the vertex's OWN tile's baked DEM
            # sample]``.  The third element is LAW INPUT for the census's
            # ``seam_residual`` family — the pin's value, published where
            # the pin is, so the reader prices the emitted surface against
            # the value the solve held rather than re-sampling a DEM no
            # patch carries.  A patch predating §38 carries 2-element
            # entries and every reader still reads its first two.
            "seam_pins": [[ll[v][0], ll[v][1], round(seam_z[v], 4)]
                          if v in seam_z else ll[v]
                          for v in pins],
            # the band's own half width, so the census can read "inside the
            # seam band" (``bank_across_seam``) from the law the build ran
            # under and never from a constant of its own
            "seam_half_width_m": float(law.tables.emit.seam.half_width_m),
            "station_caps": stations,
            # §16g (10) (12) (2) THE RE-NODE (Fable 2026-09-16; RULINGS
            # 2026-09-16b): ``[lat, lon, "minted"|"deleted"]`` per airside
            # node the PAD STAGE added to or removed from the arrangement's
            # airside cells.  Published from the ONE derivation site that
            # can know it — ``planar/overlay.build_arrangement`` compares
            # its own pass A (no pad in the line set) with its pass B — so
            # the census family ``pad_airside_renode`` prices exactly what
            # the build did and never re-derives it.  The bar is an EMPTY
            # list; a patch with no key reads exactly as before.
            "pad_airside_renode": _renode_rows(planar, airport),
            # §34 (9) THE PINCHED RAMP (RULINGS 2026-09-14ak/14am):
            # ``[shapeID, corridor, road ref, span m, designed grade]`` per
            # ramp face whose within-shape longitudinal cap is LIFTED — the
            # report record §34 (9) (3) asks for ("the report names each
            # pinched ramp: corridor, road, span, grade").  EVIDENCE, not
            # law input: the census reads the LIFT off the way tag
            # (``check_grade.LIFTED_CAP_TAG``) and prices nothing from this
            # list.
            "lifted_caps": _lifted_records(planar, law),
            # §37 (7) THE ROAD'S ROUTE FRAME (owner RULINGS 2026-09-13av;
            # ``airport/road_ramp.road_route_frame``, published through
            # ``PlanarMap.road_route_frame``): ``[lat, lon, route id,
            # station s, signed lateral t]`` per road-family ring vertex.
            # A road PAIR is priced along the ROUTE, so the verify reader
            # and the v1 census must pair the way the generator does —
            # they read this and apply ``constraints.roads
            # .road_pair_reading``, the one rule.  Empty on a map whose
            # publisher never ran: every reader keeps the chord law.
            # 27f (Q186): a SIXTH field names the public road the route
            # belongs to ("" for none) — the junction-mouth reading
            "road_route_frame": [[ll[v][0], ll[v][1], int(r),
                                  round(float(st), 4), round(float(t), 4),
                                  str((getattr(planar, "road_junction_road", None)
                                       or {}).get(v, ""))]
                                 for v, (r, st, t)
                                 in sorted(planar.road_route_frame.items())],
            # THE ROAD LEAVING A LOT (owner RULINGS 2026-11-25e (2), #2283):
            # LAW INPUT -- every lot pair the road law prices, with its bound
            "lot_neck_pairs": _neck_pairs(planar, law),
            # §37 (9) THE COVERAGE-EDGE JOIN (owner RULINGS 2026-09-13be):
            # ``[lat, lon, the CORE ribbon's altitude just outside]`` per
            # pinned road vertex.  LAW INPUT — the census's
            # ``road_coverage_join`` family prices the emitted surface
            # against exactly the value the solve pinned, and the mesh
            # reads the same ribbon.
            "road_coverage_join": [[ll[v][0], ll[v][1], round(float(z), 4)]
                                   for v, z in sorted(
                                       planar.road_coverage_join.items())],
            # issue #623 THE GROUND ENVELOPE: ``[lowest, highest]`` lawful
            # elevation of this map (``solve/ground_band.py`` — the hull
            # of the DEM under every vertex, widened by the sentinel
            # drop).  LAW INPUT: the ``sentinel_elevation`` family prices
            # the EMITTED patch against the two numbers the pipeline
            # failed the solve against.  ``None`` on a map with no DEM.
            "ground_envelope": (None if _envelope is None else
                                [round(_envelope[0], 3), round(_envelope[1], 3)]),
            # OWNER RULINGS 2026-09-27a (10) THE RIBBON YIELDS:
            # ``[lat, lon, the level the patch took, the ribbon's own
            # level]`` per join the solve released.  LAW INPUT for the
            # CORE: ``O4_Vector_Map.road_join_yield_pins`` pins the
            # levelled road there, beyond its 1.0 m budget.
            # OWNER RULINGS 2026-10-26b THE TILE SEAM OUTRANKS A CIFP
            # THRESHOLD: ``[lat, lon, CIFP value, built value, metres to the
            # nearest seam pin, "runway RWY end"]`` per threshold the solve
            # released to the seam (``constraints/threshold_seam``).  A
            # REPORT key: no census family prices it.
            "threshold_seam_yield": [[ll[v][0], ll[v][1], round(float(c), 4),
                                      round(float(zb), 4), round(float(d), 2), end]
                                     for v, (c, zb, d, end) in sorted(
                                         (getattr(planar, "threshold_seam_yield", None)
                                          or {}).items())],
            # THE RUNWAY-END PINS (owner RULINGS 2026-10-25a / 26a / 26e;
            # #1342 #1358 #1394; ``constraints/runway_end_report``): one
            # record per runway end — where the pin sits (lat/lon of its
            # ridge vertex), what pinned it, the CIFP value as read, the
            # flags, the datum line and the DEM a DEM case read.  A REPORT
            # key: no census family prices it.
            "runway_end_pins": [{**r, "lat": ll[r["vertex"]][0], "lon": ll[r["vertex"]][1]}
                                for r in _end_report.records(planar, law, airport)],
            "road_join_yield": [[ll[v][0], ll[v][1], round(float(zp), 4),
                                 round(float(zr), 4)]
                                for v, (zr, zp) in sorted(
                                    (getattr(planar, "road_join_yield", None)
                                     or {}).items())],
            "basin_facilities": basin_facilities(planar, law, z),
            # #2062 THE STOREY SHELLS (``pipeline/storey_publication``): a
            # REPORT key the drawn check reads; no census family prices it
            "storey_shells": storey_shell_records(planar, airport, z),
            # #2068 THE UPPER PADS' LEVELS and their rim steps
            # (``pipeline/upper_pad_publication``): a REPORT key
            "upper_pads": upper_pad_records(planar, law, z),
            # RULINGS 2026-11-25g/h THE TERMINAL FRONTAGES
            # (``pipeline/frontage_publication``): each terminal-sized
            # unit's airside and groundside floors -- a REPORT key (step 1)
            "terminal_frontages": terminal_frontage_records(planar, law, airport, z=z),
            # RULINGS 2026-11-25m THE UNDERSIDE MAPS
            # (``pipeline/underside_publication``): each footprint unit's
            # underside, pad level and S3 verdict -- REPORT keys (step 1)
            **underside_records(planar, airport, z),
            # THE PAD'S RELIEF TARGET (owner RULINGS 2026-09-11j; spec
            # §11a (2)/(4)): ``[[lat, lon, metres above the pad's level],
            # ...``.  Published because the pad's flatness READER
            # (``verify/pads.pad_flat``) sees only the emitted product: a
            # pad under a body with authored relief is one plane ON ITS
            # LEVEL PLANE, and without this the reader would report every
            # such pad as a plane-residual row.  Empty list = no pad
            # carries a target, which is every airport whose objects are
            # authored flat-footed and the law disarmed.
            "pad_relief": [[ll[v][0], ll[v][1], round(o, 4)]
                           for v, o in sorted(pad_relief_offsets(planar, law,
                                                                 airport).items())],
            # THE END-AROUND TAXIWAY RECTS (spec §36): one record per
            # ACCEPTED rect — its end, its runway, its regulation value and
            # the vertices it pinned, read off the FINAL constraint set so
            # the census prices exactly what the solve pinned.  Empty where
            # the airport has no EAT by recognition, and absent (never
            # invented) when the caller hands no constraint set.
            # A CREDIBLE LIDAR INSET adds the REPORT-ONLY rects (owner
            # RULINGS 2026-10-15e (2)): nothing pinned them, so the census
            # prices the emitted ground against the regulation value.
            "eat_rects": ([] if cs is None
                          else _eat_rects(planar, cs)
                          + _eat_report_rects(planar, law, airport)),
            "tunnel_objects": tunnel_objects(planar, airport),
            "tunnel_mouth_depths": tunnel_mouth_depths(planar, airport),
            # RULINGS 2026-10-26k (#1343): the cuts a pack PORTAL pins — the
            # runway strip keep-out families exempt them, nothing else
            "portal_cuts": portal_cuts(planar, airport),
            "cut_portal_mouths": cut_portal_mouths(planar, airport),
            # THE OPEN CHANNELS (spec §45; owner RULINGS 2026-09-15i):
            # one record per channel the map carries — the FLOOR the
            # record declares per station and the CREST the design
            # surface, in longitude / latitude, so the census can judge
            # the emitted surface against exactly what the generator
            # stated.  Empty at every airport with no channel, which is
            # every airport but the three the class was measured over.
            "channel_facilities": channel_facilities(planar, law, z, airport),
            "object_cuts": object_cuts(planar, airport),
            # #1903 (owner 2026-11-06): each trench object whose own floor is
            # the cut over its footprint — REPORT ONLY (``tools/drawn_check``
            # claims its objects as CUT sites)
            "object_floors": object_floors(planar, airport, law),
            # 2120-W3 G1: each retaining wall's footprint -- the drawn gate
            # reads no road sample inside it (its fill or slot, 13t / 16n)
            "retaining_walls": retaining_walls(airport),
            "free_bridges": bridge_rows(planar, airport, law, agp_report),
            # THE JETWAY STRIPS (owner RULINGS 2026-09-18t Q3; jetway-strip
            # spec §2 (6)): per strip its pad, its ONE level, its riders,
            # its vertices by identity and its clamps — LAW INPUT for the
            # census's ``jetway_strip`` family, which prices the emitted
            # surface against exactly what the projection levelled.  Empty
            # at an airport with no rider edge.
            "jetway_strips": jetway_strips_ll(planar, airport, strips,
                                              strip_rep)}
    # §16g (10) (12) (2): an ABSENT key means NOT MEASURED (the arrangement
    # did not run in this process — a replay arm), an EMPTY list means
    # MEASURED ZERO.  See ``_renode_rows``.
    if _doc.get("pad_airside_renode") is None:
        _doc.pop("pad_airside_renode", None)
    return _doc


def _deck_anchor_records(planar: PlanarMap) -> list[dict]:
    """The sidecar ``deck_anchors`` (``constraints/deck_anchor.sidecar_records``)."""
    from ..constraints.deck_anchor import sidecar_records
    return sidecar_records(planar)


def _plateau_rings(planar: PlanarMap, law: Law) -> dict[str, list]:
    """The ``plateau_rings`` sidecar key: held block -> the lat/lon keys of
    every vertex of its plateau pieces (flat-pad spec v2 §3)."""
    from ..model.platform import plateau_vertices
    return {b: sorted(list(planar.vertices[v].key) for v in vs)
            for b, vs in sorted(plateau_vertices(planar, law).items())}


def _platforms(planar: PlanarMap, law: Law, z) -> list[dict[str, _t.Any]]:
    """The ``platforms`` sidecar key: the minted platforms' solved records
    (``constraints.platform.platform_records``) plus every REFUSED one the
    arrangement named (``planar.registries.platforms``)."""
    from ..constraints.platform import platform_records
    out = platform_records(planar, law, z)
    out.extend({"ref": p.ref, "refused": p.refused, "pad_m2": p.pad_m2}
               for p in planar.registries.platforms if p.refused)
    return out


def _landings(planar: PlanarMap, z) -> list[dict[str, _t.Any]]:
    """The ``landings`` sidecar key (spec §56 (10) R-L): per minted ramp
    landing (``planar.registries.landings``) its ref, block, deck, the deck's
    authored ``y`` at its foot and the level the solve gave its platform
    vertices (their median; ``None`` without a surface)."""
    from ..constraints.platform import landing_vertices
    vs = landing_vertices(planar)
    out = []
    for ref, rec in sorted(planar.registries.landings.items()):
        zs = sorted(float(z[v]) for v in vs.get(ref, ())) if z is not None else []
        row = {"ref": ref, "block": rec["block"], "deck": rec["deck"],
               "y": rec["y"], "area_m2": rec.get("area_m2"),
               "level": round(zs[len(zs) // 2], 3) if zs else None}
        if rec.get("risers"):
            # the fill's risers at its road's far kerb (``planar/fill_riser``):
            # their face ref and each one's declared height
            row["riser_ref"] = ref + "#strip"
            row["riser_heights_m"] = [r["height_m"] for r in rec["risers"]]
        out.append(row)
    return out


def jetway_strips_ll(planar: PlanarMap, airport: Airport, strips: _t.Any,
                     rep: _t.Any) -> list[dict[str, _t.Any]]:
    """The ``jetway_strips`` sidecar key (jetway-strip spec §2 (6), §4
    (2)): one record per strip the projection RAN on —
    ``{id, pad_ref, level, plane, rider_count, riders: [[lat, lon, path,
    reach_m, dump_index, host_ref, gap_m]], polygon_ll: [[[lat, lon], ...], ...], vertices_ll:
    [[lat, lon, target_z], ...], clamps: [[lat, lon, why, metres], ...]}``
    — ``target_z`` is the pad plane at the vertex (Q-32a (d)); ``level``
    the median target.
    ``vertices_ll`` carry the canonical 11-dp identity (the census joins
    by it, never by proximity); ``level`` is ``None`` for a strip no
    stage-1 level reached (reported, never priced)."""
    if not strips or rep is None or not getattr(rep, "ran", False):
        return []
    _to_xy, to_ll = airport.frame.transformers()
    ll = {vid: [v.key[0], v.key[1]] for vid, v in planar.vertices.items()}
    objs = {o.id: o for o in (getattr(airport, "dsf_objects", ()) or ())}
    anchors = {r.obj_id: r for r in getattr(strips, "riders", ())}
    by_id = {d["id"]: d for d in rep.strips}
    out: list[dict[str, _t.Any]] = []
    for st in strips.strips:
        d = by_id.get(st.id, {})
        tg = d.get("targets") or {}
        riders = []
        for oid in st.riders:
            o = objs.get(oid)
            if o is None:
                continue
            la, lo = to_ll(*o.xy)
            ra = anchors.get(oid)
            # issue #31 (lane ridercensus): the rider's IDENTITY — its row
            # in the pristine dump ``airport/load`` read (``dsf:obj<i>``) —
            # and its OWN host pad ref and gap.  The write side joined by
            # the round-tripped lat/lon at 7 dp and lost 6 of HECA's 105
            # riders to the 0.5 mm projection round trip (two of them
            # jetways, which then read ``no_host``); and it re-derived the
            # gap against the strip's pad_ref, not the face the rider rides
            # (gaps of 71-300 m on a four-face ref).
            # #1645: a NEIGHBOUR tile's row also names its tile (8th
            # element), so the writer of each tile's DSF joins only its own
            rtile, idx = _dsf.row_of(oid)
            riders.append([round(la, 9), round(lo, 9), o.path,
                           round(float(ra.reach_m if ra else 0.0), 3), idx,
                           ra.host_ref if ra else "",
                           round(float(ra.gap_m), 3) if ra else None]
                          + ([list(rtile)] if rtile is not None else []))
        out.append({
            "id": st.id, "pad_ref": st.pad_ref, "level": d.get("level"),
            "rider_count": len(st.riders), "riders": riders,
            "polygon_ll": [[[round(a, 9), round(b, 9)]
                            for a, b in (to_ll(x, y) for x, y in ring)]
                           for ring in st.region],
            # [lat, lon, the vertex's TARGET on the pad plane] (Q-32a (d))
            "vertices_ll": [ll[v] + ([tg[str(v)] if str(v) in tg else tg[v]]
                                     if (str(v) in tg or v in tg) else [])
                            for v in st.vertices if v in ll],
            "plane": d.get("plane"),
            "clamps": [[ll[c[0]][0], ll[c[0]][1], c[1], c[2]]
                       for c in d.get("clamps", ()) if c[0] in ll]})
    return out


def apron_tier(law: Law) -> dict[str, float | None]:
    """THE TIERED APRON LAW the build priced (owner RULINGS 2026-09-06w),
    for the oracle: ``preferred`` (1 %), ``max`` (1.5 %, the hard cap) and
    ``fan`` (the back-edge class, ``common.apron_fan_ramp_max``) as
    fractions — ``check_grade`` reads apron rows against ``max`` and
    counts rows above ``preferred`` as the report figure
    ``apron_over_preference``, never a violation."""
    from ..law.tables import role_cap, role_preferred_cap
    hard = role_cap(law, "apron")
    pref = role_preferred_cap(law, "apron")
    return {"preferred": None if pref is None else pref.longitudinal,
            "max": None if hard is None else hard.longitudinal,
            "fan": law.tables.common.apron_fan_ramp_max}


def taxi_route_pairs(planar: PlanarMap, law: Law, airport: Airport,
                     ll: _t.Mapping[int, _t.Sequence[float]], tol: float
                     ) -> list[list[_t.Any]]:
    """The ``taxi_route_pairs`` publication (module docstring): every
    unrouted pair as ``null``; every routed pair whose route budget
    differs from the chord reading by more than ``tol``."""
    out: list[list[_t.Any]] = []
    seen: set[tuple[int, int]] = set()
    for pp in taxi_pair_routes(planar, law, airport):
        key = (min(pp.a, pp.b), max(pp.a, pp.b))
        if key in seen:
            continue                      # a pair two faces share (a split stub): once
        if not pp.routed:
            seen.add(key)
            out.append([ll[pp.a], ll[pp.b], None, None])
        elif abs(pp.budget - pp.chord_bound_m) > tol:
            seen.add(key)
            out.append([ll[pp.a], ll[pp.b], round(pp.budget, 6), round(pp.dist, 4)])
    return out


def end_profile_yields(planar: PlanarMap, law: Law, airport: Airport) -> list[list[float]]:
    """Sidecar ``end_profile_yields`` (owner RULINGS 2026-10-15j):
    ``[[lat, lon], ...]`` of the end-area lip of non-runway pavement
    (``constraints.end_lip.end_lip_vertices`` inside the runway end
    corridors), where the end laws yield and both readers read no row."""
    from ..constraints.end_lip import end_lip_vertices
    from ..constraints.precedence import view
    from ..constraints.strips import runway_groups
    vw = view(planar, law)
    vs = end_lip_vertices(vw, runway_groups(vw, airport))
    if not vs:
        return []
    to_ll = airport.frame.transformers()[1]
    return [list(to_ll(*planar.vertices[v].xy)) for v in sorted(vs)]


def gap_pieces(cut: _t.Mapping[str, _t.Any] | None,
               cells: _t.Iterable = ()) -> list[dict[str, _t.Any]]:
    """Sidecar ``gap_pieces`` (spec §55 (4)): one record per PART of a cut
    gap piece — ``ref, kind, m2``, the piece's level ``groups`` and its
    ``stations`` by class, and the stations the floors merged
    (``conflicts_merged``) — from ``pipeline/late_stage``'s cut report
    (``None``: no last stage ran); and (spec §59 (4) row 17) one record per
    piece classed APRON — ``ref`` ``gapapron:<j>``, ``kind`` ``apron``, its
    area, the ``gap_ref`` it would have carried and the class's evidence —
    from the classification's ``cells`` (the cut never sees it).  An airport
    with no gap piece carries no such key."""
    from ..model.planar import is_gap_apron_ref
    out: list[dict[str, _t.Any]] = []
    for pc in (cut or {}).get("pieces", ()):
        for p in pc["parts"]:
            out.append({"ref": p["ref"], "kind": p["kind"], "m2": p["m2"],
                        "piece": pc["ref"], "groups": pc["groups"],
                        "knives": pc["knives"], "stations": dict(pc["stations"]),
                        "conflicts_merged": [
                            {"ring": m["ring"], "cls": m["cls"], "z": m["z"],
                             "xy": list(m["xy"]), "group": m["group"],
                             "into_group": m.get("into_group")}
                            for m in pc["conflicts_merged"]]})
    for c in cells:
        if is_gap_apron_ref(getattr(c, "ref", "")):
            ev = c.evidence
            out.append({"ref": c.ref, "kind": "apron",
                        "m2": round(float(ev["area_m2"]), 1), "gap_ref": ev["gap_ref"],
                        "apron_shared_m": round(float(ev["apron_shared_m"]), 1),
                        "airside_edge_m": round(float(ev["airside_edge_m"]), 1),
                        "road_evidence": bool(ev["road_evidence"])})
    return out


def pad_touch(cells: _t.Iterable[_t.Any], law: Law,
              planar: PlanarMap | None = None) -> list[dict[str, _t.Any]]:
    """Sidecar ``pad_touch`` (spec §63 (3) Rule T / (7) Rule P, owner
    RULINGS 2026-10-09j): per pad the groundside pavement cells WELDED to
    it (``touching``), the ones that touch in the source and are HELD off
    it as a §28 (6) terrace (``held``), and the ones drawn with a gap
    (``gapped``, with the gap) — ``classify.pad_touch.touch_records`` over
    the classification's cells, the ONE derivation.

    PER FACE (Rule P): with the map, every entry carries ``faces`` — the
    ids of the cell's own faces (its role and ref) standing within the
    frontage radius of that pad — so a reader classes a pad edge by the
    FACE it meets and one ref whose faces differ can never read as one
    class.  EVIDENCE: ``tools/pad_edge_read.py --source`` classes a
    pad-edge run TOUCH-OFF (a defect), HELD or GAPPED (accepted) by it.
    An airport with no pad beside groundside pavement carries no such
    key.

    #1689 R3 (A6): with the map, a pad no face of which stands in it (a
    tall portal's host pad, cut to nothing by ``planar/structures``) has
    no row: the witness was read on the classification's cells, before
    the cut."""
    from ..classify.pad_touch import touch_records
    recs = touch_records(cells, law)
    if planar is None or not recs:
        return recs
    faces = planar.faces.values() if hasattr(planar.faces, "values") else planar.faces
    standing = {str(f.ref) for f in faces}
    recs = [r for r in recs if r["pad"] in standing]
    from shapely.ops import unary_union
    from ..constraints.pad_frontage_gs import _groundside_geoms
    from ..constraints.pads import _pad_polys, frontage_radius_m
    r = frontage_radius_m(law)
    pads: dict[str, list] = {}
    for _fid, ref, _g, poly in _pad_polys(planar, law):
        pads.setdefault(str(ref), []).append(poly)
    by_cell: dict[str, list] = {}
    for fid, role, ref, _vs, poly in _groundside_geoms(planar, law):
        by_cell.setdefault(f"{role}:{ref}", []).append((fid, poly))
    for rec in recs:
        pad = unary_union(pads[rec["pad"]]) if rec["pad"] in pads else None
        for kind in ("touching", "held", "gapped"):
            for e in rec[kind]:
                e["faces"] = sorted(
                    fid for fid, poly in by_cell.get(e["cell"], ())
                    if pad is not None and poly.distance(pad) <= r)
    return recs


def late_stage(stage: _t.Mapping[str, _t.Any]) -> dict[str, _t.Any]:
    """Sidecar ``late_stage`` (spec §55 (15) rule B 1): what the last stage
    USED, as ``terrace_joints`` publishes the joints — ``floor_m`` (the
    floor its all-unknown ceilings were widened by) and ``followers`` (the
    follower ribbons' refs) — from ``pipeline/late_stage.run_late_stage``'s
    ``report["stage"]``.  A LAW-INPUT key (``check_grade.SIDECAR_LAW_KEYS``):
    the census prices a pair of two last-stage unknowns at ``cap·d +
    floor_m``.  Written only by a build that ran the last stage."""
    return {"floor_m": round(float(stage["floor_m"]), 6),
            "followers": sorted(str(r) for r in stage["followers"])}


def car_lot_terraces(terraces: _t.Iterable[_t.Mapping[str, _t.Any]], to_ll
                     ) -> list[dict[str, _t.Any]]:
    """Sidecar ``car_lot_terraces`` (#2114 round 2 P3): each car lot the
    car lots' stage held apart from a standing ring as a DECLARED terrace —
    the lot, the ring, the ring's solved level and the lot's own ground at
    the vertex where they differ most (``constraints/car_lot_follow``)."""
    out = []
    for t in terraces:
        lat, lon = to_ll(*t["xy"])
        out.append({"lot": t["lot"], "ring": t["ring"], "lat": round(float(lat), 8),
                    "lon": round(float(lon), 8), "ring_m": t["ring_m"],
                    "ground_m": t["ground_m"], "off_m": t["off_m"]})
    return out


def terrace_joints_ll(planar: PlanarMap, law: Law,
                      z: _t.Sequence[float] | None = None) -> list[dict[str, _t.Any]]:
    """Sidecar ``terrace_joints`` (owner RULINGS 2026-09-08k; ``planar/shapes.py``)
    in v1's record shape (``check_grade._terrace_joints_to_m`` /
    ``terrace_joints_sidecar``): one record per SHAPE JOINT — the contour
    (or gap midline) as ``points``, ``step_m`` = the EMITTED step, the
    largest |Δz| over the vertex pairs across it (0 before a solve), which
    is what the oracle forgives across the line and judges the actual step
    against; ``declared_step_m`` the same (a joint has no grade law of its
    own); ``faced`` false (no split copy: the two nodes ARE the step);
    ``kind`` ``apron_terrace`` (never the basin trench-wall kind: no
    ``carried`` flags); ``shapes`` the two shape ids; ``gap`` whether it is
    a gap midline."""
    out: list[dict[str, _t.Any]] = []
    for j in planar.shape_joints:
        pts = [[la, lo] for la, lo in j.points_ll]
        if len(pts) < 2:
            continue
        step = 0.0
        if z is not None and j.pairs:
            step = max(abs(float(z[a]) - float(z[b])) for a, b in j.pairs)
            if j.gap:
                # a gap step is read back off the EMITTED elevations by the
                # strip families (27y), so it carries the emit's rounding as
                # ``pad_terrace_joints`` does (#883: 1.1964 declared, 1.20 read)
                step += _EMIT_Z_ROUND_M
        out.append({"points": pts, "step_m": round(step, 4), "declared_step_m": round(step, 4),
                    "faced": False, "kind": "apron_terrace", "faces": [], "shapes": list(j.shapes),
                    "gap": bool(j.gap), "roles": list(j.roles), "pairs": len(j.pairs),
                    "length_m": round(j.length_m, 2)})
    out.extend(pad_terrace_joints(planar, law, z))
    # 30aa rule 7 (#100 round 8): a ribbon's step at its higher contact
    from .ribbon_steps import ribbon_contact_steps
    out.extend(ribbon_contact_steps(planar, law, z))
    out.extend(wall_terrace_joints(planar, law, z))
    # #2279 step 2: the building's wall under a unit's landside kerb
    from .kerb_publication import kerb_wall_joints
    out.extend(kerb_wall_joints(planar, law, z))
    # #2099 G4 W: a ramp wing's walls are its step
    from .wing_wall_joints import wing_wall_joints
    out.extend(wing_wall_joints(planar, law, z))
    # 19i (#951): the band's riser against a road below it
    from .band_road_wall import band_road_wall_joints
    out.extend(band_road_wall_joints(planar, law, z))
    # B2 (RULINGS 2026-12-04f): a pad slice's riser is the object's step
    from .slice_riser_joints import slice_riser_joints
    out.extend(slice_riser_joints(planar, law, z))
    return out


def wall_terrace_joints(planar: PlanarMap, law: Law,
                        z: _t.Sequence[float] | None = None) -> list[dict[str, _t.Any]]:
    """OWNER RULINGS 2026-10-03c (#291): THE WALL IS THE STEP — one
    ``terrace_joints`` record (``kind`` ``wall_terrace``) per declared wall
    terrace (``PlanarMap.road_terrace['wall']``, ``airport/road_ramp.
    wall_terraces``) along the wall's own OUTLINE (a bent wall is its
    footprint, never a chord of it — every segment across the wall crosses
    it).  The DECLARED step is the
    wall's authored height (the object IS the riser, as ``base_step``'s is
    the object's own) — or the emitted step where the solve put less there
    — plus the emit's rounding, so both instruments forgive at most the
    wall across that line and price any excess; ``emitted_step_m``
    reports the largest step the solve put across it (each upper vertex with
    its nearest lower partner) and ``agreement_m`` the emitted minus the
    wall — the reading that says the terrace sits where the pack put it."""
    # #2068 A1 (2) (c): an upper pad's rim step is declared on this channel
    from .upper_pad_publication import upper_rim_joints, yard_edge_joints
    rims = upper_rim_joints(planar, law, z) + yard_edge_joints(planar, law, z)
    walls = (getattr(planar, "road_terrace", None) or {}).get("wall") or {}
    if not walls:
        return rims
    from .ribbon_steps import _to_ll
    to_ll = _to_ll(planar)
    out: list[dict[str, _t.Any]] = []
    for k in sorted(walls):
        rec = walls[k]
        line = rec.get("line") or []
        if len(line) < 2:
            continue
        h = float(rec.get("height_m") or 0.0)
        step_e = None
        if z is not None and rec.get("upper") and rec.get("lower"):
            lo = [(planar.vertices[w].xy, float(z[w])) for w in rec["lower"]]
            step_e = 0.0
            for v in rec["upper"]:
                vx, vy = planar.vertices[v].xy
                (_p, zl) = min(lo, key=lambda t: math.hypot(t[0][0] - vx, t[0][1] - vy))
                step_e = max(step_e, float(z[v]) - zl)
        # the declared riser is the WALL, never more than the solve put
        # there: an emitted step under the wall's height declares itself.
        # A wall that RETAINS ITS HEIGHT declares the wall itself (owner
        # RULINGS 2026-10-15a (2): "the step across the wall line equal to
        # the wall's height") — its lower side is bounded at it by
        # ``constraints/road_ramp._wall_step_rows``, and the step its pairs
        # read is one stretch of a wall that retains along its whole run.
        # A walled MOUTH's outline bounds the open cut as well: it declares
        # only the step it carries
        if rec.get("retains") and not rec.get("mouth"):
            declared = round(h + _EMIT_Z_ROUND_M, 4)
        else:
            declared = round((h if step_e is None else min(h, max(step_e, 0.0)))
                             + _EMIT_Z_ROUND_M, 4)
        r = {"points": [list(to_ll(x, y)) for x, y in line],
             "step_m": declared, "declared_step_m": declared, "faced": False,
             "kind": "wall_terrace", "faces": [], "shapes": [str(rec.get("label", ""))],
             "gap": False, "roles": [], "pairs": len(rec.get("pairs") or ()),
             "length_m": round(sum(math.dist(line[i], line[i + 1])
                                   for i in range(len(line) - 1)) / 2.0, 2),
             "height_m": round(h, 3), "lots": len(rec.get("lots") or ())}
        if step_e is not None:
            r["emitted_step_m"] = round(step_e, 3)
            r["agreement_m"] = round(step_e - h, 3)
        out.append(r)
    return out + rims


#: the patch writes elevations to the centimetre: a step read back from
#: it can exceed the solved one by up to a rounding on each side
_EMIT_Z_ROUND_M = 0.01


def pad_terrace_joints(planar: PlanarMap, law: Law,
                       z: _t.Sequence[float] | None = None) -> list[dict[str, _t.Any]]:
    """THE PAD TERRACES DECLARED (owner RULINGS 2026-09-28b, issue #11;
    ``PlanarMap.pad_terraces``, derived once by ``planar/pad_terrace``):
    one ``terrace_joints`` record per (pad, split body) — the midline of
    the strip between them (the midpoints of each pad rim vertex's
    nearest partner across it, in the pad ring's walking order), the
    emitted step over those pairs, ``kind`` ``pad_terrace``.  A retaining
    edge the owner ruled, so both instruments forgive the step across it
    exactly like a shape joint's; nothing is re-derived here."""
    terr = getattr(planar, "pad_terraces", None) or {}
    if not terr:
        return []
    from ..model.planar import face_vertex_ids
    ident = law.tables.emit.identity
    horizon = (float(law.tables.emit.design.pad_frontage_m)
               + 2.0 * float(ident.weld_spacing_m))
    by_ref: dict[str, list[int]] = {}
    for f in planar.faces.values():
        if f.ref in terr or any(f.ref in o for o in terr.values()):
            by_ref.setdefault(f.ref, []).append(f.id)
    fv: dict[int, list[int]] = {}
    for v, vx in planar.vertices.items():
        for fid in vx.incident_faces:
            fv.setdefault(fid, []).append(v)
    out: list[dict[str, _t.Any]] = []
    for pad_ref, others in sorted(terr.items()):
        pad_vs: list[int] = []
        seen: set[int] = set()
        for fid in by_ref.get(pad_ref, ()):
            for v in fv.get(fid, ()):
                if v not in seen:
                    seen.add(v)
                    pad_vs.append(v)
        # every body split off this pad stands at the OTHER level, and the
        # census pairs across each line with whatever lies beyond it (the
        # lower pad's line sits beside the apron's: closing arm3 read
        # building50|dsf:objpav399 chords 7.11 m against the pad-pad line's
        # 6.94) — so each line declares the step against all of them
        all_o = {v for o in others for fid in by_ref.get(o, ()) for v in fv.get(fid, ())} - seen
        ox_all = [(w, planar.vertices[w].xy) for w in all_o]
        for other in sorted(others):
            ovs = {v for fid in by_ref.get(other, ()) for v in fv.get(fid, ())} - seen
            if not ovs:
                continue
            ox = [(w, planar.vertices[w].xy) for w in ovs]
            pairs: list[tuple[int, int]] = []
            for a in pad_vs:
                ax, ay = planar.vertices[a].xy
                d, b = min(((math.hypot(ax - bx, ay - by), w) for w, (bx, by) in ox))
                if d <= horizon:
                    pairs.append((a, b))
            if len(pairs) < 2:
                continue
            pts = []
            for a, b in pairs:
                (la0, lo0), (la1, lo1) = planar.vertices[a].key, planar.vertices[b].key
                pts.append([(la0 + la1) / 2.0, (lo0 + lo1) / 2.0])
            # the DECLARED step is the largest over EVERY chord across the
            # strip within the horizon, not just the nearest partners: the
            # census prices every chord crossing the line (closing build
            # cargoterrace_close2: 4 terrace_actual_step rows at 7.10-7.11 m
            # against a nearest-pair 7.1087 declared), plus the emit's own
            # elevation rounding
            step = 0.0
            if z is not None:
                oz = [(w, xy, float(z[w])) for w, xy in ox_all]
                for a in pad_vs:
                    ax, ay = planar.vertices[a].xy
                    za = float(z[a])
                    for _w, (bx, by), zb in oz:
                        if math.hypot(ax - bx, ay - by) <= horizon + 1.0:
                            step = max(step, abs(za - zb))
                step += _EMIT_Z_ROUND_M
            out.append({"points": pts, "step_m": round(step, 4),
                        "declared_step_m": round(step, 4), "faced": False,
                        "kind": "pad_terrace", "faces": [], "shapes": [pad_ref, other],
                        "gap": True, "roles": [], "pairs": len(pairs),
                        "length_m": 0.0})
    return out


def portal_cuts(planar: PlanarMap, airport: Airport) -> list[dict[str, _t.Any]]:
    """THE CUTS A PACK PORTAL PINS (#1343, ``airport/portal_objects``): per
    mapped bore whose mouth a pack portal pinned, its id, the portal and the
    corridor's RIM ring (``Tunnel.wall_path``) in lat/lon.  Owner RULINGS
    2026-10-26k: such a cut may stand inside the runway strip keep-out, so
    the strip families (``verify`` ``wall_in_runway_strip`` /
    ``ramp_in_strip``, ``tools/check_grade``) exempt a vertex on or inside
    this ring from the RUNWAY strip alone.  Empty where no portal pinned."""
    to_ll = airport.frame.transformers()[1]
    out: list[dict[str, _t.Any]] = []
    for tn in planar.structures:
        if not getattr(tn, "portal", "") or len(tn.wall_path) < 3:
            continue
        out.append({"id": tn.id, "portal": tn.portal,
                    "outline_ll": [[round(la, 8), round(lo, 8)]
                                   for la, lo in (to_ll(x, y) for x, y in tn.wall_path)]})
    return out


def cut_portal_mouths(planar: PlanarMap, airport: Airport) -> list[dict[str, _t.Any]]:
    """THE MOUTHS A PORTAL IN A CUT CLAIMS (#2120 R2, ``airport/cut_portal``):
    per walled mouth edge (``PlanarMap.portal_mouths``), the bore's way ids,
    the point where its axis meets the edge (lat/lon) and the portal.  The
    drawn cut face there is that mouth's FACE, never a road step
    (``tools/harness/drawn_roads.claimed_mouths``).  Empty where none."""
    to_ll = airport.frame.transformers()[1]
    out: list[dict[str, _t.Any]] = []
    for ways, (x, y), portal in getattr(planar, "portal_mouths", ()) or ():
        la, lo = to_ll(x, y)
        out.append({"ways": [int(w) for w in ways], "mouth_ll": [round(la, 8), round(lo, 8)],
                    "portal": portal})
    return out


def tunnel_mouth_depths(planar: PlanarMap, airport: Airport) -> list[dict[str, _t.Any]]:
    """THE SLID MOUTHS' OWN DEPTHS (#1028, ``planar/structure_mouth``): one
    record per mapped bore whose mouth slid onto the road's own profile —
    its id, the mouth point (lat/lon) and the depth its mouth wall stands
    over its floor — so ``verify/structures.tunnel_mouth_canonical`` reads
    that depth and not ``tunnel.mouth_depth_m``.  Empty where no mouth slid."""
    to_ll = airport.frame.transformers()[1]
    out: list[dict[str, _t.Any]] = []
    for tn in planar.structures:
        if tn.source != "osm" or tn.depth_m <= 0.0 or not tn.axis:
            continue
        la, lo = to_ll(*tn.axis[0])
        rec = {"id": tn.id, "mouth_ll": [round(la, 8), round(lo, 8)],
               "depth_m": round(float(tn.depth_m), 3)}
        if getattr(tn, "deck_bridge", ""):
            # 2026-10-30a: the depth is the hard-deck bridge's own (its bottom)
            rec["deck_bridge"] = tn.deck_bridge
            rec.update(_deck_clearance(planar, tn))
        out.append(rec)
    return out


def _deck_clearance(planar: PlanarMap, tn) -> dict[str, _t.Any]:
    """#2072 B1: a LADDER floor is pinned before the solve, so no row holds
    the deck its least depth over it -- the clearance the solve left (the
    deck's settled anchor level less the floor under it) is REPORTED here,
    with the shortfall when it stands closer than ``deck_floor_min_m``;
    ``{}`` for a frame that states its own floor or a deck with no level."""
    least = float(getattr(tn, "deck_floor_min_m", 0.0) or 0.0)
    levels = [float(a.z_m) for a in getattr(planar, "deck_anchors", ()) or ()
              if a.object_id == tn.deck_bridge]
    if least <= 0.0 or not levels:
        return {}
    clear = sum(levels) / len(levels) - float(tn.mouth_z)
    rec: dict[str, _t.Any] = {"floor_m": round(float(tn.mouth_z), 3),
                              "clearance_m": round(clear, 3)}
    if clear < least - 1e-6:
        rec["clearance_short_m"] = round(least - clear, 3)
    return rec


def tunnel_objects(planar: PlanarMap, airport: Airport) -> list[dict[str, _t.Any]]:
    """The object corridors (RULINGS 2026-09-05k-1 / 05n): id, resource,
    the placements, the floor at the mouth / the ground crest / the
    depth (= the plate height), the walls' length and mean inner width,
    the ends and how the mouth was chosen, the ramp's design grade and
    its length beyond the walls, the re-seat the design implies, the
    05n-2 trench assertion, the OSM bore mouths taken, and the axis in
    lat/lon — a reader's record of which tunnels the pack's objects
    state."""
    _to_xy, to_ll = airport.frame.transformers()
    out: list[dict[str, _t.Any]] = []
    for tn in planar.structures:
        if tn.source == "osm":
            continue
        # ``kind`` (RULINGS 2026-09-08b/c): a tunnel wall object, a door ramp
        # (Law A) or a sunken road (Law B) — the same record, the mouth-law
        # readers exempt every kind alike (the mouth is the object's)
        rec = {
            "id": tn.id, "kind": "wall" if tn.source == "object" else tn.source,
            "resource": tn.resource, "objects": list(tn.objects),
            "floor_m": round(tn.mouth_z, 3), "crest_m": round(float(tn.crest_z or 0.0), 3),
            "depth_m": round(tn.depth_m, 3), "plate_y_m": round(tn.plate_y_m, 3),
            "edge_wall": bool(tn.edge_wall), "length_m": round(tn.hull_length_m, 1),
            "width_m": round(tn.hull_width_m, 1), "ends": tn.ends, "crest_law": tn.crest,
            "replaced_ways": list(tn.replaced_ways), "top_s": round(tn.top_s, 1),
            "wall_length_m": round(tn.wall_length_m, 1),
            "ramp_beyond_walls_m": round(max(0.0, tn.top_s - tn.wall_length_m), 1),
            "design_grade": round(tn.design_grade, 5),
            "mouth": tn.mouth_kind, "ground_end": tn.ground_kind,
            "reseat_expect_m": [round(d, 3) for d in tn.reseat_expect_m],
            "trench_outside_max_m": round(tn.trench_outside_max_m, 3),
            "axis_ll": [[round(la, 8), round(lo, 8)] for la, lo in
                        (to_ll(x, y) for x, y in tn.axis)],
            "profile": [[round(s, 2), round(z, 3)] for s, z in tn.profile],
            "top_ground_m": None if tn.top_ground_z is None else round(tn.top_ground_z, 3),
            "ramp_length_m": round(max(0.0, tn.top_s - tn.climb_from_s), 1),
        }
        if getattr(tn, "level_floor", False):
            # spec object-gate-member-floors §5: the drawn gate's FLOOR bar
            rec["level_floor"] = True
        out.append(rec)
    return out


def channel_facilities(planar: PlanarMap, law: Law,
                       z: _t.Sequence[float] | None = None,
                       airport: Airport | None = None) -> list[dict[str, _t.Any]]:
    """THE OPEN CHANNEL RECORDS (spec §45; owner RULINGS 2026-09-15i).

    ``floor_profile`` is ``[[lat, lon, the DECLARED floor], ...]`` — the
    record's own ``floor_z(s)`` per axis station, the SAME call
    ``constraints/channel.channels`` states the pin with, so
    ``channel_floor_at_declaration`` judges the emitted floor against the
    stated row and not against a second arithmetic.  ``emitted_floor_*``
    and ``crest_parts_m`` are what the solve actually produced.
    ``datum_source`` names which of §45 (3)'s three the floor came from,
    so a ``--refresh-data dem`` moving a site from (iii) to (ii) shows up
    in the sidecar with no law change.  A visible cut's channel adds
    ``ledge_pins`` ``[[lat, lon, z], ...]`` and ``member_feet`` ``[[lat, lon,
    authored y, placement id, kind], ...]`` (spec object-gate-member-floors
    §4.6; a ledge foot whose crest vertex a governed cell shares is
    ``unmet``) — the drawn gate's FEET row — and its exit ramps ``ramps``
    (#2127 R3, :func:`_ramps`)."""
    out: list[dict[str, _t.Any]] = []
    chans = getattr(planar, "channels", ())
    if not chans:
        return out
    from ..constraints.channel import floor_faces_of, wall_faces_of
    floors = floor_faces_of(planar)
    walls = wall_faces_of(planar)
    for c in chans:
        fvs = sorted({v for f in floors.get(c.id, ()) for v in planar.ring_vertices(f.ring)})
        wvs = sorted({v for f in walls.get(c.id, ()) for v in planar.ring_vertices(f.ring)}
                     - set(fvs))
        f_zs = [float(z[v]) for v in fvs] if (z is not None and fvs) else []
        c_zs = [float(z[v]) for v in wvs] if (z is not None and wvs) else []
        out.append({
            "id": c.id,
            "ways": list(c.ways),
            "witnesses": list(c.witnesses),
            "datum_source": c.datum_source,
            "crest": c.crest,
            "bank_slope": round(float(c.bank_slope), 4),
            "floor_profile": [[la, lo, round(float(zz), 3)]
                              for la, lo, zz in c.profile_ll],
            "corridor_longitude_latitude": [[lo, la] for la, lo in c.region_ll],
            "decks": [{"ref": d.ref, "way": d.way, "datum": d.datum,
                       "s0": round(float(d.s0), 2), "s1": round(float(d.s1), 2)}
                      for d in c.decks],
            "walls": [{"side": w.side, "shape": w.shape, "crest": w.crest,
                       "witness": w.witness} for w in c.walls],
            "floor_declared_min_m": round(min((zz for _a, _b, zz in c.profile_ll),
                                              default=0.0), 3),
            "floor_declared_max_m": round(max((zz for _a, _b, zz in c.profile_ll),
                                              default=0.0), 3),
            "emitted_floor_min_m": round(min(f_zs), 3) if f_zs else None,
            "emitted_floor_max_m": round(max(f_zs), 3) if f_zs else None,
            "emitted_floor_count": len(fvs),
            "crest_parts_m": sorted({round(v, 2) for v in c_zs}),
            "crest_count": len(wvs),
            "notes": list(c.notes)})
        if airport is not None and getattr(c, "member_feet", ()):
            out[-1].update(_member_feet(planar, law, c, airport.frame.transformers()[1]))
        if airport is not None and getattr(c, "ramps", ()):
            out[-1]["ramps"] = _ramps(c, airport.frame.transformers()[1])
    return out


def _ramps(c, to_ll) -> list[dict]:
    """#2127 R3 A4: a channel's exit ramps — each floor part's ``ref``, its
    long section ``stations_ll`` ``[[lat, lon, z], ...]`` (bottom first: the
    stations ``geom/channel_declared.declared_floor_z`` reads) and its plan."""
    out = []
    for r in c.ramps:
        out.append({"ref": r.ref, "source": r.source,
                    "ways": [[k, int(i)] for k, i in r.way_keys],
                    "stations_ll": [[*(round(v, 8) for v in to_ll(x, y)), round(float(z), 3)]
                                    for x, y, z in r.stations],
                    "ring_ll": [[round(v, 8) for v in to_ll(x, y)] for x, y in r.ring]})
    return out


def _member_feet(planar: PlanarMap, law: Law, c, to_ll) -> dict[str, list]:
    """A visible cut's ``ledge_pins`` and ``member_feet`` in lat / lon
    (:func:`channel_facilities`): a ledge foot whose nearest pin took no row
    (``constraints/channel.ledge_pin_vertices``) is published ``unmet``."""
    from ..constraints.channel import ledge_pin_vertices
    met = {k for k, _z in ledge_pin_vertices(planar, law, c).values()}
    pins = list(c.ledge_pins)
    feet = []
    for x, y, yy, pid, kind in c.member_feet:
        if kind == "ledge" and pins:
            k = min(range(len(pins)), key=lambda i: math.hypot(pins[i][0] - x, pins[i][1] - y))
            kind = kind if k in met else "unmet"
        la, lo = to_ll(x, y)
        feet.append([round(la, 8), round(lo, 8), round(float(yy), 3), pid, kind])
    return {"ledge_pins": [[*(round(v, 8) for v in to_ll(x, y)), round(float(zz), 3)]
                           for x, y, zz in pins],
            "member_feet": feet}


def object_cuts(planar: PlanarMap, airport: Airport) -> list[dict[str, _t.Any]]:
    """THE §33 (6) OBJECT CUTS the emitted patch must answer to (spec
    §33 (6); lane `v2objcut`): per SIGNATURE-B corridor its id, the
    object's own WALL LINE as a ring in lat/lon (the outer face of the
    walls ∪ trench — what an emitted ring vertex may not stand outside)
    and the AUTHORED FLOOR the object states (the floor plate's level in
    the seated frame, which overrides ``mouth_depth_m``).

    Published so the two census families read the OBJECT'S OWN numbers
    and never re-derive them from the pack: ``object_cut_offset`` prices
    every emitted ramp / rim vertex against ``outline_ll``,
    ``object_cut_depth`` the emitted floor against ``floor_m``.  One
    witness, two instruments — the ``shore_edges`` / ``hairline_pair``
    pattern."""
    _to_xy, to_ll = airport.frame.transformers()
    out: list[dict[str, _t.Any]] = []
    for tn in planar.structures:
        if not tn.id.startswith("object-cut:") or not tn.footprint:
            continue
        out.append({
            "id": tn.id, "signature": "B", "resource": tn.resource,
            "objects": list(tn.objects),
            "floor_m": round(float(tn.mouth_z), 3),
            "depth_m": round(float(tn.depth_m), 3),
            "outline_ll": [[round(la, 8), round(lo, 8)] for la, lo in
                           (to_ll(x, y) for x, y in tn.footprint)],
            "ramp_refs": list(tn.ramp_refs),
            "wall_ref": tn.wall_ref,
            # the square mouth zone the cut owns past the wall line, out of
            # object_cut_offset's scope (owner 2026-11-27T04:08Z)
            "mouth_zone_ll": [[[round(la, 8), round(lo, 8)] for la, lo in
                               (to_ll(x, y) for x, y in ring)]
                              for ring in getattr(tn, "mouth_zone", ()) or ()],
        })
    return out


def object_floors(planar: PlanarMap, airport: Airport,
                  law: Law | None = None) -> list[dict[str, _t.Any]]:
    """Per trench object floor (``airport/object_floor``, #1903): its id,
    the floor object and its covers, the floor's lowest z, its footprint's
    area and how far the cut stands beneath it (``clearance_m``, RULINGS
    2026-11-06d (4)) — what ``tools/drawn_check`` claims as CUT sites.  A
    deck stack's floor (#1971) adds ``"stack"`` (``model/deck_stack.
    DeckStack.sidecar``): its decks take the DECK bar."""
    from ..airport.object_floor import owns_ground
    clear = (float(law.tables.structures.tunnel.object.floor_clearance_m)
             if law is not None else 0.0)
    stacks = {st.floor_ref: st for st in getattr(airport, "deck_stacks", ()) or ()}
    floors = tuple(getattr(planar, "object_floors", ()) or ())
    to_ll = airport.frame.transformers()[1] if stacks or floors else None
    out = []
    for f in floors:
        rec = {"id": f.id, "resource": f.resource, "objects": [f.object_id, *f.covers],
               "floor_m": round(float(f.floor_z), 3), "zero_m": round(float(f.zero_z), 3),
               "area_m2": round(float(f.footprint.area), 1),
               "clearance_m": f.cut_clearance(clear),
               # spec object-gate-member-floors §3.1: only the floor object
               # that OWNS ground carries the clearance; the rest of its
               # frame are members, read by their feet
               "object": f.object_id, "owns_ground": bool(owns_ground(f)),
               "hidden": bool(getattr(f, "hidden", False)),
               # #2099 F2 P3b: its outline, for the drawn gate's bore faces
               "outline_ll": _outline_ll(f.footprint, to_ll)}
        misfit = getattr(f, "rim_misfit", None)
        if misfit:
            # §6 (P3): the shell's rim against the ground, measured only
            rec["rim_misfit_m"], rec["rim_off_share"] = misfit[0], misfit[1]
        if f.id in stacks:
            rec["stack"] = stacks[f.id].sidecar(to_ll, band_m=0.5 * float(
                law.tables.structures.tunnel.object.wall_face_max_thickness_m)
                if law is not None else 0.0)
        out.append(rec)
    return out


def retaining_walls(airport: Airport) -> list[dict[str, _t.Any]]:
    """Per retaining wall piece (``Airport.retaining_walls``: a retaining
    block's whole footprint, a deck block's strip along its upper face --
    2120-W3 §2): its resource and its outline (``tools/harness/drawn_roads.
    wall_rings``: the gate reads no road inside it)."""
    walls = tuple(getattr(airport, "retaining_walls", ()) or ())
    if not walls or getattr(airport, "frame", None) is None:
        return []
    to_ll = airport.frame.transformers()[1]
    return [{"resource": str(w.resource or ""), "outline_ll": _outline_ll(w.poly, to_ll)}
            for w in walls]


def _outline_ll(footprint, to_ll) -> list:
    """``[[[lat, lon], ...]]``: the exterior ring of each part of an object
    floor's or a retaining wall's footprint (``tools/harness/drawn_roads.
    floor_rings`` / ``wall_rings``)."""
    from ..geom.parts import polygon_parts_with_area
    if footprint is None or footprint.is_empty or to_ll is None:
        return []
    out = []
    for part in polygon_parts_with_area(footprint):
        ring = []
        for x, y in part.exterior.coords:
            lat, lon = to_ll(float(x), float(y))[:2]
            ring.append([round(float(lat), 8), round(float(lon), 8)])
        out.append(ring)
    return out


def bridge_rows(planar: PlanarMap, airport: Airport, law: Law | None = None,
                agp_report: _t.Any = None) -> list[dict[str, _t.Any]]:
    """#2065 A3 C2 row 11: per free / kept stack the planar stage kept, its
    id, mode and zero, and per land end its stations, top, ground G_e, gap,
    state and why, run, grade and the apron's ring (lat, lon) — what
    ``tools/drawn_check`` / ``drawn_site --end-lines`` read.  #2090 A5: a
    stack joined to an AGP floor publishes its FINAL zero
    (``constraints/agp_level.stack_zero``) and its group."""
    from ..constraints.agp_level import final_zero
    from ..geom.deck_ground import ground_footprint
    from ..model.deck_stack import TRENCH, live_stacks
    stacks = [s for s in live_stacks(getattr(airport, "deck_stacks", ()) or (), planar)
              if s.kind != TRENCH]
    if not stacks or law is None:
        return []
    to_ll = airport.frame.transformers()[1]

    def ll(pts) -> list:
        return [[round(la, 8), round(lo, 8)] for la, lo in (to_ll(x, y) for x, y in pts)]
    out = []
    for st in stacks:
        aprons = {(d.object_id, side): a for d, side, _t, a, _s in
                  ground_footprint(st, law)["aprons"]}
        ends = []
        for e in st.ends:
            a = aprons.get((e.object_id, e.side))
            ring = (ll(list(a.exterior.coords)) if a is not None and not a.is_empty
                    and a.geom_type == "Polygon" else [])
            ends.append({"object": e.object_id, "end": e.side, "stations": ll(e.stations),
                         "top": round(e.top, 3), "ground_m": round(e.ground, 3),
                         "gap_m": round(e.gap, 3), "state": e.state, "why": e.why,
                         "run_m": round(e.run, 1), "grade": round(e.grade, 4),
                         "apron": ring})
        rec = {"id": st.id, "mode": st.kind, "zero_m": round(st.zero_z, 3),
               "decks": [d.object_id for d in st.decks], "ends": ends}
        if getattr(st, "over_floor", ()):
            # #2062 R5 E′2: kept over a ramp floor; its rowed ends
            rec["over_floor"] = list(st.over_floor)
            rec["rowed"] = [f"{e.object_id} {e.side}" for e in st.rowed_ends()]
        g = next((g for g in getattr(planar, "agp_groups", ()) or ()
                  if g.id == getattr(st, "datum_group", "")), None)
        if g is not None:
            rec["datum_group"], rec["zero_pred_m"] = g.id, round(st.zero_z, 3)
            rec["zero_m"] = round(st.zero_z + float(final_zero(g, agp_report)["delta"]), 3)
        out.append(rec)
    return out


def basin_facilities(planar: PlanarMap, law: Law,
                     z: _t.Sequence[float] | None = None) -> list[dict[str, _t.Any]]:
    """The basin records (see the module docstring)."""
    out: list[dict[str, _t.Any]] = []
    if not planar.basins:
        return out
    by_ref: dict[str, list[int]] = {}
    for f in planar.faces.values():
        # the rim = the void face's EXTERIOR (its holes are the floors)
        by_ref.setdefault(f.ref.split("#")[0], []).extend(planar.ring_vertices(f.ring))
    clearance = float(law.tables.structures.basin.floor_clearance_m)
    for b in planar.basins:
        floor_vs = sorted(set(by_ref.get(b.floor_ref, ())))
        wall_vs = sorted(set(by_ref.get(b.wall_ref, ())) - set(by_ref.get(b.floor_ref, ())))
        rim_parts = sorted({round(float(z[v]), 2) for v in wall_vs}) if z is not None else []
        lat, lon = b.anchor_ll
        # THE FLOOR IS THE SOLVED ONE (owner RULINGS 2026-09-10ba; spec
        # §22.1c): the floor ring stands ``body_depth_m`` under its rim,
        # which follows the pavement — so it is no longer ONE declared
        # number and the record publishes the RANGE the census joins on.
        # ``floor_declared_m`` keeps the object's own reading, and
        # ``rim_law_m`` — the law the rim was held to — is the SOLVED rim
        # where the solve is known (``rim_estimate_m`` stays R_est).
        # ONE DERIVATION (``Basin.floor_below_rim_m``): the body depth plus
        # ``[basin] floor_clearance_m`` (2026-09-11t §24 (2)), the same call
        # ``constraints/structures.basins`` states the row with.
        depth = b.floor_below_rim_m(clearance)
        f_zs = [float(z[v]) for v in floor_vs] if (z is not None and floor_vs) else []
        r_zs = [float(z[v]) for v in wall_vs] if (z is not None and wall_vs) else []
        floor_m = sum(f_zs) / len(f_zs) if f_zs else float(b.floor_z)
        rim_law = sum(r_zs) / len(r_zs) if r_zs else float(b.rim_estimate_m)
        # THE PLATE STANDS floor_clearance_m ABOVE THE TRENCH FLOOR (§24
        # (2)): ``floor_m`` is the terrain's level, the plate's target is
        # that plus the clearance — which is what ``emit/rebake`` seats to
        # (``Member.plate_clearance_m``), so the published expectation and
        # the seat read the same number.
        b_clear = b.clearance(clearance)
        seat_expect = float(b.seat_expect_m) + (floor_m + b_clear - float(b.floor_z))
        out.append({
            "resources": list(b.objects),
            "anchor_longitude_latitude": [lon, lat],
            "rim_estimate_m": round(b.rim_estimate_m, 3),
            "floor_m": round(floor_m, 3),
            "floor_min_m": round(min(f_zs), 3) if f_zs else round(float(b.floor_z), 3),
            "floor_max_m": round(max(f_zs), 3) if f_zs else round(float(b.floor_z), 3),
            "floor_declared_m": round(b.floor_z, 3),
            "floor_below_rim_m": round(depth, 3),
            "floor_clearance_m": round(b_clear, 3),
            "kind": b.kind,
            "open_sides_ll": [[[round(la, 9), round(lo, 9)] for la, lo in seg]
                              for seg in b.open_sides_ll],
            "closed_sides_ll": [[[round(la, 9), round(lo, 9)] for la, lo in seg]
                                for seg in b.closed_sides_ll],
            "rim_law_m": round(rim_law, 3),
            "emitted_rim_min_m": rim_parts[0] if rim_parts else None,
            "emitted_rim_max_m": rim_parts[-1] if rim_parts else None,
            "emitted_rim_part_count": len(rim_parts),
            "emitted_rim_parts_m": rim_parts,
            "solid_minimum_y_m": round(b.solid_min_y_m, 3),
            "body_depth_m": round(-b.solid_min_y_m, 3),
            "rendered_solid_min_m": round(b.solid_min_z, 3),
            "margins_m": 0.0,
            # THE SEAT (RULINGS 2026-09-06b (3)): the family's plate y, the
            # anchor's place and the delta the design implies
            "plate_y_m": round(b.plate_y_m, 3),
            "anchor_inside_floor": bool(b.anchor_inside_floor),
            "seat_expect_m": round(seat_expect, 3),
            "member_ids": list(b.member_ids),
            "witness_id": b.witness_id,
            "covered_fraction": round(b.covered_fraction, 4),
            "area_m2": round(b.area_m2, 1),
            "floor_ref": b.floor_ref,
            "wall_ref": b.wall_ref,
            "floor_plates": len(planar_faces_of_ref(planar, b.floor_ref)),
            "shell_count": len(b.objects),
            # THE RAMP CORRIDORS (spec §24 (5), owner RULINGS 2026-09-13g),
            # in LONGITUDE / LATITUDE — the coordinate system the patch and
            # the sidecar share (the planar frame's metres are NOT the
            # patch's), so ``verify`` re-derives the expectation from the
            # object's own authored deck instead of reading it back.
            "ramp_corridors": len(b.ramp_rings),
            "ramp_rings_ll": [[[round(x, 9), round(y, 9)] for x, y in r]
                              for r in b.ramp_rings_ll],
            "ramp_faces_ll": [[[round(q[0], 9), round(q[1], 9), round(q[2], 3)] for q in t]
                              for t in b.ramp_faces_ll],
        })
    return out


def planar_faces_of_ref(planar: PlanarMap, ref: str) -> list[int]:
    return [f.id for f in planar.faces.values() if f.ref.split("#")[0] == ref]
