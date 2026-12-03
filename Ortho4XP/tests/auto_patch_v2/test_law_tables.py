"""The law-table twin (RULINGS 2026-09-03d; owner amendment 2026-09-03).

Cross-checks every numeric value in ``auto_patch_v2/law/*.toml`` against
v1's constants — v1 (``auto_patch.config``, ``layout``, ``check_grade``)
is imported HERE ONLY, never in v2 — so the two law sources cannot drift
silently; asserts every v1 law family has a v2 family with a resolving
parameter; asserts the TOML schema round-trips; and asserts the loader
refuses malformed tables loudly.
"""
from __future__ import annotations

import math
import os
import shutil
import sys
from pathlib import Path

import pytest

from auto_patch_v2.law import DEFAULT_LAW_DIR, Law, LawError, load_tables
from auto_patch_v2.law import tables as T

# v1 — test-only imports (the oracle side of the cross-check)
from auto_patch import config as v1  # noqa: E402
# THE v1 HALF OF THIS LOCKSTEP, after the engine's retirement (stage B
# round 2, lane ``v1cut``, 2026-10-04): the constants that are still read by
# something come from where they live now — ``auto_patch.config`` (a KEEP
# module) as ``v1`` below, the harness's own law copy
# (``harness.law_support``, which the census reads and
# tests/test_law_support.py pins), ``object_terrain_kinds`` and
# ``object_terrain_features`` (KEEP).  Two comparisons retire with their
# only other copy — see the notes at their sites.

_TOOLS = str(Path(__file__).resolve().parents[2] / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
import check_grade as v1_cg  # noqa: E402
from harness.law_support import roles as v1_layout  # noqa: E402

LETTERS = "ABCDEF"
CODES = (1, 2, 3, 4)


class Checks:
    """Accumulates (name, v1, v2) comparisons; one assertion at the end
    so a drift report names every mismatch at once."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, object, object]] = []

    def eq(self, name: str, a: object, b: object) -> None:
        self.rows.append((name, a, b))

    def table(self, name: str, v1_ct, v2_ct, keys) -> None:
        """Compare a v1 CodeTable with a v2 CodeTable class by class;
        v1 ``None`` == v2 absent-with-None-default or 0.0 (FAA
        vertical-curve "always")."""
        for k in keys:
            kw = {"code_number": k} if isinstance(k, int) else \
                {"code_letter": k}
            a = v1_ct.value(**kw)
            b = v2_ct.value(**kw)
            if a is None and b in (None, 0.0):
                b = None
            self.eq(f"{name}[{k}]", a, b)

    def mismatches(self) -> list[tuple[str, object, object]]:
        out = []
        for name, a, b in self.rows:
            if isinstance(a, float) or isinstance(b, float):
                ok = a is not None and b is not None and \
                    math.isclose(float(a), float(b), rel_tol=0, abs_tol=1e-12)
            else:
                ok = a == b
            if not ok:
                out.append((name, a, b))
        return out


@pytest.fixture(scope="module")
def tables():
    return load_tables(DEFAULT_LAW_DIR)


def _ruleset_checks(c: Checks, key: str, rs, v1rs, zones) -> None:
    keys = CODES if v1rs.runway_max_grade.by_code is not None else LETTERS
    c.table(f"{key}.runway.longitudinal", v1rs.runway_max_grade,
            rs.runway.longitudinal, keys)
    c.table(f"{key}.runway.end_zone", v1rs.runway_end_grade,
            rs.runway.end_zone, keys)
    c.eq(f"{key}.runway.end_zone_fraction", v1rs.runway_end_zone_fraction,
         rs.runway.end_zone_fraction)
    c.eq(f"{key}.runway.end_zone_max_length_m",
         v1rs.runway_end_zone_max_length_m, rs.runway.end_zone_max_length_m)
    c.eq(f"{key}.runway.end_zone_precision_only_codes",
         set(v1rs.runway_end_grade_precision_only_codes),
         set(rs.runway.end_zone_precision_only_codes))
    c.table(f"{key}.runway.max_grade_change", v1rs.runway_max_grade_change,
            rs.runway.max_grade_change, keys)
    c.table(f"{key}.runway.vertical_curve_k_m",
            v1rs.runway_vertical_curve_k_m, rs.runway.vertical_curve_k_m,
            keys)
    if rs.runway.vertical_curve_min_change is not None:
        c.table(f"{key}.runway.vertical_curve_min_change",
                v1rs.runway_vertical_curve_min_change,
                rs.runway.vertical_curve_min_change, LETTERS)
    else:
        for k in keys:
            kw = {"code_number": k} if isinstance(k, int) else \
                {"code_letter": k}
            c.eq(f"{key}.runway.vertical_curve_min_change[{k}]",
                 v1rs.runway_vertical_curve_min_change.value(**kw), None)
    c.table(f"{key}.runway.transverse_max", v1rs.runway_transverse_max,
            rs.runway.transverse_max, LETTERS)
    c.eq(f"{key}.runway.transverse_min", v1rs.runway_transverse_min,
         rs.runway.transverse_min)
    c.table(f"{key}.taxi.longitudinal", v1rs.taxi_max_grade,
            rs.taxi.longitudinal, LETTERS)
    c.table(f"{key}.taxi.transverse", v1rs.taxi_transverse_max,
            rs.taxi.transverse, LETTERS)
    c.eq(f"{key}.taxi.transverse_min", v1rs.taxi_transverse_min,
         rs.taxi.transverse_min)
    c.table(f"{key}.strip.longitudinal", v1rs.strip_max_longitudinal_slope,
            rs.strip.longitudinal, keys)
    c.eq(f"{key}.strip.arc_rate", v1rs.strip_arc_rate_per_m,
         rs.strip.arc_rate.per_metre)
    c.eq(f"{key}.strip.arc_rate_provisional", v1rs.strip_arc_rate_provisional,
         rs.strip.arc_rate_provisional)
    c.eq(f"{key}.end_skirt.near_zone_m", v1rs.end_skirt_near_zone_m,
         rs.end_skirt.near_zone_m)
    c.eq(f"{key}.end_skirt.near_max_down_grade",
         v1rs.end_skirt_near_max_down_grade, rs.end_skirt.near_max_down_grade)
    c.eq(f"{key}.end_skirt.max_down_grade", v1rs.end_skirt_max_down_grade,
         rs.end_skirt.max_down_grade)
    c.eq(f"{key}.end_skirt.rate", v1rs.end_skirt_max_grade_change_per_m,
         rs.end_skirt.rate.per_metre)
    c.eq(f"{key}.end_skirt.rate_provisional", v1rs.end_skirt_rate_provisional,
         rs.end_skirt.rate_provisional)
    c.eq(f"{key}.resa.transverse_max", v1rs.resa_transverse_max,
         rs.resa.transverse_max)
    if v1rs.resa_transverse_near is not None:
        c.table(f"{key}.resa.transverse_near_min", v1rs.resa_transverse_near,
                rs.resa.transverse_near_min, LETTERS)
        c.table(f"{key}.resa.transverse_near_max",
                v1rs.resa_transverse_near_max, rs.resa.transverse_near_max,
                LETTERS)
    else:
        c.eq(f"{key}.resa.transverse_near", None, rs.resa.transverse_near_min)
    c.eq(f"{key}.drainage.apron_min_grade", v1rs.apron_min_drainage_grade,
         rs.drainage.apron_min_grade)
    c.eq(f"{key}.drainage.apron_max_grade_change",
         v1rs.apron_max_grade_change, rs.drainage.apron_max_grade_change)
    if v1rs.raoa_length_m is None:
        c.eq(f"{key}.raoa", None, rs.raoa)
    else:
        c.eq(f"{key}.raoa.length_m", v1rs.raoa_length_m, rs.raoa.length_m)
        c.eq(f"{key}.raoa.half_width_m", v1rs.raoa_half_width_m,
             rs.raoa.half_width_m)
        c.eq(f"{key}.raoa.rate", v1rs.raoa_max_grade_change_per_m,
             rs.raoa.max_grade_change.per_metre)
    c.eq(f"{key}.stand_max_grade == common.apron", v1rs.stand_max_grade,
         None)  # placeholder replaced below
    c.rows.pop()
    # zones (the strip geometry lives in the ruleset in v1, zones.toml in v2)
    ag = zones.adjacent_ground
    c.eq(f"{key}.zones.lip_width_m", v1rs.strip_lip_width_m, ag.lip_width_m)
    c.eq(f"{key}.zones.lip_min_down", v1rs.strip_lip_min_down_slope,
         ag.lip_min_down)
    c.eq(f"{key}.zones.lip_max_down", v1rs.strip_lip_max_down_slope,
         ag.lip_max_down)
    c.eq(f"{key}.zones.ungraded_max_up", v1rs.ungraded_strip_max_up_slope,
         ag.ungraded_max_up)
    c.eq(f"{key}.zones.runway.band_min_down", v1rs.strip_band_min_down_slope,
         ag.runway.band_min_down)
    # the runway band's transverse law DEPARTS from v1 by owner ruling
    # (RULINGS 2026-10-15l (2) / (4)): ICAO Annex 14 §3.4.15 magnitude by
    # code, FAA Table 3-6 S-3 by AAC — asserted against the regulation in
    # ``test_rwyzone15c_law.test_the_runway_band_is_the_regulation_s_transverse_law``
    if v1rs.strip_half_width_m.by_code is not None:
        c.table(f"{key}.zones.runway.half_width_m", v1rs.strip_half_width_m,
                ag.runway.half_width_m, CODES)
        # #811: the instrument table (Annex 14 §3.4.8, v1 W1 F-1)
        c.table(f"{key}.zones.runway.half_width_instrument_m",
                v1rs.strip_half_width_m_instrument, ag.runway.half_width_instrument_m, CODES)
    else:
        c.table(f"{key}.zones.runway.half_width_faa_m",
                v1rs.strip_half_width_m, ag.runway.half_width_faa_m, LETTERS)
    # the taxiway strip's reach is read by the census from v2 itself
    # (``grade_law.taxiway_strip_edge_offset_m`` → ``tables.zone_edge_offset_m``,
    # RULINGS 2026-10-15l (1)); v1's ICAO table stays the ICAO centreline figure
    for L in LETTERS:
        c.eq(f"{key}.zones.taxi.half_width_m[{L}]",
             v1.TAXIWAY_STRIP_GRADED_HALF_WIDTH_BY_LETTER[L],
             ag.taxi.half_width_m.value(code_letter=L))
    c.eq(f"{key}.zones.taxi.band_min_down",
         v1rs.taxiway_strip_band_min_down_slope, ag.taxi.band_min_down)
    c.eq(f"{key}.zones.taxi.band_max_down",
         v1rs.taxiway_strip_band_max_down_slope,
         ag.taxi.band_max_down.value(code_letter="C"))


def _common_checks(c: Checks, t) -> None:
    roles = t.common.roles
    for role in ("apron", "building", "tunnel_ramp", "service_road",
                 "service_junction", "groundside_pavement"):
        c.eq(f"common.roles.{role}.longitudinal",
             v1.ROLE_GRADE_LIMITS[role], roles[role].longitudinal)
    c.eq("common.roles.service_road.transverse",
         v1.SERVICE_ROAD_MAX_TRANSVERSE, roles["service_road"].transverse)
    c.eq("common.roles.apron.transverse", v1.APRON_MAX_GRADE,
         roles["apron"].transverse)
    c.eq("common.apron_fan_ramp_max", v1.FAN_RAMP_CAP, t.common.apron_fan_ramp_max)
    c.eq("common.road_transverse_axis_min_deg", v1.ROAD_TRANSVERSE_AXIS_MIN_DEG,
         t.common.road_transverse_axis_min_deg)
    c.eq("common.runway_crown_transverse", v1.RUNWAY_CROWN_TRANSVERSE,
         t.common.runway_crown_transverse)
    # THE END-AROUND TAXIWAY (spec §36; owner RULINGS 2026-09-13j item 2).
    # v1 carried the whole law in ``config.py``; v2 states it ONCE in
    # ``rulesets.toml`` and this is the twin that holds the two equal (the
    # ramp-cap precedent, RULINGS 2026-09-12p).
    eat = t.common.eat
    for L in LETTERS:
        c.eq(f"common.eat.tail_height_m[{L}]",
             v1.TAIL_HEIGHT_BY_CODE_LETTER[L],
             eat.tail_height_m.value(code_letter=L))
    # owner RULINGS 2026-10-15e (1): the AC's 1,500 ft at the route
    # crossing replaced v1's engine-chosen 300 m — no longer v1's value
    c.eq("common.eat.min_crossing_m", 1500 * 0.3048, eat.min_crossing_m)
    c.eq("common.eat.max_crossing_m", v1.EAT_MAX_CROSSING_DIST_M,
         eat.max_crossing_m)
    c.eq("common.eat.segment_gap_m", v1.EAT_RECT_SEGMENT_GAP_M,
         eat.segment_gap_m)
    c.eq("common.eat.rect_max_along_m", v1.EAT_RECT_MAX_ALONG_M,
         eat.rect_max_along_m)
    c.eq("common.eat.min_runway_code_number", v1.EAT_MIN_RUNWAY_CODE_NUMBER,
         eat.min_runway_code_number)
    # the surfaces BY CODE since RULINGS 2026-10-15k (2): v1 carried the
    # code 3/4 figure (the only codes the EAT family reads,
    # ``min_runway_code_number``); FAA states one surface for every code
    c.eq("faa.eat.slope", v1.EAT_FAA_DEPARTURE_SLOPE,
         t.rulesets["faa"].eat.slope.value(4))
    c.eq("faa.eat.setback_m", v1.EAT_FAA_SETBACK_M,
         t.rulesets["faa"].eat.setback_m.value(4))
    c.eq("icao.eat.slope", v1.EAT_EASA_TAKEOFF_CLIMB_SLOPE,
         t.rulesets["icao"].eat.slope.value(4))
    c.eq("icao.eat.setback_m", v1.EAT_EASA_SETBACK_M,
         t.rulesets["icao"].eat.setback_m.value(4))
    c.eq("icao stand == apron", v1.ICAO_RULESET.stand_max_grade,
         roles["apron"].longitudinal)
    c.eq("faa stand == apron", v1.FAA_RULESET.stand_max_grade,
         roles["apron"].longitudinal)
    # roles with NO within-shape cap in v1 are exactly v2's family "none"
    v1_none = {r for r, cap in v1.ROLE_GRADE_LIMITS.items()
               if cap is None}
    v2_none = {r for r, s in t.precedence.roles.items() if s.family == "none"}
    c.eq("no-cap roles", v1_none - {"terminal"} | {"tunnel_trench"}, v2_none)
    # value roles: every v1 capped role is registered with a cap.
    # ``terminal`` is v1's legacy read alias; ``structure_ramp`` is an
    # ORACLE LAW NAME, not a shape role (RULINGS 2026-09-08u (2)): no
    # engine emits it, v2's ramp faces are only PRICED under it through
    # ``o4_grade_law``, and it carries the v2 ramp ceiling instead.
    for r, cap in v1.ROLE_GRADE_LIMITS.items():
        if cap is None or r in ("terminal", "structure_ramp"):
            continue
        law = Law(tables=t, ruleset_key="faa")
        got = T.role_cap(law, r, code_letter="C")
        c.eq(f"role_cap({r}, FAA/C).longitudinal", cap, got.longitudinal)
    c.eq("v1 structure_ramp law == the v2 road ramp law (08u (2); 07d/07e)",
         v1.ROLE_GRADE_LIMITS["structure_ramp"],
         t.structures.tunnel.ramp_max_grade)
    for r in ("door_ramp", "wall_corridor_ramp"):
        c.eq(f"precedence.roles.{r}.oracle_cap", v1.STRUCTURE_RAMP_MAX_GRADE,
             t.precedence.roles[r].oracle_cap)
        assert t.precedence.roles[r].oracle_law == "structure_ramp"
    c.eq("precedence.order", tuple(v1_layout.AUTHORITY_PRECEDENCE),
         t.precedence.order)
    gs = {r for r, s in t.precedence.roles.items() if s.side == "groundside"}
    c.eq("groundside partition", set(v1_cg._GROUNDSIDE_ROLES), gs)
    c.eq("resolution.default", v1.DEFAULT_RULESET, t.resolution.default)
    c.eq("resolution.faa_first_letters", set(v1.FAA_RULESET_FIRST_LETTERS),
         set(t.resolution.faa_first_letters))
    c.eq("resolution.faa_two_letter_prefixes",
         set(v1.FAA_RULESET_TWO_LETTER_PREFIXES),
         set(t.resolution.faa_two_letter_prefixes))
    c.eq("runway K 305 == faa wide k", v1.RUNWAY_VERTICAL_CURVE_K_M,
         t.rulesets["faa"].runway.vertical_curve_k_m.value(code_letter="D"))
    c.eq("RUNWAY_END_FRACTION", v1.RUNWAY_END_FRACTION,
         t.rulesets["icao"].runway.end_zone_fraction)
    c.eq("RUNWAY_MAX_GRADE == faa wide", v1.RUNWAY_MAX_GRADE,
         t.rulesets["faa"].runway.longitudinal.value(code_letter="C"))
    c.eq("RUNWAY_END_GRADE == faa wide", v1.RUNWAY_END_GRADE,
         t.rulesets["faa"].runway.end_zone.value(code_letter="C"))
    c.eq("TAXI_MAX_GRADE_NARROW == icao A", v1.TAXI_MAX_GRADE_NARROW,
         t.rulesets["icao"].taxi.longitudinal.value(code_letter="A"))
    c.eq("TAXI_MAX_TRANSVERSE_NARROW == icao A", v1.TAXI_MAX_TRANSVERSE_NARROW,
         t.rulesets["icao"].taxi.transverse.value(code_letter="A"))


def _structures_emit_checks(c: Checks, t) -> None:
    s, e = t.structures, t.emit
    # owner RULINGS 2026-10-14f: the mouth depth is NO LONGER v1's clearance
    # (BRIDGE_ROAD_CLEARANCE_M 5.1) but its composition — clearance +
    # equipment + roof + cover = 7.5 m (``test_mouth_depth_is_its_composition``)
    c.eq("tunnel.ramp_max_grade", v1.TUNNEL_RAMP_MAX_GRADE, s.tunnel.ramp_max_grade)
    c.eq("bridge.clearance_m", v1.BRIDGE_ROAD_CLEARANCE_M, s.bridge.clearance_m)
    c.eq("bridge.clearance_minimum_m", v1.BRIDGE_ROAD_CLEARANCE_MINIMUM_M,
         s.bridge.clearance_minimum_m)
    c.eq("building_pad.min_area_m2", v1.PAD_MIN_AREA_M2, s.building_pad.min_area_m2)
    # ``chords.pavement_max_chord_m`` RETIRES ITS SECOND COPY (2026-10-04):
    # both of its v1 witnesses — ``emit_decimate.MAX_CHORD_M`` and
    # ``layout.PAVEMENT_NODE_MAX_CHORD_M``, the two decimators that capped
    # the same chord — went with the engine.  ``emit.toml`` is the only copy
    # left, so there is nothing to hold it against and nothing left to drift.
    c.eq("chords.apron_interior_spacing_m", v1.APRON_LATTICE_SPACING_M,
         e.chords.apron_interior_spacing_m)
    c.eq("identity.min_distinct_spacing_m", v1_layout.SHARED_VERTEX_TOL_M,
         e.identity.min_distinct_spacing_m)
    c.eq("identity.min_distinct_spacing_m (knob)",
         v1_cg.LAW_TRUE_KNOBS["proximity_m"], e.identity.min_distinct_spacing_m)
    c.eq("materiality.step_m", v1_cg.LAW_TRUE_KNOBS["edge_step_m"],
         e.materiality.step_m)
    # ``materiality.elevation_m`` likewise retires its second copy:
    # ``road_transition.MATERIALITY_M`` was the v1 witness.
    c.eq("no_step.window_m", v1.AIRSIDE_NO_STEP_WINDOW_M, e.no_step.window_m)
    c.eq("no_step.k", v1.AIRSIDE_NO_STEP_K, e.no_step.k)
    # M3b: the near-miss frontage law and the lateral-contiguity walk
    c.eq("building_pad.frontage_near_miss_m", v1.BUILDING_FRONTAGE_NEAR_MISS_M,
         s.building_pad.frontage_near_miss_m)
    assert tuple(s.building_pad.frontage_soft_roles) == tuple(v1.NEAR_MISS_FRONTAGE_SOFT_ROLES)
    from harness.law_support import contiguity as v1_lc
    c.eq("lateral_contiguity.station_step_m", v1_lc.STATION_STEP_M,
         e.lateral_contiguity.station_step_m)
    c.eq("lateral_contiguity.probe_m", v1_lc.PROBE_M, e.lateral_contiguity.probe_m)
    c.eq("lateral_contiguity.gap_tol_m", v1_lc.GAP_TOL_M, e.lateral_contiguity.gap_tol_m)
    c.eq("lateral_contiguity.min_member_m", v1_lc.MIN_MEMBER_M,
         e.lateral_contiguity.min_member_m)
    # M4b: the basin law (RULINGS 2026-08-26) and the object reader gates
    from auto_patch import object_terrain_kinds as v1_ota
    from auto_patch import object_terrain_features as v1_otf
    c.eq("basin.min_solid_thickness_m", v1.MIN_SOLID_PART_THICKNESS_M,
         s.basin.min_solid_thickness_m)
    c.eq("basin.admission_depth_m", v1_otf.TRENCH_SPINE_MIN_DEPTH_M, s.basin.admission_depth_m)
    c.eq("basin.contact_band_m", v1_otf.GROUND_CONTACT_BAND_HALF_WIDTH_M, s.basin.contact_band_m)
    c.eq("basin.footprint_close_m", v1_otf.AT_GRADE_FOOTPRINT_CLOSE_M, s.basin.footprint_close_m)
    c.eq("basin.min_area_m2", v1_otf.TRENCH_SPINE_MIN_FOOTPRINT_AREA_M2, s.basin.min_area_m2)
    c.eq("basin.rim_sample_step_m", v1_ota._BASIN_RIM_SAMPLE_STEP_M, s.basin.rim_sample_step_m)
    c.eq("basin.floor_disagreement_m", v1.BASIN_FLOOR_DISAGREEMENT_M,
         s.basin.floor_disagreement_m)
    c.eq("basin.max_covered_fraction", v1_otf.BOWL_MAX_ABOVE_GRADE_AREA_FRACTION,
         s.basin.max_covered_fraction)
    # M4d (RULINGS 2026-09-04i): the floor-plate gate is v1's near-horizontal
    # normal; min_area_m2 / max_covered_fraction above are DIAGNOSTICS now
    c.eq("basin.floor_plate_normal_y_min", v1_otf.NEAR_HORIZONTAL_NORMAL_Y_MIN,
         s.basin.floor_plate_normal_y_min)
    assert s.basin.rim_reaches_grade is True
    # RULINGS 2026-09-05k-1 (lane v2tunnelobj): the tunnel wall OBJECT law —
    # no v1 counterpart; every key read through the model, stated here
    ob = s.tunnel.object
    assert ob.source_precedence == ("object", "osm")
    # RULINGS 2026-09-05n (round 2, lane v2tunnelobj2): the datum is the
    # object's geometry referenced to the GROUND; every key a named value
    assert ob.plate_datum == "ground" and ob.mouth_depth == "floor_slab"    # 2026-09-08l
    assert ob.ramp_end == "wall_end" and ob.trench == "inner_walls"
    assert ob.mouth_end == "bore" and ob.reseat is True
    # object-placement spec §18 (3) (RULINGS 2026-10-07c (3)-(5)): the two
    # AUTHORED-TO-THE-CUT bands, one site each
    assert ob.authored_crest_max_m == 3.0 and s.basin.authored_rim_tol_m == 1.0
    assert 0.0 < ob.wall_face_max_thickness_m and 0.0 < ob.wall_sample_m
    c.eq("tunnel.object.plate_normal_y_min (= deck_plate_normal_y_min)",
         s.bridge.deck_plate_normal_y_min, ob.plate_normal_y_min)
    c.eq("tunnel.object.plate_bin_m (= deck_plane_bin_m)", s.bridge.deck_plane_bin_m,
         ob.plate_bin_m)
    assert ob.bore_end_tolerance_m > ob.end_cap_open_m > 0.0            # 2026-09-08o
    for key in ("skirt_min_depth_m", "plate_min_area_m2", "plate_min_height_m",
                "hull_min_length_m", "end_cap_open_m", "merge_gap_m"):
        assert getattr(ob, key) > 0.0, key
    # RULINGS 2026-09-09q (1): the anchor-family expansion of an excluded
    # structure member is DELETED, key and all (LEMD: one wall-corridor
    # member excluded 300 placements at the pack's two origin anchors)
    assert not hasattr(s.rebake, "structure_family_excluded")
    # RULINGS 2026-09-05p: the seat's FACILITY depth IS [basin] contact_band_m
    # (no separate key — the ground-contact band, read by emit/rebake.seat)
    c.eq("rebake facility depth (= basin.contact_band_m, 05p)",
         v1_otf.GROUND_CONTACT_BAND_HALF_WIDTH_M, s.basin.contact_band_m)
    assert s.basin.contact_band_m > 0.0
    assert s.rebake.structure_seat_threshold_exempt is False    # 08d (d): 05n-4's exemption withdrawn
    # RULINGS 2026-09-08d: the flat-site datum at the seat (spec othh-seat-artefacts-spec.md)
    assert s.rebake.anchor_water_founds_seat is False
    assert s.rebake.flat_site_anchor_datum is True and s.rebake.flat_site_ground_datum is True
    # RULINGS 2026-09-06g (lane v2seatclusters): THE CONTACT-CLUSTER LAW — v1's
    # pools / structures / clusters as data, every number cited to its v1 constant
    from auto_patch import object_anchor as v1_oa
    rb = s.rebake
    assert rb.ground_datum == "cluster" and rb.one_anchor_one_seat is False
    c.eq("rebake.pool_overlap_m", v1.DSF_OBJECT_CONTACT_EPSILON_M, rb.pool_overlap_m)
    c.eq("rebake.contact_epsilon_m", v1.DSF_OBJECT_CONTACT_EPSILON_M, rb.contact_epsilon_m)
    c.eq("rebake.elevated_base_m", v1.DSF_OBJECT_ELEVATED_BASE_M, rb.elevated_base_m)
    c.eq("rebake.cluster_seat_tolerance_m", v1.DSF_OBJECT_CLUSTER_SEAT_TOLERANCE_M,
         rb.cluster_seat_tolerance_m)
    c.eq("rebake.min_delta_m", v1.DSF_OBJECT_BAKE_MIN_DELTA_M, rb.min_delta_m)
    c.eq("rebake.cluster_span_pad_m", v1.DSF_OBJECT_BAKE_MAX_GROUND_SPAN_M, rb.cluster_span_pad_m)
    c.eq("rebake.cluster_residual_pad_m", v1.DSF_OBJECT_FOOT_PAD_RESIDUAL_M,
         rb.cluster_residual_pad_m)
    c.eq("rebake.nobake_pad_floor_m", v1.DSF_OBJECT_NOBAKE_PAD_FLOOR_M, rb.nobake_pad_floor_m)
    c.eq("rebake.pad_max_relief_m", v1.DSF_OBJECT_PAD_MAX_RELIEF_M, rb.pad_max_relief_m)
    c.eq("rebake.a3_guard_max_diameter_m", v1_oa.A3_GUARD_MAXIMUM_DIAMETER_METRES,
         rb.a3_guard_max_diameter_m)
    c.eq("rebake.a3_tolerance_m", v1_oa.RESIDUAL_COMPARISON_TOLERANCE_METRES, rb.a3_tolerance_m)
    assert 0.0 < rb.contact_epsilon_m <= rb.cluster_seat_tolerance_m < rb.min_delta_m
    # RULINGS 2026-09-08u (1): a PLATE-datum structure seat has its own,
    # smaller bar — v2-only (v1 knows one threshold), declared here
    assert 0.0 < rb.plate_seat_min_delta_m < rb.min_delta_m
    assert rb.nobake_pad_floor_m < rb.cluster_residual_pad_m < rb.cluster_span_pad_m
    assert rb.water_founds_seat is False and rb.deck_family_seats_rigid is True
    # RULINGS 2026-09-08t: [relaxation] and [yield] are DELETED with the tier /
    # IIS / relaxation / yield machinery they priced; [design] replaces them.
    assert not hasattr(e, "relaxation") and not hasattr(e, "yielding")
    d = e.design
    # the BENDING WEIGHT IS PER CLASS (RULINGS 2026-09-08v)
    for term in ("bend_runway", "bend_taxi", "bend_apron", "bend_strip",
                 "bend_road", "chord", "law", "taxi_profile", "road",
                 "detached_mean"):
        assert d.weight(term) > 0.0
    for cls in ("runway", "taxi", "apron", "road", "strip"):
        assert d.bend(cls) > 0.0
    # THE RUNWAY FAMILY'S LAWS ARE CONSTRAINTS, not targets
    assert d.hard_rulings and d.hard_weight > d.law and d.hard_tol_m > 0.0
    assert d.active_set_max_rounds >= 1 and 0.0 < d.active_set_tol_m < 1.0
    assert e.within_shape.pad_slope_max == 0.01      # 05f, moved here from [relaxation]


def test_every_value_equals_v1(tables, capsys):
    """THE cross-check: every numeric value in the TOML equals v1's."""
    c = Checks()
    _ruleset_checks(c, "icao", tables.rulesets["icao"], v1.ICAO_RULESET,
                    tables.zones)
    _ruleset_checks(c, "faa", tables.rulesets["faa"], v1.FAA_RULESET,
                    tables.zones)
    _common_checks(c, tables)
    _structures_emit_checks(c, tables)
    # RULED DEVIATIONS: places where the owner's ruling supersedes the
    # value v1 still carries in its ruleset table (the census prices the
    # ruled value).  Each entry: path -> (v1 value, ruled value, ruling).
    RULED = {
        # §50.2 Y24 (owner RULINGS 2026-09-18f (1)/(3)): the
        # ``icao.runway.longitudinal`` deviation is DELETED, not emptied.
        # The table now states Annex 14 §3.1.13 for every code — 2 % code
        # 1/2 (reversing 2026-07-08 / 2026-09-04y), 1.5 % code 3 (which
        # never deviated), 1.25 % code 4 — so it EQUALS v1's own values
        # and there is nothing left to rule around.
        # M4b: v1's founding openness constant was never exercised on a
        # real record; stated for ratification (m4b-report open question)
        "basin.max_covered_fraction": (0.02, 0.5, "M4b 2026-09-04; a DIAGNOSTIC since 04i (M4d)"),
        # owner 2026-09-04j: parking_lot is a v2-only role (v1 has none) —
        # junior-most governed in the order, groundside in the partition;
        # the oracle reads it under its alias (precedence.toml oracle_role)
        "precedence.order": (tuple(v1_layout.AUTHORITY_PRECEDENCE),
                             tuple(v1_layout.AUTHORITY_PRECEDENCE) + ("parking_lot",),
                             "owner 2026-09-04j"),
        # RULINGS 2026-09-08b/c: door_ramp is a v2-only role (a basement
        # access door's 8 % ramp; since RULINGS 2026-09-12m tunnel_ramp
        # carries the SAME 8 % road cap in both instruments, the door ramp
        # keeping its own generation and oracle law),
        # groundside like the tunnel ramp, omitted from the order; the
        # oracle reads it under tunnel_ramp at service_road's law (oracle_law)
        # RULINGS 2026-09-08m/08n Law C: wall_corridor_ramp (10 %) and
        # garage_ramp (the 25 % authored sanity cap) are v2-only structure
        # roles, groundside, aliased for the oracle under tunnel_ramp
        "groundside partition": (set(v1_cg._GROUNDSIDE_ROLES),
                                 set(v1_cg._GROUNDSIDE_ROLES) | {"parking_lot", "door_ramp",
                                                                 "wall_corridor_ramp", "garage_ramp"},
                                 "owner 2026-09-04j; 2026-09-08b/c; 2026-09-08m/n"),
        # owner 2026-09-06w: THE TIERED APRON LAW — the apron (and the pad,
        # 08-21b) is HARD at 1.5 % and PREFERS v1's 1 % (`preferred`, the
        # tier `role_preferred_cap` answers and the solver charges); v1's
        # value is the preference, not the cap
        "common.roles.apron.longitudinal": (0.01, 0.015, "owner 2026-09-06w"),
        "common.roles.apron.transverse": (0.01, 0.015, "owner 2026-09-06w"),
        "common.roles.building.longitudinal": (0.01, 0.015, "owner 2026-09-06w"),
        "common.roles.building.transverse": (0.01, 0.015, "owner 2026-09-06w"),
        "icao stand == apron": (0.01, 0.015, "owner 2026-09-06w"),
        "faa stand == apron": (0.01, 0.015, "owner 2026-09-06w"),
        "role_cap(apron, FAA/C).longitudinal": (0.01, 0.015, "owner 2026-09-06w"),
        "role_cap(building, FAA/C).longitudinal": (0.01, 0.015, "owner 2026-09-06w"),
    }
    # the PREFERRED tier is v1's value exactly (06w: "aprons prefer 1 %")
    from auto_patch_v2.law.tables import role_preferred_cap
    for role in ("apron", "building"):
        pref = role_preferred_cap(Law(tables=tables, ruleset_key="icao"), role)
        assert (pref.longitudinal, pref.transverse) == (0.01, 0.01), role
    bad = [(n, a, b) for n, a, b in c.mismatches()
           if not (n in RULED and RULED[n][0] == a and RULED[n][1] == b)]
    assert not bad, "law drift vs v1:\n" + "\n".join(
        f"  {n}: v1={a!r} v2={b!r}" for n, a, b in bad)
    print(f"\n[law-twin] {len(c.rows)} constants verified equal to v1")
    assert len(c.rows) >= 200


def test_every_v1_family_has_a_v2_family(tables):
    """Every ``check_grade.LAW_FAMILIES`` key is a v2 family with the
    same bucket, and every v2 family's parameter resolves."""
    v1_fams = {k: bucket for k, _title, bucket in v1_cg.LAW_FAMILIES}
    assert set(v1_fams) == set(tables.families)
    for k, bucket in v1_fams.items():
        assert tables.families[k].pairs == bucket, k
        assert tables.families[k].ruling
        assert tables.families[k].measures


def test_step_exemption_is_pad_to_pad_only(tables):
    # base-profile spec §3 C17 (owner RULINGS 2026-10-01f): `base_plane_step`
    # registered beside it — two PLANE PADS OF ONE UNIT at the object's own
    # authored riser are a DIFFERENT lawful geometry from two independent
    # floors, and are named so a report says which law applied.
    assert set(v1_cg.STEP_EXEMPTIONS) == {"building_to_building", "base_plane_step"}
    assert tables.structures.building_pad.step_exemption_pad_to_pad is True


@pytest.mark.parametrize("icao", ["CYXY", "KCLT", "KDFW", "PHNL", "PANC",
                                  "PGUM", "PKMJ", "SPJC", "HECA", "OTHH",
                                  "LEMD", "MMMX", "", "k"])
def test_resolve_ruleset_matches_v1(icao, monkeypatch):
    monkeypatch.delenv("O4_RULESET", raising=False)
    assert Law.for_airport(icao).ruleset_key == v1.resolve_ruleset(icao)


def test_schema_round_trips(tables, tmp_path):
    """Copying the six files elsewhere and reloading yields an equal
    LawTables; the loader depends on nothing but the files."""
    for f in os.listdir(DEFAULT_LAW_DIR):
        if f.endswith(".toml"):
            shutil.copy(DEFAULT_LAW_DIR / f, tmp_path / f)
    again = load_tables(tmp_path)
    assert again == tables
    assert Law.load(tmp_path, ruleset="faa").ruleset.authority == "FAA"


def _mutated(tmp_path, fname, old, new):
    for f in os.listdir(DEFAULT_LAW_DIR):
        if f.endswith(".toml"):
            shutil.copy(DEFAULT_LAW_DIR / f, tmp_path / f)
    p = tmp_path / fname
    text = p.read_text(encoding="utf-8")
    assert old in text, old
    p.write_text(text.replace(old, new, 1), encoding="utf-8", newline="")
    return tmp_path


@pytest.mark.parametrize("fname, old, new, needle", [
    ("emit.toml", "coordinate_dp           = 11",
     "coordinate_dp           = 11\nbogus = 1", "unknown key"),
    ("emit.toml", "coordinate_dp           = 11     #", "#", "missing"),
    # §46 (4) the input quantum is LAW, not a default in a module
    ("emit.toml", "input_quantum_m         = 0.001  #", "#", "missing"),
    ("rulesets.toml", "apron_fan_ramp_max = 0.050", 'apron_fan_ramp_max = "5%"',
     "expected a number"),
    ("rulesets.toml", "apron_fan_ramp_max = 0.050", "apron_fan_ramp_max = 5.0",
     "grade fraction"),
    ("families.toml", 'parameter = "common.runway_crown_transverse"',
     'parameter = "common.no_such_key"', "does not resolve"),
    ("precedence.toml", '"apron", "building",', '"apron", "apron",',
     "duplicate"),
    ("zones.toml", 'beyond_zone2   = "dem"', 'beyond_zone2   = "graded"',
     "beyond_zone2"),
    ("structures.toml", "cover_m           = 1.2", "cover_m           = -1.2",
     ">= 0"),
])
def test_loader_refuses_malformed_tables(tmp_path, fname, old, new, needle):
    d = _mutated(tmp_path, fname, old, new)
    with pytest.raises(LawError, match=needle):
        load_tables(d)


def test_no_numeric_literal_in_law_python():
    """The amendment's letter: no cap value lives in Python."""
    import re
    for name in ("model.py", "tables.py"):
        src = (DEFAULT_LAW_DIR / name).read_text(encoding="utf-8")
        body = "\n".join(l for l in src.splitlines()
                         if not l.strip().startswith("#"))
        floats = re.findall(r"(?<![\w.])\d+\.\d+(?![\w.])", body)
        # the register's own constants: 0/1 fractions and the grade-fraction
        # sanity bound (0.25 since RULINGS 2026-09-08n's 25 % authored-ramp
        # cap; was 0.2)
        assert floats in ([], ["0.0", "0.25"]) or \
            set(floats) <= {"0.0", "0.25", "1.0"}, (name, floats)


def test_accessors(tables):
    law = Law(tables=tables, ruleset_key="icao")
    # §50.1 (1) (owner RULINGS 2026-09-18f (3)): code 4 is Annex 14
    # §3.1.13's own 1.25 %, no longer the flat 1.5 % v1's census prices
    # as ROLE_GRADE_LIMITS["runway"] — the sidecar's ``runway_caps``
    # carries the cap the build priced, for every runway.
    assert T.role_cap(law, "runway", code_number=4).longitudinal == 0.0125
    assert T.role_cap(law, "runway", code_number=1).longitudinal == 0.020
    assert T.role_cap(law, "runway", code_number=2).longitudinal == 0.020
    assert T.role_cap(law, "runway", code_number=3).longitudinal == 0.015
    assert T.role_cap(law, "runway").longitudinal == 0.015       # no code
    # 18f (3) does NOT touch the FAA table (AC 150/5300-13B has no 1.25 %)
    _faa = Law(tables=tables, ruleset_key="faa")
    for _l, _v in (("A", 0.020), ("B", 0.020), ("C", 0.015), ("D", 0.015),
                   ("E", 0.015), ("F", 0.015)):
        assert T.role_cap(_faa, "runway", code_letter=_l).longitudinal == _v
    assert T.role_cap(law, "graded_strip") is None
    assert T.senior_role(law, ["building", "apron", "runway"]) == "runway"
    assert T.authority_rank(law, "boundary") == len(tables.precedence.order)
    lo, hi = T.zone_bounds(law, "runway", 10.0, code_number=3)
    assert lo < hi            # ICAO: a magnitude beyond the lip (15l (4))
    lo, hi = T.zone_bounds(law, "runway", 2.0, code_number=3)
    assert lo < hi < 0        # the lip stays mandatory-down
    assert T.zone_bounds(law, "runway", 1000.0, code_number=3) == (None, None)
    assert T.zone_bounds(law, "apron", 1.0) == (None, None)
    assert T.chord_cap_m(law, "apron") <= T.chord_cap_m(law, "junction")
    assert {f.key for f in T.families_for_role(law, "runway")} >= \
        {"within_shape", "runway_crown", "raoa", "airside_no_step"}
    faa = Law(tables=tables, ruleset_key="faa")
    assert T.runway_end_zone_length_m(faa, 4000.0) == \
        v1.FAA_RULESET.runway_end_zone_max_length_m


def test_input_quantum_is_law(tables):
    """§46 (4): the entry grid is a LAW value, 1 mm, and it is NOT the
    identity — ``coordinate_dp`` does not move with it."""
    law = Law(tables=tables, ruleset_key="icao")
    assert T.input_quantum_m(law) == 0.001
    assert T.identity_dp(law) == 11
    # finer than the planar lattice by three decades: an input moves by at
    # most half the quantum against ``min_distinct_spacing_m``
    assert T.input_quantum_m(law) * 1000 <= \
        tables.emit.identity.min_distinct_spacing_m * 2


def test_mouth_depth_is_its_composition():
    """Owner RULINGS 2026-10-14f (1): the road tunnel's mouth depth is 7.5 m,
    held in law as clearance 5.0 + equipment 0.3 + roof 1.0 + cover 1.2,
    read through ONE accessor (``Tunnel.mouth_depth_m``)."""
    tn = load_tables(DEFAULT_LAW_DIR).structures.tunnel
    assert (tn.clearance_m, tn.equipment_m, tn.roof_m, tn.cover_m) == (5.0, 0.3, 1.0, 1.2)
    assert tn.mouth_depth_m == pytest.approx(7.5)


def test_bridge_ground_probe_is_law():
    # #1935 (``airport/bridge_ground``): the ground beside a deck the DEM
    # carries is read this many DEM postings past the stand-off
    b = load_tables(DEFAULT_LAW_DIR).structures.bridge
    assert b.ground_probe_dem_cells == 2.0
    assert b.clearance_minimum_m == 4.2
